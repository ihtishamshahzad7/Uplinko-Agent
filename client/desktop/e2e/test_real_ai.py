"""The real program, the real server and a real language model in a real Ollama. Nothing of the AI is simulated.

UPLINKO_REAL_OLLAMA=http://127.0.0.1:11434 UPLINKO_REAL_MODEL=qwen3:1.7b E2E_TEST=test_real_ai.py e2e/run.sh   Without the address it is skipped."""
import os
import time

import pytest
from test_acceptance import sql
from test_app import URL, WORK, App, Server, http

pytestmark = pytest.mark.skipif(not os.environ.get("UPLINKO_REAL_OLLAMA"), reason="no real Ollama given")
SEEN = []


@pytest.fixture(scope="module")
def app():
    s, a = Server(), App()
    s.start("--empty")
    http("root", "POST", "/groups", {"name": "Core Network"})
    a.open()
    a.sees("Connect to your server")
    a.fill("Server address", URL)
    a.click("Test connection")
    a.sees("Is this your server?")
    a.find("//label[contains(.,'I compared the fingerprint')]/input").click()
    a.click("Trust this certificate")
    a.sees("Sign in with the account")
    a.fill("Username", "root")
    a.fill("Password", "correct-horse-battery")
    a.click("Sign in")
    a.sees("What you can write")
    time.sleep(8)      # the server loads the model at its start
    yield a
    (WORK / "real-ai.txt").write_text("\n".join(SEEN))
    a.close()
    s.stop()


def say(a, words, shot=""):
    """Sends words and watches the window: when the first words of the answer appear, and when it is complete."""
    a.fill("Instruction", words)
    start = time.monotonic()
    a.click("Send")
    xpath = f"(//ol[@aria-label='Conversation']/li[contains(.,{words!r})])[last()]"
    first, parts = None, set()
    while time.monotonic() - start < 90:
        t = a.d.execute_script("const r = document.evaluate(arguments[0], document, null, 9, null).singleNodeValue; if (!r) return null; const p = r.querySelector('[aria-busy]'), x = p && p.querySelector('.leading-relaxed'); return [p && p.getAttribute('aria-busy'), x ? x.textContent : '']", xpath)
        if t and t[1]:
            parts.add(t[1])
            if first is None:
                first = time.monotonic() - start
            if shot and t[0] == "true" and len(t[1]) > 30:
                a.shot(shot)
                shot = ""
        if t and t[0] == "false" and t[1]:
            SEEN.append(f"> {words}\n  in the window: first words after {first:.1f} s, complete after {time.monotonic() - start:.1f} s, {len(parts)} stages seen\n  {t[1][:400]}")
            print(SEEN[-1])
            return t[1], first, time.monotonic() - start, len(parts)
        time.sleep(0.03)
    raise AssertionError(f"no answer to {words}")


def test_conversation_appears_as_it_is_written(app):
    _, first, total, _ = say(app, "Hi")
    assert first < 5
    _, first, total, _ = say(app, "I am fine, how about you?")
    assert total < 15
    _, first, total, stages = say(app, "Explain what a VLAN is in simple words", "real-1-writing")
    assert stages > 3 and first < total
    assert "(0 rows)" in sql("SELECT id FROM notes") and "(0 rows)" in sql("SELECT id FROM agent_tasks")
    app.shot("real-2-conversation")


FIVE = ["hello", "its me ehtisham", "founder of uplinko tech", "How are you?", "What do you know about my organization?"]


def cards(a):
    return a.d.execute_script("return document.querySelectorAll('ol[aria-label=Conversation] .panel').length")


def test_five_messages_in_a_row_are_one_conversation(app):
    """The report: each message became a Running or Pending job with "One moment...". Sent here without waiting for the answers."""
    had, tasks = cards(app), sql("SELECT count(*) FROM agent_tasks")
    for w in FIVE[:3]:
        app.fill("Instruction", w)
        app.click("Send")
    for w in FIVE[:3]:
        app.sees(w)
    app.shot("talk-1-three-at-once")
    assert cards(app) == had and not any(x in app.text() for x in ("One moment", "Pending"))
    app.sees("Shall I remember that?", 30)
    say(app, FIVE[3])
    assert "uplinko tech" in say(app, FIVE[4])[0].lower()
    app.shot("talk-2-five")
    assert cards(app) == had and sql("SELECT count(*) FROM agent_tasks") == tasks and "(0 rows)" in sql("SELECT id FROM notes")
    rows = http("root", "GET", "/agent/messages?limit=5")[::-1]
    assert [x["text"] for x in rows] == FIVE and all(x["task"] is None and x["status"] == "answered" for x in rows)
    SEEN.extend(f"  measured by the server: {x['text']!r} waited {x['result']['queue']} s, model {x['result']['model']} s, first words {x['result']['first']} s, complete {x['result']['seconds']} s" for x in rows)


def test_conversation_beside_a_running_network_collection(app):
    """A device that accepts the connection and then says nothing (SIMULATED) keeps a real collection running."""
    import socket
    quiet = socket.create_server(("127.0.9.77", 8728))
    try:
        g = http("root", "GET", "/groups")[0]
        http("root", "PUT", f"/groups/{g['id']}", {"name": g["name"], "authorized_networks": ["127.0.9.0/24"]})
        app.fill("Instruction", "Add MikroTik router Silent-R1 at 127.0.9.77, API username monitor, password Canary-Slow-88q")
        app.click("Send")
        job = app.until(lambda: next((x["task"] for x in http("root", "GET", "/agent/messages?limit=3") if x["task"] and x["task"]["status"] == "running"), None), "running work")
        begin = time.monotonic()
        beside = 0
        for w in ("hello again", "How are you?", "What do you know about my organization?"):
            app.fill("Instruction", w)
            app.click("Send")
            m = app.until(lambda w=w: (x := http("root", "GET", "/agent/messages?limit=1")[0])["text"] == w and x["finished_at"] and x, "answer", 30)
            state = http("root", "GET", f"/agent/tasks/{job['id']}")["status"]
            beside += state == "running"
            SEEN.append(f"> {w}\n  beside task {job['id']} ({state}): waited {m['result']['queue']} s, model {m['result']['model']} s, first words {m['result']['first']} s, complete {m['result']['seconds']} s\n  {m['answer'][:200]}")
            assert m["task"] is None and m["result"]["queue"] < 1 and m["result"]["first"] < 5
            if w == "hello again":
                app.shot("talk-3-beside-work")
        assert beside >= 1
        SEEN.append(f"  {beside} of 3 answers came while the collection was still running; {time.monotonic() - begin:.1f} s for all three")
        app.until(lambda: http("root", "GET", f"/agent/tasks/{job['id']}")["finished_at"], "end of the work", 90)
        assert "Canary-Slow" not in app.text()
    finally:
        quiet.close()


def test_work_and_records(app):
    assert "Created group KT" in say(app, "Create a group called KT")[0] and "KT" in sql("SELECT id, name FROM device_groups")
    assert "Core Network" in say(app, "What do you know about my network?")[0]
    app.shot("real-3-work")
