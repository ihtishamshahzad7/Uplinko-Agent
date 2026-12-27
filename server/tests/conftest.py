"""Tests need a PostgreSQL server because group isolation is enforced by PostgreSQL itself.

Defaults match the CI service; override with TEST_DB_HOST etc. MOCK devices live in tests/mocks.py.
"""
import os
import subprocess
import sys
from pathlib import Path

import pytest
from cryptography.fernet import Fernet

os.environ.update({
    "DB_HOST": os.getenv("TEST_DB_HOST", "127.0.0.1"), "DB_PORT": os.getenv("TEST_DB_PORT", "5432"),
    "DB_NAME": os.getenv("TEST_DB_NAME", "uplinko_test"), "DB_OWNER_PASSWORD": os.getenv("TEST_DB_OWNER_PASSWORD", "o"),
    "DB_APP_PASSWORD": os.getenv("TEST_DB_APP_PASSWORD", "a"), "CREDENTIAL_KEY": Fernet.generate_key().decode(),
    "COOKIE_SECURE": "false", "ENVIRONMENT": "test", "OLLAMA_URL": "http://127.0.0.1:9", "DEVICE_TIMEOUT": "3",
    "AUDIO_RETENTION_DAYS": "0", "LIBRENMS_URL": "", "LIBRENMS_TOKEN": "", "WG_STATUS_FILE": "/nonexistent", "CONTROL_DIR": "/nonexistent"})

from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import create_engine, select, text  # noqa: E402

from app.auth.security import hash_password  # noqa: E402
from app.core.config import get_settings  # noqa: E402
from app.core.ratelimit import limiter  # noqa: E402
from app.database.session import system_session  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Group, GroupMembership, Role, User  # noqa: E402
from app.models.entities import Base  # noqa: E402

PASSWORD = "correct-horse-battery"
HASH = hash_password(PASSWORD)


@pytest.fixture(scope="session", autouse=True)
def schema():
    e = create_engine(get_settings().owner_db_url)
    with e.begin() as c:
        c.execute(text("DROP SCHEMA public CASCADE"))
        c.execute(text("CREATE SCHEMA public"))
    subprocess.run([sys.executable, "-m", "alembic", "upgrade", "head"], check=True, cwd=Path(__file__).parents[1])
    yield e


@pytest.fixture(autouse=True)
def clean(schema):
    names = ", ".join(t for t in Base.metadata.tables if t not in ("roles", "permissions", "role_permissions"))
    with schema.begin() as c:
        c.execute(text(f"TRUNCATE {names} RESTART IDENTITY CASCADE"))
    limiter._hits.clear()


@pytest.fixture
def world():
    """Two groups, one engineer in each, a viewer in A and an admin."""
    with system_session() as db:
        roles = {r.name: r.id for r in db.scalars(select(Role))}
        a = Group(name="Fiber Zone", authorized_networks=["127.0.0.0/8", "10.10.0.0/16"])
        b = Group(name="Masjid Group", authorized_networks=[])
        db.add_all([a, b])
        db.flush()
        for name, role, groups in (("root", "admin", []), ("eng_a", "engineer", [a]), ("eng_b", "engineer", [b]), ("view_a", "viewer", [a])):
            u = User(username=name, password_hash=HASH, role_id=roles[role], must_change_password=False)
            u.memberships = [GroupMembership(group_id=g.id) for g in groups]
            db.add(u)
        db.commit()
        return {"a": a.id, "b": b.id}


@pytest.fixture
def login(world):
    def go(username: str, password: str = PASSWORD) -> TestClient:
        c = TestClient(app, headers={"X-Requested-With": "uplinko"}, raise_server_exceptions=False)
        r = c.post("/api/auth/login", json={"username": username, "password": password})
        assert r.status_code == 200, r.text
        return c
    return go


@pytest.fixture
def allow_loopback(monkeypatch):
    """The product refuses loopback targets; mock devices listen there, so tests lift that one rule."""
    import ipaddress

    from app.discovery import collector
    monkeypatch.setattr(collector, "is_authorized", lambda a, nets: any(ipaddress.ip_address(a) in ipaddress.ip_network(n) for n in nets))


def draft(client="Azam Fiber", **kw):
    d = {"client": client, "location": "Wazirabad",
         "primary": {"vlan": 100, "lan": "10.20.0.0/24", "hops": [{"device": "MikroTik-1", "egress": "ether1"},
                                                                 {"device": "Cisco-SW1", "ingress": "Gi1/0/1", "egress": "Gi1/0/10"}]},
         "backup": {"vlan": 200, "hops": [{"device": "MikroTik-2", "egress": "ether1"}, {"device": "Cisco-SW2", "egress": "Gi1/0/10"}]}}
    d.update(kw)
    return d


@pytest.fixture
def lab(login, world, allow_loopback, monkeypatch):
    """Four MOCK devices that speak the RouterOS wire format, with one client on a primary and a backup path across them.

    Devices share 127.0.0.1, which always answers ping, so ping is mocked to fail unless a test says otherwise.
    """
    from app import connectors

    from .mocks import ROUTER, MockRouter
    monkeypatch.setattr(connectors, "icmp", lambda a: False)
    c = login("eng_a")
    c.put(f"/api/monitoring/config?group_id={world['a']}", json={"retries": 0, "timeout_seconds": 3})

    def make(name, vlan, neighbor):
        d = {k: list(v) for k, v in ROUTER.items()}
        d["/system/identity/print"] = [{"name": name}]
        d["/interface/print"] = [{"name": n, "type": "ether", "running": "true", "disabled": "false"} for n in ("ether1", "ether5")]
        d["/interface/vlan/print"] = [{"name": f"v{vlan}", "vlan-id": str(vlan), "interface": "ether1"}]
        d["/ip/neighbor/print"] = [{"interface": "ether1", "identity": n, "address": "10.10.0.9"} for n in neighbor]
        return MockRouter(data=d)
    r = {"MikroTik-1": make("MikroTik-1", 100, ["SW-1", "Mystery-Box"]), "SW-1": make("SW-1", 100, []),
         "MikroTik-2": make("MikroTik-2", 200, ["SW-2"]), "SW-2": make("SW-2", 200, [])}
    d = draft()
    d["primary"].update(probe_ip="10.20.0.1", hops=[{"device": "MikroTik-1", "egress": "ether1"}, {"device": "SW-1", "ingress": "ether1", "egress": "ether5"}])
    d["backup"].update(hops=[{"device": "MikroTik-2", "egress": "ether1"}, {"device": "SW-2", "ingress": "ether1", "egress": "ether5"}])
    cid = c.post(f"/api/transmissions?group_id={world['a']}", json=d).json()["client_id"]
    devs = {x["name"]: x["id"] for x in c.get(f"/api/devices?group_id={world['a']}").json()}
    for name, m in r.items():
        body = {"name": name, "vendor": "mikrotik", "device_type": "router" if "Mikro" in name else "switch", "mgmt_address": "127.0.0.1",
                "access_method": "api", "port": m.port, "polling_enabled": True}
        assert c.put(f"/api/devices/{devs[name]}", json=body).status_code == 200
        assert c.put(f"/api/devices/{devs[name]}/credential", json={"username": "ro", "secret": "pw"}).status_code == 204
    yield c, cid, devs, r
    for m in r.values():
        m.close()
