"""Read-only Huawei collection: VRP switches and routers, and SmartAX OLTs. Only 'display' commands are sent."""
import re

from ..base import ConnectorError, Facts, Interface, Neighbor, Target
from . import shell

VRP = {"version": "display version", "interfaces": "display interface brief", "cpu": "display cpu-usage", "memory": "display memory-usage"}
VRP_FULL = {"descriptions": "display interface description", "vlans": "display vlan", "lldp": "display lldp neighbor brief"}
OLT = {"version": "display version", "boards": "display board 0"}
BRIEF = re.compile(r"^\s*([A-Za-z][\w/.-]*\d)(?:\(\S+\))?\s+(\*?\^?#?(?:up|down)(?:\(\w+\))?)\s+(\*?(?:up|down)(?:\(\w+\))?)(?:\s+\S+%\s+\S+%\s+(\d+)\s+(\d+))?", re.M)
TYPES = {"huawei_vrp": "huawei", "huawei_olt": "huawei_olt"}


def commands(vendor: str, full: bool) -> dict[str, str]:
    c = OLT if vendor == "huawei_olt" else {**VRP, **(VRP_FULL if full else {})}
    assert all(x.startswith("display ") for x in c.values())
    return c


def parse_vrp(out: dict[str, str], name: str, full: bool) -> Facts:
    f = Facts(identity=name, full=full)
    v = out.get("version", "")
    if m := re.search(r"Version\s+(\S+)(?:\s+\(([^)]+)\))?", v):
        f.os_version = f"{m[1]} ({m[2]})" if m[2] else m[1]
    if m := re.search(r"^\s*(?:HUAWEI|Huawei)\s+(\S+).*uptime is\s+(.+?)\s*$", v, re.M | re.I):
        f.model, f.uptime = m[1], m[2]
    by: dict[str, Interface] = {}
    for m in BRIEF.finditer(out.get("interfaces", "")):
        by[m[1]] = Interface(m[1], admin_up=not m[2].startswith("*"), oper_up="up" in m[2],
                             counters={"rx_errors": int(m[4]), "tx_errors": int(m[5])} if m[4] else {})
    for m in re.finditer(r"^\s*(\S+\d)\s+\*?\^?#?(?:up|down)(?:\(\w+\))?\s+\*?(?:up|down)(?:\(\w+\))?[ \t]+(\S.*?)\s*$", out.get("descriptions", ""), re.M):
        if i := by.get(_long(m[1], by)):
            i.description = m[2]
    f.interfaces = list(by.values())
    for m in re.finditer(r"^\s*(\d{1,4})\s+(?:enable|disable)\s+\S+\s+\S+\s+\S+[ \t]*(.*?)\s*$", out.get("vlans", ""), re.M):
        if 1 <= int(m[1]) <= 4094:
            f.vlans[int(m[1])] = m[2]
    for m in re.finditer(r"^\s*(\S+\d)\s+(\S+)\s+(\S+\d)\s+\d+\s*$", out.get("lldp", ""), re.M):
        f.neighbors.append(Neighbor(_long(m[1], by), m[2], m[3], protocol="lldp"))
    if m := re.search(r"CPU usage\s*:\s*(\d+)%", out.get("cpu", ""), re.I):
        f.cpu_load = float(m[1])
    if m := re.search(r"Memory Using Percentage(?: Is)?\s*:\s*(\d+)%", out.get("memory", ""), re.I):
        f.memory_used_pct = float(m[1])
    return f


def _long(name: str, known: dict) -> str:
    """GE0/0/1 -> GigabitEthernet0/0/1 if that interface exists."""
    if name in known:
        return name
    m = re.match(r"([A-Za-z-]+)([\d/.]+)$", name)
    full = {"GE": "GigabitEthernet", "XGE": "XGigabitEthernet", "ETH": "Ethernet", "MGE": "MultiGE", "40GE": "40GE", "100GE": "100GE"}
    guess = full.get(m[1].upper(), m[1]) + m[2] if m else name
    return guess if guess in known else name


def parse_olt(out: dict[str, str], name: str) -> Facts:
    f = Facts(identity=name)
    v = out.get("version", "")
    if m := re.search(r"VERSION\s*:\s*(\S+)", v):
        f.os_version = m[1]
    if m := re.search(r"PATCH\s*:\s*(\S+)", v):
        f.os_version += f" {m[1]}"
    if m := re.search(r"PRODUCT\s*:?\s*(\S+)", v):
        f.model = m[1]
    if m := re.search(r"Uptime is\s+(.+?)\s*$", v, re.M | re.I):
        f.uptime = m[1]
    boards = re.findall(r"^\s*(\d+)\s+(\S+)\s+([A-Z][\w-]*)\b", out.get("boards", ""), re.M)
    f.health["boards"] = ", ".join(f"{s}: {b} {st}" for s, b, st in boards)
    f.warnings += [f"Board {b} in slot {s} reports {st}" for s, b, st in boards if not st.lower().startswith(("normal", "active_normal", "standby_normal"))]
    f.warnings.append("Ports, traffic and ONT numbers of an OLT are read with SNMP, not over the command line")
    return f


def collect(target: Target, full: bool = True, telnet: bool = False) -> Facts:
    out: dict[str, str] = {}
    missing = []
    with shell(target, TYPES[target.vendor], telnet) as (c, fp):
        name = str(getattr(c, "base_prompt", "")).strip("<>[]")
        for key, cmd in commands(target.vendor, full).items():
            text = c.send_command(cmd, read_timeout=max(30, target.timeout * 3))
            if "Unrecognized command" in text or "Unknown command" in text or "Error:" in text:
                missing.append(f"'{cmd}' is not supported on this device")
            else:
                out[key] = text
    f = parse_olt(out, name) if target.vendor == "huawei_olt" else parse_vrp(out, name, full)
    f.fingerprint = fp
    f.warnings = missing + f.warnings
    if not f.os_version and not f.interfaces:
        raise ConnectorError("Logged in, but no command output could be read: " + "; ".join(missing))
    return f
