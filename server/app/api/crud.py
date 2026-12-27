"""List/create/update/delete routes for simple group-owned records."""
from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..auth.deps import DB, Engineer, Viewer, check_group, fresh, owned
from ..core.once import OnceRoute
from ..models import Alert, Client, Incident, Lan, Location, NetworkDevice, Organization, WireguardSite
from ..services.audit import audit, diff, row_dict

REFS = {"location_id": Location, "site_id": WireguardSite, "organization_id": Organization, "client_id": Client,
        "device_id": NetworkDevice, "lan_id": Lan, "incident_id": Incident, "alert_id": Alert}


def flush(db: Session, what: str) -> None:
    try:
        db.flush()
    except IntegrityError as e:
        db.rollback()
        text = str(e.orig)
        if "foreign key" in text or "is still referenced" in text:
            raise HTTPException(409, f"This {what} is still in use, so it cannot be deleted") from None
        raise HTTPException(409, f"This {what} already exists") from None


def check_refs(db: Session, user, data: dict[str, Any], group_id: int) -> None:
    for f, m in REFS.items():
        if data.get(f) is not None:
            owned(db, user, m, data[f], group_id)


def crud(path: str, model: Any, schema: type[BaseModel], label: str, order: str = "name", hook=None) -> APIRouter:
    r = APIRouter(prefix=path, tags=[label], route_class=OnceRoute)

    @r.get("")
    def list_(group_id: int, db: DB, user: Viewer) -> list[dict]:
        check_group(db, user, group_id)
        return [row_dict(o) for o in db.scalars(select(model).where(model.group_id == group_id).order_by(getattr(model, order)))]

    @r.post("", status_code=201)
    def create(group_id: int, body: schema, db: DB, user: Engineer) -> dict:  # type: ignore[valid-type]
        check_group(db, user, group_id)
        data = body.model_dump()
        check_refs(db, user, data, group_id)
        obj = model(group_id=group_id, owner_id=user.id, **data)
        if hook:
            hook(db, user, obj, data)
        db.add(obj)
        flush(db, label)
        audit(db, user, "create", obj, after=row_dict(obj))
        db.commit()
        return row_dict(obj)

    @r.put("/{obj_id}")
    def update(obj_id: int, body: schema, db: DB, user: Engineer) -> dict:  # type: ignore[valid-type]
        obj = owned(db, user, model, obj_id)
        fresh(db, user, obj)
        data, before = body.model_dump(), row_dict(obj)
        check_refs(db, user, data, obj.group_id)
        if hook:
            hook(db, user, obj, data)
        for k, v in data.items():
            setattr(obj, k, v)
        flush(db, label)
        audit(db, user, "update", obj, changes=diff(before, row_dict(obj)))
        db.commit()
        return row_dict(obj)

    @r.delete("/{obj_id}", status_code=204)
    def remove(obj_id: int, db: DB, user: Engineer) -> None:
        obj = owned(db, user, model, obj_id)
        fresh(db, user, obj)
        audit(db, user, "delete", obj, before=row_dict(obj))
        db.delete(obj)
        flush(db, label)
        db.commit()

    return r
