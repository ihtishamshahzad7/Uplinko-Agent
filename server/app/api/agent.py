"""Instructions to the agent: give one, follow its progress, read the result."""
from typing import Annotated

from fastapi import APIRouter, HTTPException
from pydantic import Field
from sqlalchemy import or_, select

from ..auth.deps import DB, Viewer, check_group, owned
from ..core.once import OnceRoute
from ..core.ratelimit import limiter
from ..core.redact import take_secrets
from ..models import AgentTask, Document, Group, now
from ..schemas.api import In
from ..services import agent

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


@router.post("/agent/tasks", status_code=201)
def give(body: InstructionIn, db: DB, user: Viewer) -> dict:
    """Passwords and keys are taken out and encrypted here, before the text is stored or read by anything else."""
    limiter.hit(f"agent:{user.id}", 60, 300)
    waiting = len(db.scalars(select(AgentTask.id).where(AgentTask.owner_id == user.id, AgentTask.status == "pending")).all())
    if waiting >= 10:
        raise HTTPException(429, "Ten of your instructions are still waiting. Wait until some of them are finished.")
    text, secrets = take_secrets(body.text.strip())
    if body.document_id is None and len(text) < 2:
        raise HTTPException(422, "Write an instruction or a question.")
    if any(len(s) > 2 and s in text for s in secrets):  # the same password a second time, where nothing announces it
        for n, s in sorted(enumerate(secrets, 1), key=lambda x: -len(x[1])):
            if len(s) > 2:
                text = text.replace(s, f"[removed-{n}]")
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
