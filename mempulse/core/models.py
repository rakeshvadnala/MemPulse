"""Plain data passed between the collector, detectors, storage and UI. Sizes are bytes."""
from dataclasses import dataclass, field
from typing import NamedTuple

MB = 1024**2
GB = 1024**3


class MemorySample(NamedTuple):
    ts: float
    total: int
    available: int
    free: int | None  # None when the performance counter is unavailable
    modified: int | None
    committed: int
    commit_limit: int
    commit_peak: int
    kernel_paged: int
    kernel_nonpaged: int
    process_count: int

    @property
    def used(self) -> int:
        return self.total - self.available

    @property
    def percent(self) -> float:
        return 100.0 * self.used / self.total

    @property
    def cached(self) -> int | None:
        if self.free is None:
            return None
        return max(0, self.available - self.free) + (self.modified or 0)


class ProcessSample(NamedTuple):
    pid: int
    created: int  # FILETIME; with pid this identifies a process even when PIDs are reused
    name: str
    private_ws: int
    working_set: int
    private_bytes: int

    @property
    def key(self):
        return (self.pid, self.created)


class AppGroup(NamedTuple):
    name: str
    count: int
    private_ws: int
    working_set: int
    private_bytes: int

    @property
    def key(self):
        return self.name


class Event(NamedTuple):
    ts: float
    kind: str  # threshold | low | leak | spike
    severity: str  # info | warning | critical
    title: str
    detail: str


class Leak(NamedTuple):
    key: tuple
    name: str
    growth: int
    minutes: float
    current: int


@dataclass(frozen=True, slots=True)
class Snapshot:
    memory: MemorySample
    processes: tuple[ProcessSample, ...] | None = None  # None when this tick skipped the scan
    groups: tuple[AppGroup, ...] = ()
    leaks: tuple[Leak, ...] = ()
    active: tuple[Event, ...] = ()
    new_events: tuple[Event, ...] = ()
    baselines: dict = field(default_factory=dict)
    warning: str = ""


def fmt_bytes(value: float | None) -> str:
    if value is None:
        return "n/a"
    if abs(value) >= GB:
        return f"{value / GB:.1f} GB"
    return f"{value / MB:,.0f} MB" if abs(value) >= 10 * MB else f"{value / MB:.1f} MB"
