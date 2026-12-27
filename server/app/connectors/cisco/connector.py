"""Read-only Cisco collection over SSH or Telnet (Netmiko + NTC templates).

Only the fixed 'show' commands below are ever sent. A command that a model does not support is
recorded as a warning and the rest of the collection continues.
"""
import ipaddress
import re
from typing import Any

from ..base import (
    ConnectorError,
    Facts,
    Interface,
    Neighbor,
    Route,
    Target,
    parse_vlan_list,
)
from ..cli import host_key_fingerprint, shell

BASE = {"version": "show version", "interfaces": "show interfaces"}
FULL = {
    "vlans": "show vlan", "trunks": "show interfaces switchport", "lldp": "show lldp neighbors detail",
    "cdp": "show cdp neighbors detail", "routes": "show ip route static", "connected": "show ip route connected",
}
NXOS = {"interfaces": "show interface", "trunks": "show interface switchport", "connected": "show ip route direct"}
PLATFORMS = {"cisco_ios": "cisco_ios", "cisco_xe": "cisco_ios", "cisco_nxos": "cisco_nxos"}


def commands(vendor: str, full: bool) -> dict[str, str]:
    cmds = {**BASE, **(FULL if full else {})}
    if vendor == "cisco_nxos":
        cmds.update({k: v for k, v in NXOS.items() if k in cmds})
    assert all(c.startswith("show ") for c in cmds.values())
    return cmds


def _first(row: dict[str, Any], *keys: str) -> str:
    for k in keys:
        v = row.get(k)
        if isinstance(v, list):
            v = v[0] if v else ""
        if v:
            return str(v)
    return ""


def _up(v: str) -> bool | None:
    v = v.lower()
    return None if not v else v.startswith("up") or v.startswith("connected")


def build_facts(parsed: dict[str, Any], warnings: list[str], full: bool) -> Facts:
    """Turn parsed command output into Facts. Pure function, tested with recorded-format output."""
    f = Facts(full=full, warnings=warnings)
    for r in parsed.get("version", [])[:1]:
        f.identity, f.model = _first(r, "hostname"), _first(r, "hardware", "platform")
        f.os_version, f.uptime = _first(r, "version", "os"), _first(r, "uptime")
    by: dict[str, Interface] = {}
    for r in parsed.get("interfaces", []):
        name = _first(r, "interface")
        if not name:
            continue
        link = _first(r, "link_status", "admin_state")
        i = Interface(name=name, kind=_first(r, "hardware_type"), description=_first(r, "description"),
                      mac=_first(r, "mac_address", "address"),
                      admin_up=None if not link else "admin" not in link.lower(),
                      oper_up=_up(_first(r, "protocol_status") or link))
        for key, field in (("rx_errors", "input_errors"), ("tx_errors", "output_errors"), ("rx_bytes", "input_bytes"),
                           ("tx_bytes", "output_bytes"), ("crc_errors", "crc")):
            if _first(r, field).isdigit():
                i.counters[key] = int(_first(r, field))
        if m := re.match(r"(\d+)\s*[Kk]bit", _first(r, "bandwidth")):
            i.speed_bps = int(m[1]) * 1000
        by[name] = i
        for a, p in zip(_as_list(r.get("ip_address")), _as_list(r.get("prefix_length")), strict=False):
            if a and p:
                f.addresses.append((name, f"{a}/{p}"))
    f.interfaces = list(by.values())
    for r in parsed.get("vlans", []):
        vid = _first(r, "vlan_id")
        if vid.isdigit() and 1 <= int(vid) <= 4094:
            f.vlans[int(vid)] = _first(r, "vlan_name", "name")
    for r in parsed.get("trunks", []):
        i = by.get(expand(_first(r, "interface")))
        if not i:
            continue
        if "trunk" in _first(r, "mode", "admin_mode").lower():
            allowed = ",".join(map(str, _as_list(r.get("trunking_vlans"))))
            i.vlans = [v for v in parse_vlan_list(allowed) if v in f.vlans] if "ALL" not in allowed.upper() else sorted(f.vlans)
        elif _first(r, "access_vlan").isdigit():
            i.vlans = [int(_first(r, "access_vlan"))]
    seen = set()
    for proto, r in [("lldp", x) for x in parsed.get("lldp", [])] + [("cdp", x) for x in parsed.get("cdp", [])]:
        n = Neighbor(expand(_first(r, "local_interface", "local_port")), _first(r, "neighbor_name", "neighbor", "chassis_id"),
                     _first(r, "neighbor_interface", "neighbor_port_id", "remote_port"), _first(r, "mgmt_address", "mgmt_ip"),
                     _first(r, "platform", "neighbor_description"), proto)
        if n.name and (n.local_interface, n.name) not in seen:
            seen.add((n.local_interface, n.name))
            f.neighbors.append(n)
    for proto, key in (("static", "routes"), ("connected", "connected")):
        for r in parsed.get(key, [])[:2000]:
            net, plen = _first(r, "network"), _first(r, "prefix_length", "mask")
            if net and (key == "connected" or _first(r, "protocol")[:1].upper() == "S"):
                f.routes.append(Route(f"{net}/{plen}", _first(r, "nexthop_ip", "nexthop_if"), proto, True))
    return f


def _as_list(v: Any) -> list:
    return v if isinstance(v, list) else [v] if v else []


_SHORT = {"gi": "GigabitEthernet", "te": "TenGigabitEthernet", "fa": "FastEthernet", "fo": "FortyGigabitEthernet",
          "hu": "HundredGigE", "twe": "TwentyFiveGigE", "po": "Port-channel", "eth": "Ethernet", "vl": "Vlan"}


def expand(name: str) -> str:
    """Gi1/0/1 -> GigabitEthernet1/0/1, so names from different commands match."""
    head = name.rstrip("0123456789/.: ")
    full = _SHORT.get(head.lower())
    return full + name[len(head):].strip() if full else name


def route_command(prefix: str) -> str | None:
    """Exact lookup of one IPv4 prefix. The value is re-parsed, so nothing but digits, dots and a slash can reach the device."""
    net = ipaddress.ip_network(prefix)
    return f"show ip route {net.network_address} {net.netmask}" if net.version == 4 else None


def parse_route(text: str, prefix: str) -> str | None:
    if "% " in text or "Routing entry for" not in text or f"entry for {prefix}" not in text:
        return None
    m = re.search(r"^\s+\*\s*([^\s,]+)", text, re.M)
    return m[1] if m else "present"


def collect(target: Target, full: bool = True, telnet: bool = False) -> Facts:
    from ntc_templates.parse import ParsingException, parse_output

    platform = PLATFORMS.get(target.vendor, "cisco_ios")
    parsed: dict[str, Any] = {}
    warnings: list[str] = []
    checks: dict[str, str | None] = {}
    with shell(target, platform, telnet, lambda t: host_key_fingerprint(t)) as (c, fp):
        for key, cmd in commands(target.vendor, full).items():
            out = c.send_command(cmd, read_timeout=max(30, target.timeout * 3))
            if "% Invalid" in out or "Invalid command" in out or "% Incomplete" in out:
                warnings.append(f"'{cmd}' is not supported on this device")
                continue
            try:
                parsed[key] = parse_output(platform=platform, command=cmd, data=out)
            except (ParsingException, Exception) as e:  # noqa: B014 - template library raises bare Exception
                if out.strip():
                    warnings.append(f"'{cmd}' output could not be parsed ({type(e).__name__})")
        for prefix in target.prefixes if full and platform == "cisco_ios" else []:
            if cmd := route_command(prefix):
                checks[prefix] = parse_route(c.send_command(cmd, read_timeout=30), prefix)
    f = build_facts(parsed, warnings, full)
    f.fingerprint, f.route_checks = fp, checks
    if not f.interfaces and not f.identity:
        raise ConnectorError("Logged in, but no command output could be read: " + "; ".join(warnings))
    return f
