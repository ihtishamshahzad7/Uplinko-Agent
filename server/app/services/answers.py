"""Answers from stored records only, without the language model. Each answer says where a fact comes from and how old it is.
Times are written as [[2026-12-27T18:00:00+00:00]]; the client shows them in local time."""
import ipaddress
import re
from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..models import (
    Alert,
    AuditLog,
    Client,
    DeviceCredential,
    DeviceInterface,
    Group,
    IpAddress,
    Lan,
    Location,
    NetworkDevice,
    Secret,
    Transmission,
    Vlan,
    WireguardPeer,
    WireguardSite,
)
from ..transmission.service import find_interface
from . import facts, links
from .intake import IP, _codelike, mentions

SOURCE = {"device": "read from the device", "neighbor": "reported by a neighbour device", "chat": "you told me", "manual": "entered by hand", "onboarding": "from a reviewed text or file",
          "document": "from a document", "excel": "from a spreadsheet", "voice": "from a recording", "librenms": "from LibreNMS"}
VENDOR = {"mikrotik": "MikroTik", "cisco_ios": "Cisco", "cisco_xe": "Cisco", "cisco_nxos": "Cisco Nexus", "huawei_vrp": "Huawei", "huawei_olt": "Huawei OLT", "vsol_olt": "VSOL OLT"}


def at(t: datetime | None) -> str:
    return f"[[{t.isoformat(timespec='seconds')}]]" if t else "never"


def bps(v: int | None) -> str:
    if v is None:
        return "unknown"
    for size, unit in ((1e9, "Gbps"), (1e6, "Mbps"), (1e3, "kbps")):
        if v >= size:
            return f"{v / size:.1f} {unit}"
    return f"{v} bps"


def count(n: int, word: str) -> str:
    return f"{n} {word}" if n == 1 else f"{n} {word}{'es' if word.endswith('s') else 's'}"


def origin(o) -> str:
    s = SOURCE.get(o.source, o.source)
    return f"{s}, checked {at(o.last_verified_at)}" if o.verification_state == "VERIFIED" and o.last_verified_at else f"{s} {at(o.created_at)}, not checked"


def what(d: NetworkDevice) -> str:
    return " ".join(x for x in (VENDOR.get(d.vendor, ""), d.model, d.custom.get("Type", "") if d.device_type == "other" else "" if d.vendor.endswith("_olt") else d.device_type) if x) or "type not known"


def gaps(db: Session, d: NetworkDevice, wants: set[str] = frozenset()) -> list[str]:
    """What is not known about a device. Only what is really absent from the database."""
    has_login = db.scalar(select(DeviceCredential.id).where(DeviceCredential.device_id == d.id)) is not None
    out = []
    if not d.mgmt_address:
        out.append("management address")
    if d.access_method == "none":
        out.append("access method and login")
    elif d.access_method != "ping" and not has_login:
        out.append("login")
    if not d.vendor or (d.vendor == "other" and not d.model):
        out.append("vendor")
    if not d.collected_at:
        out.append("interfaces, addresses and traffic (never read)")
        return out
    n = db.scalar(select(func.count()).select_from(DeviceInterface).where(DeviceInterface.device_id == d.id))
    if not n:
        out.append("interfaces")
    if "addresses" in wants and not db.scalar(select(IpAddress.id).where(IpAddress.device_id == d.id).limit(1)):
        out.append("interface addresses (the device reports none by this access method)")
    if n and not db.scalar(select(DeviceInterface.id).where(DeviceInterface.device_id == d.id, DeviceInterface.rx_bps.is_not(None)).limit(1)):
        out.append("traffic (needs two readings, or the device reports no counters)")
    if "links" in wants and not links.current(db, d.group_id, "link", d.id):
        out.append("connections (no LLDP, CDP or MNDP neighbour reported)")
    return out


def link_line(db: Session, r, names: dict[int, str]) -> str:
    a = f"{names.get(r.device_id, '?')}{' ' + r.interface if r.interface else ''}"
    b = f"{names.get(r.other_id) or r.other_name}{' ' + r.other_interface if r.other_interface else ''}"
    how = f"{r.protocol.upper() or 'neighbour protocol'}, last seen {at(r.last_seen_at)}" if r.source == "device" else f"{SOURCE.get(r.source, r.source)} {at(r.created_at)}" + (f", confirmed by {r.protocol.upper()}" if r.protocol else ", not confirmed by a device")
    return f"- {a} ↔ {b} ({how})"


def _names(db: Session, gid: int) -> dict[int, str]:
    return dict(db.execute(select(NetworkDevice.id, NetworkDevice.name).where(NetworkDevice.group_id == gid)).all())


def _ports(db: Session, d: NetworkDevice) -> list[DeviceInterface]:
    return list(db.scalars(select(DeviceInterface).where(DeviceInterface.device_id == d.id).order_by(DeviceInterface.name)))


def _state(i: DeviceInterface) -> str:
    return "disabled" if i.admin_up is False else "up" if i.oper_up else "down" if i.oper_up is False else "state unknown"


def status_line(d: NetworkDevice) -> str:
    return f"{d.name} is {d.status}. {d.status_evidence.rstrip('.')}. Last check: {at(d.status_checked_at)}."


def card(db: Session, d: NetworkDevice) -> str:
    ports, addr = _ports(db, d), list(db.scalars(select(IpAddress).where(IpAddress.device_id == d.id).order_by(IpAddress.interface_name)))
    v = db.scalar(select(func.count()).select_from(Vlan).where(Vlan.device_id == d.id))
    site = db.get(Location, d.location_id) if d.location_id else None
    names = _names(db, d.group_id)
    out = [f"{d.name}: {what(d)}" + (f", software {d.os_version}" if d.os_version else "") + (f", site {site.name}" if site else ""),
           f"- Management address: {d.mgmt_address or 'not stored'} ({origin(d)})",
           f"- Status: {d.status}. {d.status_evidence.rstrip('.')}. Last check {at(d.status_checked_at)}",
           f"- Access: {'not stored' if d.access_method == 'none' else d.access_method.upper()}, monitoring {'on' if d.polling_enabled else 'off'}"]
    if d.collected_at:
        up = sum(bool(i.oper_up) for i in ports)
        out.append(f"- Read from the device {at(d.collected_at)}: {count(len(ports), 'interface')} ({up} up), {count(len(addr), 'address')}, {count(v, 'VLAN')}" + (f", uptime {d.uptime}" if d.uptime else ""))
    ls = links.current(db, d.group_id, "link", d.id)
    if ls:
        out += ["- Connections:"] + ["  " + link_line(db, r, names) for r in ls[:12]]
    if b := links.backup_text(db, d):
        out.append(f"- Backup: {b}")
    if m := gaps(db, d):
        out.append(f"- Missing: {'; '.join(m)}")
    return "\n".join(out)


def _traffic(ports: list[DeviceInterface], limit: int = 15) -> list[str]:
    rows = sorted((i for i in ports if i.rx_bps is not None or i.tx_bps is not None), key=lambda i: -((i.rx_bps or 0) + (i.tx_bps or 0)))
    out = []
    for i in rows[:limit]:
        use = max(i.rx_bps or 0, i.tx_bps or 0) / i.speed_bps * 100 if i.speed_bps else None
        out.append(f"- {i.name}{' (' + i.description + ')' if i.description else ''}: in {bps(i.rx_bps)}, out {bps(i.tx_bps)}" + (f", {use:.0f}% of {bps(i.speed_bps)}" if use is not None else ""))
    return out


def about(db: Session, d: NetworkDevice, q: str, wants: set[str]) -> str:
    read = f"read from {d.name} {at(d.collected_at)}" if d.collected_at else ""
    if re.search(r"\b(password|community|credentials?|login|secret|passphrase)\b", q, re.I):
        c = db.scalar(select(DeviceCredential).where(DeviceCredential.device_id == d.id))
        return (f"A login for {d.name} is stored encrypted ({d.access_method.upper()}{', user ' + c.username if c.username else ''}, saved {at(c.updated_at)}). I use it to read the device, but I never show passwords in the chat."
                if c else f"No login is stored for {d.name}.")
    if re.search(r"\bhistory\b|\bchanged?\b|\bchanges\b|\bprevious\b|\bold\b|\bbefore\b|\bwho\b|\bsource\b", q, re.I):
        rows = list(db.scalars(select(AuditLog).where(AuditLog.group_id == d.group_id, AuditLog.object_type == "network_devices", AuditLog.object_id == d.id, AuditLog.action.in_(("create", "update", "credential_set")))
                               .order_by(AuditLog.id.desc()).limit(12)))
        out = [f"{d.name}: {origin(d)}."]
        for a in rows:
            ch = {k: v for k, v in (a.detail.get("changes") or {}).items() if k not in ("updated_at", "custom")}
            text = "; ".join(f"{k.replace('_', ' ')}: {v['old'] or 'empty'} → {v['new'] or 'empty'}" for k, v in ch.items()) or {"create": "record created", "credential_set": "login saved"}.get(a.action, "record saved")
            out.append(f"- {at(a.created_at)} {a.username}: {text}")
        return "\n".join(out)
    if re.search(r"\bmissing\b|\bincomplete\b|\bnot\s+known\b", q, re.I):
        m = gaps(db, d, {"addresses", "links"})
        return f"Missing for {d.name}: {'; '.join(m)}." if m else f"Nothing is missing for {d.name}."
    if re.search(r"\bbackup\b", q, re.I):
        b = links.backup_text(db, d)
        return f"Recorded backup of {d.name}: {b}." if b else f"No backup is recorded for {d.name}. You can say: Backup of {d.name} is …"
    if re.search(r"\blast\b.*\b(check|seen|read|poll)|\bwhen\b.*\b(check|seen|read|poll)", q, re.I):
        return f"{d.name} was last checked {at(d.status_checked_at)} ({d.status}) and last read completely {at(d.collected_at)}."
    if "traffic" in wants:
        rows = _traffic([i for i in _ports(db, d) if not (p := _port(q, _ports(db, d))) or i.name == p.name])
        return f"Traffic of {d.name}, {read}:\n" + "\n".join(rows) if rows else f"No traffic is stored for {d.name}. " + (gaps(db, d)[0].capitalize() + "." if gaps(db, d) else "")
    if "links" in wants or re.search(r"\bneighbou?rs?\b|\bjura\b|\bjur\w*\b", q, re.I):
        ls = links.current(db, d.group_id, "link", d.id)
        names = _names(db, d.group_id)
        return f"Connections of {d.name}:\n" + "\n".join(link_line(db, r, names) for r in ls) if ls else f"No connection of {d.name} is known. No neighbour protocol has reported one, and nobody has told me one."
    if "vlans" in wants:
        v = list(db.scalars(select(Vlan).where(Vlan.device_id == d.id).order_by(Vlan.vid)))
        return f"VLANs on {d.name}, {read}: " + ", ".join(f"{x.vid}{' ' + x.name if x.name else ''}" for x in v[:80]) if v else f"No VLANs are stored for {d.name}."
    if "interfaces" in wants:
        ports = _ports(db, d)
        if p := _port(q, ports):
            a = list(db.scalars(select(IpAddress.address).where(IpAddress.device_id == d.id, IpAddress.interface_name == p.name)))
            return (f"{d.name} {p.name}: {_state(p)}{', ' + p.description if p.description else ''}, addresses {', '.join(a) or 'none'}, VLANs {', '.join(map(str, p.vlans)) or 'none'}, "
                    f"in {bps(p.rx_bps)}, out {bps(p.tx_bps)} ({origin(p)}).")
        only = "down" if re.search(r"\bdown\b", q, re.I) else "up" if re.search(r"\bup\b|\bactive\b", q, re.I) else ""
        rows = [i for i in ports if not only or _state(i) == only]
        if not ports:
            return f"No interfaces are stored for {d.name}. It was {'never read' if not d.collected_at else 'read, but reported none'}."
        return f"{len(rows)} {'interfaces' if not only else 'interfaces that are ' + only} on {d.name}{', ' + read if read else ''}:\n" + "\n".join(
            f"- {i.name}: {_state(i)}{', ' + i.description if i.description else ''}" for i in rows[:60]) + (f"\nand {len(rows) - 60} more" if len(rows) > 60 else "")
    if "addresses" in wants:
        a = list(db.scalars(select(IpAddress).where(IpAddress.device_id == d.id).order_by(IpAddress.interface_name)))
        return (f"The management address of {d.name} is {d.mgmt_address} ({origin(d)})." if d.mgmt_address else f"No management address is stored for {d.name}.") + (
            f"\nAddresses on its interfaces, {read}:\n" + "\n".join(f"- {x.interface_name}: {x.address}" for x in a[:60]) if a else "")
    if re.search(r"\b(status|down|up|alive|online|offline|working|healthy|reachable)\b", q, re.I):
        b = links.backup_text(db, d) if d.status == "DOWN" else ""
        return status_line(d) + (f" Backup: {b}." if b else "")
    return card(db, d)


def _port(q: str, ports: list[DeviceInterface]) -> DeviceInterface | None:
    for w in re.findall(r"[\w/.:+-]*\d[\w/.:+-]*", q):
        if p := find_interface(ports, w.strip(".")):
            return p
    return None


def _list(db: Session, rows: list[NetworkDevice], title: str) -> str:
    return f"{title}: {len(rows)}\n" + "\n".join(f"- {d.name}: {what(d)}, {d.mgmt_address or 'no address'}, {d.status}, last check {at(d.status_checked_at)}" for d in rows[:80])


def summary(db: Session, g: Group, devices: list[NetworkDevice]) -> str:
    kinds: dict[str, int] = {}
    for d in devices:
        k = d.custom.get("Type") or ("device of unknown type" if d.device_type == "other" else {"olt": "OLT"}.get(d.device_type, d.device_type))
        kinds[k] = kinds.get(k, 0) + 1
    n = {m.__name__: db.scalar(select(func.count()).select_from(m).where(m.group_id == g.id)) for m in (DeviceInterface, IpAddress, Lan)}
    v = db.scalar(select(func.count(func.distinct(Vlan.vid))).where(Vlan.group_id == g.id))
    alerts = db.scalar(select(func.count()).select_from(Alert).where(Alert.group_id == g.id, Alert.recovered_at.is_(None)))
    states: dict[str, int] = {}
    for d in devices:
        states[d.status] = states.get(d.status, 0) + 1
    return "\n".join([f"{g.name}: {len(devices)} devices" + (f" ({', '.join(f'{c} {k}' for k, c in sorted(kinds.items()))})" if kinds else ""),
                      f"- Status: {', '.join(f'{c} {s}' for s, c in sorted(states.items())) or 'nothing to check'}; open alerts: {alerts}",
                      f"- Interfaces: {n['DeviceInterface']}, addresses: {n['IpAddress']}, VLANs: {v}, LANs: {n['Lan']}, connections: {len(links.current(db, g.id))}",
                      f"- Never read: {', '.join(d.name for d in devices if not d.collected_at) or 'none'}"])


def answer(db: Session, g: Group, q: str, names: list[str], types: set[str], wants: set[str]) -> tuple[str, int | None] | None:
    """The answer and the device it is about, or None if this is not a question about stored network records."""
    devices = list(db.scalars(select(NetworkDevice).where(NetworkDevice.group_id == g.id).order_by(NetworkDevice.name)))
    by = {d.name: d for d in devices}
    found = [by[n] for n in names if n in by]
    if m := IP.search(q):
        return _address(db, g, devices, m[1])
    if len(found) == 2 and "links" in wants:
        a, b = found
        ls = [r for r in links.current(db, g.id) if {r.device_id, r.other_id} == {a.id, b.id}]
        return (f"{a.name} and {b.name}:\n" + "\n".join(link_line(db, r, _names(db, g.id)) for r in ls) if ls else f"No direct connection between {a.name} and {b.name} is known."), a.id
    if found:
        return "\n\n".join(about(db, d, q, wants) for d in found[:5]), found[0].id
    if customers := mentions(q, db.scalars(select(Client.name).where(Client.group_id == g.id))):
        return "\n\n".join(_customer(db, g, n) for n in dict.fromkeys(x[2] for x in customers[:3])), None
    low = q.lower()
    if m := re.search(r"\bvlan\s*(?:id\s*)?(\d{1,4})\b", low):
        vid, all_names = int(m[1]), _names(db, g.id)
        rows = list(db.scalars(select(Vlan).where(Vlan.group_id == g.id, Vlan.vid == vid)))
        if not rows:
            return f"VLAN {vid} is not stored in {g.name}.", None
        return f"VLAN {vid}:\n" + "\n".join(f"- {all_names[v.device_id] if v.device_id else 'Recorded'}{': ' + v.name if v.name else ''} ({origin(v)})" for v in rows[:60]), None
    unknown = [w for w in re.findall(r"[A-Za-z][\w]*(?:[-_][\w]+)+|[A-Za-z]{1,8}\d+\b", q) if _codelike(w) and not re.match(r"(?i)(vlan|port|ether|sfp|ge|gi|te|ip|ipv)\d*", w)]
    network = bool(types or wants or re.search(r"\b(devices?|network|mikrotiks?|cisco|huawei|vsol|wireguard|alerts?|problems?|down|offline|core)\b", low))
    if unknown and (network or re.search(r"\b(status|details?|last)\b", low)):
        near = [n for n in by if any(re.sub(r"\W", "", w.lower())[:3] == re.sub(r"\W", "", n.lower())[:3] for w in unknown)][:5]
        return f"{unknown[0]} is not stored in {g.name}." + (f" Similar names: {', '.join(near)}." if near else "") + " I do not guess. Tell me its address and login, and I will store and read it.", None
    if re.search(r"\b(password|secret|credentials?|community|passphrase)\b", low):
        words = [w for w in re.findall(r"\w{3,}", low) if w not in ("password", "what", "the", "secret", "for", "credentials", "show", "tell", "give")]
        rows = [s.name for s in db.scalars(select(Secret).where(Secret.group_id == g.id).order_by(Secret.name)) if not words or any(w in s.name.lower() for w in words)]
        return ("Stored encrypted under Documents, Secrets: " + ", ".join(rows[:20]) + ". I never show passwords in the chat." if rows else "No matching password is stored."), None
    if re.search(r"\bmissing\b|\bincomplete\b", low):
        rows = [f"- {d.name}: {'; '.join(m)}" for d in devices if (m := gaps(db, d, {"links"}))]
        rows += [f"- {x['kind']} {x['name']}: {', '.join(x['missing'])}" for x in facts.missing(db, g.id) if x["kind"] != "device"]
        return (f"Missing information in {g.name}:\n" + "\n".join(rows[:60]) if rows else f"Nothing is missing in {g.name}." if devices else _empty(g)), None
    if re.search(r"\b(alerts?|problems?|down|offline|unreachable|faults?|masla|kharab|band)\b", low) and "interfaces" not in wants:
        rows = list(db.scalars(select(Alert).where(Alert.group_id == g.id, Alert.recovered_at.is_(None)).order_by(Alert.id.desc()).limit(40)))
        return (f"Open problems in {g.name}:\n" + "\n".join(f"- {a.severity.upper()}: {a.summary}, since {at(a.detected_at)}" for a in rows) if rows else f"No open problem in {g.name}. " + _monitored(devices)), None
    if "wireguard" in low or re.search(r"\bwg\b|\btunnels?\b", low):
        rows = db.execute(select(WireguardPeer, WireguardSite).join(WireguardSite, WireguardPeer.site_id == WireguardSite.id).where(WireguardPeer.group_id == g.id).order_by(WireguardSite.name)).all()
        return ("WireGuard:\n" + "\n".join(f"- {s.name}, {p.name}: tunnel {p.tunnel_address or 'not stored'}, allowed {', '.join(p.allowed_ips)}, endpoint {p.endpoint or s.endpoint or 'not stored'}, {p.status}. {p.evidence}" for p, s in rows[:40]) if rows else "No WireGuard details are stored."), None
    if re.search(r"\bbackups?\b", low):
        all_names = _names(db, g.id)
        rows = links.current(db, g.id, "backup")
        lines = [f"- {all_names.get(b.device_id)}: {links.backup_text(db, db.get(NetworkDevice, b.device_id))}" for b in {x.device_id: x for x in rows}.values()]
        if lines:
            return "Recorded backups:\n" + "\n".join(lines), None
    if "links" in wants:
        ls, all_names = links.current(db, g.id), _names(db, g.id)
        return (f"Known connections in {g.name}: {len(ls)}\n" + "\n".join(link_line(db, r, all_names) for r in ls[:80]) if ls else f"No connection is known in {g.name}."), None
    if "traffic" in wants:
        out = [f"{d.name}, read {at(d.collected_at)}:\n" + "\n".join(t) for d in devices if (not types or d.device_type in types) and (t := _traffic(_ports(db, d), 5))]
        return ("\n".join(out[:20]) if out else f"No traffic is stored in {g.name} yet."), None
    if "vlans" in wants:
        rows = db.execute(select(Vlan.vid, func.max(Vlan.name), func.count(Vlan.device_id)).where(Vlan.group_id == g.id).group_by(Vlan.vid).order_by(Vlan.vid)).all()
        return (f"VLANs in {g.name}: {len(rows)}\n" + "\n".join(f"- {v}{' ' + n if n else ''}, on {c} device{'' if c == 1 else 's'}" for v, n, c in rows[:100]) if rows else f"No VLAN is stored in {g.name}."), None
    if re.search(r"\b(summary|summari[sz]e|overview|report|what do you (?:know|have)|everything|all information)\b", low):
        return (summary(db, g, devices) if devices else _empty(g)), None
    if network and (types or re.search(r"\b(devices?|which|list|show|how many|network|mikrotiks?|cisco|huawei|vsol|kitn\w+|konsi?|kaun)\b", low)):
        rows = [d for d in devices if (not types or d.device_type in types) and all(not re.search(rf"\b{b}", low) or d.vendor.startswith(b) for b in ("mikrotik", "cisco", "huawei", "vsol"))]
        for loc in db.scalars(select(Location).where(Location.group_id == g.id)):
            if re.search(rf"(?<!\w){re.escape(loc.name.lower())}(?!\w)", low):
                rows = [d for d in rows if d.location_id == loc.id]
        if not devices:
            return _empty(g), None
        title = f"{' and '.join(sorted({'olt': 'OLTs', 'switch': 'switches', 'router': 'routers'}[t] for t in types)) or 'Devices'} in {g.name}"
        return _list(db, rows, title[0].upper() + title[1:]), rows[0].id if len(rows) == 1 else None
    return None


def _customer(db: Session, g: Group, name: str) -> str:
    """Primary and backup path of a customer, as recorded and as last checked."""
    from ..monitoring.correlate import assess
    from ..monitoring.worker import shared_devices
    c = db.scalar(select(Client).where(Client.group_id == g.id, Client.name == name))
    out = [f"{c.name} ({origin(c)}):"]
    for t in db.scalars(select(Transmission).where(Transmission.client_id == c.id).order_by(Transmission.id)):
        p = {x.kind: x for x in t.paths}
        for kind in ("primary", "backup"):
            if not (x := p.get(kind)) or not x.hops:
                out.append(f"- {kind.capitalize()} path: not recorded")
                continue
            hops = " → ".join(f"{h.device.name if h.device else 'unknown device'}{' ' + (h.egress_interface or h.ingress_interface) if h.egress_interface or h.ingress_interface else ''}" for h in x.hops)
            out.append(f"- {kind.capitalize()} path: {hops}, VLAN {x.vlan_vid or 'not recorded'}, LAN {x.lan_cidr or 'not recorded'}. {x.status}, checked {at(x.status_checked_at)}")
        a, b = p.get("primary"), p.get("backup")
        f = assess(a.status if a else None, b.status if b else None, a.failed_at if a else "", "", shared_devices(t))
        out.append(f"- {f.headline}")
    return "\n".join(out if len(out) > 1 else [f"{c.name} is stored ({origin(c)}), but no path is recorded."])


def _empty(g: Group) -> str:
    return f"Nothing is stored in {g.name} yet. Tell me a device, for example: Add MikroTik router Core-R1 at 10.0.0.1, and then its API login"


def _monitored(devices: list[NetworkDevice]) -> str:
    n = sum(d.polling_enabled for d in devices)
    return f"{n} of {len(devices)} devices are monitored."


def _address(db: Session, g: Group, devices: list[NetworkDevice], ip: str) -> tuple[str, int | None]:
    names, out, focus = _names(db, g.id), [], None
    for d in devices:
        if d.mgmt_address == ip:
            out.append(f"- Management address of {d.name}, {what(d)}, {d.status} ({origin(d)})")
            focus = d.id
        for a in d.arp or []:
            if a.get("address") == ip:
                out.append(f"- Seen by {d.name} on {a.get('interface') or 'an interface'}, MAC {a.get('mac') or a.get('mac-address') or 'unknown'}, read {at(d.collected_at)}")
    for a in db.scalars(select(IpAddress).where(IpAddress.group_id == g.id, IpAddress.address.like(f"{ip}/%") | (IpAddress.address == ip))):
        out.append(f"- Address of {names[a.device_id]} {a.interface_name}, {a.address} ({origin(a)})")
        focus = focus or a.device_id
    for x in db.scalars(select(Lan).where(Lan.group_id == g.id)):
        if ipaddress.ip_address(ip) in ipaddress.ip_network(x.cidr):
            out.append(f"- Inside LAN {x.cidr}{' ' + x.name if x.name else ''} ({origin(x)})")
    return (f"{ip}:\n" + "\n".join(out) if out else f"{ip} is not stored in {g.name}. No device has reported it."), focus
