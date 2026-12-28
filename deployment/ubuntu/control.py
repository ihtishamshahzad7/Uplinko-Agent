#!/usr/bin/env python3
"""Runs backup, restore and updates for the program. Started as root by uplinko-control.path when a request file appears.

The web application can only drop a small JSON file into the shared folder. Everything in it is checked again here:
only the actions below exist. A restore accepts only the plain name of a file that is already in the backup folder. An update accepts
only a newer version of the one fixed project on GitHub; upgrade.sh then makes and checks a backup before it changes anything.
"""
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.request
from pathlib import Path

CONTROL = Path(os.environ.get("UPLINKO_CONTROL_DIR", "/var/lib/uplinko-agent/control"))
BACKUPS = Path(os.environ.get("UPLINKO_BACKUP_DIR", "/var/backups/uplinko-agent"))
SCRIPTS = Path(os.environ.get("UPLINKO_SCRIPTS", "/opt/uplinko-agent/scripts"))
REPOSITORY = "ihtishamshahzad7/Uplinko-Agent"
REFS = os.environ.get("UPLINKO_REFS", f"https://github.com/{REPOSITORY}.git/info/refs?service=git-upload-pack")
ARCHIVE = os.environ.get("UPLINKO_ARCHIVE", f"https://codeload.github.com/{REPOSITORY}/tar.gz/refs/tags/v")
VERSION = re.compile(r"\d{1,4}\.\d{1,4}\.\d{1,4}")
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


def number(v: str) -> tuple[int, ...]:
    return tuple(map(int, v.split(".")))


def current() -> str:
    return (SCRIPTS.parent / "VERSION").read_text().strip()


def published() -> list[str]:
    """Versions of the server on GitHub, the oldest first."""
    with urllib.request.urlopen(urllib.request.Request(REFS, headers={"User-Agent": "git/uplinko"}), timeout=30) as r:  # noqa: S310
        text = r.read(5_000_000).decode(errors="replace")
    return sorted({v for v in re.findall(r"refs/tags/v([\d.]+)(?=[\s\0^])", text) if VERSION.fullmatch(v)}, key=number)


def check() -> dict:
    """Writes for the program which version is the newest."""
    out = {"current": current(), "latest": "", "at": int(time.time()), "error": ""}
    try:
        versions = published()
        out["latest"] = versions[-1] if versions else ""
    except OSError as e:
        out["error"] = f"GitHub cannot be reached from the server ({getattr(e, 'reason', e)})"[:200]
    write("update.json", out)
    return out


def update(version: object) -> tuple[bool, str]:
    if not isinstance(version, str) or not VERSION.fullmatch(version) or version not in published():
        return False, "This version does not exist on GitHub. Nothing was changed."
    if number(version) <= number(current()):
        return False, f"The server already runs {current()}. Nothing was changed."
    folder = Path(tempfile.mkdtemp(prefix="update-", dir=CONTROL.parent))  # readable by root only
    try:
        archive = folder / "source.tar.gz"
        with urllib.request.urlopen(urllib.request.Request(ARCHIVE + version, headers={"User-Agent": "uplinko"}), timeout=60) as r, archive.open("wb") as f:  # noqa: S310
            shutil.copyfileobj(r, f, 1 << 20)
        with tarfile.open(archive) as t:
            t.extractall(folder / "new", filter="data")
        tops = [p for p in (folder / "new").iterdir() if p.is_dir()]
        if len(tops) != 1 or not (tops[0] / "VERSION").is_file() or (tops[0] / "VERSION").read_text().strip() != version:
            return False, "The download does not hold the version that was asked for. Nothing was changed."
        r = subprocess.run(["bash", str(tops[0] / "scripts/upgrade.sh"), "--skip-models"], env={"HOME": "/root", **os.environ}, stdin=subprocess.DEVNULL, capture_output=True, text=True)
        print(r.stdout, r.stderr, sep="\n")
        if r.returncode:
            return False, f"The update to {version} did not finish. A backup was made before. See on the server: journalctl -u uplinko-control. To go back: sudo uplinko-agent rollback"
        return True, f"The server now runs {current()}. A backup was made before the update."
    finally:
        shutil.rmtree(folder, ignore_errors=True)


def command(req: dict) -> list[str] | None:
    if req.get("action") == "backup":
        return ["bash", str(SCRIPTS / "backup.sh")]
    name = req.get("file")
    if req.get("action") == "restore" and isinstance(name, str) and NAME.fullmatch(name) and (BACKUPS / name).is_file():
        return ["bash", str(SCRIPTS / "restore.sh"), str(BACKUPS / name)]
    if req.get("action") == "models":
        return ["bash", str(SCRIPTS / "models.sh")]
    return None


def main() -> None:
    if sys.argv[1:] == ["list"]:
        list_backups()
        return
    req = take_request()
    if req.get("action") == "check":
        check()
        return
    if req.get("action") == "update":
        write("status.json", {"action": "update", "state": "running", "at": int(time.time()), "message": ""})
        try:
            ok, message = update(req.get("version"))
        except (OSError, tarfile.TarError) as e:
            print(e)
            ok, message = False, "The new version could not be loaded from GitHub. Nothing was changed."
        write("status.json", {"action": "update", "state": "done" if ok else "failed", "at": int(time.time()), "message": message})
        check()
        list_backups()
        return
    cmd = command(req)
    if not cmd:
        write("status.json", {"action": "unknown", "state": "failed", "at": int(time.time()), "message": "The request was not valid and was ignored"})
        return
    action = req["action"]
    write("status.json", {"action": action, "state": "running", "at": int(time.time()), "message": ""})
    r = subprocess.run(cmd, env={**os.environ, "UPLINKO_YES": "1"}, stdin=subprocess.DEVNULL, capture_output=True, text=True)
    print(r.stdout, r.stderr, sep="\n")  # full output goes to the system journal
    done = {"backup": "Backup written", "models": "The models are installed"}.get(action) or f"Restored {req['file']}"
    write("status.json", {"action": action, "state": "done" if r.returncode == 0 else "failed", "at": int(time.time()),
                          "message": done if r.returncode == 0 else f"The {action} failed. See on the server: journalctl -u uplinko-control"})
    list_backups()


if __name__ == "__main__":
    main()
