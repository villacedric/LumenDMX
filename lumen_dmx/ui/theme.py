"""Dark QLC+-inspired lighting-console Qt stylesheet."""

DARK_CONSOLE_QSS = """
QWidget {
    background-color: #14171d;
    color: #e2e8f0;
    font-family: "Inter", "Segoe UI", "Ubuntu", sans-serif;
    font-size: 12px;
}

QMainWindow, QDialog {
    background-color: #111318;
}

/* Top Console Bar */
QFrame#ConsoleBar {
    background-color: #181c24;
    border-bottom: 1px solid #2b3140;
}

QLabel#AppBrand {
    font-size: 16px;
    font-weight: 700;
    color: #38bdf8;
    letter-spacing: 0.6px;
}

QLabel#BrandSub {
    font-size: 10px;
    color: #94a3b8;
    letter-spacing: 1px;
    text-transform: uppercase;
}

QLabel#StatusPill {
    background-color: #1f2430;
    border: 1px solid #333b4d;
    border-radius: 10px;
    padding: 3px 10px;
    font-size: 11px;
    font-weight: 600;
    color: #cbd5e1;
}

QLabel#StatusPill[state="ok"] {
    background-color: #0e2c22;
    border-color: #1e7a57;
    color: #4ade80;
}

QLabel#StatusPill[state="error"] {
    background-color: #351419;
    border-color: #b91c1c;
    color: #fca5a5;
}

QLabel#FpsBadge {
    background-color: #1e222b;
    border: 1px solid #2f3645;
    border-radius: 4px;
    padding: 3px 8px;
    font-family: "JetBrains Mono", "Consolas", monospace;
    font-size: 11px;
    color: #7dd3fc;
}

/* Error / Info Banner */
QFrame#ErrorBanner {
    background-color: #35161b;
    border: 1px solid #991b1b;
    border-radius: 5px;
}

QFrame#ErrorBanner QLabel {
    background-color: transparent;
    color: #fecaca;
}

QFrame#WarnBanner {
    background-color: #312512;
    border: 1px solid #b45309;
    border-radius: 5px;
}

QFrame#WarnBanner QLabel {
    background-color: transparent;
    color: #fde68a;
}

/* Tabs */
QTabWidget::pane {
    border: 1px solid #262c38;
    background-color: #14171d;
    top: -1px;
}

QTabBar::tab {
    background-color: #1a1e26;
    color: #94a3b8;
    border: 1px solid #262c38;
    border-bottom: none;
    padding: 8px 16px;
    margin-right: 2px;
    border-top-left-radius: 4px;
    border-top-right-radius: 4px;
    font-weight: 600;
}

QTabBar::tab:hover {
    color: #e2e8f0;
    background-color: #202530;
}

QTabBar::tab:selected {
    background-color: #14171d;
    color: #38bdf8;
    border-top: 2px solid #38bdf8;
}

/* Group Boxes / Inspector Cards */
QGroupBox {
    background-color: #181c23;
    border: 1px solid #282e3b;
    border-radius: 6px;
    margin-top: 10px;
    padding: 10px 8px 8px 8px;
    font-weight: 600;
    color: #cbd5e1;
}

QGroupBox::title {
    subcontrol-origin: margin;
    subcontrol-position: top left;
    left: 10px;
    padding: 0 5px;
    color: #7dd3fc;
    background-color: #181c23;
}

/* Buttons */
QPushButton {
    background-color: #232834;
    border: 1px solid #363e50;
    border-radius: 4px;
    padding: 5px 12px;
    color: #e2e8f0;
    font-weight: 500;
}

QPushButton:hover {
    background-color: #2c3342;
    border-color: #4b566f;
}

QPushButton:pressed {
    background-color: #1c202a;
}

QPushButton:disabled {
    color: #64748b;
    background-color: #1a1d24;
    border-color: #252a35;
}

QPushButton:checked {
    background-color: #133b52;
    border-color: #38bdf8;
    color: #e0f2fe;
}

QPushButton#PrimaryBtn {
    background-color: #0284c7;
    border-color: #38bdf8;
    color: #ffffff;
    font-weight: 600;
}

QPushButton#PrimaryBtn:hover {
    background-color: #0369a1;
}

QPushButton#BlackoutBtn {
    background-color: #3f1419;
    border: 2px solid #b91c1c;
    color: #fca5a5;
    font-weight: 800;
    font-size: 12px;
    letter-spacing: 1px;
    padding: 6px 18px;
    border-radius: 5px;
}

QPushButton#BlackoutBtn:hover {
    background-color: #5c1921;
    border-color: #ef4444;
    color: #ffffff;
}

QPushButton#BlackoutBtn:checked {
    background-color: #dc2626;
    border-color: #fca5a5;
    color: #ffffff;
}

QPushButton#OverrideBtn {
    background-color: #1e232e;
    border: 1px solid #353d4e;
    border-radius: 3px;
    padding: 2px 4px;
    font-size: 10px;
    font-weight: 700;
    color: #94a3b8;
}

QPushButton#OverrideBtn:checked {
    background-color: #92400e;
    border-color: #f59e0b;
    color: #fef3c7;
}

/* Inputs */
QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox {
    background-color: #11141a;
    border: 1px solid #2e3545;
    border-radius: 4px;
    padding: 4px 8px;
    color: #e2e8f0;
    selection-background-color: #0284c7;
}

QLineEdit:focus, QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus {
    border-color: #38bdf8;
}

QComboBox::drop-down {
    border: none;
    width: 18px;
}

QComboBox QAbstractItemView {
    background-color: #181c24;
    border: 1px solid #363e50;
    selection-background-color: #0c4a6e;
    color: #e2e8f0;
}

/* Sliders */
QSlider::groove:horizontal {
    height: 5px;
    background: #252b38;
    border-radius: 2px;
}

QSlider::sub-page:horizontal {
    background: #38bdf8;
    border-radius: 2px;
}

QSlider::handle:horizontal {
    background: #e2e8f0;
    border: 1px solid #0284c7;
    width: 13px;
    margin: -5px 0;
    border-radius: 6px;
}

QSlider::handle:horizontal:hover {
    background: #ffffff;
}

QSlider::groove:vertical {
    width: 8px;
    background: #0f1217;
    border: 1px solid #2a3140;
    border-radius: 4px;
}

QSlider::add-page:vertical {
    background: #38bdf8;
    border-radius: 3px;
}

QSlider::handle:vertical {
    background: #cbd5e1;
    border: 1px solid #475569;
    height: 14px;
    margin: 0 -7px;
    border-radius: 3px;
}

QSlider::handle:vertical:hover {
    background: #ffffff;
    border-color: #38bdf8;
}

/* Tables */
QTableWidget {
    background-color: #11141a;
    alternate-background-color: #161a22;
    border: 1px solid #282e3b;
    gridline-color: #232834;
    selection-background-color: #133b52;
    selection-color: #f8fafc;
}

QHeaderView::section {
    background-color: #1c212b;
    color: #94a3b8;
    border: none;
    border-right: 1px solid #282e3b;
    border-bottom: 1px solid #282e3b;
    padding: 5px 6px;
    font-weight: 600;
}

/* Scroll Areas */
QScrollArea {
    border: none;
    background-color: transparent;
}

QScrollBar:vertical {
    background: #13161c;
    width: 9px;
}

QScrollBar::handle:vertical {
    background: #2f3646;
    border-radius: 4px;
    min-height: 24px;
}

QScrollBar::handle:vertical:hover {
    background: #475569;
}

QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {
    height: 0;
}

QScrollBar:horizontal {
    background: #13161c;
    height: 9px;
}

QScrollBar::handle:horizontal {
    background: #2f3646;
    border-radius: 4px;
    min-width: 24px;
}

QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {
    width: 0;
}

QProgressBar {
    background-color: #101319;
    border: 1px solid #2a3040;
    border-radius: 3px;
    height: 10px;
    text-align: center;
    font-size: 9px;
    color: transparent;
}

QProgressBar::chunk {
    background-color: #38bdf8;
    border-radius: 2px;
}

QCheckBox::indicator {
    width: 14px;
    height: 14px;
    border-radius: 3px;
    border: 1px solid #475569;
    background-color: #11141a;
}

QCheckBox::indicator:checked {
    background-color: #0284c7;
    border-color: #38bdf8;
}

QStatusBar {
    background-color: #181c24;
    border-top: 1px solid #262c38;
    color: #94a3b8;
    font-size: 11px;
}
"""
