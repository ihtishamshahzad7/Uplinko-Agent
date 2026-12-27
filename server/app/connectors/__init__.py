"""Single entry point for reading a device. No connector contains a write operation."""
import subprocess

from .base import ConnectorError, Facts, Target


def icmp(address: str) -> bool:
    try:
        r = subprocess.run(["ping", "-c", "3", "-i", "0.3", "-W", "2", address], capture_output=True, timeout=15, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return r.returncode == 0


def collect(method: str, target: Target, full: bool = True) -> Facts:
    if method in ("api", "api-ssl"):
        from .mikrotik.connector import collect as c
        return c(target, tls=method == "api-ssl", full=full)
    if method == "ssh":
        if not target.vendor.startswith("cisco"):
            raise ConnectorError("SSH collection is only available for Cisco devices in V1")
        from .cisco.connector import collect as c2
        return c2(target, full=full)
    if method in ("snmp", "snmpv3"):
        from .snmp.connector import collect as c3
        return c3(target, v3=method == "snmpv3")
    if method == "ping":
        if not icmp(target.address):
            raise ConnectorError("No ping reply")
        return Facts()
    raise ConnectorError("No access method configured")
