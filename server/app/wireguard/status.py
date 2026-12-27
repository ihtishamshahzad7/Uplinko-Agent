"""WireGuard status.

The containers have no access to WireGuard keys. A root-owned timer on the host runs 'wg show all dump',
drops the private and preshared key columns, and writes the rest to a JSON file that is mounted read-only.
"""
import base64
import json
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..core.config import get_settings
from ..core.net import overlaps
from ..database.session import system_session
from ..models import WireguardPeer, WireguardSite, now
from ..monitoring.recorder import record


def valid_key(k: str) -> bool:
    try:
        return len(k) == 44 and len(base64.b64decode(k, validate=True)) == 32
    except ValueError:
        return False


def read_status() -> dict | None:
    try:
        d = json.loads(Path(get_settings().wg_status_file).read_text())
        d["generated"] = datetime.fromtimestamp(int(d["generated"]), UTC)
        return d
    except (OSError, ValueError, KeyError, TypeError):
        return None


def consistency(peer: WireguardPeer, live: dict) -> list[str]:
    out = []
    if set(peer.allowed_ips) != set(live.get("allowed_ips", [])):
        out.append(f"AllowedIPs differ (recorded {', '.join(peer.allowed_ips) or 'none'}; server has {', '.join(live.get('allowed_ips', [])) or 'none'})")
    if (peer.persistent_keepalive or 0) != (live.get("keepalive") or 0):
        out.append(f"Keepalive differs (recorded {peer.persistent_keepalive or 'off'}; server has {live.get('keepalive') or 'off'})")
    return out


def judge(live: dict | None, t: datetime, max_age: int) -> tuple[str, str]:
    if live is None:
        return "UNKNOWN", "This public key is not configured on the server's WireGuard interfaces"
    hs = live.get("last_handshake") or 0
    if not hs:
        return "DOWN", "No handshake has ever completed"
    age = int((t - datetime.fromtimestamp(hs, UTC)).total_seconds())
    if age > max_age:
        return "DOWN", f"Last handshake was {age} s ago (limit {max_age} s). Without keepalive an idle tunnel looks the same."
    return "HEALTHY", f"Handshake {age} s ago. This shows the tunnel is up, not that client traffic is working."


def update_peers(db: Session) -> None:
    from ..discovery.collector import config_for
    t = now()
    data = read_status()
    fresh = data is not None and (t - data["generated"]).total_seconds() < 180
    peers = {p["public_key"]: p for p in (data or {}).get("peers", [])}
    for p in db.scalars(select(WireguardPeer)):
        if not fresh:
            state, ev = "UNKNOWN", "The host's WireGuard status reader has not reported recently"
        else:
            live = peers.get(p.public_key)
            state, ev = judge(live, t, config_for(db, p.group_id).wg_handshake_max_age)
            if live:
                hs = live.get("last_handshake")
                p.last_handshake = datetime.fromtimestamp(hs, UTC) if hs else None
                p.rx_bytes, p.tx_bytes = live.get("rx", 0), live.get("tx", 0)
                p.verification_state, p.last_verified_at = "VERIFIED", t
                for w in consistency(p, live):
                    ev += f" {w}."
        p.status, p.evidence, p.checked_at = state, ev, t
        record(db, p.group_id, "peer", p.id, p.name, "wireguard_handshake", state, ev)


def conflicts(site: WireguardSite, allowed: list[str], tunnel: str, exclude: int | None = None) -> bool:
    """True if AllowedIPs or the tunnel address collide with another peer on the same server interface.

    Peers of every group count, because they share the interface, so this uses an unscoped session.
    Only a yes/no answer leaves this function.
    """
    with system_session() as db:
        others = db.scalars(select(WireguardPeer).join(WireguardSite, WireguardPeer.site_id == WireguardSite.id)
                            .where(WireguardSite.interface_name == site.interface_name))
        for o in others:
            same_tunnel = tunnel and tunnel.split("/")[0] == o.tunnel_address.split("/")[0]
            if o.id != exclude and (overlaps(allowed, o.allowed_ips) or same_tunnel):
                return True
    return False
