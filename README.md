# MemPulse

**Real-Time Memory Intelligence.** A local memory monitor for 64-bit Windows 10 and 11.

It shows live RAM use, every running process, 24 hours of history, alerts, likely memory leaks and
recommendations. It needs no admin rights and makes no network connections.

![Overview page with RAM in use, available, cached and committed, a live chart, the largest apps and a recommendation](docs/images/overview.png)

![Processes page listing every process with its memory use, share of RAM and status](docs/images/processes.png)

The figures are live readings from a real PC. App names that are not part of Windows were replaced for privacy.

## Run

Built app: `dist\MemPulse\MemPulse.exe`. Keep the whole `MemPulse` folder together. Add `--tray` to
start without a window.

From source (Python 3.14):

```powershell
uv venv --python 3.14 .venv
uv pip install --python .venv\Scripts\python.exe -r requirements-dev.txt
.venv\Scripts\python.exe -m mempulse
```

## Develop

| Task | Command |
|---|---|
| Test | `.venv\Scripts\python.exe -m pytest` |
| Build | `.venv\Scripts\python.exe -m PyInstaller --noconfirm MemPulse.spec` |
| Retake the screenshots (5 min) | `.venv\Scripts\python.exe tools\screenshots.py docs\images --seconds 310 --anonymous` |
| Measure the built app | `.venv\Scripts\python.exe tools\measure.py 60` |
| Measure, and check a real leak is caught (8 min) | `.venv\Scripts\python.exe tools\measure.py 60 --leak` |

`mempulse/core` collects, stores and analyses data and does not use Qt. `mempulse/ui` is the
dashboard. `mempulse/app.py` joins them and owns the tray icon and shutdown.

## What the numbers mean

- **In use**: total minus available.
- **Available**: what apps can have right now. This is the number to watch.
- **Free**: completely unused RAM. Windows keeps this near zero by using spare RAM as cache.
- **Cached**: recently used data that Windows gives back when apps need memory.
- **Committed**: memory promised to apps, in RAM or the page file. Apps fail to get memory at the limit.
- **Process memory**: private working set, the same basis as Task Manager's Memory column.
- **Private bytes**: memory the process has reserved. Leak detection uses this.

## Footprint

Measured on 12 December 2026 with the built app: Windows 11, Core Ultra 7 155H, about 430
processes, 2 second refresh.

| | CPU, one core | CPU, whole PC | Memory |
|---|---|---|---|
| Overview page open | 2.1% | 0.10% | 57 MB |
| In the tray | 0.2% to 0.4% | 0.02% | 45 MB |

The window opens in about 1.5 to 3.5 seconds. Memory is private working set. In the tray, processes are scanned every 10 seconds; system totals
keep your chosen interval. An Excel export loads extra code that stays in memory until you quit.

## Files

Settings, history and the log are in `%LOCALAPPDATA%\MemPulse`. Deleting that folder while MemPulse
is closed resets everything. History older than 24 hours is removed.

## Limits

- History has gaps while MemPulse is closed or the PC is asleep.
- Windows hides the file path of some protected processes.
- The full process list comes from a Windows call that Microsoft does not fully document. MemPulse
  checks it at startup and, if it looks wrong, uses documented calls and says that some processes
  are hidden.
- Leak detection is a hint. It needs 15 minutes of steady growth by default, and a busy app that is
  legitimately loading data can look the same.
- Tested on Windows 11 only.

## Licence

MemPulse is under the [MIT licence](LICENSE). The built app includes Qt and other components under
their own licences, listed in [THIRD-PARTY-NOTICES.md](THIRD-PARTY-NOTICES.md).
