"""Read one device and store what it reported."""
import ipaddress
from dataclasses import asdict

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from .. import connectors
from ..connectors.base import ConnectorError, Facts, Target
from ..core.config import get_settings
from ..core.crypto import decrypt
from ..core.net import is_authorized
from ..models import (
    DeviceCredential,
    DeviceInterface,
    Group,
    IpAddress,
    IpPrefix,
    MonitoringConfig,
    NetworkDevice,
    TransmissionHop,
    TransmissionPath,
    Vlan,
    now,
)
from ..monitoring import measure
from ..services import links


def config_for(db: Session, group_id: int) -> MonitoringConfig:
    """The group's monitoring settings, or the defaults if none were saved."""
    c = db.scalar(select(MonitoringConfig).where(MonitoringConfig.group_id == group_id))
    s = get_settings()
    return c or MonitoringConfig(
        group_id=group_id, enabled=True, poll_interval_seconds=s.poll_interval_seconds, full_collect_every=s.full_collect_every,
        timeout_seconds=s.device_timeout, retries=1, down_after_failures=s.down_after_failures, lan_test_enabled=True,
        wg_handshake_max_age=s.wg_handshake_max_age, history_interval_seconds=300, renew_reminder_days=30)


def lan_prefixes(db: Session, dev: NetworkDevice) -> list[str]:
    """Client LANs of the paths that use this router."""
    if dev.device_type != "router":
        return []
    q = select(TransmissionPath.lan_cidr).join(TransmissionHop, TransmissionHop.path_id == TransmissionPath.id)
    return sorted(set(db.scalars(q.where(TransmissionHop.device_id == dev.id, TransmissionPath.lan_cidr != ""))))[:200]


def is_isolated(address: str, networks: list[str]) -> bool:
    """Telnet is limited to private addresses inside networks that an administrator marked as isolated."""
    ip = ipaddress.ip_address(address)
    return ip.is_private and any(ip.version == n.version and ip in n for n in map(ipaddress.ip_network, networks or []))


def build_target(db: Session, dev: NetworkDevice) -> Target:
    """Checks that the device may be contacted at all, then loads its credential."""
    g = db.get(Group, dev.group_id)
    if not dev.mgmt_address:
        raise ConnectorError("No management address is set")
    if not g or not is_authorized(dev.mgmt_address, g.authorized_networks):
        raise ConnectorError(f"{dev.mgmt_address} is not inside the group's authorized networks. An administrator can add it under Networks.")
    if dev.access_method == "telnet":
        if not is_isolated(dev.mgmt_address, g.telnet_networks):
            raise ConnectorError("Telnet is only used inside an isolated management network that an administrator has set for this group")
        if dev.telnet_approved_for != dev.mgmt_address:
            raise ConnectorError("Telnet sends the password unencrypted. An administrator must approve it for this device first")
    cred = db.scalar(select(DeviceCredential).where(DeviceCredential.device_id == dev.id))
    if dev.access_method not in ("none", "ping") and not cred:
        raise ConnectorError("No read-only credential is saved for this device")
    return Target(address=dev.mgmt_address, username=cred.username if cred else "", secret=decrypt(cred.secret_enc) if cred else "",
                  port=dev.port, timeout=dev.timeout_seconds or config_for(db, dev.group_id).timeout_seconds, fingerprint=dev.host_fingerprint, vendor=dev.vendor,
                  privacy_secret=decrypt(cred.privacy_enc) if cred and cred.privacy_enc else "", options=dev.snmp_options or {}, prefixes=lan_prefixes(db, dev))


def store(db: Session, dev: NetworkDevice, f: Facts) -> None:
    t = now()
    base = {"group_id": dev.group_id, "source": "device", "verification_state": "VERIFIED", "last_verified_at": t}
    if f.fingerprint and not dev.host_fingerprint:
        dev.host_fingerprint = f.fingerprint
    for k in ("identity", "model", "os_version", "uptime"):
        if getattr(f, k):
            setattr(dev, k, getattr(f, k)[:80 if k == "uptime" else 160])
    dev.health = f.health or ({} if f.full else dev.health)
    dev.cpu_load, dev.memory_used_pct, dev.collect_warnings = f.cpu_load, f.memory_used_pct, f.warnings
    if f.identity or f.interfaces:
        dev.verification_state, dev.last_verified_at, dev.collected_at = "VERIFIED", t, t
    every = config_for(db, dev.group_id).history_interval_seconds
    if f.interfaces:
        have = {i.name: i for i in db.scalars(select(DeviceInterface).where(DeviceInterface.device_id == dev.id))}
        for i in f.interfaces:
            row = have.pop(i.name[:120], None)
            if not row:
                row = DeviceInterface(device_id=dev.id, name=i.name[:120], **base)
                db.add(row)
            row.kind, row.description, row.mac = (i.kind or row.kind or "")[:40], i.description[:255], (i.mac or row.mac or "")[:32]
            measure.update_interface(db, dev, row, i, every, t)
            row.admin_up, row.oper_up, row.seen_at, row.last_verified_at = i.admin_up, i.oper_up, t, t
            if f.full:
                row.vlans = i.vlans
        for gone in have.values():
            if gone.source == "device":  # interfaces that a person entered stay
                db.delete(gone)
    if f.full:
        dev.bridges, dev.arp = f.bridges, f.arp
        before = dev.route_checks or {}
        dev.route_checks = {p: {"present": via is not None, "via": via or "",
                                "was_present": via is not None or bool(before.get(p, {}).get("was_present"))}
                            for p, via in f.route_checks.items()}
        dev.neighbors = [asdict(n) for n in f.neighbors]
        links.from_neighbors(db, dev)
        for m in (Vlan, IpAddress, IpPrefix):
            db.execute(delete(m).where(m.device_id == dev.id, m.source == "device"))
        kept = set(db.execute(select(IpAddress.interface_name, IpAddress.address).where(IpAddress.device_id == dev.id)).all())
        kept_vlans = set(db.scalars(select(Vlan.vid).where(Vlan.device_id == dev.id)))
        db.add_all(Vlan(device_id=dev.id, vid=v, name=n[:120], **base) for v, n in f.vlans.items() if v not in kept_vlans)
        db.add_all(IpAddress(device_id=dev.id, interface_name=i[:120], address=a[:64], **base) for i, a in dict.fromkeys(f.addresses)
                   if (i[:120], a[:64]) not in kept)
        db.add_all(IpPrefix(device_id=dev.id, prefix=r.prefix[:64], next_hop=r.next_hop[:160], protocol=r.protocol, active=r.active, **base)
                   for r in f.routes)
    measure.store_device(db, dev, every, t)
    db.flush()


def collect_now(db: Session, dev: NetworkDevice) -> Facts:
    target = build_target(db, dev)
    db.commit()  # do not hold a transaction open while waiting for the network
    facts = connectors.collect(dev.access_method, target, True)
    store(db, dev, facts)
    return facts


def discovered_neighbors(db: Session, group_id: int) -> list[dict]:
    """Neighbours reported by known devices that are not in the inventory yet."""
    from ..transmission.drafts import norm
    devices = list(db.scalars(select(NetworkDevice).where(NetworkDevice.group_id == group_id)))
    known = {norm(n) for d in devices for n in (d.name, d.identity) if n}
    addrs = {d.mgmt_address for d in devices if d.mgmt_address}
    out: dict[str, dict] = {}
    for d in devices:
        for n in d.neighbors or []:
            short = n["name"].split(".")[0]
            if norm(n["name"]) in known or norm(short) in known or n["address"] in addrs:
                continue
            e = out.setdefault(n["name"], {"name": n["name"], "address": n["address"], "platform": n["platform"], "seen_by": []})
            e["seen_by"].append(f"{d.name} {n['local_interface']}")
            e["protocol"] = e.get("protocol") or n.get("protocol", "")
    return sorted(out.values(), key=lambda x: x["name"])
