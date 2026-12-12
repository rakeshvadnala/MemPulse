"""Shared building blocks for the pages."""
from collections.abc import Callable

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import (QAbstractItemView, QButtonGroup, QFrame, QGridLayout, QHBoxLayout,
                               QHeaderView, QLabel, QPushButton, QScrollArea, QTableWidget,
                               QTableWidgetItem, QVBoxLayout, QWidget)

from .theme import ACCENT, BORDER, GLYPH, STATUS, icon_font


def label(text="", style="", wrap=False) -> QLabel:
    widget = QLabel(text)
    widget.setTextFormat(Qt.TextFormat.PlainText)  # process names are not markup
    widget.setObjectName(style)
    widget.setWordWrap(wrap)
    return widget


class Panel(QFrame):
    def __init__(self, heading="", *controls: QWidget):
        super().__init__()
        self.setObjectName("panel")
        self.body = QVBoxLayout(self)
        self.body.setContentsMargins(16, 14, 16, 14)
        self.body.setSpacing(10)
        if heading:
            row = QHBoxLayout()
            row.addWidget(label(heading, "heading"))
            row.addStretch()
            for control in controls:
                row.addWidget(control)
            self.body.addLayout(row)


class Meter(QWidget):
    def __init__(self):
        super().__init__()
        self.setFixedHeight(6)
        self._fraction, self._colour = 0.0, ACCENT

    def set(self, fraction: float, colour: str):
        self._fraction, self._colour = max(0.0, min(1.0, fraction)), colour
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(BORDER))
        p.drawRoundedRect(QRectF(self.rect()), 3, 3)
        p.setBrush(QColor(self._colour))
        p.drawRoundedRect(QRectF(0, 0, self.width() * self._fraction, self.height()), 3, 3)


class Card(Panel):
    def __init__(self, title: str, tip="", meter=False):
        super().__init__()
        self.body.setSpacing(4)
        self.setToolTip(tip)
        self.body.addWidget(label(title, "muted"))
        self.value = label("…", "value")
        self.body.addWidget(self.value)
        self.meter = Meter() if meter else None
        if meter:
            self.body.addWidget(self.meter)
        self.detail = label("", "muted", wrap=True)
        self.body.addWidget(self.detail)
        self.body.addStretch()

    def set(self, value: str, detail="", fraction=0.0, colour=ACCENT):
        self.value.setText(value)
        self.detail.setText(detail)
        if self.meter:
            self.meter.set(fraction, colour)


class ResponsiveGrid(QWidget):
    """Lays children out in as many equal or weighted columns as fit."""

    def __init__(self, children: list[QWidget], min_width: int, columns=(4, 2, 1), weights=None):
        super().__init__()
        self._children, self._min, self._options = children, min_width, columns
        self._weights = weights or [1] * len(children)
        self._columns = 0
        self._grid = QGridLayout(self)
        self._grid.setContentsMargins(0, 0, 0, 0)
        self._grid.setSpacing(12)
        self._arrange(columns[0])

    def _arrange(self, columns: int):
        if columns == self._columns:
            return
        for i in range(self._columns):
            self._grid.setColumnStretch(i, 0)
        self._columns = columns
        for i, child in enumerate(self._children):
            self._grid.addWidget(child, i // columns, i % columns)
        for i in range(columns):
            self._grid.setColumnStretch(i, self._weights[i] if columns > 1 else 1)

    def minimumSizeHint(self):
        hint = super().minimumSizeHint()
        hint.setWidth(200)  # lets the window shrink far enough to trigger a narrower layout
        return hint

    def resizeEvent(self, event):
        super().resizeEvent(event)
        fit = max(1, event.size().width() // self._min)
        self._arrange(next((c for c in self._options if c <= fit), self._options[-1]))


class Segments(QWidget):
    def __init__(self, options: list[tuple[str, object]], selected, changed: Callable[[object], None]):
        super().__init__()
        self.value = selected
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(4)
        self._group = QButtonGroup(self)
        for text, value in options:
            button = QPushButton(text)
            button.setObjectName("segment")
            button.setCheckable(True)
            button.setChecked(value == selected)
            button.clicked.connect(lambda _=False, v=value: self._pick(v, changed))
            self._group.addButton(button)
            row.addWidget(button)

    def _pick(self, value, changed):
        self.value = value
        changed(value)


class Notice(QWidget):
    """Status icon, title and explanation."""

    def __init__(self):
        super().__init__()
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 4, 0, 4)
        row.setSpacing(12)
        self._icon = label()
        self._icon.setFixedWidth(18)
        self._icon.setFont(icon_font())
        row.addWidget(self._icon, 0, Qt.AlignmentFlag.AlignTop)
        column = QVBoxLayout()
        column.setSpacing(2)
        self._title, self._detail = label("", "heading", True), label("", "muted", True)
        column.addWidget(self._title)
        column.addWidget(self._detail)
        row.addLayout(column, 1)

    def set(self, severity: str, title: str, detail: str):
        self._icon.setText(GLYPH[severity])
        self._icon.setStyleSheet(
            f"color: {STATUS[severity]}; font-family: 'Segoe Fluent Icons', 'Segoe MDL2 Assets';"
            " font-size: 16px;")
        self._icon.setAccessibleName(severity)
        self._title.setText(title)
        self._detail.setText(detail)


class NoticeList(QWidget):
    """Reuses its rows, so refreshing the text does not rebuild widgets."""

    def __init__(self, limit: int):
        super().__init__()
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        self._rows = [Notice() for _ in range(limit)]
        for row in self._rows:
            row.hide()
            column.addWidget(row)
        column.addStretch()

    def set(self, items):
        """items: (severity, title, detail) tuples"""
        items = list(items)
        for i, row in enumerate(self._rows):
            row.setVisible(i < len(items))
            if i < len(items):
                row.set(*items[i])


class Banner(QFrame):
    def __init__(self):
        super().__init__()
        self.setObjectName("banner")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 6, 16, 6)
        self._list = NoticeList(3)
        layout.addWidget(self._list)
        self.hide()

    def set(self, items):
        items = list(items)
        self.setVisible(bool(items))
        if items:
            colour = STATUS["critical" if any(i[0] == "critical" for i in items) else "warning"]
            self.setStyleSheet(f"#banner {{ background: #211f1d; border: 1px solid {colour};"
                               " border-radius: 8px; }")
            self._list.set(items)


def plain_table(headers: list[str], stretch=0) -> QTableWidget:
    table = QTableWidget(0, len(headers))
    table.setHorizontalHeaderLabels(headers)
    table.verticalHeader().hide()
    table.setShowGrid(False)
    table.setAlternatingRowColors(True)
    table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    header = table.horizontalHeader()
    header.setHighlightSections(False)
    header.setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
    header.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
    header.setSectionResizeMode(stretch, QHeaderView.ResizeMode.Stretch)
    return table


def fill_table(table: QTableWidget, rows: list[list[str]]):
    table.setRowCount(len(rows))
    for r, row in enumerate(rows):
        for c, text in enumerate(row):
            item = table.item(r, c)
            if item is None:
                item = QTableWidgetItem()
                table.setItem(r, c, item)
            item.setText(text)
            item.setToolTip(text)


def scroll_page(*widgets: QWidget) -> tuple[QScrollArea, QVBoxLayout]:
    content = QWidget()
    content.setObjectName("page")
    column = QVBoxLayout(content)
    column.setContentsMargins(0, 0, 4, 0)
    column.setSpacing(12)
    for widget in widgets:
        column.addWidget(widget)
    area = QScrollArea()
    area.setWidgetResizable(True)
    area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    area.setWidget(content)
    return area, column
