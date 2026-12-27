import shutil
import socket
import subprocess
import time

import pytest

from app.connectors import collect
from app.connectors.base import AuthError, ConnectorError, FingerprintMismatch, Target, parse_vlan_list
from app.connectors.cisco import connector as cisco
from app.connectors.mikrotik.connector import ping_from_router
from app.connectors.mikrotik.protocol import ALLOWED, RouterOSClient, encode_length

from .mocks import SHOW, MockRouter


@pytest.fixture
def router():
    r = MockRouter()
    yield r
    r.close()


def target(r, **kw):
    return Target(**{"address": "127.0.0.1", "port": r.port, "username": "ro", "secret": "pw", "timeout": 3, "vendor": "mikrotik", **kw})


def test_length_encoding():
    assert [encode_length(n).hex() for n in (0x7F, 0x80, 0x4000, 0x200000)] == ["7f", "8080", "c04000", "e0200000"]


def test_mikrotik_collection(router):
    f = collect("api", target(router))
    assert (f.identity, f.model, f.cpu_load, f.memory_used_pct) == ("MikroTik-1", "CCR2004", 7.0, 25.0)
    by = {i.name: i for i in f.interfaces}
    assert "<pppoe-user1>" not in by  # subscriber sessions are left out
    assert by["ether1"].oper_up and by["ether9"].admin_up is False
    assert by["ether1"].vlans == [100, 300, 310, 311, 312] and set(f.vlans) == {100, 300, 310, 311, 312}
    assert f.neighbors[0].name == "Cisco-SW1.example.net" and "0.0.0.0/0" in {r.prefix for r in f.routes}
    assert by["ether1"].counters["tx_bytes"] == 2000 and f.bridges[0]["name"] == "bridge1" and f.arp[0]["address"] == "10.20.0.9"


def test_mikrotik_only_reads(router):
    collect("api", target(router))
    ping_from_router(target(router), False, "10.20.0.1")
    assert set(router.commands) <= ALLOWED and all(c.endswith("/print") or c == "/ping" for c in ALLOWED)
    with RouterOSClient(target(router), False) as c, pytest.raises(PermissionError):
        c.query("/interface/set", "=disabled=yes")


def test_mikrotik_legacy_login():
    r = MockRouter(legacy=True)
    assert collect("api", target(r), full=False).identity == "MikroTik-1"
    r.close()


def test_mikrotik_missing_feature_is_a_warning(router):
    del router.data["/interface/bridge/vlan/print"]
    f = collect("api", target(router))
    assert f.identity and "bridge VLANs" in f.warnings[0]


def test_mikrotik_errors(router):
    with pytest.raises(AuthError):
        collect("api", target(router, secret="bad"))
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        with pytest.raises(ConnectorError, match="not reachable"):
            collect("api", target(router, port=s.getsockname()[1]))


class FakeSSH:
    sent: list = []

    def __init__(self, **kw):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *a):
        pass

    def send_command(self, cmd, **kw):
        self.sent.append(cmd)
        return SHOW.get(cmd, "          ^\n% Invalid input detected at '^' marker.")


def test_cisco_collection(monkeypatch):
    import netmiko
    monkeypatch.setattr(netmiko, "ConnectHandler", FakeSSH)
    monkeypatch.setattr(cisco, "host_key_fingerprint", lambda t: "ssh-sha256:abc")
    f = collect("ssh", Target("10.0.0.3", "ro", "pw", vendor="cisco_ios"))
    assert f.identity == "Cisco-SW1" and f.model.startswith("WS-C2960X") and f.os_version == "15.2(4)E8"
    by = {i.name: i for i in f.interfaces}
    assert by["GigabitEthernet1/0/1"].oper_up is True and by["GigabitEthernet1/0/10"].oper_up is False
    assert by["GigabitEthernet1/0/24"].admin_up is False and by["GigabitEthernet1/0/10"].admin_up is True
    assert f.vlans == {1: "default", 100: "AZAM-PRIMARY", 200: "AZAM-BACKUP"}
    assert by["GigabitEthernet1/0/1"].vlans == [100, 200] and by["GigabitEthernet1/0/10"].vlans == [100]
    assert (f.neighbors[0].name, f.neighbors[0].local_interface) == ("MikroTik-1", "GigabitEthernet1/0/1")
    assert {(r.prefix, r.protocol) for r in f.routes} == {("0.0.0.0/0", "static"), ("10.10.0.0/24", "connected")}
    assert any("lldp" in w for w in f.warnings)  # unsupported command noted, collection continued
    assert all(c.startswith("show ") for c in FakeSSH.sent)


def test_changed_host_key_blocks_login(monkeypatch):
    import netmiko
    monkeypatch.setattr(netmiko, "ConnectHandler", lambda **k: pytest.fail("password must not be sent"))
    monkeypatch.setattr(cisco, "host_key_fingerprint", lambda t: "ssh-sha256:new")
    with pytest.raises(FingerprintMismatch):
        collect("ssh", Target("10.0.0.3", "ro", "pw", vendor="cisco_ios", fingerprint="ssh-sha256:old"))


@pytest.mark.parametrize("vendor", ["cisco_ios", "cisco_xe", "cisco_nxos"])
def test_cisco_commands_are_show_only(vendor):
    assert all(c.startswith("show ") for c in cisco.commands(vendor, True).values())


def test_vlan_list():
    assert parse_vlan_list("1, 5-7,9999") == [1, 5, 6, 7]


def test_mikrotik_looks_up_client_routes_exactly(router):
    f = collect("api", target(router, prefixes=["10.20.0.0/24", "10.77.0.0/24"]))
    assert f.route_checks == {"10.20.0.0/24": "10.9.9.9", "10.77.0.0/24": None}


def test_mikrotik_huge_arp_table_is_not_downloaded(router, monkeypatch):
    from app.connectors.mikrotik import connector
    monkeypatch.setattr(connector, "MAX_ARP", 0)
    f = collect("api", target(router))
    assert f.arp == [] and router.commands.count("/ip/arp/print") == 1 and "ARP table not read" in f.warnings[0]


def test_timeout_is_an_error_not_a_hang():
    s = socket.create_server(("127.0.0.1", 0))  # accepts and never answers
    start = time.monotonic()
    with pytest.raises(ConnectorError):
        collect("api", Target("127.0.0.1", "ro", "pw", port=s.getsockname()[1], timeout=1, vendor="mikrotik"))
    with pytest.raises(ConnectorError):
        collect("ssh", Target("127.0.0.1", "ro", "pw", port=s.getsockname()[1], timeout=1, vendor="cisco_ios"))
    assert time.monotonic() - start < 20
    s.close()


def test_cisco_login_refused(monkeypatch):
    import netmiko
    from netmiko.exceptions import NetmikoAuthenticationException

    def refuse(**kw):
        raise NetmikoAuthenticationException("x")
    monkeypatch.setattr(netmiko, "ConnectHandler", refuse)
    monkeypatch.setattr(cisco, "host_key_fingerprint", lambda t: "k")
    with pytest.raises(AuthError):
        collect("ssh", Target("10.0.0.3", vendor="cisco_ios"))


def test_cisco_route_lookup():
    assert cisco.route_command("10.20.0.0/24") == "show ip route 10.20.0.0 255.255.255.0"
    with pytest.raises(ValueError):
        cisco.route_command("10.0.0.0/24 ; reload")
    text = "Routing entry for 10.20.0.0/24\n  Known via \"ospf 1\", distance 110\n  Routing Descriptor Blocks:\n  * 10.1.1.1, from 10.1.1.1, via Vlan5\n"
    assert cisco.parse_route(text, "10.20.0.0/24") == "10.1.1.1"
    assert cisco.parse_route("% Subnet not in table", "10.20.0.0/24") is None


def test_unknown_vendor_and_method():
    with pytest.raises(ConnectorError, match="only available for Cisco"):
        collect("ssh", Target("10.0.0.1", vendor="mikrotik"))
    with pytest.raises(ConnectorError):
        collect("telnet", Target("10.0.0.1"))


@pytest.fixture
def snmpd(tmp_path):
    if not shutil.which("snmpd"):
        pytest.skip("snmpd not installed")
    conf = tmp_path / "snmpd.conf"
    conf.write_text("rocommunity public 127.0.0.1\nsysName lab-agent\ncreateUser uplinko SHA-256 authpass123 AES privpass123\nrouser uplinko priv\n")
    p = subprocess.Popen(["snmpd", "-f", "-C", "-c", str(conf), "-p", str(tmp_path / "pid"), "udp:127.0.0.1:16161"],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env={"SNMP_PERSISTENT_DIR": str(tmp_path), "PATH": "/usr/sbin:/usr/bin"})
    time.sleep(1.5)
    yield
    p.kill()


def test_snmp_against_real_net_snmp_agent(snmpd):
    f = collect("snmp", Target("127.0.0.1", secret="public", port=16161, timeout=5))
    lo = next(i for i in f.interfaces if i.name == "lo")
    assert f.identity == "lab-agent" and lo.oper_up and "rx_errors" in lo.counters


def test_snmpv3_against_real_net_snmp_agent(snmpd):
    t = {"username": "uplinko", "port": 16161, "timeout": 5}
    f = collect("snmpv3", Target("127.0.0.1", secret="authpass123", privacy_secret="privpass123", **t))
    assert f.identity == "lab-agent"
    with pytest.raises(AuthError):
        collect("snmpv3", Target("127.0.0.1", secret="wrongpass999", privacy_secret="privpass123", **t))
