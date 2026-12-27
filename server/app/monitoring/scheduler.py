"""The central schedule. Every device and service check has one row in collection_jobs.

A run needs a lease on that row. The lease is taken in the database, so the worker, a second worker and the
"check now" button of the web page can never collect the same target at the same time. A lease that is never
returned, because its process died, ends by itself.
"""
import os
import random
import socket
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

from sqlalchemy import delete, func, or_, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from ..models import CollectionJob, Group, MonitoringConfig, NetworkDevice, ServiceCheck, Tenant, now

LEASE = timedelta(minutes=15)
MAX_BACKOFF = 16


@dataclass(frozen=True)
class Job:
    target_type: str
    target_id: int
    group_id: int
    runs: int


def owner(role: str) -> str:
    return f"{role}:{socket.gethostname()}:{os.getpid()}"[:80]


def active_groups(db: Session) -> dict[int, MonitoringConfig]:
    """Groups that are monitored: not switched off, and not part of a disabled client account."""
    from ..discovery.collector import config_for
    off = select(Tenant.id).where(Tenant.status == "disabled")
    ids = db.scalars(select(Group.id).where(or_(Group.tenant_id.is_(None), Group.tenant_id.not_in(off))))
    return {g: c for g in list(ids) if (c := config_for(db, g)).enabled}


def sync_jobs(db: Session) -> int:
    """Brings the schedule in line with the inventory. Returns the number of scheduled targets."""
    groups, t = active_groups(db), now()
    want: dict[tuple[str, int], tuple[int, int]] = {}
    for i, g, own in db.execute(select(NetworkDevice.id, NetworkDevice.group_id, NetworkDevice.poll_interval_seconds).where(
            NetworkDevice.group_id.in_(groups), NetworkDevice.polling_enabled, NetworkDevice.access_method != "none")):
        want["device", i] = (g, own or groups[g].poll_interval_seconds)
    for i, g, every in db.execute(select(ServiceCheck.id, ServiceCheck.group_id, ServiceCheck.interval_seconds).where(
            ServiceCheck.group_id.in_(groups), ServiceCheck.enabled)):
        want["check", i] = (g, every)
    have = {(j.target_type, j.target_id): j for j in db.scalars(select(CollectionJob))}
    for key, j in have.items():
        if key not in want:
            if j.next_run_at is not None or not j.lease_until or j.lease_until < t:
                db.delete(j) if not j.lease_until or j.lease_until < t else setattr(j, "next_run_at", None)
            continue
        g, every = want[key]
        if j.interval_seconds != every or j.group_id != g or j.next_run_at is None:
            j.interval_seconds, j.group_id = every, g
            j.next_run_at = min(j.next_run_at or t, t + timedelta(seconds=every))
    for key, (g, every) in want.items():
        if key not in have:  # spread the first runs, so that a large import does not start everything in one second
            first = t + timedelta(seconds=random.uniform(0, min(every, 10)) if len(want) > 20 else 0)  # noqa: S311
            db.execute(insert(CollectionJob).values(target_type=key[0], target_id=key[1], group_id=g, interval_seconds=every, next_run_at=first, lease_owner="", last_error="",
                                                    runs=0, consecutive_failures=0).on_conflict_do_nothing())
    db.commit()
    return len(want)


def _lease(j: CollectionJob, who: str) -> Job:
    t = now()
    j.lease_owner, j.lease_until, j.started_at = who, t + LEASE, t
    return Job(j.target_type, j.target_id, j.group_id, j.runs)


def claim_due(db: Session, who: str, limit: int, skip_groups: set[int] | None = None) -> list[Job]:
    """Takes targets whose time has come, the longest waiting first."""
    t = now()
    q = (select(CollectionJob).where(CollectionJob.next_run_at <= t, or_(CollectionJob.lease_until.is_(None), CollectionJob.lease_until < t))
         .order_by(CollectionJob.next_run_at).limit(limit).with_for_update(skip_locked=True))
    if skip_groups:
        q = q.where(CollectionJob.group_id.not_in(skip_groups))
    jobs = [_lease(j, who) for j in db.scalars(q)]
    db.commit()
    return jobs


def claim(db: Session, target_type: str, target_id: int, group_id: int, who: str) -> Job | None:
    """Takes one target now, on request. None if it is being collected at this moment."""
    db.execute(insert(CollectionJob).values(target_type=target_type, target_id=target_id, group_id=group_id, interval_seconds=3600, next_run_at=None, lease_owner="", last_error="",
                                            runs=0, consecutive_failures=0).on_conflict_do_nothing())
    j = db.scalar(select(CollectionJob).where(CollectionJob.target_type == target_type, CollectionJob.target_id == target_id,
                                              or_(CollectionJob.lease_until.is_(None), CollectionJob.lease_until < now())).with_for_update(skip_locked=True))
    job = _lease(j, who) if j else None
    db.commit()
    return job


def finish(db: Session, job: Job, who: str, ok: bool, error: str = "", backoff: bool = False) -> None:
    """Returns the lease and plans the next run. Runs that were missed are skipped, not repeated.

    backoff: the device refused the login. The next tries come later and later, so that its account is not locked.
    """
    j = db.scalar(select(CollectionJob).where(CollectionJob.target_type == job.target_type, CollectionJob.target_id == job.target_id, CollectionJob.lease_owner == who)
                  .with_for_update())
    if not j:
        return  # the target was deleted, or the lease ran out and somebody else has it
    t = now()
    j.lease_owner, j.lease_until, j.finished_at, j.runs = "", None, t, j.runs + 1
    j.duration_ms = int((t - j.started_at).total_seconds() * 1000) if j.started_at else None
    j.last_error, j.consecutive_failures = error[:2000], 0 if ok else j.consecutive_failures + 1
    if ok:
        j.last_success_at = t
    if j.next_run_at is not None:
        wait = j.interval_seconds * (min(2 ** (j.consecutive_failures - 1), MAX_BACKOFF) if backoff and not ok else 1)
        j.next_run_at = max(t, (j.started_at or t) + timedelta(seconds=wait))
    db.commit()


def release(db: Session, role: str) -> int:
    """At the start of a worker: returns what an earlier worker left behind."""
    n = db.execute(update(CollectionJob).where(CollectionJob.lease_owner.startswith(role + ":")).values(lease_owner="", lease_until=None)).rowcount
    db.commit()
    return n


def forget(db: Session, target_type: str, target_id: int) -> None:
    db.execute(delete(CollectionJob).where(CollectionJob.target_type == target_type, CollectionJob.target_id == target_id))


def summary(db: Session, group_id: int | None = None) -> dict[str, Any]:
    """How well the schedule is kept."""
    t = now()
    cond = [CollectionJob.next_run_at.is_not(None)] + ([CollectionJob.group_id == group_id] if group_id else [])

    def n(*where) -> int:
        return db.scalar(select(func.count()).select_from(CollectionJob).where(*cond, *where)) or 0
    late = db.scalar(select(func.min(CollectionJob.next_run_at)).where(*cond, or_(CollectionJob.lease_until.is_(None), CollectionJob.lease_until < t)))
    return {"scheduled": n(), "running": n(CollectionJob.lease_until > t), "failing": n(CollectionJob.consecutive_failures > 0),
            "never_succeeded": n(CollectionJob.last_success_at.is_(None)), "behind_seconds": max(0, int((t - late).total_seconds())) if late else 0}
