import importlib.util
from pathlib import Path

ROOT = Path(__file__).parents[2]


def test_wireguard_reader_drops_secret_keys():
    spec = importlib.util.spec_from_file_location("wg_status", ROOT / "deployment/ubuntu/wg-status.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    dump = ("uplinko0\tPRIVATEKEY\tSERVERPUB\t51820\toff\n"
            "uplinko0\tPEERPUB\tPRESHARED\t203.0.113.9:13231\t10.99.0.2/32,10.10.0.0/24\t1767000000\t10\t20\t25\n"
            "uplinko0\tPEER2\t(none)\t(none)\t(none)\t0\t0\t0\toff\n")
    peers = m.parse(dump)
    assert [p["public_key"] for p in peers] == ["PEERPUB", "PEER2"]
    assert peers[0]["allowed_ips"] == ["10.99.0.2/32", "10.10.0.0/24"] and peers[1]["last_handshake"] == 0
    assert "PRIVATEKEY" not in str(peers) and "PRESHARED" not in str(peers)


def test_scripts_use_linux_line_endings():
    for p in [*ROOT.glob("*.sh"), *ROOT.glob("scripts/*.sh"), *ROOT.glob("deployment/**/*")]:
        if p.is_file() and "__pycache__" not in p.parts:
            assert b"\r" not in p.read_bytes(), p


def test_control_service_accepts_only_known_requests(tmp_path, monkeypatch):
    spec = importlib.util.spec_from_file_location("control", ROOT / "deployment/ubuntu/control.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    monkeypatch.setattr(m, "CONTROL", tmp_path)
    monkeypatch.setattr(m, "BACKUPS", tmp_path)
    good = tmp_path / "uplinko-20260101-020304.tar.gpg"
    good.write_text("x")
    assert m.command({"action": "backup"})[1].endswith("backup.sh")
    assert m.command({"action": "restore", "file": good.name})[2] == str(good)
    for bad in ({}, {"action": "rm"}, {"action": "restore"}, {"action": "restore", "file": "../x"}, {"action": "restore", "file": good.name + ";id"},
                {"action": "restore", "file": "uplinko-20250101-020304.tar.gpg"}, {"action": "restore", "file": ["a"]}):
        assert m.command(bad) is None
    secret = tmp_path / "secret"
    secret.write_text('{"action": "backup"}')
    (tmp_path / "request.json").symlink_to(secret)
    assert m.take_request() == {} and secret.exists()  # links are not followed


def test_web_server_logs_no_search_words():
    t = (ROOT / "deployment/nginx/default.conf.template").read_text()
    fmt = t.split("log_format paths")[1].split(";")[0]
    assert "$request " not in fmt and "$request_uri" not in fmt and "$args" not in fmt and "$http_referer" not in fmt
    assert t.count("server {\n    access_log /var/log/nginx/access.log paths;") == t.count("server {") == 2
