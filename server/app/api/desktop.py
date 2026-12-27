"""Small additions for the desktop client: what changed, all interfaces of a network, backup intelligence and reviewed onboarding."""
from datetime import timedelta
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException
from pydantic import Field, ValidationError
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
    Lan,
    Location,
    MonitoringEvent,
    NetworkDevice,
    NetworkService,
    ReminderNotification,
    Tenant,
    Vlan,
    now,
)
from ..schemas.api import Cidr, DeviceIn, In, InterfaceIn, LanIn, LocationIn, ServiceIn, VlanIn
from ..services import configfile
from ..services.audit import audit, row_dict
from ..transmission import backup
from ..transmission.drafts import norm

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


class NewDevice(In):
    name: Annotated[str, Field(min_length=1, max_length=120)]
    vendor: Literal["mikrotik", "cisco_ios", "cisco_xe", "cisco_nxos", "huawei_vrp", "huawei_olt", "vsol_olt", "other"] = "other"
    device_type: Literal["router", "switch", "olt", "other"] = "other"
    site: str = Field("", max_length=120)
    mgmt_address: str = Field("", max_length=64)
    interfaces: list[InterfaceIn] = Field(default=[], max_length=300)


class NewLan(In):
    cidr: Annotated[Cidr, Field(min_length=3)]
    name: str = Field("", max_length=120)
    site: str = Field("", max_length=120)


class NewService(In):
    name: Annotated[str, Field(min_length=1, max_length=160)]
    type: str = Field("", max_length=60)
    address: str = Field("", max_length=255)
    port: str = Field("", max_length=60)


class ProfileSaveIn(In):
    source: str = Field("", max_length=200)
    sites: list[LocationIn] = Field(default=[], max_length=100)
    devices: list[NewDevice] = Field(default=[], max_length=200)
    lans: list[NewLan] = Field(default=[], max_length=300)
    vlans: list[VlanIn] = Field(default=[], max_length=500)
    services: list[NewService] = Field(default=[], max_length=200)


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
def save(group_id: int, body: ProfileSaveIn, db: DB, user: Engineer) -> dict:
    """Store reviewed records together: all of them or none. Records that already exist are left as they are; new interfaces are added
    to an existing device. New devices are stored without access method and without monitoring, so the server does not contact them."""
    g = check_group(db, user, group_id)
    ref = f"Onboarding: {body.source}" if body.source else f"Onboarding by {user.username}"
    base = {"group_id": group_id, "owner_id": user.id, "source": "onboarding", "source_ref": ref[:300], "verification_state": "UNVERIFIED"}
    done: dict[str, list[str]] = {"created": [], "kept": []}

    def add(model, kind: str, name: str, exists, /, **values):
        if exists is not None:
            done["kept"].append(f"{kind} {name}")
            return exists
        o = model(**base, **values)
        db.add(o)
        db.flush()
        audit(db, user, "create", o, after=row_dict(o))
        done["created"].append(f"{kind} {name}")
        return o
    sites = {norm(x.name): x for x in db.scalars(select(Location).where(Location.group_id == group_id))}
    for s in body.sites:
        sites[norm(s.name)] = add(Location, "site", s.name, sites.get(norm(s.name)), name=s.name, address=s.address, custom=s.custom)

    def site(name: str) -> int | None:
        if not name.strip():
            return None
        if norm(name) not in sites:
            sites[norm(name)] = add(Location, "site", name.strip(), None, **LocationIn(name=name).model_dump())
        return sites[norm(name)].id
    devices = {norm(x.name): x for x in db.scalars(select(NetworkDevice).where(NetworkDevice.group_id == group_id))}
    account = db.get(Tenant, g.tenant_id) if g.tenant_id else None
    room = account.max_devices - (db.scalar(select(func.count()).select_from(NetworkDevice).where(NetworkDevice.tenant_id == g.tenant_id)) or 0) if account else None
    for x in body.devices:
        if room is not None and norm(x.name) not in devices:
            room -= 1
            if room < 0:
                raise HTTPException(409, f"The limit of {account.max_devices} devices for this account is reached. Nothing was saved.")
        try:
            v = DeviceIn(name=x.name, vendor=x.vendor, device_type=x.device_type, mgmt_address=x.mgmt_address or None, location_id=site(x.site))
        except ValidationError as e:
            raise HTTPException(422, f"{x.name}: " + "; ".join(str(i["msg"]).replace("Value error, ", "") for i in e.errors()) + ". Nothing was saved.") from None
        d = devices[norm(x.name)] = add(NetworkDevice, "device", x.name, devices.get(norm(x.name)), **v.model_dump(), status_evidence="Never checked")
        have = {n.lower() for n in db.scalars(select(DeviceInterface.name).where(DeviceInterface.device_id == d.id))}
        for i in x.interfaces:
            if i.name.lower() in have:
                done["kept"].append(f"interface {i.name} of {d.name}")
                continue
            have.add(i.name.lower())
            add(DeviceInterface, "interface", f"{i.name} of {d.name}", None, device_id=d.id, name=i.name, description=i.description, vlans=sorted(set(i.vlans)))
            db.add_all(IpAddress(**base, device_id=d.id, interface_name=i.name, address=a) for a in dict.fromkeys(i.addresses) if a)
    lans = {x.cidr: x for x in db.scalars(select(Lan).where(Lan.group_id == group_id))}
    for x in body.lans:
        lans[x.cidr] = add(Lan, "LAN", x.cidr, lans.get(x.cidr), **LanIn(cidr=x.cidr, name=x.name, location_id=site(x.site)).model_dump())
    vlans = {x.vid: x for x in db.scalars(select(Vlan).where(Vlan.group_id == group_id, Vlan.device_id.is_(None)))}
    for x in body.vlans:
        vlans[x.vid] = add(Vlan, "VLAN", str(x.vid), vlans.get(x.vid), **x.model_dump())
    services = {norm(x.name): x for x in db.scalars(select(NetworkService).where(NetworkService.group_id == group_id))}
    for x in body.services:
        services[norm(x.name)] = add(NetworkService, "service", x.name, services.get(norm(x.name)),
                                     **ServiceIn(name=x.name, kind=x.type, address=x.address, port=x.port).model_dump())
    if not done["created"] and not done["kept"]:
        raise HTTPException(422, "Nothing was selected")
    audit(db, user, "onboarding_saved", group_id=group_id, source_text=body.source, created=len(done["created"]), kept=len(done["kept"]))
    db.commit()
    return done
