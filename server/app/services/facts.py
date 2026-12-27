"""What is missing in the records. Deterministic, used by the overview page and by the assistant."""
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import NetworkDevice, Transmission, WireguardPeer, WireguardSite
from ..transmission.drafts import UNKNOWN_HOP


def missing(db: Session, group_id: int) -> list[dict]:
    out = []
    for t in db.scalars(select(Transmission).where(Transmission.group_id == group_id)):
        items = []
        paths = {p.kind: p for p in t.paths}
        for kind in ("primary", "backup"):
            p = paths.get(kind)
            if not p:
                items.append(f"No {kind} path is recorded")
                continue
            if p.vlan_vid is None:
                items.append(f"{kind.capitalize()}: VLAN")
            if not p.lan_cidr:
                items.append(f"{kind.capitalize()}: LAN")
            if len(p.hops) < 2:
                items.append(f"{kind.capitalize()}: fewer than two devices")
            for h in p.hops:
                if h.is_unknown:
                    items.append(f"{kind.capitalize()}: hop {h.position + 1} is unknown")
                elif not (h.ingress_interface or h.egress_interface):
                    items.append(f"{kind.capitalize()}: port on {h.device.name if h.device else UNKNOWN_HOP}")
        if not t.client.location_id:
            items.append("Location")
        if items:
            out.append({"kind": "transmission", "name": t.client.name + ("" if t.name == "Main" else f" ({t.name})"), "client_id": t.client_id, "missing": items})
    for d in db.scalars(select(NetworkDevice).where(NetworkDevice.group_id == group_id).order_by(NetworkDevice.name)):
        items = [n for n, bad in (("management address", not d.mgmt_address), ("vendor", d.vendor == "other" and not d.model),
                                  ("location", not d.location_id), ("read-only access", d.access_method == "none")) if bad]
        if items:
            out.append({"kind": "device", "name": d.name, "device_id": d.id, "missing": items})
    peers = {p.site_id for p in db.scalars(select(WireguardPeer).where(WireguardPeer.group_id == group_id))}
    for s in db.scalars(select(WireguardSite).where(WireguardSite.group_id == group_id)):
        items = [n for n, bad in (("endpoint", not s.endpoint), ("tunnel address", not s.tunnel_address), ("any peer", s.id not in peers)) if bad]
        if items:
            out.append({"kind": "WireGuard site", "name": s.name, "missing": items})
    return out



