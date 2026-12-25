"""Minimalist Spotify-inspired dark desktop stylesheet for LumenDMX."""

DARK_CONSOLE_QSS = """
QWidget {
    background-color: #121212;
    color: #ffffff;
    font-family: "Inter", "SF Pro Text", -apple-system, "Segoe UI", "Ubuntu", sans-serif;
    font-size: 12px;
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
    font-size: 11px;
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
    font-size: 10px;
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
    font-size: 11px;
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
    font-size: 11px;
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
    font-size: 11px;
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
    font-size: 11px;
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
    font-size: 11px;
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
    font-size: 10px;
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
    font-size: 10px;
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

QComboBox#PanelSelector {
    background-color: #1f1f1f;
    border: 1px solid #383838;
    border-radius: 8px;
    padding: 7px 12px;
    font-size: 12px;
    font-weight: 700;
    color: #ffffff;
}

QComboBox#PanelSelector:hover {
    border-color: #555555;
    background-color: #262626;
}

QComboBox#PanelSelector:focus {
    border-color: #1db954;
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
    font-size: 11px;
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
    font-size: 9px;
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
    font-size: 11px;
}
"""
