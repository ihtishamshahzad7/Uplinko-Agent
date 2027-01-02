"""The only functions the language model can call. All are read-only, typed, authorized and audited."""
from collections.abc import Callable
from datetime import timedelta
from typing import Any

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..alerts.engine import EVENT_TYPES
from ..auth.deps import check_group
from ..core.redact import clean
from ..models import (
    Alert,
    AuditLog,
    Certificate,
    Client,
    DeviceGroup,
    DeviceInterface,
    Document,
    FailoverAssessment,
    Group,
    ImportJob,
    Incident,
    IncidentUpdate,
    InterfaceSample,
    Lan,
    Location,
    MonitoringEvent,
    NetworkDevice,
    NetworkService,
    Note,
    Organization,
    Reminder,
    ServiceCheck,
    SyslogMessage,
    Transmission,
    TransmissionPath,
    User,
    Vlan,
    WireguardPeer,
    WireguardSite,
    now,
)
from ..monitoring.recorder import last_healthy
from ..services.audit import audit
from ..syslog.parse import SEVERITY
from ..topology.engine import group_topology, path_summary
from ..transmission import service
from ..transmission.drafts import norm
from .ollama import AIError


class Args(BaseModel):
    model_config = ConfigDict(extra="ignore")


class NoArgs(Args):
    pass


class ClientArg(Args):
    client: str = Field(description="Client name as the user said it", max_length=160)
    transmission: str = Field("", description="Transmission name, only if the client has several", max_length=120)


class ListArg(Args):
    location: str = Field("", description="Only this location", max_length=120)
    status: str = Field("", description="Only paths with this status: HEALTHY, DEGRADED, DOWN, UNKNOWN, STALE or UNVERIFIED", max_length=12)


class DeviceArg(Args):
    device: str = Field(description="Device name", max_length=120)


class InterfaceArg(DeviceArg):
    interface: str = Field("", description="Interface or port name; empty for all ports used by the device", max_length=120)


class VlanArg(Args):
    vlan: int = Field(description="VLAN number", ge=1, le=4094)


class SearchArg(Args):
    query: str = Field(description="Part of a client name, code or location", max_length=160)


class HistoryArg(Args):
    name: str = Field("", description="Client or device name; empty for everything", max_length=160)
    limit: int = Field(20, ge=1, le=50)


class SyslogArg(Args):
    device: str = Field("", description="Device name; empty for all", max_length=120)
    text: str = Field("", description="Text that must occur", max_length=160)
    max_severity: int = Field(7, description="0 emergency to 7 debug; 3 = errors and worse", ge=0, le=7)
    hours: int = Field(24, ge=1, le=336)


class TextArg(Args):
    text: str = Field(description="The user's full description of the transmission", max_length=6000)


class Ctx:
    def __init__(self, db: Session, user: User, group_id: int):
        self.db, self.user, self.group_id = db, user, group_id
        self.client_ids: list[int] = []   # the interface draws these topologies
        self.extraction: dict | None = None

    def rows(self, model, *where):
        return select(model).where(model.group_id == self.group_id, *where)


class NotFound(Exception):
    pass


def _find(ctx: Ctx, model, name: str):
    names = list(ctx.db.scalars(select(model.name).where(model.group_id == ctx.group_id)))
    hit, near = service._match(name, service._index(names))
    if not hit:
        key = norm(name)
        near = near or [n for n in names if key and (key in norm(n) or norm(n) in key)][:5]
        if len(near) != 1:
            raise NotFound(f"No exact match for '{name}'." + (f" Similar: {', '.join(near)}. Ask the user which one." if near else ""))
        hit = near[0]
    return ctx.db.scalar(ctx.rows(model, model.name == hit))


def _tx(ctx: Ctx, name: str, which: str = "") -> tuple[Client, Transmission]:
    try:
        c = _find(ctx, Client, name)
    except NotFound:  # "Branch A" may be a location with a single customer
        ids = list(ctx.db.scalars(select(Client).join(Location, Client.location_id == Location.id)
                                  .where(Client.group_id == ctx.group_id, func.lower(Location.name) == name.strip().lower())))
        if len(ids) != 1:
            raise
        c = ids[0]
    found = list(ctx.db.scalars(ctx.rows(Transmission, Transmission.client_id == c.id).order_by(Transmission.id)))
    if not found:
        raise NotFound(f"{c.name} exists but has no transmission recorded")
    t = next((x for x in found if norm(x.name) == norm(which)), None) if which else found[0]
    if not t or (len(found) > 1 and not which):
        raise NotFound(f"{c.name} has several transmissions: {', '.join(x.name for x in found)}. Call again with one of these names.")
    if c.id not in ctx.client_ids:
        ctx.client_ids.append(c.id)
    return c, t


def _one_path(ctx: Ctx, a: ClientArg, kind: str) -> dict:
    c, t = _tx(ctx, a.client, a.transmission)
    p = next((x for x in t.paths if x.kind == kind), None)
    if not p:
        return {"client": c.name, "kind": kind, "recorded": False}
    s = path_summary(p)
    s["verification_evidence"] = [e["text"] for e in s["verification_evidence"]][:12]
    return {"client": c.name, "recorded": True, **s}


def search_client(ctx: Ctx, a: SearchArg) -> dict:
    key = norm(a.query)
    rows = ctx.db.execute(select(Client, Location.name).outerjoin(Location, Client.location_id == Location.id)
                          .where(Client.group_id == ctx.group_id).order_by(Client.name))
    hits = [{"client": c.name, "code": c.client_code, "location": loc} for c, loc in rows
            if key in norm(c.name) or norm(c.name) in key or key in norm(c.client_code) or (loc and key in norm(loc))]
    return {"matches": hits[:25], "total": len(hits)}


def get_client_details(ctx: Ctx, a: ClientArg) -> dict:
    c = _find(ctx, Client, a.client)
    loc = ctx.db.get(Location, c.location_id) if c.location_id else None
    txs = list(ctx.db.scalars(ctx.rows(Transmission, Transmission.client_id == c.id)))
    org = ctx.db.get(Organization, c.organization_id) if c.organization_id else None
    return {"client": c.name, "organization": org.name if org else None, "code": c.client_code, "location": loc.name if loc else None, "notes": c.notes, "own_fields": c.custom,
            "transmissions": [{"name": t.name, "complete": t.is_complete, "verification": t.verification_state,
                               "paths": [{"kind": p.kind, "vlan": p.vlan_vid, "status": p.status} for p in t.paths]} for t in txs]}


def get_group_topology(ctx: Ctx, a: NoArgs) -> dict:
    g = group_topology(ctx.db, ctx.group_id)
    label = {n["id"]: n["data"]["label"] for n in g["nodes"]}
    return {"devices": [{"name": n["data"]["label"], "status": n["data"]["status"]} for n in g["nodes"]][:80],
            "links": [f"{label[e['source']]} - {label[e['target']]} ({e['path']})" for e in g["edges"]][:80],
            "clients": g["clients"], "unknown_segments": g["unknown_segments"]}


def get_primary_transmission(ctx: Ctx, a: ClientArg) -> dict:
    return _one_path(ctx, a, "primary")


def get_backup_transmission(ctx: Ctx, a: ClientArg) -> dict:
    return _one_path(ctx, a, "backup")


def get_device_status(ctx: Ctx, a: DeviceArg) -> dict:
    d = _find(ctx, NetworkDevice, a.device)
    return {"device": d.name, "type": d.device_type, "vendor": d.vendor, "model": d.model, "version": d.os_version, "uptime": d.uptime,
            "status": d.status, "evidence": d.status_evidence, "verification": d.verification_state,
            "checked_at": str(d.status_checked_at) if d.status_checked_at else None}


def get_interface_status(ctx: Ctx, a: InterfaceArg) -> dict:
    d = _find(ctx, NetworkDevice, a.device)
    rows = list(ctx.db.scalars(ctx.rows(DeviceInterface, DeviceInterface.device_id == d.id).order_by(DeviceInterface.name)))
    if a.interface:
        i = service.find_interface(rows, a.interface)
        if not i:
            raise NotFound(f"{d.name} has not reported an interface called {a.interface}")
        rows = [i]
    return {"device": d.name, "device_status": d.status, "interfaces": [
        {"name": i.name, "description": i.description, "admin_up": i.admin_up, "oper_up": i.oper_up, "vlans": i.vlans[:20],
         "read_at": str(i.seen_at)} for i in rows[:40]], "total": len(rows)}


def get_vlan_information(ctx: Ctx, a: VlanArg) -> dict:
    devs = dict(ctx.db.execute(select(NetworkDevice.id, NetworkDevice.name).where(NetworkDevice.group_id == ctx.group_id)).all())
    vl = list(ctx.db.scalars(ctx.rows(Vlan, Vlan.vid == a.vlan)))
    used = [{"client": t.client.name, "path": p.kind} for t in ctx.db.scalars(ctx.rows(Transmission)) for p in t.paths if p.vlan_vid == a.vlan]
    return {"vlan": a.vlan, "configured_on": [devs.get(v.device_id) for v in vl if v.device_id], "used_by": used[:40]}


def get_wireguard_status(ctx: Ctx, a: NoArgs) -> dict:
    rows = ctx.db.execute(select(WireguardPeer, WireguardSite.name).join(WireguardSite, WireguardPeer.site_id == WireguardSite.id)
                          .where(WireguardPeer.group_id == ctx.group_id))
    return {"peers": [{"site": s, "peer": p.name, "status": p.status, "evidence": p.evidence} for p, s in rows]}


def get_monitoring_history(ctx: Ctx, a: HistoryArg) -> dict:
    q = ctx.rows(MonitoringEvent).order_by(MonitoringEvent.id.desc()).limit(500)
    key = norm(a.name)
    ev = [e for e in ctx.db.scalars(q) if not key or key in norm(e.target_name)][:a.limit]
    return {"events": [{"time": str(e.created_at), "target": e.target_name, "check": e.check_type, "from": e.old_state, "to": e.new_state,
                        "evidence": e.evidence[:300]} for e in ev]}


def validate_transmission(ctx: Ctx, a: ClientArg) -> dict:
    c, t = _tx(ctx, a.client, a.transmission)
    return {"client": c.name, "complete": t.is_complete, "verification": t.verification_state,
            "paths": [{"kind": p.kind, "verification": p.verification_state, "evidence": p.verification_evidence} for p in t.paths]}


def list_transmissions(ctx: Ctx, a: ListArg) -> dict:
    loc = _find(ctx, Location, a.location) if a.location else None
    out = []
    for t in ctx.db.scalars(ctx.rows(Transmission)):
        paths = {p.kind: p for p in t.paths}
        if (loc and t.client.location_id != loc.id) or (a.status and a.status.upper() not in {p.status for p in paths.values()}):
            continue
        out.append({"client": t.client.name, "transmission": t.name, **{k: {"status": p.status, "vlan": p.vlan_vid, "failed_at": p.failed_at or None,
                    "devices": [h.device.name if h.device else "unknown hop" for h in p.hops]} for k, p in paths.items()}})
    return {"location": loc.name if loc else None, "transmissions": out[:60], "total": len(out)}


def get_open_alerts(ctx: Ctx, a: NoArgs) -> dict:
    rows = ctx.db.scalars(ctx.rows(Alert, Alert.recovered_at.is_(None)).order_by(Alert.id.desc()).limit(40))
    return {"alerts": [{"event": EVENT_TYPES[x.event_type], "severity": x.severity, "target": x.target_name, "summary": x.summary, "affected": x.affected[:20],
                        "since": str(x.detected_at), "last_healthy": str(x.last_healthy_at) if x.last_healthy_at else None,
                        "acknowledged_by": x.acknowledged_by or None} for x in rows]}


def check_failover(ctx: Ctx, a: ClientArg) -> dict:
    from ..monitoring.correlate import assess
    from ..monitoring.worker import shared_devices
    c, t = _tx(ctx, a.client, a.transmission)
    p = {x.kind: x for x in t.paths}
    pr, bk = p.get("primary"), p.get("backup")
    f = assess(pr.status if pr else None, bk.status if bk else None, pr.failed_at if pr else "", "", shared_devices(t))
    last = ctx.db.scalar(ctx.rows(FailoverAssessment, FailoverAssessment.transmission_id == t.id).order_by(FailoverAssessment.id.desc()).limit(1))
    return {"client": c.name, "result": f.headline, "recommended_action": f.action,
            "backup_evidence": bk.status_evidence if bk else ["No backup path is recorded"],
            "last_failover_check": {"at": str(last.created_at), "result": last.headline, "backup_read_again_at_that_moment": last.backup_checked_live} if last else None}


def changes_since_healthy(ctx: Ctx, a: ClientArg) -> dict:
    c, t = _tx(ctx, a.client, a.transmission)
    out = []
    for p in t.paths:
        since = last_healthy(ctx.db, "path", p.id)
        if p.status == "HEALTHY" or not since:
            out.append({"path": p.kind, "status": p.status, "note": "It is healthy now" if p.status == "HEALTHY" else "It has never been seen healthy"})
            continue
        devs = {h.device_id for h in p.hops if h.device_id}
        names = [h.device.name for h in p.hops if h.device]
        ev = ctx.db.scalars(ctx.rows(MonitoringEvent, MonitoringEvent.created_at >= since - timedelta(minutes=2)).order_by(MonitoringEvent.id).limit(300))
        edits = ctx.db.scalars(select(AuditLog).where(AuditLog.group_id == ctx.group_id, AuditLog.created_at >= since,
                                                      AuditLog.action.in_(("create", "update", "delete"))).order_by(AuditLog.id).limit(300))
        out.append({"path": p.kind, "status": p.status, "last_healthy": str(since), "events": [
            f"{e.created_at:%Y-%m-%d %H:%M} {e.target_name}: {e.old_state} to {e.new_state} ({e.evidence[:160]})" for e in ev
            if (e.target_type == "path" and e.target_id == p.id) or any(e.target_name.startswith(n) for n in names)][:25],
            "record_changes": [f"{x.created_at:%Y-%m-%d %H:%M} {x.username} {x.action} {x.object_type}" for x in edits
                               if (x.object_type == "transmissions" and x.object_id == t.id) or (x.object_type == "network_devices" and x.object_id in devs)][:15]})
    return {"client": c.name, "paths": out}


def get_groups_overview(ctx: Ctx, a: NoArgs) -> dict:
    """All groups of this user. Row-level security already limits what the query can return."""
    names = dict(ctx.db.execute(select(Group.id, Group.name)).all())
    count: dict[int, dict[str, int]] = {}
    for g, s, n in ctx.db.execute(select(TransmissionPath.group_id, TransmissionPath.status, func.count()).group_by(TransmissionPath.group_id, TransmissionPath.status)):
        count.setdefault(g, {})[s] = n
    return {"groups": [{"group": n, "paths_by_status": count.get(g, {})} for g, n in names.items()]}


class FindArg(Args):
    query: str = Field(description="Words to look for", max_length=200)


class IncidentArg(Args):
    days: int = Field(30, ge=1, le=3650, description="How many days back, by the date it happened")
    status: str = Field("", description="open, investigating or resolved; empty for all", max_length=16)


def search_information(ctx: Ctx, a: FindArg) -> dict:
    from ..api.workspace import search_text
    from ..services import meaning
    found = search_text(ctx.db, ctx.group_id, a.query, 8)
    return {"found": found + [x for x in meaning.search(ctx.db, ctx.group_id, a.query, 5) if not any(y["kind"] == x["kind"] and y["id"] == x["id"] for y in found)]}


def get_device_card(ctx: Ctx, a: DeviceArg) -> dict:
    from ..services import answers
    return {"card": answers.card(ctx.db, _find(ctx, NetworkDevice, a.device))}


class DiagnoseArg(Args):
    device: str = Field("", description="Name of the device; empty for the whole network", max_length=120)


def diagnose(ctx: Ctx, a: DiagnoseArg) -> dict:
    from ..services import diagnose as d
    if a.device:
        return {"findings": d.device(ctx.db, _find(ctx, NetworkDevice, a.device))}
    return {"findings": d.network(ctx.db, ctx.db.get(Group, ctx.group_id), list(ctx.db.scalars(ctx.rows(NetworkDevice).order_by(NetworkDevice.name))))}


def list_groups(ctx: Ctx, a: NoArgs) -> dict:
    devices: dict[int, list[str]] = {}
    for d in ctx.db.scalars(ctx.rows(NetworkDevice, NetworkDevice.device_group_id.is_not(None))):
        devices.setdefault(d.device_group_id, []).append(d.name)
    sites = dict(ctx.db.execute(select(Location.id, Location.name).where(Location.group_id == ctx.group_id)).all())
    return {"groups": [{"name": g.name, "code": g.code, "description": g.description, "location": sites.get(g.location_id, ""), "devices": devices.get(g.id, [])[:60]} for g in ctx.db.scalars(ctx.rows(DeviceGroup).limit(100))]}


def list_incidents(ctx: Ctx, a: IncidentArg) -> dict:
    q = ctx.rows(Incident, Incident.occurred_at >= now() - timedelta(days=a.days)).order_by(Incident.occurred_at.desc()).limit(30)
    if a.status:
        q = q.where(Incident.status == a.status.lower())
    rows = list(ctx.db.scalars(q))
    ups: dict[int, list[str]] = {}
    for u in ctx.db.scalars(ctx.rows(IncidentUpdate, IncidentUpdate.incident_id.in_([i.id for i in rows])).order_by(IncidentUpdate.id)):
        ups.setdefault(u.incident_id, []).append(f"{u.created_at:%Y-%m-%d %H:%M} {u.text[:200]}")
    return {"incidents": [{"title": i.title, "happened": f"{i.occurred_at:%Y-%m-%d %H:%M} UTC", "status": i.status, "severity": i.severity,
                           "description": i.description[:500], "updates": ups.get(i.id, [])[-5:]} for i in rows]}


def list_reminders(ctx: Ctx, a: NoArgs) -> dict:
    rows = ctx.db.scalars(ctx.rows(Reminder, Reminder.status.in_(("pending", "due"))).order_by(Reminder.due_at).limit(40))
    return {"reminders": [{"title": r.title, "kind": r.kind, "due": f"{r.due_at:%Y-%m-%d %H:%M} UTC", "status": r.status, "repeat": r.repeat,
                           "description": r.description[:300]} for r in rows]}


def missing_information(ctx: Ctx, a: NoArgs) -> dict:
    from ..services.facts import missing
    rows = missing(ctx.db, ctx.group_id)
    return {"missing": [{"kind": r["kind"], "name": r["name"], "missing": r["missing"]} for r in rows[:60]], "total": len(rows)}


def list_registered(ctx: Ctx, a: NoArgs) -> dict:
    """Inventory by name: what the user has entered so far."""
    def names(m, col=None):
        return list(ctx.db.scalars(select(col if col is not None else m.name).where(m.group_id == ctx.group_id).order_by(m.id).limit(100)))
    peers = ctx.db.execute(select(WireguardPeer, WireguardSite.name).join(WireguardSite, WireguardPeer.site_id == WireguardSite.id).where(WireguardPeer.group_id == ctx.group_id))
    return {"customers_and_branches": names(Client), "locations": names(Location), "organizations": names(Organization), "devices": names(NetworkDevice),
            "lans": names(Lan, Lan.cidr), "services": names(NetworkService), "notes": names(Note, Note.title), "documents": names(Document, Document.filename),
            "wireguard_peers": [{"site": s, "peer": p.name, "allowed_ips": p.allowed_ips, "endpoint": p.endpoint, "status": p.status} for p, s in peers]}


def prepare_voice_record(ctx: Ctx, a: TextArg) -> dict:
    from .extract import extract
    ctx.extraction = extract(ctx.db, check_group(ctx.db, ctx.user, ctx.group_id), a.text)
    return {"prepared": ctx.extraction, "saved": False, "next": "The user must review and confirm it on the Teach by voice page"}


def prepare_excel_import(ctx: Ctx, a: NoArgs) -> dict:
    jobs = ctx.db.scalars(ctx.rows(ImportJob, ImportJob.status == "preview").order_by(ImportJob.id.desc()).limit(5))
    return {"how": "Download the template on the Excel import page, fill it, upload it, check the preview, then confirm.",
            "waiting_for_confirmation": [{"file": j.filename, "rows": j.total_rows, "valid": j.valid_rows} for j in jobs]}


def get_service_checks(ctx: Ctx, a: ListArg) -> dict:
    q = ctx.rows(ServiceCheck, *([ServiceCheck.state == a.status.upper()] if a.status else [])).order_by(ServiceCheck.name).limit(60)
    return {"checks": [{"name": c.name, "kind": c.kind, "host": c.host, "port": c.port, "state": c.state if c.enabled else "OFF", "evidence": c.evidence, "response_ms": c.response_ms,
                        "last_checked": c.last_checked_at, "last_success": c.last_success_at} for c in ctx.db.scalars(q)]}


def get_certificates(ctx: Ctx, a: NoArgs) -> dict:
    q = ctx.rows(Certificate, Certificate.is_current).order_by(Certificate.not_after).limit(60)
    return {"certificates": [{"host": c.host, "port": c.port, "subject": c.subject, "issuer": c.issuer, "valid_until": c.not_after, "days_left": (c.not_after - now()).days,
                              "chain_trusted": c.chain_ok,
                              "host_name_matches": c.hostname_ok, "encryption": c.grade, "problem": c.chain_error} for c in ctx.db.scalars(q)]}


def get_interface_traffic(ctx: Ctx, a: InterfaceArg) -> dict:
    d = _find(ctx, NetworkDevice, a.device)
    since, s = now() - timedelta(hours=24), InterfaceSample
    out = []
    for i in ctx.db.scalars(select(DeviceInterface).where(DeviceInterface.device_id == d.id).order_by(DeviceInterface.name)):
        if a.interface and service._ifname(a.interface) != service._ifname(i.name):
            continue
        avg_rx, avg_tx, max_rx, max_tx, err, drop = ctx.db.execute(select(func.avg(s.rx_bps), func.avg(s.tx_bps), func.max(s.rx_bps), func.max(s.tx_bps), func.sum(s.errors), func.sum(s.discards))
                                                                   .where(s.device_id == d.id, s.interface_name == i.name, s.at >= since)).one()
        if a.interface or i.rx_bps or i.tx_bps or avg_rx:
            def mb(v):
                return None if v is None else round(float(v) / 1e6, 2)
            out.append({"interface": i.name, "speed_mbps": mb(i.speed_bps), "now_in_mbps": mb(i.rx_bps), "now_out_mbps": mb(i.tx_bps), "day_average_in_mbps": mb(avg_rx),
                        "day_average_out_mbps": mb(avg_tx), "day_peak_in_mbps": mb(max_rx), "day_peak_out_mbps": mb(max_tx), "day_errors": int(err or 0), "day_discards": int(drop or 0)})
    return {"device": d.name, "last_read": d.collected_at, "interfaces": sorted(out, key=lambda x: -(x["day_peak_in_mbps"] or 0) - (x["day_peak_out_mbps"] or 0))[:30]}


def search_syslog(ctx: Ctx, a: SyslogArg) -> dict:
    q = ctx.rows(SyslogMessage, SyslogMessage.at >= now() - timedelta(hours=a.hours), SyslogMessage.severity <= a.max_severity)
    if a.device:
        q = q.where(SyslogMessage.device_id == _find(ctx, NetworkDevice, a.device).id)
    if a.text:
        q = q.where(SyslogMessage.message.icontains(a.text, autoescape=True))
    names = dict(ctx.db.execute(select(NetworkDevice.id, NetworkDevice.name).where(NetworkDevice.group_id == ctx.group_id)).all())
    return {"messages": [{"at": m.at, "device": names.get(m.device_id), "severity": SEVERITY[m.severity], "program": m.program, "text": m.message[:300]}
                         for m in ctx.db.scalars(q.order_by(SyslogMessage.id.desc()).limit(40))]}


REGISTRY: dict[str, tuple[Callable[[Ctx, Any], dict], type[Args], str]] = {
    "search_client": (search_client, SearchArg, "Find clients by part of a name, code or location"),
    "get_client_details": (get_client_details, ClientArg, "Location, code and transmission summary of one client"),
    "get_group_topology": (get_group_topology, NoArgs, "All devices and links of the selected group"),
    "get_primary_transmission": (get_primary_transmission, ClientArg, "Primary path of a client with hops, VLAN, status and evidence"),
    "get_backup_transmission": (get_backup_transmission, ClientArg, "Backup path of a client with hops, VLAN, status and evidence"),
    "get_device_status": (get_device_status, DeviceArg, "Live status, model, version and uptime of a device"),
    "get_interface_status": (get_interface_status, InterfaceArg, "Port status on a device"),
    "get_vlan_information": (get_vlan_information, VlanArg, "Where a VLAN is configured and which clients use it"),
    "get_wireguard_status": (get_wireguard_status, NoArgs, "WireGuard tunnel status of the group's sites"),
    "get_monitoring_history": (get_monitoring_history, HistoryArg, "Recent state changes such as outages and recoveries"),
    "list_transmissions": (list_transmissions, ListArg, "All transmissions of the group, optionally for one location or one status"),
    "get_open_alerts": (get_open_alerts, NoArgs, "Current problems: failed paths, devices, interfaces and the affected clients"),
    "check_failover": (check_failover, ClientArg, "Whether a client's backup works, compared with the primary, and the recommended next action"),
    "changes_since_healthy": (changes_since_healthy, ClientArg, "What changed on a client's paths since they were last healthy"),
    "get_groups_overview": (get_groups_overview, NoArgs, "Path status counts of every group the user can see"),
    "search_information": (search_information, FindArg, "Search the user's notes, documents, incidents and network services by words"),
    "list_incidents": (list_incidents, IncidentArg, "Incidents the user reported, with date, status and updates"),
    "list_reminders": (list_reminders, NoArgs, "Open reminders and follow-ups with their due dates"),
    "missing_information": (missing_information, NoArgs, "What is still missing in transmission plans, devices and WireGuard sites"),
    "get_device_card": (get_device_card, DeviceArg, "Everything stored about one device: address, status, software, ports, connections, backup and what is missing"),
    "diagnose": (diagnose, DiagnoseArg, "Likely cause of a problem with evidence, other causes and the next checks, for one device or the whole network"),
    "list_groups": (list_groups, NoArgs, "Groups of devices with code, description, location and members"),
    "list_registered": (list_registered, NoArgs, "Everything the user has registered: branches, devices, LANs, services, WireGuard peers, notes, documents"),
    "get_service_checks": (get_service_checks, ListArg, "Results of ping, TCP, HTTP, HTTPS, TLS, DNS and NTP checks, optionally with one status"),
    "get_certificates": (get_certificates, NoArgs, "TLS certificates with expiry, chain and encryption results"),
    "get_interface_traffic": (get_interface_traffic, InterfaceArg, "Current traffic and the last 24 hours of a device's ports, with errors and discards"),
    "search_syslog": (search_syslog, SyslogArg, "Log messages that devices sent"),
    "validate_transmission": (validate_transmission, ClientArg, "What is confirmed and what is not confirmed about a client's paths"),
    "prepare_voice_record": (prepare_voice_record, TextArg, "Prepare (not save) a transmission record when the user describes a new path"),
    "prepare_excel_import": (prepare_excel_import, NoArgs, "How to import from Excel and which imports wait for confirmation"),
}


def specs() -> list[dict]:
    out = []
    for name, (_, model, desc) in REGISTRY.items():
        s = model.model_json_schema()
        out.append({"type": "function", "function": {"name": name, "description": desc, "parameters": {
            "type": "object", "properties": s.get("properties", {}), "required": s.get("required", [])}}})
    return out


# For the Agent page. Thirty descriptions are 3000 words that a model on a processor reads for a minute; these cover what a question there can need.
FEW = {"search_information": "Search notes, documents and records for words", "get_device_card": "Everything stored about one device", "diagnose": "Why a device or the network is down or slow: findings, cause, next checks",
       "list_groups": "Groups and sites with their devices", "list_registered": "Registered services, people, incidents and other records", "get_client_details": "One customer with its transmissions",
       "check_failover": "Whether the backup of a customer works", "get_open_alerts": "Current outages and affected customers", "get_interface_traffic": "Traffic of a port"}


def few() -> list[dict]:
    """The same tools with short descriptions."""
    def plain(x):
        if isinstance(x, dict):
            return {k: plain(v) for k, v in x.items() if k not in ("title", "description", "default", "maxLength", "additionalProperties") or isinstance(v, dict) and k in ("title", "description")}
        return [plain(v) for v in x] if isinstance(x, list) else x
    return [{"type": "function", "function": {"name": f["function"]["name"], "description": FEW[f["function"]["name"]], "parameters": plain(f["function"]["parameters"])}} for f in specs() if f["function"]["name"] in FEW]


def call(ctx: Ctx, name: str, args: Any) -> dict:
    check_group(ctx.db, ctx.user, ctx.group_id)
    entry = REGISTRY.get(name)
    if not entry:
        return {"error": f"Unknown tool {name}"}
    fn, model, _ = entry
    try:
        result = fn(ctx, model.model_validate(args or {}))
    except NotFound as e:
        result = {"error": str(e)}
    except ValidationError as e:
        result = {"error": "Invalid arguments: " + "; ".join(f"{'.'.join(map(str, x['loc']))}: {x['msg']}" for x in e.errors())}
    except (AIError, HTTPException) as e:
        result = {"error": str(getattr(e, "detail", e))}
    result = clean(result)  # nothing that looks like a password or key reaches the model
    audit(ctx.db, ctx.user, "ai_tool", group_id=ctx.group_id, tool=name, args=clean(args) if isinstance(args, dict) else {}, ok="error" not in result)
    ctx.db.commit()
    return result
