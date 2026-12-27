"""Additions for the desktop client. Devices and the AI model are SIMULATED (tests/mocks.py)."""
import io
import json
import threading
import uuid
import zipfile

import pytest
from sqlalchemy import func, select

from app.core.config import get_settings
from app.database.session import system_session
from app.models import Document, Location, NetworkDevice, Note, RequestKey, TransmissionPath, User
from app.services import configfile, textract

from .conftest import draft
from .mocks import MockOllama
from .test_tenants import account

ROS = r'''# 2026-12-01 by RouterOS 7.16
/interface bridge
add comment="Core bridge" name=bridge1
/interface vlan
add interface=ether1 name=vlan100-azam vlan-id=100
/interface wireguard
add listen-port=13231 name=wg1 private-key="AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA="
/interface ethernet
set [ find default-name=ether1 ] comment="To OLT" name=ether1-olt
/ip address
add address=10.20.0.1/24 interface=vlan100-azam network=10.20.0.0
add address=192.0.2.2/30 comment=uplink \
    interface=ether1-olt
/ppp secret
add name=user1 password=SuperSecret9
/snmp community
set [ find default=yes ] name=hidden-community
/system identity
set name="WZD CCR 1"
'''
IOS = """hostname SW-CORE
enable secret 5 $1$abcd$hash
vlan 100
 name AZAM
vlan 200,300-302
!
interface GigabitEthernet1/0/1
 description Uplink to CCR
 switchport trunk allowed vlan 100,200
interface GigabitEthernet1/0/10
 switchport access vlan 100
interface Vlan100
 ip address 10.20.0.2 255.255.255.0
snmp-server community verysecret RO
"""
VRP = """sysname OLT-EDGE
vlan batch 10 20 to 22
interface GigabitEthernet0/0/1
 port trunk allow-pass vlan 10 20 to 21
interface Vlanif10
 ip address 10.1.10.1 24
"""


def pdf(text: str) -> bytes:
    stream = b"BT /F1 12 Tf 40 700 Td (" + text.encode() + b") Tj ET"
    objs = [b"<</Type/Catalog/Pages 2 0 R>>", b"<</Type/Pages/Kids[3 0 R]/Count 1>>",
            b"<</Type/Page/Parent 2 0 R/MediaBox[0 0 600 800]/Contents 4 0 R/Resources<</Font<</F1 5 0 R>>>>>>",
            b"<</Length %d>>stream\n%s\nendstream" % (len(stream), stream), b"<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>"]
    out, at = b"%PDF-1.4\n", []
    for i, o in enumerate(objs, 1):
        at.append(len(out))
        out += b"%d 0 obj%s endobj\n" % (i, o)
    x = len(out)
    return out + b"xref\n0 6\n0000000000 65535 f \n" + b"".join(b"%010d 00000 n \n" % a for a in at) + b"trailer<</Size 6/Root 1 0 R>>\nstartxref\n%d\n%%%%EOF" % x


def docx(*lines: str) -> bytes:
    w = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        z.writestr("word/document.xml", f"<w:document {w}><w:body>" + "".join(f"<w:p><w:r><w:t>{x}</w:t></w:r></w:p>" for x in lines) + "</w:body></w:document>")
    return b.getvalue()


@pytest.fixture
def c(login, world):
    return account(login("root"), "Fiber Zone Ltd", "fiberzone")


@pytest.fixture
def ai(monkeypatch):
    def go(*answers):
        m = MockOllama(*({"content": json.dumps(a)} for a in answers))
        monkeypatch.setattr(get_settings(), "ollama_url", m.url)
        return m
    return go


# ---------------------------------------------------------------- duplicate protection
def test_repeated_request_is_done_once(c):
    url, h = f"/api/notes?group_id={c.gid}", {"Idempotency-Key": str(uuid.uuid4())}
    a, b = (c.post(url, json={"title": "Once"}, headers=h) for _ in range(2))
    assert a.status_code == b.status_code == 201 and a.json() == b.json()
    assert b.headers["idempotency-replayed"] == "true" and "idempotency-replayed" not in a.headers
    assert len(c.get(url).json()) == 1
    assert c.post(url, json={"title": "Other"}, headers=h).status_code == 422  # the key belongs to the first content
    assert c.post(url, json={"title": "Once"}, headers={"Idempotency-Key": "short"}).status_code == 422
    c.post(url, json={"title": "Once"})  # without a key nothing changes
    assert len(c.get(url).json()) == 2


def test_refused_request_can_be_repeated_and_uploads_survive_a_new_boundary(c):
    h = {"Idempotency-Key": str(uuid.uuid4())}
    assert c.post(f"/api/clients?group_id={c.gid}", json={"name": "X", "location_id": 999}, headers=h).status_code == 404
    with system_session() as db:
        assert db.scalar(select(func.count()).select_from(RequestKey)) == 0
    up = [c.post(f"/api/documents?group_id={c.gid}", files={"file": ("a.txt", b"hello")}, headers=h) for _ in range(2)]
    assert [r.status_code for r in up] == [201, 201] and up[0].json() == up[1].json()
    with system_session() as db:
        assert db.scalar(select(func.count()).select_from(Document)) == 1


def test_simultaneous_repeats_create_one_record(c):
    h, out = {"Idempotency-Key": str(uuid.uuid4())}, []
    ts = [threading.Thread(target=lambda: out.append(c.post(f"/api/notes?group_id={c.gid}", json={"title": "Race"}, headers=h).status_code)) for _ in range(6)]
    [t.start() for t in ts], [t.join() for t in ts]
    assert set(out) <= {201, 409} and 201 in out
    with system_session() as db:
        assert db.scalar(select(func.count()).select_from(Note).where(Note.title == "Race")) == 1


def test_request_keys_do_not_cross_accounts_or_outlive_access(c, login, world):
    other = account(login("root"), "Second Ltd", "second")
    h = {"Idempotency-Key": str(uuid.uuid4())}
    c.post(f"/api/notes?group_id={c.gid}", json={"title": "Mine"}, headers=h)
    assert other.post(f"/api/notes?group_id={c.gid}", json={"title": "Mine"}, headers=h).status_code == 404
    with system_session() as db:
        db.scalar(select(User).where(User.username == "fiberzone")).is_active = False
        db.commit()
    assert c.post(f"/api/notes?group_id={c.gid}", json={"title": "Mine"}, headers=h).status_code == 401  # no replay for a disabled user


def test_revealed_secrets_are_never_stored(c):
    from .conftest import PASSWORD  # noqa: F401
    s = c.post(f"/api/secrets?group_id={c.gid}", json={"name": "s", "secret": "top-secret-value"}, headers={"Idempotency-Key": str(uuid.uuid4())}).json()
    c.post(f"/api/secrets/{s['id']}/view", json={"password": "x"}, headers={"Idempotency-Key": str(uuid.uuid4())})
    with system_session() as db:
        kept = list(db.scalars(select(RequestKey)))
        assert len(kept) == 1 and "top-secret-value" not in json.dumps(kept[0].response)


def test_same_file_is_refused_when_asked(c):
    url = f"/api/documents?group_id={c.gid}"
    first = c.post(url, files={"file": ("plan.txt", b"same")}, data={"refuse_duplicate": "true"}).json()
    r = c.post(url, files={"file": ("copy.txt", b"same")}, data={"refuse_duplicate": "true"})
    assert r.status_code == 409 and r.json()["detail"]["duplicate_of"] == first["id"] and "plan.txt" in r.json()["detail"]["message"]
    assert c.post(url, files={"file": ("copy.txt", b"same")}).status_code == 201


# ---------------------------------------------------------------- conflicts and sync
def test_second_editor_does_not_overwrite_the_first(login, world):
    a, root = login("eng_a"), login("root")
    url = f"/api/locations?group_id={world['a']}"
    lid = a.post(url, json={"name": "Wazirabad"}).json()["id"]
    seen = {"X-Uplinko-Seen": str(a.get(f"/api/sync?group_id={world['a']}").json()["position"])}
    assert root.put(f"/api/locations/{lid}", json={"name": "Wazirabad City"}).status_code == 200
    r = a.put(f"/api/locations/{lid}", json={"name": "WZD"}, headers=seen)
    d = r.json()["detail"]
    assert r.status_code == 409 and d["conflict"]["by"] == "root" and d["conflict"]["changes"]["name"] == {"old": "Wazirabad", "new": "Wazirabad City"}
    assert a.delete(f"/api/locations/{lid}", headers=seen).status_code == 409
    assert a.get(url).json()[0]["name"] == "Wazirabad City"
    assert a.put(f"/api/locations/{lid}", json={"name": "WZD"}, headers={"X-Uplinko-Seen": str(d["conflict"]["seen"])}).status_code == 200  # decided after seeing it
    assert a.put(f"/api/locations/{lid}", json={"name": "W"}).status_code == 200  # clients that do not send a position work as before


def test_conflict_on_a_transmission_and_a_device(login, world):
    a, root, g = login("eng_a"), login("root"), world["a"]
    a.post(f"/api/transmissions?group_id={g}", json=draft())
    dev = a.get(f"/api/devices?group_id={g}").json()[0]
    seen = {"X-Uplinko-Seen": str(a.get(f"/api/sync?group_id={g}").json()["position"])}
    root.post(f"/api/transmissions?group_id={g}", json=draft(notes="new"))
    root.put(f"/api/devices/{dev['id']}", json={"name": dev["name"], "vendor": "mikrotik"})
    assert a.post(f"/api/transmissions?group_id={g}", json=draft(notes="old"), headers=seen).status_code == 409
    assert a.put(f"/api/devices/{dev['id']}", json={"name": dev["name"]}, headers=seen).status_code == 409


def test_sync_reports_only_what_changed_and_only_the_own_network(login, world):
    a, b = login("eng_a"), login("eng_b")
    first = a.get(f"/api/sync?group_id={world['a']}").json()
    assert first["reset"] is True and first["changes"] == []
    a.post(f"/api/locations?group_id={world['a']}", json={"name": "L0"})
    p = a.get(f"/api/sync?group_id={world['a']}").json()["position"]
    b.post(f"/api/locations?group_id={world['b']}", json={"name": "Hidden"})
    lid = a.post(f"/api/locations?group_id={world['a']}", json={"name": "L1"}).json()["id"]
    r = a.get(f"/api/sync?group_id={world['a']}&since={p}").json()
    assert not r["reset"] and r["position"] > p
    assert [(x["object_type"], x["object_id"]) for x in r["changes"] if x["id"] > p] == [("locations", lid)] and "Hidden" not in json.dumps(r)
    assert a.get(f"/api/sync?group_id={world['b']}&since={p}").status_code == 404
    assert a.get(f"/api/sync?group_id={world['a']}&since=99999999").json()["reset"] is True  # the server was restored from an older backup


def test_sync_and_onboarding_are_separated_between_accounts(c, login, world):
    other = account(login("root"), "Second Ltd", "second")
    for path in ("sync", "interfaces", "backup-intelligence"):
        assert other.get(f"/api/{path}?group_id={c.gid}").status_code == 404
        assert c.get(f"/api/{path}?group_id={c.gid}").status_code == 200
    assert other.post(f"/api/onboarding/save?group_id={c.gid}", json={"sites": [{"name": "X"}]}).status_code == 404
    did = c.post(f"/api/documents?group_id={c.gid}", files={"file": ("a.txt", b"hello")}).json()["id"]
    assert other.get(f"/api/documents/{did}/text").status_code == 404


# ---------------------------------------------------------------- documents
def test_text_of_pdf_and_word_files(c):
    for name, data in (("plan.pdf", pdf("Branch Gujrat uses VLAN 310")), ("plan.docx", docx("Branch Gujrat uses VLAN 310", "password: hunter22"))):
        r = c.post(f"/api/documents?group_id={c.gid}", files={"file": (name, data)}).json()
        assert r["searchable"], name
        t = c.get(f"/api/documents/{r['id']}/text").json()
        assert "VLAN 310" in t["text"] and "hunter22" not in t["text"] and t["problem"] == ""
    assert c.get(f"/api/information?group_id={c.gid}&q=Gujrat").json()
    bad = c.post(f"/api/documents?group_id={c.gid}", files={"file": ("bad.pdf", b"%PDF-1.4 nonsense")}).json()
    assert "cannot be read" in c.get(f"/api/documents/{bad['id']}/text").json()["problem"]
    pic = c.post(f"/api/documents?group_id={c.gid}", files={"file": ("a.png", b"\x89PNG")}).json()
    assert c.get(f"/api/documents/{pic['id']}/text").json()["problem"]


def test_word_file_with_entities_is_refused():
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        z.writestr("word/document.xml", '<!DOCTYPE x [<!ENTITY a "aaaa">]><x>&a;</x>')
    assert textract.read("x.docx", b.getvalue())[0] == ""


# ---------------------------------------------------------------- configurations and onboarding
def test_routeros_export():
    d = configfile.read(ROS)
    i = {x["name"]: x for x in d["interfaces"]}
    assert d["name"] == "WZD CCR 1" and d["vendor"] == "mikrotik"
    assert i["vlan100-azam"]["addresses"] == ["10.20.0.1/24"] and i["vlan100-azam"]["vlans"] == [100]
    assert i["ether1-olt"] == {"name": "ether1-olt", "description": "To OLT", "addresses": ["192.0.2.2/30"], "vlans": []}
    assert {"vid": 100, "name": "vlan100-azam"} in d["vlans"]
    text = json.dumps(d)
    assert "SuperSecret9" not in text and "hidden-community" not in text and "AAAAAAAA" not in text


def test_cisco_and_huawei_configurations():
    d = configfile.read(IOS)
    i = {x["name"]: x for x in d["interfaces"]}
    assert d["name"] == "SW-CORE" and d["vendor"] == "cisco_ios" and d["device_type"] == "switch"
    assert i["GigabitEthernet1/0/1"]["vlans"] == [100, 200] and i["Vlan100"]["addresses"] == ["10.20.0.2/24"]
    assert [v["vid"] for v in d["vlans"]] == [100, 200, 300, 301, 302] and d["vlans"][0]["name"] == "AZAM"
    assert "verysecret" not in json.dumps(d) and "$1$" not in json.dumps(d)
    h = configfile.read(VRP)
    assert h["name"] == "OLT-EDGE" and h["vendor"] == "huawei_vrp" and [v["vid"] for v in h["vlans"]] == [10, 20, 21, 22]
    assert {x["name"]: x["vlans"] for x in h["interfaces"]}["GigabitEthernet0/0/1"] == [10, 20, 21]
    assert configfile.read("We have a router in Lahore") is None


def test_configuration_is_read_without_the_ai_and_saved_after_review(c):
    p = c.post(f"/api/onboarding/propose?group_id={c.gid}", json={"text": ROS}).json()  # no AI service is running in this test
    assert p["method"] == "rules" and p["devices"][0]["origin"] == "provided" and p["devices"][0]["name"] == "WZD CCR 1"
    assert c.get(f"/api/devices?group_id={c.gid}").json() == []  # a proposal stores nothing
    d = p["devices"][0]
    body = {"source": "ccr.rsc", "sites": [{"name": "Wazirabad"}], "vlans": [{"vid": v["vid"], "name": v["name"]} for v in p["vlans"]],
            "devices": [{"name": d["name"], "vendor": d["vendor"], "device_type": "router", "site": "wazirabad", "mgmt_address": "10.20.0.1",
                         "interfaces": [{k: i[k] for k in ("name", "description", "addresses", "vlans")} for i in d["interfaces"]]}]}
    r = c.post(f"/api/onboarding/save?group_id={c.gid}", json=body)
    assert r.status_code == 201 and "device WZD CCR 1" in r.json()["created"]
    dev = c.get(f"/api/devices?group_id={c.gid}").json()[0]
    assert dev["access_method"] == "none" and dev["polling_enabled"] is False and dev["verification_state"] == "UNVERIFIED" and dev["location_id"]
    rows = c.get(f"/api/interfaces?group_id={c.gid}").json()
    assert {"10.20.0.1/24"} == set(next(x for x in rows if x["name"] == "vlan100-azam")["addresses"]) and rows[0]["device"] == "WZD CCR 1"
    again = c.post(f"/api/onboarding/save?group_id={c.gid}", json=body).json()
    assert again["created"] == [] and "device WZD CCR 1" in again["kept"]
    p2 = c.post(f"/api/onboarding/propose?group_id={c.gid}", json={"text": ROS}).json()
    assert p2["devices"][0]["exists"] and all(i["exists"] for i in p2["devices"][0]["interfaces"])


def test_ai_proposal_separates_written_from_concluded(c, ai):
    m = ai({"sites": [{"name": "Gujrat"}, {"name": "Lahore"}], "vlans": [{"vid": 310}, {"vid": 31}], "questions": ["Which port goes to the OLT?"],
            "devices": [{"name": "GRT-R1", "vendor": "cisco_ios", "device_type": "router", "site": "Gujrat", "mgmt_address": "10.5.0.1"},
                        {"name": "Backup-SW", "vendor": "mikrotik", "mgmt_address": "10.5.0.11"}],
            "lans": [{"cidr": "10.31.0.0/24"}], "connections": ["Azam: GRT-R1 port ether1, VLAN 310, primary"]})
    p = c.post(f"/api/onboarding/propose?group_id={c.gid}", json={
        "text": "Gujrat has a MikroTik GRT-R1 at 10.5.0.1, VLAN 310 and LAN 10.31.0.0/24. password: hunter22"}).json()
    by = lambda k: {x.get("name") or x.get("vid"): x for x in p[k]}  # noqa: E731
    assert by("sites")["Gujrat"]["origin"] == "provided" and by("sites")["Lahore"]["origin"] == "inferred"
    assert p["vlans"][0]["origin"] == "provided" and p["vlans"][1]["origin"] == "inferred"  # 31 is not 310
    assert by("devices")["GRT-R1"]["assumptions"] == ["vendor"]
    assert by("devices")["Backup-SW"]["origin"] == "inferred" and "mgmt_address" in by("devices")["Backup-SW"]["assumptions"]
    assert p["lans"][0]["origin"] == "provided" and p["questions"] and p["connections"] and p["method"] == "ai"
    assert "hunter22" not in json.dumps(m.requests)


def test_proposal_marks_what_a_device_confirmed(lab):
    c, _, devs, _ = lab
    assert c.post(f"/api/devices/{devs['MikroTik-1']}/collect").status_code == 200
    gid = c.get("/api/groups").json()[0]["id"]
    p = c.post(f"/api/onboarding/propose?group_id={gid}", json={"text": '/interface ethernet\nset [ find default-name=ether1 ] comment=x\n/system identity\nset name=MikroTik-1\n'}).json()
    assert p["devices"][0]["origin"] == "verified" and p["devices"][0]["interfaces"][0]["origin"] == "verified"


def test_onboarding_is_all_or_nothing(c):
    url = f"/api/onboarding/save?group_id={c.gid}"
    r = c.post(url, json={"sites": [{"name": "S1"}], "devices": [{"name": "D1"}, {"name": "D2", "mgmt_address": "not-an-ip"}]})
    assert r.status_code == 422 and "Nothing was saved" in r.json()["detail"]
    with system_session() as db:
        assert db.scalar(select(func.count()).select_from(Location)) == 0 and db.scalar(select(func.count()).select_from(NetworkDevice)) == 0
    assert c.post(url, json={}).status_code == 422
    assert c.post(url, json={"sites": [{"name": "S1"}], "devices": [{"name": "D1", "polling_enabled": True}]}).status_code == 422  # monitoring cannot be switched on here


def test_onboarding_needs_permission(login, world):
    v = login("view_a")
    assert v.post(f"/api/onboarding/save?group_id={world['a']}", json={"sites": [{"name": "X"}]}).status_code == 403


# ---------------------------------------------------------------- backup intelligence
def categories(c, gid):
    return {x["client"]: x for x in c.get(f"/api/backup-intelligence?group_id={gid}").json()}


def test_backup_categories(login, world):
    c, g = login("eng_a"), world["a"]
    c.post(f"/api/transmissions?group_id={g}", json=draft())
    x = categories(c, g)["Azam Fiber"]
    assert x["category"] == "configured" and x["label"] == "Configured but unverified backup" and "not confirmed" in x["reason"]
    assert x["source"]["device"] == "MikroTik-1" and x["destination"] == {"client": "Azam Fiber", "location": "Wazirabad", "lan": "10.20.0.0/24", "device": "Cisco-SW1", "interface": "Gi1/0/10"}
    assert [h["device"] for h in x["backup"]["hops"]] == ["MikroTik-2", "Cisco-SW2"] and any("MikroTik-2" in k for k in x["checks"])
    d = draft(client="Lonely")
    d["backup"] = {"hops": []}
    d["primary"]["hops"] = [{"device": "R9", "egress": "e1"}, {"device": "S9", "egress": "e2"}]
    c.post(f"/api/transmissions?group_id={g}&allow_incomplete=true", json=d)
    assert categories(c, g)["Lonely"]["category"] == "none" and "No backup is recorded" in categories(c, g)["Lonely"]["reason"]
    with system_session() as db:
        for p in db.scalars(select(TransmissionPath).where(TransmissionPath.kind == "backup")):
            p.verification_state, p.status = "VERIFIED", "HEALTHY"
        db.commit()
    assert categories(c, g)["Azam Fiber"]["category"] == "verified"
    with system_session() as db:
        for p in db.scalars(select(TransmissionPath).where(TransmissionPath.kind == "backup")):
            p.status = "STALE"
        db.commit()
    assert categories(c, g)["Azam Fiber"]["category"] == "configured"  # old evidence is not enough
    with system_session() as db:
        for p in db.scalars(select(TransmissionPath).where(TransmissionPath.kind == "backup")):
            p.status, p.failed_at = "DOWN", "Cisco-SW2 port Gi1/0/10"
        db.commit()
    x = categories(c, g)["Azam Fiber"]
    assert x["category"] == "none" and "down at Cisco-SW2 port Gi1/0/10" in x["reason"] and x["backup"]["status"] == "DOWN"


def test_alternative_is_only_a_suggestion_and_avoids_what_is_down(login, world):
    c, g = login("eng_a"), world["a"]

    def tx(name, *devs):
        d = draft(client=name)
        d["primary"].update(lan="", hops=[{"device": x, "ingress": "a", "egress": "b"} for x in devs])
        d["backup"] = {"hops": []}
        assert c.post(f"/api/transmissions?group_id={g}&allow_incomplete=true", json=d).status_code == 201
    tx("Main Client", "Core", "North", "Edge")
    tx("Second", "Core", "Riverside", "Edge")
    x = categories(c, g)["Main Client"]
    assert x["category"] == "suggested" and x["label"].endswith("requiring validation")
    assert [s["device"] for s in x["alternative"]["steps"]] == ["Core", "Riverside", "Edge"] and x["alternative"]["unverified_links"] == 2
    assert any("VLAN 100" in n for n in x["alternative"]["open_points"]) and any("loop protection" in k for k in x["checks"])
    assert [y["client"] for y in x["affected"]["clients"]] == ["Second"] and x["affected"]["clients"][0]["through"] == ["Core", "Edge"]
    with system_session() as db:
        db.scalar(select(NetworkDevice).where(NetworkDevice.name == "Riverside")).status = "DOWN"
        db.commit()
    assert categories(c, g)["Main Client"]["category"] == "none"
