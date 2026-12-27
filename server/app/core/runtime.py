"""Settings an administrator can change in the web page, and small pieces of shared state."""
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import SystemSetting
from .config import get_settings


def read(db: Session, key: str) -> dict[str, Any] | None:
    row = db.scalar(select(SystemSetting).where(SystemSetting.key == key))
    return row.value if row else None


def write(db: Session, key: str, value: dict[str, Any]) -> None:
    row = db.scalar(select(SystemSetting).where(SystemSetting.key == key))
    if row:
        row.value = value
    else:
        db.add(SystemSetting(key=key, value=value))
    db.flush()


def system(db: Session) -> dict[str, Any]:
    s = get_settings()
    return {"session_hours": s.session_hours, "event_retention_days": s.event_retention_days, "audio_retention_days": s.audio_retention_days,
            "conversation_retention_days": 90, "voice_language": s.whisper_default_language or "ur", **(read(db, "system") or {})}
