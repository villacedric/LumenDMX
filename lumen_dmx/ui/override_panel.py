"""Quick-access manual faders for patched channels, usable in the middle of a show."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QScrollArea, QVBoxLayout, QWidget

from ..models import Fixture
from .simple_desk_tab import _FaderStrip


class OverridePanel(QFrame):
    """One fader per patched channel, grouped by fixture."""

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
        head.addWidget(QLabel("Manual Override: move a fader to take over that channel"))
        head.addStretch(1)
        release = QPushButton("Release All")
        release.clicked.connect(self.releaseAllRequested.emit)
        head.addWidget(release)
        lay.addLayout(head)

        self._scroll = QScrollArea()
        self._scroll.setWidgetResizable(True)
        self._scroll.setFrameShape(QFrame.Shape.NoFrame)
        lay.addWidget(self._scroll)
        self._rebuild()

    def _rebuild(self) -> None:
        self.strips = {}
        body = QWidget()
        row = QHBoxLayout(body)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(16)
        for fx in self._fixtures:
            if fx.universe != 1:  # same universe as the Simple Desk
                continue
            group = QVBoxLayout()
            title = QLabel(fx.name)
            title.setAlignment(Qt.AlignmentFlag.AlignCenter)
            group.addWidget(title)
            faders = QHBoxLayout()
            faders.setSpacing(0)
            for offset, code in enumerate(fx.channels):
                ch = fx.address + offset
                if not 1 <= ch <= 512 or ch in self.strips:
                    continue
                strip = _FaderStrip(ch - 1)
                strip._slider.setMinimumHeight(60)
                strip.setFixedWidth(56)
                strip.overrideChanged.connect(self._on_strip)
                self.strips[ch] = strip
                faders.addWidget(strip)
            group.addLayout(faders)
            row.addLayout(group)
        row.addStretch(1)
        self._scroll.setWidget(body)
        self._configure()

    def _configure(self) -> None:
        for fx in self._fixtures:
            for offset, code in enumerate(fx.channels):
                ch = fx.address + offset
                if ch in self.strips and fx.universe == 1:
                    key = str(ch)
                    self.strips[ch].configure(
                        ch, code, f"Ch {ch:03d}: {fx.name} ({code})",
                        key in self._overrides, self._overrides.get(key, 0),
                    )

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
