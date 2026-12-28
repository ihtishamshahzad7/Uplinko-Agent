"""Stores a set of proposed records together. Used by the reviewed onboarding and by the agent."""
from typing import Annotated, Literal

from fastapi import HTTPException
from pydantic import Field, ValidationError
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..models import DeviceInterface, Group, IpAddress, Lan, Location, NetworkDevice, NetworkService, Tenant, User, Vlan
from ..schemas.api import Cidr, DeviceIn, In, InterfaceIn, LanIn, LocationIn, ServiceIn, VlanIn
from ..transmission.drafts import norm
from .audit import audit, row_dict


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


def room_for(db: Session, g: Group) -> int | None:
    """How many devices the account may still add; None = no limit."""
    account = db.get(Tenant, g.tenant_id) if g.tenant_id else None
    return account.max_devices - (db.scalar(select(func.count()).select_from(NetworkDevice).where(NetworkDevice.tenant_id == g.tenant_id)) or 0) if account else None


def save_profile(db: Session, user: User, g: Group, body: ProfileSaveIn, source: str, ref: str) -> dict[str, list[str]]:
    """Existing records stay as they are. The caller commits, so it is all or nothing."""
    group_id = g.id
    base = {"group_id": group_id, "owner_id": user.id, "source": source, "source_ref": ref[:300], "verification_state": "UNVERIFIED"}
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
    room = room_for(db, g)
    for x in body.devices:
        if room is not None and norm(x.name) not in devices:
            room -= 1
            if room < 0:
                raise HTTPException(409, "The limit of devices for this account is reached. Nothing was saved.")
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
    return done
