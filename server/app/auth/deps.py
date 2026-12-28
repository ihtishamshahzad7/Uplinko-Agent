from typing import Annotated, Any

from fastapi import Cookie, Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..database.session import get_db, set_scope
from ..models import AuditLog, Group, User, UserSession, now
from .security import hash_token

COOKIE = "uplinko_session"
DB = Annotated[Session, Depends(get_db)]


def session_user(request: Request, db: DB, uplinko_session: Annotated[str | None, Cookie()] = None) -> User:
    if request.method not in ("GET", "HEAD", "OPTIONS") and request.headers.get("x-requested-with") != "uplinko":
        raise HTTPException(403, "Missing request header")  # CSRF: cross-site forms cannot set this header
    if not uplinko_session:
        raise HTTPException(401, "Not signed in")
    s = db.scalar(select(UserSession).where(UserSession.token_hash == hash_token(uplinko_session)))
    user = db.get(User, s.user_id) if s and s.expires_at > now() else None
    if not user or not user.is_active:
        raise HTTPException(401, "Session expired. Sign in again.")
    seen = request.headers.get("x-uplinko-seen", "")
    user.seen = int(seen) if seen.isdigit() and len(seen) < 19 else None
    return scoped(db, user)


def scoped(db: Session, user: User) -> User:
    """Limits the session to what this person may see. Used for requests and for the tasks that run on somebody's behalf."""
    if user.tenant_id is None:
        user.visible_groups = {m.group_id for m in user.memberships}
        set_scope(db, sorted(user.visible_groups), user.role.name == "admin", None, user.id)
        return user
    # Client account: first the tenant, then exactly the groups that belong to it. Memberships and roles cannot widen this.
    set_scope(db, [], False, user.tenant_id, user.id)
    if not user.tenant or user.tenant.status != "active":
        raise HTTPException(401, "This account is not active. Contact the administrator.")
    user.visible_groups = set(db.scalars(select(Group.id).where(Group.tenant_id == user.tenant_id)))
    set_scope(db, sorted(user.visible_groups), False, user.tenant_id, user.id)
    return user


def current_user(user: Annotated[User, Depends(session_user)]) -> User:
    if user.must_change_password:
        raise HTTPException(403, "Change your temporary password first")
    return user


def permissions(user: User) -> set[str]:
    """Permissions of the role. A client account is also limited to what the administrator allowed for it."""
    granted = {g.permission for g in user.role.grants}
    if user.tenant_id is not None:
        granted = (granted & set(user.tenant.permissions) | {"records.read"}) - {"system.manage"} if user.tenant else set()
    return granted


def require(permission: str):
    def check(user: Annotated[User, Depends(current_user)]) -> User:
        if permission not in permissions(user):
            raise HTTPException(403, "Administrators only" if permission == "system.manage" else "Your role does not allow this")
        return user
    return check


Viewer = Annotated[User, Depends(require("records.read"))]
Operator = Annotated[User, Depends(require("alerts.ack"))]
Engineer = Annotated[User, Depends(require("records.write"))]
Admin = Annotated[User, Depends(require("system.manage"))]
Asker = Annotated[User, Depends(require("assistant.use"))]
MonitorManager = Annotated[User, Depends(require("monitoring.manage"))]
GroupManager = Annotated[User, Depends(require("groups.manage"))]
SecretUser = Annotated[User, Depends(require("secrets.use"))]
CLIENT_PERMISSIONS = {"records.write", "alerts.ack", "assistant.use", "monitoring.manage", "groups.manage", "secrets.use"}


def check_group(db: Session, user: User, group_id: int) -> Group:
    """API-layer group check. PostgreSQL row-level security enforces the same rule underneath."""
    if user.role.name != "admin" and group_id not in user.visible_groups:
        raise HTTPException(404, "Group not found")
    g = db.get(Group, group_id)
    if not g or (user.tenant_id is not None and g.tenant_id != user.tenant_id):
        raise HTTPException(404, "Group not found")
    return g


def fresh(db: Session, user: User, obj: Any) -> None:
    """Conflict detection for clients that send X-Uplinko-Seen, the position of the change history they last read.
    If someone changed the record after that, nothing is saved and the user sees what changed."""
    if user.seen is None:
        return
    db.execute(select(type(obj).id).where(type(obj).id == obj.id).with_for_update())  # two savers at the same moment: the second one waits here
    a = db.scalar(select(AuditLog).where(AuditLog.id > user.seen, AuditLog.object_type == obj.__tablename__, AuditLog.object_id == obj.id,
                                         AuditLog.action.in_(("update", "secret_updated"))).order_by(AuditLog.id.desc()).limit(1))
    if a:
        raise HTTPException(409, {"message": f"{a.username} changed this record while you were editing it. Nothing was overwritten.",
                                  "conflict": {"by": a.username, "at": str(a.created_at), "changes": a.detail.get("changes") or {}, "seen": a.id}})


def owned[T](db: Session, user: User, model: type[T], obj_id: int | None, group_id: int | None = None) -> T:
    """Load a group-owned record the user may see; with group_id, also require it to be in that group."""
    obj: Any = db.get(model, obj_id) if obj_id is not None else None
    if obj is None or (group_id is not None and obj.group_id != group_id):
        raise HTTPException(404, f"{model.__name__} not found")
    check_group(db, user, obj.group_id)
    return obj
