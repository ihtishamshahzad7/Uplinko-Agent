"""Two-factor sign-in, sessions and replace-only secrets in the real program against the real server.
The codes are made here with the published algorithm (RFC 6238), in place of a phone. Nothing else is simulated."""
import base64
import hashlib
import hmac
import struct
import time

import pytest
from test_acceptance import sql
from test_app import URL, WORK, App, Server, http

PW = "correct-horse-battery"


def code(key):
    """Waits for the next code if this one was used already."""
    step = int(time.time()) // 30
    while step <= code.last:
        time.sleep(1)
        step = int(time.time()) // 30
    code.last = step
    h = hmac.new(base64.b32decode(key), struct.pack(">Q", step), hashlib.sha1).digest()
    o = h[-1] & 15
    return f"{(struct.unpack('>I', h[o:o + 4])[0] & 0x7FFFFFFF) % 1_000_000:06d}"


code.last = 0


@pytest.fixture(scope="module")
def app():
    (WORK / "evidence.txt").unlink(missing_ok=True)
    s, a = Server(), App()
    s.start("--empty")
    http("root", "POST", "/groups", {"name": "Core Network"})
    a.open()
    a.sees("Connect to your server")
    a.fill("Server address", URL)
    a.click("Test connection")
    a.sees("Is this your server?")
    a.find("//label[contains(.,'I compared the fingerprint')]/input").click()
    a.click("Trust this certificate")
    a.sees("Sign in with the account")
    yield a
    a.close()
    s.stop()


def password(a):
    a.fill("Username", "root")
    a.fill("Password", PW)
    a.click("Sign in")


def test_two_factor(app):
    password(app)
    app.nav("Settings")
    app.click("Password, two-factor sign-in and sessions")
    app.sees("Windows program 1.5.0")
    app.sees("Unknown program")                      # the second session of these tests
    app.click("Turn on")
    app.fill("Your password", PW)
    app.click("Continue")
    app.find("//*[name()='svg' and @role='img']")
    app.click("Type the key instead")
    key = app.find("//details//p[contains(@class,'font-mono')]").text.replace(" ", "")
    app.shot("security-1-setup")
    app.fill("Code from the app", code(key))
    app.click("Turn on")
    app.sees("They are shown only now")
    codes = [e.text for e in app.d.find_elements("xpath", "//ul[@aria-label='Recovery codes']/li")]
    assert len(codes) == 10
    app.find("//label[contains(.,'I have kept the codes')]/input").click()
    app.click("Done")
    app.until(lambda: "Unknown program" not in app.text() and "New recovery codes" in app.text(), "the other session to be gone")
    app.shot("security-2-on")
    d = sql("SELECT username, totp_on, json_array_length(recovery) AS codes_left, left(totp_enc, 6) AS key_encrypted FROM users WHERE username='root'")
    assert key not in d and "gAAAAA" in d

    app.click("Sign out")
    app.sees("Sign in with the account")
    password(app)
    app.field("Code")
    app.fill("Code", "000000")
    app.click("Sign in")
    app.sees("The code is wrong")
    app.shot("security-3-code")
    app.fill("Code", code(key))
    app.click("Sign in")
    app.field("Instruction")
    app.click("Sign out")
    password(app)
    app.fill("Code", codes[3])
    app.click("Sign in")
    app.field("Instruction")
    d = sql("SELECT action, username, detail->>'second_factor' AS second_factor FROM audit_logs WHERE action IN ('login','two_factor_on','second_factor_failed') ORDER BY id")
    assert "recovery" in d and "second_factor_failed" in d


def test_secret_is_replaced_and_never_shown(app):
    app.nav("Documents", "Secrets")
    app.click("Store secret")
    app.fill("Name", "ISP portal")
    app.fill("Secret", "First-Secret-11x")
    app.click("Save")
    app.sees("ISP portal")
    assert not app.d.find_elements("xpath", "//button[normalize-space(.)='View']")
    before = sql("SELECT md5(secret_enc) FROM secrets")
    app.click("Replace")
    app.fill("New secret", "Second-Secret-22x")
    app.shot("security-4-replace")
    app.find("//dialog[@open]//button[@type='submit']").click()
    app.until(lambda: sql("SELECT md5(secret_enc) FROM secrets") != before, "the new secret")
    app.gone("The stored one is overwritten")
    assert "Secret-11x" not in app.text() and "Secret-22x" not in app.text()
