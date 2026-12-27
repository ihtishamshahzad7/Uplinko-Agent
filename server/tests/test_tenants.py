"""Client accounts: management, isolation between two clients, and what a client must never be able to do."""
import base64
import re

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, text
from sqlalchemy.exc import ProgrammingError

from app.database.session import _factory, set_scope, system_session
from app.main import app
from app.models import AuditLog, Certificate, CollectionJob, Document, Group, InterfaceSample, Location, Measurement, Secret, SyslogMessage, Tenant, now
from app.monitoring import worker

from .conftest import PASSWORD, draft

NEW = "my-own-password-2"


def sign_in(username, password=NEW):
    c = TestClient(app, headers={"X-Requested-With": "uplinko"}, raise_server_exceptions=False)
    r = c.post("/api/auth/login", json={"username": username, "password": password})
    return c, r


def account(root, name, username, **kw):
    r = root.post("/api/tenants", json={"name": name, "username": username, **kw})
    assert r.status_code == 201, r.text
    c, x = sign_in(username, r.json()["password"])
    assert x.json()["must_change_password"] and c.get("/api/groups").status_code == 403  # the generated password is temporary
    assert c.post("/api/auth/password", json={"current": r.json()["password"], "new": NEW}).status_code == 204
    g = c.get("/api/groups").json()
    assert [x["name"] for x in g] == ["Main network"]
    c.gid, c.tid, c.uid = g[0]["id"], r.json()["id"], c.get("/api/auth/me").json()["id"]
    return c


@pytest.fixture
def two(login, world):
    root = login("root")
    return root, account(root, "Fiber Zone Ltd", "fiberzone"), account(root, "Masjid Trust", "masjid")


def fill(c):
    """One record of every kind, with recognisable text. Returns ids by path parameter."""
    g, mark = c.gid, "TOPSECRET-A"

    def post(path, **json):
        r = c.post(f"/api{path}?group_id={g}", json=json)
        assert r.status_code == 201, (path, r.text)
        return r.json()
    tx = c.post(f"/api/transmissions?group_id={g}&allow_incomplete=true", json=draft(f"{mark} client", custom={"Contract": mark})).json()
    dev = c.get(f"/api/devices?group_id={g}").json()[0]["id"]
    site = post("/wireguard/sites", name=f"{mark} site")["id"]
    ids = {
        "transmissions": tx["id"], "clients": tx["client_id"], "devices": dev, "wireguard/sites": site,
        "wireguard/peers": post("/wireguard/peers", site_id=site, name=mark, public_key=base64.b64encode(b"q" * 32).decode(), allowed_ips=["10.7.0.0/24"])["id"],
        "locations": post("/locations", name=mark)["id"], "organizations": post("/organizations", name=mark)["id"], "lans": post("/lans", cidr="10.8.0.0/24", name=mark)["id"],
        "services": post("/services", name=mark, kind="DNS")["id"], "notes": post("/notes", title=mark, body=mark)["id"], "secrets": post("/secrets", name=mark, secret=mark)["id"],
        "incidents": post("/incidents", title=mark)["id"], "reminders": post("/reminders", title=mark, due_at="2020-01-01T09:00:00Z")["id"],
        "documents": c.post(f"/api/documents?group_id={g}", files={"file": ("a.txt", mark.encode())}).json()["id"],
        "topology/snapshots": c.post(f"/api/topology/snapshots?group_id={g}", json={"label": mark}).json()["id"],
        "imports": c.post(f"/api/imports?group_id={g}", files={"file": ("a.csv", f"Group,Client name,Primary router\nMain network,{mark},R1\n".encode())}).json()["id"],
        "checks": post("/checks", name=mark, kind="http", host="192.0.2.7")["id"], "groups": g}
    with system_session() as db:  # what the monitoring service would have written
        common = {"group_id": g}
        db.add_all([Certificate(**common, host=mark, port=443, fingerprint="f", not_before=now(), not_after=now()), Measurement(**common, target_type="device", target_id=dev, metric="cpu_load", value=1),
                    Measurement(**common, target_type="check", target_id=ids["checks"], metric="response_ms", value=1), InterfaceSample(**common, device_id=dev, interface_name=mark, seconds=300, rx_bps=1),
                    SyslogMessage(**common, device_id=dev, source_ip="192.0.2.7", message=mark), CollectionJob(**common, target_type="device", target_id=dev, last_error=mark, next_run_at=now())])
        db.commit()
    ask = c.post(f"/api/assistant/ask?group_id={g}", json={"question": f"{mark} client"}).json()
    ids["conversations"] = ask["conversation_id"]
    iface = c.put(f"/api/devices/{dev}/interfaces", json={"name": mark, "addresses": ["10.1.1.1/24"]}).json()["id"]
    return ids, iface


# ---------------------------------------------------------------- isolation
def test_every_route_refuses_the_other_client(two):
    root, a, b = two
    ids, iface = fill(a)
    worker_events = []
    seen = 0
    for path, ops in app.openapi()["paths"].items():
        for method, op in ops.items():
            q = {p["name"] for p in op.get("parameters", []) if p["in"] == "query"}
            params = re.findall(r"\{(\w+)\}", path)
            if path.startswith(("/api/auth", "/api/health")) or not (params or "group_id" in q):
                continue
            url = path
            if params:
                base = path.split("/api/")[1].split("/{")[0]
                own_id = ids.get(base, 1)
                url = url.replace("{" + params[0] + "}", str(own_id))
                for p in params[1:]:
                    url = url.replace("{" + p + "}", str({"iid": iface, "gid": a.gid, "uid": a.uid, "action": "done"}[p]))
            query = {"group_id": a.gid} if "group_id" in q else {}
            query |= {"q": "TOPSECRET", "vid": 100, "active": False} if method != "post" else {"active": False}
            r = b.request(method, url, params=query, json={} if method in ("post", "put") else None)
            seen += 1
            assert r.status_code in (403, 404, 422), (method, path, r.status_code, r.text[:200])
            assert "TOPSECRET" not in r.text, (method, path)
            worker_events.append(path)
    assert seen > 92  # the walk really covered the API
    # nothing of A was changed or removed by the attempts
    assert a.get(f"/api/clients/{ids['clients']}/transmission").json()["client"]["name"] == "TOPSECRET-A client"
    assert a.get(f"/api/notes?group_id={a.gid}").json()[0]["title"] == "TOPSECRET-A"


def test_valid_requests_against_the_other_client_are_refused_too(two):
    """The walk above may stop at validation; here the bodies are correct."""
    root, a, b = two
    ids, _ = fill(a)
    bodies = {"notes": {"title": "x"}, "secrets": {"name": "x"}, "incidents": {"title": "x"}, "reminders": {"title": "x", "due_at": "2030-01-01T00:00:00Z"}, "services": {"name": "x"},
              "locations": {"name": "x"}, "clients": {"name": "x"}, "organizations": {"name": "x"}, "devices": {"name": "x"}, "lans": {"cidr": "10.0.0.0/8"}, "groups": {"name": "x"},
              "wireguard/sites": {"name": "x"}, "checks": {"name": "x", "kind": "http", "host": "192.0.2.1"}}
    for k, body in bodies.items():
        assert b.put(f"/api/{k}/{ids[k]}", json=body).status_code == 404, k
        if k != "groups":
            extra = {"due_at": "2030-01-01T00:00:00Z"} if k == "reminders" else {}
            r = b.post(f"/api/{k}?group_id={a.gid}", json={**body, **extra, **({"secret": "x"} if k == "secrets" else {})})
            assert r.status_code == 404, k
    assert b.post(f"/api/secrets/{ids['secrets']}/view", json={"password": NEW}).status_code == 404
    assert b.get(f"/api/documents/{ids['documents']}/download").status_code == 404
    assert b.post(f"/api/transmissions?group_id={a.gid}", json=draft()).status_code == 404
    # own group, but a reference to the other client's record
    assert b.post(f"/api/notes?group_id={b.gid}", json={"title": "x", "client_id": ids["clients"]}).status_code == 404
    assert b.post(f"/api/reminders?group_id={b.gid}", json={"title": "x", "due_at": "2030-01-01T00:00:00Z", "device_id": ids["devices"]}).status_code == 404
    assert b.post(f"/api/assistant/ask?group_id={b.gid}", json={"question": "hi there", "conversation_id": ids["conversations"]}).status_code == 404
    assert b.get("/api/reminder-notifications").json() == []


def test_database_isolates_clients_even_with_wrong_groups(two):
    root, a, b = two
    fill(a)
    a.post(f"/api/notes?group_id={a.gid}", json={"title": "kept answer"}, headers={"Idempotency-Key": "0123456789abcdef"})
    with system_session() as db:
        assert db.scalar(select(Location.tenant_id).where(Location.group_id == a.gid)) == a.tid  # set by the trigger
        tables = [t for (t,) in db.execute(text("select relname from pg_class where relkind='r' and relnamespace='public'::regnamespace and relrowsecurity"))]
    assert len(tables) >= 44 and {"service_checks", "certificates", "measurements", "interface_samples", "syslog_messages", "collection_jobs"} <= set(tables)
    with _factory()() as db:
        # Suppose a bug put A's group into B's session: the tenant rule still hides everything.
        set_scope(db, [a.gid, b.gid], False, b.tid)
        for t in tables:
            if t in ("groups", "tenants"):
                continue
            if t == "request_keys":  # server-only table: no user session sees a row of anybody
                assert db.execute(text("select count(*) from request_keys")).scalar() == 0
                continue
            assert db.execute(text(f"select count(*) from {t} where group_id = {a.gid}")).scalar() == 0, t
    with system_session() as db:  # and the new tables really had something to hide
        assert db.execute(text("select count(*) from request_keys")).scalar() == 1
        for t in ("service_checks", "certificates", "measurements", "interface_samples", "syslog_messages", "collection_jobs"):
            assert db.execute(text(f"select count(*) from {t} where group_id = {a.gid} and tenant_id = {a.tid}")).scalar() > 0, t
    with _factory()() as db:
        set_scope(db, [a.gid, b.gid], False, b.tid)
        assert db.scalars(select(Group.id)).all() == [b.gid] and db.scalars(select(Tenant.id)).all() == [b.tid]
        with pytest.raises(ProgrammingError, match="row-level security"):
            db.add(Location(group_id=a.gid, name="planted"))
            db.flush()


def test_same_names_do_not_collide_between_clients(two):
    root, a, b = two
    for c in (a, b):
        assert c.post(f"/api/locations?group_id={c.gid}", json={"name": "Head office"}).status_code == 201
        assert c.post("/api/groups", json={"name": "Branches"}).status_code == 201


# ---------------------------------------------------------------- privileges
def test_client_cannot_reach_administration(two):
    root, a, b = two
    for method, path in (("get", "/users"), ("post", "/users"), ("get", "/tenants"), ("post", "/tenants"), ("get", f"/tenants/{a.tid}"), ("put", f"/tenants/{a.tid}"),
                         ("post", f"/tenants/{a.tid}/status"), ("post", f"/tenants/{a.tid}/logins"), ("get", "/system/health"), ("get", "/system/settings"), ("put", "/system/settings"),
                         ("get", "/system/backups"), ("post", "/system/backups"), ("post", "/system/restore"), ("get", "/integrations/librenms/devices")):
        r = a.request(method, "/api" + path, json={})
        assert r.status_code in (403, 422) and "password" not in r.text.lower().replace("your temporary password", ""), (path, r.status_code)
        assert r.status_code == 403, path
    assert a.get("/api/audit").status_code == 403


def test_client_cannot_raise_its_own_rights(two):
    root, a, b = two
    assert a.put("/api/workspace", json={"permissions": ["system.manage"]}).status_code == 422
    assert a.put("/api/workspace", json={"max_devices": 9999}).status_code == 422
    assert root.put(f"/api/tenants/{a.tid}", json={"name": "Fiber Zone Ltd", "permissions": ["system.manage"]}).status_code == 422
    with system_session() as db:  # even a manipulated record does not make a client an administrator
        db.get(Tenant, a.tid).permissions = ["system.manage", "records.write"]
        db.commit()
    assert a.get("/api/auth/me").json()["permissions"] == ["records.read", "records.write"] and a.get("/api/users").status_code == 403


def test_client_can_only_request_networks(two):
    root, a, b = two
    g = a.put(f"/api/groups/{a.gid}", json={"name": "Main network", "authorized_networks": ["10.50.0.0/24"]}).json()
    assert g["authorized_networks"] == [] and g["requested_networks"] == ["10.50.0.0/24"]
    d = a.post(f"/api/devices?group_id={a.gid}", json={"name": "R", "mgmt_address": "10.50.0.1", "access_method": "ping"}).json()
    assert "authorized networks" in a.post(f"/api/devices/{d['id']}/collect").json()["detail"]
    assert next(t for t in root.get("/api/tenants").json() if t["id"] == a.tid)["waiting_networks"] == 1
    url = f"/api/tenants/{a.tid}/groups/{a.gid}/networks"
    assert root.put(url, json={"networks": ["0.0.0.0/0"]}).status_code == 422
    assert root.put(url, json={"networks": ["10.50.0.0/24"]}).json()["requested_networks"] == []
    r = root.put(f"/api/tenants/{b.tid}/groups/{b.gid}/networks", json={"networks": ["10.50.0.0/16"]})
    assert r.status_code == 409 and "Fiber Zone" not in b.get("/api/groups").text
    a.put(f"/api/groups/{a.gid}", json={"name": "Main network", "authorized_networks": ["10.50.0.0/24", "10.60.0.0/24"]})
    g = a.get("/api/groups").json()[0]
    assert g["authorized_networks"] == ["10.50.0.0/24"] and g["requested_networks"] == ["10.60.0.0/24"]


def test_permissions_chosen_by_the_administrator(two):
    root, a, b = two
    root.put(f"/api/tenants/{a.tid}", json={"name": "Fiber Zone Ltd", "permissions": ["alerts.ack"]})
    assert a.get(f"/api/notes?group_id={a.gid}").status_code == 200
    for path, body in ((f"/notes?group_id={a.gid}", {"title": "x"}), (f"/assistant/ask?group_id={a.gid}", {"question": "hello"}), ("/groups", {"name": "x"}),
                       (f"/secrets?group_id={a.gid}", {"name": "x", "secret": "y"}), (f"/voice/extract?group_id={a.gid}", {"text": "hello"})):
        assert a.post("/api" + path, json=body).status_code == 403, path


# ---------------------------------------------------------------- account life cycle
def test_suspend_disable_and_enable(two):
    root, a, b = two
    assert root.post(f"/api/tenants/{a.tid}/status", json={"status": "suspended", "reason": "Invoice open."}).status_code == 200
    assert a.get("/api/groups").status_code == 401  # the open session ends at once
    _, r = sign_in("fiberzone")
    assert r.status_code == 403 and r.json()["detail"] == "This account is suspended. Reason: Invoice open. Contact the administrator."
    _, r = sign_in("fiberzone", "wrong-password-x")
    assert r.status_code == 401  # a stranger learns nothing about the account
    assert b.get("/api/groups").status_code == 200
    root.post(f"/api/tenants/{a.tid}/status", json={"status": "active"})
    assert sign_in("fiberzone")[1].status_code == 200


def test_reset_password_and_extra_login(two):
    root, a, b = two
    r = root.post(f"/api/tenants/{a.tid}/logins/{a.uid}/reset-password").json()
    assert a.get("/api/groups").status_code == 401 and sign_in("fiberzone")[1].status_code == 401
    assert sign_in("fiberzone", r["password"])[1].json()["must_change_password"]
    assert root.post(f"/api/tenants/{b.tid}/logins/{a.uid}/reset-password").status_code == 404
    n = root.post(f"/api/tenants/{a.tid}/logins", json={"username": "fiberzone.noc"}).json()
    c, r = sign_in("fiberzone.noc", n["password"])
    assert r.status_code == 200 and r.json()["tenant"] == "Fiber Zone Ltd"
    assert root.post("/api/tenants", json={"name": "Third", "username": "fiberzone"}).status_code == 409  # usernames are unique on the server
    assert root.post(f"/api/tenants/{a.tid}/logins/{a.uid}/active?active=false").json()["is_active"] is False
    assert sign_in("fiberzone", r.json().get("x", NEW))[1].status_code == 401


def test_client_logins_cannot_be_turned_into_staff(two):
    root, a, b = two
    assert a.uid not in {u["id"] for u in root.get("/api/users").json()}
    assert root.put(f"/api/users/{a.uid}", json={"username": "fiberzone", "role": "admin"}).status_code == 404


def test_activity_is_recorded_and_separate(two):
    root, a, b = two
    fill(a)
    log = root.get(f"/api/tenants/{a.tid}/activity?limit=500").json()
    actions = {x["action"] for x in log}
    assert {"create", "login", "secret_created", "document_uploaded"} <= actions and "TOPSECRET-A" not in str([x for x in log if x["action"] == "secret_created"][0]["detail"].get("value"))
    assert "TOPSECRET" not in b.get("/api/workspace/activity").text and "TOPSECRET" in a.get("/api/workspace/activity").text


def test_limits(two):
    root, a, b = two
    root.put(f"/api/tenants/{a.tid}", json={"name": "Fiber Zone Ltd", "max_devices": 1, "max_storage_mb": 0})
    assert a.post(f"/api/devices?group_id={a.gid}", json={"name": "1"}).status_code == 201
    assert a.post(f"/api/devices?group_id={a.gid}", json={"name": "2"}).status_code == 409
    assert a.post(f"/api/documents?group_id={a.gid}", files={"file": ("a.txt", b"x")}).status_code == 409


def test_disabled_account_is_not_monitored(two, monkeypatch):
    root, a, b = two
    root.put(f"/api/tenants/{a.tid}/groups/{a.gid}/networks", json={"networks": ["10.50.0.0/24"]})
    a.post(f"/api/devices?group_id={a.gid}", json={"name": "R", "mgmt_address": "10.50.0.1", "access_method": "ping", "polling_enabled": True})
    polled = []
    monkeypatch.setattr(worker, "poll_device", lambda i, full: polled.append(i))
    worker.cycle(0)
    root.post(f"/api/tenants/{a.tid}/status", json={"status": "suspended"})
    worker.cycle(1)
    assert len(polled) == 2  # monitoring does not depend on anyone being signed in, nor on a suspended sign-in
    root.post(f"/api/tenants/{a.tid}/status", json={"status": "disabled"})
    worker.cycle(2)
    assert len(polled) == 2


def test_delete_account(two):
    root, a, b = two
    fill(a)
    url = f"/api/tenants/{a.tid}/delete"
    assert root.post(url, json={"name": "Fiber Zone Ltd"}).status_code == 409
    root.post(f"/api/tenants/{a.tid}/status", json={"status": "disabled"})
    assert root.post(url, json={"name": "wrong"}).status_code == 422
    assert root.post(url, json={"name": "Fiber Zone Ltd"}).status_code == 204
    with system_session() as db:
        for m in (Document, Secret, Location):
            assert db.scalar(select(m.id).where(m.tenant_id == a.tid)) is None
        assert db.scalar(select(AuditLog.id).where(AuditLog.action == "account_deleted"))
    assert b.get("/api/groups").status_code == 200


def test_staff_engineer_sees_only_assigned_client_networks(two, login, world):
    root, a, b = two
    root.post("/api/users", json={"username": "support", "role": "engineer", "group_ids": [a.gid], "password": "temporary-pass-1"})
    c, _ = sign_in("support", "temporary-pass-1")
    c.post("/api/auth/password", json={"current": "temporary-pass-1", "new": NEW})
    assert [(g["name"], g["tenant"]) for g in c.get("/api/groups").json()] == [("Main network", "Fiber Zone Ltd")]
    assert c.get(f"/api/notes?group_id={b.gid}").status_code == 404 and c.get("/api/tenants").status_code == 403
    assert PASSWORD
