"""Conversation, questions and work are different things. The six required tests of the bug report, and what surrounds them.

Real: PostgreSQL, API, routing, executor. The language model is a stand-in here that records each request. With UPLINKO_REAL_OLLAMA=http://host:port
and UPLINKO_REAL_MODEL the test at the end sends the same words to a real model in a real Ollama."""
import json
import os

import pytest
from sqlalchemy import text

from app.ai_engine import ollama
from app.core.config import get_settings
from app.database.session import system_session
from app.models import AgentTask, DeviceGroup, Group, NetworkDevice, Note
from app.services import agent

from .mocks import MockOllama
from .test_agent import ADD, net, rows, tell  # noqa: F401
from .test_assistant import model  # noqa: F401

FORM = ("For example:", "Write or say what you want", "Add MikroTik router")


@pytest.fixture
def real(monkeypatch):
    url, name = os.environ.get("UPLINKO_REAL_OLLAMA"), os.environ.get("UPLINKO_REAL_MODEL", "qwen3:1.7b")
    if not url:
        pytest.skip("no real Ollama given")
    for k, v in {"ollama_url": url, "ollama_model": name, "ollama_fast_model": name, "embedding_model": "off"}.items():
        monkeypatch.setattr(get_settings(), k, v)


# ---------------------------------------------------------------- 1: "Hi"
@pytest.mark.parametrize("words", ["hi", "Hello!", "Good morning", "Assalam o Alaikum", "how are you?", "thanks"])
def test_1_greeting_is_answered_by_the_model_and_is_no_task(net, model, words):  # noqa: F811
    c, _ = net
    m = model("Good to see you, root. What are we working on today?")
    t = tell(c, words, timezone="Asia/Karachi")
    assert t["answer"] == "Good to see you, root. What are we working on today?" and t["status"] == "answered" and t["kind"] == "chat"
    assert not any(x in t["answer"] for x in FORM) and t["group_id"] is None and rows(Group) == [] and rows(Note) == []   # nothing was created
    sent = m.requests[0]["messages"]
    assert len(m.requests) == 1 and m.sorted == [] and sent[-1] == {"role": "user", "content": words} and "talking with root" in sent[1]["content"] and "No network is stored yet" in sent[1]["content"]
    assert t["result"]["ai"][0]["model"] == get_settings().ollama_fast_model and t["result"]["ai"][0]["for"] == "text" and "error" not in t["result"]["ai"][0]


def test_1_conversation_goes_on_and_knows_the_person_and_the_network(net, model):  # noqa: F811
    c, _ = net
    g = tell(c, ADD)["group_id"]
    tell(c, "Remember that I prefer short answers", g)
    m = model("Hello! Both devices are healthy.", "SW-1 is the switch.")
    tell(c, "hi", g)
    tell(c, "tell me a joke", g)
    facts, second = m.requests[0]["messages"][-2]["content"], m.requests[1]["messages"]
    assert "I prefer short answers" in facts and "My network: 2 devices (1 router, 1 switch)" in facts and m.requests[0]["messages"][0] == second[0] and "Rtr-Pass-77x" not in json.dumps(m.requests)
    assert {"role": "user", "content": "hi"} in second and {"role": "assistant", "content": "Hello! Both devices are healthy."} in second


def test_1_two_greetings_give_two_answers_of_the_model(net, model):  # noqa: F811
    c, _ = net
    model("First answer.", "Another answer.")
    assert [tell(c, "hi")["answer"], tell(c, "hi")["answer"]] == ["First answer.", "Another answer."]


def test_the_fixed_text_of_older_versions_is_not_given_to_the_model(net, model):  # noqa: F811
    c, _ = net
    m = model("Hello.", "Hello again.")
    tell(c, "hi")
    with system_session() as db:
        db.execute(text("UPDATE agent_tasks SET kind='help', status='completed', answer=:a"), {"a": agent.HELP})
        db.commit()
    assert tell(c, "hi")["answer"] == "Hello again." and "Write or say" not in json.dumps(m.requests)


def test_the_model_cannot_claim_work_or_invent_devices_in_a_conversation(net, model):  # noqa: F811
    c, _ = net
    model("Hello! I have saved your settings. Core-R9 at 10.1.1.1 looks fine.", "I have saved everything.")
    a = tell(c, "hi")["answer"]
    assert "saved" not in a and "Not in your records, so do not rely on it: 10.1.1.1, Core-R9" in a
    t = tell(c, "hi")
    assert t["status"] == "failed" and "claimed to have done something that did not happen" in t["answer"]


def test_a_greeting_before_an_instruction_does_not_hide_it(net, model):  # noqa: F811
    c, _ = net
    t = tell(c, "Hi, create a group called KT")
    assert t["status"] == "completed" and rows(DeviceGroup)[0].name == "KT"


def test_talk_in_free_words_is_recognised_by_the_model_and_not_kept(net, model):  # noqa: F811
    c, _ = net
    g = tell(c, "Create a new network called Core Network")["group_id"]
    m = model("That sounds like a long day. Shall I keep an eye on things tonight?")
    m.route = "talk"
    t = tell(c, "yaar aaj office mein bohat lamba din tha, thak gaya", g)
    assert t["status"] == "answered" and "long day" in t["answer"] and rows(Note) == [] and [a["for"] for a in t["result"]["ai"]] == ["sort", "text"] and len(m.requests) == 1 and t["plan"] == []


def test_what_the_model_adds_of_its_own_is_not_stored(net, model):  # noqa: F811
    """Found with a real small model: it invented a description for the group."""
    c, _ = net
    model({"understood": "", "steps": [{"tool": "create_group", "name": "KT", "description": "Group name should be in English language and no other language"}, {"tool": "remember", "text": "The support team works in three shifts around the clock"}]})
    t = tell(c, "arrange a place for KT please, our people sit there until 9")
    assert (rows(DeviceGroup)[0].name, rows(DeviceGroup)[0].description) == ("KT", "") and "three shifts" not in rows(Note)[0].body and "until 9" in rows(Note)[0].body, t["answer"]


# ---------------------------------------------------------------- 2 to 5
def test_2_what_do_you_know_about_my_network(net):  # noqa: F811
    c, _ = net
    g = tell(c, ADD)["group_id"]
    t = tell(c, "What do you know about my network?", g)
    assert t["status"] == "answered" and "2 devices (1 router, 1 switch)" in t["answer"] and "Interfaces: 6" in t["answer"] and not any(x in t["answer"] for x in FORM)


def test_3_create_a_group_and_4_collect(net):  # noqa: F811
    c, routers = net
    g = tell(c, ADD)["group_id"]
    t = tell(c, "Create a group called KT", g)
    assert t["status"] == "completed" and rows(DeviceGroup)[0].name == "KT" and t["plan"][0]["tool"] == "create_group"
    n = len(routers["Core-R1"].commands)
    t = tell(c, "Collect my network information", g)
    assert t["kind"] == "collect" and "2 of 2 devices were read now" in t["answer"] and len(routers["Core-R1"].commands) > n


def test_5_what_did_i_tell_you_yesterday(login, world):
    a, root = login("eng_a"), login("root")
    tell(a, "Remember that the diesel for the generator is paid until March", world["a"])
    tell(a, "Create a group called KT | MSG009", world["a"])
    with system_session() as db:
        for t in ("agent_tasks", "notes"):
            db.execute(text(f"UPDATE {t} SET created_at = created_at - interval '1 day'"))
        db.commit()
    tell(a, "Remember that the spare key is with Ali", world["a"])
    t = tell(a, "What did I tell you yesterday?", world["a"])
    assert t["status"] == "answered" and "diesel for the generator" in t["answer"] and "MSG009" in t["answer"] and "Ali" not in t["answer"]
    assert "Ali" in tell(a, "what did I tell you today?", world["a"])["answer"]
    assert "I have no record of anything from you yesterday" in tell(root, "What did I tell you yesterday?", world["a"])["answer"]
    assert "diesel" in tell(a, "maine kal kya bataya tha?", world["a"])["answer"]


# ---------------------------------------------------------------- 6: the model is not there
def test_6_the_real_reason_is_reported(net, monkeypatch):  # noqa: F811
    c, _ = net
    monkeypatch.setattr(get_settings(), "ollama_url", "http://127.0.0.1:9")
    t = tell(c, "hi")
    assert t["status"] == "failed" and "The AI service at 127.0.0.1:9 is not running or cannot be reached" in t["answer"] and not any(x in t["answer"] for x in FORM)
    assert t["result"]["ai"][0]["error"] and t["steps"][-1]["state"] == "failed"

    class Missing(MockOllama):
        def __init__(self):
            super().__init__()
            base = self.srv.RequestHandlerClass

            class H(base):
                def do_POST(self):
                    self.send_response(404)
                    self.end_headers()
            self.srv.RequestHandlerClass = H
    monkeypatch.setattr(get_settings(), "ollama_url", Missing().url)
    assert "is not installed. Run: sudo uplinko-agent models" in tell(c, "hi")["answer"]
    g = tell(c, "Create a group called KT")                              # work by rules goes on
    assert g["status"] == "completed"
    monkeypatch.setattr(ollama, "status", lambda: {"running": True, "installed": False, "model": "qwen3:8b", "embedding": {"model": "", "installed": False}})
    for words in ("Which mountain is the highest?", "Organize the holiday thing for the guys"):
        t = tell(c, words, g["group_id"])
        assert "qwen3:8b is not installed" in t["answer"] and t["status"] in ("failed", "partial") and not any(x in t["answer"] for x in FORM)


def test_a_conversation_without_a_network_belongs_to_one_person(net, login, model):  # noqa: F811
    c, _ = net
    model("Hello.")
    i = tell(c, "hi")["id"]
    with system_session() as db:
        db.execute(text("INSERT INTO users (username, full_name, password_hash, role_id, is_active, must_change_password, created_at, updated_at) SELECT 'root2', '', password_hash, role_id, true, false, now(), now() FROM users WHERE username='root'"))
        db.commit()
    other = login("root2")
    assert other.get(f"/api/agent/tasks/{i}").status_code == 404 and other.get("/api/agent/tasks").json() == [] and [t["id"] for t in c.get("/api/agent/tasks").json()] == [i]


# ---------------------------------------------------------------- routes, models, speed
def test_your_example_is_conversation_and_no_plan(net, model):  # noqa: F811
    """The message of the bug report: it went to the planner and took minutes."""
    c, _ = net
    g = tell(c, ADD)["group_id"]
    m = model("Good to hear. I am doing well too.")
    m.route = "talk"
    t = tell(c, "I am fine, how about you?", g)
    assert (t["status"], t["kind"], t["plan"], t["answer"]) == ("answered", "chat", [], "Good to hear. I am doing well too.") and m.sorted == ["I am fine, how about you?"]
    assert not any("format" in r or "tools" in r for r in m.requests) and rows(Note) == []


@pytest.mark.parametrize("words", ["What devices do I have?", "What is connected to Core-R1?", "Show my saved groups", "What do you know about my network?", "Find the backup path for Core-R1", "What did I previously tell you?"])
def test_records_are_looked_up_without_any_model(net, model, words):  # noqa: F811
    c, _ = net
    g = tell(c, ADD)["group_id"]
    m = model()
    t = tell(c, words, g)
    assert t["status"] == "answered" and m.requests == m.sorted == [] and t["answer"] and "ai" in t["result"] and t["result"]["ai"] == [], t["answer"]


def test_a_fact_is_kept_without_the_planner_and_a_doubt_goes_to_it(net, model):  # noqa: F811
    c, _ = net
    g = tell(c, "Create a new network called Core Network")["group_id"]
    m = model()
    m.route = "keep"
    t = tell(c, "The diesel tank is refilled by Haji Electric every March", g)
    assert t["status"] == "completed" and "Haji Electric" in rows(Note)[0].body and m.requests == []
    m = model({"steps": [{"tool": "remember", "text": "Usman joins the support team on Monday", "scope": "organization", "category": "team"}]})
    m.route = "look"       # the fast model is wrong: this is no question, so the strong one decides and nothing is lost
    t = tell(c, "Usman joins our support team on Monday", g)
    assert "Usman" in rows(Note)[1].body and [a["for"] for a in t["result"]["ai"]] == ["sort", "plan"]


def test_a_question_is_answered_from_the_records_in_one_request(net, model):  # noqa: F811
    c, _ = net
    g = tell(c, ADD)["group_id"]
    m = model("You have two devices, Core-R1 (router) and SW-1 (switch), and no open alerts.")
    m.route = "look"
    t = tell(c, "how good is the redundancy here?", g)
    sent = m.requests[0]["messages"][-1]["content"]
    assert len(m.requests) == 1 and "tools" not in m.requests[0] and "Core-R1" in sent and "Rtr-Pass-77x" not in sent and "two devices" in t["answer"]


def test_an_answer_that_is_not_from_the_records_is_not_used():
    from app.ai_engine import agent as chat_agent
    old = ollama.chat
    try:
        for said, used in (("Core-R1 is a router in Lahore.", True), ("Core-R9 is a router in Lahore.", False), ("Bananas contain potassium and are healthy.", False), ("NOT FOUND", False), ("", False)):
            chat_agent.chat = lambda *a, _t=said, **k: {"content": _t, "model": "m"}
            assert (chat_agent.from_records("Where is the router?", "Core-R1: router, site Lahore", []) is not None) == used, said
    finally:
        chat_agent.chat = old


def test_the_start_of_every_prompt_stays_the_same(net, model):  # noqa: F811
    """A model reads an unchanged beginning only once. A clock or a name at the top costs seconds with every message."""
    c, _ = net
    g = tell(c, "Create a new network called Core Network")["group_id"]
    seen = []
    for _ in range(2):
        m = model({"steps": [{"tool": "remember", "text": "x"}]})
        tell(c, "arrange a place for the Multan people", g, timezone="Asia/Karachi")
        seen.append(m.requests[0])
    a, b = ([x["content"] for x in r["messages"][:-1]] for r in seen)
    assert a == b and "2026" not in a[0] and seen[0]["options"] == seen[1]["options"] and seen[0]["keep_alive"] == -1


def test_fast_and_strong_model_have_their_work_and_stand_in_for_each_other(monkeypatch):
    def entry(name):
        return {"provider": "ollama", "url": "http://127.0.0.1:9", "model": name, "think": False, "external": False, "key_enc": ""}
    monkeypatch.setattr(ollama, "config", lambda: {"models": [entry("strong")], "fast": entry("quick"), "embedding": ""})
    assert [m["model"] for m in ollama._order(True)] == ["quick", "strong"] and [m["model"] for m in ollama._order(False)] == ["strong", "quick"]
    there = ["strong"]
    monkeypatch.setattr(ollama, "_installed", lambda url: there)
    monkeypatch.setattr(ollama, "one", lambda m, *a: {"content": m["model"]})
    trace: list = []
    ollama.trace.set(trace)
    assert ollama.chat([], fast=True)["content"] == "strong" and [t["model"] for t in trace] == ["strong"]
    there[:] = ["quick"]
    assert ollama.chat([])["content"] == "quick"
    monkeypatch.setattr(ollama, "config", lambda: {"models": [entry("strong")], "fast": entry("strong"), "embedding": ""})
    there[:] = ["strong"]
    assert len(ollama._order(True)) == 1


def test_words_appear_while_they_are_written_and_stop_works(net, model, login):  # noqa: F811
    c, _ = net
    tell(c, "hi")     # fails: no model; only the account is needed
    import threading
    from contextlib import suppress
    m = model("one two three four five six seven eight nine ten")
    slow = ollama.httpx.Response.iter_lines
    gate = threading.Event()

    def lines(self):
        for n, x in enumerate(slow(self)):
            if n == 4:
                gate.wait(10)
            yield x
    ollama.httpx.Response.iter_lines = lines
    try:
        i = c.post("/api/agent/tasks", json={"text": "hello"}).json()["id"]
        with system_session() as db:
            assert agent.claim(db) == i
        w = threading.Thread(target=agent.run, args=(i,))
        w.start()
        n, text = -1, ""
        for _ in range(100):
            x = c.get(f"/api/agent/live/{i}?after={n}").json()
            assert not x["done"]
            n, text = x["n"], x["text"] or text
            if "four" in text:
                break
        assert text.startswith("one two three four") and "five" not in text
        assert c.post(f"/api/agent/tasks/{i}/cancel").status_code == 200
        import time
        time.sleep(0.8)
        gate.set()
        w.join(10)
        x = c.get(f"/api/agent/live/{i}?after={n}").json()
        assert x["done"] and "Stopped, as you asked" in x["task"]["answer"] and i not in agent.live and x["task"]["result"]["ai"][0]["stopped"]
    finally:
        gate.set()
        ollama.httpx.Response.iter_lines = slow
        with suppress(RuntimeError):
            w.join(5)
    assert len(m.requests) == 1


def test_another_person_cannot_follow_an_answer(login, world, model):  # noqa: F811
    model("Hello.")
    i = tell(login("eng_a"), "hi", world["a"])["id"]
    assert login("root").get(f"/api/agent/live/{i}").status_code == 404 and login("eng_a").get(f"/api/agent/live/{i}").json()["task"]["answer"] == "Hello."


def test_a_greeting_does_not_wait_behind_a_plan():
    import time

    from app.core import aiqueue
    start = time.monotonic()
    with aiqueue.model.turn(1), aiqueue.fast.turn(1):
        assert time.monotonic() - start < 0.5


def test_the_planner_gets_the_names_that_fit_and_not_the_whole_database(net, model):  # noqa: F811
    c, _ = net
    g = tell(c, "Create a new network called Core Network")["group_id"]
    with system_session() as db:
        db.add_all([NetworkDevice(group_id=g, name=f"Tower-R{n}", vendor="mikrotik", device_type="router") for n in range(400)] + [NetworkDevice(group_id=g, name="Sialkot-Edge", vendor="mikrotik", device_type="router")])
        db.commit()
        from app.services import assistant
        few = assistant.context(db, db.get(Group, g), "sialkot wale router ko dekhte rehna")
    assert "Sialkot-Edge" in few and len(few) < 400
    m = model({"steps": [{"tool": "start_monitoring", "name": "Sialkot-Edge"}]})
    tell(c, "sialkot wale router ko dekhte rehna", g)
    assert "Sialkot-Edge" in m.requests[0]["messages"][-1]["content"] and "Tower-R100," not in m.requests[0]["messages"][-1]["content"]


def test_any_installed_model_helps_until_the_chosen_ones_are_there(monkeypatch):
    def entry(name):
        return {"provider": "ollama", "url": "http://127.0.0.1:9", "model": name, "think": False, "external": False, "key_enc": ""}
    monkeypatch.setattr(ollama, "config", lambda: {"models": [entry("qwen3:4b-instruct")], "fast": entry("qwen3:1.7b"), "embedding": "bge-m3"})
    there = ["bge-m3:latest", "bge-m3", "qwen3:8b"]
    monkeypatch.setattr(ollama, "_installed", lambda url: there)
    assert [m["model"] for m in ollama._order(True)][-1] == "qwen3:8b"
    there[:] = ["bge-m3", "qwen3:8b", "qwen3:1.7b"]
    assert "qwen3:8b" not in [m["model"] for m in ollama._order(False)]


def test_choice_of_models_follows_the_measurements():
    from app.ai_engine.benchmark import choose

    def r(first, talk, right, plans, median, gb):
        return {"first_word_seconds": first, "talk_seconds": talk, "sorted": right, "passed": plans, "median_seconds": median, "memory_gb": gb}
    assert choose({"s": r(.4, 2, 23, 20, 4, 2), "m": r(1.1, 4, 24, 34, 9, 4), "l": r(4, 20, 25, 38, 40, 7)}) == ("m", "m")       # the large one is too slow for both
    assert choose({"s": r(.4, 2, 23, 20, 4, 2), "m": r(2.5, 9, 24, 34, 9, 4)}) == ("s", "m")
    assert choose({"s": r(5, 12, 23, 20, 30, 2), "m": r(9, 30, 24, 34, 60, 4)}) == ("s", "s")                                  # nothing is fast enough: the fastest


def test_the_conversation_model_is_a_setting_and_older_programs_keep_it(login, world):
    a = login("root")
    body = {"models": [{"provider": "ollama", "url": "", "model": "qwen3:4b-instruct"}], "embedding": "bge-m3"}
    assert a.put("/api/system/ai", json=body | {"fast": "gemma3:1b"}).json()["fast"] == "gemma3:1b"
    assert a.put("/api/system/ai", json=body).json()["fast"] == "gemma3:1b" and ollama.config()["fast"]["model"] == "gemma3:1b"
    a.put("/api/system/ai", json=body | {"fast": "off"})
    assert ollama.config()["fast"] is None


# ---------------------------------------------------------------- with a real model
def test_real_model_talks_and_the_server_works(net, real):  # noqa: F811
    c, _ = net
    out = []

    def say(words, g=None):
        t = tell(c, words, g, timezone="Asia/Karachi")
        out.append(f"> {words}\n  [{t['status']}, {t['kind']}] {t['answer']}\n  model requests: {json.dumps(t['result'].get('ai'))}")
        return t
    first, second = say("hi"), say("Good morning, how are you?")
    for t in (first, second):
        assert t["status"] == "answered" and t["result"]["ai"][0]["tokens_out"] > 0 and t["result"]["ai"][0]["first"] > 0 and not any(x in t["answer"] for x in FORM)
    assert first["answer"] != second["answer"] and rows(Group) == []
    g = say(ADD)["group_id"]
    assert say("What do you know about my network?", g)["status"] == "answered"
    assert say("Create a group called KT", g)["status"] == "completed" and rows(DeviceGroup)[0].name == "KT"
    assert say("Collect my network information", g)["kind"] == "collect" and len(rows(NetworkDevice)) >= 2
    with system_session() as db:
        db.execute(text("UPDATE agent_tasks SET created_at = created_at - interval '1 day'"))
        db.commit()
    assert "KT" in say("What did I tell you yesterday?", g)["answer"]
    say("thanks a lot", g)
    out.append("\nagent_tasks as stored:\n" + "\n".join(f"{t.id} {t.status} {t.kind} group={t.group_id} attempts={t.attempts} ai={len((t.result or {}).get('ai') or [])}" for t in rows(AgentTask)))
    if f := os.environ.get("UPLINKO_REAL_LLM_LOG"):
        with open(f, "w") as x:
            x.write("\n\n".join(out).replace("Rtr-Pass-77x", "(password)"))




def test_an_answer_about_own_records_without_a_lookup_is_not_shown(net, model):  # noqa: F811
    """Found with the real small model: asked who looks after the generator, it named somebody."""
    c, _ = net
    g = tell(c, "Create a new network called Core Network")["group_id"]
    m = model("NOT FOUND", "Mister Khan is responsible for the generator.")
    m.route = "look"
    t = tell(c, "who is responsible for the generator?", g)
    assert "Khan" not in t["answer"] and "I have nothing stored about this" in t["answer"] and t["status"] == "answered"
