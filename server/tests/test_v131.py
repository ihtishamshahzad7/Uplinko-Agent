"""Regression tests for the four points of version 1.3.1. SIMULATED: the AI model (MockOllama or a slow stand-in), the speech model and all devices.
Real: PostgreSQL with row-level security, the API processes, the redaction, the queue."""
import base64
import http.client
import io
import json
import logging
import os
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine, func, select, text, update
from sqlalchemy.exc import OperationalError

from app.core.aiqueue import FairQueue
from app.core.config import get_settings
from app.core.crypto import decrypt
from app.core.redact import LogFormatter
from app.database.session import system_session
from app.models import AuditLog, Conversation, ConversationMessage, Document, Note, Secret, VoiceSession, VoiceTranscription
from app.models.entities import Base
from app.services import memory
from app.services.redact_stored import run

from .conftest import PASSWORD
from .mocks import MockOllama
from .test_desktop import docx, pdf
from .test_tenants import account

A, B, C, D = "Canary11x", "Canary22x", "Canary33x", "Canary44x"
WG = base64.b64encode(b"k" * 32).decode()
CONFIG = f"hostname SW1\nrack nine\nsnmp-server community {A} RO\nenable secret 5 {B}\nusername root password 0 {C}\n"


@pytest.fixture
def c(login, world):
    return account(login("root"), "Fiber Zone Ltd", "fiberzone")


@pytest.fixture
def ai(monkeypatch):
    def go(*messages):
        m = MockOllama(*messages)
        monkeypatch.setattr(get_settings(), "ollama_url", m.url)
        return m
    return go


@pytest.fixture
def speech(monkeypatch):
    def go(words):
        from app.voice_engine import engine
        monkeypatch.setattr(engine, "transcribe", lambda data, vocabulary=None: {"text": words, "language": "en", "probability": 1.0, "model": "SIMULATED", "duration": 2.0})
    return go


def everything(skip=()) -> str:
    """The complete database as text, except the encrypted columns and the uploaded files themselves."""
    e, out = create_engine(get_settings().owner_db_url), []
    with e.connect() as k:
        for t in Base.metadata.sorted_tables:
            cols = [x for x in t.c if x.name not in ("content", "secret_enc", "privacy_enc") or t.name == "conversation_messages"]
            if t.name not in skip:
                out.append(t.name + repr(k.execute(select(*cols)).all()))
    return "\n".join(out)


def ask(c, q, **kw):
    return c.post(f"/api/assistant/ask?group_id={c.gid}", json={"question": q, **kw})


# ================================================================ 1. secrets: prompts, search text, logs, history
@pytest.mark.parametrize("name,data", [("sw.txt", CONFIG.encode()), ("sw.pdf", pdf(f"rack nine, SNMP community is {A}, password: {B}, my pass {C}")), ("sw.docx", docx("rack nine", f"snmp-server community {A} RO", f"enable secret {B}", f"password is {C}")), ("sw.cfg", CONFIG.encode())])
def test_secrets_of_a_document_reach_neither_search_nor_ai_nor_history(c, ai, name, data):
    r = c.post(f"/api/documents?group_id={c.gid}", files={"file": (name, data)}).json()
    assert r["secrets_removed"] == 3 and "change them" in r["warning"]
    m = ai({"content": "", "tool_calls": [{"function": {"name": "search_information", "arguments": {"query": "rack nine"}}}]}, {"content": "It is in rack nine."})
    answer = ask(c, "Which switch is in rack nine?").json()
    prompt = json.dumps(m.requests)
    assert "rack nine" in prompt  # the document was found and used
    found = json.dumps(c.get(f"/api/information?group_id={c.gid}&q=rack").json()) + json.dumps(c.get(f"/api/documents/{r['id']}/text").json())
    for x in (A, B, C):
        assert x not in prompt and x not in everything() and x not in found and x not in json.dumps(answer)
        assert not c.get(f"/api/information?group_id={c.gid}&q={x}").json()
    assert c.get(f"/api/documents/{r['id']}/download").content == data  # the file itself is untouched


def test_document_stored_before_pdf_support_is_redacted_when_it_is_read(c):
    did = c.post(f"/api/documents?group_id={c.gid}", files={"file": ("a.pdf", pdf(f"password: {A}"))}).json()["id"]
    with system_session() as db:
        db.execute(update(Document).values(text_content=""))
        db.commit()
    assert A not in c.get(f"/api/documents/{did}/text").text and A not in everything()


def test_secret_typed_in_a_question(c, ai):
    m = ai({"content": "I cannot log in anywhere."})
    r = ask(c, f"my router password is {A}, which router is it?", history=[{"role": "user", "content": f"enable secret {B}"}]).json()
    assert r["secret_removed"] and "Warning: your message seems to contain a password" in r["answer"]
    assert A not in json.dumps(m.requests) and B not in json.dumps(m.requests) and A not in everything()
    assert "which router is it?" in json.dumps(m.requests)


def test_every_way_into_the_model_is_redacted(c, ai):
    m = ai(*[{"content": "{}"}] * 4)
    c.post(f"/api/voice/extract?group_id={c.gid}", json={"text": f"Azam goes to SW1. The password is {A}."})
    c.post(f"/api/onboarding/propose?group_id={c.gid}", json={"text": f"Site Gujrat. snmp-server community {B} RO"})
    c.post(f"/api/notes?group_id={c.gid}", json={"title": "Joint", "body": f"at the shop, password: {C}", "custom": {"Router password": D}})
    c.post(f"/api/incidents?group_id={c.gid}", json={"title": "Joint broken", "description": f"login admin password {D}"})
    m.messages[:] = [{"content": "", "tool_calls": [{"function": {"name": n, "arguments": a}} for n, a in (("search_information", {"query": "joint"}), ("list_incidents", {}), ("list_registered", {}))]}, {"content": "ok"}]
    ask(c, "What about the joint?")
    sent = json.dumps(m.requests)
    assert "at the shop" in sent and "Joint broken" in sent and not [x for x in (A, B, C, D) if x in sent]
    assert not [x for x in (A, B, C, D) if x in everything(skip=("notes", "incidents"))]  # only the person's own text keeps it; the history of changes does not


def test_logs_and_error_messages(c, monkeypatch):
    out = io.StringIO()
    h = logging.StreamHandler(out)
    h.setFormatter(LogFormatter("%(message)s"))
    logging.getLogger().addHandler(h)
    try:
        logging.getLogger("x").warning("login with password=%s failed", A)
        try:
            raise ValueError(f"snmp-server community {B} RO")
        except ValueError:
            logging.getLogger("x").exception("bad line")
        with create_engine(get_settings().app_db_url, hide_parameters=True).connect() as k, pytest.raises(Exception) as e:
            k.execute(text("select * from missing where x = :v"), {"v": C})
        assert C not in str(e.value)
        r = c.post(f"/api/secrets?group_id={c.gid}", json={"name": "s", "secret": D * 3000})
        assert r.status_code == 422 and D not in r.text and r.json()["detail"][0]["loc"][-1] == "secret"
        from app.database import session
        assert session.get_engine().hide_parameters
    finally:
        logging.getLogger().removeHandler(h)
    log = out.getvalue()
    assert "bad line" in log and not [x for x in (A, B, C, D) if x in log]


# ================================================================ 2. spoken secrets
@pytest.mark.parametrize("words,rest", [("Go to the tower. The password is canary two two. Then call me.", "Go to the tower."), ("The SNMP community is canary", ""), (f"router ka password {A} hai", "router ka")])
def test_spoken_secret_is_removed_warned_and_the_recording_is_not_kept(c, login, speech, monkeypatch, tmp_path, words, rest):
    monkeypatch.setattr(get_settings(), "audio_dir", str(tmp_path))
    assert login("root").put("/api/system/settings", json={"audio_retention_days": 30}).status_code == 200
    speech("Azam goes to Switch One on VLAN 100.")
    clean_one = c.post(f"/api/voice/transcribe?group_id={c.gid}", files={"file": ("a.webm", b"harmless")}).json()
    assert "warning" not in clean_one and len(list(tmp_path.iterdir())) == 1  # retention works, so the next line proves something
    speech(words)
    r = c.post(f"/api/voice/transcribe?group_id={c.gid}", files={"file": ("a.webm", b"with a secret")})
    assert "canary" not in r.text.lower() and "recording was deleted" in r.json()["warning"] and rest in r.json()["text"]
    assert [f.read_bytes() for f in tmp_path.iterdir()] == [b"harmless"]
    assert "canary" not in everything().lower()
    with system_session() as db:
        assert list(db.scalars(select(VoiceSession.audio_path.is_(None)).order_by(VoiceSession.id))) == [False, True]


# ================================================================ 3. saving
def notes(c):
    return c.get(f"/api/notes?group_id={c.gid}").json()


@pytest.mark.parametrize("q,saved", [
    ("Remember that the spare router is in rack B4", "the spare router is in rack B4"), ("please remember: call Ali on Monday", "call Ali on Monday"), ("Save this: gate code sheet is at the shop", "gate code sheet is at the shop"),
    ("Note down that the OLT was moved", "the OLT was moved"), ("Can you save a note that Daska has no generator", "Daska has no generator"), ("Don't forget that Friday is closed", "Friday is closed"),
    ("yaad rakho ke Daska ka generator kharab hai", "Daska ka generator kharab hai"), ("Remember the spare router is in rack B4", "the spare router is in rack B4")])
def test_save_is_real_and_works_without_the_ai(c, q, saved):  # no AI service is running in this test
    r = ask(c, q)
    x = r.json()
    assert r.status_code == 200 and x["save"]["ok"] and x["answer"].startswith("Saved as a note")
    n = notes(c)
    assert [y["body"] for y in n] == [saved] and n[0]["id"] == x["save"]["id"] and n[0]["source"] == "chat"
    assert "private notes do not exist yet" in x["answer"]
    again = ask(c, q).json()
    assert again["save"]["already"] and "already saved" in again["answer"] and len(notes(c)) == 1


def test_saved_note_is_found_later(c, ai):
    ask(c, "Remember that the spare router is in rack B4")
    m = ai({"content": "", "tool_calls": [{"function": {"name": "search_information", "arguments": {"query": "spare router"}}}]}, {"content": "It is in rack B4."})
    assert ask(c, "Where is the spare router?").json()["answer"] == "It is in rack B4." and "rack B4" in json.dumps(m.requests[1])


@pytest.mark.parametrize("q", ["What is the primary path?", "Do you remember the spare router?", "Remember what I said yesterday?", "Is the note saved?", "Show my notes", "Save the configuration of SW-1", "The router will remember its config", "Record of last week's incidents"])
def test_other_messages_are_not_saved(c, ai, q):
    ai({"content": "I looked."})
    assert "save" not in ask(c, q).json() and notes(c) == []


@pytest.mark.parametrize("claim", ["I saved it.", "I've saved that for you.", "Saved!", "Done.", "I have noted this.", "Noted, thanks.", "I will remember that.", "Your note has been saved.", "I'll remember it.", "I have now enabled the backup path.",
                                   "The information was successfully stored.", "I have successfully updated the record.", "Got it, saved.", "It has been added to your notes."])
def test_model_cannot_claim_to_have_saved(c, ai, claim):
    ai({"content": f"The router is in rack B4. {claim}"})
    r = ask(c, "the spare router is in rack B4").json()
    assert claim.rstrip(".!") not in r["answer"] and "Nothing was saved or changed" in r["answer"] and "The router is in rack B4." in r["answer"] and notes(c) == []


@pytest.mark.parametrize("text", ["No backup path is recorded.", "The path is recorded as LEARNED, not verified.", "The secret is stored under Secrets.", "I found two notes about Daska.", "I cannot save records.", "The device was checked at 10:30. It is healthy.",
                                  "The alert was acknowledged by Ali.\n- SW-1 is up\n- SW-2 is down", "Notes: three. Incidents: one."])
def test_normal_answers_are_not_changed(text):
    assert memory.honest(text) == text


def test_failed_save_is_reported_as_failed(c, monkeypatch):
    from sqlalchemy.orm import Session
    real = Session.flush

    def broken(self, *a, **k):
        if any(isinstance(o, Note) for o in self.new):
            raise OperationalError("insert", {}, Exception("disk full"))
        return real(self, *a, **k)
    monkeypatch.setattr(Session, "flush", broken)
    r = ask(c, "Remember that the spare router is in rack B4")
    assert r.status_code == 503 and r.json()["detail"].startswith("Nothing was saved. The database did not confirm it")
    monkeypatch.undo()
    assert notes(c) == []


def test_save_that_cannot_be_read_back_is_not_confirmed(c, monkeypatch):
    from sqlalchemy.orm import Session
    real = Session.commit

    def loses(self):
        with create_engine(get_settings().owner_db_url).begin() as k:
            real(self)
            k.execute(text("delete from notes"))
    monkeypatch.setattr(Session, "commit", loses)
    r = ask(c, "Remember that the spare router is in rack B4")
    assert r.status_code == 503 and "could not be read back" in r.json()["detail"]


def test_save_needs_text_permission_and_no_secret(c, login, world):
    assert ask(c, "Remember that").json()["answer"].startswith("Nothing was saved, because there is no text")
    r = ask(c, f"Remember that the router password is {A}")
    assert r.status_code == 422 and "Nothing was saved" in r.json()["detail"] and A not in r.text and A not in everything()
    v = login("view_a")
    r = v.post(f"/api/assistant/ask?group_id={world['a']}", json={"question": "Remember that x is y"})
    assert r.status_code == 403 and "Nothing was saved" in r.json()["detail"] if r.json().get("detail") else False
    assert notes(c) == []


def test_repeated_save_request_makes_one_note(c):
    h = {"Idempotency-Key": "0123456789abcdef-save"}
    a, b = (c.post(f"/api/assistant/ask?group_id={c.gid}", json={"question": "Remember that x is y"}, headers=h).json() for _ in range(2))
    assert a == b and len(notes(c)) == 1


# ================================================================ 4. queue and separate process
def test_queue_takes_turns_between_people():
    q, order, gate = FairQueue("x", per_user=5), [], threading.Event()

    def work(user, n):
        with q.turn(user):
            if (user, n) == (1, 0):
                gate.wait(5)
            order.append((user, n))
    ts = []
    for user, n in ((1, 0), (1, 1), (1, 2), (1, 3), (2, 0), (3, 0)):
        ts.append(threading.Thread(target=work, args=(user, n)))
        ts[-1].start()
        time.sleep(0.05)
    gate.set()
    [t.join(5) for t in ts]
    assert order[0] == (1, 0) and {order[1][0], order[2][0], order[3][0]} == {1, 2, 3} and order[-1] == (1, 3)
    assert q.state() == {"running": 0, "waiting": 0} and not q._mine


def test_queue_limits_and_timeouts():
    q, gate = FairQueue("x", per_user=2, total=2, max_wait=0.3), threading.Event()

    def hold():
        with q.turn(1):
            gate.wait(5)
    t = threading.Thread(target=hold)
    t.start()
    time.sleep(0.1)
    out = []

    def wait(user):
        try:
            with q.turn(user):
                out.append("ran")
        except HTTPException as e:
            out.append(e.status_code)
    a = threading.Thread(target=wait, args=(1,))
    a.start()
    time.sleep(0.05)
    wait(1)  # the third request of one person
    assert out == [429]
    a.join()
    assert out == [429, 503]  # waited too long
    gate.set()
    t.join()
    with pytest.raises(ZeroDivisionError), q.turn(1):
        raise ZeroDivisionError
    with q.turn(1):  # an error gives the place back
        pass
    assert q.state() == {"running": 0, "waiting": 0}


class Slow(BaseHTTPRequestHandler):
    seconds = 3.0

    def log_message(self, *a):
        pass

    def do_POST(self):
        self.rfile.read(int(self.headers["Content-Length"]))
        time.sleep(self.seconds)
        b = json.dumps({"message": {"content": "ok"}}).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)


class Proc:
    def __init__(self, role, port, url):
        env = {**os.environ, "SERVICE_ROLE": role, "OLLAMA_URL": url, "DB_POOL": "8" if role == "ai" else "15"}
        self.port = port
        self.p = subprocess.Popen([sys.executable, "-m", "uvicorn", "app.main:app", "--port", str(port)], cwd=Path(__file__).parents[1], env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        for _ in range(100):
            try:
                if self.call("GET", "/api/health")[0] == 200:
                    return
            except OSError:
                time.sleep(0.2)
        raise RuntimeError("did not start")

    def call(self, method, path, body=None, cookie=None):
        k = http.client.HTTPConnection("127.0.0.1", self.port, timeout=60)
        s = time.monotonic()
        k.request(method, path, None if body is None else json.dumps(body), {"Content-Type": "application/json", "X-Requested-With": "uplinko", **({"Cookie": cookie} if cookie else {})})
        r = k.getresponse()
        data = r.read()
        return r.status, time.monotonic() - s, r.getheader("set-cookie"), data


@pytest.fixture
def split(world):
    """Two real server processes like in production, and a slow stand-in for the model."""
    m = ThreadingHTTPServer(("127.0.0.1", 0), Slow)
    m.request_queue_size = 100
    threading.Thread(target=m.serve_forever, daemon=True).start()
    ps = [Proc(r, p, f"http://127.0.0.1:{m.server_port}") for r, p in (("api", 18131), ("ai", 18132))]
    yield ps
    for x in ps:
        x.p.kill()
    m.shutdown()


def test_many_slow_questions_do_not_slow_down_other_people(split, world):
    api, ai_ = split
    ck = {u: api.call("POST", "/api/auth/login", {"username": u, "password": PASSWORD})[2].split(";")[0] for u in ("eng_a", "eng_b", "root")}
    grp = {"eng_a": world["a"], "eng_b": world["b"], "root": world["a"]}

    def question(u):
        s, t, _, data = ai_.call("POST", f"/api/assistant/ask?group_id={grp[u]}", {"question": "hello"}, ck[u])
        return u, s, t, data
    idle = max(api.call("GET", "/api/groups", cookie=ck["root"])[1] for _ in range(10))
    with ThreadPoolExecutor(60) as ex:
        flood = [ex.submit(question, "eng_a") for _ in range(22)] + [ex.submit(question, "root") for _ in range(22)]
        time.sleep(0.7)
        single = ex.submit(question, "eng_b")  # one question of a third person, behind 44 others
        pages = [api.call("GET", p, cookie=ck["eng_b"]) for _ in range(15) for p in ("/api/groups", f"/api/devices?group_id={world['b']}", "/api/health")]
        write = api.call("POST", f"/api/notes?group_id={world['b']}", {"title": "written under load"}, ck["eng_b"])
        ai_health = ai_.call("GET", "/api/health")
        u, status, waited, _ = single.result()
        results = [f.result() for f in flood]
    worst = max(t for _, t, _, _ in pages)
    print(f"\nMEASURED idle {idle * 1000:.0f} ms, worst page with 45 questions {worst * 1000:.0f} ms, single question of a third person {waited:.1f} s (model needs {Slow.seconds} s for each)")
    assert all(s == 200 for s, *_ in pages) and worst < 1.5 and write[0] == 201 and ai_health[0] == 200 and ai_health[1] < 1.5
    assert status == 200 and waited < Slow.seconds * 3 + 2  # after the running one, and at most one other person
    codes = [s for _, s, _, _ in results]
    assert codes.count(200) == 6 and codes.count(429) == 38 and all(b"already waiting" in d for _, s, _, d in results if s == 429)


def test_searches_do_not_appear_in_the_process_log(split, world):
    """Found on the installed server: the access log of uvicorn had been switched on again and showed every search word."""
    api, _ = split
    ck = api.call("POST", "/api/auth/login", {"username": "eng_a", "password": PASSWORD})[2].split(";")[0]
    assert api.call("GET", f"/api/information?group_id={world['a']}&q={A}", cookie=ck)[0] == 200
    api.p.terminate()
    log = api.p.communicate(timeout=20)[0].decode()
    assert "Application startup complete" in log and A not in log and "GET /api" not in log


def test_each_process_serves_only_its_paths_and_survives_the_other(split, world):
    api, ai_ = split
    ck = api.call("POST", "/api/auth/login", {"username": "eng_a", "password": PASSWORD})[2].split(";")[0]
    assert api.call("POST", f"/api/assistant/ask?group_id={world['a']}", {"question": "hello"}, ck)[0] == 421
    assert ai_.call("GET", "/api/groups", cookie=ck)[0] == 421
    assert ai_.call("POST", f"/api/assistant/ask?group_id={world['a']}", {"question": "Remember that x is y"}, ck)[0] == 200
    assert ai_.call("POST", f"/api/assistant/ask?group_id={world['a']}", {"question": "hello"})[0] == 401  # it checks the session itself
    assert ai_.call("POST", f"/api/assistant/ask?group_id={world['b']}", {"question": "hello"}, ck)[0] == 404  # and the network
    ai_.p.kill()
    ai_.p.wait()
    assert api.call("GET", f"/api/notes?group_id={world['a']}", cookie=ck)[0] == 200


def test_monitoring_runs_while_the_ai_is_full(lab, monkeypatch):
    from app.core import aiqueue
    from app.monitoring import worker
    gate = threading.Event()

    def hold(u):
        with aiqueue.model.turn(u):
            gate.wait(30)
    ts = [threading.Thread(target=hold, args=(u,)) for u in range(1000, 1024)]
    [t.start() for t in ts]
    try:
        s = time.monotonic()
        worker.cycle(1)
        took = time.monotonic() - s
        c, _, devs, _ = lab
        assert took < 20 and c.get(f"/api/devices/{devs['MikroTik-1']}").json()["status"] == "HEALTHY"
    finally:
        gate.set()
        [t.join() for t in ts]


# ================================================================ stored data of older versions
def seed(c):
    """What version 1.3.0 would have stored."""
    did = c.post(f"/api/documents?group_id={c.gid}", files={"file": ("old.txt", CONFIG.encode())}).json()["id"]
    c.post(f"/api/documents?group_id={c.gid}", files={"file": ("clean.txt", b"nothing special")})
    nid = c.post(f"/api/notes?group_id={c.gid}", json={"title": "Router", "body": f"Shop. password: {A}\nسلام", "custom": {"Router password": B, "Rack": "B4"}}).json()["id"]
    c.post(f"/api/notes?group_id={c.gid}", json={"title": "Harmless", "body": "VLAN 100"})
    iid = c.post(f"/api/incidents?group_id={c.gid}", json={"title": "Outage", "description": f"used login admin password {C}"}).json()["id"]
    with system_session() as db:
        db.execute(update(Document).where(Document.id == did).values(text_content=CONFIG))
        s = VoiceSession(group_id=c.gid, source="voice", audio_path="/data/audio/x.audio")
        k = Conversation(group_id=c.gid, title=f"my password is {D}")
        db.add_all([s, k])
        db.flush()
        db.add_all([VoiceTranscription(group_id=c.gid, session_id=s.id, raw_text="The password is canary five five. Go home.", corrected_text="", extraction={"draft": {"notes": f"password: {D}"}}),
                    ConversationMessage(group_id=c.gid, conversation_id=k.id, role="user", content=f"my password is {D}"),
                    AuditLog(username="x", action="update", object_type="notes", detail={"changes": {"body": {"old": f"password: {D}", "new": "x"}}})])
        db.commit()
    return did, nid, iid


def owner_run(apply, tmp):
    with create_engine(get_settings().owner_db_url).begin() as k:
        return run(k, apply, str(tmp))


def test_cleaning_of_stored_data(c, tmp_path):
    did, nid, iid = seed(c)
    before, stamp = everything(), {n["id"]: n["updated_at"] for n in notes(c)}
    assert all(x in before for x in (A, B, C, D)) and "canary five" in before
    r = owner_run(False, tmp_path)
    assert everything() == before and not r["applied"]  # a report changes nothing
    assert not [x for x in (A, B, C, D, "canary") if x in json.dumps(r)]  # and shows no secret
    assert r["found"] == {"documents.text_content": 1, "voice_transcriptions.raw_text": 1, "voice_transcriptions.extraction": 1, "conversations.title": 1, "conversation_messages.content": 1, "audit_logs.detail": 1,
                          "notes.body": 1, "incidents.description": 1, "notes.custom": 1}
    assert r["files_with_secrets"] == [{"id": did, "network": c.gid, "secrets": 3}] and r["recordings"] == [str(tmp_path / "x.audio")]
    r = owner_run(True, tmp_path)
    after = everything()
    assert r["applied"] and r["moved_to_secrets"] == 3 and not [x for x in (A, B, C, D, "canary") if x in after]
    n = next(x for x in notes(c) if x["id"] == nid)
    assert n["body"] == "Shop. password: [removed]\nسلام" and n["custom"] == {"Router password": "[removed]", "Rack": "B4"} and n["title"] == "Router"
    assert {x["id"]: x["updated_at"] for x in notes(c)} == stamp
    with system_session() as db:  # nothing is lost: the complete original is in the encrypted store of the same account
        kept = {s.name: (decrypt(s.secret_enc), s.group_id, s.tenant_id) for s in db.scalars(select(Secret))}
        assert kept[f"Original text: notes {nid}, body"] == (f"Shop. password: {A}\nسلام", c.gid, c.tid)
        assert json.loads(kept[f"Original text: notes {nid}, custom"][0]) == {"Router password": B, "Rack": "B4"} and C in kept[f"Original text: incidents {iid}, description"][0]
        assert db.scalar(select(Document.content).where(Document.id == did)) == CONFIG.encode()
        assert db.scalar(select(VoiceSession.audio_path)) is None
        assert db.scalar(select(func.count()).select_from(AuditLog).where(AuditLog.action == "secrets_redacted")) == 1
    second = owner_run(True, tmp_path)
    assert second["found"] == {} and second["moved_to_secrets"] == 0 and everything() == after  # safe to run again


def test_cleaning_gives_up_completely_if_data_would_be_lost(c, tmp_path, monkeypatch):
    from app.services import redact_stored
    seed(c)
    before, real, calls = everything(), redact_stored._counts, []

    def fewer(k):
        calls.append(1)
        return {**real(k), **({"notes": 0} if len(calls) > 1 else {})}
    monkeypatch.setattr(redact_stored, "_counts", fewer)
    with pytest.raises(RuntimeError, match="nothing was changed"):
        owner_run(True, tmp_path)
    assert everything() == before


def test_command_prints_no_secret_and_deletes_the_recording(c, tmp_path):
    seed(c)
    (tmp_path / "x.audio").write_bytes(b"sound")
    env = {**os.environ, "AUDIO_DIR": str(tmp_path)}
    for arg, there in ([], True), (["--apply"], False):
        r = subprocess.run([sys.executable, "-m", "app.cli", "redact-secrets", *arg], cwd=Path(__file__).parents[1], env=env, capture_output=True, text=True, check=True)
        assert not [x for x in (A, B, C, D, "canary") if x in r.stdout + r.stderr] and (tmp_path / "x.audio").exists() is there
    r = subprocess.run([sys.executable, "-m", "app.cli", "redact-secrets"], cwd=Path(__file__).parents[1], env={**env, "DB_OWNER_PASSWORD": ""}, capture_output=True, text=True)
    assert r.returncode == 2 and "database owner" in r.stderr


