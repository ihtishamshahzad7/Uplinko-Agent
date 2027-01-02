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


def reset_two_factor(username: str) -> int:
    """For the person who owns the server: an administrator lost the phone and the recovery codes."""
    from .api.auth import two_factor_off
    from .services.audit import audit
    with system_session() as db:
        u = db.scalar(select(User).where(User.username == username))
        if not u:
            print(f"There is no user '{username}'", file=sys.stderr)
            return 1
        two_factor_off(u)
        db.execute(delete(UserSession).where(UserSession.user_id == u.id))
        audit(db, None, "two_factor_reset", username_set=username, by="the command line of the server")
        db.commit()
    print(f"Two-factor sign-in of '{username}' is off. The password is unchanged.")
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


def benchmark(models: str, select: bool, threads: str) -> int:
    from .ai_engine.benchmark import main as run
    return run([m.strip() for m in models.split(",") if m.strip()], select, [int(n) for n in threads.split(",") if n.strip()])


def ai_models() -> int:
    """Names of the models on this server's own AI service that an administrator chose."""
    from .ai_engine.ollama import config
    print("\n".join(m["model"] for m in [*config()["models"], *([config()["fast"]] if config()["fast"] else [])] if m["provider"] == "ollama" and m["url"] == get_settings().ollama_url))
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
    f = sub.add_parser("reset-two-factor", help="turn two-factor sign-in of a user off")
    f.add_argument("--username", required=True)
    sub.add_parser("download-voice-model")
    t = sub.add_parser("transcribe", help="benchmark the speech model on a file")
    t.add_argument("file")
    b = sub.add_parser("benchmark", help="test language models with the real prompts")
    b.add_argument("--models", default="", help="names, separated by commas; empty: as the program uses them")
    b.add_argument("--select", action="store_true", help="end with a line that names the best models")
    b.add_argument("--threads", default="", help="numbers of threads to compare, separated by commas")
    sub.add_parser("ai-models")
    a = sub.add_parser("test-ai", help="acceptance tests of the assistant with the real model and database")
    a.add_argument("--part", choices=["first", "restarted", "all"], default="all")
    sub.add_parser("openapi", help="print the API description")
    d = sub.add_parser("redact-secrets", help="find passwords and keys in stored text; --apply takes them out")
    d.add_argument("--apply", action="store_true")
    args = p.parse_args()
    if args.cmd == "redact-secrets":
        return redact_secrets(args.apply)
    if args.cmd == "create-admin":
        return create_admin(args.username)
    if args.cmd == "reset-two-factor":
        return reset_two_factor(args.username)
    if args.cmd == "has-admin":
        with system_session() as db:
            return 0 if db.scalar(select(User.id).join(Role).where(Role.name == "admin", User.is_active)) else 1
    if args.cmd == "download-voice-model":
        return download_voice()
    if args.cmd == "benchmark":
        return benchmark(args.models, args.select, args.threads)
    if args.cmd == "test-ai":
        from .ai_engine.acceptance import main as accept
        return accept(args.part)
    if args.cmd == "ai-models":
        return ai_models()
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
