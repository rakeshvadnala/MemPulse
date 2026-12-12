"""A small time-series chart drawn with QPainter; avoids loading a plotting library."""
import math
import time
from bisect import bisect_left
from collections.abc import Callable
from typing import NamedTuple

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import QSizePolicy, QWidget

from .theme import ACCENT, BORDER, GRID, MUTED, PANEL, RAISED, STATUS, TEXT

_TIME_STEPS = (10, 30, 60, 120, 300, 600, 900, 1800, 3600, 7200, 10800, 14400, 21600)


class Series(NamedTuple):
    name: str
    colour: str
    points: list  # [(epoch seconds, value)], ascending


class Line(NamedTuple):
    value: float
    label: str
    colour: str


class Marker(NamedTuple):
    ts: float
    text: str
    colour: str


def segments(points, gap: float):
    """Splits points where time jumps, so sleep or downtime is not drawn as a line."""
    out = []
    for point in points:
        if not out or point[0] - out[-1][-1][0] > gap:
            out.append([])
        out[-1].append(point)
    return out


def nice_ceiling(value: float) -> float:
    if value <= 0:
        return 1.0
    scale = 10 ** math.floor(math.log10(value))
    return next(scale * m for m in (1, 2, 4, 6, 8, 10) if scale * m >= value)


class TimeChart(QWidget):
    LEFT, RIGHT, TOP, BOTTOM = 52, 14, 12, 26

    def __init__(self, describe: str, axis: Callable[[float], str], value: Callable[[float], str]):
        super().__init__()
        self.setMinimumHeight(230)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setMouseTracking(True)
        self.setAccessibleName(describe)
        self._axis, self._value = axis, value
        self._series, self._lines, self._markers = [], [], []
        self._start, self._end, self._max, self._gap = 0.0, 1.0, 1.0, 1.0
        self._peak = None
        self._hover = None

    def set_data(self, series: list[Series], start: float, end: float, gap: float, maximum=None,
                 unit=1, lines=(), markers=(), peak=None):
        self._series = series
        self._start, self._end, self._gap = start, end, gap
        highest = max((v for s in series for _, v in s.points), default=0)
        self._max = maximum or nice_ceiling(highest / unit) * unit
        self._lines, self._markers, self._peak = lines, markers, peak
        self.update()

    def _plot(self) -> QRectF:
        top = self.TOP + (22 if len(self._series) > 1 else 0)
        return QRectF(self.LEFT, top, max(1, self.width() - self.LEFT - self.RIGHT),
                      max(1, self.height() - top - self.BOTTOM))

    def _point(self, plot, ts, value) -> QPointF:
        return QPointF(plot.left() + (ts - self._start) / (self._end - self._start) * plot.width(),
                       plot.bottom() - min(value, self._max) / self._max * plot.height())

    def mouseMoveEvent(self, event):
        self._hover = event.position().x()
        self.update()

    def leaveEvent(self, event):
        self._hover = None
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        plot = self._plot()
        self._paint_grid(p, plot)
        if not any(s.points for s in self._series):
            p.setPen(QColor(MUTED))
            p.drawText(plot, Qt.AlignmentFlag.AlignCenter, "No history for this period yet")
            return
        p.save()
        p.setClipRect(plot.adjusted(-5, -5, 5, 1))
        for series in self._series:
            self._paint_series(p, plot, series)
        self._paint_lines(p, plot)
        self._paint_events(p, plot)
        p.restore()
        if len(self._series) > 1:
            self._paint_legend(p)
        if self._hover is not None and plot.left() <= self._hover <= plot.right():
            self._paint_hover(p, plot)

    def _paint_grid(self, p, plot):
        for i in range(5):
            value = self._max * i / 4
            y = self._point(plot, self._start, value).y()
            p.setPen(QPen(QColor(BORDER if i == 0 else GRID), 1))
            p.drawLine(QPointF(plot.left(), y), QPointF(plot.right(), y))
            p.setPen(QColor(MUTED))
            p.drawText(QRectF(0, y - 10, self.LEFT - 8, 20),
                       Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, self._axis(value))
        span = self._end - self._start
        fit = max(2, plot.width() / 85)
        step = next((s for s in _TIME_STEPS if span / s <= fit), _TIME_STEPS[-1])
        offset = time.localtime(self._end).tm_gmtoff
        tick = math.ceil((self._start + offset) / step) * step - offset
        pattern = "%H:%M:%S" if step < 60 else "%H:%M"
        while tick <= self._end:
            x = self._point(plot, tick, 0).x()
            if plot.left() + 18 <= x <= plot.right() - 14:
                p.drawText(QRectF(x - 40, plot.bottom() + 6, 80, 18), Qt.AlignmentFlag.AlignCenter,
                           time.strftime(pattern, time.localtime(tick)))
            tick += step

    def _paint_series(self, p, plot, series):
        for part in segments(series.points, self._gap):
            points = [self._point(plot, *point) for point in part]
            if len(points) == 1:
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QColor(series.colour))
                p.drawEllipse(points[0], 2.5, 2.5)
                continue
            if len(self._series) == 1:
                fill = QColor(series.colour)
                fill.setAlpha(34)
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(fill)
                p.drawPolygon(QPolygonF([QPointF(points[0].x(), plot.bottom()), *points,
                                         QPointF(points[-1].x(), plot.bottom())]))
            p.setPen(QPen(QColor(series.colour), 2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap,
                          Qt.PenJoinStyle.RoundJoin))
            p.drawPolyline(points)

    def _paint_lines(self, p, plot):
        for line in self._lines:
            y = self._point(plot, self._start, line.value).y()
            p.setPen(QPen(QColor(line.colour), 1, Qt.PenStyle.DashLine))
            p.drawLine(QPointF(plot.left(), y), QPointF(plot.right(), y))
            p.setPen(QColor(MUTED))
            p.drawText(QPointF(plot.left() + 6, y - 4), line.label)

    def _paint_events(self, p, plot):
        for marker in self._markers:
            if self._start <= marker.ts <= self._end:
                x = self._point(plot, marker.ts, 0).x()
                p.setPen(QPen(QColor(PANEL), 1.5))
                p.setBrush(QColor(marker.colour))
                p.drawPolygon(QPolygonF([QPointF(x - 6, plot.bottom()), QPointF(x + 6, plot.bottom()),
                                         QPointF(x, plot.bottom() - 11)]))
        if self._peak and self._start <= self._peak[0] <= self._end:
            at = self._point(plot, *self._peak)
            p.setPen(QPen(QColor(PANEL), 2))
            p.setBrush(QColor(TEXT))
            p.drawEllipse(at, 5, 5)
            p.setPen(QColor(TEXT))
            right = at.x() < plot.right() - 90
            box = QRectF(at.x() - 4 if right else at.x() - 76, at.y() - 26, 80, 18)
            side = Qt.AlignmentFlag.AlignLeft if right else Qt.AlignmentFlag.AlignRight
            p.drawText(box, side | Qt.AlignmentFlag.AlignVCenter, f"Peak {self._axis(self._peak[1])}")

    def _paint_legend(self, p):
        x = self.LEFT
        metrics = p.fontMetrics()
        for series in self._series:
            width = metrics.horizontalAdvance(series.name)
            if x + width + 18 > self.width():
                break
            p.setPen(QPen(QColor(series.colour), 3))
            p.drawLine(QPointF(x, 12), QPointF(x + 12, 12))
            p.setPen(QColor(TEXT))
            p.drawText(QPointF(x + 18, 16), series.name)
            x += width + 36

    def _paint_hover(self, p, plot):
        ts = self._start + (self._hover - plot.left()) / plot.width() * (self._end - self._start)
        rows, snapped = [], None
        for series in self._series:
            times = [point[0] for point in series.points]
            i = bisect_left(times, ts)
            near = min((j for j in (i - 1, i) if 0 <= j < len(times)), key=lambda j: abs(times[j] - ts),
                       default=None)
            if near is not None and abs(times[near] - ts) <= self._gap:
                point = series.points[near]
                snapped = snapped or point[0]
                rows.append((series, point))
        if not rows:
            return
        x = self._point(plot, snapped, 0).x()
        p.setPen(QPen(QColor(MUTED), 1))
        p.drawLine(QPointF(x, plot.top()), QPointF(x, plot.bottom()))
        for series, point in rows:
            p.setPen(QPen(QColor(PANEL), 2))
            p.setBrush(QColor(series.colour))
            p.drawEllipse(self._point(plot, *point), 4.5, 4.5)
        text = [(None, time.strftime("%a %H:%M:%S", time.localtime(snapped)))]
        text += [(s.colour, f"{s.name}  {self._value(v)}") for s, (_, v) in
                 sorted(rows, key=lambda r: -r[1][1])]
        reach = (self._end - self._start) * 7 / plot.width()
        text += [(m.colour, m.text) for m in self._markers if abs(m.ts - ts) <= reach][:3]
        metrics = p.fontMetrics()
        width = max(metrics.horizontalAdvance(t) for _, t in text) + 34
        height = 20 * len(text) + 10
        left = x + 12 if x + 12 + width < self.width() else x - 12 - width
        box = QRectF(max(2, left), plot.top() + 4, width, height)
        p.setPen(QPen(QColor(BORDER), 1))
        p.setBrush(QColor(RAISED))
        p.drawRoundedRect(box, 6, 6)
        for i, (colour, line) in enumerate(text):
            y = box.top() + 5 + 20 * i
            if colour:
                p.setPen(QPen(QColor(colour), 3))
                p.drawLine(QPointF(box.left() + 9, y + 10), QPointF(box.left() + 17, y + 10))
            p.setPen(QColor(TEXT if colour else MUTED))
            p.drawText(QRectF(box.left() + (24 if colour else 9), y, width, 20),
                       Qt.AlignmentFlag.AlignVCenter, line)


def event_markers(events) -> list[Marker]:
    colours = {"spike": ACCENT, "leak": STATUS["warning"], "threshold": STATUS["warning"],
               "low": STATUS["critical"]}
    return [Marker(e.ts, e.title, STATUS["critical"] if e.severity == "critical" else colours[e.kind])
            for e in events]
