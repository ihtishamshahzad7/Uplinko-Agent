"""Saving from the chat. The server decides from the person's own words that something is to be saved, stores it, reads it back and only then
confirms it. The language model takes no part: it has no function that writes, and nothing it says is taken as a confirmation."""
import re

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from ..auth.deps import permissions
from ..core.redact import has_secret
from ..models import Note, User
from .audit import audit, row_dict

_SAVE = re.compile(
    r"^\s*(?:(?:please|pls|kindly|ok|okay|hey|agent|uplinko)[,\s]+)*(?:(?:can|could|will|would)\s+you\s+(?:please\s+)?)?(?:"
    r"remember(?:\s+(?:that|this))?(?!\s+(?:when|what|where|who|how|why|which|if|me)\b)|don'?t\s+forget(?:\s+(?:that|this))?|keep\s+in\s+mind(?:\s+that)?|memori[sz]e(?:\s+(?:that|this))?"
    r"|(?:save|store|record|add|make|take|write|create)\s+(?:(?:this|that|it|a|an|my|the|following|new)\s+)*(?:notes?|memory|information|info)\b(?:\s+(?:that|saying|about))?"
    r"|(?:save|store|record|note|write)\s+(?:down\s+)?(?:this|that|it|the\s+following)(?:\s+down)?(?:\s+(?:in|to)\s+(?:memory|my\s+notes|notes))?|note(?:\s+down)?(?=\s*:)|note\s+down"
    r"|(?:ye|yeh|is\s?ko|isay|mera|meri)?\s*yaa?d\s+(?:rakh\w*|kar\w*)(?:\s+(?:ke|keh|k|kay))?|(?:یہ\s+)?یاد\s+رکھ\S*(?:\s+کہ)?"
    r")(?=[\s:,.\-–]|$)[\s:,\-–]*", re.I)
_QUESTION = re.compile(r"\?\s*$|^\s*do\s+you\s+remember", re.I)
WHERE = "Everyone who may see this network can read it; private notes do not exist yet."


def wanted(question: str) -> str | None:
    """The text to save, "" if the person asked for saving but gave no text, None if it is something else."""
    m = _SAVE.match(question)
    if not m or _QUESTION.search(question):
        return None
    return question[m.end():].strip()


def save(db: Session, user: User, group_id: int, text: str) -> dict:
    """Stores a note. Returns only after the database has confirmed it; every other outcome raises "Nothing was saved"."""
    if "records.write" not in permissions(user):
        raise HTTPException(403, "Nothing was saved. Your account may read this network but not change it.")
    if has_secret(text):
        raise HTTPException(422, "Nothing was saved. The text contains a password or key. Store it under Secrets, where it is encrypted, and change it if others may have seen it.")
    if len(text) > 20_000:
        raise HTTPException(422, "Nothing was saved. The text is longer than 20,000 characters.")
    try:
        same = db.scalar(select(Note).where(Note.group_id == group_id, Note.owner_id == user.id, Note.body == text).limit(1))
        if same:
            return {"ok": True, "id": same.id, "title": same.title, "already": True}
        title = text.splitlines()[0]
        n = Note(group_id=group_id, owner_id=user.id, title=title if len(title) <= 80 else title[:79].rstrip() + "…", body=text, source="chat", source_ref=f"Chat of {user.username}")
        db.add(n)
        db.flush()
        audit(db, user, "create", n, after=row_dict(n))
        nid = n.id
        db.commit()
        db.expire_all()
        if db.scalar(select(Note.body).where(Note.id == nid, Note.group_id == group_id)) != text:  # a new transaction: what is really stored
            raise HTTPException(503, "Nothing was confirmed as saved. The stored note could not be read back. Look under Notes before you try again.")
        return {"ok": True, "id": nid, "title": title[:80], "already": False}
    except SQLAlchemyError as e:
        db.rollback()
        raise HTTPException(503, "Nothing was saved. The database did not confirm it. Try again.") from e


def confirmation(r: dict, text: str) -> str:
    if r["already"]:
        return f"This was already saved as a note: “{r['title']}”. No second copy was made."
    out = f"Saved as a note: “{r['title']}”. {WHERE}"
    if re.match(r"to\s", text, re.I):
        out += " No reminder was set; that is done on the Reminders page."
    return out + " It is a note, not a checked network record."


# ---------------------------------------------------------------- what the model may not claim
_VERB = r"(?:sav|stor|record|remember|memori[sz]|not|add|creat|updat|delet|remov|chang|enabl|disabl|configur|switch|reboot|restart|schedul|set|sent|send|kept|keep)(?:e|ed|es|ing|ped|ted)?"
_CLAIM = re.compile(
    rf"\bI(?:['’](?:ve|ll|m))?(?:\s+(?:have|will|am|just|now|already|also|successfully|going|to|then))*\s+{_VERB}\b"
    r"|\b(?:has|have|is|was)\s+(?:now\s+|been\s+|successfully\s+)+"
    r"(?:saved|stored|recorded|added|noted|created|updated|deleted|remembered|enabled|disabled|scheduled)(?=\s*(?:[.!,]|$|successfully|for you|(?:in|to) (?:your|my|the)))"
    r"|\bsuccessfully\s+(?:saved|stored|recorded|added|created|updated|deleted|enabled|disabled|scheduled)\b"
    r"|^\W*(?:done|saved|noted|stored|recorded|remembered|got it)\b\W*(?:$|[.!,])", re.I)
NOTHING = "Nothing was saved or changed. To save a note, start your message with “Remember that …”."


def honest(answer: str) -> str:
    """Takes out sentences in which the model claims to have saved or changed something. It cannot do either."""
    parts = re.split(r"(?<=[.!?])\s+(?=\S)|(\n+)", answer)
    kept = [p for p in parts if p and not _CLAIM.search(p)]
    if len(kept) == len([p for p in parts if p]):
        return answer
    text = re.sub(r" *\n *", "\n", " ".join(kept)).strip()
    return f"{text}\n\n{NOTHING}".strip()
