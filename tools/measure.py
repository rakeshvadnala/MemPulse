"""Measures the packaged app's own footprint, then checks single-instance and clean exit.

Usage: python tools/measure.py [seconds per mode] [--leak]
--leak also runs a child process that really leaks, in the tray phase, and checks it is reported.
It uses a temporary data folder, so your own history and settings are not touched.
"""
import ctypes as C
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import time
from ctypes import wintypes as W
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from mempulse.core.models import MB
from mempulse.core.winapi import ProcessReader

EXE = Path(os.environ.get("MEMPULSE_EXE", ROOT / "dist" / "MemPulse" / "MemPulse.exe"))
k32, user32 = C.WinDLL("kernel32"), C.WinDLL("user32")
k32.GetProcessTimes.argtypes = [W.HANDLE] + [C.c_void_p] * 4
user32.PostMessageW.argtypes = [W.HWND, W.UINT, W.WPARAM, W.LPARAM]

LEAKER = "import time\nkeep=[]\nwhile True:\n keep.append(bytearray(b'x')*(1<<20)); time.sleep(0.5)"


# A venv's python.exe only launches the real one, so the leak would have another PID;
# run() starts the base interpreter directly.


def cpu_seconds(process) -> float:
    times = [C.c_uint64() for _ in range(4)]
    k32.GetProcessTimes(int(process._handle), *map(C.byref, times))
    return (times[2].value + times[3].value) / 1e7


def windows_of(pid):
    found = []

    @C.WINFUNCTYPE(W.BOOL, W.HWND, W.LPARAM)
    def visit(hwnd, _):
        owner = W.DWORD()
        user32.GetWindowThreadProcessId(W.HWND(hwnd), C.byref(owner))
        title = C.create_unicode_buffer(64)
        user32.GetWindowTextW(W.HWND(hwnd), title, 64)
        if owner.value == pid and title.value == "MemPulse" and user32.IsWindowVisible(W.HWND(hwnd)):
            found.append(hwnd)
        return True

    user32.EnumWindows(visit, 0)
    return found


def run(mode, seconds, leak=False):
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        env = os.environ | {"MEMPULSE_DATA_DIR": folder}
        if leak:
            Path(folder, "settings.json").write_text(json.dumps({"leak_window_min": 5}))
        app = subprocess.Popen([EXE, *(["--tray"] if mode == "tray" else [])], env=env)
        leaker = subprocess.Popen([sys._base_executable, "-c", LEAKER]) if leak else None
        try:
            time.sleep(20)  # let start-up finish so it is not counted
            started, cpu, sizes, reader = time.monotonic(), cpu_seconds(app), [], ProcessReader()
            while time.monotonic() - started < seconds:
                time.sleep(2)
                sizes.append(next(p for p in reader.read() if p.pid == app.pid))
            share = 100 * (cpu_seconds(app) - cpu) / (time.monotonic() - started)
            print(f"{mode:7} CPU {share:.2f}% of one core ({share / os.cpu_count():.3f}% of the PC)   "
                  f"memory {sizes[-1].private_ws / MB:.0f} MB, peak {max(s.private_ws for s in sizes) / MB:.0f} MB, "
                  f"first {sizes[0].private_ws / MB:.0f} MB   private bytes {sizes[-1].private_bytes / MB:.0f} MB")
            subprocess.run([EXE], env=env, timeout=20, check=True)  # must hand over to the first copy
            time.sleep(1.5)
            windows = windows_of(app.pid)
            assert windows, "second launch did not open the first copy's window"
            closing = time.monotonic()
            user32.PostMessageW(windows[0], 0x10, 0, 0)  # WM_CLOSE
            assert app.wait(15) == 0
            print(f"        second launch reused the window; exited cleanly in {time.monotonic() - closing:.1f} s")
        finally:
            for process in filter(None, (leaker, app)):
                if process.poll() is None:
                    process.kill()
                    process.wait()
        db = sqlite3.connect(Path(folder, "history.db"))
        count = db.execute("SELECT COUNT(*) FROM samples").fetchone()[0]
        events = db.execute("SELECT kind, title, detail FROM events").fetchall()
        db.close()
        logged = Path(folder, "mempulse.log")
        print(f"        {count} samples saved; events: {events or 'none'}; "
              f"log: {logged.read_text()[-600:] if logged.exists() else 'empty'}")
        if leak:
            assert any(k == "leak" and f"PID {leaker.pid} " in d for k, _, d in events), "leak was missed"
            print("        the real leak was reported")


if __name__ == "__main__":
    period = int(sys.argv[1]) if len(sys.argv) > 1 and sys.argv[1].isdigit() else 60
    run("window", period)
    run("tray", max(period, 400) if "--leak" in sys.argv else period, "--leak" in sys.argv)
