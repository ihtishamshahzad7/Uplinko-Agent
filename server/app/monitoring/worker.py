"""Background monitoring. Run with: python -m app.monitoring.worker

It only reads. It never changes a device and never moves traffic between primary and backup.
"""
import logging
import signal
import threading
import time
from collections import Counter
from concurrent.futures import Future, ThreadPoolExecutor
from datetime import timedelta
from pathlib import Path

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from .. import connectors
from ..alerts.engine import affected_clients, close_orphans, sync
from ..checks.service import run_check
from ..connectors.base import AuthError, ConnectorError, FingerprintMismatch
from ..core import runtime
from ..core.config import get_settings
from ..core.redact import setup_logging
from ..database.session import system_session
from ..discovery.collector import build_target, config_for, store
from ..integrations import librenms
from ..models import (
    Alert,
    Conversation,
    DeviceInterface,
    FailoverAssessment,
    InterfaceSample,
    Measurement,
    MonitoringCheck,
    MonitoringConfig,
    MonitoringEvent,
    NetworkDevice,
    ServiceCheck,
    StatusHistory,
    SyslogMessage,
    Transmission,
    TransmissionPath,
    UserSession,
    Vlan,
    WireguardPeer,
    WireguardSite,
    now,
)
from ..services import links, reminders
from ..transmission.service import find_interface, verify_group
from ..wireguard.status import update_peers
from . import scheduler
from .correlate import HopState, PathInput, PathResult, PortState, assess, device_state, is_stale, path_state
from .recorder import last_healthy, record
from .scheduler import Job

log = logging.getLogger("uplinko.worker")
stop = threading.Event()
HEARTBEAT = Path("/tmp/uplinko-worker.heartbeat")  # noqa: S108 - container-local liveness file


def tunnel_state(db: Session, site_id: int | None) -> str | None:
    if not site_id:
        return None
    states = list(db.scalars(select(WireguardPeer.status).where(WireguardPeer.site_id == site_id)))
    if not states:
        return None
    return "HEALTHY" if "HEALTHY" in states else "DOWN" if all(s == "DOWN" for s in states) else "UNKNOWN"


# ---------------------------------------------------------------- devices
def poll_device(device_id: int, full: bool) -> tuple[bool, str, bool]:
    """Reads one device and records the result. Returns (answered, error, login refused)."""
    with system_session() as db:
        dev = db.get(NetworkDevice, device_id)
        if not dev:
            return False, "The device was deleted", False
        cfg, refused = config_for(db, dev.group_id), False
        retries, threshold = cfg.retries if dev.retries is None else dev.retries, cfg.down_after_failures
        error, ok, blocked, ping = "", False, "", None
        address, method = dev.mgmt_address, dev.access_method
        full = full or dev.collected_at is None
        try:
            target = build_target(db, dev)
        except (ConnectorError, RuntimeError) as e:
            blocked = str(e)
        db.commit()
        if not blocked:
            for attempt in range(retries + 1):
                try:
                    facts = connectors.collect(method, target, full)
                    store(db, dev, facts)
                    ok = True
                    break
                except (AuthError, FingerprintMismatch) as e:
                    refused, blocked = isinstance(e, AuthError), str(e)  # it answered, so this is not an outage, and retrying could lock the account
                    break
                except ConnectorError as e:
                    error = str(e)
                    if attempt < retries:
                        stop.wait(1)
            if not ok and not blocked and method != "ping" and address:
                ping = connectors.icmp(address)
        prev = db.scalar(select(MonitoringCheck).where(MonitoringCheck.target_type == "device", MonitoringCheck.target_id == dev.id,
                                                       MonitoringCheck.check_type == "management"))
        tunnel = tunnel_state(db, dev.site_id)
        if blocked:
            state, ev, passed = "UNKNOWN", blocked, None
        else:
            failures = 0 if ok else (prev.consecutive_failures if prev else 0) + 1
            state, ev = device_state(ok, failures, threshold, tunnel, error, ping)
            passed = ok
        apply_device_state(db, dev, state, ev, passed, bool(blocked), tunnel)
        db.commit()
        return ok, blocked or error, refused


def run_job(job: Job, who: str) -> None:
    """One scheduled or requested collection. The lease is always returned, whatever happens."""
    ok, error, refused = False, "", False
    try:
        if job.target_type == "device":
            with system_session() as db:
                every = config_for(db, job.group_id).full_collect_every
            ok, error, refused = poll_device(job.target_id, job.runs % every == 0)
        else:
            with system_session() as db:
                ok, error = run_check(db, job.target_id)
    except Exception as e:
        log.exception("%s %s failed", job.target_type, job.target_id)
        error = f"Internal error ({type(e).__name__}); see the worker log"
    with system_session() as db:
        scheduler.finish(db, job, who, ok, "" if ok else error, backoff=refused)


def poll_fresh(device_id: int, group_id: int) -> None:
    """Reads a device now. If it is being read already, waits for that reading instead of starting a second one."""
    who, started = scheduler.owner("evaluate"), time.monotonic()
    while time.monotonic() - started < 60 and not stop.is_set():
        with system_session() as db:
            job = scheduler.claim(db, "device", device_id, group_id, who)
        if job:
            if time.monotonic() - started < 0.5:
                ok, error, refused = poll_device(device_id, True)
            else:  # somebody else has just finished
                ok, error, refused = True, "", False
            with system_session() as db:
                scheduler.finish(db, job, who, ok, error, backoff=refused)
            return
        stop.wait(0.5)


def apply_device_state(db: Session, dev: NetworkDevice, state: str, ev: str, passed: bool | None, blocked: bool, tunnel: str | None) -> None:
    dev.status, dev.status_evidence, dev.status_checked_at = state, ev, now()
    record(db, dev.group_id, "device", dev.id, dev.name, "management", state, ev, ok=passed)
    ctx = {"device_id": dev.id, "location_id": dev.location_id}
    users = affected_clients(db, dev.id)
    down = {"DOWN": True, "HEALTHY": False, "DEGRADED": False}.get(state)
    b = links.backup_text(db, dev) if down else ""
    if b:
        ev = f"{ev}; Recorded backup: {b}"
    sync(db, dev.group_id, "device_unavailable", "device", dev.id, dev.name, down, "critical" if users else "major",
         f"{dev.name} does not answer" + (f". Backup: {b}" if b else ""), ev, affected=users, **ctx)
    failed = True if blocked or state == "DEGRADED" or (state == "UNKNOWN" and tunnel == "DOWN") else False if state == "HEALTHY" else None
    sync(db, dev.group_id, "monitoring_failed", "device", dev.id, dev.name, failed, "minor", f"{dev.name} cannot be read", ev, affected=users, **ctx)
    sync(db, dev.group_id, "stale_data", "device", dev.id, dev.name, False, evidence="Checked again")


# ---------------------------------------------------------------- paths
def lan_probe(db: Session, path: TransmissionPath) -> tuple[bool | None, str]:
    """Ping the client LAN from the first MikroTik on the path, if a test address is recorded."""
    if not path.lan_probe_ip or not config_for(db, path.group_id).lan_test_enabled:
        return None, ""
    dev = next((h.device for h in path.hops if h.device and h.device.access_method in ("api", "api-ssl") and h.device.status == "HEALTHY"), None)
    if not dev:
        return None, ""
    from ..connectors.mikrotik.connector import ping_from_router
    try:
        target, tls, name = build_target(db, dev), dev.access_method == "api-ssl", dev.name
        db.commit()
        sent, got = ping_from_router(target, tls, path.lan_probe_ip)
        return (got > 0 if sent else None), name
    except (ConnectorError, RuntimeError, ValueError) as e:
        log.info("LAN test from %s not possible: %s", dev.name, e)
        return None, ""


def evaluate_path(db: Session, path: TransmissionPath, t: Transmission) -> PathResult:
    """Judge one complete path from everything its devices reported, then record state, history and alerts."""
    client = t.client
    name = f"{client.name} {'' if t.name == 'Main' else t.name + ' '}({path.kind})"
    ping = lan_probe(db, path)
    cfg, ts = config_for(db, path.group_id), now()
    lan_check = None
    if ping[0] is not None:
        lan_check = record(db, path.group_id, "path", path.id, name, "lan_reachability", "HEALTHY" if ping[0] else "DEGRADED",
                           f"Ping {path.lan_probe_ip} from {ping[1]}: {'answered' if ping[0] else 'no answer'}", ok=ping[0], main=False)
    hops, vlan_missing, vlan_seen, route_missing, route_ok, tunnels = [], [], False, [], False, set()
    for h in path.hops:
        d = h.device
        if not d:
            continue
        monitored = d.polling_enabled and d.access_method != "none"
        status = "STALE" if is_stale(d.status_checked_at, ts, stale_after(d.poll_interval_seconds, cfg)) else d.status
        ifaces = list(db.scalars(select(DeviceInterface).where(DeviceInterface.device_id == d.id)))
        ports = []
        for port in dict.fromkeys(filter(None, (h.ingress_interface, h.egress_interface))):
            i = find_interface(ifaces, port)
            ports.append(PortState(d.name, port, i.oper_up if i else None, i.errors_added if i else 0))
        hops.append(HopState(d.name, status, ports, monitored))
        if tunnel_state(db, d.site_id) == "DOWN":
            tunnels.add(db.get(WireguardSite, d.site_id).name)
        if not monitored or status != "HEALTHY":
            continue
        vids = set(db.scalars(select(Vlan.vid).where(Vlan.device_id == d.id)))
        if path.vlan_vid and vids:
            vlan_seen = True
            if path.vlan_vid not in vids:
                vlan_missing.append(d.name)
        rc = (d.route_checks or {}).get(path.lan_cidr)
        if rc:
            route_ok |= rc["present"]
            if not rc["present"] and rc["was_present"]:
                route_missing.append(d.name)
    r = path_state(PathInput(path.is_complete, hops, sum(h.is_unknown for h in path.hops), ping[0], ping[1],
                             lan_check.consecutive_failures if lan_check else 0, cfg.down_after_failures, vlan_missing, route_missing, sorted(tunnels)))
    path.status, path.confidence, path.status_evidence, path.failed_at, path.status_checked_at = r.state, r.confidence, r.evidence, r.failed_at, ts
    text = "; ".join(r.evidence)
    record(db, path.group_id, "path", path.id, name, f"{path.kind}_path", r.state, text)
    path.last_healthy_at = last_healthy(db, "path", path.id)
    ctx = {"client_id": client.id, "location_id": client.location_id, "transmission_id": t.id, "affected": [client.name]}

    def alert(kind: str, active: bool | None, severity: str, summary: str) -> None:
        sync(db, path.group_id, kind, "path", path.id, name, active, severity, summary, text, **ctx)
    if path.kind == "backup":  # the primary alert is raised after the backup was checked, so that its severity is right
        alert("backup_down", {"DOWN": True, "HEALTHY": False, "DEGRADED": False}.get(r.state), "major",
              f"Backup path failed at {r.failed_at}" if r.failed_at else "Backup path failed")
    lan_failing = lan_check is not None and lan_check.consecutive_failures >= cfg.down_after_failures
    specific = bool(vlan_missing or route_missing or lan_failing)  # these causes have their own alert below
    alert("path_degraded", False if specific else {"DEGRADED": True, "HEALTHY": False}.get(r.state), "minor", f"{path.kind.capitalize()} path has a problem at {r.failed_at}")
    alert("vlan_inconsistency", True if vlan_missing else False if vlan_seen else None, "minor", f"VLAN {path.vlan_vid} is missing on {', '.join(vlan_missing)}")
    alert("route_inconsistency", True if route_missing else False if route_ok else None, "minor", f"Route to {path.lan_cidr} disappeared on {', '.join(route_missing)}")
    if lan_check:
        alert("end_to_end_failure", True if lan_failing else False if ping[0] else None, "major",
              f"{path.lan_probe_ip} does not answer from {ping[1]}")
    return r


def shared_devices(t: Transmission) -> list[str]:
    sets = [{h.device.name for h in p.hops if h.device} for p in t.paths]
    return sorted(set.intersection(*sets)) if len(sets) == 2 else []


def evaluate_transmission(db: Session, t: Transmission) -> None:
    paths = {p.kind: p for p in t.paths}
    old = {k: p.status for k, p in paths.items()}
    primary, backup = paths.get("primary"), paths.get("backup")
    pr = evaluate_path(db, primary, t) if primary else None
    checked_live = False
    if pr and pr.state == "DOWN" and old["primary"] != "DOWN" and backup:
        # The primary has just failed: read every backup device again now, instead of trusting its last regular check.
        ids = [h.device_id for h in backup.hops if h.device and h.device.polling_enabled and h.device.access_method != "none"]
        db.commit()
        for i in ids:
            poll_fresh(i, t.group_id)
        db.expire_all()
        checked_live = bool(ids)
    br = evaluate_path(db, backup, t) if backup else None
    if not pr:
        db.commit()
        return
    start = next((h.device.name for h in backup.hops if h.device), "") if backup else ""
    f = assess(pr.state, br.state if br else None, pr.failed_at, start, shared_devices(t))
    name = f"{t.client.name} {'' if t.name == 'Main' else t.name + ' '}(primary)"
    sync(db, t.group_id, "primary_down", "path", primary.id, name, {"DOWN": True, "HEALTHY": False, "DEGRADED": False}.get(pr.state),
         f.severity if f.severity != "none" else "major", f.headline + (f"; failed at {pr.failed_at}" if pr.failed_at else ""),
         "; ".join(pr.evidence + (["Backup: " + "; ".join(br.evidence)] if br else [])),
         client_id=t.client_id, location_id=t.client.location_id, transmission_id=t.id, affected=[t.client.name])
    failed_or_recovered = (pr.state == "DOWN") != (old["primary"] == "DOWN") and pr.state in ("DOWN", "HEALTHY", "DEGRADED")
    backup_changed = pr.state == "DOWN" and br is not None and br.state != old.get("backup")
    if failed_or_recovered or backup_changed:
        db.add(FailoverAssessment(group_id=t.group_id, transmission_id=t.id, primary_state=pr.state, backup_state=br.state if br else "NONE",
                                  headline=f.headline, action=f.action, primary_evidence=pr.evidence, backup_evidence=br.evidence if br else [],
                                  backup_checked_live=checked_live, source="monitor"))
    db.commit()


def evaluate_all(db: Session, groups: list[int]) -> None:
    done: set[int] = set()
    for tid in list(db.scalars(select(Transmission.id).where(Transmission.group_id.in_(groups)))):
        t = db.get(Transmission, tid)
        if not t:
            continue
        for h in (h for p in t.paths for h in p.hops):  # interfaces first, so that their alerts explain a path alert
            if not h.device or h.device.status != "HEALTHY":
                continue
            ifaces = list(db.scalars(select(DeviceInterface).where(DeviceInterface.device_id == h.device_id)))
            for port in filter(None, (h.ingress_interface, h.egress_interface)):
                i = find_interface(ifaces, port)
                if i and i.oper_up is not None and i.id not in done:  # several paths can share a port
                    done.add(i.id)
                    name = f"{h.device.name} {i.name}"
                    ev = f"The device reports the interface {'up' if i.oper_up else 'down'}" + ("" if i.admin_up is not False else " (disabled by an administrator)")
                    record(db, i.group_id, "interface", i.id, name, "interface", "HEALTHY" if i.oper_up else "DOWN", ev)
                    sync(db, i.group_id, "interface_down", "interface", i.id, name, not i.oper_up, "major", f"{name} is down", ev,
                         device_id=h.device_id, location_id=h.device.location_id, affected=affected_clients(db, h.device_id, i.name))
        db.commit()
        try:
            evaluate_transmission(db, t)
        except Exception:
            db.rollback()
            log.exception("Evaluating transmission %s failed", tid)
    for g in groups:
        verify_group(db, g)
    close_orphans(db)
    db.commit()


# ---------------------------------------------------------------- housekeeping
def stale_after(own_interval: int | None, cfg: MonitoringConfig) -> int:
    return max(own_interval * 5, 300) if own_interval else cfg.stale_after


def mark_stale(db: Session, groups: list[int]) -> None:
    t = now()
    for d in db.scalars(select(NetworkDevice).where(NetworkDevice.group_id.in_(groups), NetworkDevice.status_checked_at.is_not(None))):
        if not is_stale(d.status_checked_at, t, stale_after(d.poll_interval_seconds, config_for(db, d.group_id))):
            continue
        if not d.polling_enabled:
            if d.status != "UNKNOWN":
                d.status, d.status_evidence = "UNKNOWN", "Continuous monitoring is off"
                record(db, d.group_id, "device", d.id, d.name, "management", "UNKNOWN", d.status_evidence)
            for kind in ("device_unavailable", "monitoring_failed", "stale_data"):
                sync(db, d.group_id, kind, "device", d.id, d.name, False, evidence="Monitoring was turned off")
        elif d.status != "STALE":
            d.status, d.status_evidence = "STALE", "No recent check"
            record(db, d.group_id, "device", d.id, d.name, "management", "STALE", d.status_evidence)
            sync(db, d.group_id, "stale_data", "device", d.id, d.name, True, "minor", f"{d.name} has no recent data", d.status_evidence,
                 device_id=d.id, location_id=d.location_id)
    for c in db.scalars(select(ServiceCheck).where(ServiceCheck.group_id.in_(groups), ServiceCheck.last_checked_at.is_not(None))):
        if not is_stale(c.last_checked_at, t, max(c.interval_seconds * 5, 300)):
            continue
        state = "STALE" if c.enabled else "UNKNOWN"
        if c.state != state:
            c.state, c.evidence = state, "No recent check" if c.enabled else "The check is switched off"
            record(db, c.group_id, "check", c.id, c.name, c.kind, state, c.evidence)
        sync(db, c.group_id, "stale_data", "check", c.id, c.name, c.enabled, "minor", f"{c.name} has no recent data", c.evidence, device_id=c.device_id, client_id=c.client_id)
        if not c.enabled:
            for kind in ("service_down", "service_degraded", "monitoring_failed", "certificate_expiring", "certificate_invalid", "weak_tls"):
                sync(db, c.group_id, kind, "check", c.id, c.name, False, evidence="The check was switched off")
    db.commit()


def check_tunnels(db: Session) -> None:
    update_peers(db)
    for p in db.scalars(select(WireguardPeer)):
        site = db.get(WireguardSite, p.site_id)
        devs = list(db.scalars(select(NetworkDevice.id).where(NetworkDevice.site_id == p.site_id)))
        sync(db, p.group_id, "wireguard_inactive", "peer", p.id, f"{site.name}: {p.name}", {"DOWN": True, "HEALTHY": False}.get(p.status), "major",
             f"No recent handshake with {p.name}", p.evidence, location_id=site.location_id,
             affected=sorted({c for d in devs for c in affected_clients(db, d)}))
    db.commit()


def update_librenms(db: Session) -> None:
    if not librenms.enabled():
        return
    try:
        remote = {str(d["ip"]): d for d in librenms.devices()}
    except librenms.LibreNMSError as e:
        log.warning("%s", e)
        return
    for d in db.scalars(select(NetworkDevice).where(NetworkDevice.mgmt_address.is_not(None))):
        r = remote.get(d.mgmt_address)
        if r:
            record(db, d.group_id, "device", d.id, d.name, "librenms", "HEALTHY" if r["up"] else "DOWN",
                   f"LibreNMS reports {'up' if r['up'] else 'down'}" + (f" ({r['status_reason']})" if r["status_reason"] else ""), main=False)
    db.commit()


def cleanup(db: Session) -> None:
    s, rt, t = get_settings(), runtime.system(db), now()
    keep = t - timedelta(days=rt["event_retention_days"])
    db.execute(delete(MonitoringEvent).where(MonitoringEvent.created_at < keep))
    db.execute(delete(StatusHistory).where(StatusHistory.ended_at < keep))
    db.execute(delete(FailoverAssessment).where(FailoverAssessment.created_at < keep))
    db.execute(delete(Alert).where(Alert.recovered_at < keep))
    db.execute(delete(Conversation).where(Conversation.updated_at < t - timedelta(days=rt["conversation_retention_days"])))
    db.execute(delete(UserSession).where(UserSession.expires_at < t))
    old = t - timedelta(days=rt["measurement_retention_days"])
    db.execute(delete(Measurement).where(Measurement.at < old))
    db.execute(delete(InterfaceSample).where(InterfaceSample.at < old))
    db.execute(delete(SyslogMessage).where(SyslogMessage.at < t - timedelta(days=rt["syslog_retention_days"])))
    db.commit()
    audio = Path(s.audio_dir)
    if audio.is_dir():
        for f in audio.iterdir():
            if f.is_file() and f.stat().st_mtime < time.time() - max(rt["audio_retention_days"] * 86400, 3600):
                f.unlink(missing_ok=True)


def evaluate_groups(groups: list[int]) -> None:
    """Turns the newest readings into path states, alerts and failover assessments."""
    with system_session() as db:
        mark_stale(db, groups)
        evaluate_all(db, groups)


def cycle(n: int, groups: list[int] | None = None) -> None:
    """One complete pass in a fixed order: read everything once, then evaluate. The service itself runs the schedule in Monitor."""
    who = scheduler.owner("cycle")
    with system_session() as db:
        check_tunnels(db)
        every = {g: c for g, c in scheduler.active_groups(db).items() if groups is None or g in groups}
        groups = list(every)
        devices = db.execute(select(NetworkDevice.id, NetworkDevice.group_id).where(
            NetworkDevice.group_id.in_(groups), NetworkDevice.polling_enabled, NetworkDevice.access_method != "none")).all()
        checks = db.execute(select(ServiceCheck.id, ServiceCheck.group_id).where(ServiceCheck.group_id.in_(groups), ServiceCheck.enabled)).all()
        todo = [("device", i, g, 0 if n % every[g].full_collect_every == 0 else 1) for i, g in devices] + [("check", i, g, 0) for i, g in checks]
        jobs = [scheduler.Job(j.target_type, j.target_id, j.group_id, runs) for kind, i, g, runs in todo if (j := scheduler.claim(db, kind, i, g, who))]
    with ThreadPoolExecutor(get_settings().poll_workers) as pool:
        list(pool.map(lambda j: run_job(j, who), jobs))
    evaluate_groups(groups)
    with system_session() as db:
        update_librenms(db)
        cleanup(db)
        heartbeat(db)


class Monitor:
    """Keeps the pool busy with whatever is due, and evaluates a group soon after its readings are in."""

    def __init__(self) -> None:
        self.workers = get_settings().poll_workers
        self.who = scheduler.owner("worker")
        self.pool = ThreadPoolExecutor(self.workers, thread_name_prefix="collect")
        self.judge = ThreadPoolExecutor(2, thread_name_prefix="evaluate")
        self.running: dict[Future, Job] = {}
        self.judging: dict[Future, int] = {}
        self.dirty: dict[int, float] = {}       # group -> when its first unevaluated reading came in
        self.evaluated: dict[int, float] = {}
        self.timers: dict[str, float] = {}
        self.intervals: dict[int, int] = {}

    def due(self, name: str, seconds: float) -> bool:
        t = time.monotonic()
        if t - self.timers.get(name, -1e9) < seconds:
            return False
        self.timers[name] = t
        return True

    def step(self) -> None:
        for f in [f for f in self.running if f.done()]:
            self.dirty.setdefault(self.running.pop(f).group_id, time.monotonic())
        for f in [f for f in self.judging if f.done()]:
            if e := f.exception():
                log.error("Evaluating group %s failed", self.judging[f], exc_info=e)
            self.judging.pop(f)
        if self.due("sync", 5):
            with system_session() as db:
                scheduler.sync_jobs(db)
                self.intervals = {g: c.poll_interval_seconds for g, c in scheduler.active_groups(db).items()}
                if sent := reminders.process(db):
                    log.info("%d reminder(s) became due", sent)
                heartbeat(db)
        self.start_jobs()
        self.start_evaluations()
        if self.due("tunnels", 30):
            with system_session() as db:
                check_tunnels(db)
        if self.due("librenms", 60):
            with system_session() as db:
                update_librenms(db)
        if self.due("cleanup", 3600):
            with system_session() as db:
                cleanup(db)

    def start_jobs(self) -> None:
        free = self.workers - len(self.running)
        if free <= 0:
            return
        used = Counter(j.group_id for j in self.running.values())
        # One group with many slow devices may not take every worker away from the others.
        full = {g for g, n in used.items() if n >= max(1, self.workers * 3 // 4)}
        with system_session() as db:
            jobs = scheduler.claim_due(db, self.who, free, full)
        for j in jobs:
            self.running[self.pool.submit(run_job, j, self.who)] = j

    def start_evaluations(self) -> None:
        t, busy = time.monotonic(), {j.group_id for j in self.running.values()}
        for g, every in self.intervals.items():
            if g in self.judging.values():
                continue
            since = self.dirty.get(g)
            ready = since is not None and (g not in busy or t - since > 15) and t - self.evaluated.get(g, -1e9) >= 5
            if ready or t - self.evaluated.get(g, -1e9) > every:
                self.dirty.pop(g, None)
                self.evaluated[g] = t
                self.judging[self.judge.submit(evaluate_groups, [g])] = g

    def close(self) -> None:
        self.pool.shutdown(wait=False, cancel_futures=True)
        self.judge.shutdown(wait=False, cancel_futures=True)
        with system_session() as db:
            scheduler.release(db, "worker")


def heartbeat(db: Session) -> None:
    runtime.write(db, "worker", {"at": now().isoformat(), **scheduler.summary(db)})
    db.commit()


def main() -> None:
    setup_logging()
    logging.getLogger("paramiko").setLevel(logging.CRITICAL)
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_: stop.set())
    monitor, started = Monitor(), False
    while not stop.is_set():
        try:
            if not started:
                with system_session() as db:
                    left = scheduler.release(db, "worker") + scheduler.release(db, "evaluate")
                log.info("monitoring started, %d unfinished collections released", left)
                started = True
            monitor.step()
        except Exception:
            log.exception("Monitoring step failed")
            stop.wait(5)
        HEARTBEAT.touch()
        stop.wait(1)
    monitor.close()


if __name__ == "__main__":
    main()
