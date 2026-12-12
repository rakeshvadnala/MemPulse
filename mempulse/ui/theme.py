"""Colours, stylesheet and drawn icons."""
from pathlib import Path

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QIcon, QPainter, QPainterPath, QPalette, QPen, QPixmap

BG, PANEL, RAISED, BORDER = "#111316", "#191919", "#24262a", "#2f3237"
TEXT, MUTED, GRID = "#eceef0", "#a3a9b1", "#2a2d31"
ACCENT = "#338ced"
# Validated for dark surfaces and colour-blind separation; used in this order.
SERIES = ("#338ced", "#e76624", "#00a888", "#d28e05", "#e24d8b")
STATUS = {"good": "#0aac23", "info": ACCENT, "warning": "#fbb315", "critical": "#dc3c3d"}
GLYPH = {"good": "", "info": "", "warning": "", "critical": ""}

_ASSETS = (Path(__file__).parent / "assets").as_posix()

STYLE = f"""
* {{ font-family: "Segoe UI"; font-size: 13px; color: {TEXT}; }}
QMainWindow, QScrollArea, #page, QDialog, QMessageBox {{ background: {BG}; border: none; }}
#sidebar {{ background: {PANEL}; border-right: 1px solid {BORDER}; }}
#panel {{ background: {PANEL}; border: 1px solid {BORDER}; border-radius: 8px; }}
#brand {{ font-size: 18px; font-weight: 600; }}
#title {{ font-size: 22px; font-weight: 600; }}
#heading {{ font-size: 14px; font-weight: 600; }}
#value {{ font-size: 26px; font-weight: 600; }}
#muted {{ color: {MUTED}; }}
#nav {{ text-align: left; padding: 9px 12px; border: none; border-radius: 6px; background: transparent; }}
#nav:hover {{ background: {RAISED}; }}
#nav:checked {{ background: {RAISED}; font-weight: 600; }}
QPushButton {{ background: {RAISED}; border: 1px solid {BORDER}; border-radius: 6px; padding: 6px 14px; }}
QPushButton:hover {{ border-color: #4a4f57; }}
QPushButton:focus, QLineEdit:focus, QComboBox:focus, QAbstractSpinBox:focus {{ border-color: {ACCENT}; }}
#nav:focus {{ border: 1px solid {ACCENT}; padding: 8px 11px; }}
QPushButton:disabled {{ color: {MUTED}; }}
#segment {{ padding: 4px 12px; }}
#segment:checked {{ background: #23517f; border-color: {ACCENT}; }}
QLineEdit, QComboBox, QAbstractSpinBox {{ background: {RAISED}; border: 1px solid {BORDER};
    border-radius: 6px; padding: 5px 8px; selection-background-color: #23517f; }}
QComboBox::drop-down {{ border: none; width: 24px; }}
QComboBox::down-arrow, QAbstractSpinBox::down-arrow {{ image: url("{_ASSETS}/down.png"); width: 11px; height: 11px; }}
QAbstractSpinBox::up-arrow {{ image: url("{_ASSETS}/up.png"); width: 11px; height: 11px; }}
QAbstractSpinBox::up-button, QAbstractSpinBox::down-button {{ border: none; background: transparent; width: 22px; }}
QAbstractSpinBox::up-button {{ subcontrol-position: top right; margin-top: 2px; }}
QAbstractSpinBox::down-button {{ subcontrol-position: bottom right; margin-bottom: 2px; }}
QCheckBox {{ spacing: 10px; padding: 2px 0; }}
QCheckBox::indicator {{ width: 16px; height: 16px; border: 1px solid #747b85; border-radius: 4px; background: {RAISED}; }}
QCheckBox::indicator:hover, QCheckBox::indicator:focus {{ border-color: {TEXT}; }}
QCheckBox::indicator:checked {{ background: #2a74c5; border-color: #2a74c5; image: url("{_ASSETS}/check.png"); }}
QCheckBox::indicator:checked:focus {{ border-color: {TEXT}; }}
QComboBox QAbstractItemView, QMenu {{ background: {RAISED}; border: 1px solid {BORDER};
    selection-background-color: #23517f; }}
QMenu::item {{ padding: 6px 24px; }}
QMenu::item:selected {{ background: #23517f; }}
QTableView {{ background: {PANEL}; alternate-background-color: #1e1f21; border: none;
    gridline-color: transparent; selection-background-color: #23405f; selection-color: {TEXT}; }}
QTableView::item {{ padding: 0 10px; }}
QHeaderView::section {{ background: {PANEL}; color: {MUTED}; border: none;
    border-bottom: 1px solid {BORDER}; padding: 8px 10px 6px 10px; }}
QHeaderView::down-arrow, QHeaderView::up-arrow {{ subcontrol-origin: padding; subcontrol-position: top center;
    width: 9px; height: 9px; }}
QHeaderView::down-arrow {{ image: url("{_ASSETS}/down.png"); }}
QHeaderView::up-arrow {{ image: url("{_ASSETS}/up.png"); }}
QTableCornerButton::section {{ background: {PANEL}; border: none; }}
QToolTip {{ background: {RAISED}; color: {TEXT}; border: 1px solid {BORDER}; padding: 4px; }}
QScrollBar:vertical {{ background: transparent; width: 10px; margin: 0; }}
QScrollBar:horizontal {{ background: transparent; height: 10px; margin: 0; }}
QScrollBar::handle {{ background: #454a52; border-radius: 5px; min-height: 28px; min-width: 28px; }}
QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}
"""


def apply(app):
    app.setStyle("Fusion")
    app.styleHints().setColorScheme(Qt.ColorScheme.Dark)  # dark title bar
    palette = QPalette()
    for role, colour in (("Window", BG), ("Base", PANEL), ("AlternateBase", "#1e1f21"), ("Button", RAISED),
                         ("Text", TEXT), ("WindowText", TEXT), ("ButtonText", TEXT), ("Highlight", ACCENT),
                         ("PlaceholderText", MUTED), ("ToolTipBase", RAISED), ("ToolTipText", TEXT)):
        palette.setColor(getattr(QPalette.ColorRole, role), QColor(colour))
    app.setPalette(palette)
    app.setStyleSheet(STYLE)


def icon_font(size=16) -> QFont:
    font = QFont()
    font.setFamilies(["Segoe Fluent Icons", "Segoe MDL2 Assets"])  # Windows 11, Windows 10
    font.setPixelSize(size)
    return font


def glyph_icon(glyph: str, colour=TEXT) -> QIcon:
    pixmap = QPixmap(40, 40)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setFont(icon_font(32))
    painter.setPen(QColor(colour))
    painter.drawText(pixmap.rect(), Qt.AlignmentFlag.AlignCenter, glyph)
    painter.end()
    return QIcon(pixmap)


def level(percent: float, thresholds) -> str:
    """Status name for a usage figure, following the user's own thresholds."""
    crossed = [t for t in thresholds if percent >= t]
    if not crossed:
        return "good"
    return "critical" if max(crossed) >= 90 else "warning"


def app_icon(percent: float | None = None, status: str = "good") -> QIcon:
    """The MemPulse mark. With a percentage, a gauge that fills from the bottom."""
    icon = QIcon()
    for size in (16, 20, 24, 32, 48, 256) if percent is None else (16, 24, 32):
        pixmap = QPixmap(size, size)
        pixmap.fill(Qt.GlobalColor.transparent)
        p = QPainter(pixmap)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        shape = QPainterPath()
        shape.addRoundedRect(QRectF(0, 0, size, size), size * 0.2, size * 0.2)
        p.setClipPath(shape)
        if percent is None:
            p.fillRect(0, 0, size, size, QColor("#17406b"))
            line = [(0.08, .55), (0.3, .55), (0.42, .22), (0.58, .8), (0.7, .55), (0.92, .55)]
            p.setPen(QPen(QColor("white"), max(1.6, size * 0.085), Qt.PenStyle.SolidLine,
                          Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
            p.drawPolyline([QPointF(x * size, y * size) for x, y in line])
        else:
            p.fillRect(0, 0, size, size, QColor("#4a4f57"))
            height = size * percent / 100
            colour = ACCENT if status == "good" else STATUS[status]
            p.fillRect(QRectF(0, size - height, size, height), QColor(colour))
        p.end()
        icon.addPixmap(pixmap)
    return icon
