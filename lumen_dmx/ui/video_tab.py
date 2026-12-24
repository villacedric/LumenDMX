"""Video & Analyzer tab: playback, soft zone canvas, palette, smoothing & look controls."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFrame,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSlider,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from ..engine import EngineSnapshot
from ..models import (
    ANALYSIS_MODES,
    ZONE_PRESET_NAMES,
    LookSettings,
    Zone,
    build_zone_preset,
    make_id,
)
from .widgets import DominantPaletteBar, FixtureSwatchMonitor, VideoZoneCanvas


def _fmt_time(seconds: float) -> str:
    s = max(0, int(seconds))
    m, sec = divmod(s, 60)
    return f"{m:02d}:{sec:02d}"


class _LabeledSlider(QWidget):
    """Compact horizontal slider with title and live formatted readout."""

    valueChanged = Signal(float)

    def __init__(
        self,
        label: str,
        min_val: float,
        max_val: float,
        step: float,
        initial: float,
        fmt: str = "{:.2f}",
        tooltip: str = "",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._min = min_val
        self._step = step
        self._fmt = fmt
        if tooltip:
            self.setToolTip(tooltip)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 1, 0, 1)
        layout.setSpacing(2)

        top = QHBoxLayout()
        top.setContentsMargins(0, 0, 0, 0)
        lbl = QLabel(label)
        lbl.setStyleSheet("color: #cbd5e1; font-size: 11px;")
        self._val_lbl = QLabel(fmt.format(initial))
        self._val_lbl.setStyleSheet(
            "color: #7dd3fc; font-family: 'JetBrains Mono', 'Consolas', monospace; font-size: 11px;"
        )
        top.addWidget(lbl)
        top.addStretch(1)
        top.addWidget(self._val_lbl)

        self._slider = QSlider(Qt.Orientation.Horizontal)
        steps = max(1, int(round((max_val - min_val) / step)))
        self._slider.setRange(0, steps)
        self._slider.setValue(int(round((initial - min_val) / step)))
        self._slider.valueChanged.connect(self._on_change)

        layout.addLayout(top)
        layout.addWidget(self._slider)

    def _on_change(self, raw: int) -> None:
        val = self._min + raw * self._step
        self._val_lbl.setText(self._fmt.format(val))
        self.valueChanged.emit(val)

    def value(self) -> float:
        return self._min + self._slider.value() * self._step

    def set_value(self, val: float) -> None:
        self._slider.blockSignals(True)
        idx = int(round((val - self._min) / self._step))
        idx = max(self._slider.minimum(), min(self._slider.maximum(), idx))
        self._slider.setValue(idx)
        self._val_lbl.setText(self._fmt.format(self._min + idx * self._step))
        self._slider.blockSignals(False)


class VideoTab(QWidget):
    """Primary live workspace: video preview with overlays, transport, swatches, and look inspector."""

    openVideoRequested = Signal()
    videoDropped = Signal(str)
    generateDemoRequested = Signal()
    playToggled = Signal()
    seekRequested = Signal(int)
    loopChanged = Signal(bool)
    speedChanged = Signal(float)
    muteChanged = Signal(bool)
    lookChanged = Signal(object)  # LookSettings
    zonesChanged = Signal(list)  # list[Zone]

    def __init__(self, zones: list[Zone], look: LookSettings, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._zones = [z.clamped() for z in zones]
        self._look = LookSettings(**look.__dict__)
        self._scrubbing = False
        self._selected_zone_id: str | None = self._zones[0].id if self._zones else None

        root = QHBoxLayout(self)
        root.setContentsMargins(10, 10, 10, 10)
        root.setSpacing(10)

        # ---- Left Column: Preview + Transport + Swatches ----
        left = QVBoxLayout()
        left.setSpacing(8)

        # Error banner (hidden unless codec/file error)
        self._err_banner = QFrame()
        self._err_banner.setObjectName("ErrorBanner")
        eb_lay = QHBoxLayout(self._err_banner)
        eb_lay.setContentsMargins(10, 6, 10, 6)
        self._err_label = QLabel("")
        self._err_label.setWordWrap(True)
        eb_lay.addWidget(self._err_label)
        self._err_banner.setVisible(False)
        left.addWidget(self._err_banner)

        # Video + Zone Overlay Canvas
        self.canvas = VideoZoneCanvas()
        self.canvas.set_zones(self._zones)
        self.canvas.zonesChanged.connect(self._on_canvas_zones_changed)
        self.canvas.zoneSelected.connect(self._on_zone_selected)
        self.canvas.videoDropped.connect(self.videoDropped.emit)
        self.canvas.emptyClicked.connect(self.openVideoRequested.emit)
        left.addWidget(self.canvas, stretch=1)

        # Timeline scrub row
        scrub_row = QHBoxLayout()
        scrub_row.setSpacing(8)
        self._time_lbl = QLabel("00:00 / 00:00")
        self._time_lbl.setStyleSheet("font-family: 'JetBrains Mono', 'Consolas', monospace; color: #94a3b8;")
        self._scrub = QSlider(Qt.Orientation.Horizontal)
        self._scrub.setRange(0, 0)
        self._scrub.sliderPressed.connect(lambda: setattr(self, "_scrubbing", True))
        self._scrub.sliderReleased.connect(self._on_scrub_released)
        self._scrub.sliderMoved.connect(self._on_scrub_moved)
        self._fps_lbl = QLabel("VID -- | ANA -- | OUT -- FPS")
        self._fps_lbl.setObjectName("FpsBadge")
        scrub_row.addWidget(self._time_lbl)
        scrub_row.addWidget(self._scrub, stretch=1)
        scrub_row.addWidget(self._fps_lbl)
        left.addLayout(scrub_row)

        # Transport controls row
        transport = QHBoxLayout()
        transport.setSpacing(6)
        self._btn_open = QPushButton("Open Video...")
        self._btn_open.setObjectName("PrimaryBtn")
        self._btn_open.clicked.connect(self.openVideoRequested.emit)
        self._btn_demo = QPushButton("Demo Video")
        self._btn_demo.setToolTip("Generate and load a synthetic moving-gradient test video")
        self._btn_demo.clicked.connect(self.generateDemoRequested.emit)

        self._btn_play = QPushButton("Play")
        self._btn_play.setMinimumWidth(72)
        self._btn_play.clicked.connect(self.playToggled.emit)

        self._chk_loop = QCheckBox("Loop")
        self._chk_loop.setChecked(True)
        self._chk_loop.toggled.connect(self.loopChanged.emit)

        self._btn_mute = QPushButton("Audio: On")
        self._btn_mute.setCheckable(True)
        self._btn_mute.toggled.connect(self._on_mute_toggled)

        speed_lbl = QLabel("Speed:")
        speed_lbl.setStyleSheet("color: #94a3b8;")
        self._cmb_speed = QComboBox()
        for sp in (0.25, 0.5, 0.75, 1.0, 1.25, 1.5, 2.0):
            self._cmb_speed.addItem(f"{sp:.2f}x", sp)
        self._cmb_speed.setCurrentIndex(3)
        self._cmb_speed.currentIndexChanged.connect(
            lambda _: self.speedChanged.emit(float(self._cmb_speed.currentData()))
        )

        self._chk_overlays = QCheckBox("Zone Overlay")
        self._chk_overlays.setChecked(True)
        self._chk_overlays.toggled.connect(self.canvas.set_show_overlays)

        transport.addWidget(self._btn_open)
        transport.addWidget(self._btn_demo)
        transport.addSpacing(8)
        transport.addWidget(self._btn_play)
        transport.addWidget(self._chk_loop)
        transport.addWidget(self._btn_mute)
        transport.addSpacing(6)
        transport.addWidget(speed_lbl)
        transport.addWidget(self._cmb_speed)
        transport.addStretch(1)
        transport.addWidget(self._chk_overlays)
        left.addLayout(transport)

        # Dominant Palette Bar
        pal_lbl = QLabel("EXTRACTED DOMINANT PALETTE")
        pal_lbl.setStyleSheet("font-size: 10px; font-weight: 700; color: #64748b; letter-spacing: 0.8px;")
        self.palette_bar = DominantPaletteBar()
        left.addWidget(pal_lbl)
        left.addWidget(self.palette_bar)

        # Real-time Fixture Swatch Monitor
        sw_lbl = QLabel("LIVE DMX FIXTURE MONITOR")
        sw_lbl.setStyleSheet("font-size: 10px; font-weight: 700; color: #64748b; letter-spacing: 0.8px;")
        self.swatch_monitor = FixtureSwatchMonitor()
        left.addWidget(sw_lbl)
        left.addWidget(self.swatch_monitor)

        root.addLayout(left, stretch=3)

        # ---- Right Column: Scrollable Analyzer & Feel Inspector ----
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFixedWidth(310)
        inspector = QWidget()
        ins_lay = QVBoxLayout(inspector)
        ins_lay.setContentsMargins(2, 0, 6, 4)
        ins_lay.setSpacing(8)

        # Analysis Mode Group
        mode_grp = QGroupBox("Analysis Mode")
        ml = QVBoxLayout(mode_grp)
        ml.setSpacing(6)
        self._cmb_mode = QComboBox()
        for key, label in ANALYSIS_MODES:
            self._cmb_mode.addItem(label, key)
        self._cmb_mode.currentIndexChanged.connect(self._emit_look)
        ml.addWidget(self._cmb_mode)

        dom_row = QHBoxLayout()
        dom_row.addWidget(QLabel("Dominant Colors:"))
        self._spin_dom = QSpinBox()
        self._spin_dom.setRange(1, 8)
        self._spin_dom.setValue(self._look.dominant_count)
        self._spin_dom.valueChanged.connect(self._emit_look)
        dom_row.addWidget(self._spin_dom)
        ml.addLayout(dom_row)
        ins_lay.addWidget(mode_grp)

        # Zone Editor Group
        zone_grp = QGroupBox("Soft Sampling Zones")
        zl = QVBoxLayout(zone_grp)
        zl.setSpacing(6)
        preset_row = QHBoxLayout()
        self._cmb_zone_preset = QComboBox()
        self._cmb_zone_preset.addItems(ZONE_PRESET_NAMES)
        btn_apply_preset = QPushButton("Apply")
        btn_apply_preset.clicked.connect(self._apply_zone_preset)
        preset_row.addWidget(self._cmb_zone_preset, stretch=1)
        preset_row.addWidget(btn_apply_preset)
        zl.addLayout(preset_row)

        btn_row = QHBoxLayout()
        btn_add_z = QPushButton("+ Zone")
        btn_add_z.clicked.connect(self._add_zone)
        btn_del_z = QPushButton("- Selected")
        btn_del_z.clicked.connect(self._remove_selected_zone)
        btn_row.addWidget(btn_add_z)
        btn_row.addWidget(btn_del_z)
        zl.addLayout(btn_row)

        self._sl_feather = _LabeledSlider(
            "Zone Softness / Feather", 0.0, 1.0, 0.05, 0.40, "{:.0%}",
            "Gaussian/cosine edge falloff prevents harsh jumps as colors move across borders",
        )
        self._sl_feather.valueChanged.connect(self._on_feather_changed)
        zl.addWidget(self._sl_feather)
        hint = QLabel("Tip: drag boxes or bottom-right handles directly on the video.")
        hint.setWordWrap(True)
        hint.setStyleSheet("color: #64748b; font-size: 10px;")
        zl.addWidget(hint)
        ins_lay.addWidget(zone_grp)

        # Motion / Energy Group
        eng_grp = QGroupBox("Motion / Energy to Intensity")
        el = QVBoxLayout(eng_grp)
        el.setSpacing(5)
        self._chk_motion = QCheckBox("Modulate dimmer with frame energy")
        self._chk_motion.setChecked(self._look.motion_enabled)
        self._chk_motion.toggled.connect(self._emit_look)
        el.addWidget(self._chk_motion)

        self._sl_motion_w = _LabeledSlider(
            "Luma ↔ Motion Blend", 0.0, 1.0, 0.05, self._look.motion_weight, "{:.2f}"
        )
        self._sl_motion_s = _LabeledSlider(
            "Motion Sensitivity", 0.5, 4.0, 0.1, self._look.motion_sensitivity, "{:.1f}x"
        )
        self._sl_floor = _LabeledSlider(
            "Intensity Floor", 0.0, 0.85, 0.02, self._look.intensity_floor, "{:.2f}"
        )
        for s in (self._sl_motion_w, self._sl_motion_s, self._sl_floor):
            s.valueChanged.connect(self._emit_look)
            el.addWidget(s)

        meters = QHBoxLayout()
        meters.addWidget(QLabel("Luma"))
        self._meter_luma = QProgressBar()
        self._meter_luma.setRange(0, 100)
        meters.addWidget(self._meter_luma, stretch=1)
        meters.addWidget(QLabel("Motion"))
        self._meter_motion = QProgressBar()
        self._meter_motion.setRange(0, 100)
        self._meter_motion.setStyleSheet("QProgressBar::chunk { background-color: #f59e0b; }")
        meters.addWidget(self._meter_motion, stretch=1)
        el.addLayout(meters)
        ins_lay.addWidget(eng_grp)

        # Lighting Feel & Smoothing Group
        feel_grp = QGroupBox("Lighting Feel && Color")
        fl = QVBoxLayout(feel_grp)
        fl.setSpacing(5)
        self._sl_master = _LabeledSlider("Master Dimmer", 0.0, 1.0, 0.01, self._look.master_dimmer, "{:.2f}")
        self._sl_attack = _LabeledSlider("Attack (Rise)", 0.0, 600.0, 10.0, self._look.attack_ms, "{:.0f} ms")
        self._sl_smooth = _LabeledSlider("Smoothing (Release)", 0.0, 1500.0, 15.0, self._look.smoothing_ms, "{:.0f} ms")
        self._sl_gamma = _LabeledSlider("Gamma Curve", 0.8, 3.0, 0.05, self._look.gamma, "{:.2f}")
        self._sl_sat = _LabeledSlider("Saturation Boost", 0.0, 2.5, 0.05, self._look.saturation, "{:.2f}x")
        self._sl_cct = _LabeledSlider("Color Temp (CCT)", 2700.0, 6500.0, 50.0, self._look.color_temp_k, "{:.0f} K")
        self._sl_white = _LabeledSlider("White (W) Extract", 0.0, 1.0, 0.05, self._look.white_extract_amount, "{:.2f}")
        self._sl_amber = _LabeledSlider("Amber (A) Extract", 0.0, 1.0, 0.05, self._look.amber_extract_amount, "{:.2f}")
        for s in (
            self._sl_master,
            self._sl_attack,
            self._sl_smooth,
            self._sl_gamma,
            self._sl_sat,
            self._sl_cct,
            self._sl_white,
            self._sl_amber,
        ):
            s.valueChanged.connect(self._emit_look)
            fl.addWidget(s)
        ins_lay.addWidget(feel_grp)
        ins_lay.addStretch(1)

        scroll.setWidget(inspector)
        root.addWidget(scroll)

        self.apply_config(self._zones, self._look)

    def _on_mute_toggled(self, muted: bool) -> None:
        self._btn_mute.setText("Audio: Muted" if muted else "Audio: On")
        self.muteChanged.emit(muted)

    def _on_scrub_moved(self, frame_idx: int) -> None:
        self.seekRequested.emit(frame_idx)

    def _on_scrub_released(self) -> None:
        self._scrubbing = False
        self.seekRequested.emit(self._scrub.value())

    def _on_canvas_zones_changed(self, zones: list[Zone]) -> None:
        self._zones = zones
        self.zonesChanged.emit(list(self._zones))

    def _on_zone_selected(self, zone_id: str) -> None:
        self._selected_zone_id = zone_id
        for z in self._zones:
            if z.id == zone_id:
                self._sl_feather.set_value(z.feather)
                break

    def _on_feather_changed(self, value: float) -> None:
        if not self._zones:
            return
        updated: list[Zone] = []
        for z in self._zones:
            if self._selected_zone_id is None or z.id == self._selected_zone_id:
                updated.append(Zone(z.id, z.name, z.x, z.y, z.w, z.h, feather=value).clamped())
            else:
                updated.append(z)
        self._zones = updated
        self.canvas.set_zones(self._zones)
        self.zonesChanged.emit(list(self._zones))

    def _apply_zone_preset(self) -> None:
        name = self._cmb_zone_preset.currentText()
        self._zones = build_zone_preset(name)
        self._selected_zone_id = self._zones[0].id if self._zones else None
        self.canvas.set_zones(self._zones)
        self.canvas.set_selected_zone(self._selected_zone_id)
        self.zonesChanged.emit(list(self._zones))

    def _add_zone(self) -> None:
        idx = len(self._zones) + 1
        offset = ((idx - 1) % 4) * 0.08
        z = Zone(
            id=make_id("zone"),
            name=f"Zone {idx}",
            x=min(0.65, 0.25 + offset),
            y=min(0.65, 0.25 + offset),
            w=0.28,
            h=0.45,
            feather=self._sl_feather.value(),
        ).clamped()
        self._zones.append(z)
        self._selected_zone_id = z.id
        self.canvas.set_zones(self._zones)
        self.canvas.set_selected_zone(z.id)
        self.zonesChanged.emit(list(self._zones))

    def _remove_selected_zone(self) -> None:
        if len(self._zones) <= 1:
            return
        if self._selected_zone_id:
            self._zones = [z for z in self._zones if z.id != self._selected_zone_id]
        else:
            self._zones.pop()
        self._selected_zone_id = self._zones[0].id if self._zones else None
        self.canvas.set_zones(self._zones)
        self.canvas.set_selected_zone(self._selected_zone_id)
        self.zonesChanged.emit(list(self._zones))

    def _emit_look(self) -> None:
        self._look = LookSettings(
            global_mode=str(self._cmb_mode.currentData()),
            dominant_count=int(self._spin_dom.value()),
            motion_enabled=self._chk_motion.isChecked(),
            motion_weight=self._sl_motion_w.value(),
            motion_sensitivity=self._sl_motion_s.value(),
            intensity_floor=self._sl_floor.value(),
            attack_ms=self._sl_attack.value(),
            smoothing_ms=self._sl_smooth.value(),
            gamma=self._sl_gamma.value(),
            saturation=self._sl_sat.value(),
            master_dimmer=self._sl_master.value(),
            color_temp_k=self._sl_cct.value(),
            white_extract_amount=self._sl_white.value(),
            amber_extract_amount=self._sl_amber.value(),
        )
        self.lookChanged.emit(self._look)

    def current_look(self) -> LookSettings:
        return self._look

    def current_zones(self) -> list[Zone]:
        return list(self._zones)

    def apply_config(
        self,
        zones: list[Zone],
        look: LookSettings,
        loop: bool = True,
        speed: float = 1.0,
        muted: bool = False,
    ) -> None:
        self._zones = [z.clamped() for z in zones]
        self._selected_zone_id = self._zones[0].id if self._zones else None
        self.canvas.set_zones(self._zones)
        self.canvas.set_selected_zone(self._selected_zone_id)

        idx = self._cmb_mode.findData(look.global_mode)
        self._cmb_mode.blockSignals(True)
        self._cmb_mode.setCurrentIndex(max(0, idx))
        self._cmb_mode.blockSignals(False)

        self._spin_dom.blockSignals(True)
        self._spin_dom.setValue(look.dominant_count)
        self._spin_dom.blockSignals(False)

        self._chk_motion.blockSignals(True)
        self._chk_motion.setChecked(look.motion_enabled)
        self._chk_motion.blockSignals(False)

        self._sl_motion_w.set_value(look.motion_weight)
        self._sl_motion_s.set_value(look.motion_sensitivity)
        self._sl_floor.set_value(look.intensity_floor)
        self._sl_master.set_value(look.master_dimmer)
        self._sl_attack.set_value(look.attack_ms)
        self._sl_smooth.set_value(look.smoothing_ms)
        self._sl_gamma.set_value(look.gamma)
        self._sl_sat.set_value(look.saturation)
        self._sl_cct.set_value(look.color_temp_k)
        self._sl_white.set_value(look.white_extract_amount)
        self._sl_amber.set_value(look.amber_extract_amount)
        self._look = LookSettings(**look.__dict__)

        self._chk_loop.blockSignals(True)
        self._chk_loop.setChecked(loop)
        self._chk_loop.blockSignals(False)

        self._btn_mute.blockSignals(True)
        self._btn_mute.setChecked(muted)
        self._btn_mute.setText("Audio: Muted" if muted else "Audio: On")
        self._btn_mute.blockSignals(False)

        sidx = self._cmb_speed.findData(speed)
        if sidx >= 0:
            self._cmb_speed.blockSignals(True)
            self._cmb_speed.setCurrentIndex(sidx)
            self._cmb_speed.blockSignals(False)

    def update_snapshot(self, snap: EngineSnapshot) -> None:
        self.canvas.set_frame(snap.preview_rgb)
        if snap.analysis is not None:
            self.canvas.set_zone_colors(snap.analysis.zone_colors)
            self.palette_bar.set_palette(snap.analysis.dominant_colors, snap.analysis.dominant_weights)
            self._meter_luma.setValue(int(snap.analysis.brightness * 100))
            self._meter_motion.setValue(int(snap.analysis.motion * 100))
        else:
            self.palette_bar.set_palette([], [])
            self._meter_luma.setValue(0)
            self._meter_motion.setValue(0)

        self.swatch_monitor.set_swatches(snap.swatches)
        self._btn_play.setText("Pause" if snap.playing else "Play")

        if snap.video_error:
            self._err_label.setText(snap.video_error)
            self._err_banner.setVisible(True)
        else:
            self._err_banner.setVisible(False)

        if snap.source_mode == "slides":
            self._scrub.setEnabled(False)
            self._scrub.blockSignals(True)
            self._scrub.setRange(0, max(1, int(snap.slide_duration_s * 10)))
            self._scrub.setValue(int(snap.slide_elapsed_s * 10))
            self._scrub.blockSignals(False)
            self._time_lbl.setText(f"SLIDE {snap.active_slide_index + 1}/{max(1, snap.slide_count)}")
            self._fps_lbl.setText(
                f"SLIDES {snap.video_fps:4.1f} | ANA {snap.analysis_fps:4.1f} | OUT {snap.output_fps:4.1f} FPS"
            )
        else:
            self._scrub.setEnabled(True)
            if not self._scrubbing:
                max_f = max(0, snap.frame_count - 1)
                self._scrub.blockSignals(True)
                self._scrub.setRange(0, max_f)
                self._scrub.setValue(min(max_f, snap.position_frame))
                self._scrub.blockSignals(False)

            self._time_lbl.setText(f"{_fmt_time(snap.position_s)} / {_fmt_time(snap.duration_s)}")
            self._fps_lbl.setText(
                f"VID {snap.video_fps:4.1f} | ANA {snap.analysis_fps:4.1f} | OUT {snap.output_fps:4.1f} FPS"
            )
