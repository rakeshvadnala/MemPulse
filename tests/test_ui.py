"""UI tests. They run on Qt's offscreen platform but use real samples from this PC."""
import os
import subprocess
import sys
import time
from pathlib import Path

os.environ["QT_QPA_PLATFORM"] = "offscreen"

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from mempulse.app import Application
from mempulse.core.models import GB, Event, ProcessSample, Snapshot
from mempulse.core.settings import Settings
from mempulse.ui import theme
from mempulse.ui.chart import nice_ceiling, segments
from mempulse.ui.process_table import ProcessTable


@pytest.fixture(scope="session")
def qt():
    app = QApplication.instance() or QApplication([])
    theme.apply(app)
    return app


@pytest.fixture
def running(qt, tmp_path):
    main = Application(qt, tmp_path)
    main.start()
    wait(qt, lambda: main.state.snapshot)
    yield main
    qt.aboutToQuit.disconnect(main.shutdown)
    main.shutdown()
    main.window.hide()


def wait(qt, ready, seconds=8):
    end = time.monotonic() + seconds
    while not ready():
        assert time.monotonic() < end, "timed out"
        qt.processEvents()
        time.sleep(0.01)


def proc(pid, size, name=None):
    return ProcessSample(pid, 1, name or f"p{pid}.exe", size, size, size)


def names(table):
    return [table.rows.index(r, 0).data() for r in range(table.rows.rowCount())]


def test_every_page_renders_live_data(qt, running, caplog):
    window = running.window
    for i in range(window.stack.count()):
        window.open_page(i)
        qt.processEvents()
        assert not window.grab().isNull()
    assert not [r for r in caplog.records if r.levelname == "ERROR"]
    percent = running.state.snapshot.memory.percent
    assert abs(float(window.pages[0].used.value.text().rstrip("%")) - percent) < 5
    assert window.pages[1].table.rows.rowCount() == len(running.state.processes) > 20


def test_layout_adapts_to_narrow_windows(qt, running):
    window = running.window
    window.resize(1300, 800)
    qt.processEvents()
    assert window.sidebar.width() == 200
    window.resize(640, 480)
    qt.processEvents()
    assert window.width() == 640 and window.sidebar.width() == 60


def test_selection_follows_process_when_order_changes(qt):
    table = ProcessTable()
    table.rows.load([proc(1, 3 * GB), proc(2, 2 * GB), proc(3, GB)], False, 32 * GB, 5, ())
    assert names(table) == ["p1.exe", "p2.exe", "p3.exe"]
    table.selectRow(1)
    table.rows.load([proc(2, 9 * GB), proc(1, GB), proc(4, 2 * GB), proc(5, 1)], False, 32 * GB, 5, ())
    assert names(table) == ["p2.exe", "p4.exe", "p1.exe", "p5.exe"]
    assert [i.row() for i in table.selectionModel().selectedRows()] == [0]
    table.rows.load([proc(1, GB)], False, 32 * GB, 5, ())
    assert names(table) == ["p1.exe"] and not table.selectionModel().selectedRows()


def test_search_filter_and_sort(qt):
    table = ProcessTable()
    table.rows.load([proc(11, 3 * GB, "Beta.exe"), proc(22, GB, "alpha.exe"), proc(33, GB, "svchost.exe")],
                    False, 32 * GB, 5, ())
    table.rows.set_filter("BET", "all")
    assert names(table) == ["Beta.exe"]
    table.rows.set_filter("22", "all")
    assert names(table) == ["alpha.exe"]
    table.rows.set_filter("", "system")
    assert names(table) == ["svchost.exe"]
    table.rows.set_filter("", "flagged")
    assert names(table) == ["Beta.exe"]
    table.rows.set_filter("", "all")
    table.sortByColumn(0, Qt.SortOrder.AscendingOrder)
    assert names(table) == ["alpha.exe", "Beta.exe", "svchost.exe"]


def test_settings_apply_and_persist(qt, running):
    page = running.window.pages[-1]
    page.thresholds.setText("70%, 95, abc, 500")
    page.thresholds.editingFinished.emit()
    page.interval.setCurrentIndex(0)
    assert page.thresholds.text() == "70, 95"
    assert running.state.settings.thresholds == (70, 95)
    assert Settings.load(running._settings_path) == running.state.settings


def test_alert_reaches_banner_and_notification(qt, running, monkeypatch):
    shown = []
    monkeypatch.setattr(running.tray, "showMessage", lambda *a: shown.append(a[0]))
    event = Event(time.time(), "threshold", "critical", "Memory is 95% used", "detail")
    spike = event._replace(kind="spike", title="spike")
    memory = running.state.snapshot.memory
    running._on_snapshot(Snapshot(memory, active=(event,), new_events=(event, spike)))
    assert shown == ["Memory is 95% used"] and running.window.banner.isVisible()
    assert running.state.events[:2] == [spike, event]
    running._on_snapshot(Snapshot(memory))
    assert not running.window.banner.isVisible()


def test_hide_slows_scans_and_show_resumes(qt, running):
    running.window.hide()
    assert running.sampler._visible is False
    running.window.show_window()
    assert running.sampler._visible is True


def test_export_from_window(qt, running, tmp_path):
    running.window.export_to(tmp_path / "out", 1)
    wait(qt, lambda: running.window.export.text() == "Export report", 20)
    assert (tmp_path / "out.xlsx").stat().st_size > 5000


@pytest.mark.parametrize("arguments", [[], ["--tray"]])
def test_real_entry_point_runs_once_and_logs_nothing(tmp_path, arguments):
    env = os.environ | {"MEMPULSE_DATA_DIR": str(tmp_path)}
    command = [sys.executable, "-m", "mempulse", *arguments]
    root = Path(__file__).resolve().parents[1]
    first = subprocess.Popen(command, env=env, cwd=root)
    try:
        time.sleep(4)
        assert first.poll() is None
        second = subprocess.run(command, env=env, cwd=root, timeout=20)
        assert second.returncode == 0 and first.poll() is None
        assert not (tmp_path / "mempulse.log").exists()
    finally:
        first.kill()
        first.wait()


def test_chart_helpers():
    assert segments([(0, 1), (2, 1), (100, 1)], 10) == [[(0, 1), (2, 1)], [(100, 1)]]
    assert [nice_ceiling(v) for v in (0, 3, 41, 100)] == [1, 4, 60, 100]
