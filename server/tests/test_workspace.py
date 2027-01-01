"""What a client can store, find again and be reminded of."""
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select, update

from app.core.config import get_settings
from app.core.redact import clean, redact
from app.database.session import system_session
from app.models import Conversation, ConversationMessage, DeviceInterface, Reminder, ReminderNotification, Secret, Tenant, now
from app.monitoring import worker
from app.services.reminders import next_due, process

from .conftest import draft
from .mocks import MockOllama
from .test_tenants import NEW, account

WG = "PrivateKey = " + "A" * 43 + "="


@pytest.fixture
def c(login, world):
    return account(login("root"), "Fiber Zone Ltd", "fiberzone")


def test_profile_with_own_fields(c):
    r = c.put("/api/workspace", json={"contact_name": "Ali", "email": "noc@example.com", "custom": {"NTN": "123", "Support hours": "24/7"}})
    assert r.status_code == 200 and c.get("/api/workspace").json()["custom"] == {"NTN": "123", "Support hours": "24/7"}
    assert c.put("/api/workspace", json={"email": "nonsense"}).status_code == 422


def test_own_fields_on_records(c):
    g = c.gid
    for path, body in (("locations", {"name": "L"}), ("lans", {"cidr": "10.1.0.0/24"}), ("devices", {"name": "D"}), ("services", {"name": "S"}), ("wireguard/sites", {"name": "W"})):
        r = c.post(f"/api/{path}?group_id={g}", json={**body, "custom": {"Rack": "B4"}})
        assert r.json()["custom"] == {"Rack": "B4"}, path
        assert c.post(f"/api/{path}?group_id={g}", json={**body, "custom": {"k": WG}}).status_code == 422
    t = c.post(f"/api/transmissions?group_id={g}", json=draft(custom={"Circuit": "PTCL-9"})).json()
    assert c.get(f"/api/clients/{t['client_id']}/transmission").json()["draft"]["custom"] == {"Circuit": "PTCL-9"}


def test_interfaces_by_hand_survive_a_device_reading(lab, world):
    a, cid, devs, r = lab
    sw = devs["SW-1"]
    assert a.put(f"/api/devices/{sw}/interfaces", json={"name": "console0", "addresses": ["10.3.0.1/24"], "vlans": [10]}).status_code == 200
    worker.cycle(0)
    d = a.get(f"/api/devices/{sw}").json()
    assert {i["name"]: i["source"] for i in d["interfaces"]} == {"console0": "manual", "ether1": "device", "ether5": "device"}
    assert "10.3.0.1/24" in {x["address"] for x in d["addresses"]}
    assert a.put(f"/api/devices/{sw}/interfaces", json={"name": "ether1"}).status_code == 409
    with system_session() as db:
        assert db.scalar(select(DeviceInterface.id).where(DeviceInterface.name == "console0"))


def test_secrets(c):
    s = c.post(f"/api/secrets?group_id={c.gid}", json={"name": "WG Wazirabad", "kind": "wireguard_private_key", "secret": "S3cr3tKeyValue"}).json()
    assert "secret_enc" not in s and "S3cr3t" not in c.get(f"/api/secrets?group_id={c.gid}").text
    r = c.post(f"/api/secrets/{s['id']}/view", json={"password": NEW})      # nobody gets it back, also with the right password
    assert r.status_code == 410 and "Replace" in r.json()["detail"] and "S3cr3t" not in r.text
    from app.core.crypto import decrypt
    with system_session() as db:
        old = db.scalar(select(Secret.secret_enc))
        assert "S3cr3t" not in old and decrypt(old) == "S3cr3tKeyValue"
    r = c.put(f"/api/secrets/{s['id']}", json={"name": "WG Wazirabad", "kind": "wireguard_private_key", "secret": "N3wKeyValue"})
    with system_session() as db:
        assert r.status_code == 200 and "N3w" not in r.text and decrypt(db.scalar(select(Secret.secret_enc))) == "N3wKeyValue"
    assert "S3cr3t" not in (log := c.get("/api/workspace/activity").text) and "N3w" not in log


def test_documents(c):
    g = c.gid
    up = lambda name, data: c.post(f"/api/documents?group_id={g}", files={"file": (name, data)})  # noqa: E731
    d = up("../../splice plan.txt", b"Splice at Alipur Chowk joint 7").json()
    assert d["filename"] == ".._.._splice plan.txt" and d["searchable"]
    r = c.get(f"/api/documents/{d['id']}/download")
    assert r.content.startswith(b"Splice") and r.headers["content-type"] == "application/octet-stream" and r.headers["content-disposition"].startswith("attachment")
    assert up("x.html", b"<script>").status_code == 422 and up("x.txt", b"").status_code == 422
    assert up("wg0.conf", f"[Interface]\n{WG}".encode()).status_code == 422
    assert [x["kind"] for x in c.get(f"/api/information?group_id={g}&q=Alipur joint").json()] == ["document"]


def test_incident_history(c):
    g = c.gid
    i = c.post(f"/api/incidents?group_id={g}", json={"title": "Fibre cut", "severity": "major"}).json()
    c.post(f"/api/incidents/{i['id']}/updates", json={"text": "Team on site"})
    r = c.put(f"/api/incidents/{i['id']}", json={"title": "Fibre cut", "severity": "major", "status": "resolved"}).json()
    assert r["resolved_at"] and r["occurred_at"][:19] == i["occurred_at"][:19]
    x = c.get(f"/api/incidents?group_id={g}").json()[0]
    assert [u["text"] for u in x["updates"]] == ["Team on site", "Status changed from open to resolved"]


# ---------------------------------------------------------------- reminders
def d(*a):
    return datetime(*a, tzinfo=UTC)


@pytest.mark.parametrize("due,repeat,day,after,want", [
    (d(2026, 1, 1, 9), "daily", None, d(2026, 1, 1, 10), d(2026, 1, 2, 9)),
    (d(2026, 1, 1, 9), "weekly", None, d(2026, 1, 20), d(2026, 1, 22, 9)),
    (d(2026, 1, 31, 9), "monthly", 31, d(2026, 1, 31, 10), d(2026, 2, 28, 9)),
    (d(2026, 2, 28, 9), "monthly", 31, d(2026, 2, 28, 10), d(2026, 3, 31, 9)),   # back to the 31st
    (d(2024, 2, 29, 9), "yearly", 29, d(2024, 3, 1), d(2025, 2, 28, 9)),
])
def test_next_date(due, repeat, day, after, want):
    assert next_due(due, repeat, day, after) == want


def test_reminder_fires_on_the_server_without_any_client(c):
    past, future = (now() + timedelta(days=x) for x in (-1, 5))
    r1 = c.post(f"/api/reminders?group_id={c.gid}", json={"title": "Renew certificate", "kind": "expiry", "due_at": past.isoformat(), "repeat": "monthly"}).json()
    c.post(f"/api/reminders?group_id={c.gid}", json={"title": "Later", "due_at": future.isoformat()})
    assert c.post(f"/api/reminders?group_id={c.gid}", json={"title": "No zone", "due_at": "2030-01-01T09:00:00"}).status_code == 422
    c.post("/api/auth/logout")
    with system_session() as db:
        assert process(db) == 1 and process(db) == 0  # once, not in every cycle
    c.post("/api/auth/login", json={"username": "fiberzone", "password": NEW})
    n = c.get("/api/reminder-notifications").json()
    assert [(x["text"], x["group"]) for x in n] == [("Renew certificate", "Main network")]
    with system_session() as db:  # still open a day later: reminded again
        db.execute(update(ReminderNotification).values(created_at=now() - timedelta(hours=25)))
        db.commit()
        assert process(db) == 1
    done = c.post(f"/api/reminders/{r1['id']}/done").json()
    assert done["status"] == "pending" and datetime.fromisoformat(done["due_at"]) > now() and done["completed_by"] == "fiberzone"
    assert c.get("/api/reminder-notifications").json() == []
    row = next(x for x in c.get(f"/api/reminders?group_id={c.gid}").json() if x["id"] == r1["id"])
    assert len(row["notifications"]) == 2 and all(x["seen_by"] == "fiberzone" for x in row["notifications"])  # history is kept


def test_no_reminders_for_a_disabled_account(c):
    c.post(f"/api/reminders?group_id={c.gid}", json={"title": "Old", "due_at": (now() - timedelta(hours=1)).isoformat()}).raise_for_status()
    with system_session() as db:
        for status, sent in (("disabled", 0), ("suspended", 1)):
            db.execute(update(Tenant).where(Tenant.name == "Fiber Zone Ltd").values(status=status))
            db.commit()
            assert process(db) == sent


def test_snooze_and_cancel(c):
    r = c.post(f"/api/reminders?group_id={c.gid}", json={"title": "x", "due_at": "2020-01-01T00:00:00Z"}).json()
    s = c.post(f"/api/reminders/{r['id']}/snooze").json()
    assert datetime.fromisoformat(s["due_at"]) > now() + timedelta(hours=23)
    c.post(f"/api/reminders/{r['id']}/cancel")
    with system_session() as db:
        db.execute(update(Reminder).values(due_at=now() - timedelta(days=1)))
        db.commit()
        assert process(db) == 0


# ---------------------------------------------------------------- memory and assistant (MOCK model)
def tool(name, **args):
    return {"content": "", "tool_calls": [{"function": {"name": name, "arguments": args}}]}


def test_questions_about_earlier_information(c, monkeypatch):
    g = c.gid
    dr = draft("Azam Fiber", location="Branch A")
    dr["backup"]["vlan"] = None
    c.post(f"/api/transmissions?group_id={g}&allow_incomplete=true", json=dr)
    c.post(f"/api/incidents?group_id={g}", json={"title": "Fibre cut at Alipur", "occurred_at": (now() - timedelta(days=6)).isoformat()})
    c.post(f"/api/incidents?group_id={g}", json={"title": "Old outage", "occurred_at": (now() - timedelta(days=90)).isoformat()})
    c.post(f"/api/notes?group_id={g}", json={"title": "Alipur joint", "body": "Key at the shop. password: hunter22"})
    c.post(f"/api/secrets?group_id={g}", json={"name": "Router login", "secret": "hunter33"})
    m = MockOllama(tool("get_backup_transmission", client="Branch A"), tool("list_incidents", days=10), tool("missing_information"),
                   tool("search_information", query="Alipur"), {"content": "Summary"})
    monkeypatch.setattr(get_settings(), "ollama_url", m.url)
    r = c.post(f"/api/assistant/ask?group_id={g}", json={"question": "My password is hunter44. What did I report last week?"}).json()
    sent = str(m.requests)
    assert "MikroTik-2" in sent and "Fibre cut at Alipur" in sent and "Old outage" not in sent and "Backup: VLAN" in sent
    assert not [x for x in ("hunter22", "hunter33", "hunter44") if x in sent]  # no password reaches the model
    chat = c.get(f"/api/conversations/{r['conversation_id']}").json()
    assert [x["role"] for x in chat["messages"]] == ["user", "assistant"] and "hunter44" not in str(chat) and chat["messages"][1]["content"].startswith("Summary\n\nWarning: your message seems to contain a password")


def test_conversations_are_private_and_can_be_turned_off(c, login, monkeypatch):
    g = c.gid
    m = MockOllama(*({"content": f"answer {n}"} for n in range(6)))
    monkeypatch.setattr(get_settings(), "ollama_url", m.url)

    def ask(client=c, **kw):
        return client.post(f"/api/assistant/ask?group_id={g}", json={"question": "hello there", **kw}).json()["conversation_id"]
    cid = ask()
    assert ask(conversation_id=cid) == cid and len(c.get(f"/api/conversations/{cid}").json()["messages"]) == 4
    assert login("root").get(f"/api/conversations/{cid}").status_code == 404  # not even the administrator
    c.put("/api/workspace", json={"save_conversations": False})
    assert ask() is None
    assert c.delete(f"/api/conversations/{cid}").status_code == 204 and c.get(f"/api/conversations?group_id={g}").json() == []
    c.put("/api/workspace", json={"save_conversations": True})
    ask()
    with system_session() as db:
        db.execute(update(Conversation).values(updated_at=now() - timedelta(days=91)))
        db.commit()
        worker.cleanup(db)
        assert db.scalar(select(ConversationMessage.id)) is None  # retention


def test_missing_information(c):
    c.post(f"/api/transmissions?group_id={c.gid}&allow_incomplete=true", json=draft(backup={}))
    rows = {r["name"]: r["missing"] for r in c.get(f"/api/missing-information?group_id={c.gid}").json()}
    assert rows["Azam Fiber"] == ["No backup path is recorded"] and "management address" in rows["MikroTik-1"]


def test_redaction():
    assert redact("password: abc123 ok") == "password: [removed] ok" and redact("pre-shared key = xyz") == "pre-shared key = [removed]"
    assert "MIIE" not in redact("-----BEGIN RSA PRIVATE KEY-----\nMIIE\n-----END RSA PRIVATE KEY-----")
    assert clean({"SNMP community": "public", "Rack": "B4", "x": ["token=abc"]}) == {"SNMP community": "[removed]", "Rack": "B4", "x": ["token=[removed]"]}
    assert redact("The primary path uses VLAN 100") == "The primary path uses VLAN 100"
