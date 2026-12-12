import csv
import ctypes
import os
import sqlite3
import time

import pytest

from mempulse.core import winapi
from mempulse.core.alerts import COOLDOWN, AlertEngine
from mempulse.core.analytics import LeakDetector, SpikeDetector, group_apps, recommend
from mempulse.core.export import build_tables, write_report
from mempulse.core.models import GB, MB, AppGroup, Event, MemorySample, ProcessSample
from mempulse.core.sampler import Sampler
from mempulse.core.settings import Settings
from mempulse.core.storage import RETENTION, HistoryReader, HistoryWriter


def mem(pct=50.0, ts=1000.0, total=100 * GB, **kw):
    base = dict(ts=ts, total=total, available=int(total * (1 - pct / 100)), free=0, modified=0,
                committed=10 * GB, commit_limit=200 * GB, commit_peak=20 * GB, kernel_paged=0,
                kernel_nonpaged=0, process_count=3)
    return MemorySample(**(base | kw))


def proc(pid=10, created=1, name="app.exe", size=100 * MB):
    return ProcessSample(pid, created, name, size, size, size)


# --- Windows collector, against the live system

def test_memory_totals_are_consistent():
    reader = winapi.MemoryReader()
    assert reader.read().total  # works before the counters are ready
    assert reader.counters_tried.wait(20)
    m = reader.read()
    reader.close()
    assert 0 < m.available < m.total <= winapi.installed_memory()
    assert m.free is not None and 0 <= m.free <= m.available + 64 * MB
    assert 0 < m.cached < m.total
    assert 0 < m.committed <= m.commit_limit and m.committed <= m.commit_peak
    assert 0 < m.percent < 100


def test_bulk_scan_is_valid_and_sees_protected_processes():
    reader = winapi.ProcessReader()
    assert not reader.reduced
    names = {p.name.lower() for p in reader.read()}
    assert {"csrss.exe", "lsass.exe", "system"} <= names


def test_documented_fallback_agrees_with_bulk():
    reader = winapi.ProcessReader()
    bulk = {p.key: p for p in reader.read()}
    reader.reduced = True
    fallback = reader.read()
    shared = [(p, bulk[p.key]) for p in fallback if p.key in bulk]
    close = sum(abs(a.private_bytes - b.private_bytes) < 5 * MB for a, b in shared)
    assert len(shared) > 20 and close / len(shared) > 0.9


def test_real_allocation_is_measured():
    reader = winapi.ProcessReader()

    def mine():
        return next(p for p in reader.read() if p.pid == os.getpid())

    before = mine()
    block = ctypes.create_string_buffer(100 * MB)
    ctypes.memset(block, 1, 100 * MB)
    assert 95 * MB < mine().private_ws - before.private_ws < 115 * MB


def test_system_info_and_denied_path():
    info = winapi.system_info()
    assert info["hostname"] and "Windows" in info["os"] and info["cpu"]
    assert 0 < info["cores"] <= info["threads"]
    assert winapi.image_path(os.getpid()).lower().endswith(".exe")
    assert winapi.image_path(0) == ""


# --- Settings

def test_settings_round_trip_and_bad_input(tmp_path):
    path = tmp_path / "settings.json"
    assert Settings.load(path) == Settings()
    Settings(interval=5, thresholds=(70, 95)).save(path)
    assert Settings.load(path) == Settings(interval=5, thresholds=(70, 95))
    for text in ("{broken", "[]", "null"):
        path.write_text(text)
        assert Settings.load(path) == Settings()
    s = Settings.from_dict({"interval": 0, "thresholds": [90, 70, 70, 300], "low_memory_gb": -4,
                            "leak_window_min": "x", "notifications": "no", "unknown": 1})
    assert (s.interval, s.thresholds, s.low_memory_gb) == (1, (70, 90), 0.1)
    assert s.leak_window_min == 15 and s.notifications is True


# --- Alerts

def test_threshold_needs_two_samples_and_does_not_repeat_while_hovering():
    engine, s, counts = AlertEngine(), Settings(thresholds=(80,)), []
    for i, pct in enumerate([81, 79, 81, 82, 79, 81, 78, 82, 81]):
        counts.append(len(engine.update(mem(pct), s, "", i)[1]))
    assert counts == [0, 0, 0, 1, 0, 0, 0, 0, 0]


def test_highest_threshold_notifies_once_and_escalates():
    engine, s = AlertEngine(), Settings(thresholds=(70, 80, 90))
    engine.update(mem(85), s, "", 0)
    assert [e.severity for e in engine.update(mem(85), s, "", 1)[1]] == ["warning"]
    engine.update(mem(95), s, "", 2)
    assert [e.severity for e in engine.update(mem(95), s, "", 3)[1]] == ["critical"]
    active, new = engine.update(mem(82), s, "", 4)
    assert active and not new


def test_cooldown_delays_but_does_not_lose_an_alert():
    engine, s = AlertEngine(), Settings(thresholds=(80,))

    def run(pct, now):
        return engine.update(mem(pct), s, "", now)[1]

    run(85, 0)
    assert run(85, 1)
    run(50, 2)
    run(85, 3)
    assert not run(85, 4)
    assert run(85, 1 + COOLDOWN)


def test_low_memory_alert():
    engine, s = AlertEngine(), Settings(thresholds=(), low_memory_gb=2)
    engine.update(mem(available=GB), s, "", 0)
    active, new = engine.update(mem(available=GB), s, "", 1)
    assert new[0].kind == "low" and active[0].severity == "critical"


# --- Detection

def test_spike_reported_once_and_reset_by_sleep():
    d = SpikeDetector()
    events = [d.add(mem(p, ts=t)) for t, p in [(0, 40), (2, 41), (4, 47), (6, 48)]]
    assert [e is not None for e in events] == [False, False, True, False]
    assert d.add(mem(80, ts=9000)) is None


def leaks_after(values_mb, name="app.exe"):
    detector, out = LeakDetector(), ()
    for minute, value in enumerate(values_mb):
        out = detector.update(minute * 60, [proc(name=name, size=value * MB)], 15, 100)
    return out


def test_leak_found_only_for_steady_growth():
    climbing = [200 + 20 * i for i in range(16)]
    assert leaks_after(climbing)[0].growth == 300 * MB
    assert not leaks_after(climbing[:15])                         # window not full
    assert not leaks_after([200] * 14 + [600, 600])               # one-off jump
    assert not leaks_after([5000 + 10 * i for i in range(16)])    # small relative growth
    assert not leaks_after([200 + i % 4 * 100 for i in range(16)])  # sawtooth
    assert not leaks_after(climbing, name="vmmem")


def test_pid_reuse_starts_fresh():
    d = LeakDetector()
    for i in range(16):
        out = d.update(i * 60, [proc(created=1 if i < 8 else 2, size=(200 + 20 * i) * MB)], 15, 100)
    assert not out


def test_grouping_and_recommendations():
    groups = group_apps([proc(1, name="svchost.exe", size=9 * GB), proc(2, size=GB), proc(3, size=GB)])
    assert groups[1] == AppGroup("app.exe", 2, 2 * GB, 2 * GB, 2 * GB)
    advice = recommend(mem(92), groups, (), {}, 5)
    assert advice[0].severity == "critical" and "app.exe" in advice[0].title
    assert not any("svchost" in a.title for a in advice)
    assert recommend(mem(30), groups, (), {}, 5)[0].severity == "good"
    assert "usual" in recommend(mem(30), groups, (), {"app.exe": GB}, 5)[0].title


# --- Storage

def test_history_round_trip_and_retention(tmp_path):
    path, now = tmp_path / "h.db", time.time()
    w = HistoryWriter(path)
    w.add_sample(mem(99, ts=now - RETENTION - 100))
    for i in range(120):
        w.add_sample(mem(40 if i != 60 else 70, ts=now - 240 + 2 * i))
    w.add_apps(now, [AppGroup("a.exe", 2, 5, 6, 7)])
    w.add_event(Event(now, "spike", "info", "t", "d"))
    w.close()
    r = HistoryReader(path)
    s = r.summary(0)
    assert s["peak"] == mem(70).used and 40 * GB < s["average"] < 42 * GB
    assert 4 <= len(r.series(0, 60)) <= 5
    assert r.top_apps(0, 5) == [("a.exe", 5.0, 5, 2)]
    assert r.app_series(0, 60, ["a.exe", "gone"])["gone"] == []
    assert r.events(0)[0].title == "t"
    r.close()


def test_damaged_history_is_set_aside(tmp_path):
    path = tmp_path / "h.db"
    path.write_bytes(b"not a database" * 500)
    HistoryWriter(path).close()
    assert (tmp_path / "h.damaged").exists()


# --- Sampler

def test_live_sampler_starts_stores_and_stops(tmp_path):
    seen = []
    sampler = Sampler(Settings(interval=1), HistoryWriter(tmp_path / "h.db"), seen.append)
    sampler.start()
    time.sleep(2.5)
    assert sampler.stop()
    assert 2 <= len(seen) <= 4 and len(seen[0].processes) > 20
    r = HistoryReader(tmp_path / "h.db")
    assert r._db.execute("SELECT COUNT(*) FROM samples").fetchone()[0] == len(seen)
    assert r.top_apps(0, 1)
    r.close()


def test_storage_failure_keeps_monitoring(tmp_path, monkeypatch):
    writer = HistoryWriter(tmp_path / "h.db")
    sampler = Sampler(Settings(), writer, lambda s: None)

    def full(force=False):
        raise sqlite3.OperationalError("disk full")

    monkeypatch.setattr(writer, "flush", full)
    snapshot = sampler.tick(0)
    assert "disk full" in snapshot.warning and snapshot.memory.total
    monkeypatch.undo()
    assert sampler.tick(20).warning == ""
    writer.close()


def test_hidden_window_scans_less(tmp_path):
    writer = HistoryWriter(tmp_path / "h.db")
    sampler = Sampler(Settings(), writer, lambda s: None)
    sampler.set_visible(False)
    scanned = [sampler.tick(t).processes is not None for t in (0, 2, 8, 10, 12)]
    assert scanned == [True, False, False, True, False]
    writer.close()


# --- Export

@pytest.mark.parametrize("suffix", [".csv", ".xlsx"])
def test_export_reads_back(tmp_path, suffix):
    w = HistoryWriter(tmp_path / "h.db")
    w.add_sample(mem(50, ts=time.time() - 5))
    w.close()
    r = HistoryReader(tmp_path / "h.db")
    tables = build_tables(r, 1, [proc(name="=cmd|calc.exe"), proc(size=GB)], winapi.system_info())
    r.close()
    files = write_report(tmp_path / f"report{suffix}", tables)
    if suffix == ".csv":
        assert len(files) == 5
        with (tmp_path / "report-processes.csv").open(encoding="utf-8-sig") as file:
            rows = list(csv.reader(file))
    else:
        from openpyxl import load_workbook
        book = load_workbook(files[0])
        assert book.sheetnames == ["Summary", "Memory", "Apps", "Processes", "Events"]
        rows = list(book["Processes"].values)
        assert book["Memory"].max_row == 2
    assert float(rows[1][2]) == 1024 and rows[2][0] == "'=cmd|calc.exe"
