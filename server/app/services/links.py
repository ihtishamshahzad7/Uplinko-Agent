"""Connections between devices: what the devices themselves report (LLDP, CDP, MNDP), and what people say. An address in the same subnet
is never taken as a connection."""
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from ..models import DeviceLink, NetworkDevice, now
from ..transmission.drafts import norm
from ..transmission.service import _ifname


def same_port(a: str, b: str) -> bool:
    return _ifname(a) == _ifname(b)


def match(devices: list[NetworkDevice], name: str, address: str = "") -> NetworkDevice | None:
    keys = {norm(name), norm(name.split(".")[0])} - {""}
    hits = [d for d in devices if norm(d.name) in keys or (d.identity and norm(d.identity) in keys)]
    if len(hits) == 1:
        return hits[0]
    by_address = [d for d in devices if address and d.mgmt_address == address]
    return by_address[0] if not hits and len(by_address) == 1 else None


def from_neighbors(db: Session, dev: NetworkDevice) -> None:
    """After a complete reading. Connections that are no longer reported get an end time and stay in the history."""
    # Two devices that are read at the same moment report the same cable. The second one waits here and then finds the record of the first.
    db.execute(select(func.pg_advisory_xact_lock(0x4C4E, dev.group_id)))
    t = now()
    devices = list(db.scalars(select(NetworkDevice).where(NetworkDevice.group_id == dev.group_id)))
    rows = list(db.scalars(select(DeviceLink).where(DeviceLink.kind == "link", DeviceLink.ended_at.is_(None), or_(DeviceLink.device_id == dev.id, DeviceLink.other_id == dev.id))))
    seen: set[int] = set()
    for n in dev.neighbors or []:
        o = match(devices, n["name"], n.get("address", ""))
        if o is dev:
            continue
        here, there, name = n["local_interface"][:120], (n.get("remote_interface") or "")[:120], n["name"][:300]
        row = next((r for r in rows if r.device_id == dev.id and same_port(r.interface, here) and (r.other_id == o.id if o else r.other_id is None and norm(r.other_name) == norm(name))), None)
        if not row and o:  # the other side has reported it already, or a person has entered it from that side
            row = next((r for r in rows if r.other_id == dev.id and r.device_id == o.id and (not r.other_interface or same_port(r.other_interface, here)) and (not there or not r.interface or same_port(r.interface, there))), None)
            if row:
                row.other_interface = row.other_interface or here
        elif row:
            row.other_interface = there or row.other_interface
        if not row:
            known = next((r for r in rows if o and r.device_id == dev.id and r.other_id is None and norm(r.other_name) == norm(name)), None)
            row = known or DeviceLink(group_id=dev.group_id, device_id=dev.id, interface=here, other_interface=there, source="device", source_ref=f"Reported by {dev.name}"[:300], first_seen_at=t)
            row.other_id = o.id if o else None
            if not known:
                db.add(row)
        row.other_name, row.protocol, row.last_seen_at, row.last_verified_at, row.verification_state = (row.other_name or name) if row.device_id == dev.id else row.other_name, (n.get("protocol") or "").lower()[:12] or row.protocol, t, t, "VERIFIED"
        db.flush()
        seen.add(row.id)
    for r in rows:
        if r.device_id == dev.id and r.source == "device" and r.id not in seen:
            r.ended_at = t
    db.flush()


def current(db: Session, group_id: int, kind: str = "link", device_id: int | None = None) -> list[DeviceLink]:
    q = select(DeviceLink).where(DeviceLink.group_id == group_id, DeviceLink.kind == kind, DeviceLink.ended_at.is_(None)).order_by(DeviceLink.id)
    if device_id is not None:
        q = q.where(or_(DeviceLink.device_id == device_id, DeviceLink.other_id == device_id) if kind == "link" else DeviceLink.device_id == device_id)
    return list(db.scalars(q))


def backup_text(db: Session, dev: NetworkDevice) -> str:
    """For an alert: what the recorded backup is, and how it was at its last check."""
    out = []
    for b in current(db, dev.group_id, "backup", dev.id):
        o = db.get(NetworkDevice, b.other_id) if b.other_id else None
        if not o:
            out.append(b.other_name)
        elif o.status_checked_at:
            out.append(f"{o.name} ({o.mgmt_address or 'no address'}), {o.status} at {o.status_checked_at:%H:%M} UTC")
        else:
            out.append(f"{o.name}, never checked")
    return "; ".join(out)
