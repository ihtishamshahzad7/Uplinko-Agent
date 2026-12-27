"""Vendor-neutral result of a read-only collection."""
from dataclasses import dataclass, field
from typing import Any


class ConnectorError(Exception):
    """Device could not be read. The message is safe to show to the user."""


class AuthError(ConnectorError):
    """The device answered but refused the login."""


class FingerprintMismatch(ConnectorError):
    """The device's identity key changed since it was first seen."""


@dataclass
class Interface:
    name: str
    kind: str = ""
    description: str = ""
    mac: str = ""
    admin_up: bool | None = None
    oper_up: bool | None = None
    vlans: list[int] = field(default_factory=list)
    speed_bps: int | None = None
    counter_bits: int = 64
    counters: dict[str, int] = field(default_factory=dict)  # rx_bytes, tx_bytes, rx_errors, tx_errors, rx_drops, tx_drops, link_downs


@dataclass
class Neighbor:
    local_interface: str
    name: str
    remote_interface: str = ""
    address: str = ""
    platform: str = ""
    protocol: str = ""  # lldp, cdp, mndp


@dataclass
class Route:
    prefix: str
    next_hop: str = ""
    protocol: str = ""
    active: bool | None = None


@dataclass
class Facts:
    identity: str = ""
    model: str = ""
    os_version: str = ""
    uptime: str = ""
    cpu_load: float | None = None
    memory_used_pct: float | None = None
    interfaces: list[Interface] = field(default_factory=list)
    vlans: dict[int, str] = field(default_factory=dict)
    addresses: list[tuple[str, str]] = field(default_factory=list)  # (interface, address/len)
    routes: list[Route] = field(default_factory=list)
    neighbors: list[Neighbor] = field(default_factory=list)
    bridges: list[dict[str, str]] = field(default_factory=list)
    arp: list[dict[str, str]] = field(default_factory=list)
    route_checks: dict[str, str | None] = field(default_factory=dict)  # requested prefix -> next hop, or None if absent
    warnings: list[str] = field(default_factory=list)
    health: dict[str, Any] = field(default_factory=dict)  # temperature, serial and other values without a column
    fingerprint: str = ""
    full: bool = False  # VLANs, routes and neighbours were collected too


@dataclass
class Target:
    address: str
    username: str = ""
    secret: str = ""
    port: int | None = None
    timeout: int = 15
    fingerprint: str = ""  # pinned on first contact
    vendor: str = "other"
    privacy_secret: str = ""                             # SNMPv3 only
    options: dict[str, Any] = field(default_factory=dict)  # per-device settings, such as SNMPv3 algorithms
    prefixes: list[str] = field(default_factory=list)    # client LANs whose routes should be looked up


def parse_vlan_list(text: str) -> list[int]:
    out: set[int] = set()
    for part in str(text).replace(" ", "").split(","):
        a, _, b = part.partition("-")
        if a.isdigit():
            hi = int(b) if b.isdigit() else int(a)
            out.update(v for v in range(int(a), hi + 1) if 1 <= v <= 4094)
    return sorted(out)
