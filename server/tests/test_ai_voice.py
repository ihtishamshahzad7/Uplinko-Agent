"""The language model is a MOCK here: these tests check what the backend does with model output, not model quality."""
import json

import pytest

from app.ai_engine import agent, tools
from app.core.config import get_settings
from app.voice_engine import engine

from .conftest import draft
from .mocks import MockOllama

EN = "Azam Fiber primary goes from MikroTik One to Cisco Switch One on VLAN 100. Backup is MikroTik Two to Cisco Switch Two."
ROMAN = "Azam Fiber ki primary transmission MikroTik One se Cisco Switch One tak jati hai. VLAN 100 use hoti hai. Backup MikroTik Two se Cisco Switch Two tak."
UR = "اعظم فائبر کی پرائمری ٹرانسمیشن مائیکروٹک ون سے سسکو سوئچ ون تک ہے۔ وی لین ۱۰۰ ہے۔"
HI = "आज़म फाइबर की प्राइमरी मिक्रोटिक वन से सिस्को स्विच वन तक है। वीलैन १०० है।"


def extraction(**kw):
    x = {"client": "Azam Fiber", "location": None, "group": None, "uncertain": [],
         "primary": {"hops": [{"device": "MikroTik One"}, {"device": "Cisco Switch One"}], "vlan": 100, "lan": None, "next_hop": None},
         "backup": {"hops": [{"device": "MikroTik Two"}, {"device": "Cisco Switch Two"}], "vlan": None, "lan": None, "next_hop": None}}
    x.update(kw)
    return {"content": json.dumps(x)}


@pytest.fixture
def ai(monkeypatch):
    def start(*messages):
        m = MockOllama(*messages)
        monkeypatch.setattr(get_settings(), "ollama_url", m.url)
        return m
    return start


@pytest.mark.parametrize("text", [EN, ROMAN, UR, HI])
def test_extraction_to_confirmed_record(login, world, ai, text):
    ai(extraction())
    c = login("eng_a")
    r = c.post(f"/api/voice/extract?group_id={world['a']}", json={"text": text})
    assert r.status_code == 200, r.text
    body = r.json()
    assert not [i for i in body["issues"] if i["level"] == "error"]  # digits in Urdu and Hindi script are recognised
    assert c.get(f"/api/clients?group_id={world['a']}").json() == []  # nothing is saved before confirmation
    assert c.post(f"/api/transmissions?group_id={world['a']}", json=body["draft"]).status_code == 409  # incomplete
    s = c.post(f"/api/transmissions?group_id={world['a']}&allow_incomplete=true", json=body["draft"])
    assert s.status_code == 201 and s.json()["verification_state"] == "UNVERIFIED"


def test_invented_vlan_is_blocked(login, world, ai):
    x = json.loads(extraction()["content"])
    x["backup"]["vlan"] = 777
    ai({"content": json.dumps(x)})
    r = login("eng_a").post(f"/api/voice/extract?group_id={world['a']}", json={"text": EN}).json()
    assert ("error", "backup.vlan") in {(i["level"], i["field"]) for i in r["issues"]}


def test_ambiguous_device_and_other_group(login, world, ai):
    c = login("eng_a")
    c.post(f"/api/transmissions?group_id={world['a']}", json=draft())
    x = json.loads(extraction(group="Masjid Group")["content"])
    x["primary"]["hops"][0]["device"] = "Mikrotek 1"
    ai({"content": json.dumps(x)})
    r = c.post(f"/api/voice/extract?group_id={world['a']}", json={"text": EN}).json()
    levels = {(i["level"], i["field"]) for i in r["issues"]}
    assert ("question", "primary.hops.0") in levels and ("warning", "group") in levels


def test_unusable_model_output(login, world, ai):
    ai({"content": "sorry"})
    assert login("eng_a").post(f"/api/voice/extract?group_id={world['a']}", json={"text": EN}).status_code == 503


def test_assistant_answers_from_tools(login, world, ai):
    c = login("eng_a")
    c.post(f"/api/transmissions?group_id={world['a']}", json=draft())
    m = ai({"content": "", "tool_calls": [{"function": {"name": "get_primary_transmission", "arguments": {"client": "azam fiber"}}},
                                          {"function": {"name": "get_backup_transmission", "arguments": {"client": "azam fiber"}}}]},
           {"content": "Both paths are shown."})
    r = c.post(f"/api/assistant/ask?group_id={world['a']}", json={"question": "Azam Fiber ki dono transmissions dikhao"}).json()
    assert r["answer"] == "Both paths are shown." and r["grounded"] and r["topologies"][0]["client"] == "Azam Fiber"
    sent = [json.loads(x["content"]) for x in m.requests[1]["messages"] if x["role"] == "tool"]
    assert [s["vlan"] for s in sent] == [100, 200]
    assert {t["function"]["name"] for t in m.requests[0]["tools"]} == set(tools.REGISTRY)


def test_model_cannot_leave_its_group_or_tools(login, world, ai):
    login("eng_a").post(f"/api/transmissions?group_id={world['a']}", json=draft())
    m = ai({"content": "", "tool_calls": [{"function": {"name": "get_primary_transmission", "arguments": {"client": "Azam Fiber", "group_id": world["a"]}}},
                                          {"function": {"name": "run_shell", "arguments": {"cmd": "id"}}},
                                          {"function": {"name": "get_vlan_information", "arguments": {"vlan": "x"}}}]}, {"content": "ok"})
    r = login("eng_b").post(f"/api/assistant/ask?group_id={world['b']}", json={"question": "show Azam"}).json()
    assert r["topologies"] == [] and not any(t["ok"] for t in r["tools"])
    sent = " ".join(x["content"] for x in m.requests[1]["messages"] if x["role"] == "tool")
    assert "No exact match" in sent and "Unknown tool" in sent and "Invalid arguments" in sent and "MikroTik" not in sent


def test_all_tools_run_and_are_audited(login, world, ai, monkeypatch):
    monkeypatch.setattr(agent, "MAX_STEPS", 12)
    c = login("eng_a")
    c.post(f"/api/transmissions?group_id={world['a']}", json=draft())
    args = {"search_client": {"query": "azam"}, "get_client_details": {"client": "Azam Fiber"}, "get_device_status": {"device": "MikroTik-1"},
            "get_interface_status": {"device": "MikroTik-1"}, "get_device_card": {"device": "MikroTik-1"}, "get_interface_traffic": {"device": "MikroTik-1"}, "get_vlan_information": {"vlan": 100}, "validate_transmission": {"client": "Azam Fiber"},
            "get_primary_transmission": {"client": "Azam Fiber"}, "get_backup_transmission": {"client": "Azam Fiber"},
            "check_failover": {"client": "Azam Fiber"}, "changes_since_healthy": {"client": "Azam Fiber"}, "list_transmissions": {"location": "Wazirabad"},
            "search_information": {"query": "fiber"}, "prepare_voice_record": {"text": EN}}
    names = list(tools.REGISTRY)
    call = [{"function": {"name": n, "arguments": args.get(n, {})}} for n in names]
    i = names.index("prepare_voice_record")
    ai(*({"content": "", "tool_calls": call[n:min(n + 6, i)]} for n in range(0, i, 6)), {"content": "", "tool_calls": call[i:]}, extraction(), {"content": "ok"})
    r = c.post(f"/api/assistant/ask?group_id={world['a']}", json={"question": "everything"}).json()
    assert [(t["tool"], t["ok"]) for t in r["tools"]] == [(n, True) for n in names]
    log = c.get(f"/api/audit?group_id={world['a']}").json()
    assert len([x for x in log if x["action"] == "ai_tool"]) == len(names)


def test_answer_without_model(login, world):
    c = login("eng_a")
    c.post(f"/api/transmissions?group_id={world['a']}", json=draft())
    r = c.post(f"/api/assistant/ask?group_id={world['a']}", json={"question": "Azam Fiber ki transmission dikhao"}).json()
    assert r["ai"] is False and "MikroTik-1" in r["answer"] and r["topologies"]
    assert c.post(f"/api/assistant/ask?group_id={world['a']}", json={"question": "hello"}).status_code == 503


def test_transcription_flow(login, world, monkeypatch, ai):
    """MOCK speech model."""
    monkeypatch.setattr(engine, "transcribe", lambda data, vocab: {"text": ROMAN, "language": "ur", "probability": .9, "duration": 5, "model": "mock"})
    ai(extraction())
    c = login("eng_a")
    r = c.post(f"/api/voice/transcribe?group_id={world['a']}", files={"file": ("a.webm", b"x")}).json()
    e = c.post(f"/api/voice/extract?group_id={world['a']}&session_id={r['session_id']}", json={"text": r["text"]}).json()
    s = c.post(f"/api/transmissions?group_id={world['a']}&allow_incomplete=true&voice_session_id={r['session_id']}", json=e["draft"])
    assert s.status_code == 201 and s.json()["source"] == "voice"


def test_missing_speech_model_is_explained(login, world, tmp_path, monkeypatch):
    monkeypatch.setattr(get_settings(), "whisper_dir", str(tmp_path))
    engine._model.cache_clear()
    r = login("eng_a").post(f"/api/voice/transcribe?group_id={world['a']}", files={"file": ("a.wav", b"x")})
    assert r.status_code == 503 and "not installed" in r.json()["detail"]


def test_failover_and_change_tools(lab, world):
    """No model involved: the facts these tools give the model."""
    from app.auth.deps import set_scope
    from app.database.session import _factory
    from app.models import User
    from app.monitoring import worker
    c, cid, devs, r = lab
    worker.cycle(0)
    r["SW-1"].port_down("ether5")
    worker.cycle(1)
    with _factory()() as db:
        user = db.query(User).filter_by(username="eng_a").one()
        user.visible_groups = {world["a"]}
        set_scope(db, [world["a"]], False)
        ctx = tools.Ctx(db, user, world["a"])
        f = tools.call(ctx, "check_failover", {"client": "Azam Fiber"})
        assert f["result"] == "Primary down, backup healthy" and f["last_failover_check"]["backup_read_again_at_that_moment"]
        ch = tools.call(ctx, "changes_since_healthy", {"client": "Azam Fiber"})["paths"][0]
        assert ch["status"] == "DOWN" and any("SW-1 ether5: HEALTHY to DOWN" in e for e in ch["events"])
        al = tools.call(ctx, "get_open_alerts", {})["alerts"]
        assert any("Azam Fiber (primary)" in a["affected"] for a in al if a["event"] == "Interface down")
        assert tools.call(ctx, "get_groups_overview", {})["groups"] == [{"group": "Fiber Zone", "paths_by_status": {"DOWN": 1, "HEALTHY": 1}}]
        assert tools.call(ctx, "list_transmissions", {"status": "DOWN"})["total"] == 1
