from typing import Any

from sqlalchemy import inspect
from sqlalchemy.orm import Session

from ..core.redact import clean
from ..models import AuditLog, Group, User

REDACT = {"content", "password", "password_hash", "secret", "secret_enc", "token_hash", "token", "privacy_enc", "privacy_secret"}


def row_dict(obj: Any) -> dict[str, Any]:
    out = {}
    for c in inspect(obj).mapper.column_attrs:
        v = getattr(obj, c.key)
        out[c.key] = "[redacted]" if c.key in REDACT else v if isinstance(v, (int, str, bool, float, list, dict, type(None))) else str(v)
    return out


def diff(before: dict, after: dict) -> dict:
    return {k: {"old": before.get(k), "new": v} for k, v in after.items() if before.get(k) != v and k != "updated_at"}


def audit(db: Session, user: User | None, action: str, obj: Any = None, group_id: int | None = None, **detail: Any) -> None:
    if getattr(obj, "private", False):
        detail = {"private": True}  # colleagues can read the change history, so nothing of a private note goes into it
    gid = group_id if group_id is not None else getattr(obj, "group_id", None)
    tenant = user.tenant_id if user else None
    if tenant is None and gid is not None:
        g = db.get(Group, gid)
        tenant = g.tenant_id if g else None
    db.add(AuditLog(
        tenant_id=detail.pop("tenant_id", tenant),
        user_id=user.id if user else None, username=user.username if user else "system",
        group_id=gid, action=action,
        object_type=obj.__tablename__ if obj is not None else "", object_id=getattr(obj, "id", None),
        detail=clean({k: ("[redacted]" if k in REDACT else v) for k, v in detail.items()})))  # the history cannot be edited, so no secret may enter it
