"""Second factor, sessions, and secrets that can only be replaced. Codes are made with the published algorithm (RFC 6238), as a phone does."""
import json
import time

from fastapi.testclient import TestClient
from sqlalchemy import select, text

from app.auth import twofactor
from app.cli import reset_two_factor
from app.core.ratelimit import limiter
from app.database.session import system_session
from app.main import app
from app.models import AuditLog, User, UserSession

from .conftest import PASSWORD


def client(agent: str = "") -> TestClient:
    return TestClient(app, headers={"X-Requested-With": "uplinko", **({"User-Agent": agent} if agent else {})}, raise_server_exceptions=False)


def sign_in(c, name, code=None, password=PASSWORD):
    return c.post("/api/auth/login", json={"username": name, "password": password, **({"code": code} if code is not None else {})})


def fresh_code(key, ahead=0):
    """The next code that was not used yet; the clock is not turned, only the stored step is taken back."""
    with system_session() as db:
        db.execute(text("UPDATE users SET totp_step = 0"))
        db.commit()
    return twofactor.code_at(key, int(time.time()) // 30 + ahead)


def turn_on(c):
    key = c.post("/api/auth/two-factor/setup", json={"password": PASSWORD}).json()
    r = c.post("/api/auth/two-factor/enable", json={"password": PASSWORD, "code": fresh_code(key["key"])})
    assert r.status_code == 200, r.text
    return key["key"], r.json()["recovery_codes"]


def test_codes_are_those_of_the_standard():
    key = "GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ"   # RFC 6238, appendix B, last six digits
    for t, want in ((59, "287082"), (1111111109, "081804"), (1234567890, "005924"), (2000000000, "279037"), (20000000000, "353130")):
        assert twofactor.code_at(key, t // 30) == want


def test_sign_in_needs_the_code_and_a_code_works_once(login, world):
    c = login("eng_a")
    assert c.get("/api/auth/me").json()["two_factor"] is False
    assert c.post("/api/auth/two-factor/setup", json={"password": "wrong"}).status_code == 422
    s = c.post("/api/auth/two-factor/setup", json={"password": PASSWORD}).json()
    assert len(s["qr"]) == len(s["qr"][0]) and set("".join(s["qr"])) == {"0", "1"}
    assert sign_in(client(), "eng_a").status_code == 200                       # not on before the first right code
    assert c.post("/api/auth/two-factor/enable", json={"password": PASSWORD, "code": "000000"}).status_code == 422
    other = login("eng_a")
    key, codes = turn_on(c)
    assert len(set(codes)) == 10 and other.get("/api/auth/me").status_code == 401 and c.get("/api/auth/me").json()["two_factor"] is True   # others are signed out
    r = sign_in(client(), "eng_a")
    assert r.status_code == 401 and r.json()["detail"]["second_factor"] is True and "set-cookie" not in r.headers
    assert "second_factor" not in sign_in(client(), "eng_a", password="wrong-password-1").text   # said only to who knows the password
    code = fresh_code(key)
    assert sign_in(client(), "eng_a", code).status_code == 200
    assert sign_in(client(), "eng_a", code).status_code == 401                 # the same code again
    assert sign_in(client(), "eng_a", fresh_code(key, -5)).status_code == 401    # an old one
    limiter.clear("user:eng_a:testclient")
    assert sign_in(client(), "eng_a", codes[0].lower().replace("-", " ")).status_code == 200
    assert sign_in(client(), "eng_a", codes[0]).status_code == 401 and c.get("/api/auth/me").json()["recovery_codes_left"] == 9
    with system_session() as db:
        u = db.scalar(select(User).where(User.username == "eng_a"))
        stored = json.dumps([u.totp_enc, u.recovery]) + json.dumps([a.detail for a in db.scalars(select(AuditLog))], default=str)
    assert key not in stored and not any(x in stored for x in codes)


def test_guessing_is_stopped(login, world):
    c = login("eng_a")
    key, _ = turn_on(c)
    seen = {sign_in(client(), "eng_a", "123456").status_code for _ in range(12)}
    assert seen == {401, 429}
    assert sign_in(client(), "eng_a", fresh_code(key)).status_code == 429


def test_turning_off_and_new_codes_need_password_and_code(login, world):
    c = login("eng_a")
    key, codes = turn_on(c)
    assert c.post("/api/auth/two-factor/setup", json={"password": PASSWORD}).status_code == 409
    assert c.post("/api/auth/two-factor/disable", json={"password": PASSWORD, "code": "1"}).status_code == 422
    new = c.post("/api/auth/two-factor/recovery-codes", json={"password": PASSWORD, "code": fresh_code(key)}).json()["recovery_codes"]
    assert not set(new) & set(codes) and sign_in(client(), "eng_a", codes[1]).status_code == 401
    assert c.post("/api/auth/two-factor/disable", json={"password": PASSWORD, "code": new[0]}).status_code == 204
    assert sign_in(client(), "eng_a").status_code == 200


def test_lost_phone(login, world):
    c, root = login("eng_a"), login("root")
    turn_on(c)
    with system_session() as db:
        uid = db.scalar(select(User.id).where(User.username == "eng_a"))
    assert login("eng_b").post(f"/api/users/{uid}/two-factor/reset", json={"password": PASSWORD}).status_code == 403
    assert root.post(f"/api/users/{uid}/two-factor/reset", json={"password": "no"}).status_code == 422
    assert root.post(f"/api/users/{uid}/two-factor/reset", json={"password": PASSWORD}).status_code == 204
    assert c.get("/api/auth/me").status_code == 401 and sign_in(client(), "eng_a").status_code == 200
    turn_on(root)
    assert reset_two_factor("root") == 0 and sign_in(client(), "root").status_code == 200 and reset_two_factor("nobody") == 1


def test_the_administrator_can_require_it(login, world):
    root, a = login("root"), login("eng_a")
    now = {k: v for k, v in root.get("/api/system/settings").json().items() if k != "fixed"}
    assert now["require_two_factor"] == "off"
    assert root.put("/api/system/settings", json=now | {"require_two_factor": "all"}).status_code == 409   # not before it works for the administrator
    turn_on(root)
    assert root.put("/api/system/settings", json=now | {"require_two_factor": "admins"}).status_code == 200
    assert a.get("/api/groups").status_code == 200
    root.put("/api/system/settings", json=now | {"require_two_factor": "all"})
    del now["require_two_factor"]
    assert root.put("/api/system/settings", json=now).json()["require_two_factor"] == "all"                # an older program does not weaken it
    assert a.get("/api/groups").status_code == 403 and a.get("/api/auth/me").json()["must_set_two_factor"] is True
    turn_on(a)
    assert a.get("/api/groups").status_code == 200 and root.get("/api/groups").status_code == 200


def test_sessions_are_shown_and_ended(login, world):
    c, pc, b = client("UplinkoAgentClient/1.3.0"), client("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131.0 Safari/537.36 Edg/131.0"), login("eng_b")
    for x in (c, pc):
        assert sign_in(x, "eng_a").status_code == 200
    rows = c.get("/api/auth/sessions").json()
    assert [(r["program"], r["this_one"]) for r in rows] == [("Edge on Windows", False), ("Windows program 1.3.0", True)] and "token" not in json.dumps(rows)
    assert b.delete(f"/api/auth/sessions/{rows[0]['id']}").status_code == 404
    with system_session() as db:
        db.execute(text("UPDATE user_sessions SET last_seen_at = now() - interval '1 hour'"))
        db.commit()
    pc.get("/api/groups")
    assert next(r for r in c.get("/api/auth/sessions").json() if not r["this_one"])["last_seen_at"] > rows[0]["last_seen_at"]
    assert c.delete(f"/api/auth/sessions/{rows[0]['id']}").status_code == 204 and pc.get("/api/auth/me").status_code == 401 and c.get("/api/auth/me").status_code == 200
    sign_in(pc, "eng_a")
    assert c.post("/api/auth/sessions/end-others").status_code == 204 and pc.get("/api/auth/me").status_code == 401 and len(c.get("/api/auth/sessions").json()) == 1
    with system_session() as db:
        assert len(list(db.scalars(select(UserSession)))) == 2   # eng_a once, eng_b
