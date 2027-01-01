"""Client accounts. Only administrators reach these routes; a client sees its own account through /workspace."""
import secrets

from fastapi import APIRouter, HTTPException
from sqlalchemy import delete, func, select

from ..auth.deps import DB, Admin
from ..auth.security import hash_password
from ..core.net import overlaps
from ..models import (
    Alert,
    AuditLog,
    Client,
    Document,
    Group,
    Incident,
    NetworkDevice,
    Reminder,
    Role,
    Tenant,
    Transmission,
    User,
    UserSession,
)
from ..schemas.api import ConfirmIn, LoginNameIn, NetworksIn, NewTenantIn, StatusIn, TenantIn
from ..services.audit import audit, diff, row_dict
from .auth import me_dict
from .crud import flush

router = APIRouter(tags=["client accounts"])


def new_password() -> str:
    alphabet = "abcdefghjkmnpqrstuvwxyzABCDEFGHJKLMNPQRSTUVWXYZ23456789"
    return "-".join("".join(secrets.choice(alphabet) for _ in range(5)) for _ in range(4))


def get(db, tid: int) -> Tenant:
    t = db.get(Tenant, tid)
    if not t:
        raise HTTPException(404, "Client account not found")
    return t


def login_row(u: User) -> dict:
    return {k: v for k, v in me_dict(u).items() if k in ("id", "username", "full_name", "is_active", "must_change_password", "last_login_at", "two_factor")}


def end_sessions(db, tid: int) -> None:
    db.execute(delete(UserSession).where(UserSession.user_id.in_(select(User.id).where(User.tenant_id == tid))))


@router.get("/tenants")
def tenants(db: DB, user: Admin) -> list[dict]:
    def counts(m, *where):
        return dict(db.execute(select(m.tenant_id, func.count()).where(m.tenant_id.is_not(None), *where).group_by(m.tenant_id)).all())
    dev, cli, al = counts(NetworkDevice), counts(Client), counts(Alert, Alert.recovered_at.is_(None))
    logins: dict[int, list] = {}
    for u in db.scalars(select(User).where(User.tenant_id.is_not(None)).order_by(User.id)):
        logins.setdefault(u.tenant_id, []).append(login_row(u))
    waiting: dict[int, int] = {}
    for g in db.scalars(select(Group).where(Group.tenant_id.is_not(None))):
        waiting[g.tenant_id] = waiting.get(g.tenant_id, 0) + len(g.requested_networks)
    return [{**row_dict(t), "devices": dev.get(t.id, 0), "clients": cli.get(t.id, 0), "open_alerts": al.get(t.id, 0), "waiting_networks": waiting.get(t.id, 0),
             "logins": logins.get(t.id, [])} for t in db.scalars(select(Tenant).order_by(Tenant.name))]


@router.post("/tenants", status_code=201)
def create(body: NewTenantIn, db: DB, user: Admin) -> dict:
    """Creates the account, its sign-in and a first network. A generated password is returned once and never stored readable."""
    data = body.model_dump(exclude={"username", "password"})
    t = Tenant(**data)
    db.add(t)
    flush(db, "client account")
    pw = add_login(db, t, body.username, body.contact_name, body.password)
    db.add(Group(tenant_id=t.id, name="Main network", description=f"First network of {t.name}"))
    flush(db, "network")
    audit(db, user, "create", t, tenant_id=t.id, after=row_dict(t), username_set=body.username)
    db.commit()
    return {"id": t.id, "username": body.username, "password": pw if not body.password else None}


def add_login(db, t: Tenant, username: str, full_name: str, password: str | None) -> str:
    pw = password or new_password()
    role = db.scalar(select(Role).where(Role.name == "client"))
    db.add(User(username=username, full_name=full_name[:120], password_hash=hash_password(pw), role=role, tenant_id=t.id, must_change_password=True, memberships=[]))
    flush(db, "username")
    return pw


@router.get("/tenants/{tid}")
def detail(tid: int, db: DB, user: Admin) -> dict:
    t = get(db, tid)

    def n(m, *w):
        return db.scalar(select(func.count()).select_from(m).where(m.tenant_id == tid, *w))
    return {**row_dict(t), "logins": [login_row(u) for u in db.scalars(select(User).where(User.tenant_id == tid).order_by(User.id))],
            "groups": [row_dict(g) for g in db.scalars(select(Group).where(Group.tenant_id == tid).order_by(Group.name))],
            "counts": {"customers": n(Client), "transmissions": n(Transmission), "devices": n(NetworkDevice), "open_alerts": n(Alert, Alert.recovered_at.is_(None)),
                       "incidents": n(Incident), "reminders": n(Reminder, Reminder.status.in_(("pending", "due"))), "documents": n(Document)},
            "storage_mb": round((db.scalar(select(func.sum(Document.size)).where(Document.tenant_id == tid)) or 0) / 1048576, 1)}


@router.get("/tenants/{tid}/activity")
def activity(tid: int, db: DB, user: Admin, before_id: int | None = None, limit: int = 100) -> list[dict]:
    get(db, tid)
    q = select(AuditLog).where(AuditLog.tenant_id == tid).order_by(AuditLog.id.desc()).limit(min(max(limit, 1), 500))
    if before_id:
        q = q.where(AuditLog.id < before_id)
    return [row_dict(a) for a in db.scalars(q)]


@router.put("/tenants/{tid}")
def update(tid: int, body: TenantIn, db: DB, user: Admin) -> dict:
    t = get(db, tid)
    before = row_dict(t)
    for k, v in body.model_dump().items():
        setattr(t, k, v)
    flush(db, "client account")
    audit(db, user, "update", t, tenant_id=t.id, changes=diff(before, row_dict(t)))
    db.commit()
    return row_dict(t)


@router.post("/tenants/{tid}/status")
def set_status(tid: int, body: StatusIn, db: DB, user: Admin) -> dict:
    t = get(db, tid)
    old, t.status, t.status_reason = t.status, body.status, body.reason if body.status != "active" else ""
    if body.status != "active":
        end_sessions(db, tid)  # takes effect at once, also for open browsers
    audit(db, user, "account_status", t, tenant_id=t.id, old=old, new=body.status, reason=body.reason)
    db.commit()
    return row_dict(t)


@router.post("/tenants/{tid}/logins", status_code=201)
def create_login(tid: int, body: LoginNameIn, db: DB, user: Admin) -> dict:
    t = get(db, tid)
    pw = add_login(db, t, body.username, body.full_name, body.password)
    audit(db, user, "login_created", t, tenant_id=t.id, username_set=body.username)
    db.commit()
    return {"username": body.username, "password": None if body.password else pw}


def tenant_login(db, tid: int, uid: int) -> User:
    u = db.get(User, uid)
    if not u or u.tenant_id != tid:
        raise HTTPException(404, "Sign-in not found")
    return u


@router.post("/tenants/{tid}/logins/{uid}/reset-password")
def reset_password(tid: int, uid: int, db: DB, user: Admin) -> dict:
    t, u, pw = get(db, tid), tenant_login(db, tid, uid), new_password()
    u.password_hash, u.must_change_password = hash_password(pw), True
    db.execute(delete(UserSession).where(UserSession.user_id == uid))
    audit(db, user, "password_reset", t, tenant_id=t.id, username_set=u.username)
    db.commit()
    return {"username": u.username, "password": pw}


@router.post("/tenants/{tid}/logins/{uid}/active")
def login_active(tid: int, uid: int, active: bool, db: DB, user: Admin) -> dict:
    t, u = get(db, tid), tenant_login(db, tid, uid)
    u.is_active = active
    if not active:
        db.execute(delete(UserSession).where(UserSession.user_id == uid))
    audit(db, user, "login_enabled" if active else "login_disabled", t, tenant_id=t.id, username_set=u.username)
    db.commit()
    return login_row(u)


@router.put("/tenants/{tid}/groups/{gid}/networks")
def approve_networks(tid: int, gid: int, body: NetworksIn, db: DB, user: Admin, allow_overlap: bool = False) -> dict:
    """Sets the networks the server may contact for this group. All clients share one routing table, so overlaps need a decision."""
    g = db.get(Group, gid)
    if not g or g.tenant_id != tid:
        raise HTTPException(404, "Network not found")
    from ..schemas.api import GroupIn
    try:
        GroupIn(name=g.name, authorized_networks=body.networks, telnet_networks=body.telnet_networks)
    except ValueError as e:
        raise HTTPException(422, str(e.errors()[0]["msg"]).replace("Value error, ", "")) from None
    clashes = [f"{a} overlaps {b} of {o.name}" for o in db.scalars(select(Group).where(Group.id != gid, Group.tenant_id.is_distinct_from(tid)))
               for a, b in overlaps(body.networks, o.authorized_networks)]
    if clashes and not allow_overlap:
        raise HTTPException(409, "Another account already uses this range: " + "; ".join(clashes[:5]) + ". The server cannot tell their devices apart.")
    before, g.authorized_networks, g.requested_networks = g.authorized_networks, body.networks, []
    if body.telnet_networks is not None:
        g.telnet_networks = body.telnet_networks
    audit(db, user, "networks_approved", g, group_id=g.id, old=before, new=body.networks, telnet=g.telnet_networks, overlap_accepted=clashes)
    db.commit()
    return row_dict(g)


@router.post("/tenants/{tid}/delete", status_code=204)
def remove(tid: int, body: ConfirmIn, db: DB, user: Admin) -> None:
    """Deletes the account with all its records. It must be disabled first, and its name typed."""
    t = get(db, tid)
    if t.status != "disabled":
        raise HTTPException(409, "Disable the account first")
    if body.name.strip() != t.name:
        raise HTTPException(422, "The name does not match")
    audit(db, user, "account_deleted", t, tenant_id=t.id, name=t.name)
    db.flush()
    db.execute(delete(Transmission).where(Transmission.tenant_id == tid))
    db.execute(delete(Group).where(Group.tenant_id == tid))
    db.execute(delete(User).where(User.tenant_id == tid))
    db.execute(delete(Tenant).where(Tenant.id == tid))
    db.commit()
