"""Spike and leak detection, app grouping and recommendations. Pure logic, no OS or UI calls."""
from collections import deque
from collections.abc import Iterable
from typing import NamedTuple

from .models import GB, MB, AppGroup, Event, Leak, MemorySample, ProcessSample, fmt_bytes

VIRTUAL_MACHINES = {"vmmem", "vmmemwsl"}
PSEUDO = {"system", "registry", "memory compression", "secure system"} | VIRTUAL_MACHINES
# Parts of Windows that a recommendation must never suggest closing.
PROTECTED = PSEUDO | {
    "smss.exe", "csrss.exe", "wininit.exe", "winlogon.exe", "services.exe", "lsass.exe", "lsaiso.exe",
    "svchost.exe", "dwm.exe", "explorer.exe", "fontdrvhost.exe", "sihost.exe", "ctfmon.exe",
    "taskhostw.exe", "runtimebroker.exe", "searchhost.exe", "searchindexer.exe",
    "startmenuexperiencehost.exe", "shellexperiencehost.exe", "shellhost.exe", "audiodg.exe",
    "spoolsv.exe", "wudfhost.exe", "wmiprvse.exe", "msmpeng.exe", "nissrv.exe",
    "mpdefendercoreservice.exe", "securityhealthservice.exe", "tiworker.exe", "trustedinstaller.exe",
    "srtasks.exe", "conhost.exe", "dllhost.exe", "sppsvc.exe"}
BROWSERS = {"brave.exe", "chrome.exe", "msedge.exe", "firefox.exe", "opera.exe", "vivaldi.exe", "arc.exe"}


def is_system(name: str) -> bool:
    return name.lower() in PROTECTED


def group_apps(processes: Iterable[ProcessSample]) -> tuple[AppGroup, ...]:
    """One row per executable name, largest first."""
    totals = {}
    for p in processes:
        row = totals.get(p.name)
        if row is None:
            totals[p.name] = [1, p.private_ws, p.working_set, p.private_bytes]
        else:
            row[0] += 1
            row[1] += p.private_ws
            row[2] += p.working_set
            row[3] += p.private_bytes
    return tuple(sorted((AppGroup(n, *v) for n, v in totals.items()), key=lambda g: -g.private_ws))


class SpikeDetector:
    """Reports one event when usage climbs by `rise` points inside `window` seconds."""

    def __init__(self, rise=5.0, window=60.0):
        self.rise, self.window = rise, window
        self._points = deque()
        self._in_spike = False

    def add(self, sample: MemorySample) -> Event | None:
        points = self._points
        if points and not 0 <= sample.ts - points[-1][0] <= self.window:
            points.clear()  # slept, or the clock moved: the old values are not comparable
            self._in_spike = False
        points.append((sample.ts, sample.percent))
        while sample.ts - points[0][0] > self.window:
            points.popleft()
        start, low = min(points, key=lambda p: p[1])
        if sample.percent - low < self.rise:
            self._in_spike = False
            return None
        if self._in_spike:
            return None
        self._in_spike = True
        gained = (sample.percent - low) / 100 * sample.total
        return Event(sample.ts, "spike", "info", f"Memory spike: +{fmt_bytes(gained)}",
                     f"Usage rose from {low:.0f}% to {sample.percent:.0f}% "
                     f"in {max(1, sample.ts - start):.0f} s.")


class LeakDetector:
    """Finds processes whose private bytes climb steadily. Feed it once a minute."""

    MIN_FRACTION = 0.20
    MIN_FIT = 0.80

    def __init__(self):
        self._history = {}

    def update(self, ts: float, processes: Iterable[ProcessSample], window_min: int,
               growth_mb: int) -> tuple[Leak, ...]:
        history, found = {}, []
        for p in processes:
            if p.name.lower() in PSEUDO:
                continue
            points = self._history.get(p.key)
            if points is None or points.maxlen != window_min + 1:
                points = deque(points or (), maxlen=window_min + 1)
            points.append((ts, p.private_bytes))
            history[p.key] = points
            if len(points) == points.maxlen:
                growth = p.private_bytes - points[0][1]
                if (growth >= growth_mb * MB and growth >= self.MIN_FRACTION * points[0][1]
                        and _rising_fit(points) >= self.MIN_FIT):
                    found.append(Leak(p.key, p.name, growth, (ts - points[0][0]) / 60, p.private_bytes))
        self._history = history  # exited processes drop out here
        return tuple(sorted(found, key=lambda leak: -leak.growth))


def _rising_fit(points) -> float:
    """R squared of a straight line through the points; 0 when the line does not rise."""
    n = len(points)
    mean_x = sum(p[0] for p in points) / n
    mean_y = sum(p[1] for p in points) / n
    xy = sum((x - mean_x) * (y - mean_y) for x, y in points)
    xx = sum((x - mean_x) ** 2 for x, _ in points)
    yy = sum((y - mean_y) ** 2 for _, y in points)
    return xy * xy / (xx * yy) if xy > 0 and xx and yy else 0.0


class Advice(NamedTuple):
    severity: str  # good | info | warning | critical
    title: str
    detail: str


def recommend(memory: MemorySample, groups: Iterable[AppGroup], leaks: Iterable[Leak],
              baselines: dict[str, float], high_pct: float) -> list[Advice]:
    """Most urgent first. Each item says what was measured and what to do."""
    groups = list(groups)
    out = []
    pressured = memory.percent >= 80
    closable = [g for g in groups if not is_system(g.name)]

    for leak in list(leaks)[:3]:
        action = ("It is part of Windows, so restart the PC if this continues." if is_system(leak.name)
                  else "Save your work in it, then restart it.")
        out.append(Advice("warning", f"{leak.name} keeps growing",
                          f"Up {fmt_bytes(leak.growth)} in {leak.minutes:.0f} min, a possible leak. {action}"))

    if memory.commit_limit and memory.committed / memory.commit_limit >= 0.85:
        out.append(Advice("critical", "Committed memory is near its limit",
                          f"{fmt_bytes(memory.committed)} of {fmt_bytes(memory.commit_limit)} is promised to "
                          "apps. Close large apps or let Windows manage the page file size."))

    if pressured and closable:
        biggest = closable[0]
        out.append(Advice("critical" if memory.percent >= 90 else "warning",
                          f"Close {biggest.name} if you can",
                          f"RAM is {memory.percent:.0f}% used and this is the largest app, "
                          f"holding {fmt_bytes(biggest.private_ws)}."))

    for g in closable[:10]:
        usual = baselines.get(g.name)
        if usual and g.private_ws > usual * 1.5 and g.private_ws - usual > 300 * MB:
            out.append(Advice("warning", f"{g.name} is above its usual size",
                              f"Using {fmt_bytes(g.private_ws)}; its recent average is {fmt_bytes(usual)}."))

    for g in closable:
        share = 100 * g.private_ws / memory.total
        if g.name.lower() in BROWSERS and (share >= high_pct or g.count >= 40):
            out.append(Advice("info", f"Trim tabs in {g.name}",
                              f"{g.count} processes hold {fmt_bytes(g.private_ws)}. Close unused tabs and "
                              "extensions, or turn on the browser's memory saver."))
        elif share >= high_pct and not (pressured and g is closable[0]):
            out.append(Advice("info", f"{g.name} is using a lot of memory",
                              f"It holds {fmt_bytes(g.private_ws)}, {share:.0f}% of RAM. "
                              "Close it when you are not using it."))

    for g in groups:
        if g.name.lower() in VIRTUAL_MACHINES and g.private_ws >= 2 * GB:
            out.append(Advice("info", "A virtual machine is holding memory",
                              f"{g.name} uses {fmt_bytes(g.private_ws)}. If it is WSL and idle, "
                              "running wsl --shutdown releases it."))
        elif g.name == "Memory Compression" and g.private_ws >= 0.05 * memory.total:
            out.append(Advice("info", "Windows is compressing memory",
                              f"{fmt_bytes(g.private_ws)} of compressed data is being kept in RAM. "
                              "This is normal, and means open apps want more than fits comfortably."))

    if memory.kernel_nonpaged >= max(2 * GB, 0.08 * memory.total):
        out.append(Advice("warning", "Drivers are holding a lot of memory",
                          f"The non-paged pool is {fmt_bytes(memory.kernel_nonpaged)}. Restart the PC; "
                          "if it returns, update network and storage drivers."))

    order = {"critical": 0, "warning": 1, "info": 2}
    out.sort(key=lambda a: order[a.severity])
    return out or [Advice("good", "Memory looks healthy",
                          f"{fmt_bytes(memory.available)} is available and no app stands out.")]
