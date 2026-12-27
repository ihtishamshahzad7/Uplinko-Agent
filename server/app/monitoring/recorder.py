"""Stores check results. A change of state adds an event and closes one history period; repeated results add nothing."""
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import MonitoringCheck, MonitoringEvent, StatusHistory, now


def history(db: Session, group_id: int, target_type: str, target_id: int, name: str, state: str, evidence: str) -> None:
    cur = db.scalar(select(StatusHistory).where(StatusHistory.target_type == target_type, StatusHistory.target_id == target_id,
                                                StatusHistory.ended_at.is_(None)).order_by(StatusHistory.id.desc()))
    if cur and cur.state == state:
        cur.evidence = evidence  # the newest evidence for the running period
        return
    t = now()
    if cur:
        cur.ended_at = t
    db.add(StatusHistory(group_id=group_id, target_type=target_type, target_id=target_id, target_name=name, state=state,
                         evidence=evidence, started_at=t, source="monitor"))


def last_healthy(db: Session, target_type: str, target_id: int):
    """When the target was last known to be healthy: now, if it still is, or the end of its last healthy period."""
    h = db.scalar(select(StatusHistory).where(StatusHistory.target_type == target_type, StatusHistory.target_id == target_id,
                                              StatusHistory.state == "HEALTHY").order_by(StatusHistory.id.desc()).limit(1))
    return (h.ended_at or now()) if h else None


def record(db: Session, group_id: int, target_type: str, target_id: int, name: str, check: str, state: str,
           evidence: str, ok: bool | None = None, main: bool = True) -> MonitoringCheck:
    """ok=None means the check gave no pass/fail result. main: this check decides the target's status history."""
    c = db.scalar(select(MonitoringCheck).where(MonitoringCheck.target_type == target_type,
                                                MonitoringCheck.target_id == target_id, MonitoringCheck.check_type == check))
    new = c is None
    if c is None:
        c = MonitoringCheck(group_id=group_id, target_type=target_type, target_id=target_id, check_type=check,
                            state="UNKNOWN", consecutive_failures=0, source="monitor")
        db.add(c)
    t = now()
    old = c.state
    c.target_name, c.evidence, c.last_checked_at, c.state = name[:255], evidence, t, state
    if ok is None:
        ok = {"HEALTHY": True, "DOWN": False}.get(state)
    if ok:
        c.last_success_at, c.consecutive_failures = t, 0
    elif ok is False:
        c.last_failure_at, c.consecutive_failures = t, c.consecutive_failures + 1
    if old != state and not (new and state in ("UNKNOWN", "UNVERIFIED")):
        db.add(MonitoringEvent(group_id=group_id, target_type=target_type, target_id=target_id, target_name=name[:255], check_type=check,
                               old_state=old, new_state=state, is_recovery=old in ("DOWN", "DEGRADED") and state == "HEALTHY", evidence=evidence,
                               source="monitor"))
    if main:
        history(db, group_id, target_type, target_id, name[:255], state, evidence)
    db.flush()
    return c
