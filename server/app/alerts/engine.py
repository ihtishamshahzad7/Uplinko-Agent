"""Alert lifecycle: opened once, updated while the problem lasts, closed when evidence shows recovery."""
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import (
    Alert,
    Client,
    DeviceInterface,
    NetworkDevice,
    ServiceCheck,
    Transmission,
    TransmissionHop,
    TransmissionPath,
    WireguardPeer,
    now,
)
from ..monitoring.recorder import last_healthy

EVENT_TYPES = {
    "primary_down": "Primary path failed", "backup_down": "Backup path failed", "path_degraded": "Path degraded",
    "end_to_end_failure": "End-to-end test failing", "device_unavailable": "Device unavailable", "interface_down": "Interface down",
    "vlan_inconsistency": "VLAN inconsistency", "route_inconsistency": "Route inconsistency", "wireguard_inactive": "WireGuard peer inactive",
    "monitoring_failed": "Monitoring not possible", "stale_data": "Monitoring data is stale",
    "service_down": "Service not available", "service_degraded": "Service has a problem", "certificate_expiring": "Certificate expires",
    "certificate_invalid": "Certificate not valid", "weak_tls": "Outdated encryption",
}
MODELS = {"path": TransmissionPath, "device": NetworkDevice, "interface": DeviceInterface, "peer": WireguardPeer, "check": ServiceCheck}
ORDER = {"minor": 0, "major": 1, "critical": 2}


def sync(db: Session, group_id: int, event_type: str, target_type: str, target_id: int, name: str, active: bool | None,
         severity: str = "major", summary: str = "", evidence: str = "", **context) -> Alert | None:
    """active: True = the problem exists now, False = evidence shows it is gone, None = cannot tell (an open alert stays open)."""
    if active is None:
        return None
    a = db.scalar(select(Alert).where(Alert.target_type == target_type, Alert.target_id == target_id, Alert.event_type == event_type,
                                      Alert.recovered_at.is_(None)))
    t = now()
    if active:
        if a is None:
            a = Alert(group_id=group_id, event_type=event_type, target_type=target_type, target_id=target_id, severity=severity,
                      detected_at=t, last_healthy_at=last_healthy(db, target_type, target_id), source="monitor", checks_seen=0)
            db.add(a)
        elif ORDER[severity] > ORDER[a.severity] and a.acknowledged_at:
            a.acknowledged_at, a.acknowledged_by = None, ""  # it became worse, so it needs attention again
        a.severity, a.target_name, a.summary, a.evidence, a.last_seen_at = severity, name[:300], summary[:300], evidence, t
        a.checks_seen += 1
        for k, v in context.items():
            setattr(a, k, v)
    elif a:
        a.recovered_at, a.recovery_evidence = t, evidence or "The check passes again"
    db.flush()
    return a


def affected_clients(db: Session, device_id: int, interface: str = "") -> list[str]:
    from ..transmission.service import _ifname
    q = (select(Client.name, TransmissionPath.kind, TransmissionHop.ingress_interface, TransmissionHop.egress_interface)
         .select_from(TransmissionHop).join(TransmissionPath, TransmissionHop.path_id == TransmissionPath.id)
         .join(Transmission, TransmissionPath.transmission_id == Transmission.id).join(Client, Transmission.client_id == Client.id)
         .where(TransmissionHop.device_id == device_id))
    out = {f"{c} ({k})" for c, k, i, e in db.execute(q) if not interface or _ifname(interface) in (_ifname(i), _ifname(e))}
    return sorted(out)[:200]


def close_orphans(db: Session) -> None:
    """Close alerts whose device, path or peer no longer exists."""
    for a in db.scalars(select(Alert).where(Alert.recovered_at.is_(None))):
        if db.get(MODELS[a.target_type], a.target_id) is None:
            a.recovered_at, a.recovery_evidence = now(), "Closed because the record was deleted or replaced"
    db.flush()
