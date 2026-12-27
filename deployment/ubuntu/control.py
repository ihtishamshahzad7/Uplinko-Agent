#!/usr/bin/env python3
"""Runs backup and restore for the web page. Started as root by uplinko-control.path when a request file appears.

The web application can only drop a small JSON file into the shared folder. Everything in it is checked again here:
only two actions exist, and a restore accepts only the plain name of a file that is already in the backup folder.
"""
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

CONTROL = Path(os.environ.get("UPLINKO_CONTROL_DIR", "/var/lib/uplinko-agent/control"))
BACKUPS = Path(os.environ.get("UPLINKO_BACKUP_DIR", "/var/backups/uplinko-agent"))
SCRIPTS = Path(os.environ.get("UPLINKO_SCRIPTS", "/opt/uplinko-agent/scripts"))
NAME = re.compile(r"uplinko-\d{8}-\d{6}\.tar\.gpg")


def write(name: str, data: object) -> None:
    # The folder is writable for the web container, so never follow a link that was placed there.
    path, tmp = CONTROL / name, CONTROL / f".{name}.{os.getpid()}"
    tmp.unlink(missing_ok=True)
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o644)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(data, f)
    os.replace(tmp, path)


def list_backups() -> None:
    files = [f for f in BACKUPS.glob("uplinko-*.tar.gpg") if NAME.fullmatch(f.name)]
    write("backups.json", [{"name": f.name, "size": f.stat().st_size, "at": int(f.stat().st_mtime)} for f in sorted(files, reverse=True)])


def take_request() -> dict:
    path = CONTROL / "request.json"
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
        with os.fdopen(fd, encoding="utf-8") as f:
            data = json.loads(f.read(2000))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}
    finally:
        path.unlink(missing_ok=True)


def command(req: dict) -> list[str] | None:
    if req.get("action") == "backup":
        return ["bash", str(SCRIPTS / "backup.sh")]
    name = req.get("file")
    if req.get("action") == "restore" and isinstance(name, str) and NAME.fullmatch(name) and (BACKUPS / name).is_file():
        return ["bash", str(SCRIPTS / "restore.sh"), str(BACKUPS / name)]
    return None


def main() -> None:
    if sys.argv[1:] == ["list"]:
        list_backups()
        return
    req = take_request()
    cmd = command(req)
    if not cmd:
        write("status.json", {"action": "unknown", "state": "failed", "at": int(time.time()), "message": "The request was not valid and was ignored"})
        return
    action = req["action"]
    write("status.json", {"action": action, "state": "running", "at": int(time.time()), "message": ""})
    r = subprocess.run(cmd, env={**os.environ, "UPLINKO_YES": "1"}, stdin=subprocess.DEVNULL, capture_output=True, text=True)
    print(r.stdout, r.stderr, sep="\n")  # full output goes to the system journal
    done = "Backup written" if action == "backup" else f"Restored {req['file']}"
    write("status.json", {"action": action, "state": "done" if r.returncode == 0 else "failed", "at": int(time.time()),
                          "message": done if r.returncode == 0 else f"The {action} failed. See on the server: journalctl -u uplinko-control"})
    list_backups()


if __name__ == "__main__":
    main()
