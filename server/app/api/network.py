"""Transmissions, topology, learning, monitoring and assistant."""
import json
import uuid
from datetime import datetime
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, Body, Depends, File, Form, HTTPException, Response, UploadFile
from sqlalchemy import func, select
from sqlalchemy.exc import SQLAlchemyError

from ..ai_engine import agent, ollama, tools
from ..ai_engine.extract import extract
from ..auth.deps import DB, Admin, Asker, Engineer, Viewer, check_group, fresh, owned, require
from ..core import aiqueue, runtime
from ..core.config import get_settings
from ..core.once import OnceRoute
from ..core.ratelimit import limiter
from ..core.redact import redact, redact_count
from ..integrations import librenms
from ..models import (
    Alert,
    Client,
    Conversation,
    ConversationMessage,
    FailoverAssessment,
    Group,
    ImportError_,
    ImportJob,
    Location,
    MonitoringCheck,
    MonitoringEvent,
    NetworkDevice,
    Organization,
    StatusHistory,
    Tenant,
    TopologySnapshot,
    Transmission,
    TransmissionPath,
    VoiceSession,
    VoiceTranscription,
    WireguardPeer,
    now,
)
from ..monitoring.correlate import assess
from ..monitoring.worker import shared_devices
from ..schemas.api import AskIn, TextIn
from ..services import memory
from ..services.audit import audit, row_dict
from ..topology.engine import client_topology, group_topology
from ..transmission import excel, service
from ..transmission.drafts import TransmissionDraft, norm
from ..voice_engine import engine as voice

router = APIRouter(route_class=OnceRoute)


def tx_dict(t: Transmission) -> dict:
    kinds = {p.kind: p for p in t.paths}
    pr, bk = kinds.get("primary"), kinds.get("backup")
    f = assess(pr.status if pr else None, bk.status if bk else None, pr.failed_at if pr else "",
               next((h.device.name for h in bk.hops if h.device), "") if bk else "", shared_devices(t))
    return {**row_dict(t), "assessment": {"headline": f.headline, "action": f.action, "severity": f.severity}, "client": t.client.name, "client_code": t.client.client_code,
            "location_id": t.client.location_id,
            "paths": {p.kind: {"status": p.status, "vlan": p.vlan_vid, "lan": p.lan_cidr, "verification": p.verification_state, "failed_at": p.failed_at,
                               "confidence": p.confidence, "checked_at": p.status_checked_at, "last_healthy_at": p.last_healthy_at,
                               "complete": p.is_complete, "devices": [h.device.name if h.device else "?" for h in p.hops]} for p in t.paths}}


# ---------------------------------------------------------------- transmissions
@router.get("/transmissions", tags=["transmissions"])
def transmissions(group_id: int, db: DB, user: Viewer) -> list[dict]:
    check_group(db, user, group_id)
    return sorted((tx_dict(t) for t in db.scalars(select(Transmission).where(Transmission.group_id == group_id))),
                  key=lambda x: x["client"].lower())


@router.post("/transmissions/validate", tags=["transmissions"])
def validate_tx(group_id: int, body: TransmissionDraft, db: DB, user: Engineer) -> dict:
    check_group(db, user, group_id)
    issues = service.validate(db, group_id, body)
    return {"draft": body.model_dump(), "issues": [i.model_dump() for i in issues],
            "complete": service.path_complete(body.primary) and service.path_complete(body.backup)}


@router.post("/transmissions", status_code=201, tags=["transmissions"])
def save_tx(group_id: int, body: TransmissionDraft, db: DB, user: Engineer, allow_incomplete: bool = False,
            voice_session_id: int | None = None) -> dict:
    check_group(db, user, group_id)
    vs = owned(db, user, VoiceSession, voice_session_id, group_id) if voice_session_id else None
    if user.seen is not None and (old := db.scalar(select(Transmission).join(Client).where(
            Transmission.group_id == group_id, func.lower(Client.name) == body.client.strip().lower(), Transmission.name == (body.name.strip() or "Main")))):
        fresh(db, user, old)
    t = service.save(db, user, group_id, body, "voice" if vs else "manual", allow_incomplete,
                     source_ref=f"Voice session {vs.id}" if vs else f"Entered by {user.username}")
    if vs:
        vs.status = "saved"
    db.commit()
    return tx_dict(t)


@router.delete("/transmissions/{tid}", status_code=204, tags=["transmissions"])
def delete_tx(tid: int, db: DB, user: Engineer) -> None:
    t = owned(db, user, Transmission, tid)
    fresh(db, user, t)
    audit(db, user, "delete", t, before=service.draft_of(t))
    db.delete(t)
    db.commit()


@router.get("/clients/{cid}/transmission", tags=["transmissions"])
def client_tx(cid: int, db: DB, user: Viewer) -> dict:
    c = owned(db, user, Client, cid)
    loc = db.get(Location, c.location_id) if c.location_id else None
    org = db.get(Organization, c.organization_id) if c.organization_id else None
    head = {"location": loc.name if loc else "", "organization": org.name if org else ""}
    items = [{"transmission": tx_dict(t), "topology": client_topology(db, t), "draft": {**service.draft_of(t), **head}}
             for t in db.scalars(select(Transmission).where(Transmission.client_id == cid).order_by(Transmission.id))]
    first = items[0] if items else {"transmission": None, "topology": None, "draft": None}
    return {"client": {**row_dict(c), **head}, "transmissions": items, **first}


@router.get("/transmissions/{tid}/history", tags=["transmissions"])
def tx_history(tid: int, db: DB, user: Viewer) -> dict:
    """Failover checks and status periods, newest first."""
    t = owned(db, user, Transmission, tid)
    kinds = {p.id: p.kind for p in t.paths}
    periods = db.scalars(select(StatusHistory).where(StatusHistory.target_type == "path", StatusHistory.target_id.in_(kinds))
                         .order_by(StatusHistory.id.desc()).limit(100))
    checks = db.scalars(select(FailoverAssessment).where(FailoverAssessment.transmission_id == tid).order_by(FailoverAssessment.id.desc()).limit(50))
    return {"periods": [{**row_dict(h), "kind": kinds[h.target_id]} for h in periods], "failovers": [row_dict(a) for a in checks]}


# ---------------------------------------------------------------- topology
@router.get("/topology", tags=["topology"])
def topology(group_id: int, db: DB, user: Viewer, location_id: int | None = None) -> dict:
    check_group(db, user, group_id)
    if location_id:
        owned(db, user, Location, location_id, group_id)
    return group_topology(db, group_id, location_id)


@router.get("/topology/snapshots", tags=["topology"])
def snapshots(group_id: int, db: DB, user: Viewer, client_id: int | None = None) -> list[dict]:
    check_group(db, user, group_id)
    q = select(TopologySnapshot).where(TopologySnapshot.group_id == group_id).order_by(TopologySnapshot.id.desc()).limit(50)
    if client_id:
        q = q.where(TopologySnapshot.client_id == client_id)
    return [{k: v for k, v in row_dict(s).items() if k != "graph"} for s in db.scalars(q)]


@router.get("/topology/snapshots/{sid}", tags=["topology"])
def snapshot(sid: int, db: DB, user: Viewer) -> dict:
    return row_dict(owned(db, user, TopologySnapshot, sid))


@router.post("/topology/snapshots", status_code=201, tags=["topology"])
def take_snapshot(group_id: int, db: DB, user: Engineer, client_id: int | None = None, transmission_id: int | None = None,
                  label: Annotated[str, Body(embed=True, max_length=160)] = "") -> dict:
    check_group(db, user, group_id)
    if transmission_id:
        t = owned(db, user, Transmission, transmission_id, group_id)
        client_id, graph = t.client_id, client_topology(db, t)
    elif client_id:
        owned(db, user, Client, client_id, group_id)
        t = db.scalar(select(Transmission).where(Transmission.client_id == client_id).order_by(Transmission.id))
        if not t:
            raise HTTPException(404, "No transmission recorded")
        graph = client_topology(db, t)
    else:
        graph = group_topology(db, group_id)
    s = TopologySnapshot(group_id=group_id, client_id=client_id, label=label, graph=graph, owner_id=user.id)
    db.add(s)
    db.commit()
    return {"id": s.id}


# ---------------------------------------------------------------- Excel
@router.get("/imports/template", tags=["imports"])
def template(user: Viewer) -> Response:
    return Response(excel.template(), media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": 'attachment; filename="uplinko-transmissions-template.xlsx"'})


def job_dict(db, j: ImportJob, detail: bool = True) -> dict:
    d = {k: v for k, v in row_dict(j).items() if k != "rows"}
    if detail:
        q = select(ImportError_).where(ImportError_.job_id == j.id).order_by(ImportError_.row_number, ImportError_.id)
        d["issues"] = [row_dict(e) for e in db.scalars(q)]
        d["rows"] = j.rows
    return d


def _sheet(file: UploadFile) -> bytes:
    mb = get_settings().max_upload_mb
    data = file.file.read(mb * 1024 * 1024 + 1)
    if len(data) > mb * 1024 * 1024:
        raise HTTPException(413, f"The file is larger than {mb} MB")
    return data


Kind = Annotated[str, Form(pattern="^(transmissions|devices)$")]


@router.post("/imports/inspect", tags=["imports"])
def inspect_file(user: Engineer, file: Annotated[UploadFile, File()], sheet: Annotated[str, Form()] = "", kind: Kind = "transmissions") -> dict:
    """Sheets, headers and a suggested column mapping. Stores nothing."""
    return excel.inspect(file.filename or "upload", _sheet(file), sheet, kind)


@router.post("/imports", status_code=201, tags=["imports"])
def upload(group_id: int, db: DB, user: Engineer, file: Annotated[UploadFile, File()], sheet: Annotated[str, Form()] = "",
           kind: Kind = "transmissions", mapping: Annotated[str, Form(max_length=20000)] = "") -> dict:
    g = check_group(db, user, group_id)
    try:
        chosen = {str(k): str(v) for k, v in json.loads(mapping).items()} if mapping else None
    except (ValueError, AttributeError):
        raise HTTPException(422, "The column mapping is not valid") from None
    return job_dict(db, excel.preview(db, user, g, file.filename or "upload", _sheet(file), sheet, kind, chosen))


@router.get("/imports", tags=["imports"])
def imports(group_id: int, db: DB, user: Viewer) -> list[dict]:
    check_group(db, user, group_id)
    return [job_dict(db, j, False) for j in db.scalars(select(ImportJob).where(ImportJob.group_id == group_id).order_by(ImportJob.id.desc()).limit(50))]


@router.get("/imports/{jid}", tags=["imports"])
def import_job(jid: int, db: DB, user: Viewer) -> dict:
    return job_dict(db, owned(db, user, ImportJob, jid))


@router.post("/imports/{jid}/commit", tags=["imports"])
def commit_import(jid: int, db: DB, user: Engineer, skip_invalid: bool = False) -> dict:
    return job_dict(db, excel.commit(db, user, owned(db, user, ImportJob, jid), skip_invalid))


# ---------------------------------------------------------------- voice
SPOKEN = ("You seem to have spoken a password or key. It was removed from the text, and the recording was deleted. "
          "Do not speak or type secrets: store them under Secrets, and change this one if others could hear it.")
TYPED = "Warning: your message seems to contain a password or key. It was removed before the AI and the chat history got it. Store it under Secrets, and change it if others may have seen it."


@router.post("/voice/transcribe", status_code=201, tags=["voice"], dependencies=[Depends(require("assistant.use"))])
def transcribe(db: DB, user: Engineer, file: Annotated[UploadFile, File()], group_id: int | None = None) -> dict:
    """Without a network only the text is returned: it is needed for the first instruction, which creates the network."""
    if group_id is not None:
        check_group(db, user, group_id)
    limiter.hit(f"voice:{user.id}", 20, 300)
    s = get_settings()
    data = file.file.read(s.max_audio_mb * 1024 * 1024 + 1)
    if len(data) > s.max_audio_mb * 1024 * 1024:
        raise HTTPException(413, f"The recording is larger than {s.max_audio_mb} MB")
    vocab = [n for m in (NetworkDevice, Client, Location) for n in db.scalars(select(m.name).where(m.group_id == group_id).limit(25))]
    db.commit()
    try:
        with aiqueue.speech.turn(user.id):
            r = voice.transcribe(data, vocab)
    except voice.VoiceError as e:
        raise HTTPException(503 if "speech model" in str(e) else 422, str(e)) from None
    r["text"], secrets = redact_count(r["text"], spoken=True)
    path = None
    if group_id is None:
        db.commit()
        return {"session_id": None, **r, **({"warning": SPOKEN} if secrets else {})}
    if secrets:
        r["warning"] = SPOKEN  # and the recording is not kept, whatever the setting says: a sound file cannot be redacted
    elif runtime.system(db)["audio_retention_days"] > 0:
        d = Path(s.audio_dir)
        d.mkdir(parents=True, exist_ok=True)
        path = d / f"{uuid.uuid4().hex}.audio"
        path.write_bytes(data)
    vs = VoiceSession(group_id=group_id, owner_id=user.id, source="voice", language=r["language"], language_probability=r["probability"],
                      model=r["model"], audio_path=str(path) if path else None)
    db.add(vs)
    db.flush()
    db.add(VoiceTranscription(group_id=group_id, session_id=vs.id, owner_id=user.id, source="voice", raw_text=r["text"]))
    audit(db, user, "voice_transcribe", vs, language=r["language"], seconds=r["duration"], secret_detected=bool(secrets))
    db.commit()
    return {"session_id": vs.id, **r}


@router.post("/voice/extract", tags=["voice"], dependencies=[Depends(require("assistant.use"))])
def voice_extract(group_id: int, body: TextIn, db: DB, user: Engineer, session_id: int | None = None) -> dict:
    g = check_group(db, user, group_id)
    if session_id:
        owned(db, user, VoiceSession, session_id, group_id)
    limiter.hit(f"ai:{user.id}", 30, 300)
    text = redact(body.text)
    db.commit()  # no database connection is held while waiting
    try:
        with aiqueue.model.turn(user.id):
            r = extract(db, g, text)
    except ollama.AIError as e:
        raise HTTPException(503, str(e)) from None
    if session_id:
        vs = db.get(VoiceSession, session_id)
        vs.status = "extracted"
        tr = db.scalar(select(VoiceTranscription).where(VoiceTranscription.session_id == session_id))
        tr.corrected_text, tr.extraction = text, r
        db.commit()
    return r


# ---------------------------------------------------------------- monitoring
def monitor_state(db) -> dict:
    """Whether the monitoring service itself is alive. If it stopped, every status on screen may be outdated."""
    w = runtime.read(db, "worker")
    age = (now() - datetime.fromisoformat(w["at"])).total_seconds() if w else None
    return {"running": age is not None and age < 600, "last_seen": w["at"] if w else None, **{k: w.get(k, 0) if w else 0 for k in ("scheduled", "failing", "behind_seconds")}}


@router.get("/monitoring/overview", tags=["monitoring"])
def overview(group_id: int, db: DB, user: Viewer) -> dict:
    check_group(db, user, group_id)

    def count(col, m):
        return dict(db.execute(select(col, func.count()).where(m.group_id == group_id).group_by(col)).all())
    combos: dict[str, int] = {}
    attention = []
    for t in db.scalars(select(Transmission).where(Transmission.group_id == group_id)):
        d = tx_dict(t)
        combos[d["assessment"]["headline"]] = combos.get(d["assessment"]["headline"], 0) + 1
        if any(p.status in ("DOWN", "DEGRADED") for p in t.paths):
            attention.append({k: d[k] for k in ("id", "name", "client", "client_id", "assessment", "paths")})
    order = {"critical": 0, "major": 1, "minor": 2, "none": 3}
    attention.sort(key=lambda x: order[x["assessment"]["severity"]])
    open_alerts = dict(db.execute(select(Alert.severity, func.count()).where(Alert.group_id == group_id, Alert.recovered_at.is_(None)).group_by(Alert.severity)).all())
    return {"devices": count(NetworkDevice.status, NetworkDevice), "paths": count(TransmissionPath.status, TransmissionPath),
            "tunnels": count(WireguardPeer.status, WireguardPeer), "records": count(Transmission.verification_state, Transmission),
            "alerts": open_alerts, "failover": combos, "attention": attention, "monitor": monitor_state(db),
            "last_check": db.scalar(select(func.max(MonitoringCheck.last_checked_at)).where(MonitoringCheck.group_id == group_id))}


@router.get("/monitoring/checks", tags=["monitoring"])
def checks(group_id: int, db: DB, user: Viewer) -> list[dict]:
    check_group(db, user, group_id)
    return [row_dict(c) for c in db.scalars(select(MonitoringCheck).where(MonitoringCheck.group_id == group_id)
                                            .order_by(MonitoringCheck.target_type, MonitoringCheck.target_name).limit(3000))]


@router.get("/monitoring/events", tags=["monitoring"])
def events(group_id: int, db: DB, user: Viewer, before_id: int | None = None, limit: int = 100) -> list[dict]:
    check_group(db, user, group_id)
    q = select(MonitoringEvent).where(MonitoringEvent.group_id == group_id).order_by(MonitoringEvent.id.desc()).limit(min(max(limit, 1), 500))
    if before_id:
        q = q.where(MonitoringEvent.id < before_id)
    return [row_dict(e) for e in db.scalars(q)]


# ---------------------------------------------------------------- assistant and search
def remember(db, user, g: Group, body: AskIn, r: dict) -> int | None:
    """Saves the exchange unless the server or the client account turned this off. Passwords and keys are removed first."""
    tenant = db.get(Tenant, g.tenant_id) if g.tenant_id else None
    if runtime.system(db)["conversation_retention_days"] == 0 or (tenant and not tenant.save_conversations):
        return None
    c = None
    if body.conversation_id:
        c = owned(db, user, Conversation, body.conversation_id, g.id)
        if c.owner_id != user.id:
            raise HTTPException(404, "Conversation not found")
    if not c:
        c = Conversation(group_id=g.id, owner_id=user.id, title=redact(body.question)[:200])
        db.add(c)
        db.flush()
    c.updated_at = now()
    db.add_all([ConversationMessage(group_id=g.id, owner_id=user.id, conversation_id=c.id, role="user", content=redact(body.question)),
                ConversationMessage(group_id=g.id, owner_id=user.id, conversation_id=c.id, role="assistant", content=redact(r["answer"]),
                                    tools=[t["tool"] for t in r["tools"]])])
    db.commit()
    return c.id


def _save_from_chat(db, user, g: Group, body: AskIn, text: str) -> dict:
    r = {"tools": [], "client_ids": [], "extraction": None, "ai": True, "grounded": True, "topologies": [], "secret_removed": False, "save": {"ok": False}}
    if not text:
        r["answer"] = "Nothing was saved, because there is no text. Write it in the same message, for example: Remember that the spare router is in rack B4."
    else:
        r["save"] = memory.save(db, user, g.id, text)  # raises if the database does not confirm it
        r["answer"] = memory.confirmation(r["save"], text)
    try:
        r["conversation_id"] = remember(db, user, g, body, r)
    except SQLAlchemyError:  # the note is safe; only the chat itself was not kept
        db.rollback()
        r["conversation_id"] = None
    return r


@router.post("/assistant/ask", tags=["assistant"])
def ask(group_id: int, body: AskIn, db: DB, user: Asker) -> dict:
    g = check_group(db, user, group_id)
    limiter.hit(f"ai:{user.id}", 30, 300)
    if body.conversation_id and owned(db, user, Conversation, body.conversation_id, group_id).owner_id != user.id:
        raise HTTPException(404, "Conversation not found")
    if (text := memory.wanted(body.question)) is not None:
        return _save_from_chat(db, user, g, body, text)
    question, secrets = redact_count(body.question)
    ctx = tools.Ctx(db, user, group_id)
    db.commit()  # no database connection is held while waiting
    try:
        with aiqueue.model.turn(user.id):
            r = agent.ask(ctx, g, question, [h.model_dump() for h in body.history])
    except ollama.AIError as e:
        raise HTTPException(503, str(e)) from None
    r["secret_removed"] = bool(secrets)
    if secrets:
        r["answer"] += f"\n\n{TYPED}"
    r["conversation_id"] = remember(db, user, g, body, r)
    r["topologies"] = [client_topology(db, t) for t in db.scalars(select(Transmission).where(Transmission.client_id.in_(r["client_ids"][:3])))]
    return r


@router.get("/search", tags=["assistant"])
def search(group_id: int, q: str, db: DB, user: Viewer) -> list[dict]:
    check_group(db, user, group_id)
    key = norm(q)
    if not key:
        return []
    out = []
    for kind, m in (("client", Client), ("device", NetworkDevice), ("location", Location)):
        out += [{"kind": kind, "id": o.id, "name": o.name} for o in db.scalars(select(m).where(m.group_id == group_id).order_by(m.name))
                if key in norm(o.name) or (kind == "client" and key in norm(o.client_code)) or (kind == "device" and q in (o.mgmt_address or ""))][:10]
    return out


# ---------------------------------------------------------------- integrations
@router.get("/integrations/librenms/devices", tags=["integrations"])
def librenms_devices(user: Admin) -> dict:
    if not librenms.enabled():
        return {"enabled": False, "devices": []}
    try:
        return {"enabled": True, "devices": librenms.devices()}
    except librenms.LibreNMSError as e:
        raise HTTPException(502, str(e)) from None


@router.get("/integrations/librenms/ports", tags=["integrations"])
def librenms_ports(hostname: str, user: Admin) -> list[dict]:
    try:
        return librenms.ports(hostname)
    except librenms.LibreNMSError as e:
        raise HTTPException(502, str(e)) from None


@router.get("/integrations/librenms/events", tags=["integrations"])
def librenms_events(user: Admin) -> list[dict]:
    try:
        return librenms.events()
    except librenms.LibreNMSError as e:
        raise HTTPException(502, str(e)) from None
