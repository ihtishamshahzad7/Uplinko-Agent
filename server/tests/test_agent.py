"""The instruction workflow: understand, check, store, find what is missing, collect, organize, report, answer later.

Real: PostgreSQL, the API, the connectors, the schedule. SIMULATED: routers (RouterOS wire format) and the language model. There is no model in
most of these tests on purpose: the workflow must not depend on it."""
import json
import time

import pytest
from sqlalchemy import func, select, text

from app.core.crypto import decrypt
from app.database.session import system_session
from app.models import AgentTask, Alert, AuditLog, DeviceCredential, DeviceInterface, DeviceLink, IpAddress, NetworkDevice, Note, Secret, Vlan, WireguardPeer, WireguardSite
from app.services import agent

from .mocks import ROUTER, Growing, MockOllama, MockRouter

PW = "Rtr-Pass-77x"
WG_KEY, WG_PUB = "QMmxZ2qv0yq3kZb1yq0r5l3o5w8pD0oYx0hVdJ2mW3Y=", "HIgo9xNzJMWLKASShiTqIybxZ0U3wGLiUeJ1PKf8ykw="


@pytest.fixture
def net(login, world, allow_loopback, monkeypatch):
    """An administrator with no network at all, and a small network of simulated routers: R1 - SW - R2, and R1 also reports a device that nobody has entered."""
    import ipaddress

    from app import connectors
    monkeypatch.setattr(connectors, "icmp", lambda a: False)
    monkeypatch.setattr(agent, "icmp", lambda a: False)
    monkeypatch.setattr(agent, "SECOND_READING", 1.2)
    monkeypatch.setattr(agent, "is_authorized", lambda a, nets: any(ipaddress.ip_address(a) in ipaddress.ip_network(n) for n in nets))
    monkeypatch.setattr(agent, "_model_ready", lambda: False)
    with system_session() as db:  # the agent has to begin with nothing
        db.execute(text("DELETE FROM groups"))
        db.commit()

    def make(n, name, near):
        d = {k: list(v) for k, v in ROUTER.items()}
        d["/system/identity/print"] = [{"name": name}]
        ports = [{"name": p, "type": "ether", "running": r, "disabled": "false", "rx-byte": "1000", "tx-byte": "2000"} for p, r in (("ether1", "true"), ("ether2", "true"), ("ether5", "false"))]
        d["/interface/print"] = Growing(ports)
        d["/interface/vlan/print"] = [{"name": "v100", "vlan-id": "100", "interface": "ether1"}]
        d["/interface/bridge/vlan/print"] = []
        d["/ip/address/print"] = [{"address": f"10.20.{n}.1/24", "interface": "ether1"}]
        d["/ip/arp/print"] = [{"address": f"10.20.{n}.50", "mac-address": "AA:BB:CC:00:00:50", "interface": "ether1"}]
        d["/ip/neighbor/print"] = [{"interface": a, "identity": b, "interface-name": c, "address": e, "platform": f, "discovered-by": "lldp"} for a, b, c, e, f in near]
        return MockRouter(user="monitor", password=PW, data=d, host=f"127.0.9.{n}", port=8728)
    r = {"Core-R1": make(1, "Core-R1", [("ether1", "SW-1", "ether1", "127.0.9.2", "MikroTik"), ("ether2", "OLT-Gujrat", "ge1", "10.99.0.7", "Huawei MA5800")]),
         "SW-1": make(2, "SW-1", [("ether1", "Core-R1", "ether1", "127.0.9.1", "MikroTik")]), "Core-R2": make(3, "Core-R2", [])}
    yield login("root"), r
    for m in r.values():
        m.close()


def tell(c, words, group=None, ok=201, **kw):
    """Give an instruction over the API, let the server work, read the result over the API."""
    r = c.post("/api/agent/tasks", json={"text": words, "group_id": group, **kw})
    assert r.status_code == ok, r.text
    if ok != 201:
        return r.json()
    assert r.json()["status"] == "pending"
    with system_session() as db:
        while tid := agent.claim(db):
            agent.run(tid)
    t = c.get(f"/api/agent/tasks/{r.json()['id']}").json()
    assert t["status"] in ("answered", "completed", "partial", "failed") and all(s["state"] != "running" for s in t["steps"]), t
    return t


def rows(model, *where):
    with system_session() as db:
        return list(db.scalars(select(model).where(*where).order_by(model.id)))


ADD = f"Add MikroTik router Core-R1 at 127.0.9.1, API user monitor password {PW}, and MikroTik switch SW-1 at 127.0.9.2, API user monitor password {PW}"
COLLECT = ("Collect and organize all available information about my Core Network, including routers, switches, OLTs, interfaces, IP addresses, traffic statistics, "
           "connections and related network information.")


def test_acceptance_one_instruction_from_words_to_later_answers(net):
    c, routers = net
    assert c.get("/api/groups").json() == []
    # 0. With nothing stored it creates the network and says what it needs. It invents nothing.
    t = tell(c, COLLECT)
    g = t["group_id"]
    assert t["status"] == "partial" and t["group"] == "Core Network" and "no devices yet" in t["answer"] and "[removed]" not in t["answer"] and [x["name"] for x in c.get("/api/groups").json()] == ["Core Network"]
    assert rows(NetworkDevice) == []
    # Two devices are given in one sentence, with their logins.
    t = tell(c, ADD, g)
    assert "Core-R1" in t["answer"] and "Monitoring is on for Core-R1, SW-1" in t["answer"], t["answer"]
    devs = {d.name: d for d in rows(NetworkDevice)}
    assert set(devs) == {"Core-R1", "SW-1"} and all(d.collected_at and d.polling_enabled and d.source == "chat" and d.verification_state == "VERIFIED" for d in devs.values())

    # 1. One instruction. 2. The stored records are checked first. 3. What is missing is named. 4. The devices are read.
    before = len(routers["Core-R1"].commands)
    t = tell(c, COLLECT, g)
    steps = {s["text"]: s["detail"] for s in t["steps"]}
    assert steps["Checking what is already stored"].startswith("2 devices, ") and "2 devices can be read" in steps["Finding what is missing"], steps
    assert len(routers["Core-R1"].commands) > before and {x["device"]: x["ok"] for x in t["result"]["read"]} == {"Core-R1": True, "SW-1": True}
    # Nothing that could change a device was sent.
    assert all(x.endswith("/print") for r in routers.values() for x in r.commands), {x for r in routers.values() for x in r.commands}

    # 5. Saved in the central database, with source, time and verification.
    with system_session() as db:
        assert db.scalar(select(func.count()).select_from(DeviceInterface)) >= 6
        i = db.scalar(select(DeviceInterface).where(DeviceInterface.device_id == devs["Core-R1"].id, DeviceInterface.name == "ether1"))
        assert (i.source, i.verification_state) == ("device", "VERIFIED") and i.last_verified_at and i.rx_bps > 0 and i.tx_bps > i.rx_bps
        assert db.scalar(select(IpAddress.address).where(IpAddress.device_id == devs["Core-R1"].id)) == "10.20.1.1/24"
        # Both ends report the same cable: one record, not two. And a device that nobody entered is found.
        found = [(x.interface, x.other_name, x.protocol, x.verification_state) for x in db.scalars(select(DeviceLink))]
        assert len(found) == 2 and ("ether2", "OLT-Gujrat", "mndp", "VERIFIED") in found and {("ether1", "SW-1", "mndp", "VERIFIED"), ("ether1", "Core-R1", "mndp", "VERIFIED")} & set(found), found
        olt = db.scalar(select(NetworkDevice).where(NetworkDevice.name == "OLT-Gujrat"))
        assert (olt.source, olt.verification_state, olt.access_method, olt.polling_enabled, olt.vendor, olt.device_type, olt.mgmt_address) == ("neighbor", "UNVERIFIED", "none", False, "huawei_olt", "olt", "10.99.0.7")
        assert "MNDP: seen by Core-R1 ether2" in olt.source_ref
    assert "OLT-Gujrat: management address" not in t["answer"] and "OLT-Gujrat: access method and login" in t["answer"] and t["status"] == "partial"

    # A second run makes no copies.
    count = {m: len(rows(m)) for m in (NetworkDevice, DeviceInterface, IpAddress, DeviceLink, Vlan)}
    tell(c, COLLECT, g)
    assert count == {m: len(rows(m)) for m in count}

    # 6. A client that starts again (a new session) still finds everything, the task and its result included.
    from fastapi.testclient import TestClient

    from app.main import app

    from .conftest import PASSWORD
    again = TestClient(app, headers={"X-Requested-With": "uplinko"})
    again.post("/api/auth/login", json={"username": "root", "password": PASSWORD})
    assert len(again.get("/api/agent/tasks").json()) == 4 and len(again.get(f"/api/devices?group_id={g}").json()) == 3

    # 7. Follow-up questions are answered from the records, with their source and age.
    a = tell(again, "Which switch is connected to Core-R1?", g)["answer"]
    assert ("Core-R1 ether1 ↔ SW-1 ether1 (MNDP, last seen [[" in a or "SW-1 ether1 ↔ Core-R1 ether1 (MNDP, last seen [[" in a) and "OLT-Gujrat" in a
    a = tell(again, "What is its IP address?", g)["answer"]  # "its" = the device of the question before
    assert "127.0.9.1" in a and "ether1: 10.20.1.1/24" in a
    assert "Mbps" in tell(again, "Show the traffic of Core-R1", g)["answer"]
    assert "never read" in tell(again, "What information is missing from this network?", g)["answer"]
    assert "MAC AA:BB:CC:00:00:50" in tell(again, "where is 10.20.1.50?", g)["answer"]
    assert "last checked [[" in tell(again, "When was Core-R1 last checked?", g)["answer"]
    a = tell(again, "Which devices belong to Core Network?", g)["answer"]
    assert "Devices in Core Network: 3" in a

    # 8. What is not there is not invented.
    a = tell(again, "What is the IP address of Core-R9?", g)["answer"]
    assert a.startswith("Core-R9 is not stored in Core Network.") and "I do not guess" in a
    assert tell(again, "What is the serial number of the moon?", g)["answer"].startswith("I have nothing stored about this")
    assert "none" not in tell(again, "Show the interfaces of OLT-Gujrat", g)["answer"].lower().split("reported")[0]


def test_the_background_process_takes_tasks_up_and_reports_progress(net, monkeypatch):
    c, routers = net
    r = agent.Runner(2)
    seen = []
    old = agent._update
    monkeypatch.setattr(agent, "_update", lambda tid, **v: (seen.append(v), old(tid, **v)))
    r.start()
    try:
        tid = c.post("/api/agent/tasks", json={"text": ADD}).json()["id"]
        end = time.monotonic() + 25
        while (t := c.get(f"/api/agent/tasks/{tid}").json())["status"] in ("pending", "running") and time.monotonic() < end:
            time.sleep(0.1)
    finally:
        r.close()
    assert t["status"] == "completed" and t["started_at"] and t["finished_at"], t
    assert any(s["state"] == "running" and s["text"].startswith("Reading 2 devices") for v in seen for s in v.get("steps", []))


def test_an_interrupted_task_is_done_again_and_makes_no_copies(net):
    c, _ = net
    tid = c.post("/api/agent/tasks", json={"text": ADD}).json()["id"]
    with system_session() as db:
        assert agent.claim(db) == tid and agent.claim(db) is None
        db.execute(text("UPDATE agent_tasks SET lease_until = now() - interval '1 second'"))  # its process died
        db.commit()
        assert agent.claim(db) == tid
        agent.run(tid)
        agent.run(tid)
        assert db.get(AgentTask, tid).attempts == 2
    assert len(rows(NetworkDevice)) == 2 and len(rows(DeviceCredential)) == 2
    with system_session() as db:
        db.execute(text("UPDATE agent_tasks SET attempts = 4"))
        db.commit()
        agent.run(tid)
        db.expire_all()
        assert db.get(AgentTask, tid).status == "failed"


# ---------------------------------------------------------------- passwords
def test_passwords_go_encrypted_to_their_device_and_nowhere_else(net, monkeypatch):
    c, _ = net
    m = MockOllama(*[{"content": json.dumps({"questions": []})}] * 5)
    from app.core.config import get_settings
    monkeypatch.setattr(get_settings(), "ollama_url", m.url)
    monkeypatch.setattr(agent, "_model_ready", lambda: True)
    t = tell(c, f"MikroTik Core-R1 127.0.9.1 api monitor/{PW}\nSW-7 Cisco 10.7.0.7 snmp community comm-Zq81\nCore-R3 huawei 10.7.0.9 snmpv3 user mon auth sha256 AuthPw-9911 priv aes128 PrivPw-7722\n"
                "My Zabbix server password is Zbx-Pw-5500. The network cabinet in Gujrat has a new lock since Friday")
    g = t["group_id"]
    creds = {d.name: x for x in rows(DeviceCredential) for d in rows(NetworkDevice, NetworkDevice.id == x.device_id)}
    assert (creds["Core-R1"].username, decrypt(creds["Core-R1"].secret_enc)) == ("monitor", PW) and decrypt(creds["SW-7"].secret_enc) == "comm-Zq81"
    assert (creds["Core-R3"].username, decrypt(creds["Core-R3"].secret_enc), decrypt(creds["Core-R3"].privacy_enc)) == ("mon", "AuthPw-9911", "PrivPw-7722")
    s = rows(Secret)
    assert [x.name for x in s] == ["Zabbix server password"] and decrypt(s[0].secret_enc) == "Zbx-Pw-5500"
    values = (PW, "comm-Zq81", "AuthPw-9911", "PrivPw-7722", "Zbx-Pw-5500")
    with system_session() as db:
        for table in db.scalars(text("SELECT tablename FROM pg_tables WHERE schemaname='public'")).all():
            dump = "\n".join(str(x) for x in db.execute(text(f"SELECT t::text FROM {table} t")).scalars())
            assert not [v for v in values if v in dump], table
    assert not [v for v in values if v in json.dumps(m.requests)] and m.requests, "the model saw a password, or was not asked at all"
    assert not [v for v in values if v in json.dumps(c.get("/api/agent/tasks").json())]
    assert rows(AgentTask)[0].id and not any(x for x in [_sealed(t["id"])] if x)
    a = tell(c, "What is the password of Core-R1?", g)["answer"]
    assert "stored encrypted" in a and "never show" in a and PW not in a
    assert "Zabbix server password" in tell(c, "what is my zabbix password?", g)["answer"]


def _sealed(tid):
    with system_session() as db:
        return db.scalar(select(AgentTask.sealed).where(AgentTask.id == tid))


def test_a_password_without_owner_is_asked_for_and_not_kept(net):
    c, _ = net
    t = tell(c, "password: Lonely-Pw-4411")
    assert t["status"] == "partial" and "not what it belongs to" in t["answer"] and rows(Secret) == []


def test_login_for_an_unknown_kind_of_device_waits_until_the_kind_is_known(net):
    c, _ = net
    t = tell(c, f"My Core-R1 is 127.0.9.1. Login is monitor password {PW}")
    assert "What kind of device is Core-R1" in t["answer"] and rows(NetworkDevice)[0].access_method == "none"
    t = tell(c, "Core-R1 is a MikroTik router", t["group_id"])
    d = rows(NetworkDevice)[0]
    assert (d.vendor, d.access_method, d.status) == ("mikrotik", "api", "HEALTHY") and "3 interfaces" in t["answer"], t["answer"]


# ---------------------------------------------------------------- no copies, history, nothing mixed
def test_corrections_keep_the_old_value_and_the_login_is_not_sent_elsewhere(net):
    c, _ = net
    g = tell(c, ADD)["group_id"]
    t = tell(c, "The IP of SW-1 is now 10.55.0.2", g)
    d = next(x for x in rows(NetworkDevice) if x.name == "SW-1")
    assert d.mgmt_address == "10.55.0.2" and not d.polling_enabled and len(rows(NetworkDevice)) == 2 and "removed its old login" in t["answer"] and len(rows(DeviceCredential)) == 1
    a = tell(c, "What changed on SW-1?", g)["answer"]
    assert "mgmt address: 127.0.9.2 → 10.55.0.2" in a and "root" in a
    t = tell(c, "Core-R1 is at 10.55.0.2", g)
    assert "already belongs to SW-1" in t["answer"] and next(x for x in rows(NetworkDevice) if x.name == "Core-R1").mgmt_address == "127.0.9.1"


def test_a_device_without_a_name_gets_the_name_that_it_reports(net):
    c, _ = net
    t = tell(c, f"Add MikroTik 127.0.9.3 user monitor password {PW}")
    assert [d.name for d in rows(NetworkDevice)] == ["Core-R2"] and "calls itself Core-R2" in t["answer"] and "MikroTik API" in t["answer"]
    tell(c, f"MikroTik router Core-R2 at 127.0.9.3 api user monitor password {PW}", t["group_id"])
    assert len(rows(NetworkDevice)) == 1


def test_connections_conflicts_and_backup(net):
    c, _ = net
    g = tell(c, "SW-5 port ge1 is connected to R-5 ether2. Backup of R-5 is R-6 in rack 2")["group_id"]
    assert [(x.interface, x.other_name, x.other_interface, x.verification_state, x.source) for x in rows(DeviceLink, DeviceLink.kind == "link")] == [("ge1", "R-5", "ether2", "UNVERIFIED", "chat")]
    t = tell(c, "R-5 ether2 is connected to SW-5 ge1", g)
    assert "no second copy" in t["answer"] and len(rows(DeviceLink)) == 2
    t = tell(c, "SW-5 port ge1 is connected to R-8 ether1", g)
    assert t["status"] == "partial" and "already recorded as connected to R-5" in t["answer"] and len(rows(DeviceLink, DeviceLink.kind == "link")) == 1
    tell(c, "SW-5 port ge1 is now connected to R-8 ether1", g)
    old, new = rows(DeviceLink, DeviceLink.kind == "link")
    assert old.ended_at and not new.ended_at and new.other_name == "R-8"
    assert "R-6 in rack 2" in tell(c, "What is the backup of R-5?", g)["answer"]
    assert "No connection of R-6" in tell(c, "what is connected to R-6", g)["answer"] or "not stored" in tell(c, "what is connected to R-6", g)["answer"]


def test_same_subnet_is_not_a_connection(net):
    c, routers = net
    g = tell(c, f"Add MikroTik router Core-R2 at 127.0.9.3, API user monitor password {PW}")["group_id"]
    routers["SW-1"].data["/ip/neighbor/print"] = []
    routers["SW-1"].data["/ip/address/print"] = [{"address": "10.20.3.2/24", "interface": "ether1"}]
    tell(c, f"Add MikroTik switch SW-1 at 127.0.9.2, API user monitor password {PW}", g)
    assert rows(DeviceLink) == [] and "No direct connection between" in tell(c, "Is SW-1 connected to Core-R2?", g)["answer"]


def test_networks_are_never_mixed(net):
    c, _ = net
    a = tell(c, "Create a new network called Khan Telecom")
    assert a["group"] == "Khan Telecom"
    b = tell(c, "Add router R-1 at 10.1.0.1 to the Masjid Network", a["group_id"])
    assert b["group"] == "Masjid Network" and "I created the network Masjid Network" in b["answer"]
    assert "R-1 is not stored in Khan Telecom" in tell(c, "What is the IP of R-1?", a["group_id"])["answer"]
    assert "10.1.0.1" in tell(c, "What is the IP of R-1 in Masjid Network?", a["group_id"])["answer"]
    t = tell(c, "Collect the information about my Office Network", a["group_id"])
    assert t["group"] == "Khan Telecom" and "There is no network called Office Network" in t["answer"] and len(c.get("/api/groups").json()) == 2


# ---------------------------------------------------------------- rights
def test_a_client_account_cannot_make_the_server_contact_an_address(login, world, net):
    c, routers = net
    r = c.post("/api/tenants", json={"name": "Fiber Ltd", "username": "fiber", "password": "Temporary-pass-1"}).json()
    f = login("fiber", "Temporary-pass-1")
    f.post("/api/auth/password", json={"current": "Temporary-pass-1", "new": "Fiber-password-1"})
    f = login("fiber", "Fiber-password-1")
    t = tell(f, ADD, f.get("/api/groups").json()[0]["id"])
    g = next(x for x in f.get("/api/groups").json() if x["id"] == t["group_id"])
    assert "not in the networks that the administrator allowed" in t["answer"] and g["authorized_networks"] == [] and "127.0.9.1/32" in g["requested_networks"] and not routers["Core-R1"].commands
    # Neither the administrator nor another account sees the instruction.
    assert c.get(f"/api/agent/tasks/{t['id']}").status_code == 404 and c.get("/api/agent/tasks").json() == [] and r["id"]
    with system_session() as db:
        db.info.update(is_admin=True, user_id=999)
        db.commit()
        assert db.scalar(select(func.count()).select_from(AgentTask)) == 0  # the database refuses as well


def test_viewer_may_ask_but_not_store(login, world, monkeypatch):
    monkeypatch.setattr(agent, "_model_ready", lambda: False)
    v = login("view_a")
    t = tell(v, "Add router R-1 at 10.1.0.1", world["a"])
    assert t["status"] == "failed" and "Nothing was changed" in t["answer"] and rows(NetworkDevice) == []
    assert tell(v, "Which devices do you know?", world["a"])["status"] == "answered"
    assert tell(v, "hello there", world["b"], ok=404)


def test_private_notes_are_private_also_for_administrators(login, world, monkeypatch):
    monkeypatch.setattr(agent, "_model_ready", lambda: False)
    a, root = login("eng_a"), login("root")
    t = tell(a, "Remember that my locker code word is bluebird", world["a"])
    assert "Only you can read it" in t["answer"]
    assert "bluebird" in tell(a, "What is my locker code word?", world["a"])["answer"]
    for c in (root, login("view_a")):
        assert c.get(f"/api/notes?group_id={world['a']}").json() == [] and "bluebird" not in c.get(f"/api/audit?group_id={world['a']}").text
        assert "bluebird" not in tell(c, "What is my locker code word?", world["a"])["answer"]
    t = tell(a, "Remember for everyone that the spare router is in rack B4", world["a"])
    assert "Everyone" in t["answer"] and "rack B4" in tell(root, "where is the spare router?", world["a"])["answer"]
    n = next(x for x in a.get(f"/api/notes?group_id={world['a']}").json() if x["private"])
    assert a.put(f"/api/notes/{n['id']}", json={"title": n["title"], "body": n["body"]}).json()["private"] is True  # an older client does not publish it


def test_no_changes_to_devices_and_no_deleting_without_a_yes(net):
    c, routers = net
    g = tell(c, ADD)["group_id"]
    n = len(routers["Core-R1"].commands)
    for words in ("Reboot Core-R1", "Disable interface ether1 on Core-R1", "Switch traffic to the backup"):
        assert "I only read devices" in tell(c, words, g)["answer"]
    assert "Shall I delete the device “Core-R1”?" in tell(c, "Delete Core-R1", g)["answer"] and len(rows(NetworkDevice)) == 2 and len(routers["Core-R1"].commands) == n


# ---------------------------------------------------------------- monitoring and alerts
def test_down_alert_names_the_backup(net):
    from app.monitoring import worker
    c, routers = net
    g = tell(c, f"{ADD}. MikroTik router Core-R2 at 127.0.9.3, API user monitor password {PW}. Backup of Core-R1 is Core-R2")["group_id"]
    c.put(f"/api/monitoring/config?group_id={g}", json={"retries": 0, "timeout_seconds": 2, "down_after_failures": 2})
    routers["Core-R1"].close()
    for n in range(2):
        worker.cycle(n)
    a = rows(Alert, Alert.recovered_at.is_(None))
    assert [x.event_type for x in a] == ["device_unavailable"] and "Core-R1 does not answer. Backup: Core-R2 (127.0.9.3), HEALTHY at" in a[0].summary
    f = c.get("/api/alerts/feed").json()
    assert [(x["group_id"], x["recovered_at"], x["summary"]) for x in f] == [(g, None, a[0].summary)]
    t = tell(c, "What is down?", g)["answer"]
    assert "Core-R1 does not answer. Backup: Core-R2" in t
    assert "Core-R1 is DOWN" in tell(c, "Is Core-R1 up?", g)["answer"]


def test_monitoring_on_and_off_by_words(net):
    c, _ = net
    g = tell(c, ADD)["group_id"]
    assert "off" in tell(c, "Stop monitoring SW-1", g)["answer"] and [d.polling_enabled for d in rows(NetworkDevice)] == [True, False]
    assert "Which device?" in tell(c, "stop monitoring", g)["answer"]
    t = tell(c, "Monitor SW-1 and tell me when it is down", g)
    assert "I check every 60 seconds" in t["answer"] and all(d.polling_enabled for d in rows(NetworkDevice))


# ---------------------------------------------------------------- failures
def test_devices_that_cannot_be_read_are_reported_with_the_reason(net):
    c, routers = net
    routers["SW-1"].close()
    t = tell(c, ADD.replace(f"127.0.9.1, API user monitor password {PW}", "127.0.9.1, API user monitor password Wrong-Pw-11"))
    r = {x["device"]: x for x in t["result"]["read"]}
    assert t["status"] == "partial" and not r["Core-R1"]["ok"] and not r["SW-1"]["ok"] and "Not read:" in t["answer"] and r["Core-R1"]["reason"] and "never read" in t["answer"], t
    assert rows(DeviceInterface) == []


def test_nothing_is_reported_as_saved_when_the_database_fails(net, monkeypatch):
    from sqlalchemy.exc import OperationalError
    c, _ = net
    g = tell(c, "Create a new network called Khan Telecom")["group_id"]
    monkeypatch.setattr(agent, "_link", lambda *a: (_ for _ in ()).throw(OperationalError("x", {}, Exception("gone"))))
    t = tell(c, "R-1 is at 10.0.0.1. R-1 ether1 is connected to R-2 ether1", g)
    assert t["status"] == "failed" and "nothing of this step was saved" in t["answer"] and t["result"]["saved"] == [] and rows(NetworkDevice) == []


# ---------------------------------------------------------------- WireGuard, documents, free text
def test_wireguard_file(net):
    c, _ = net
    t = tell(c, f"My WireGuard details for Gujrat-Office:\n[Interface]\nPrivateKey = {WG_KEY}\nAddress = 10.66.0.2/32\n\n[Peer]\nPublicKey = {WG_PUB}\nPresharedKey = {WG_KEY}\nEndpoint = vpn.example.net:51820\nAllowedIPs = 10.66.0.0/24\nPersistentKeepalive = 25")
    s, p = rows(WireguardSite), rows(WireguardPeer)
    assert [(x.name, x.endpoint, x.server_public_key) for x in s] == [("Gujrat-Office", "vpn.example.net:51820", WG_PUB)] and len(p) == 1 and p[0].tunnel_address == "10.66.0.2/32", t["answer"]
    assert WG_KEY in decrypt(rows(Secret)[0].secret_enc) and WG_KEY not in json.dumps(c.get("/api/agent/tasks").json())
    assert "vpn.example.net:51820" in tell(c, "show my wireguard details", t["group_id"])["answer"]
    assert "no second copy" in tell(c, f"WireGuard for Gujrat-Office:\n[Interface]\nPrivateKey = {WG_KEY}\nAddress = 10.66.0.2/32\n[Peer]\nPublicKey = {WG_PUB}\nEndpoint = vpn.example.net:51820\nAllowedIPs = 10.66.0.0/24", t["group_id"])["answer"]
    assert len(rows(WireguardSite)) == 1 and len(rows(WireguardPeer)) == 1


def test_document_with_a_configuration(net):
    c, _ = net
    g = tell(c, "Create a new network called Khan Telecom")["group_id"]
    cfg = b"/system identity set name=Edge-R4\n/ip address\nadd address=10.44.0.1/24 interface=ether3\n/interface vlan\nadd name=v44 vlan-id=44 interface=ether3\n/snmp community set 0 name=Doc-Comm-31\n"
    d = c.post(f"/api/documents?group_id={g}", files={"file": ("edge.rsc", cfg)}).json()["id"]
    t = tell(c, "", document_id=d)
    x = rows(NetworkDevice)[0]
    assert (x.name, x.source, x.source_ref, x.access_method) == ("Edge-R4", "document", "Document edge.rsc", "none") and "Doc-Comm-31" not in json.dumps(t)
    assert "10.44.0.1/24" in tell(c, "What are the IP addresses of Edge-R4?", g)["answer"]


def test_free_text_uses_the_model_but_only_literal_facts_are_stored(net, monkeypatch):
    c, _ = net
    from app.core.config import get_settings
    m = MockOllama({"content": json.dumps({"understood": "", "steps": []})}, {"content": json.dumps({"sites": [{"name": "Gujrat"}], "devices": [{"name": "Tower-Sw", "vendor": "cisco_ios", "device_type": "switch", "site": "Gujrat", "mgmt_address": "10.77.0.9"}], "questions": ["Which VLAN is used?"]})})
    monkeypatch.setattr(get_settings(), "ollama_url", m.url)
    monkeypatch.setattr(agent, "_model_ready", lambda: True)
    t = tell(c, "At the tower in Gujrat we have two switches and several customers behind the network cabinet")
    assert [n for n in rows(NetworkDevice)] == [] and "Tower-Sw" in t["answer"] and "did not store it" in t["answer"] and "Which VLAN is used?" in t["answer"]
    assert rows(Note)[0].body.startswith("At the tower in Gujrat")


def test_answer_without_a_lookup_is_marked_as_general_knowledge(net, monkeypatch):
    c, _ = net
    from app.core.config import get_settings
    m = MockOllama({"content": "OSPF is a routing protocol."}, {"content": "OSPF is a routing protocol."})   # the first time it was told to use only the records, and did not
    monkeypatch.setattr(get_settings(), "ollama_url", m.url)
    monkeypatch.setattr(agent, "_model_ready", lambda: True)
    g = tell(c, "Create a new network called Core Network")["group_id"]
    a = tell(c, "How does OSPF work?", g)["answer"]
    assert "General knowledge of the AI model, not checked" in a


def test_history_is_append_only_for_agent_changes(net):
    c, _ = net
    tell(c, ADD)
    acts = [(a.action, a.object_type) for a in rows(AuditLog) if a.object_type == "network_devices"]
    assert "1 address," in tell(c, "show Core-R1")["answer"]
    assert acts.count(("create", "network_devices")) == 2 and acts.count(("credential_set", "network_devices")) == 2


def test_real_snmp_agent_by_words(net, tmp_path):
    """The SNMP side is a real Net-SNMP agent, not a mock."""
    from .lab import Agent
    c, _ = net
    a = Agent(tmp_path, "Core-SW9")
    try:
        t = tell(c, f"Core-SW9 is a switch at 127.0.0.1:{a.port} with SNMP community public")
        assert t["result"]["read"][0]["ok"], t["answer"]
        d = rows(NetworkDevice)[0]
        assert d.identity == "Core-SW9" and d.port == a.port and len(rows(DeviceInterface)) >= 1
    finally:
        a.close()


def test_customer_paths_are_answered_from_the_records(lab, world, monkeypatch):
    monkeypatch.setattr(agent, "_model_ready", lambda: False)
    c = lab[0]
    a = tell(c, "What is the backup path of Azam Fiber?", world["a"])["answer"]
    assert "Primary path: MikroTik-1 ether1 → SW-1 ether5, VLAN 100" in a and "Backup path: MikroTik-2 ether1 → SW-2 ether5, VLAN 200" in a
