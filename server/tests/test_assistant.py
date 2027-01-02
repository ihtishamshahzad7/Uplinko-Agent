"""The assistant: groups, memory, context, planning, reasoning. Tests A to G of the development directive are marked with their letter.

Real: PostgreSQL with its row policies, the API, the rules, the executor. SIMULATED: routers and the language model (scripted answers), so these
tests show what the server does with a plan, not how well a real model plans."""
import json
from datetime import timedelta

import pytest
from sqlalchemy import select, text

from app.core.config import get_settings
from app.database.session import system_session
from app.models import AgentTask, AuditLog, DeviceGroup, Embedding, Location, NetworkDevice, Note, Organization, Reminder, StatusHistory, now
from app.services import agent

from .mocks import MockOllama
from .test_agent import ADD, net, rows, tell  # noqa: F401

A = "Create a group called KT | MSG009 | TP Support, location Sargodha, Pakistan."


@pytest.fixture
def model(monkeypatch):
    def use(*messages):
        m = MockOllama(*({"content": x if isinstance(x, str) else json.dumps(x)} for x in messages))
        monkeypatch.setattr(get_settings(), "ollama_url", m.url)
        monkeypatch.setattr(agent, "_model_ready", lambda: True)
        return m
    return use


def group_row():
    with system_session() as db:
        return [tuple(r) for r in db.execute(text("SELECT g.name, g.code, g.description, l.address, n.name FROM device_groups g LEFT JOIN locations l ON l.id = g.location_id JOIN groups n ON n.id = g.group_id ORDER BY g.id"))]


# ---------------------------------------------------------------- A, E: one instruction, typed or spoken
@pytest.mark.parametrize("words", [A, "create a group called KT, MSG 009, TP Support, location Sargodha Pakistan", "KT | MSG009 | TP Support naam ka naya group banao, location Sargodha, Pakistan"])
def test_a_group_is_a_record_and_not_a_note(net, words):  # noqa: F811
    c, _ = net
    t = tell(c, words, spoken=words != A)
    assert t["status"] == "completed" and group_row() == [("KT", "MSG009", "TP Support", "Sargodha, Pakistan", t["group"])]
    assert rows(Note) == [] and rows(NetworkDevice) == []
    assert all(x in t["answer"] for x in ("Created group KT", "Code: MSG009", "Description: TP Support", "Location: Sargodha, Pakistan", f"Network: {t['group']}"))
    assert t["plan"][0]["tool"] == "create_group" and t["plan"][0]["state"] == "done" and t["plan"][0]["args"]["code"] == "MSG009"
    x = rows(DeviceGroup)[0]
    assert (x.source, x.source_ref, x.verification_state) == ("chat", f"Instruction {t['id']}", "UNVERIFIED")
    assert any(a.object_type == "device_groups" and a.action == "create" for a in rows(AuditLog))


# ---------------------------------------------------------------- F: no duplicates, also after a restart
def test_f_repeating_makes_no_duplicate_and_an_interrupted_task_neither(net):  # noqa: F811
    c, _ = net
    g = tell(c, A)["group_id"]
    assert "Already stored, no second one made" in tell(c, A, g)["answer"] and len(rows(DeviceGroup)) == 1 and len(rows(Location)) == 1
    tell(c, "Create a group called KT | MSG010 | Field team", g)     # the same name with another code is another group
    assert len(rows(DeviceGroup)) == 2
    r = c.post("/api/agent/tasks", json={"text": "Create a group called NOC. Remind me tomorrow at 9 am to call Ali.", "group_id": g}).json()
    with system_session() as db:                                       # the process dies after the work and before the report
        tid = agent.claim(db)
        agent.run(tid)
        db.execute(text("UPDATE agent_tasks SET status='running', finished_at=NULL, lease_until=now() - interval '1 second' WHERE id=:i"), {"i": tid})
        db.commit()
        assert agent.claim(db) == r["id"]
        agent.run(tid)
    assert len(rows(DeviceGroup)) == 3 and len(rows(Reminder)) == 1 and rows(AgentTask)[-1].attempts == 2


# ---------------------------------------------------------------- B, G: personal memory
def test_b_preference_is_personal_kept_and_used(login, world, model):
    a, root = login("eng_a"), login("root")
    t = tell(a, "Remember that I prefer reports with clear explanations and practical results.", world["a"])
    n = rows(Note)[0]
    assert (n.scope, n.category, n.private, n.body) == ("personal", "preference", True, "I prefer reports with clear explanations and practical results.") and "personal memory" in t["answer"]
    with system_session() as db:   # another conversation, days later
        db.execute(text("UPDATE agent_tasks SET finished_at = finished_at - interval '9 days'"))
        db.execute(text("INSERT INTO notes (group_id, owner_id, title, body, tags, private, custom, source, source_ref, verification_state, created_at, updated_at) "
                        "SELECT group_id, owner_id, 'x', 'I like tables more than long text', '[]', true, '{}', 'chat', '', 'LEARNED', now(), now() FROM notes"))   # as 1.4.0 kept it
        db.commit()
    for q in ("What kind of reports do I prefer?", "What do you know about me?"):
        answer = tell(login("eng_a"), q, world["a"])["answer"]
        assert "clear explanations and practical results" in answer and ("I like tables" in answer) == ("reports" not in q)   # asked about reports, only that is answered
        assert "clear explanations" not in tell(root, q, world["a"])["answer"]                     # G: not even an administrator
    assert "clear explanations" not in json.dumps(root.get(f"/api/notes?group_id={world['a']}").json())
    m = model("NOT FOUND", "OSPF is a routing protocol.")
    tell(a, "How does OSPF choose a path?", world["a"])
    assert all("clear explanations and practical results" in r["messages"][-1]["content"] and "clear explanations" not in r["messages"][0]["content"] for r in m.requests) and len(m.requests) == 2
    m = model("NOT FOUND", "BGP is a routing protocol.")
    tell(root, "How does BGP choose a path?", world["a"])
    assert "clear explanations" not in json.dumps(m.requests)


def test_g_people_and_networks_are_separate(login, world):
    a, b, view = login("eng_a"), login("eng_b"), login("view_a")
    tell(a, A, world["a"])
    tell(a, "Remind me tomorrow at 9 am to pay the generator bill", world["a"])
    assert "No group is stored" in tell(b, "Which groups do we have?", world["b"])["answer"]
    assert b.post("/api/agent/tasks", json={"text": "Show group KT", "group_id": world["a"]}).status_code == 404
    assert "KT" in tell(view, "Show group KT", world["a"])["answer"] and "No reminder" in tell(view, "What reminders are open?", world["a"])["answer"]
    assert "generator" in tell(a, "What reminders are open?", world["a"])["answer"]
    for words in ("Create a group called X1", "Delete the group KT"):
        t = tell(view, words, world["a"])
        if "Shall I" in t["answer"]:
            t = tell(view, "yes", world["a"])
        assert "may not" in t["answer"] and len(rows(DeviceGroup)) == 1
    assert "personal memory" in tell(view, "Remember that I prefer short answers", world["a"])["answer"]   # everybody has a memory of their own


# ---------------------------------------------------------------- D and context
def test_d_devices_of_a_group_with_unknown_values(net):  # noqa: F811
    c, _ = net
    g = tell(c, "Create a new network called Core Network")["group_id"]
    tell(c, ADD, g)
    tell(c, "Core-R1 ether5 is connected to Dist-9 port 3", g)
    a = tell(c, "Show me all devices in my Core Network.", g)["answer"]
    assert "Core-R1: MikroTik" in a and "127.0.9.1, HEALTHY" in a and "Dist-9: type not known, no address, UNKNOWN" in a and "[[" in a
    tell(c, "Create a group called Access | AC1. Put SW-1 into it.", g)
    a = tell(c, "Which devices are in group AC1?", g)["answer"]
    assert "Devices: 1" in a and "SW-1" in a and "Core-R1" not in a


def test_words_like_that_site_and_the_new_switch_are_resolved_or_asked(net):  # noqa: F811
    c, _ = net
    g = tell(c, "Create a site called Gujrat POP, location Gujrat, Pakistan")["group_id"]
    tell(c, "Add switch SW-7 at 10.9.0.7", g)
    t = tell(c, "Add the new switch to that site", g)
    assert "SW-7 now belongs to the site Gujrat POP" in t["answer"] and rows(NetworkDevice)[0].location_id == rows(Location)[0].id
    tell(c, "Add switch SW-8 at 10.9.0.8. Add router R-1 at 10.9.0.1", g)
    tell(c, "Create a site called Lahore POP", g)
    with system_session() as db:     # nothing recent to refer to
        db.execute(text("DELETE FROM agent_tasks"))
        db.commit()
    t = tell(c, "Move the switch to that site", g)
    assert t["status"] == "partial" and t["answer"] == "Which site do you mean?" and t["result"]["choices"] == ["Gujrat POP", "Lahore POP"]
    t = tell(c, "Lahore POP", g)
    assert t["answer"] == "Which switch do you mean?" and sorted(t["result"]["choices"]) == ["SW-7", "SW-8"]
    assert "SW-8 now belongs to the site Lahore POP" in tell(c, "SW-8", g)["answer"]


def test_one_instruction_is_a_whole_workflow(net):  # noqa: F811
    c, routers = net
    t = tell(c, f"Create a group called Core | C01, location Lahore. {ADD}. Put them into group Core and remind me every Friday at 5 pm to check the backup.", timezone="Asia/Karachi")
    by = {d.name: d for d in rows(NetworkDevice)}
    assert {by["Core-R1"].device_group_id, by["SW-1"].device_group_id} == {rows(DeviceGroup)[0].id} and by["Core-R1"].collected_at
    r = rows(Reminder)[0]
    assert (r.title, r.repeat, r.due_at.hour, r.due_at.weekday(), r.private) == ("Check the backup", "weekly", 12, 4, True)
    assert [p["tool"] for p in t["plan"]] == ["create_group", "store", "assign", "remind"] and "Created group Core" in t["answer"] and "Reminder set" in t["answer"] and rows(Note) == []


# ---------------------------------------------------------------- questions instead of guessing
def test_a_request_that_is_not_understood_is_asked_about(net):  # noqa: F811
    c, _ = net
    t = tell(c, "Organize the holiday thing for the guys")
    assert t["status"] == "partial" and "I am not sure" in t["answer"] and rows(Note) == []
    assert "I will remember this" in tell(c, "Save it as a note", t["group_id"])["answer"] and rows(Note)[0].body == "Organize the holiday thing for the guys"
    t = tell(c, "The spare SFP modules are in the blue box on shelf 3", t["group_id"])
    assert "I will remember this" in t["answer"] and "blue box" in tell(c, "Where are the spare SFP modules?", t["group_id"])["answer"]


def test_missing_answers_are_filled_in_by_the_next_message(net):  # noqa: F811
    c, routers = net
    g = tell(c, "Add MikroTik router Core-R1 at 127.0.9.1, API")["group_id"]
    assert "What is the user and password of Core-R1" in rows(AgentTask)[-1].answer
    t = tell(c, "user monitor password Rtr-Pass-77x", g)
    assert rows(NetworkDevice)[0].collected_at and len(rows(NetworkDevice)) == 1, t["answer"]
    assert "When shall I remind you" in tell(c, "Remind me to renew the license", g)["answer"]
    assert "Reminder set: “Renew the license”" in tell(c, "tomorrow at 9 am", g)["answer"]
    t = tell(c, "Move Core-R1 to group Backbone", g)
    assert "There is no group called Backbone" in t["answer"] and rows(DeviceGroup) == []
    assert "Core-R1 now belongs to the group Backbone" in tell(c, "haan kar do", g)["answer"]


def test_delete_needs_a_yes_and_deletes_only_that(net):  # noqa: F811
    c, _ = net
    g = tell(c, ADD)["group_id"]
    tell(c, "Create a group called Old. Put SW-1 into it.", g)
    assert "Its 1 device stays stored" in tell(c, "Delete the group Old", g)["answer"] and len(rows(DeviceGroup)) == 1
    assert "I did nothing" in tell(c, "no", g)["answer"] and len(rows(DeviceGroup)) == 1
    tell(c, "Yes", g)                                             # a yes without an open question deletes nothing
    assert len(rows(DeviceGroup)) == 1
    tell(c, "Delete the group Old", g)
    assert "Deleted: group Old" in tell(c, "yes, delete it", g)["answer"] and rows(DeviceGroup) == [] and len(rows(NetworkDevice)) == 2
    tell(c, "Remember that I prefer long reports", g)
    tell(c, "Forget that I prefer long reports", g)
    tell(c, "yes", g)
    assert rows(Note) == []


# ---------------------------------------------------------------- the model plans, the server decides
def test_urdu_is_planned_by_the_model_and_carried_out(net, model):  # noqa: F811
    c, _ = net
    m = model({"understood": "Create a group", "steps": [{"tool": "create_group", "name": "KT", "code": "MSG009", "description": "TP Support", "location": "Sargodha"}, {"tool": "remind", "text": "Call Ali", "when": f"{now() + timedelta(days=1):%Y-%m-%d}T09:00"}]})
    t = tell(c, "ایک گروپ KT کوڈ MSG009 بنا دو Sargodha میں، TP Support کے لیے، اور کل صبح نو بجے علی کو فون کرنے کا یاد دلانا", timezone="Asia/Karachi")
    assert group_row()[0][:3] == ("KT", "MSG009", "TP Support") and rows(Reminder)[0].due_at.hour == 4 and rows(Note) == [], t["answer"]
    assert [p["by"] for p in t["plan"]] == ["model", "model"] and "(read by the AI model)" in rows(DeviceGroup)[0].source_ref
    assert m.requests[0]["format"]["properties"]["steps"] and "Groups: none" in m.requests[0]["messages"][-1]["content"]


def test_a_value_that_nobody_said_is_not_stored(net, model):  # noqa: F811
    c, _ = net
    model({"understood": "", "steps": [{"tool": "create_group", "name": "KT", "code": "MSG999"}]})
    t = tell(c, "arrange something for KT please, make it ready")
    assert rows(DeviceGroup) == [] and "You did not write MSG999" in t["answer"] and t["result"]["choices"] == ["Yes", "No"]
    assert "Created group KT" in tell(c, "yes", t["group_id"])["answer"] and rows(DeviceGroup)[0].code == "MSG999"


def test_a_broken_plan_changes_nothing(net, model):  # noqa: F811
    c, _ = net
    m = model("this is not JSON", {"understood": "", "steps": [{"tool": "drop_database"}]})
    t = tell(c, "arrange something for the guys please")
    assert "I am not sure" in t["answer"] and len(m.requests) == 2 and "not valid" in m.requests[1]["messages"][-1]["content"] and rows(Note) == []


def test_password_never_reaches_the_model_and_the_plan(net, model):  # noqa: F811
    c, _ = net
    m = model({"understood": "", "steps": [{"tool": "save_device", "name": "Core-R1", "vendor": "mikrotik", "device_type": "router", "ip": "127.0.9.1"}]})
    t = tell(c, "Core-R1 کو 127.0.9.1 پر مانیٹر کرو، user monitor password Rtr-Pass-77x")
    assert "Rtr-Pass-77x" not in json.dumps(m.requests) + json.dumps(t) and len(rows(NetworkDevice)) == 1


def test_an_external_model_never_sees_the_network(net, model, monkeypatch):  # noqa: F811
    from app.ai_engine import ollama
    outside = MockOllama()
    monkeypatch.setattr(ollama, "config", lambda: {"models": [{"provider": "openai", "url": outside.url, "model": "x", "think": False, "external": True, "key_enc": ""}], "embedding": ""})
    monkeypatch.setattr(agent, "_model_ready", lambda: True)
    c, _ = net
    g = tell(c, ADD)["group_id"]
    for q in ("Is anything unusual with Core-R1 compared to last week?", "Why is Core-R1 slow?", "arrange something for the guys please"):
        tell(c, q, g)
    assert outside.requests == []


# ---------------------------------------------------------------- reasoning
def test_why_is_it_down_gives_a_cause_evidence_and_next_steps(net):  # noqa: F811
    c, _ = net
    g = tell(c, ADD)["group_id"]
    tell(c, "Backup of SW-1 is SW-2", g)
    with system_session() as db:
        r1, sw = (db.scalar(select(NetworkDevice).where(NetworkDevice.name == n)) for n in ("Core-R1", "SW-1"))
        sw.status, sw.status_evidence, sw.status_checked_at = "DOWN", "No answer on port 8728", now()
        db.add(StatusHistory(group_id=g, target_type="device", target_id=sw.id, target_name="SW-1", state="DOWN", started_at=now()))
        for i in r1.interfaces:
            if i.name == "ether1":
                i.oper_up = False
        db.commit()
    a = tell(c, "Why is SW-1 down and what should I check?", g)["answer"]
    assert a.startswith("Most likely: The connection to Core-R1 is broken: Core-R1 ether1 is down") and "What to do next:\n1. Check cable, SFP" in a and "Backup: SW-2" in a and "only read" in a
    assert "login was changed" not in a        # it worked with this login before
    tell(c, "Core-R2 is a MikroTik router at 127.0.9.3, API user monitor password Rtr-Pass-77x", g)
    with system_session() as db:
        d = db.scalar(select(NetworkDevice).where(NetworkDevice.name == "Core-R2"))
        db.execute(text("DELETE FROM status_history WHERE target_id=:i"), {"i": d.id})
        d.status, d.status_evidence, d.status_checked_at, d.mgmt_address = "DOWN", "No answer", now(), "127.0.9.3"
        db.commit()
    c.put(f"/api/devices/{d.id}", json={"name": "Core-R2", "vendor": "mikrotik", "device_type": "router", "mgmt_address": "10.9.9.9", "access_method": "none"})
    assert "management address, access method was changed" in tell(c, "Why is Core-R2 down?", g)["answer"]
    with system_session() as db:
        db.execute(text("DELETE FROM network_devices WHERE name='Core-R2'"))
        db.commit()
    a = tell(c, "What is wrong with my network?", g)["answer"]
    assert "1 device of 2 is down" in a and "Core-R1 ether1" in a
    with system_session() as db:
        for d in db.scalars(select(NetworkDevice)):
            d.status = "HEALTHY"
        db.commit()
    assert "I found nothing wrong with Core-R1" in tell(c, "Why is Core-R1 slow?", g)["answer"]


def test_model_explanation_is_used_only_if_it_adds_no_facts(net, model):  # noqa: F811
    c, _ = net
    g = tell(c, ADD)["group_id"]
    model("Core-R1 looks healthy: nothing in the last reading points to a problem.")
    assert tell(c, "Why is Core-R1 slow?", g)["answer"].startswith("Core-R1 looks healthy")
    model("The cause is Core-R9 at 10.1.1.1.")
    assert "Core-R9" not in tell(c, "Why is Core-R1 slow?", g)["answer"]


def test_search_finds_the_meaning(login, world, monkeypatch):
    """SIMULATED embedding: words of the same meaning get the same direction. Shows index, privacy and update, not the quality of a real model."""
    from app.ai_engine import ollama
    same = {"fuel": 0, "diesel": 0, "generator": 0, "holiday": 1, "leave": 1, "eid": 1}
    monkeypatch.setattr(ollama, "status", lambda: {"running": True, "installed": False, "model": "", "embedding": {"model": "bge-m3", "installed": True}})
    monkeypatch.setattr(ollama, "embed", lambda ts: [[sum(k in t.lower() for k, g in same.items() if g == i) + 0.01 for i in range(2)] for t in ts])
    a, root = login("eng_a"), login("root")
    tell(a, "Remember that the diesel tank at the tower was filled on Monday", world["a"])
    assert "diesel tank" in tell(a, "When did we last get fuel?", world["a"])["answer"]
    assert "diesel tank" not in tell(root, "When did we last get fuel?", world["a"])["answer"] and rows(Embedding)[0].private is True


def test_waiting_instruction_can_be_taken_back(login, world):
    a, b = login("eng_a"), login("eng_b")
    i = a.post("/api/agent/tasks", json={"text": A, "group_id": world["a"]}).json()["id"]
    assert b.post(f"/api/agent/tasks/{i}/cancel").status_code == 404
    assert a.post(f"/api/agent/tasks/{i}/cancel").json()["status"] == "cancelled"
    with system_session() as db:
        assert agent.claim(db) is None
    assert rows(DeviceGroup) == [] and rows(Organization) == []
