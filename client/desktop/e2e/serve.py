"""Real Uplinko Agent server for the end-to-end tests of the desktop client: real API, real PostgreSQL, real TLS.

SIMULATED: the network devices (they speak the RouterOS wire format), the AI model and the speech model. Nothing here is evidence
about real hardware, the real AI model or real speech recognition.

Usage: python serve.py PORT CERTDIR [--keep]    Database settings as for the server tests, TEST_DB_NAME=uplinko_e2e
"""
import datetime
import ipaddress
import json
import os
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

SERVER = Path(__file__).resolve().parents[3] / "server"
sys.path.insert(0, str(SERVER))
os.chdir(SERVER)
os.environ.setdefault("TEST_DB_NAME", "uplinko_e2e")
from tests import conftest as ct  # noqa: E402  sets the environment
from tests.mocks import ROUTER, MockRouter  # noqa: E402

os.environ["COOKIE_SECURE"] = "true"
PORT, CERTS, KEEP, EMPTY = int(sys.argv[1]), Path(sys.argv[2]), "--keep" in sys.argv, "--empty" in sys.argv
PW = {"root": ct.PASSWORD, "fiber": "Fiber-password-1", "masjid": "Masjid-password-1"}


def certificate() -> None:
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID
    k = ec.generate_private_key(ec.SECP256R1())
    n = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "uplinko-agent")])
    t = datetime.datetime.now(datetime.UTC)
    c = (x509.CertificateBuilder().subject_name(n).issuer_name(n).public_key(k.public_key()).serial_number(x509.random_serial_number())
         .not_valid_before(t - datetime.timedelta(days=1)).not_valid_after(t + datetime.timedelta(days=825))
         .add_extension(x509.SubjectAlternativeName([x509.DNSName("localhost"), x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]), False).sign(k, hashes.SHA256()))
    CERTS.mkdir(parents=True, exist_ok=True)
    (CERTS / "cert.pem").write_bytes(c.public_bytes(serialization.Encoding.PEM))
    (CERTS / "key.pem").write_bytes(k.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
    (CERTS / "fingerprint").write_text(c.fingerprint(hashes.SHA256()).hex(":").upper())


class AI(BaseHTTPRequestHandler):
    """SIMULATED model. Answers depend only on the kind of question, so the tests know what to expect."""
    log: list = []

    def log_message(self, *a):
        pass

    def do_GET(self):
        self.out({"models": [{"name": "qwen3:1.7b"}, {"name": "qwen3:4b-instruct"}]})

    def do_POST(self):
        q = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        AI.log.append(q)
        with (CERTS / "ai.log").open("a") as f:
            f.write(json.dumps(q) + "\n")
        user = q["messages"][-1]["content"]
        if q.get("options", {}).get("num_predict") == 6:   # "what is this message?"
            return self.out({"message": {"role": "assistant", "content": "look"}})
        fields = set((q.get("format") or {}).get("properties", {}))
        if "devices" in fields:
            text = json.loads(user)["text"]
            more = "Answer:" in text
            a = {"sites": [{"name": "Gujrat"}, {"name": "Sialkot"}], "devices": [{"name": "GRT-R1", "vendor": "mikrotik", "device_type": "router", "site": "Gujrat", "mgmt_address": "10.50.0.1"}],
                 "lans": [{"cidr": "10.51.0.0/24", "name": "Office", "site": "Gujrat"}], "vlans": [{"vid": 510}], "services": [],
                 "connections": ["Noor Traders: from GRT-R1 port ether2 to SW-9 port 3 on VLAN 510, LAN 10.51.0.0/24, primary"] if more else [],
                 "questions": [] if more else ["Which device does Noor Traders connect to?"]}
        elif "primary" in fields:
            a = {"client": "Noor Traders", "location": "Gujrat", "primary": {"vlan": 510, "lan": "10.51.0.0/24", "hops": [
                {"device": "GRT-R1", "egress_interface": "ether2"}, {"device": "SW-9", "ingress_interface": "port 3", "egress_interface": "port 3"}]}, "backup": None, "uncertain": []}
        else:
            return self.out({"message": {"role": "assistant", "content": "Azam Fiber uses MikroTik-1 on its primary path."}})
        self.out({"message": {"role": "assistant", "content": json.dumps(a)}})

    def out(self, x):
        b = json.dumps(x).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)


def main() -> None:
    import ipaddress as ip

    from app import connectors
    from app.core.config import get_settings
    from app.discovery import collector
    from app.voice_engine import engine as voice
    s = get_settings()
    if KEEP and (CERTS / "credential.key").exists():  # a restarted server has the same key as before
        s.credential_key = (CERTS / "credential.key").read_text()
    (CERTS / "credential.key").write_text(s.credential_key)
    srv = ThreadingHTTPServer(("127.0.0.1", 0), AI)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    s.ollama_url, s.cookie_secure = f"http://127.0.0.1:{srv.server_port}", True
    real_decode = voice.decode

    def hear(data, vocabulary=None):
        """The recording is really decoded; only the words are SIMULATED."""
        seconds = round(len(real_decode(data)) / 16000, 1)
        return {"text": "Create a group called KT, MSG 009, TP Support, location Sargodha, Pakistan.", "language": "en", "probability": 0.98, "model": "SIMULATED", "duration": seconds}
    voice.transcribe = hear if EMPTY else lambda data, vocabulary=None: {"text": "Meet at noon. The password is canary two two." if b"SECRET" in data else "Gujrat site has router GRT-R1", "language": "en", "probability": 1.0, "model": "SIMULATED", "duration": 2.0}
    connectors.icmp = lambda a: False
    collector.is_authorized = lambda a, nets: any(ip.ip_address(a) in ip.ip_network(n) for n in nets)
    from app.services import agent
    agent.is_authorized, agent.icmp = collector.is_authorized, lambda a: False
    if EMPTY:  # no language model at all, so that everything in these tests is done by the server itself
        s.ollama_url = os.environ.get("UPLINKO_REAL_OLLAMA", "http://127.0.0.1:9")
        s.ollama_model = s.ollama_fast_model = os.environ.get("UPLINKO_REAL_MODEL", "qwen3:1.7b")
        s.embedding_model = "off"
    if not KEEP:
        certificate()
        if EMPTY:
            admin(s)
        else:
            seed(s)
    if EMPTY:
        small_network()
    import uvicorn

    from app.main import app
    uvicorn.run(app, host="127.0.0.1", port=PORT, ssl_certfile=str(CERTS / "cert.pem"), ssl_keyfile=str(CERTS / "key.pem"), log_level="warning", access_log=False)


def admin(s) -> None:
    """A new installation: one administrator, no network, no device."""
    from sqlalchemy import create_engine, select, text

    from app.auth.security import hash_password
    from app.database.session import system_session
    from app.models import Role, User
    with create_engine(s.owner_db_url).begin() as c:
        c.execute(text("DROP SCHEMA public CASCADE"))
        c.execute(text("CREATE SCHEMA public"))
    subprocess.run([sys.executable, "-m", "alembic", "upgrade", "head"], check=True)
    with system_session() as db:
        role = db.scalar(select(Role).where(Role.name == "admin"))
        db.add(User(username="root", password_hash=hash_password(PW["root"]), role_id=role.id, must_change_password=False))
        db.commit()


def small_network() -> None:
    """--empty: three SIMULATED routers on addresses of their own, and the real monitoring service. The file "stop-R1" switches the first router off."""
    import time

    from app.monitoring import worker
    from tests.mocks import Growing

    def make(n, name, near):
        d = {k: list(v) for k, v in ROUTER.items()}
        d["/system/identity/print"] = [{"name": name}]
        d["/interface/print"] = Growing({"name": p, "type": "ether", "running": r, "disabled": "false", "rx-byte": "1000", "tx-byte": "2000"} for p, r in (("ether1", "true"), ("ether2", "true"), ("ether5", "false")))
        d["/interface/vlan/print"], d["/interface/bridge/vlan/print"] = [{"name": "v100", "vlan-id": "100", "interface": "ether1"}], []
        d["/ip/address/print"] = [{"address": f"10.20.{n}.1/24", "interface": "ether1"}]
        d["/ip/neighbor/print"] = [{"interface": a, "identity": b, "interface-name": c, "address": e, "platform": f} for a, b, c, e, f in near]
        return MockRouter(user="monitor", password="Canary-Rtr-77x", data=d, host=f"127.0.9.{n}", port=8728)
    routers = [make(1, "Core-R1", [("ether1", "SW-1", "ether1", "127.0.9.2", "MikroTik"), ("ether2", "OLT-Gujrat", "ge1", "10.99.0.7", "Huawei MA5800")]),
               make(2, "SW-1", [("ether1", "Core-R1", "ether1", "127.0.9.1", "MikroTik")]), make(3, "Core-R2", [])]

    def watch():
        m = worker.Monitor()
        while True:
            m.step()
            if (CERTS / "stop-R1").exists():
                routers[0].close()
            time.sleep(0.5)
    threading.Thread(target=watch, daemon=True).start()


def seed(s) -> None:
    from fastapi.testclient import TestClient
    from app.main import app
    from app.monitoring import worker
    admin(s)

    def client(name, pw):
        c = TestClient(app, base_url="https://localhost", headers={"X-Requested-With": "uplinko"})
        r = c.post("/api/auth/login", json={"username": name, "password": pw})
        assert r.status_code == 200, r.text
        return c
    root = client("root", PW["root"])
    acc = {}
    for user, name in (("fiber", "Fiber Zone Ltd"), ("masjid", "Masjid Trust")):
        r = root.post("/api/tenants", json={"name": name, "username": user, "password": "Temporary-pass-1"}).json()
        acc[user] = r["id"]
    (CERTS / "accounts.json").write_text(json.dumps(acc))
    f = client("fiber", "Temporary-pass-1")
    assert f.post("/api/auth/password", json={"current": "Temporary-pass-1", "new": PW["fiber"]}).status_code == 204
    m = client("masjid", "Temporary-pass-1")
    assert m.post("/api/auth/password", json={"current": "Temporary-pass-1", "new": PW["masjid"]}).status_code == 204
    mg = m.get("/api/groups").json()[0]["id"]
    m.post(f"/api/locations?group_id={mg}", json={"name": "HIDDEN-SITE"})
    m.post(f"/api/devices?group_id={mg}", json={"name": "HIDDEN-ROUTER"})
    g = f.get("/api/groups").json()[0]["id"]
    assert root.put(f"/api/tenants/{acc['fiber']}/groups/{g}/networks", json={"networks": ["127.0.0.0/8", "10.10.0.0/16"]}).status_code == 200
    f.put(f"/api/monitoring/config?group_id={g}", json={"retries": 0, "timeout_seconds": 3, "down_after_failures": 1})

    def router(name, vlan, near):
        d = {k: list(v) for k, v in ROUTER.items()}
        d["/system/identity/print"] = [{"name": name}]
        d["/interface/print"] = [{"name": n, "type": "ether", "running": "true", "disabled": "false", "rx-byte": "1000", "tx-byte": "2000", "rx-error": "0", "tx-error": "0"} for n in ("ether1", "ether5")]
        d["/interface/vlan/print"] = [{"name": f"v{vlan}", "vlan-id": str(vlan), "interface": "ether1"}]
        d["/interface/bridge/vlan/print"], d["/ip/address/print"], d["/ip/arp/print"] = [], [], []
        d["/ip/neighbor/print"] = [{"interface": "ether1", "identity": n, "address": "10.10.0.9"} for n in near]
        return MockRouter(data=d)
    lab = {"MikroTik-1": router("MikroTik-1", 100, ["SW-1"]), "SW-1": router("SW-1", 100, []), "MikroTik-2": router("MikroTik-2", 200, ["SW-2"]), "SW-2": router("SW-2", 200, [])}

    def path(vlan, a, b, **kw):
        return {"vlan": vlan, "hops": [{"device": a, "egress": "ether1"}, {"device": b, "ingress": "ether1", "egress": "ether5"}], **kw}
    r = f.post(f"/api/transmissions?group_id={g}", json={"client": "Azam Fiber", "location": "Wazirabad", "primary": path(100, "MikroTik-1", "SW-1", lan="10.20.0.0/24"), "backup": path(200, "MikroTik-2", "SW-2")})
    assert r.status_code == 201, r.text
    for x, *devs in (("Tariq Mills", "Core", "North", "Edge"), ("Second Mills", "Core", "Riverside", "Edge")):
        f.post(f"/api/transmissions?group_id={g}&allow_incomplete=true", json={"client": x, "location": "Daska", "primary": {"vlan": 300, "hops": [{"device": d, "ingress": "a", "egress": "b"} for d in devs]}, "backup": {"hops": []}})
    f.post(f"/api/transmissions?group_id={g}&allow_incomplete=true", json={"client": "Lonely Farm", "primary": {"vlan": 301, "hops": [{"device": "R9", "egress": "e1"}, {"device": "S9", "egress": "e2"}]}, "backup": {"hops": []}})
    devs = {d["name"]: d["id"] for d in f.get(f"/api/devices?group_id={g}").json()}
    for n, mock in lab.items():
        assert f.put(f"/api/devices/{devs[n]}", json={"name": n, "vendor": "mikrotik", "device_type": "router" if "Mikro" in n else "switch", "mgmt_address": "127.0.0.1", "access_method": "api", "port": mock.port, "polling_enabled": True}).status_code == 200
        assert f.put(f"/api/devices/{devs[n]}/credential", json={"username": "ro", "secret": "pw"}).status_code == 204
        assert f.post(f"/api/devices/{devs[n]}/collect").status_code == 200
    worker.evaluate_groups([g])
    f.post(f"/api/incidents?group_id={g}", json={"title": "Fibre cut near Daska", "severity": "major"})
    print("SEEDED", json.dumps({"group": g, "tx": f.get(f"/api/transmissions?group_id={g}").json()[0]["paths"]["backup"]["status"]}), flush=True)


if __name__ == "__main__":
    main()
