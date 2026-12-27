"""Backup path intelligence. Deterministic: every statement comes from a stored record, a device reading or a neighbour protocol.

It only reads. It never changes a route, a tunnel or a device, and it never calls a suggestion a working path."""
import heapq
from collections import defaultdict

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import Location, NetworkDevice, NetworkService, Transmission, TransmissionPath, Vlan
from ..services import facts
from ..topology.engine import client_topology, group_topology

VERIFIED, CONFIGURED, SUGGESTED, NONE = "verified", "configured", "suggested", "none"
LABEL = {VERIFIED: "Verified available backup", CONFIGURED: "Configured but unverified backup",
         SUGGESTED: "Suggested alternative requiring validation", NONE: "No known backup path"}


class Net:
    """The known links of one group, loaded once for all its transmissions."""

    def __init__(self, db: Session, group_id: int):
        self.devices = {d.id: d for d in db.scalars(select(NetworkDevice).where(NetworkDevice.group_id == group_id))}
        self.links: dict[int, list[tuple[int, dict]]] = defaultdict(list)
        for e in group_topology(db, group_id)["edges"]:
            a, b = int(e["source"][1:]), int(e["target"][1:])
            self.links[a].append((b, e))
            self.links[b].append((a, e))
        self.vlans: dict[int, set[int]] = defaultdict(set)
        for did, vid in db.execute(select(Vlan.device_id, Vlan.vid).where(Vlan.group_id == group_id, Vlan.device_id.is_not(None))):
            self.vlans[did].add(vid)
        self.uses: dict[int, list[tuple[Transmission, str]]] = defaultdict(list)
        self.txs = list(db.scalars(select(Transmission).where(Transmission.group_id == group_id)))
        for t in self.txs:
            for p in t.paths:
                for did in {h.device_id for h in p.hops if h.device_id}:
                    self.uses[did].append((t, p.kind))
        self.locations = dict(db.execute(select(Location.id, Location.name).where(Location.group_id == group_id)).all())
        self.services = list(db.scalars(select(NetworkService).where(NetworkService.group_id == group_id)))
        self.missing = {m.get("client_id"): m["missing"] for m in facts.missing(db, group_id) if m["kind"] == "transmission"}


def _between(p: TransmissionPath | None) -> set[tuple[int, int]]:
    ids = [h.device_id for h in p.hops] if p else []
    return {(min(a, b), max(a, b)) for a, b in zip(ids, ids[1:], strict=False) if a and b}


def alternative(net: Net, t: Transmission) -> list[tuple[int, dict | None]] | None:
    """Shortest chain of known links from the start of the primary path to the client's last device that avoids every link of the
    primary path and every device that is down. Verified links count as shorter than links that are only recorded."""
    paths = {p.kind: p for p in t.paths}
    pr, bk = paths.get("primary"), paths.get("backup")
    if not pr or len(pr.hops) < 2 or not pr.hops[0].device_id or not pr.hops[-1].device_id:
        return None
    start, end, blocked = pr.hops[0].device_id, pr.hops[-1].device_id, _between(pr)
    down = {i for i, d in net.devices.items() if d.status == "DOWN"}
    if start == end or {start, end} & down:
        return None
    known_backup = [h.device_id for h in bk.hops] if bk else []
    best: dict[int, float] = {start: 0}
    came: dict[int, tuple[int, dict]] = {}
    queue = [(0.0, start)]
    while queue:
        cost, at = heapq.heappop(queue)
        if at == end:
            break
        if cost > best[at]:
            continue
        for nxt, e in net.links[at]:
            if nxt in down or (min(at, nxt), max(at, nxt)) in blocked:
                continue
            c = cost + (1 if e["verification"] == "VERIFIED" else 1.5)
            if c < best.get(nxt, 1e9):
                best[nxt], came[nxt] = c, (at, e)
                heapq.heappush(queue, (c, nxt))
    if end not in came:
        return None
    chain: list[tuple[int, dict | None]] = []
    at = end
    while at != start:
        prev, e = came[at]
        chain.append((at, e))
        at = prev
    chain.append((start, None))
    chain.reverse()
    return None if [i for i, _ in chain] == known_backup else chain


def analyse(db: Session, net: Net, t: Transmission) -> dict:
    paths = {p.kind: p for p in t.paths}
    pr, bk = paths.get("primary"), paths.get("backup")
    topo = client_topology(db, t)
    summary = {p["kind"]: p for p in topo["paths"]}
    loc = net.locations.get(t.client.location_id or 0, "")
    alt = alternative(net, t)

    reason, checks = "", []
    if bk and bk.is_complete and bk.verification_state == "VERIFIED" and bk.status == "HEALTHY":
        category, reason = VERIFIED, "The devices confirmed every port and VLAN of the backup path, and the last check found it healthy."
    elif bk and bk.status != "DOWN":
        category = CONFIGURED
        why = [w for w, x in (("the record is incomplete", not bk.is_complete), ("the devices have not confirmed all ports, VLANs and links", bk.verification_state != "VERIFIED"),
                              (f"the last status is {bk.status.lower()}", bk.status != "HEALTHY")) if x]
        reason = "A backup path is recorded, but " + " and ".join(why) + "."
    elif alt:
        category = SUGGESTED
        reason = ("The recorded backup is down. " if bk else "No backup is recorded. ") + (
            "Known links form another way to the client's last device. Nobody has confirmed that it can carry this traffic.")
    else:
        category = NONE
        reason = (f"The recorded backup is down{f' at {bk.failed_at}' if bk.failed_at else ''}, and the known links form no other way." if bk
                  else "No backup is recorded, and the known links form no other way to the client's last device.")

    if not pr:
        checks.append("Record the primary path, so that both paths can be compared")
    elif pr.status in ("DOWN", "DEGRADED"):
        checks.append(f"Look at {pr.failed_at or 'the primary path'} first; that is where the evidence points")
    if bk and category != VERIFIED:
        for h in bk.hops:
            if h.is_unknown or not h.device:
                checks.append(f"Find out which device is hop {h.position + 1} of the backup path")
            elif not h.device.collected_at:
                checks.append(f"Allow the server to read {h.device.name}, or check by hand: port {h.egress_interface or h.ingress_interface or 'towards the client'} is up"
                              + (f" and VLAN {bk.vlan_vid} exists" if bk.vlan_vid else ""))
        checks += [f"Fix: {e['text']}" for e in bk.verification_evidence if e["ok"] is False and "unknown" not in e["text"] and "no data" not in e["text"] and "incomplete" not in e["text"]]
        if not bk.lan_probe_ip:
            checks.append("Record a test address in the client LAN, so that the server can test the backup end to end")
    alt_out = None
    if alt and category != VERIFIED:
        vlan = pr.vlan_vid if pr else None
        steps, notes = [], []
        for did, e in alt:
            d = net.devices[did]
            steps.append({"device": d.name, "device_id": did, "status": d.status, "link": None if e is None else
                          {"verification": e["verification"], "evidence": e["evidence"], "vlans": e["vlans"]}})
            if vlan and net.vlans.get(did) and vlan not in net.vlans[did]:
                notes.append(f"VLAN {vlan} is not configured on {d.name}")
            elif vlan and not net.vlans.get(did):
                notes.append(f"It is not known whether VLAN {vlan} exists on {d.name}")
            if d.status != "HEALTHY":
                notes.append(f"The status of {d.name} is {d.status.lower()}")
        alt_out = {"steps": steps, "open_points": notes, "unverified_links": sum(1 for _, e in alt if e and e["verification"] != "VERIFIED")}
        checks.append("Before using the suggested way: check VLAN, capacity, routing and loop protection on every device in it")
    if not checks:
        checks.append("Test a real switch-over in a maintenance window; this server never switches paths by itself")

    failed = {h.device_id for h in pr.hops if h.device_id and h.device and (h.device.status == "DOWN" or h.device.name in (pr.failed_at or ""))} if pr else set()
    scope = failed or ({h.device_id for h in pr.hops if h.device_id} if pr else set())
    others: dict[int, dict] = {}
    for did in scope:
        for o, kind in net.uses[did]:
            if o.id != t.id:
                x = others.setdefault(o.id, {"client": o.client.name, "client_id": o.client_id, "location": net.locations.get(o.client.location_id or 0, ""), "through": [], "paths": set()})
                x["through"].append(net.devices[did].name)
                x["paths"].add(kind)
    shared = {h.device_id for h in pr.hops if h.device_id} & {h.device_id for h in bk.hops if h.device_id} if pr and bk else set()
    first, last = (pr.hops[0], pr.hops[-1]) if pr and pr.hops else (None, None)
    return {
        "transmission_id": t.id, "transmission": t.name, "client": t.client.name, "client_id": t.client_id,
        "category": category, "label": LABEL[category], "reason": reason,
        "source": {"device": first.device.name if first and first.device else None, "interface": first.egress_interface if first else ""},
        "destination": {"client": t.client.name, "location": loc, "lan": (pr.lan_cidr if pr else "") or (bk.lan_cidr if bk else ""),
                        "device": last.device.name if last and last.device else None, "interface": last.egress_interface if last else ""},
        "primary": summary.get("primary"), "backup": summary.get("backup"), "alternative": alt_out, "topology": topo,
        "shared_devices": sorted(net.devices[i].name for i in shared),
        "failure_scope": "failed" if failed else "if it fails",
        "affected": {"clients": sorted(({**x, "through": sorted(set(x["through"])), "paths": sorted(x["paths"])} for x in others.values()), key=lambda x: x["client"].lower()),
                     "sites": sorted({s for s in [loc, *(x["location"] for x in others.values())] if s}),
                     "services": sorted(s.name for s in net.services if s.device_id in scope)},
        "missing": net.missing.get(t.client_id, []), "checks": list(dict.fromkeys(checks))}


ORDER = {NONE: 0, SUGGESTED: 1, CONFIGURED: 2, VERIFIED: 3}


def group(db: Session, group_id: int, transmission_id: int | None = None) -> list[dict]:
    net = Net(db, group_id)
    out = [analyse(db, net, t) for t in net.txs if transmission_id in (None, t.id)]
    return sorted(out, key=lambda x: (ORDER[x["category"]], x["client"].lower()))
