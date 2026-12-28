"""Conversation, questions and work are different things. The six required tests of the bug report, and what surrounds them.

Real: PostgreSQL, API, routing, executor. The language model is a stand-in here that records each request. With UPLINKO_REAL_LLM=http://host:port
(any server that speaks the OpenAI format) the tests marked "real" send the same words to a real model."""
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
    url = os.environ.get("UPLINKO_REAL_LLM")
    if not url:
        pytest.skip("no real model given")
    m = {"provider": "openai", "url": url, "model": "real", "think": False, "external": False, "key_enc": ""}
    monkeypatch.setattr(ollama, "config", lambda: {"models": [m], "embedding": ""})
    monkeypatch.setattr(agent, "_model_ready", lambda: True)


# ---------------------------------------------------------------- 1: "Hi"
@pytest.mark.parametrize("words", ["hi", "Hello!", "Good morning", "Assalam o Alaikum", "how are you?", "thanks"])
def test_1_greeting_is_answered_by_the_model_and_is_no_task(net, model, words):  # noqa: F811
    c, _ = net
    m = model("Good to see you, root. What are we working on today?")
    t = tell(c, words, timezone="Asia/Karachi")
    assert t["answer"] == "Good to see you, root. What are we working on today?" and t["status"] == "answered" and t["kind"] == "chat"
    assert not any(x in t["answer"] for x in FORM) and t["group_id"] is None and rows(Group) == [] and rows(Note) == []   # nothing was created
    sent = m.requests[0]["messages"]
    assert len(m.requests) == 1 and sent[-1] == {"role": "user", "content": words} and "personal assistant of root" in sent[0]["content"] and "No network is stored yet" in sent[0]["content"]
    assert t["result"]["ai"][0]["model"] == get_settings().ollama_model and t["result"]["ai"][0]["for"] == "text" and "error" not in t["result"]["ai"][0]


def test_1_conversation_goes_on_and_knows_the_person_and_the_network(net, model):  # noqa: F811
    c, _ = net
    g = tell(c, ADD)["group_id"]
    tell(c, "Remember that I prefer short answers", g)
    m = model("Hello! Both devices are healthy.", "SW-1 is the switch.")
    tell(c, "hi", g)
    tell(c, "tell me a joke", g)
    facts, second = m.requests[0]["messages"][0]["content"], m.requests[1]["messages"]
    assert "I prefer short answers" in facts and "My network: 2 devices (1 router, 1 switch)" in facts and "Rtr-Pass-77x" not in json.dumps(m.requests)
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
    m = model({"understood": "The person is tired", "steps": [{"tool": "chat", "text": "tired"}]}, "That sounds like a long day. Shall I keep an eye on things tonight?")
    t = tell(c, "yaar aaj office mein bohat lamba din tha, thak gaya", g)
    assert t["status"] == "answered" and "long day" in t["answer"] and rows(Note) == [] and [a["for"] for a in t["result"]["ai"]] == ["plan", "text"] and len(m.requests) == 2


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
        assert t["status"] == "answered" and t["result"]["ai"][0]["tokens_out"] > 0 and not any(x in t["answer"] for x in FORM)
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


