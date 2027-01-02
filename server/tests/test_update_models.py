"""Updating the server from GitHub, and the order of AI models. GitHub is a local stand-in here; the real one is used in docs/TEST_REPORT.md."""
import importlib.util
import io
import json
import tarfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import ANY

import pytest

from app.ai_engine import benchmark, ollama
from app.core.config import get_settings
from app.core.crypto import decrypt
from app.database.session import system_session
from app.models import SystemSetting

from .conftest import PASSWORD
from .mocks import MockOllama
from .test_system import control  # noqa: F401

ROOT = Path(__file__).parents[2]


def archive(version: str, script: str, extra: dict | None = None) -> bytes:
    b = io.BytesIO()
    with tarfile.open(fileobj=b, mode="w:gz") as t:
        for name, text in {"VERSION": version, "scripts/upgrade.sh": script, **(extra or {})}.items():
            i = tarfile.TarInfo(name if name.startswith("..") else f"Uplinko-Agent-{version}/{name}")
            i.size = len(text)
            t.addfile(i, io.BytesIO(text.encode()))
    return b.getvalue()


@pytest.fixture
def host(tmp_path, monkeypatch):
    """The real control.py with an installed version 1.5.0 and a stand-in for GitHub."""
    files: dict[str, bytes] = {}

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            b = files.get(self.path)
            self.send_response(200 if b else 404)
            self.end_headers()
            self.wfile.write(b or b"")
    s = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    spec = importlib.util.spec_from_file_location("control", ROOT / "deployment/ubuntu/control.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    app, folder = tmp_path / "app", tmp_path / "state" / "control"
    (app / "scripts").mkdir(parents=True)
    folder.mkdir(parents=True)
    (app / "VERSION").write_text("1.5.0\n")
    url = f"http://127.0.0.1:{s.server_port}"
    for k, v in (("CONTROL", folder), ("BACKUPS", tmp_path), ("SCRIPTS", app / "scripts"), ("REFS", url + "/refs"), ("ARCHIVE", url + "/v")):
        monkeypatch.setattr(m, k, v)
    monkeypatch.setattr("sys.argv", ["control.py"])
    files["/refs"] = b"001e# service=git-upload-pack\n0000" + b"".join(b"003e" + b"a" * 40 + f" refs/tags/{t}\n".encode() for t in ("v1.4.0", "v1.5.0", "v1.10.0", "v1.6.0", "v1.6.0^{}", "client-v9.0.0", "v2.0.0-beta"))
    yield m, files, folder, app
    s.shutdown()


def ask(m, folder, **req):
    (folder / "request.json").write_text(json.dumps(req))
    m.main()
    return json.loads((folder / "status.json").read_text()) if (folder / "status.json").exists() else None


def test_update_uses_only_a_newer_tag_and_runs_its_upgrade_script(host):
    m, files, folder, app = host
    ask(m, folder, action="check")
    u = json.loads((folder / "update.json").read_text())
    assert (u["current"], u["latest"], u["error"]) == ("1.5.0", "1.10.0", "")
    files["/v1.10.0"] = archive("1.10.0", f'[[ $1 == --skip-models && $HOME ]] || exit 9\nhere=$(cd "$(dirname "$0")/.." && pwd)\ncp "$here/VERSION" {app}/VERSION')
    for bad in ("1.4.0", "1.5.0", "9.9.9", "1.10.0; id", "", None, ["1.10.0"]):
        assert ask(m, folder, action="update", version=bad)["state"] == "failed" and (app / "VERSION").read_text() == "1.5.0\n"
    s = ask(m, folder, action="update", version="1.10.0")
    assert s["state"] == "done" and "now runs 1.10.0" in s["message"] and json.loads((folder / "update.json").read_text())["current"] == "1.10.0"
    assert list(folder.parent.glob("update-*")) == []


def test_update_that_cannot_be_trusted_changes_nothing(host):
    m, files, folder, app = host
    files["/v1.6.0"] = archive("1.7.0", f"echo x > {app}/VERSION")                                     # another version than asked for
    assert "does not hold the version" in ask(m, folder, action="update", version="1.6.0")["message"]
    files["/v1.6.0"] = archive("1.6.0", "exit 0", {"../../evil": "x"})                                 # a path out of the folder
    assert ask(m, folder, action="update", version="1.6.0")["state"] == "failed" and not list(folder.parents[1].rglob("evil"))
    files["/v1.6.0"] = b"not an archive"
    assert "Nothing was changed" in ask(m, folder, action="update", version="1.6.0")["message"]
    files["/v1.6.0"] = archive("1.6.0", "exit 3")                                                       # the upgrade stops
    assert "rollback" in ask(m, folder, action="update", version="1.6.0")["message"]
    files.clear()
    ask(m, folder, action="check")
    assert "GitHub cannot be reached" in json.loads((folder / "update.json").read_text())["error"]
    assert (app / "VERSION").read_text() == "1.5.0\n"


def test_update_over_the_api_needs_an_administrator_and_the_password(login, world, control):  # noqa: F811
    root, eng = login("root"), login("eng_a")
    assert eng.get("/api/system/update").status_code == eng.post("/api/system/update/check").status_code == eng.put("/api/system/ai", json={"models": []}).status_code == 403
    (control / "update.json").write_text(json.dumps({"current": "1.0.0", "latest": "99.0.0", "at": 1, "error": ""}))
    assert root.get("/api/system/update").json()["newer"] is True
    assert root.post("/api/system/update", json={"version": "99.0.0", "password": "wrong"}).status_code == 422
    assert root.post("/api/system/update", json={"version": "98.0.0", "password": PASSWORD}).status_code == 409
    assert root.post("/api/system/update", json={"version": "99.0.0", "password": PASSWORD}).status_code == 202
    assert json.loads((control / "request.json").read_text()) == {"action": "update", "version": "99.0.0"}
    assert root.post("/api/system/ai/install").status_code == 409


class OpenAI(MockOllama):
    """The same stand-in with the answer in the other format."""
    def __init__(self, *messages):
        super().__init__(*messages)
        outer, base = self, self.srv.RequestHandlerClass

        class H(base):
            def do_POST(self):
                outer.requests.append({"path": self.path, "auth": self.headers.get("Authorization"), **json.loads(self.rfile.read(int(self.headers["Content-Length"])))})
                body = json.dumps({"choices": [{"message": outer.messages.pop(0)}]}).encode()
                self.send_response(200)
                self.end_headers()
                self.wfile.write(body)
        self.srv.RequestHandlerClass = H


def test_the_next_model_answers_when_the_first_does_not(login, world, monkeypatch):
    root, good = login("root"), OpenAI({"content": '{"sum": 5}'}, {"content": None, "tool_calls": [{"id": "x", "type": "function", "function": {"name": "diagnose", "arguments": '{"device": "R1"}'}}]}, {"content": "done"})
    monkeypatch.setattr(get_settings(), "ollama_url", "http://127.0.0.1:9")     # nothing there
    models = [{"provider": "ollama", "model": "big"}, {"provider": "openai", "url": good.url, "model": "small", "key": "Key-1234567890"}]
    r = root.put("/api/system/ai", json={"models": models, "embedding": "bge-m3"}).json()
    assert [m["model"] for m in r["models"]] == ["big", "small"] and r["models"][1]["has_key"] and "Key-1234567890" not in json.dumps(r) and r["state"]["models"][0]["running"] is False
    with system_session() as db:
        stored = db.query(SystemSetting).filter_by(key="ai").one().value["models"][1]["key_enc"]
        assert "Key-1234567890" not in stored and decrypt(stored) == "Key-1234567890"
    assert root.post("/api/system/ai/test", json=models[1] | {"key": ""}).json()["ok"] is True
    a = ollama.chat([{"role": "user", "content": "q"}], tools=[])
    assert a["tool_calls"] == [{"function": {"name": "diagnose", "arguments": {"device": "R1"}}}] and a["model"] == "small"
    ollama.chat([{"role": "user", "content": "q"}, a, {"role": "tool", "tool_name": "diagnose", "content": "{}"}])
    sent = good.requests[-1]
    assert sent["auth"] == "Bearer Key-1234567890" and sent["path"] == "/v1/chat/completions" and sent["messages"][1]["tool_calls"][0]["id"] == sent["messages"][2]["tool_call_id"]
    assert root.post("/api/system/ai/test", json=models[0]).json() | {"seconds": 0} == {"ok": False, "seconds": 0, "detail": ANY}
    ollama.forget()


def test_an_address_outside_must_be_named_as_external_and_gets_no_records(login, world, monkeypatch):
    root = login("root")
    monkeypatch.setattr(get_settings(), "ollama_url", "http://127.0.0.1:9")
    out = {"provider": "openai", "url": "https://api.example.com/v1", "model": "x"}
    assert "outside this network" in root.put("/api/system/ai", json={"models": [out]}).json()["detail"]
    assert root.put("/api/system/ai", json={"models": [out | {"external": True}]}).status_code == 200
    with pytest.raises(ollama.AIError, match="127.0.0.1:9 is not running"):   # only the models of this server are asked
        ollama.chat([{"role": "user", "content": "Core-R1 is at 10.0.0.1"}])     # not marked as public, so it is not even tried
    ollama.forget()


def test_benchmark_counts_right_and_wrong_answers(monkeypatch):
    """SIMULATED model that always returns the same plan: only the cases that this plan fits are counted as right."""
    plan = json.dumps({"understood": "", "steps": [{"tool": "create_group", "name": "KT", "code": "MSG009", "description": "TP Support", "location": "Sargodha"}]})
    def chat(messages, tools=None, schema=None, **_):
        return {"content": plan} if schema else {"content": "", "tool_calls": [{"function": {"name": "diagnose"}}]}
    monkeypatch.setattr(ollama, "chat", chat)
    monkeypatch.setattr(benchmark.planner, "chat", chat)
    lines: list[str] = []
    r = benchmark.run(None, lines.append)
    assert r["by_kind"]["English"] == "1/7" and r["by_kind"]["Urdu"] == "1/4" and r["by_kind"]["Tool choice"] == "1/6" and r["cases"] == len(lines) >= 38
