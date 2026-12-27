"""Address validation and the authorized-network gate."""
import ipaddress
import os
from functools import lru_cache
from pathlib import Path


def norm_network(value: str) -> str:
    return str(ipaddress.ip_network(value.strip(), strict=False))


def norm_ip(value: str) -> str:
    return str(ipaddress.ip_address(value.strip()))


def norm_interface(value: str) -> str:
    return str(ipaddress.ip_interface(value.strip()))


@lru_cache(maxsize=1)
def own_networks() -> tuple:
    """Inside a container: the networks shared with the database, the AI service and the web server. No check may reach those."""
    if not os.getenv("UPLINKO_CONTAINER"):
        return ()
    out = []
    try:
        for line in Path("/proc/net/route").read_text().splitlines()[1:]:
            f = line.split()
            if f[2] == "00000000" and f[1] != "00000000":  # directly connected
                dest, mask = (ipaddress.IPv4Address(int(x, 16).to_bytes(4, "little")) for x in (f[1], f[7]))
                out.append(ipaddress.ip_network(f"{dest}/{mask}"))
    except (OSError, ValueError, IndexError):
        return ()
    return tuple(out)


def is_authorized(address: str, networks: list[str]) -> bool:
    """True only if the address is inside a network an admin explicitly authorized for the group."""
    try:
        ip = ipaddress.ip_address(address)
    except ValueError:
        return False
    if ip.is_loopback or ip.is_link_local or ip.is_multicast or ip.is_unspecified:
        return False
    if any(ip.version == n.version and ip in n for n in own_networks()):
        return False
    return any(ip.version == n.version and ip in n for n in map(ipaddress.ip_network, networks))


def overlaps(a: list[str], b: list[str]) -> list[tuple[str, str]]:
    out = []
    for x in map(ipaddress.ip_network, a):
        for y in map(ipaddress.ip_network, b):
            if x.version == y.version and x.overlaps(y):
                out.append((str(x), str(y)))
    return out
