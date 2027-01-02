"""The acceptance tests of the assistant on the server where it runs: real database, real AI process, real model.

It works in a network and with accounts of its own, which are deleted at the end; nothing of the real records is read or changed. Each instruction
goes the way of every other: stored in the database, taken up by the AI process, carried out, read back. The test only watches.
Start it with: sudo uplinko-agent test-ai"""
import json
import os
import secrets
import statistics
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

from sqlalchemy import delete, select

from ..database.session import system_session
from ..models import AgentMessage, AgentTask, DeviceGroup, Group, NetworkDevice, Note, Role, User, UserSession, now
from . import agent, ollama

DEVICES = (("Core-R1", "mikrotik", "router"), ("Core-R2", "mikrotik", "router"), ("SW-1", "cisco_ios", "switch"))   # without an address, so nothing is contacted
SEED = "SW-1 port 24 is connected to Core-R1 ether2. Backup of Core-R1 is Core-R2."


class Place:
    """Accounts and a network for the test."""

    def __init__(self, people: int = 3):
        self.mark = "aitest-" + secrets.token_hex(3)
        with system_session() as db:
            role = db.scalar(select(Role).where(Role.name == "admin"))
            g = Group(name=f"AI test {self.mark[7:]}", tenant_id=None, authorized_networks=[], custom={})
            # no password fits to this, so nobody can sign in with these accounts
            us = [User(username=f"{self.mark}-{n}", full_name="Test Person", password_hash="!", role=role, is_active=True, must_change_password=False) for n in range(people)]  # noqa: S106
            db.add_all([g, *us])
            db.flush()
            db.add_all([NetworkDevice(group_id=g.id, name=n, vendor=v, device_type=t) for n, v, t in DEVICES])
            db.commit()
            self.group, self.users, self.clients = g.id, [u.id for u in us], {}

    def close(self) -> None:
        for c in self.clients.values():
            c.close()
        with system_session() as db:
            db.execute(delete(AgentMessage).where(AgentMessage.owner_id.in_(self.users)))
            db.execute(delete(AgentTask).where(AgentTask.owner_id.in_(self.users)))
            db.execute(delete(Note).where(Note.owner_id.in_(self.users)))
            db.execute(delete(Group).where(Group.id == self.group))
            db.execute(delete(User).where(User.id.in_(self.users)))
            db.commit()
            if db.scalar(select(Group.id).where(Group.id == self.group)) or db.scalar(select(User.id).where(User.id.in_(self.users))):
                print("WARNING: the test network or its accounts could not be deleted")

    def _client(self, who: int):
        """Signed in like a program: the messages take the real way through the AI process of this server."""
        import httpx

        from ..auth.deps import COOKIE
        from ..auth.security import new_token
        if who not in self.clients:
            token, digest = new_token()
            with system_session() as db:
                db.add(UserSession(user_id=self.users[who], token_hash=digest, client="Acceptance test", last_seen_at=now(), expires_at=now() + timedelta(hours=2)))
                db.commit()
            self.clients[who] = httpx.Client(base_url=os.environ.get("UPLINKO_AI_URL", "http://127.0.0.1:8000"), headers={"X-Requested-With": "uplinko"}, cookies={COOKIE: token}, timeout=30)
        return self.clients[who]

    def tell(self, text: str, who: int = 0, wait: float = 600, follow: bool = True) -> dict:
        """One message, watched as the desktop program does it. first = seconds until the first words could be read."""
        c, start, first, after = self._client(who), time.monotonic(), None, -1
        a = c.post("/api/agent/messages", json={"text": text, "group_id": self.group, "timezone": "Asia/Karachi"})
        if a.status_code != 201:
            return {"id": 0, "text": text, "status": "refused", "kind": "", "answer": a.text[:300], "plan": [], "steps": [], "ai": [], "seconds": 0, "first": 0, "task": None, "queue": 0, "model": 0}
        mid, m, t = a.json()["id"], {}, None
        while time.monotonic() - start < wait:
            x = c.get(f"/api/agent/messages/{mid}/live", params={"after": after}).json()
            if x["done"]:
                m = x["message"]
                break
            after = x["n"]
            if x["text"] and first is None:
                first = time.monotonic() - start
        t = m.get("task")
        while follow and t and t["status"] in ("pending", "running") and time.monotonic() - start < wait:
            time.sleep(0.03)
            with system_session() as db:
                o = db.get(AgentTask, t["id"])
                t = {"id": o.id, "status": o.status, "kind": o.kind, "answer": o.answer, "plan": o.plan, "steps": o.steps, "result": o.result}
        took, r = time.monotonic() - start, m.get("result") or {}
        ai = [*(r.get("ai") or []), *(((t or {}).get("result") or {}).get("ai") or [])]
        end = t or m or {"status": "timeout", "kind": "", "answer": f"No result after {wait:.0f} s. Is the AI process running?"}
        return {"id": mid, "text": text, "status": end["status"], "kind": end["kind"], "answer": end["answer"], "plan": end.get("plan") or [], "steps": [f"{s['text']}: {s['detail']}".rstrip(": ") for s in end.get("steps") or []], "ai": ai,
                "seconds": took, "first": first if first is not None else took, "task": t["id"] if t else None, "queue": r.get("queue", 0), "model": r.get("model", 0)}


def _model_lines() -> list[str]:
    out = []
    for what, fast in (("conversation and sorting", True), ("planning and questions", False)):
        m = ollama._order(fast)[0]
        out.append(f"{what}: {m['model']}, options {json.dumps(ollama.options(m))}")
    try:
        import httpx
        for x in httpx.get(ollama._order(True)[0]["url"] + "/api/ps", timeout=5).json()["models"]:
            out.append(f"loaded: {x['name']}, {x['size'] / 2**30:.1f} GB in memory, {x['details'].get('quantization_level', '')}, context {x.get('context_length', '')}, stays until {x['expires_at'][:4]}")
    except Exception as e:
        out.append(f"the AI service did not answer: {e}")
    return out


def run(place: Place, part: str = "") -> list[dict]:
    """The numbered tests of the specification. Each result says what was checked in the database."""
    out: list[dict] = []

    def test(name: str, text: str, target: float, by_first: bool, check) -> dict:
        with system_session() as db:
            before[0] = notes(db)
        r = place.tell(text)
        with system_session() as db:
            try:
                ok, proof = check(db, r)
            except Exception as e:
                ok, proof = False, f"{type(e).__name__}: {e}"
        speed = r["first"] if by_first else r["seconds"]
        r |= {"name": name, "ok": ok, "proof": proof, "target": target, "fast": speed <= target, "by_first": by_first}
        out.append(r)
        print(f"\n{name}{part}\n  > {text}\n  {'PASS' if ok else 'FAIL'}   first words {r['first']:.1f} s, complete {r['seconds']:.1f} s   {'within' if r['fast'] else 'OVER'} the target of {target:g} s{' for the first words' if by_first else ''}")
        print("  " + r["answer"].strip().replace("\n", "\n  ")[:700])
        print(f"  Checked: {proof}")
        for a in r["ai"]:
            print("  Model:", ", ".join(f"{k} {v}" for k, v in a.items()))
        return r

    before = [0]

    def notes(db) -> int:
        return len(db.scalars(select(Note.id).where(Note.group_id == place.group)).all())

    def talk(db, r):
        return r["status"] == "answered" and r["kind"] == "chat" and r["task"] is None and notes(db) == before[0] and any(a["for"] == "text" and "error" not in a for a in r["ai"]), f"message {r['id']}: {r['status']}, no task, waited {r['queue']} s, model {r['model']} s, records created {notes(db) - before[0]}"

    def knows(*words):
        def check(db, r):
            return r["status"] == "answered" and all(w.lower() in r["answer"].lower() for w in words) and not r["plan"][1:], f"the answer contains {', '.join(words)} from the database; model requests {len(r['ai'])}"
        return check

    def group(db, r):
        g = db.scalars(select(DeviceGroup).where(DeviceGroup.group_id == place.group, DeviceGroup.name == "KT")).all()
        return r["status"] == "completed" and len(g) == 1, f"table device_groups: {len(g)} row named KT, id {g[0].id if g else '-'}"

    def collected(db, r):
        n = len(db.scalars(select(NetworkDevice.id).where(NetworkDevice.group_id == place.group)).all())
        return r["status"] in ("completed", "partial") and r["kind"] == "collect" and "no devices yet" not in r["answer"] and len(r["steps"]) >= 2, f"{len(r['steps'])} steps shown while it ran; {n} devices; no address is stored for them, so none was contacted"

    test("1. Greeting", "Hi", 2, True, talk)
    test("2. Conversation without planning", "I am fine, how about you?", 5, False, talk)
    test("3. Knowledge about the network", "What do you know about my network?", 3, False, knows("3 devices", "2 router"))
    test("4. Simple operation", "Create a group called KT", 5, False, group)
    test("5. Question with context", "Find the backup path for Core-R1", 3, False, knows("Core-R2"))
    test("6. Work in the background", "Collect my network information", 15, False, collected)
    test("   Free words, planned by the strong model", "please arrange a place for our Multan people, name it Multan Team", 15, False,
         lambda db, r: (any(a["for"] == "plan" for a in r["ai"]) and r["status"] in ("completed", "partial", "answered"), f"planned: {', '.join(p['tool'] for p in r['plan']) or 'a question back, nothing changed'}; groups now: {', '.join(db.scalars(select(DeviceGroup.name).where(DeviceGroup.group_id == place.group)))}"))
    test("   General knowledge", "Explain what a VLAN is in simple words", 5, True, lambda db, r: (r["kind"] == "chat" and "network" in r["answer"].lower(), f"kind {r['kind']}, no record used"))
    with system_session() as db:   # the next part begins with the same state
        db.execute(delete(DeviceGroup).where(DeviceGroup.group_id == place.group))
        db.execute(delete(Note).where(Note.group_id == place.group))
        db.execute(AgentTask.__table__.update().where(AgentTask.owner_id == place.users[0]).values(pending={}))
        db.commit()
    return out


FIVE = ("Hello.", "It's me, Ehtisham.", "Founder of Uplinko Tech.", "How are you?", "What do you know about my organization?")


def conversation(place: Place) -> bool:
    """Five messages in a row, first alone, then while the strong model plans without a pause and that work is running for the same person."""
    import threading
    good = True
    for who, busy in ((1, False), (2, True)):
        print(f"\n9. A conversation{' while work of the same person is running' if busy else ''}")
        stop, jobs = threading.Event(), []

        def work(who=who, stop=stop, jobs=jobs):
            n = 0
            while not stop.is_set():
                n += 1
                jobs.append(place.tell(f"please arrange a corner for the people of shift {n} and call it Shift {n} Desk", who))
        w = threading.Thread(target=work, daemon=True)
        if busy:
            w.start()
            for _ in range(200):     # until the work is really running
                with system_session() as db:
                    if db.scalar(select(AgentTask.id).where(AgentTask.owner_id == place.users[who], AgentTask.status == "running")):
                        break
                time.sleep(0.05)
        rs, beside = [], 0
        for text in FIVE:
            rs.append(r := place.tell(text, who))
            with system_session() as db:
                beside += bool(db.scalar(select(AgentTask.id).where(AgentTask.owner_id == place.users[who], AgentTask.status.in_(("running", "pending")))))
            print(f"  > {text}\n    first words {r['first']:.1f} s, complete {r['seconds']:.1f} s (waited {r['queue']} s, model {r['model']} s), {r['kind']}, {'TASK ' + str(r['task']) if r['task'] else 'no task'}\n    " + r["answer"].replace("\n", "\n    ")[:420])
        stop.set()
        if busy:
            w.join(300)
        with system_session() as db:
            mine = {j["id"] for j in jobs}
            said = [m for m in db.scalars(select(AgentMessage).where(AgentMessage.owner_id == place.users[who]).order_by(AgentMessage.id)) if m.id not in mine]
            notes = len(db.scalars(select(Note.id).where(Note.owner_id == place.users[who])).all())
        ok = (beside == len(FIVE) or not busy) and [m.instruction for m in said] == list(FIVE) and all(m.task_id is None and m.status == "answered" for m in said) and notes == 0 and "Uplinko Tech" in rs[4]["answer"] and "remember" in rs[2]["answer"].lower()
        fast = all(r["first"] <= (5 if busy else 2) for r in rs)
        good &= ok and fast
        print(f"  Checked: {len(said)} rows in agent_messages in the right order, tasks made of them {sum(m.task_id is not None for m in said)}, notes saved silently {notes}, the organization is known: {'Uplinko Tech' in rs[4]['answer']}"
              + (f", work was open beside {beside} of 5 messages, planned meanwhile {len(jobs)}" if busy else ""))
        print(f"  {'PASS' if ok else 'FAIL'}, first words {'within' if fast else 'OVER'} the target of {5 if busy else 2} s each")
    return good


def together(place: Place) -> None:
    """Several people at the same moment: one plans, others talk and ask."""
    jobs = [(0, "please arrange a corner for the night people and call it Night Desk"), (1, "Hi"), (2, "What do you know about my network?"), (1, "I had a long day at the office"), (2, "how are you?")]
    print("\n8. Several people at the same time")
    start = time.monotonic()
    with ThreadPoolExecutor(len(jobs)) as pool:
        rs = list(pool.map(lambda j: place.tell(j[1], j[0]), jobs))
    for (who, _), r in zip(jobs, rs, strict=True):
        print(f"  person {who + 1}: first words {r['first']:5.1f} s, complete {r['seconds']:5.1f} s, {r['status']:<9} {r['text'][:60]}")
    print(f"  {len(rs)} requests in {time.monotonic() - start:.1f} s, middle value {statistics.median(r['seconds'] for r in rs):.1f} s, all answered: {all(r['status'] in ('answered', 'completed', 'partial') for r in rs)}")


def main(part: str) -> int:
    """part: "first", "restarted" (after a restart of the AI service, which the command on the server does), or "all"."""
    with system_session() as db:    # left behind by a run that was killed
        old = db.scalars(select(User.id).where(User.username.like("aitest-%"), User.created_at < now() - timedelta(hours=2))).all()
        if old:
            db.execute(delete(User).where(User.id.in_(old)))
            db.execute(delete(Group).where(Group.name.like("AI test ______"), Group.created_at < now() - timedelta(hours=2)))
            db.commit()
    start = time.monotonic()
    while time.monotonic() - start < 180 and ((x := ollama.loaded()) is None or x[0] - x[1]):
        time.sleep(0.2)
    agent.warm()
    print(f"The AI models were ready after {time.monotonic() - start:.1f} s{' from the restart' if part == 'restarted' else ''}")
    print("\n".join(_model_lines()))
    place = Place()
    try:
        seeded = place.tell(SEED)
        if seeded["status"] not in ("completed", "partial"):
            print(f"The test records could not be stored: {seeded['answer']}")
            return 1
        talk = part == "restarted" or conversation(place)
        out = run(place, " (after a restart of the AI service)" if part == "restarted" else "")
        if part != "first":
            together(place)
    finally:
        place.close()
    chosen = {(m := ollama.config())["models"][0]["model"], *([m["fast"]["model"]] if m["fast"] else [])}
    others = {a["model"] for r in out for a in r["ai"]} - chosen
    wrong, slow = [r["name"].strip() for r in out if not r["ok"]], [r["name"].strip() for r in out if not r["fast"]]
    rates = [a["rate"] for r in out for a in r["ai"] if "rate" in a and a.get("tokens_out", 0) > 5]
    print(f"\nResult: {len(out) - len(wrong)} of {len(out)} correct, {len(out) - len(slow)} of {len(out)} within the time target" + (f", {statistics.median(rates):.0f} tokens per second (middle value)" if rates else "") + ".")
    if wrong:
        print("Not correct: " + "; ".join(wrong))
    if slow:
        print("Too slow: " + "; ".join(slow) + ". Compare models with: sudo uplinko-agent benchmark")
    if others:
        print(f"NOT the chosen models: {', '.join(sorted(others))} answered, because {', '.join(sorted(chosen))} did not. Install them with: sudo uplinko-agent models")
    if not talk:
        print("The conversation test did not pass")
    return int(bool(wrong or slow or others or not talk))
