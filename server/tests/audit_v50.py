"""Phase 0 audit against Engineering Specification V50. This is not a test of correctness: each probe asks the CURRENT code to do what V50
demands and prints what really happens. Run:  pytest tests/audit_v50.py -s     Devices, AI and speech are SIMULATED."""
import json
import re
import threading

import pytest
from sqlalchemy import create_engine, select, text

from app.core.config import get_settings
from app.core.redact import redact
from app.database.session import system_session
from app.models import Alert, Document, Reminder, ReminderNotification, VoiceTranscription
from app.monitoring.correlate import device_state
from app.services.reminders import process
from app.transmission import service

from .conftest import draft
from .mocks import MockOllama
from .test_tenants import account, sign_in


def show(ref, what, result):
    print(f"\nPROBE {ref} | {what} | {result}")


@pytest.fixture
def root(login):
    return login("root")


@pytest.fixture
def c(root):
    return account(root, "Fiber Zone Ltd", "fiberzone")


def second_user(root, c):
    r = root.post(f"/api/tenants/{c.tid}/logins", json={"username": "colleague"}).json()
    x, _ = sign_in("colleague", r["password"])
    x.post("/api/auth/password", json={"current": r["password"], "new": "my-own-password-2"})
    return x


def ai(monkeypatch, *msgs):
    m = MockOllama(*msgs)
    monkeypatch.setattr(get_settings(), "ollama_url", m.url)
    return m


def test_personal_scope(root, c):
    c.post(f"/api/notes?group_id={c.gid}", json={"title": "PRIVATE salary note"})
    x = second_user(root, c)
    show("3/14/A", "colleague in the same organization reads my note", [n["title"] for n in x.get(f"/api/notes?group_id={c.gid}").json()])
    show("14", "server administrator reads a client user's note", [n["title"] for n in root.get(f"/api/notes?group_id={c.gid}").json()])
    show("14", "roles inside a client account", {"first": c.get("/api/auth/me").json()["role"], "second": x.get("/api/auth/me").json()["role"]})


def test_remember_by_chat(c, monkeypatch):
    m = ai(monkeypatch, {"content": "", "tool_calls": [{"function": {"name": "save_memory", "arguments": {"text": "router is in rack B4"}}}]}, {"content": "I saved it."})
    r = c.post(f"/api/assistant/ask?group_id={c.gid}", json={"question": "Remember that the spare router is in rack B4"}).json()
    names = [t["function"]["name"] for t in m.requests[0]["tools"]] if m.requests else []  # since 1.3.1 the server saves without asking the model
    show("4/A", "chat 'Remember that...'", {"notes stored": len(c.get(f"/api/notes?group_id={c.gid}").json()), "tools that write": [n for n in names if re.search("save|create|add|remember", n)], "tools": len(names), "answer shown to user": r["answer"]})


def test_false_claim_and_unknown(c, monkeypatch):
    ai(monkeypatch, {"content": "Core-9 is connected to Switch 5 port 3."})
    r = c.post(f"/api/assistant/ask?group_id={c.gid}", json={"question": "Where is Core-9 connected?"}).json()
    show("5/L", "model invents a fact without any lookup", {"answer passed through": r["answer"], "grounded flag": r["grounded"]})


def test_ai_down(c):
    r = c.post(f"/api/assistant/ask?group_id={c.gid}", json={"question": "Remember my note about rack B4"})
    show("16", "AI service down: is the input kept as pending?", {"status": r.status_code, "chats kept": len(c.get(f"/api/conversations?group_id={c.gid}").json())})


def test_link_conflict(login, world):
    a, g = login("eng_a"), world["a"]

    def tx(client, *hops):
        return a.post(f"/api/transmissions?group_id={g}&allow_incomplete=true", json=draft(client=client, primary={"vlan": 5, "hops": [dict(zip(("device", "ingress", "egress"), h, strict=True)) for h in hops]}, backup={"hops": []}))
    one = tx("Fiber", ("Fiber Zone OLT", "", "GE1"), ("Switch 38", "SFP+ 3", ""))
    two = tx("Other", ("Fiber Zone OLT", "", "GE1"), ("Core 7", "SFP+ 9", ""))
    show("4.2/K", "same OLT port GE1 to a second destination", {"first": one.status_code, "second": two.status_code, "asked": two.status_code != 201})
    links = [(e["source"], e["target"], e["evidence"]) for e in a.get(f"/api/topology?group_id={g}").json()["edges"]]
    show("7", "both destinations are drawn at the same time", len(links))
    three = tx("Fiber", ("Fiber Zone OLT", "", "GE2"), ("Switch 38", "SFP+ 3", ""))
    old = [x for x in a.get(f"/api/audit?group_id={g}&object_type=transmissions").json() if x["action"] == "update"]
    show("3/K", "old version after a change", {"saved": three.status_code, "old value only in the change history": bool(old and old[0]["detail"]["before"])})


def test_names_and_ports():
    show("4.2", "'SW-38' for a stored 'Switch 38'", service._match("SW-38", service._index(["Switch 38"])))
    show("4.2", "GE1 and SFP+ 1 are kept apart", service._ifname("GE1") != service._ifname("SFP+ 1"))
    show("4.2", "'GE1' and 'GigabitEthernet1' on Cisco", (service._ifname("GE1"), service._ifname("GigabitEthernet1")))


def test_vlan_and_address_model(login, world):
    a, g = login("eng_a"), world["a"]
    s = [a.post(f"/api/locations?group_id={g}", json={"name": n}).json()["id"] for n in ("S1", "S2")]
    r = [a.post(f"/api/lans?group_id={g}", json={"cidr": "192.168.1.0/24", "location_id": i}).status_code for i in s]
    show("7", "same private subnet at two sites of one network", r)
    d = a.post(f"/api/devices?group_id={g}", json={"name": "SW"}).json()["id"]
    show("7/D", "VLAN on a port with tagged/untagged", a.put(f"/api/devices/{d}/interfaces", json={"name": "p1", "vlans": [100], "tagged": [100]}).status_code)


def test_secrets(c, monkeypatch):
    for s in ("password: Hunter22", "password is Hunter22", "my pass Hunter22", "snmp-server community Hunter22 RO", "enable secret 5 Hunter22", "set password=Hunter22"):
        show("8", f"redaction of '{s}'", "removed" if "Hunter22" not in redact(s) else "NOT removed")
    from app.voice_engine import engine
    monkeypatch.setattr(engine, "transcribe", lambda d, v=None: {"text": "the password is Hunter22", "language": "en", "probability": 1.0, "model": "x", "duration": 1})
    r = c.post(f"/api/voice/transcribe?group_id={c.gid}", files={"file": ("a.webm", b"x")}).json()
    with system_session() as db:
        raw = db.scalar(select(VoiceTranscription.raw_text))
    show("8", "spoken password", {"stored in the database": "Hunter22" in raw, "returned to the client": "Hunter22" in r["text"], "warning": r.get("warning")})
    c.post(f"/api/documents?group_id={c.gid}", files={"file": ("sw.txt", b"rack 9\nsnmp-server community Hunter22 RO\npassword: Hunter33")})
    with system_session() as db:
        t = db.scalar(select(Document.text_content))
    hit = json.dumps(c.get(f"/api/information?group_id={c.gid}&q=rack").json())
    m = ai(monkeypatch, {"content": "", "tool_calls": [{"function": {"name": "search_information", "arguments": {"query": "rack"}}}]}, {"content": "ok"})
    c.post(f"/api/assistant/ask?group_id={c.gid}", json={"question": "what is in rack 9?"})
    show("1/8/E", "document with a community and a password", {k: [x for x in ("Hunter22", "Hunter33") if x in v] for k, v in (("search index", t), ("search result", hit), ("AI prompt", json.dumps(m.requests)))})
    r = c.post(f"/api/assistant/ask?group_id={c.gid}", json={"question": "my router password is Hunter22"})
    show("8", "password typed in chat: is the user warned?", r.json().get("secret_removed"))


def test_document_delete(c):
    c.post(f"/api/onboarding/save?group_id={c.gid}", json={"source": "plan.pdf", "devices": [{"name": "FROM-PDF"}]})
    did = c.post(f"/api/documents?group_id={c.gid}", files={"file": ("plan.pdf.txt", b"FROM-PDF")}).json()["id"]
    c.delete(f"/api/documents/{did}")
    d = c.get(f"/api/devices?group_id={c.gid}").json()[0]
    show("6", "facts of a deleted document", {"still there": d["name"], "flagged": d["verification_state"], "source": d["source_ref"], "page or cell": None})


def test_reminder(c):
    from datetime import timedelta

    from app.models import now
    r = c.post(f"/api/reminders?group_id={c.gid}", json={"title": "x", "due_at": "2026-01-01T09:00:00"})
    show("6", "reminder without a time zone", (r.status_code, "Karachi default" if r.status_code == 201 else "refused"))
    rid = c.post(f"/api/reminders?group_id={c.gid}", json={"title": "late one", "due_at": (now() - timedelta(hours=5)).isoformat()}).json()["id"]
    with system_session() as db:
        process(db)
        process(db)
        n = list(db.scalars(select(ReminderNotification.text)))
        cols = [k for k in Reminder.__table__.columns.keys() if "zone" in k or "deliver" in k]
    show("6", "missed reminder", {"id": rid, "notifications": n, "marked late": any("late" in x.replace("late one", "") for x in n), "zone/delivery columns": cols})


def test_sessions(root, c):
    x, _ = sign_in("fiberzone")
    paths = [p for p in __import__("app.main", fromlist=["app"]).app.openapi()["paths"]]
    show("14/2.5", "session list or revocation endpoints", [p for p in paths if "session" in p])
    show("14", "two-step verification endpoints", [p for p in paths if re.search("mfa|totp|2fa|verify", p)])
    show("2", "API version in the path", any(re.match(r"/api/v\d", p) for p in paths))
    show("12/11/10", "plans, download events, silence, delivery channels", {k: [p for p in paths if re.search(k, p)] for k in ("plan|approv|operation", "download-event|flow", "silence|escalat", "channel|deliver")})
    lid = c.uid
    root.post(f"/api/tenants/{c.tid}/logins/{lid}/active?active=false")
    a = c.get("/api/auth/me").status_code
    root.post(f"/api/tenants/{c.tid}/logins/{lid}/active?active=true")
    show("14", "blocking a sign-in ends its open sessions / after unblocking the old session", (a, c.get("/api/auth/me").status_code))


def test_monitoring_rules():
    s = [device_state(False, n, 3, None, "timeout", False)[0] for n in (1, 2, 3)]
    show("10", "failures 1,2,3 / then one success", (s, device_state(True, 0, 3, None, "")[0]))
    show("10", "management fails but ping answers", device_state(False, 5, 3, None, "timeout", True))


def test_upstream_failure(lab):
    from app.monitoring import worker
    c, _, devs, r = lab
    worker.cycle(1)
    for m in r.values():
        m.close()
    for _ in range(4):
        worker.cycle(1)
    with system_session() as db:
        a = [(x.event_type, x.target_name) for x in db.scalars(select(Alert).where(Alert.recovered_at.is_(None)))]
        d = Alert.__table__.columns.keys()
    show("10/M", "everything unreachable at once (like a failure of the server's own line)", {"open alerts": len(a), "alerts": a, "root/parent column": [k for k in d if "root" in k or "parent" in k]})


def test_database_rights(schema):
    app = create_engine(get_settings().app_db_url)
    with app.connect() as k:
        role = k.execute(text("select rolsuper, rolbypassrls from pg_roles where rolname=current_user")).one()
        for q in ("update audit_logs set action='x'", "delete from audit_logs"):
            try:
                k.execute(text(q))
                res = "ALLOWED"
            except Exception as e:
                res = type(e.orig).__name__
            k.rollback()
            show("14", q, res)
        show("14", "application role: superuser, bypasses RLS", tuple(role))
        ext = [r[0] for r in k.execute(text("select extname from pg_extension"))]
        miss = [r[0] for r in k.execute(text("select relname from pg_class where relkind='r' and relnamespace='public'::regnamespace and not relrowsecurity"))]
    show("5", "database extensions (semantic index needs one)", ext)
    show("14", "tables without row-level security", miss)


def test_two_clients_at_once(root, c, monkeypatch):
    b = account(root, "Masjid Trust", "masjid")
    ai(monkeypatch, *[{"content": "ok"}] * 20)
    out = []

    def work(k, name):
        for i in range(5):
            k.post(f"/api/notes?group_id={k.gid}", json={"title": f"{name}-{i}"})
            out.append((name, k.post(f"/api/assistant/ask?group_id={k.gid}", json={"question": f"hello {name}"}).status_code, {n["title"].split("-")[0] for n in k.get(f"/api/notes?group_id={k.gid}").json()}))
    ts = [threading.Thread(target=work, args=a) for a in ((c, "A"), (b, "B"))]
    [t.start() for t in ts], [t.join() for t in ts]
    show("ARCH 4-6", "two accounts, simultaneous chat and saving", {"all answered": all(s == 200 for _, s, _ in out), "mixed records": any(names - {n} for n, _, names in out)})
    c.post("/api/auth/logout")
    show("ARCH 8", "one logs out, the other continues", (c.get("/api/auth/me").status_code, b.get("/api/auth/me").status_code))
