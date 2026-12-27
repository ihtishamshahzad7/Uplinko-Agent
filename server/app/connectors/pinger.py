"""ICMP echo with loss and round-trip time, using the system's ping without any extra privilege."""
import re
import subprocess
from dataclasses import dataclass


@dataclass
class Ping:
    sent: int = 0
    received: int = 0
    rtt_min: float | None = None
    rtt_avg: float | None = None
    rtt_max: float | None = None

    @property
    def loss_pct(self) -> float:
        return round(100 * (1 - self.received / self.sent), 1) if self.sent else 100.0


def parse(text: str) -> Ping:
    p = Ping()
    if m := re.search(r"(\d+) packets transmitted, (\d+) (?:packets )?received", text):
        p.sent, p.received = int(m[1]), int(m[2])
    if m := re.search(r"= ([\d.]+)/([\d.]+)/([\d.]+)", text):
        p.rtt_min, p.rtt_avg, p.rtt_max = (float(x) for x in m.groups())
    return p


def ping(address: str, count: int = 3, timeout: int = 2) -> Ping:
    try:
        r = subprocess.run(["ping", "-n", "-c", str(count), "-i", "0.3", "-W", str(timeout), "--", address], capture_output=True, text=True,
                           timeout=count * 0.3 + timeout + 10, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return Ping()
    return parse(r.stdout)
