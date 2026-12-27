"""Single entry point for reading a device. No connector contains a write operation."""
from .base import ConnectorError, Facts, Target
from .pinger import Ping, ping

SSH_VENDORS = ("mikrotik", "cisco_ios", "cisco_xe", "cisco_nxos", "huawei_vrp", "huawei_olt")
TELNET_VENDORS = ("cisco_ios", "cisco_xe", "cisco_nxos", "huawei_vrp", "huawei_olt")
SNMP_VERSIONS = {"snmpv1": "1", "snmp": "2c", "snmpv3": "3"}


def icmp(address: str) -> bool:
    return ping(address).received > 0


def collect(method: str, target: Target, full: bool = True) -> Facts:
    if method in ("api", "api-ssl"):
        from .mikrotik.connector import collect as c
        return c(target, tls=method == "api-ssl", full=full)
    if method in ("ssh", "telnet"):
        if target.vendor not in (SSH_VENDORS if method == "ssh" else TELNET_VENDORS):
            raise ConnectorError(f"{method.upper() if method == 'ssh' else 'Telnet'} collection is not available for this vendor. Use SNMP instead")
        if target.vendor == "mikrotik":
            from .mikrotik.ssh import collect as c5
            return c5(target, full=full)
        if target.vendor.startswith("huawei"):
            from .cli.huawei import collect as c4
            return c4(target, full=full, telnet=method == "telnet")
        from .cisco.connector import collect as c2
        return c2(target, full=full, telnet=method == "telnet")
    if method in SNMP_VERSIONS:
        from .snmp.connector import collect as c3
        return c3(target, version=SNMP_VERSIONS[method], full=full)
    if method == "ping":
        p = ping(target.address)
        if not p.received:
            raise ConnectorError("No ping reply")
        return Facts(health={"rtt_ms": p.rtt_avg, "loss_pct": p.loss_pct})
    raise ConnectorError("No access method configured")


__all__ = ["Ping", "SSH_VENDORS", "TELNET_VENDORS", "collect", "icmp", "ping"]
