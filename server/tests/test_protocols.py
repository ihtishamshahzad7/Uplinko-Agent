"""Every connector and every service check against a SIMULATED counterpart (see lab.py). No real device is involved."""
import shutil
import socket
import subprocess
import time

import pytest

from app.checks import runners, tls
from app.checks.net import Blocked, CheckError, resolve
from app.connectors import collect, pinger
from app.connectors.base import AuthError, ConnectorError, FingerprintMismatch, Target
from app.connectors.cli import huawei
from app.connectors.mikrotik import ssh as rosssh
from app.connectors.snmp import profiles
from app.connectors.snmp.connector import _text
from app.monitoring import measure

from .lab import CA, NTP, Agent, MockSSH, MockTelnet, OldTLS, OpenSSL, Unbound, Web, free_port, weak_rsa
from .mocks import SHOW

IF, IFX = "1.3.6.1.2.1.2.2.1.", "1.3.6.1.2.1.31.1.1.1."


@pytest.fixture
def use():
    """Starts a simulated server and closes it after the test."""
    made = []

    def go(x):
        made.append(x)
        return x
    yield go
    for x in made:
        x.close()


@pytest.fixture(scope="module")
def ca():
    return CA()


def T(port, **kw):
    return Target(**{"address": "127.0.0.1", "port": port, "username": "ro", "secret": "pw", "timeout": 5, **kw})


# ---------------------------------------------------------------- SNMP
LLDP = "1.0.8802.1.1.2.1."
CDP = "1.3.6.1.4.1.9.9.23.1.2.1.1."
CISCO = {
    "1.3.6.1.4.1.9.9.109.1.1.1.1.8.1": ("uinteger", "23"), "1.3.6.1.4.1.9.9.48.1.1.1.5.1": ("uinteger", "300"), "1.3.6.1.4.1.9.9.48.1.1.1.6.1": ("uinteger", "700"),
    "1.3.6.1.4.1.9.9.13.1.3.1.3.1": ("uinteger", "41"), "1.3.6.1.2.1.47.1.1.1.1.11.1": ("octet_str", "FOC1234X0AB"),
    LLDP + "3.7.1.3.1": ("octet_str", "lo"), LLDP + "4.1.1.5.0.1.7": ("octet_str", "agg"), LLDP + "4.1.1.7.0.1.7": ("octet_str", "Te1/1/1"),
    LLDP + "4.1.1.9.0.1.7": ("octet_str", "Agg-SW1.example.net"), LLDP + "4.1.1.10.0.1.7": ("octet_str", "IOS XE"), LLDP + "4.2.1.3.0.1.7.1.4.10.10.0.9": ("integer", "2"),
    CDP + "6.1.5": ("octet_str", "MikroTik-1"), CDP + "7.1.5": ("octet_str", "ether1"), CDP + "8.1.5": ("octet_str", "MikroTik"),
    CDP + "6.1.6": ("octet_str", "Agg-SW1"), CDP + "7.1.6": ("octet_str", "Te1/1/1"), CDP + "8.1.6": ("octet_str", "same device as over LLDP"),
    "1.3.6.1.2.1.17.7.1.4.3.1.1.100": ("octet_str", "AZAM-PRIMARY")}


@pytest.mark.parametrize(("method", "bits"), [("snmpv1", 32), ("snmp", 64)])
def test_snmp_v1_and_v2c(tmp_path, use, method, bits):
    a = use(Agent(tmp_path, "Cisco-SW9", "1.3.6.1.4.1.9.1.1208", "Cisco IOS Software, C2960X, Version 15.2(4)E8, RELEASE", CISCO))
    f = collect(method, T(a.port, secret="public"))
    lo = next(i for i in f.interfaces if i.name == "lo")
    assert (f.identity, f.os_version, lo.oper_up, lo.admin_up, lo.kind, lo.counter_bits) == ("Cisco-SW9", "15.2(4)E8", True, True, "loopback", bits)
    assert {"rx_bytes", "tx_bytes", "rx_errors", "tx_errors", "rx_drops", "tx_drops"} <= lo.counters.keys() and lo.speed_bps == 10_000_000
    assert ("lo", "127.0.0.1/8") in f.addresses and f.vlans == {100: "AZAM-PRIMARY"}
    # vendor profile chosen by sysObjectID
    assert (f.cpu_load, f.memory_used_pct) == (23, 30) and f.health["temperature"] == 41 and f.health["serial"] == "FOC1234X0AB" and "Cisco" in f.health["profile"]
    n = {x.name: x for x in f.neighbors}
    assert (n["Agg-SW1.example.net"].protocol, n["Agg-SW1.example.net"].address, n["Agg-SW1.example.net"].remote_interface) == ("lldp", "10.10.0.9", "Te1/1/1")
    assert n["MikroTik-1"].protocol == "cdp" and "Agg-SW1" not in n  # a neighbour seen over both protocols is listed once


def test_snmp_short_reading_skips_the_slow_tables(tmp_path, use):
    a = use(Agent(tmp_path, values=CISCO))
    f = collect("snmp", T(a.port, secret="public"), full=False)
    assert f.interfaces and not f.full and not f.neighbors and not f.vlans


@pytest.mark.parametrize(("user", "options"), [("u256", {}), ("u1", {"auth": "sha1"}), ("umd5", {"auth": "md5", "priv": "des"}), ("u512", {"auth": "sha512", "priv": "aes256"})])
def test_snmpv3_algorithms(tmp_path, use, user, options):
    a = use(Agent(tmp_path))
    if not a.knows(user):
        pytest.skip(f"this Net-SNMP build does not support {Agent.USERS[user]}")
    f = collect("snmpv3", T(a.port, username=user, secret="authpass123", privacy_secret="privpass123", options=options))
    assert f.identity == "lab-agent" and f.warnings == []


def test_snmpv3_wrong_passwords_and_missing_encryption(tmp_path, use):
    a = use(Agent(tmp_path))
    good = {"username": "u256", "secret": "authpass123", "privacy_secret": "privpass123"}
    with pytest.raises(AuthError):
        collect("snmpv3", T(a.port, **{**good, "secret": "wrongpass999"}))
    with pytest.raises(AuthError):
        collect("snmpv3", T(a.port, **{**good, "username": "nobody"}))
    with pytest.raises(ConnectorError):  # a wrong privacy password gives no usable answer
        collect("snmpv3", T(a.port, **{**good, "privacy_secret": "wrongpriv99", "timeout": 1}))
    f = collect("snmpv3", T(a.port, **{**good, "privacy_secret": ""}))
    assert "without encryption" in f.warnings[0]


def test_snmp_wrong_community_and_silence(tmp_path, use):
    a = use(Agent(tmp_path))
    for port, secret in ((a.port, "wrong"), (free_port(socket.SOCK_DGRAM), "public")):
        with pytest.raises(ConnectorError, match="SNMP"):
            collect("snmp", T(port, secret=secret, timeout=1))


def test_snmp_vendor_profiles(tmp_path, use):
    m = "1.3.6.1.4.1.14988.1.1."
    a = use(Agent(tmp_path, "MT", "1.3.6.1.4.1.14988.1", "RouterOS CCR2004", {m + "4.4.0": ("octet_str", "7.16"), m + "7.3.0": ("octet_str", "ABC123"), m + "3.11.0": ("uinteger", "465"), "1.3.6.1.2.1.25.3.3.1.2.196608": ("uinteger", "17")}))
    f = collect("snmpv1", T(a.port, secret="public"))
    assert (f.os_version, f.health["serial"], f.health["temperature"]) == ("7.16", "ABC123", 46.5) and f.cpu_load == 17  # CPU from HOST-RESOURCES
    ont = "1.3.6.1.4.1.2011.6.128.1.1.2.46.1.15.4194312192."
    b = use(Agent(tmp_path, "OLT-1", "1.3.6.1.4.1.2011.2.248", "Huawei Integrated Access Software", {ont + str(i): ("integer", "1" if i < 5 else "2") for i in range(7)}))
    f = collect("snmp", T(b.port, secret="public"))
    assert f.health["onts_total"] == 7 and f.health["onts_online"] == 5
    c = use(Agent(tmp_path, "OLT-2", "1.3.6.1.4.1.37950.1.1.5", "V1600G1"))
    f = collect("snmp", T(c.port, secret="public"))
    assert f.identity == "OLT-2" and f.health["profile"] == "Standard MIBs" and f.interfaces  # an unknown vendor still works


def test_snmp_profile_rules():
    assert profiles.select("1.3.6.1.4.1.9.1.1208")[0] == "cisco" and profiles.select("1.3.6.1.4.1.99.1")[0] == ""  # .9 is not a prefix of .99
    assert profiles.select("1.3.6.1.4.1.99.1", "huawei_olt")[0] == "huawei_olt"
    assert [profiles.reduce(h, ["3", "x", "5"]) for h in ("max", "sum", "avg", "count", "count=5", "first")] == [5, 8, 4, 3, 1, "3"]
    with pytest.raises(ValueError):
        profiles.check({"name": "x", "sys_object_id": ["1.3"], "scalars": {"a": {"oid": "1.3; reboot"}}})
    assert _text(b"\x00\x11\xaa") == "00:11:aa" and _text(b"plain\x00") == "plain"


def test_snmp_has_no_write_operation():
    import inspect

    from app.connectors.snmp import connector
    assert not {"set_cmd", "send_notification"} & {n for n in inspect.getsource(connector).replace("(", " ").replace(".", " ").split()}


# ---------------------------------------------------------------- counters
def test_counter_growth():
    assert measure.increase(10, 25, 64) == 15 and measure.increase(25, 10, 64) is None  # a restart is not traffic
    assert measure.increase(2**32 - 100, 50, 32, 1000) == 150 and measure.increase(2**32 - 100, 50, 32, 10) is None
    r = {"rx_bytes": 0}, {"rx_bytes": 7_500_000}
    assert measure.rate(*r, "rx_bytes", 60, 64, 10**9) == 1_000_000 and measure.rate(*r, "tx_bytes", 60, 64, None) is None
    assert measure.rate(*r, "rx_bytes", 60, 32, 10**10) is None  # a 32-bit counter goes round several times a minute at 10 Gbit/s


# ---------------------------------------------------------------- SSH and Telnet
ROS = {
    "/system identity print": "  name: MikroTik-1\n",
    "/system resource print": "                   uptime: 3w2d4h\n                  version: 7.16.1 (stable)\n              free-memory: 750.0MiB\n             total-memory: 1000.0MiB\n                 cpu-load: 7%\n               board-name: CCR2004-1G-12S+2XS\n",
    "/interface print terse without-paging": " 0 R   comment=to core router name=ether1 default-name=ether1 type=ether mtu=1500 mac-address=AA:BB:CC:00:00:01 last-link-up-time=2026-12-01 10:00:00 link-downs=2\n"
                                             " 1 X   name=ether9 type=ether mtu=1500 mac-address=AA:BB:CC:00:00:09 link-downs=0\n 2 DR  name=<pppoe-user1> type=pppoe-in mtu=1480\n 3 R   name=vlan100-azam type=vlan mtu=1500\n",
    "/interface vlan print terse without-paging": " 0 R name=vlan100-azam mtu=1500 vlan-id=100 interface=ether1\n",
    "/ip address print terse without-paging": " 0   address=10.20.0.1/24 network=10.20.0.0 interface=vlan100-azam\n 1 D address=100.64.0.1/32 interface=<pppoe-user1>\n",
    "/ip neighbor print terse without-paging": " 0 interface=ether1,bridge1 address=10.10.0.3 mac-address=AA:BB:CC:00:00:03 identity=Cisco-SW1 platform=cisco WS-C2960X interface-name=GigabitEthernet1/0/1\n",
    "/ip route print terse without-paging where static": " 0 A S dst-address=0.0.0.0/0 gateway=10.0.0.1 distance=1\n"}


def test_mikrotik_over_ssh(use):
    s = use(MockSSH(ROS))
    f = collect("ssh", T(s.port, vendor="mikrotik"))
    assert (f.identity, f.model, f.os_version, f.cpu_load, f.memory_used_pct) == ("MikroTik-1", "CCR2004-1G-12S+2XS", "7.16.1 (stable)", 7.0, 25.0)
    by = {i.name: i for i in f.interfaces}
    assert by["ether1"].oper_up and by["ether1"].description == "to core router" and by["ether1"].vlans == [100] and by["ether9"].admin_up is False
    assert "<pppoe-user1>" not in by and f.addresses == [("vlan100-azam", "10.20.0.1/24")] and f.routes[0].prefix == "0.0.0.0/0"
    assert (f.neighbors[0].name, f.neighbors[0].local_interface, f.neighbors[0].platform) == ("Cisco-SW1", "ether1", "cisco WS-C2960X")
    assert set(s.sent) <= rosssh.ALLOWED and all(" print" in c for c in rosssh.ALLOWED)
    assert f.fingerprint.startswith("ssh-sha256:")


def test_ssh_key_is_checked_before_the_password_is_sent(use):
    s = use(MockSSH(ROS))
    good = collect("ssh", T(s.port, vendor="mikrotik")).fingerprint
    assert collect("ssh", T(s.port, vendor="mikrotik", fingerprint=good)).identity
    s.logins.clear()
    with pytest.raises(FingerprintMismatch):
        collect("ssh", T(s.port, vendor="mikrotik", fingerprint="ssh-sha256:other"))
    assert s.logins == []
    with pytest.raises(AuthError):
        collect("ssh", T(s.port, vendor="mikrotik", secret="wrong"))


VRP = {
    "display version": "Huawei Versatile Routing Platform Software\nVRP (R) software, Version 5.170 (S5720 V200R019C10SPC500)\nCopyright (C) 2000-2020 HUAWEI TECH Co., Ltd.\nHUAWEI S5720-28X-LI-AC Routing Switch uptime is 12 weeks, 3 days, 4 hours, 5 minutes\n",
    "display interface brief": "PHY: Physical\n*down: administratively down\nInUti/OutUti: input utility/output utility\nInterface                   PHY   Protocol  InUti OutUti   inErrors  outErrors\nGigabitEthernet0/0/1        up    up        0.01%  0.02%          5          0\nGigabitEthernet0/0/2        *down down         0%     0%          0          0\nGigabitEthernet0/0/3        down  down         0%     0%          0          0\nVlanif10                    up    up           --     --          0          0\n",
    "display interface description": "Interface                     PHY     Protocol Description\nGE0/0/1                       up      up       to MikroTik-1\nGE0/0/2                       *down   down\n",
    "display vlan": "The total number of vlans is : 2\nVID  Status  Property      MAC-LRN Statistics Description\n1    enable  default       enable  disable    VLAN 0001\n100  enable  default       enable  disable    AZAM-PRIMARY\n",
    "display lldp neighbor brief": "Local Intf       Neighbor Dev             Neighbor Intf             Exptime(s)\nGE0/0/1          MikroTik-1               ether1                    104\n",
    "display cpu-usage": "CPU Usage Stat. Cycle: 60 (Second)\nCPU Usage            : 9% Max: 99%\n", "display memory-usage": " Memory Using Percentage Is: 33%\n"}


@pytest.mark.parametrize("method", ["ssh", "telnet"])
def test_huawei_vrp(use, method):
    s = use(MockSSH(VRP, "<SW-Huawei>") if method == "ssh" else MockTelnet(VRP, "<SW-Huawei>"))
    f = collect(method, T(s.port, vendor="huawei_vrp"))
    by = {i.name: i for i in f.interfaces}
    assert (f.identity, f.model, f.cpu_load, f.memory_used_pct) == ("SW-Huawei", "S5720-28X-LI-AC", 9.0, 33.0) and "V200R019C10SPC500" in f.os_version
    assert by["GigabitEthernet0/0/1"].oper_up and by["GigabitEthernet0/0/1"].description == "to MikroTik-1" and by["GigabitEthernet0/0/1"].counters["rx_errors"] == 5
    assert by["GigabitEthernet0/0/2"].admin_up is False and by["GigabitEthernet0/0/3"].admin_up is True and by["GigabitEthernet0/0/3"].oper_up is False
    assert f.vlans[100] == "AZAM-PRIMARY" and (f.neighbors[0].name, f.neighbors[0].local_interface) == ("MikroTik-1", "GigabitEthernet0/0/1")
    assert [c for c in s.sent if not c.startswith(("display ", "screen-length")) and c != "quit"] == []


@pytest.mark.parametrize("method", ["ssh", "telnet"])
def test_huawei_olt_session_sends_no_configuration(use, method):
    out = {"display version": "  VERSION : MA5600V800R018C10\n  PRODUCT : MA5608T\n", "display board 0": "  0       H806GPBD   Normal\n"}
    s = use(MockSSH(out, "MA5608T>") if method == "ssh" else MockTelnet(out, "MA5608T>"))
    f = collect(method, T(s.port, vendor="huawei_olt"))
    assert (f.identity, f.model) == ("MA5608T", "MA5608T") and "0: H806GPBD Normal" in f.health["boards"]
    assert [c for c in s.sent if not c.startswith("display ")] == ["undo smart", "scroll", "quit"]  # not 'infoswitch', 'enable' or 'config'


def test_nothing_but_read_commands_can_leave(use):
    from app.connectors import cli
    s = use(MockSSH(VRP, "<SW-Huawei>"))
    with cli.shell(T(s.port), "huawei", False) as (c, _):
        for bad in ("system-view", "reboot", "save", "undo shutdown", "display version\nreboot", "undo info-center enable"):
            with pytest.raises(PermissionError):
                c.send_command(bad)
    assert not {"system-view", "reboot", "save"} & set(s.sent)


def test_huawei_olt_parser():
    f = huawei.parse_olt({"version": "  VERSION : MA5600V800R018C10\n  PATCH   : SPH205\n  PRODUCT : MA5608T\n\n  Uptime is 123 day(s), 4 hour(s)\n",
                          "boards": "  SlotID  BoardName  Status          SubType0 SubType1    Online/Offline\n  0       H806GPBD   Normal\n  1       H806GPBD   Failed\n  2       H801MCUD1  Active_normal   CPCA\n"}, "OLT-1")
    assert (f.model, f.os_version, f.uptime) == ("MA5608T", "MA5600V800R018C10 SPH205", "123 day(s), 4 hour(s)")
    assert f.warnings[0] == "Board H806GPBD in slot 1 reports Failed"
    assert all(c.startswith("display ") for v in ("huawei_olt", "huawei_vrp") for c in huawei.commands(v, True).values())


def test_cisco_over_telnet(use):
    s = use(MockTelnet(SHOW, "Cisco-SW1#"))
    f = collect("telnet", T(s.port, vendor="cisco_ios"))
    assert f.identity == "Cisco-SW1" and f.vlans[100] == "AZAM-PRIMARY" and f.neighbors[0].protocol == "cdp" and f.fingerprint == ""
    assert [c for c in s.sent if not c.startswith(("show ", "terminal ")) and c != "exit"] == []
    with pytest.raises(ConnectorError):
        collect("telnet", T(s.port, vendor="cisco_ios", secret="wrong", timeout=3))
    with pytest.raises(ConnectorError, match="not available"):
        collect("telnet", T(s.port, vendor="mikrotik"))


# ---------------------------------------------------------------- ICMP
def test_ping_output():
    p = pinger.parse("5 packets transmitted, 4 received, 20% packet loss, time 1215ms\nrtt min/avg/max/mdev = 0.021/1.5/3.25/0.01 ms\n")
    assert (p.loss_pct, p.rtt_min, p.rtt_avg, p.rtt_max) == (20.0, 0.021, 1.5, 3.25)
    assert pinger.parse("ping: unknown host").loss_pct == 100.0


def test_ping_check(monkeypatch):
    if not shutil.which("ping"):
        pytest.skip("ping not installed")
    o = runners.run_icmp("127.0.0.1", None, "x", {"count": 2}, 2, {})
    assert o.state == "HEALTHY" and o.response_ms is not None and o.metrics["loss_pct"] == 0
    monkeypatch.setattr(pinger, "ping", lambda *a: pinger.Ping(5, 3, 1, 2, 3))
    assert runners.run_icmp("127.0.0.1", None, "x", {}, 2, {}).state == "DEGRADED"
    monkeypatch.setattr(pinger, "ping", lambda *a: pinger.Ping(5, 0))
    with pytest.raises(CheckError):
        runners.run_icmp("127.0.0.1", None, "x", {}, 2, {})


# ---------------------------------------------------------------- HTTP, TCP
def test_http_check(use):
    w = use(Web(answers={"/": (200, "Welcome", {}), "/moved": (302, "", {"Location": "http://169.254.169.254/"}), "/broken": (500, "x", {})}))

    def run(**opt):
        return runners.run_http("127.0.0.1", w.port, "portal.lab.test", opt, 3, {})
    o = run(contains="Welcome")
    assert o.state == "HEALTHY" and o.details["status"] == 200 and w.seen[0][1]["Host"].startswith("portal.lab.test")
    assert run(path="/moved").details["location"] and len(w.seen) == 2  # a redirect is reported, not followed
    for opt, text in (({"path": "/broken"}, "HTTP 500"), ({"contains": "Goodbye"}, "expected text"), ({"path": "/moved", "expect_status": "200"}, "302 instead of 200")):
        with pytest.raises(CheckError, match=text):
            run(**opt)
    assert run(path="/broken", expect_status="200, 500-503").state == "HEALTHY"
    w.delay = 0.2
    assert run(warn_ms=50).state == "DEGRADED"
    with pytest.raises(CheckError, match="refused"):
        runners.run_http("127.0.0.1", free_port(), "x", {}, 2, {})


def test_tcp_check(use):
    w = use(Web())
    assert runners.run_tcp("127.0.0.1", w.port, "x", {}, 2, {}).state == "HEALTHY"
    with pytest.raises(CheckError):
        runners.run_tcp("127.0.0.1", free_port(), "x", {}, 2, {})


def test_not_http_and_silent_servers():
    s = socket.create_server(("127.0.0.1", 0))  # accepts and never answers
    port, start = s.getsockname()[1], time.monotonic()
    for kind in ("http", "https", "tls"):
        with pytest.raises(CheckError):
            runners.RUNNERS[kind]("127.0.0.1", port, "x", {}, 1, {})
    assert time.monotonic() - start < 25
    s.close()


# ---------------------------------------------------------------- TLS
def test_certificate_is_valid(tmp_path, use, ca):
    w = use(Web(ca.issue(tmp_path, ("portal.lab.test", "*.apps.lab.test", "127.0.0.1"))))
    o = runners.run_tls("127.0.0.1", w.port, "portal.lab.test", {"ca": ca.pem}, 3, {})
    c = o.certificate
    assert o.state == "HEALTHY" and c["chain_ok"] and c["hostname_ok"] and c["grade"] == "good" and c["issuer"] == "Lab Root CA" and 88 < o.metrics["cert_days"] < 91
    assert c["protocols"] == {"TLS 1.0": False, "TLS 1.1": False, "TLS 1.2": True, "TLS 1.3": True} and c["weak_ciphers"] == [] and len(c["chain"]) == 2
    assert runners.run_tls("127.0.0.1", w.port, "x.apps.lab.test", {"ca": ca.pem}, 3, {}).certificate["hostname_ok"]
    assert runners.run_tls("127.0.0.1", w.port, "127.0.0.1", {"ca": ca.pem}, 3, {}).certificate["hostname_ok"]


@pytest.mark.parametrize(("names", "days", "trusted", "host", "words"), [
    (("portal.lab.test",), -2, True, "portal.lab.test", "expired on"), (("portal.lab.test",), 90, False, "portal.lab.test", "chain not trusted"),
    (("other.lab.test",), 90, True, "portal.lab.test", "host name does not match"), (("*.lab.test",), 90, True, "a.b.lab.test", "host name does not match")])
def test_certificate_problems(tmp_path, use, ca, names, days, trusted, host, words):
    w = use(Web(ca.issue(tmp_path, names, days)))
    o = runners.run_tls("127.0.0.1", w.port, host, {"ca": ca.pem} if trusted else {}, 3, {})
    assert o.state == "DEGRADED" and words in o.evidence, o.evidence


def test_weak_key(tmp_path, use, ca):
    s = use(OpenSSL(ca.issue(tmp_path, key=weak_rsa()), "-cipher", "ALL:@SECLEVEL=0"))
    c = tls.inspect("127.0.0.1", s.port, "lab.test", 3, ca.pem)
    assert c["key"] == "RSA 1024" and not c["key_ok"] and "weak key" in tls.judge(c, {})[1]


def test_old_protocols_and_weak_ciphers_are_found_without_using_them(tmp_path, use, ca):
    pem = ca.issue(tmp_path, key=__import__("cryptography").hazmat.primitives.asymmetric.rsa.generate_private_key(65537, 2048))
    s = use(OpenSSL(pem, "-cipher", "ALL:eNULL:@SECLEVEL=0", "-serverpref"))
    a = tls.assess("127.0.0.1", s.port, "lab.test", 3)
    assert a["protocols"]["TLS 1.0"] and a["protocols"]["TLS 1.1"] and a["protocols"]["TLS 1.2"] and a["grade"] == "weak"
    assert any("NULL" in w for w in a["weak_ciphers"]) and any("anon" in w for w in a["weak_ciphers"])
    only12 = use(OpenSSL(pem, "-tls1_2"))
    assert tls.assess("127.0.0.1", only12.port, "lab.test", 3)["grade"] == "acceptable"
    ctx = tls.context(False)
    assert ctx.minimum_version == tls.ssl.TLSVersion.TLSv1_2  # our own connections never go lower


def test_server_with_obsolete_tls_only(use):
    s = use(OldTLS())
    with pytest.raises(CheckError, match="Only obsolete encryption is offered .TLS 1.0"):
        runners.run_tls("127.0.0.1", s.port, "old.lab.test", {}, 2, {})


def test_https_check_includes_the_certificate(tmp_path, use, ca):
    w = use(Web(ca.issue(tmp_path, ("portal.lab.test",), 10)))
    o = runners.run_https("127.0.0.1", w.port, "portal.lab.test", {"ca": ca.pem, "contains": "Welcome"}, 3, {})
    assert o.state == "HEALTHY" and o.details["status"] == 200 and o.certificate["chain_ok"] and "HTTP 200" in o.evidence and "certificate valid until" in o.evidence
    before = o.details
    w.close()
    w2 = use(Web(ca.issue(tmp_path, ("portal.lab.test",), 90)))
    o2 = runners.run_https("127.0.0.1", w2.port, "portal.lab.test", {"ca": ca.pem}, 3, before)
    assert o2.details["assessment"]["fingerprint"] != before["assessment"]["fingerprint"]  # a new certificate is assessed at once


# ---------------------------------------------------------------- DNS, NTP
def test_dns_check(tmp_path, use):
    u = use(Unbound(tmp_path))

    def run(q, record="A", expect=""):
        return runners.run_dns("127.0.0.1", u.port, "x", {"query": q, "record": record, "expect": expect}, 3, {})
    assert run("www.lab.test", expect="10.10.0.80").details["answers"] == ["10.10.0.80"]
    assert run("big.lab.test", "TXT").details["tcp"] is True  # too large for UDP
    for args, text in ((("www.lab.test", "A", "10.9.9.9"), "instead of"), (("nothing.lab.test",), "NXDOMAIN"), (("www.lab.test", "MX"), "no MX record")):
        with pytest.raises(CheckError, match=text):
            run(*args)
    with pytest.raises(CheckError):
        runners.run_dns("127.0.0.1", free_port(socket.SOCK_DGRAM), "x", {"query": "a.test"}, 1, {})


def test_ntp_check(use):
    def run(s, **opt):
        return runners.run_ntp("127.0.0.1", s.port, "x", opt, 1, {})
    o = run(use(NTP()))
    assert o.state == "HEALTHY" and abs(o.metrics["offset_ms"]) < 200 and o.details["stratum"] == 2
    assert run(use(NTP(shift=5))).state == "DEGRADED" and run(use(NTP(shift=5)), max_offset_ms=10000).state == "HEALTHY"
    assert "not synchronized" in run(use(NTP(leap=3))).evidence
    for bad in (NTP(stratum=0), NTP(echo=False)):
        with pytest.raises(CheckError):
            run(use(bad))


def test_ntp_against_chrony(tmp_path):
    if not shutil.which("chronyd"):
        pytest.skip("chrony not installed")
    port = free_port(socket.SOCK_DGRAM)
    conf = tmp_path / "chrony.conf"
    conf.write_text(f"port {port}\nbindaddress 127.0.0.1\nallow 127.0.0.1\nlocal stratum 8\ncmdport 0\npidfile {tmp_path}/c.pid\nbindcmdaddress /\n")
    p = subprocess.Popen(["chronyd", "-x", "-d", "-U", "-u", "root", "-f", str(conf)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    time.sleep(1.5)
    try:
        o = runners.run_ntp("127.0.0.1", port, "x", {}, 2, {})
        assert o.details["stratum"] == 8 and abs(o.metrics["offset_ms"]) < 50
    finally:
        p.kill()


# ---------------------------------------------------------------- where checks may go
def test_only_approved_addresses(monkeypatch):
    with pytest.raises(Blocked, match="not inside the approved networks"):
        resolve("10.1.1.1", lambda a: False)
    monkeypatch.setattr(socket, "getaddrinfo", lambda *a, **k: [(2, 1, 6, "", (ip, 0)) for ip in ("169.254.169.254", "10.10.0.5")])
    assert resolve("mixed.test", lambda a: a.startswith("10.10.")) == "10.10.0.5"
    with pytest.raises(CheckError):
        monkeypatch.setattr(socket, "getaddrinfo", lambda *a, **k: (_ for _ in ()).throw(OSError()))
        resolve("gone.test", lambda a: True)


def test_containers_of_the_server_itself_are_out_of_reach(monkeypatch):
    import ipaddress

    from app.core import net
    monkeypatch.setattr(net, "own_networks", lambda: (ipaddress.ip_network("172.18.0.0/16"),))
    assert not net.is_authorized("172.18.0.3", ["172.16.0.0/12"]) and net.is_authorized("172.20.0.3", ["172.16.0.0/12"])
