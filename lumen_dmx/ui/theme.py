"""Stylesheets for LumenDMX: the default dark console and an optional glass look.

The glass look imitates translucent panels over a fixed colour glow. There is no
live blur, so it costs little while the show is running.
"""

from __future__ import annotations

import re

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPixmap, QRadialGradient
from PySide6.QtWidgets import QWidget

_glass = False


def is_glass() -> bool:
    return _glass


def set_glass(on: bool) -> None:
    global _glass
    _glass = bool(on)


# Painted widgets ask for their surface colour here so they follow the theme.
_GLASS_SURFACES = {
    "#121212": (0, 0, 0, 70),
    "#181818": (255, 255, 255, 22),
    "#202020": (255, 255, 255, 28),
    "#262626": (255, 255, 255, 45),
    "#282828": (255, 255, 255, 45),
    "#2d2d2d": (255, 255, 255, 55),
}


def surface(dark_hex: str) -> QColor:
    if _glass and dark_hex in _GLASS_SURFACES:
        return QColor(*_GLASS_SURFACES[dark_hex])
    return QColor(dark_hex)


_GREEN = re.compile(r"#(?:1db954|1ed760|4ade80)", re.IGNORECASE)
_GREEN_RGBA = re.compile(r"rgba\(\s*29,\s*185,\s*84,")


def whiten(qss: str) -> str:
    """The same stylesheet with the green accents turned white."""
    return _GREEN_RGBA.sub("rgba(255, 255, 255,", _GREEN.sub("#ffffff", qss))


def accent(alpha: int = 255) -> QColor:
    """Accent colour for painted widgets: green, or white in the glass theme."""
    color = QColor("#ffffff" if _glass else "#1db954")
    color.setAlpha(alpha)
    return color


def set_style(widget, qss: str) -> None:
    """setStyleSheet for inline styles that use the accent, so they follow the theme."""
    widget.setProperty("darkStyle", qss)
    widget.setStyleSheet(whiten(qss) if _glass else qss)


def retheme(root) -> None:
    """Re-apply every style that was set through set_style."""
    for widget in root.findChildren(QWidget):
        qss = widget.property("darkStyle")
        if qss:
            widget.setStyleSheet(whiten(qss) if _glass else qss)


def rounded(pixmap: QPixmap, radius: float) -> QPixmap:
    """A copy of the picture with rounded corners."""
    result = QPixmap(pixmap.size())
    result.fill(Qt.GlobalColor.transparent)
    painter = QPainter(result)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    path = QPainterPath()
    path.addRoundedRect(QRectF(result.rect()), radius, radius)
    painter.setClipPath(path)
    painter.drawPixmap(0, 0, pixmap)
    painter.end()
    return result


def paint_backdrop(painter: QPainter, width: int, height: int) -> None:
    """The soft colour glow that the glass panels sit on."""
    painter.fillRect(0, 0, width, height, QColor("#0b0b16"))
    for x, y, radius, color in (
        (0.12, 0.15, 0.55, (79, 70, 229, 215)),
        (0.88, 0.08, 0.50, (2, 132, 199, 190)),
        (0.72, 0.95, 0.55, (147, 51, 234, 155)),
        (0.15, 1.00, 0.45, (13, 148, 136, 115)),
    ):
        glow = QRadialGradient(QPointF(width * x, height * y), width * radius)
        glow.setColorAt(0.0, QColor(*color))
        glow.setColorAt(1.0, QColor(color[0], color[1], color[2], 0))
        painter.fillRect(0, 0, width, height, glow)


DARK_CONSOLE_QSS = """
QLabel#StatusPill[state="warn"] { color: #fbbf24; border: 2px solid #f59e0b; font-weight: 800; }
QWidget {
    background-color: #121212;
    color: #ffffff;
    font-family: "Inter", "SF Pro Text", -apple-system, "Segoe UI", "Ubuntu", sans-serif;
    font-size: 13px;
}

QMainWindow, QDialog {
    background-color: #000000;
}

/* Tooltips (Spotify-style floating dark popover) */
QToolTip {
    background-color: #282828;
    color: #ffffff;
    border: 1px solid #3e3e3e;
    border-radius: 6px;
    padding: 7px 10px;
    font-size: 13px;
}

/* Left Navigation Sidebar */
QFrame#Sidebar {
    background-color: #000000;
    border-right: 1px solid #1e1e1e;
}

QLabel#AppBrand {
    font-size: 18px;
    font-weight: 800;
    color: #ffffff;
    letter-spacing: -0.3px;
    background: transparent;
}

QLabel#BrandDot {
    color: #1db954;
    font-size: 18px;
    font-weight: 900;
    background: transparent;
}

QLabel#BrandSub {
    font-size: 12px;
    font-weight: 600;
    color: #727272;
    letter-spacing: 1.2px;
    background: transparent;
}

QPushButton#NavBtn {
    background-color: transparent;
    border: none;
    border-radius: 6px;
    padding: 9px 12px;
    text-align: left;
    color: #b3b3b3;
    font-size: 13px;
    font-weight: 600;
}

QPushButton#NavBtn:hover {
    color: #ffffff;
    background-color: #1a1a1a;
}

QPushButton#NavBtn:checked {
    color: #ffffff;
    background-color: #242424;
    border-left: 3px solid #1db954;
}

/* Top Minimal Header Bar */
QFrame#ConsoleBar {
    background-color: #121212;
    border-bottom: 1px solid #222222;
}

QLabel#PageTitle {
    font-size: 16px;
    font-weight: 700;
    color: #ffffff;
    background: transparent;
}

QLabel#StatusPill {
    background-color: #1e1e1e;
    border: 1px solid #2e2e2e;
    border-radius: 12px;
    padding: 4px 12px;
    font-size: 13px;
    font-weight: 700;
    color: #b3b3b3;
}

QLabel#StatusPill[state="ok"] {
    background-color: rgba(29, 185, 84, 0.14);
    border-color: #1db954;
    color: #1ed760;
}

QLabel#StatusPill[state="error"] {
    background-color: rgba(233, 20, 41, 0.16);
    border-color: #e91429;
    color: #ff6b7a;
}

QLabel#FpsBadge {
    background-color: #181818;
    border: 1px solid #282828;
    border-radius: 10px;
    padding: 4px 10px;
    font-family: "JetBrains Mono", "SF Mono", "Consolas", monospace;
    font-size: 13px;
    color: #b3b3b3;
}

/* Error / Info Banners */
QFrame#ErrorBanner {
    background-color: #2c1418;
    border: 1px solid #b91c1c;
    border-radius: 8px;
}

QFrame#ErrorBanner QLabel {
    background: transparent;
    color: #fecaca;
}

QFrame#WarnBanner {
    background-color: #222014;
    border: 1px solid #785a14;
    border-radius: 8px;
}

QFrame#WarnBanner QLabel {
    background: transparent;
    color: #fde68a;
}

/* Cards & Group Boxes */
QGroupBox {
    background-color: #181818;
    border: 1px solid #242424;
    border-radius: 8px;
    margin-top: 12px;
    padding: 18px 12px 12px 12px;
    font-weight: 700;
    color: #ffffff;
}

QGroupBox::title {
    subcontrol-origin: margin;
    subcontrol-position: top left;
    left: 10px;
    padding: 0 6px;
    font-size: 13px;
    color: #b3b3b3;
    background-color: #181818;
    letter-spacing: 0.4px;
}

QGroupBox QLabel,
QGroupBox QCheckBox,
QStackedWidget,
QStackedWidget > QWidget {
    background: transparent;
}

QFrame#InspectorCard {
    background-color: #181818;
    border: 1px solid #282828;
    border-radius: 8px;
}

/* Buttons (Spotify pill & clean tonal style) */
QPushButton {
    background-color: #242424;
    border: 1px solid #333333;
    border-radius: 15px;
    padding: 6px 14px;
    color: #ffffff;
    font-weight: 600;
}

QPushButton:hover {
    background-color: #2f2f2f;
    border-color: #4a4a4a;
}

QPushButton:pressed {
    background-color: #1a1a1a;
}

QPushButton:disabled {
    color: #6a6a6a;
    background-color: #181818;
    border-color: #242424;
}

QPushButton:checked {
    background-color: #1db954;
    border-color: #1db954;
    color: #000000;
}

QPushButton#PrimaryBtn {
    background-color: #1db954;
    border: none;
    border-radius: 15px;
    color: #000000;
    font-weight: 700;
}

QPushButton#PrimaryBtn:hover {
    background-color: #1ed760;
}

QPushButton#PillBtn {
    background-color: #242424;
    border: 1px solid #343434;
    border-radius: 12px;
    padding: 4px 10px;
    font-size: 13px;
    color: #e5e5e5;
}

QPushButton#PillBtn:checked {
    background-color: #ffffff;
    border-color: #ffffff;
    color: #000000;
}

QPushButton#BlackoutBtn {
    background-color: #2a1215;
    border: 1.5px solid #e91429;
    color: #ff8a95;
    font-weight: 800;
    font-size: 13px;
    letter-spacing: 0.9px;
    padding: 6px 16px;
    border-radius: 15px;
}

QPushButton#BlackoutBtn:hover {
    background-color: #40161c;
    color: #ffffff;
}

QPushButton#BlackoutBtn:checked {
    background-color: #e91429;
    border-color: #ff8a95;
    color: #ffffff;
}

QPushButton#OverrideBtn {
    background-color: #242424;
    border: 1px solid #363636;
    border-radius: 10px;
    padding: 2px 4px;
    font-size: 12px;
    font-weight: 700;
    color: #b3b3b3;
}

QPushButton#OverrideBtn:checked {
    background-color: #f59e0b;
    border-color: #f59e0b;
    color: #000000;
}

/* Hoverable Info Badge for Sliders */
QLabel#InfoBadge {
    background-color: #262626;
    border: 1px solid #3a3a3a;
    border-radius: 7px;
    color: #b3b3b3;
    font-size: 12px;
    font-weight: 700;
}

QLabel#InfoBadge:hover {
    background-color: #1db954;
    border-color: #1db954;
    color: #000000;
}

/* Inputs */
QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox, QPlainTextEdit {
    background-color: #242424;
    border: 1px solid #333333;
    border-radius: 6px;
    padding: 5px 9px;
    color: #ffffff;
    selection-background-color: #1db954;
    selection-color: #000000;
}

QLineEdit:focus, QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus, QPlainTextEdit:focus {
    border-color: #1db954;
}

QComboBox::drop-down {
    border: none;
    width: 18px;
}

QComboBox QAbstractItemView {
    background-color: #242424;
    border: 1px solid #3f3f3f;
    border-radius: 6px;
    padding: 4px;
    outline: none;
    selection-background-color: #1db954;
    selection-color: #000000;
    color: #ffffff;
}

QComboBox QAbstractItemView::item {
    min-height: 26px;
    padding: 4px 10px;
    border-radius: 4px;
}

/* Context Menus */
QMenu {
    background-color: #1f1f1f;
    border: 1px solid #3d3d3d;
    border-radius: 8px;
    padding: 6px;
    color: #ffffff;
}

QMenu::item {
    padding: 6px 18px 6px 10px;
    border-radius: 5px;
    color: #e5e5e5;
}

QMenu::item:selected {
    background-color: #1db954;
    color: #000000;
}

QMenu::item:disabled {
    color: #6a6a6a;
}

QMenu::separator {
    height: 1px;
    background: #303030;
    margin: 5px 6px;
}

/* Sliders (Spotify clean track + crisp thumb) */
QSlider::groove:horizontal {
    height: 4px;
    background: #3e3e3e;
    border-radius: 2px;
}

QSlider::sub-page:horizontal {
    background: #1db954;
    border-radius: 2px;
}

QSlider::handle:horizontal {
    background: #ffffff;
    border: none;
    width: 12px;
    margin: -4px 0;
    border-radius: 6px;
}

QSlider::handle:horizontal:hover {
    background: #1ed760;
}

QSlider::groove:vertical {
    width: 6px;
    background: #282828;
    border: none;
    border-radius: 3px;
}

QSlider::add-page:vertical {
    background: #1db954;
    border-radius: 3px;
}

QSlider::handle:vertical {
    background: #ffffff;
    border: none;
    height: 14px;
    margin: 0 -6px;
    border-radius: 7px;
}

QSlider::handle:vertical:hover {
    background: #1ed760;
}

/* Tables */
QTableWidget {
    background-color: #181818;
    alternate-background-color: #1e1e1e;
    border: 1px solid #262626;
    border-radius: 8px;
    gridline-color: #262626;
    selection-background-color: rgba(29, 185, 84, 0.22);
    selection-color: #ffffff;
}

QHeaderView::section {
    background-color: #121212;
    color: #b3b3b3;
    border: none;
    border-bottom: 1px solid #282828;
    padding: 7px 8px;
    font-weight: 700;
    font-size: 13px;
}

/* Scroll Areas & Minimal Scrollbars */
QScrollArea {
    border: none;
    background-color: transparent;
}

QScrollBar:vertical {
    background: transparent;
    width: 8px;
}

QScrollBar::handle:vertical {
    background: #3a3a3a;
    border-radius: 4px;
    min-height: 28px;
}

QScrollBar::handle:vertical:hover {
    background: #555555;
}

QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {
    height: 0;
}

QScrollBar:horizontal {
    background: transparent;
    height: 8px;
}

QScrollBar::handle:horizontal {
    background: #3a3a3a;
    border-radius: 4px;
    min-width: 28px;
}

QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {
    width: 0;
}

QProgressBar {
    background-color: #282828;
    border: none;
    border-radius: 4px;
    height: 8px;
    text-align: center;
    font-size: 11px;
    color: transparent;
}

QProgressBar::chunk {
    background-color: #1db954;
    border-radius: 4px;
}

QCheckBox {
    color: #e5e5e5;
    spacing: 6px;
}

QCheckBox::indicator {
    width: 15px;
    height: 15px;
    border-radius: 4px;
    border: 1px solid #535353;
    background-color: #181818;
}

QCheckBox::indicator:checked {
    background-color: #1db954;
    border-color: #1db954;
}

QStatusBar {
    background-color: #0a0a0a;
    border-top: 1px solid #1e1e1e;
    color: #b3b3b3;
    font-size: 13px;
}

QFrame#Section { background: #181818; border: 1px solid #282828; border-radius: 8px; }
QFrame#DeskBank { background-color: #181818; border: 1px solid #262626; border-radius: 8px; }
QScrollArea#SlideGrid { background: #121212; border: 1px solid #242424; border-radius: 8px; }
QWidget#SlideGridBody { background: #121212; }
QLabel#PreviewFrame { background: #181818; border: 1px solid #282828; border-radius: 8px; color: #727272; }
"""

_GLASS_RULES = """
QWidget { background-color: transparent; }
QDialog { background-color: #17162a; }
QMainWindow { background: transparent; }
QStatusBar { background: transparent; border: none; color: #d8d8e8; }
QToolTip, QMenu, QComboBox QAbstractItemView, QComboBoxPrivateContainer {
    background-color: #201f38; border: 1px solid rgba(255,255,255,60);
}

QFrame#ConsoleBar, QFrame#InspectorCard, QFrame#SidePanel, QFrame#Section, QFrame#DeskBank, QGroupBox {
    background: qlineargradient(x1:0, y1:0, x2:0.4, y2:1, stop:0 rgba(255,255,255,41), stop:1 rgba(255,255,255,13));
    border: 1px solid rgba(255,255,255,50); border-top-color: rgba(255,255,255,95); border-radius: 22px;
}
QFrame#ConsoleBar { border-radius: 31px; }
QFrame#Section { border-radius: 18px; }
QFrame#InspectorCard { border-radius: 18px; }
QGroupBox::title { background-color: transparent; color: #e5e5f0; }
QScrollArea#SlideGrid { background: rgba(0,0,0,45); border: 1px solid rgba(255,255,255,40); border-radius: 18px; }
QWidget#SlideGridBody { background: transparent; }
QLabel#PreviewFrame {
    background: rgba(255,255,255,18); border: 1px solid rgba(255,255,255,48); border-radius: 16px; color: #c8c8d8;
}

QPushButton {
    background-color: rgba(255,255,255,28); border: 1px solid rgba(255,255,255,55); border-radius: 13px;
}
QPushButton:hover { background-color: rgba(255,255,255,48); border-color: rgba(255,255,255,90); }
QPushButton:pressed { background-color: rgba(255,255,255,18); }
QPushButton:disabled { color: #8a8aa0; background-color: rgba(255,255,255,10); border-color: rgba(255,255,255,25); }
QPushButton:checked { background-color: rgba(255,255,255,235); border-color: #ffffff; color: #0b0b16; }
QPushButton#PrimaryBtn { background-color: rgba(255,255,255,235); color: #0b0b16; border-radius: 13px; }
QPushButton#PrimaryBtn:hover { background-color: #ffffff; }
QPushButton#PillBtn { background-color: rgba(255,255,255,28); border: 1px solid rgba(255,255,255,55); }
QPushButton#PillBtn:checked { background-color: #ffffff; color: #0b0b16; }
QPushButton#BlackoutBtn { background-color: rgba(190,18,60,215); border: 1.5px solid #ff9aaa; color: #ffffff; }
QPushButton#BlackoutBtn:hover { background-color: rgba(225,29,72,235); }
QPushButton#BlackoutBtn:checked { background-color: #ff1f3d; border: 3px solid #ffffff; color: #ffffff; }
QFrame#ConsoleBar QPushButton { border-radius: 20px; padding: 0 16px; }
QFrame#ConsoleBar QPushButton#BlackoutBtn { border-radius: 22px; padding: 0 22px; }
QFrame#ConsoleBar QLabel#StatusPill { border-radius: 18px; min-height: 28px; }
QFrame#ConsoleBar QLabel#FpsBadge { background: transparent; border: none; }
QFrame#InspectorCard QPushButton { border-radius: 13px; min-height: 20px; }
QPushButton#OverrideBtn, QFrame#InspectorCard QPushButton#OverrideBtn {
    background-color: rgba(255,255,255,30); border: 1px solid rgba(255,255,255,55); color: #ffffff;
    border-radius: 14px; min-height: 28px; padding: 0;
}
QPushButton#OverrideBtn:checked, QFrame#InspectorCard QPushButton#OverrideBtn:checked { background-color: #fbbf24; border-color: #fbbf24; color: #1c1003; }

QLabel#StatusPill { background-color: rgba(255,255,255,24); border-color: rgba(255,255,255,55); color: #e5e5f0; }
QLabel#StatusPill[state="ok"] { background-color: rgba(255,255,255,60); border-color: #4ade80; color: #ffffff; }
QLabel#StatusPill[state="warn"] { background-color: rgba(120,53,15,130); border-color: #fbbf24; color: #fde68a; }
QLabel#StatusPill[state="error"] { background-color: rgba(190,18,60,110); border-color: #ff6b7a; color: #ffd5da; }
QLabel#FpsBadge { background-color: rgba(255,255,255,18); border-color: rgba(255,255,255,40); color: #e5e5f0; }

QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox, QPlainTextEdit {
    background-color: rgba(0,0,0,80); border: 1px solid rgba(255,255,255,55); border-radius: 10px;
}
QTableWidget {
    background-color: rgba(0,0,0,60); alternate-background-color: rgba(255,255,255,14);
    border: 1px solid rgba(255,255,255,40); gridline-color: rgba(255,255,255,30); border-radius: 16px;
}
QHeaderView::section { background-color: rgba(255,255,255,22); color: #e5e5f0; }
QSlider::groove:horizontal { background: rgba(255,255,255,60); }
QSlider::sub-page:horizontal { background: rgba(255,255,255,225); }
QSlider::groove:vertical { width: 12px; border-radius: 6px; background: rgba(0,0,0,100); }
QSlider::add-page:vertical { border-radius: 6px; background: rgba(255,255,255,230); }
QSlider::handle:vertical { height: 12px; margin: 0; border-radius: 6px; background: #ffffff; }
QSlider[held="true"]::add-page:vertical, QSlider[held="true"]::handle:vertical { background: #fbbf24; }
QSlider::groove:horizontal { height: 8px; border-radius: 4px; }
QSlider::sub-page:horizontal { border-radius: 4px; }
QSlider::handle:horizontal { width: 16px; margin: -4px 0; border-radius: 8px; }
QProgressBar { background-color: rgba(255,255,255,40); }
QScrollBar::handle:vertical, QScrollBar::handle:horizontal { background: rgba(255,255,255,70); }
"""

GLASS_QSS = whiten(DARK_CONSOLE_QSS + _GLASS_RULES)
