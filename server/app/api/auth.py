from datetime import timedelta
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from sqlalchemy import delete, select

from ..auth import twofactor
from ..auth.deps import COOKIE, DB, Admin, must_set_two_factor, permissions, session_user
from ..auth.security import hash_password, hash_token, new_token, verify_password
from ..core import runtime
from ..core.config import get_settings
from ..core.crypto import encrypt
from ..core.ratelimit import limiter
from ..database.session import set_scope, system_session
from ..models import Group, GroupMembership, Role, Tenant, User, UserSession, now
from ..schemas.api import CodeIn, LoginIn, PasswordCheckIn, PasswordIn, UserIn
from ..services.audit import audit
from .crud import flush

router = APIRouter(tags=["auth"])


def me_dict(u: User) -> dict:
    return {"id": u.id, "username": u.username, "full_name": u.full_name, "role": u.role.name, "is_active": u.is_active,
            "must_change_password": u.must_change_password, "permissions": sorted(permissions(u)), "group_ids": [m.group_id for m in u.memberships],
            "tenant_id": u.tenant_id, "tenant": u.tenant.name if u.tenant_id and u.tenant else None,
            "last_login_at": u.last_login_at, "two_factor": u.totp_on}


def own(db: DB, u: User) -> dict:
    return me_dict(u) | {"must_set_two_factor": must_set_two_factor(db, u), "recovery_codes_left": len(u.recovery) if u.totp_on else None}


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
    how = ""
    if u.totp_on:
        if not body.code.strip():  # the password was right; nothing is counted or recorded yet
            raise HTTPException(401, {"message": "Enter the code of your authenticator app", "second_factor": True})
        limiter.hit(f"code:{u.id}", 10, 900)
        if not (how := twofactor.accept(db, u, body.code)):
            audit(db, u, "second_factor_failed", ip=ip)
            db.commit()
            raise HTTPException(401, {"message": "The code is wrong or was already used. Wait for the next one, and check the clock of the phone.", "second_factor": True})
        limiter.clear(f"code:{u.id}")
    limiter.clear(key)
    token, digest = new_token()
    hours = runtime.system(db)["session_hours"]
    u.last_login_at = now()
    db.add(UserSession(user_id=u.id, token_hash=digest, client_ip=ip, client=program(request), last_seen_at=now(), expires_at=now() + timedelta(hours=hours)))
    audit(db, u, "login", ip=ip, **({"second_factor": how} if how else {}))
    set_scope(db, [], False, u.tenant_id)
    response.set_cookie(COOKIE, token, max_age=hours * 3600, httponly=True, secure=s.cookie_secure, samesite="strict", path="/api")
    return own(db, u)


SessionUser = Annotated[User, Depends(session_user)]


@router.get("/auth/me")
def me(db: DB, user: SessionUser) -> dict:
    return own(db, user)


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


def _confirm(db: DB, user: User, password: str) -> None:
    limiter.hit(f"pw:{user.id}", 8, 300)
    if not verify_password(user.password_hash, password):
        raise HTTPException(422, "The password is wrong")


def _others(db: DB, user: User, request: Request) -> None:
    db.execute(delete(UserSession).where(UserSession.user_id == user.id, UserSession.token_hash != hash_token(request.cookies.get(COOKIE, ""))))


# ---------------------------------------------------------------- second factor
@router.post("/auth/two-factor/setup")
def two_factor_setup(body: PasswordCheckIn, db: DB, user: SessionUser) -> dict:
    """A new key for the authenticator app. It is valid only after the first right code."""
    _confirm(db, user, body.password)
    if user.totp_on:
        raise HTTPException(409, "Two-factor sign-in is on already. Turn it off first to use another phone.")
    key = twofactor.new_key()
    user.totp_enc, user.totp_step = encrypt(key), 0
    db.commit()
    where = twofactor.address(key, user.username)
    return {"key": key, "qr": twofactor.picture(where)}


@router.post("/auth/two-factor/enable")
def two_factor_enable(body: CodeIn, request: Request, db: DB, user: SessionUser) -> dict:
    _confirm(db, user, body.password)
    if user.totp_on or not user.totp_enc:
        raise HTTPException(409, "Two-factor sign-in is on already" if user.totp_on else "Begin again")
    if not twofactor.accept(db, user, body.code, recovery=False):
        raise HTTPException(422, "The code is wrong. Check that the clock of the phone is set automatically, and try the next code.")
    codes, user.recovery = twofactor.recovery_codes()
    user.totp_on = True
    _others(db, user, request)
    audit(db, user, "two_factor_on")
    db.commit()
    return {"recovery_codes": codes}


@router.post("/auth/two-factor/recovery-codes")
def two_factor_codes(body: CodeIn, db: DB, user: SessionUser) -> dict:
    """Ten new recovery codes. The old ones stop working."""
    _second(db, user, body)
    codes, user.recovery = twofactor.recovery_codes()
    audit(db, user, "recovery_codes_renewed")
    db.commit()
    return {"recovery_codes": codes}


def _second(db: DB, user: User, body: CodeIn) -> None:
    _confirm(db, user, body.password)
    if not user.totp_on:
        raise HTTPException(409, "Two-factor sign-in is off")
    limiter.hit(f"code:{user.id}", 10, 900)
    if not twofactor.accept(db, user, body.code):
        raise HTTPException(422, "The code is wrong or was already used")
    limiter.clear(f"code:{user.id}")


def two_factor_off(u: User) -> None:
    u.totp_on, u.totp_enc, u.totp_step, u.recovery = False, "", 0, []


@router.post("/auth/two-factor/disable", status_code=204)
def two_factor_disable(body: CodeIn, request: Request, db: DB, user: SessionUser) -> None:
    _second(db, user, body)
    two_factor_off(user)
    _others(db, user, request)
    audit(db, user, "two_factor_off")
    db.commit()


@router.post("/users/{uid}/two-factor/reset", status_code=204)
def two_factor_reset(uid: int, body: PasswordCheckIn, db: DB, user: Admin) -> None:
    """For somebody who lost the phone and the recovery codes. Works for staff and for client sign-ins, and signs the person out everywhere."""
    _confirm(db, user, body.password)
    u = db.get(User, uid)
    if not u:
        raise HTTPException(404, "User not found")
    if u.id == user.id:
        raise HTTPException(409, "Turn it off in your own settings, with a code")
    two_factor_off(u)
    db.execute(delete(UserSession).where(UserSession.user_id == u.id))
    audit(db, user, "two_factor_reset", username_set=u.username)
    db.commit()


# ---------------------------------------------------------------- where somebody is signed in
def program(request: Request) -> str:
    a = request.headers.get("user-agent", "")
    if a.startswith("UplinkoAgentClient"):
        return ("Windows program " + a.partition("/")[2].split(" ")[0]).strip()[:60]
    name = next((n for k, n in (("Edg/", "Edge"), ("Firefox/", "Firefox"), ("Chrome/", "Chrome"), ("Safari/", "Safari")) if k in a), "")
    system = next((n for k, n in (("Windows", "Windows"), ("Android", "Android"), ("iPhone", "iPhone"), ("Mac OS", "Mac"), ("Linux", "Linux")) if k in a), "")
    return f"{name} on {system}" if name and system else name or "Unknown program"


@router.get("/auth/sessions")
def sessions(request: Request, db: DB, user: SessionUser) -> list[dict]:
    mine = hash_token(request.cookies.get(COOKIE, ""))
    rows = db.scalars(select(UserSession).where(UserSession.user_id == user.id, UserSession.expires_at > now()).order_by(UserSession.id.desc()))
    return [{"id": s.id, "program": s.client or "Unknown program", "address": s.client_ip, "signed_in_at": s.created_at,
             "last_seen_at": s.last_seen_at, "ends_at": s.expires_at, "this_one": s.token_hash == mine} for s in rows]


@router.delete("/auth/sessions/{sid}", status_code=204)
def end_session(sid: int, db: DB, user: SessionUser) -> None:
    s = db.get(UserSession, sid)
    if not s or s.user_id != user.id:
        raise HTTPException(404, "Session not found")
    db.delete(s)
    audit(db, user, "session_ended", ip=s.client_ip)
    db.commit()


@router.post("/auth/sessions/end-others", status_code=204)
def end_other_sessions(request: Request, db: DB, user: SessionUser) -> None:
    _others(db, user, request)
    audit(db, user, "other_sessions_ended")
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
