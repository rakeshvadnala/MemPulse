"""Saves a PNG of each page of the real app, using live data from this PC.

Usage: python tools/screenshots.py OUTPUT_DIR [--seconds 20] [--size 1180x800] [--anonymous]

--anonymous is for pictures you will share: figures stay real, but apps that are not part of
Windows get neutral names, and the System page, which shows the computer name, is skipped.
The window is drawn off screen. A temporary data folder keeps your own history out of it.
"""
import argparse
import json
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QApplication

from mempulse.app import Application
from mempulse.core import analytics
from mempulse.core.winapi import ProcessReader
from mempulse.ui import theme

parser = argparse.ArgumentParser()
parser.add_argument("output", type=Path)
parser.add_argument("--seconds", type=int, default=20)
parser.add_argument("--size", default="1180x800")
parser.add_argument("--anonymous", action="store_true")
options = parser.parse_args()
options.output.mkdir(parents=True, exist_ok=True)

if options.anonymous:
    names = {}
    read = ProcessReader.read

    def neutral(name):
        if analytics.is_system(name):
            return name
        if name.lower() in analytics.BROWSERS:
            return "browser.exe"
        return names.setdefault(name, f"app-{len(names) + 1:02}.exe")

    def read_neutral(self):
        # Largest first, so the apps that are visible get the lowest numbers.
        return [p._replace(name=neutral(p.name)) for p in sorted(read(self), key=lambda p: -p.private_ws)]

    ProcessReader.read = read_neutral
    analytics.BROWSERS = analytics.BROWSERS | {"browser.exe"}

app = QApplication([])
app.setQuitOnLastWindowClosed(False)
theme.apply(app)
with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
    Path(folder, "settings.json").write_text(json.dumps({"notifications": False}))
    main = Application(app, Path(folder))
    main.window.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
    main.window.resize(*map(int, options.size.split("x")))
    main.start()

    def capture():
        for i in range(main.window.stack.count()):
            main.window.open_page(i)
            name = main.window.title.text().lower()
            if options.anonymous and name == "system":
                continue
            app.processEvents()
            app.processEvents()
            main.window.grab().save(str(options.output / f"{name}.png"))
        app.quit()

    QTimer.singleShot(options.seconds * 1000, capture)
    app.exec()
