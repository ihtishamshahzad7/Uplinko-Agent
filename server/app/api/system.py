"""Alerts, monitoring settings, server health, backups and system settings."""
import json
import os
import shutil
import time
from datetime import timedelta
from pathlib import Path

from fastapi import APIRouter, HTTPException
from sqlalchemy import func, or_, select, text

from ..ai_engine import ollama
from ..alerts.engine import EVENT_TYPES
from ..auth.deps import DB, Admin, MonitorManager, Operator, Viewer, check_group, owned
from ..auth.security import verify_password
from ..core import runtime
from ..core.config import get_settings
from ..core.crypto import encrypt
from ..core.ratelimit import limiter
from ..discovery.collector import config_for
from ..integrations import librenms
from ..models import Alert, Client, Group, Location, MonitoringConfig, Transmission, now
from ..schemas.api import AckIn, AiIn, AiModelIn, MonitoringIn, RestoreIn, SystemIn, UpdateIn
from ..services.audit import audit, diff, row_dict
from ..voice_engine import engine as voice
from .checks import syslog_status
from .network import monitor_state

router = APIRouter()


# ---------------------------------------------------------------- alerts
@router.get("/alerts", tags=["alerts"])
def alerts(group_id: int, db: DB, user: Viewer, state: str = "open", before_id: int | None = None, limit: int = 200) -> list[dict]:
    """state: open, recovered or all"""
    check_group(db, user, group_id)
    q = (select(Alert, Client.name, Location.name, Transmission.name).outerjoin(Client, Alert.client_id == Client.id)
         .outerjoin(Location, Alert.location_id == Location.id).outerjoin(Transmission, Alert.transmission_id == Transmission.id)
         .where(Alert.group_id == group_id).order_by(Alert.id.desc()).limit(min(max(limit, 1), 500)))
    if state == "open":
        q = q.where(Alert.recovered_at.is_(None))
    elif state == "recovered":
        q = q.where(Alert.recovered_at.is_not(None))
    if before_id:
        q = q.where(Alert.id < before_id)
    rows = [{**row_dict(a), "event": EVENT_TYPES[a.event_type], "client": c, "location": loc, "transmission": t} for a, c, loc, t in db.execute(q)]
    if state == "open":
        rows.sort(key=lambda a: (a["acknowledged_at"] is not None, {"critical": 0, "major": 1, "minor": 2}[a["severity"]]))
    return rows


@router.get("/alerts/count", tags=["alerts"])
def alert_count(db: DB, user: Viewer) -> dict:
    """Open, unacknowledged alerts in each group the user can see."""
    q = select(Alert.group_id, func.count()).where(Alert.recovered_at.is_(None), Alert.acknowledged_at.is_(None)).group_by(Alert.group_id)
    return {"groups": {str(g): n for g, n in db.execute(q)}, "monitor": monitor_state(db)}


@router.get("/alerts/feed", tags=["alerts"])
def alert_feed(db: DB, user: Viewer) -> list[dict]:
    """For the notices of the client: alerts of every network the user can see, open or recovered within the last hour. Row-level security limits the result."""
    q = (select(Alert, Group.name).join(Group, Alert.group_id == Group.id)
         .where(or_(Alert.recovered_at.is_(None), Alert.recovered_at > now() - timedelta(hours=1))).order_by(Alert.id.desc()).limit(200))
    return [{"id": a.id, "group_id": a.group_id, "group": g, "severity": a.severity, "summary": a.summary, "target": a.target_name, "detected_at": a.detected_at, "recovered_at": a.recovered_at,
             "acknowledged": a.acknowledged_at is not None} for a, g in db.execute(q)]


@router.post("/alerts/{aid}/acknowledge", tags=["alerts"])
def acknowledge(aid: int, body: AckIn, db: DB, user: Operator) -> dict:
    a = owned(db, user, Alert, aid)
    a.acknowledged_at, a.acknowledged_by, a.note = a.acknowledged_at or now(), a.acknowledged_by or user.username, body.note or a.note
    audit(db, user, "alert_acknowledge", a, note=body.note)
    db.commit()
    return row_dict(a)


# ---------------------------------------------------------------- settings
@router.get("/monitoring/config", tags=["monitoring"])
def monitoring_config(group_id: int, db: DB, user: Viewer) -> dict:
    check_group(db, user, group_id)
    c = config_for(db, group_id)
    return {k: getattr(c, k) for k in MonitoringIn.model_fields}


@router.put("/monitoring/config", tags=["monitoring"])
def set_monitoring_config(group_id: int, body: MonitoringIn, db: DB, user: MonitorManager) -> dict:
    check_group(db, user, group_id)
    c = db.scalar(select(MonitoringConfig).where(MonitoringConfig.group_id == group_id))
    before = {k: getattr(c, k) for k in MonitoringIn.model_fields} if c else {}
    if not c:
        c = MonitoringConfig(group_id=group_id, owner_id=user.id)
        db.add(c)
    for k, v in body.model_dump().items():
        setattr(c, k, v)
    db.flush()
    audit(db, user, "monitoring_settings", c, changes=diff(before, body.model_dump()))
    db.commit()
    return body.model_dump()


@router.get("/system/settings", tags=["system"])
def system_settings(db: DB, user: Admin) -> dict:
    s = get_settings()
    return {**runtime.system(db), "fixed": {"ai_model": s.ollama_model, "voice_model": s.whisper_model, "librenms": s.librenms_url or "not configured"}}


@router.put("/system/settings", tags=["system"])
def set_system_settings(body: SystemIn, db: DB, user: Admin) -> dict:
    before = runtime.system(db)
    after = before | body.model_dump(exclude_none=True)
    if after["require_two_factor"] not in ("off", before["require_two_factor"]) and not user.totp_on:
        raise HTTPException(409, "Turn on two-factor sign-in for yourself first, so that you know it works")
    runtime.write(db, "system", after)
    audit(db, user, "system_settings", changes=diff(before, after))
    db.commit()
    return after


# ---------------------------------------------------------------- health
@router.get("/system/status", tags=["system"])
def system_status(db: DB, user: Viewer) -> dict:
    return {"ai": ollama.status(), "voice": {"model": get_settings().whisper_model, "installed": voice.installed()}, "monitor": monitor_state(db),
            "librenms": librenms.enabled()}


def _memory() -> dict:
    info = {k: int(v.split()[0]) for k, v in (line.split(":", 1) for line in Path("/proc/meminfo").read_text().splitlines())}
    return {"total_gb": round(info["MemTotal"] / 1048576, 1), "used_pct": round(100 * (1 - info["MemAvailable"] / info["MemTotal"]))}


@router.get("/system/health", tags=["system"])
def system_health(db: DB, user: Admin) -> dict:
    start = time.monotonic()
    size = db.scalar(text("SELECT pg_database_size(current_database())"))
    ms = round((time.monotonic() - start) * 1000, 1)
    disk = shutil.disk_usage("/")
    from ..main import VERSION
    return {"version": VERSION, "database": {"ok": True, "size_mb": round(size / 1048576, 1), "response_ms": ms}, "monitor": monitor_state(db),
            "ai": ollama.status(), "voice": {"model": get_settings().whisper_model, "installed": voice.installed()},
            "server": {"cpus": os.cpu_count(), "load": os.getloadavg()[0], "memory": _memory(),
                       "disk": {"total_gb": round(disk.total / 1e9), "used_pct": round(100 * disk.used / disk.total)}},
            "librenms": librenms.enabled(), "syslog": syslog_status(db, user), "backup": _backup_state()}


# ---------------------------------------------------------------- backup and restore
# This container cannot run host commands. It leaves a request in a shared folder; a root service on the host
# accepts only the two known actions, checks the file name again, and writes its result back.
def _control(name: str) -> Path:
    return Path(get_settings().control_dir) / name


def _load(name: str, default):
    try:
        return json.loads(_control(name).read_text())
    except (OSError, ValueError):
        return default


def _backup_state() -> dict:
    st = _load("status.json", None)
    if st and st.get("state") == "running" and time.time() - st.get("at", 0) > 3600:
        st = {**st, "state": "failed", "message": "The task did not finish. See: journalctl -u uplinko-control"}
    return {"available": _control("").is_dir(), "waiting": _control("request.json").exists(), "status": st, "files": _load("backups.json", [])}


def _request(action: str, **extra) -> None:
    if not _control("").is_dir():
        raise HTTPException(503, f"The host service is not installed. On the server, use: sudo uplinko-agent { {"check": "help", "update": "help"}.get(action, action)}")
    st = _backup_state()
    if st["waiting"] or (st["status"] or {}).get("state") == "running":
        raise HTTPException(409, "Another backup, restore or update is still running")
    tmp = _control(".request.tmp")
    tmp.write_text(json.dumps({"action": action, **extra}))
    tmp.replace(_control("request.json"))


@router.get("/system/backups", tags=["system"])
def backups(user: Admin) -> dict:
    return _backup_state()


@router.post("/system/backups", status_code=202, tags=["system"])
def start_backup(db: DB, user: Admin) -> dict:
    _request("backup")
    audit(db, user, "backup_requested")
    db.commit()
    return {"accepted": True}


@router.post("/system/restore", status_code=202, tags=["system"])
def start_restore(body: RestoreIn, db: DB, user: Admin) -> dict:
    limiter.hit(f"pw:{user.id}", 8, 300)
    if not verify_password(user.password_hash, body.password):
        raise HTTPException(422, "The password is wrong")
    if body.file not in {f["name"] for f in _backup_state()["files"]}:
        raise HTTPException(404, "This backup does not exist")
    audit(db, user, "restore_requested", file=body.file)
    db.commit()
    _request("restore", file=body.file)
    return {"accepted": True}


# ---------------------------------------------------------------- updates of the server
@router.get("/system/update", tags=["system"])
def update_state(user: Admin) -> dict:
    """latest is what the host service found at its last look on GitHub."""
    from ..main import VERSION
    u, st = _load("update.json", {}), _backup_state()
    latest = u.get("latest") or ""
    newer = bool(latest) and tuple(map(int, latest.split("."))) > tuple(map(int, VERSION.split(".")))
    return {"available": st["available"], "current": VERSION, "latest": latest, "newer": newer, "checked_at": u.get("at"), "error": u.get("error", ""), "waiting": st["waiting"],
            "status": st["status"] if st["status"] and st["status"].get("action") in ("update", "models") else None}


@router.post("/system/update/check", status_code=202, tags=["system"])
def check_update(user: Admin) -> dict:
    limiter.hit("update-check", 10, 600)
    _request("check")
    return {"accepted": True}


@router.post("/system/update", status_code=202, tags=["system"])
def start_update(body: UpdateIn, db: DB, user: Admin) -> dict:
    """The host service loads exactly this version from the project's GitHub page, makes and checks a backup, and then upgrades."""
    limiter.hit(f"pw:{user.id}", 8, 300)
    if not verify_password(user.password_hash, body.password):
        raise HTTPException(422, "The password is wrong")
    if not (s := update_state(user))["newer"] or s["latest"] != body.version:
        raise HTTPException(409, "This is not the newest version. Check again.")
    _request("update", version=body.version)
    audit(db, user, "update_requested", version=body.version)
    db.commit()
    return {"accepted": True}


# ---------------------------------------------------------------- AI models
def _ai(db: DB) -> dict:
    saved = runtime.read(db, "ai") or {}
    return {"models": [{**{k: m.get(k) for k in ("provider", "url", "model", "think", "external")}, "has_key": bool(m.get("key_enc"))} for m in saved.get("models", [])],
            "embedding": saved.get("embedding", get_settings().embedding_model), "default": get_settings().ollama_model,
            "fast": saved.get("fast", get_settings().ollama_fast_model), "state": ollama.status()}


@router.get("/system/ai", tags=["system"])
def ai_settings(db: DB, user: Admin) -> dict:
    """The models in the order in which they are tried. An empty list means: only the model of the settings file."""
    return _ai(db)


@router.put("/system/ai", tags=["system"])
def set_ai_settings(body: AiIn, db: DB, user: Admin) -> dict:
    old = {(m["provider"], m["url"], m["model"]): m.get("key_enc", "") for m in (runtime.read(db, "ai") or {}).get("models", [])}
    models = []
    for m in body.models:
        external = not ollama.is_local(m.url or get_settings().ollama_url)
        if external and not m.external:
            raise HTTPException(422, f"{m.url} is outside this network. Mark it as external: it then gets only general questions without any of your records.")
        models.append({"provider": m.provider, "url": m.url.rstrip("/"), "model": m.model, "think": m.think, "external": external or m.external,
                       "key_enc": encrypt(m.key) if m.key else old.get((m.provider, m.url.rstrip("/"), m.model), "")})
    fast = body.fast if body.fast is not None else (runtime.read(db, "ai") or {}).get("fast")
    runtime.write(db, "ai", {"models": models, "embedding": body.embedding, **({"fast": fast} if fast else {})})
    audit(db, user, "ai_settings", models=[f"{m['provider']} {m['model']}{' (external)' if m['external'] else ''}" for m in models], embedding=body.embedding)
    db.commit()
    ollama.forget()
    return _ai(db)


@router.post("/system/ai/test", tags=["system"])
def test_ai_model(body: AiModelIn, db: DB, user: Admin) -> dict:
    """One small question to this one model, without any of your data."""
    limiter.hit(f"ai-test:{user.id}", 20, 600)
    saved = next((m for m in (runtime.read(db, "ai") or {}).get("models", []) if (m["provider"], m["url"], m["model"]) == (body.provider, body.url.rstrip("/"), body.model)), {})
    db.commit()
    m = {**body.model_dump(exclude={"key"}), "url": body.url or get_settings().ollama_url, "key_enc": encrypt(body.key) if body.key else saved.get("key_enc", "")}
    start = time.monotonic()
    try:
        a = ollama.one(m, [{"role": "user", "content": "Return the numbers 2 and 3 added, as JSON."}], schema={"type": "object", "properties": {"sum": {"type": "integer"}}, "required": ["sum"]})
        ok, detail = json.loads(a["content"].split("</think>")[-1]).get("sum") == 5, ""
    except ollama.AIError as e:
        ok, detail = False, str(e)
    except (ValueError, AttributeError):
        ok, detail = False, "It answers, but not in the form that was asked for, so it cannot plan instructions"
    return {"ok": ok, "seconds": round(time.monotonic() - start, 1), "detail": detail or ("" if ok else "It answered, but the answer was wrong")}


@router.post("/system/ai/install", status_code=202, tags=["system"])
def install_models(db: DB, user: Admin) -> dict:
    """Loads the language, search and speech models of the settings on the server. Takes long."""
    _request("models")
    audit(db, user, "models_requested")
    db.commit()
    return {"accepted": True}
