"""Small additions for the desktop client: what changed, all interfaces of a network, backup intelligence and reviewed onboarding."""
from datetime import timedelta
from typing import Annotated

from fastapi import APIRouter, HTTPException
from pydantic import Field
from sqlalchemy import func, or_, select

from ..ai_engine import ollama, profile
from ..auth.deps import DB, Asker, Engineer, Viewer, check_group, permissions
from ..core import aiqueue
from ..core.once import OnceRoute
from ..core.ratelimit import limiter
from ..core.redact import redact
from ..models import (
    Alert,
    AuditLog,
    DeviceInterface,
    IpAddress,
    MonitoringEvent,
    NetworkDevice,
    ReminderNotification,
    now,
)
from ..schemas.api import In
from ..services import configfile, records
from ..services.audit import audit, row_dict
from ..transmission import backup

router = APIRouter(route_class=OnceRoute)
OVERLAP = timedelta(seconds=20)  # a change that was being saved during the last call is reported again rather than missed


# ---------------------------------------------------------------- incremental sync
@router.get("/sync", tags=["sync"])
def sync(group_id: int, db: DB, user: Viewer, since: Annotated[int, Field(ge=0)] = 0, events_since: Annotated[int, Field(ge=0)] = 0) -> dict:
    """Positions in the change history and in the event history, and what happened after the given positions.
    With since=0 (first sync) or after a long pause the answer is reset=true: load everything once."""
    check_group(db, user, group_id)
    mine = or_(AuditLog.group_id == group_id, (AuditLog.group_id.is_(None)) & (AuditLog.tenant_id == user.tenant_id)) if user.tenant_id is not None else AuditLog.group_id == group_id
    top = db.scalar(select(func.max(AuditLog.id)).where(mine)) or 0
    top_event = db.scalar(select(func.max(MonitoringEvent.id)).where(MonitoringEvent.group_id == group_id)) or 0
    t = now()
    reset = since == 0 or since > top
    changes, events = [], []
    if not reset:
        rows = list(db.scalars(select(AuditLog).where(mine, or_(AuditLog.id > since, AuditLog.created_at > t - OVERLAP)).order_by(AuditLog.id.desc()).limit(501)))
        reset = len(rows) > 500
        changes = [] if reset else [{"id": a.id, "object_type": a.object_type, "object_id": a.object_id, "action": a.action, "by": a.username, "at": a.created_at} for a in reversed(rows)]
        events = [{"id": e.id, "target_type": e.target_type, "target_id": e.target_id, "target_name": e.target_name, "new_state": e.new_state, "at": e.created_at}
                  for e in db.scalars(select(MonitoringEvent).where(MonitoringEvent.group_id == group_id, MonitoringEvent.id > events_since).order_by(MonitoringEvent.id.desc()).limit(100))]
    return {"position": top, "event_position": top_event, "server_time": t, "reset": reset, "changes": changes, "events": events, "permissions": sorted(permissions(user)),
            "open_alerts": db.scalar(select(func.count()).select_from(Alert).where(Alert.group_id == group_id, Alert.recovered_at.is_(None))),
            "due_reminders": db.scalar(select(func.count()).select_from(ReminderNotification).where(ReminderNotification.group_id == group_id, ReminderNotification.seen_at.is_(None)))}


@router.get("/interfaces", tags=["devices"])
def interfaces(group_id: int, db: DB, user: Viewer) -> list[dict]:
    """Every known interface of a network, with its device and the age of the reading."""
    check_group(db, user, group_id)
    dev = {d.id: d for d in db.scalars(select(NetworkDevice).where(NetworkDevice.group_id == group_id))}
    addr: dict[tuple[int, str], list[str]] = {}
    for did, name, a in db.execute(select(IpAddress.device_id, IpAddress.interface_name, IpAddress.address).where(IpAddress.group_id == group_id)):
        addr.setdefault((did, name), []).append(a)
    skip = {"counters", "sample_counters", "custom", "tenant_id", "owner_id"}
    return [{**{k: v for k, v in row_dict(i).items() if k not in skip}, "device": dev[i.device_id].name, "device_status": dev[i.device_id].status,
             "addresses": addr.get((i.device_id, i.name), [])}
            for i in db.scalars(select(DeviceInterface).where(DeviceInterface.group_id == group_id).order_by(DeviceInterface.device_id, DeviceInterface.name).limit(5000))]


@router.get("/backup-intelligence", tags=["topology"])
def backup_intelligence(group_id: int, db: DB, user: Viewer, transmission_id: int | None = None) -> list[dict]:
    check_group(db, user, group_id)
    return backup.group(db, group_id, transmission_id)


# ---------------------------------------------------------------- onboarding
class ProposeIn(In):
    text: str = Field(min_length=3, max_length=500_000)


@router.post("/onboarding/propose", tags=["onboarding"])
def propose(group_id: int, body: ProposeIn, db: DB, user: Asker) -> dict:
    """Read a description or a configuration file into proposed records. Stores nothing and contacts no device."""
    g = check_group(db, user, group_id)
    limiter.hit(f"ai:{user.id}", 30, 300)
    text = redact(body.text)
    db.commit()  # no database connection is held while waiting
    try:
        if configfile.read(text):  # read by rules, so there is no need to wait for the model
            return profile.propose(db, g, text)
        with aiqueue.model.turn(user.id):
            return profile.propose(db, g, text)
    except ollama.AIError as e:
        raise HTTPException(503, str(e)) from None


@router.post("/onboarding/save", status_code=201, tags=["onboarding"])
def save(group_id: int, body: records.ProfileSaveIn, db: DB, user: Engineer) -> dict:
    """Store reviewed records together: all of them or none. Records that already exist are left as they are; new interfaces are added
    to an existing device. New devices are stored without access method and without monitoring, so the server does not contact them."""
    g = check_group(db, user, group_id)
    done = records.save_profile(db, user, g, body, "onboarding", f"Onboarding: {body.source}" if body.source else f"Onboarding by {user.username}")
    if not done["created"] and not done["kept"]:
        raise HTTPException(422, "Nothing was selected")
    audit(db, user, "onboarding_saved", group_id=group_id, source_text=body.source, created=len(done["created"]), kept=len(done["kept"]))
    db.commit()
    return done
