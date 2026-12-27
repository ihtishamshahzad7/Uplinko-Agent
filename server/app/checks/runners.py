"""One function for each kind of check. All get an approved address and return an Outcome, or raise CheckError if the service failed."""
import http.client
import re
import socket
import struct
import time
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

from ..connectors import pinger
from . import tls
from .net import CheckError, Outcome, connect

DEFAULT_PORT = {"http": 80, "https": 443, "tls": 443, "dns": 53, "ntp": 123}
NTP_EPOCH = 2208988800
MAX_BODY = 262_144


def _ms(start: float) -> float:
    return round((time.monotonic() - start) * 1000, 1)


def _slow(o: Outcome, opt: dict[str, Any]) -> Outcome:
    limit = opt.get("warn_ms")
    if limit and o.response_ms is not None and o.response_ms > limit and o.state == "HEALTHY":
        o.state, o.evidence = "DEGRADED", f"{o.evidence}; slower than {limit} ms"
    return o


def run_icmp(address: str, port: int | None, host: str, opt: dict[str, Any], timeout: int, before: dict[str, Any]) -> Outcome:
    p = pinger.ping(address, opt.get("count", 5), min(timeout, 10))
    if not p.received:
        raise CheckError("No ping reply")
    o = Outcome(response_ms=p.rtt_avg, evidence=f"{p.received} of {p.sent} replies, average {p.rtt_avg} ms",
                metrics={"loss_pct": p.loss_pct}, details={"rtt_min": p.rtt_min, "rtt_max": p.rtt_max, "loss_pct": p.loss_pct})
    if p.loss_pct > opt.get("warn_loss_pct", 20):
        o.state = "DEGRADED"
        o.evidence += f"; {p.loss_pct}% lost"
    return o


def run_tcp(address: str, port: int | None, host: str, opt: dict[str, Any], timeout: int, before: dict[str, Any]) -> Outcome:
    start = time.monotonic()
    connect(address, port or 0, timeout).close()
    return Outcome(response_ms=_ms(start), evidence=f"Port {port} accepts connections")


def _expected(status: int, rule: str) -> bool:
    return any(int(a) <= status <= int(b or a) for a, b in re.findall(r"(\d{3})(?:-(\d{3}))?", rule or "200-399"))


def run_http(address: str, port: int | None, host: str, opt: dict[str, Any], timeout: int, before: dict[str, Any], secure: bool = False) -> Outcome:
    port, start = port or (443 if secure else 80), time.monotonic()
    cert = None
    if secure:
        cert = _certificate(address, port, host, opt, timeout, before)
        start = time.monotonic()
        s, _ = tls.handshake(address, port, "" if tls._is_ip(host) else host, timeout)
    else:
        s = connect(address, port, timeout)
    c = http.client.HTTPConnection(host, port, timeout=timeout)
    c.sock = s
    try:
        # The address is already fixed, and redirects are reported but never followed.
        c.request(opt.get("method", "GET"), opt.get("path") or "/", headers={"User-Agent": "Uplinko-Agent", "Accept": "*/*", "Connection": "close"})
        r = c.getresponse()
        body = r.read(MAX_BODY)
    except (http.client.HTTPException, OSError) as e:
        raise CheckError(f"No valid HTTP answer ({str(e) or type(e).__name__})") from None
    finally:
        c.close()
    ms = _ms(start)
    o = Outcome(response_ms=ms, evidence=f"HTTP {r.status} in {ms:g} ms", details={"status": r.status, "bytes": len(body), "location": r.getheader("Location", "")[:300]})
    if not _expected(r.status, opt.get("expect_status", "")):
        raise CheckError(f"HTTP {r.status} instead of {opt.get('expect_status') or '200-399'}")
    if (want := opt.get("contains")) and want.encode() not in body:
        raise CheckError(f"HTTP {r.status}, but the expected text is missing")
    o = _slow(o, opt)
    if cert:
        o.certificate, o.metrics = cert.certificate, cert.metrics
        o.details |= cert.details
        if cert.state != "HEALTHY":
            o.state = cert.state
        o.evidence += "; " + cert.evidence[0].lower() + cert.evidence[1:]
    return o


def run_https(address: str, port: int | None, host: str, opt: dict[str, Any], timeout: int, before: dict[str, Any]) -> Outcome:
    return run_http(address, port, host, opt, timeout, before, secure=True)


def _certificate(address: str, port: int, host: str, opt: dict[str, Any], timeout: int, before: dict[str, Any]) -> Outcome:
    name = opt.get("server_name") or host
    start = time.monotonic()
    old = before.get("assessment") or {}
    fresh = old.get("at") and datetime.now(UTC) - datetime.fromisoformat(old["at"]) < timedelta(hours=24)
    try:
        c = tls.inspect(address, port, name, timeout, opt.get("ca") or "")
    except CheckError:
        a = tls.assess(address, port, "" if tls._is_ip(name) else name, timeout)
        accepted = [k for k, v in a["protocols"].items() if v]
        if accepted:
            raise CheckError(f"Only obsolete encryption is offered ({', '.join(accepted)})") from None
        raise
    ms = _ms(start)
    if not fresh or old.get("fingerprint") != c["fingerprint"]:  # the protocol test needs several connections, so once a day is enough
        old = {**tls.assess(address, port, "" if tls._is_ip(name) else name, timeout), "at": datetime.now(UTC).isoformat(), "fingerprint": c["fingerprint"]}
    state, evidence, days = tls.judge(c, old)
    cert = {**c, "protocols": old["protocols"], "weak_ciphers": old["weak_ciphers"], "grade": old["grade"]}
    return Outcome(state, evidence, ms, {"cert_days": round(days, 1)}, {"assessment": old, "tls_version": c["version"], "cipher": c["cipher"]}, cert)


def run_tls(address: str, port: int | None, host: str, opt: dict[str, Any], timeout: int, before: dict[str, Any]) -> Outcome:
    return _slow(_certificate(address, port or 443, host, opt, timeout, before), opt)


def run_dns(address: str, port: int | None, host: str, opt: dict[str, Any], timeout: int, before: dict[str, Any]) -> Outcome:
    import dns.exception
    import dns.flags
    import dns.message
    import dns.query
    import dns.rcode
    import dns.rdatatype
    name, kind = opt.get("query") or "example.com", opt.get("record", "A")
    start = time.monotonic()
    try:
        r, tcp = dns.query.udp_with_fallback(dns.message.make_query(name, kind), address, timeout=timeout, port=port or 53)
    except dns.exception.Timeout:
        raise CheckError(f"The DNS server did not answer within {timeout} s") from None
    except (OSError, dns.exception.DNSException) as e:
        raise CheckError(f"DNS query failed ({str(e) or type(e).__name__})") from None
    ms, code = _ms(start), dns.rcode.to_text(r.rcode())
    answers = [x.to_text() for rr in r.answer if rr.rdtype == dns.rdatatype.from_text(kind) for x in rr]
    if code != "NOERROR":
        raise CheckError(f"{name} {kind}: the DNS server answered {code}")
    if not answers:
        raise CheckError(f"{name} has no {kind} record on this server")
    want = opt.get("expect", "")
    if want and not any(want.lower().rstrip(".") == a.lower().rstrip(".").strip('"') for a in answers):
        raise CheckError(f"{name} {kind} is {', '.join(answers[:3])} instead of {want}")
    details = {"answers": answers[:20], "authoritative": bool(r.flags & dns.flags.AA), "tcp": tcp}
    return _slow(Outcome(response_ms=ms, evidence=f"{name} {kind}: {', '.join(answers[:3])} in {ms:g} ms", details=details), opt)


def run_ntp(address: str, port: int | None, host: str, opt: dict[str, Any], timeout: int, before: dict[str, Any]) -> Outcome:
    """One SNTP exchange (RFC 4330). The offset is measured against this server's clock."""
    fam = socket.AF_INET6 if ":" in address else socket.AF_INET
    with socket.socket(fam, socket.SOCK_DGRAM) as s:
        s.settimeout(timeout)
        t1 = time.time()
        sent = struct.pack("!II", int(t1) + NTP_EPOCH, int(t1 % 1 * 2**32))
        try:
            s.connect((address, port or 123))
            s.send(b"\x23" + b"\0" * 39 + sent)
            d = s.recv(512)
        except TimeoutError:
            raise CheckError(f"The NTP server did not answer within {timeout} s") from None
        except OSError as e:
            raise CheckError(f"NTP is not reachable ({e.strerror or e})") from None
        t4 = time.time()
    if len(d) < 48 or d[0] & 7 != 4 or d[24:32] != sent:
        raise CheckError("The answer is not a valid NTP reply")
    leap, stratum = d[0] >> 6, d[1]

    def stamp(i: int) -> float:
        a, b = struct.unpack("!II", d[i:i + 8])
        return a - NTP_EPOCH + b / 2**32
    t2, t3 = stamp(32), stamp(40)
    offset, delay = round(((t2 - t1) + (t3 - t4)) / 2 * 1000, 1), round(max(0.0, (t4 - t1) - (t3 - t2)) * 1000, 1)
    ref = d[12:16].decode("ascii", "replace").strip("\0") if stratum <= 1 else ".".join(map(str, d[12:16]))
    if stratum == 0:
        raise CheckError(f"The NTP server refuses service ({ref})")
    o = Outcome(response_ms=delay, evidence=f"Stratum {stratum}, offset {offset:g} ms", metrics={"offset_ms": offset}, details={"stratum": stratum, "offset_ms": offset, "reference": ref})
    if leap == 3 or stratum >= 16:
        o.state, o.evidence = "DEGRADED", "The NTP server is not synchronized itself"
    elif abs(offset) > opt.get("max_offset_ms", 1000):
        o.state = "DEGRADED"
        o.evidence += f", more than the allowed {opt.get('max_offset_ms', 1000)} ms"
    return _slow(o, opt)


RUNNERS: dict[str, Callable[..., Outcome]] = {"icmp": run_icmp, "tcp": run_tcp, "http": run_http, "https": run_https, "tls": run_tls, "dns": run_dns, "ntp": run_ntp}
