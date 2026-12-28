"""Bottom control bar shown on every screen: transport, master dimmer, status, blackout."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QSlider

from .theme import is_glass


class ControlBar(QFrame):
    """Live show controls that stay in the same place in every mode."""

    prevRequested = Signal()
    nextRequested = Signal()
    playToggled = Signal()
    grandMasterChanged = Signal(float)  # 0..1 brightness ceiling for all fixtures

    def __init__(self, grand_master: float = 1.0, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("ConsoleBar")
        row = QHBoxLayout(self)
        row.setContentsMargins(10, 8, 10, 8)
        row.setSpacing(6)

        self.btn_prev = QPushButton("◀ Prev")
        self.btn_play = QPushButton("Pause")
        self.btn_play.setObjectName("PrimaryBtn")
        self.btn_play.setMinimumWidth(64)
        self.btn_next = QPushButton("Next ▶")
        for button, signal in (
            (self.btn_prev, self.prevRequested),
            (self.btn_play, self.playToggled),
            (self.btn_next, self.nextRequested),
        ):
            button.setMinimumHeight(40)
            button.clicked.connect(signal.emit)
            row.addWidget(button)

        row.addSpacing(10)
        row.addWidget(QLabel("Master"))
        self.sl_grand = QSlider(Qt.Orientation.Horizontal)
        self.sl_grand.setRange(0, 100)
        self.sl_grand.setMinimumWidth(70)
        self.sl_grand.setAccessibleName("Master dimmer")
        self.sl_grand.setToolTip("Brightness ceiling for all fixtures, on every slide and video.")
        self.lbl_grand = QLabel()
        self.lbl_grand.setMinimumWidth(44)
        self.sl_grand.valueChanged.connect(self._on_grand)
        row.addWidget(self.sl_grand, stretch=1)
        row.addWidget(self.lbl_grand)
        self.set_grand_master(grand_master)

        self.status_pill = QLabel("--")
        self.status_pill.setObjectName("StatusPill")
        self.status_pill.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.status_pill.setMinimumWidth(160)
        self.lbl_fps = QLabel("Output -- Hz")
        self.lbl_fps.setObjectName("FpsBadge")
        self.lbl_fps.setMinimumWidth(100)
        self.lbl_fps.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.btn_override = QPushButton("Manual Override")
        self.btn_override.setCheckable(True)
        self.btn_override.setMinimumHeight(40)
        self.btn_override.setToolTip("Open channel faders without leaving this screen (M)")
        self.btn_blackout = QPushButton("BLACKOUT")
        self.btn_blackout.setObjectName("BlackoutBtn")
        self.btn_blackout.setCheckable(True)
        self.btn_blackout.setMinimumSize(110, 44)
        self.btn_blackout.setToolTip("Instant global DMX zero override (Ctrl+B / Cmd+B)")
        row.addWidget(self.status_pill)
        row.addWidget(self.lbl_fps)
        row.addWidget(self.btn_override)
        row.addWidget(self.btn_blackout)

    def _on_grand(self, percent: int) -> None:
        self.lbl_grand.setText(f"{percent}%")
        self.grandMasterChanged.emit(percent / 100.0)

    def set_grand_master(self, level: float) -> None:
        self.sl_grand.blockSignals(True)
        self.sl_grand.setValue(int(round(level * 100)))
        self.sl_grand.blockSignals(False)
        self.lbl_grand.setText(f"{self.sl_grand.value()}%")

    def set_override_count(self, count: int) -> None:
        # The count stays visible so a forgotten override is easy to spot.
        self.btn_override.setText(f"Manual Override ({count})" if count else "Manual Override")
        held = "color: #fbbf24; border: 1px solid #f59e0b;"
        if is_glass():
            held = "background: #f0b429; color: #1c1003; border: 1px solid #fde68a;"
        self.btn_override.setStyleSheet(held if count else "")
