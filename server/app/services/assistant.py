"""The assistant's own steps: groups, sites, organizations, assignments, reminders, things to remember, deleting after a confirmation.

A step comes from the rules or from the AI model; both are carried out here, with the same checks. Each step is written into the plan of the
task, with its result. A question that is still open is stored with the task, so the next message can answer it, also after a restart."""
import re
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import delete, func, or_, select
from sqlalchemy.orm import Session

from ..ai_engine.planner import Step, own_words, unfounded
from ..models import AgentMessage, AgentTask, DeviceGroup, Embedding, Group, Location, NetworkDevice, Note, Organization, Reminder, now
from ..transmission.drafts import norm
from . import intake, words
from .answers import at, count, what
from .audit import audit, diff, row_dict
from .configfile import kind_of

KINDS = {"group": DeviceGroup, "site": Location, "organization": Organization, "device": NetworkDevice}
IT = re.compile(r"^(?:it|them|this|that|this\s+one|that\s+one|(?:the|this|that)\s+(?:(?:new|last|same)\s+)?(?:device|router|switch|olt|one)|(?:the\s+)?new\s+(?:device|router|switch|olt|one)|both|both\s+of\s+them)$", re.I)


@dataclass
class Memory:
    """What was said just before: the open question, and the records that the last instructions were about."""
    pending: dict = field(default_factory=dict)
    recent: list[AgentTask | AgentMessage] = field(default_factory=list)

    def last(self, kind: str) -> list[int]:
        """Ids of records of this kind from recent instructions, the newest instruction first."""
        return [s["id"] for t in self.recent for s in reversed((t.result or {}).get("saved") or []) if s["kind"] == kind and s.get("id")]


def recall(db: Session, owner: int, gid: int | None, before: datetime) -> Memory:
    """The last exchanges before this moment, from the conversation and from the tasks, the newest first."""
    def of(m):
        return select(m).where(or_(m.group_id == gid, m.group_id.is_(None)), m.owner_id == owner, m.created_at < before, m.finished_at > now() - timedelta(hours=12)).order_by(m.created_at.desc()).limit(8)
    rows = sorted([*db.scalars(of(AgentTask)), *db.scalars(of(AgentMessage).where(AgentMessage.task_id.is_(None)))], key=lambda x: x.created_at, reverse=True)[:8]
    pending = rows[0].pending or {} if rows else {}
    if not pending:
        # A word of small talk does not end a question about work. A yes or no counts only for what was said directly before: otherwise
        # "yes" to a friendly question could confirm a deletion.
        for x in rows[1:4]:
            if rows[rows.index(x) - 1].kind != "chat":
                break
            if x.pending:
                pending = x.pending if x.pending.get("type") not in ("confirm", "note") else {}
                break
    return Memory(pending, rows)


def zone(name: str) -> ZoneInfo:
    try:
        return ZoneInfo(name or "UTC")
    except (KeyError, ValueError, OSError):
        return ZoneInfo("UTC")


# ---------------------------------------------------------------- from words to steps, by rules
_AND = re.compile(r"(?:\s*[,;]\s*|\s+)(?:and\s+then|and|then|aur)\s+(?=(?:please\s+)?(?:remind\s+(?:me|us)\b|(?:put|move|add|assign)\s+(?:it|them|this|that|both|the\s+new\s+\w+)\s+(?:to|in|into|under)\b|(?:create|make|add)\s+(?:a\s+|an\s+)?(?:new\s+)?(?:group|site|organi[sz]ation|reminder)\b|remember\b))", re.I)
_SENTENCE = re.compile(r"\n|;|(?<=[.!?])\s+(?=[A-Z\"“\[]|please\b|and\b|then\b|also\b|remind\b|remember\b|create\b|add\b|put\b|move\b)")


def by_rules(text: str, local: datetime, known: list[str]) -> tuple[list[Step], str]:
    """(steps, the words that are left for the network rules)."""
    if kind_of(text):
        return [], text
    steps: list[Step] = []
    left: list[str] = []
    for line in _SENTENCE.split(text):
        for seg in _AND.split(line):
            s = _step(seg.strip(), local, known) if seg.strip() else None
            if s:
                steps.append(s)
            else:
                left.append(seg)
    return (steps, "\n".join(left).strip()) if steps else ([], text)


def _step(seg: str, local: datetime, known: list[str]) -> Step | None:
    from . import memory
    if intake.MARKER.search(seg):
        return None
    if x := words.make(seg):
        if x.kind == "group":
            return Step(tool="create_group", name=x.name, code=x.code, description=x.description, location=x.location, organization=x.organization, group=x.parent)
        return Step(tool="create_site", name=x.name, location=x.location, organization=x.organization) if x.kind == "site" else Step(tool="create_organization", name=x.name, description=", ".join(y for y in (x.code, x.description, x.location) if y))
    if r := words.remind(seg, local):
        return Step(tool="remind", text=r.text, when=r.due.isoformat(timespec="minutes") if r.due else "", repeat=r.repeat)
    if (a := words.assign(seg)) and not intake.IP.search(seg):
        return Step(tool="assign", name=a.subject, description="that" if not a.target else "", **({a.kind: a.target} if a.kind else {}), category=a.kind)
    if m := re.match(words.POLITE + r"(?:delete|remove|forget|erase)\s+(?:the\s+|my\s+)?(?:(device|router|switch|olt|group|site|organi[sz]ation|note|reminder|preference)\s+)?(?:(?:called|named|about|that|to|of)\s+)*(.+?)[.!]*$", seg, re.I):
        kind = (m[1] or "").lower().replace("isation", "ization")
        target = m[2].strip(" \"'“”")
        if not kind and (t := re.fullmatch(r"(.+?)\s+(device|router|switch|olt|group|site|organization|note|reminder)", target, re.I)):
            target, kind = t[1], t[2].lower()
        kind = "device" if kind in ("router", "switch", "olt") else kind
        if not kind and any(norm(k) == norm(target) for k in known):
            kind = "device"
        if re.match(words.POLITE + "forget", seg, re.I) and kind in ("", "preference"):
            kind = "note"
        return Step(tool="delete", name=target, category=kind)
    note = memory.wanted(seg)
    fact = note if note is not None else seg if words.PREFERENCE.search(seg) and not re.search(r"\bneed\s+(?:an?|some|new|to|another)\b", seg, re.I) and not intake.QUESTION.search(seg) and not words.REQUEST.search(seg) else None
    if fact and words.PREFERENCE.search(fact) and not intake.IP.search(fact) and not re.match(r"(?:for|with)\s+(?:everyone|everybody|all|the\s+team|my\s+team|the\s+network)\b", fact, re.I):
        return Step(tool="remember", text=re.sub(r"^that\s+", "", fact, flags=re.I), category="preference", scope="personal")
    return None


# ---------------------------------------------------------------- the open question
def continued(job, text: str) -> tuple[list[Step] | None, str, str]:
    """(steps to carry out now, the text to go on with, an answer that ends the task). Resolves a short reply against the open question."""
    p = job.memory.pending
    if not p:
        return None, text, ""
    kind, said = p.get("type"), text.strip()
    if kind in ("confirm", "note"):
        if words.NO.match(said):
            return None, text, "Good. I did nothing."
        if kind == "confirm" and words.YES.match(said):
            job.confirmed = True
            return [Step(**s) for s in p["steps"]], "", ""
        if kind == "note" and (words.KEEP.match(said) or words.YES.match(said)):
            return [Step(tool="remember", text=p["text"], **dict(zip(("scope", "category"), words.category(p["text"]), strict=True)))], "", ""
    elif kind == "choose":
        hits = [o for o in p["options"] if norm(o) == norm(said)] or [o for o in p["options"] if len(said) < 80 and intake.mentions(said, [o])]
        if len(hits) == 1:
            return [Step(**{**s, p["field"]: hits[0]}) for s in p["steps"]], "", ""
        if words.NO.match(said):
            return None, text, "Good. I did nothing."
    elif kind == "when":
        due, repeat, _ = words.when(said, job.local)
        if due and len(said) < 80:
            return [Step(tool="remind", text=p["text"], when=due.isoformat(timespec="minutes"), repeat=repeat if repeat != "none" else p.get("repeat", "none"))], "", ""
    elif kind == "device" and not intake.IP.search(said) and not intake.QUESTION.search(said):
        # The login or the kind of a device that was asked for; the person does not have to repeat the name.
        if (intake.MARKER.search(said) or intake._first(intake.VENDORS, said) and len(said) < 60) and not intake.mentions(said, [d for d in job.devices() if d != p["name"]]):
            glue = ": " if intake.MARKER.search(said) else " is a "
            return None, said if intake.mentions(said, [p["name"]]) else p["name"] + glue + said, ""
    elif kind == "more" and len(said) < 400 and not words.REQUEST.search(said) and not intake.QUESTION.search(said):
        return None, f"{p['text']}\n{said}", ""
    return None, text, ""


def ask(job, question: str, pending: dict, choices: list[str] | None = None) -> None:
    """One question at a time is kept open; the others are only shown."""
    job.questions.append(question)
    if not job.pending:
        job.pending = pending
        job.choices = (choices or [])[:8]


# ---------------------------------------------------------------- carrying out
def run(job, steps: list[Step], by: str = "rules", said: str = "") -> None:
    """Each step is committed and read back before it is reported."""
    known = context(job.db, job.g, said) if by == "model" else ""
    for s in steps:
        entry = job.plan_step(s, by)
        if by == "model" and (bad := unfounded(s, said, known)):
            entry["state"] = "asked"
            ask(job, f"I understood: {describe(s)}. You did not write {', '.join(bad[:4])} in exactly this way. Is it right?", {"type": "confirm", "steps": [s.model_dump(exclude_defaults=True)]}, ["Yes", "No"])
            continue
        if by == "model":  # what the model adds of its own is left out
            if s.description and not own_words(s.description, said):
                s.description = entry["args"]["description"] = ""
            if s.tool == "remember" and not own_words(s.text, said):
                s.text = said
        before = len(job.questions), len(job.told)
        DO[s.tool](job, s, by, said)
        entry["state"] = "asked" if len(job.questions) > before[0] else "done"
        entry["result"] = " ".join(job.told[before[1]:])[:300]
        job.db.commit()


def describe(s: Step) -> str:
    parts = {"create_group": f"create the group {s.name}", "create_site": f"create the site {s.name}", "create_organization": f"create the organization {s.name}", "assign": f"put {s.name} into {s.group or s.site}", "save_device": f"store the device {s.name} {s.ip}".strip(),
             "connect": f"{s.name} {s.port} is connected to {s.other} {s.other_port}".replace("  ", " ").strip(), "set_backup": f"{s.other} is the backup of {s.name}", "save_vlan": f"VLAN {s.vlan} is {s.name}", "remember": f"remember “{s.text}”", "delete": f"delete {s.name}"}
    extra = [f"{k} {v}" for k, v in (("code", s.code), ("description", s.description), ("location", s.location), ("organization", s.organization)) if v and s.tool.startswith("create")]
    return parts.get(s.tool, s.tool.replace("_", " ") + (f" {s.name}" if s.name else "")) + (f" ({', '.join(extra)})" if extra else "")


def context(db: Session, g: Group, said: str | None = None) -> str:
    """The names that exist. With said (the message and what was said before it): all that it may mean, and the newest few. A model reads five hundred names in half a minute, and mixes them up."""
    parts = {w.lower() for w in re.findall(r"[^\W_]{2,}", said or "")}

    def fits(name: str) -> bool:
        mine = [w.lower() for w in re.findall(r"[^\W_]{2,}", name)]
        return any(w in parts or len(w) > 3 and any(len(p) > 3 and (w.startswith(p[:5]) or p.startswith(w[:5])) for p in parts) for w in mine)

    def names(rows: list[tuple[str, str]]) -> str:
        if said is not None:
            hit = [r for r in rows if fits(r[0]) or fits(r[1])][:30]
            rows = [*hit, *(r for r in rows if r not in hit)][:max(len(hit), 12)]
        return ", ".join(f"{n} ({c})" if c else n for n, c in rows) or "none"

    def of(m) -> list[tuple[str, str]]:
        return [(n, "") for n in db.scalars(select(m.name).where(m.group_id == g.id).order_by(m.id.desc()).limit(5000 if said is not None else 150))]
    groups = [(x.name, x.code) for x in db.scalars(select(DeviceGroup).where(DeviceGroup.group_id == g.id).order_by(DeviceGroup.id.desc()).limit(500))]
    return f"Network: {g.name}\nGroups: {names(groups)}\nSites: {names(of(Location))}\nOrganizations: {names(of(Organization))}\nDevices: {names(of(NetworkDevice))}"


def find(db: Session, gid: int, model, name: str) -> Any:
    rows = list(db.scalars(select(model).where(model.group_id == gid)))
    keys = {norm(name), norm(re.sub(r"\s*(?:group|site|network|organization)$", "", name, flags=re.I))} - {""}
    hits = [x for x in rows if norm(x.name) in keys or (model is DeviceGroup and x.code and norm(x.code) in keys)]
    if not hits and model is DeviceGroup:
        hits = [x for x in rows if norm(f"{x.name} {x.code} {x.description}") in keys or norm(f"{x.name} {x.code}") in keys or norm(f"{x.name} {x.description}") in keys]
    return hits[0] if len(hits) == 1 else next((x for x in hits if norm(x.name) == norm(name)), None)


def _base(job, by: str) -> dict:
    return {"group_id": job.g.id, "owner_id": job.user.id, "source": "chat", "source_ref": f"Instruction {job.tid}" + (" (read by the AI model)" if by == "model" else ""), "verification_state": "UNVERIFIED"}


def _put(job, model, kind: str, by: str, found, values: dict) -> tuple[Any, str]:
    """Creates a record or fills in what is new. Returns it and what happened."""
    values = {k: v for k, v in values.items() if v not in ("", None)}
    if found is None:
        o = model(**_base(job, by), **values)
        job.db.add(o)
        job.db.flush()
        audit(job.db, job.user, "create", o, after=row_dict(o))
        action = "saved"
    else:
        o, before = found, row_dict(found)
        for k, v in values.items():
            if k != "name":
                setattr(o, k, v)
        job.db.flush()
        changes = diff(before, row_dict(o))
        if changes:
            audit(job.db, job.user, "update", o, changes=changes)
        action = "updated" if changes else "already stored"
    job.keep(o, kind, o.name, action)
    job.saved[-1]["told"] = True
    job.confirm(o)
    return o, action


VERB = {"saved": "Created", "updated": "Updated", "already stored": "Already stored, no second one made:"}


def _site_for(job, place: str, by: str) -> int | None:
    if not place:
        return None
    hit = find(job.db, job.g.id, Location, place) or find(job.db, job.g.id, Location, place.split(",")[0])
    if hit:
        if "," in place and not hit.address:
            hit.address = place
            job.db.flush()
        return hit.id
    o, _ = _put(job, Location, "site", by, None, {"name": place.split(",")[0].strip()[:120], "address": place if "," in place else ""})
    return o.id


def _organization_for(job, name: str, by: str) -> int | None:
    return (find(job.db, job.g.id, Organization, name) or _put(job, Organization, "organization", by, None, {"name": name[:160]})[0]).id if name else None


def group_line(db: Session, x: DeviceGroup) -> list[str]:
    site, org, parent = db.get(Location, x.location_id) if x.location_id else None, db.get(Organization, x.organization_id) if x.organization_id else None, db.get(DeviceGroup, x.parent_id) if x.parent_id else None
    g = db.get(Group, x.group_id)
    return [f"- Name: {x.name}", *([f"- Code: {x.code}"] if x.code else []), *([f"- Description: {x.description}"] if x.description else []), *([f"- Location: {site.address or site.name}"] if site else []),
            *([f"- Organization: {org.name}"] if org else []), *([f"- Part of group: {parent.name}"] if parent else []), f"- Network: {g.name}"]


def _create_group(job, s: Step, by: str, said: str) -> None:
    job.need("records.write", "change this network")
    if not s.name:
        return ask(job, "What is the name of the group?", {"type": "more", "text": said or "Create a group called"})
    parent = find(job.db, job.g.id, DeviceGroup, s.group) if s.group else None
    if s.group and not parent:
        return ask(job, f"There is no group called {s.group}. Shall I create {s.group} first and then {s.name} inside it?", {"type": "confirm", "steps": [Step(tool="create_group", name=s.group).model_dump(exclude_defaults=True), s.model_dump(exclude_defaults=True)]}, ["Yes", "No"])
    rows = [x for x in job.db.scalars(select(DeviceGroup).where(DeviceGroup.group_id == job.g.id)) if norm(x.name) == norm(s.name)]
    # The same name with another code is another group: KT | MSG009 and KT | MSG010.
    old = next((x for x in rows if not s.code or not x.code or norm(x.code) == norm(s.code)), None)
    x, action = _put(job, DeviceGroup, "group", by, old, {"name": s.name[:160], "code": s.code, "description": s.description, "location_id": _site_for(job, s.location, by), "organization_id": _organization_for(job, s.organization, by), "parent_id": parent.id if parent and (not old or parent.id != old.id) else None})
    job.told.append("\n".join([f"{VERB[action]} group {x.name}", *group_line(job.db, x)]))


def _create_site(job, s: Step, by: str, said: str) -> None:
    job.need("records.write", "change this network")
    if not s.name:
        return ask(job, "What is the name of the site?", {"type": "more", "text": said or "Create a site called"})
    x, action = _put(job, Location, "site", by, find(job.db, job.g.id, Location, s.name), {"name": s.name[:120], "address": s.location})
    job.told.append(f"{VERB[action]} site {x.name}" + (f"\n- Location: {x.address}" if x.address else "") + f"\n- Network: {job.g.name}")


def _create_organization(job, s: Step, by: str, said: str) -> None:
    job.need("records.write", "change this network")
    if not s.name:
        return ask(job, "What is the name of the organization?", {"type": "more", "text": said or "Create an organization called"})
    x, action = _put(job, Organization, "organization", by, find(job.db, job.g.id, Organization, s.name), {"name": s.name[:160], "notes": s.description})
    job.told.append(f"{VERB[action]} organization {x.name}" + (f"\n- Notes: {x.notes}" if x.notes else ""))


def _which(job, s: Step) -> list[NetworkDevice] | None:
    """The devices that the words mean. None: a question was asked."""
    rows = list(job.db.scalars(select(NetworkDevice).where(NetworkDevice.group_id == job.g.id).order_by(NetworkDevice.name)))
    by = {d.name: d for d in rows}
    if hits := list(dict.fromkeys(n for _, _, n in intake.mentions(s.name, by))):
        return [by[n] for n in hits]
    if IT.match(s.name.strip()):
        kind = next((t for t, r in intake.TYPES if re.search(r, s.name, re.I)), "")
        ids = [x["id"] for x in reversed(job.saved) if x["kind"] == "device"] or job.memory.last("device")
        focus = next((t.result["focus"] for t in job.memory.recent if (t.result or {}).get("focus")), None)
        found = [d for i in dict.fromkeys([*ids, *([focus] if focus else [])]) for d in rows if d.id == i and (not kind or d.device_type in (kind, "other"))]
        if re.search(r"\bnew\b", s.name, re.I) and not found:
            found = [d for d in sorted(rows, key=lambda d: d.id, reverse=True) if (not kind or d.device_type == kind) and d.created_at > now() - timedelta(days=2)]
        if found:
            return found if re.search(r"\b(?:them|both)\b", s.name, re.I) else found[:1]
        fit = [d for d in rows if not kind or d.device_type == kind]
        if len(fit) == 1:
            return fit
        if not fit:
            ask(job, f"I know no {kind or 'device'} in {job.g.name} yet. Tell me its name and address, and I will store it.", {"type": "more", "text": s.name})
            return None
        ask(job, f"Which {kind or 'device'} do you mean?", {"type": "choose", "field": "name", "options": [d.name for d in fit][:30], "steps": [s.model_dump(exclude_defaults=True)]}, [d.name for d in fit])
        return None
    name = intake._name(s.name, len(s.name), len(s.name), [])
    if name and re.search(r"\d|[-_]", name):
        job.need("records.write", "change this network")
        read = intake.Read(devices=[intake.Dev(name=name, vendor=intake._first(intake.VENDORS, s.name), device_type=intake._first(intake.TYPES, s.name))])
        job.store(read)
        return [d] if (d := find(job.db, job.g.id, NetworkDevice, name)) else []
    ask(job, f"I know no device called {s.name} in {job.g.name}. " + ("Which one do you mean?" if rows else "Tell me its name and address, and I will store it."), {"type": "choose", "field": "name", "options": [d.name for d in rows][:30], "steps": [s.model_dump(exclude_defaults=True)]} if rows else {"type": "more", "text": s.name}, [d.name for d in rows])
    return None


def _assign(job, s: Step, by: str, said: str) -> None:
    job.need("records.write", "change this network")
    kind = "group" if s.group or s.category == "group" else "site" if s.site or s.category == "site" else ""
    if not kind:  # "it": whatever was created last
        kind = next((x["kind"] for x in [*reversed(job.saved), *(y for t in job.memory.recent for y in reversed((t.result or {}).get("saved") or []))] if x["kind"] in ("group", "site")), "group")
    model, target = KINDS[kind], s.group or s.site
    if target:
        t = find(job.db, job.g.id, model, target)
        if not t and kind == "group" and (site := find(job.db, job.g.id, Location, target)):
            kind, model, t = "site", Location, site
        if not t:
            create = Step(tool=f"create_{kind}", name=target).model_dump(exclude_defaults=True)
            return ask(job, f"There is no {kind} called {target} in {job.g.name}. Shall I create it and put {s.name} into it?", {"type": "confirm", "steps": [create, s.model_dump(exclude_defaults=True)]}, ["Yes", "No"])
    else:
        ids = [x["id"] for x in reversed(job.saved) if x["kind"] == kind] or job.memory.last(kind)
        rows = list(job.db.scalars(select(model).where(model.group_id == job.g.id).order_by(model.name)))
        t = next((x for i in ids for x in rows if x.id == i), None) or (rows[0] if len(rows) == 1 else None)
        if not t:
            if not rows:
                return ask(job, f"No {kind} is stored in {job.g.name} yet. What is its name?", {"type": "more", "text": f"Put {s.name} into the {kind}"})
            return ask(job, f"Which {kind} do you mean?", {"type": "choose", "field": kind, "options": [x.name for x in rows][:30], "steps": [s.model_dump(exclude_defaults=True)]}, [x.name for x in rows])
    devices = _which(job, s)
    if devices is None:
        return None
    column = "device_group_id" if kind == "group" else "location_id"
    for d in devices:
        before = row_dict(d)
        setattr(d, column, t.id)
        job.db.flush()
        if changes := diff(before, row_dict(d)):
            audit(job.db, job.user, "update", d, changes=changes)
        job.focus = d.id
        job.confirm(d)
    job.told.append(f"{', '.join(d.name for d in devices)} now belong{'s' if len(devices) == 1 else ''} to the {kind} {t.name}{' (' + t.code + ')' if kind == 'group' and t.code else ''}.")


def _remember(job, s: Step, by: str, said: str) -> None:
    text = s.text.strip() or said.strip()
    scope, category = words.category(text)
    scope, category = s.scope or scope, re.sub(r"[^a-z ]", "", s.category.lower())[:40] or category
    if scope != "personal":
        job.need("records.write", "change this network")
    n = job.note(text, shared=False, scope=scope, category=category, said=said if by == "model" else "")
    where = {"personal": "your personal memory", "organization": "the knowledge about your organization", "network": f"the knowledge about {job.g.name}"}[scope]
    again = job.saved[-1]["action"] == "already stored"
    job.saved[-1]["told"] = True
    job.told.append(f"{'This was already in' if again else 'I will remember this. It is in'} {where}{', as ' + category if category else ''}: “{n.body[:300]}”. " + (
        "Only you can see it, and I use it when I answer you." if category == "preference" else "Only you can see it. To share it, say: Remember for everyone that …"))


def _remind(job, s: Step, by: str, said: str) -> None:
    text = s.text.strip()
    if not text:
        return ask(job, "What shall I remind you of, and when?", {"type": "more", "text": "Remind me"})
    try:
        due = datetime.fromisoformat(s.when) if s.when else None
    except ValueError:
        due = None
    if not due:
        return ask(job, f"When shall I remind you: “{text}”? For example: tomorrow at 9 am, or every Friday at 5 pm.", {"type": "when", "text": text, "repeat": s.repeat}, ["In 1 hour", "Tomorrow at 9 am", "Every day at 9 am"])
    due = due if due.tzinfo else due.replace(tzinfo=job.local.tzinfo)
    if due < job.local - timedelta(minutes=1):
        return ask(job, f"That time is over. When shall I remind you: “{text}”?", {"type": "when", "text": text, "repeat": s.repeat}, ["In 1 hour", "Tomorrow at 9 am"])
    utc = due.astimezone(UTC)
    old = job.db.scalar(select(Reminder).where(Reminder.group_id == job.g.id, Reminder.owner_id == job.user.id, func.lower(Reminder.title) == text[:200].lower(), Reminder.due_at == utc, Reminder.status == "pending"))
    if not old:
        r = Reminder(**_base(job, by), title=text[:200], description=text if len(text) > 200 else "", due_at=utc, repeat=s.repeat, repeat_day=due.day, private=True)
        job.db.add(r)
        job.db.flush()
        audit(job.db, job.user, "create", r, after=row_dict(r))
        job.keep(r, "reminder", r.title, "saved")
        job.saved[-1]["told"] = True
        job.confirm(r)
    job.told.append(f"{'This reminder is already set' if old else 'Reminder set'}: “{text}”, {at(utc)}{'' if s.repeat == 'none' else ', then ' + s.repeat}. It appears here in the program; only you see it.")


def _delete(job, s: Step, by: str, said: str) -> None:
    """Asks first, always. What was asked about is what is deleted: the question keeps the id."""
    db, gid, kind = job.db, job.g.id, s.category.lower()
    if s.text.startswith("id:") and job.confirmed:
        model = {**KINDS, "note": Note, "reminder": Reminder}[kind]
        o = db.get(model, int(s.text[3:]))
        if not o or o.group_id != gid:
            return job.told.append(f"{s.name} does not exist any more.")
        if kind not in ("note", "reminder") or o.owner_id != job.user.id:
            job.need("records.write", "change this network")
        audit(db, job.user, "delete", o, before=row_dict(o))
        if kind == "note":
            db.execute(delete(Embedding).where(Embedding.kind == "note", Embedding.object_id == o.id))
        db.delete(o)
        db.commit()
        db.expire_all()
        gone = db.scalar(select(model.id).where(model.id == int(s.text[3:]))) is None
        return job.told.append(f"Deleted: {kind} {s.name}. The change history keeps what it was." if gone else f"The database did not confirm that {s.name} was deleted.")
    options: list[tuple[str, Any, str]] = []
    for k, model in KINDS.items():
        if (not kind or kind == k) and (o := find(db, gid, model, s.name)):
            options.append((k, o, o.name))
    if not options and kind in ("", "note", "preference", "reminder"):
        want = {w for w in re.findall(r"\w{3,}", s.name.lower())} - {"that", "the", "about", "prefer", "note", "reminder", "for"}
        for k, model, field_ in (("note", Note, Note.body), ("reminder", Reminder, Reminder.title)):
            if kind and kind != k and not (kind == "preference" and k == "note"):
                continue
            for o in db.scalars(select(model).where(model.group_id == gid, model.owner_id == job.user.id).order_by(model.id.desc()).limit(500)):
                body = str(getattr(o, field_.key)).lower()
                if want and sum(w in body for w in want) >= max(1, round(len(want) * 0.7)):
                    options.append((k, o, o.title))
    if not options:
        return job.told.append(f"I found no {kind or 'record'} “{s.name}” in {job.g.name}. Nothing was deleted.")
    if len(options) > 1:
        return ask(job, "There is more than one that fits. Which one do you mean? Write its full name:\n" + "\n".join(f"  {k}: {n}" for k, _, n in options[:8]), {"type": "choose", "field": "name", "options": [n for _, _, n in options[:8]], "steps": [s.model_dump(exclude_defaults=True)]}, [n for _, _, n in options[:8]])
    k, o, name = options[0]
    effect = ""
    if k == "device":
        effect = " Its login, interfaces and connections are deleted with it."
    elif k in ("group", "site"):
        n = db.scalar(select(func.count()).select_from(NetworkDevice).where((NetworkDevice.device_group_id if k == "group" else NetworkDevice.location_id) == o.id))
        effect = f" Its {count(n, 'device')} stay{'s' if n == 1 else ''} stored, without this {k}." if n else ""
    return ask(job, f"Shall I delete the {k} “{name}”? This cannot be undone.{effect}", {"type": "confirm", "steps": [Step(tool="delete", name=name, category=k, text=f"id:{o.id}").model_dump(exclude_defaults=True)]}, ["Yes, delete it", "No"])


def _network(job, s: Step, by: str, said: str) -> None:
    """Steps that the network rules know already: they are translated and carried out there."""
    r = intake.Read(kind="store")
    if s.tool == "save_device":
        d = intake.Dev(name=s.name, vendor=s.vendor, device_type=s.device_type, address=s.ip, site=s.site or s.location, text=said)
        if not d.name:
            return ask(job, f"What is the name of the device{' ' + s.ip if s.ip else ''}?", {"type": "more", "text": said})
        if intake.MARKER.search(said) and sum(x["tool"] == "save_device" for x in job.plan) == 1:
            intake.access(said, d)
        r.devices = [d]
    elif s.tool in ("connect", "set_backup"):
        if not s.name or not s.other:
            return ask(job, "Which two devices do you mean?", {"type": "more", "text": said})
        r.links = [intake.Link(s.name, s.port, s.other, s.other_port, "link" if s.tool == "connect" else "backup", said)]
    elif s.tool == "save_vlan":
        if not s.vlan:
            return ask(job, "Which VLAN number?", {"type": "more", "text": said})
        r.vlans = [(s.vlan, s.name or s.description)]
    elif s.tool in ("start_monitoring", "stop_monitoring"):
        r.kind, r.names = "monitor" if s.tool == "start_monitoring" else "unmonitor", [n for _, _, n in intake.mentions(s.name, job.devices())]
    else:
        r.kind, r.collect, r.names = "collect", True, [n for _, _, n in intake.mentions(s.name, job.devices())]
    job.need("records.write", "change this network")
    job.network(r)
    if s.tool == "save_device" and s.group:
        _assign(job, Step(tool="assign", name=s.name, group=s.group), by, said)


def _answer(job, s: Step, by: str, said: str) -> None:
    job.told.append(job.reply(s.text or said))


def _chat(job, s: Step, by: str, said: str) -> None:
    job.told.append(job.talk(said))


def _ask(job, s: Step, by: str, said: str) -> None:
    ask(job, s.text or "What exactly shall I do?", {"type": "more", "text": said})


DO = {"create_group": _create_group, "create_site": _create_site, "create_organization": _create_organization, "assign": _assign, "remember": _remember, "remind": _remind, "delete": _delete, "answer": _answer, "chat": _chat, "ask": _ask,
      **dict.fromkeys(("save_device", "connect", "set_backup", "save_vlan", "start_monitoring", "stop_monitoring", "collect"), _network)}


# ---------------------------------------------------------------- questions about groups, sites, people, reminders and the person
def personal(db: Session, owner: int) -> list[Note]:
    """What this person told about itself. Version 1.4.0 kept preferences as private notes without a scope; they count as well."""
    rows = db.scalars(select(Note).where(Note.owner_id == owner, Note.private.is_(True), or_(Note.scope == "personal", Note.category == "")).order_by(Note.id.desc()).limit(500))
    return [n for n in rows if n.scope == "personal" or words.PREFERENCE.search(n.body)]


def unsaved(db: Session, owner: int) -> list[str]:
    """What the person told in this conversation without an answer to the question whether it shall be kept. Nothing useful is lost silently."""
    rows = db.scalars(select(AgentMessage).where(AgentMessage.owner_id == owner, AgentMessage.kind == "keep", AgentMessage.finished_at > now() - timedelta(hours=12)).order_by(AgentMessage.id.desc()).limit(8))
    kept = {norm(b) for b in db.scalars(select(Note.body).where(Note.owner_id == owner).order_by(Note.id.desc()).limit(200))}
    return list(dict.fromkeys(b for x in rows if (b := (x.pending or {}).get("text")) and norm(b) not in kept))


def organization(db: Session, g: Group | None, user) -> str:
    """Everything that is known about the organization of this person: what it told, what is stored. Nothing is guessed."""
    told = [f"- {n.body} ({at(n.created_at)})" for n in db.scalars(select(Note).where(Note.owner_id == user.id, Note.scope.in_(("personal", "organization"))).order_by(Note.id.desc()).limit(200)) if n.scope == "organization" or words.ROLE.search(n.body)][:10]
    new = [f"- {x} (said in this conversation, not saved yet; to keep it, say: Remember that {x[0].lower() + x[1:] if not x.startswith('I ') else x})" for x in unsaved(db, user.id)]
    out = ["What you told me:\n" + "\n".join([*new, *told])] if new or told else []
    if user.tenant:
        out.append(f"Your account belongs to {user.tenant.name}.")
    if g:
        names = [o.name for o in db.scalars(select(Organization).where(Organization.group_id == g.id).order_by(Organization.name).limit(30))]
        devices, sites = (db.scalar(select(func.count()).select_from(m).where(m.group_id == g.id)) for m in (NetworkDevice, Location))
        team = [f"- {n.body} ({at(n.created_at)})" for n in db.scalars(select(Note).where(Note.group_id == g.id, Note.scope == "organization", Note.private.is_(False), Note.owner_id.is_distinct_from(user.id)).order_by(Note.id.desc()).limit(10))]
        if names:
            out.append("Organizations in your records: " + ", ".join(names))
        if team:
            out.append("Notes of your team:\n" + "\n".join(team))
        out.append(f"Your network {g.name}: {count(devices, 'device')}, {count(sites, 'site')}" if devices or sites else f"No device is stored in {g.name} yet.")
    if not new and not told:
        out.insert(0, "You have not told me anything about your organization itself yet: what it does, who works there, where it is. Tell me, and I will ask whether to keep it.")
    return "\n\n".join(out)


def preferences(db: Session, owner: int, limit: int = 12) -> list[Note]:
    return [n for n in personal(db, owner) if n.category == "preference" or n.scope != "personal"][:limit]


def said_before(db: Session, owner: int, q: str, local: datetime, before: datetime) -> str | None:
    """What this person told, asked and had stored in a past time. The instructions belong to one person; the database shows them to nobody else."""
    if not words.TOLD.search(q):
        return None
    p = words.period(q, local)

    def past(newest: bool, limit: int, *more):
        """Tasks and messages in one line. A message that became a task is there as the task."""
        def of(m, *w):
            return db.scalars(select(m).where(m.owner_id == owner, m.created_at < before, *w, *(x(m) for x in more)).order_by(m.created_at.desc() if newest else m.created_at).limit(limit))
        rows = sorted([*of(AgentTask), *of(AgentMessage, AgentMessage.task_id.is_(None))], key=lambda x: x.created_at, reverse=newest)[:limit]
        return rows[::-1] if newest else rows
    if p:
        a, b, name = p
        rows = past(False, 200, lambda m: m.created_at >= a.astimezone(UTC), lambda m: m.created_at < b.astimezone(UTC))
        kept = list(db.scalars(select(Note).where(Note.owner_id == owner, Note.created_at >= a.astimezone(UTC), Note.created_at < b.astimezone(UTC)).order_by(Note.id).limit(40)))
    else:
        want = {w for w in re.findall(r"\w{4,}", q.lower())} - {"what", "tell", "told", "said", "about", "that", "have", "last", "previous", "conversation", "chat", "messages", "message", "instructions", "your", "bataya", "maine", "discuss", "earlier", "with", "previously", "before", "already", "until"}
        if want:
            return None  # a subject: the search in notes and records is better for it
        rows, kept, name = past(True, 10), [], "in our last messages"
    if not rows and not kept:
        return f"I have no record of anything from you {name}."
    told = [t for t in rows if t.kind not in ("chat", "question", "help")]
    asked = [t for t in rows if t.kind in ("question", "chat")]
    state = {"completed": "done", "partial": "partly done", "failed": "not done", "cancelled": "stopped", "pending": "waiting", "running": "running", "answered": "answered"}
    out = []
    if told:
        out.append(f"What you told me {name}:\n" + "\n".join(f"- {at(t.created_at)}: {t.instruction[:240]} ({state.get(t.status, t.status)})" for t in told[:25]) + (f"\nand {len(told) - 25} more" if len(told) > 25 else ""))
    bodies = " ".join(norm(t.instruction) for t in told)
    if extra := [n for n in kept if norm(n.body) not in bodies]:
        out.append("Notes that you kept:\n" + "\n".join(f"- {n.body[:240]} ({at(n.created_at)})" for n in extra))
    if asked:
        out.append("What you asked or said:\n" + "\n".join(f"- {at(t.created_at)}: {t.instruction[:160]}" for t in asked[-10:]))
    return "\n\n".join(out)


def answer(db: Session, g: Group, owner: int, q: str) -> tuple[str, int | None] | None:
    if words.ABOUT_ME.search(q):
        rows = personal(db, owner)
        if re.search(r"prefer|like|want|favou?rite|instructions", q, re.I):
            rows = [n for n in rows if n.category == "preference" or n.scope != "personal"] or rows
        if narrow := {w.rstrip("s") for w in re.findall(r"\w{4,}", q.lower())} - {"what", "which", "about", "prefer", "preference", "like", "want", "know", "tell", "have", "said", "instruction", "favourite", "favorite", "mere", "bare", "kind", "type"}:
            rows = [n for n in rows if any(w in n.body.lower() for w in narrow)] or rows
        open_ = [] if narrow else [f"- {x} (said just now, not saved yet)" for x in unsaved(db, owner)]
        return ("You told me:\n" + "\n".join([*open_, *(f"- {n.body} ({at(n.created_at)})" for n in rows[:20])]) if rows or open_ else "You have not told me anything about yourself yet. Say for example: Remember that I prefer short reports."), None
    if re.search(r"\breminders?\b|\bwhat\b.*\b(?:do\s+i\s+have\s+to\s+do|is\s+due|to-?do)\b", q, re.I):
        rows = list(db.scalars(select(Reminder).where(Reminder.group_id == g.id, Reminder.status.in_(("pending", "due"))).order_by(Reminder.due_at).limit(30)))
        return ("Open reminders:\n" + "\n".join(f"- {r.title}: {at(r.due_at)}{'' if r.repeat == 'none' else ', ' + r.repeat}{', due now' if r.status == 'due' else ''}" for r in rows) if rows else "No reminder is open."), None
    groups = list(db.scalars(select(DeviceGroup).where(DeviceGroup.group_id == g.id).order_by(DeviceGroup.name)))
    named = [x for x in groups if intake.mentions(q, [n for n in (x.name, x.code, f"{x.name} {x.code}") if n])]
    if len(named) > 1 and (exact := [x for x in named if x.code and intake.mentions(q, [x.code])]):
        named = exact
    if len(named) == 1 and len(norm(named[0].name)) < 4 and not re.search(r"\bgroup\b", q, re.I) and not (named[0].code and intake.mentions(q, [named[0].code])) and not re.search(rf"(?<!\w){re.escape(named[0].name)}(?!\w)", q):
        named = []
    if named and not intake.mentions(q, db.scalars(select(NetworkDevice.name).where(NetworkDevice.group_id == g.id))):
        out = []
        for x in named[:5]:
            family = {x.id}
            for _ in range(6):
                family |= {y.id for y in groups if y.parent_id in family}
            devices = list(db.scalars(select(NetworkDevice).where(NetworkDevice.device_group_id.in_(family)).order_by(NetworkDevice.name)))
            down = re.search(r"\b(down|offline|problems?)\b", q, re.I)
            rows = [d for d in devices if not down or d.status == "DOWN"]
            title = f"- Devices: {len(devices)}" + (f", down: {len(rows)}" if down else "")
            out.append("\n".join([f"Group {x.name}", *group_line(db, x), title, *(f"  - {d.name}: {what(d)}, {d.mgmt_address or 'no address'}, {d.status}, last check {at(d.status_checked_at)}" for d in rows[:60]),
                                  *([] if devices else [f"  Say for example: Move Core-R1 to group {x.code or x.name}"]), f"- Recorded: you told me {at(x.created_at)}"]))
        return "\n\n".join(out), None
    if re.search(r"\bgroups?\b", q, re.I) and not intake.IP.search(q):
        if not groups:
            return f"No group is stored in {g.name} yet. Say for example: Create a group called Core, location Lahore.", None
        n = dict(db.execute(select(NetworkDevice.device_group_id, func.count()).where(NetworkDevice.group_id == g.id).group_by(NetworkDevice.device_group_id)).all())
        return f"Groups in {g.name}: {len(groups)}\n" + "\n".join(f"- {x.name}{' | ' + x.code if x.code else ''}{' | ' + x.description if x.description else ''}: {count(n.get(x.id, 0), 'device')}" for x in groups[:80]), None
    for model, word in ((Organization, r"\borgani[sz]ations?\b|\bcompan(?:y|ies)\b"), (Location, r"\bsites?\b|\blocations?\b|\bbranches\b")):
        if re.search(word, q, re.I) and re.search(r"\b(?:which|what|list|show|all|how\s+many)\b", q, re.I):
            rows = list(db.scalars(select(model).where(model.group_id == g.id).order_by(model.name)))
            if model is Location and intake.mentions(q, [x.name for x in rows]):
                continue
            title = "Organizations" if model is Organization else "Sites"
            if rows:
                n = dict(db.execute(select(NetworkDevice.location_id, func.count()).where(NetworkDevice.group_id == g.id).group_by(NetworkDevice.location_id)).all()) if model is Location else {}
                return f"{title} in {g.name}: {len(rows)}\n" + "\n".join(f"- {x.name}" + (f", {x.address}" if model is Location and x.address else "") + (f": {count(n.get(x.id, 0), 'device')}" if model is Location else "") for x in rows[:80]), None
    return None
