"""Address validation and the authorized-network gate."""
import ipaddress


def norm_network(value: str) -> str:
    return str(ipaddress.ip_network(value.strip(), strict=False))


def norm_ip(value: str) -> str:
    return str(ipaddress.ip_address(value.strip()))


def norm_interface(value: str) -> str:
    return str(ipaddress.ip_interface(value.strip()))


def is_authorized(address: str, networks: list[str]) -> bool:
    """True only if the address is inside a network an admin explicitly authorized for the group."""
    try:
        ip = ipaddress.ip_address(address)
    except ValueError:
        return False
    if ip.is_loopback or ip.is_link_local or ip.is_multicast or ip.is_unspecified:
        return False
    return any(ip.version == n.version and ip in n for n in map(ipaddress.ip_network, networks))


def overlaps(a: list[str], b: list[str]) -> list[tuple[str, str]]:
    out = []
    for x in map(ipaddress.ip_network, a):
        for y in map(ipaddress.ip_network, b):
            if x.version == y.version and x.overlaps(y):
                out.append((str(x), str(y)))
    return out
