import json

import pytest

from app.core.config import get_settings
from app.monitoring import worker

from .conftest import PASSWORD


@pytest.fixture
def control(tmp_path, monkeypatch):
    monkeypatch.setattr(get_settings(), "control_dir", str(tmp_path))
    return tmp_path


def test_health_and_monitor_state(login, world):
    root = login("root")
    assert root.get("/api/system/status").json()["monitor"]["running"] is False
    worker.cycle(0)
    h = root.get("/api/system/health").json()
    assert h["monitor"]["running"] and h["database"]["ok"] and h["server"]["memory"]["total_gb"] > 0 and h["ai"]["running"] is False
    assert login("eng_a").get("/api/system/health").status_code == 403


def test_settings(login, world):
    root = login("root")
    assert root.put("/api/system/settings", json={"session_hours": 0}).status_code == 422
    assert root.put("/api/system/settings", json={"session_hours": 2, "syslog_retention_days": 7}).status_code == 200
    r = root.get("/api/system/settings").json()
    assert r["session_hours"] == 2 and "password" not in json.dumps(r).lower()
    assert login("eng_a").put("/api/system/settings", json={}).status_code == 403


def test_backup_request(login, world, control):
    root = login("root")
    assert login("eng_a").post("/api/system/backups").status_code == 403
    assert root.post("/api/system/backups").status_code == 202
    assert json.loads((control / "request.json").read_text()) == {"action": "backup"}
    assert root.post("/api/system/backups").status_code == 409  # one at a time


def test_restore_needs_password_and_a_listed_file(login, world, control):
    root = login("root")
    name = "uplinko-20260101-020304.tar.gpg"
    (control / "backups.json").write_text(json.dumps([{"name": name, "size": 1, "at": 1}]))
    assert root.post("/api/system/restore", json={"file": "../../etc/passwd", "password": PASSWORD}).status_code == 422
    assert root.post("/api/system/restore", json={"file": name, "password": "wrong"}).status_code == 422
    assert root.post("/api/system/restore", json={"file": name.replace("2026", "2025"), "password": PASSWORD}).status_code == 404
    assert root.post("/api/system/restore", json={"file": name, "password": PASSWORD}).status_code == 202
    assert json.loads((control / "request.json").read_text())["file"] == name


def test_without_host_service_the_page_explains_it(login, world):
    r = login("root").post("/api/system/backups")
    assert r.status_code == 503 and "sudo uplinko-agent backup" in r.json()["detail"]
