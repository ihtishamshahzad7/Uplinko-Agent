"""Carries out one instruction, from the words to the stored and confirmed result.

understand -> look at what is stored -> store what the person said -> find what is missing -> read the devices that may be read -> store -> report.
Every step uses what exists elsewhere in the program: the connectors read, the schedule makes sure that a device is read once at a time, the
change history keeps old values. The language model only helps to understand free text; it stores nothing and it is not needed for the rest."""
import json
import logging
import re
import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta
from typing import Any

import psycopg
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import func, or_, select, update
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from ..ai_engine import agent as chat_agent
from ..ai_engine import ollama, planner, profile, tools
from ..auth.deps import check_group, permissions, scoped
from ..connectors import icmp
from ..core import aiqueue
from ..core.config import get_settings
from ..core.crypto import decrypt, encrypt
from ..core.net import is_authorized
from ..core.redact import has_secret, redact
from ..database.session import session, system_session
from ..models import (
    AgentTask,
    Alert,
    DeviceCredential,
    DeviceGroup,
    DeviceInterface,
    DeviceLink,
    Document,
    Group,
    IpAddress,
    Location,
    NetworkDevice,
    Note,
    Reminder,
    Secret,
    User,
    Vlan,
    WireguardPeer,
    WireguardSite,
    now,
)
from ..monitoring import scheduler
from ..schemas.api import DeviceIn, PeerIn, SiteIn
from ..transmission.drafts import norm
from ..transmission.service import find_interface, verify_group
from ..wireguard import status as wg
from . import answers, assistant, diagnose, intake, links, meaning, records, words
from .answers import at, count, gaps
from .audit import audit, diff, row_dict

log = logging.getLogger("uplinko.agent")
LEASE = timedelta(minutes=20)
READERS = 4
SECOND_READING = 6.0   # seconds between two readings, so that traffic can be calculated
UNNAMED = "name not given"
HELP = """Write or say what you want in your own words, also several things at once. For example:
- Create a group called Core, code C01, location Lahore. Put Core-R1 into it.
- Add MikroTik router Core-R1 at 10.0.0.1, and then its API login
- SW-1 port 24 is connected to Core-R1 ether2. Backup of Core-R1 is Core-R2.
- Collect and organize all information about my network
- Which devices are down? Why is SW-1 down, and what should I check?
- Remember that the spare router is in rack B4. Remind me on Friday at 5 pm to test the generator.
I store it on the server, read the devices, keep checking them and tell you here when one goes down. Passwords are encrypted before anything else happens."""


class Stop(Exception):
    """Ends the task with a message for the person."""


class Job:
    def __init__(self, tid: int, db: Session, user: User, g: Group | None, secrets: list[str]):
        self.tid, self.db, self.user, self.g, self.secrets = tid, db, user, g, secrets
        self.steps: list[dict] = []
        self.saved: list[dict] = []            # {kind, name, action, id, detail}
        self.lines: list[str] = []
        self.questions: list[str] = []
        self.problems: list[str] = []
        self.missing: list[dict] = []
        self.read: list[dict] = []
        self.verify: list[tuple[Any, int]] = []
        self.focus: int | None = None
        self.told: list[str] = []              # what the assistant's own steps did, in sentences
        self.plan: list[dict] = []
        self.pending: dict = {}                # the question that stays open after this task
        self.choices: list[str] = []
        self.new_network = False               # this instruction created the network
        self.confirmed = False                 # the person said yes to the question of the task before
        self.memory = assistant.Memory()
        self.local = self.since = now()        # since: when the words were written; what came later is not "before"
        self.light = False                     # a message of a conversation: answers from records at once, and hands everything that takes longer to a task
        self.route = ""                        # what the conversation found this to be, before it became a task
        self.waited = 0.0                      # seconds in the line of a model
        self.text = ""
        self.ai_problem = ""                   # why the AI model could not help
        self.sources: set[str] = set()
        self.may = permissions(user)

    def step(self, text: str) -> None:
        self.done()
        if self.db is not None and _cancelled(self.tid):
            raise Stop("Stopped, as you asked. What was finished before stays saved.")
        self.steps.append({"text": text, "state": "running", "detail": ""})
        self.push()

    def detail(self, text: str) -> None:
        self.steps[-1]["detail"] = text
        self.push()

    def done(self, detail: str | None = None, state: str = "done") -> None:
        if self.steps and self.steps[-1]["state"] == "running":
            self.steps[-1]["state"] = state
            if detail is not None:
                self.steps[-1]["detail"] = detail
            self.push()

    def push(self) -> None:
        _update(self.tid, steps=[dict(s) for s in self.steps], lease_until=now() + LEASE)

    def need(self, permission: str, what: str) -> None:
        if permission not in self.may:
            raise Stop(f"Your account may not {what}. Nothing was changed. Ask the administrator.")

    def keep(self, obj: Any, kind: str, name: str, action: str, detail: str = "") -> None:
        self.saved.append({"kind": kind, "name": name, "action": action, "id": obj.id, "detail": detail})
        if action != "already stored":
            self.verify.append((type(obj), obj.id))


    # ---- used by the assistant's steps
    def plan_step(self, s: Any, by: str) -> dict:
        self.plan.append({"tool": s.tool, "args": json.loads(redact(s.model_dump_json(exclude_defaults=True, exclude={"tool"}))), "by": by, "state": "running", "result": ""})
        _update(self.tid, plan=self.plan)
        return self.plan[-1]

    def devices(self) -> list[str]:
        return list(self.db.scalars(select(NetworkDevice.name).where(NetworkDevice.group_id == self.g.id)))

    def confirm(self, o: Any) -> None:
        """Commits and reads the record back in a new transaction. Only then may the answer say that it is stored."""
        model, i, name = type(o), o.id, o.name if hasattr(o, "name") else o.title
        self.db.commit()
        self.db.expire_all()
        if self.db.scalar(select(model.id).where(model.id == i)) is None:
            raise Stop(f"The database did not confirm {name}. Look at the records before you repeat the instruction.")
        self.verify = [v for v in self.verify if v != (model, i)]

    def note(self, text: str, shared: bool, scope: str, category: str, said: str = "") -> Note:
        n = _save_note(self, text, shared, scope, category, said)
        self.confirm(n)
        return n

    def store(self, r: intake.Read) -> list[int]:
        return _store(self, r)

    def network(self, r: intake.Read) -> None:
        """One step for the network rules. Its report becomes a part of the answer."""
        if r.kind in ("monitor", "unmonitor"):
            self.told.append(_monitor(self, r, r.kind == "monitor")[1])
            return
        ids = _store(self, r)
        if r.collect or ids:
            ids = _collect(self, r, ids)
        questions, self.questions = self.questions, []
        self.told.append(_finish(self, r, ids)[1])
        self.questions = questions + self.questions
        for s in self.saved:
            s["told"] = True
        self.read, self.missing, self.lines, self.problems = [], [], [], []

    def talk(self, text: str) -> str:
        return _talk(self, text)[1]

    def reply(self, question: str) -> str:
        return _question(self, question, intake.read(question if question.rstrip().endswith("?") else question + "?", self.devices(), [self.g.name]))[1]


# What a running task has written so far. It lives in the memory of the AI process, which also answers the clients that wait for it, so that
# words appear while the model writes them, without a database write for each.
live: dict[int, dict] = {}


class Deeper(Exception):  # noqa: N818  not an error: the message needs more than a conversation may take
    pass


def _show(job: Job, behind: str = "") -> Callable[[str], None]:
    """Hands the text of the model to the waiting client, and stops the model if the person pressed Stop."""
    looked = time.monotonic()

    def show(text: str) -> None:
        nonlocal looked
        if job.tid in live:
            live[job.tid]["text"] = redact(text) + behind
            live[job.tid]["n"] += 1
            if text.strip():
                live[job.tid].setdefault("first", time.monotonic())
        if time.monotonic() - looked > (0 if job.light else 0.7):
            looked = time.monotonic()
            if _cancelled(job.tid):
                raise Stop("Stopped, as you asked. What was finished before stays saved.")
    return show


def _cancelled(tid: int) -> bool:
    if tid < 0:    # a message of a conversation. Its progress is in the memory of this process only, under its number with a minus
        return bool(live.get(tid, {}).get("stop"))
    with system_session() as db:
        return bool((db.scalar(select(AgentTask.pending).where(AgentTask.id == tid)) or {}).get("stop"))


def _update(tid: int, **values: Any) -> None:
    """Progress is written in a transaction of its own, so that it is visible while the work itself is not finished."""
    if tid > 0:
        with system_session() as db:
            db.execute(update(AgentTask).where(AgentTask.id == tid).values(**values))
            db.commit()
    if (x := live.get(tid)) and (new := {k: v for k, v in values.items() if k in ("steps", "kind")}):
        x.update(new)
        x["n"] += 1


# ---------------------------------------------------------------- giving an instruction
def choose_group(db: Session, user: User, text: str, group_id: int | None) -> tuple[Group | None, str]:
    """The network that an instruction belongs to. Records of different networks are never mixed, so an unknown name is not guessed."""
    visible = list(db.scalars(select(Group).order_by(Group.id)))
    if user.role.name != "admin":
        visible = [g for g in visible if g.id in user.visible_groups]
    here = next((g for g in visible if g.id == group_id), None)
    if group_id is not None and here is None:
        raise HTTPException(404, "Group not found")
    text = words.without_greeting(text)
    name, new = intake.network_name(text, [g.name for g in visible])
    if here and not new and norm(name or "") == norm("My network") and not re.search(r"\b(?:called|named|network\s+my\s+network|[\"'“]my\s+network)", text, re.I):
        return here, ""  # "collect my network information" means the one that is open, also if another one has the name "My network"
    if here and name and not new and assistant.find(db, here.id, DeviceGroup, name):
        return here, ""  # a group inside the open network has this name
    if name:
        # The network that is open wins, then one of the same account; names can repeat between accounts.
        same = sorted((g for g in visible if norm(g.name) == norm(name) or norm(g.name) == norm(re.sub(r"\s*network$", "", name, flags=re.I))),
                      key=lambda g: (g is not here, g.tenant_id != (here.tenant_id if here else user.tenant_id)))
        if same:
            return same[0], ""
    r = intake.read(text, [], [g.name for g in visible])
    stores = bool(r.devices or r.links or r.vlans or r.lans or r.wireguard)
    if here and not (name and (new or stores)):
        return here, f"There is no network called {name}. I used {here.name}, which is open. To keep it apart, say: Create a new network called {name}." if name else ""
    own = [g for g in visible if g.tenant_id == user.tenant_id]
    if here is None and not name and r.kind in ("chat", "help", "question"):
        return (own[0] if own else None), ""  # talk and questions create nothing
    # staff never land in the network of a client account by accident
    if not name and own and group_id is None:
        return own[0], f"No network was selected. I used {own[0].name}."
    if "groups.manage" not in permissions(user):
        if here:
            return here, f"There is no network called {name}, and your account may not create one. I used {here.name}."
        raise HTTPException(409, "No network is assigned to you yet. Ask the administrator.")
    g = Group(name=(name or "My network")[:120], tenant_id=user.tenant_id, authorized_networks=[], custom={})
    db.add(g)
    db.flush()
    audit(db, user, "create", g, group_id=g.id, after=row_dict(g))
    db.commit()
    scoped(db, user)  # a client account sees exactly its own networks, so the new one has to be added to the session
    return db.get(Group, g.id), f"I created the network {g.name}."


def submit(db: Session, user: User, g: Group | None, text: str, secrets: list[str], note: str, document_id: int | None, timezone: str = "UTC", source: str = "chat", route: str = "") -> AgentTask:
    """The same words while the first instruction is still open are the same instruction, sent twice. With a password in them they are not compared, because it is not visible here."""
    db.execute(select(func.pg_advisory_xact_lock(7_000_000 + user.id)))    # two requests at the same moment
    if not secrets and document_id is None and (same := db.scalar(select(AgentTask).where(AgentTask.owner_id == user.id, AgentTask.status.in_(("pending", "running")), AgentTask.instruction == text, AgentTask.group_id == (g.id if g else None),
                                                                                       AgentTask.created_at > now() - timedelta(minutes=10)).order_by(AgentTask.id.desc()).limit(1))):
        db.commit()
        return same
    t = AgentTask(group_id=g.id if g else None, owner_id=user.id, source=source, source_ref=route, timezone=timezone, instruction=text, sealed=encrypt(json.dumps(secrets)) if secrets else "", document_id=document_id,
                  result={"note": note} if note else {})
    db.add(t)
    db.execute(select(func.pg_notify("agent_tasks", "")))   # wakes the AI process at the moment of the commit
    db.commit()
    return t


# ---------------------------------------------------------------- running
def claim(db: Session) -> int | None:
    """The oldest waiting task of a person who has none running, apart from long ones. A task whose process died is taken up again."""
    t = now()
    running = (AgentTask.status == "running") & (AgentTask.lease_until >= t)
    # One piece of work at a time, in order. Beside it, up to two that only wait for devices.
    busy = select(AgentTask.owner_id).where(running, AgentTask.owner_id.is_not(None)).group_by(AgentTask.owner_id).having(or_(func.count().filter(AgentTask.lane != "long") > 0, func.count() > 2))
    q = (select(AgentTask).where(or_((AgentTask.status == "pending") & AgentTask.owner_id.not_in(busy), (AgentTask.status == "running") & (AgentTask.lease_until < t)))
         .order_by(AgentTask.id).limit(1).with_for_update(skip_locked=True))
    a = db.scalar(q)
    if not a:
        db.commit()
        return None
    a.status, a.attempts, a.started_at, a.lease_until = "running", a.attempts + 1, a.started_at or t, t + LEASE
    db.commit()
    return a.id


def run(tid: int) -> None:
    with system_session() as s:
        t = s.get(AgentTask, tid)
        if not t:
            return
        owner, gid, text, note, doc, tz = t.owner_id, t.group_id, t.instruction, (t.result or {}).get("note", ""), t.document_id, t.timezone
        since, route = t.created_at, t.source_ref
        secrets, attempts = json.loads(decrypt(t.sealed)) if t.sealed else [], t.attempts
    if attempts > 3:
        _update(tid, status="failed", finished_at=now(), sealed="", answer="This instruction was interrupted three times, so it was given up. Give it again.")
        return
    job, status, answer, began = None, "failed", "", time.monotonic()
    live[tid] = {"n": 0, "text": "", "steps": [], "kind": ""}
    requests: list[dict] = []
    ollama.trace.set(requests)
    try:
        with session() as db:
            user = db.get(User, owner) if owner else None
            if not user or not user.is_active:
                raise Stop("The account that gave this instruction is not active any more.")
            scoped(db, user)
            job = Job(tid, db, user, check_group(db, user, gid) if gid else None, secrets)
            job.route = route if route in ("look", "work") else ""
            job.new_network = note.startswith("I created the network")
            job.local, job.text, job.since, job.memory = now().astimezone(assistant.zone(tz)), text, since, assistant.recall(db, user.id, gid, since)
            status, answer = _carry_out(job, text, doc)
    except Stop as e:
        answer = str(e)
    except HTTPException as e:
        answer = e.detail if isinstance(e.detail, str) else "The instruction could not be carried out."
    except SQLAlchemyError:
        log.exception("Task %s: database error", tid)
        answer = "The database did not confirm the change, so nothing of this step was saved. Give the instruction again."
    except Exception:
        log.exception("Task %s failed", tid)
        answer = "Something went wrong on the server, so the instruction was not finished. The details are in the server log."
    result: dict = {"note": note} if note else {}
    if job:
        job.done(state="done" if status != "failed" else "failed")
        result |= {"saved": job.saved[:300], "read": job.read, "missing": job.missing[:100], "questions": job.questions, "problems": job.problems, "focus": job.focus, "sources": sorted(job.sources), "choices": job.choices, "waiting": bool(job.pending), "ai": requests[-12:], "queue": round(job.waited, 2), "seconds": round(time.monotonic() - began, 1)}
    _update(tid, status=status, answer=redact((note + "\n" if note else "") + answer), result=json.loads(redact(json.dumps(result, default=str))), plan=job.plan if job else [], pending=json.loads(redact(json.dumps(job.pending))) if job else {}, sealed="", finished_at=now(), lease_until=None)
    live.pop(tid, None)


def _carry_out(job: Job, text: str, document_id: int | None) -> tuple[str, str]:
    g = job.g
    job.step("Understanding the instruction")
    if document_id is not None:
        return _document(job, document_id, text)
    if g is None:  # no network exists yet, and nothing is asked for that needs one
        _update(job.tid, kind="chat")
        job.done("conversation")
        return _talk(job, text)
    steps, text, end = assistant.continued(job, text)
    if end:
        job.done("the answer to my question")
        return "answered", end
    text = words.without_greeting(text)
    by = "rules"
    if steps is None:
        steps, text = assistant.by_rules(text, job.local, job.devices())
    r = None
    if text:
        r = intake.read(text, job.devices(), [g.name])
        only_words = r.kind == "store" and r.rest and not (r.devices or r.links or r.vlans or r.lans or r.wireguard or r.unplaced or r.collect)
        route = "" if steps else job.route or _sort(job, text, r, bool(only_words))
        if route == "talk":
            _update(job.tid, kind="chat")
            job.done("conversation")
            return _talk(job, text)
        if route == "keep" and only_words:
            return _network(job, text, r)
        if route == "look" and r.kind == "store":
            r = intake.read(text.rstrip(" .!") + "?", job.devices(), [g.name])
        elif only_words or route == "work" or (r.kind == "question" and not steps and _foreign(text)):
            more, by, r = _plan(job, text, r)
            steps += more
    if steps:
        _update(job.tid, kind="workflow" if len(steps) > 1 or r else steps[0].tool[:12])
        job.done(f"{'the AI model planned' if by == 'model' else 'understood'} {count(len(steps) + bool(r), 'step')}, network {g.name}")
        # What others refer to is created first; what refers to devices comes after them.
        first = [s for s in steps if s.tool.startswith("create_")]
        job.step("Carrying out the steps")
        assistant.run(job, first, by, text or job.text)
        status = "completed"
        if r:
            mine, job.questions = job.questions, []
            status, answer = _network(job, text, r)   # its report holds its own questions
            for s in job.saved:
                s["told"] = True
            job.told.append(answer)
            theirs, job.questions = job.questions, mine
            if job.steps[-1]["state"] != "running":
                job.step("Carrying out the remaining steps")
        assistant.run(job, [s for s in steps if s not in first], by, text or job.text)
        job.done()
        asked = job.questions
        out = [*job.told, *([f"Please note: {p}" for p in job.problems] if not r else [])]
        if asked:
            out.append("I need to know:\n" + "\n".join(f"- {q}" for q in asked) if len(asked) > 1 or out else asked[0])
        if r:
            job.questions = [*theirs, *asked]
        if not r and all(x.tool in ("answer", "chat") for x in steps):
            return "failed" if job.ai_problem else "answered", "\n\n".join(x for x in out if x)
        return "partial" if job.questions or status not in ("completed", "answered") or job.problems else "completed", "\n\n".join(x for x in out if x)
    return _network(job, text, r)


def _network(job: Job, text: str, r: intake.Read) -> tuple[str, str]:
    g = job.g
    kinds = {"question": "a question", "collect": "collect and organize", "store": "information to store", "monitor": "monitoring", "unmonitor": "stop monitoring", "note": "something to remember", "chat": "conversation", "help": "a question about what I can do",
             "config": "a device configuration", "rename": "rename a device"}
    if not job.told:
        _update(job.tid, kind=r.kind[:12])
    if r.kind != "chat":
        job.plan.append({"tool": r.kind, "args": {}, "by": "rules", "state": "done", "result": ""})
    job.done(f"{kinds.get(r.kind, 'a request')}, network {g.name}")
    if r.kind == "chat":
        return _talk(job, text)
    if r.kind == "help":
        status, answer = _talk(job, text, "The person asks what you can do. Explain it in a few sentences with two or three examples, such as: create a group, add a device with its login, collect everything about the network, why is a device down, remind me tomorrow at 9 am.")
        return ("answered", answer) if status == "answered" else ("answered", f"{HELP}\n\n{answer}")
    if r.kind == "refuse":
        return "answered", "I did not do this. I only read devices: I never change a configuration, restart a device or move traffic. Make the change yourself; I will notice the result at the next check."
    if r.kind == "delete":
        return "partial", "Nothing was deleted. Tell me exactly what: Delete the device SW-1, or: Delete the group KT. I ask once more before I delete it."
    if r.kind == "question":
        status, answer = _question(job, text, r)
        return "answered" if status == "completed" else status, answer
    if r.kind == "store" and len(r.rest) and not (r.devices or r.links or r.vlans or r.lans or r.wireguard or r.unplaced or r.collect):
        return _fact(job, r)
    job.need("records.write", "change this network")
    if r.kind == "rename":
        return _rename(job, *r.rename)
    if r.kind in ("monitor", "unmonitor"):
        status, answer = _monitor(job, r, r.kind == "monitor")
        if not (r.devices or r.links or r.vlans or r.lans or r.rest):
            return status, answer
        job.lines.append(answer)
    if r.kind == "config":
        _config(job, text, f"Instruction {job.tid}", "chat")
        return _finish(job, r, [])
    if r.kind == "note":
        return _note(job, r)
    ids = _store(job, r)
    if r.collect or ids:
        ids = _collect(job, r, ids)
    return _finish(job, r, ids)


# Words that say by themselves that a question is about the person's own records. Everything else is sorted by the model.
OWN = re.compile(r"\b(?:my|our|ours|mine|i\s+have|we\s+have|do\s+(?:i|we)|did\s+(?:i|we)|saved|stored|recorded|mer[aei]|mujhe|hamar[aei]|humar[aei]|maine|dikhao|dikha\s*do)\b", re.I)
_TEXTBOOK = re.compile(r"\b(?:explain|difference\s+between|what\s+(?:is|are)\s+(?:an?\s+)?\w+\s*\??$|how\s+does|meaning\s+of|stand\s+for)\b", re.I)
_ASKS = re.compile(r"\?|\b(?:what|which|who|where|when|why|how|kya|kia|kaun|kon\w*|kitn\w+|kahan|kab|kyu?n|kaise)\b", re.I)


def _sort(job: Job, text: str, r: intake.Read, only_words: bool) -> str:
    """Conversation, a question about records, a fact to keep, or work: for free words the fast model decides, in well under a second.

    Where the words are certain, no model is asked. Where the model contradicts what the words show, the answer is "work": the strong model then
    looks at it, so that a fact or a request is never lost as small talk. Empty: nothing was decided and the rules go on as they are."""
    if r.kind == "question":
        if r.names or (r.types and not _TEXTBOOK.search(text)) or OWN.search(text) or words.TOLD.search(text):
            return "" if not _foreign(text) else "work"
    elif not only_words:
        return ""
    elif r.names or len(text) > 600 or words.REQUEST.search(text):
        return "work"     # "please arrange a place for ..." is never small talk, whatever a small model thinks of it
    if _no_model(job):
        return ""
    job.detail("conversation, question or work?")
    job.db.commit()
    try:
        with aiqueue.fast.turn(job.user.id) as waited:
            job.waited += waited
            route = chat_agent.sort(text)
    except (ollama.AIError, HTTPException) as e:
        log.warning("Task %s: not sorted (%s)", job.tid, getattr(e, "detail", e))
        return ""
    if r.kind == "question":
        polite = re.match(r"\W*(?:please\s+)?(?:can|could|will|would)\s+you\b", text, re.I)
        if route == "look" and _TEXTBOOK.search(text):
            return "talk"   # no word points to the person's own records: "what is the difference between OSPF and BGP?"
        return route if route == "talk" else "work" if _foreign(text) or (route == "work" and polite) else ""
    return "work" if route == "look" and not _ASKS.search(text) else route or "work"


def _foreign(text: str) -> bool:
    """Words that the English rules cannot read."""
    return bool(re.search(r"[\u0600-\u06FF\u0900-\u097F]", text))


def _plan(job: Job, text: str, r: intake.Read) -> tuple[list, str, intake.Read | None]:
    """Free words that the rules do not know: the AI model proposes steps. Without a model a fact is kept, and anything else is asked about."""
    if len(text) > 1500:
        return [], "rules", r
    if problem := _no_model(job):
        job.ai_problem = problem
        return [], "rules", r
    job.detail("the AI model is planning")
    history = "\n".join(f"Before, the person said: {t.instruction[:200]}\nYou answered: {(t.answer or '')[:200]}" for t in reversed(job.memory.recent[:2]))
    job.db.commit()
    try:
        with aiqueue.model.turn(job.user.id) as waited:
            job.waited += waited
            p = planner.propose(text, assistant.context(job.db, job.g, f"{text}\n{history}"), "; ".join(n.body[:160] for n in assistant.preferences(job.db, job.user.id)), job.local, history)
    except (ollama.AIError, HTTPException) as e:
        job.ai_problem = str(getattr(e, "detail", e))
        log.warning("Task %s: no plan (%s)", job.tid, job.ai_problem)
        return [], "rules", r
    if not p.steps:
        return [], "rules", r
    if len(p.steps) == 1 and p.steps[0].tool == "chat":
        r.kind = "chat"
        return [], "model", r
    if all(s.tool == "answer" for s in p.steps) and len(p.steps) == 1:
        question = p.steps[0].text or text
        return [], "model", intake.read(question if question.rstrip().endswith("?") else question + "?", job.devices(), [job.g.name])
    job.sources.add("AI model, checked against your words")
    return p.steps, "model", None


def _no_model(job: Job) -> str:
    """Why the AI model cannot help, or nothing. The words are the real state, not a general excuse."""
    if "assistant.use" not in job.may:
        return "your account may not use the AI model"
    if _model_ready():
        return ""
    s = ollama.status()
    if s["running"]:
        return f"the AI model {s['model']} is not installed on the server. An administrator can install it under Settings, AI models, or with: sudo uplinko-agent models"
    return "the AI service on the server is not running or cannot be reached. Check it with: sudo uplinko-agent status, and sudo uplinko-agent logs ollama"


_CLOCK = re.compile(r"\b(?:time|clock|hours?|minutes?|now|late|early|waqt|ba[jg]e|baj)\b", re.I)


def _facts(job: Job, text: str) -> tuple[str, str]:
    """(what stays the same from one message to the next, what belongs to this message only). No password is in any of it.

    The first part stands before the conversation, so the model reads it once. Every word of the second one is read before the first word of the answer."""
    db, u, extra = job.db, job.user, []
    out = [f"The person: {u.full_name or u.username}, {u.role.name}" + (f", of {u.tenant.name}" if u.tenant else "")]
    if mine := assistant.personal(db, u.id)[:8]:
        out.append("What the person told about itself: " + "; ".join(redact(n.body)[:140] for n in mine))
    if job.g is None:
        out.append("No network is stored yet.")
    else:
        devices = db.execute(select(NetworkDevice.name, NetworkDevice.status, NetworkDevice.device_type).where(NetworkDevice.group_id == job.g.id)).all()
        kinds = {"olt": "OLT", "other": "other device"}
        each = {k: sum(d.device_type == k for d in devices) for k in sorted({d.device_type for d in devices})}
        out.append(f"The open network: {job.g.name}: " + (f"{count(len(devices), 'device')} ({', '.join(f'{n} {kinds.get(k, k)}' for k, n in each.items())})" if devices else "nothing is stored in it yet"))
        if down := [d.name for d in devices if d.status == "DOWN"]:
            out.append(f"Down now: {', '.join(down[:6])}")
        if not words.talk(text) and (found := _notes(db, job.g.id, text, exact=True)):
            extra.append(f"Notes that may fit: {found[:400]}")
    due = list(db.scalars(select(Reminder).where(Reminder.owner_id == u.id, Reminder.status.in_(("pending", "due")), Reminder.due_at < now() + timedelta(days=1)).order_by(Reminder.due_at).limit(3)))
    if due:
        out.append("Reminders until tomorrow: " + "; ".join(f"{x.title} ({x.due_at.astimezone(job.local.tzinfo):%a %H:%M})" for x in due))
    part = "night" if job.local.hour < 5 else "morning" if job.local.hour < 12 else "afternoon" if job.local.hour < 17 else "evening"
    out.append(f"It is {job.local:%A %d %B %Y}, {part}")
    if _CLOCK.search(text):
        extra.append(f"Local time: {job.local:%H:%M}")
    if not words.talk(text) and (work := next((t for t in job.memory.recent[:3] if t.kind not in ("chat", "keep", "help", "question")), None)):
        extra.append(f"Work before this: {work.instruction[:160]} -> {(work.answer or '').strip().splitlines()[0][:120] if work.answer else work.status}")

    def dated(lines: list[str]) -> str:
        return re.sub(r"\[\[([^\]]+)\]\]", lambda m: f"{datetime.fromisoformat(m[1]).astimezone(job.local.tzinfo):%d %b %H:%M}", "\n".join(lines))
    return dated(out), dated(extra)


def _spoken(job: Job) -> list[dict]:
    """The conversation before this message. Its beginning moves only every few messages: if the oldest one fell out each time, the model would have to read all of it again each time."""
    rows = job.memory.recent[:8]
    if len(rows) == 8:
        rows = rows[:next((n + 1 for n in range(7, 2, -1) if rows[n].id % 4 == 0), 4)]
    return [m for t in reversed(rows) if t.kind in ("chat", "keep") and t.status != "failed"
            for m in ({"role": "user", "content": t.instruction[:300]}, {"role": "assistant", "content": re.sub(r"\[\[[^\]]*\]\]", "", t.answer or "")[:400]})]


def _history(job: Job, n: int = 3) -> list[dict]:
    return [m for t in reversed(job.memory.recent[:n]) for m in ({"role": "user", "content": t.instruction[:300]}, {"role": "assistant", "content": re.sub(r"\[\[[^\]]*\]\]", "", t.answer or "")})]


def _talk(job: Job, text: str, what: str = "") -> tuple[str, str]:
    """Conversation. The words come from the model or not at all: without it, the reason is said."""
    if "assistant.use" not in job.may:
        job.ai_problem = "your account may not use the AI model"
    else:
        job.step("The AI model is answering")
        (facts, extra), history = _facts(job, text), _spoken(job)
        job.db.commit()
        try:
            with aiqueue.fast.turn(job.user.id) as waited:
                job.waited += waited
                a = chat_agent.converse(job.user.full_name or job.user.username, facts, text, history, "\n\n".join(x for x in (extra, what) if x), _show(job))
            job.sources.add(f"AI model {a['model']}")
            job.done()
            return "answered", a["answer"]
        except (ollama.AIError, HTTPException) as e:
            job.ai_problem = str(getattr(e, "detail", e))
            job.done(job.ai_problem, "failed")
    hint = "" if "sudo" in job.ai_problem or "your account" in job.ai_problem else "\nOn the server: sudo uplinko-agent status shows every part, sudo uplinko-agent logs ollama shows the messages of the AI service."
    return "failed", f"I cannot talk with you at the moment, because the AI model did not answer.\nReason: {job.ai_problem.rstrip('.')}.{hint}\nClear instructions and questions about stored records work without it."


def _own_talk(text: str) -> bool:
    """Words about oneself without a request, such as "I am tired today". They are conversation, unless the person says: remember."""
    return words.category(text) == ("personal", "") and not words.REQUEST.search(text)


def _fact(job: Job, r: intake.Read) -> tuple[str, str]:
    """Words that hold no network record. A plain statement is remembered. A request that is not understood is asked about, never kept as a note."""
    text = "\n".join(r.rest)
    statement = len(text.split()) >= 4 and not words.REQUEST.search(text) and re.search(r"\b(?:is|are|was|were|has|have|had|will|needs?|works?|lives?|uses?|runs?|comes?|goes|costs?|starts?|ends?|belongs?|hai|hain|tha|thi|ho|[a-z]{3,}ed)\b|\d", text, re.I)
    if _own_talk(text):
        return _talk(job, text)
    if not statement:
        why = f"My rules do not know this wording, and the AI model could not help: {job.ai_problem.rstrip('.')}." if job.ai_problem else "The AI model did not find a clear meaning either."
        assistant.ask(job, f"I am not sure what you want me to do, so I changed nothing. {why}\nSay it in another way. If it is only something to keep, say: Save it as a note.", {"type": "note", "text": text}, ["Save it as a note"])
        return "partial", job.questions[-1]
    if intake._OBJECTS.search(text) and len(text) > 25 and "assistant.use" in job.may and _model_ready():
        job.need("records.write", "change this network")
        _store(job, r)
        return _finish(job, r, [])
    job.step("Remembering it")
    scope, category = words.category(text)
    if r.shared:
        scope = "network" if scope == "personal" else scope
    assistant.run(job, [planner.Step(tool="remember", text=text, scope=scope, category=category)], "rules", text)
    job.done("saved and read back from the database")
    return "completed", "\n".join(job.told)


# ---------------------------------------------------------------- questions
def _question(job: Job, text: str, r: intake.Read) -> tuple[str, str]:
    db, g = job.db, job.g
    job.step("Looking in the stored records")
    if not r.names and re.search(r"\b(it|its|it's|iska|iski|iske|uska|uski|uske|(?:this|that)\s+(?:device|router|switch|olt|one))\b", text, re.I):
        last = next((t for t in job.memory.recent if t.kind != "chat" and t.finished_at > now() - timedelta(hours=2)), None)
        d = db.get(NetworkDevice, last.result.get("focus")) if last and last.result.get("focus") else None
        if d and d.group_id == g.id:
            r.names = [d.name]
    if before := assistant.said_before(db, job.user.id, text, job.local, job.since):
        job.sources.add("your own earlier messages and notes")
        job.done("found in your own history")
        return "completed", before
    if words.ORGANIZATION_Q.search(text) and not r.names and not r.types:
        job.sources.add("your own words and stored records")
        job.done("found in what you told me and in the records")
        return "completed", assistant.organization(db, g, job.user)
    if hit := assistant.answer(db, g, job.user.id, text) if not r.names else None:
        job.focus = hit[1]
        job.sources.add("stored records")
        job.done("found in the stored records")
        return "completed", hit[0]
    if diagnose.WHY.search(text) and (r.names or r.types or re.search(r"\b(?:network|down|slow|problems?|offline|masla|wrong|everything|health)\b", text, re.I)):
        rows = list(db.scalars(select(NetworkDevice).where(NetworkDevice.group_id == g.id).order_by(NetworkDevice.name)))
        named = [d for d in rows if d.name in r.names]
        if (named or rows) and job.light:
            raise Deeper
        if named or rows:
            job.done("comparing states, connections, ports and changes")
            job.focus = named[0].id if named else None
            job.sources.add("stored records and their history")
            return "completed", _explain(job, text, "\n\n".join(diagnose.device(db, d) for d in named[:3]) if named else diagnose.network(db, g, [d for d in rows if not r.types or d.device_type in r.types]))
    if not r.names and (hit := _notes(db, g.id, text, exact=True)):
        job.sources.add("your notes and documents")
        job.done("found in notes and documents")
        return "completed", hit
    if found := answers.answer(db, g, text, r.names, r.types, r.wants):
        job.focus = found[1]
        job.sources.add("stored records")
        job.done("found in the records of this network")
        return "completed", found[0]
    if hit := _notes(db, g.id, text):
        job.sources.add("your notes and documents")
        job.done("found in notes and documents")
        return "completed", hit
    job.done("nothing that fits")
    if job.light:
        raise Deeper
    if problem := _no_model(job):
        job.ai_problem = problem
        return "failed", f"I have nothing stored about this, and I do not guess. To think about it I need the AI model, but {problem}."
    job.step("The AI model looks through the records that may fit")
    ctx = tools.Ctx(db, job.user, g.id)
    history = _history(job)
    prefs = "; ".join(n.body[:200] for n in assistant.preferences(db, job.user.id))
    found = _records(job, text, r)
    db.commit()
    try:
        with aiqueue.model.turn(job.user.id) as waited:
            job.waited += waited
            if short := chat_agent.from_records(text, found, history, prefs, _show(job)):
                job.sources.add("AI model with stored records")
                job.done("answered")
                return "completed", short["answer"]
            job.step("Searching further, with read-only access to all records")
            a = chat_agent.ask(ctx, g, text, history, prefs, _show(job), short=True)
    except (ollama.AIError, HTTPException) as e:
        job.ai_problem = str(getattr(e, "detail", e))
        job.done(job.ai_problem, "failed")
        return "failed", f"I have nothing stored about this, and I do not guess. The AI model could not help either. Reason: {job.ai_problem.rstrip('.')}."
    if not a.get("grounded") and not _TEXTBOOK.search(text):
        job.done("the model looked nothing up, so its answer is not used")
        return "completed", "I have nothing stored about this, and I do not guess. Tell me, and I will keep it. For example: Remember that …"
    job.sources.add("AI model with stored records" if a.get("grounded") else "AI model, general knowledge")
    job.done("answered" if a.get("grounded") else "answered without a stored record")
    return "completed", a["answer"] if a.get("grounded") else f"{a['answer']}\n\n(General knowledge of the AI model, not checked and not from your records.)"


def _records(job: Job, text: str, r: intake.Read) -> str:
    """The part of the records that can have to do with the question, not all of them: a model on a processor reads a page in seconds, a database in minutes."""
    db, g = job.db, job.g
    devices = list(db.scalars(select(NetworkDevice).where(NetworkDevice.group_id == g.id).order_by(NetworkDevice.name)))
    out = [answers.summary(db, g, devices)]
    out += [answers.about(db, d, text, r.wants)[:900] for d in devices if d.name in r.names][:3]
    if devices and not r.names:
        out.append("Devices: " + ", ".join(f"{d.name} ({d.device_type}, {d.status})" for d in devices[:40]) + (f" and {len(devices) - 40} more" if len(devices) > 40 else ""))
    alerts = list(db.scalars(select(Alert).where(Alert.group_id == g.id, Alert.recovered_at.is_(None)).order_by(Alert.id.desc()).limit(6)))
    out.append("Open alerts: " + ("; ".join(a.title for a in alerts) or "none"))
    groups = list(db.scalars(select(DeviceGroup.name).where(DeviceGroup.group_id == g.id).limit(30)))
    out.append("Groups: " + (", ".join(groups) or "none"))
    if notes := _notes(db, g.id, text):
        out.append("Notes and documents:\n" + notes[:1200])
    return redact("\n\n".join(out))[:4500]


def _explain(job: Job, question: str, findings: str) -> str:
    """The findings are the answer. If the AI model is there, it may add an explanation in the way the person prefers; the findings always stay below it."""
    prefs = "; ".join(n.body[:200] for n in assistant.preferences(job.db, job.user.id))
    if "assistant.use" not in job.may or not _model_ready():
        return findings
    job.step("The AI model explains the findings")
    job.db.commit()
    _show(job)(findings)   # they are complete already, so nobody waits for the explanation to read them
    try:
        with aiqueue.model.turn(job.user.id):
            text = ollama.chat([{"role": "system", "content": EXPLAIN}, {"role": "user", "content": f"{'Preferences of the person: ' + prefs + chr(10) if prefs else ''}Question: {question}\n\nFindings:\n{findings[:3500]}"}],
                               on_text=_show(job, f"\n\n{findings}"), limit=320)["content"].split("</think>")[-1].strip()
    except (ollama.AIError, HTTPException) as e:
        job.done(str(getattr(e, "detail", e)), "failed")
        return findings
    if not text or chat_agent.unknown_facts(text, findings + question):
        job.done("not used: it contained something that is not in the findings", "failed")
        return findings
    job.sources.add("AI model, explanation of these findings")
    job.done()
    return f"{text}\n\n{findings}"


EXPLAIN = "You explain findings about a network to an engineer. Use only the findings. Add no device, address, number or cause that is not in them. Say what is certain and what is not. At most 4 sentences, English."
STOPWORDS = {"what", "which", "where", "when", "who", "how", "is", "are", "was", "the", "a", "an", "my", "our", "of", "in", "on", "at", "to", "for", "do", "does", "did", "you", "know", "about", "me", "tell", "show", "give", "have", "has", "i", "it", "that", "this", "and",
             "please", "find", "with", "from", "any", "there", "be", "can", "hai", "ka", "ki", "ke", "kya", "kahan", "batao", "stored", "information", "info", "details", "much", "many", "need", "needs", "we"}


GENERAL = re.compile(r"(?:devices?|routers?|switch(?:es)?|olts?|networks?|interfaces?|ports?|traffic|vlans?|ip|address(?:es)?|status|down|up|backup|connected|connections?|links?|missing|last|checked|alerts?|problems?|wireguard|\d+)")


def _notes(db: Session, gid: int, text: str, exact: bool = False) -> str:
    """exact: only a note that contains every word of the question, and only if the question has a word of its own (not just "routers", "down" ...)."""
    from ..api.workspace import search_text
    words = {w for w in re.findall(r"[^\W_]+", text.lower()) if len(w) > 1 and w not in STOPWORDS}
    if not words or exact and all(GENERAL.fullmatch(w) for w in words):
        return ""
    hits = []
    for x in search_text(db, gid, " ".join(sorted(words)), 8):
        body = f"{x['title']} {x['text']}".lower()
        score = sum(w in body or w.rstrip("s") in body for w in words) / len(words)
        if score >= (0.5 if len(words) > 1 and not exact else 1):
            hits.append((score, x))
    if not exact and (not hits or max(s for s, _ in hits) < 1):
        hits += [(0.9, x) for x in meaning.search(db, gid, text, 3) if not any(y["kind"] == x["kind"] and y["id"] == x["id"] for _, y in hits)]
    if not hits:
        return ""
    best = max(s for s, _ in hits)
    return "\n".join(f"{x['text'] if x['kind'] == 'note' and x['text'] else x['title'] + ': ' + x['text']}\n({x['kind']}, {at(x['date'])})" for s, x in hits if s >= best - 0.01)[:4000]


def _model_ready() -> bool:
    s = ollama.status()
    return bool(s["running"] and s["installed"])


# ---------------------------------------------------------------- storing
def _allow(job: Job, address: str) -> str:
    """The server contacts only addresses that an administrator allowed. If the administrator gives a device with its login, that one address is allowed."""
    g = job.db.get(Group, job.g.id)
    if is_authorized(address, g.authorized_networks or []):
        return ""
    one = f"{address}/32"
    if job.user.tenant_id is None and "groups.manage" in job.may:
        if not is_authorized(address, [one]):
            return f"{address} cannot be contacted: it is an address of this server itself or not a device address."
        before = row_dict(g)
        g.authorized_networks = [*(g.authorized_networks or []), one]
        audit(job.db, job.user, "update", g, group_id=g.id, changes=diff(before, row_dict(g)))
        job.lines.append(f"I allowed the server to contact {address}, only this address.")
        return ""
    if one not in (g.requested_networks or []):
        g.requested_networks = [*(g.requested_networks or []), one]
    return f"{address} is not in the networks that the administrator allowed. I asked for it; the device is read after the approval."


def _vault(job: Job, name: str, kind: str, username: str, value: str) -> Secret:
    name = name.strip()[:160] or "Password"
    s = job.db.scalar(select(Secret).where(Secret.group_id == job.g.id, func.lower(Secret.name) == name.lower()))
    if s:
        if decrypt(s.secret_enc) == value and s.username == username:
            job.keep(s, "secret", s.name, "already stored")
            return s
        s.secret_enc, s.username, s.kind = encrypt(value), username[:160], kind
        audit(job.db, job.user, "secret_updated", s, name=s.name, replaced=True)
        job.keep(s, "secret", s.name, "updated", "encrypted")
        return s
    s = Secret(group_id=job.g.id, owner_id=job.user.id, name=name, kind=kind, username=username[:160], secret_enc=encrypt(value), source="chat", source_ref=f"Instruction {job.tid}")
    job.db.add(s)
    job.db.flush()
    audit(job.db, job.user, "secret_created", s, name=s.name, kind=s.kind)
    job.keep(s, "secret", s.name, "saved", "encrypted")
    return s


def _site(job: Job, name: str) -> int | None:
    if not name:
        return None
    hit = next((x for x in job.db.scalars(select(Location).where(Location.group_id == job.g.id)) if norm(x.name) == norm(name)), None)
    if not hit:
        hit = Location(group_id=job.g.id, owner_id=job.user.id, name=name[:120], source="chat", source_ref=f"Instruction {job.tid}", verification_state="UNVERIFIED")
        job.db.add(hit)
        job.db.flush()
        audit(job.db, job.user, "create", hit, after=row_dict(hit))
        job.keep(hit, "site", hit.name, "saved")
    return hit.id


def _new_device(job: Job, room: list[int | None], source: str = "chat", ref: str = "", **values: Any) -> NetworkDevice:
    if room[0] is not None:
        if room[0] <= 0:
            raise Stop("The limit of devices for this account is reached. Nothing of this instruction was saved.")
        room[0] -= 1
    d = NetworkDevice(group_id=job.g.id, owner_id=job.user.id, source=source, source_ref=(ref or f"Instruction {job.tid}")[:300], verification_state="UNVERIFIED", status_evidence="Never checked", **values)
    job.db.add(d)
    job.db.flush()
    audit(job.db, job.user, "create", d, after=row_dict(d))
    return d


def _device(job: Job, x: intake.Dev, room: list[int | None]) -> int | None:
    """Creates or completes one device. Returns its id if the server can now read it."""
    db, g = job.db, job.g
    all_devices = list(db.scalars(select(NetworkDevice).where(NetworkDevice.group_id == g.id)))
    by_name = next((d for d in all_devices if norm(d.name) == norm(x.name) or (d.identity and norm(d.identity) == norm(x.name))), None)
    by_address = next((d for d in all_devices if x.address and d.mgmt_address == x.address), None)
    d = by_name or by_address
    if by_name and by_address and by_name is not by_address:
        job.questions.append(f"{x.address} already belongs to {by_address.name}, but you gave it for {by_name.name}. I changed nothing. Which one is right?")
        return None
    if d and d is by_address and not by_name and not x.auto_name:
        if UNNAMED in d.source_ref:
            before = row_dict(d)
            d.name, d.source_ref = x.name, d.source_ref.replace(f" ({UNNAMED})", "")
            db.flush()
            audit(db, job.user, "update", d, changes=diff(before, row_dict(d)))
        else:
            job.questions.append(f"{x.address} is already stored as {d.name}, so I added the details there and made no second device. If the name changed, say: Rename {d.name} to {x.name}.")
    new = d is None
    if new:
        d = _new_device(job, room, name=x.name[:120], ref=f"Instruction {job.tid}" + (f" ({UNNAMED})" if x.auto_name else ""))
    before = row_dict(d)
    wanted: dict[str, Any] = {"vendor": x.vendor, "device_type": x.device_type, "mgmt_address": x.address, "location_id": _site(job, x.site), "port": x.port if x.method else None}
    values = {k: v for k, v in wanted.items() if v not in ("", None)}
    if x.other_type and d.custom.get("Type") != x.other_type:
        d.custom = {**d.custom, "Type": x.other_type}
    has_login = db.scalar(select(DeviceCredential).where(DeviceCredential.device_id == d.id))
    if not new and x.extra and x.secret is None and not x.vendor and d.vendor != "other":
        y = intake.Dev(vendor=d.vendor)   # the kind of device is known from before, so the login can be used the right way
        intake.access(x.text, y)
        if y.secret is not None:
            x.method, x.username, x.secret, x.privacy, x.options, x.extra, x.port, x.assumed_method = d.access_method if d.access_method in ("api", "api-ssl", "ssh") else y.method, y.username, y.secret, y.privacy, y.options, y.extra, y.port, y.assumed_method
    vendor = values.get("vendor") or d.vendor
    waiting = None
    if x.secret is None and not has_login and vendor != "other" and (waiting := db.scalar(select(Secret).where(Secret.group_id == g.id, Secret.name == f"{d.name} login", Secret.source == "chat"))):
        x.method = x.method or {"mikrotik": "api"}.get(vendor, "ssh" if vendor.startswith(("cisco", "huawei")) else "")
        x.username = x.username or waiting.username
    login = job.secrets[x.secret - 1] if x.secret is not None and x.secret <= len(job.secrets) else decrypt(waiting.secret_enc) if waiting and x.method else ""
    method = x.method
    if method and method != "ping" and not login and not has_login:
        job.pending = job.pending or {"type": "device", "name": d.name}
        job.questions.append(f"What is the {'SNMP community' if method in ('snmp', 'snmpv1') else 'user and password'} of {d.name} for {method.upper()}? Without it I cannot read the device.")
        method = ""
    if method:
        values["access_method"] = method
        if method == "snmpv3" and x.options:
            values["snmp_options"] = x.options
    full = {k: getattr(d, k) for k in ("name", "vendor", "device_type", "location_id", "site_id", "mgmt_address", "access_method", "port", "poll_interval_seconds", "timeout_seconds", "retries", "snmp_options")} | values
    if method and method != before["access_method"] and x.port is None:
        full["port"] = None  # the port belonged to the other method
    try:
        ok = DeviceIn(**full).model_dump(exclude={"custom", "polling_enabled"})
    except ValidationError as e:
        why = "; ".join(str(i["msg"]).replace("Value error, ", "") for i in e.errors())
        job.questions.append(f"{d.name}: {why}.")
        for k in ("access_method", "port", "snmp_options"):
            full[k] = getattr(d, k)
        ok = DeviceIn(**full).model_dump(exclude={"custom", "polling_enabled"})
        method = ""
    moved = not new and ok["mgmt_address"] != before["mgmt_address"] and before["mgmt_address"]
    endpoint = (ok["mgmt_address"], ok["access_method"], ok["port"]) != (before["mgmt_address"], before["access_method"], before["port"])
    for k, v in ok.items():
        setattr(d, k, v)
    if endpoint:
        d.host_fingerprint = ""
    if d.telnet_approved_for and d.telnet_approved_for != d.mgmt_address:
        d.telnet_approved_for = d.telnet_approved_by = ""
    if moved and has_login and not login:
        db.delete(has_login)  # a login is never sent to another address
        has_login = None
        d.polling_enabled = False
        job.questions.append(f"The address of {d.name} changed, so I removed its old login instead of sending it to a new address. Give me the login again.")
    if login and method:
        privacy = job.secrets[x.privacy - 1] if x.privacy else ""
        if method == "snmpv3" and (len(login) < 8 or 0 < len(privacy) < 8):
            job.questions.append(f"{d.name}: SNMPv3 passwords need at least 8 characters, so the login was not saved.")
            login = ""
        else:
            has_login = has_login or DeviceCredential(group_id=g.id, device_id=d.id, owner_id=job.user.id, source="chat")
            has_login.username, has_login.secret_enc, has_login.privacy_enc = x.username[:120], encrypt(login), encrypt(privacy) if privacy else ""
            db.add(has_login)
            db.flush()
            audit(db, job.user, "credential_set", d)
            job.saved.append({"kind": "login", "name": d.name, "action": "saved", "id": d.id, "detail": f"{method.upper()}, encrypted"})
            if x.assumed_method:
                job.lines.append(f"You did not say how to log in to {d.name}, so I use {'the MikroTik API (port 8728)' if method == 'api' else method.upper()}. Say it if another way is right.")
    for what, user, n in x.extra:
        if "secrets.use" in job.may and n <= len(job.secrets):
            _vault(job, f"{d.name} {what}", "snmp_community" if "SNMP" in what else "password", user, job.secrets[n - 1])
            if vendor == "other" and not method:
                job.pending = job.pending or {"type": "device", "name": d.name}
                job.choices = job.choices or ["MikroTik", "Cisco", "Huawei"]
                job.questions.append(f"What kind of device is {d.name}: MikroTik, Cisco or Huawei? I saved the login encrypted and can use it as soon as I know.")
    readable = bool(d.mgmt_address and d.access_method != "none" and (d.access_method == "ping" or has_login))
    if readable and (method or endpoint):
        d.polling_enabled = True
    db.flush()
    after = row_dict(d)
    changes = {k: v for k, v in diff(before, after).items() if k not in ("status", "status_evidence", "host_fingerprint")}
    if changes and not new:
        audit(db, job.user, "update", d, changes=changes)
    names = {"mgmt_address": "address", "access_method": "access", "location_id": "site", "device_type": "type", "polling_enabled": "monitoring"}
    text = "; ".join(f"{names.get(k, k.replace('_', ' '))}: {v['old'] or 'empty'} → {v['new'] or 'empty'}" for k, v in changes.items() if k not in ("snmp_options", "location_id"))
    job.keep(d, "device", d.name, "saved" if new else "updated" if changes else "already stored", ", ".join(y for y in (answers.what(d), d.mgmt_address or "") if y) if new else text)
    job.focus = d.id
    if readable and (problem := _allow(job, d.mgmt_address)):
        job.problems.append(problem)
        return None
    if d.access_method == "telnet" and readable and d.telnet_approved_for != d.mgmt_address:
        job.problems.append(f"{d.name}: Telnet sends the password unencrypted, so the administrator has to approve it on the device page first.")
        return None
    return d.id if readable and (method or endpoint or not d.collected_at) else None


def _link(job: Job, x: intake.Link, room: list[int | None]) -> None:
    db = job.db

    def find(name: str) -> NetworkDevice | None:
        return next((d for d in db.scalars(select(NetworkDevice).where(NetworkDevice.group_id == job.g.id)) if norm(d.name) == norm(name)), None)

    def device(name: str) -> NetworkDevice:
        d = find(name)
        if not d:
            d = _new_device(job, room, name=name[:120])
            job.keep(d, "device", d.name, "saved", "only the name is known")
        return d
    a = device(x.a)
    b = find(x.b) if x.kind == "backup" else device(x.b)
    now_open = [r for r in links.current(db, job.g.id, x.kind) if x.kind == "backup" and r.device_id == a.id or x.kind == "link" and a.id in (r.device_id, r.other_id)]
    if x.kind == "link":
        for d, port in ((a, x.a_port), (b, x.b_port)):
            ports = list(db.scalars(select(DeviceInterface).where(DeviceInterface.device_id == d.id)))
            if port and ports and d.collected_at and not find_interface(ports, port):
                job.problems.append(f"{d.name} has not reported a port called {port}. I stored what you said, but check the name.")
        same = next((r for r in now_open if {r.device_id, r.other_id} == {a.id, b.id} and all(
            not p or not q or links.same_port(p, q) for p, q in ((x.a_port, r.interface if r.device_id == a.id else r.other_interface), (x.b_port, r.other_interface if r.device_id == a.id else r.interface)))), None)
        if same:
            if same.device_id == a.id:
                same.interface, same.other_interface = same.interface or x.a_port, same.other_interface or x.b_port
            else:
                same.interface, same.other_interface = same.interface or x.b_port, same.other_interface or x.a_port
            job.keep(same, "connection", f"{a.name} ↔ {b.name}", "already stored")
            return
        taken = [(d, p, r) for d, p in ((a, x.a_port), (b, x.b_port)) if p for r in links.current(db, job.g.id, "link", d.id)
                 if links.same_port(p, r.interface if r.device_id == d.id else r.other_interface)]
        if taken:
            d, p, r = taken[0]
            other = db.get(NetworkDevice, r.other_id if r.device_id == d.id else r.device_id) if (r.other_id if r.device_id == d.id else r.device_id) else None
            old = other.name if other else r.other_name
            if not re.search(r"\b(now|moved|changed|instead|replace\w*|new|ab)\b", x.text, re.I) or r.source == "device" and r.last_seen_at > now() - timedelta(minutes=30):
                job.questions.append(f"{d.name} {p} is already recorded as connected to {old} ({'the device itself reports this' if r.source == 'device' else 'you told me on ' + at(r.created_at)}). I did not change it. "
                                     f"If it was moved, say: {a.name} {x.a_port} is now connected to {b.name} {x.b_port}".rstrip() + ".")
                return
            r.ended_at = now()
            audit(db, job.user, "update", r, changes={"ended_at": {"old": None, "new": str(r.ended_at)}})
            job.lines.append(f"The old connection of {d.name} {p} to {old} is kept in the history.")
    elif same := next((r for r in now_open if (b and r.other_id == b.id) or (not b and norm(r.other_name) == norm(x.b))), None):
        job.keep(same, "backup", f"{a.name}: {b.name if b else x.b}", "already stored")
        return
    r = DeviceLink(group_id=job.g.id, owner_id=job.user.id, kind=x.kind, device_id=a.id, interface=x.a_port[:120], other_id=b.id if b else None, other_name=(b.name if b else x.b)[:300], other_interface=x.b_port[:120],
                   source="chat", source_ref=f"Instruction {job.tid}", verification_state="UNVERIFIED")
    db.add(r)
    db.flush()
    audit(db, job.user, "create", r, after=row_dict(r))
    job.keep(r, "backup" if x.kind == "backup" else "connection", f"{a.name}: {r.other_name}" if x.kind == "backup" else f"{a.name} {x.a_port} ↔ {r.other_name} {x.b_port}".replace("  ", " ").strip(), "saved")
    job.focus = a.id


def _store(job: Job, r: intake.Read) -> list[int]:
    """All records of the instruction in one transaction: everything or nothing. Afterwards each one is read back."""
    if not (r.devices or r.links or r.vlans or r.lans or r.wireguard or r.rest or r.unplaced):
        return []
    db = job.db
    job.step("Comparing with the stored records and saving")
    ids, room = [], [records.room_for(db, job.g)]
    try:
        for x in r.devices:
            i = _device(job, x, room)
            if i:
                ids.append(i)
        for x in r.links:
            _link(job, x, room)
        if r.wireguard:
            _wireguard(job, r)
        for vid, name in r.vlans:
            v = db.scalar(select(Vlan).where(Vlan.group_id == job.g.id, Vlan.vid == vid, Vlan.device_id.is_(None)))
            before = row_dict(v) if v else {}
            action = "saved" if not v else "already stored" if v.name == name else "updated"
            if not v:
                v = Vlan(group_id=job.g.id, owner_id=job.user.id, vid=vid, source="chat", source_ref=f"Instruction {job.tid}", verification_state="UNVERIFIED")
                db.add(v)
            v.name = name[:120]
            db.flush()
            if action != "already stored":
                audit(db, job.user, "create" if action == "saved" else "update", v, **({"after": row_dict(v)} if action == "saved" else {"changes": diff(before, row_dict(v))}))
            job.keep(v, "VLAN", f"{vid} {name}", action, f"{before.get('name') or 'no name'} → {name}" if action == "updated" else "")
        if r.lans:
            _profile(job, records.ProfileSaveIn(lans=[records.NewLan(cidr=c, name=n) for c, n in r.lans]))
        _rest(job, r)
        db.commit()
    except IntegrityError:
        db.rollback()
        raise Stop("Another person stored the same record at this moment. Nothing of this instruction was saved. Give it again.") from None
    except BaseException:
        db.rollback()
        job.saved, job.verify = [], []
        raise
    _read_back(job)
    return ids


def _read_back(job: Job) -> None:
    job.db.expire_all()
    for model, i in job.verify:
        if job.db.scalar(select(model.id).where(model.id == i)) is None:
            raise Stop("The database did not confirm what was saved. Look at the records before you repeat the instruction.")
    n = len(job.verify)
    job.verify = []
    old = sum(x["action"] == "already stored" for x in job.saved)
    job.done(f"{n} saved and read back from the database" + (f", {old} already stored" if old else "") if n or old else "nothing new to save")


def _rest(job: Job, r: intake.Read) -> None:
    """What the rules could not place: a password goes to the encrypted store, network text to the AI model for a proposal, and the words are kept as a note."""
    used: set[str] = set()
    for n in r.unplaced:
        where = next((s for s in r.rest if f"[removed-{n}]" in s), "")
        name = re.sub(r"^\W*(?:(?:please|save|store|remember|keep|note|add|this|that|my|the|our|is|ki|ka)\s+)+", "", intake.MARKER.sub("", where), flags=re.I)
        name = re.sub(r"[\s:=/,.-]*(?:\b(?:is|hai|it)\b[\s:=/,.-]*)*$", "", name).strip()
        if "secrets.use" not in job.may:
            job.questions.append("The text contains a password, but your account may not store secrets. It was not kept.")
        elif not name or re.fullmatch(r"(?i)(?:pass\w*|pwd|login|user\w*|secret|community|snmp|key|token|credentials?|and|with|\W)+", name):
            job.questions.append("The text contains a password, but not what it belongs to. It was not kept. Say it in one sentence with the device or service.")
        else:
            _vault(job, name[:1].upper() + name[1:], "password", "", job.secrets[n - 1])
        used.add(where)
    text = "\n".join(s for s in r.rest if s not in used and s.strip())
    if not text:
        return
    if intake._OBJECTS.search(text) and len(text) > 25 and "assistant.use" in job.may and _model_ready():
        job.detail("the AI model is reading the free text")
        job.db.commit()  # what is certain is saved first; the model can take minutes
        try:
            with aiqueue.model.turn(job.user.id):
                p = profile.propose(job.db, job.g, text)
            _proposal(job, p)
        except (ollama.AIError, HTTPException) as e:
            job.problems.append(f"The AI model could not read the free text ({getattr(e, 'detail', e)}). I kept it as a note.")
    _save_note(job, text, shared=r.shared)


def _proposal(job: Job, p: dict, source: str = "chat", ref: str = "") -> None:
    """Only what is literally in the text is stored. What the model concluded becomes a question."""
    def sure(x: dict) -> bool:
        return x["origin"] != "inferred" and not x["assumptions"]
    unsure = [x.get("name") or x.get("cidr") or x.get("vid") for k in ("sites", "devices", "lans", "vlans", "services") for x in p[k] if not sure(x) and not x["exists"]]
    body = records.ProfileSaveIn(
        sites=[{"name": x["name"], "address": x["address"]} for x in p["sites"] if sure(x)],
        devices=[{**{k: x[k] for k in ("name", "vendor", "device_type", "site", "mgmt_address")}, "interfaces": [{k: i[k] for k in ("name", "description", "addresses", "vlans")} for i in x["interfaces"] if sure(i) or p["method"] == "rules"]}
                 for x in p["devices"] if sure(x) or p["method"] == "rules"],
        lans=[{k: x[k] for k in ("cidr", "name", "site")} for x in p["lans"] if sure(x)], vlans=[{k: x[k] for k in ("vid", "name")} for x in p["vlans"] if sure(x)],
        services=[{"name": x["name"], "type": x["type"], "address": x["address"], "port": x["port"]} for x in p["services"] if sure(x)])
    _profile(job, body, source, ref)
    if unsure:
        job.questions.append(f"I was not sure about {', '.join(map(str, unsure[:8]))}, so I did not store {'it' if len(unsure) == 1 else 'them'} as records. Say it once more with the exact name and address.")
    job.questions += [q for q in p["questions"][:4]]


def _profile(job: Job, body: records.ProfileSaveIn, source: str = "chat", ref: str = "") -> None:
    try:
        done = records.save_profile(job.db, job.user, job.g, body, source, ref or f"Instruction {job.tid}")
    except ValidationError as e:
        job.problems.append("; ".join(str(i["msg"]).replace("Value error, ", "") for i in e.errors()))
        return
    for action, key in (("saved", "created"), ("already stored", "kept")):
        rows = done[key]
        ports = [x for x in rows if x.startswith("interface ")]
        for x in rows:
            if x not in ports:
                kind, _, name = x.partition(" ")
                job.saved.append({"kind": kind, "name": name, "action": action, "id": None, "detail": ""})
        if ports:
            job.saved.append({"kind": "interfaces", "name": f"{len(ports)} interfaces", "action": action, "id": None, "detail": ""})


def _config(job: Job, text: str, ref: str, source: str) -> None:
    job.step("Reading the configuration and saving")
    p = profile.propose(job.db, job.g, text)
    _proposal(job, p, source, ref)
    if any(x["name"] == "Unnamed device" for x in p["devices"]):
        job.questions.append("The configuration does not contain the device name. Say: Rename Unnamed device to …")
    if intake.MARKER.search(text) or "[removed]" in text:
        job.lines.append("Passwords and keys inside the configuration were left out.")
    job.db.commit()
    job.done("read by rules, without the AI model")


def _document(job: Job, did: int, text: str) -> tuple[str, str]:
    d = job.db.get(Document, did)
    if not d or d.group_id != job.g.id:
        raise Stop("The document was not found.")
    job.need("records.write", "change this network")
    job.done(f"organize the document {d.filename}")
    _update(job.tid, kind="document")
    body, ref = redact(d.text_content or ""), f"Document {d.filename}"
    job.sources.add(d.filename)
    if not body.strip():
        return "partial", f"{d.filename} is stored, but it contains no readable text. A scan or a picture cannot be read yet."
    from .configfile import kind_of
    if kind_of(body) in ("routeros", "cisco", "huawei"):
        _config(job, body, ref, "document")
    elif _model_ready() and "assistant.use" in job.may:
        job.step("The AI model is reading the document")
        job.db.commit()
        try:
            with aiqueue.model.turn(job.user.id):
                p = profile.propose(job.db, job.g, body)
        except ollama.AIError as e:
            return "partial", f"{d.filename} is stored and can be searched, but it was not organized: {e}."
        _proposal(job, p, "document", ref)
        if p["cut"]:
            job.problems.append(f"Only the first {profile.MAX_TEXT} characters were organized. The whole text can be searched.")
        job.db.commit()
        job.done()
    else:
        return "partial", f"{d.filename} is stored and can be searched. To organize free text into records, the AI model must be installed on the server: sudo uplinko-agent models"
    job.lines.append("Addresses from a document are not contacted. To read a device, tell me its login.")
    return _finish(job, intake.Read(), [])


def _wireguard(job: Job, r: intake.Read) -> None:
    db, w = job.db, intake.wireguard(r.wireguard)
    title = next((m[1] for s in r.rest if (m := re.search(r"([\w.-]*[\w])\W*$", re.sub(r"\b(?:wire\s?guard|wg|config\w*|details?|is|for|of|the|my|this|here|store|save|add|tunnel|peer|conf)\b", " ", s, flags=re.I)))), "")
    r.rest = []
    client = len(w["peers"]) == 1 and bool(w["peers"][0]["endpoint"])
    private = job.secrets[w["private"] - 1] if w["private"] else ""
    r.unplaced = [n for n in r.unplaced if n != w["private"] and n not in [p["psk"] for p in w["peers"]]]
    own_key = ""
    if private and wg.valid_key(private):
        import base64
        own_key = base64.b64encode(X25519PrivateKey.from_private_bytes(base64.b64decode(private)).public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)).decode()
    name = title or (re.sub(r":\d+$", "", w["peers"][0]["endpoint"]) if client else f"WireGuard {w['address'] or job.tid}")
    peer0 = w["peers"][0] if w["peers"] else {}
    values = {"name": name[:120], "endpoint": peer0.get("endpoint", "") if client else "", "server_public_key": peer0.get("public_key", "") if client else own_key,
              "tunnel_address": "" if client else w["address"], "listen_port": None if client else w["listen_port"]}
    try:
        body = SiteIn(**values)
        site = next((x for x in db.scalars(select(WireguardSite).where(WireguardSite.group_id == job.g.id)) if norm(x.name) == norm(body.name)
                     or (body.server_public_key and x.server_public_key == body.server_public_key)), None)
        before = row_dict(site) if site else {}
        if not site:
            site = WireguardSite(group_id=job.g.id, owner_id=job.user.id, source="chat", source_ref=f"Instruction {job.tid}", verification_state="UNVERIFIED", **body.model_dump(exclude={"interface_name"}))
            db.add(site)
        else:
            for k in ("endpoint", "server_public_key", "tunnel_address", "listen_port"):
                if v := getattr(body, k):
                    setattr(site, k, v)
        db.flush()
        changes = diff(before, row_dict(site)) if before else {}
        if not before or changes:
            audit(db, job.user, "update" if before else "create", site, **({"changes": changes} if before else {"after": row_dict(site)}))
        job.keep(site, "WireGuard tunnel", site.name, "updated" if changes else "already stored" if before else "saved", site.endpoint)
        peers = [{"name": f"This end of {site.name}", "public_key": own_key, "endpoint": "", "allowed_ips": [w["address"]] if w["address"] else [], "keepalive": peer0.get("keepalive"), "tunnel": w["address"], "psk": peer0.get("psk")}] if client else [
            {**p, "name": p["name"] or f"Peer {n}", "tunnel": ""} for n, p in enumerate(w["peers"], 1)]
        for p in peers:
            if not p["public_key"] or not p["allowed_ips"]:
                job.problems.append(f"A peer of {site.name} has no public key or no allowed addresses, so it was not stored as a record.")
                continue
            allowed = p["allowed_ips"] if not client else [f"{re.sub(r'/.*', '', p['allowed_ips'][0])}/{'128' if ':' in p['allowed_ips'][0] else '32'}"]
            b = PeerIn(site_id=site.id, name=p["name"][:120], public_key=p["public_key"], endpoint=p["endpoint"], allowed_ips=allowed, tunnel_address=p["tunnel"], persistent_keepalive=p["keepalive"])
            old = db.scalar(select(WireguardPeer).where(WireguardPeer.public_key == b.public_key))
            if old and old.group_id == job.g.id:
                job.keep(old, "WireGuard peer", old.name, "already stored")
            elif old or wg.conflicts(site, b.allowed_ips, b.tunnel_address):
                job.problems.append(f"{b.name}: the key or its addresses are already used by another peer, so it was not stored again.")
            else:
                o = WireguardPeer(group_id=job.g.id, owner_id=job.user.id, source="chat", source_ref=f"Instruction {job.tid}", verification_state="UNVERIFIED", evidence="Never checked", **b.model_dump())
                db.add(o)
                db.flush()
                audit(db, job.user, "create", o, after=row_dict(o))
                job.keep(o, "WireGuard peer", o.name, "saved", ", ".join(o.allowed_ips))
    except ValidationError as e:
        job.problems.append("WireGuard: " + "; ".join(str(i["msg"]).replace("Value error, ", "") for i in e.errors()))
    if "secrets.use" in job.may:
        whole = intake.MARKER.sub(lambda m: job.secrets[int(m[1]) - 1], r.wireguard)
        _vault(job, f"WireGuard configuration {name}", "wireguard_private_key", "", whole)
        job.lines.append("The complete WireGuard file with its keys is stored encrypted under Secrets.")
    job.lines.append("I can watch a tunnel only if it ends on this Uplinko server. Set it up there with: sudo uplinko-agent wireguard")


def _save_note(job: Job, text: str, shared: bool, scope: str = "", category: str = "", said: str = "") -> Note:
    text = text.strip()
    if has_secret(text) or intake.MARKER.search(text):
        text = intake.MARKER.sub("[removed]", redact(text))
    old = job.db.scalar(select(Note).where(Note.group_id == job.g.id, Note.owner_id == job.user.id, Note.body == text).limit(1))
    if old:
        job.keep(old, "note", old.title, "already stored")
        return old
    if not scope:
        scope, category = words.category(text)
    title = text.splitlines()[0]
    n = Note(group_id=job.g.id, owner_id=job.user.id, title=title if len(title) <= 80 else title[:79].rstrip() + "…", body=text, tags=[], private=not shared, scope=scope if not shared or scope != "personal" else "network", category=category, source="chat", source_ref=f"Instruction {job.tid}",
             custom={"Your words": redact(said)[:2000]} if said and norm(said) != norm(text) else {})
    job.db.add(n)
    job.db.flush()
    audit(job.db, job.user, "create", n, after=row_dict(n))
    job.keep(n, "note", n.title, "saved", "everyone in this network can read it" if shared else "only you can read it")
    return n


def _note(job: Job, r: intake.Read) -> tuple[str, str]:
    text = r.rest[0]
    if not text:
        return "partial", "Nothing was saved, because there is no text. Write it in the same message, for example: Remember that the spare router is in rack B4."
    if r.unplaced:
        r.kind = "store"
        _store(job, r)
        return _finish(job, r, [])
    job.step("Saving the note")
    if r.shared:
        text = re.sub(r"^(?:for|with)\s+(?:everyone|everybody|all|the\s+team|my\s+team|the\s+network)\s*(?:that|:|,)?\s*", "", text, flags=re.I)
    _save_note(job, text, r.shared)
    job.db.commit()
    _read_back(job)
    s = job.saved[-1]
    if s["action"] == "already stored":
        return "completed", "This was already stored. I made no second copy."
    extra = " No reminder was set. For that, say: Remind me tomorrow at 9 am to …" if re.match(r"to\s", text, re.I) else ""
    return "completed", f"Saved: “{s['name']}”. " + ("Everyone who may see this network can read it." if r.shared else "Only you can read it in the program. To share it, say: Remember for everyone that …") + extra


def _rename(job: Job, old: str, new: str) -> tuple[str, str]:
    db = job.db
    rows = list(db.scalars(select(NetworkDevice).where(NetworkDevice.group_id == job.g.id)))
    d = next((x for x in rows if norm(x.name) == norm(old)), None)
    if not d:
        return "partial", f"{old} is not stored in {job.g.name}, so nothing was renamed."
    if any(x is not d and norm(x.name) == norm(new) for x in rows):
        return "partial", f"A device called {new} already exists. Nothing was renamed."
    before = row_dict(d)
    d.name, d.source_ref = new, d.source_ref.replace(f" ({UNNAMED})", "")
    db.flush()
    audit(db, job.user, "update", d, changes=diff(before, row_dict(d)))
    db.commit()
    job.focus = d.id
    return "completed", f"{before['name']} is now called {new}. The old name stays in the change history."


def _monitor(job: Job, r: intake.Read, on: bool) -> tuple[str, str]:
    db = job.db
    job.step("Changing the monitoring" if on else "Stopping the monitoring")
    rows = list(db.scalars(select(NetworkDevice).where(NetworkDevice.group_id == job.g.id).order_by(NetworkDevice.name)))
    chosen = [d for d in rows if d.name in r.names] or ([d for d in rows if d.device_type in r.types] if r.types else rows if on else [])
    if not on and not chosen:
        return "partial", "Which device? Say for example: Stop monitoring Core-R1. I changed nothing."
    if not rows:
        return "partial", answers._empty(job.g)
    good, bad = [], []
    for d in chosen:
        has = d.access_method == "ping" or db.scalar(select(DeviceCredential.id).where(DeviceCredential.device_id == d.id)) is not None
        if on and (not d.mgmt_address or d.access_method == "none" or not has):
            bad.append(d)
            continue
        if d.polling_enabled != on:
            before = row_dict(d)
            d.polling_enabled = on
            db.flush()
            audit(db, job.user, "update", d, changes=diff(before, row_dict(d)))
        good.append(d)
        if on and (p := _allow(job, d.mgmt_address)):
            job.problems.append(p)
    db.commit()
    job.missing += [{"device": d.name, "missing": gaps(db, d)} for d in bad]
    from ..discovery.collector import config_for
    c = config_for(db, job.g.id)
    if len(good) == 1:
        job.focus = good[0].id
    out = []
    if good:
        out.append(f"{', '.join(d.name for d in good)}: monitoring is {'on. I check every ' + str(c.poll_interval_seconds) + ' seconds and show an alert here after ' + str(c.down_after_failures) + ' failed checks, with the recorded backup.' if on else 'off.'}")
    if on and good and not c.enabled:
        job.problems.append("Monitoring is switched off for this whole network. Turn it on under Monitoring.")
    out += [f"{d.name} cannot be monitored yet. Missing: {'; '.join(gaps(db, d)[:2])}." for d in bad]
    job.done()
    return "partial" if bad or job.problems else "completed", "\n".join([*job.lines, *out, *job.problems])


# ---------------------------------------------------------------- collecting
def _read(did: int, gid: int, full: bool, wait: float = 60) -> tuple[bool, str]:
    """One reading through the schedule, so that the monitoring never reads the same device at the same time."""
    from ..monitoring.worker import poll_device
    who, until = scheduler.owner("agent"), time.monotonic() + wait
    while time.monotonic() < until:
        with system_session() as db:
            j = scheduler.claim(db, "device", did, gid, who)
        if j:
            ok, error, refused = False, "Interrupted", False
            try:
                ok, error, refused = poll_device(did, full)
            finally:
                with system_session() as db:
                    scheduler.finish(db, j, who, ok, "" if ok else error, backoff=refused)
            return ok, error
        time.sleep(0.5)
    return False, "The device is being read by the monitoring at the moment"


def _collect(job: Job, r: intake.Read, ids: list[int]) -> list[int]:
    db, gid = job.db, job.g.id
    _update(job.tid, lane="long")      # from here on it waits for devices, and holds up nothing else
    job.step("Checking what is already stored")
    rows = list(db.scalars(select(NetworkDevice).where(NetworkDevice.group_id == gid).order_by(NetworkDevice.name)))
    if r.collect:
        scope = [d for d in rows if d.name in r.names] or rows
        ids = [d.id for d in scope]
    n = {m.__name__: db.scalar(select(func.count()).select_from(m).where(m.group_id == gid)) for m in (DeviceInterface, IpAddress)}
    job.done(f"{len(rows)} devices, {n['DeviceInterface']} interfaces, {n['IpAddress']} addresses, {len(links.current(db, gid))} connections")
    if not ids:
        return []
    job.step("Finding what is missing")
    todo, skipped = [], []
    creds = set(db.scalars(select(DeviceCredential.device_id).where(DeviceCredential.group_id == gid)))
    nets = db.get(Group, gid).authorized_networks or []
    for d in rows:
        if d.id not in ids:
            continue
        reason = ("no management address is stored" if not d.mgmt_address else "no access method and login are stored" if d.access_method == "none" else
                  "no login is stored" if d.access_method != "ping" and d.id not in creds else
                  "the administrator has not allowed the server to contact this address" if not _authorized(d.mgmt_address, nets) else "")
        if reason:
            skipped.append(d)
            answer = None
            if d.mgmt_address and d.access_method == "none" and _authorized(d.mgmt_address, nets):
                answer = icmp(d.mgmt_address)
            job.read.append({"device": d.name, "ok": False, "reason": reason + ("" if answer is None else "; it answers ping" if answer else "; it does not answer ping"), "skipped": True})
        else:
            todo.append((d.id, d.name))
    db.commit()
    job.done(f"{len(todo)} devices can be read, {len(skipped)} cannot")
    if todo:
        job.step(f"Reading {len(todo)} device{'' if len(todo) == 1 else 's'}")
        finished = 0
        result: dict[int, tuple[bool, str]] = {}
        with ThreadPoolExecutor(READERS, thread_name_prefix="agent-read") as pool:
            futures = {pool.submit(_read, i, gid, True): (i, name) for i, name in todo}
            for f in as_completed(futures):
                i, name = futures[f]
                result[i], finished = f.result(), finished + 1
                job.detail(f"{finished} of {len(todo)} done, last: {name} {'read' if result[i][0] else 'not read'}")
            job.done(f"{sum(ok for ok, _ in result.values())} of {len(todo)} read")
            db.expire_all()
            first = [i for i, (ok, _) in result.items() if ok and db.scalar(select(DeviceInterface.id).where(DeviceInterface.device_id == i, DeviceInterface.counters.cast(_TEXT) != "{}", DeviceInterface.rx_bps.is_(None)).limit(1))]
            db.commit()
            if first:
                job.step("Second reading for the traffic")
                time.sleep(SECOND_READING)
                list(pool.map(lambda i: _read(i, gid, False), first))
                job.done()
        db.expire_all()
        for i, name in todo:
            ok, error = result[i]
            d = db.get(NetworkDevice, i)
            if ok and d and UNNAMED in d.source_ref and d.identity and not any(norm(x.name) == norm(d.identity) for x in rows if x.id != d.id):
                before = row_dict(d)
                d.name, d.source_ref = d.identity[:120], d.source_ref.replace(f" ({UNNAMED})", " (name read from the device)")
                db.flush()
                audit(db, job.user, "update", d, changes=diff(before, row_dict(d)))
                db.commit()
                job.lines.append(f"{name} calls itself {d.name}, so I stored it under this name.")
            job.read.append({"device": d.name if d else name, "device_id": i, "ok": ok, "reason": "" if ok else error, "skipped": False})
    job.step("Organizing and saving")
    if r.collect:
        _neighbours(job, ids)
    links_after = 0
    for d in db.scalars(select(NetworkDevice).where(NetworkDevice.id.in_(ids), NetworkDevice.collected_at.is_not(None))):
        links.from_neighbors(db, d)  # neighbours that became known devices in the meantime
    verify_group(db, gid)
    db.commit()
    _read_back(job)
    links_after = len(links.current(db, gid))
    job.steps[-1]["detail"] = f"{links_after} connections known" + (f", {job.steps[-1]['detail']}" if job.steps[-1]["detail"] != "nothing new to save" else "")
    job.sources.add("devices, read-only")
    return ids


from sqlalchemy import Text as _TEXT  # noqa: E402


def _authorized(address: str, nets: list[str]) -> bool:
    from ..discovery import collector
    return collector.is_authorized(address, nets)


def _neighbours(job: Job, ids: list[int]) -> None:
    """Devices that a known device reports and that are not in the records yet. They are stored without access: the server does not contact them."""
    from ..discovery.collector import discovered_neighbors
    room, count = [records.room_for(job.db, job.g)], 0
    for n in discovered_neighbors(job.db, job.g.id):
        if count == 100 or room[0] == 0:
            job.problems.append("More neighbour devices were reported than I stored. The complete list is on the Devices page.")
            break
        name, platform = n["name"].split(".")[0][:120] or n["name"][:120], f"{n['platform']} {n['name']}"
        address = n["address"] if intake.IP.fullmatch(n["address"] or "") else None
        d = _new_device(job, room, "neighbor", f"{(n.get('protocol') or 'neighbour protocol').upper()}: seen by {', '.join(n['seen_by'][:3])}", name=name, mgmt_address=address, vendor=intake._first(intake.VENDORS, platform) or "other",
                        device_type=intake._first(intake.TYPES, platform) or "other")
        d.model = n["platform"][:160]
        job.keep(d, "device", d.name, "discovered", f"reported by {', '.join(n['seen_by'][:3])}")
        count += 1
    job.db.flush()


# ---------------------------------------------------------------- the report
def _finish(job: Job, r: intake.Read, ids: list[int]) -> tuple[str, str]:
    db, g, out = job.db, job.g, []
    rows = [d for d in db.scalars(select(NetworkDevice).where(NetworkDevice.group_id == g.id).order_by(NetworkDevice.name)) if d.id in ids or any(s["id"] == d.id and s["kind"] == "device" for s in job.saved)]
    ok = [x for x in job.read if x["ok"]]
    if r.collect and not rows:
        return "partial", "\n".join([*job.lines, f"{g.name} has no devices yet, so there is nothing to collect. I do not search a network on my own. Tell me at least one device, for example:", "Add MikroTik router Core-R1 at 10.0.0.1, and then its API login", "Its neighbours are then found automatically."])
    if r.collect:
        out.append(f"{g.name}: {len(ok)} of {len(job.read)} devices were read now.")
    for x in ok:
        d = db.get(NetworkDevice, x["device_id"])
        ports = answers._ports(db, d)
        a, v = (db.scalar(select(func.count()).select_from(m).where(m.device_id == d.id)) for m in (IpAddress, Vlan))
        ls = len(links.current(db, g.id, "link", d.id))
        rx, tx = (max((getattr(i, k) for i in ports if getattr(i, k) is not None), default=None) for k in ("rx_bps", "tx_bps"))
        x |= {"interfaces": len(ports), "up": sum(bool(i.oper_up) for i in ports), "addresses": a, "vlans": v, "links": ls}
        out.append(f"- {d.name}: {answers.what(d)}{', ' + d.os_version if d.os_version else ''}. {count(len(ports), 'interface')} ({x['up']} up), {count(a, 'address')}, {count(v, 'VLAN')}, {count(ls, 'connection')}" + (f", busiest port in {answers.bps(rx)} / out {answers.bps(tx)}" if rx is not None or tx is not None else ""))
        if d.collect_warnings:
            out.append(f"  Not reported: {'; '.join(map(str, d.collect_warnings[:4]))}")
    failed = [x for x in job.read if not x["ok"]]
    if failed:
        out.append("Not read:")
        out += [f"- {x['device']}: {x['reason'].rstrip('.')}" for x in failed[:40]]
    kept = [s for s in job.saved if s["action"] not in ("already stored", "discovered") and not s.get("told")]
    if kept and not (r.collect and not r.devices and not r.links and not r.rest):
        out.insert(0, "Saved:\n" + "\n".join(f"- {s['kind']} {s['name']}" + (f" ({s['detail']})" if s["detail"] else "") + (", updated" if s["action"] == "updated" else "") for s in kept[:60]))
    same = [s for s in job.saved if s["action"] == "already stored" and not s.get("told")]
    if same:
        out.append(f"Already stored, no second copy made: {', '.join(s['name'] for s in same[:12])}" + (f" and {len(same) - 12} more" if len(same) > 12 else ""))
    if new := [s for s in job.saved if s["action"] == "discovered"]:
        out.append("Newly found through neighbours, stored without access:")
        out += [f"- {s['name']} ({s['detail']})" for s in new[:30]]
    if r.collect and (ls := links.current(db, g.id)):
        names = answers._names(db, g.id)
        out.append("Connections:")
        out += [answers.link_line(db, x, names) for x in ls[:25]] + ([f"and {len(ls) - 25} more"] if len(ls) > 25 else [])
    for d in db.scalars(select(NetworkDevice).where(NetworkDevice.group_id == g.id).order_by(NetworkDevice.name)) if r.collect else rows:
        if m := gaps(db, d, {"addresses", "links"} if r.collect else set()):
            job.missing.append({"device": d.name, "missing": m})
    if job.missing:
        out.append("Still missing:")
        out += [f"- {x['device']}: {'; '.join(x['missing'])}" for x in job.missing[:40]]
    watched = [d.name for d in rows if d.polling_enabled and d.id in ids]
    if watched and not r.collect:
        out.append(f"Monitoring is on for {', '.join(watched)}. I show an alert here when it stops answering.")
    out += job.lines
    if job.problems:
        out += ["Please note:"] + [f"- {p}" for p in dict.fromkeys(job.problems)]
    if job.questions:
        out += ["I need to know:"] + [f"- {q}" for q in dict.fromkeys(job.questions)]
    if len(rows) == 1:
        job.focus = rows[0].id
    if not out and job.new_network:
        return "completed", f"{g.name} is empty and ready. Tell me its first device, for example: Add MikroTik router Core-R1 at 10.0.0.1, and then its API login"
    if not out:
        assistant.ask(job, "I found nothing in this that I can store or carry out. What shall I do with it?", {"type": "more", "text": job.text})
        return "partial", job.questions[-1]
    return "partial" if failed or job.questions or job.problems or job.missing else "completed", "\n".join(out)


# ---------------------------------------------------------------- the process
class Runner:
    """Takes up waiting tasks. It lives in the AI process, so a slow model never holds up the rest of the server."""

    def __init__(self, workers: int = 8):
        self.pool, self.workers, self.stop, self.running, self.wake = ThreadPoolExecutor(workers, thread_name_prefix="agent"), workers, threading.Event(), set(), threading.Event()

    def start(self) -> None:
        from . import chat
        chat.interrupted()
        threading.Thread(target=self.loop, name="agent-tasks", daemon=True).start()
        threading.Thread(target=self.listen, name="agent-wake", daemon=True).start()
        threading.Thread(target=self.ready, name="ai-ready", daemon=True).start()

    def listen(self) -> None:
        """The database says when an instruction arrives, so none waits for the next look. Without this connection the loop still finds it."""
        while not self.stop.is_set():
            try:
                with psycopg.connect(get_settings().app_db_url.set(drivername="postgresql").render_as_string(hide_password=False), autocommit=True) as c:
                    c.execute("LISTEN agent_tasks")
                    while not self.stop.is_set():
                        for _ in c.notifies(timeout=5):
                            self.wake.set()
            except Exception:
                log.warning("No wake-up calls from the database; looking every 0.7 seconds", exc_info=True)
                self.stop.wait(10)

    def ready(self) -> None:
        """Keeps the models loaded: at the start, after a restart of the AI service, and after a change of the models."""
        warmed: frozenset | None = None
        too_large: frozenset = frozenset()
        ollama.release_others()
        while not self.stop.is_set():
            try:
                if (here := ollama.loaded()) is None:
                    warmed = None            # the service is away
                elif here[0] and (here[0] != warmed or here[0] - here[1] - too_large):
                    start = time.monotonic()
                    warmed = here[0] if chat_agent.warm() else None
                    if warmed and (after := ollama.loaded()):
                        too_large = after[0] - after[1]   # both do not fit at the same time; trying again and again would only make it slower
                        log.info("AI models ready after %.1f s: %s%s", time.monotonic() - start, ", ".join(sorted(after[1])), f"; not enough memory to keep {', '.join(sorted(too_large))} loaded as well" if too_large else "")
            except Exception:
                log.warning("Preparing the AI models failed", exc_info=True)
            self.stop.wait(5)

    def loop(self) -> None:
        first = True
        while not self.stop.is_set():
            try:
                self.running = {f for f in self.running if not f.done()}
                with system_session() as db:
                    if first:  # there is one such process, so what is marked as running was interrupted by its end
                        db.execute(update(AgentTask).where(AgentTask.status == "running").values(lease_until=now() - timedelta(seconds=1)))
                        db.commit()
                        first = False
                    tid = claim(db) if len(self.running) < self.workers else None
                if tid:
                    self.running.add(self.pool.submit(run, tid))
                    continue
            except Exception:
                log.exception("Taking up tasks failed")
                self.stop.wait(5)
            self.wake.wait(0.7)
            self.wake.clear()

    def close(self) -> None:
        self.stop.set()
        self.wake.set()
        self.pool.shutdown(wait=False, cancel_futures=True)
