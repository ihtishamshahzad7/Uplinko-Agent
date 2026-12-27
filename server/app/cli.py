"""Administration commands: python -m app.cli <command>"""
import argparse
import json
import os
import sys

from sqlalchemy import delete, select

from .auth.security import hash_password
from .core.config import get_settings
from .database.session import system_session
from .models import Role, User, UserSession


def create_admin(username: str) -> int:
    pw = sys.stdin.readline().strip()
    if len(pw) < 12:
        print("Password must have at least 12 characters", file=sys.stderr)
        return 2
    with system_session() as db:
        u = db.scalar(select(User).where(User.username == username))
        role = db.scalar(select(Role).where(Role.name == "admin"))
        if not u:
            u = User(username=username, full_name="Administrator")
            db.add(u)
        u.password_hash, u.role, u.is_active, u.must_change_password = hash_password(pw), role, True, True
        db.flush()
        db.execute(delete(UserSession).where(UserSession.user_id == u.id))
        db.commit()
    print(f"Administrator '{username}' is ready. The password must be changed at first sign-in.")
    return 0


def download_voice() -> int:
    from faster_whisper.utils import download_model
    s = get_settings()
    print(f"Downloading speech model '{s.whisper_model}' ...")
    try:
        download_model(s.whisper_model, cache_dir=s.whisper_dir)
    except Exception as e:
        print(f"The speech model could not be downloaded from huggingface.co: {str(e).splitlines()[0]}", file=sys.stderr)
        return 1
    print("Speech model ready")
    return 0


def benchmark() -> int:
    """Times the language model with the real extraction prompt, so the numbers match everyday use."""
    import time

    import httpx

    from .ai_engine.extract import SYSTEM, AIExtraction
    s = get_settings()
    text = "Azam Fiber ki primary MikroTik One ether1 se Cisco Switch One tak jati hai, VLAN 100. Backup MikroTik Two se Cisco Switch Two tak, VLAN 200."
    body = {"model": s.ollama_model, "stream": False, "think": False, "format": AIExtraction.model_json_schema(), "options": {"temperature": 0, "num_ctx": s.ollama_num_ctx},
            "messages": [{"role": "system", "content": SYSTEM}, {"role": "user", "content": json.dumps({"transcript": text})}]}
    for run in ("first (loads the model)", "second"):
        start = time.monotonic()
        try:
            r = httpx.post(f"{s.ollama_url}/api/chat", json=body, timeout=900).json()
        except (httpx.HTTPError, ValueError) as e:
            print(f"The AI service did not answer: {e}", file=sys.stderr)
            return 1
        if "message" not in r:
            print(f"The AI service refused: {r.get('error')}", file=sys.stderr)
            return 1
        speed = r.get("eval_count", 0) / (r.get("eval_duration") or 1) * 1e9
        print(f"{run}: {time.monotonic() - start:.1f} s, {speed:.1f} tokens per second")
    print(r["message"]["content"])
    return 0


def redact_secrets(apply: bool) -> int:
    """Needs the database owner, because the application itself may not touch the change history."""
    from sqlalchemy import create_engine

    from .services.redact_stored import run
    s = get_settings()
    if not s.db_owner_password:
        print("This needs the database owner. Run: sudo uplinko-agent redact-secrets", file=sys.stderr)
        return 2
    with create_engine(s.owner_db_url, hide_parameters=True).begin() as c:
        r = run(c, apply, s.audio_dir)
    for f in r["recordings"] if apply else []:
        try:
            os.unlink(f)
        except FileNotFoundError:
            pass
    print(json.dumps(r, indent=2))
    return 0


def main() -> int:
    p = argparse.ArgumentParser(prog="uplinko")
    sub = p.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("create-admin", help="create or reset an administrator; the password is read from standard input")
    a.add_argument("--username", default="admin")
    sub.add_parser("has-admin")
    sub.add_parser("download-voice-model")
    t = sub.add_parser("transcribe", help="benchmark the speech model on a file")
    t.add_argument("file")
    sub.add_parser("benchmark", help="measure the language model")
    sub.add_parser("openapi", help="print the API description")
    d = sub.add_parser("redact-secrets", help="find passwords and keys in stored text; --apply takes them out")
    d.add_argument("--apply", action="store_true")
    args = p.parse_args()
    if args.cmd == "redact-secrets":
        return redact_secrets(args.apply)
    if args.cmd == "create-admin":
        return create_admin(args.username)
    if args.cmd == "has-admin":
        with system_session() as db:
            return 0 if db.scalar(select(User.id).join(Role).where(Role.name == "admin", User.is_active)) else 1
    if args.cmd == "download-voice-model":
        return download_voice()
    if args.cmd == "benchmark":
        return benchmark()
    if args.cmd == "transcribe":
        import time

        from .voice_engine.engine import transcribe
        start = time.monotonic()
        with open(args.file, "rb") as f:
            r = transcribe(f.read())
        r["seconds_taken"] = round(time.monotonic() - start, 1)
        print(json.dumps(r, ensure_ascii=False, indent=2))
        return 0
    from .main import app
    print(json.dumps(app.openapi(), indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
