"""The central schedule: no duplicate runs, own intervals, recovery after a crash, stale data, and one slow group cannot stop the others."""
import threading
import time
from datetime import timedelta

import pytest
from sqlalchemy import select, text, update

from app import connectors
from app.connectors.base import AuthError, ConnectorError, Facts
from app.database.session import system_session
from app.models import CollectionJob, Group, NetworkDevice, ServiceCheck, Tenant, now
from app.monitoring import scheduler, worker


@pytest.fixture
def devices(world, allow_loopback):
    """Adds polled devices to a group: make(group, count) -> ids."""
    def make(group: int, n: int = 1, **kw) -> list[int]:
        with system_session() as db:
            rows = [NetworkDevice(group_id=group, name=f"D{group}-{i}-{time.monotonic_ns()}", mgmt_address="127.0.0.1", access_method="ping", polling_enabled=True, **kw) for i in range(n)]
            db.add_all(rows)
            if not db.get(Group, group).authorized_networks:
                db.get(Group, group).authorized_networks = ["127.0.0.0/8"]
            db.commit()
            return [r.id for r in rows]
    return make


def job(i: int, kind="device") -> CollectionJob:
    with system_session() as db:
        return db.scalar(select(CollectionJob).where(CollectionJob.target_type == kind, CollectionJob.target_id == i))


def sync() -> int:
    with system_session() as db:
        return scheduler.sync_jobs(db)


def make_due():
    with system_session() as db:
        db.execute(update(CollectionJob).values(next_run_at=now() - timedelta(seconds=1)))
        db.commit()


def claim(who="worker:a:1", limit=10, skip=None):
    with system_session() as db:
        return scheduler.claim_due(db, who, limit, skip)


def test_schedule_follows_the_inventory(world, devices):
    a, b = devices(world["a"]), devices(world["a"], poll_interval_seconds=600)
    assert sync() == 2 and (job(a[0]).interval_seconds, job(b[0]).interval_seconds) == (60, 600)
    with system_session() as db:
        db.get(NetworkDevice, a[0]).polling_enabled = False
        db.get(NetworkDevice, b[0]).poll_interval_seconds = 30
        db.commit()
    assert sync() == 1 and job(a[0]) is None and job(b[0]).interval_seconds == 30


def test_a_shorter_interval_takes_effect_at_once(world, devices):
    i, = devices(world["a"], poll_interval_seconds=86400)
    sync()
    with system_session() as db:
        db.execute(update(CollectionJob).values(next_run_at=now() + timedelta(hours=20)))
        db.get(NetworkDevice, i).poll_interval_seconds = 60
        db.commit()
    sync()
    assert job(i).next_run_at <= now() + timedelta(seconds=61)


def test_disabled_account_and_switched_off_group_are_not_scheduled(world, devices, login):
    devices(world["a"])
    with system_session() as db:
        t = Tenant(name="Off Ltd", status="disabled", permissions=[])
        db.add(t)
        db.flush()
        g = Group(name="Main", tenant_id=t.id, authorized_networks=["127.0.0.0/8"])
        db.add(g)
        db.commit()
        gid = g.id
    devices(gid)
    assert sync() == 1
    login("eng_a").put(f"/api/monitoring/config?group_id={world['a']}", json={"enabled": False}).raise_for_status()
    assert sync() == 0


def test_two_workers_never_get_the_same_target(world, devices):
    ids = set(devices(world["a"], 40))
    sync()
    make_due()
    got, start = [], threading.Barrier(6)

    def work(n):
        start.wait()
        while jobs := claim(f"worker:{n}:1", 3):
            got.extend(j.target_id for j in jobs)
    ts = [threading.Thread(target=work, args=(n,)) for n in range(6)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert sorted(got) == sorted(ids)


def test_lease_blocks_and_ends_after_a_crash(world, devices):
    i, = devices(world["a"])
    sync()
    make_due()
    j, = claim()
    assert claim("worker:b:2") == []
    with system_session() as db:
        assert scheduler.claim(db, "device", i, world["a"], "web:x:1") is None  # "read now" waits too
        db.execute(update(CollectionJob).values(lease_until=now() - timedelta(seconds=1)))  # the process died long ago
        db.commit()
    k, = claim("worker:b:2")
    with system_session() as db:
        scheduler.finish(db, j, "worker:a:1", True)  # the late result of the dead process does not free the new lease
    assert job(i).lease_owner == "worker:b:2" and k.target_id == i
    with system_session() as db:
        assert scheduler.release(db, "worker") == 1
    assert claim() != []


def test_next_run_success_and_failure(world, devices):
    i, = devices(world["a"])
    sync()
    make_due()
    j, = claim()
    with system_session() as db:
        scheduler.finish(db, j, "worker:a:1", True)
    ok = job(i)
    assert ok.last_success_at and ok.runs == 1 and timedelta(seconds=55) < ok.next_run_at - now() <= timedelta(seconds=60)
    waits = []
    for _ in range(3):
        make_due()
        j, = claim()
        with system_session() as db:
            scheduler.finish(db, j, "worker:a:1", False, "login refused", backoff=True)
        waits.append(round((job(i).next_run_at - now()).total_seconds() / 60))
    bad = job(i)
    assert waits == [1, 2, 4] and bad.consecutive_failures == 3 and bad.last_success_at == ok.last_success_at and bad.last_error == "login refused"


def test_missed_runs_are_skipped_not_repeated(world, devices):
    i, = devices(world["a"])
    sync()
    with system_session() as db:
        db.execute(update(CollectionJob).values(next_run_at=now() - timedelta(hours=5)))
        db.commit()
    j, = claim()
    with system_session() as db:
        scheduler.finish(db, j, "worker:a:1", True)
    assert job(i).next_run_at > now() and claim() == []


def run_monitor(monkeypatch, seconds: float, until=None, workers=4) -> worker.Monitor:
    m = worker.Monitor()
    m.workers = workers
    end = time.monotonic() + seconds
    try:
        while time.monotonic() < end and not (until and until()):
            m.step()
            time.sleep(0.05)
    finally:
        m.pool.shutdown(wait=True)
        m.judge.shutdown(wait=True)
    return m


def test_a_slow_group_does_not_stop_the_others(world, devices, monkeypatch):
    slow, quick = devices(world["a"], 12), devices(world["b"], 3)
    seen, busy, worst = [], 0, 0
    lock = threading.Lock()

    def fake(method, target, full=True):
        nonlocal busy, worst
        with lock:
            busy += 1
            worst = max(worst, busy)
        time.sleep(0.6 if target.timeout == 77 else 0.01)
        with lock:
            busy -= 1
            seen.append(target.timeout)
        return Facts()
    monkeypatch.setattr(connectors, "collect", fake)
    with system_session() as db:
        db.execute(update(NetworkDevice).where(NetworkDevice.id.in_(slow)).values(timeout_seconds=77))
        db.commit()

    def done():
        return all((x := job(i)) and x.last_success_at for i in quick)
    start = time.monotonic()
    run_monitor(monkeypatch, 15, done)
    assert done() and time.monotonic() - start < 4 and worst <= 4


def test_monitor_survives_errors_and_records_them(world, devices, monkeypatch):
    good, bad, refused = devices(world["a"], 3)
    answers = {good: Facts(health={"rtt_ms": 2.5}), bad: RuntimeError("bug in a connector"), refused: AuthError("The device refused the login")}
    from app.discovery import collector
    order = iter([])

    def build(db, dev):
        t = original(db, dev)
        t.username = str(dev.id)
        return t
    original = collector.build_target
    monkeypatch.setattr(worker, "build_target", build)

    def fake(method, target, full=True):
        a = answers[int(target.username)]
        if isinstance(a, Exception):
            raise a
        return a
    monkeypatch.setattr(connectors, "collect", fake)
    run_monitor(monkeypatch, 12, lambda: all((x := job(i)) and x.runs for i in (good, bad, refused)))
    assert job(good).last_success_at and "Internal error (RuntimeError)" in job(bad).last_error and "refused the login" in job(refused).last_error
    assert job(bad).lease_until is None  # the lease is returned even after a crash inside the connector
    assert list(order) == []


def test_failing_device_goes_down_and_recovers(world, devices, monkeypatch, login):
    i, = devices(world["a"])
    monkeypatch.setattr(connectors, "icmp", lambda a: False)
    c = login("eng_a")
    c.put(f"/api/monitoring/config?group_id={world['a']}", json={"retries": 0, "down_after_failures": 2}).raise_for_status()
    alive = {"v": False}

    def fake(method, target, full=True):
        if not alive["v"]:
            raise ConnectorError("No ping reply")
        return Facts(health={"rtt_ms": 1.0, "loss_pct": 0})
    monkeypatch.setattr(connectors, "collect", fake)
    for _ in range(2):
        worker.cycle(0, [world["a"]])
    assert c.get(f"/api/devices/{i}").json()["status"] == "DOWN" and c.get(f"/api/alerts?group_id={world['a']}").json()[0]["event"] == "Device unavailable"
    alive["v"] = True
    worker.cycle(1, [world["a"]])
    assert c.get(f"/api/devices/{i}").json()["status"] == "HEALTHY" and c.get(f"/api/alerts?group_id={world['a']}").json() == []
    s = c.get(f"/api/schedule?group_id={world['a']}").json()
    assert s["jobs"][0]["last_success_at"] and s["jobs"][0]["consecutive_failures"] == 0 and "lease_owner" not in s["jobs"][0]


def test_stale_data_is_marked(world, devices, login):
    with system_session() as db:
        c = ServiceCheck(group_id=world["a"], name="Portal", kind="http", host="127.0.0.1", state="HEALTHY", last_checked_at=now() - timedelta(hours=2), interval_seconds=60)
        db.add(c)
        db.commit()
        cid = c.id
    worker.evaluate_groups([world["a"]])
    e = login("eng_a")
    assert e.get(f"/api/checks/{cid}").json()["state"] == "STALE" and [a["event"] for a in e.get(f"/api/alerts?group_id={world['a']}").json()] == ["Monitoring data is stale"]


def test_reading_now_is_refused_while_the_device_is_being_read(lab, world):
    c, _, devs, _ = lab
    with system_session() as db:
        assert scheduler.claim(db, "device", devs["SW-1"], world["a"], "worker:a:1")
    r = c.post(f"/api/devices/{devs['SW-1']}/collect")
    assert r.status_code == 409 and "being read" in r.json()["detail"]
    with system_session() as db:
        scheduler.release(db, "worker")
    assert c.post(f"/api/devices/{devs['SW-1']}/collect").status_code == 200


def test_history_is_kept_and_old_values_are_removed(lab, world):
    """Traffic history: rates come from counters, survive a missing interface, and end with the retention time."""
    c, _, devs, routers = lab
    d = devs["MikroTik-1"]
    port = routers["MikroTik-1"].data["/interface/print"][0]
    port |= {"rx-byte": "1000", "tx-byte": "1000", "rx-error": "0", "rx-drop": "1"}
    c.post(f"/api/devices/{d}/collect").raise_for_status()

    def back(seconds):
        with system_session() as db:
            db.execute(text("UPDATE device_interfaces SET seen_at = seen_at - make_interval(secs => :s), sampled_at = sampled_at - make_interval(secs => :s)"), {"s": seconds})
            db.execute(text("UPDATE network_devices SET measured_at = measured_at - make_interval(secs => :s)"), {"s": seconds})
            db.commit()
    back(300)
    port |= {"rx-byte": str(1000 + 37_500_000), "tx-byte": "76000", "rx-error": "4", "rx-drop": "3"}
    c.post(f"/api/devices/{d}/collect").raise_for_status()
    i = next(x for x in c.get(f"/api/devices/{d}").json()["interfaces"] if x["name"] == "ether1")
    assert 980_000 < i["rx_bps"] <= 1_000_000 and i["errors_added"] == 4 and i["discards_added"] == 2
    h = c.get(f"/api/devices/{d}/interfaces/{i['id']}/history?span=6h").json()
    assert len(h["points"]) == 1 and 980_000 < h["points"][0]["rx"] <= 1_000_000 and (h["points"][0]["errors"], h["points"][0]["discards"]) == (4, 2)
    back(300)
    port |= {"rx-byte": "10"}  # the router restarted
    c.post(f"/api/devices/{d}/collect").raise_for_status()
    assert next(x for x in c.get(f"/api/devices/{d}").json()["interfaces"] if x["name"] == "ether1")["rx_bps"] is None
    assert c.get(f"/api/devices/{d}/history").json()["metrics"]["cpu_load"][0]["avg"] == 7
    with system_session() as db:
        db.execute(text("UPDATE interface_samples SET at = at - interval '100 days'"))
        db.execute(text("UPDATE measurements SET at = at - interval '89 days'"))
        db.commit()
        worker.cleanup(db)
        left = [db.scalar(text(f"SELECT count(*) FROM {t}")) for t in ("interface_samples", "measurements")]
    assert left[0] == 0 and left[1] > 0
