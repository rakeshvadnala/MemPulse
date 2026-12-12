"""Saves a PNG of every page of the real app, using live data.

Usage: python tools/screenshots.py OUTPUT_DIR [seconds to collect first] [width] [height]
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication

from mempulse.app import Application
from mempulse.core.settings import data_dir
from mempulse.ui import theme

out = Path(sys.argv[1])
seconds, width, height = (list(map(int, sys.argv[2:])) + [20, 1180, 800][len(sys.argv) - 2:])[:3]
out.mkdir(parents=True, exist_ok=True)
app = QApplication([])
app.setQuitOnLastWindowClosed(False)
theme.apply(app)
main = Application(app, data_dir())
main.window.resize(width, height)
main.start()


def capture():
    for i in range(main.window.stack.count()):
        main.window.open_page(i)
        app.processEvents()
        app.processEvents()
        main.window.grab().save(str(out / f"{width}-{i}-{main.window.title.text().lower()}.png"))
    app.quit()


QTimer.singleShot(seconds * 1000, capture)
app.exec()
