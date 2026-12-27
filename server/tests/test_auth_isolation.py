import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import ProgrammingError

from app.database.session import _factory, set_scope, system_session
from app.models import AuditLog, Client, DeviceCredential, Group, User

from .conftest import PASSWORD, draft


def test_login_logout_and_cookie(login):
    c = login("eng_a")
    assert c.get("/api/auth/me").json()["role"] == "engineer"
    assert c.post("/api/auth/logout").status_code == 204
    assert c.get("/api/auth/me").status_code == 401


def test_wrong_password_is_limited(login):
    c = login("view_a")
    codes = [c.post("/api/auth/login", json={"username": "root", "password": "x"}).status_code for _ in range(10)]
    assert codes[0] == 401 and codes[-1] == 429


def test_unsafe_request_without_header_is_refused(login, world):
    c = login("eng_a")
    r = c.post(f"/api/locations?group_id={world['a']}", json={"name": "X"}, headers={"X-Requested-With": ""})
    assert r.status_code == 403


def test_temporary_password_must_be_changed(login, world):
    root = login("root")
    r = root.post("/api/users", json={"username": "new.user", "role": "viewer", "group_ids": [world["a"]], "password": "temporary-pass-1"})
    assert r.status_code == 201
    c = login("new.user", "temporary-pass-1")
    assert c.get("/api/groups").status_code == 403
    assert c.post("/api/auth/password", json={"current": "temporary-pass-1", "new": "my-own-password-2"}).status_code == 204
    assert [g["id"] for g in c.get("/api/groups").json()] == [world["a"]]


def test_argon2id_is_used(world):
    with system_session() as db:
        assert db.scalar(select(User.password_hash)).startswith("$argon2id$")


def test_roles(login, world):
    v = login("view_a")
    assert v.get(f"/api/clients?group_id={world['a']}").status_code == 200
    assert v.post(f"/api/clients?group_id={world['a']}", json={"name": "X"}).status_code == 403
    e = login("eng_a")
    assert e.get("/api/users").status_code == 403
    assert e.post("/api/groups", json={"name": "X"}).status_code == 403
    assert e.put(f"/api/groups/{world['a']}", json={"name": "X", "authorized_networks": ["10.0.0.0/8"]}).status_code == 403


def test_api_hides_other_groups(login, world):
    a, b = login("eng_a"), login("eng_b")
    tx = a.post(f"/api/transmissions?group_id={world['a']}", json=draft())
    assert tx.status_code == 201, tx.text
    cid = tx.json()["client_id"]
    dev = a.get(f"/api/devices?group_id={world['a']}").json()[0]["id"]
    for path in (f"/api/clients?group_id={world['a']}", f"/api/clients/{cid}/transmission", f"/api/devices/{dev}",
                 f"/api/topology?group_id={world['a']}", f"/api/search?group_id={world['a']}&q=azam", f"/api/monitoring/events?group_id={world['a']}",
                 f"/api/audit?group_id={world['a']}"):
        assert b.get(path).status_code == 404, path
    assert b.delete(f"/api/transmissions/{tx.json()['id']}").status_code == 404
    assert [g["name"] for g in b.get("/api/groups").json()] == ["Masjid Group"]


def test_cannot_reference_objects_of_another_group(login, world):
    root = login("root")
    loc = root.post(f"/api/locations?group_id={world['b']}", json={"name": "Sargodha"}).json()["id"]
    r = root.post(f"/api/clients?group_id={world['a']}", json={"name": "X", "location_id": loc})
    assert r.status_code == 404


def test_database_enforces_groups_without_the_api(world):
    with system_session() as db:
        db.add_all([Client(group_id=world["a"], name="A1"), Client(group_id=world["b"], name="B1")])
        db.commit()
    with _factory()() as db:
        assert db.scalars(select(Client)).all() == [] and db.scalars(select(Group)).all() == []  # no scope, no rows
        set_scope(db, [world["b"]], False)
        assert db.scalars(select(Client.name)).all() == ["B1"]
        assert db.execute(text("SELECT count(*) FROM clients")).scalar() == 1  # raw SQL is covered too
        db.commit()
        with pytest.raises(ProgrammingError, match="row-level security"):
            db.add(Client(group_id=world["a"], name="A2"))
            db.flush()


def test_audit_log_is_append_only(login, world):
    login("eng_a").post(f"/api/locations?group_id={world['a']}", json={"name": "Wazirabad"})
    with system_session() as db:
        assert db.scalar(select(AuditLog).where(AuditLog.action == "create", AuditLog.object_type == "locations"))
        db.commit()
        with pytest.raises(ProgrammingError, match="permission denied"):
            db.execute(text("DELETE FROM audit_logs"))


def test_credentials_are_encrypted_and_never_returned(login, world):
    c = login("eng_a")
    d = c.post(f"/api/devices?group_id={world['a']}", json={"name": "R1", "vendor": "mikrotik", "mgmt_address": "10.10.0.2", "access_method": "api"}).json()
    assert c.put(f"/api/devices/{d['id']}/credential", json={"username": "ro", "secret": "S3cret-value"}).status_code == 204
    assert "S3cret" not in c.get(f"/api/devices/{d['id']}").text + c.get(f"/api/audit?group_id={world['a']}").text
    with system_session() as db:
        assert "S3cret" not in db.scalar(select(DeviceCredential.secret_enc))
    # Pointing the device somewhere else must not send the saved password there.
    body = {"name": "R1", "vendor": "mikrotik", "mgmt_address": "10.10.9.9", "access_method": "api"}
    assert c.put(f"/api/devices/{d['id']}", json=body).json()["has_credential"] is False


def test_password_reset_ends_sessions(login, world):
    root, e = login("root"), login("eng_a")
    uid = e.get("/api/auth/me").json()["id"]
    root.put(f"/api/users/{uid}", json={"username": "eng_a", "role": "engineer", "group_ids": [world["a"]], "password": "another-temp-pw"})
    assert e.get("/api/auth/me").status_code == 401
    assert PASSWORD
