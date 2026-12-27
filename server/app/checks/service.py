"""Runs one stored check, records the result, and keeps certificates, alerts and renewal reminders up to date."""
from datetime import timedelta

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from ..alerts.engine import sync
from ..core.net import is_authorized
from ..discovery.collector import config_for
from ..models import Certificate, Client, Group, MonitoringEvent, Reminder, ServiceCheck, now
from ..monitoring.measure import store_check
from ..monitoring.recorder import record
from ..services.reminders import complete
from .net import Blocked, CheckError, Outcome, resolve
from .runners import DEFAULT_PORT, RUNNERS

COLUMNS = ("subject", "issuer", "serial", "sans", "not_before", "not_after", "key", "signature", "self_signed", "chain", "chain_ok", "chain_error", "hostname_ok",
           "protocols", "weak_ciphers", "grade")
LABEL = {"icmp": "ping", "tcp": "TCP", "http": "HTTP", "https": "HTTPS", "tls": "TLS", "dns": "DNS", "ntp": "NTP"}


def execute(db: Session, c: ServiceCheck) -> Outcome:
    """Contacts the service. No database transaction is open while the network is slow."""
    g = db.get(Group, c.group_id)
    nets, kind, host, port, opt, timeout, before = list(g.authorized_networks), c.kind, c.host, c.port, dict(c.options), c.timeout_seconds, dict(c.details or {})
    db.commit()
    address = resolve(host, lambda a: is_authorized(a, nets))
    o = RUNNERS[kind](address, port, host, opt, timeout, before)
    o.details["address"] = address
    return o


def run_check(db: Session, check_id: int) -> tuple[bool, str]:
    """One run including its record. Returns (service answered, evidence)."""
    c = db.get(ServiceCheck, check_id)
    if not c:
        return False, "The check was deleted"
    blocked, o = "", None
    try:
        o = execute(db, c)
        state, evidence, ok = o.state, o.evidence, True
    except Blocked as e:
        blocked = evidence = str(e)
        state, ok = "UNKNOWN", None
    except CheckError as e:
        state, evidence, ok = "DOWN", str(e), False
    except Exception as e:  # a surprising answer must not stop the schedule
        state, evidence, ok = "DOWN", f"The answer could not be read ({type(e).__name__})", False
    if not (c := db.scalar(select(ServiceCheck).where(ServiceCheck.id == check_id).execution_options(populate_existing=True))):
        return False, "The check was deleted"
    apply(db, c, state, evidence, ok, blocked, o)
    db.commit()
    return bool(ok), evidence


def apply(db: Session, c: ServiceCheck, state: str, evidence: str, ok: bool | None, blocked: str, o: Outcome | None) -> None:
    t = now()
    old = record_state(db, c)
    if state == "DOWN" and old + 1 < c.down_after_failures:
        state, evidence = "DEGRADED", f"{evidence} (failure {old + 1} of {c.down_after_failures} before it counts as down)"
    record(db, c.group_id, "check", c.id, c.name, c.kind, state, evidence, ok=ok)
    c.state, c.evidence, c.last_checked_at = state, evidence, t
    c.response_ms = o.response_ms if o else None
    if o:
        c.details, c.last_success_at = o.details, t
        store_check(db, c.group_id, c.id, {"response_ms": o.response_ms, **o.metrics})
    client = db.get(Client, c.client_id) if c.client_id else None
    ctx = {"device_id": c.device_id, "client_id": c.client_id, "location_id": client.location_id if client else None, "affected": [client.name] if client else []}

    def alert(kind: str, active: bool | None, severity: str, summary: str) -> None:
        sync(db, c.group_id, kind, "check", c.id, c.name, active, severity, summary, evidence, **ctx)
    alert("service_down", {"DOWN": True, "HEALTHY": False}.get(state, False if o else None), "major", f"{LABEL[c.kind]} check of {c.name} fails")
    alert("monitoring_failed", bool(blocked), "minor", f"{c.name} cannot be checked")
    alert("stale_data", False, "minor", "")
    cert = o.certificate if o else None
    slow = o is not None and state == "DEGRADED" and not cert
    alert("service_degraded", True if slow else False if o else None, "minor", f"{c.name} answers with a problem")
    if cert:
        days = (cert["not_after"] - t).total_seconds() / 86400
        cfg = config_for(db, c.group_id)
        expiring = days <= max(cfg.renew_reminder_days, 1)
        alert("certificate_expiring", expiring, "critical" if days <= 3 else "major" if days <= 14 else "minor",
              f"Certificate of {c.host} {'has expired' if days < 0 else f'expires in {int(days)} days'}")
        broken = [x for x, bad in (("chain not trusted", days >= 0 and not cert["chain_ok"]), ("host name does not match", not cert["hostname_ok"])) if bad]
        alert("certificate_invalid", bool(broken), "major", f"Certificate of {c.host}: {', '.join(broken)}")
        alert("weak_tls", cert.get("grade") == "weak" or not cert["key_ok"], "minor", f"{c.host} accepts outdated encryption")
        keep_certificate(db, c, cert, cfg.renew_reminder_days)


def record_state(db: Session, c: ServiceCheck) -> int:
    from ..models import MonitoringCheck
    return db.scalar(select(MonitoringCheck.consecutive_failures).where(MonitoringCheck.target_type == "check", MonitoringCheck.target_id == c.id, MonitoringCheck.check_type == c.kind)) or 0


def keep_certificate(db: Session, c: ServiceCheck, cert: dict, remind_days: int) -> Certificate:
    """Stores the certificate. A new one on the same address is a renewal: the old reminder is closed and a new one is planned."""
    t, host, port = now(), (c.options.get("server_name") or c.host), c.port or DEFAULT_PORT[c.kind]
    where = (Certificate.group_id == c.group_id, Certificate.host == host, Certificate.port == port)
    row = db.scalar(select(Certificate).where(*where, Certificate.fingerprint == cert["fingerprint"]))
    previous = db.scalar(select(Certificate).where(*where, Certificate.is_current))
    if not row:
        row = Certificate(group_id=c.group_id, host=host, port=port, fingerprint=cert["fingerprint"], first_seen_at=t, source="monitor", verification_state="VERIFIED")
        db.add(row)
    for k in COLUMNS:
        if k in cert:
            setattr(row, k, cert[k])
    row.check_id, row.last_seen_at, row.last_verified_at, row.is_current = c.id, t, t, True
    db.flush()
    if previous and previous.id != row.id:
        db.execute(update(Certificate).where(*where, Certificate.id != row.id).values(is_current=False))
        db.add(MonitoringEvent(group_id=c.group_id, target_type="check", target_id=c.id, target_name=c.name, check_type="certificate", old_state="HEALTHY", new_state="HEALTHY",
                               evidence=f"New certificate on {host}:{port}, valid until {row.not_after:%d %b %Y}. The old one was valid until {previous.not_after:%d %b %Y}.", source="monitor"))
    plan_renewal(db, c, row, remind_days)
    return row


def plan_renewal(db: Session, c: ServiceCheck, cert: Certificate, days: int) -> None:
    ref = f"certificate:{cert.host}:{cert.port}"
    known = False
    for r in db.scalars(select(Reminder).where(Reminder.group_id == cert.group_id, Reminder.source == "monitor", Reminder.source_ref.startswith(ref + "#"))):
        if r.source_ref == f"{ref}#{cert.id}":
            known = True  # done or cancelled by a person: it is not created again
        elif r.status in ("pending", "due"):
            complete(r, "monitor")
    if not known:
        db.add(Reminder(group_id=cert.group_id, title=f"Renew the certificate of {cert.host}"[:200], kind="expiry", due_at=cert.not_after - timedelta(days=days), client_id=c.client_id,
                        device_id=c.device_id, description=f"{cert.subject}, issued by {cert.issuer}, valid until {cert.not_after:%d %b %Y}.", source="monitor", source_ref=f"{ref}#{cert.id}"[:300]))
    db.flush()
