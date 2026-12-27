"""Validation, storage and verification of transmissions. Deterministic: no AI is involved here."""
import difflib
import re

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..connectors.cisco.connector import expand
from ..core.net import norm_ip, norm_network
from ..models import (
    Client,
    DeviceInterface,
    Lan,
    Location,
    NetworkDevice,
    Organization,
    PathRelationship,
    Transmission,
    TransmissionHop,
    TransmissionPath,
    User,
    Vlan,
    now,
)
from ..services.audit import audit
from .drafts import UNKNOWN_HOP, Issue, PathDraft, TransmissionDraft, norm


def _match(name: str, known: dict[str, list[str]]) -> tuple[str | None, list[str]]:
    """Return (exact match, near matches). Names whose numbers differ are never 'near'."""
    key = norm(name)
    hits = known.get(key, [])
    if len(hits) == 1:
        return hits[0], []
    if hits:
        exact = [h for h in hits if h.lower() == name.lower()]
        return (exact[0], []) if exact else (None, hits)
    digits = re.findall(r"\d+", key)
    near = [n for k, ns in known.items() if re.findall(r"\d+", k) == digits
            and (difflib.SequenceMatcher(None, k, key).ratio() >= 0.8 or (len(key) > 3 and (key in k or k in key))) for n in ns]
    return None, near[:5]


def _index(names) -> dict[str, list[str]]:
    d: dict[str, list[str]] = {}
    for n in names:
        d.setdefault(norm(n), []).append(n)
    return d


def path_complete(p: PathDraft) -> bool:
    return (len(p.hops) >= 2 and all(h.device not in ("", UNKNOWN_HOP) for h in p.hops) and p.vlan is not None
            and all(h.egress for h in p.hops[:1]) and all(h.ingress or h.egress for h in p.hops))


class Names:
    """Known names of one group, loaded once so large imports stay fast."""

    def __init__(self, db: Session, group_id: int):
        def q(model):
            return db.scalars(select(model.name).where(model.group_id == group_id)).all()
        self.devices, self.clients, self.locations = _index(q(NetworkDevice)), _index(q(Client)), _index(q(Location))
        self.with_tx = set(db.execute(select(Client.name, Transmission.name).join(Transmission).where(Client.group_id == group_id)).all())
        self.vlan_use: dict[tuple[str, int], set[str]] = {}
        self.port_use: dict[tuple[str, str], set[str]] = {}
        for t in db.scalars(select(Transmission).where(Transmission.group_id == group_id)):
            for p in t.paths:
                self._use(f"{t.client.name}", p.vlan_vid, [(h.device.name, h.egress_interface) for h in p.hops if h.device])

    def _use(self, client: str, vlan: int | None, hops: list[tuple[str, str]]) -> None:
        for dev, _ in hops:
            if vlan:
                self.vlan_use.setdefault((norm(dev), vlan), set()).add(client)
        if hops and hops[-1][1]:
            self.port_use.setdefault((norm(hops[-1][0]), _ifname(hops[-1][1])), set()).add(client)

    def register(self, d: TransmissionDraft) -> None:
        """Remember an accepted draft, so later rows of the same file are checked against it."""
        for p in (d.primary, d.backup):
            self._use(d.client, p.vlan, [(h.device, h.egress) for h in p.hops if h.device != UNKNOWN_HOP])


def validate(db: Session, group_id: int, d: TransmissionDraft, names: Names | None = None) -> list[Issue]:
    """Check a draft and rewrite names to the stored spelling where the match is certain."""
    names = names or Names(db, group_id)
    out: list[Issue] = []

    def add(level: str, field: str, msg: str, options: list[str] | None = None) -> None:
        out.append(Issue(level=level, field=field, message=msg, options=options or []))

    d.client, d.name = d.client.strip(), d.name.strip() or "Main"
    if not d.client:
        add("error", "client", "Client name is missing")
    else:
        hit, near = _match(d.client, names.clients)
        if hit:
            d.client = hit
            if (hit, d.name) in names.with_tx:
                add("warning", "client", f"{hit} already has a transmission called {d.name}; saving replaces it")
        elif near:
            add("warning", "client", f"'{d.client}' will be added as a new client. Similar existing names found", near)
    if d.location:
        hit, near = _match(d.location, names.locations)
        d.location = hit or d.location.strip()
        if not hit:
            add("warning", "location", f"'{d.location}' will be added as a new location", near)
    else:
        add("warning", "location", "Location is missing")

    if d.primary.is_empty() and d.backup.is_empty():
        add("error", "primary", "No path information")
    confirmed = {norm(n) for n in d.new_devices}
    for kind in ("primary", "backup"):
        p: PathDraft = getattr(d, kind)
        if p.is_empty():
            add("warning", kind, f"No {kind} path given")
            continue
        if p.vlan is None:
            add("warning", f"{kind}.vlan", "VLAN is missing")
        elif not 1 <= p.vlan <= 4094:
            add("error", f"{kind}.vlan", f"VLAN {p.vlan} is outside 1-4094")
        for f, fn in (("lan", norm_network), ("probe_ip", norm_ip)):
            v = getattr(p, f).strip()
            if v:
                try:
                    setattr(p, f, fn(v))
                except ValueError:
                    add("error", f"{kind}.{f}", f"'{v}' is not a valid {'network' if f == 'lan' else 'IP address'}")
        if len(p.hops) < 2:
            add("warning", f"{kind}.hops", "Fewer than two devices are known; the path is incomplete")
        seen: set[tuple[str, str, str]] = set()
        for i, h in enumerate(p.hops):
            f = f"{kind}.hops.{i}"
            if h.device == UNKNOWN_HOP:
                add("warning", f, f"Hop {i + 1} is unknown and will be shown as a gap")
                continue
            if not h.device:
                add("error", f, f"Hop {i + 1} has no device name (use '?' if it is unknown)")
                continue
            hit, near = _match(h.device, names.devices)
            if hit:
                h.device = hit
            elif norm(h.device) not in confirmed:
                if near:
                    add("question", f, f"Which device is '{h.device}'?", near)
                else:
                    add("warning", f, f"'{h.device}' is not in the inventory and will be added as an unverified device")
            key = (norm(h.device), h.ingress, h.egress)
            if key in seen:
                add("error", f, f"'{h.device}' appears twice with the same ports in the {kind} path")
            seen.add(key)
            if not (h.ingress or h.egress):
                add("warning", f, f"No port given for {h.device}")
            others = names.vlan_use.get((norm(h.device), p.vlan or 0), set()) - {d.client}
            if others:
                add("warning", f"{kind}.vlan", f"VLAN {p.vlan} on {h.device} is also used by {', '.join(sorted(others)[:3])}")
        last = p.hops[-1] if p.hops else None
        if last and last.egress:
            others = names.port_use.get((norm(last.device), _ifname(last.egress)), set()) - {d.client}
            if others:
                add("warning", f"{kind}.hops.{len(p.hops) - 1}", f"Port {last.egress} on {last.device} is already recorded for {', '.join(sorted(others)[:3])}")
    return out


def _get_or_create(db: Session, model, group_id: int, name: str, user: User | None, source: str, source_ref: str = "", **extra):
    obj = db.scalar(select(model).where(model.group_id == group_id, model.name == name))
    if not obj:
        state = "UNVERIFIED" if model is NetworkDevice else "LEARNED"
        obj = model(group_id=group_id, name=name, owner_id=user.id if user else None, source=source,
                    source_ref=source_ref, verification_state=state, **extra)
        db.add(obj)
        db.flush()
        audit(db, user, "create", obj, name=name, source=source)
    return obj


def draft_of(t: Transmission) -> dict:
    def path(kind: str) -> dict:
        p = next((x for x in t.paths if x.kind == kind), None)
        if not p:
            return PathDraft().model_dump()
        return PathDraft(vlan=p.vlan_vid, lan=p.lan_cidr, probe_ip=p.lan_probe_ip, next_hop=p.next_hop, hops=[
            {"device": h.device.name if h.device else UNKNOWN_HOP, "ingress": h.ingress_interface, "egress": h.egress_interface}
            for h in p.hops]).model_dump()
    return {"client": t.client.name, "name": t.name, "client_code": t.client.client_code, "notes": t.notes, "custom": t.custom,
            "primary": path("primary"), "backup": path("backup")}


def save(db: Session, user: User | None, group_id: int, d: TransmissionDraft, source: str,
         allow_incomplete: bool, names: Names | None = None, source_ref: str = "") -> Transmission:
    """Store a draft. The caller commits, so a failure rolls everything back."""
    issues = validate(db, group_id, d, names)
    blocking = [i for i in issues if i.level in ("error", "question")]
    if blocking:
        raise HTTPException(422, {"message": "The record cannot be saved yet", "issues": [i.model_dump() for i in blocking]})
    complete = path_complete(d.primary) and path_complete(d.backup)
    if not complete and not allow_incomplete:
        raise HTTPException(409, {"message": "The record is incomplete. Confirm to save it as incomplete and unverified.",
                                  "issues": [i.model_dump() for i in issues]})

    uid = user.id if user else None
    loc = _get_or_create(db, Location, group_id, d.location, user, source, source_ref) if d.location else None
    client = _get_or_create(db, Client, group_id, d.client, user, source, source_ref, client_code=d.client_code)
    if d.organization.strip():
        client.organization_id = _get_or_create(db, Organization, group_id, d.organization.strip(), user, source, source_ref).id
    if loc:
        client.location_id = loc.id
    if d.client_code:
        client.client_code = d.client_code

    # Rows are updated in place so that status history and alerts stay attached to the same transmission and path.
    t = db.scalar(select(Transmission).where(Transmission.client_id == client.id, Transmission.name == d.name))
    before = draft_of(t) if t else None
    if not t:
        t = Transmission(group_id=group_id, client_id=client.id, client=client, name=d.name)
        db.add(t)
    t.notes, t.is_complete, t.owner_id, t.source, t.source_ref, t.custom = d.notes, complete, uid, source, source_ref, dict(d.custom)
    t.verification_state = "LEARNED" if complete else "UNVERIFIED"
    db.flush()
    existing = {p.kind: p for p in db.scalars(select(TransmissionPath).where(TransmissionPath.transmission_id == t.id))}
    for kind in ("primary", "backup"):
        p: PathDraft = getattr(d, kind)
        path = existing.get(kind)
        if p.is_empty():
            if path:
                db.delete(path)
            continue
        done = path_complete(p)
        base = {"group_id": group_id, "owner_id": uid, "source": source, "source_ref": source_ref,
                "verification_state": "LEARNED" if done else "UNVERIFIED"}
        values = {"vlan_vid": p.vlan, "lan_cidr": p.lan, "lan_probe_ip": p.probe_ip, "next_hop": p.next_hop, "is_complete": done,
                  "status": "UNVERIFIED", "confidence": "low", "failed_at": "", "status_evidence": ["Not checked yet"], **base}
        if path:
            path.hops.clear()
            path.relationships.clear()
            for k, v in values.items():
                setattr(path, k, v)
        else:
            path = TransmissionPath(transmission_id=t.id, kind=kind, **values)
            db.add(path)
        db.flush()
        for i, h in enumerate(p.hops):
            unknown = h.device == UNKNOWN_HOP
            dev = None if unknown else _get_or_create(
                db, NetworkDevice, group_id, h.device, user, source, source_ref, location_id=loc.id if loc else None,
                status_evidence="Never checked")
            path.hops.append(TransmissionHop(position=i, device_id=dev.id if dev else None, device=dev, is_unknown=unknown,
                                             ingress_interface=h.ingress, egress_interface=h.egress, **base))
        for i in range(len(p.hops) - 1):
            gap = UNKNOWN_HOP in (p.hops[i].device, p.hops[i + 1].device)
            path.relationships.append(PathRelationship(
                position=i, from_position=i, to_position=i + 1, relation="gap" if gap else "link",
                evidence="Unknown hop" if gap else f"Stated by user ({source})", **base))
        if p.lan and not db.scalar(select(Lan.id).where(Lan.group_id == group_id, Lan.cidr == p.lan)):
            db.add(Lan(group_id=group_id, cidr=p.lan, name=d.client, location_id=loc.id if loc else None, owner_id=uid, source=source))
        if p.vlan and not db.scalar(select(Vlan.id).where(Vlan.group_id == group_id, Vlan.vid == p.vlan, Vlan.device_id.is_(None))):
            db.add(Vlan(group_id=group_id, vid=p.vlan, name=d.client, owner_id=uid, source=source))
        db.flush()
    t.paths = sorted(db.scalars(select(TransmissionPath).where(TransmissionPath.transmission_id == t.id)), key=lambda x: x.kind,
                     reverse=True)
    for path in t.paths:
        verify_path(db, path)
    roll_up(t)
    if names:
        names.with_tx.add((client.name, t.name))
        names.register(d)
        names.clients.setdefault(norm(client.name), [client.name])
        for p in (d.primary, d.backup):
            for h in p.hops:
                if h.device != UNKNOWN_HOP:
                    names.devices.setdefault(norm(h.device), [h.device])
        if loc:
            names.locations.setdefault(norm(loc.name), [loc.name])
    db.expire(t, ["paths"])
    audit(db, user, "update" if before else "create", t, before=before, after=d.model_dump(), source=source, source_ref=source_ref)
    return t


# ---------------------------------------------------------------- verification against collected data
def _ifname(name: str) -> str:
    return expand(name).replace(" ", "").lower()


def find_interface(ifaces: list[DeviceInterface], name: str) -> DeviceInterface | None:
    key = _ifname(name)
    return next((i for i in ifaces if _ifname(i.name) == key), None) if name else None


def verify_path(db: Session, path: TransmissionPath) -> None:
    """Compare a stored path with what devices reported. Every conclusion carries its evidence."""
    ev: list[dict] = []
    ok = path.is_complete
    if not ok:
        ev.append({"ok": False, "text": "The path is incomplete"})
    vlan_seen, vlan_checkable = False, False
    for h in path.hops:
        dev = h.device
        hop_ok = True
        if h.is_unknown or dev is None:
            ev.append({"ok": False, "text": f"Hop {h.position + 1} is unknown"})
            ok = False
            continue
        if not dev.collected_at:
            ev.append({"ok": None, "text": f"{dev.name}: no data has been read from this device"})
            ok = False
            continue
        ifaces = list(db.scalars(select(DeviceInterface).where(DeviceInterface.device_id == dev.id)))
        for port in filter(None, (h.ingress_interface, h.egress_interface)):
            found = find_interface(ifaces, port)
            ev.append({"ok": bool(found), "text": f"{dev.name}: interface {port} {'exists' if found else 'was not found on the device'}"})
            hop_ok &= bool(found)
        if path.lan_cidr and path.lan_cidr in (dev.route_checks or {}):
            rc = dev.route_checks[path.lan_cidr]
            ev.append({"ok": True if rc["present"] else None, "text": f"{dev.name}: " + (
                f"has a route to {path.lan_cidr} via {rc['via']}" if rc["present"] else f"no exact route to {path.lan_cidr} (it may be part of a larger route)")})
        vids = set(db.scalars(select(Vlan.vid).where(Vlan.device_id == dev.id)))
        if path.vlan_vid and vids:
            vlan_checkable = True
            has = path.vlan_vid in vids
            vlan_seen |= has
            ev.append({"ok": has, "text": f"{dev.name}: VLAN {path.vlan_vid} {'is present' if has else 'is NOT configured (VLAN mismatch)'}"})
            hop_ok &= has
        h.verification_state = "VERIFIED" if hop_ok else "UNVERIFIED"
        if hop_ok:
            h.last_verified_at = dev.collected_at
        ok &= hop_ok
    if path.vlan_vid and not vlan_checkable:
        ev.append({"ok": None, "text": f"VLAN {path.vlan_vid}: no hop has reported a VLAN table"})
        ok = False

    hops = {h.position: h for h in path.hops}
    for r in path.relationships:
        a, b = hops.get(r.from_position), hops.get(r.to_position)
        if r.relation == "gap" or not a or not b or not a.device or not b.device:
            continue
        seen = neighbor_evidence(a, b) or neighbor_evidence(b, a)
        r.verification_state = "VERIFIED" if seen else ("LEARNED" if path.is_complete else "UNVERIFIED")
        if seen:
            r.evidence, r.last_verified_at = seen, now()
            ev.append({"ok": True, "text": seen})
        else:
            r.evidence = f"Stated by user ({path.source}); no neighbour protocol evidence"
            ev.append({"ok": None, "text": f"{a.device.name} to {b.device.name}: not confirmed by LLDP, CDP or MNDP"})
    path.verification_evidence = ev
    path.verification_state = "VERIFIED" if ok else ("LEARNED" if path.is_complete else "UNVERIFIED")
    if ok:
        path.last_verified_at = now()


def neighbor_evidence(a: TransmissionHop, b: TransmissionHop) -> str:
    if not a.device or not b.device:
        return ""
    names = {norm(b.device.name), norm(b.device.identity)} - {""}
    ports = {_ifname(p) for p in (a.ingress_interface, a.egress_interface) if p}
    for n in a.device.neighbors or []:
        if norm(n["name"].split(".")[0]) in names or norm(n["name"]) in names:
            if not ports or _ifname(n["local_interface"]) in ports:
                return f"{a.device.name} sees {b.device.name} on {n['local_interface']} (neighbour protocol)"
    return ""


def roll_up(t: Transmission) -> None:
    states = [p.verification_state for p in t.paths]
    t.verification_state = "VERIFIED" if len(states) == 2 and all(s == "VERIFIED" for s in states) else (
        "LEARNED" if t.is_complete else "UNVERIFIED")
    if t.verification_state == "VERIFIED":
        t.last_verified_at = now()


def verify_group(db: Session, group_id: int) -> None:
    for t in db.scalars(select(Transmission).where(Transmission.group_id == group_id)):
        for p in t.paths:
            verify_path(db, p)
        roll_up(t)
