"""Service checks, certificates, Telnet approval and syslog through the API, with alerts, reminders and isolation. Counterparts are SIMULATED."""
import asyncio
import ipaddress
import socket
import time

import pytest
from sqlalchemy import select, text, update

from app.core import net
from app.core.config import get_settings
from app.database.session import system_session
from app.models import Group, IpAddress, NetworkDevice, Reminder, SyslogMessage
from app.monitoring import worker
from app.syslog import receiver
from app.syslog.parse import parse

from .lab import CA, MockTelnet, Web, free_port
from .mocks import SHOW
from .test_tenants import account


@pytest.fixture
def loopback(monkeypatch):
    """The product refuses loopback targets; simulated services listen there, so tests lift that one rule."""
    from app.api import checks as api
    from app.checks import service
    from app.discovery import collector

    def allow(a, nets):
        return any(ipaddress.ip_address(a) in ipaddress.ip_network(n) for n in nets if ":" not in n)
    for m in (service, collector, api, receiver):
        monkeypatch.setattr(m, "is_authorized", allow)


@pytest.fixture
def e(login, world, loopback):
    c = login("eng_a")
    c.g = world["a"]
    c.add = lambda **kw: c.post(f"/api/checks?group_id={c.g}", json={"name": f"{kw.get('kind')} check", "host": "127.0.0.1", "down_after_failures": 2, "timeout_seconds": 2, **kw})
    c.alerts = lambda: sorted(a["event_type"] for a in c.get(f"/api/alerts?group_id={c.g}").json())
    return c


def test_check_goes_down_after_repeated_failures_and_recovers(e):
    w = Web()
    r = e.add(kind="http", port=w.port, options={"contains": "Welcome", "query": "ignored.example"})
    assert r.status_code == 201 and "query" not in r.json()["options"]
    cid = r.json()["id"]
    assert e.post(f"/api/checks/{cid}/run").json()["state"] == "HEALTHY"
    w.answers["/"] = (500, "broken", {})
    one = e.post(f"/api/checks/{cid}/run").json()
    assert one["state"] == "DEGRADED" and "failure 1 of 2" in one["evidence"] and e.alerts() == []  # one failure is not an outage
    assert e.post(f"/api/checks/{cid}/run").json()["state"] == "DOWN" and e.alerts() == ["service_down"]
    w.answers["/"] = (200, "Welcome back", {})
    assert e.post(f"/api/checks/{cid}/run").json()["state"] == "HEALTHY" and e.alerts() == []
    h = e.get(f"/api/checks/{cid}/history?span=6h").json()["metrics"]["response_ms"]
    assert sum(1 for _ in h) >= 1 and e.get(f"/api/checks/{cid}").json()["job"]["runs"] == 4
    assert e.get(f"/api/checks/{cid}/history?span=1y").status_code == 422
    w.close()


@pytest.mark.parametrize(("body", "words"), [
    ({"kind": "tcp"}, "needs a port"), ({"kind": "dns"}, "name that the DNS server"), ({"kind": "http", "host": "https://a.test/x"}, "without https"), ({"kind": "http", "host": "a.test\r\nX: 1"}, "without https"),
    ({"kind": "http", "options": {"path": "/a b"}}, "path"), ({"kind": "http", "options": {"path": "no-slash"}}, "path"), ({"kind": "http", "options": {"expect_status": "9999"}}, "expect"),
    ({"kind": "tls", "options": {"ca": "-----BEGIN PRIVATE KEY-----"}}, "private key"), ({"kind": "tls", "options": {"ca": "hello"}}, "not valid PEM"), ({"kind": "http", "interval_seconds": 1}, "greater"),
    ({"kind": "smtp"}, "Input should be")])
def test_invalid_checks_are_refused(e, body, words):
    r = e.add(**body)
    assert r.status_code == 422 and words in r.text, r.text


def test_check_outside_the_approved_networks_is_not_contacted(e, monkeypatch):
    from app.checks import net as cnet
    monkeypatch.setattr(cnet.socket, "create_connection", lambda *a, **k: pytest.fail("must not connect"))
    cid = e.add(kind="http", host="192.0.2.10").json()["id"]
    r = e.post(f"/api/checks/{cid}/run").json()
    assert r["state"] == "UNKNOWN" and "not inside the approved networks" in r["evidence"] and e.alerts() == ["monitoring_failed"]


def test_real_rules_never_allow_this_server(world, login):
    """Without the test exception: loopback, link-local and metadata addresses stay out of reach even if a wide network is approved."""
    for a in ("127.0.0.1", "169.254.169.254", "0.0.0.0", "224.0.0.1", "::1"):
        assert not net.is_authorized(a, ["0.0.0.0/0", "::/0"])


def test_certificate_life(e, tmp_path):
    ca = CA()
    w = Web(ca.issue(tmp_path, ("127.0.0.1",), 10))
    cid = e.add(kind="tls", port=w.port, options={"ca": ca.pem}).json()["id"]
    e.post(f"/api/checks/{cid}/run").raise_for_status()
    c, = e.get(f"/api/certificates?group_id={e.g}").json()
    assert c["days_left"] in (9, 10) and c["chain_ok"] and c["hostname_ok"] and c["grade"] == "good" and e.alerts() == ["certificate_expiring"]
    assert e.get(f"/api/alerts?group_id={e.g}").json()[0]["severity"] == "major"
    r, = e.get(f"/api/reminders?group_id={e.g}").json()
    assert "Renew the certificate of 127.0.0.1" in r["title"] and r["kind"] == "expiry"
    e.post(f"/api/checks/{cid}/run")
    assert len(e.get(f"/api/reminders?group_id={e.g}").json()) == 1  # one reminder for one certificate
    # renewed
    w.use(ca.issue(tmp_path, ("127.0.0.1",), 365))
    e.post(f"/api/checks/{cid}/run")
    assert e.alerts() == [] and len(e.get(f"/api/certificates?group_id={e.g}").json()) == 1
    assert [x["is_current"] for x in e.get(f"/api/certificates?group_id={e.g}&include_old=true").json()] == [True, False]
    rs = {x["status"]: x for x in e.get(f"/api/reminders?group_id={e.g}").json()}
    assert set(rs) == {"done", "pending"} and rs["done"]["completed_by"] == "monitor"
    assert any("New certificate" in x["evidence"] for x in e.get(f"/api/monitoring/events?group_id={e.g}").json())
    # a cancelled reminder does not come back
    with system_session() as db:
        db.execute(update(Reminder).where(Reminder.status == "pending").values(status="cancelled"))
        db.commit()
    e.post(f"/api/checks/{cid}/run")
    assert {x["status"] for x in e.get(f"/api/reminders?group_id={e.g}").json()} == {"done", "cancelled"}
    # replaced by one that nobody trusts, for another name
    w.use(CA("Unknown CA").issue(tmp_path, ("other.test",), 365))
    e.post(f"/api/checks/{cid}/run")
    assert e.alerts() == ["certificate_invalid"]
    w.use(ca.issue(tmp_path, ("127.0.0.1",), -1))
    e.post(f"/api/checks/{cid}/run")
    a = {x["event_type"]: x for x in e.get(f"/api/alerts?group_id={e.g}").json()}
    assert a["certificate_expiring"]["severity"] == "critical" and "has expired" in a["certificate_expiring"]["summary"]
    w.close()


def test_certificate_discovery_looks_only_at_recorded_addresses(e, tmp_path, monkeypatch):
    from app.checks import tls
    w = Web(CA().issue(tmp_path, ("127.0.0.1",)))
    monkeypatch.setattr(tls, "PORTS", {w.port: "HTTPS", free_port(): "Other"})
    e.post(f"/api/devices?group_id={e.g}", json={"name": "R1", "mgmt_address": "127.0.0.1"}).raise_for_status()
    e.post(f"/api/services?group_id={e.g}", json={"name": "Far", "address": "192.0.2.1"}).raise_for_status()
    r = e.post(f"/api/certificates/discover?group_id={e.g}").json()
    assert [(f["host"], f["port"], f["name"], f["monitored"]) for f in r["found"]] == [("127.0.0.1", w.port, "R1", False)] and r["addresses"] == 2 and r["not_approved"] == 1
    w.close()


def test_checks_run_on_the_schedule(e):
    w = Web()
    cid = e.add(kind="http", port=w.port).json()["id"]
    off = e.add(kind="tcp", port=w.port, enabled=False).json()["id"]
    worker.cycle(0, [e.g])
    assert e.get(f"/api/checks/{cid}").json()["state"] == "HEALTHY" and e.get(f"/api/checks/{off}").json()["state"] == "UNKNOWN"
    e.delete(f"/api/checks/{cid}").raise_for_status()
    worker.cycle(1, [e.g])
    with system_session() as db:
        assert db.scalar(text("SELECT count(*) FROM collection_jobs WHERE target_type = 'check'")) == 0
    w.close()


# ---------------------------------------------------------------- Telnet
def test_telnet_needs_two_approvals_of_an_administrator(e, login):
    s, root = MockTelnet(SHOW, "Cisco-SW1#"), login("root")
    body = {"name": "Old switch", "vendor": "cisco_ios", "device_type": "switch", "mgmt_address": "127.0.0.1", "access_method": "telnet", "port": s.port}
    d = e.post(f"/api/devices?group_id={e.g}", json=body).json()["id"]
    e.put(f"/api/devices/{d}/credential", json={"username": "ro", "secret": "pw"}).raise_for_status()
    assert "isolated management network" in e.post(f"/api/devices/{d}/collect").json()["detail"]
    assert e.post(f"/api/devices/{d}/telnet-approval", json={"approved": True}).status_code == 403
    assert root.post(f"/api/devices/{d}/telnet-approval", json={"approved": True}).status_code == 409  # network first
    g = {"name": "Fiber Zone", "authorized_networks": ["127.0.0.0/8"]}
    assert root.put(f"/api/groups/{e.g}", json={**g, "telnet_networks": ["8.8.8.0/24"]}).status_code == 422
    assert root.put(f"/api/groups/{e.g}", json={**g, "telnet_networks": ["10.0.0.0/8"]}).status_code == 422
    root.put(f"/api/groups/{e.g}", json={**g, "telnet_networks": ["127.0.0.0/24"]}).raise_for_status()
    assert "must approve it for this device" in e.post(f"/api/devices/{d}/collect").json()["detail"] and s.logins == []
    assert root.post(f"/api/devices/{d}/telnet-approval", json={"approved": True, "reason": "No SSH in this software"}).json()["approved"]
    r = e.post(f"/api/devices/{d}/collect")
    assert r.status_code == 200 and r.json()["identity"] == "Cisco-SW1"
    root.put(f"/api/groups/{e.g}", json=g).raise_for_status()
    assert e.post(f"/api/devices/{d}/collect").status_code == 200  # an edit without the field changes nothing
    e.put(f"/api/devices/{d}", json={**body, "mgmt_address": "127.0.0.2"}).raise_for_status()  # another address needs a new approval
    assert e.get(f"/api/devices/{d}").json()["telnet_approved_for"] == ""
    assert e.post(f"/api/devices?group_id={e.g}", json={**body, "name": "x", "vendor": "mikrotik"}).status_code == 422
    s.close()


def test_client_cannot_open_telnet_for_itself(login, world):
    a = account(login("root"), "Fiber Zone Ltd", "fiberzone")
    r = a.put(f"/api/groups/{a.gid}", json={"name": "Main network", "authorized_networks": ["10.0.0.0/24"], "telnet_networks": ["10.0.0.0/24"]})
    assert r.status_code == 200 and r.json()["telnet_networks"] == []
    d = a.post(f"/api/devices?group_id={a.gid}", json={"name": "x", "mgmt_address": "10.0.0.5"}).json()["id"]
    assert a.post(f"/api/devices/{d}/telnet-approval", json={"approved": True}).status_code == 403


def test_device_settings(e):
    b = {"name": "OLT", "vendor": "huawei_olt", "device_type": "olt", "mgmt_address": "127.0.0.1", "access_method": "snmpv3"}
    d = e.post(f"/api/devices?group_id={e.g}", json={**b, "poll_interval_seconds": 120, "retries": 0, "snmp_options": {"auth": "sha1", "priv": "aes128", "profile": "huawei_olt", "context": ""}}).json()
    assert d["poll_interval_seconds"] == 120 and d["snmp_options"] == {"auth": "sha1", "priv": "aes128", "profile": "huawei_olt"}
    for bad in ({"auth": "none"}, {"profile": "../x"}, {"write": "yes"}):
        assert e.post(f"/api/devices?group_id={e.g}", json={**b, "name": "y", "snmp_options": bad}).status_code == 422
    assert e.post(f"/api/devices?group_id={e.g}", json={**b, "name": "z", "vendor": "vsol_olt", "access_method": "ssh"}).status_code == 422


# ---------------------------------------------------------------- syslog
@pytest.mark.parametrize(("raw", "facility", "severity", "program", "message"), [
    (b"<189>123: Dec 27 10:00:00.123: %LINK-3-UPDOWN: Interface GigabitEthernet1/0/1, changed state to down", "local7", 3, "LINK-UPDOWN", "Interface GigabitEthernet1/0/1, changed state to down"),
    (b"<30>Dec 27 10:00:00 MikroTik-1 interface,info ether1 link down", "daemon", 6, "interface", "ether1 link down"),
    (b"system,error,critical login failure for user admin from 10.0.0.9 via ssh", "user", 3, "system", "login failure for user admin from 10.0.0.9 via ssh"),
    (b"<34>1 2026-12-27T10:00:00Z olt1 onu 812 ID47 [x@1 a=\"b\\]\"] \xef\xbb\xbfONU 3 offline", "auth", 2, "onu", "ONU 3 offline"),
    (b"<86>Dec  7 01:02:03 srv sshd[4721]: Accepted password for ro", "authpriv", 6, "sshd", "Accepted password for ro"),
    (b"<13>just text\0\xff", "user", 5, "", "just text\ufffd"), (b"<999>odd", "user", 5, "", "<999>odd")])
def test_syslog_formats(raw, facility, severity, program, message):
    m = parse(raw)
    assert (m.facility, m.severity, m.program, m.text) == (facility, severity, program, message)


def test_syslog_hides_passwords():
    assert "hunter2" not in parse(b"<14>config: password=hunter2 set by admin").text and len(parse(b"<14>" + b"x" * 60000).text) <= 4096


def test_syslog_end_to_end(e, world, login):
    port, root = free_port(), login("root")
    r1 = e.post(f"/api/devices?group_id={e.g}", json={"name": "R1", "mgmt_address": "127.0.0.1"}).json()["id"]
    assert e.get("/api/syslog/status").json() == {"enabled": False, "running": False}

    async def go():
        r, stop = receiver.Receiver(), asyncio.Event()
        t = asyncio.create_task(receiver.serve(r, port, stop, "127.0.0.1"))
        while not r.sources:
            await asyncio.sleep(0.05)
        u = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        u.sendto(b"<30>Dec 27 10:00:00 R1 interface,info ether1 link down", ("127.0.0.1", port))
        x = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        x.bind(("127.0.0.7", 0))
        x.sendto(b"<30>from an unknown device", ("127.0.0.1", port))
        _, w = await asyncio.open_connection("127.0.0.1", port)
        framed = b"<11>app: length framed"
        w.write(str(len(framed)).encode() + b" " + framed + b"<14>app: one line\n")
        await w.drain()
        end = time.monotonic() + 8
        while r.stored < 3 and time.monotonic() < end:
            await asyncio.sleep(0.1)
        w.close()
        stop.set()
        await t
        r.report()
        return r
    r = asyncio.run(go())
    assert r.stored == 3 and dict(r.unknown) == {"127.0.0.7": 1}
    rows = e.get(f"/api/syslog?group_id={e.g}").json()
    assert {x["message"] for x in rows} == {"ether1 link down", "length framed", "one line"} and all(x["device_id"] == r1 for x in rows)
    assert [x["message"] for x in e.get(f"/api/syslog?group_id={e.g}&max_severity=3").json()] == ["length framed"]
    assert len(e.get(f"/api/syslog?group_id={e.g}&q=ETHER1").json()) == 1 and e.get(f"/api/syslog?group_id={world['b']}").status_code == 404
    assert root.get("/api/syslog/status").json()["unknown"] == [{"address": "127.0.0.7", "messages": 1}] and "unknown" not in e.get("/api/syslog/status").json()
    with system_session() as db:
        db.execute(text("UPDATE syslog_messages SET at = at - interval '20 days'"))
        db.commit()
        worker.cleanup(db)
        assert db.scalar(select(SyslogMessage.id).limit(1)) is None


def test_syslog_sender_must_be_unique_and_approved(world, loopback):
    with system_session() as db:
        db.get(Group, world["b"]).authorized_networks = ["10.10.0.0/16"]
        a, b, c = (NetworkDevice(group_id=world[g], name=n, mgmt_address=ip) for g, n, ip in (("a", "A", "10.10.0.1"), ("b", "B", "10.10.0.1"), ("a", "C", "192.0.2.1")))
        d = NetworkDevice(group_id=world["a"], name="D", mgmt_address="10.10.0.4")
        db.add_all([a, b, c, d])
        db.flush()
        db.add_all([IpAddress(group_id=world["a"], device_id=d.id, address="10.10.9.9/24", source="device"), IpAddress(group_id=world["a"], device_id=d.id, address="10.10.8.8/24", source="manual")])
        db.commit()
        want = (world["a"], d.id)
    s = receiver.load_sources()
    assert s["10.10.0.1"] is None  # two accounts claim it: nobody gets the messages
    assert "192.0.2.1" not in s and "10.10.8.8" not in s and s["10.10.0.4"] == s["10.10.9.9"] == want


def test_syslog_flood_is_limited():
    r = receiver.Receiver()
    r.sources = {"10.0.0.1": (1, 1), "10.0.0.2": (1, 2)}
    burst = get_settings().syslog_rate_per_source * 20
    for _ in range(burst * 2):
        r.accept("10.0.0.1", b"<14>x: y")
    assert burst <= len(r.queue) <= burst + 50 and r.dropped > 0 and r.accept("::ffff:10.0.0.2", b"<14>x: y")  # the other device is not affected
