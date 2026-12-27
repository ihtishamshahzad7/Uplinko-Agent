from fastapi import APIRouter, HTTPException
from sqlalchemy import func, select

from ..auth.deps import DB, Admin, Engineer, GroupManager, Viewer, check_group, fresh, owned
from ..connectors.base import ConnectorError
from ..core.crypto import encrypt
from ..core.once import OnceRoute
from ..core.ratelimit import limiter
from ..database.session import system_session
from ..discovery.collector import collect_now, discovered_neighbors
from ..models import (
    AuditLog,
    Client,
    DeviceCredential,
    DeviceInterface,
    Document,
    Group,
    Incident,
    IpAddress,
    IpPrefix,
    Lan,
    Location,
    NetworkDevice,
    Note,
    Organization,
    Secret,
    ServiceCheck,
    Tenant,
    Transmission,
    User,
    Vlan,
    WireguardPeer,
    WireguardSite,
    now,
)
from ..monitoring import scheduler
from ..monitoring.worker import apply_device_state
from ..schemas.api import ClientIn, CredentialIn, DeviceIn, GroupIn, LanIn, LocationIn, OrganizationIn, PeerIn, SiteIn
from ..services.audit import audit, diff, row_dict
from ..transmission.service import verify_group
from ..wireguard import status as wg
from .crud import crud, flush

router = APIRouter(route_class=OnceRoute)


# ---------------------------------------------------------------- groups
@router.get("/groups", tags=["groups"])
def groups(db: DB, user: Viewer) -> list[dict]:
    def counts(m):
        return dict(db.execute(select(m.group_id, func.count()).group_by(m.group_id)).all())
    c, d, t = counts(Client), counts(NetworkDevice), counts(Transmission)
    gs = list(db.scalars(select(Group).order_by(Group.name)))
    names: dict[int, str] = {}
    if user.tenant_id is None and any(g.tenant_id for g in gs):  # staff see whose network it is, and nothing else of the account
        with system_session() as sdb:
            names = dict(sdb.execute(select(Tenant.id, Tenant.name).where(Tenant.id.in_({g.tenant_id for g in gs if g.tenant_id}))).all())
    return [{**row_dict(g), "tenant": names.get(g.tenant_id), "clients": c.get(g.id, 0), "devices": d.get(g.id, 0), "transmissions": t.get(g.id, 0)} for g in gs]


def _client_edit(g: Group, body: GroupIn, user: User) -> dict:
    """A client may name its networks, but what the server contacts is only requested."""
    data = body.model_dump()
    if data["telnet_networks"] is None or user.tenant_id is not None:
        data.pop("telnet_networks")
    if user.tenant_id is not None:
        wanted = data.pop("authorized_networks")
        data["requested_networks"] = [n for n in wanted if n not in (g.authorized_networks or [])]
    return data


@router.post("/groups", status_code=201, tags=["groups"])
def create_group(body: GroupIn, db: DB, user: GroupManager) -> dict:
    if user.tenant_id is not None and len(user.visible_groups) >= 100:
        raise HTTPException(409, "An account can have at most 100 networks")
    g = Group(tenant_id=user.tenant_id, authorized_networks=[])
    for k, v in _client_edit(g, body, user).items():
        setattr(g, k, v)
    db.add(g)
    flush(db, "group")
    audit(db, user, "create", g, group_id=g.id, after=row_dict(g))
    db.commit()
    return row_dict(g)


@router.put("/groups/{gid}", tags=["groups"])
def update_group(gid: int, body: GroupIn, db: DB, user: GroupManager) -> dict:
    g = check_group(db, user, gid)
    fresh(db, user, g)
    before = row_dict(g)
    for k, v in _client_edit(g, body, user).items():
        setattr(g, k, v)
    flush(db, "group")
    audit(db, user, "update", g, group_id=g.id, changes=diff(before, row_dict(g)))
    db.commit()
    return row_dict(g)


@router.delete("/groups/{gid}", status_code=204, tags=["groups"])
def delete_group(gid: int, db: DB, user: GroupManager) -> None:
    g = check_group(db, user, gid)
    for m in (Client, NetworkDevice, WireguardSite, ServiceCheck, Document, Incident, Secret, Note):
        if db.scalar(select(func.count()).select_from(m).where(m.group_id == gid)):
            raise HTTPException(409, "Remove its customers, devices, sites, service checks, notes, documents, incidents and secrets first")
    audit(db, user, "delete", g, group_id=gid, before=row_dict(g))
    db.delete(g)
    db.commit()


# ---------------------------------------------------------------- simple records
def _peer_hook(db, user, peer, data):
    site = owned(db, user, WireguardSite, data["site_id"], peer.group_id)
    if wg.conflicts(site, data["allowed_ips"], data["tunnel_address"], peer.id):
        raise HTTPException(409, "AllowedIPs or tunnel address overlap with another peer on this interface")


# These literal paths must be registered before the generic /{id} routes.
router.include_router(crud("/locations", Location, LocationIn, "location"))
router.include_router(crud("/organizations", Organization, OrganizationIn, "organization"))
router.include_router(crud("/clients", Client, ClientIn, "client"))
router.include_router(crud("/lans", Lan, LanIn, "LAN", order="cidr"))
router.include_router(crud("/wireguard/sites", WireguardSite, SiteIn, "WireGuard site"))
router.include_router(crud("/wireguard/peers", WireguardPeer, PeerIn, "WireGuard peer", hook=_peer_hook))


@router.get("/vlans", tags=["vlans"])
def vlans(group_id: int, db: DB, user: Viewer) -> list[dict]:
    check_group(db, user, group_id)
    names = dict(db.execute(select(NetworkDevice.id, NetworkDevice.name).where(NetworkDevice.group_id == group_id)).all())
    out: dict[int, dict] = {}
    for v in db.scalars(select(Vlan).where(Vlan.group_id == group_id).order_by(Vlan.vid)):
        e = out.setdefault(v.vid, {"vid": v.vid, "name": "", "devices": [], "recorded": False})
        e["name"] = e["name"] or v.name
        e["custom"] = v.custom if not v.device_id else e.get("custom", {})
        if v.device_id:
            e["devices"].append(names.get(v.device_id))
        else:
            e["recorded"] = True
    return list(out.values())


# ---------------------------------------------------------------- devices
def device_dict(db, d: NetworkDevice, has_cred: bool | None = None) -> dict:
    if has_cred is None:
        has_cred = db.scalar(select(DeviceCredential.id).where(DeviceCredential.device_id == d.id)) is not None
    return {**row_dict(d), "has_credential": has_cred}


@router.get("/devices", tags=["devices"])
def devices(group_id: int, db: DB, user: Viewer) -> list[dict]:
    check_group(db, user, group_id)
    creds = set(db.scalars(select(DeviceCredential.device_id).where(DeviceCredential.group_id == group_id)))
    return [device_dict(db, d, d.id in creds)
            for d in db.scalars(select(NetworkDevice).where(NetworkDevice.group_id == group_id).order_by(NetworkDevice.name))]


@router.get("/devices/discovered", tags=["devices"])
def discovered(group_id: int, db: DB, user: Viewer) -> list[dict]:
    check_group(db, user, group_id)
    return discovered_neighbors(db, group_id)


@router.post("/devices", status_code=201, tags=["devices"])
def create_device(group_id: int, body: DeviceIn, db: DB, user: Engineer) -> dict:
    check_group(db, user, group_id)
    data = body.model_dump()
    for f, m in (("location_id", Location), ("site_id", WireguardSite)):
        if data[f] is not None:
            owned(db, user, m, data[f], group_id)
    g = db.get(Group, group_id)
    account = db.get(Tenant, g.tenant_id) if g.tenant_id else None
    if account and db.scalar(select(func.count()).select_from(NetworkDevice).where(NetworkDevice.tenant_id == g.tenant_id)) >= account.max_devices:
        raise HTTPException(409, f"The limit of {account.max_devices} devices for this account is reached")
    d = NetworkDevice(group_id=group_id, owner_id=user.id, verification_state="UNVERIFIED", **data)
    db.add(d)
    flush(db, "device")
    audit(db, user, "create", d, after=row_dict(d))
    db.commit()
    return device_dict(db, d)


@router.get("/devices/{did}", tags=["devices"])
def device(did: int, db: DB, user: Viewer) -> dict:
    d = owned(db, user, NetworkDevice, did)

    def rows(m, order):
        return [row_dict(x) for x in db.scalars(select(m).where(m.device_id == did).order_by(order))]
    return {**device_dict(db, d), "interfaces": rows(DeviceInterface, DeviceInterface.name), "vlans": rows(Vlan, Vlan.vid),
            "addresses": rows(IpAddress, IpAddress.address), "routes": rows(IpPrefix, IpPrefix.prefix)}


@router.put("/devices/{did}", tags=["devices"])
def update_device(did: int, body: DeviceIn, db: DB, user: Engineer) -> dict:
    d = owned(db, user, NetworkDevice, did)
    fresh(db, user, d)
    before, data = row_dict(d), body.model_dump()
    for f, m in (("location_id", Location), ("site_id", WireguardSite)):
        if data[f] is not None:
            owned(db, user, m, data[f], d.group_id)
    moved = (data["mgmt_address"], data["access_method"], data["port"]) != (d.mgmt_address, d.access_method, d.port)
    for k, v in data.items():
        setattr(d, k, v)
    if d.telnet_approved_for and d.telnet_approved_for != d.mgmt_address:
        d.telnet_approved_for = d.telnet_approved_by = ""  # the approval was for the old address
    if moved:  # a different endpoint has a different key; never send the old credential to it
        d.host_fingerprint = ""
        if data["mgmt_address"] != before["mgmt_address"]:
            for c in db.scalars(select(DeviceCredential).where(DeviceCredential.device_id == did)):
                db.delete(c)
    flush(db, "device")
    audit(db, user, "update", d, changes=diff(before, row_dict(d)))
    db.commit()
    return device_dict(db, d)


@router.delete("/devices/{did}", status_code=204, tags=["devices"])
def delete_device(did: int, db: DB, user: Engineer) -> None:
    d = owned(db, user, NetworkDevice, did)
    fresh(db, user, d)
    audit(db, user, "delete", d, before=row_dict(d))
    scheduler.forget(db, "device", did)
    db.delete(d)
    flush(db, "device")
    db.commit()


@router.put("/devices/{did}/credential", status_code=204, tags=["devices"])
def set_credential(did: int, body: CredentialIn, db: DB, user: Engineer) -> None:
    d = owned(db, user, NetworkDevice, did)
    c = db.scalar(select(DeviceCredential).where(DeviceCredential.device_id == did))
    if not c:
        c = DeviceCredential(group_id=d.group_id, device_id=did, owner_id=user.id)
        db.add(c)
    if d.access_method == "snmpv3" and (len(body.secret) < 8 or 0 < len(body.privacy_secret) < 8):
        raise HTTPException(422, "SNMPv3 passwords need at least 8 characters")
    c.username, c.secret_enc, c.privacy_enc = body.username, encrypt(body.secret), encrypt(body.privacy_secret) if body.privacy_secret else ""
    db.flush()
    audit(db, user, "credential_set", d)
    db.commit()


@router.post("/devices/{did}/reset-fingerprint", status_code=204, tags=["devices"])
def reset_fingerprint(did: int, db: DB, user: Admin) -> None:
    d = owned(db, user, NetworkDevice, did)
    audit(db, user, "fingerprint_reset", d, old=d.host_fingerprint)
    d.host_fingerprint = ""
    db.commit()


@router.post("/devices/{did}/collect", tags=["devices"])
def collect(did: int, db: DB, user: Engineer) -> dict:
    """Read the device now (read-only) and store what it reports."""
    limiter.hit(f"collect:{did}", 6, 60)
    d = owned(db, user, NetworkDevice, did)
    who, group = scheduler.owner("web"), d.group_id
    job = scheduler.claim(db, "device", did, group, who)
    if not job:
        raise HTTPException(409, "This device is being read at this moment. Try again in a minute")
    ok, problem = False, "Interrupted"
    try:
        f = collect_now(db, d)
        ok, problem = True, ""
    except (ConnectorError, RuntimeError) as e:
        problem = str(e)
        d.status_evidence, d.status_checked_at = str(e), now()
        audit(db, user, "collect_failed", d, error=str(e))
        db.commit()
        raise HTTPException(502, str(e)) from None
    finally:
        scheduler.finish(db, job, who, ok, problem)
    ev = "Management access answered"
    apply_device_state(db, d, "HEALTHY", ev, True, False, None)
    verify_group(db, d.group_id)
    audit(db, user, "collect", d, interfaces=len(f.interfaces), vlans=len(f.vlans), neighbors=len(f.neighbors))
    db.commit()
    return {"identity": f.identity, "model": f.model, "os_version": f.os_version, "interfaces": len(f.interfaces), "vlans": len(f.vlans),
            "routes": len(f.routes), "neighbors": len(f.neighbors), "warnings": f.warnings}


# ---------------------------------------------------------------- change history
@router.get("/audit", tags=["audit"])
def audit_log(db: DB, user: Viewer, group_id: int | None = None, object_type: str | None = None, object_id: int | None = None,
              limit: int = 100) -> list[dict]:
    q = select(AuditLog).order_by(AuditLog.id.desc()).limit(min(max(limit, 1), 500))
    if group_id is not None:
        check_group(db, user, group_id)
        q = q.where(AuditLog.group_id == group_id)
    elif user.role.name != "admin":
        raise HTTPException(403, "Select a group")
    if object_type:
        q = q.where(AuditLog.object_type == object_type)
    if object_id is not None:
        q = q.where(AuditLog.object_id == object_id)
    return [row_dict(a) for a in db.scalars(q)]
