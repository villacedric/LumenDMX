"""Quick-access manual faders, usable in the middle of a show."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QScrollArea, QSpinBox, QVBoxLayout, QWidget

from ..models import Fixture
from .simple_desk_tab import CHANNELS_PER_PAGE, _FaderStrip
from .theme import is_glass


class OverridePanel(QFrame):
    """Patched channels grouped by fixture, or all 512 channels in pages of 16."""

    overrideChanged = Signal(int, object)  # (ch_1_idx, int | None)
    releaseAllRequested = Signal()

    def __init__(self, fixtures: list[Fixture], overrides: dict[str, int], parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("InspectorCard")
        self.setFixedHeight(270)
        self._fixtures = list(fixtures)
        self._overrides = dict(overrides)
        self.strips: dict[int, _FaderStrip] = {}

        lay = QVBoxLayout(self)
        head = QHBoxLayout()
        title = QLabel("Manual Override")
        title.setToolTip("Move a fader to take over that channel")
        head.addWidget(title)
        head.addStretch(1)

        self._pager = QWidget()
        pager = QHBoxLayout(self._pager)
        pager.setContentsMargins(0, 0, 12, 0)
        self.btn_prev_page = QPushButton("◀ Prev")
        self.spin_page = QSpinBox()
        self.spin_page.setRange(1, 512 // CHANNELS_PER_PAGE)
        self.spin_page.setPrefix("Page ")
        self.spin_page.setKeyboardTracking(False)
        self.btn_next_page = QPushButton("Next ▶")
        self.btn_prev_page.setToolTip("Previous 16 channels")
        self.btn_next_page.setToolTip("Next 16 channels")
        self.lbl_range = QLabel()
        self.lbl_range.setMinimumWidth(140)
        self.btn_prev_page.clicked.connect(self.spin_page.stepDown)
        self.btn_next_page.clicked.connect(self.spin_page.stepUp)
        self.spin_page.valueChanged.connect(self._on_page)
        for widget in (self.btn_prev_page, self.spin_page, self.btn_next_page, self.lbl_range):
            pager.addWidget(widget)
        self._pager.setVisible(False)
        head.addWidget(self._pager)

        self.btn_all = QPushButton("Show All Channels")
        self.btn_all.setCheckable(True)
        self.btn_all.toggled.connect(self._on_show_all)
        head.addWidget(self.btn_all)
        release = QPushButton("Release All")
        release.clicked.connect(self.releaseAllRequested.emit)
        head.addWidget(release)
        lay.addLayout(head)

        self._scroll = QScrollArea()
        self._scroll.setWidgetResizable(True)
        self._scroll.setFrameShape(QFrame.Shape.NoFrame)
        lay.addWidget(self._scroll)
        self._rebuild()

    def _patch(self) -> dict[int, tuple[str, str]]:
        """Channel -> (fixture name, role) for universe 1, the one Simple Desk drives."""
        patch: dict[int, tuple[str, str]] = {}
        for fx in self._fixtures:
            if fx.universe != 1:
                continue
            for offset, code in enumerate(fx.channels):
                patch.setdefault(fx.address + offset, (fx.name, code))
        return patch

    def _groups(self) -> list[tuple[str, list[int]]]:
        if self.btn_all.isChecked():
            first = (self.spin_page.value() - 1) * CHANNELS_PER_PAGE + 1
            return [("", list(range(first, first + CHANNELS_PER_PAGE)))]
        groups: dict[str, list[int]] = {}
        for ch, (name, _) in self._patch().items():
            if 1 <= ch <= 512:
                groups.setdefault(name, []).append(ch)
        return list(groups.items())

    def _rebuild(self) -> None:
        self.strips = {}
        body = QWidget()
        row = QHBoxLayout(body)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(16)
        for index, (name, channels) in enumerate(self._groups()):
            if index and is_glass():
                row.addStretch(1)  # spread fixtures across the panel
            group = QVBoxLayout()
            title = QLabel(name)
            title.setAlignment(Qt.AlignmentFlag.AlignCenter)
            group.addWidget(title)
            faders = QHBoxLayout()
            faders.setSpacing(0)
            for ch in channels:
                strip = _FaderStrip(ch - 1)
                strip._slider.setMinimumHeight(60)
                strip.setFixedWidth(56)
                strip.overrideChanged.connect(self._on_strip)
                self.strips[ch] = strip
                faders.addWidget(strip)
            group.addLayout(faders)
            row.addLayout(group)
        if not is_glass() or self.btn_all.isChecked():
            row.addStretch(1)
        self._scroll.setWidget(body)
        first = (self.spin_page.value() - 1) * CHANNELS_PER_PAGE + 1
        self.lbl_range.setText(f"Channels {first:03d} – {first + CHANNELS_PER_PAGE - 1:03d}")
        self._configure()

    def _configure(self) -> None:
        patch = self._patch()
        for ch, strip in self.strips.items():
            name, code = patch.get(ch, ("", ""))
            key = str(ch)
            tip = f"Ch {ch:03d}: {name} ({code})" if name else f"Ch {ch:03d}: not patched"
            strip.configure(ch, code, tip, key in self._overrides, self._overrides.get(key, 0))

    def _on_show_all(self, show_all: bool) -> None:
        self.btn_all.setText("Show Patched Only" if show_all else "Show All Channels")
        self._pager.setVisible(show_all)
        self._rebuild()

    def _on_page(self, _page: int) -> None:
        self.spin_page.clearFocus()  # so number keys go back to firing slides
        self._rebuild()

    def refresh_theme(self) -> None:
        self._rebuild()

    def _on_strip(self, ch: int, value: object) -> None:
        if value is None:
            self._overrides.pop(str(ch), None)
        else:
            self._overrides[str(ch)] = int(value)
        self.overrideChanged.emit(ch, value)

    def set_fixtures(self, fixtures: list[Fixture]) -> None:
        self._fixtures = list(fixtures)
        self._rebuild()

    def apply_overrides(self, overrides: dict[str, int]) -> None:
        self._overrides = dict(overrides)
        self._configure()

    def update_levels(self, dmx_frame: bytes) -> None:
        for ch, strip in self.strips.items():
            if ch <= len(dmx_frame):
                strip.update_live_value(dmx_frame[ch - 1])
