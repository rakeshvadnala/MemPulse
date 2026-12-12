"""Application start-up, tray icon and shutdown."""
import ctypes
import logging
import sqlite3
import sys
import threading
import zlib
from logging.handlers import RotatingFileHandler

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtWidgets import QApplication, QMenu, QMessageBox, QSystemTrayIcon

from .core.sampler import Sampler
from .core.settings import Settings, data_dir
from .core.storage import HistoryReader, HistoryWriter
from .core.winapi import system_info
from .ui import theme
from .ui.main_window import MainWindow
from .ui.pages import State

log = logging.getLogger(__name__)

_k32 = ctypes.WinDLL("kernel32", use_last_error=True)
_k32.CreateEventW.restype = ctypes.c_void_p
_k32.CreateEventW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_wchar_p]
_k32.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
_k32.SetEvent.argtypes = _k32.CloseHandle.argtypes = [ctypes.c_void_p]
_ERROR_ALREADY_EXISTS = 183


class SingleInstance:
    """A named Windows event: the first copy owns it, later copies signal it and exit."""

    def __init__(self, name: str):
        self.handle = _k32.CreateEventW(None, False, False, f"Local\\{name}")
        self.first = ctypes.get_last_error() != _ERROR_ALREADY_EXISTS

        self._listener = None
        self._closing = False

    def signal(self):
        _k32.SetEvent(self.handle)

    def listen(self, callback):
        """Calls back, on its own thread, each time another copy is launched."""
        def wait():
            while _k32.WaitForSingleObject(self.handle, 0xFFFFFFFF) == 0 and not self._closing:
                callback()

        self._listener = threading.Thread(target=wait, name="single-instance", daemon=True)
        self._listener.start()

    def close(self):
        if self._listener:
            self._closing = True
            self.signal()
            self._listener.join(2)
        _k32.CloseHandle(self.handle)


class Bridge(QObject):
    """Carries work from background threads to the UI thread."""
    snapshot = Signal(object)
    show_requested = Signal()


class Application(QObject):
    def __init__(self, app: QApplication, folder):
        super().__init__()
        self.app = app
        self._settings_path = folder / "settings.json"
        history = folder / "history.db"
        settings = Settings.load(self._settings_path)
        writer = HistoryWriter(history)  # creates the file the reader opens
        self.reader = HistoryReader(history)
        self.state = State(settings, self.reader, system_info())

        self.bridge = Bridge()
        self.sampler = Sampler(settings, writer, self.bridge.snapshot.emit)
        self.window = MainWindow(self.state, history)
        self.tray = QSystemTrayIcon(theme.app_icon(0), self)
        self._tray_level = None
        self._told_about_tray = False
        menu = QMenu()
        menu.addAction("Open MemPulse", self.window.show_window)
        menu.addSeparator()
        menu.addAction("Quit", app.quit)
        self._menu = menu  # the tray icon does not keep its menu alive
        self.tray.setContextMenu(menu)
        self.tray.setToolTip("MemPulse")
        self.tray.activated.connect(self._tray_clicked)
        self.tray.messageClicked.connect(self.window.show_window)
        self.window.tray_available = QSystemTrayIcon.isSystemTrayAvailable()

        self.bridge.snapshot.connect(self._on_snapshot, Qt.ConnectionType.QueuedConnection)
        self.bridge.show_requested.connect(self.window.show_window, Qt.ConnectionType.QueuedConnection)
        self.window.settings_changed.connect(self._apply_settings)
        self.window.visibility_changed.connect(self._visibility)
        self.window.closing.connect(self._quit)
        app.aboutToQuit.connect(self.shutdown)

    def start(self, in_tray=False):
        self.tray.show()
        if in_tray and self.window.tray_available:
            self.sampler.set_visible(False)
        else:
            self.window.show()
        self.sampler.start()

    def _quit(self):
        self._told_about_tray = True  # the window hides on its way out
        self.app.quit()

    def shutdown(self):
        self.tray.hide()
        if not self.sampler.stop():
            log.error("Sampler did not stop in time")
        self.reader.close()

    def _on_snapshot(self, snapshot):
        self.window.on_snapshot(snapshot)
        self._update_tray(snapshot.memory)
        if self.state.settings.notifications:
            for event in snapshot.new_events:
                if event.kind != "spike":
                    icon = (QSystemTrayIcon.MessageIcon.Critical if event.severity == "critical"
                            else QSystemTrayIcon.MessageIcon.Warning)
                    self.tray.showMessage(event.title, event.detail, icon)

    def _update_tray(self, memory):
        status = theme.level(memory.percent, self.state.settings.thresholds)
        level = (round(memory.percent / 5) * 5, status)
        if level != self._tray_level:
            self._tray_level = level
            self.tray.setIcon(theme.app_icon(*level))
        self.tray.setToolTip(f"MemPulse: {memory.percent:.0f}% of RAM in use")

    def _tray_clicked(self, reason):
        if reason in (QSystemTrayIcon.ActivationReason.Trigger, QSystemTrayIcon.ActivationReason.DoubleClick):
            self.window.show_window()

    def _visibility(self, visible):
        self.sampler.set_visible(visible)
        if not visible and not self.window.isVisible() and not self._told_about_tray:
            self._told_about_tray = True
            self.tray.showMessage("MemPulse is still monitoring",
                                  "Click its icon in the notification area to open it. "
                                  "Right-click to quit.")

    def _apply_settings(self, settings: Settings):
        self.state.settings = settings
        self.sampler.apply(settings)
        try:
            settings.save(self._settings_path)
        except OSError as error:
            log.exception("Settings could not be saved")
            QMessageBox.warning(self.window, "MemPulse",
                                f"The change applies now but could not be saved: {error}")


def main() -> int:
    folder = data_dir()
    handler = RotatingFileHandler(folder / "mempulse.log", maxBytes=500_000, backupCount=1, encoding="utf-8",
                                  delay=True)
    logging.basicConfig(level=logging.WARNING, handlers=[handler],
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    default_hook = sys.excepthook

    def log_unhandled(kind, error, trace):
        log.critical("Unhandled error", exc_info=(kind, error, trace))
        default_hook(kind, error, trace)

    sys.excepthook = log_unhandled
    instance = SingleInstance(f"MemPulse-{zlib.crc32(str(folder).lower().encode()):08x}")
    if not instance.first:
        instance.signal()
        instance.close()
        return 0

    app = QApplication(sys.argv)
    app.setApplicationName("MemPulse")
    app.setQuitOnLastWindowClosed(False)
    theme.apply(app)
    app.setWindowIcon(theme.app_icon())
    try:
        main_app = Application(app, folder)
    except (OSError, sqlite3.Error) as error:
        log.exception("Start-up failed")
        QMessageBox.critical(None, "MemPulse", f"MemPulse could not start.\n\n{error}\n\nFolder: {folder}")
        return 1
    instance.listen(main_app.bridge.show_requested.emit)
    main_app.start(in_tray="--tray" in sys.argv[1:])
    code = app.exec()
    instance.close()
    return code
