"""A client's own information: profile, networks, addressing, notes, documents, secrets, incidents, reminders and saved chats."""
import hashlib
import re
from datetime import timedelta
from typing import Annotated
from urllib.parse import quote

from fastapi import APIRouter, File, Form, HTTPException, Response, UploadFile
from sqlalchemy import Integer, func, or_, select

from ..auth.deps import DB, Engineer, GroupManager, SecretUser, Viewer, check_group, fresh, owned
from ..auth.security import verify_password
from ..core.crypto import decrypt, encrypt
from ..core.once import OnceRoute
from ..core.ratelimit import limiter
from ..core.redact import has_private_key, redact, redact_count
from ..models import (
    AuditLog,
    Client,
    Conversation,
    ConversationMessage,
    DeviceInterface,
    Document,
    Group,
    Incident,
    IncidentUpdate,
    IpAddress,
    NetworkDevice,
    NetworkService,
    Note,
    Reminder,
    ReminderNotification,
    Secret,
    Tenant,
    User,
    Vlan,
    now,
)
from ..schemas.api import (
    IncidentIn,
    InterfaceIn,
    NetworksIn,
    NoteIn,
    PasswordCheckIn,
    ProfileIn,
    ReminderIn,
    SecretIn,
    ServiceIn,
    TextIn,
    VlanIn,
)
from ..services import facts, reminders, textract
from ..services.audit import audit, diff, row_dict
from .crud import check_refs, crud, flush

router = APIRouter(route_class=OnceRoute)
router.include_router(crud("/services", NetworkService, ServiceIn, "service"))
router.include_router(crud("/notes", Note, NoteIn, "note", order="title"))

PROFILE = ("name", "contact_name", "email", "phone", "address", "about", "custom", "save_conversations", "max_devices", "max_storage_mb", "permissions")


# ---------------------------------------------------------------- own account
def own(db, user: User) -> Tenant:
    if user.tenant_id is None:
        raise HTTPException(404, "Only client accounts have a profile here")
    return db.get(Tenant, user.tenant_id)


def storage(db, tid: int) -> int:
    return db.scalar(select(func.sum(Document.size)).where(Document.tenant_id == tid)) or 0


@router.get("/workspace", tags=["workspace"])
def workspace(db: DB, user: Viewer) -> dict:
    t = own(db, user)
    return {**{k: getattr(t, k) for k in PROFILE}, "storage_mb": round(storage(db, t.id) / 1048576, 1),
            "devices": db.scalar(select(func.count()).select_from(NetworkDevice).where(NetworkDevice.tenant_id == t.id))}


@router.put("/workspace", tags=["workspace"])
def update_workspace(body: ProfileIn, db: DB, user: Engineer) -> dict:
    t = own(db, user)
    fresh(db, user, t)
    before = row_dict(t)
    for k, v in body.model_dump().items():
        setattr(t, k, v)
    audit(db, user, "update", t, changes=diff(before, row_dict(t)))
    db.commit()
    return {k: getattr(t, k) for k in PROFILE}


@router.get("/workspace/activity", tags=["workspace"])
def my_activity(db: DB, user: Viewer, limit: int = 100) -> list[dict]:
    """Sign-ins and changes of the own account, across all its networks."""
    t = own(db, user)
    q = select(AuditLog).where(AuditLog.tenant_id == t.id).order_by(AuditLog.id.desc()).limit(min(max(limit, 1), 500))
    return [row_dict(a) for a in db.scalars(q)]


@router.post("/groups/{gid}/request-networks", tags=["groups"])
def request_networks(gid: int, body: NetworksIn, db: DB, user: GroupManager) -> dict:
    """Clients cannot decide alone what the server contacts. The request waits for an administrator."""
    g = check_group(db, user, gid)
    g.requested_networks = [n for n in body.networks if n not in g.authorized_networks]
    audit(db, user, "networks_requested", g, group_id=g.id, networks=g.requested_networks)
    db.commit()
    return row_dict(g)


@router.get("/missing-information", tags=["workspace"])
def missing_information(group_id: int, db: DB, user: Viewer) -> list[dict]:
    check_group(db, user, group_id)
    return facts.missing(db, group_id)


# ---------------------------------------------------------------- VLANs and interfaces entered by hand
@router.post("/vlans", status_code=201, tags=["vlans"])
def add_vlan(group_id: int, body: VlanIn, db: DB, user: Engineer) -> dict:
    check_group(db, user, group_id)
    v = db.scalar(select(Vlan).where(Vlan.group_id == group_id, Vlan.vid == body.vid, Vlan.device_id.is_(None)))
    before = row_dict(v) if v else {}
    if not v:
        v = Vlan(group_id=group_id, vid=body.vid, owner_id=user.id)
        db.add(v)
    v.name, v.custom = body.name, body.custom
    flush(db, "VLAN")
    audit(db, user, "update" if before else "create", v, changes=diff(before, row_dict(v)))
    db.commit()
    return row_dict(v)


@router.delete("/vlans/{vid}", status_code=204, tags=["vlans"])
def delete_vlan(group_id: int, vid: int, db: DB, user: Engineer) -> None:
    check_group(db, user, group_id)
    v = db.scalar(select(Vlan).where(Vlan.group_id == group_id, Vlan.vid == vid, Vlan.device_id.is_(None)))
    if not v:
        raise HTTPException(404, "This VLAN was read from a device and has no own record")
    audit(db, user, "delete", v, before=row_dict(v))
    db.delete(v)
    db.commit()


@router.put("/devices/{did}/interfaces", tags=["devices"])
def save_interface(did: int, body: InterfaceIn, db: DB, user: Engineer) -> dict:
    """Add or change an interface by hand. A later reading of the device confirms or completes it."""
    d = owned(db, user, NetworkDevice, did)
    i = db.scalar(select(DeviceInterface).where(DeviceInterface.device_id == did, DeviceInterface.name == body.name))
    if i and i.source == "device":
        raise HTTPException(409, "This interface is read from the device and cannot be changed here")
    if not i:
        i = DeviceInterface(group_id=d.group_id, device_id=did, name=body.name, owner_id=user.id, verification_state="UNVERIFIED")
        db.add(i)
    i.description, i.vlans = body.description, sorted(set(body.vlans))
    for a in db.scalars(select(IpAddress).where(IpAddress.device_id == did, IpAddress.interface_name == body.name, IpAddress.source == "manual")):
        db.delete(a)
    db.flush()
    db.add_all(IpAddress(group_id=d.group_id, device_id=did, interface_name=body.name, address=a, owner_id=user.id) for a in dict.fromkeys(body.addresses))
    flush(db, "address")
    audit(db, user, "interface_saved", d, interface=body.model_dump())
    db.commit()
    return row_dict(i)


@router.delete("/devices/{did}/interfaces/{iid}", status_code=204, tags=["devices"])
def delete_interface(did: int, iid: int, db: DB, user: Engineer) -> None:
    d = owned(db, user, NetworkDevice, did)
    i = owned(db, user, DeviceInterface, iid, d.group_id)
    if i.device_id != did or i.source == "device":
        raise HTTPException(409, "Only interfaces entered by hand can be deleted")
    for a in db.scalars(select(IpAddress).where(IpAddress.device_id == did, IpAddress.interface_name == i.name, IpAddress.source == "manual")):
        db.delete(a)
    audit(db, user, "interface_deleted", d, interface=i.name)
    db.delete(i)
    db.commit()


# ---------------------------------------------------------------- documents
MAX_DOC = 10 * 1024 * 1024
TEXT_TYPES = (".txt", ".md", ".csv", ".log", ".json", ".conf", ".cfg", ".rsc", ".yaml", ".yml", ".xml", ".ini")
DOC_TYPES = (*TEXT_TYPES, ".pdf", ".docx", ".xlsx", ".pptx", ".png", ".jpg", ".jpeg", ".webp", ".zip", ".vsdx", ".drawio")


def read_text(name: str, data: bytes) -> str:
    if name.lower().endswith(TEXT_TYPES):
        return data.decode("utf-8", "replace").replace("\x00", "")[:500_000]
    if name.lower().endswith(".xlsx"):
        from ..transmission.excel import open_workbook
        out: list[str] = []
        for ws in open_workbook(data).worksheets[:20]:
            for row in ws.iter_rows(values_only=True, max_row=5000):
                out.append(" ".join(str(c) for c in row if c is not None))
        return "\n".join(x for x in out if x)[:500_000]
    if name.lower().endswith((".pdf", ".docx")):
        return textract.read(name, data)[0]
    return ""


def doc_text(name: str, data: bytes) -> tuple[str, int]:
    """Text for the search and for the AI, and how many passwords or keys were taken out of it. The stored file is not changed."""
    return redact_count(read_text(name, data))


@router.get("/documents/{did}/text", tags=["documents"])
def document_text(did: int, db: DB, user: Viewer) -> dict:
    """The readable text of a stored document, without keys and passwords. Used to propose records from it."""
    d = owned(db, user, Document, did)
    text, problem = d.text_content, ""
    if not text and d.filename.lower().endswith((".pdf", ".docx")):  # stored before the server could read this type
        text, problem = textract.read(d.filename, d.content)
        if text:
            text = d.text_content = redact(text)
            db.commit()
    if not text and not problem:
        problem = "This file type has no readable text"
    return {"id": did, "filename": d.filename, "text": redact(text), "problem": problem}


@router.get("/documents", tags=["documents"])
def documents(group_id: int, db: DB, user: Viewer) -> list[dict]:
    check_group(db, user, group_id)
    cols = [c for c in Document.__table__.columns if c.name not in ("content", "text_content")]
    return [dict(r._mapping) for r in db.execute(select(*cols).where(Document.group_id == group_id).order_by(Document.id.desc()))]


@router.post("/documents", status_code=201, tags=["documents"])
def upload_document(group_id: int, db: DB, user: Engineer, file: Annotated[UploadFile, File()], description: Annotated[str, Form(max_length=2000)] = "",
                    client_id: Annotated[int | None, Form()] = None, refuse_duplicate: Annotated[bool, Form()] = False) -> dict:
    g = check_group(db, user, group_id)
    name = re.sub(r"[\x00-\x1f/\\]", "_", file.filename or "document")[-255:]
    if not name.lower().endswith(DOC_TYPES):
        raise HTTPException(422, "This file type is not accepted. Use text, CSV, PDF, Office, image, drawing or ZIP files.")
    data = file.file.read(MAX_DOC + 1)
    if len(data) > MAX_DOC:
        raise HTTPException(413, "The file is larger than 10 MB")
    if not data:
        raise HTTPException(422, "The file is empty")
    if has_private_key(data.decode("latin-1")):
        raise HTTPException(422, "The file contains a private key. Remove the key, or store it under Secrets.")
    if client_id is not None:
        owned(db, user, Client, client_id, group_id)
    if g.tenant_id is not None:
        with_new = storage(db, g.tenant_id) + len(data)
        limit = db.get(Tenant, g.tenant_id)
        if limit and with_new > limit.max_storage_mb * 1048576:
            raise HTTPException(409, f"The storage limit of {limit.max_storage_mb} MB is reached")
    digest = hashlib.sha256(data).hexdigest()
    if refuse_duplicate and (same := db.execute(select(Document.id, Document.filename).where(Document.group_id == group_id, Document.sha256 == digest).limit(1)).first()):
        raise HTTPException(409, {"message": f"The same file is already stored as {same.filename}", "duplicate_of": same.id})
    found, removed = doc_text(name, data)
    d = Document(group_id=group_id, owner_id=user.id, filename=name, description=description, size=len(data), sha256=digest,
                 text_content=found, content=data, client_id=client_id)
    db.add(d)
    db.flush()
    audit(db, user, "document_uploaded", d, filename=name, size=len(data), secrets_found=removed)
    db.commit()
    return {"id": d.id, "filename": name, "searchable": bool(found), "secrets_removed": removed,
            "warning": f"The file contains {removed} password{'s' if removed != 1 else ''} or keys. They were kept out of the search and the AI, but the stored file still has them. "
                       "Replace the file with one without secrets, and change them if others can read it." if removed else ""}


@router.get("/documents/{did}/download", tags=["documents"])
def download(did: int, db: DB, user: Viewer) -> Response:
    d = owned(db, user, Document, did)
    audit(db, user, "document_downloaded", group_id=d.group_id, filename=d.filename)
    body = d.content
    name = d.filename
    db.commit()
    # Always a download with a neutral type, so an uploaded file can never run as a page of this site.
    return Response(body, media_type="application/octet-stream", headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(name)}"})


@router.delete("/documents/{did}", status_code=204, tags=["documents"])
def delete_document(did: int, db: DB, user: Engineer) -> None:
    d = owned(db, user, Document, did)
    audit(db, user, "document_deleted", group_id=d.group_id, filename=d.filename, sha256=d.sha256)
    db.delete(d)
    db.commit()


# ---------------------------------------------------------------- secrets
def secret_row(s: Secret) -> dict:
    return {k: v for k, v in row_dict(s).items() if k != "secret_enc"}


@router.get("/secrets", tags=["secrets"])
def list_secrets(group_id: int, db: DB, user: SecretUser) -> list[dict]:
    check_group(db, user, group_id)
    return [secret_row(s) for s in db.scalars(select(Secret).where(Secret.group_id == group_id).order_by(Secret.name))]


@router.post("/secrets", status_code=201, tags=["secrets"])
def add_secret(group_id: int, body: SecretIn, db: DB, user: SecretUser) -> dict:
    check_group(db, user, group_id)
    if not body.secret:
        raise HTTPException(422, "Enter the secret")
    s = Secret(group_id=group_id, owner_id=user.id, name=body.name, kind=body.kind, username=body.username, secret_enc=encrypt(body.secret))
    db.add(s)
    flush(db, "secret")
    audit(db, user, "secret_created", s, name=s.name, kind=s.kind)
    db.commit()
    return secret_row(s)


@router.put("/secrets/{sid}", tags=["secrets"])
def update_secret(sid: int, body: SecretIn, db: DB, user: SecretUser) -> dict:
    s = owned(db, user, Secret, sid)
    fresh(db, user, s)
    s.name, s.kind, s.username = body.name, body.kind, body.username
    if body.secret:
        s.secret_enc = encrypt(body.secret)
    flush(db, "secret")
    audit(db, user, "secret_updated", s, name=s.name, replaced=bool(body.secret))
    db.commit()
    return secret_row(s)


@router.post("/secrets/{sid}/view", tags=["secrets"])
def view_secret(sid: int, body: PasswordCheckIn, db: DB, user: SecretUser) -> dict:
    """Needs the user's password again. Every view is written to the change history."""
    limiter.hit(f"pw:{user.id}", 8, 300)
    s = owned(db, user, Secret, sid)
    if not verify_password(user.password_hash, body.password):
        raise HTTPException(422, "The password is wrong")
    s.last_viewed_at = now()
    audit(db, user, "secret_viewed", s, name=s.name)
    db.commit()
    return {"value": decrypt(s.secret_enc)}


@router.delete("/secrets/{sid}", status_code=204, tags=["secrets"])
def delete_secret(sid: int, db: DB, user: SecretUser) -> None:
    s = owned(db, user, Secret, sid)
    fresh(db, user, s)
    audit(db, user, "secret_deleted", s, name=s.name)
    db.delete(s)
    db.commit()


# ---------------------------------------------------------------- incidents
@router.get("/incidents", tags=["incidents"])
def incidents(group_id: int, db: DB, user: Viewer) -> list[dict]:
    check_group(db, user, group_id)
    ups: dict[int, list] = {}
    for u in db.scalars(select(IncidentUpdate).where(IncidentUpdate.group_id == group_id).order_by(IncidentUpdate.id)):
        ups.setdefault(u.incident_id, []).append({"text": u.text, "author": u.author, "at": u.created_at})
    return [{**row_dict(i), "updates": ups.get(i.id, [])}
            for i in db.scalars(select(Incident).where(Incident.group_id == group_id).order_by(Incident.occurred_at.desc()).limit(500))]


def _incident(db, user, i: Incident, body: IncidentIn) -> None:
    data = body.model_dump()
    data["occurred_at"] = data["occurred_at"] or i.occurred_at or now()
    check_refs(db, user, data, i.group_id)
    for k, v in data.items():
        setattr(i, k, v)
    i.resolved_at = (i.resolved_at or now()) if body.status == "resolved" else None


@router.post("/incidents", status_code=201, tags=["incidents"])
def add_incident(group_id: int, body: IncidentIn, db: DB, user: Engineer) -> dict:
    check_group(db, user, group_id)
    i = Incident(group_id=group_id, owner_id=user.id)
    _incident(db, user, i, body)
    db.add(i)
    db.flush()
    audit(db, user, "create", i, after=row_dict(i))
    db.commit()
    return row_dict(i)


@router.put("/incidents/{iid}", tags=["incidents"])
def edit_incident(iid: int, body: IncidentIn, db: DB, user: Engineer) -> dict:
    i = owned(db, user, Incident, iid)
    fresh(db, user, i)
    before = row_dict(i)
    _incident(db, user, i, body)
    if before["status"] != i.status:
        db.add(IncidentUpdate(group_id=i.group_id, incident_id=i.id, text=f"Status changed from {before['status']} to {i.status}", author=user.username))
    db.flush()
    audit(db, user, "update", i, changes=diff(before, row_dict(i)))
    db.commit()
    return row_dict(i)


@router.post("/incidents/{iid}/updates", status_code=201, tags=["incidents"])
def add_update(iid: int, body: TextIn, db: DB, user: Engineer) -> dict:
    i = owned(db, user, Incident, iid)
    if has_private_key(body.text):
        raise HTTPException(422, "The text contains a private key. Store it under Secrets.")
    db.add(IncidentUpdate(group_id=i.group_id, incident_id=iid, text=body.text, author=user.username, owner_id=user.id))
    audit(db, user, "incident_update", i)
    db.commit()
    return {"ok": True}


@router.delete("/incidents/{iid}", status_code=204, tags=["incidents"])
def delete_incident(iid: int, db: DB, user: Engineer) -> None:
    i = owned(db, user, Incident, iid)
    fresh(db, user, i)
    audit(db, user, "delete", i, before=row_dict(i))
    db.delete(i)
    db.commit()


# ---------------------------------------------------------------- reminders
@router.get("/reminders", tags=["reminders"])
def list_reminders(group_id: int, db: DB, user: Viewer) -> list[dict]:
    check_group(db, user, group_id)
    notes: dict[int, list] = {}
    for n in db.scalars(select(ReminderNotification).where(ReminderNotification.group_id == group_id).order_by(ReminderNotification.id.desc()).limit(2000)):
        notes.setdefault(n.reminder_id, []).append({"at": n.created_at, "text": n.text, "seen_at": n.seen_at, "seen_by": n.seen_by})
    order = {"due": 0, "pending": 1, "done": 2, "cancelled": 3}
    rows = [{**row_dict(r), "notifications": notes.get(r.id, [])[:20]}
            for r in db.scalars(select(Reminder).where(Reminder.group_id == group_id).order_by(Reminder.due_at).limit(1000))]
    return sorted(rows, key=lambda r: order[r["status"]])


def _reminder(db, user, r: Reminder, body: ReminderIn) -> None:
    data = body.model_dump()
    check_refs(db, user, data, r.group_id)
    if data["due_at"] != r.due_at:
        r.status = "pending"  # the worker marks it as due at the new time
    for k, v in data.items():
        setattr(r, k, v)
    r.repeat_day = body.due_at.day


@router.post("/reminders", status_code=201, tags=["reminders"])
def add_reminder(group_id: int, body: ReminderIn, db: DB, user: Engineer) -> dict:
    check_group(db, user, group_id)
    r = Reminder(group_id=group_id, owner_id=user.id)
    _reminder(db, user, r, body)
    db.add(r)
    db.flush()
    audit(db, user, "create", r, after=row_dict(r))
    db.commit()
    return row_dict(r)


@router.put("/reminders/{rid}", tags=["reminders"])
def edit_reminder(rid: int, body: ReminderIn, db: DB, user: Engineer) -> dict:
    r = owned(db, user, Reminder, rid)
    fresh(db, user, r)
    before = row_dict(r)
    _reminder(db, user, r, body)
    db.flush()
    audit(db, user, "update", r, changes=diff(before, row_dict(r)))
    db.commit()
    return row_dict(r)


@router.post("/reminders/{rid}/{action}", tags=["reminders"])
def reminder_action(rid: int, action: str, db: DB, user: Engineer) -> dict:
    r = owned(db, user, Reminder, rid)
    if action == "done":
        reminders.complete(r, user.username)
    elif action == "cancel":
        r.status = "cancelled"
    elif action == "snooze":
        r.due_at, r.status = max(r.due_at, now()) + timedelta(days=1), "pending"
    else:
        raise HTTPException(404, "Unknown action")
    for n in db.scalars(select(ReminderNotification).where(ReminderNotification.reminder_id == rid, ReminderNotification.seen_at.is_(None))):
        n.seen_at, n.seen_by = now(), user.username
    audit(db, user, f"reminder_{action}", r)
    db.commit()
    return row_dict(r)


@router.delete("/reminders/{rid}", status_code=204, tags=["reminders"])
def delete_reminder(rid: int, db: DB, user: Engineer) -> None:
    r = owned(db, user, Reminder, rid)
    fresh(db, user, r)
    audit(db, user, "delete", r, before=row_dict(r))
    db.delete(r)
    db.commit()


@router.get("/reminder-notifications", tags=["reminders"])
def open_notifications(db: DB, user: Viewer) -> list[dict]:
    """Unseen notifications in every network the user can see. Row-level security limits the result."""
    q = (select(ReminderNotification, Group.name).join(Group, ReminderNotification.group_id == Group.id)
         .where(ReminderNotification.seen_at.is_(None)).order_by(ReminderNotification.id.desc()).limit(100))
    return [{"id": n.id, "reminder_id": n.reminder_id, "group_id": n.group_id, "group": g, "text": n.text, "due_at": n.due_at} for n, g in db.execute(q)]


@router.post("/reminder-notifications/seen", status_code=204, tags=["reminders"])
def mark_seen(group_id: int, db: DB, user: Viewer) -> None:
    check_group(db, user, group_id)
    for n in db.scalars(select(ReminderNotification).where(ReminderNotification.group_id == group_id, ReminderNotification.seen_at.is_(None))):
        n.seen_at, n.seen_by = now(), user.username
    db.commit()


# ---------------------------------------------------------------- saved chats
def my_chat(db, user: User, cid: int, group_id: int | None = None) -> Conversation:
    c = owned(db, user, Conversation, cid, group_id)
    if c.owner_id != user.id:  # not even an administrator reads someone else's chat here
        raise HTTPException(404, "Conversation not found")
    return c


@router.get("/conversations", tags=["assistant"])
def conversations(group_id: int, db: DB, user: Viewer) -> list[dict]:
    check_group(db, user, group_id)
    q = select(Conversation).where(Conversation.group_id == group_id, Conversation.owner_id == user.id).order_by(Conversation.updated_at.desc()).limit(200)
    return [{"id": c.id, "title": c.title, "updated_at": c.updated_at} for c in db.scalars(q)]


@router.get("/conversations/{cid}", tags=["assistant"])
def conversation(cid: int, db: DB, user: Viewer) -> dict:
    c = my_chat(db, user, cid)
    msgs = db.scalars(select(ConversationMessage).where(ConversationMessage.conversation_id == cid).order_by(ConversationMessage.id))
    return {"id": c.id, "title": c.title, "messages": [{"role": m.role, "content": m.content, "tools": m.tools, "at": m.created_at} for m in msgs]}


@router.delete("/conversations/{cid}", status_code=204, tags=["assistant"])
def delete_conversation(cid: int, db: DB, user: Viewer) -> None:
    db.delete(my_chat(db, user, cid))
    db.commit()


@router.get("/information", tags=["workspace"])
def find_information(group_id: int, q: str, db: DB, user: Viewer) -> list[dict]:
    """Text search in notes, documents, incidents and services."""
    check_group(db, user, group_id)
    return search_text(db, group_id, q)


def search_text(db, group_id: int, q: str, limit: int = 20) -> list[dict]:
    words = [w for w in re.findall(r"[^\W_]+", q.lower()) if len(w) > 1][:8]
    if not words:
        return []

    def find(m, *cols):
        text = func.lower(func.concat_ws(" ", *cols))
        score = sum((func.strpos(text, w) > 0).cast(Integer) for w in words)
        return db.execute(select(m, score).where(m.group_id == group_id, or_(*(func.strpos(text, w) > 0 for w in words))).order_by(score.desc(), m.id.desc()).limit(limit))

    def cut(s: str) -> str:
        low = s.lower()
        at = min((low.find(w) for w in words if w in low), default=0)
        s = redact(s)
        return ("…" if at > 80 else "") + s[max(0, at - 80):at + 400]
    out = [(n, {"kind": "note", "id": o.id, "title": o.title, "text": cut(o.body), "date": o.updated_at}) for o, n in find(Note, Note.title, Note.body, Note.tags)]
    out += [(n, {"kind": "document", "id": o.id, "title": o.filename, "text": cut(o.text_content) or redact(o.description), "date": o.created_at})
            for o, n in find(Document, Document.filename, Document.description, Document.text_content)]
    out += [(n, {"kind": "incident", "id": o.id, "title": o.title, "text": cut(o.description), "date": o.occurred_at, "status": o.status})
            for o, n in find(Incident, Incident.title, Incident.description)]
    out += [(n, {"kind": "service", "id": o.id, "title": o.name, "text": redact(f"{o.kind} {o.address} {o.port} {o.notes}".strip()), "date": o.updated_at})
            for o, n in find(NetworkService, NetworkService.name, NetworkService.kind, NetworkService.address, NetworkService.notes)]
    return [{**x, "title": redact(x["title"])} for _, x in sorted(out, key=lambda p: -p[0])][:limit]


