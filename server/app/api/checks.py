"""Service checks, certificates, the collection schedule, stored measurements and syslog."""
from datetime import datetime, timedelta

from fastapi import APIRouter, HTTPException
from sqlalchemy import BigInteger, Float, cast, func, select, text

from ..auth.deps import DB, Admin, Engineer, Viewer, check_group, owned
from ..checks import tls
from ..checks.net import resolve
from ..checks.runners import DEFAULT_PORT
from ..checks.service import run_check
from ..core import runtime
from ..core.config import get_settings
from ..core.net import is_authorized
from ..core.once import OnceRoute
from ..core.ratelimit import limiter
from ..models import (
    Certificate,
    CollectionJob,
    DeviceInterface,
    Group,
    InterfaceSample,
    Measurement,
    NetworkDevice,
    NetworkService,
    ServiceCheck,
    SyslogMessage,
    now,
)
from ..monitoring import scheduler
from ..schemas.api import CheckIn, TelnetIn
from ..services.audit import audit, diff, row_dict
from ..syslog.parse import SEVERITY
from .crud import check_refs, flush

router = APIRouter(route_class=OnceRoute)
MAX_CHECKS = 500


# ---------------------------------------------------------------- service checks
@router.get("/checks", tags=["checks"])
def checks(group_id: int, db: DB, user: Viewer, kind: str = "") -> list[dict]:
    check_group(db, user, group_id)
    q = select(ServiceCheck).where(ServiceCheck.group_id == group_id).order_by(ServiceCheck.name)
    return [row_dict(c) for c in db.scalars(q.where(ServiceCheck.kind == kind) if kind else q)]


@router.post("/checks", status_code=201, tags=["checks"])
def create_check(group_id: int, body: CheckIn, db: DB, user: Engineer) -> dict:
    check_group(db, user, group_id)
    data = body.model_dump()
    check_refs(db, user, data, group_id)
    if (db.scalar(select(func.count()).select_from(ServiceCheck).where(ServiceCheck.group_id == group_id)) or 0) >= MAX_CHECKS:
        raise HTTPException(409, f"A network can have at most {MAX_CHECKS} checks")
    c = ServiceCheck(group_id=group_id, owner_id=user.id, **data)
    db.add(c)
    flush(db, "check")
    audit(db, user, "create", c, after=row_dict(c))
    db.commit()
    return row_dict(c)


@router.get("/checks/{cid}", tags=["checks"])
def one_check(cid: int, db: DB, user: Viewer) -> dict:
    c = owned(db, user, ServiceCheck, cid)
    j = db.scalar(select(CollectionJob).where(CollectionJob.target_type == "check", CollectionJob.target_id == cid))
    return {**row_dict(c), "job": row_dict(j) if j else None}


@router.put("/checks/{cid}", tags=["checks"])
def update_check(cid: int, body: CheckIn, db: DB, user: Engineer) -> dict:
    c = owned(db, user, ServiceCheck, cid)
    data, before = body.model_dump(), row_dict(c)
    check_refs(db, user, data, c.group_id)
    if (data["kind"], data["host"], data["port"], data["options"]) != (c.kind, c.host, c.port, c.options):  # old results belong to something else
        c.state, c.evidence, c.details, c.response_ms = "UNKNOWN", "Not checked with these settings yet", {}, None
    for k, v in data.items():
        setattr(c, k, v)
    flush(db, "check")
    audit(db, user, "update", c, changes=diff(before, row_dict(c)))
    db.commit()
    return row_dict(c)


@router.delete("/checks/{cid}", status_code=204, tags=["checks"])
def delete_check(cid: int, db: DB, user: Engineer) -> None:
    c = owned(db, user, ServiceCheck, cid)
    audit(db, user, "delete", c, before=row_dict(c))
    scheduler.forget(db, "check", cid)
    db.delete(c)
    db.commit()


@router.post("/checks/{cid}/run", tags=["checks"])
def run_now(cid: int, db: DB, user: Engineer) -> dict:
    limiter.hit(f"check:{cid}", 10, 60)
    c = owned(db, user, ServiceCheck, cid)
    who, group = scheduler.owner("web"), c.group_id
    job = scheduler.claim(db, "check", cid, group, who)
    if not job:
        raise HTTPException(409, "This check is running already")
    ok, text_ = False, "Interrupted"
    try:
        ok, text_ = run_check(db, cid)
    finally:
        db.rollback()
        scheduler.finish(db, job, who, ok, "" if ok else text_)
    db.expire_all()
    return row_dict(owned(db, user, ServiceCheck, cid))


# ---------------------------------------------------------------- certificates
@router.get("/certificates", tags=["checks"])
def certificates(group_id: int, db: DB, user: Viewer, include_old: bool = False) -> list[dict]:
    check_group(db, user, group_id)
    q = select(Certificate).where(Certificate.group_id == group_id).order_by(Certificate.is_current.desc(), Certificate.not_after)
    t = now()
    return [{**row_dict(c), "days_left": int((c.not_after - t).total_seconds() // 86400)} for c in db.scalars(q if include_old else q.where(Certificate.is_current))]


@router.post("/certificates/discover", tags=["checks"])
def discover(group_id: int, db: DB, user: Engineer) -> dict:
    """Looks for TLS on the usual ports of addresses that are already recorded. It never scans a range."""
    limiter.hit(f"discover:{group_id}", 3, 300)
    g = check_group(db, user, group_id)
    nets = list(g.authorized_networks)
    hosts: dict[str, tuple[str, int | None]] = {}
    for d in db.scalars(select(NetworkDevice).where(NetworkDevice.group_id == group_id, NetworkDevice.mgmt_address.is_not(None))):
        hosts.setdefault(d.mgmt_address, (d.name, d.id))
    for s in db.scalars(select(NetworkService).where(NetworkService.group_id == group_id, NetworkService.address != "")):
        hosts.setdefault(s.address, (s.name, s.device_id))
    have = {(c.host, c.port or DEFAULT_PORT.get(c.kind)) for c in db.scalars(select(ServiceCheck).where(ServiceCheck.group_id == group_id, ServiceCheck.kind.in_(("tls", "https"))))}
    db.commit()
    from concurrent.futures import ThreadPoolExecutor
    jobs = [(h, p) for h in list(hosts)[:60] for p in tls.PORTS]

    def look(job: tuple[str, int]) -> dict | None:
        host, port = job
        try:
            c = tls.inspect(resolve(host, lambda a: is_authorized(a, nets)), port, host, 2)
        except Exception:
            return None  # nothing there, no TLS, or not approved
        return {"host": host, "port": port, "service": tls.PORTS[port], "name": hosts[host][0], "device_id": hosts[host][1], "subject": c["subject"], "not_after": c["not_after"].isoformat(),
                "chain_ok": c["chain_ok"], "monitored": (host, port) in have}
    with ThreadPoolExecutor(20) as pool:
        found = [r for r in pool.map(look, jobs) if r]
    blocked = sum(not _reachable(h, nets) for h in hosts)
    return {"found": found, "addresses": len(hosts), "not_approved": blocked, "ports": list(tls.PORTS)}


def _reachable(host: str, nets: list[str]) -> bool:
    try:
        resolve(host, lambda a: is_authorized(a, nets))
        return True
    except Exception:
        return False


# ---------------------------------------------------------------- schedule
@router.get("/schedule", tags=["monitoring"])
def schedule(group_id: int, db: DB, user: Viewer) -> dict:
    check_group(db, user, group_id)
    names = {("device", i): n for i, n in db.execute(select(NetworkDevice.id, NetworkDevice.name).where(NetworkDevice.group_id == group_id))}
    names |= {("check", i): n for i, n in db.execute(select(ServiceCheck.id, ServiceCheck.name).where(ServiceCheck.group_id == group_id))}
    t = now()
    rows = [{**{k: v for k, v in row_dict(j).items() if k != "lease_owner"}, "name": names.get((j.target_type, j.target_id), "?"), "running": bool(j.lease_until and j.lease_until > t),
             "stale": bool(j.next_run_at and (not j.last_success_at or t - j.last_success_at > timedelta(seconds=max(300, j.interval_seconds * 5))))}
            for j in db.scalars(select(CollectionJob).where(CollectionJob.group_id == group_id).order_by(CollectionJob.next_run_at))]
    return {"summary": scheduler.summary(db, group_id), "jobs": rows}


# ---------------------------------------------------------------- measurements
SPANS = {"6h": (timedelta(hours=6), 300), "24h": (timedelta(hours=24), 900), "7d": (timedelta(days=7), 3600), "30d": (timedelta(days=30), 14400), "90d": (timedelta(days=90), 43200)}


def _span(span: str) -> tuple[datetime, int]:
    if span not in SPANS:
        raise HTTPException(422, f"span must be one of {', '.join(SPANS)}")
    return now() - SPANS[span][0], SPANS[span][1]


def _bucket(col, seconds: int):
    return cast(func.floor(func.extract("epoch", col) / seconds) * seconds, BigInteger)


def _series(db, target_type: str, target_id: int, span: str) -> dict:
    since, step = _span(span)
    b = _bucket(Measurement.at, step).label("t")
    q = (select(Measurement.metric, b, func.avg(Measurement.value), func.min(Measurement.value), func.max(Measurement.value))
         .where(Measurement.target_type == target_type, Measurement.target_id == target_id, Measurement.at >= since).group_by(Measurement.metric, text("t")).order_by(text("t")))
    out: dict[str, list] = {}
    for metric, t, avg, low, high in db.execute(q):
        out.setdefault(metric, []).append({"t": t, "avg": round(avg, 2), "min": round(low, 2), "max": round(high, 2)})
    return {"step": step, "metrics": out}


@router.get("/checks/{cid}/history", tags=["checks"])
def check_history(cid: int, db: DB, user: Viewer, span: str = "24h") -> dict:
    owned(db, user, ServiceCheck, cid)
    return _series(db, "check", cid, span)


@router.get("/devices/{did}/history", tags=["devices"])
def device_history(did: int, db: DB, user: Viewer, span: str = "24h") -> dict:
    owned(db, user, NetworkDevice, did)
    return _series(db, "device", did, span)


@router.get("/devices/{did}/interfaces/{iid}/history", tags=["devices"])
def interface_history(did: int, iid: int, db: DB, user: Viewer, span: str = "24h") -> dict:
    owned(db, user, NetworkDevice, did)
    i = db.get(DeviceInterface, iid)
    if not i or i.device_id != did:
        raise HTTPException(404, "DeviceInterface not found")
    since, step = _span(span)
    b, s = _bucket(InterfaceSample.at, step).label("t"), InterfaceSample
    q = (select(b, cast(func.avg(s.rx_bps), Float), cast(func.avg(s.tx_bps), Float), func.max(s.rx_bps), func.max(s.tx_bps), func.sum(s.errors), func.sum(s.discards), func.bool_and(s.oper_up))
         .where(s.device_id == did, s.interface_name == i.name, s.at >= since).group_by(text("t")).order_by(text("t")))

    def n(v):
        return None if v is None else int(v)
    return {"step": step, "name": i.name, "speed_bps": i.speed_bps,
            "points": [{"t": t, "rx": n(rx), "tx": n(tx), "rx_max": n(rm), "tx_max": n(tm), "errors": n(e), "discards": n(d), "up": up} for t, rx, tx, rm, tm, e, d, up in db.execute(q)]}


# ---------------------------------------------------------------- Telnet approval
@router.post("/devices/{did}/telnet-approval", tags=["devices"])
def telnet_approval(did: int, body: TelnetIn, db: DB, user: Admin) -> dict:
    """Telnet needs two decisions of an administrator: the isolated network of the group, and this device."""
    from ..discovery.collector import is_isolated
    d = owned(db, user, NetworkDevice, did)
    g = db.get(Group, d.group_id)
    if body.approved and (not d.mgmt_address or not is_isolated(d.mgmt_address, g.telnet_networks)):
        raise HTTPException(409, "First add the device's private address to the isolated management networks of its group")
    d.telnet_approved_for, d.telnet_approved_by = (d.mgmt_address, user.username) if body.approved else ("", "")
    audit(db, user, "telnet_approved" if body.approved else "telnet_revoked", d, address=d.mgmt_address, reason=body.reason)
    db.commit()
    return {"approved": bool(d.telnet_approved_for), "by": d.telnet_approved_by}


# ---------------------------------------------------------------- syslog
@router.get("/syslog", tags=["syslog"])
def syslog(group_id: int, db: DB, user: Viewer, device_id: int | None = None, max_severity: int = 7, q: str = "", before_id: int | None = None, limit: int = 200) -> list[dict]:
    check_group(db, user, group_id)
    s = select(SyslogMessage, NetworkDevice.name).join(NetworkDevice, NetworkDevice.id == SyslogMessage.device_id).where(SyslogMessage.group_id == group_id)
    if device_id is not None:
        owned(db, user, NetworkDevice, device_id, group_id)
        s = s.where(SyslogMessage.device_id == device_id)
    if max_severity < 7:
        s = s.where(SyslogMessage.severity <= max_severity)
    if q.strip():
        s = s.where(SyslogMessage.message.icontains(q.strip()[:200], autoescape=True))
    if before_id:
        s = s.where(SyslogMessage.id < before_id)
    rows = db.execute(s.order_by(SyslogMessage.id.desc()).limit(min(max(limit, 1), 500)))
    return [{**row_dict(m), "device": n, "severity_name": SEVERITY[m.severity]} for m, n in rows]


@router.get("/syslog/status", tags=["syslog"])
def syslog_status(db: DB, user: Viewer) -> dict:
    on, w = get_settings().syslog_enabled, runtime.read(db, "syslog")
    running = bool(on and w and now() - datetime.fromisoformat(w["at"]) < timedelta(minutes=2))
    out = {"enabled": on, "running": running}
    return {**out, **{k: w[k] for k in ("stored", "dropped", "known_sources", "ambiguous", "unknown")}} if w and user.role.name == "admin" else out


