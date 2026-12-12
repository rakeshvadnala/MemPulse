"""Turns samples into alerts without repeating itself."""
from .models import GB, Event, MemorySample, fmt_bytes
from .settings import Settings

SUSTAIN = 2      # consecutive samples before an alert becomes active
REARM = 3.0      # points below the threshold before it can trigger again
COOLDOWN = 300   # seconds between notifications for the same condition


class _Condition:
    def __init__(self):
        self.active = False
        self.notified = False
        self._hits = 0
        self._last = float("-inf")

    def update(self, on: bool, clear: bool):
        if self.active:
            if clear:
                self.active = self.notified = False
                self._hits = 0
        else:
            self._hits = self._hits + 1 if on else 0
            self.active = self._hits >= SUSTAIN

    def due(self, now: float) -> bool:
        return self.active and not self.notified and now - self._last >= COOLDOWN

    def mark(self, now: float):
        self.notified, self._last = True, now


class AlertEngine:
    def __init__(self):
        self._thresholds = {}
        self._low = _Condition()

    def update(self, m: MemorySample, settings: Settings, largest: str, now: float):
        """Returns (active conditions, events to notify). `now` is a monotonic time."""
        self._thresholds = {t: self._thresholds.get(t) or _Condition() for t in settings.thresholds}
        for level, condition in self._thresholds.items():
            condition.update(m.percent >= level, m.percent < level - REARM)
        limit = settings.low_memory_gb * GB
        self._low.update(m.available < limit, m.available > limit * 1.25)

        active, new = [], []
        if self._low.active:
            event = Event(m.ts, "low", "critical", f"Only {fmt_bytes(m.available)} of memory left",
                          f"Below your {settings.low_memory_gb:g} GB limit. {largest}".strip())
            active.append(event)
            if self._low.due(now):
                self._low.mark(now)
                new.append(event)

        crossed = [t for t, c in self._thresholds.items() if c.active]
        if crossed:
            level = max(crossed)
            event = Event(m.ts, "threshold", "critical" if level >= 90 else "warning",
                          f"Memory is {m.percent:.0f}% used",
                          f"{level}% alert: {fmt_bytes(m.used)} of {fmt_bytes(m.total)} in use. "
                          f"{largest}".strip())
            active.append(event)
            if self._thresholds[level].due(now):
                for t in crossed:  # falling back to a lower level is not news
                    self._thresholds[t].mark(now)
                new.append(event)
        return tuple(active), tuple(new)
