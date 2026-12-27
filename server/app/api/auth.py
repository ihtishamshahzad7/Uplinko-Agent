from datetime import timedelta
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from sqlalchemy import delete, select

from ..auth.deps import COOKIE, DB, Admin, permissions, session_user
from ..auth.security import hash_password, hash_token, new_token, verify_password
from ..core import runtime
from ..core.config import get_settings
from ..core.ratelimit import limiter
from ..database.session import set_scope, system_session
from ..models import Group, GroupMembership, Role, Tenant, User, UserSession, now
from ..schemas.api import LoginIn, PasswordIn, UserIn
from ..services.audit import audit
from .crud import flush

router = APIRouter(tags=["auth"])


def me_dict(u: User) -> dict:
    return {"id": u.id, "username": u.username, "full_name": u.full_name, "role": u.role.name, "is_active": u.is_active,
            "must_change_password": u.must_change_password, "permissions": sorted(permissions(u)), "group_ids": [m.group_id for m in u.memberships],
            "tenant_id": u.tenant_id, "tenant": u.tenant.name if u.tenant_id and u.tenant else None,
            "last_login_at": u.last_login_at}


def tenant_status(tid: int) -> tuple[str, str]:
    with system_session() as sdb:
        t = sdb.get(Tenant, tid)
        return (t.status, t.status_reason) if t else ("disabled", "")


def client_ip(request: Request) -> str:
    return request.headers.get("x-real-ip") or (request.client.host if request.client else "")


@router.post("/auth/login")
def login(body: LoginIn, request: Request, response: Response, db: DB) -> dict:
    if request.headers.get("x-requested-with") != "uplinko":
        raise HTTPException(403, "Missing request header")
    ip, s = client_ip(request), get_settings()
    limiter.hit(f"ip:{ip}", 30, 300)
    key = f"user:{body.username.lower()}:{ip}"
    limiter.hit(key, 8, 300)
    limiter.hit(f"user:{body.username.lower()}", 60, 900)  # the same name tried from many addresses
    u = db.scalar(select(User).where(User.username == body.username))
    if not verify_password(u.password_hash if u else None, body.password) or not u or not u.is_active:
        audit(db, None, "login_failed", ip=ip, username_tried=body.username)
        db.commit()
        raise HTTPException(401, "Wrong username or password")
    if u.tenant_id is not None:
        status, reason = tenant_status(u.tenant_id)
        if status != "active":  # only told to someone who knows the password
            audit(db, u, "login_refused", ip=ip, status=status)
            db.commit()
            raise HTTPException(403, f"This account is {status}." + (f" Reason: {reason.rstrip('.')}." if reason else "") + " Contact the administrator.")
    limiter.clear(key)
    token, digest = new_token()
    hours = runtime.system(db)["session_hours"]
    u.last_login_at = now()
    db.add(UserSession(user_id=u.id, token_hash=digest, client_ip=ip, expires_at=now() + timedelta(hours=hours)))
    audit(db, u, "login", ip=ip)
    set_scope(db, [], False, u.tenant_id)
    response.set_cookie(COOKIE, token, max_age=hours * 3600, httponly=True, secure=s.cookie_secure, samesite="strict", path="/api")
    return me_dict(u)


SessionUser = Annotated[User, Depends(session_user)]


@router.get("/auth/me")
def me(user: SessionUser) -> dict:
    return me_dict(user)


@router.post("/auth/logout", status_code=204)
def logout(request: Request, response: Response, db: DB, user: SessionUser) -> None:
    db.execute(delete(UserSession).where(UserSession.token_hash == hash_token(request.cookies.get(COOKIE, ""))))
    db.commit()
    response.delete_cookie(COOKIE, path="/api")


@router.post("/auth/password", status_code=204)
def change_password(body: PasswordIn, request: Request, db: DB, user: SessionUser) -> None:
    limiter.hit(f"pw:{user.id}", 8, 300)
    if not verify_password(user.password_hash, body.current):
        raise HTTPException(422, "The current password is wrong")
    if body.new == body.current:
        raise HTTPException(422, "Choose a different password")
    user.password_hash, user.must_change_password = hash_password(body.new), False
    keep = hash_token(request.cookies.get(COOKIE, ""))
    db.execute(delete(UserSession).where(UserSession.user_id == user.id, UserSession.token_hash != keep))
    audit(db, user, "password_change")
    db.commit()


@router.get("/users")
def users(db: DB, user: Admin) -> list[dict]:
    return [me_dict(u) for u in db.scalars(select(User).where(User.tenant_id.is_(None)).order_by(User.username))]


def _apply(db, u: User, body: UserIn) -> None:
    u.username, u.full_name, u.is_active = body.username, body.full_name, body.is_active
    u.role = db.scalar(select(Role).where(Role.name == body.role))
    found = set(db.scalars(select(Group.id).where(Group.id.in_(body.group_ids))))
    if found != set(body.group_ids):
        raise HTTPException(422, "Unknown group")
    have = {m.group_id for m in u.memberships}
    u.memberships = [m for m in u.memberships if m.group_id in found] + [GroupMembership(group_id=g) for g in found - have]
    if body.password:
        u.password_hash, u.must_change_password = hash_password(body.password), True


@router.post("/users", status_code=201)
def create_user(body: UserIn, db: DB, user: Admin) -> dict:
    if not body.password:
        raise HTTPException(422, "Set a temporary password")
    u = User(memberships=[])
    with db.no_autoflush:
        _apply(db, u, body)
    db.add(u)
    flush(db, "user")
    db.refresh(u, ["role"])
    audit(db, user, "create", u, username_set=u.username, role=body.role, groups=body.group_ids)
    db.commit()
    return me_dict(u)


@router.put("/users/{uid}")
def update_user(uid: int, body: UserIn, db: DB, user: Admin) -> dict:
    u = db.get(User, uid)
    if not u or u.tenant_id is not None:  # client accounts are managed on their own page
        raise HTTPException(404, "User not found")
    if u.id == user.id and (body.role != "admin" or not body.is_active):
        raise HTTPException(409, "You cannot remove your own administrator access")
    with db.no_autoflush:
        _apply(db, u, body)
    flush(db, "user")
    if body.password or not body.is_active:
        db.execute(delete(UserSession).where(UserSession.user_id == u.id))
    audit(db, user, "update", u, role=body.role, groups=body.group_ids, active=body.is_active, password_reset=bool(body.password))
    db.commit()
    return me_dict(u)
