import io
import json

from openpyxl import Workbook, load_workbook

from app.transmission import excel, service

HEAD = list(excel.COLUMNS)


def book(*rows, head=HEAD):
    wb = Workbook()
    wb.active.append(head)
    for r in rows:
        wb.active.append([r.get(h, "") for h in head])
    b = io.BytesIO()
    wb.save(b)
    return b.getvalue()


def row(client="Azam Fiber", **kw):
    r = {**excel.EXAMPLE, "Group": "Fiber Zone", "Client name": client, "Transmission name": "", "Backup intermediate devices": ""}
    r.update(kw)
    return r


def send(c, gid, data, name="t.xlsx"):
    return c.post(f"/api/imports?group_id={gid}", files={"file": (name, data)})


def test_template_can_be_imported_back(login, world):
    c = login("eng_a")
    t = c.get("/api/imports/template")
    ws = load_workbook(io.BytesIO(t.content)).worksheets[0]
    assert [x.value for x in ws[1]] == HEAD


def test_preview_then_commit(login, world):
    c = login("eng_a")
    j = send(c, world["a"], book(row(), row("Other Client"))).json()
    assert (j["status"], j["total_rows"], j["valid_rows"]) == ("preview", 2, 2), j["issues"]
    assert c.get(f"/api/clients?group_id={world['a']}").json() == []  # a preview stores no network data
    j = c.post(f"/api/imports/{j['id']}/commit").json()
    assert (j["status"], j["imported_rows"]) == ("committed", 2)
    tx = c.get(f"/api/transmissions?group_id={world['a']}").json()
    assert tx[0]["paths"]["primary"]["devices"] == ["MikroTik-1", "Agg-SW1", "Cisco-SW1"]
    assert c.post(f"/api/imports/{j['id']}/commit").status_code == 409


def test_bad_rows_are_reported_never_dropped(login, world):
    c = login("eng_a")
    j = send(c, world["a"], book(row(), row("azam fiber"), row("C3", **{"Primary VLAN": "abc"}), row("C4", Group="Masjid Group"), row(""))).json()
    errors = {(i["row_number"], i["field"]) for i in j["issues"] if i["level"] == "error"}
    assert {(3, "client"), (4, "primary.vlan"), (5, "group"), (6, "client")} <= errors and j["valid_rows"] == 1
    assert c.post(f"/api/imports/{j['id']}/commit").status_code == 409
    j = c.post(f"/api/imports/{j['id']}/commit?skip_invalid=true").json()
    assert j["imported_rows"] == 1 and j["message"] == "Rows left out: 3, 4, 5, 6"


def test_failure_rolls_everything_back(login, world, monkeypatch):
    c = login("eng_a")
    j = send(c, world["a"], book(row("C1"), row("C2"))).json()
    real = service.save

    def boom(db, user, gid, d, *a, **k):
        if d.client == "C2":
            raise RuntimeError("disk full")
        return real(db, user, gid, d, *a, **k)
    monkeypatch.setattr(service, "save", boom)
    j = c.post(f"/api/imports/{j['id']}/commit").json()
    assert j["status"] == "failed" and "Row 3" in j["message"]
    assert c.get(f"/api/clients?group_id={world['a']}").json() == []


def test_csv_and_bad_files(login, world):
    c = login("eng_a")
    csv = b"Group,Client name,Primary router,Primary VLAN,Colour\nFiber Zone,Azam,R1,100,red\n"
    j = send(c, world["a"], csv, "t.csv").json()
    assert j["valid_rows"] == 1 and any("Colour" in i["message"] for i in j["issues"])
    assert send(c, world["a"], b"not excel", "x.xlsx").status_code == 422
    assert send(c, world["a"], b"x", "x.exe").status_code == 422
    assert send(c, world["a"], b"Group,Location\na,b\n", "x.csv").json()["detail"].startswith("Missing column(s): Client name")


def test_import_into_other_group_is_refused(login, world):
    assert send(login("eng_b"), world["a"], book(row())).status_code == 404


def test_own_column_names_can_be_mapped(login, world):
    c, g = login("eng_a"), world["a"]
    csv = b"Customer,Router,VLAN,Remark\nAzam,R1,100,x\n"
    r = c.post("/api/imports/inspect", files={"file": ("mine.csv", csv)}).json()
    assert r["suggested"] == {"Customer": "client", "Router": "primary_router", "VLAN": "primary_vlan"} and r["rows"] == 1
    assert send(c, g, csv, "mine.csv").status_code == 422  # never guessed without the user
    mapping = json.dumps({**r["suggested"], "Remark": "notes"})
    j = c.post(f"/api/imports?group_id={g}", files={"file": ("mine.csv", csv)}, data={"mapping": mapping}).json()
    assert j["valid_rows"] == 1, j["issues"]
    c.post(f"/api/imports/{j['id']}/commit")
    t = c.get(f"/api/transmissions?group_id={g}").json()[0]
    assert t["notes"] == "x" and t["source_ref"] == "mine.csv, row 2"


def test_conflicting_vlans_inside_one_file(login, world):
    j = send(login("eng_a"), world["a"], book(row("C1"), row("C2"))).json()
    assert any(i["row_number"] == 3 and "is also used by C1" in i["message"] for i in j["issues"])


def test_device_sheet(login, world):
    c, g = login("eng_a"), world["a"]
    wb = Workbook()
    ws = wb.create_sheet("Devices")
    for r in (list(excel.DEVICE_COLUMNS), ["Fiber Zone", "Wazirabad", "R1", "MikroTik", "Router", "10.10.0.2", ""], ["Fiber Zone", "", "SW1", "Cisco", "Switch", "10.10.0.3", ""],
              ["Fiber Zone", "", "SW2", "Cisco", "Switch", "10.10.0.3", ""], ["Fiber Zone", "", "X", "Nokla", "Switch", "10.10.0.999", ""]):
        ws.append(r)
    b = io.BytesIO()
    wb.save(b)
    j = c.post(f"/api/imports?group_id={g}", files={"file": ("inv.xlsx", b.getvalue())}, data={"kind": "devices", "sheet": "Devices"}).json()
    assert {(i["row_number"], i["field"]) for i in j["issues"]} == {(4, "address"), (5, "vendor"), (5, "address")}
    assert c.post(f"/api/imports/{j['id']}/commit?skip_invalid=true").json()["imported_rows"] == 2
    d = c.get(f"/api/devices?group_id={g}").json()
    assert [(x["name"], x["vendor"], x["mgmt_address"], x["verification_state"]) for x in d] == [
        ("R1", "mikrotik", "10.10.0.2", "UNVERIFIED"), ("SW1", "cisco_ios", "10.10.0.3", "UNVERIFIED")]
    assert d[0]["source_ref"] == "inv.xlsx, sheet Devices, row 2" and not d[0]["polling_enabled"]


def test_several_transmissions_in_one_file(login, world):
    c = login("eng_a")
    j = send(c, world["a"], book(row(), row(**{"Transmission name": "Internet"}), row(**{"Transmission name": "internet"}))).json()
    assert [r["valid"] for r in j["rows"]] == [True, True, False]
