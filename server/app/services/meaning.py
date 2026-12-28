"""Search by meaning in notes and documents, with a small model on this server. Without that model the search by words is used alone."""
import hashlib

import numpy as np
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from ..ai_engine import ollama
from ..core.redact import redact
from ..models import Document, Embedding, Note

PART = 900         # characters; one part answers one question
ENOUGH = 0.52      # cosine; below this the texts have nothing to do with each other


def _parts(text: str) -> list[str]:
    out, cur = [], ""
    for p in text.replace("\r", "").split("\n"):
        while len(p) > PART:
            out.append(p[:PART])
            p = p[PART:]
        if len(cur) + len(p) > PART:
            out.append(cur)
            cur = ""
        cur += p + "\n"
    return [p.strip() for p in [*out, cur] if p.strip()][:200]


def refresh(db: Session, gid: int, limit: int = 64) -> bool:
    """Brings the index up to date, a limited number at a time. False if there is no model for it."""
    if not ollama.status()["embedding"]["installed"]:
        return False
    model = ollama.config()["embedding"]
    have = {(e.kind, e.object_id): e.content_hash for e in db.scalars(select(Embedding).where(Embedding.group_id == gid, Embedding.part == 0, Embedding.model == model))}
    todo = []
    for kind, m, body in (("note", Note, lambda o: f"{o.title}\n{o.body}" if not o.body.startswith(o.title.rstrip("…")) else o.body), ("document", Document, lambda o: f"{o.filename}\n{o.description}\n{o.text_content}")):
        for o in db.scalars(select(m).where(m.group_id == gid).order_by(m.id.desc()).limit(2000)):
            text = redact(body(o))
            h = hashlib.sha256(text.encode()).hexdigest()
            if have.pop((kind, o.id), "") != h and text.strip():
                todo.append((kind, o, h, _parts(text)))
    for kind, i in have:
        db.execute(delete(Embedding).where(Embedding.group_id == gid, Embedding.kind == kind, Embedding.object_id == i))
    done = 0
    for kind, o, h, parts in todo:
        if done >= limit:
            break
        vectors = ollama.embed(parts)
        if not vectors or len(vectors) != len(parts):
            return False
        db.execute(delete(Embedding).where(Embedding.kind == kind, Embedding.object_id == o.id))
        for n, v in enumerate(vectors):
            a = np.asarray(v, "f4")
            db.add(Embedding(group_id=gid, owner_id=o.owner_id, private=bool(getattr(o, "private", False)), kind=kind, object_id=o.id, part=n, content_hash=h, model=model, vector=(a / (np.linalg.norm(a) or 1)).tobytes(), source="agent"))
        done += len(parts)
    db.commit()
    return True


def search(db: Session, gid: int, question: str, limit: int = 5) -> list[dict]:
    if not refresh(db, gid):
        return []
    q = ollama.embed([question])
    rows = list(db.scalars(select(Embedding).where(Embedding.group_id == gid, Embedding.model == ollama.config()["embedding"])))
    if not q or not rows:
        return []
    a = np.asarray(q[0], "f4")
    rows = [r for r in rows if len(r.vector) == a.nbytes]
    if not rows:
        return []
    score = np.frombuffer(b"".join(r.vector for r in rows), "f4").reshape(len(rows), -1) @ (a / (np.linalg.norm(a) or 1))
    out, seen = [], set()
    for i in np.argsort(-score):
        r = rows[int(i)]
        if score[i] < ENOUGH or len(out) == limit:
            break
        o = db.get(Note if r.kind == "note" else Document, r.object_id)
        if not o or (r.kind, o.id) in seen:
            continue
        seen.add((r.kind, o.id))
        body = o.body if r.kind == "note" else (_parts(redact(f"{o.filename}\n{o.description}\n{o.text_content}")) + [""] * 200)[r.part]
        out.append({"kind": r.kind, "id": o.id, "title": redact(o.title if r.kind == "note" else o.filename), "text": redact(body)[:PART], "date": o.updated_at, "score": round(float(score[i]), 2)})
    return out
