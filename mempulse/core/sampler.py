"""The single background thread: collect, detect, store, publish."""
import logging
import sqlite3
import threading
import time
from collections.abc import Callable

from .alerts import AlertEngine
from .analytics import LeakDetector, SpikeDetector, group_apps
from .models import Event, Snapshot, fmt_bytes
from .settings import Settings
from .storage import HistoryWriter
from .winapi import MemoryReader, ProcessReader

log = logging.getLogger(__name__)

HIDDEN_SCAN = 10       # seconds between process scans while the window is hidden
RECORD_EVERY = 60      # per-app history and leak detection
BASELINE_EVERY = 600
LEAK_REPEAT = 1800     # seconds before the same process is reported again


class Sampler:
    def __init__(self, settings: Settings, writer: HistoryWriter, publish: Callable[[Snapshot], None]):
        self._settings = settings
        self._writer = writer
        self._publish = publish
        self._memory = MemoryReader()
        self._processes = ProcessReader()
        self._spikes = SpikeDetector()
        self._leak_detector = LeakDetector()
        self._alerts = AlertEngine()
        self._visible = True
        self._wake = threading.Event()
        self._stopping = False
        self._thread = threading.Thread(target=self._run, name="sampler", daemon=True)
        self._last_scan = self._last_record = self._last_baseline = float("-inf")
        self._groups, self._leaks, self._baselines = (), (), {}
        self._leak_reported = {}
        self._warning = ""

    def start(self):
        self._thread.start()

    def stop(self, timeout=5.0) -> bool:
        """Ends the thread and closes the history file. True when it finished in time."""
        self._stopping = True
        self._wake.set()
        if self._thread.ident:
            self._thread.join(timeout)
        return not self._thread.is_alive()

    def apply(self, settings: Settings):
        self._settings = settings
        self._wake.set()

    def set_visible(self, visible: bool):
        if visible != self._visible:
            self._visible = visible
            if visible:
                self._wake.set()

    def _run(self):
        try:
            while not self._stopping:
                started = time.monotonic()
                try:
                    self._publish(self.tick(started))
                except Exception:
                    log.exception("Sample failed; monitoring continues")
                self._wake.wait(max(0.1, self._settings.interval - (time.monotonic() - started)))
                self._wake.clear()
        finally:
            self._memory.close()
            try:
                self._writer.close()
            except sqlite3.Error:
                log.exception("History could not be saved on exit")

    def tick(self, now: float) -> Snapshot:
        """One sample. `now` is a monotonic time."""
        settings = self._settings
        sample = self._memory.read()
        events, processes = [], None

        if self._visible or now - self._last_scan >= HIDDEN_SCAN:
            processes = tuple(self._processes.read())
            self._groups = group_apps(processes)
            self._last_scan = now
            if now - self._last_record >= RECORD_EVERY:
                self._last_record = now
                self._writer.add_apps(sample.ts, self._groups)
                events += self._check_leaks(sample.ts, now, processes, settings)

        spike = self._spikes.add(sample)
        if spike:
            events.append(spike)
        largest = (f"Largest app: {self._groups[0].name}, {fmt_bytes(self._groups[0].private_ws)}."
                   if self._groups else "")
        active, new = self._alerts.update(sample, settings, largest, now)
        events += new
        self._store(sample, events, now)
        return Snapshot(sample, processes, self._groups, self._leaks, active, tuple(events),
                        self._baselines, self._warning)

    def _check_leaks(self, ts, now, processes, settings) -> list[Event]:
        if not settings.leak_detection:
            self._leaks, self._leak_detector = (), LeakDetector()
            return []
        self._leaks = self._leak_detector.update(ts, processes, settings.leak_window_min,
                                                 settings.leak_growth_mb)
        alive = {p.key for p in processes}
        self._leak_reported = {k: t for k, t in self._leak_reported.items() if k in alive}
        events = []
        for leak in self._leaks:
            if now - self._leak_reported.get(leak.key, float("-inf")) >= LEAK_REPEAT:
                self._leak_reported[leak.key] = now
                events.append(Event(
                    ts, "leak", "warning", f"Possible memory leak: {leak.name}",
                    f"PID {leak.key[0]} grew {fmt_bytes(leak.growth)} in {leak.minutes:.0f} min "
                    f"and now holds {fmt_bytes(leak.current)}."))
        return events

    def _store(self, sample, events, now):
        self._writer.add_sample(sample)
        for event in events:
            self._writer.add_event(event)
        try:
            self._writer.flush()
            if now - self._last_baseline >= BASELINE_EVERY:
                self._last_baseline = now
                self._baselines = self._writer.baselines()
            self._warning = ("Some protected processes are hidden: the full process query is "
                             "unavailable on this Windows build." if self._processes.reduced else "")
        except sqlite3.Error as error:
            if not self._warning.startswith("History"):
                log.exception("History write failed; will retry")
            self._warning = f"History is not being saved ({error}). Live monitoring continues."
