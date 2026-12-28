"""Analyzer & Zones tab: rect/circle zone canvas with right-click zone menu, collapsible right-side inspector sections, and per-slide analysis."""

from __future__ import annotations

from PySide6.QtCore import QEvent, QObject, QPoint, QRect, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QAction, QActionGroup, QGuiApplication, QKeyEvent
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFrame,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMenu,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSlider,
    QSpinBox,
    QVBoxLayout,
    QWidget,
    QWidgetAction,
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
from .slides_tab import _CollapsibleSection
from .widgets import DominantPaletteBar, FixtureSwatchMonitor, VideoZoneCanvas
from .theme import set_style


def _fmt_time(seconds: float) -> str:
    s = max(0, int(seconds))
    m, sec = divmod(s, 60)
    return f"{m:02d}:{sec:02d}"


def clamp_popup_position(pos: QPoint, popup_size: QSize, bounds: QRect, margin: int = 4) -> QPoint:
    """Keep a popup/context menu fully inside `bounds` (screen available geometry)."""
    min_x = bounds.left() + margin
    min_y = bounds.top() + margin
    max_x = max(min_x, bounds.right() - popup_size.width() - margin)
    max_y = max(min_y, bounds.bottom() - popup_size.height() - margin)
    return QPoint(
        max(min_x, min(pos.x(), max_x)),
        max(min_y, min(pos.y(), max_y)),
    )


class _MenuKeyDismissFilter(QObject):
    """Ensures Escape (and Enter for QLineEdit) dismisses a QMenu even when a QWidgetAction has focus."""

    def __init__(self, menu: QMenu, close_on_enter: bool = False) -> None:
        super().__init__(menu)
        self._menu = menu
        self._close_on_enter = close_on_enter

    def eventFilter(self, obj: QObject, event: QEvent) -> bool:
        if event.type() == QEvent.Type.KeyPress and isinstance(event, QKeyEvent):
            if event.key() == Qt.Key.Key_Escape:
                self._menu.close()
                return True
            if self._close_on_enter and event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                self._menu.close()
                return True
        return False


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
        lbl.setStyleSheet("color: #e5e5e5; font-size: 13px; font-weight: 500; background: transparent;")
        if tooltip:
            lbl.setToolTip(tooltip)
            self.setToolTip(tooltip)
        top.addWidget(lbl)

        if tooltip:
            badge = _InfoBadge(tooltip)
            top.addWidget(badge)

        top.addStretch(1)
        self._val_lbl = QLabel(fmt.format(initial))
        set_style(self._val_lbl, 
            "color: #1ed760; font-family: 'JetBrains Mono', 'SF Mono', 'Consolas', monospace; "
            "font-size: 13px; font-weight: 600; background: transparent;"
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


ANALYZER_PANEL_ITEMS: list[tuple[str, str]] = [
    ("analysis", "Analysis Mode"),
    ("motion", "Motion & Energy"),
    ("color", "Lighting Feel & Color"),
    ("zones", "Zone Layouts"),
]


class VideoTab(QWidget):
    """Analyzer & Zones workspace with right-click zone menu and collapsible right-side inspector."""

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
    slideAnalysisScopeToggled = Signal(bool)  # True => use global analysis, False => custom slide analysis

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
        self._editing_analysis_custom: bool = False
        self._active_slide_title: str = ""
        self._latest_zone_colors: dict[str, tuple[float, float, float]] = {}
        self._active_zone_menu: QMenu | None = None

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
        set_style(self._scope_dot, "color: #1db954; font-size: 13px; background: transparent;")
        self._scope_lbl = QLabel("Editing: Global Zones (shared across slides & videos)")
        self._scope_lbl.setStyleSheet("color: #e5e5e5; font-weight: 600; font-size: 13px; background: transparent;")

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

        # Video + Zone Overlay Canvas (right-click opens Selected Zone context menu)
        self.canvas = VideoZoneCanvas()
        self.canvas.setToolTip("Drag zones to move, drag bottom-right corner to resize, right-click a zone to edit or assign fixtures.")
        self.canvas.set_zones(self._zones)
        self.canvas.set_selected_zone(self._selected_zone_id)
        self.canvas.zonesChanged.connect(self._on_canvas_zones_changed)
        self.canvas.zoneSelected.connect(self._on_zone_selected)
        self.canvas.zoneContextMenuRequested.connect(self._show_zone_context_menu)
        self.canvas.videoDropped.connect(self.videoDropped.emit)
        self.canvas.emptyClicked.connect(self.openVideoRequested.emit)
        left.addWidget(self.canvas, stretch=1)

        # Timeline scrub row
        scrub_row = QHBoxLayout()
        scrub_row.setSpacing(8)
        self._time_lbl = QLabel("00:00 / 00:00")
        self._time_lbl.setMinimumWidth(98)
        self._time_lbl.setStyleSheet("font-family: 'JetBrains Mono', monospace; color: #b3b3b3;")
        self._scrub = QSlider(Qt.Orientation.Horizontal)
        self._scrub.setRange(0, 0)
        self._scrub.sliderPressed.connect(lambda: setattr(self, "_scrubbing", True))
        self._scrub.sliderReleased.connect(self._on_scrub_released)
        self._scrub.sliderMoved.connect(self._on_scrub_moved)
        self._fps_lbl = QLabel("Video -- | Analysis -- | Output -- fps")
        self._fps_lbl.setObjectName("FpsBadge")
        self._fps_lbl.setMinimumWidth(320)
        self._fps_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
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
        self._btn_play.setVisible(False)  # the control bar has Play/Pause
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
        pal_lbl.setStyleSheet("font-size: 12px; font-weight: 700; color: #a0a0ae; letter-spacing: 0.9px;")
        self.palette_bar = DominantPaletteBar()
        left.addWidget(pal_lbl)
        left.addWidget(self.palette_bar)

        # Real-time Fixture Swatch Monitor
        sw_lbl = QLabel("LIVE DMX FIXTURE MONITOR")
        sw_lbl.setStyleSheet("font-size: 12px; font-weight: 700; color: #a0a0ae; letter-spacing: 0.9px;")
        self.swatch_monitor = FixtureSwatchMonitor()
        left.addWidget(sw_lbl)
        left.addWidget(self.swatch_monitor)

        root.addLayout(left, stretch=3)

        # ---- Right Column: Scope Header + Collapsible Inspector Sections ----
        right_col = QVBoxLayout()
        right_col.setContentsMargins(0, 0, 0, 0)
        right_col.setSpacing(8)

        selector_wrap = QFrame()
        selector_wrap.setObjectName("InspectorCard")
        selector_wrap.setFixedWidth(360)
        sel_top = QVBoxLayout(selector_wrap)
        sel_top.setContentsMargins(10, 8, 10, 8)
        sel_top.setSpacing(5)

        sel_hdr = QHBoxLayout()
        sel_hdr.setSpacing(6)
        sel_lbl = QLabel("INSPECTOR")
        sel_lbl.setStyleSheet("font-size: 12px; font-weight: 700; color: #a0a0ae; letter-spacing: 0.9px; background: transparent;")
        self._analysis_scope_badge = QLabel("GLOBAL")
        set_style(self._analysis_scope_badge, 
            "background: rgba(29, 185, 84, 0.16); color: #1ed760; border: 1px solid #1db954; "
            "border-radius: 8px; padding: 1px 7px; font-size: 11px; font-weight: 700;"
        )
        sel_hdr.addWidget(sel_lbl)
        sel_hdr.addStretch(1)
        sel_hdr.addWidget(self._analysis_scope_badge)
        sel_top.addLayout(sel_hdr)

        right_col.addWidget(selector_wrap)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFixedWidth(360)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

        inspector = QWidget()
        insp_lay = QVBoxLayout(inspector)
        insp_lay.setContentsMargins(0, 0, 2, 0)
        insp_lay.setSpacing(8)

        # Sections open and close independently; only the first starts open.
        self._sections: dict[str, _CollapsibleSection] = {}
        for key, title in ANALYZER_PANEL_ITEMS:
            section = _CollapsibleSection(title, expanded=key == "analysis")
            section.body_layout.setContentsMargins(6, 2, 6, 8)
            self._sections[key] = section
            insp_lay.addWidget(section)
        insp_lay.addStretch(1)

        # Section: Analysis Mode & Per-Slide Analysis Scope
        pa_lay = self._sections["analysis"].body_layout

        an_scope_grp = QGroupBox("Analysis Scope")
        as_lay = QVBoxLayout(an_scope_grp)
        as_lay.setSpacing(6)
        self._an_scope_lbl = QLabel("Editing: Global Analysis (shared across slides & videos)")
        self._an_scope_lbl.setWordWrap(True)
        self._an_scope_lbl.setStyleSheet("color: #d4d4d4; font-size: 13px; background: transparent;")
        as_lay.addWidget(self._an_scope_lbl)

        as_pills = QHBoxLayout()
        as_pills.setSpacing(6)
        self._btn_an_global = QPushButton("Global Analysis")
        self._btn_an_global.setObjectName("PillBtn")
        self._btn_an_global.setCheckable(True)
        self._btn_an_global.setChecked(True)
        self._btn_an_global.clicked.connect(lambda: self.slideAnalysisScopeToggled.emit(True))

        self._btn_an_custom = QPushButton("Custom for Slide")
        self._btn_an_custom.setObjectName("PillBtn")
        self._btn_an_custom.setCheckable(True)
        self._btn_an_custom.clicked.connect(lambda: self.slideAnalysisScopeToggled.emit(False))

        as_pills.addWidget(self._btn_an_global, stretch=1)
        as_pills.addWidget(self._btn_an_custom, stretch=1)
        as_lay.addLayout(as_pills)
        pa_lay.addWidget(an_scope_grp)

        mode_grp = QGroupBox("Analysis Mode")
        ml = QVBoxLayout(mode_grp)
        ml.setSpacing(8)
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

        self._sl_stability = _LabeledSlider(
            "Color Stability",
            0.0,
            1.0,
            0.05,
            self._look.color_stability,
            "{:.2f}",
            "How firmly dominant colors hold. 0.00 = follow every frame. Higher = slower, steadier changes.",
        )
        self._sl_stability.valueChanged.connect(self._emit_look)
        ml.addWidget(self._sl_stability)
        pa_lay.addWidget(mode_grp)

        hint_an = QLabel(
            "Tip: Right-click any zone on the canvas to rename it, switch Rectangle/Circle, "
            "adjust Edge Softness, view its projected color, assign fixtures, or delete it."
        )
        hint_an.setWordWrap(True)
        hint_an.setStyleSheet("color: #8a8a8a; font-size: 13px; padding: 2px 4px; background: transparent;")
        pa_lay.addWidget(hint_an)

        # Section: Motion / Energy
        pm_lay = self._sections["motion"].body_layout

        eng_grp = QGroupBox()
        eng_grp.setStyleSheet("QGroupBox { border: none; margin: 0; padding: 0; }")
        el = QVBoxLayout(eng_grp)
        el.setSpacing(6)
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
            0.01,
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
        pm_lay.addWidget(eng_grp)

        # Section: Lighting Feel & Color
        pc_lay = self._sections["color"].body_layout

        feel_grp = QGroupBox()
        feel_grp.setStyleSheet("QGroupBox { border: none; margin: 0; padding: 0; }")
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
            5.0,
            self._look.attack_ms,
            "{:.0f} ms",
            "How fast lights snap upward to brighter colors or beat hits. Lower = punchier hits.",
        )
        self._sl_smooth = _LabeledSlider(
            "Smoothing (Release)",
            0.0,
            1500.0,
            5.0,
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

        self._btn_reset_color = QPushButton("Reset to Defaults")
        self._btn_reset_color.setToolTip("Restore every slider in this section to its default value.")
        self._btn_reset_color.clicked.connect(self._reset_color_defaults)
        fl.addWidget(self._btn_reset_color)
        pc_lay.addWidget(feel_grp)

        # Section: Zone Layouts (quick presets & add zone; per-zone editing moved to right-click menu)
        pz_lay = self._sections["zones"].body_layout

        layout_grp = QGroupBox()
        layout_grp.setStyleSheet("QGroupBox { border: none; margin: 0; padding: 0; }")
        ll = QVBoxLayout(layout_grp)
        ll.setSpacing(8)

        preset_row = QHBoxLayout()
        self._cmb_zone_preset = QComboBox()
        self._cmb_zone_preset.addItems(ZONE_PRESET_NAMES)
        btn_apply_preset = QPushButton("Apply Layout")
        btn_apply_preset.clicked.connect(lambda: self._apply_zone_preset())
        preset_row.addWidget(self._cmb_zone_preset, stretch=1)
        preset_row.addWidget(btn_apply_preset)
        ll.addLayout(preset_row)

        btn_add_z = QPushButton("+ Add Zone")
        btn_add_z.setObjectName("PrimaryBtn")
        btn_add_z.clicked.connect(self._add_zone)
        ll.addWidget(btn_add_z)

        zone_tip = QLabel(
            "Right-click any zone on the canvas to open its menu:\n"
            "• Projected live color & RGB/hex readout\n"
            "• Rename zone\n"
            "• Switch Rectangle / Circle shape\n"
            "• Adjust Edge Softness\n"
            "• Assign patched fixtures\n"
            "• Delete zone"
        )
        zone_tip.setWordWrap(True)
        zone_tip.setStyleSheet("color: #b3b3b3; font-size: 13px; background: transparent;")
        ll.addWidget(zone_tip)
        pz_lay.addWidget(layout_grp)

        scroll.setWidget(inspector)
        self._inspector_scroll = scroll
        right_col.addWidget(scroll, stretch=1)
        root.addLayout(right_col)

        self.apply_config(self._zones, self._look)
        self.set_fixtures(self._fixtures)

    # ------------------------------------------------------------------
    # Right-Side Inspector Sections
    # ------------------------------------------------------------------

    def select_panel(self, key_or_index: str | int) -> None:
        """Expand and scroll to a section by index or key ('analysis', 'motion', 'color', 'zones')."""
        keys = list(self._sections)
        if isinstance(key_or_index, int):
            key = keys[max(0, min(len(keys) - 1, key_or_index))]
        else:
            key = key_or_index if key_or_index in self._sections else keys[0]
        section = self._sections[key]
        section.set_expanded(True)
        # Scroll after Qt has laid out the newly shown body.
        QTimer.singleShot(0, self, lambda: self._inspector_scroll.verticalScrollBar().setValue(section.y()))

    def _reset_color_defaults(self) -> None:
        """Restore the Lighting Feel & Color sliders; other settings are left alone."""
        defaults = LookSettings()
        for slider, value in (
            (self._sl_master, defaults.master_dimmer),
            (self._sl_attack, defaults.attack_ms),
            (self._sl_smooth, defaults.smoothing_ms),
            (self._sl_gamma, defaults.gamma),
            (self._sl_sat, defaults.saturation),
            (self._sl_cct, defaults.color_temp_k),
            (self._sl_white, defaults.white_extract_amount),
            (self._sl_amber, defaults.amber_extract_amount),
        ):
            slider.set_value(value)
        self._emit_look()

    # ------------------------------------------------------------------
    # Right-Click Context Menu on Zones
    # ------------------------------------------------------------------

    def _selected_zone(self) -> Zone | None:
        if not self._zones:
            return None
        for z in self._zones:
            if z.id == self._selected_zone_id:
                return z
        return self._zones[0]

    def _sync_canvas_fixture_badges(self) -> None:
        zf_map: dict[str, list[str]] = {}
        for fx in self._fixtures:
            if fx.zone_id:
                zf_map.setdefault(fx.zone_id, []).append(fx.name)
        self.canvas.set_zone_fixtures(zf_map)

    def _build_zone_context_menu(self, zone_id: str) -> QMenu:
        """Construct the context menu for the selected zone (or empty canvas)."""
        menu = QMenu(self)
        menu.setAccessibleName("Selected zone context menu")

        zone: Zone | None = None
        if zone_id:
            self._selected_zone_id = zone_id
            for z in self._zones:
                if z.id == zone_id:
                    zone = z
                    break

        if zone is not None:
            # 1. Projected Color preview header
            col_f = self._latest_zone_colors.get(zone.id, (0.0, 0.0, 0.0))
            r = int(round(max(0.0, min(1.0, col_f[0])) * 255))
            g = int(round(max(0.0, min(1.0, col_f[1])) * 255))
            b = int(round(max(0.0, min(1.0, col_f[2])) * 255))
            hex_s = f"#{r:02X}{g:02X}{b:02X}"

            hdr_widget = QWidget(menu)
            hdr_widget.setStyleSheet("background: transparent;")
            hdr_lay = QHBoxLayout(hdr_widget)
            hdr_lay.setContentsMargins(8, 6, 8, 6)
            hdr_lay.setSpacing(10)

            swatch = QFrame()
            swatch.setFixedSize(36, 36)
            swatch.setStyleSheet(
                f"background-color: {hex_s}; border: 1px solid #4a4a4a; border-radius: 6px;"
            )
            meta_lay = QVBoxLayout()
            meta_lay.setSpacing(1)
            lbl_title = QLabel(f"Zone · {zone.name}")
            lbl_title.setStyleSheet("color: #e5e5e5; font-size: 13px; font-weight: 700; background: transparent;")
            lbl_hex = QLabel(f"{hex_s}  RGB({r}, {g}, {b})")
            lbl_hex.setStyleSheet(
                "color: #b3b3b3; font-family: 'JetBrains Mono', monospace; font-size: 12px; background: transparent;"
            )
            meta_lay.addWidget(lbl_title)
            meta_lay.addWidget(lbl_hex)
            hdr_lay.addWidget(swatch)
            hdr_lay.addLayout(meta_lay, stretch=1)

            wa_hdr = QWidgetAction(menu)
            wa_hdr.setDefaultWidget(hdr_widget)
            menu.addAction(wa_hdr)

            # 2. Inline rename field
            name_widget = QWidget(menu)
            name_widget.setStyleSheet("background: transparent;")
            nw_lay = QHBoxLayout(name_widget)
            nw_lay.setContentsMargins(8, 4, 8, 4)
            nw_lay.setSpacing(6)
            name_lbl = QLabel("Name:")
            name_lbl.setStyleSheet("color: #b3b3b3; font-size: 13px; background: transparent;")
            name_edit = QLineEdit(zone.name)
            name_edit.setMinimumWidth(160)
            name_edit.setPlaceholderText("Zone name...")
            key_filter = _MenuKeyDismissFilter(menu, close_on_enter=True)
            name_edit.installEventFilter(key_filter)

            def _on_name(text: str, zid: str = zone.id, title_lbl: QLabel = lbl_title) -> None:
                for z in self._zones:
                    if z.id == zid:
                        z.name = text.strip() or "Zone"
                        title_lbl.setText(f"Zone · {z.name}")
                        break
                self.canvas.set_zones(self._zones)
                self.zonesChanged.emit(list(self._zones))

            name_edit.textChanged.connect(_on_name)
            nw_lay.addWidget(name_lbl)
            nw_lay.addWidget(name_edit, stretch=1)
            wa_name = QWidgetAction(menu)
            wa_name.setDefaultWidget(name_widget)
            menu.addAction(wa_name)

            # 3. Edge Softness slider
            feather_widget = QWidget(menu)
            feather_widget.setStyleSheet("background: transparent;")
            fw_lay = QVBoxLayout(feather_widget)
            fw_lay.setContentsMargins(8, 4, 8, 6)
            fw_lay.setSpacing(3)
            ft_top = QHBoxLayout()
            ft_lbl = QLabel("Edge Softness")
            ft_lbl.setStyleSheet("color: #e5e5e5; font-size: 13px; background: transparent;")
            ft_val = QLabel(f"{int(round(zone.feather * 100))}%")
            set_style(ft_val, 
                "color: #1ed760; font-family: 'JetBrains Mono', monospace; font-size: 13px; font-weight: 600; background: transparent;"
            )
            ft_top.addWidget(ft_lbl)
            ft_top.addStretch(1)
            ft_top.addWidget(ft_val)
            ft_slider = QSlider(Qt.Orientation.Horizontal)
            ft_slider.setRange(0, 20)
            ft_slider.setValue(int(round(zone.feather * 20)))
            ft_slider.setMinimumWidth(200)
            ft_slider.installEventFilter(_MenuKeyDismissFilter(menu))

            def _on_feather(raw: int, zid: str = zone.id, val_lbl: QLabel = ft_val) -> None:
                val = raw * 0.05
                val_lbl.setText(f"{int(round(val * 100))}%")
                self._apply_zone_feather(zid, val)

            ft_slider.valueChanged.connect(_on_feather)
            fw_lay.addLayout(ft_top)
            fw_lay.addWidget(ft_slider)
            wa_feather = QWidgetAction(menu)
            wa_feather.setDefaultWidget(feather_widget)
            menu.addAction(wa_feather)

            menu.addSeparator()

            # 4. Shape toggle actions
            shape_group = QActionGroup(menu)
            shape_group.setExclusive(True)
            act_rect = QAction("Shape: Rectangle", menu)
            act_rect.setCheckable(True)
            act_rect.setChecked(zone.shape != "circle")
            act_rect.triggered.connect(lambda _, zid=zone.id: self._set_zone_shape(zid, "rect"))
            act_circle = QAction("Shape: Circle", menu)
            act_circle.setCheckable(True)
            act_circle.setChecked(zone.shape == "circle")
            act_circle.triggered.connect(lambda _, zid=zone.id: self._set_zone_shape(zid, "circle"))
            shape_group.addAction(act_rect)
            shape_group.addAction(act_circle)
            menu.addAction(act_rect)
            menu.addAction(act_circle)

            # 5. Assigned Fixtures submenu
            fx_menu = menu.addMenu("Assigned Fixtures")
            if not self._fixtures:
                empty_act = QAction("No fixtures patched", fx_menu)
                empty_act.setEnabled(False)
                fx_menu.addAction(empty_act)
            else:
                zone_names = {z.id: z.name for z in self._zones}
                for fx in self._fixtures:
                    tag = ""
                    if fx.zone_id and fx.zone_id != zone.id:
                        tag = f"  [{zone_names.get(fx.zone_id, 'Other')}]"
                    act_fx = QAction(f"{fx.name} (U{fx.universe}:{fx.address:03d}){tag}", fx_menu)
                    act_fx.setCheckable(True)
                    act_fx.setChecked(fx.zone_id == zone.id)
                    act_fx.toggled.connect(
                        lambda checked, fid=fx.id, zid=zone.id: self._on_fixture_toggled(fid, zid, checked)
                    )
                    fx_menu.addAction(act_fx)

            menu.addSeparator()

        # Always available: Add Zone, Layout presets submenu, Delete Zone
        act_add = QAction("+ Add Zone", menu)
        act_add.triggered.connect(self._add_zone)
        menu.addAction(act_add)

        if zone is not None:
            act_del = QAction("Delete Zone", menu)
            act_del.setEnabled(len(self._zones) > 1)
            act_del.triggered.connect(lambda _, zid=zone.id: self._remove_zone(zid))
            menu.addAction(act_del)

        preset_menu = menu.addMenu("Apply Zone Layout")
        for pname in ZONE_PRESET_NAMES:
            act_p = QAction(pname, preset_menu)
            act_p.triggered.connect(lambda _, n=pname: self._apply_zone_preset(n))
            preset_menu.addAction(act_p)

        return menu

    def _show_zone_context_menu(self, zone_id: str, global_pos: object) -> None:
        if self._active_zone_menu is not None:
            self._active_zone_menu.close()

        pos = global_pos if isinstance(global_pos, QPoint) else QPoint(0, 0)
        menu = self._build_zone_context_menu(zone_id)
        menu.adjustSize()
        size = menu.sizeHint()
        screen = QGuiApplication.screenAt(pos) or self.screen()
        if screen is not None:
            pos = clamp_popup_position(pos, size, screen.availableGeometry(), margin=6)
        self._active_zone_menu = menu
        menu.aboutToHide.connect(lambda: setattr(self, "_active_zone_menu", None))
        menu.popup(pos)

    def _on_fixture_toggled(self, fixture_id: str, zone_id: str, checked: bool) -> None:
        target_zone = zone_id if checked else None
        for fx in self._fixtures:
            if fx.id == fixture_id:
                fx.zone_id = target_zone
                break
        self._sync_canvas_fixture_badges()
        self.fixtureZoneAssigned.emit(fixture_id, target_zone)

    def _set_zone_shape(self, zone_id: str, shape: str) -> None:
        for z in self._zones:
            if z.id == zone_id:
                z.shape = "circle" if shape == "circle" else "rect"
                break
        self.canvas.set_zones(self._zones)
        self.zonesChanged.emit(list(self._zones))

    def _apply_zone_feather(self, zone_id: str, value: float) -> None:
        updated: list[Zone] = []
        for z in self._zones:
            if z.id == zone_id:
                updated.append(Zone(z.id, z.name, z.x, z.y, z.w, z.h, feather=value, shape=z.shape).clamped())
            else:
                updated.append(z)
        self._zones = updated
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

    def _apply_zone_preset(self, preset_name: str | None = None) -> None:
        name = preset_name if preset_name else self._cmb_zone_preset.currentText()
        if preset_name:
            idx = self._cmb_zone_preset.findText(preset_name)
            if idx >= 0:
                self._cmb_zone_preset.setCurrentIndex(idx)
        self._zones = build_zone_preset(name)
        self._selected_zone_id = self._zones[0].id if self._zones else None
        self.canvas.set_zones(self._zones)
        self.canvas.set_selected_zone(self._selected_zone_id)
        self._sync_canvas_fixture_badges()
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
            feather=0.35,
            shape="rect",
        ).clamped()
        self._zones.append(z)
        self._selected_zone_id = z.id
        self.canvas.set_zones(self._zones)
        self.canvas.set_selected_zone(z.id)
        self._sync_canvas_fixture_badges()
        self.zonesChanged.emit(list(self._zones))

    def _remove_zone(self, zone_id: str | None = None) -> None:
        if len(self._zones) <= 1:
            return
        target = zone_id or self._selected_zone_id
        if target:
            self._zones = [z for z in self._zones if z.id != target]
        else:
            self._zones.pop()
        self._selected_zone_id = self._zones[0].id if self._zones else None
        self.canvas.set_zones(self._zones)
        self.canvas.set_selected_zone(self._selected_zone_id)
        self._sync_canvas_fixture_badges()
        self.zonesChanged.emit(list(self._zones))

    def _emit_look(self) -> None:
        self._look = LookSettings(
            global_mode=str(self._cmb_mode.currentData()),
            dominant_count=int(self._spin_dom.value()),
            color_stability=self._sl_stability.value(),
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

    def _apply_look_controls(self, look: LookSettings) -> None:
        idx = self._cmb_mode.findData(look.global_mode)
        self._cmb_mode.blockSignals(True)
        self._cmb_mode.setCurrentIndex(max(0, idx))
        self._cmb_mode.blockSignals(False)

        self._spin_dom.blockSignals(True)
        self._spin_dom.setValue(look.dominant_count)
        self._spin_dom.blockSignals(False)

        self._sl_stability.set_value(look.color_stability)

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

    def current_look(self) -> LookSettings:
        return LookSettings(**self._look.__dict__)

    def current_zones(self) -> list[Zone]:
        return [z.clamped() for z in self._zones]

    def set_fixtures(self, fixtures: list[Fixture]) -> None:
        self._fixtures = list(fixtures)
        self._sync_canvas_fixture_badges()

    def set_zone_scope(self, zones: list[Zone], using_global: bool, slide_title: str = "", in_slides_mode: bool = True) -> None:
        """Display and edit either Global Zones or the active slide's custom zones."""
        self._editing_slide_custom = not using_global
        self._active_slide_title = slide_title
        self._zones = [z.clamped() for z in zones]
        if self._selected_zone_id not in {z.id for z in self._zones}:
            self._selected_zone_id = self._zones[0].id if self._zones else None

        self.canvas.set_zones(self._zones)
        self.canvas.set_selected_zone(self._selected_zone_id)
        self._sync_canvas_fixture_badges()

        self._btn_scope_global.setVisible(in_slides_mode)
        self._btn_scope_custom.setVisible(in_slides_mode)
        self._btn_scope_global.setChecked(using_global)
        self._btn_scope_custom.setChecked(not using_global)

        if not in_slides_mode or using_global:
            set_style(self._scope_dot, "color: #1db954; font-size: 13px; background: transparent;")
            self._scope_lbl.setText("Editing: Global Zones (shared across slides & videos)")
        else:
            title = slide_title or "Active Slide"
            self._scope_dot.setStyleSheet("color: #f59e0b; font-size: 13px; background: transparent;")
            self._scope_lbl.setText(f"Editing: Custom Zones for '{title}'")

    def set_analysis_scope(
        self,
        look: LookSettings,
        using_global: bool,
        slide_title: str = "",
        in_slides_mode: bool = True,
    ) -> None:
        """Display and edit either Global Analysis or the active slide's custom analysis settings."""
        self._editing_analysis_custom = not using_global
        self._apply_look_controls(look)

        self._btn_an_global.setVisible(in_slides_mode)
        self._btn_an_custom.setVisible(in_slides_mode)
        self._btn_an_global.setChecked(using_global)
        self._btn_an_custom.setChecked(not using_global)

        if not in_slides_mode or using_global:
            self._an_scope_lbl.setText("Editing: Global Analysis (shared across slides & videos)")
            self._analysis_scope_badge.setText("GLOBAL")
            set_style(self._analysis_scope_badge, 
                "background: rgba(29, 185, 84, 0.16); color: #1ed760; border: 1px solid #1db954; "
                "border-radius: 8px; padding: 1px 7px; font-size: 11px; font-weight: 700;"
            )
        else:
            title = slide_title or "Active Slide"
            self._an_scope_lbl.setText(f"Editing: Custom Analysis for '{title}'")
            self._analysis_scope_badge.setText("SLIDE")
            self._analysis_scope_badge.setStyleSheet(
                "background: rgba(245, 158, 11, 0.18); color: #fbbf24; border: 1px solid #f59e0b; "
                "border-radius: 8px; padding: 1px 7px; font-size: 11px; font-weight: 700;"
            )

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
        self._sync_canvas_fixture_badges()
        self._apply_look_controls(look)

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
        else:
            self._latest_zone_colors = {}
            self.palette_bar.set_palette([], [])
            self._meter_luma.setValue(0)
            self._meter_motion.setValue(0)

        self.swatch_monitor.set_swatches(snap.swatches)
        self._btn_play.setText("Pause" if snap.playing else "Play")

        if snap.video_error:
            if self._err_label.text() != snap.video_error:
                self._err_label.setText(snap.video_error)
            if not self._err_banner.isVisible():
                self._err_banner.setVisible(True)
        elif self._err_banner.isVisible():
            self._err_banner.setVisible(False)

        if snap.source_mode == "slides":
            self._scrub.setEnabled(False)
            self._scrub.blockSignals(True)
            self._scrub.setRange(0, max(1, int(snap.slide_duration_s * 10)))
            self._scrub.setValue(int(snap.slide_elapsed_s * 10))
            self._scrub.blockSignals(False)
            self._time_lbl.setText(f"SLIDE {snap.active_slide_index + 1}/{max(1, snap.slide_count)}")
            self._fps_lbl.setText(
                f"Slides {snap.video_fps:4.1f} | Analysis {snap.analysis_fps:4.1f} | Output {snap.output_fps:4.1f} fps"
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
                f"Video {snap.video_fps:4.1f} | Analysis {snap.analysis_fps:4.1f} | Output {snap.output_fps:4.1f} fps"
            )
