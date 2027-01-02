"""End-to-end tests: the real program (Tauri window, Rust core) against the real server from serve.py. Runs on Linux with WebKitGTK, because the
Windows WebView2 cannot run here. Order matters: each test continues where the previous one ended.

Run with e2e/run.sh. Devices, AI model and speech are SIMULATED (see serve.py)."""
import json
import os
import re
import signal
import ssl
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

import pytest
from selenium import webdriver
from selenium.webdriver.common.by import By
from selenium.webdriver.common.keys import Keys
from selenium.webdriver.common.options import ArgOptions
from selenium.webdriver.remote.file_detector import UselessFileDetector
from selenium.webdriver.support.ui import Select

HERE, WORK, PORT = Path(__file__).parent, Path(os.environ["E2E_WORK"]), 8443
APP = Path(os.environ.get("E2E_APP", HERE.parent / "src-tauri/target/debug/uplinko-agent-client"))
URL, PINS = f"https://localhost:{PORT}", WORK / "fingerprint"
CONFIG = Path(os.environ["XDG_CONFIG_HOME"]) / "com.dadadevourer.uplinko-agent-client"
sys.path.insert(0, str(HERE))


def http(user, method, path, body=None):
    """A second person who works on the same server with another client."""
    ctx = ssl._create_unverified_context()
    op = urllib.request.build_opener(urllib.request.HTTPSHandler(context=ctx), urllib.request.HTTPCookieProcessor())
    pw = {"root": "correct-horse-battery", "fiber": "Fiber-password-1"}[user]

    def go(m, p, b):
        r = urllib.request.Request(f"{URL}/api{p}", method=m, data=None if b is None else json.dumps(b).encode(), headers={"Content-Type": "application/json", "X-Requested-With": "uplinko"})
        with op.open(r, timeout=20) as a:
            t = a.read()
            return json.loads(t) if t else None
    if user not in SESSIONS:
        SESSIONS[user] = go
        go("POST", "/auth/login", {"username": user, "password": pw})
    return SESSIONS[user](method, path, body)


SESSIONS: dict = {}


class Server:
    proc = None

    def start(self, *a):
        self.proc = subprocess.Popen([os.environ["E2E_PYTHON"], str(HERE / "serve.py"), str(PORT), str(WORK), *a], stdout=(WORK / "serve.log").open("a"), stderr=subprocess.STDOUT)
        for _ in range(120):
            try:
                urllib.request.urlopen(f"{URL}/api/health", context=ssl._create_unverified_context(), timeout=1).read()
                return
            except OSError:
                time.sleep(0.5)
        raise RuntimeError((WORK / "serve.log").read_text()[-3000:])

    def stop(self):
        self.proc.send_signal(signal.SIGKILL)
        self.proc.wait()


class App:
    d = None

    def open(self):
        o = ArgOptions()
        o.set_capability("browserName", "wry")
        o.set_capability("tauri:options", {"application": str(APP)})
        self.d = webdriver.Remote("http://127.0.0.1:4444", options=o)
        self.d.file_detector = UselessFileDetector()
        self.d.set_window_size(1360, 900)

    def close(self):
        self.d.quit()
        time.sleep(1)

    def until(self, f, what, seconds=20):
        end = time.time() + seconds
        while time.time() < end:
            try:
                if r := f():
                    return r
            except Exception:  # the page is being redrawn
                pass
            time.sleep(0.15)
        self.shot("failed")
        raise AssertionError(f"{what} did not appear. Page:\n{self.text()[:2500]}")

    def text(self):
        return self.d.execute_script("return document.body.innerText")

    def sees(self, t, seconds=20):
        self.until(lambda: t in self.text(), repr(t), seconds)

    def gone(self, t, seconds=20):
        self.until(lambda: t not in self.text(), f"absence of {t!r}", seconds)

    def find(self, xpath, seconds=20):
        return self.until(lambda: next((e for e in self.d.find_elements(By.XPATH, xpath) if e.is_displayed()), None), xpath, seconds)

    def click(self, name, seconds=20):
        x = f"//*[self::button or self::a or self::summary][normalize-space(.)={json.dumps(name)} or starts-with(normalize-space(.),{json.dumps(name)})]"

        def go():
            for e in self.d.find_elements(By.XPATH, f"//dialog[@open]{x}") or self.d.find_elements(By.XPATH, x):
                if e.is_displayed() and e.is_enabled():
                    self.d.execute_script("arguments[0].scrollIntoView({block:'center'})", e)
                    e.click()
                    return True
        self.until(go, f"button {name!r}", seconds)

    def field(self, label):
        return self.find(f"//*[@aria-label={json.dumps(label)}] | //*[@id=//label[normalize-space(.)={json.dumps(label)}]/@for]")

    def fill(self, label, value):
        e = self.field(label)
        e.send_keys(Keys.CONTROL, "a")
        e.send_keys(Keys.DELETE)
        e.send_keys(value)

    def files(self, label, *paths):
        self.until(lambda: self.d.find_element(By.XPATH, f"//input[@aria-label={json.dumps(label)}]"), label).send_keys("\n".join(map(str, paths)))

    def nav(self, name, tab=None):
        self.until(lambda: self.d.find_element(By.XPATH, f"//nav[@aria-label='Main']//a[starts-with(normalize-space(.),{json.dumps(name)})]").click() or True, name)
        if tab:
            self.until(lambda: self.d.find_element(By.XPATH, f"//main/nav//a[normalize-space(.)={json.dumps(tab)}]").click() or True, tab)

    def shot(self, name):
        self.d.save_screenshot(str(WORK / f"{name}.png"))


@pytest.fixture(scope="module")
def server():
    s = Server()
    s.start()
    yield s
    s.stop()


@pytest.fixture(scope="module")
def app(server):
    a = App()
    a.open()
    yield a
    a.close()


def sign_in(app, user="fiber", pw="Fiber-password-1"):
    app.fill("Username", user)
    app.fill("Password", pw)
    app.click("Sign in")


def test_01_server_connection_and_certificate(app):
    app.sees("Connect to your server")
    app.fill("Server address", "http://localhost:8443")
    app.click("Test connection")
    app.sees("Only https:// addresses are accepted")
    app.fill("Server address", "https://localhost:9")
    app.click("Test connection")
    app.sees("cannot be reached")
    app.fill("Server address", URL)
    app.click("Test connection")
    app.sees("Is this your server?")
    shown = app.field("Certificate fingerprint").text.replace("\n", "")
    assert shown == PINS.read_text()  # the user can really compare it
    b = app.find("//button[contains(.,'Trust this certificate')]")
    assert not b.is_enabled()
    app.shot("connect")
    app.find("//label[contains(.,'I compared the fingerprint')]/input").click()
    b.click()
    app.sees("Sign in with the account")


def test_02_invalid_login(app):
    sign_in(app, pw="wrong-password")
    app.sees("Wrong username or password")


def test_03_successful_login_and_dashboard(app):
    sign_in(app)
    app.field("Instruction")  # the agent is the first screen
    app.nav("Dashboard")
    app.sees("Monitoring is not running on the server")  # true here: the tests start the API without the monitoring service
    app.sees("Fiber Zone Ltd")
    app.sees("Needs attention")
    app.until(lambda: re.search(r"Devices\s+1[0-9]\s+4 online, 0 offline, \d+ not known", app.text()), "device counts")
    app.sees("Synchronised")
    app.sees("Fibre cut near Daska")
    t = app.text()
    assert re.search(r"Active interfaces\s+8\s+of 8 that were read", t), t
    assert "Not available" not in t
    for n in ("Agent", "Dashboard", "Network sites", "Devices", "Interfaces", "WireGuard", "Topology", "Backup intelligence", "Teach", "Monitoring", "Alerts", "Documents", "Settings"):
        assert app.find(f"//nav[@aria-label='Main']//a[starts-with(normalize-space(.),'{n}')]")
    app.shot("dashboard")


def test_04_tenant_isolation(app):
    for section, tab in (("Network sites", "Sites"), ("Devices", None), ("Topology", None), ("Interfaces", None)):
        app.nav(section, tab)
        time.sleep(1)
        assert "HIDDEN" not in app.text()
    # Even a request that names the other account's network gets nothing.
    r = app.d.execute_async_script("const d=arguments[0]; window.__TAURI_INTERNALS__.invoke('api',{method:'GET',path:'/devices?group_id=2',body:null,key:null,seen:null}).then(d)")
    assert r["status"] == 404
    for bad in ("//evil.example/", "/../../x", "https://evil.example"):
        r = app.d.execute_async_script("const d=arguments[1]; window.__TAURI_INTERNALS__.invoke('api',{method:'GET',path:arguments[0],body:null,key:null,seen:null}).then(d)", bad)
        assert r["status"] == 0 and r["data"]["kind"] == "refused"


def test_05_the_page_itself_has_no_network_and_no_token(app):
    r = app.d.execute_async_script("const d=arguments[1]; fetch(arguments[0]).then(()=>d('open'),()=>d('blocked'))", f"{URL}/api/health")
    assert r == "blocked"
    st = app.d.execute_async_script("const d=arguments[0]; window.__TAURI_INTERNALS__.invoke('status').then(d)")
    assert st["signed_in"] and st["stored"] and "token" not in json.dumps(st)
    assert app.d.execute_script("return document.cookie") == ""
    for p in CONFIG.rglob("*"):
        if p.is_file():
            assert "Fiber-password" not in p.read_text(errors="replace") and "uplinko_session" not in p.read_text(errors="replace"), p
    assert json.loads((CONFIG / "connection.json").read_text()) == {"url": URL, "pin": PINS.read_text()}


def test_06_session_restoration_after_a_restart(app):
    app.close()
    app.open()
    app.nav("Dashboard")  # no new sign-in
    app.sees("Needs attention")
    app.nav("Settings")
    app.sees("In the Windows Credential Manager")
    app.click("Test connection")
    app.sees("Its certificate is the one you confirmed")
    app.shot("settings")


def test_07_network_information_submission(app):
    app.nav("Network sites", "Sites")
    app.click("Add location")
    app.fill("Name", "Sialkot Office")
    app.click("Save")
    app.sees("Sialkot Office")
    assert "Sialkot Office" in [x["name"] for x in http("fiber", "GET", "/locations?group_id=1")]


def test_08_wireguard_configuration_and_secret_redaction(app):
    key = "yAnz5TF+lXXJte14tji3zlMNq+hd2rYUIgJBgB3fBmk="
    pub = "xTIBA5rboUvnH4htodjb6e697QjLERt1NAB4mZqp8Dg="
    f = WORK / "daska.conf"
    f.write_text(f"[Interface]\nPrivateKey = {key}\nAddress = 10.99.0.1/24\nListenPort = 51820\n\n[Peer]\nPublicKey = {pub}\nAllowedIPs = 10.10.5.0/24\nEndpoint = 203.0.113.9:51820\n")
    app.nav("WireGuard")
    app.files("WireGuard configuration", f)
    app.sees("1 secret key was thrown away and not sent")
    assert key not in app.d.page_source
    app.click("Use as a site")
    app.click("Save")
    app.sees("10.99.0.1/24")
    # A device export: the key and the passwords are taken out before the text leaves the computer.
    c = WORK / "ccr.rsc"
    c.write_text(f'/interface wireguard\nadd name=wg1 private-key="{key}"\n/interface vlan\nadd interface=ether1 name=vlan77 vlan-id=77\n/ip address\nadd address=10.77.0.1/24 interface=vlan77\n/ppp secret\nadd name=u password=Hunter2222\n/system identity\nset name=GRT-CCR\n')
    app.nav("Network sites", "Add information")
    app.files("Files", c)
    app.sees("2 passwords, keys or communities were taken out")
    v = app.field("Your description").get_attribute("value")
    assert key not in v and "Hunter2222" not in v and "vlan77" in v
    app.click("Read it into records")
    app.sees("read by fixed rules and not by the AI")
    app.fill("Site", "Gujrat")
    app.shot("review-config")
    app.click("Save 2 selected")
    app.sees("saved on the server")
    d = next(x for x in http("fiber", "GET", "/devices?group_id=1") if x["name"] == "GRT-CCR")
    assert d["access_method"] == "none" and not d["polling_enabled"]
    assert any(i["name"] == "vlan77" and i["addresses"] == ["10.77.0.1/24"] for i in http("fiber", "GET", "/interfaces?group_id=1"))


def test_09_document_upload_and_duplicate_protection(app):
    (WORK / "plan.txt").write_text("Rack B4 holds the Daska switch")
    (WORK / "copy.txt").write_text("Rack B4 holds the Daska switch")
    (WORK / "secret.txt").write_text("PrivateKey = " + "A" * 43 + "=")
    app.nav("Documents")
    app.files("Documents", WORK / "plan.txt")
    app.until(lambda: "Stored" in app.text(), "stored upload")
    app.files("Documents", WORK / "copy.txt", WORK / "secret.txt")
    app.sees("The same file is already stored as plan.txt")
    app.sees("contains a private key, so it was not sent")
    assert [x["filename"] for x in http("fiber", "GET", "/documents?group_id=1")] == ["plan.txt"]
    app.shot("documents")


def test_10_pdf_becomes_reviewed_records_with_clarification(app):
    sys.path.insert(0, str(HERE.parents[2] / "server"))
    (WORK / "gujrat.pdf").write_bytes(Path(os.environ["E2E_PDF"]).read_bytes())
    app.nav("Network sites", "Add information")
    app.files("Files", WORK / "gujrat.pdf")
    app.sees("gujrat.pdf is stored under Documents")
    app.until(lambda: "GRT-R1" in app.field("Your description").get_attribute("value"), "text of the PDF")
    app.click("Read it into records")
    app.sees("Which device does Noor Traders connect to?", 30)
    t = app.text()
    assert "Inferred" in t and "You provided it" in t  # Sialkot is not in the file, Gujrat is
    boxes = {b.get_attribute("aria-label"): b.is_selected() for b in app.d.find_elements(By.XPATH, "//input[@type='checkbox'][starts-with(@aria-label,'Save ')]")}
    assert boxes["Save Sialkot"] is False and boxes["Save GRT-R1"] is True
    app.shot("review-ai")
    app.fill("Which device does Noor Traders connect to?", "GRT-R1 port ether2, then SW-9 port 3, VLAN 510")
    app.click("Use my answers")
    app.gone("Which device does Noor Traders connect to?", 30)
    app.until(lambda: next(b for b in app.d.find_elements(By.XPATH, "//button") if re.match(r"Save \d+ selected", b.text)).click() or True, "save button")
    app.sees("saved on the server")
    app.click("Continue")
    app.sees("Customer paths in the text")
    app.click("Prepare this path")
    app.sees("Customer or branch", 30)
    app.sees("Which device is 'SW-9'?")  # S9 exists, so the program asks instead of guessing
    app.click("It is a new device")
    app.gone("Which device is 'SW-9'?")
    app.click("Save transmission")
    app.click("Save as incomplete")
    app.until(lambda: "Noor Traders" in [x["client"] for x in http("fiber", "GET", "/transmissions?group_id=1")], "saved path")


def test_11_voice_workflow(app):
    (WORK / "talk.webm").write_bytes(b"\x1aE\xdf\xa3 not real audio")
    app.nav("Teach", "Teach from text and files")
    app.files("Recording", WORK / "talk.webm")
    app.until(lambda: "Gujrat site has router GRT-R1" in app.field("Your description").get_attribute("value"), "recognised text")  # SIMULATED speech model
    (WORK / "secret.webm").write_bytes(b"\x1aE\xdf\xa3 SECRET not real audio")
    app.files("Recording", WORK / "secret.webm")
    app.sees("You seem to have spoken a password or key")
    assert "canary" not in app.field("Your description").get_attribute("value")


def test_12_agent_questions_and_notes(app):
    app.nav("Agent")

    def tell(words, wanted):
        app.fill("Instruction", words)
        app.click("Send")
        app.sees(wanted, 40)
    tell("What is the primary path of Azam Fiber?", "Primary path: MikroTik-1 ether1 → SW-1 ether5, VLAN 100")  # from the records, without the model
    tell("Remember that the spare router is in rack B4", "Only you can read it in the program")
    assert [n["body"] for n in http("fiber", "GET", "/notes?group_id=1")] == ["the spare router is in rack B4"]
    tell("Remember that the password is Canary11x", "not what it belongs to")
    assert "Canary11x" not in app.text() and len(http("fiber", "GET", "/notes?group_id=1")) == 1
    tell("Where is the spare router?", "(note, ")
    tell("Who repairs the generator?", "I have nothing stored about this, and I do not guess")  # SIMULATED model, which looked nothing up but answered
    app.shot("agent-notes")
    app.nav("Settings")
    app.nav("Agent")
    app.sees("What is the primary path of Azam Fiber?")
    log = (WORK / "ai.log").read_text()
    assert "Hunter2222" not in log and "yAnz5TF" not in log and "Canary11x" not in log  # nothing secret ever reached the model


def test_13_topology(app):
    app.nav("Topology")
    app.sees("MikroTik-1")
    app.find("//label[contains(.,'Show WireGuard sites')]/input").click()
    app.sees("(WireGuard)")
    Select(app.field("Paths")).select_by_visible_text("Used by backup paths")
    app.gone("Tariq")
    Select(app.field("Paths")).select_by_visible_text("All links")
    app.fill("Find a device", "SW-1")
    app.until(lambda: app.d.find_element(By.XPATH, "//strong[normalize-space(.)='SW-1']").click() or True, "node")
    app.sees("Open SW-1")
    app.shot("topology")


def test_14_backup_path_analysis(app):
    app.nav("Backup intelligence")
    app.sees("No known backup path")
    for client, label, more in (("Azam Fiber", "Verified available backup", "MikroTik-2"), ("Tariq Mills", "Suggested alternative requiring validation", "It is not a working backup until someone has checked"),
                                ("Lonely Farm", "No known backup path", "No backup is recorded"), ("Noor Traders", "No known backup path", "Missing information")):
        app.until(lambda c=client: app.find(f"//button[span[normalize-space(.)='{c}']]").click() or True, client)
        app.until(lambda c=client: app.find("//main//section/h2/a").text == c, client)
        panel = app.d.execute_script("return arguments[0].innerText", app.find("//main//section[h2/a]"))
        assert label in panel, (client, panel)
        app.sees(more)
        app.shot(f"backup-{client.split()[0].lower()}")


def test_15_monitoring_shows_real_state_and_missing_values(app):
    app.nav("Monitoring")
    app.sees("Management access")
    app.nav("Interfaces")
    app.sees("ether5")
    app.sees("not measured")  # vlan77 was entered by hand
    app.sees("Entered by hand")
    app.shot("interfaces")


def test_16_conflict_is_shown_and_nothing_is_overwritten(app):
    app.nav("Network sites", "Sites")
    app.sees("Sialkot Office")
    app.until(lambda: app.d.find_element(By.XPATH, "//tr[contains(.,'Sialkot Office')]//button[.='Edit']").click() or True, "edit")
    lid = next(x["id"] for x in http("fiber", "GET", "/locations?group_id=1") if x["name"] == "Sialkot Office")
    http("root", "PUT", f"/locations/{lid}", {"name": "Sialkot HQ"})
    app.fill("Name", "Sialkot Branch")
    app.click("Save")
    app.sees("Someone else changed this record")
    app.sees("Sialkot HQ")
    app.shot("conflict")
    app.click("Load the current version")
    app.sees("Your change was not saved")
    assert "Sialkot HQ" in [x["name"] for x in http("fiber", "GET", "/locations?group_id=1")]
    app.click("Cancel")
    app.sees("Sialkot HQ")
    app.until(lambda: app.d.find_element(By.XPATH, "//tr[contains(.,'Sialkot HQ')]//button[.='Edit']").click() or True, "edit")
    app.fill("Name", "Sialkot Main")
    app.click("Save")
    app.sees("Sialkot Main")


def test_17_changes_of_others_arrive_by_themselves(app):
    app.nav("Network sites", "Sites")
    http("root", "POST", "/locations?group_id=1", {"name": "Narowal"})
    app.sees("Narowal", 25)


def test_18_offline_pending_upload_reconnect_and_recovery(app, server):
    server.stop()
    app.nav("Documents")
    (WORK / "offline.txt").write_text("written while the server was away")
    app.files("Documents", WORK / "offline.txt")
    app.sees("No connection to the server", 40)
    app.sees("It is sent when the connection is back")
    assert "plan.txt" in app.text()  # the last known data stays visible
    app.nav("Settings")
    app.sees("Failed, trying again", 40)
    app.shot("offline")
    server.start("--keep")
    SESSIONS.clear()
    app.gone("No connection to the server", 70)
    app.nav("Documents")
    app.until(lambda: [x["filename"] for x in http("fiber", "GET", "/documents?group_id=1")].count("offline.txt") == 1, "recovered upload", 40)
    app.sees("offline.txt")


def test_19_password_change_and_download(app):
    app.nav("Settings")
    app.click("Password, two-factor sign-in and sessions")
    app.click("Change password")
    app.fill("Current password", "Fiber-password-1")
    app.fill("New password", "Fiber-password-2")
    app.fill("New password again", "Fiber-password-2")
    app.find("//button[@type='submit']").click()
    app.sees("Synchronisation")
    app.nav("Documents")
    app.until(lambda: app.d.find_element(By.XPATH, "//tr[contains(.,'plan.txt')]//button[.='Save a copy']").click() or True, "save a copy")
    app.sees("Saved as ")
    assert (Path(os.environ["UPLINKO_TEST_DOWNLOADS"]) / "plan.txt").read_text() == "Rack B4 holds the Daska switch"


def test_20_session_expiry(app):
    subprocess.run(["psql", "-qh", "127.0.0.1", "-U", "uplinko_owner", os.environ["TEST_DB_NAME"], "-c", "update user_sessions set expires_at = now() - interval '1 minute' where user_id = (select id from users where username='fiber')"],
                   check=True, env={**os.environ, "PGPASSWORD": "o"})
    app.sees("Your session has ended", 40)
    app.shot("expired")
    sign_in(app, pw="Fiber-password-2")
    app.sees("Fiber Zone Ltd")


def test_21_suspended_account(app):
    tid = json.loads((WORK / "accounts.json").read_text())["fiber"]
    http("root", "POST", f"/tenants/{tid}/status", {"status": "suspended", "reason": "Unpaid invoice"})
    app.sees("Your session has ended", 40)
    sign_in(app, pw="Fiber-password-2")
    app.sees("This account is suspended. Reason: Unpaid invoice.")
    http("root", "POST", f"/tenants/{tid}/status", {"status": "active"})
    sign_in(app, pw="Fiber-password-2")
    app.sees("offline.txt")  # the same page as before, with everything still there


def test_22_a_changed_certificate_is_refused(app, server):
    old = PINS.read_text()
    app.close()
    server.stop()
    subprocess.run([os.environ["E2E_PYTHON"], "-c", f"import sys; sys.argv=['x','1',{str(WORK)!r}]; sys.path.insert(0,{str(HERE)!r}); import serve; serve.certificate()"], check=True)
    server.start("--keep")
    assert PINS.read_text() != old
    app.open()
    app.sees("The certificate has changed")
    app.sees("Nothing was sent")
    app.shot("certificate-changed")
    app.click("Check the new certificate")
    app.click("Test connection")
    app.sees(PINS.read_text()[:20])
    app.find("//label[contains(.,'I compared the fingerprint')]/input").click()
    app.click("Trust this certificate and connect")
    app.nav("Dashboard")
    app.sees("Needs attention")  # same server address, so the session continues


def test_23_sign_out_leaves_nothing_behind(app):
    app.close()
    subprocess.run([str(APP), "--forget-session"], check=True, timeout=20)  # what the uninstaller does
    app.open()
    app.sees("Sign in with the account")
    sign_in(app, pw="Fiber-password-2")
    app.nav("Dashboard")
    app.sees("Needs attention")
    app.click("Sign out")
    app.sees("Sign in with the account")
    app.close()
    app.open()
    app.sees("Sign in with the account")
    log = (CONFIG / "client.log").read_text()
    assert "/devices" in log and "password" not in log.replace("/auth/password", "") and "group_id" not in log
