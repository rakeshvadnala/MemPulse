"""24 hours of history in SQLite. One writer (sampler thread); readers open their own connection."""
import logging
import sqlite3
import time
from collections.abc import Iterable
from pathlib import Path

from .models import AppGroup, Event, MemorySample

log = logging.getLogger(__name__)

RETENTION = 24 * 3600
FLUSH_EVERY = 10
MAX_PENDING = 5000  # rows kept in memory while the disk is refusing writes
APPS_PER_MINUTE = 25

_SCHEMA = """
CREATE TABLE IF NOT EXISTS samples(ts REAL, total INT, used INT, available INT, cached INT,
                                   committed INT, commit_limit INT);
CREATE INDEX IF NOT EXISTS samples_ts ON samples(ts);
CREATE TABLE IF NOT EXISTS apps(ts REAL, name TEXT, count INT, private_ws INT, private_bytes INT);
CREATE INDEX IF NOT EXISTS apps_ts ON apps(ts);
CREATE TABLE IF NOT EXISTS events(ts REAL, kind TEXT, severity TEXT, title TEXT, detail TEXT);
"""


class HistoryWriter:
    def __init__(self, path: Path):
        self.path = Path(path)
        try:
            self._db = self._open()
        except sqlite3.DatabaseError as error:
            if isinstance(error, sqlite3.OperationalError):
                raise  # locked or unwritable, not corrupt: never move the user's data aside
            log.warning("History file is damaged; starting a new one")
            for suffix in ("-wal", "-shm"):
                Path(f"{self.path}{suffix}").unlink(missing_ok=True)
            self.path.replace(self.path.with_suffix(".damaged"))
            self._db = self._open()
        self._samples, self._apps, self._events = [], [], []
        self._last_flush = self._last_prune = float("-inf")

    def _open(self):
        # Built on the main thread, then used only by the sampler thread.
        db = sqlite3.connect(self.path, timeout=2, check_same_thread=False)
        try:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("PRAGMA synchronous=NORMAL")
            if db.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                raise sqlite3.DatabaseError("quick_check failed")
            db.executescript(_SCHEMA)
        except BaseException:
            db.close()
            raise
        return db

    def add_sample(self, m: MemorySample):
        self._samples.append((m.ts, m.total, m.used, m.available, m.cached, m.committed, m.commit_limit))

    def add_apps(self, ts: float, groups: Iterable[AppGroup]):
        top = sorted(groups, key=lambda g: -g.private_ws)[:APPS_PER_MINUTE]
        self._apps += [(ts, g.name, g.count, g.private_ws, g.private_bytes) for g in top]

    def add_event(self, e: Event):
        self._events.append(tuple(e))

    def flush(self, force=False):
        """Write pending rows every few seconds. Raises sqlite3.Error; rows are kept for a retry."""
        now = time.monotonic()
        if not force and now - self._last_flush < FLUSH_EVERY:
            return
        self._last_flush = now
        for pending in (self._samples, self._apps, self._events):
            del pending[:-MAX_PENDING]
        prune = now - self._last_prune > 600
        with self._db:
            self._db.executemany("INSERT INTO samples VALUES(?,?,?,?,?,?,?)", self._samples)
            self._db.executemany("INSERT INTO apps VALUES(?,?,?,?,?)", self._apps)
            self._db.executemany("INSERT INTO events VALUES(?,?,?,?,?)", self._events)
            if prune:
                for table in ("samples", "apps", "events"):
                    self._db.execute(f"DELETE FROM {table} WHERE ts < ?", (time.time() - RETENTION,))
        if prune:
            self._last_prune = now
        for pending in (self._samples, self._apps, self._events):
            pending.clear()

    def baselines(self) -> dict[str, float]:
        """Average memory per app, for apps with at least an hour of minute records."""
        return dict(self._db.execute(
            "SELECT name, AVG(private_ws) FROM apps GROUP BY name HAVING COUNT(*) >= 60"))

    def close(self):
        try:
            self.flush(force=True)
        finally:
            self._db.close()


class HistoryReader:
    def __init__(self, path: Path):
        self._db = sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True, timeout=2)

    def series(self, since: float, bucket: int) -> list[tuple]:
        """(time, average used, peak used, cached, committed, available) per bucket."""
        return self._db.execute(
            "SELECT AVG(ts), AVG(used), MAX(used), AVG(cached), AVG(committed), AVG(available) "
            "FROM samples WHERE ts >= ? GROUP BY CAST(ts / ? AS INT) ORDER BY 1",
            (since, bucket)).fetchall()

    def summary(self, since: float) -> dict | None:
        row = self._db.execute(
            "SELECT ts, used, total FROM samples WHERE ts >= ? ORDER BY used DESC LIMIT 1",
            (since,)).fetchone()
        if row is None:
            return None
        # Average per minute first, so a changed refresh interval does not skew the result.
        average, low = self._db.execute(
            "SELECT AVG(used), MIN(low) FROM (SELECT AVG(used) used, MIN(available) low FROM samples "
            "WHERE ts >= ? GROUP BY CAST(ts / 60 AS INT))", (since,)).fetchone()
        first = self._db.execute("SELECT MIN(ts) FROM samples WHERE ts >= ?", (since,)).fetchone()[0]
        return {"peak_ts": row[0], "peak": row[1], "total": row[2], "average": average,
                "lowest_available": low, "first_ts": first}

    def top_apps(self, since: float, limit: int) -> list[tuple]:
        """(name, average, peak, most processes), ordered by memory held over the period."""
        return self._db.execute(
            "SELECT name, AVG(private_ws), MAX(private_ws), MAX(count) FROM apps WHERE ts >= ? "
            "GROUP BY name ORDER BY SUM(private_ws) DESC LIMIT ?", (since, limit)).fetchall()

    def app_series(self, since: float, bucket: int, names: list[str]) -> dict[str, list[tuple]]:
        out = {name: [] for name in names}
        marks = ",".join("?" * len(names))
        for name, ts, value in self._db.execute(
                f"SELECT name, AVG(ts), AVG(private_ws) FROM apps WHERE ts >= ? AND name IN ({marks}) "
                "GROUP BY name, CAST(ts / ? AS INT) ORDER BY 2", (since, *names, bucket)):
            out[name].append((ts, value))
        return out

    def events(self, since: float, limit: int = 500) -> list[Event]:
        return [Event(*row) for row in self._db.execute(
            "SELECT * FROM events WHERE ts >= ? ORDER BY ts DESC LIMIT ?", (since, limit))]

    def close(self):
        self._db.close()
