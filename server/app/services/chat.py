"""The conversation: a path of its own beside the tasks.

A message is answered here, at once, by a thread that does nothing else. It is never put among the tasks, so it does not wait for them and does not
look like one. Only if the words ask for work (planning, tools, changes, reading devices) a task is created, and the message points to it.

Each message is one of these:
  talk   greetings, introductions, replies, general knowledge: the fast model answers, with what was said before
  look   a question that the stored records answer: they are read, no model is needed
  keep   a fact about the person or its work: it is acknowledged, and the person is asked whether to keep it. Nothing is saved silently, nothing is forgotten silently
  task   everything else"""
import json
import logging
import re
import time
from typing import Any

from fastapi import HTTPException
from sqlalchemy import func, select, update
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from ..ai_engine import ollama
from ..auth.deps import check_group, scoped
from ..core import aiqueue
from ..core.redact import redact
from ..database.session import session, system_session
from ..models import AgentMessage, AgentTask, Group, Note, User, now
from . import agent, assistant, intake, words

log = logging.getLogger("uplinko.agent")
CHOICES = ["Yes, remember it", "No"]


def receive(db: Session, user: User, g: Group | None, text: str, secrets: list[str], timezone: str, source: str) -> AgentMessage:
    """Stores the message and starts on it in the same moment."""
    came = time.monotonic()
    db.execute(select(func.pg_advisory_xact_lock(7_000_000 + user.id)))
    if not secrets and (same := db.scalar(select(AgentMessage).where(AgentMessage.owner_id == user.id, AgentMessage.status == "answering", AgentMessage.instruction == text).order_by(AgentMessage.id.desc()).limit(1))):
        db.commit()
        return same        # sent twice while the first is still being answered
    m = AgentMessage(group_id=g.id if g else None, owner_id=user.id, source=source, instruction=text)
    db.add(m)
    db.commit()
    mid, uid = m.id, user.id
    agent.live[-mid] = {"n": 0, "text": "", "steps": [], "kind": ""}
    try:
        # The passwords stay in the memory of this process until the task has them, encrypted.
        aiqueue.talk.put(uid, lambda: _answer(mid, uid, text, secrets, timezone, source, came))
    except HTTPException:
        agent.live.pop(-mid, None)
        db.delete(m)
        db.commit()
        raise
    return m


def interrupted() -> None:
    """When the AI process starts: what was being answered when it ended has no answer any more."""
    with system_session() as db:
        db.execute(update(AgentMessage).where(AgentMessage.status == "answering").values(status="failed", finished_at=now(), answer="The server was restarted before I could answer. Write it again."))
        db.commit()


def cancel(db: Session, m: AgentMessage) -> None:
    if x := agent.live.get(-m.id):
        x["stop"] = True
    db.execute(update(AgentMessage).where(AgentMessage.id == m.id, AgentMessage.status == "answering").values(status="cancelled", answer="Stopped.", finished_at=now()))
    db.commit()


def _answer(mid: int, uid: int, text: str, secrets: list[str], timezone: str, source: str, came: float) -> None:
    begun, requests, job, values = time.monotonic(), [], None, {}
    ollama.trace.set(requests)
    status, answer, kind, task = "failed", "", "chat", None
    try:
        if agent._cancelled(-mid):
            return
        with session() as db:
            user = db.get(User, uid)
            if not user or not user.is_active:
                raise agent.Stop("This account is not active any more.")
            scoped(db, user)
            m = db.get(AgentMessage, mid)
            g = check_group(db, user, m.group_id) if m.group_id else None
            job = agent.Job(-mid, db, user, g, secrets)
            job.light, job.text, job.since, job.local = True, text, m.created_at, now().astimezone(assistant.zone(timezone))
            job.memory = assistant.recall(db, uid, g.id if g else None, m.created_at)
            try:
                kind, status, answer = _handle(job, text)
            except agent.Deeper:
                kind, job.route = "task", "look"
            if kind == "task" and not agent._cancelled(-mid):
                # Only now a network may be chosen or created for it, as the words say.
                g, note = agent.choose_group(db, user, text, g.id if g else None)
                t = agent.submit(db, user, g, text, secrets, note, None, timezone, source, job.route)
                task, status, answer = t.id, "task", ""
                values["group_id"] = g.id if g else None
    except agent.Stop as e:
        status, answer = "cancelled" if agent._cancelled(-mid) else "failed", str(e)
    except HTTPException as e:
        answer = e.detail if isinstance(e.detail, str) else "The message could not be answered."
    except SQLAlchemyError:
        log.exception("Message %s: database error", mid)
        answer = "The database did not answer, so nothing was done with this message. Write it again."
    except Exception:
        log.exception("Message %s failed", mid)
        answer = "Something went wrong on the server, so I have no answer. The details are in the server log."
    finally:
        first = agent.live.get(-mid, {}).get("first")
        end = time.monotonic()
        times = {"queue": round(begun - came + (job.waited if job else 0), 2), "first": round((first or end) - came, 2), "seconds": round(end - came, 2), "model": round(sum(r["seconds"] for r in requests), 2)}
        result: dict[str, Any] = {**times, "ai": requests[-6:], **({"sources": sorted(job.sources), "choices": job.choices, "focus": job.focus, "waiting": bool(job.pending)} if job else {})}
        with system_session() as db:
            db.execute(update(AgentMessage).where(AgentMessage.id == mid, AgentMessage.status == "answering").values(
                status=status, kind=kind, answer=redact(answer), task_id=task, finished_at=now(), pending=json.loads(redact(json.dumps(job.pending))) if job else {}, result=json.loads(redact(json.dumps(result, default=str))), **values))
            db.commit()
        agent.live.pop(-mid, None)
        log.info("Message %s: %s%s, waited %.2f s, model %.2f s, first words after %.2f s, complete after %.2f s%s", mid, kind, f" {task}" if task else "", times["queue"], times["model"], times["first"], times["seconds"], f" ({status})" if status not in ("answered", "task") else "")


def _handle(job: agent.Job, text: str) -> tuple[str, str, str]:
    """(kind, status, answer). kind "task": it is work, and nothing has been done about it here."""
    if job.secrets or len(text) > 1500:
        return "task", "", ""
    job.step("Reading the message")
    devices, here = job.devices() if job.g else [], [job.g.name] if job.g else []
    if job.memory.pending:
        steps, rest, end = assistant.continued(job, text)
        if end:
            if job.memory.pending.get("type") == "note":      # "no": it is not offered again
                job.db.execute(update(AgentMessage).where(AgentMessage.owner_id == job.user.id, AgentMessage.kind == "keep", AgentMessage.id == job.memory.recent[0].id).values(kind="chat", pending={}))
                job.db.commit()
                return "chat", "answered", "All right, I will not keep it."
            return "chat", "answered", end
        if steps is not None or rest != text:
            return "task", "", ""
    if words.talk(text):
        return _said(job, text)
    text = words.without_greeting(text)
    steps, rest = assistant.by_rules(text, job.local, devices)
    if steps:
        return "task", "", ""
    r = intake.read(text, devices, here)
    if r.kind == "chat":
        return _said(job, text)
    if r.kind in ("help", "refuse", "delete"):
        status, answer = agent._network(job, text, r)
        return "chat" if r.kind == "help" else "question", "answered" if status != "failed" else "failed", answer
    only_words = r.kind == "store" and bool(r.rest) and not (r.devices or r.links or r.vlans or r.lans or r.wireguard or r.unplaced or r.collect)
    if r.kind != "question" and not only_words:
        return "task", "", ""
    if only_words and _introduction(text, r):
        return _keep(job, text)
    if r.kind == "question" and words.ORGANIZATION_Q.search(text) and not r.names:
        route = "look"
    else:
        route = agent._sort(job, text, r, only_words) or ("look" if r.kind == "question" else "task")
    job.route = route if route == "work" else ""
    if route == "talk":
        return _said(job, text)
    if route == "keep":
        return _keep(job, text)
    if route == "look":
        if r.kind != "question":
            r = intake.read(text.rstrip(" .!") + "?", devices, here)
        if job.g is None:
            if words.ORGANIZATION_Q.search(text):
                return "question", "answered", assistant.organization(job.db, None, job.user)
            if before := assistant.said_before(job.db, job.user.id, text, job.local, job.since):
                return "question", "answered", before
            return _said(job, text, "Nothing is stored yet. If the question is about the person's own network or records, say so, and ask it to tell you about a device first.")
        status, answer = agent._question(job, text, r)
        return "question", "answered" if status == "completed" else status, answer
    return "task", "", ""


def _introduction(text: str, r: intake.Read) -> bool:
    """"Founder of Uplinko Tech": a person about itself. Too short for a rule about sentences, and too useful to be lost as small talk."""
    return not r.names and len(text) < 200 and words.ROLE.search(text) is not None and not words.REQUEST.search(text) and not agent._ASKS.search(text)


def _said(job: agent.Job, text: str, what: str = "") -> tuple[str, str, str]:
    status, answer = agent._talk(job, text, what)
    return "chat", status, answer


def _keep(job: agent.Job, text: str) -> tuple[str, str, str]:
    """Takes note of a fact in words and asks. The fact waits in this message until the person answers; until then it is used in the conversation."""
    fact = text.strip().rstrip(".! ")
    if words.ROLE.match(fact) and not re.match(r"(?:I|we|my|our)\b", fact, re.I):
        fact = f"I am {fact[0].lower()}{fact[1:]}"     # so that it is a sentence when it is read next month
    if job.db.scalar(select(Note.id).where(Note.owner_id == job.user.id, func.lower(Note.body) == fact.lower()).limit(1)):
        job.sources.add("your notes")
        return "chat", "answered", "Yes, I have that in your notes already."
    job.pending, job.choices = {"type": "note", "text": fact}, CHOICES
    job.sources.add("your words")
    # Said with the person's own words and not by the model: a small one mixes up "I" and "you", and a wrong fact must not be what a yes confirms.
    if words.ROLE.search(fact) and re.match(r"(?:I|we|my|our)\b", fact, re.I) and "\n" not in fact:
        return "keep", "answered", f"Understood, {_to_you(fact)}. Shall I remember that?"
    return "keep", "answered", f"Understood. Shall I remember this for you?\n“{fact}”"


def _to_you(fact: str) -> str:
    """"I am founder of ..." -> "you are founder of ...". """
    out = re.sub(r"\b(?:I\s+am|I'm|we\s+are|we're)\b", "you are", fact, flags=re.I)
    out = re.sub(r"\b(?:I|we)\b", "you", out, flags=re.I)
    return re.sub(r"\b(?:my|our)\b", "your", out, flags=re.I)


def measured(hours: int = 24) -> dict:
    """Waiting and thinking of the last day, apart from each other, over all people. Only numbers leave this function, no words."""
    with system_session() as db:
        return _measured(db, hours)


def _measured(db: Session, hours: int) -> dict:
    rows = [x for x in db.scalars(select(AgentMessage.result).where(AgentMessage.finished_at > func.now() - func.make_interval(0, 0, 0, 0, hours), AgentMessage.status == "answered").order_by(AgentMessage.id.desc()).limit(500)) if x and "first" in x]

    def middle(k: str, part: float) -> float | None:
        v = sorted(x.get(k, 0) for x in rows)
        return v[min(len(v) - 1, int(len(v) * part))] if v else None
    waiting = db.scalar(select(func.count()).select_from(AgentTask).where(AgentTask.status == "pending"))
    return {"messages": len(rows), **{k: {"median": middle(k, .5), "slowest_tenth": middle(k, .9)} for k in ("queue", "model", "first", "seconds")},
            "now": {"conversation": aiqueue.talk.state(), "fast_model": aiqueue.fast.state(), "strong_model": aiqueue.model.state(), "tasks_waiting": waiting}}

