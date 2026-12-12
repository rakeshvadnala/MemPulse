"""The dashboard pages. Each has `refresh(force)`, called only while it is the visible page."""
import math
import time
from collections import deque

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDoubleSpinBox, QFormLayout, QHBoxLayout, QLineEdit,
                               QSpinBox, QVBoxLayout, QWidget)

from ..core.analytics import recommend
from ..core.models import GB, Event, MemorySample, Snapshot, fmt_bytes
from ..core.settings import INTERVALS, Settings
from ..core.storage import RETENTION, HistoryReader
from ..core.winapi import uptime_seconds
from .chart import Line, Series, TimeChart, event_markers
from .process_table import ProcessTable
from .theme import ACCENT, SERIES, STATUS, level
from .widgets import (Card, NoticeList, Panel, ResponsiveGrid, Segments, fill_table, label, plain_table,
                      scroll_page)

LIVE_SECONDS = 300
# hours -> seconds per chart point; about 360 points at every range
BUCKETS = {1: 10, 6: 60, 12: 120, 24: 240}
RANGES = [("1 h", 1), ("6 h", 6), ("12 h", 12), ("24 h", 24)]
HISTORY_REFRESH = 10


class State:
    """What the pages read. Updated on the UI thread only."""

    def __init__(self, settings: Settings, reader: HistoryReader, system: dict):
        self.settings, self.reader, self.system = settings, reader, system
        self.snapshot: Snapshot | None = None
        self.processes = ()
        self.live: deque[MemorySample] = deque()
        self.events: list[Event] = reader.events(time.time() - RETENTION)

    def accept(self, snapshot: Snapshot):
        self.snapshot = snapshot
        if snapshot.processes is not None:
            self.processes = snapshot.processes
        self.live.append(snapshot.memory)
        while snapshot.memory.ts - self.live[0].ts > LIVE_SECONDS:
            self.live.popleft()
        if snapshot.new_events:
            cutoff = snapshot.memory.ts - RETENTION
            self.events = [*reversed(snapshot.new_events), *(e for e in self.events if e.ts >= cutoff)]


def clock(ts: float) -> str:
    today = time.localtime().tm_yday == time.localtime(ts).tm_yday
    return time.strftime("%H:%M" if today else "%a %H:%M", time.localtime(ts))


class _Page(QWidget):
    def __init__(self, state: State):
        super().__init__()
        self.state = state
        self.column = QVBoxLayout(self)
        self.column.setContentsMargins(0, 0, 0, 0)
        self.column.setSpacing(12)
        self._history_at = float("-inf")

    def history_due(self, force: bool, hours: int) -> bool:
        # Reading 24 hours takes about 0.2 s, so long ranges are re-read less often.
        now = time.monotonic()
        if force or now - self._history_at >= max(HISTORY_REFRESH, BUCKETS[hours] / 4):
            self._history_at = now
            return True
        return False

    def refresh(self, force=False):
        raise NotImplementedError


class OverviewPage(_Page):
    def __init__(self, state):
        super().__init__(state)
        self.used = Card("In use", "RAM held by apps, Windows and drivers.", meter=True)
        self.available = Card("Available", "RAM that apps can have right now: free memory plus cache that "
                                           "Windows gives back on demand.")
        self.cached = Card("Cached", "Recently used files and data kept in RAM for speed. "
                                     "Windows releases it when apps need it.")
        self.committed = Card("Committed", "Memory promised to apps, in RAM or the page file. Apps fail "
                                           "to get memory when this reaches its limit.", meter=True)
        cards = ResponsiveGrid([self.used, self.available, self.cached, self.committed], 215)

        self.range = Segments([("Live", 0), *RANGES], 0, lambda _: self.refresh(True))
        chart_panel = Panel("RAM in use", self.range)
        self.chart = TimeChart("Chart of RAM in use over time", lambda v: f"{v:.0f}%", self._describe)
        self.stats = label("", "muted", True)
        chart_panel.body.addWidget(self.chart, 1)
        chart_panel.body.addWidget(self.stats)

        apps = Panel("Largest apps")
        self.table = ProcessTable(limit=8)
        apps.body.addWidget(self.table)
        apps.body.addStretch()
        advice = Panel("Recommendations")
        self.advice = NoticeList(5)
        advice.body.addWidget(self.advice)
        advice.body.addStretch()
        lower = ResponsiveGrid([apps, advice], 400, columns=(2, 1), weights=[3, 2])

        area, column = scroll_page(cards, chart_panel, lower)
        column.setStretch(1, 1)
        self.column.addWidget(area)

    def _describe(self, percent):
        total = self.state.snapshot.memory.total
        return f"{percent:.1f}% ({fmt_bytes(percent / 100 * total)})"

    def refresh(self, force=False):
        snapshot, settings = self.state.snapshot, self.state.settings
        m = snapshot.memory
        status = level(m.percent, settings.thresholds)
        self.used.set(f"{m.percent:.0f}%", f"{fmt_bytes(m.used)} of {fmt_bytes(m.total)}", m.percent / 100,
                      ACCENT if status == "good" else STATUS[status])
        known = m.free is not None
        self.available.set(fmt_bytes(m.available), f"{fmt_bytes(m.free)} completely free, the rest is "
                                                   "reusable cache" if known else "Free memory and reusable cache")
        self.cached.set(fmt_bytes(m.cached), "Released when apps need it" if known else
                        "Waiting for Windows counters")
        commit = m.committed / m.commit_limit
        self.committed.set(f"{100 * commit:.0f}%", f"{fmt_bytes(m.committed)} of {fmt_bytes(m.commit_limit)} "
                                                   "limit", commit,
                           STATUS["critical"] if commit >= .9 else STATUS["warning"] if commit >= .8 else ACCENT)
        if snapshot.processes is not None or force:
            self.table.rows.load(snapshot.groups, True, m.total, settings.high_process_pct, snapshot.leaks)
            self.advice.set(recommend(m, snapshot.groups, snapshot.leaks, snapshot.baselines,
                                      settings.high_process_pct)[:5])
        if self.range.value == 0 or self.history_due(force, self.range.value):
            self._refresh_chart()

    def _refresh_chart(self):
        settings, hours = self.state.settings, self.range.value
        now = self.state.snapshot.memory.ts
        if hours == 0:
            start, gap = now - LIVE_SECONDS, max(15, 4 * settings.interval)
            points = [(m.ts, m.percent) for m in self.state.live]
            values = [v for _, v in points]
            peak = max(points, key=lambda p: p[1])
            average, first = sum(values) / len(values), points[0][0]
        else:
            start, gap = now - hours * 3600, max(3 * BUCKETS[hours], 4 * settings.interval)
            summary = self.state.reader.summary(start)
            if summary is None:
                self.chart.set_data([], start, now, gap, 100)
                self.stats.setText("")
                return
            total = summary["total"]
            points = [(r[0], 100 * r[1] / total) for r in self.state.reader.series(start, BUCKETS[hours])]
            peak = (summary["peak_ts"], 100 * summary["peak"] / total)
            average, first = 100 * summary["average"] / total, summary["first_ts"]
        events = [e for e in self.state.events if e.ts >= start]
        lines = [Line(t, f"{t}% alert", STATUS["critical" if t >= 90 else "warning"])
                 for t in settings.thresholds]
        self.chart.set_data([Series("In use", ACCENT, points)], start, now, gap, 100, lines=lines,
                            markers=event_markers(events), peak=peak)
        spikes = sum(e.kind == "spike" for e in events)
        text = (f"Average {average:.0f}%   ·   Peak {peak[1]:.0f}% at {clock(peak[0])}   ·   "
                f"{spikes} spike{'' if spikes == 1 else 's'}")
        if hours and first - start > 2 * BUCKETS[hours]:
            text += f"   ·   History starts {clock(first)}"
        self.stats.setText(text)


class ProcessesPage(_Page):
    def __init__(self, state):
        super().__init__(state)
        self.search = QLineEdit(placeholderText="Search by name or PID")
        self.search.setClearButtonEnabled(True)
        self.search.setAccessibleName("Search processes")
        self.show_only = QComboBox()
        self.show_only.setAccessibleName("Show")
        for text, value in (("Everything", "all"), ("Apps and services", "apps"),
                            ("Windows system", "system"), ("High or growing", "flagged")):
            self.show_only.addItem(text, value)
        self.view = Segments([("Processes", False), ("Grouped by app", True)], False,
                             lambda _: self.refresh(True))
        bar = QHBoxLayout()
        bar.addWidget(self.search, 1)
        bar.addWidget(self.show_only)
        bar.addWidget(self.view)
        self.column.addLayout(bar)
        panel = Panel()
        self.table = ProcessTable()
        self.count = label("", "muted")
        panel.body.addWidget(self.table, 1)
        panel.body.addWidget(self.count)
        self.column.addWidget(panel, 1)
        self.search.textChanged.connect(self._filter)
        self.show_only.currentIndexChanged.connect(self._filter)

    def _filter(self, *_):
        self.table.rows.set_filter(self.search.text(), self.show_only.currentData())
        self._recount()

    def _recount(self):
        shown, total = self.table.rows.rowCount(), len(self.table.rows._all)
        noun = "apps" if self.view.value else "processes"
        self.count.setText(f"Showing {shown} of {total} {noun}" if shown else
                           f"No {noun} match. Clear the search or change the filter.")

    def refresh(self, force=False):
        snapshot = self.state.snapshot
        if snapshot.processes is None and not force:
            return
        grouped = self.view.value
        self.table.rows.load(snapshot.groups if grouped else self.state.processes, grouped,
                             snapshot.memory.total, self.state.settings.high_process_pct, snapshot.leaks)
        self._recount()


class AnalyticsPage(_Page):
    APPS = 5

    def __init__(self, state):
        super().__init__(state)
        self.range = Segments(RANGES, 1, lambda _: self.refresh(True))
        bar = QHBoxLayout()
        self.coverage = label("", "muted")
        bar.addWidget(self.coverage)
        bar.addStretch()
        bar.addWidget(self.range)
        self.column.addLayout(bar)

        self.peak = Card("Peak in use")
        self.average = Card("Average in use")
        self.lowest = Card("Lowest available")
        self.spikes = Card("Spikes", "A spike is a rise of 5 points or more within a minute.")
        cards = ResponsiveGrid([self.peak, self.average, self.lowest, self.spikes], 215)
        memory = Panel("System memory")
        self.memory_chart = TimeChart("Chart of memory in use and cached", self._gb, fmt_bytes)
        memory.body.addWidget(self.memory_chart)
        apps = Panel("Apps using the most memory over time")
        self.apps_chart = TimeChart("Chart of memory by app", self._gb, fmt_bytes)
        apps.body.addWidget(self.apps_chart)
        self.table = plain_table(["App", "Average", "Peak", "Most processes"])
        self.table.setFixedHeight(340)
        apps.body.addWidget(self.table)
        area, _ = scroll_page(cards, memory, apps)
        self.column.addWidget(area, 1)
        self._slots = {}  # app -> colour index, so an app keeps its colour as ranks change

    @staticmethod
    def _gb(value):
        return f"{value / GB:.2f}".rstrip("0").rstrip(".") + " GB"

    def _colour(self, names):
        self._slots = {n: s for n, s in self._slots.items() if n in names}
        free = [i for i in range(self.APPS) if i not in self._slots.values()]
        for name in names:
            if name not in self._slots:
                self._slots[name] = free.pop(0)
        return {n: SERIES[s] for n, s in self._slots.items()}

    def refresh(self, force=False):
        if not self.history_due(force, self.range.value):
            return
        hours, reader = self.range.value, self.state.reader
        now = self.state.snapshot.memory.ts
        start, bucket = now - hours * 3600, BUCKETS[hours]
        gap = max(3 * bucket, 4 * self.state.settings.interval)
        summary = reader.summary(start)
        if summary is None:
            self.coverage.setText("Collecting the first samples…")
            return
        total = summary["total"]
        partial = summary["first_ts"] - start > 2 * bucket
        self.coverage.setText(f"History starts {clock(summary['first_ts'])}. Time when MemPulse was "
                              "closed is left blank." if partial else f"Last {hours} h")
        self.peak.set(fmt_bytes(summary["peak"]),
                      f"{100 * summary['peak'] / total:.0f}% at {clock(summary['peak_ts'])}")
        self.average.set(fmt_bytes(summary["average"]), f"{100 * summary['average'] / total:.0f}% of RAM")
        self.lowest.set(fmt_bytes(summary["lowest_available"]), f"of {fmt_bytes(total)}")
        spikes = [e for e in self.state.events if e.kind == "spike" and e.ts >= start]
        self.spikes.set(str(len(spikes)), f"Latest at {clock(spikes[0].ts)}" if spikes else "None in this period")

        rows = reader.series(start, bucket)
        self.memory_chart.set_data(
            [Series("In use", SERIES[0], [(r[0], r[1]) for r in rows]),
             Series("Cached", SERIES[2], [(r[0], r[3]) for r in rows if r[3] is not None])],
            start, now, gap, math.ceil(total / GB / 4) * 4 * GB,
            markers=event_markers(e for e in self.state.events if e.ts >= start))

        top = reader.top_apps(start, 10)
        names = [row[0] for row in top[:self.APPS]]
        colours, width = self._colour(names), max(60, bucket)
        data = reader.app_series(start, width, names)
        self.apps_chart.set_data([Series(n, colours[n], data[n]) for n in names], start, now, 3.5 * width,
                                 unit=GB)
        fill_table(self.table, [[n, fmt_bytes(a), fmt_bytes(p), str(c)] for n, a, p, c in top])


class AlertsPage(_Page):
    def __init__(self, state):
        super().__init__(state)
        active = Panel("Active now")
        self.active = NoticeList(3)
        active.body.addWidget(self.active)
        self.column.addWidget(active)
        log = Panel("Last 24 hours")
        self.table = plain_table(["Time", "Event", "Detail"], stretch=2)
        self.empty = label("No alerts or spikes recorded.", "muted")
        self.empty.setAlignment(Qt.AlignmentFlag.AlignTop)
        log.body.addWidget(self.empty, 1)
        log.body.addWidget(self.table, 1)
        self.column.addWidget(log, 1)
        self._shown = None

    def refresh(self, force=False):
        active = [(e.severity, e.title, e.detail) for e in self.state.snapshot.active]
        active += [("warning", f"{leak.name} keeps growing", f"PID {leak.key[0]}: up {fmt_bytes(leak.growth)} "
                    f"in {leak.minutes:.0f} min") for leak in self.state.snapshot.leaks]
        self.active.set(active[:3] or [("good", "No active alerts", "Memory is within your limits.")])
        events = self.state.events
        if events is not self._shown:
            self._shown = events
            self.empty.setVisible(not events)
            self.table.setVisible(bool(events))
            fill_table(self.table, [[clock(e.ts), e.title, e.detail] for e in events[:500]])


class SystemPage(_Page):
    def __init__(self, state):
        super().__init__(state)
        panel = Panel("This computer")
        form = QFormLayout()
        form.setHorizontalSpacing(40)
        form.setVerticalSpacing(12)
        form.setLabelAlignment(Qt.AlignmentFlag.AlignLeft)
        info = state.system
        self.memory, self.uptime, self.count, self.kernel = label(), label(), label(), label()
        self.uptime.setToolTip("With Windows Fast Startup, shutting down does not reset this. Restarting does.")
        cores = f"{info['cores']} cores, {info['threads']} threads" if info["cores"] else f"{info['threads']} threads"
        for name, value in (("Computer name", info["hostname"]), ("Operating system", info["os"]),
                            ("Version", info["version"]), ("Processor", info["cpu"]), ("", cores),
                            ("Physical memory", self.memory), ("Kernel memory", self.kernel),
                            ("Uptime", self.uptime), ("Running processes", self.count)):
            if isinstance(value, str):
                value = label(value)
                value.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            form.addRow(label(name, "muted"), value)
        panel.body.addLayout(form)
        self.column.addWidget(panel)
        self.column.addStretch()

    def refresh(self, force=False):
        m = self.state.snapshot.memory
        installed = self.state.system["installed"]
        usable = f"{m.total / GB:.1f} GB usable"
        self.memory.setText(f"{installed / GB:.0f} GB installed, {usable}" if installed else usable)
        self.kernel.setText(f"{fmt_bytes(m.kernel_paged)} paged, {fmt_bytes(m.kernel_nonpaged)} non-paged")
        minutes = int(uptime_seconds() // 60)
        days, hours = divmod(minutes // 60, 24)
        self.uptime.setText(f"{days} d {hours} h {minutes % 60} min")
        self.count.setText(str(m.process_count))


class SettingsPage(_Page):
    changed = Signal(object)

    def __init__(self, state):
        super().__init__(state)
        s = state.settings
        self.interval = QComboBox()
        for seconds in INTERVALS:
            self.interval.addItem(f"{seconds} second{'' if seconds == 1 else 's'}", seconds)
        self.interval.setCurrentIndex(INTERVALS.index(s.interval))
        self.thresholds = QLineEdit(", ".join(map(str, s.thresholds)))
        self.low = self._spin(QDoubleSpinBox, "low_memory_gb", s.low_memory_gb, " GB")
        self.high = self._spin(QDoubleSpinBox, "high_process_pct", s.high_process_pct, " % of RAM")
        self.window_min = self._spin(QSpinBox, "leak_window_min", s.leak_window_min, " minutes")
        self.growth = self._spin(QSpinBox, "leak_growth_mb", s.leak_growth_mb, " MB")
        self.notify = self._check("Show Windows notifications", s.notifications)
        self.leaks = self._check("Watch for memory leaks", s.leak_detection)
        self.minimize = self._check("Minimise to the notification area", s.minimize_to_tray)
        self.close = self._check("Keep monitoring when I close the window", s.close_to_tray)

        panels = [
            self._panel("Monitoring", ("Refresh every", self.interval,
                                       "Longer intervals use less CPU."),
                        ("Flag processes above", self.high, "Marked High in the process list.")),
            self._panel("Alerts", ("", self.notify, ""),
                        ("Usage alerts (%)", self.thresholds,
                         "Separate with commas, for example 70, 80, 90. Leave empty for none."),
                        ("Low memory alert below", self.low, "Amount of available memory.")),
            self._panel("Leak detection", ("", self.leaks, ""),
                        ("Steady growth over", self.window_min, ""),
                        ("Of at least", self.growth, "And at least 20% of the process's size.")),
            self._panel("Window", ("", self.minimize, ""), ("", self.close, "")),
        ]
        area, column = scroll_page(*panels)
        column.addStretch()
        self.column.addWidget(area)

        self.interval.currentIndexChanged.connect(self._emit)
        self.thresholds.editingFinished.connect(self._emit)
        for spin in (self.low, self.high, self.window_min, self.growth):
            spin.setKeyboardTracking(False)
            spin.valueChanged.connect(self._emit)
        for check in (self.notify, self.leaks, self.minimize, self.close):
            check.toggled.connect(self._emit)

    @staticmethod
    def _spin(kind, name, value, suffix):
        spin = kind()
        spin.setRange(*Settings.LIMITS[name])
        spin.setValue(value)
        spin.setSuffix(suffix)
        spin.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        spin.wheelEvent = lambda event: event.ignore()  # scrolling the page must not edit values
        if kind is QDoubleSpinBox:
            spin.setDecimals(1)
            spin.setSingleStep(0.5)
        return spin

    @staticmethod
    def _check(text, value):
        box = QCheckBox(text)
        box.setChecked(value)
        return box

    @staticmethod
    def _panel(title, *rows):
        panel = Panel(title)
        form = QFormLayout()
        form.setHorizontalSpacing(24)
        form.setVerticalSpacing(10)
        form.setLabelAlignment(Qt.AlignmentFlag.AlignLeft)
        for name, widget, hint in rows:
            if not name:
                form.addRow(widget)
                continue
            widget.setFixedWidth(170)
            widget.setAccessibleName(name)
            field = QHBoxLayout()
            field.setSpacing(14)
            field.addWidget(widget)
            field.addWidget(label(hint, "muted", True), 1)
            form.addRow(label(name), field)
        panel.body.addLayout(form)
        return panel

    def _emit(self, *_):
        levels = [part for part in self.thresholds.text().replace("%", "").replace(",", " ").split()
                  if part.isdecimal()]
        settings = Settings.from_dict({
            "interval": self.interval.currentData(), "thresholds": levels, "low_memory_gb": self.low.value(),
            "notifications": self.notify.isChecked(), "leak_detection": self.leaks.isChecked(),
            "leak_window_min": self.window_min.value(), "leak_growth_mb": self.growth.value(),
            "high_process_pct": self.high.value(), "minimize_to_tray": self.minimize.isChecked(),
            "close_to_tray": self.close.isChecked()})
        self.thresholds.setText(", ".join(map(str, settings.thresholds)))
        if settings != self.state.settings:
            self.changed.emit(settings)

    def refresh(self, force=False):
        pass
