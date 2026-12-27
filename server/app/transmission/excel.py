"""Excel/CSV learning: template, parsing, preview and transactional import."""
import csv
import io
import re
import zipfile

from fastapi import HTTPException
from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Font, PatternFill
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..core.net import norm_ip
from ..models import Group, ImportError_, ImportJob, Location, NetworkDevice, User, now
from ..services.audit import audit
from . import service
from .drafts import HopDraft, PathDraft, TransmissionDraft, norm

COLUMNS = {
    "Group": "group", "Location": "location", "Organization": "organization", "Client name": "client", "Client identifier": "client_code",
    "Transmission name": "name",
    **{f"{K} {label}": f"{k}_{f}" for K, k in (("Primary", "primary"), ("Backup", "backup")) for label, f in (
        ("router", "router"), ("interface", "interface"), ("intermediate devices", "intermediate"), ("switch", "switch"),
        ("switch port", "port"), ("VLAN", "vlan"), ("LAN", "lan"), ("probe IP", "probe"), ("next hop", "next_hop"))},
    "Notes": "notes",
}
DEVICE_COLUMNS = {"Group": "group", "Location": "location", "Device name": "device", "Vendor": "vendor", "Type": "type",
                  "Management address": "address", "Notes": "notes"}
REQUIRED = {"transmissions": ["Group", "Client name"], "devices": ["Group", "Device name"]}
VENDORS = {"mikrotik": "mikrotik", "routeros": "mikrotik", "cisco": "cisco_ios", "ciscoios": "cisco_ios", "ciscoxe": "cisco_xe", "ciscoiosxe": "cisco_xe",
           "cisconxos": "cisco_nxos", "nexus": "cisco_nxos", "": "other", "other": "other", "huawei": "huawei_vrp", "huaweiolt": "huawei_olt", "vsol": "vsol_olt", "vsololt": "vsol_olt"}
ALIASES = {"client": ["client", "customer", "customer name"], "client_code": ["client id", "customer id", "circuit id"], "location": ["city", "site", "pop"],
           "device": ["device", "hostname", "name"], "address": ["ip", "ip address", "management ip", "mgmt ip"], "type": ["device type", "role"],
           "primary_vlan": ["vlan", "main vlan"], "backup_vlan": ["secondary vlan"], "primary_router": ["router", "main router"],
           "backup_router": ["secondary router"], "primary_switch": ["switch"], "backup_switch": ["secondary switch"], "vendor": ["make", "brand"]}
MAX_ROWS = 5000
EXAMPLE = {
    "Group": "Example Group", "Location": "Example City", "Organization": "Example Company", "Transmission name": "Main", "Client name": "Example Client", "Client identifier": "EX-001",
    "Primary router": "MikroTik-1", "Primary interface": "sfp-sfpplus1", "Primary intermediate devices": "Agg-SW1[Te1/1/1>Te1/1/2]",
    "Primary switch": "Cisco-SW1", "Primary switch port": "Gi1/0/10", "Primary VLAN": 100, "Primary LAN": "192.0.2.0/25",
    "Primary probe IP": "192.0.2.1", "Backup router": "MikroTik-2", "Backup interface": "ether3", "Backup intermediate devices": "?",
    "Backup switch": "Cisco-SW2", "Backup switch port": "Gi1/0/10", "Backup VLAN": 200, "Backup LAN": "192.0.2.128/25",
    "Notes": "Example only",
}


def template() -> bytes:
    wb = Workbook()
    ws = wb.active
    ws.title = "Transmissions"
    ws.append(list(COLUMNS))
    fills = {"Primary": "1F6FB5", "Backup": "C4650A"}
    for c in ws[1]:
        c.font = Font(bold=True, color="FFFFFF")
        c.fill = PatternFill("solid", fgColor=fills.get(str(c.value).split()[0], "3A4654"))
        c.alignment = Alignment(wrap_text=True, vertical="center")
        ws.column_dimensions[c.column_letter].width = 20
    ws.row_dimensions[1].height = 34
    ws.freeze_panes = "D2"
    dv = wb.create_sheet("Devices")
    dv.append(list(DEVICE_COLUMNS))
    for c in dv[1]:
        c.font, c.fill = Font(bold=True, color="FFFFFF"), PatternFill("solid", fgColor="3A4654")
        dv.column_dimensions[c.column_letter].width = 22
    h = wb.create_sheet("How to fill")
    h.column_dimensions["A"].width = 30
    h.column_dimensions["B"].width = 100
    for row in [
        ("Rule", "Meaning"),
        ("One row per client", "Each row holds the client's primary and backup transmission."),
        ("Required", "Group and Client name, plus at least one path. Other blanks are reported as missing, never guessed."),
        ("Group", "Must be the group you selected in the import screen."),
        ("Intermediate devices", "Devices between router and switch, in order, separated by ;   Ports: Name[in-port>out-port]"),
        ("Unknown hop", "Write ? for a hop that exists but is not known. It is drawn as a gap."),
        ("Probe IP", "Optional address in the client LAN that the router may ping to test LAN reachability."),
        ("Several transmissions", "Give each one its own Transmission name and row. An empty name means Main."),
        ("Devices sheet", "Optional inventory. Import it separately by choosing that sheet. Vendor: MikroTik, Cisco IOS, Cisco IOS XE, Cisco NX-OS, Other."),
        ("Do not include", "Passwords, SNMP communities or WireGuard keys."),
        ("", ""), ("Example row", ""), *[(k, str(v)) for k, v in EXAMPLE.items()],
    ]:
        h.append(row)
    for c in h[1]:
        c.font = Font(bold=True)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def open_workbook(data: bytes):
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            if sum(i.file_size for i in z.infolist()) > 100 * 1024 * 1024:
                raise HTTPException(422, "The workbook is too large when unpacked")
        return load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(422, "The file is not a readable .xlsx workbook") from e


def sheet_names(filename: str, data: bytes) -> list[str]:
    return open_workbook(data).sheetnames if filename.lower().endswith(".xlsx") else []


def read_table(filename: str, data: bytes, sheet: str = "") -> tuple[list[str], list[tuple[int, list[str]]]]:
    """Return (headers, [(row number, cells)]), skipping only rows that are completely blank."""
    rows: list[tuple[int, list[str]]] = []
    if filename.lower().endswith(".csv"):
        try:
            text = data.decode("utf-8-sig")
        except UnicodeDecodeError:
            raise HTTPException(422, "Save the CSV file as UTF-8 and upload it again") from None
        source = enumerate(csv.reader(io.StringIO(text)), 1)
    elif filename.lower().endswith(".xlsx"):
        wb = open_workbook(data)
        if sheet and sheet not in wb.sheetnames:
            raise HTTPException(422, f"The workbook has no sheet called '{sheet}'")
        source = enumerate((wb[sheet] if sheet else wb.worksheets[0]).iter_rows(values_only=True), 1)
    else:
        raise HTTPException(422, "Upload an .xlsx or .csv file")
    for n, raw in source:
        cells = ["" if c is None else str(int(c)) if isinstance(c, float) and c.is_integer() else str(c).strip() for c in raw]
        if any(cells):
            rows.append((n, cells))
        if len(rows) > MAX_ROWS + 1:
            raise HTTPException(422, f"More than {MAX_ROWS} rows. Split the file.")
    if not rows:
        raise HTTPException(422, "The file is empty")
    return rows[0][1], rows[1:]


def columns_of(kind: str) -> dict[str, str]:
    return DEVICE_COLUMNS if kind == "devices" else COLUMNS


def suggest(headers: list[str], kind: str) -> dict[str, str]:
    """Field for each header that is recognised by its template name or a common other name."""
    known = {norm(k): v for k, v in columns_of(kind).items()}
    for f, names in ALIASES.items():
        if f in columns_of(kind).values():
            for n in names:
                known.setdefault(norm(n), f)
    out: dict[str, str] = {}
    for h in headers:
        f = known.get(norm(h)) if h else None
        if f and f not in out.values():
            out[h] = f
    return out


def map_headers(headers: list[str], kind: str = "transmissions", chosen: dict[str, str] | None = None) -> tuple[dict[int, str], list[str]]:
    """chosen: header -> field as picked by the user ('' = leave out). Without it, only certain matches are used."""
    fields = columns_of(kind)
    label = {v: k for k, v in fields.items()}
    exact = {norm(k): v for k, v in fields.items()}
    pick = chosen if chosen is not None else {h: exact[norm(h)] for h in headers if h and norm(h) in exact}
    mapping: dict[int, str] = {}
    unknown = []
    for i, h in enumerate(headers):
        f = pick.get(h) if h else None
        if f and f not in label:
            raise HTTPException(422, f"Unknown field '{f}'")
        if f and f in mapping.values():
            raise HTTPException(422, f"Column '{label[f]}' appears twice")
        if f:
            mapping[i] = f
        elif h:
            unknown.append(h)
    missing = [r for r in REQUIRED[kind] if fields[r] not in mapping.values() and r != "Group"]
    if missing:
        raise HTTPException(422, "Missing column(s): " + ", ".join(missing) + ". Choose which column holds it, or use the template.")
    return mapping, unknown


def inspect(filename: str, data: bytes, sheet: str, kind: str) -> dict:
    headers, rows = read_table(filename, data, sheet)
    names = sheet_names(filename, data)
    return {"sheets": names, "sheet": sheet or (names[0] if names else ""), "headers": [h for h in headers if h], "suggested": suggest(headers, kind),
            "fields": [{"field": v, "label": k, "required": k in REQUIRED[kind] and k != "Group"} for k, v in columns_of(kind).items()],
            "sample": [[c[i] if i < len(c) else "" for i, h in enumerate(headers) if h] for _, c in rows[:3]], "rows": len(rows)}


_HOP = re.compile(r"^([^\[\]]+?)\s*(?:\[([^\[\]>]*)(?:>([^\[\]>]*))?\])?$")


def parse_row(r: dict[str, str]) -> tuple[TransmissionDraft, list[tuple[str, str]]]:
    errors: list[tuple[str, str]] = []
    paths = {}
    for k in ("primary", "backup"):
        def g(f: str, k: str = k) -> str:
            return r.get(f"{k}_{f}", "").strip()
        hops = []
        if g("router"):
            hops.append(HopDraft(device=g("router"), egress=g("interface")))
        elif g("interface"):
            errors.append((f"{k}.interface", "Interface given without a router"))
        for part in filter(None, (x.strip() for x in g("intermediate").split(";"))):
            m = _HOP.match(part)
            if m:
                hops.append(HopDraft(device=m[1], ingress=m[2] or "", egress=m[3] or ""))
            else:
                errors.append((f"{k}.intermediate", f"Cannot read '{part}'. Use Name[in>out]; Name2"))
        if g("switch"):
            hops.append(HopDraft(device=g("switch"), egress=g("port")))
        elif g("port"):
            errors.append((f"{k}.port", "Switch port given without a switch"))
        vlan = None
        if g("vlan"):
            if g("vlan").isdigit():
                vlan = int(g("vlan"))
            else:
                errors.append((f"{k}.vlan", f"VLAN '{g('vlan')}' is not a number"))
        paths[k] = PathDraft(hops=hops, vlan=vlan, lan=g("lan"), probe_ip=g("probe"), next_hop=g("next_hop"))
    d = TransmissionDraft(client=r.get("client", ""), name=r.get("name", "") or "Main", organization=r.get("organization", ""), client_code=r.get("client_code", ""), location=r.get("location", ""),
                          notes=r.get("notes", ""), **paths)
    return d, errors


def parse_device(r: dict[str, str]) -> tuple[dict, list[tuple[str, str]]]:
    errors = []
    name, vendor = r.get("device", ""), VENDORS.get(norm(r.get("vendor", "")))
    if not name:
        errors.append(("device", "Device name is missing"))
    if vendor is None:
        errors.append(("vendor", f"Vendor '{r['vendor']}' is not known. Use MikroTik, Cisco IOS, Cisco IOS XE, Cisco NX-OS or Other"))
    kind = norm(r.get("type", "")) or "other"
    if kind not in ("router", "switch", "olt", "other"):
        errors.append(("type", f"Type '{r['type']}' is not known. Use Router, Switch, OLT or Other"))
    address = r.get("address", "")
    if address:
        try:
            address = norm_ip(address.split("/")[0])
        except ValueError:
            errors.append(("address", f"'{address}' is not a valid IP address"))
    return {"name": name[:120], "vendor": vendor or "other", "device_type": kind, "mgmt_address": address or None, "location": r.get("location", "")[:120]}, errors


def preview_devices(db: Session, group: Group, table, mapping, add) -> list[dict]:
    have = {norm(d.name): d for d in db.scalars(select(NetworkDevice).where(NetworkDevice.group_id == group.id))}
    addresses = {d.mgmt_address: d.name for d in have.values() if d.mgmt_address}
    seen: dict[str, int] = {}
    rows = []
    for n, cells in table:
        r = {f: cells[i] if i < len(cells) else "" for i, f in mapping.items()}
        d, errs = parse_device(r)
        if r.get("group") and norm(r["group"]) != norm(group.name):
            errs.append(("group", f"Row belongs to '{r['group']}', but you are importing into '{group.name}'"))
        key = norm(d["name"])
        if key and key in seen:
            errs.append(("device", f"Duplicate of row {seen[key]}"))
        seen.setdefault(key, n)
        old, other = have.get(key), addresses.get(d["mgmt_address"])
        if other and norm(other) != key:
            errs.append(("address", f"{d['mgmt_address']} already belongs to {other}"))
        if d["mgmt_address"]:
            addresses[d["mgmt_address"]] = d["name"]
        if old:
            d["name"] = old.name
            add(n, "warning", "device", f"{old.name} exists; empty details are filled in, and its access settings are not changed")
        for f, m in errs:
            add(n, "error", f, m)
        rows.append({"row": n, "valid": not errs, "client": d["name"], "draft": d, "complete": True})
    return rows


def save_device(db: Session, user: User, group_id: int, d: dict, ref: str) -> None:
    loc = service._get_or_create(db, Location, group_id, d["location"], user, "excel", ref) if d["location"] else None
    dev = service._get_or_create(db, NetworkDevice, group_id, d["name"], user, "excel", ref)
    if dev.vendor == "other":
        dev.vendor = d["vendor"]
    if dev.device_type == "other":
        dev.device_type = d["device_type"]
    dev.mgmt_address = dev.mgmt_address or d["mgmt_address"]
    if loc and not dev.location_id:
        dev.location_id = loc.id
    db.flush()


def preview(db: Session, user: User, group: Group, filename: str, data: bytes, sheet: str = "", kind: str = "transmissions",
            chosen: dict[str, str] | None = None) -> ImportJob:
    headers, table = read_table(filename, data, sheet)
    names_in_file = sheet_names(filename, data)
    sheet = sheet or (names_in_file[0] if names_in_file else "")
    mapping, unknown = map_headers(headers, kind, chosen)
    if not table:
        raise HTTPException(422, "The file has headers but no rows")
    job = ImportJob(group_id=group.id, owner_id=user.id, source="excel", filename=filename[:255], sheet=sheet[:80], kind=kind,
                    total_rows=len(table))
    db.add(job)
    db.flush()
    names = service.Names(db, group.id)
    seen: dict[str, int] = {}
    rows, issues = [], []

    def add(n: int, level: str, field: str, msg: str) -> None:
        issues.append(ImportError_(group_id=group.id, job_id=job.id, row_number=n, level=level, field=field, message=msg, source="excel"))

    for h in unknown:
        add(1, "warning", h[:60], f"Column '{h}' is not recognised and was not imported")
    if kind == "devices":
        rows = preview_devices(db, group, table, mapping, add)
    for n, cells in table if kind == "transmissions" else []:
        r = {f: cells[i] if i < len(cells) else "" for i, f in mapping.items()}
        bad = False
        try:
            d, errs = parse_row(r)
        except ValidationError as e:
            for err in e.errors():
                add(n, "error", ".".join(map(str, err["loc"])), err["msg"])
            rows.append({"row": n, "valid": False, "draft": None, "client": r.get("client", "")[:160]})
            continue
        for f, m in errs:
            add(n, "error", f, m)
            bad = True
        if ("group" in mapping.values() or chosen is None) and norm(r.get("group", "")) != norm(group.name):
            add(n, "error", "group", f"Row belongs to '{r.get('group', '')}', but you are importing into '{group.name}'")
            bad = True
        for i in service.validate(db, group.id, d, names):
            # A similar device name in a spreadsheet is worth a look but is normally a real, different device.
            level = "warning" if i.level == "question" else i.level
            text = i.message + (f": {', '.join(i.options)}" if i.options else "")
            if i.level == "question":
                text = text.replace("Which device is", "Will be added as a new device:").replace("?:", "; similar existing names:")
                idx = i.field.split(".")
                d.new_devices.append(getattr(d, idx[0]).hops[int(idx[2])].device)
            add(n, level, i.field, text)
            bad |= level == "error"
        key = f"{norm(d.client)}/{norm(d.name)}" if d.client else ""
        if not bad:
            names.register(d)
        if key and key in seen:
            add(n, "error", "client", f"Duplicate of row {seen[key]}")
            bad = True
        seen.setdefault(key, n)
        rows.append({"row": n, "valid": not bad, "client": d.client, "draft": d.model_dump(),
                     "complete": service.path_complete(d.primary) and service.path_complete(d.backup)})
    db.add_all(issues)
    job.rows, job.valid_rows = rows, sum(r["valid"] for r in rows)
    audit(db, user, "import_preview", job, filename=job.filename, rows=job.total_rows, valid=job.valid_rows)
    db.commit()
    return job


def commit(db: Session, user: User, job: ImportJob, skip_invalid: bool) -> ImportJob:
    if job.status != "preview":
        raise HTTPException(409, f"This import is already {job.status}")
    invalid = [r["row"] for r in job.rows if not r["valid"]]
    if invalid and not skip_invalid:
        raise HTTPException(409, f"{len(invalid)} row(s) have errors. Fix the file, or confirm that these rows are left out.")
    if not job.valid_rows:
        raise HTTPException(409, "No valid rows to import")
    job_id, current = job.id, 0
    try:
        names = service.Names(db, job.group_id)
        for r in job.rows:
            if r["valid"]:
                current = r["row"]
                ref = f"{job.filename}{', sheet ' + job.sheet if job.sheet else ''}, row {current}"
                if job.kind == "devices":
                    save_device(db, user, job.group_id, r["draft"], ref)
                else:
                    service.save(db, user, job.group_id, TransmissionDraft(**r["draft"]), "excel", allow_incomplete=True, names=names, source_ref=ref)
        job.status, job.imported_rows, job.skipped_rows, job.committed_at = "committed", job.valid_rows, len(invalid), now()
        job.message = f"Rows left out: {', '.join(map(str, invalid))}" if invalid else ""
        audit(db, user, "import_commit", job, imported=job.imported_rows, skipped=invalid)
        db.commit()
    except Exception as e:
        db.rollback()  # nothing from this file is kept
        job = db.scalar(select(ImportJob).where(ImportJob.id == job_id))
        job.status = "failed"
        job.message = f"Row {current} failed, so the whole import was rolled back: " + (
            str(e.detail) if isinstance(e, HTTPException) else type(e).__name__)
        audit(db, user, "import_failed", job, row=current)
        db.commit()
    return job
