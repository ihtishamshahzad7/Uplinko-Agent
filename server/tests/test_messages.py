"""The conversation has a path of its own: no task, no waiting behind work, one thread of talk in order.

Real: PostgreSQL, API, routing, threads. The language model is a stand-in that records each request (see test_real_ai.py in the desktop client for a real one)."""
import threading
import time
from datetime import timedelta

import pytest
from sqlalchemy import text as sql

from app.core import aiqueue
from app.database.session import system_session
from app.models import AgentMessage, AgentTask, Group, NetworkDevice, Note, now
from app.services import agent, chat

from .test_agent import ADD, net, rows, tell  # noqa: F401
from .test_assistant import model  # noqa: F401


def post(c, words, group=None, **kw):
    r = c.post("/api/agent/messages", json={"text": words, "group_id": group, **kw})
    assert r.status_code == 201, r.text
    return r.json()


def end(c, m, seconds=15):
    after, until, seen = -1, time.monotonic() + seconds, []
    while time.monotonic() < until:
        x = c.get(f"/api/agent/messages/{m['id']}/live?after={after}").json()
        if x["done"]:
            return x["message"] | {"seen": seen}
        after = x["n"]
        seen.append(x["text"])
    raise AssertionError("no answer")


def say(c, words, group=None, **kw):
    return end(c, post(c, words, group, **kw))


def work():
    with system_session() as db:
        while tid := agent.claim(db):
            agent.run(tid)


@pytest.fixture
def here(net):  # noqa: F811
    c, _ = net
    return c, tell(c, "Create a new network called Core Network")["group_id"]


# ---------------------------------------------------------------- the five messages of the bug report
def test_the_five_messages_make_no_task_and_keep_the_thread(here, model):  # noqa: F811
    c, g = here
    before = len(rows(AgentTask))
    m = model("Hello! How can I help?", "Welcome back, Ehtisham. What would you like to work on?", "I am doing well, thank you.")
    m.route = "talk"
    a = [say(c, x, g) for x in ("Hello.", "It's me, Ehtisham.", "Founder of Uplinko Tech.", "How are you?", "What do you know about my organization?")]
    assert len(rows(AgentTask)) == before and [x["task"] for x in a] == [None] * 5 and [x["status"] for x in a] == ["answered"] * 5
    assert [x["kind"] for x in a] == ["chat", "chat", "keep", "chat", "question"]
    assert a[1]["answer"].startswith("Welcome back, Ehtisham")
    # each request holds what was said before it, in order
    talk = [[x["content"] for x in r["messages"] if x["role"] != "system"] for r in m.requests]
    assert talk[1][-3:] == ["Hello.", "Hello! How can I help?", "It's me, Ehtisham."] and "It's me, Ehtisham." in talk[2] and len(talk) == 3 and "Founder of Uplinko Tech." in talk[2]
    # a fact is neither saved silently nor lost: it asks, and knows it meanwhile
    assert a[2]["answer"] == "Understood, you are founder of Uplinko Tech. Shall I remember that?" and a[2]["result"]["choices"] == ["Yes, remember it", "No"] and rows(Note) == []
    assert "founder of Uplinko Tech" in a[4]["answer"] and "not saved yet" in a[4]["answer"] and a[4]["result"]["ai"] == []
    assert all({"queue", "model", "first", "seconds"} <= x["result"].keys() for x in a)


def test_yes_keeps_the_fact_and_no_does_not(here, model):  # noqa: F811
    c, g = here
    model()
    say(c, "Founder of Uplinko Tech", g)
    y = say(c, "Yes, remember it", g)
    assert y["status"] == "task" and y["task"]["status"] == "pending"
    work()
    assert [(n.body, n.private, n.owner_id is not None) for n in rows(Note)] == [("I am founder of Uplinko Tech", True, True)]
    a = say(c, "What do you know about my organization?", g)["answer"]
    assert "I am founder of Uplinko Tech" in a and "not saved" not in a
    assert say(c, "Founder of Uplinko Tech", g)["answer"] == "Yes, I have that in your notes already."
    assert "Shall I remember" in say(c, "manager of the NOC in Lahore", g)["answer"]
    assert say(c, "No", g)["answer"] == "All right, I will not keep it." and len(rows(Note)) == 1
    assert "NOC" not in say(c, "What do you know about my organization?", g)["answer"]


def test_explicit_remember_is_work_and_is_stored(here, model):  # noqa: F811
    c, g = here
    m = model()
    x = say(c, "Remember that I prefer short reports", g)
    assert x["status"] == "task" and x["kind"] == "task" and x["task"]["instruction"] == "Remember that I prefer short reports"
    work()
    assert rows(Note)[0].body == "I prefer short reports" and m.requests == []


def test_a_yes_to_small_talk_confirms_no_deletion(here, model):  # noqa: F811
    c, g = here
    tell(c, "Create a group called KT", g)
    assert say(c, "Delete the group KT", g)["status"] == "task"
    work()
    m = model("I am fine. Shall we look at the backups?", "Good, tell me where to begin.")
    m.route = "talk"
    say(c, "how are you?", g)
    say(c, "yes", g)
    work()
    from app.models import DeviceGroup
    assert [x.name for x in rows(DeviceGroup)] == ["KT"]


# ---------------------------------------------------------------- beside work
def test_conversation_does_not_wait_for_running_work(here, model, monkeypatch):  # noqa: F811
    c, g = here
    model("Hello!")
    started, go = threading.Event(), threading.Event()

    def slow(job, text, doc):
        started.set()
        go.wait(20)
        return "completed", "collected"
    monkeypatch.setattr(agent, "_carry_out", slow)
    t = say(c, "Collect my network information", g)
    with system_session() as db:
        assert agent.claim(db) == t["task"]["id"]
    w = threading.Thread(target=agent.run, args=(t["task"]["id"],))
    w.start()
    try:
        assert started.wait(5)
        start = time.monotonic()
        a = say(c, "hello", g)
        assert a["answer"] == "Hello!" and time.monotonic() - start < 2 and a["result"]["queue"] < 0.5
        assert c.get(f"/api/agent/tasks/{t['task']['id']}").json()["status"] == "running"
    finally:
        go.set()
        w.join(10)


def test_other_work_runs_beside_a_long_collection_but_not_beside_a_change(here):
    c, g = here
    ids = [c.post("/api/agent/tasks", json={"text": f"Create a group called G{n}", "group_id": g}).json()["id"] for n in range(5)]
    with system_session() as db:
        assert agent.claim(db) == ids[0] and agent.claim(db) is None       # a change: one after the other
        agent._update(ids[0], lane="long")
        assert agent.claim(db) == ids[1] and agent.claim(db) is None
        agent._update(ids[1], lane="long")
        assert agent.claim(db) == ids[2]
        agent._update(ids[2], lane="long")
        assert agent.claim(db) is None                                      # three at most, so that others have room


def test_a_slow_answer_for_one_person_holds_up_nobody_else_and_order_is_kept():
    lanes, out, gate = aiqueue.Lanes(threads=2, per_user=3), [], threading.Event()
    lanes.put(1, lambda: (gate.wait(10), out.append("1a")))
    lanes.put(1, lambda: out.append("1b"))
    lanes.put(1, lambda: 1 / 0)          # a message that fails does not stop the next one
    with pytest.raises(Exception, match="not answered yet"):
        lanes.put(1, lambda: None)
    lanes.put(2, lambda: out.append("2"))
    for _ in range(100):
        if out:
            break
        time.sleep(0.02)
    assert out == ["2"] and lanes.state() == {"running": 1, "waiting": 2}
    gate.set()
    for _ in range(100):
        if not lanes.state()["running"]:
            break
        time.sleep(0.02)
    lanes.put(1, lambda: out.append("1c"))
    time.sleep(0.2)
    assert out == ["2", "1a", "1b", "1c"]


# ---------------------------------------------------------------- twice, stop, restart
def test_the_same_words_twice_are_one_message_and_one_task(here, model, monkeypatch):  # noqa: F811
    c, g = here
    gate = threading.Event()
    real = chat._handle
    monkeypatch.setattr(chat, "_handle", lambda job, text: (gate.wait(10), real(job, text))[1])
    model("Hello!")
    a, b = post(c, "hello", g), post(c, "hello", g)
    gate.set()
    assert a["id"] == b["id"] and end(c, a)["answer"] == "Hello!"
    one, two = (c.post("/api/agent/tasks", json={"text": "Collect my network information", "group_id": g}).json()["id"] for _ in range(2))
    assert one == two
    p, q = (c.post("/api/agent/tasks", json={"text": f"Login for R1 is admin, password Secret-{n}-xyz", "group_id": g}).json()["id"] for n in (1, 2))
    assert p != q        # another password looks the same here, so it is not taken for a repetition


def test_stop_ends_a_message_at_once_and_a_waiting_task_too(here, model, monkeypatch):  # noqa: F811
    c, g = here
    gate = threading.Event()
    real = chat._handle
    monkeypatch.setattr(chat, "_handle", lambda job, text: (gate.wait(10), real(job, text))[1])
    m = model("Too late.")
    a, b = post(c, "hello", g), post(c, "tell me a joke", g)
    assert c.post(f"/api/agent/messages/{b['id']}/cancel").json()["status"] == "cancelled"
    assert c.post(f"/api/agent/messages/{a['id']}/cancel").json()["answer"] == "Stopped."
    gate.set()
    for _ in range(100):
        if not aiqueue.talk.state()["running"]:
            break
        time.sleep(0.02)
    assert m.requests == [] and {x.status for x in rows(AgentMessage)} == {"cancelled"}
    t = c.post("/api/agent/tasks", json={"text": "Collect my network information", "group_id": g}).json()["id"]
    assert c.post(f"/api/agent/tasks/{t}/cancel").json()["status"] == "cancelled"


def test_a_restart_leaves_no_message_open(here):
    with system_session() as db:
        db.add(AgentMessage(owner_id=None, instruction="hello"))
        db.commit()
    chat.interrupted()
    assert rows(AgentMessage)[0].status == "failed" and "restarted" in rows(AgentMessage)[0].answer


# ---------------------------------------------------------------- what becomes work, what does not
@pytest.mark.parametrize("words", ["Create a group called KT", "Collect my network information", "Remind me tomorrow at 9 am to check the backup", ADD, "Start monitoring SW-1", "why is Core-R1 down?"])
def test_work_becomes_a_task(here, model, words):  # noqa: F811
    c, g = here
    with system_session() as db:
        db.add(NetworkDevice(group_id=g, name="Core-R1", vendor="mikrotik", device_type="router"))
        db.commit()
    m = model()
    x = say(c, words, g)
    assert x["status"] == "task" and x["answer"] == "" and x["task"]["status"] == "pending" and m.requests == []


@pytest.mark.parametrize("words", ["What devices do I have?", "Show my saved groups", "What do you know about my network?", "What did I previously tell you?", "Can you restart Core-R1?"])
def test_records_answer_at_once_without_task_and_model(here, model, words):  # noqa: F811
    c, g = here
    n = len(rows(AgentTask))
    m = model()
    x = say(c, words, g)
    assert x["status"] == "answered" and x["answer"] and m.requests == [] and len(rows(AgentTask)) == n and x["result"]["seconds"] < 2


def test_a_question_that_needs_thinking_becomes_work(here, model):  # noqa: F811
    c, g = here
    m = model()
    m.route = "look"
    assert say(c, "how good is the redundancy here?", g)["status"] == "task" and m.requests == []


def test_talk_before_any_network_creates_none(net, model):  # noqa: F811
    c, _ = net
    m = model()
    m.route = "talk"
    assert "Shall I remember" in say(c, "Founder of Uplinko Tech")["answer"] and rows(Group) == [] and rows(AgentTask) == []
    assert "founder of Uplinko Tech" in say(c, "What do you know about my organization?")["answer"] and rows(Group) == []


def test_without_a_model_the_reason_is_said_and_nothing_is_lost(here, monkeypatch):
    from app.core.config import get_settings
    monkeypatch.setattr(get_settings(), "ollama_url", "http://127.0.0.1:9")
    c, g = here
    x = say(c, "hello", g)
    assert x["status"] == "failed" and "not running" in x["answer"] and x["task"] is None
    assert say(c, "Founder of Uplinko Tech", g)["answer"] == "Understood, you are founder of Uplinko Tech. Shall I remember that?"


# ---------------------------------------------------------------- privacy and the list
def test_passwords_never_reach_the_message_or_the_model(here, model):  # noqa: F811
    c, g = here
    m = model()
    x = say(c, ADD, g)
    assert x["status"] == "task" and "Rtr-Pass-77x" not in str(x) and m.requests == m.sorted == []
    with system_session() as db:
        assert "Rtr-Pass-77x" not in str(db.execute(sql("SELECT * FROM agent_messages")).all()) + str(db.execute(sql("SELECT * FROM agent_tasks")).all())


def test_a_conversation_belongs_to_one_person(login, world, model):  # noqa: F811
    model("Hello.")
    a, root = login("eng_a"), login("root")
    m = say(a, "hi", world["a"])
    assert [root.get(f"/api/agent/messages/{m['id']}/live").status_code, root.post(f"/api/agent/messages/{m['id']}/cancel").status_code] == [404, 404]
    assert root.get("/api/agent/messages").json() == [] and len(a.get("/api/agent/messages").json()) == 1
    assert a.post("/api/agent/messages", json={"text": "hi", "group_id": world["b"]}).status_code in (403, 404)
    assert a.get("/api/agent/speed").status_code == 403 and root.get("/api/agent/speed").json()["messages"] == 1


def test_the_list_shows_messages_and_older_tasks_in_order(here, model):  # noqa: F811
    c, g = here                                     # the fixture gave one task in the way of older programs
    m = model("Hello!")
    m.route = "talk"
    say(c, "hello", g)
    say(c, "Create a group called KT", g)
    x = c.get(f"/api/agent/messages?group_id={g}").json()
    assert [(y["text"], y["status"], bool(y["id"]), bool(y["task"])) for y in x] == [("Create a group called KT", "task", True, True), ("hello", "answered", True, False), ("Create a new network called Core Network", "task", False, True)]
    older = c.get("/api/agent/messages", params={"group_id": g, "before": x[1]["created_at"]}).json()
    assert [y["text"] for y in older] == ["Create a new network called Core Network"]


def test_work_knows_the_conversation_before_it(here, model):  # noqa: F811
    c, g = here
    m = model("All right.", {"steps": [{"tool": "create_group", "name": "Multan Team"}]})
    m.route = "talk"
    say(c, "I was in Multan today", g)
    m.route = "work"
    say(c, "please arrange a place for the people there", g)
    work()
    assert "I was in Multan today" in m.requests[-1]["messages"][-1]["content"]


def test_old_conversation_stays_out_of_the_way(here, model):  # noqa: F811
    c, g = here
    m = model("One.", "Two.")
    say(c, "hello", g)
    with system_session() as db:
        db.execute(sql("UPDATE agent_messages SET created_at = :t, finished_at = :t"), {"t": now() - timedelta(hours=13)})
        db.commit()
    say(c, "hi", g)
    assert [x["content"] for x in m.requests[1]["messages"] if x["role"] != "system"] == ["hi"]


def test_a_fact_about_work_is_asked_about_in_its_own_words(here, model):  # noqa: F811
    c, g = here
    m = model()
    m.route = "keep"
    x = say(c, "The diesel tank is refilled by Haji Electric every March.", g)
    assert x["answer"] == "Understood. Shall I remember this for you?\n“The diesel tank is refilled by Haji Electric every March”" and rows(Note) == [] and x["task"] is None
    say(c, "yes", g)
    work()
    assert rows(Note)[0].body.startswith("The diesel tank is refilled by Haji Electric")
    assert say(c, "We run a small ISP in Gujrat", g)["answer"] == "Understood, you run a small ISP in Gujrat. Shall I remember that?"


@pytest.mark.parametrize("words", ["please arrange a place for our Multan people", "please arrange a corner for the night people and call it Night Desk"])
def test_a_request_is_never_taken_for_small_talk(here, model, words):  # noqa: F811
    """Found with a real small model: it called this a fact to keep."""
    c, g = here
    m = model()
    m.route = "keep"
    x = say(c, words, g)
    assert x["status"] == "task" and m.sorted == []


def test_the_model_reads_only_what_is_new(here, model):  # noqa: F811
    """On a slow processor each word that is read again costs a tenth of a second. What one request began with, the next one begins with."""
    c, g = here
    with system_session() as db:
        db.execute(sql("DELETE FROM agent_tasks"))               # work before it would be mentioned
        db.commit()
    m = model(*[f"Answer {n}." for n in range(12)])
    m.route = "talk"
    for w in ("hello", "I had a long day", "how are you?", "nice, thank you"):
        say(c, w, g)
    sent = [[x["content"] for x in r["messages"]] for r in m.requests]
    for a, b in zip(sent, sent[1:], strict=False):
        assert b[:len(a)] == a and len(b) == len(a) + 2          # the same, then the answer, then the new message
    assert ":" not in sent[0][1].splitlines()[-1]                # no clock in it
    say(c, "what time is it?", g)
    assert "Local time:" in m.requests[-1]["messages"][-2]["content"]
    for n in range(7):                                           # a long conversation: its beginning moves now and then, not with each message
        say(c, f"and then {n} more things happened", g)
    starts = [[x["content"] for x in r["messages"]][2] for r in m.requests[5:]]
    assert sum(a != b for a, b in zip(starts, starts[1:], strict=False)) <= 3


def test_my_network_means_the_open_one(net, model):  # noqa: F811
    """On the real server "Collect my network information" went to another network that had the name "My network"."""
    c, _ = net
    tell(c, ADD)                                                 # creates "My network"
    g = tell(c, "Create a new network called Core Network")["group_id"]
    x = say(c, "Collect my network information", g)
    assert x["task"]["group"] == "Core Network"
    assert say(c, "Collect the network called My network", g)["task"]["group"] == "My network"
