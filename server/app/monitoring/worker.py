"""Background monitoring. Run with: python -m app.monitoring.worker

It only reads. It never changes a device and never moves traffic between primary and backup.
"""
import logging
import signal
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from pathlib import Path

from sqlalchemy import delete, or_, select
from sqlalchemy.orm import Session

from .. import connectors
from ..alerts.engine import affected_clients, close_orphans, sync
from ..connectors.base import AuthError, ConnectorError, FingerprintMismatch
from ..core import runtime
from ..core.config import get_settings
from ..database.session import system_session
from ..discovery.collector import build_target, config_for, store
from ..integrations import librenms
from ..models import (
    Alert,
    Conversation,
    DeviceInterface,
    FailoverAssessment,
    Group,
    MonitoringCheck,
    MonitoringEvent,
    NetworkDevice,
    StatusHistory,
    Tenant,
    Transmission,
    TransmissionPath,
    UserSession,
    Vlan,
    WireguardPeer,
    WireguardSite,
    now,
)
from ..services import reminders
from ..transmission.service import find_interface, verify_group
from ..wireguard.status import update_peers
from .correlate import HopState, PathInput, PathResult, PortState, assess, device_state, is_stale, path_state
from .recorder import last_healthy, record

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
def poll_device(device_id: int, full: bool) -> None:
    with system_session() as db:
        dev = db.get(NetworkDevice, device_id)
        if not dev:
            return
        cfg = config_for(db, dev.group_id)
        retries, threshold = cfg.retries, cfg.down_after_failures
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
                    blocked = str(e)  # it answered, so this is not an outage, and retrying could lock the account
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


def apply_device_state(db: Session, dev: NetworkDevice, state: str, ev: str, passed: bool | None, blocked: bool, tunnel: str | None) -> None:
    dev.status, dev.status_evidence, dev.status_checked_at = state, ev, now()
    record(db, dev.group_id, "device", dev.id, dev.name, "management", state, ev, ok=passed)
    ctx = {"device_id": dev.id, "location_id": dev.location_id}
    users = affected_clients(db, dev.id)
    down = {"DOWN": True, "HEALTHY": False, "DEGRADED": False}.get(state)
    sync(db, dev.group_id, "device_unavailable", "device", dev.id, dev.name, down, "critical" if users else "major",
         f"{dev.name} does not answer", ev, affected=users, **ctx)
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
        status = "STALE" if is_stale(d.status_checked_at, ts, cfg.stale_after) else d.status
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
            poll_device(i, True)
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
def mark_stale(db: Session, groups: list[int]) -> None:
    t = now()
    for d in db.scalars(select(NetworkDevice).where(NetworkDevice.group_id.in_(groups), NetworkDevice.status_checked_at.is_not(None))):
        if not is_stale(d.status_checked_at, t, config_for(db, d.group_id).stale_after):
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
    db.commit()
    audio = Path(s.audio_dir)
    if audio.is_dir():
        for f in audio.iterdir():
            if f.is_file() and f.stat().st_mtime < time.time() - max(rt["audio_retention_days"] * 86400, 3600):
                f.unlink(missing_ok=True)


def cycle(n: int, groups: list[int] | None = None) -> None:
    """Check the given groups (default: all enabled groups) once. n counts cycles; every Nth reads routes, VLANs and neighbours too."""
    started = time.monotonic()
    with system_session() as db:
        check_tunnels(db)
        off = select(Tenant.id).where(Tenant.status == "disabled")
        active = select(Group.id).where(or_(Group.tenant_id.is_(None), Group.tenant_id.not_in(off)))
        every = {g: config_for(db, g) for g in db.scalars(active) if groups is None or g in groups}
        groups = [g for g, c in every.items() if c.enabled]
        full = {g: n % every[g].full_collect_every == 0 for g in groups}
        todo = db.execute(select(NetworkDevice.id, NetworkDevice.group_id).where(
            NetworkDevice.group_id.in_(groups), NetworkDevice.polling_enabled, NetworkDevice.access_method != "none")).all()
        db.commit()
    with ThreadPoolExecutor(get_settings().poll_workers) as pool:
        for i, fut in [(i, pool.submit(poll_device, i, full[g])) for i, g in todo]:
            try:
                fut.result()
            except Exception:
                log.exception("Polling device %s failed", i)
    with system_session() as db:
        update_librenms(db)
        mark_stale(db, groups)
        evaluate_all(db, groups)
        if n % 60 == 0:
            cleanup(db)
        heartbeat(db, len(todo), time.monotonic() - started)


def heartbeat(db: Session, devices: int, seconds: float) -> None:
    old = runtime.read(db, "worker") or {}
    work = {"devices": devices, "seconds": round(seconds, 1)} if devices else {k: old.get(k, 0) for k in ("devices", "seconds")}
    runtime.write(db, "worker", {"at": now().isoformat(), **work})
    db.commit()


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    logging.getLogger("paramiko").setLevel(logging.CRITICAL)
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_: stop.set())
    due: dict[int, float] = {}
    count: dict[int, int] = {}
    beat = 0.0
    while not stop.is_set():
        try:
            with system_session() as db:
                cfg = {g: config_for(db, g).poll_interval_seconds for g in db.scalars(select(Group.id))}
            t = time.monotonic()
            for g in [g for g in cfg if due.get(g, 0) <= t]:
                due[g] = t + cfg[g]
                cycle(count.get(g, 0), [g])
                count[g] = count.get(g, 0) + 1
                log.info("group %d checked in %.1fs", g, time.monotonic() - t)
                beat = time.monotonic()
            with system_session() as db:
                if sent := reminders.process(db):
                    log.info("%d reminder(s) became due", sent)
            if time.monotonic() - beat > 60:  # nothing was due, but the monitor is alive
                with system_session() as db:
                    heartbeat(db, 0, 0)
                beat = time.monotonic()
        except Exception:
            log.exception("Monitoring cycle failed")
        HEARTBEAT.touch()
        stop.wait(5)


if __name__ == "__main__":
    main()
