"""Takes passwords and keys out of what older versions stored. Run through: sudo uplinko-agent redact-secrets [--apply]

- Copies made by the program (search text of documents, transcripts, chats, change history, device logs) are redacted.
- Text that a person wrote (notes, incidents, own fields and so on) is first copied, complete and encrypted, to Secrets. Then it is redacted.
- Uploaded files stay as they are, byte for byte, and are only listed.
Everything happens in one transaction. It is given up if the number of rows or any uploaded file changed."""
import hashlib
import json
from pathlib import Path
from typing import Any

from sqlalchemy import Connection, Table, func, insert, select, update

from ..core.crypto import decrypt, encrypt
from ..core.redact import clean, redact, redact_count
from ..models import Base, now

COPIES = {"documents": ["text_content"], "voice_transcriptions": ["raw_text", "corrected_text", "extraction"], "conversations": ["title"], "conversation_messages": ["content"],
          "audit_logs": ["detail"], "syslog_messages": ["message"], "request_keys": ["response"]}
WRITTEN = {"notes": ["title", "body"], "incidents": ["title", "description"], "incident_updates": ["text"], "reminders": ["title", "description"], "reminder_notifications": ["text"],
           "network_services": ["notes"], "clients": ["notes"], "organizations": ["contact", "notes"], "transmissions": ["notes"], "locations": ["address"], "documents": ["description"],
           "device_interfaces": ["description"], "import_jobs": ["rows"]}
SPOKEN = {"voice_transcriptions"}
T = Base.metadata.tables


def _new(value: Any, spoken: bool) -> Any:
    if isinstance(value, str):
        return redact(value, spoken)
    return clean(value)


def _counts(c: Connection) -> dict[str, int]:
    return {t.name: c.scalar(select(func.count()).select_from(t)) or 0 for t in Base.metadata.sorted_tables}


def _files(c: Connection) -> tuple[list[tuple[int, str]], list[int], list[dict]]:
    """Checksums, files whose content does not match the stored checksum, and files that contain secrets."""
    from ..api.workspace import read_text
    d, sums, bad, with_secret = T["documents"], [], [], []
    for i in list(c.scalars(select(d.c.id).order_by(d.c.id))):
        r = c.execute(select(d.c.filename, d.c.sha256, d.c.content, d.c.group_id).where(d.c.id == i)).one()
        digest = hashlib.sha256(r.content).hexdigest()
        sums.append((i, digest))
        if digest != r.sha256:
            bad.append(i)
        if n := redact_count(read_text(r.filename, r.content))[1]:
            with_secret.append({"id": i, "network": r.group_id, "secrets": n})
    return sums, bad, with_secret


def _vault(c: Connection, table: Table, row: Any, col: str, value: Any) -> None:
    s, name, t = T["secrets"], f"Original text: {table.name} {row.id}, {col}", now()
    if c.scalar(select(s.c.id).where(s.c.group_id == row.group_id, s.c.name == name)):
        name += f" ({t:%Y-%m-%d %H:%M:%S})"
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
    enc = encrypt(text)
    if decrypt(enc) != text:
        raise RuntimeError("The encrypted copy could not be read back")
    c.execute(insert(s).values(group_id=row.group_id, name=name, kind="other", username="", secret_enc=enc, source="redaction", source_ref="Moved by redact-secrets", owner_id=None,
                               custom={}, verification_state="LEARNED", created_at=t, updated_at=t))


def run(c: Connection, apply: bool, audio_dir: str) -> dict:
    """c: a connection of the database owner, inside a transaction. The caller commits."""
    before, (sums, bad, with_secret) = _counts(c), _files(c)
    found: dict[str, int] = {}
    moved, audio = 0, []

    def treat(name: str, cols: list[str], move: bool) -> None:
        nonlocal moved
        t = T[name]
        has_group = "group_id" in t.c
        keep = {"updated_at": t.c.updated_at} if "updated_at" in t.c else {}  # reading order and "changed" dates stay as they were
        last = 0
        while True:
            fields = [t.c.id, *([t.c.group_id] if has_group else []), *(t.c[x] for x in cols), *([t.c.session_id] if name in SPOKEN else [])]
            rows = c.execute(select(*fields).where(t.c.id > last).order_by(t.c.id).limit(200)).all()
            if not rows:
                return
            last = rows[-1].id
            for r in rows:
                change = {}
                for x in cols:
                    v = getattr(r, x)
                    if v and (n := _new(v, name in SPOKEN)) != v:
                        change[x] = n
                        found[f"{name}.{x}"] = found.get(f"{name}.{x}", 0) + 1
                        if apply and move:
                            _vault(c, t, r, x, v)
                            moved += 1
                if change and name in SPOKEN:
                    audio.append(r.session_id)
                if change and apply:
                    c.execute(update(t).where(t.c.id == r.id).values(**change, **keep))
    for name, cols in COPIES.items():
        treat(name, cols, False)
    for name, cols in WRITTEN.items():
        treat(name, cols, True)
    for t in Base.metadata.sorted_tables:
        if "custom" in t.c and "group_id" in t.c and t.name not in ("secrets", "device_credentials"):
            treat(t.name, ["custom"], True)
    files = []
    if audio:
        s = T["voice_sessions"]
        for sid, path in c.execute(select(s.c.id, s.c.audio_path).where(s.c.id.in_(audio), s.c.audio_path.is_not(None))).all():
            files.append(Path(audio_dir) / Path(path).name)
            if apply:
                c.execute(update(s).where(s.c.id == sid).values(audio_path=None, updated_at=s.c.updated_at))
    if apply:
        after = _counts(c)
        if found:
            a = T["audit_logs"]
            detail = {"fields": found, "moved_to_secrets": moved, "recordings_deleted": len(files)}
            c.execute(insert(a).values(username="system", action="secrets_redacted", object_type="", detail=detail, created_at=now(), updated_at=now()))
        wrong = {k: (before[k], after[k]) for k in before if after[k] != before[k] + (moved if k == "secrets" else 0)}
        if wrong or _files(c)[0] != sums:
            raise RuntimeError(f"The check of the data failed, so nothing was changed: {wrong or 'a file differs'}")
    return {"applied": apply, "found": found, "moved_to_secrets": moved, "recordings": [str(f) for f in files], "files_with_secrets": with_secret, "damaged_files": bad,
            "rows": sum(before.values()), "files_checked": len(sums)}
