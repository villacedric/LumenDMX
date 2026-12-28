"""Simple Desk tab: QLC+-style manual override vertical fader bank + blackout."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSlider,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from ..engine import EngineSnapshot
from ..models import CHANNEL_COLORS, Fixture


CHANNELS_PER_PAGE = 16


class _FaderStrip(QWidget):
    """Single DMX channel vertical fader with live readout and manual override lock."""

    overrideChanged = Signal(int, object)  # (ch_1_idx, int | None)

    def __init__(self, slot_idx: int, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._slot_idx = slot_idx
        self._ch: int = slot_idx + 1
        self._overridden = False

        layout = QVBoxLayout(self)
        layout.setContentsMargins(4, 6, 4, 6)
        layout.setSpacing(5)
        layout.setAlignment(Qt.AlignmentFlag.AlignHCenter)

        self._ch_lbl = QLabel(f"{self._ch:03d}")
        self._ch_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._ch_lbl.setStyleSheet("font-family: 'JetBrains Mono', monospace; font-weight: 700; color: #cbd5e1;")

        self._role_lbl = QLabel("—")
        self._role_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._role_lbl.setFixedHeight(16)
        self._role_lbl.setStyleSheet("font-size: 12px; font-weight: 700; color: #64748b;")

        self._val_lbl = QLabel("0")
        self._val_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._val_lbl.setStyleSheet("font-family: 'JetBrains Mono', monospace; color: #7dd3fc; font-size: 13px;")

        self._slider = QSlider(Qt.Orientation.Vertical)
        self._slider.setRange(0, 255)
        self._slider.setMinimumHeight(200)
        # actionTriggered covers drag, track click, scroll and arrow keys, but not live-value updates.
        self._slider.actionTriggered.connect(lambda _: self._on_user_drag(self._slider.sliderPosition()))
        self._slider.valueChanged.connect(self._on_value_changed)

        self._ovr_btn = QPushButton("OVR")
        self._ovr_btn.setObjectName("OverrideBtn")
        self._ovr_btn.setCheckable(True)
        self._ovr_btn.setFixedWidth(44)
        self._ovr_btn.setToolTip("Toggle manual override lock for this DMX channel")
        self._ovr_btn.toggled.connect(self._on_override_toggled)

        layout.addWidget(self._ch_lbl)
        layout.addWidget(self._role_lbl)
        layout.addWidget(self._val_lbl)
        layout.addWidget(self._slider, stretch=1, alignment=Qt.AlignmentFlag.AlignHCenter)
        layout.addWidget(self._ovr_btn, alignment=Qt.AlignmentFlag.AlignHCenter)

    def _show_held(self) -> None:
        if bool(self._slider.property("held")) != self._overridden:
            self._slider.setProperty("held", self._overridden)
            self._slider.style().unpolish(self._slider)
            self._slider.style().polish(self._slider)

    def configure(self, ch: int, role: str, tip: str, overridden: bool, override_val: int) -> None:
        self._ch = ch
        self._ch_lbl.setText(f"{ch:03d}")
        self._role_lbl.setText(role if role else "—")
        col = CHANNEL_COLORS.get(role, "#64748b")
        self._role_lbl.setStyleSheet(f"font-size: 12px; font-weight: 700; color: {col};")
        self.setToolTip(tip)

        self._overridden = overridden
        self._ovr_btn.blockSignals(True)
        self._ovr_btn.setChecked(overridden)
        self._ovr_btn.blockSignals(False)
        self._show_held()

        if overridden:
            self._slider.blockSignals(True)
            self._slider.setValue(override_val)
            self._val_lbl.setText(str(override_val))
            self._slider.blockSignals(False)

    def update_live_value(self, val: int) -> None:
        if self._overridden or self._slider.isSliderDown():
            return
        self._slider.blockSignals(True)
        self._slider.setValue(val)
        self._val_lbl.setText(str(val))
        self._slider.blockSignals(False)

    def _on_user_drag(self, val: int) -> None:
        # Moving any fader immediately engages manual override lock like QLC+ Simple Desk.
        if not self._overridden:
            self._overridden = True
            self._ovr_btn.blockSignals(True)
            self._ovr_btn.setChecked(True)
            self._ovr_btn.blockSignals(False)
            self._show_held()
        self._val_lbl.setText(str(val))
        self.overrideChanged.emit(self._ch, val)

    def _on_value_changed(self, val: int) -> None:
        self._val_lbl.setText(str(val))
        if self._overridden:
            self.overrideChanged.emit(self._ch, val)

    def _on_override_toggled(self, checked: bool) -> None:
        self._overridden = checked
        self._show_held()
        if checked:
            self.overrideChanged.emit(self._ch, self._slider.value())
        else:
            self.overrideChanged.emit(self._ch, None)


class SimpleDeskTab(QWidget):
    """QLC+-inspired Simple Desk for direct manual channel inspection and override."""

    overrideChanged = Signal(int, object)  # (ch_1_idx, int | None)
    clearOverridesRequested = Signal()
    blackoutToggled = Signal(bool)

    def __init__(
        self,
        fixtures: list[Fixture],
        overrides: dict[str, int] | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._fixtures: list[Fixture] = list(fixtures)
        self._overrides: dict[str, int] = dict(overrides or {})
        self._page: int = 0  # 0..31 (16 ch per page)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(10)

        # Toolbar
        bar = QHBoxLayout()
        bar.setSpacing(8)
        btn_prev = QPushButton("◀ Prev 16")
        btn_prev.clicked.connect(lambda: self._set_page(self._page - 1))
        self._spin_page = QSpinBox()
        self._spin_page.setRange(1, 32)
        self._spin_page.setPrefix("Page ")
        self._spin_page.valueChanged.connect(lambda p: self._set_page(p - 1))
        btn_next = QPushButton("Next 16 ▶")
        btn_next.clicked.connect(lambda: self._set_page(self._page + 1))

        self._range_lbl = QLabel("Channels 001 – 016")
        self._range_lbl.setStyleSheet("font-weight: 600; color: #7dd3fc;")

        self._ovr_count_lbl = QLabel("Overrides: 0")
        self._ovr_count_lbl.setStyleSheet("color: #f59e0b; font-weight: 600;")

        btn_reset = QPushButton("Reset All Overrides")
        btn_reset.clicked.connect(self._clear_all)

        self._btn_blackout = QPushButton("BLACKOUT")
        self._btn_blackout.setObjectName("BlackoutBtn")
        self._btn_blackout.setCheckable(True)
        self._btn_blackout.toggled.connect(self.blackoutToggled.emit)

        bar.addWidget(btn_prev)
        bar.addWidget(self._spin_page)
        bar.addWidget(btn_next)
        bar.addSpacing(8)
        bar.addWidget(self._range_lbl)
        bar.addStretch(1)
        bar.addWidget(self._ovr_count_lbl)
        bar.addWidget(btn_reset)
        bar.addWidget(self._btn_blackout)
        self._btn_blackout.setVisible(False)  # the control bar has Blackout
        layout.addLayout(bar)

        # Fader Bank Card
        bank_frame = QFrame()
        bank_frame.setObjectName("DeskBank")
        bank_lay = QHBoxLayout(bank_frame)
        bank_lay.setContentsMargins(8, 10, 8, 10)
        bank_lay.setSpacing(4)

        self._strips: list[_FaderStrip] = []
        for i in range(CHANNELS_PER_PAGE):
            strip = _FaderStrip(i)
            strip.overrideChanged.connect(self._on_strip_override)
            self._strips.append(strip)
            bank_lay.addWidget(strip, stretch=1)
        layout.addWidget(bank_frame, stretch=1)

        hint = QLabel(
            "Moving any fader locks its channel in manual override (amber OVR badge), "
            "taking precedence over the video analyzer. Click OVR again or 'Reset All Overrides' "
            "to hand control back to the video engine."
        )
        hint.setWordWrap(True)
        hint.setStyleSheet("color: #a0a0ae; font-size: 13px;")
        layout.addWidget(hint)

        self._refresh_bank()

    def _channel_meta(self, ch: int) -> tuple[str, str]:
        for fx in self._fixtures:
            if fx.universe == 1 and fx.address <= ch <= fx.end_address:
                off = ch - fx.address
                code = fx.channel_label(off)
                return code, f"Ch {ch:03d} — {fx.name} ({code})"
        return "", f"Ch {ch:03d} — Unpatched"

    def _set_page(self, page: int) -> None:
        self._page = max(0, min(31, page))
        self._spin_page.blockSignals(True)
        self._spin_page.setValue(self._page + 1)
        self._spin_page.blockSignals(False)
        self._refresh_bank()

    def _refresh_bank(self) -> None:
        start = self._page * CHANNELS_PER_PAGE + 1
        end = start + CHANNELS_PER_PAGE - 1
        self._range_lbl.setText(f"Channels {start:03d} – {end:03d}")
        for i, strip in enumerate(self._strips):
            ch = start + i
            role, tip = self._channel_meta(ch)
            key = str(ch)
            ov = key in self._overrides
            ov_val = self._overrides.get(key, 0)
            strip.configure(ch, role, tip, ov, ov_val)
        self._ovr_count_lbl.setText(f"Overrides: {len(self._overrides)}")

    def _on_strip_override(self, ch: int, val: object) -> None:
        key = str(ch)
        if val is None:
            self._overrides.pop(key, None)
        else:
            self._overrides[key] = int(val)
        self._ovr_count_lbl.setText(f"Overrides: {len(self._overrides)}")
        self.overrideChanged.emit(ch, val)

    def _clear_all(self) -> None:
        self._overrides.clear()
        self._refresh_bank()
        self.clearOverridesRequested.emit()

    def set_fixtures(self, fixtures: list[Fixture]) -> None:
        self._fixtures = list(fixtures)
        self._refresh_bank()

    def apply_overrides(self, overrides: dict[str, int]) -> None:
        self._overrides = dict(overrides)
        self._refresh_bank()

    def current_overrides(self) -> dict[str, int]:
        return dict(self._overrides)

    def sync_blackout(self, active: bool) -> None:
        self._btn_blackout.blockSignals(True)
        self._btn_blackout.setChecked(active)
        self._btn_blackout.blockSignals(False)

    def update_snapshot(self, snap: EngineSnapshot) -> None:
        start = self._page * CHANNELS_PER_PAGE
        for i, strip in enumerate(self._strips):
            idx = start + i
            if 0 <= idx < len(snap.dmx_frame):
                strip.update_live_value(snap.dmx_frame[idx])
