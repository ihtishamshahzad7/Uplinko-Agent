"""Finds the likely cause of a problem from what is stored: states and their times, connections, ports, changes. It says what it concludes from
what, how sure that is, and what to check next. The checks only read. It never states a cause that the records do not support."""
import re
from datetime import timedelta

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from ..models import Alert, AuditLog, DeviceInterface, DeviceLink, Group, NetworkDevice, StatusHistory
from ..transmission.service import find_interface
from . import answers, links
from .answers import at, count

WHY = re.compile(r"\bwhy\b|\b(?:root\s+)?cause\b|\breason\b|\bdiagnos\w*|\btroubleshoot\w*|\binvestigate\b|\blook\s+into\b|\banaly[sz]e\b|\bwhat(?:'s|\s+is|\s+went)?\s+(?:the\s+)?(?:wrong|problem|issue|matter)\b|\bhow\s+(?:do|can|to|should)\b.*\b(?:fix|solve|repair|resolve)\b|\b(?:fix|solve|resolve|repair)\b"
                 r"|\bwhat\s+should\s+i\s+(?:do|check)\b|\bnext\s+steps?\b|\bkyu?n\b|\bkyo?n\b|\bkya\s+(?:masla|problem|wajah)\b|\bmasla\b|\bthee?k\s+kar\w*|\bhal\s+kar\w*|\bslow\b|\bhealth\s+(?:check|report)\b", re.I)
GOOD = ("HEALTHY", "DEGRADED")   # it answers
LOGIN = re.compile(r"login|auth|password|denied|refused the user|credential|permission|not allowed", re.I)
SHOW = {"mikrotik": ["/log print where topics~\"error|critical|interface\"", "/interface print stats where running=no", "/system resource print"],
        "cisco": ["show logging | last 50", "show interfaces status", "show processes cpu sorted"], "huawei": ["display logbuffer", "display interface brief", "display cpu-usage"], "vsol_olt": ["show interface status", "show onu state"]}


def _since(db: Session, d: NetworkDevice) -> StatusHistory | None:
    return db.scalar(select(StatusHistory).where(StatusHistory.target_type == "device", StatusHistory.target_id == d.id, StatusHistory.ended_at.is_(None)).order_by(StatusHistory.id.desc()).limit(1))


def _port_to(db: Session, d: NetworkDevice, r: DeviceLink) -> DeviceInterface | None:
    name = r.interface if r.device_id == d.id else r.other_interface
    return find_interface(list(db.scalars(select(DeviceInterface).where(DeviceInterface.device_id == d.id))), name) if name else None


def _commands(d: NetworkDevice) -> str:
    c = SHOW.get(d.vendor) or SHOW.get(d.vendor.split("_")[0])
    return f"On {d.name}, look at: {'; '.join(c)}. These commands only read." if c else f"Look at the log of {d.name}."


def device(db: Session, d: NetworkDevice) -> str:
    facts: list[str] = []
    causes: list[tuple[int, str]] = []    # how well the records support it, and the cause
    steps: list[str] = []
    since = _since(db, d)
    t0 = since.started_at if since else d.status_checked_at
    facts.append(f"{d.name} is {d.status}" + (f" since {at(t0)}" if since else "") + f". {d.status_evidence.rstrip('.')}. Last check {at(d.status_checked_at)}")
    near = []
    for r in links.current(db, d.group_id, "link", d.id):
        o = db.get(NetworkDevice, r.other_id if r.device_id == d.id else r.device_id) if (r.other_id and r.device_id) else None
        if o:
            near.append((o, r, _port_to(db, o, r)))
    down = [o for o, _, _ in near if o.status == "DOWN"]
    if d.status == "DOWN":
        if LOGIN.search(d.status_evidence):
            causes.append((90, f"The login is not accepted. {d.name} answers, so it has power and a connection; the stored user or password is wrong, or its access list does not allow this server"))
            steps.append(f"Try the same login by hand. If it works there, tell me the new one: {d.name}: user … password …")
        for o, _, p in near:
            label = f"{o.name}{' ' + p.name if p else ''}"
            if o.status in GOOD and p and p.oper_up is False and p.admin_up is not False:
                causes.append((85, f"The connection to {o.name} is broken: {label} is down on the side that I can still read (read {at(o.collected_at)}). The cable or SFP, the port of {d.name}, or the power of {d.name}"))
                steps.append(f"Check cable, SFP and link light at {label}, then the power of {d.name}")
            elif o.status in GOOD and p and p.admin_up is False:
                causes.append((90, f"{label} is switched off in the configuration of {o.name}"))
                steps.append(f"Find out who disabled {label} and why. I do not switch it on")
            elif o.status in GOOD and p and p.oper_up:
                facts.append(f"{label}, the port towards {d.name}, was up when {o.name} was last read {at(o.collected_at)}")
                causes.append((55, f"The cable to {o.name} was up at the last reading, so more likely the management address of {d.name}, its access list or service, or the device hangs"))
                steps.append(f"Ping {d.mgmt_address} from {o.name}, and compare the address and access list of {d.name}")
        for o in down:
            s = _since(db, o)
            facts.append(f"The connected {o.name} is DOWN as well" + (f", since {at(s.started_at)}" if s else ""))
            if s and t0 and s.started_at <= t0 + timedelta(seconds=90):
                causes.append((80, f"{o.name} failed first or at the same time and is connected to {d.name}. {d.name} may only be unreachable behind it"))
                steps.append(f"Begin with {o.name}. When it is back, {d.name} is checked again by itself")
        if d.location_id:
            rest = list(db.scalars(select(NetworkDevice).where(NetworkDevice.location_id == d.location_id, NetworkDevice.id != d.id, NetworkDevice.status.in_((*GOOD, "DOWN")))))
            if len(rest) > 1 and all(x.status == "DOWN" for x in rest):
                causes.append((85, f"All {len(rest) + 1} checked devices of this site are down. Power or the uplink of the whole site"))
                steps.insert(0, "Ask somebody at the site about the power")
        if not near:
            facts.append(f"No connection of {d.name} is stored, so I cannot follow the path to it")
            steps.append(f"Tell me what it is connected to, for example: {d.name} ether1 is connected to Core-R1 ether5. Then I can narrow this down")
        if not causes:
            causes.append((30, "No stored fact points to one cause. Power, cable, address or access are all possible"))
            steps.append(f"Ping {d.mgmt_address or 'the device'} from a device next to it")
        steps.append(_commands(d))
    elif d.status == "UNKNOWN" or not d.collected_at:
        causes.append((95, "I cannot judge it: " + "; ".join(answers.gaps(db, d) or ["it was never checked"]) + (" is missing" if answers.gaps(db, d) else "")))
        steps.append(f"Give me the address and login of {d.name}, or say: Collect all information about {d.name}")
    ports = answers._ports(db, d)
    if d.status != "DOWN":
        for p in ports:
            use = max(p.rx_bps or 0, p.tx_bps or 0) / p.speed_bps if p.speed_bps else 0
            if use >= 0.8:
                causes.append((80, f"{p.name} is {use:.0%} full ({answers.bps(max(p.rx_bps or 0, p.tx_bps or 0))} of {answers.bps(p.speed_bps)}). Traffic waits or is lost there"))
                steps.append(f"Find what uses {p.name}, and move traffic or enlarge the link")
            if p.errors_added:
                causes.append((70, f"{p.name} had {count(p.errors_added, 'new error')} between the last two readings. Cable, SFP or duplex"))
                steps.append(f"Clean or change the cable or SFP of {p.name}, then read again")
            elif p.discards_added:
                causes.append((55, f"{p.name} dropped {count(p.discards_added, 'packet')} between the last two readings. Usually too much traffic at once"))
        if d.cpu_load is not None and d.cpu_load >= 85:
            causes.append((75, f"The processor load is {d.cpu_load:.0f}% (measured {at(d.measured_at)})"))
            steps.append(_commands(d))
        if d.memory_used_pct is not None and d.memory_used_pct >= 90:
            causes.append((65, f"The memory is {d.memory_used_pct:.0f}% full"))
        for o in down:
            facts.append(f"The connected {o.name} is DOWN")
        off = [p.name for p in ports if p.admin_up is not False and p.oper_up is False and p.description]
        if off:
            facts.append(f"Ports with a description that are down: {', '.join(off[:10])}")
    if t0:
        changes = list(db.scalars(select(AuditLog).where(AuditLog.object_type == "network_devices", AuditLog.object_id == d.id, AuditLog.action.in_(("update", "credential_set")), AuditLog.created_at > t0 - timedelta(days=2)).order_by(AuditLog.id.desc()).limit(20)))
        known = [(a, {k: v for k, v in (a.detail.get("changes") or {}).items() if k in ("mgmt_address", "access_method", "port")}) for a in changes]
        for a, ch in [x for x in known if x[1] or x[0].action == "credential_set"][:3]:
            text = "; ".join(f"{k.replace('_', ' ')} {v['old'] or 'empty'} → {v['new'] or 'empty'}" for k, v in ch.items()) or "login changed"
            facts.append(f"Record changed {at(a.created_at)} by {a.username}: {text}")
            # A change is a cause only if the device never worked with the new value, and only if it can have this effect: a login cannot stop a ping.
            worked = db.scalar(select(StatusHistory.id).where(StatusHistory.target_type == "device", StatusHistory.target_id == d.id, StatusHistory.state.in_(GOOD), func.coalesce(StatusHistory.ended_at, func.now()) > a.created_at).limit(1))
            if d.status == "DOWN" and not worked and (ch or LOGIN.search(d.status_evidence)):
                causes.append((85, f"{'The stored ' + ', '.join(k.replace('mgmt', 'management').replace('_', ' ') for k in ch) if ch else 'The stored login'} was changed, and {d.name} has not answered since. The new value may be wrong"))
                steps.insert(0, f"Compare the new value with the device: {text}")
    for a in db.scalars(select(Alert).where(Alert.device_id == d.id, Alert.recovered_at.is_(None)).order_by(Alert.id).limit(5)):
        facts.append(f"Open alert since {at(a.detected_at)}: {a.summary}")
    past = db.scalar(select(func.count()).select_from(StatusHistory).where(StatusHistory.target_type == "device", StatusHistory.target_id == d.id, StatusHistory.state == "DOWN", StatusHistory.started_at > func.now() - timedelta(days=30)))
    if past and past > 2:
        facts.append(f"It went down {past} times in the last 30 days, so this is not a single event")
    causes.sort(key=lambda x: -x[0])
    if not causes:
        return f"I found nothing wrong with {d.name}.\nWhat I looked at:\n" + "\n".join(f"- {f}" for f in facts) + "\n- Ports, traffic, errors, processor and memory at the last reading " + at(d.collected_at) + "\nIf something is still slow, tell me which service or customer, and since when."
    word = "Most likely" if causes[0][0] >= 75 else "Possible" if causes[0][0] >= 50 else "Not clear"
    out = [f"{word}: {causes[0][1]}.", "", "What I know:"] + [f"- {f}." if not f.endswith((".", "]]")) else f"- {f}" for f in dict.fromkeys(facts)]
    if len(causes) > 1:
        out += ["", "Also possible:"] + [f"- {c}." for _, c in causes[1:4]]
    out += ["", "What to do next:"] + [f"{n}. {s.rstrip('.')}." for n, s in enumerate(dict.fromkeys(steps), 1)]
    if d.status == "DOWN":
        b = links.backup_text(db, d)
        out += ["", f"Backup: {b}." if b else f"No backup is recorded for {d.name}."]
    return "\n".join(out)


def network(db: Session, g: Group, devices: list[NetworkDevice]) -> str:
    """Several failures at once are reduced to where to begin."""
    if not devices:
        return answers._empty(g)
    bad = {d.id: d for d in devices if d.status == "DOWN"}
    out: list[str] = []
    if bad:
        edges: dict[int, set[int]] = {i: set() for i in bad}
        for r in db.scalars(select(DeviceLink).where(DeviceLink.group_id == g.id, DeviceLink.kind == "link", DeviceLink.ended_at.is_(None), or_(DeviceLink.device_id.in_(bad), DeviceLink.other_id.in_(bad)))):
            if r.device_id in bad and r.other_id in bad:
                edges[r.device_id].add(r.other_id)
                edges[r.other_id].add(r.device_id)
        todo, parts = set(bad), []
        while todo:
            part, front = set(), {todo.pop()}
            while front:
                part |= front
                front = {y for x in front for y in edges[x]} - part
            todo -= part
            parts.append(part)
        out.append(f"{count(len(bad), 'device')} of {len(devices)} {'is' if len(bad) == 1 else 'are'} down" + (f", in {count(len(parts), 'separate problem')}." if len(bad) > 1 else "."))
        for part in parts[:5]:
            order = sorted(part, key=lambda i: s.started_at if (s := _since(db, bad[i])) else bad[i].status_checked_at or bad[i].created_at)
            first = bad[order[0]]
            if len(part) > 1:
                out += ["", f"{', '.join(bad[i].name for i in order)} are connected to each other. {first.name} failed first, so begin there."]
            out += ["", device(db, first)]
    weak = []
    for d in devices:
        if d.id in bad:
            continue
        for p in answers._ports(db, d):
            use = max(p.rx_bps or 0, p.tx_bps or 0) / p.speed_bps if p.speed_bps else 0
            if use >= 0.8 or p.errors_added:
                weak.append(f"- {d.name} {p.name}: " + (f"{use:.0%} full" if use >= 0.8 else f"{count(p.errors_added, 'new error')}"))
        if (d.cpu_load or 0) >= 85:
            weak.append(f"- {d.name}: processor load {d.cpu_load:.0f}%")
    if weak:
        out += ["", "Working, but needs attention:"] + weak[:20]
    never = [d.name for d in devices if not d.collected_at and d.id not in bad]
    single = [d.name for d in devices if d.device_type in ("router", "olt") and not links.current(db, g.id, "backup", d.id)]
    if not bad and not weak:
        out.insert(0, f"I found no problem in {g.name}: {sum(d.status == 'UP' for d in devices)} of {len(devices)} devices answer.")
    if never:
        out += ["", f"I cannot judge {', '.join(never[:15])}: never read. Tell me their address and login."]
    if single:
        out += ["", f"No backup is recorded for {', '.join(single[:15])}."]
    return "\n".join(out).strip()
