"""Analyzer & Zones tab: intuitive rect/circle zone canvas, fixture assignment, projected color preview, and hoverable slider info."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFrame,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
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
    Fixture,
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


class _InfoBadge(QLabel):
    """Hoverable 'i' badge with a clear floating explanation tooltip."""

    def __init__(self, tooltip: str, parent: QWidget | None = None) -> None:
        super().__init__("i", parent)
        self.setObjectName("InfoBadge")
        self.setFixedSize(15, 15)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setCursor(Qt.CursorShape.WhatsThisCursor)
        self.setToolTip(tooltip)


class _LabeledSlider(QWidget):
    """Minimalist slider row with hoverable 'i' info badge and monospace value readout."""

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

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 2, 0, 2)
        layout.setSpacing(3)

        top = QHBoxLayout()
        top.setContentsMargins(0, 0, 0, 0)
        top.setSpacing(5)
        lbl = QLabel(label)
        lbl.setStyleSheet("color: #e5e5e5; font-size: 11px; font-weight: 500; background: transparent;")
        if tooltip:
            lbl.setToolTip(tooltip)
            self.setToolTip(tooltip)
        top.addWidget(lbl)

        if tooltip:
            badge = _InfoBadge(tooltip)
            top.addWidget(badge)

        top.addStretch(1)
        self._val_lbl = QLabel(fmt.format(initial))
        self._val_lbl.setStyleSheet(
            "color: #1ed760; font-family: 'JetBrains Mono', 'SF Mono', 'Consolas', monospace; "
            "font-size: 11px; font-weight: 600; background: transparent;"
        )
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
    """Analyzer & Zones workspace with intuitive zone editing, fixture assignment, and hoverable slider tips."""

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
    fixtureZoneAssigned = Signal(str, object)  # (fixture_id, zone_id | None)
    slideZoneScopeToggled = Signal(bool)  # True => use global zones, False => custom slide zones

    def __init__(
        self,
        zones: list[Zone],
        look: LookSettings,
        fixtures: list[Fixture] | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._zones = [z.clamped() for z in zones]
        self._look = LookSettings(**look.__dict__)
        self._fixtures: list[Fixture] = list(fixtures or [])
        self._scrubbing = False
        self._selected_zone_id: str | None = self._zones[0].id if self._zones else None
        self._editing_slide_custom: bool = False
        self._active_slide_title: str = ""
        self._syncing_zone_editor: bool = False
        self._latest_zone_colors: dict[str, tuple[float, float, float]] = {}

        root = QHBoxLayout(self)
        root.setContentsMargins(14, 12, 14, 12)
        root.setSpacing(12)

        # ---- Left Column: Scope Pill + Video/Zone Canvas + Transport + Swatches ----
        left = QVBoxLayout()
        left.setSpacing(8)

        # Zone Scope Bar (shows Global Zones vs Custom Zones for Active Slide)
        scope_bar = QFrame()
        scope_bar.setObjectName("InspectorCard")
        sb_lay = QHBoxLayout(scope_bar)
        sb_lay.setContentsMargins(10, 6, 10, 6)
        sb_lay.setSpacing(8)

        self._scope_dot = QLabel("●")
        self._scope_dot.setStyleSheet("color: #1db954; font-size: 11px; background: transparent;")
        self._scope_lbl = QLabel("Editing: Global Zones (shared across slides & videos)")
        self._scope_lbl.setStyleSheet("color: #e5e5e5; font-weight: 600; font-size: 11px; background: transparent;")

        self._btn_scope_global = QPushButton("Global Zones")
        self._btn_scope_global.setObjectName("PillBtn")
        self._btn_scope_global.setCheckable(True)
        self._btn_scope_global.setChecked(True)
        self._btn_scope_global.clicked.connect(lambda: self.slideZoneScopeToggled.emit(True))

        self._btn_scope_custom = QPushButton("Custom for Active Slide")
        self._btn_scope_custom.setObjectName("PillBtn")
        self._btn_scope_custom.setCheckable(True)
        self._btn_scope_custom.clicked.connect(lambda: self.slideZoneScopeToggled.emit(False))

        sb_lay.addWidget(self._scope_dot)
        sb_lay.addWidget(self._scope_lbl, stretch=1)
        sb_lay.addWidget(self._btn_scope_global)
        sb_lay.addWidget(self._btn_scope_custom)
        left.addWidget(scope_bar)

        # Error banner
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
        self.canvas.set_selected_zone(self._selected_zone_id)
        self.canvas.zonesChanged.connect(self._on_canvas_zones_changed)
        self.canvas.zoneSelected.connect(self._on_zone_selected)
        self.canvas.videoDropped.connect(self.videoDropped.emit)
        self.canvas.emptyClicked.connect(self.openVideoRequested.emit)
        left.addWidget(self.canvas, stretch=1)

        # Timeline scrub row
        scrub_row = QHBoxLayout()
        scrub_row.setSpacing(8)
        self._time_lbl = QLabel("00:00 / 00:00")
        self._time_lbl.setStyleSheet("font-family: 'JetBrains Mono', monospace; color: #b3b3b3;")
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
        speed_lbl.setStyleSheet("color: #b3b3b3;")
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
        transport.addSpacing(6)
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
        pal_lbl.setStyleSheet("font-size: 10px; font-weight: 700; color: #727272; letter-spacing: 0.9px;")
        self.palette_bar = DominantPaletteBar()
        left.addWidget(pal_lbl)
        left.addWidget(self.palette_bar)

        # Real-time Fixture Swatch Monitor
        sw_lbl = QLabel("LIVE DMX FIXTURE MONITOR")
        sw_lbl.setStyleSheet("font-size: 10px; font-weight: 700; color: #727272; letter-spacing: 0.9px;")
        self.swatch_monitor = FixtureSwatchMonitor()
        left.addWidget(sw_lbl)
        left.addWidget(self.swatch_monitor)

        root.addLayout(left, stretch=3)

        # ---- Right Column: Scrollable Selected-Zone & Analysis Inspector ----
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFixedWidth(332)
        inspector = QWidget()
        ins_lay = QVBoxLayout(inspector)
        ins_lay.setContentsMargins(2, 0, 6, 6)
        ins_lay.setSpacing(8)

        # 1. Selected Zone Inspector (click any zone on canvas to rename, change shape, see color, assign fixtures)
        sel_grp = QGroupBox("Selected Zone")
        sl_lay = QVBoxLayout(sel_grp)
        sl_lay.setSpacing(8)

        # Projected color preview banner
        color_row = QHBoxLayout()
        color_row.setSpacing(10)
        self._proj_swatch = QFrame()
        self._proj_swatch.setFixedSize(46, 46)
        self._proj_swatch.setStyleSheet("background-color: #1db954; border: 1px solid #3f3f3f; border-radius: 8px;")
        col_meta = QVBoxLayout()
        col_meta.setSpacing(2)
        self._proj_title = QLabel("Projected Zone Color")
        self._proj_title.setStyleSheet("color: #b3b3b3; font-size: 10px; font-weight: 600; background: transparent;")
        self._proj_hex = QLabel("#000000")
        self._proj_hex.setStyleSheet(
            "color: #ffffff; font-family: 'JetBrains Mono', monospace; font-size: 13px; font-weight: 700; background: transparent;"
        )
        self._proj_rgb = QLabel("RGB(0, 0, 0)")
        self._proj_rgb.setStyleSheet(
            "color: #b3b3b3; font-family: 'JetBrains Mono', monospace; font-size: 10px; background: transparent;"
        )
        col_meta.addWidget(self._proj_title)
        col_meta.addWidget(self._proj_hex)
        col_meta.addWidget(self._proj_rgb)
        color_row.addWidget(self._proj_swatch)
        color_row.addLayout(col_meta, stretch=1)
        sl_lay.addLayout(color_row)

        # Zone name input
        name_row = QHBoxLayout()
        name_row.addWidget(QLabel("Name:"))
        self._zone_name_edit = QLineEdit()
        self._zone_name_edit.setPlaceholderText("Zone name...")
        self._zone_name_edit.textChanged.connect(self._on_zone_name_edited)
        name_row.addWidget(self._zone_name_edit, stretch=1)
        sl_lay.addLayout(name_row)

        # Shape selector (Rectangle vs Circle)
        shape_row = QHBoxLayout()
        shape_lbl = QLabel("Shape:")
        shape_lbl.setToolTip("Rectangle samples a soft box; Circle samples a soft spotlight ellipse.")
        shape_row.addWidget(shape_lbl)
        self._btn_shape_rect = QPushButton("Rectangle")
        self._btn_shape_rect.setObjectName("PillBtn")
        self._btn_shape_rect.setCheckable(True)
        self._btn_shape_rect.clicked.connect(lambda: self._on_zone_shape_clicked("rect"))
        self._btn_shape_circle = QPushButton("Circle")
        self._btn_shape_circle.setObjectName("PillBtn")
        self._btn_shape_circle.setCheckable(True)
        self._btn_shape_circle.clicked.connect(lambda: self._on_zone_shape_clicked("circle"))
        shape_row.addWidget(self._btn_shape_rect, stretch=1)
        shape_row.addWidget(self._btn_shape_circle, stretch=1)
        sl_lay.addLayout(shape_row)

        # Softness / Feather slider with hoverable info
        self._sl_feather = _LabeledSlider(
            "Edge Softness",
            0.0,
            1.0,
            0.05,
            0.40,
            "{:.0%}",
            "Controls how smoothly the zone's edge fades out. Higher values prevent abrupt DMX jumps when colors cross a border.",
        )
        self._sl_feather.valueChanged.connect(self._on_feather_changed)
        sl_lay.addWidget(self._sl_feather)

        # Assign fixtures directly from the selected zone!
        fx_hdr = QHBoxLayout()
        fx_lbl = QLabel("Assigned Fixtures")
        fx_lbl.setStyleSheet("color: #e5e5e5; font-size: 11px; font-weight: 700; background: transparent;")
        fx_hdr.addWidget(fx_lbl)
        fx_hdr.addWidget(_InfoBadge("Check fixtures below to link them to the selected zone directly from the canvas."))
        fx_hdr.addStretch(1)
        sl_lay.addLayout(fx_hdr)

        self._zone_fx_container = QWidget()
        self._zone_fx_layout = QVBoxLayout(self._zone_fx_container)
        self._zone_fx_layout.setContentsMargins(0, 0, 0, 0)
        self._zone_fx_layout.setSpacing(4)
        self._zone_fx_checks: dict[str, QCheckBox] = {}
        sl_lay.addWidget(self._zone_fx_container)

        # Zone presets & add/delete
        preset_row = QHBoxLayout()
        self._cmb_zone_preset = QComboBox()
        self._cmb_zone_preset.addItems(ZONE_PRESET_NAMES)
        btn_apply_preset = QPushButton("Apply Layout")
        btn_apply_preset.clicked.connect(self._apply_zone_preset)
        preset_row.addWidget(self._cmb_zone_preset, stretch=1)
        preset_row.addWidget(btn_apply_preset)
        sl_lay.addLayout(preset_row)

        btn_row = QHBoxLayout()
        btn_add_z = QPushButton("+ Add Zone")
        btn_add_z.clicked.connect(self._add_zone)
        btn_del_z = QPushButton("Delete Zone")
        btn_del_z.clicked.connect(self._remove_selected_zone)
        btn_row.addWidget(btn_add_z)
        btn_row.addWidget(btn_del_z)
        sl_lay.addLayout(btn_row)

        ins_lay.addWidget(sel_grp)

        # 2. Analysis Mode Group
        mode_grp = QGroupBox("Analysis Mode")
        ml = QVBoxLayout(mode_grp)
        ml.setSpacing(6)
        self._cmb_mode = QComboBox()
        for key, label in ANALYSIS_MODES:
            self._cmb_mode.addItem(label, key)
        self._cmb_mode.setToolTip(
            "Region/Zone Sampling: each fixture reads its assigned zone.\n"
            "Dominant Color: assigns top frame palette colors across fixtures.\n"
            "Motion/Energy Pulse: pulses fixture intensity with movement & beats."
        )
        self._cmb_mode.currentIndexChanged.connect(self._emit_look)
        ml.addWidget(self._cmb_mode)

        dom_row = QHBoxLayout()
        dom_lbl = QLabel("Dominant Colors:")
        dom_lbl.setToolTip("Number of top palette colors extracted from each frame via k-means.")
        dom_row.addWidget(dom_lbl)
        dom_row.addWidget(_InfoBadge("How many distinct dominant colors to extract from each frame (1–8)."))
        dom_row.addStretch(1)
        self._spin_dom = QSpinBox()
        self._spin_dom.setRange(1, 8)
        self._spin_dom.setValue(self._look.dominant_count)
        self._spin_dom.valueChanged.connect(self._emit_look)
        dom_row.addWidget(self._spin_dom)
        ml.addLayout(dom_row)
        ins_lay.addWidget(mode_grp)

        # 3. Motion / Energy Group (with hoverable info on every slider)
        eng_grp = QGroupBox("Motion && Energy")
        el = QVBoxLayout(eng_grp)
        el.setSpacing(5)
        self._chk_motion = QCheckBox("Modulate dimmer with frame energy")
        self._chk_motion.setChecked(self._look.motion_enabled)
        self._chk_motion.setToolTip("When enabled, fixture brightness breathes dynamically with brightness and motion.")
        self._chk_motion.toggled.connect(self._emit_look)
        el.addWidget(self._chk_motion)

        self._sl_motion_w = _LabeledSlider(
            "Luma ↔ Motion Blend",
            0.0,
            1.0,
            0.05,
            self._look.motion_weight,
            "{:.2f}",
            "0.00 = dimmer follows overall brightness only. 1.00 = dimmer reacts only to frame-to-frame motion/beats.",
        )
        self._sl_motion_s = _LabeledSlider(
            "Motion Sensitivity",
            0.5,
            4.0,
            0.1,
            self._look.motion_sensitivity,
            "{:.1f}x",
            "Amplifies subtle movement in calm visuals so lights still pulse expressively.",
        )
        self._sl_floor = _LabeledSlider(
            "Intensity Floor",
            0.0,
            0.85,
            0.02,
            self._look.intensity_floor,
            "{:.2f}",
            "Minimum baseline brightness kept even during stillness or dark scenes, preventing fixtures from going totally dark.",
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

        # 4. Lighting Feel & Color Group (with hoverable info on every slider)
        feel_grp = QGroupBox("Lighting Feel && Color")
        fl = QVBoxLayout(feel_grp)
        fl.setSpacing(5)
        self._sl_master = _LabeledSlider(
            "Master Dimmer",
            0.0,
            1.0,
            0.01,
            self._look.master_dimmer,
            "{:.2f}",
            "Overall DMX output intensity ceiling across all fixtures (1.00 = 100%).",
        )
        self._sl_attack = _LabeledSlider(
            "Attack (Rise)",
            0.0,
            600.0,
            10.0,
            self._look.attack_ms,
            "{:.0f} ms",
            "How fast lights snap upward to brighter colors or beat hits. Lower = punchier hits.",
        )
        self._sl_smooth = _LabeledSlider(
            "Smoothing (Release)",
            0.0,
            1500.0,
            15.0,
            self._look.smoothing_ms,
            "{:.0f} ms",
            "How smoothly lights glide downward between color changes. Higher = silky, flicker-free fades.",
        )
        self._sl_gamma = _LabeledSlider(
            "Gamma Curve",
            0.8,
            3.0,
            0.05,
            self._look.gamma,
            "{:.2f}",
            "Shapes LED color response to match human vision. Higher values deepen rich tones and avoid washed-out pastels.",
        )
        self._sl_sat = _LabeledSlider(
            "Saturation Boost",
            0.0,
            2.5,
            0.05,
            self._look.saturation,
            "{:.2f}x",
            "Pushes muted colors toward vivid stage hues (1.00x = neutral, >1.00x = richer colors).",
        )
        self._sl_cct = _LabeledSlider(
            "Color Temp (CCT)",
            2700.0,
            6500.0,
            50.0,
            self._look.color_temp_k,
            "{:.0f} K",
            "Shifts overall white balance warmer (2700K tungsten) or cooler (6500K crisp daylight).",
        )
        self._sl_white = _LabeledSlider(
            "White (W) Extract",
            0.0,
            1.0,
            0.05,
            self._look.white_extract_amount,
            "{:.2f}",
            "Moves neutral/pastel RGB overlap onto the dedicated White (W) LED emitter on RGBW fixtures.",
        )
        self._sl_amber = _LabeledSlider(
            "Amber (A) Extract",
            0.0,
            1.0,
            0.05,
            self._look.amber_extract_amount,
            "{:.2f}",
            "Routes warm orange/gold tones onto the dedicated Amber (A) emitter on RGBA/RGBWA fixtures.",
        )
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
        self.set_fixtures(self._fixtures)

    # ------------------------------------------------------------------
    # Selected Zone Inspector Logic
    # ------------------------------------------------------------------

    def _selected_zone(self) -> Zone | None:
        if not self._zones:
            return None
        for z in self._zones:
            if z.id == self._selected_zone_id:
                return z
        return self._zones[0]

    def _refresh_zone_inspector(self) -> None:
        z = self._selected_zone()
        self._syncing_zone_editor = True
        try:
            if z is None:
                self._zone_name_edit.setText("")
                self._zone_name_edit.setEnabled(False)
                self._btn_shape_rect.setEnabled(False)
                self._btn_shape_circle.setEnabled(False)
            else:
                self._selected_zone_id = z.id
                self._zone_name_edit.setEnabled(True)
                if self._zone_name_edit.text() != z.name:
                    self._zone_name_edit.setText(z.name)
                self._btn_shape_rect.setEnabled(True)
                self._btn_shape_circle.setEnabled(True)
                self._btn_shape_rect.setChecked(z.shape != "circle")
                self._btn_shape_circle.setChecked(z.shape == "circle")
                self._sl_feather.set_value(z.feather)

            # Sync fixture checkboxes to selected zone
            for fx in self._fixtures:
                chk = self._zone_fx_checks.get(fx.id)
                if chk is not None:
                    chk.blockSignals(True)
                    chk.setChecked(z is not None and fx.zone_id == z.id)
                    chk.blockSignals(False)
        finally:
            self._syncing_zone_editor = False

        self._refresh_projected_color_preview()

    def _refresh_projected_color_preview(self) -> None:
        z = self._selected_zone()
        if z is None:
            return
        col_f = self._latest_zone_colors.get(z.id, (0.0, 0.0, 0.0))
        r = int(round(max(0.0, min(1.0, col_f[0])) * 255))
        g = int(round(max(0.0, min(1.0, col_f[1])) * 255))
        b = int(round(max(0.0, min(1.0, col_f[2])) * 255))
        hex_s = f"#{r:02X}{g:02X}{b:02X}"
        self._proj_swatch.setStyleSheet(
            f"background-color: {hex_s}; border: 1px solid #4a4a4a; border-radius: 8px;"
        )
        self._proj_title.setText(f"Projected Color · {z.name}")
        self._proj_hex.setText(hex_s)
        self._proj_rgb.setText(f"RGB({r}, {g}, {b})")

    def _rebuild_fixture_checkboxes(self) -> None:
        while self._zone_fx_layout.count():
            item = self._zone_fx_layout.takeAt(0)
            w = item.widget()
            if w is not None:
                w.deleteLater()
        self._zone_fx_checks.clear()

        if not self._fixtures:
            empty = QLabel("No fixtures patched yet.")
            empty.setStyleSheet("color: #727272; font-size: 11px; background: transparent;")
            self._zone_fx_layout.addWidget(empty)
            return

        zone_names = {z.id: z.name for z in self._zones}
        for fx in self._fixtures:
            current_tag = ""
            if fx.zone_id and fx.zone_id != self._selected_zone_id:
                zname = zone_names.get(fx.zone_id, "Other")
                current_tag = f"  [{zname}]"
            chk = QCheckBox(f"{fx.name} (U{fx.universe}:{fx.address:03d}){current_tag}")
            chk.setChecked(self._selected_zone_id is not None and fx.zone_id == self._selected_zone_id)
            chk.toggled.connect(lambda checked, fid=fx.id: self._on_fixture_toggled(fid, checked))
            self._zone_fx_checks[fx.id] = chk
            self._zone_fx_layout.addWidget(chk)

        # Also update canvas zone->fixture badges
        zf_map: dict[str, list[str]] = {}
        for fx in self._fixtures:
            if fx.zone_id:
                zf_map.setdefault(fx.zone_id, []).append(fx.name)
        self.canvas.set_zone_fixtures(zf_map)

    def _on_fixture_toggled(self, fixture_id: str, checked: bool) -> None:
        if self._syncing_zone_editor:
            return
        target_zone = self._selected_zone_id if checked else None
        for fx in self._fixtures:
            if fx.id == fixture_id:
                fx.zone_id = target_zone
                break
        self._rebuild_fixture_checkboxes()
        self.fixtureZoneAssigned.emit(fixture_id, target_zone)

    def _on_zone_name_edited(self, text: str) -> None:
        if self._syncing_zone_editor:
            return
        z = self._selected_zone()
        if z is None:
            return
        z.name = text.strip() or "Zone"
        self.canvas.set_zones(self._zones)
        self._rebuild_fixture_checkboxes()
        self._refresh_projected_color_preview()
        self.zonesChanged.emit(list(self._zones))

    def _on_zone_shape_clicked(self, shape: str) -> None:
        z = self._selected_zone()
        if z is None:
            return
        z.shape = "circle" if shape == "circle" else "rect"
        self._syncing_zone_editor = True
        self._btn_shape_rect.setChecked(z.shape != "circle")
        self._btn_shape_circle.setChecked(z.shape == "circle")
        self._syncing_zone_editor = False
        self.canvas.set_zones(self._zones)
        self.zonesChanged.emit(list(self._zones))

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
        self._rebuild_fixture_checkboxes()
        self._refresh_zone_inspector()

    def _on_feather_changed(self, value: float) -> None:
        if self._syncing_zone_editor or not self._zones:
            return
        updated: list[Zone] = []
        for z in self._zones:
            if self._selected_zone_id is None or z.id == self._selected_zone_id:
                updated.append(Zone(z.id, z.name, z.x, z.y, z.w, z.h, feather=value, shape=z.shape).clamped())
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
        self._rebuild_fixture_checkboxes()
        self._refresh_zone_inspector()
        self.zonesChanged.emit(list(self._zones))

    def _add_zone(self) -> None:
        idx = len(self._zones) + 1
        offset = ((idx - 1) % 4) * 0.08
        z = Zone(
            id=make_id("zone"),
            name=f"Zone {idx}",
            x=min(0.65, 0.25 + offset),
            y=min(0.65, 0.25 + offset),
            w=0.26,
            h=0.42,
            feather=self._sl_feather.value(),
            shape="circle" if self._btn_shape_circle.isChecked() else "rect",
        ).clamped()
        self._zones.append(z)
        self._selected_zone_id = z.id
        self.canvas.set_zones(self._zones)
        self.canvas.set_selected_zone(z.id)
        self._rebuild_fixture_checkboxes()
        self._refresh_zone_inspector()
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
        self._rebuild_fixture_checkboxes()
        self._refresh_zone_inspector()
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

    def set_fixtures(self, fixtures: list[Fixture]) -> None:
        self._fixtures = list(fixtures)
        self._rebuild_fixture_checkboxes()
        self._refresh_zone_inspector()

    def set_zone_scope(self, zones: list[Zone], using_global: bool, slide_title: str = "", in_slides_mode: bool = True) -> None:
        """Display and edit either Global Zones or the active slide's custom zones."""
        self._editing_slide_custom = not using_global
        self._active_slide_title = slide_title
        self._zones = [z.clamped() for z in zones]
        if self._selected_zone_id not in {z.id for z in self._zones}:
            self._selected_zone_id = self._zones[0].id if self._zones else None

        self.canvas.set_zones(self._zones)
        self.canvas.set_selected_zone(self._selected_zone_id)
        self._rebuild_fixture_checkboxes()
        self._refresh_zone_inspector()

        self._btn_scope_global.setVisible(in_slides_mode)
        self._btn_scope_custom.setVisible(in_slides_mode)
        self._btn_scope_global.setChecked(using_global)
        self._btn_scope_custom.setChecked(not using_global)

        if not in_slides_mode or using_global:
            self._scope_dot.setStyleSheet("color: #1db954; font-size: 11px; background: transparent;")
            self._scope_lbl.setText("Editing: Global Zones (shared across slides & videos)")
        else:
            title = slide_title or "Active Slide"
            self._scope_dot.setStyleSheet("color: #f59e0b; font-size: 11px; background: transparent;")
            self._scope_lbl.setText(f"Editing: Custom Zones for '{title}'")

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
        self._rebuild_fixture_checkboxes()
        self._refresh_zone_inspector()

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
            self._latest_zone_colors = snap.analysis.zone_colors
            self.canvas.set_zone_colors(snap.analysis.zone_colors)
            self.palette_bar.set_palette(snap.analysis.dominant_colors, snap.analysis.dominant_weights)
            self._meter_luma.setValue(int(snap.analysis.brightness * 100))
            self._meter_motion.setValue(int(snap.analysis.motion * 100))
            self._refresh_projected_color_preview()
        else:
            self._latest_zone_colors = {}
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
