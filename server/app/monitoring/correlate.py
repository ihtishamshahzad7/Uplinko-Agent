"""Pure status rules. No I/O happens here, so every rule is tested directly.

HEALTHY     every recorded port on the path is up and nothing contradicts it
DEGRADED    the ports are up, but a VLAN, route or end-to-end test shows a problem
DOWN        a recorded port is down, or a device on the path answers neither management nor ping
UNKNOWN     the path is monitored, but there is not enough evidence right now
STALE       the last evidence is too old
UNVERIFIED  the record is incomplete, or none of its devices is monitored
"""
from dataclasses import dataclass, field
from datetime import datetime, timedelta


@dataclass
class PortState:
    device: str
    port: str
    up: bool | None
    errors_added: int = 0


@dataclass
class HopState:
    device: str
    status: str
    ports: list[PortState] = field(default_factory=list)
    monitored: bool = True


@dataclass
class PathInput:
    complete: bool
    hops: list[HopState]
    unknown_hops: int = 0
    lan_ping: bool | None = None    # None = not tested
    lan_from: str = ""
    lan_failures: int = 0           # consecutive, this one included
    threshold: int = 3
    vlan_missing_on: list[str] = field(default_factory=list)
    route_missing_on: list[str] = field(default_factory=list)
    tunnels_down: list[str] = field(default_factory=list)


@dataclass
class PathResult:
    state: str
    confidence: str
    evidence: list[str]
    failed_at: str = ""


def device_state(reachable: bool, failures: int, threshold: int, tunnel: str | None, error: str, ping: bool | None = None) -> tuple[str, str]:
    """tunnel: state of the WireGuard site that carries management traffic, or None. ping: cross-check after a failed read."""
    if reachable:
        return "HEALTHY", "Management access answered"
    if ping:
        return "DEGRADED", f"The device answers ping, but management access fails ({error})"
    if tunnel == "DOWN":
        return "UNKNOWN", f"Not reachable, but the site's WireGuard tunnel is down, so the device state cannot be judged ({error})"
    if failures < threshold:
        return "UNKNOWN", f"Check failed {failures} of {threshold} times needed to report DOWN ({error})"
    return "DOWN", (f"Neither management access nor ping answered, {failures} checks in a row ({error}). "
                    "The device may be off or cut off; this does not prove which cable failed.")


def path_state(p: PathInput) -> PathResult:
    ev: list[str] = []
    port_down: list[str] = []
    device_down: list[str] = []
    blind = stale = False
    ports_up = 0
    monitored = [h for h in p.hops if h.monitored]
    if p.unknown_hops:
        ev.append(f"{p.unknown_hops} unknown hop(s) cannot be checked")
    elif not p.complete:
        ev.append("The path record is incomplete")
    for h in p.hops:
        if not h.monitored:
            blind = True
            ev.append(f"{h.device}: not monitored")
        elif h.status == "STALE":
            stale = True
            ev.append(f"{h.device}: last data is too old")
        elif h.status == "DOWN":
            device_down.append(h.device)
            ev.append(f"{h.device}: neither management nor ping answers")
        elif h.status != "HEALTHY":
            blind = True
            ev.append(f"{h.device}: management state is {h.status}, so its ports cannot be read")
        elif not h.ports:
            blind = True
            ev.append(f"{h.device}: reachable, but no port is recorded for this path")
        else:
            for port in h.ports:
                if port.up is False:
                    port_down.append(f"{port.device} {port.port}")
                    ev.append(f"{port.device} {port.port}: interface is down")
                elif port.up is None:
                    blind = True
                    ev.append(f"{port.device} {port.port}: interface state not available")
                else:
                    ports_up += 1
                    ev.append(f"{port.device} {port.port}: interface is up"
                              + (f", {port.errors_added} new errors since the last reading" if port.errors_added else ""))
    ev += [f"{d}: the path's VLAN is not configured there" for d in p.vlan_missing_on]
    ev += [f"{d}: the route to the client LAN has disappeared" for d in p.route_missing_on]
    ev += [f"WireGuard {t}: tunnel is down" for t in p.tunnels_down]
    if p.lan_ping is True:
        ev.append(f"Client LAN answered a ping from {p.lan_from} (this alone does not show which path carried it)")
    elif p.lan_ping is False:
        ev.append(f"Client LAN did not answer a ping from {p.lan_from}, {p.lan_failures} time(s) in a row (a filtered ping looks the same)")

    if port_down:
        return PathResult("DOWN", "high", ev, port_down[0])
    if device_down:
        if p.lan_ping:
            return PathResult("DEGRADED", "low", [*ev, "The client LAN still answers, so the device may only have lost its management access"],
                              device_down[0])
        return PathResult("DOWN", "medium", ev, device_down[0])
    if not p.complete or p.unknown_hops or not monitored:
        return PathResult("UNVERIFIED", "low", ev or ["No device on this path is monitored"])
    if stale:
        return PathResult("STALE", "low", ev)
    if p.vlan_missing_on or p.route_missing_on:
        return PathResult("DEGRADED", "medium", ev, (p.vlan_missing_on + p.route_missing_on)[0])
    if p.lan_ping is False and p.lan_failures >= p.threshold and ports_up:
        return PathResult("DEGRADED", "medium", [*ev, "All readable ports are up, but the end-to-end test keeps failing"], "end-to-end test")
    if blind or not ports_up:
        return PathResult("UNKNOWN", "low", ev)
    return PathResult("HEALTHY", "high" if p.lan_ping else "low" if p.lan_ping is False else "medium", ev)


def is_stale(checked_at: datetime | None, now: datetime, max_age: int) -> bool:
    return checked_at is not None and now - checked_at > timedelta(seconds=max_age)


@dataclass
class Failover:
    headline: str
    action: str
    severity: str  # critical, major, minor, none


def assess(primary: str | None, backup: str | None, failed_at: str = "", backup_start: str = "", shared: list[str] | None = None) -> Failover:
    """Decision support for an administrator. Nothing is switched automatically."""
    p, b = primary or "NOT RECORDED", backup or "NOT RECORDED"
    where = f" Start the repair at {failed_at}." if failed_at else ""
    manual = "Uplinko Agent does not switch traffic. "
    if p == "DOWN":
        if b == "HEALTHY":
            via = f" at {backup_start}" if backup_start else ""
            return Failover("Primary down, backup healthy",
                            f"{manual}Check that the client's traffic really moved to the backup path; if not, switch it{via}.{where}", "major")
        if b == "DEGRADED":
            return Failover("Primary down, backup degraded", f"{manual}The backup has a problem; read its evidence before relying on it.{where}", "critical")
        if b == "DOWN":
            return Failover("Primary and backup down", f"Both paths have failed; expect an outage.{where}", "critical")
        if b == "NOT RECORDED":
            return Failover("Primary down, no backup recorded", f"Record a backup path if one exists.{where}", "critical")
        return Failover(f"Primary down, backup {b.lower()}",
                        f"The backup cannot be confirmed. Check its devices by hand before moving traffic.{where}", "critical")
    note = f" Both paths depend on {', '.join(shared)}; one failure there stops both." if shared else ""
    if p == "HEALTHY":
        if b == "HEALTHY":
            return Failover("Primary and backup healthy", "Nothing to do." + note, "none")
        if b == "DOWN":
            return Failover("Primary healthy, backup down", "Repair the backup now; there is no protection if the primary fails." + where, "minor")
        if b == "NOT RECORDED":
            return Failover("Primary healthy, no backup recorded", "Record a backup path if one exists.", "none")
        return Failover(f"Primary healthy, backup {b.lower()}", "Complete or check the backup before it is needed." + note, "minor")
    if p == "DEGRADED":
        return Failover(f"Primary degraded, backup {b.lower()}", f"Read the primary path's evidence and fix the cause.{where}{note}", "minor")
    return Failover(f"Primary {p.lower()}, backup {b.lower()}",
                    "The primary path cannot be confirmed. Complete the record or give the server read-only access to its devices.", "none")
