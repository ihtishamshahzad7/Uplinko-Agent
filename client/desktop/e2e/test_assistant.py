"""Acceptance tests A to G of the assistant and the update button, in the real program against the real server, beginning with an empty installation.
Real: program, server, PostgreSQL with its row policies, TLS, decoding of the recording, download and checksum of the update.
SIMULATED: the three routers, the words that the speech model hears, the releases page (a local HTTPS server) and the start of the Windows installer.
Run with E2E_TEST=test_assistant.py e2e/run.sh. Writes evidence.txt and screenshots into the work folder."""
import hashlib
import json
import os
import ssl
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
from test_acceptance import ADD, COLLECT, note, sql, tell
from test_app import PINS, SESSIONS, URL, WORK, App, Server, http

A = "Create a group called KT | MSG009 | TP Support, location Sargodha, Pakistan."
GROUPS = ("SELECT g.name, g.code, g.description, l.address AS location, n.name AS network, g.source, g.source_ref, to_char(g.created_at,'HH24:MI:SS') AS created "
          "FROM device_groups g LEFT JOIN locations l ON l.id=g.location_id JOIN groups n ON n.id=g.group_id ORDER BY g.id")
NEW = "9.1.0"


def releases():
    """A releases page like the one of GitHub, with a complete version, on an address of its own."""
    name, data = f"UplinkoAgentClient-{NEW}-x64-setup.exe", b"MZ simulated installer " * 40_000
    files = {"/releases": json.dumps([{"tag_name": f"client-v{NEW}", "body": "# What is new\n- Everything", "published_at": "2026-12-28T10:00:00Z", "assets": [{"name": name}, {"name": "SHA256SUMS.txt"}]}]).encode(),
             f"/download/client-v{NEW}/SHA256SUMS.txt": f"{hashlib.sha256(data).hexdigest()}  {name}\n".encode(), f"/download/client-v{NEW}/{name}": data}

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            b = files.get(self.path)
            self.send_response(200 if b else 404)
            self.send_header("Content-Length", str(len(b or b"")))
            self.end_headers()
            self.wfile.write(b or b"")
    s = ThreadingHTTPServer(("127.0.0.1", 0), H)
    c = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    c.load_cert_chain(WORK / "cert.pem", WORK / "key.pem")
    s.socket = c.wrap_socket(s.socket, server_side=True)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    (WORK / "releases").write_text(f"https://127.0.0.1:{s.server_port}|{PINS.read_text().strip()}")
    return files, name


@pytest.fixture(scope="module")
def srv():
    for f in ("evidence.txt", "stop-R1", "releases", "update-started"):
        (WORK / f).unlink(missing_ok=True)
    s = Server()
    s.start("--empty")
    yield s
    s.stop()


@pytest.fixture(scope="module")
def app(srv):
    a = App()
    a.open()
    a.sees("Connect to your server")
    a.fill("Server address", URL)
    a.click("Test connection")
    a.sees("Is this your server?")
    a.find("//label[contains(.,'I compared the fingerprint')]/input").click()
    a.click("Trust this certificate")
    sign_in(a, "root", "correct-horse-battery")
    yield a
    a.close()


def sign_in(a, user, password):
    a.sees("Sign in with the account")
    a.fill("Username", user)
    a.fill("Password", password)
    a.click("Sign in")
    a.field("Instruction")


def test_0_conversation(app):
    """Without a model the reason is said. With UPLINKO_REAL_LLM (a server with the OpenAI format) a real model answers."""
    app.sees("What you can write")
    t = tell(app, "hi", "chat-1-no-model")
    assert t["status"] == "failed" and "is not running or cannot be reached" in t["answer"] and "For example" not in t["answer"] and t["group"] == ""
    app.sees("The AI service on the server is not running")
    if llm := os.environ.get("UPLINKO_REAL_LLM"):
        http("root", "PUT", "/system/ai", {"models": [{"provider": "openai", "url": llm, "model": "SmolLM2-135M"}], "embedding": ""})
        for n, words in enumerate(("hi", "Good morning, how are you?"), 2):
            t = tell(app, words, f"chat-{n}-real-model")
            note(f"Real model, request and answer: {words}", {"answer": t["answer"], "requests": t["result"]["ai"], "status": t["status"]})
            assert t["status"] == "answered" and t["result"]["ai"][0]["tokens_out"] > 0 and "For example" not in t["answer"]
        assert "Completed" not in app.text()
        http("root", "PUT", "/system/ai", {"models": [], "embedding": ""})
        time.sleep(16)  # the running server keeps the settings for 15 seconds
    assert "(0 rows)" in sql("SELECT id, name FROM groups")   # talk creates no network
    sql("SELECT id, status, kind, group_id, left(answer, 80) AS answer FROM agent_tasks ORDER BY id")


def test_a_group_from_one_instruction(app):
    assert "empty and ready" in tell(app, "Create a new network called Core Network")["answer"]
    t = tell(app, A, "assistant-a-group")
    assert t["status"] == "completed" and "Created group KT" in t["answer"] and "Code: MSG009" in t["answer"]
    d = sql(GROUPS)
    assert "(1 row)" in d and all(x in d for x in ("KT", "MSG009", "TP Support", "Sargodha, Pakistan", "Core Network"))
    assert "(0 rows)" in sql("SELECT id, title FROM notes")


def test_b_preference(app):
    t = tell(app, "Remember that I prefer reports with clear explanations and practical results.")
    assert "personal memory" in t["answer"]
    d = sql("SELECT scope, category, private, body FROM notes ORDER BY id")
    assert "personal" in d and "preference" in d and "(1 row)" in d


def test_c_collect_and_d_devices(app):
    t = tell(app, f"{ADD}. Put them into group KT.", seconds=90)
    assert "belong to the group KT (MSG009)" in t["answer"]
    t = tell(app, COLLECT, "assistant-c-collected", 90)
    assert "3 of 3 devices were read now" in t["answer"] and "OLT-Gujrat" in t["answer"]
    a = tell(app, "Show me all devices in my Core Network.", "assistant-d-devices")["answer"]
    assert "Devices in Core Network: 4" in a and "OLT-Gujrat: Huawei OLT" in a and "UNKNOWN" in a
    a = tell(app, "Show me all devices in group KT")["answer"]
    assert "Devices: 3" in a and "OLT-Gujrat" not in a
    sql("SELECT d.name, g.name AS device_group, l.name AS site, d.status, d.verification_state FROM network_devices d LEFT JOIN device_groups g ON g.id=d.device_group_id LEFT JOIN locations l ON l.id=d.location_id ORDER BY d.name")


def test_e_the_same_by_voice(app):
    sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "server"))
    from tests.test_voice import sound
    sql("DELETE FROM device_groups WHERE code='MSG009'")
    f = WORK / "voice-note.webm"
    f.write_bytes(sound("webm", "libopus", live=True))
    app.files("File for the agent", f)
    app.until(lambda: "MSG 009" in app.field("Instruction").get_property("value"), "the heard words", 30)
    app.sees("Check names and numbers")
    app.shot("assistant-e-heard")
    n = len(http("root", "GET", "/agent/tasks?limit=100"))
    app.click("Send")
    app.until(lambda: len(http("root", "GET", "/agent/tasks?limit=100")) > n and http("root", "GET", "/agent/tasks")[0]["finished_at"], "result")
    t = http("root", "GET", "/agent/tasks")[0]
    note("API /agent/tasks (spoken)", {k: t[k] for k in ("instruction", "source", "status", "plan", "answer")})
    assert t["source"] == "voice" and "Created group KT" in t["answer"]
    d = sql(GROUPS)
    assert "(1 row)" in d and all(x in d for x in ("MSG009", "TP Support", "Sargodha, Pakistan"))
    app.sees("Created group KT")


def test_f_after_a_restart_nothing_is_lost_or_doubled(app, srv):
    app.close()
    srv.stop()                       # the server as well, without a warning
    srv.start("--empty", "--keep")
    SESSIONS.clear()
    app.open()
    app.sees("Create a group called KT | MSG009", 40)
    assert "clear explanations and practical results" in tell(app, "What kind of reports do I prefer?", "assistant-f-after-restart")["answer"]
    assert "Already stored, no second one made" in tell(app, A)["answer"]
    assert "(1 row)" in sql(GROUPS)
    assert "count" in (d := sql("SELECT count(*), count(DISTINCT name) AS names FROM network_devices")) and d.split("\n")[2].split("|")[0].strip() == d.split("\n")[2].split("|")[1].strip()


def test_questions_context_and_reasoning(app):
    t = tell(app, "Add the new switch to that site")
    assert t["status"] == "completed" and "SW-1 now belongs to the site Sargodha" in t["answer"], t["answer"]
    t = tell(app, "Organize the holiday thing for the guys", "assistant-asks")
    assert "I am not sure" in t["answer"] and t["result"]["choices"] == ["Save it as a note"]
    (WORK / "stop-R1").touch()
    g = http("root", "GET", "/groups")[0]["id"]
    http("root", "PUT", f"/monitoring/config?group_id={g}", {"poll_interval_seconds": 15, "retries": 0, "timeout_seconds": 2, "down_after_failures": 2})
    app.sees("Core-R1 does not answer", 90)
    a = tell(app, "Why is Core-R1 down and what should I check first?", "assistant-why")["answer"]
    assert "login" not in a.split("What I know")[0] and "What to do next:" in a and "Backup: Core-R2" in a and "SW-1" in a


def test_g_another_person_sees_neither_memory_nor_network(app):
    http("root", "POST", "/groups", {"name": "Second Company"})
    other = http("root", "GET", "/groups")[-1]
    http("root", "POST", "/users", {"username": "ali", "role": "engineer", "group_ids": [other["id"]], "password": "Ali-password-123"})
    http("root", "POST", "/users", {"username": "sara", "role": "engineer", "group_ids": [next(g["id"] for g in http("root", "GET", "/groups") if g["name"] == "Core Network")], "password": "Sara-password-123"})
    for user, pw, sees in (("ali", "Ali-password-123", False), ("sara", "Sara-password-123", True)):
        app.click("Sign out")
        sign_in_new(app, user, pw)
        for q, secret in (("What kind of reports do I prefer?", "clear explanations"), ("Show group KT", "MSG009")):
            app.fill("Instruction", q)
            app.click("Send")
            app.until(lambda w=q: w in (last := app.d.execute_script("return [...document.querySelectorAll('ol[aria-label=Conversation]>li')].at(-1).innerText")) and "Source:" in last, "answer")
            body = app.text()
            assert ("Code: MSG009" in body) == sees if secret == "MSG009" else secret not in body, body[-800:]  # noqa: S105
        app.shot(f"assistant-g-{user}")
    note("SQL as the application, for the user sara (row policies)", "see tests/test_assistant.py::test_b_preference_is_personal_kept_and_used")
    app.click("Sign out")
    sign_in(app, "root", "correct-horse-battery")


def sign_in_new(app, user, pw):
    app.sees("Sign in with the account")
    app.fill("Username", user)
    app.fill("Password", pw)
    app.click("Sign in")
    app.until(lambda: "first sign-in" in app.text() or "New password" in app.text() or app.d.find_elements("xpath", "//*[@aria-label='Instruction']"), "next page")
    if "New password" in app.text():
        app.fill("Current password", pw)
        app.fill("New password", pw + "x")
        app.fill("New password again", pw + "x")
        app.find("//form//button[@type='submit']").click()
    app.field("Instruction")


def test_the_update_button_loads_checks_and_starts_the_installer(app):
    files, name = releases()
    good = files[f"/download/client-v{NEW}/{name}"]
    app.nav("Settings")
    app.click("Look for a new version")
    app.sees(f"Version {NEW} is on GitHub")
    app.shot("update-1-available")
    files[f"/download/client-v{NEW}/{name}"] = good + b"changed on the way"
    app.click("Update now")
    app.sees("does not have the checksum of the release")
    assert not (WORK / "update-started").exists()
    files[f"/download/client-v{NEW}/{name}"] = good
    app.click("Update now")
    f = app_file()
    note("Update", f"loaded {f.name}, {f.stat().st_size} bytes, SHA-256 {hashlib.sha256(f.read_bytes()).hexdigest()}; checksum of the release is the same; the program closed itself")
    assert f.name == name and f.read_bytes() == good


def app_file():
    end = time.time() + 30
    while time.time() < end:
        if (WORK / "update-started").exists():
            return Path((WORK / "update-started").read_text())
        time.sleep(0.2)
    raise AssertionError("the installer was not started")


