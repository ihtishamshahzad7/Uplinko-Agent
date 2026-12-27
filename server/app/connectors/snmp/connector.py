"""Read-only SNMP v2c and v3 collection (GET/WALK only) for devices without API or SSH access."""
import asyncio
from typing import Any

from ..base import AuthError, ConnectorError, Facts, Interface, Target

SYS = {"descr": "1.3.6.1.2.1.1.1.0", "uptime": "1.3.6.1.2.1.1.3.0", "name": "1.3.6.1.2.1.1.5.0"}
IF = {"descr": "1.3.6.1.2.1.2.2.1.2", "mac": "1.3.6.1.2.1.2.2.1.6", "admin": "1.3.6.1.2.1.2.2.1.7",
      "oper": "1.3.6.1.2.1.2.2.1.8", "name": "1.3.6.1.2.1.31.1.1.1.1", "alias": "1.3.6.1.2.1.31.1.1.1.18",
      "rx_errors": "1.3.6.1.2.1.2.2.1.14", "tx_errors": "1.3.6.1.2.1.2.2.1.20", "rx_bytes": "1.3.6.1.2.1.31.1.1.1.6",
      "tx_bytes": "1.3.6.1.2.1.31.1.1.1.10"}
VLAN_NAMES = "1.3.6.1.2.1.17.7.1.4.3.1.1"  # Q-BRIDGE-MIB dot1qVlanStaticName; the index is the VLAN number
MAX_INTERFACES = 4000


async def _collect(t: Target, v3: bool) -> Facts:
    from pysnmp.hlapi.v3arch.asyncio import (
        CommunityData,
        ContextData,
        ObjectIdentity,
        ObjectType,
        SnmpEngine,
        UdpTransportTarget,
        UsmUserData,
        bulk_walk_cmd,
        get_cmd,
        usmAesCfb128Protocol,
        usmHMAC192SHA256AuthProtocol,
        usmNoPrivProtocol,
    )
    engine = SnmpEngine()
    try:
        auth: Any = UsmUserData(t.username, authKey=t.secret, privKey=t.privacy_secret or None,
                                authProtocol=usmHMAC192SHA256AuthProtocol,
                                privProtocol=usmAesCfb128Protocol if t.privacy_secret else usmNoPrivProtocol) if v3 else CommunityData(t.secret, mpModel=1)  # noqa: S508 - v2c is what most OLTs and switches offer; documented in SECURITY.md
        tr = await UdpTransportTarget.create((t.address, t.port or 161), timeout=min(t.timeout, 5), retries=1)
        err, status, _, binds = await get_cmd(engine, auth, tr, ContextData(),
                                              *(ObjectType(ObjectIdentity(o)) for o in SYS.values()))
        if err and v3 and any(x in str(err).lower() for x in ("digest", "user", "decrypt", "authentication")):
            raise AuthError(f"SNMPv3 login refused ({err})")
        if err or status:
            raise ConnectorError(f"SNMP: {err or status.prettyPrint()}")
        descr, ticks, name = (b[1] for b in binds)
        f = Facts(identity=str(name), model=str(descr)[:160], uptime=f"{int(ticks) // 8640000}d {int(ticks) // 360000 % 24}h")
        cols: dict[str, dict[str, Any]] = {}
        for key, oid in {**IF, "vlan": VLAN_NAMES}.items():
            col: dict[str, Any] = {}
            async for err, status, _, binds in bulk_walk_cmd(engine, auth, tr, ContextData(), 0, 25,
                                                            ObjectType(ObjectIdentity(oid)), lexicographicMode=False):
                if err or status:
                    f.warnings.append(f"SNMP {key}: {err or status.prettyPrint()}")
                    break
                for o, v in binds:
                    col[str(o).rsplit(".", 1)[-1]] = v
                if len(col) >= MAX_INTERFACES:
                    f.warnings.append(f"Only the first {MAX_INTERFACES} interfaces were read")
                    break
            cols[key] = col
        for idx, d in cols["descr"].items():
            admin, oper = cols["admin"].get(idx), cols["oper"].get(idx)
            mac = bytes(cols["mac"][idx]).hex(":") if idx in cols["mac"] else ""
            f.interfaces.append(Interface(
                name=str(cols["name"].get(idx) or d), description=str(cols["alias"].get(idx, "")), mac=mac,
                admin_up=None if admin is None else int(admin) == 1, oper_up=None if oper is None else int(oper) == 1,
                counters={k: int(cols[k][idx]) for k in ("rx_bytes", "tx_bytes", "rx_errors", "tx_errors") if idx in cols[k]}))
        f.vlans = {int(k): str(v) for k, v in cols["vlan"].items() if 1 <= int(k) <= 4094}
        f.full = True
        return f
    finally:
        engine.close_dispatcher()


def collect(target: Target, v3: bool = False) -> Facts:
    try:
        return asyncio.run(asyncio.wait_for(_collect(target, v3), target.timeout * 4))
    except TimeoutError as e:
        raise ConnectorError("SNMP collection timed out") from e
    except OSError as e:
        raise ConnectorError(f"SNMP failed ({e})") from e
