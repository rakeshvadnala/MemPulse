# MemPulse design

Status: approved in conversation, 2026-12-12.

## Intent
A local Windows 10/11 desktop app that shows what is using RAM, now and over the last 24 hours,
and warns before memory runs out. It must stay light enough to leave running.

## Goals
- Live system and per-process memory from Windows itself; no simulated values anywhere.
- 24 hours of history, spikes, peak and average, per-app use over time.
- Threshold, low-memory and leak alerts that do not nag.
- CSV/Excel export, tray operation, adjustable refresh interval, recommendations.

## Non-goals (v1)
Ending processes, "RAM cleaning", cloud or remote monitoring, a Windows service, auto-start.

## Constraints
- No admin rights. No network access. 64-bit Windows 10/11.
- Targets: under 1% of one CPU core in the tray; under 120 MB RAM (to be measured).

## Approaches
1. **PySide6 + direct Windows calls (chosen).** Sees every process unelevated, fewest dependencies;
   we maintain a small API module.
2. PySide6 + psutil. Less code, but reports free and available as one number on Windows.
3. C# + WPF. Faster start and smaller install, but needs the .NET SDK and drops Python.

## Metric definitions
| Shown as | Meaning | Source |
|---|---|---|
| Total / installed | Usable by Windows / fitted in the machine | `GetPerformanceInfo` / `GetPhysicallyInstalledSystemMemory` |
| In use | total - available | `GetPerformanceInfo` |
| Available | free + standby; the headline "what is left" figure | `GetPerformanceInfo` |
| Free | free and zeroed pages; normally close to zero | PDH |
| Cached | standby + modified | PDH, with available - free |
| Committed | commit charge against the commit limit | `GetPerformanceInfo` |
| Process memory | private working set, as in Task Manager | `NtQuerySystemInformation` class 5 |
| Leak signal | private bytes, because working sets get trimmed | same call |

The class 5 query's extended fields are not documented by Microsoft. At startup our own row is
compared with `GetProcessMemoryInfo`; on mismatch the app uses Toolhelp + `GetProcessMemoryInfo`
and says that coverage is reduced.

## Structure
`core/` has no Qt imports. One sampler thread collects, detects, stores and publishes immutable
snapshots. The UI receives them through a Qt signal and reads history over its own SQLite
connection. While hidden, totals keep their interval and process scans slow to every 10 s.

## Alert rules
- Threshold: two consecutive samples at or above it; re-arms 3 points below; only the highest
  crossed threshold notifies; 5 minute cooldown per threshold.
- Low memory: available below a configured amount, same debounce.
- Leak: private bytes sampled once a minute per process identity (PID + start time). Needs the
  full window (default 15 min), growth of at least 100 MB and 20%, and a near-linear rise (R2 >= 0.8).
- Spike: rise of at least 5 points within 60 s. Recorded on the chart, not notified.
