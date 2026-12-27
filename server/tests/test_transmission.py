from app.transmission.drafts import PathDraft, norm

from .conftest import draft


def issues(r):
    return [(i["level"], i["field"]) for i in r.json()["detail"]["issues"]]


def test_name_normalisation():
    assert norm("MikroTik One") == norm("mikrotik-1") == norm("MIKROTIK_01")
    assert norm("MikroTik-1") != norm("MikroTik-11")


def test_primary_and_backup_are_reconstructed(login, world):
    c = login("eng_a")
    cid = c.post(f"/api/transmissions?group_id={world['a']}", json=draft()).json()["client_id"]
    r = c.get(f"/api/clients/{cid}/transmission").json()
    p, b = r["topology"]["paths"]
    assert (p["kind"], [h["device"] for h in p["hops"]], p["vlan"]) == ("primary", ["MikroTik-1", "Cisco-SW1"], 100)
    assert (b["kind"], [h["device"] for h in b["hops"]], b["vlan"]) == ("backup", ["MikroTik-2", "Cisco-SW2"], 200)
    assert p["complete"] and p["verification"] == "LEARNED" and p["status"] == "UNVERIFIED"
    assert r["draft"]["primary"]["hops"][1] == {"device": "Cisco-SW1", "ingress": "Gi1/0/1", "egress": "Gi1/0/10"}


def test_edges_match_stored_relationships_only(login, world):
    c = login("eng_a")
    cid = c.post(f"/api/transmissions?group_id={world['a']}", json=draft()).json()["client_id"]
    t = c.get(f"/api/clients/{cid}/transmission").json()["topology"]
    assert len(t["nodes"]) == 5 and len(t["edges"]) == 4


def test_unknown_hop_is_a_gap(login, world):
    c = login("eng_a")
    d = draft()
    d["backup"]["hops"].insert(1, {"device": "?"})
    r = c.post(f"/api/transmissions?group_id={world['a']}", json=d)
    assert r.status_code == 409  # needs explicit confirmation
    r = c.post(f"/api/transmissions?group_id={world['a']}&allow_incomplete=true", json=d)
    assert r.status_code == 201 and r.json()["verification_state"] == "UNVERIFIED"
    t = c.get(f"/api/clients/{r.json()['client_id']}/transmission").json()["topology"]
    assert [e["relation"] for e in t["edges"] if e["path"] == "backup"] == ["gap", "gap", "link"]
    assert any(n["data"]["label"] == "Unknown hop" for n in t["nodes"])
    assert c.get(f"/api/topology?group_id={world['a']}").json()["unknown_segments"] == 2


def test_missing_backup_is_reported_not_invented(login, world):
    c = login("eng_a")
    r = c.post(f"/api/transmissions?group_id={world['a']}&allow_incomplete=true", json=draft(backup={}))
    t = c.get(f"/api/clients/{r.json()['client_id']}/transmission").json()["topology"]
    assert t["missing"] == ["backup"] and {e["path"] for e in t["edges"]} == {"primary"}


def test_similar_device_name_asks(login, world):
    c = login("eng_a")
    c.post(f"/api/transmissions?group_id={world['a']}", json=draft())
    d = draft("Second")
    d["primary"]["hops"][0]["device"] = "Mikrotek 1"
    r = c.post(f"/api/transmissions?group_id={world['a']}", json=d)
    assert r.status_code == 422 and issues(r) == [("question", "primary.hops.0")]
    assert r.json()["detail"]["issues"][0]["options"] == ["MikroTik-1"]
    d["new_devices"] = ["Mikrotek 1"]
    assert c.post(f"/api/transmissions?group_id={world['a']}", json=d).status_code == 201


def test_duplicate_device_and_bad_values(login, world):
    c = login("eng_a")
    d = draft()
    d["primary"]["hops"].append(dict(d["primary"]["hops"][1]))
    d["primary"]["vlan"], d["primary"]["lan"] = 5000, "10.0.0.300/24"
    r = c.post(f"/api/transmissions?group_id={world['a']}", json=d)
    assert set(issues(r)) == {("error", "primary.vlan"), ("error", "primary.lan"), ("error", "primary.hops.2")}


def test_shared_device_is_one_node(login, world):
    c = login("eng_a")
    d = draft()
    d["backup"]["hops"][0] = {"device": "MikroTik-1", "egress": "ether2"}
    cid = c.post(f"/api/transmissions?group_id={world['a']}", json=d).json()["client_id"]
    t = c.get(f"/api/clients/{cid}/transmission").json()["topology"]
    assert len([n for n in t["nodes"] if n["data"]["label"] == "MikroTik-1"]) == 1


def test_replacing_keeps_history(login, world):
    c = login("eng_a")
    tid = c.post(f"/api/transmissions?group_id={world['a']}", json=draft()).json()["id"]
    d = draft()
    d["primary"]["vlan"] = 101
    c.post(f"/api/transmissions?group_id={world['a']}", json=d)
    log = c.get(f"/api/audit?group_id={world['a']}&object_type=transmissions").json()
    assert [x["action"] for x in log] == ["update", "create"] and tid
    assert log[0]["detail"]["before"]["primary"]["vlan"] == 100 and log[0]["detail"]["after"]["primary"]["vlan"] == 101


def test_device_in_use_cannot_be_deleted(login, world):
    c = login("eng_a")
    c.post(f"/api/transmissions?group_id={world['a']}", json=draft())
    dev = c.get(f"/api/devices?group_id={world['a']}").json()[0]["id"]
    assert c.delete(f"/api/devices/{dev}").status_code == 409


def test_snapshot(login, world):
    c = login("eng_a")
    cid = c.post(f"/api/transmissions?group_id={world['a']}", json=draft()).json()["client_id"]
    sid = c.post(f"/api/topology/snapshots?group_id={world['a']}&client_id={cid}", json={"label": "before change"}).json()["id"]
    assert c.get(f"/api/topology/snapshots/{sid}").json()["graph"]["client"] == "Azam Fiber"


def test_empty_path():
    assert PathDraft().is_empty()


def test_several_transmissions_per_client(login, world):
    c, g = login("eng_a"), world["a"]
    a = c.post(f"/api/transmissions?group_id={g}", json=draft()).json()
    b = c.post(f"/api/transmissions?group_id={g}", json=draft(name="Internet", organization="Azam Group")).json()
    assert a["id"] != b["id"] and a["client_id"] == b["client_id"]
    r = c.get(f"/api/clients/{a['client_id']}/transmission").json()
    assert [t["transmission"]["name"] for t in r["transmissions"]] == ["Main", "Internet"] and r["client"]["organization"] == "Azam Group"
    assert c.get(f"/api/organizations?group_id={g}").json()[0]["name"] == "Azam Group"


def test_editing_keeps_ids_and_records_the_source(login, world):
    c, g = login("eng_a"), world["a"]
    a = c.post(f"/api/transmissions?group_id={g}", json=draft()).json()
    first = c.get(f"/api/clients/{a['client_id']}/transmission").json()["topology"]["paths"]
    d = draft()
    d["primary"]["hops"].insert(1, {"device": "Agg-1", "ingress": "1", "egress": "2"})
    b = c.post(f"/api/transmissions?group_id={g}", json=d).json()
    after = c.get(f"/api/clients/{a['client_id']}/transmission").json()["topology"]["paths"]
    assert a["id"] == b["id"] and [p["id"] for p in first] == [p["id"] for p in after]
    assert [h["device"] for h in after[0]["hops"]] == ["MikroTik-1", "Agg-1", "Cisco-SW1"]
    assert after[0]["source_ref"] == "Entered by eng_a" and after[0]["starts_at"] == {"device": "MikroTik-1", "interface": "ether1"}
    assert after[0]["ends_at"] == {"device": "Cisco-SW1", "interface": "Gi1/0/10"}


def test_vlan_and_port_conflicts_are_pointed_out(login, world):
    c, g = login("eng_a"), world["a"]
    c.post(f"/api/transmissions?group_id={g}", json=draft())
    r = c.post(f"/api/transmissions/validate?group_id={g}", json=draft("Second Client")).json()
    text = " ".join(i["message"] for i in r["issues"])
    assert "VLAN 100 on MikroTik-1 is also used by Azam Fiber" in text and "Port Gi1/0/10 on Cisco-SW1 is already recorded for Azam Fiber" in text


def test_operator_can_acknowledge_but_not_edit(login, world):
    root = login("root")
    root.post("/api/users", json={"username": "noc", "role": "operator", "group_ids": [world["a"]], "password": "temporary-pass-1"})
    c = login("noc", "temporary-pass-1")
    c.post("/api/auth/password", json={"current": "temporary-pass-1", "new": "my-own-password-2"})
    assert c.get("/api/auth/me").json()["permissions"] == ["alerts.ack", "assistant.use", "records.read"]
    assert c.post(f"/api/clients?group_id={world['a']}", json={"name": "X"}).status_code == 403
    assert c.post("/api/alerts/99/acknowledge", json={}).status_code == 404
