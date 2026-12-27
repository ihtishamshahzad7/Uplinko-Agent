"""Read-only RouterOS collection over SSH, for routers whose API service is off. The API gives more detail."""
import re

from ..base import ConnectorError, Facts, Interface, Neighbor, Route, Target
from ..cli import ExecSession

BASE = {"identity": "/system identity print", "resource": "/system resource print", "interfaces": "/interface print terse without-paging"}
FULL = {"vlans": "/interface vlan print terse without-paging", "addresses": "/ip address print terse without-paging",
        "neighbors": "/ip neighbor print terse without-paging", "static": "/ip route print terse without-paging where static"}
ALLOWED = frozenset({*BASE.values(), *FULL.values()})
_KEY = re.compile(r"(?:^|\s)([a-z][a-z0-9.-]*)=")


def terse(text: str) -> list[tuple[str, dict[str, str]]]:
    """One record per line: number, flags, then key=value pairs. Values may contain spaces."""
    out = []
    for line in text.splitlines():
        m = re.match(r"^\s*\d+\s+([A-Za-z+ ]*?)\s*(?=[a-z][a-z0-9.-]*=|;;;)", line)
        if not m:
            continue
        rest = line[m.end():]
        keys = list(_KEY.finditer(rest))
        out.append((m[1].replace(" ", ""), {k[1]: rest[k.end():keys[i + 1].start() if i + 1 < len(keys) else None].strip().strip('"') for i, k in enumerate(keys)}))
    return out


def pairs(text: str) -> dict[str, str]:
    return {m[1]: m[2].strip() for m in re.finditer(r"^\s*([a-z-]+):\s*(.*)$", text, re.M)}


def size(v: str) -> float:
    m = re.match(r"([\d.]+)\s*([KMGT]?)i?B?", v)
    return float(m[1]) * 1024 ** " KMGT".index(m[2] or " ") if m else 0


def build(out: dict[str, str], full: bool) -> Facts:
    f = Facts(identity=pairs(out.get("identity", "")).get("name", ""), full=full)
    r = pairs(out.get("resource", ""))
    f.model, f.os_version, f.uptime = r.get("board-name", ""), r.get("version", ""), r.get("uptime", "")
    if r.get("cpu-load", "").rstrip("%").isdigit():
        f.cpu_load = float(r["cpu-load"].rstrip("%"))
    if total := size(r.get("total-memory", "")):
        f.memory_used_pct = round(100 * (1 - size(r.get("free-memory", "")) / total), 1)
    by: dict[str, Interface] = {}
    for flags, d in terse(out.get("interfaces", "")):
        if "D" in flags or not d.get("name"):
            continue  # dynamic interfaces are subscriber sessions
        by[d["name"]] = Interface(d["name"], kind=d.get("type", ""), description=d.get("comment", ""), mac=d.get("mac-address", ""),
                                  admin_up="X" not in flags, oper_up="R" in flags)
        if d.get("link-downs", "").isdigit():
            by[d["name"]].counters["link_downs"] = int(d["link-downs"])
    f.interfaces = list(by.values())
    for _, d in terse(out.get("vlans", "")):
        if d.get("vlan-id", "").isdigit():
            vid = int(d["vlan-id"])
            f.vlans[vid] = d.get("name", "")
            for n in {d.get("name"), d.get("interface")} & by.keys():
                by[n].vlans.append(vid)
    f.addresses = [(d.get("interface", ""), d["address"]) for flags, d in terse(out.get("addresses", "")) if d.get("address") and "D" not in flags]
    f.neighbors = [Neighbor(d.get("interface", "").split(",")[0], d["identity"], d.get("interface-name", ""), d.get("address") or d.get("address4", ""), d.get("platform", ""), "mndp")
                   for _, d in terse(out.get("neighbors", "")) if d.get("identity")][:500]
    f.routes = [Route(d["dst-address"], d.get("gateway", ""), "static", "A" in flags) for flags, d in terse(out.get("static", "")) if d.get("dst-address")][:2000]
    return f


def collect(target: Target, full: bool = True) -> Facts:
    out, warnings = {}, []
    with ExecSession(target) as s:
        for key, cmd in {**BASE, **(FULL if full else {})}.items():
            if cmd not in ALLOWED:
                raise PermissionError(cmd)
            text = s.run(cmd)
            if re.search(r"^(bad command name|syntax error|expected |no such item|not enough permissions)", text, re.M):
                warnings.append(f"{key}: {text.strip().splitlines()[0]}")
            else:
                out[key] = text
        fp = s.fingerprint
    f = build(out, full)
    f.fingerprint = fp
    f.warnings = [*warnings, "Traffic counters, bridge VLANs, ARP and route checks need the RouterOS API or SNMP"]
    if not f.identity and not f.interfaces:
        raise ConnectorError("Logged in, but no command output could be read: " + "; ".join(warnings))
    return f
