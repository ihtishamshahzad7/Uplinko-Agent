import base64
import json
import time
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select, update

from app.core.config import get_settings
from app.database.session import system_session
from app.models import Alert, MonitoringEvent, NetworkDevice, TransmissionPath, WireguardPeer, now
from app.monitoring import worker
from app.monitoring.correlate import HopState, PathInput, PortState, assess, device_state, path_state
from app.wireguard.status import judge

from .mocks import MockRouter


def hop(name="R1", status="HEALTHY", up=True, **kw):
    return HopState(name, status, [PortState(name, "ether1", up)], **kw)


OK = [hop(), hop("SW1")]


@pytest.mark.parametrize("inp,state,confidence,failed_at", [
    (PathInput(True, OK), "HEALTHY", "medium", ""),
    (PathInput(True, OK, lan_ping=True), "HEALTHY", "high", ""),
    (PathInput(True, [hop(), hop("SW1", up=False)]), "DOWN", "high", "SW1 ether1"),
    (PathInput(True, [hop(), hop("SW1", "DOWN")]), "DOWN", "medium", "SW1"),
    (PathInput(True, [hop(), hop("SW1", "DOWN")], lan_ping=True), "DEGRADED", "low", "SW1"),       # service still answers
    (PathInput(True, [hop(), hop("SW1", "UNKNOWN")]), "UNKNOWN", "low", ""),                        # not proof of anything
    (PathInput(True, [hop(), hop("SW1", "STALE")]), "STALE", "low", ""),
    (PathInput(True, OK, vlan_missing_on=["SW1"]), "DEGRADED", "medium", "SW1"),
    (PathInput(True, OK, route_missing_on=["R1"]), "DEGRADED", "medium", "R1"),
    (PathInput(True, OK, lan_ping=False, lan_failures=1), "HEALTHY", "low", ""),                    # one lost ping is not a failure
    (PathInput(True, OK, lan_ping=False, lan_failures=3), "DEGRADED", "medium", "end-to-end test"),
    (PathInput(False, OK, unknown_hops=1), "UNVERIFIED", "low", ""),
    (PathInput(True, [hop(monitored=False), hop("SW1", monitored=False)]), "UNVERIFIED", "low", ""),
    (PathInput(True, [hop(), hop("SW1", monitored=False)]), "UNKNOWN", "low", ""),
    (PathInput(False, []), "UNVERIFIED", "low", ""),
])
def test_path_rules(inp, state, confidence, failed_at):
    r = path_state(inp)
    assert (r.state, r.confidence, r.failed_at) == (state, confidence, failed_at) and r.evidence


def test_device_rules():
    assert device_state(False, 1, 3, None, "timeout")[0] == "UNKNOWN"
    assert device_state(False, 3, 3, None, "timeout")[0] == "DOWN"
    assert device_state(False, 9, 3, "DOWN", "timeout")[0] == "UNKNOWN"
    assert device_state(False, 9, 3, None, "refused", ping=True)[0] == "DEGRADED"
    assert device_state(True, 0, 3, "DOWN", "")[0] == "HEALTHY"


@pytest.mark.parametrize("p,b,headline,severity", [
    ("DOWN", "HEALTHY", "Primary down, backup healthy", "major"), ("DOWN", "DEGRADED", "Primary down, backup degraded", "critical"),
    ("DOWN", "DOWN", "Primary and backup down", "critical"), ("DOWN", "UNKNOWN", "Primary down, backup unknown", "critical"),
    ("DOWN", None, "Primary down, no backup recorded", "critical"), ("HEALTHY", "HEALTHY", "Primary and backup healthy", "none"),
    ("HEALTHY", "DOWN", "Primary healthy, backup down", "minor"),
])
def test_primary_backup_combinations(p, b, headline, severity):
    f = assess(p, b, "SW1 ether1", "R2")
    assert (f.headline, f.severity) == (headline, severity)
    if p == "DOWN" and b in ("HEALTHY", "DEGRADED"):
        assert "does not switch traffic" in f.action


def test_wireguard_rules():
    t = datetime(2026, 1, 1, tzinfo=UTC)
    assert judge(None, t, 180)[0] == "UNKNOWN"
    assert judge({"last_handshake": 0}, t, 180)[0] == "DOWN"
    assert judge({"last_handshake": t.timestamp() - 20}, t, 180)[0] == "HEALTHY"
    assert judge({"last_handshake": t.timestamp() - 900}, t, 180)[0] == "DOWN"


def paths(c, cid):
    return {p["kind"]: p for p in c.get(f"/api/clients/{cid}/transmission").json()["topology"]["paths"]}


def open_alerts(c, world, state="open"):
    return {(a["event_type"], a["target_name"]): a for a in c.get(f"/api/alerts?group_id={world['a']}&state={state}").json()}


def test_both_paths_healthy_and_verified(lab, world):
    c, cid, devs, r = lab
    worker.cycle(0)
    p = paths(c, cid)
    assert (p["primary"]["status"], p["primary"]["confidence"]) == ("HEALTHY", "high"), p["primary"]
    assert p["backup"]["status"] == "HEALTHY" and p["primary"]["verification"] == p["backup"]["verification"] == "VERIFIED", p
    t = c.get(f"/api/clients/{cid}/transmission").json()
    assert "neighbour protocol" in next(e for e in t["topology"]["edges"] if e["id"] == "primary-0")["evidence"]
    assert t["transmission"]["assessment"]["headline"] == "Primary and backup healthy" and open_alerts(c, world) == {}
    assert [n["name"] for n in c.get(f"/api/devices/discovered?group_id={world['a']}").json()] == ["Mystery-Box"]


def test_primary_failure_checks_backup_alerts_once_and_recovers(lab, world):
    c, cid, devs, r = lab
    worker.cycle(0)
    before = len(r["SW-2"].commands)
    r["SW-1"].port_down("ether5")
    worker.cycle(1)
    # The backup was read a second time, completely, because the primary failed.
    assert r["SW-2"].commands[before:].count("/interface/print") == 2 and "/interface/vlan/print" in r["SW-2"].commands[before:]
    p = paths(c, cid)["primary"]
    assert (p["status"], p["failed_at"]) == ("DOWN", "SW-1 ether5") and p["last_healthy_at"]
    a = open_alerts(c, world)
    main = a[("primary_down", "Azam Fiber (primary)")]
    assert set(a) == {("primary_down", "Azam Fiber (primary)"), ("interface_down", "SW-1 ether5")}
    assert (main["severity"], main["client"], main["location"], main["summary"]) == (
        "major", "Azam Fiber", "Wazirabad", "Primary down, backup healthy; failed at SW-1 ether5")
    assert main["last_healthy_at"] and "Backup: MikroTik-2 ether1: interface is up" in main["evidence"]
    ov = c.get(f"/api/monitoring/overview?group_id={world['a']}").json()
    assert ov["attention"][0]["assessment"]["headline"] == "Primary down, backup healthy" and ov["alerts"] == {"major": 2}

    for n in range(2, 5):  # the same problem for three more cycles
        worker.cycle(n)
    again = open_alerts(c, world)
    assert len(again) == 2 and again[("primary_down", "Azam Fiber (primary)")]["id"] == main["id"]
    assert again[("primary_down", "Azam Fiber (primary)")]["checks_seen"] == 4
    ev = c.get(f"/api/monitoring/events?group_id={world['a']}").json()
    assert len([e for e in ev if e["check_type"] == "primary_path" and e["new_state"] == "DOWN"]) == 1

    r["SW-1"].port_down("ether5", False)
    worker.cycle(5)
    assert open_alerts(c, world) == {}
    done = open_alerts(c, world, "recovered")[("primary_down", "Azam Fiber (primary)")]
    assert done["recovered_at"] and done["recovery_evidence"]
    tid = c.get(f"/api/clients/{cid}/transmission").json()["transmission"]["id"]
    h = c.get(f"/api/transmissions/{tid}/history").json()
    assert [f["headline"] for f in h["failovers"]] == ["Primary and backup healthy", "Primary down, backup healthy"] and h["failovers"][1]["backup_checked_live"]
    assert [x["state"] for x in h["periods"] if x["kind"] == "primary"] == ["HEALTHY", "DOWN", "HEALTHY"]
    assert all(x["ended_at"] for x in h["periods"][1:] if x["state"] == "DOWN")


def test_primary_down_with_each_backup_state(lab, world):
    c, cid, devs, r = lab

    def headline():
        return c.get(f"/api/clients/{cid}/transmission").json()["transmission"]["assessment"]["headline"]
    worker.cycle(0)
    r["SW-1"].port_down("ether5")
    vlans, r["SW-2"].data["/interface/vlan/print"] = r["SW-2"].data["/interface/vlan/print"], [{"name": "v9", "vlan-id": "9", "interface": "ether1"}]
    worker.cycle(1)
    assert headline() == "Primary down, backup degraded"  # the backup router is online, but its path lacks the VLAN
    a = open_alerts(c, world)
    assert a[("primary_down", "Azam Fiber (primary)")]["severity"] == "critical" and ("vlan_inconsistency", "Azam Fiber (backup)") in a
    r["SW-2"].data["/interface/vlan/print"] = vlans
    r["SW-2"].port_down("ether1")
    worker.cycle(15)
    assert headline() == "Primary and backup down" and ("backup_down", "Azam Fiber (backup)") in open_alerts(c, world)
    r["SW-2"].port_down("ether1", False)
    c.put(f"/api/devices/{devs['SW-2']}/credential", json={"username": "ro", "secret": "wrong"})
    worker.cycle(16)
    assert headline() == "Primary down, backup unknown"
    assert ("backup_down", "Azam Fiber (backup)") in open_alerts(c, world)  # unknown is no proof of recovery


def test_severity_increase_needs_new_attention(lab, world):
    c, cid, devs, r = lab
    worker.cycle(0)
    r["SW-1"].port_down("ether5")
    worker.cycle(1)
    a = open_alerts(c, world)[("primary_down", "Azam Fiber (primary)")]
    assert c.post(f"/api/alerts/{a['id']}/acknowledge", json={"note": "team sent"}).json()["acknowledged_by"] == "eng_a"
    assert c.get("/api/alerts/count").json()["groups"] == {str(world["a"]): 1}
    worker.cycle(2)
    assert open_alerts(c, world)[("primary_down", "Azam Fiber (primary)")]["acknowledged_at"]
    r["SW-2"].port_down("ether5")
    worker.cycle(3)
    b = open_alerts(c, world)[("primary_down", "Azam Fiber (primary)")]
    assert b["id"] == a["id"] and b["severity"] == "critical" and b["acknowledged_at"] is None and b["note"] == "team sent"


def test_alerts_of_other_groups_are_invisible(lab, world, login):
    c, cid, devs, r = lab
    r["SW-1"].port_down("ether5")
    worker.cycle(0)
    a = next(iter(open_alerts(c, world).values()))
    b = login("eng_b")
    assert b.get(f"/api/alerts?group_id={world['a']}").status_code == 404 and b.get("/api/alerts/count").json()["groups"] == {}
    assert b.post(f"/api/alerts/{a['id']}/acknowledge", json={}).status_code == 404
    assert b.get(f"/api/transmissions/{a['transmission_id'] or 1}/history").status_code == 404


def test_device_failure(lab, world):
    c, cid, devs, r = lab
    worker.cycle(0)
    r["SW-1"].close()
    seen = []
    for n in (1, 2, 3):
        worker.cycle(n)
        seen.append((c.get(f"/api/devices/{devs['SW-1']}").json()["status"], paths(c, cid)["primary"]["status"]))
    # The LAN test still answers through MikroTik-1, so a dead switch management alone is not called an outage.
    assert seen == [("UNKNOWN", "UNKNOWN"), ("UNKNOWN", "UNKNOWN"), ("DOWN", "DEGRADED")]
    r["MikroTik-1"].data["/ping"] = [{"sent": "3", "received": "0"}]
    worker.cycle(4)
    p = paths(c, cid)["primary"]
    assert (p["status"], p["confidence"], p["failed_at"]) == ("DOWN", "medium", "SW-1")
    a = open_alerts(c, world)
    assert a[("device_unavailable", "SW-1")]["severity"] == "critical" and a[("device_unavailable", "SW-1")]["affected"] == ["Azam Fiber (primary)"]


def test_device_answers_ping_but_not_management(lab, world, monkeypatch):
    from app import connectors
    c, cid, devs, r = lab
    worker.cycle(0)
    monkeypatch.setattr(connectors, "icmp", lambda a: True)
    r["SW-1"].close()
    for n in (1, 2, 3, 4):
        worker.cycle(n)
    assert c.get(f"/api/devices/{devs['SW-1']}").json()["status"] == "DEGRADED" and paths(c, cid)["primary"]["status"] == "UNKNOWN"
    assert set(open_alerts(c, world)) == {("monitoring_failed", "SW-1")}


def test_endpoint_failure(lab, world):
    c, cid, devs, r = lab
    r["MikroTik-1"].data["/ping"] = [{"sent": "3", "received": "0"}]
    seen = []
    for n in range(3):
        worker.cycle(n)
        seen.append(paths(c, cid)["primary"]["status"])
    assert seen == ["HEALTHY", "HEALTHY", "DEGRADED"] and ("end_to_end_failure", "Azam Fiber (primary)") in open_alerts(c, world)


def test_route_that_disappears(lab, world):
    c, cid, devs, r = lab
    worker.cycle(0)
    assert c.get(f"/api/devices/{devs['MikroTik-1']}").json()["route_checks"]["10.20.0.0/24"]["via"] == "10.9.9.9"
    r["MikroTik-1"].data["/ip/route/print"] = [{"dst-address": "0.0.0.0/0", "gateway": "10.0.0.1", "active": "true"}]
    worker.cycle(15)
    assert paths(c, cid)["primary"]["status"] == "DEGRADED" and ("route_inconsistency", "Azam Fiber (primary)") in open_alerts(c, world)


def test_wrong_password_is_not_an_outage(lab, world):
    c, cid, devs, r = lab
    c.put(f"/api/devices/{devs['SW-1']}/credential", json={"username": "ro", "secret": "wrong"})
    for n in range(4):
        worker.cycle(n)
    d = c.get(f"/api/devices/{devs['SW-1']}").json()
    assert d["status"] == "UNKNOWN" and "refused the login" in d["status_evidence"]
    assert set(open_alerts(c, world)) == {("monitoring_failed", "SW-1")}


def test_vlan_mismatch(lab, world):
    c, cid, devs, r = lab
    r["SW-1"].data["/interface/vlan/print"] = []
    worker.cycle(0)
    p = paths(c, cid)["primary"]
    assert p["status"] == "DEGRADED" and any("VLAN mismatch" in e["text"] for e in p["verification_evidence"])


def test_wrong_interface_name_is_not_verified(lab, world):
    c, cid, devs, r = lab
    d = c.get(f"/api/clients/{cid}/transmission").json()["draft"]
    d["primary"]["hops"][1]["egress"] = "ether99"
    assert c.post(f"/api/transmissions?group_id={world['a']}", json=d).status_code == 201
    worker.cycle(0)
    p = paths(c, cid)["primary"]
    assert p["status"] == "UNKNOWN" and any("ether99 was not found" in e["text"] for e in p["verification_evidence"])


def test_interface_errors_are_reported(lab, world):
    c, cid, devs, r = lab
    port = r["SW-1"].data["/interface/print"][0]
    port["rx-error"] = "5"
    worker.cycle(0)
    port["rx-error"] = "12"
    worker.cycle(1)
    assert any("7 new errors" in e for e in paths(c, cid)["primary"]["status_evidence"])


def test_group_settings(lab, world):
    c, cid, devs, r = lab
    url = f"/api/monitoring/config?group_id={world['a']}"
    assert c.put(url, json={"poll_interval_seconds": 5}).status_code == 422
    assert c.put(url, json={"enabled": False}).json()["enabled"] is False
    worker.cycle(0)
    assert r["SW-1"].commands == []
    c.put(url, json={"down_after_failures": 1, "retries": 0, "timeout_seconds": 2})
    r["SW-1"].close()
    worker.cycle(1)
    assert c.get(f"/api/devices/{devs['SW-1']}").json()["status"] == "DOWN"


def test_deleting_a_client_closes_its_alerts(lab, world):
    c, cid, devs, r = lab
    r["SW-1"].port_down("ether5")
    worker.cycle(0)
    assert c.delete(f"/api/clients/{cid}").status_code == 204
    worker.cycle(1)
    assert not [k for k in open_alerts(c, world) if k[0] == "primary_down"]


def test_unauthorized_network_is_never_contacted(login, world):
    r = MockRouter()
    c = login("eng_a")
    d = c.post(f"/api/devices?group_id={world['a']}", json={"name": "R", "vendor": "mikrotik", "mgmt_address": "192.168.5.5",
                                                         "access_method": "api", "port": r.port}).json()
    c.put(f"/api/devices/{d['id']}/credential", json={"username": "ro", "secret": "pw"})
    res = c.post(f"/api/devices/{d['id']}/collect")
    assert res.status_code == 502 and "authorized networks" in res.json()["detail"]
    r.close()


def test_stale_data(lab, world, monkeypatch):
    c, cid, devs, r = lab
    worker.cycle(0)
    with system_session() as db:
        db.execute(update(NetworkDevice).values(status_checked_at=now() - timedelta(hours=1)))
        db.commit()
    monkeypatch.setattr(worker, "poll_device", lambda *a: None)  # polling hangs or was skipped
    worker.cycle(1)
    assert paths(c, cid)["primary"]["status"] == "STALE" and ("stale_data", "SW-1") in open_alerts(c, world)


def test_turning_monitoring_off_is_not_an_alarm(lab, world):
    c, cid, devs, r = lab
    worker.cycle(0)
    with system_session() as db:
        db.execute(update(NetworkDevice).values(status_checked_at=now() - timedelta(hours=1), polling_enabled=False))
        db.commit()
    worker.cycle(1)
    assert paths(c, cid)["primary"]["status"] == "UNVERIFIED" and open_alerts(c, world) == {}


def test_wireguard_metadata_and_status(login, world, tmp_path, monkeypatch):
    c, b = login("eng_a"), login("eng_b")
    key = base64.b64encode(b"k" * 32).decode()
    site = c.post(f"/api/wireguard/sites?group_id={world['a']}", json={"name": "Wazirabad", "endpoint": "vpn.example.net:51820"}).json()["id"]
    peer = {"site_id": site, "name": "CCR", "public_key": key, "allowed_ips": ["10.10.0.0/24"], "tunnel_address": "10.99.0.2/32"}
    assert c.post(f"/api/wireguard/peers?group_id={world['a']}", json={**peer, "public_key": "short"}).status_code == 422
    assert c.post(f"/api/wireguard/peers?group_id={world['a']}", json={**peer, "private_key": key}).status_code == 422
    assert c.post(f"/api/wireguard/peers?group_id={world['a']}", json=peer).status_code == 201
    # Overlap is caught even against a peer that belongs to a group the user cannot see.
    site_b = b.post(f"/api/wireguard/sites?group_id={world['b']}", json={"name": "Sargodha"}).json()["id"]
    clash = {"site_id": site_b, "name": "X", "public_key": base64.b64encode(b"z" * 32).decode(), "allowed_ips": ["10.10.0.0/16"]}
    assert b.post(f"/api/wireguard/peers?group_id={world['b']}", json=clash).status_code == 409

    f = tmp_path / "s.json"
    f.write_text(json.dumps({"generated": int(time.time()), "peers": [
        {"public_key": key, "allowed_ips": ["10.10.0.0/24"], "last_handshake": int(time.time()) - 5, "rx": 1, "tx": 2, "keepalive": 25}]}))
    monkeypatch.setattr(get_settings(), "wg_status_file", str(f))
    worker.cycle(1)
    p = c.get(f"/api/wireguard/peers?group_id={world['a']}").json()[0]
    assert p["status"] == "HEALTHY" and "Keepalive differs" in p["evidence"]
    f.write_text(json.dumps({"generated": int(time.time()), "peers": [{"public_key": key, "last_handshake": int(time.time()) - 999}]}))
    worker.cycle(1)
    assert c.get(f"/api/wireguard/peers?group_id={world['a']}").json()[0]["status"] == "DOWN"
    with system_session() as db:
        assert db.scalar(select(MonitoringEvent).where(MonitoringEvent.target_type == "peer", MonitoringEvent.new_state == "DOWN"))
        assert db.scalar(select(Alert.event_type).where(Alert.recovered_at.is_(None))) == "wireguard_inactive"
        assert db.scalar(select(WireguardPeer.last_handshake)) and db.scalar(select(TransmissionPath.id)) is None


def test_librenms_is_optional_and_used_as_evidence(lab, world, monkeypatch):
    c, *_ = lab
    monkeypatch.setattr(worker.librenms, "enabled", lambda: True)
    monkeypatch.setattr(worker.librenms, "devices", lambda: [{"ip": "127.0.0.1", "up": False, "status_reason": "snmp"}])
    worker.cycle(0)
    checks = c.get(f"/api/monitoring/checks?group_id={world['a']}").json()
    assert {x["evidence"] for x in checks if x["check_type"] == "librenms"} == {"LibreNMS reports down (snmp)"}
