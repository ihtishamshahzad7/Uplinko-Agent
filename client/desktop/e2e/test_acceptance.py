"""The acceptance test of the agent, in the real program against the real server, beginning with an empty installation (serve.py --empty).
Real: program, server, PostgreSQL, TLS, schedule, monitoring, alerts. SIMULATED: the three routers and the AI model.
Run with E2E_TEST=test_acceptance.py e2e/run.sh. Writes evidence.txt and screenshots into the work folder."""
import json
import re
import time

import pytest
from test_app import PINS, URL, WORK, App, Server, http

SECRET = "Canary-Rtr-77x"
ADD = f"Add MikroTik router Core-R1 at 127.0.9.1, API user monitor password {SECRET}, and MikroTik switch SW-1 at 127.0.9.2, API user monitor password {SECRET}. Add MikroTik router Core-R2 at 127.0.9.3, API user monitor password {SECRET}. Backup of Core-R1 is Core-R2"
COLLECT = "Collect and organize all available information about my Core Network, including routers, switches, OLTs, interfaces, IP addresses, traffic statistics, connections and related network information."


def note(title, x):
    with (WORK / "evidence.txt").open("a") as f:
        f.write(f"\n=== {title}\n{x if isinstance(x, str) else json.dumps(x, indent=1, default=str)}\n")


def sql(q):
    import os
    import subprocess
    r = subprocess.run(["psql", "-h", "127.0.0.1", "-U", "uplinko_owner", "-d", os.environ.get("TEST_DB_NAME", "uplinko_e2e"), "-c", q], capture_output=True, text=True, check=True, env={**os.environ, "PGPASSWORD": os.environ.get("TEST_DB_OWNER_PASSWORD", "o")})
    note(f"SQL: {q}", r.stdout)
    return r.stdout


@pytest.fixture(scope="module")
def app():
    for f in ("evidence.txt", "stop-R1"):
        (WORK / f).unlink(missing_ok=True)
    s, a = Server(), App()
    s.start("--empty")
    a.open()
    yield a
    a.close()
    s.stop()


def newest():
    """The newest exchange: of the task, if the message became one, otherwise of the message itself."""
    x = http("root", "GET", "/agent/messages?limit=1")[0]
    if x["status"] == "answering" or x["task"] and not x["task"]["finished_at"]:
        return None
    return x["task"] or {**x, "group": "", "steps": [], "plan": []}


def tell(app, words, shot=None, seconds=60):
    n = len(http("root", "GET", "/agent/messages?limit=100"))
    app.fill("Instruction", words)
    app.click("Send")
    app.until(lambda: len(http("root", "GET", "/agent/messages?limit=100")) > n, "stored message")
    t = app.until(newest, "result", seconds)
    first = re.sub(r"\[\[.*", "", t["answer"].splitlines()[0])[:60]
    app.sees(first)
    time.sleep(0.5)
    # The end of the newest answer is not hidden behind the input.
    assert app.d.execute_script("const a=[...document.querySelectorAll('ol[aria-label=Conversation]>li')].at(-1).getBoundingClientRect(), f=document.querySelector('form').getBoundingClientRect(); return a.bottom <= f.top + 1"), "answer hidden"
    if shot:
        app.shot(shot)
    note(f"API /agent/messages: {re.sub(SECRET, '(password)', words)}", {k: t[k] for k in ("status", "kind", "group", "steps", "answer")})
    return t


def test_0_first_screen_of_an_empty_installation(app):
    app.sees("Connect to your server")
    app.fill("Server address", URL)
    app.click("Test connection")
    app.sees("Is this your server?")
    assert app.field("Certificate fingerprint").text.replace("\n", "") == PINS.read_text()
    app.find("//label[contains(.,'I compared the fingerprint')]/input").click()
    app.click("Trust this certificate")
    app.sees("Sign in with the account")
    app.fill("Username", "root")
    app.fill("Password", "correct-horse-battery")
    app.click("Sign in")
    app.field("Instruction")
    app.sees("What you can write")
    app.shot("acceptance-0-first-screen")
    t = tell(app, COLLECT)
    assert t["group"] == "Core Network" and "no devices yet" in t["answer"]
    app.until(lambda: "Core Network" in app.find("//aside//select").text, "the new network in the list")
    tell(app, ADD, "acceptance-1-devices-given")
    assert SECRET not in app.text()


def test_1_to_5_one_instruction_checks_collects_and_stores(app):
    t = tell(app, COLLECT, "acceptance-2-collected")
    s = {x["text"]: x["detail"] for x in t["steps"]}
    assert s["Checking what is already stored"].startswith("3 devices, 9 interfaces") and s["Finding what is missing"] == "3 devices can be read, 0 cannot" and s["Reading 3 devices"] == "3 of 3 read"
    assert "OLT-Gujrat: access method and login" in t["answer"]
    d = sql("SELECT name, vendor, device_type, mgmt_address, source, source_ref, verification_state, to_char(last_verified_at,'HH24:MI:SS') AS verified, status FROM network_devices ORDER BY id")
    assert "OLT-Gujrat" in d and "neighbor" in d and d.count("VERIFIED") >= 4
    i = sql("SELECT d.name AS device, i.name, i.oper_up, i.rx_bps, i.tx_bps, i.source, i.verification_state, to_char(i.last_verified_at,'HH24:MI:SS') AS verified FROM device_interfaces i JOIN network_devices d ON d.id=i.device_id ORDER BY 1,2")
    assert "(9 rows)" in i
    assert "(3 rows)" in sql("SELECT d.name AS device, a.interface_name, a.address, a.source, a.verification_state FROM ip_addresses a JOIN network_devices d ON d.id=a.device_id ORDER BY 1")
    assert "(3 rows)" in sql("SELECT l.kind, d.name AS device, l.interface, l.other_name, l.other_interface, l.protocol, l.source, l.verification_state FROM device_links l JOIN network_devices d ON d.id=l.device_id ORDER BY l.id")
    assert sql("SELECT d.name AS device, c.username, left(c.secret_enc, 12) || '...' AS encrypted FROM device_credentials c JOIN network_devices d ON d.id=c.device_id ORDER BY 1").count("gAAAA") == 3
    assert SECRET not in sql("SELECT id, status, left(instruction, 160) AS instruction, length(sealed) AS sealed FROM agent_tasks ORDER BY id")


def test_6_after_a_restart_of_the_client_everything_is_there(app):
    app.close()
    app.open()
    app.sees("Collect and organize all available information about my Core Network")
    app.nav("Devices")
    app.sees("OLT-Gujrat")
    app.nav("Agent")
    app.sees("Newly found through neighbours")


def test_7_follow_up_questions(app):
    assert "SW-1" in (a := tell(app, "Which switch is connected to Core-R1?")["answer"]) and "MNDP" in a
    assert "127.0.9.1" in tell(app, "What is its IP address?")["answer"]
    assert "bps" in tell(app, "Show the traffic of Core-R1")["answer"]
    assert "OLT-Gujrat" in tell(app, "What information is missing from this network?", "acceptance-3-follow-up")["answer"]


def test_8_nothing_is_invented(app):
    a = tell(app, "What is the IP address of Core-R9?")["answer"]
    assert a.startswith("Core-R9 is not stored in Core Network.") and "I do not guess" in a
    assert "stored encrypted" in tell(app, "What is the password of Core-R1?", "acceptance-4-not-invented")["answer"]


def test_9_an_outage_is_shown_in_the_client_with_the_backup(app):
    g = http("root", "GET", "/groups")[0]["id"]
    http("root", "PUT", f"/monitoring/config?group_id={g}", {"poll_interval_seconds": 15, "retries": 0, "timeout_seconds": 2, "down_after_failures": 2})
    app.nav("Documents")  # not on the page of the agent
    (WORK / "stop-R1").touch()
    app.sees("Core-R1 does not answer. Backup: Core-R2 (127.0.9.3), HEALTHY", 90)
    app.shot("acceptance-5-alert")
    note("API /alerts/feed", http("root", "GET", "/alerts/feed"))
    app.click("Seen")
    app.gone("Core-R1 does not answer", 5)
    app.nav("Agent")
    assert "Backup: Core-R2" in tell(app, "What is down?", "acceptance-6-what-is-down")["answer"]
    sql("SELECT severity, event_type, summary, to_char(detected_at,'HH24:MI:SS') AS detected FROM alerts ORDER BY id")
    assert SECRET not in (WORK / "serve.log").read_text() and (not (WORK / "ai.log").exists() or SECRET not in (WORK / "ai.log").read_text())
