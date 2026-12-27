"""TLS inspection: certificate, chain, host name, protocol versions and weak cipher suites.

Normal connections use TLS 1.2 or 1.3 only. To find out whether a server still accepts something older, a bare
greeting is sent and only the first answer is read; no session with an obsolete protocol is ever established.
"""
import hashlib
import ipaddress
import os
import socket
import ssl
import struct
from datetime import UTC, datetime
from typing import Any

from cryptography import x509
from cryptography.hazmat.primitives.asymmetric import dsa, ec, ed448, ed25519, rsa
from cryptography.x509.oid import ExtensionOID, NameOID

from .net import CheckError, connect

PORTS = {443: "HTTPS", 8443: "HTTPS", 8729: "RouterOS API", 465: "SMTPS", 636: "LDAPS", 853: "DNS over TLS", 990: "FTPS", 993: "IMAPS", 995: "POP3S", 5061: "SIP over TLS"}
OLD = {"TLS 1.0": 0x0301, "TLS 1.1": 0x0302}
MODERN = {"TLS 1.2": ssl.TLSVersion.TLSv1_2, "TLS 1.3": ssl.TLSVersion.TLSv1_3}
WEAK = {
    0x0001: "RSA_NULL_MD5", 0x0002: "RSA_NULL_SHA", 0x003B: "RSA_NULL_SHA256", 0x0003: "RSA_EXPORT_RC4_40_MD5", 0x0006: "RSA_EXPORT_RC2_CBC_40_MD5",
    0x0008: "RSA_EXPORT_DES40_CBC_SHA", 0x0014: "DHE_RSA_EXPORT_DES40_CBC_SHA", 0x0004: "RSA_RC4_128_MD5", 0x0005: "RSA_RC4_128_SHA",
    0xC007: "ECDHE_ECDSA_RC4_128_SHA", 0xC011: "ECDHE_RSA_RC4_128_SHA", 0x0009: "RSA_DES_CBC_SHA", 0x0015: "DHE_RSA_DES_CBC_SHA", 0x000A: "RSA_3DES_EDE_CBC_SHA",
    0x0016: "DHE_RSA_3DES_EDE_CBC_SHA", 0xC008: "ECDHE_ECDSA_3DES_EDE_CBC_SHA", 0xC012: "ECDHE_RSA_3DES_EDE_CBC_SHA", 0x0018: "DH_anon_RC4_128_MD5",
    0x001B: "DH_anon_3DES_EDE_CBC_SHA", 0x0034: "DH_anon_AES_128_CBC_SHA", 0x003A: "DH_anon_AES_256_CBC_SHA"}
COMMON = (0xC02F, 0xC030, 0xC02B, 0xC02C, 0xC013, 0xC014, 0xC009, 0xC00A, 0x0033, 0x0039, 0x002F, 0x0035, 0x000A, 0xC012, 0x0005)


# ---------------------------------------------------------------- bare greeting
def client_hello(version: int, suites, name: str = "") -> bytes:
    def ext(kind: int, body: bytes) -> bytes:
        return struct.pack("!HH", kind, len(body)) + body
    exts = ext(10, b"\x00\x08" + struct.pack("!4H", 29, 23, 24, 25)) + ext(11, b"\x01\x00")
    if version >= 0x0303:
        exts += ext(13, b"\x00\x10" + struct.pack("!8H", 0x0403, 0x0804, 0x0401, 0x0503, 0x0805, 0x0501, 0x0201, 0x0203))
    if name:
        n = name.encode("idna")
        exts = ext(0, struct.pack("!HBH", len(n) + 3, 0, len(n)) + n) + exts
    ciphers = b"".join(struct.pack("!H", s) for s in suites)
    body = struct.pack("!H", version) + os.urandom(32) + b"\0" + struct.pack("!H", len(ciphers)) + ciphers + b"\x01\x00" + struct.pack("!H", len(exts)) + exts
    hs = b"\x01" + len(body).to_bytes(3, "big") + body
    return b"\x16\x03\x01" + struct.pack("!H", len(hs)) + hs


def _read(s: socket.socket, n: int) -> bytes:
    out = b""
    while len(out) < n:
        part = s.recv(n - len(out))
        if not part:
            raise EOFError
        out += part
    return out


def probe(address: str, port: int, version: int, suites, name: str, timeout: float) -> tuple[int, int] | None:
    """(version, cipher suite) that the server picks, or None if it refuses."""
    try:
        with connect(address, port, timeout) as s:
            s.sendall(client_hello(version, suites, name))
            kind, _, length = struct.unpack("!BHH", _read(s, 5))
            if kind != 22 or length < 40:
                return None
            d = _read(s, min(length, 200))
            if d[0] != 2:
                return None
            picked, sid = struct.unpack("!H", d[4:6])[0], d[38]
            return picked, struct.unpack("!H", d[39 + sid:41 + sid])[0]
    except (OSError, EOFError, struct.error, IndexError, CheckError):
        return None


def assess(address: str, port: int, name: str, timeout: float) -> dict[str, Any]:
    accepted: dict[str, bool] = {}
    for label, v in OLD.items():
        r = probe(address, port, v, COMMON, name, timeout)
        accepted[label] = r is not None and r[0] == v
    for label, tv in MODERN.items():
        try:
            handshake(address, port, name, timeout, tv)[0].close()
            accepted[label] = True
        except CheckError:
            accepted[label] = False
    weak, left = [], dict(WEAK)
    while left:  # the server names one suite at a time
        r = probe(address, port, 0x0303, left, name, timeout)
        if not r or r[1] not in left:
            break
        weak.append(left.pop(r[1]))
    old = [k for k in OLD if accepted[k]]
    grade = "weak" if old or weak else "good" if accepted["TLS 1.3"] else "acceptable"
    return {"protocols": accepted, "weak_ciphers": weak, "grade": grade if any(accepted.values()) else ""}


# ---------------------------------------------------------------- normal connection
def context(verify: bool, ca: str = "") -> ssl.SSLContext:
    if verify:
        ctx = ssl.create_default_context()
        if ca:
            ctx.load_verify_locations(cadata=ca)
    else:
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.check_hostname = False  # the name is compared separately, so that both results can be shown
    ctx.verify_mode = ssl.CERT_REQUIRED if verify else ssl.CERT_NONE
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    return ctx


def handshake(address: str, port: int, name: str, timeout: float, only: ssl.TLSVersion | None = None, ctx: ssl.SSLContext | None = None) -> tuple[ssl.SSLSocket, str]:
    ctx = ctx or context(False)
    if only:
        ctx.minimum_version = ctx.maximum_version = only
    raw = connect(address, port, timeout)
    try:
        return ctx.wrap_socket(raw, server_hostname=name or None), ""
    except ssl.SSLCertVerificationError as e:
        raw.close()
        raise CheckError(e.verify_message or "certificate not trusted") from None
    except ssl.SSLError as e:
        raw.close()
        raise CheckError(f"TLS handshake failed ({(e.reason or str(e)).replace('_', ' ').lower()})") from None
    except OSError as e:
        raw.close()
        raise CheckError(f"TLS handshake failed ({e or type(e).__name__})") from None


def _name(n: x509.Name) -> str:
    cn = n.get_attributes_for_oid(NameOID.COMMON_NAME)
    org = n.get_attributes_for_oid(NameOID.ORGANIZATION_NAME)
    return ", ".join(str(a[0].value) for a in (cn, org) if a)[:500] or n.rfc4514_string()[:500]


def names_of(cert: x509.Certificate) -> list[str]:
    try:
        san = cert.extensions.get_extension_for_oid(ExtensionOID.SUBJECT_ALTERNATIVE_NAME).value
        return [str(x.value) for x in san if isinstance(x, (x509.DNSName, x509.IPAddress))]
    except (x509.ExtensionNotFound, ValueError):
        return []


def matches(host: str, names: list[str]) -> bool:
    """RFC 6125: only subject alternative names count, and a wildcard replaces exactly the first label."""
    try:
        return str(ipaddress.ip_address(host)) in names
    except ValueError:
        h = host.lower().rstrip(".")
        return any(h == n.lower() or (n.startswith("*.") and "." in h and h.split(".", 1)[1] == n[2:].lower()) for n in names)


def key_text(cert: x509.Certificate) -> tuple[str, bool]:
    """Description and whether the key is long enough."""
    k = cert.public_key()
    if isinstance(k, rsa.RSAPublicKey):
        return f"RSA {k.key_size}", k.key_size >= 2048
    if isinstance(k, ec.EllipticCurvePublicKey):
        return f"EC {k.curve.name}", k.key_size >= 224
    if isinstance(k, (ed25519.Ed25519PublicKey, ed448.Ed448PublicKey)):
        return type(k).__name__.lstrip("_").replace("PublicKey", ""), True
    return ("DSA" if isinstance(k, dsa.DSAPublicKey) else type(k).__name__)[:40], False


def describe(der: bytes, chain: list[bytes], host: str) -> dict[str, Any]:
    c = x509.load_der_x509_certificate(der)
    names = names_of(c)
    key, strong = key_text(c)
    sig = c.signature_hash_algorithm.name if c.signature_hash_algorithm else "ed25519"
    links = []
    for d in chain:
        try:
            x = x509.load_der_x509_certificate(d)
            links.append({"subject": _name(x.subject), "issuer": _name(x.issuer), "not_after": x.not_valid_after_utc.isoformat()})
        except ValueError:
            links.append({"subject": "unreadable", "issuer": "", "not_after": ""})
    return {"fingerprint": hashlib.sha256(der).hexdigest(), "subject": _name(c.subject), "issuer": _name(c.issuer), "serial": f"{c.serial_number:x}"[:80], "sans": names[:200],
            "not_before": c.not_valid_before_utc, "not_after": c.not_valid_after_utc, "key": key, "signature": sig, "self_signed": c.subject == c.issuer, "chain": links,
            "hostname_ok": matches(host, names), "key_ok": strong and sig not in ("md5", "sha1")}


def _chain(s: ssl.SSLSocket) -> list[bytes]:
    get = getattr(s, "get_unverified_chain", None) or getattr(getattr(s, "_sslobj", None), "get_unverified_chain", None)  # public since Python 3.13
    try:
        return [c if isinstance(c, bytes) else c.public_bytes(2) for c in get()] if get else []  # 2 = DER
    except (ssl.SSLError, ValueError, AttributeError, TypeError):
        return []


def inspect(address: str, port: int, host: str, timeout: float, ca: str = "") -> dict[str, Any]:
    """Certificate and chain result of one server. Raises CheckError if no TLS 1.2 or 1.3 connection is possible."""
    name = "" if _is_ip(host) else host
    s, _ = handshake(address, port, name, timeout)
    with s:
        der = s.getpeercert(binary_form=True)
        if not der:
            raise CheckError("The server sent no certificate")
        chain = _chain(s)
        info = {**describe(der, chain, host), "version": (s.version() or "").replace("TLSv", "TLS "), "cipher": (s.cipher() or ("",))[0]}
    try:
        handshake(address, port, name, timeout, ctx=context(True, ca))[0].close()
        info["chain_ok"], info["chain_error"] = True, ""
    except CheckError as e:
        info["chain_ok"], info["chain_error"] = False, str(e)[:300]
    return info


def _is_ip(host: str) -> bool:
    try:
        ipaddress.ip_address(host)
        return True
    except ValueError:
        return False


def judge(c: dict[str, Any], assessment: dict[str, Any], at: datetime | None = None) -> tuple[str, str, float]:
    """State, evidence and remaining days."""
    days = (c["not_after"] - (at or datetime.now(UTC))).total_seconds() / 86400
    bad = []
    if days < 0:
        bad.append(f"expired on {c['not_after']:%d %b %Y}")
    elif c["not_before"] > (at or datetime.now(UTC)):
        bad.append(f"not valid before {c['not_before']:%d %b %Y}")
    if not c["chain_ok"] and days >= 0:
        bad.append(f"chain not trusted: {c['chain_error']}")
    if not c["hostname_ok"]:
        bad.append("host name does not match")
    if not c["key_ok"]:
        bad.append(f"weak key or signature ({c['key']}, {c['signature']})")
    old = [k for k in OLD if assessment.get("protocols", {}).get(k)]
    if old:
        bad.append(f"accepts {' and '.join(old)}")
    if assessment.get("weak_ciphers"):
        bad.append(f"accepts weak ciphers ({', '.join(assessment['weak_ciphers'][:3])})")
    head = f"Certificate valid until {c['not_after']:%d %b %Y} ({int(days)} days), {c['version']}"
    return ("DEGRADED", "; ".join(["Certificate " + bad[0], *bad[1:]]), days) if bad else ("HEALTHY", head, days)
