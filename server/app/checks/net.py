"""Finds the address of a check and makes sure that this server is allowed to contact it."""
import ipaddress
import socket
from dataclasses import dataclass, field
from typing import Any


class CheckError(Exception):
    """The service did not pass. The text is safe to show."""


class Blocked(Exception):
    """The check may not run, so it says nothing about the service."""


@dataclass
class Outcome:
    state: str = "HEALTHY"            # HEALTHY, DEGRADED or DOWN
    evidence: str = ""
    response_ms: float | None = None
    metrics: dict[str, float] = field(default_factory=dict)
    details: dict[str, Any] = field(default_factory=dict)
    certificate: dict[str, Any] | None = None


def resolve(host: str, allowed) -> str:
    """The first approved address of the host. The check connects to exactly this address, so a changed DNS answer cannot redirect it."""
    try:
        found = [str(ipaddress.ip_address(host.strip("[]")))]
    except ValueError:
        try:
            found = list(dict.fromkeys(i[4][0] for i in socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)))
        except OSError:
            raise CheckError(f"The name {host} cannot be resolved") from None
    for a in found:
        if allowed(a):
            return a
    raise Blocked(f"{', '.join(found[:3])} is not inside the approved networks of this group. An administrator can add it under Networks")


def connect(address: str, port: int, timeout: float) -> socket.socket:
    try:
        return socket.create_connection((address, port), timeout=timeout)
    except TimeoutError:
        raise CheckError(f"No answer on port {port} within {timeout:g} s") from None
    except ConnectionRefusedError:
        raise CheckError(f"Port {port} refused the connection") from None
    except OSError as e:
        raise CheckError(f"Port {port} is not reachable ({e.strerror or e})") from None
