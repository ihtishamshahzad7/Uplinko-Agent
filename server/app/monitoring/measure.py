"""Traffic rates and stored measurements."""
from datetime import datetime, timedelta

from sqlalchemy.orm import Session

from ..connectors.base import Interface
from ..models import DeviceInterface, InterfaceSample, Measurement, NetworkDevice, now

ERRORS, DISCARDS = ("rx_errors", "tx_errors", "crc_errors"), ("rx_drops", "tx_drops")


def increase(old: int, new: int, bits: int, limit: float | None = None) -> int | None:
    """Growth of a counter. A smaller value means a restart, except for a 32-bit counter that went past its end."""
    if new >= old:
        return new - old
    if bits == 32:
        wrapped = new + 2**32 - old
        if limit is not None and wrapped <= limit:
            return wrapped
    return None


def rate(old: dict, new: dict, key: str, seconds: float, bits: int, speed: int | None) -> int | None:
    if seconds < 1 or key not in old or key not in new:
        return None
    # A 32-bit counter can go round more than once at high speed; then the rate cannot be known.
    limit = speed / 8 * seconds * 1.1 if speed else None
    if bits == 32 and limit is not None and limit > 2**32:
        return None
    d = increase(old[key], new[key], bits, limit)
    return None if d is None else int(d * 8 / seconds)


def total(old: dict, new: dict, keys: tuple[str, ...]) -> int | None:
    parts = [max(0, new[k] - old[k]) for k in keys if k in old and k in new]
    return sum(parts) if parts else None


def update_interface(db: Session, dev: NetworkDevice, row: DeviceInterface, i: Interface, every: int, t: datetime) -> None:
    """Fills the current rates, and stores a sample when the last one is old enough."""
    if i.speed_bps:
        row.speed_bps = i.speed_bps
    if not i.counters:
        return
    old, seconds = row.counters or {}, (t - row.seen_at).total_seconds() if row.seen_at else 0
    row.errors_added, row.discards_added = total(old, i.counters, ERRORS) or 0, total(old, i.counters, DISCARDS) or 0
    if row.counter_bits == i.counter_bits:
        row.rx_bps, row.tx_bps = (rate(old, i.counters, k, seconds, i.counter_bits, row.speed_bps) for k in ("rx_bytes", "tx_bytes"))
    else:
        row.rx_bps = row.tx_bps = None
        row.sample_counters, row.sampled_at = {}, None
    row.counters, row.counter_bits = i.counters, i.counter_bits
    if row.sampled_at is None:
        row.sample_counters, row.sampled_at = i.counters, t
        return
    span = (t - row.sampled_at).total_seconds()
    if span < every * 0.95:
        return
    before = row.sample_counters
    # At high speed a 32-bit counter goes round within one sample period, so the short-term rate is the only honest value.
    rates = (row.rx_bps, row.tx_bps) if i.counter_bits == 32 else tuple(rate(before, i.counters, k, span, 64, row.speed_bps) for k in ("rx_bytes", "tx_bytes"))
    if i.admin_up is not False or any(rates):
        db.add(InterfaceSample(group_id=dev.group_id, device_id=dev.id, interface_name=row.name, seconds=int(span), oper_up=i.oper_up, rx_bps=rates[0], tx_bps=rates[1],
                               errors=total(before, i.counters, ERRORS), discards=total(before, i.counters, DISCARDS), at=t))
    row.sample_counters, row.sampled_at = i.counters, t


def store_device(db: Session, dev: NetworkDevice, every: int, t: datetime) -> None:
    if dev.measured_at and t - dev.measured_at < timedelta(seconds=every * 0.95):
        return
    h = dev.health or {}
    values = {"cpu_load": dev.cpu_load, "memory_used_pct": dev.memory_used_pct,
              **{k: h.get(k) for k in ("temperature", "rtt_ms", "loss_pct", "onts_online", "onts_total")}}
    for k, v in values.items():
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            db.add(Measurement(group_id=dev.group_id, target_type="device", target_id=dev.id, metric=k, value=float(v), at=t))
    dev.measured_at = t


def store_check(db: Session, group_id: int, check_id: int, values: dict[str, float | None]) -> None:
    t = now()
    db.add_all(Measurement(group_id=group_id, target_type="check", target_id=check_id, metric=k, value=float(v), at=t) for k, v in values.items() if v is not None)
