"""Receives syslog on UDP and TCP. Run with: python -m app.syslog.receiver

A message is stored only if its sender's address belongs to exactly one known device in an approved network.
Everything else is counted and thrown away, so that no client can see or fill another client's log.
"""
import asyncio
import ipaddress
import logging
import signal
import time
from collections import Counter
from pathlib import Path

from sqlalchemy import insert, or_, select

from ..core import runtime
from ..core.config import get_settings
from ..core.net import is_authorized
from ..database.session import system_session
from ..models import Group, IpAddress, NetworkDevice, SyslogMessage, Tenant, now
from .parse import parse

log = logging.getLogger("uplinko.syslog")
HEARTBEAT = Path("/tmp/uplinko-syslog.heartbeat")  # noqa: S108 - container-local liveness file
QUEUE = 20_000
MAX_LINE = 16_384
MAX_CONNECTIONS = 200


def load_sources() -> dict[str, tuple[int, int] | None]:
    """Sender address -> (group, device). None marks an address that several devices claim."""
    out: dict[str, tuple[int, int] | None] = {}

    def add(ip: str, group: int, device: int) -> None:
        if ip not in out:
            out[ip] = (group, device)
        elif out[ip] != (group, device):
            out[ip] = None
    with system_session() as db:
        off = select(Tenant.id).where(Tenant.status == "disabled")
        nets = dict(db.execute(select(Group.id, Group.authorized_networks).where(or_(Group.tenant_id.is_(None), Group.tenant_id.not_in(off)))).all())
        for d, g, ip in db.execute(select(NetworkDevice.id, NetworkDevice.group_id, NetworkDevice.mgmt_address).where(NetworkDevice.mgmt_address.is_not(None))):
            if g in nets and is_authorized(ip, nets[g]):
                add(ip, g, d)
        # A device may send from another of its own addresses. Only addresses read from the device itself count.
        for d, g, a in db.execute(select(IpAddress.device_id, IpAddress.group_id, IpAddress.address).where(IpAddress.source == "device")):
            ip = a.split("/")[0]
            if g in nets and is_authorized(ip, nets[g]):
                add(ip, g, d)
    return out


class Bucket:
    """Limits one sender: short bursts pass, a flood does not."""

    def __init__(self, rate: int):
        self.rate, self.tokens, self.at = rate, rate * 20.0, time.monotonic()

    def take(self) -> bool:
        t = time.monotonic()
        self.tokens, self.at = min(self.rate * 20.0, self.tokens + (t - self.at) * self.rate), t
        if self.tokens < 1:
            return False
        self.tokens -= 1
        return True


class Receiver:
    def __init__(self) -> None:
        self.sources: dict[str, tuple[int, int] | None] = {}
        self.queue: list[dict] = []
        self.buckets: dict[int, Bucket] = {}
        self.unknown: Counter[str] = Counter()
        self.stored = self.dropped = 0
        self.connections = 0

    def accept(self, ip: str, raw: bytes) -> bool:
        ip = str(getattr(ipaddress.ip_address(ip), "ipv4_mapped", None) or ip)
        src = self.sources.get(ip)
        if not src:
            if ip in self.unknown or len(self.unknown) < 500:
                self.unknown[ip] += 1
            return False
        group, device = src
        if len(self.queue) >= QUEUE or not self.buckets.setdefault(device, Bucket(get_settings().syslog_rate_per_source)).take():
            self.dropped += 1
            return False
        m = parse(raw)
        if not m.text:
            return False
        self.queue.append({"group_id": group, "device_id": device, "source_ip": ip, "reported_at": m.reported_at, "facility": m.facility, "severity": m.severity,
                           "program": m.program, "message": m.text, "at": now()})
        return True

    def flush(self) -> None:
        rows, self.queue = self.queue[:5000], self.queue[5000:]
        if not rows:
            return
        with system_session() as db:
            known = set(db.scalars(select(NetworkDevice.id).where(NetworkDevice.id.in_({r["device_id"] for r in rows}))))  # deleted a moment ago?
            if rows := [r for r in rows if r["device_id"] in known]:
                db.execute(insert(SyslogMessage), rows)
                db.commit()
                self.stored += len(rows)

    def report(self) -> None:
        with system_session() as db:
            runtime.write(db, "syslog", {"at": now().isoformat(), "stored": self.stored, "dropped": self.dropped, "known_sources": sum(v is not None for v in self.sources.values()),
                                         "ambiguous": sorted(k for k, v in self.sources.items() if v is None)[:50],
                                         "unknown": [{"address": a, "messages": n} for a, n in self.unknown.most_common(20)]})
            db.commit()

    # ------------------------------------------------------------ network
    def udp(self):
        outer = self

        class P(asyncio.DatagramProtocol):
            def datagram_received(self, data, addr):
                outer.accept(addr[0], data)
        return P()

    async def tcp(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        """RFC 6587: either 'LENGTH message' or one message per line."""
        ip = writer.get_extra_info("peername")[0]
        self.connections += 1
        try:
            if self.connections > MAX_CONNECTIONS or not self.sources.get(ip):
                self.accept(ip, b"")
                return
            while True:
                first = await asyncio.wait_for(reader.readexactly(1), 3600)
                if first.isdigit() and first != b"0":
                    head = first + await asyncio.wait_for(reader.readuntil(b" "), 30)
                    size = int(head)
                    if size > MAX_LINE:
                        return
                    self.accept(ip, await asyncio.wait_for(reader.readexactly(size), 30))
                elif first not in b"\r\n":
                    self.accept(ip, first + await asyncio.wait_for(reader.readuntil(b"\n"), 30))
        except (asyncio.IncompleteReadError, asyncio.LimitOverrunError, TimeoutError, ValueError, OSError):
            return
        finally:
            self.connections -= 1
            writer.close()


async def serve(r: Receiver, port: int, stop: asyncio.Event, host: str = "0.0.0.0") -> None:  # noqa: S104 - inside the container; publishing is optional
    loop = asyncio.get_running_loop()
    transport, _ = await loop.create_datagram_endpoint(r.udp, local_addr=(host, port))
    server = await asyncio.start_server(r.tcp, host, port, limit=MAX_LINE)
    log.info("listening on port %d, UDP and TCP", port)
    n = 0
    while not stop.is_set():
        try:
            if n % 30 == 0:
                r.sources = await loop.run_in_executor(None, load_sources)
            await loop.run_in_executor(None, r.flush)
            if n % 10 == 0:
                await loop.run_in_executor(None, r.report)
            HEARTBEAT.touch()
        except Exception:
            log.exception("Storing messages failed; trying again")
        n += 1
        try:
            await asyncio.wait_for(stop.wait(), 1)
        except TimeoutError:
            pass
    transport.close()
    server.close()
    r.flush()


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")

    async def run() -> None:
        stop = asyncio.Event()
        for sig in (signal.SIGTERM, signal.SIGINT):
            asyncio.get_running_loop().add_signal_handler(sig, stop.set)
        await serve(Receiver(), get_settings().syslog_listen_port, stop)
    asyncio.run(run())


if __name__ == "__main__":
    main()
