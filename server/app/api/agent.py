"""Instructions to the agent: give one, follow its progress, read the result."""
import time
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, HTTPException
from pydantic import Field
from sqlalchemy import or_, select

from ..auth.deps import DB, Admin, Viewer, check_group, owned
from ..core.once import OnceRoute
from ..core.ratelimit import limiter
from ..core.redact import take_secrets
from ..models import AgentMessage, AgentTask, Document, Group, now
from ..schemas.api import In
from ..services import agent, chat

router = APIRouter(route_class=OnceRoute, tags=["agent"])


class InstructionIn(In):
    text: str = Field("", max_length=50_000)
    group_id: int | None = None      # empty: the agent finds or creates the network
    document_id: int | None = None
    timezone: str = Field("UTC", max_length=64)   # of the person, for "tomorrow at 9"
    spoken: bool = False                          # the words come from the speech recognition


def shown(t: AgentTask, group: str | None) -> dict:
    return {"id": t.id, "group_id": t.group_id, "group": group or "", "instruction": t.instruction, "status": t.status, "kind": t.kind, "steps": t.steps, "answer": t.answer, "result": t.result, "plan": t.plan, "source": t.source,
            "document_id": t.document_id, "created_at": t.created_at, "started_at": t.started_at, "finished_at": t.finished_at}


def _name(db: DB, user: Viewer, t: AgentTask) -> str:
    return check_group(db, user, t.group_id).name if t.group_id else ""


def _clean(body: InstructionIn) -> tuple[str, list[str]]:
    """Passwords and keys are taken out here, before the text is stored or read by anything else."""
    text, secrets = take_secrets(body.text.strip())
    if body.document_id is None and len(text) < 2:
        raise HTTPException(422, "Write an instruction or a question.")
    if any(len(s) > 2 and s in text for s in secrets):  # the same password a second time, where nothing announces it
        for n, s in sorted(enumerate(secrets, 1), key=lambda x: -len(x[1])):
            if len(s) > 2:
                text = text.replace(s, f"[removed-{n}]")
    return text, secrets


def told(m: AgentMessage, t: AgentTask | None, names: dict[int, str]) -> dict:
    return {"id": m.id, "text": m.instruction, "status": m.status, "kind": m.kind, "answer": m.answer, "result": m.result, "created_at": m.created_at, "finished_at": m.finished_at, "task": shown(t, names.get(t.group_id)) if t else None}


def _told(db: DB, m: AgentMessage) -> dict:
    t = db.get(AgentTask, m.task_id) if m.task_id else None
    return told(m, t, {t.group_id: db.scalar(select(Group.name).where(Group.id == t.group_id))} if t and t.group_id else {})


# ---------------------------------------------------------------- conversation. The AI process serves all of it, because the words are in its memory
@router.post("/agent/messages", status_code=201)
def say(body: InstructionIn, db: DB, user: Viewer) -> dict:
    """One message of the conversation. It is answered at once and beside all tasks. Only if it asks for work a task is created; the message then names it."""
    limiter.hit(f"agent:{user.id}", 60, 300)
    if body.document_id is not None:
        raise HTTPException(422, "A document is organized by a task: POST /api/agent/tasks")
    text, secrets = _clean(body)
    if body.group_id is not None:
        g = check_group(db, user, body.group_id)
    else:
        rows = list(db.scalars(select(Group).where(Group.tenant_id.is_not_distinct_from(user.tenant_id)).order_by(Group.id)))
        g = next((x for x in rows if user.role.name == "admin" or x.id in user.visible_groups), None)
    return _told(db, chat.receive(db, user, g, text, secrets, body.timezone, "voice" if body.spoken else "chat"))


@router.get("/agent/messages")
def messages(db: DB, user: Viewer, group_id: int | None = None, before: datetime | None = None, limit: Annotated[int, Field(ge=1, le=100)] = 30) -> list[dict]:
    """The conversation, the newest first: messages, and the tasks that were given without one (files, older programs). Those have no id, only a task."""
    if group_id is not None:
        check_group(db, user, group_id)

    def of(m, *more):
        q = select(m).where(m.owner_id == user.id, *more).order_by(m.created_at.desc(), m.id.desc()).limit(limit)
        if group_id is not None:
            q = q.where(or_(m.group_id == group_id, m.group_id.is_(None)))
        return list(db.scalars(q.where(m.created_at < before) if before else q))
    said = of(AgentMessage)
    alone = of(AgentTask, ~select(AgentMessage.id).where(AgentMessage.task_id == AgentTask.id).exists())
    tasks_ = {t.id: t for t in db.scalars(select(AgentTask).where(AgentTask.id.in_([m.task_id for m in said if m.task_id])))}
    names = dict(db.execute(select(Group.id, Group.name)).all())
    out = [told(m, tasks_.get(m.task_id), names) for m in said]
    out += [{"id": None, "text": t.instruction, "status": "task", "kind": "task", "answer": "", "result": {}, "created_at": t.created_at, "finished_at": t.finished_at, "task": shown(t, names.get(t.group_id))} for t in alone]
    return sorted(out, key=lambda x: x["created_at"], reverse=True)[:limit]


def _mine(db: DB, user: Viewer, mid: int) -> AgentMessage:
    m = db.get(AgentMessage, mid)
    if not m or m.owner_id != user.id:
        raise HTTPException(404, "Message not found")
    return m


@router.get("/agent/messages/{mid}/live")
def listen(mid: int, db: DB, user: Viewer, after: int = -1) -> dict:
    """The answer while it is written. Waits until there is more than the client has, at most ten seconds. {"done": true, "message"} at the end."""
    _mine(db, user, mid)
    db.rollback()
    until = time.monotonic() + 10
    while (x := agent.live.get(-mid)) and time.monotonic() < until:
        if x["n"] > after and (x["text"] or after < 0):
            return {"done": False, "n": x["n"], "text": x["text"]}
        time.sleep(0.03)
    db.expire_all()
    m = _mine(db, user, mid)
    return {"done": False, "n": after, "text": None} if m.status == "answering" else {"done": True, "message": _told(db, m)}


@router.post("/agent/messages/{mid}/cancel")
def hush(mid: int, db: DB, user: Viewer) -> dict:
    m = _mine(db, user, mid)
    chat.cancel(db, m)
    db.refresh(m)
    return _told(db, m)


@router.get("/agent/speed")
def speed(_: Admin) -> dict:
    """How long messages waited and how long the model thought, apart from each other."""
    return chat.measured()


# ---------------------------------------------------------------- tasks
@router.post("/agent/tasks", status_code=201)
def give(body: InstructionIn, db: DB, user: Viewer) -> dict:
    """Work. Passwords and keys are encrypted until it has put them in place."""
    limiter.hit(f"agent:{user.id}", 60, 300)
    waiting = len(db.scalars(select(AgentTask.id).where(AgentTask.owner_id == user.id, AgentTask.status == "pending")).all())
    if waiting >= 10:
        raise HTTPException(429, "Ten of your instructions are still waiting. Wait until some of them are finished.")
    text, secrets = _clean(body)
    if body.document_id is not None:
        d = owned(db, user, Document, body.document_id)
        g, note, text = check_group(db, user, d.group_id), "", text or f"Organize the document {d.filename}"
    else:
        g, note = agent.choose_group(db, user, text, body.group_id)
    t = agent.submit(db, user, g, text, secrets, note, body.document_id, body.timezone, "voice" if body.spoken else "chat")
    return shown(t, g.name if g else "")


@router.get("/agent/tasks")
def tasks(db: DB, user: Viewer, group_id: int | None = None, before_id: int | None = None, limit: Annotated[int, Field(ge=1, le=100)] = 30) -> list[dict]:
    """The person's own instructions, the newest first."""
    q = select(AgentTask, Group.name).outerjoin(Group, AgentTask.group_id == Group.id).where(AgentTask.owner_id == user.id).order_by(AgentTask.id.desc()).limit(limit)
    if group_id is not None:
        check_group(db, user, group_id)
        q = q.where(or_(AgentTask.group_id == group_id, AgentTask.group_id.is_(None)))
    if before_id:
        q = q.where(AgentTask.id < before_id)
    return [shown(t, g) for t, g in db.execute(q)]


@router.get("/agent/tasks/{tid}")
def task(tid: int, db: DB, user: Viewer) -> dict:
    t = db.get(AgentTask, tid)
    if not t or t.owner_id != user.id:
        raise HTTPException(404, "Instruction not found")
    return shown(t, _name(db, user, t))


@router.get("/agent/live/{tid}")
def follow(tid: int, db: DB, user: Viewer, after: int = -1) -> dict:
    """The answer while it is written. Waits until there is more than the client has (after), at most ten seconds.

    {"done": false, "n", "text", "steps", "kind"}, or {"done": true, "task"}. The AI process serves it, because the words are in its memory."""
    t = db.get(AgentTask, tid)
    if not t or t.owner_id != user.id:
        raise HTTPException(404, "Instruction not found")
    until = time.monotonic() + 10
    while True:
        db.expire_all()
        t = db.get(AgentTask, tid)
        if t.status not in ("pending", "running"):
            return {"done": True, "task": shown(t, _name(db, user, t))}
        db.rollback()   # nothing of the database is held while waiting
        check = time.monotonic() + 1
        while time.monotonic() < check:
            x = agent.live.get(tid)
            if x and x["n"] > after:
                time.sleep(0.05)
                return {"done": False, "n": x["n"], "text": x["text"], "steps": x["steps"], "kind": x["kind"]}
            if not x and after >= 0:
                break       # finished a moment ago: the record has the result
            time.sleep(0.05)
        if time.monotonic() > until:
            return {"done": False, "n": after, "text": None, "steps": None, "kind": ""}


@router.post("/agent/tasks/{tid}/cancel")
def cancel(tid: int, db: DB, user: Viewer) -> dict:
    """A waiting instruction is taken back. A running one stops before its next step; what was already confirmed stays."""
    t = db.scalar(select(AgentTask).where(AgentTask.id == tid, AgentTask.owner_id == user.id).with_for_update())
    if not t:
        raise HTTPException(404, "Instruction not found")
    if t.status == "pending":
        t.status, t.answer, t.sealed, t.finished_at = "cancelled", "Taken back before it began. Nothing was changed.", "", now()
    elif t.status == "running":
        t.pending = {**(t.pending or {}), "stop": True}
    db.commit()
    return shown(t, _name(db, user, t))
