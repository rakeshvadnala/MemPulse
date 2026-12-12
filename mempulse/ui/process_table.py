"""Live process table: model, usage-bar delegate and view."""
from typing import NamedTuple

from PySide6.QtCore import QAbstractTableModel, QModelIndex, QRectF, Qt
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import QAbstractItemView, QHeaderView, QStyledItemDelegate, QTableView

from ..core.analytics import is_system
from ..core.models import fmt_bytes
from ..core.winapi import image_path
from .theme import ACCENT, MUTED, STATUS

NAME, ID, MEMORY, SHARE, WORKING, PRIVATE, STATE = range(7)
TIPS = {
    MEMORY: "Private working set: RAM only this process uses. Same basis as Task Manager.",
    SHARE: "Share of total RAM.",
    WORKING: "RAM in use including memory shared with other processes.",
    PRIVATE: "Memory reserved by the process, in RAM or the page file. Steady growth suggests a leak.",
    STATE: "High: at or above the limit in Settings. Growing: climbing steadily, a possible leak.",
}


class Row(NamedTuple):
    key: object
    name: str
    number: int  # PID, or process count when grouped
    private_ws: int
    share: float
    working_set: int
    private_bytes: int
    state: str  # "" | System | High | Growing


class ProcessModel(QAbstractTableModel):
    def __init__(self, limit: int | None = None):
        super().__init__()
        self._limit = limit
        self._rows: list[Row] = []
        self._all: list[Row] = []
        self._grouped = True
        self._text, self._show = "", "all"
        self._column, self._reverse = MEMORY, True

    # --- updates

    def load(self, items, grouped: bool, total: int, high_pct: float, leaks):
        growing = {leak.name if grouped else leak.key for leak in leaks}
        rows = []
        for item in items:
            share = 100 * item.private_ws / total
            state = ("Growing" if item.key in growing else "High" if share >= high_pct
                     else "System" if is_system(item.name) else "")
            rows.append(Row(item.key, item.name, item.count if grouped else item.pid, item.private_ws,
                            share, item.working_set, item.private_bytes, state))
        if grouped != self._grouped:
            self._grouped = grouped
            self.headerDataChanged.emit(Qt.Orientation.Horizontal, ID, ID)
        self._all = rows
        self._refresh()

    def set_filter(self, text: str, show: str):
        self._text, self._show = text.strip().lower(), show
        self._refresh()

    def sort(self, column, order=Qt.SortOrder.AscendingOrder):
        self._column, self._reverse = column, order == Qt.SortOrder.DescendingOrder
        self._refresh()

    def _matches(self, row: Row) -> bool:
        if self._show == "flagged" and row.state not in ("High", "Growing"):
            return False
        if self._show in ("apps", "system") and is_system(row.name) != (self._show == "system"):
            return False
        return (self._text in row.name.lower()
                or not self._grouped and self._text in str(row.number))

    def _sort_key(self, row: Row):
        if self._column == NAME:
            return row.name.lower()
        return row[self._column + 1]

    def _refresh(self):
        rows = [r for r in self._all if self._matches(r)]
        rows.sort(key=self._sort_key, reverse=self._reverse)
        if self._limit:
            rows = rows[:self._limit]
        # Change the row count at the tail, then reorder, so selection follows the process
        # and the scroll position stays put.
        old, new = len(self._rows), len(rows)
        if new > old:
            self.beginInsertRows(QModelIndex(), old, new - 1)
            self._rows = self._rows + rows[old:]
            self.endInsertRows()
        self.layoutAboutToBeChanged.emit()
        # Qt registers the selection here, in response to the signal above.
        selected = {i: self._rows[i.row()].key for i in self.persistentIndexList()}
        positions = {r.key: i for i, r in enumerate(rows)} if selected else {}
        self._rows = rows + self._rows[new:old]
        for index, key in selected.items():
            at = positions.get(key)
            self.changePersistentIndex(
                index, self.index(at, index.column()) if at is not None else QModelIndex())
        self.layoutChanged.emit()
        if new < old:
            self.beginRemoveRows(QModelIndex(), new, old - 1)
            self._rows = rows
            self.endRemoveRows()

    @property
    def largest_share(self) -> float:
        return max((r.share for r in self._rows), default=0)

    # --- Qt model interface

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self._rows)

    def columnCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else 7

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):
        if orientation != Qt.Orientation.Horizontal:
            return None
        if role == Qt.ItemDataRole.DisplayRole:
            return ("App" if self._grouped else "Process", "Processes" if self._grouped else "PID",
                    "Memory", "% of RAM", "Working set", "Private bytes", "Status")[section]
        if role == Qt.ItemDataRole.ToolTipRole:
            return TIPS.get(section)
        if role == Qt.ItemDataRole.TextAlignmentRole:
            return _alignment(section)
        return None

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        row, column = self._rows[index.row()], index.column()
        if role == Qt.ItemDataRole.DisplayRole:
            if column == NAME:
                return row.name
            if column == ID:
                return str(row.number)
            if column == SHARE:
                return f"{row.share:.1f}%"
            if column == STATE:
                return {"High": "▲ High", "Growing": "↗ Growing"}.get(row.state, row.state)
            return fmt_bytes(row[column + 1])
        if role == Qt.ItemDataRole.TextAlignmentRole:
            return _alignment(column)
        if role == Qt.ItemDataRole.ForegroundRole and column == STATE:
            return QColor({"High": STATUS["warning"], "Growing": "#f18a59"}.get(row.state, MUTED))
        if role == Qt.ItemDataRole.UserRole:
            return row
        if role == Qt.ItemDataRole.ToolTipRole:
            if column == NAME and not self._grouped:
                return image_path(row.number) or f"{row.name}\nWindows does not share this path"
            return row.name if column == NAME else TIPS.get(column)
        return None


def _alignment(column):
    side = Qt.AlignmentFlag.AlignLeft if column in (NAME, SHARE, STATE) else Qt.AlignmentFlag.AlignRight
    return side | Qt.AlignmentFlag.AlignVCenter


class ShareDelegate(QStyledItemDelegate):
    """Percentage text with a bar sized against the largest row shown."""

    def paint(self, painter: QPainter, option, index):
        super().paint(painter, option, index)
        row = index.data(Qt.ItemDataRole.UserRole)
        track = QRectF(option.rect.left() + 64, option.rect.center().y() - 2, option.rect.width() - 78, 5)
        largest = index.model().largest_share
        if track.width() < 20 or not largest:
            return
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        track.setWidth(max(2.0, track.width() * row.share / largest))
        painter.setBrush(QColor(STATUS["warning"] if row.state in ("High", "Growing") else ACCENT))
        painter.drawRoundedRect(track, 2.5, 2.5)
        painter.restore()


class ProcessTable(QTableView):
    def __init__(self, limit: int | None = None):
        super().__init__()
        self.rows = ProcessModel(limit)
        self.setModel(self.rows)
        self.setItemDelegateForColumn(SHARE, ShareDelegate(self))
        self.setShowGrid(False)
        self.setWordWrap(False)
        self.setAlternatingRowColors(True)
        self.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.verticalHeader().hide()
        self.verticalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Fixed)
        self.verticalHeader().setDefaultSectionSize(30)
        header = self.horizontalHeader()
        header.setHighlightSections(False)
        header.setSectionResizeMode(NAME, QHeaderView.ResizeMode.Stretch)
        header.setMinimumSectionSize(60)
        for column, width in ((ID, 96), (MEMORY, 104), (SHARE, 180), (WORKING, 116), (PRIVATE, 120),
                              (STATE, 112)):
            header.resizeSection(column, width)
        if limit:
            self.setColumnHidden(WORKING, True)
            self.setColumnHidden(PRIVATE, True)
            self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
            self.setFixedHeight(30 * limit + 34)
        else:
            self.setSortingEnabled(True)
            self.sortByColumn(MEMORY, Qt.SortOrder.DescendingOrder)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        narrow = event.size().width() < 760
        if self.rows._limit is None:
            self.setColumnHidden(WORKING, narrow)
            self.setColumnHidden(PRIVATE, narrow)
        self.horizontalHeader().resizeSection(SHARE, 100 if event.size().width() < 560 else 180)
