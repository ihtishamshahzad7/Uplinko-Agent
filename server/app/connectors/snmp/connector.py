"""Read-only SNMP v1, v2c and v3 collection. Only GET, GETNEXT and GETBULK are used; there is no SET in this module.

Standard MIBs come first (SNMPv2-MIB, IF-MIB, IP-MIB, Q-BRIDGE-MIB, HOST-RESOURCES-MIB, LLDP-MIB); a vendor profile adds the rest.
"""
import asyncio
import ipaddress
import re
from typing import Any

from ..base import AuthError, ConnectorError, Facts, Interface, Neighbor, Target
from . import profiles

SYS = {"descr": "1.3.6.1.2.1.1.1.0", "object": "1.3.6.1.2.1.1.2.0", "uptime": "1.3.6.1.2.1.1.3.0", "name": "1.3.6.1.2.1.1.5.0"}
IF = "1.3.6.1.2.1.2.2.1."
IFX = "1.3.6.1.2.1.31.1.1.1."
STATE = {"descr": IF + "2", "admin": IF + "7", "oper": IF + "8", "rx_drops": IF + "13", "rx_errors": IF + "14", "tx_drops": IF + "19",
         "tx_errors": IF + "20", "name": IFX + "1", "alias": IFX + "18", "highspeed": IFX + "15"}
OCTETS_64 = {"rx_bytes": IFX + "6", "tx_bytes": IFX + "10"}
OCTETS_32 = {"rx_bytes": IF + "10", "tx_bytes": IF + "16"}
DETAIL = {"type": IF + "3", "speed": IF + "5", "mac": IF + "6"}
VLAN_NAMES = "1.3.6.1.2.1.17.7.1.4.3.1.1"
IP_IFINDEX, IP_MASK = "1.3.6.1.2.1.4.20.1.2", "1.3.6.1.2.1.4.20.1.3"
LLDP_REMOTE = {"chassis": "5", "port": "7", "port_descr": "8", "name": "9", "descr": "10"}
LLDP_REM, LLDP_ADDR, LLDP_LOCAL = "1.0.8802.1.1.2.1.4.1.1.", "1.0.8802.1.1.2.1.4.2.1.3", "1.0.8802.1.1.2.1.3.7.1.3"
CDP = {"address": "4", "device": "6", "port": "7", "platform": "8"}
CDP_CACHE = "1.3.6.1.4.1.9.9.23.1.2.1.1."
CPU_LOAD = "1.3.6.1.2.1.25.3.3.1.2"
STORAGE = {"type": "1.3.6.1.2.1.25.2.3.1.2", "size": "1.3.6.1.2.1.25.2.3.1.5", "used": "1.3.6.1.2.1.25.2.3.1.6"}
RAM = "1.3.6.1.2.1.25.2.1.2"
IF_TYPES = {1: "other", 6: "ether", 24: "loopback", 53: "vlan", 117: "ether", 131: "tunnel", 135: "vlan", 161: "lag", 166: "mpls", 209: "bridge", 250: "gpon", 300: "ont"}
MAX_ROWS = 4000
AUTH = {"md5": "usmHMACMD5AuthProtocol", "sha1": "usmHMACSHAAuthProtocol", "sha256": "usmHMAC192SHA256AuthProtocol", "sha512": "usmHMAC384SHA512AuthProtocol"}
PRIV = {"des": "usmDESPrivProtocol", "aes128": "usmAesCfb128Protocol", "aes256": "usmAesBlumenthalCfb256Protocol", "aes256c": "usmAesCfb256Protocol"}


class Session:
    """One SNMP agent. Every value is returned as text or number, keyed by the rest of the OID."""

    def __init__(self, t: Target, version: str):
        from pysnmp.hlapi.v3arch import asyncio as h
        self.h, self.t, self.v1 = h, t, version == "1"
        self.engine = h.SnmpEngine()
        self.warnings: list[str] = []
        if version == "3":
            o = t.options
            auth, priv = AUTH.get(o.get("auth", "sha256")), PRIV.get(o.get("priv", "aes128"))
            if not auth or not priv:
                raise ConnectorError("Unknown SNMPv3 algorithm")
            self.auth: Any = h.UsmUserData(t.username, authKey=t.secret, privKey=t.privacy_secret or None, authProtocol=getattr(h, auth),
                                           privProtocol=getattr(h, priv) if t.privacy_secret else h.usmNoPrivProtocol)
            if not t.privacy_secret:
                self.warnings.append("SNMPv3 without encryption: set an encryption password (authPriv)")
        else:  # v1 and v2c send the community in clear text; documented in SECURITY.md
            self.auth = h.CommunityData(t.secret, mpModel=0 if self.v1 else 1)
        self.context = h.ContextData(contextName=t.options.get("context", "").encode()) if version == "3" else h.ContextData()

    async def open(self) -> None:
        self.transport = await self.h.UdpTransportTarget.create((self.t.address, self.t.port or 161), timeout=min(self.t.timeout, 5), retries=1)

    def _args(self) -> tuple:
        return self.engine, self.auth, self.transport, self.context

    def _obj(self, oid: str):
        return self.h.ObjectType(self.h.ObjectIdentity(oid))

    async def get(self, oids: dict[str, str]) -> dict[str, Any]:
        err, status, _, binds = await self.h.get_cmd(*self._args(), *(self._obj(o) for o in oids.values()))
        if err and any(x in str(err).lower() for x in ("digest", "user", "decrypt", "authentication", "security level")):
            raise AuthError(f"SNMPv3 login refused ({err})")
        if err:
            hint = " (a wrong community also looks like this)" if "timeout" in str(err).lower() or "no snmp response" in str(err).lower() else ""
            raise ConnectorError(f"SNMP: {err}{hint}")
        if status:  # SNMPv1 rejects the whole request if one value is missing
            if len(oids) == 1:
                return {}
            out: dict[str, Any] = {}
            for k, o in oids.items():
                out |= await self.get({k: o})
            return out
        return {k: b[1] for k, b in zip(oids, binds, strict=False) if type(b[1]).__name__ not in ("NoSuchObject", "NoSuchInstance", "EndOfMibView", "Null")}

    async def walk(self, oid: str, label: str = "") -> dict[str, Any]:
        out: dict[str, Any] = {}
        if self.v1:
            it = self.h.walk_cmd(*self._args(), self._obj(oid), lexicographicMode=False)
        else:
            it = self.h.bulk_walk_cmd(*self._args(), 0, 25, self._obj(oid), lexicographicMode=False)
        async for err, status, _, binds in it:
            if err:
                raise ConnectorError(f"SNMP stopped answering while reading {label or oid}: {err}")
            if status:
                break  # SNMPv1: noSuchName marks the end of the MIB
            for o, v in binds:
                name = str(o)
                if name.startswith(oid + ".") and type(v).__name__ != "EndOfMibView":
                    out[name[len(oid) + 1:]] = v
            if len(out) >= MAX_ROWS:
                self.warnings.append(f"Only the first {MAX_ROWS} rows of {label or oid} were read")
                break
        return out

    def close(self) -> None:
        self.engine.close_dispatcher()


def _text(v: Any) -> str:
    if v is None:
        return ""
    raw = bytes(v) if isinstance(v, bytes) or hasattr(v, "asOctets") else str(v).encode()
    try:
        s = raw.decode()
    except UnicodeDecodeError:
        return raw.hex(":")
    return s.strip("\x00 \r\n\t") if s.isprintable() or not any(ord(c) < 32 and c not in "\r\n\t\0" for c in s) else raw.hex(":")


def _int(v: Any) -> int | None:
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


async def _interfaces(s: Session, f: Facts, full: bool) -> dict[str, Interface]:
    cols = {k: await s.walk(o, f"interface {k}") for k, o in STATE.items()}
    octets = {} if s.v1 else {k: await s.walk(o, k) for k, o in OCTETS_64.items()}  # SNMPv1 has no 64-bit counters
    bits = 64 if octets.get("rx_bytes") else 32
    if bits == 32:
        octets = {k: await s.walk(o, k) for k, o in OCTETS_32.items()}
    extra = {k: await s.walk(o, f"interface {k}") for k, o in DETAIL.items()} if full else {k: {} for k in DETAIL}
    by: dict[str, Interface] = {}
    for idx, d in cols["descr"].items():
        admin, oper = _int(cols["admin"].get(idx)), _int(cols["oper"].get(idx))
        high, low = _int(cols["highspeed"].get(idx)), _int(extra["speed"].get(idx))
        mac = extra["mac"].get(idx)
        by[idx] = Interface(
            name=_text(cols["name"].get(idx)) or _text(d) or f"if{idx}", description=_text(cols["alias"].get(idx)), kind=IF_TYPES.get(_int(extra["type"].get(idx)) or 0, ""),
            mac=bytes(mac).hex(":") if mac is not None and len(bytes(mac)) == 6 else "",
            admin_up=None if admin is None else admin == 1, oper_up=None if oper is None else oper == 1, counter_bits=bits,
            speed_bps=high * 1_000_000 if high else low if low and low < 2**32 - 1 else None,
            counters={k: int(c[idx]) for k, c in {**octets, **{k: cols[k] for k in ("rx_errors", "tx_errors", "rx_drops", "tx_drops")}}.items() if idx in c})
    f.interfaces = list(by.values())
    return by


async def _addresses(s: Session, f: Facts, by: dict[str, Interface]) -> None:
    masks = await s.walk(IP_MASK, "addresses")
    for ip, index in (await s.walk(IP_IFINDEX, "addresses")).items():
        i, mask = by.get(str(_int(index))), masks.get(ip)
        if i and mask is not None and len(bytes(mask)) == 4:
            try:
                f.addresses.append((i.name, f"{ip}/{ipaddress.ip_network('0.0.0.0/' + '.'.join(map(str, bytes(mask)))).prefixlen}"))
            except ValueError:
                continue


async def _lldp(s: Session, f: Facts, by: dict[str, Interface]) -> None:
    names = await s.walk(LLDP_REM + LLDP_REMOTE["name"], "LLDP")
    chassis = await s.walk(LLDP_REM + LLDP_REMOTE["chassis"], "LLDP")
    if not chassis and not names:
        return
    ports, descr = await s.walk(LLDP_REM + LLDP_REMOTE["port"], "LLDP"), await s.walk(LLDP_REM + LLDP_REMOTE["port_descr"], "LLDP")
    platform, local = await s.walk(LLDP_REM + LLDP_REMOTE["descr"], "LLDP"), await s.walk(LLDP_LOCAL, "LLDP")
    known = {i.name for i in by.values()}
    addr: dict[str, str] = {}
    for idx in await s.walk(LLDP_ADDR, "LLDP"):
        p = idx.split(".")  # time.port.index.subtype.length.address...
        if len(p) == 9 and p[3:5] == ["1", "4"]:
            addr[".".join(p[:3])] = ".".join(p[5:])
    for idx in chassis or names:
        port = idx.split(".")[1]
        mine = _text(local.get(port))
        if mine not in known and port in by:  # most agents number LLDP ports like interfaces
            mine = by[port].name
        name = _text(names.get(idx)) or _text(chassis.get(idx))
        if name:
            f.neighbors.append(Neighbor(mine, name, _text(ports.get(idx)) or _text(descr.get(idx)), addr.get(idx, ""), _text(platform.get(idx))[:160], "lldp"))


async def _cdp(s: Session, f: Facts, by: dict[str, Interface]) -> None:
    cols = {k: await s.walk(CDP_CACHE + n, "CDP") for k, n in CDP.items()}
    have = {(n.local_interface, n.name.split(".")[0].lower()) for n in f.neighbors}
    for idx, dev in cols["device"].items():
        i = by.get(idx.split(".")[0])
        name, local = _text(dev), i.name if i else ""
        if name and (local, name.split(".")[0].lower()) not in have:
            a = cols["address"].get(idx)
            f.neighbors.append(Neighbor(local, name, _text(cols["port"].get(idx)), ".".join(map(str, bytes(a))) if a is not None and len(bytes(a)) == 4 else "",
                                        _text(cols["platform"].get(idx))[:160], "cdp"))


async def _health(s: Session, f: Facts, profile: dict[str, Any] | None) -> None:
    """Vendor values first; HOST-RESOURCES-MIB fills what the vendor profile does not cover."""
    got: dict[str, Any] = {}
    p = profile or {"scalars": {}, "tables": {}}
    if p["scalars"]:
        for k, v in (await s.get({k: d["oid"] for k, d in p["scalars"].items()})).items():
            n, scale = _int(v), p["scalars"][k].get("scale")
            got[k] = round(n * scale, 1) if scale and n is not None else _text(v)
    walked: dict[str, dict[str, Any]] = {}
    for k, d in p["tables"].items():
        if d["oid"] not in walked:
            walked[d["oid"]] = await s.walk(d["oid"], k)
        if walked[d["oid"]]:
            got[k] = profiles.reduce(d["reduce"], [_text(v) if d["reduce"] == "first" else str(v) for v in walked[d["oid"]].values()])
    if "cpu_load" not in got and (cpu := await s.walk(CPU_LOAD, "processor")):
        got["cpu_load"] = round(sum(int(v) for v in cpu.values()) / len(cpu), 1)
    used, free = got.pop("memory_used", None), got.pop("memory_free", None)
    if used is not None and free is not None and used + free > 0:
        got["memory_used_pct"] = round(100 * used / (used + free), 1)
    if "memory_used_pct" not in got:
        st = {k: await s.walk(o, "memory") for k, o in STORAGE.items()}
        ram = next((i for i, v in st["type"].items() if str(v) == RAM and _int(st["size"].get(i))), None)
        if ram:
            got["memory_used_pct"] = round(100 * int(st["used"].get(ram, 0)) / int(st["size"][ram]), 1)
    f.cpu_load, f.memory_used_pct = got.pop("cpu_load", None), got.pop("memory_used_pct", None)
    f.os_version = got.pop("os_version", "") or f.os_version
    f.health |= {k: v for k, v in got.items() if v not in (None, "")}


async def _collect(t: Target, version: str, full: bool) -> Facts:
    s = Session(t, version)
    try:
        await s.open()
        base = await s.get(SYS)
        if not base:
            raise ConnectorError("The SNMP agent answered without any system information; check its view")
        ticks, descr = _int(base.get("uptime")) or 0, _text(base.get("descr"))
        f = Facts(identity=_text(base.get("name")), model=descr.splitlines()[0][:160] if descr else "", uptime=f"{ticks // 8640000}d {ticks // 360000 % 24}h", full=full)
        if m := re.search(r"\bVersion ([^\s,]+)", descr):
            f.os_version = m[1]
        key, profile = profiles.select(str(base.get("object", "")), t.options.get("profile", ""))
        f.health = {"profile": profile["name"] if profile else "Standard MIBs"}
        by = await _interfaces(s, f, full)
        await _health(s, f, profile)
        if full:
            f.vlans = {int(k): _text(v) for k, v in (await s.walk(VLAN_NAMES, "VLANs")).items() if k.isdigit() and 1 <= int(k) <= 4094}
            await _addresses(s, f, by)
            await _lldp(s, f, by)
            if profile and profile.get("cdp"):
                await _cdp(s, f, by)
        f.warnings = s.warnings
        return f
    finally:
        s.close()


def collect(target: Target, version: str = "2c", full: bool = True) -> Facts:
    try:
        return asyncio.run(asyncio.wait_for(_collect(target, version, full), max(30, target.timeout * 8)))
    except TimeoutError as e:
        raise ConnectorError("SNMP collection timed out") from e
    except OSError as e:
        raise ConnectorError(f"SNMP failed ({e})") from e
