"""Draws the small control images and the program icon. Run again only if their design changes."""
import os
import sys
from pathlib import Path

os.environ["QT_QPA_PLATFORM"] = "offscreen"
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QColor, QGuiApplication, QPainter, QPen, QPixmap

app = QGuiApplication([])
from mempulse.ui.theme import MUTED, app_icon

out = ROOT / "mempulse" / "ui" / "assets"
out.mkdir(exist_ok=True)
for name, colour, points in (("check", "#ffffff", [(.2, .52), (.42, .74), (.8, .28)]),
                             ("up", MUTED, [(.2, .65), (.5, .35), (.8, .65)]),
                             ("down", MUTED, [(.2, .35), (.5, .65), (.8, .35)])):
    pixmap = QPixmap(32, 32)
    pixmap.fill(Qt.GlobalColor.transparent)
    p = QPainter(pixmap)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setPen(QPen(QColor(colour), 4, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
    p.drawPolyline([QPointF(x * 32, y * 32) for x, y in points])
    p.end()
    pixmap.save(str(out / f"{name}.png"))
assert app_icon().pixmap(256, 256).save(str(out / "mempulse.ico"))
