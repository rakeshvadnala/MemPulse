"""Main window: navigation, alert banner, export."""
import logging
import threading
import time
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QEvent, QStandardPaths, Qt, QTimer, Signal
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (QButtonGroup, QFileDialog, QHBoxLayout, QMainWindow, QMenu, QMessageBox,
                               QPushButton, QStackedWidget, QVBoxLayout, QWidget)

from ..core.export import build_tables, write_report
from ..core.storage import HistoryReader
from .pages import AlertsPage, AnalyticsPage, OverviewPage, ProcessesPage, SettingsPage, State, SystemPage
from .theme import glyph_icon
from .widgets import Banner, label

log = logging.getLogger(__name__)

PAGES = (("Overview", "", OverviewPage), ("Processes", "", ProcessesPage),
         ("Analytics", "", AnalyticsPage), ("Alerts", "", AlertsPage),
         ("System", "", SystemPage), ("Settings", "", SettingsPage))


class MainWindow(QMainWindow):
    settings_changed = Signal(object)
    visibility_changed = Signal(bool)
    closing = Signal()
    _exported = Signal(list, str)

    def __init__(self, state: State, history_path: Path):
        super().__init__()
        self.state, self._history_path = state, history_path
        self.tray_available = False
        self.setWindowTitle("MemPulse")
        self.setMinimumSize(640, 480)
        self.resize(1180, 800)

        root = QWidget()
        root.setObjectName("page")
        self.setCentralWidget(root)
        row = QHBoxLayout(root)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(0)

        self.sidebar = QWidget()
        self.sidebar.setObjectName("sidebar")
        self.sidebar.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        side = QVBoxLayout(self.sidebar)
        side.setContentsMargins(10, 18, 10, 14)
        side.setSpacing(4)
        self.brand = label("MemPulse", "brand")
        self.brand.setContentsMargins(10, 0, 0, 0)
        self.tagline = label("Real-Time Memory Intelligence.", "muted", True)
        self.tagline.setContentsMargins(10, 0, 0, 12)
        side.addWidget(self.brand)
        side.addWidget(self.tagline)

        self.stack = QStackedWidget()
        self.nav = QButtonGroup(self)
        self.pages = []
        for i, (name, glyph, page_type) in enumerate(PAGES):
            button = QPushButton(glyph_icon(glyph), f"  {name}")
            button.setObjectName("nav")
            button.setCheckable(True)
            button.setFocusPolicy(Qt.FocusPolicy.TabFocus)
            button.setToolTip(f"{name} (Ctrl+{i + 1})")
            button.setAccessibleName(name)
            self.nav.addButton(button, i)
            side.addWidget(button)
            page = page_type(state)
            self.pages.append(page)
            self.stack.addWidget(page)
            QShortcut(QKeySequence(f"Ctrl+{i + 1}"), self, lambda i=i: self.open_page(i))
        side.addStretch()
        self.nav.idClicked.connect(self.open_page)
        self.pages[-1].changed.connect(self.settings_changed)

        main = QVBoxLayout()
        main.setContentsMargins(20, 16, 16, 16)
        main.setSpacing(12)
        head = QHBoxLayout()
        self.title = label("", "title")
        self.status = label("Starting…", "muted")
        self.export = QPushButton("Export report")
        menu = QMenu(self.export)
        for hours in (1, 6, 12, 24):
            menu.addAction(f"Last {hours} hour{'' if hours == 1 else 's'}…",
                           lambda hours=hours: self._export(hours))
        self.export.setMenu(menu)
        head.addWidget(self.title)
        head.addStretch()
        head.addWidget(self.status)
        head.addSpacing(8)
        head.addWidget(self.export)
        main.addLayout(head)
        self.banner = Banner()
        main.addWidget(self.banner)
        main.addWidget(self.stack, 1)
        row.addWidget(self.sidebar)
        row.addLayout(main, 1)

        self._exported.connect(self._export_finished)
        self.export.setEnabled(False)
        self.open_page(0)

    # --- data

    def on_snapshot(self, snapshot):
        self.state.accept(snapshot)
        if self.isVisible() and not self.isMinimized():
            self._refresh()

    def _refresh(self, force=False):
        snapshot = self.state.snapshot
        if snapshot is None:
            return
        self.export.setEnabled(self.export.text() == "Export report")
        interval = self.state.settings.interval
        self.status.setText(f"Updated {time.strftime('%H:%M:%S', time.localtime(snapshot.memory.ts))}, "
                            f"every {interval} s")
        on_alerts = isinstance(self.stack.currentWidget(), AlertsPage)  # it lists them itself
        notices = [] if on_alerts else [(e.severity, e.title, e.detail) for e in snapshot.active]
        if snapshot.warning:
            notices.append(("warning", "Monitoring is limited", snapshot.warning))
        self.banner.set(notices[:3])
        try:
            self.stack.currentWidget().refresh(force)
        except Exception:  # a busy history file must not take the window down
            log.exception("Page refresh failed")

    def open_page(self, index: int):
        self.stack.setCurrentIndex(index)
        self.nav.button(index).setChecked(True)
        self.title.setText(PAGES[index][0])
        self._refresh(force=True)

    # --- export

    def _export(self, hours: int):
        folder = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DocumentsLocation)
        name = f"MemPulse-{datetime.now():%Y-%m-%d-%H%M}.xlsx"
        path, _ = QFileDialog.getSaveFileName(self, "Export report", str(Path(folder) / name),
                                              "Excel workbook (*.xlsx);;CSV files (*.csv)")
        if path:
            self.export_to(Path(path), hours)

    def export_to(self, path: Path, hours: int):
        if path.suffix.lower() not in (".xlsx", ".csv"):
            path = path.with_name(path.name + ".xlsx")
        self.export.setText("Exporting…")
        self.export.setEnabled(False)
        threading.Thread(target=self._run_export, args=(path, hours, self.state.processes),
                         name="export").start()

    def _run_export(self, path, hours, processes):
        files, error = [], ""
        try:
            reader = HistoryReader(self._history_path)
            try:
                tables = build_tables(reader, hours, processes, self.state.system)
            finally:
                reader.close()
            files = [str(f) for f in write_report(path, tables)]
        except PermissionError:
            error = f"Windows would not let MemPulse write {path.name}. Close it if it is open elsewhere."
        except Exception as problem:
            log.exception("Export failed")
            error = str(problem)
        self._exported.emit(files, error)

    def _export_finished(self, files, error):
        self.export.setText("Export report")
        self.export.setEnabled(True)
        box = QMessageBox(self)
        box.setTextFormat(Qt.TextFormat.PlainText)
        box.setWindowTitle("Export report")
        box.setIcon(QMessageBox.Icon.Warning if error else QMessageBox.Icon.Information)
        box.setText(f"The report was not saved. {error}" if error else "Report saved:\n" + "\n".join(files))
        box.open()

    # --- window state

    def resizeEvent(self, event):
        super().resizeEvent(event)
        compact = event.size().width() < 900
        self.sidebar.setFixedWidth(60 if compact else 200)
        self.brand.setVisible(not compact)
        self.tagline.setVisible(not compact)
        self.status.setVisible(event.size().width() >= 760)
        for i, (name, _, _) in enumerate(PAGES):
            self.nav.button(i).setText("" if compact else f"  {name}")

    def show_window(self):
        self.setWindowState(self.windowState() & ~Qt.WindowState.WindowMinimized)
        self.show()
        self.raise_()
        self.activateWindow()

    def showEvent(self, event):
        super().showEvent(event)
        self.visibility_changed.emit(True)
        self._refresh(force=True)

    def hideEvent(self, event):
        super().hideEvent(event)
        self.visibility_changed.emit(False)

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.WindowStateChange:
            self.visibility_changed.emit(self.isVisible() and not self.isMinimized())
            if self.isMinimized() and self.tray_available and self.state.settings.minimize_to_tray:
                QTimer.singleShot(0, self.hide)

    def closeEvent(self, event):
        if self.tray_available and self.state.settings.close_to_tray:
            event.ignore()
            self.hide()
        else:
            event.accept()
            self.closing.emit()
