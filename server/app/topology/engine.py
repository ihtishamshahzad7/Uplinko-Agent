"""Deterministic topology. Nodes and edges come only from stored hops, path relationships and
neighbour-protocol data. Unknown hops stay visible as gaps; nothing is inferred."""
from collections import defaultdict

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import Client, DeviceInterface, NetworkDevice, Transmission, TransmissionPath
from ..transmission.drafts import norm
from ..transmission.service import find_interface

DX, DY = 350, 150


def _dev(d: NetworkDevice) -> dict:
    return {"kind": d.device_type, "label": d.name, "vendor": d.vendor, "status": d.status, "evidence": d.status_evidence,
            "verification": d.verification_state, "device_id": d.id, "mgmt": d.mgmt_address,
            "last_verified": d.last_verified_at.isoformat() if d.last_verified_at else None}


def _iface_state(db: Session, device_id: int | None, name: str) -> bool | None:
    if not device_id or not name:
        return None
    i = find_interface(list(db.scalars(select(DeviceInterface).where(DeviceInterface.device_id == device_id))), name)
    return i.oper_up if i else None


def path_segments(path: TransmissionPath) -> list[dict]:
    hops = {h.position: h for h in path.hops}
    return [{"from": hops[r.from_position], "to": hops[r.to_position], "rel": r} for r in path.relationships]


def client_topology(db: Session, t: Transmission) -> dict:
    nodes: dict[str, dict] = {}
    edges: list[dict] = []
    longest = max((len(p.hops) for p in t.paths), default=0)
    shared = set.intersection(*({h.device_id for h in p.hops if h.device_id} for p in t.paths)) if len(t.paths) == 2 else set()
    ports: dict[str, list[dict]] = defaultdict(list)

    for p in t.paths:
        lane = 0 if p.kind == "primary" else 2
        ids: dict[int, str] = {}
        for h in p.hops:
            nid = f"d{h.device_id}" if h.device_id else f"gap-{p.kind}-{h.position}"
            ids[h.position] = nid
            if nid not in nodes:
                data = _dev(h.device) if h.device else {"kind": "unknown", "label": "Unknown hop", "status": "UNKNOWN",
                                                        "verification": "UNVERIFIED", "evidence": "This hop was not identified"}
                x = h.position * DX
                nodes[nid] = {"id": nid, "x": x, "y": DY if h.device_id in shared else lane * DY, "data": data}
            for port in dict.fromkeys(filter(None, (h.ingress_interface, h.egress_interface))):
                ports[nid].append({"name": port, "path": p.kind, "up": _iface_state(db, h.device_id, port)})
        for s in path_segments(p):
            a, b, r = s["from"], s["to"], s["rel"]
            edges.append({"id": f"{p.kind}-{r.position}", "source": ids[a.position], "target": ids[b.position], "path": p.kind,
                          "relation": r.relation, "status": p.status, "verification": r.verification_state, "evidence": r.evidence,
                          "from_port": a.egress_interface, "to_port": b.ingress_interface, "vlan": p.vlan_vid})
        if p.hops:
            last = p.hops[-1]
            edges.append({"id": f"{p.kind}-client", "source": ids[last.position], "target": "client", "path": p.kind,
                          "relation": "gap" if last.is_unknown else "link", "status": p.status,
                          "verification": p.verification_state, "evidence": f"Recorded as the last hop of the {p.kind} path",
                          "from_port": last.egress_interface, "to_port": "", "vlan": p.vlan_vid, "lan": p.lan_cidr})
    for nid, pl in ports.items():
        nodes[nid]["data"]["ports"] = pl
    nodes["client"] = {"id": "client", "x": max(longest, 1) * DX, "y": DY, "data": {
        "kind": "client", "label": t.client.name, "status": "", "verification": t.verification_state,
        "lans": [{"path": p.kind, "cidr": p.lan_cidr} for p in t.paths if p.lan_cidr]}}
    return {"scope": "client", "client_id": t.client_id, "client": t.client.name, "transmission_id": t.id, "transmission": t.name, "nodes": list(nodes.values()), "edges": edges,
            "paths": [path_summary(p) for p in t.paths], "missing": [k for k in ("primary", "backup") if k not in {p.kind for p in t.paths}]}


def path_summary(p: TransmissionPath) -> dict:
    first, last = (p.hops[0], p.hops[-1]) if p.hops else (None, None)
    return {"id": p.id, "confidence": p.confidence, "failed_at": p.failed_at, "source_ref": p.source_ref,
            "last_healthy_at": p.last_healthy_at.isoformat() if p.last_healthy_at else None,
            "starts_at": {"device": first.device.name if first.device else None, "interface": first.egress_interface} if first else None,
            "ends_at": {"device": last.device.name if last.device else None, "interface": last.egress_interface} if last else None,
            "wireguard_sites": sorted({h.device.site_id for h in p.hops if h.device and h.device.site_id}),
            "kind": p.kind, "vlan": p.vlan_vid, "lan": p.lan_cidr, "next_hop": p.next_hop, "status": p.status,
            "status_evidence": p.status_evidence, "verification": p.verification_state, "complete": p.is_complete,
            "verification_evidence": p.verification_evidence, "source": p.source,
            "checked_at": p.status_checked_at.isoformat() if p.status_checked_at else None,
            "last_verified_at": p.last_verified_at.isoformat() if p.last_verified_at else None,
            "hops": [{"device": h.device.name if h.device else None, "device_id": h.device_id, "unknown": h.is_unknown,
                      "ingress": h.ingress_interface, "egress": h.egress_interface, "verification": h.verification_state}
                     for h in p.hops]}


def group_topology(db: Session, group_id: int, location_id: int | None = None) -> dict:
    """All devices of a group (or location) with the links that stored paths and neighbour data support."""
    q = select(Transmission).where(Transmission.group_id == group_id)
    if location_id:
        q = q.join(Client).where(Client.location_id == location_id)
    txs = list(db.scalars(q))
    dq = select(NetworkDevice).where(NetworkDevice.group_id == group_id)
    all_devices = {d.id: d for d in db.scalars(dq)}
    links: dict[tuple[int, int], dict] = {}
    depth: dict[int, int] = {}
    gaps = 0
    for t in txs:
        for p in t.paths:
            for h in p.hops:
                if h.device_id:
                    depth[h.device_id] = max(depth.get(h.device_id, 0), h.position)
            for s in path_segments(p):
                a, b = s["from"].device_id, s["to"].device_id
                if not a or not b or s["rel"].relation == "gap":
                    gaps += 1
                    continue
                e = links.setdefault((min(a, b), max(a, b)), {"source": a, "target": b, "primary": set(), "backup": set(),
                                                             "vlans": set(), "neighbor": False})
                e[p.kind].add(t.client.name)
                if p.vlan_vid:
                    e["vlans"].add(p.vlan_vid)
    owners: dict[str, set[int]] = defaultdict(set)
    for d in all_devices.values():
        for n in filter(None, (norm(d.name), norm(d.identity))):
            owners[n].add(d.id)
    by_name = {n: next(iter(ids)) for n, ids in owners.items() if len(ids) == 1}  # ambiguous names prove nothing
    for d in all_devices.values():
        for n in d.neighbors or []:
            o = by_name.get(norm(n["name"])) or by_name.get(norm(n["name"].split(".")[0]))
            if o and o != d.id:
                links.setdefault((min(d.id, o), max(d.id, o)), {"source": d.id, "target": o, "primary": set(), "backup": set(),
                                                               "vlans": set(), "neighbor": False})["neighbor"] = True
    if location_id:
        keep = set(depth) | {d.id for d in all_devices.values() if d.location_id == location_id}
        all_devices = {i: d for i, d in all_devices.items() if i in keep}
        links = {k: v for k, v in links.items() if k[0] in keep and k[1] in keep}
    cols: dict[int, list[NetworkDevice]] = defaultdict(list)
    for d in sorted(all_devices.values(), key=lambda d: d.name.lower()):
        cols[depth.get(d.id, 0 if d.device_type == "router" else 1)].append(d)
    tallest = max((len(c) for c in cols.values()), default=1)
    nodes = [{"id": f"d{d.id}", "x": col * DX, "y": (i + (tallest - len(ds)) / 2) * 120, "data": _dev(d)}
             for col, ds in sorted(cols.items()) for i, d in enumerate(ds)]
    edges = [{"id": f"l{a}-{b}", "source": f"d{e['source']}", "target": f"d{e['target']}",
              "path": "primary" if e["primary"] else "backup" if e["backup"] else "neighbor", "relation": "link",
              "verification": "VERIFIED" if e["neighbor"] else "LEARNED", "vlans": sorted(e["vlans"]),
              "primary_clients": sorted(e["primary"]), "backup_clients": sorted(e["backup"]),
              "evidence": "Seen by neighbour protocol" if e["neighbor"] else "Recorded in client paths"}
             for (a, b), e in links.items()]
    return {"scope": "location" if location_id else "group", "nodes": nodes, "edges": edges, "unknown_segments": gaps,
            "clients": len(txs)}
