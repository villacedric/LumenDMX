"""Main lighting-console window with top-bar navigation, per-slide zones & analysis, Slides save/load, and state persistence."""

from __future__ import annotations

import copy
from pathlib import Path

from PySide6.QtCore import Qt, QTimer, QUrl
from PySide6.QtGui import QIcon, QKeySequence, QPainter, QPixmap, QShortcut
from PySide6.QtWidgets import (
    QAbstractSpinBox,
    QApplication,
    QComboBox,
    QButtonGroup,
    QCheckBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QKeySequenceEdit,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QStackedWidget,
    QStatusBar,
    QVBoxLayout,
    QWidget,
)

from ..demo_video import generate_video
from ..engine import LightingEngine
from ..models import (
    LookSettings,
    ProjectConfig,
    SlideDeckData,
    Zone,
    load_app_state,
    save_app_state,
)
from ..paths import app_data_dir, app_state_path, presets_dir, resource_path, slides_dir
from .control_bar import ControlBar
from .fixtures_tab import FixturesTab
from .history import History
from .output_tab import OutputTab
from .override_panel import OverridePanel
from .show_view import ShowView
from .simple_desk_tab import SimpleDeskTab
from .slides_tab import SlidesTab
from .theme import GLASS_QSS, is_glass, paint_backdrop, retheme, set_glass, whiten
from .video_tab import VideoTab


class _OptionalAudioPlayer:
    """Best-effort audio playback & mute sync via QtMultimedia (degrades gracefully)."""

    def __init__(self) -> None:
        self._player = None
        self._audio = None
        self._muted = False
        self._available = False
        try:
            from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer

            self._audio = QAudioOutput()
            self._audio.setVolume(0.85)
            self._player = QMediaPlayer()
            self._player.setAudioOutput(self._audio)
            self._available = True
        except Exception:
            self._available = False

    def load(self, path: str) -> None:
        if not self._available or self._player is None:
            return
        try:
            self._player.setSource(QUrl.fromLocalFile(str(Path(path).resolve())))
            self._player.pause()
        except Exception:
            pass

    def play(self) -> None:
        if not self._available or self._player is None:
            return
        try:
            self._player.play()
        except Exception:
            pass

    def pause(self) -> None:
        if not self._available or self._player is None:
            return
        try:
            self._player.pause()
        except Exception:
            pass

    def seek_ms(self, ms: int) -> None:
        if not self._available or self._player is None:
            return
        try:
            self._player.setPosition(max(0, int(ms)))
        except Exception:
            pass

    def set_speed(self, rate: float) -> None:
        if not self._available or self._player is None:
            return
        try:
            self._player.setPlaybackRate(max(0.25, min(4.0, float(rate))))
        except Exception:
            pass

    def set_muted(self, muted: bool) -> None:
        self._muted = bool(muted)
        if not self._available or self._audio is None:
            return
        try:
            self._audio.setMuted(self._muted)
        except Exception:
            pass

    def stop(self) -> None:
        if not self._available or self._player is None:
            return
        try:
            self._player.stop()
        except Exception:
            pass


# Page indices 0-4 are the working screens; SHOW_PAGE is the operator screen.
NAV_LABELS: list[str] = [
    "Slides",
    "Zones && Color",
    "Fixtures / Patch",
    "Output / DMX",
    "Simple Desk",
]
SHOW_PAGE = 5
MODES: dict[str, tuple[int, ...]] = {"Show": (SHOW_PAGE,), "Design": (0, 1), "Setup": (2, 3, 4)}

_TOP_NAV_QSS = """
QFrame#TopNav { background: #000000; border: none; border-bottom: 1px solid #242424; }
QFrame#TopNav QLabel, QFrame#ModeSwitch { background: transparent; }
QFrame#TopNav QPushButton#TopNavBtn {
    background: transparent; color: #b3b3b3; border: none; border-radius: 0;
    border-top: 3px solid transparent; border-bottom: 3px solid transparent;
    padding: 0 14px; font-size: 13px; font-weight: 600;
}
QFrame#TopNav QPushButton#TopNavBtn:hover { color: #ffffff; background: #141414; }
QFrame#TopNav QPushButton#TopNavBtn:focus { background: #1f1f1f; }
QFrame#TopNav QPushButton#TopNavBtn:checked { color: #ffffff; border-bottom-color: #1db954; }
"""


_GLASS_NAV_QSS = """
QFrame#TopNav { background: transparent; border: none; }
QFrame#ModeSwitch {
    background: rgba(255,255,255,26); border: 1px solid rgba(255,255,255,50);
    border-top-color: rgba(255,255,255,95); border-radius: 23px;
}
QFrame#TopNav QPushButton#TopNavBtn {
    border: none; border-radius: 18px; padding: 0 24px; color: #ffffff;
    min-height: 36px; max-height: 36px; background: transparent;
}
QFrame#TopNav QPushButton#TopNavBtn:hover { background: rgba(255,255,255,30); }
QFrame#TopNav QPushButton#TopNavBtn:focus { background: transparent; border: 1px solid rgba(255,255,255,90); }
QFrame#TopNav QPushButton#TopNavBtn:checked { background: rgba(255,255,255,66); }
QFrame#TopNav QPushButton { border-radius: 20px; min-height: 26px; padding: 6px 18px; }
"""


class _PageStack(QStackedWidget):
    """Stack whose height follows the page on screen, not the tallest hidden one."""

    def hasHeightForWidth(self) -> bool:
        # QStackedLayout would report the largest height over all pages.
        return False


class MainWindow(QMainWindow):
    """Top-level minimalist Spotify-inspired Light Slide desktop console."""

    def __init__(
        self,
        initial_video: str = "",
        state_path: str | Path | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._hotkeys: dict[str, QShortcut] = {}
        self.setWindowTitle("Light Slide")
        self.resize(1320, 840)
        self.setMinimumSize(1020, 680)
        icon_file = resource_path("assets/lumen_dmx_icon.png")
        if icon_file.exists():
            self.setWindowIcon(QIcon(str(icon_file)))

        self._state_path = Path(state_path) if state_path is not None else app_state_path()
        self._project, self._restored_state = load_app_state(self._state_path)
        self._closed = False
        self._save_timer = QTimer(self)
        self._save_timer.setSingleShot(True)
        self._save_timer.setInterval(500)
        self._save_timer.timeout.connect(self._persist_state)

        self._last_loop_event = 0
        self._last_synced_slide_idx = -1
        self._last_synced_using_global = True
        self._last_synced_using_global_analysis = True
        self._audio = _OptionalAudioPlayer()

        self._engine = LightingEngine(self._project)
        self._mode_page = {mode: pages[0] for mode, pages in MODES.items()}
        self._show_stale = False
        self._backdrop: QPixmap | None = None

        self._build_ui()
        self._wire_signals()
        self._setup_shortcuts()
        self._sync_analyzer_scope()
        self._history = History(self._collect_project())
        self.switch_page(SHOW_PAGE)

        app = QApplication.instance()
        if app is not None:
            app.aboutToQuit.connect(self._flush_pending_save)

        self._engine.start()

        # Poll engine snapshots on the GUI thread at ~30 FPS.
        self._poll_timer = QTimer(self)
        self._poll_timer.setInterval(33)
        self._poll_timer.timeout.connect(self._on_tick)
        self._poll_timer.start()

        if initial_video:
            self._load_video_path(initial_video)
        elif (
            self._restored_state
            and self._project.source_mode == "video_file"
            and self._project.video_path
            and Path(self._project.video_path).exists()
        ):
            self._load_video_path(self._project.video_path)

    def _build_top_nav(self) -> QFrame:
        nav = QFrame()
        nav.setObjectName("TopNav")
        nav.setFixedHeight(56)
        nav.setStyleSheet(_TOP_NAV_QSS)
        row = QHBoxLayout(nav)
        row.setContentsMargins(18, 0, 18, 0)
        row.setSpacing(2)

        brand = QLabel("Light Slide")
        brand.setObjectName("AppBrand")
        brand.setToolTip("Slides to DMX")
        dot = QLabel("●")
        dot.setObjectName("BrandDot")
        row.addWidget(brand)
        row.addSpacing(2)
        row.addWidget(dot)
        row.addSpacing(20)
        self._nav_row = row
        self._centre_index = row.count()
        row.addStretch(0)  # stretched by the glass theme to centre the mode switch
        switch = QFrame()
        switch.setObjectName("ModeSwitch")
        switch_row = self._switch_row = QHBoxLayout(switch)
        switch_row.setContentsMargins(0, 0, 0, 0)
        switch_row.setSpacing(2)
        row.addWidget(switch, alignment=Qt.AlignmentFlag.AlignVCenter)

        self._mode_group = QButtonGroup(self)
        self._mode_group.setExclusive(True)
        self._mode_buttons: dict[str, QPushButton] = {}
        for mode in MODES:
            btn = QPushButton(mode)
            btn.setObjectName("TopNavBtn")
            btn.setCheckable(True)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setFixedHeight(55)
            btn.clicked.connect(lambda _=False, m=mode: self.switch_page(self._mode_page[m]))
            self._mode_group.addButton(btn)
            self._mode_buttons[mode] = btn
            switch_row.addWidget(btn)

        row.addStretch(1)

        self._btn_lock = QPushButton("Lock Show")
        self._btn_lock.setCheckable(True)
        self._btn_lock.setToolTip("Stay on the Show screen so nothing can be edited by accident")
        self._btn_undo = QPushButton("Undo")
        self._btn_undo.setToolTip("Undo the last edit (Ctrl+Z / Cmd+Z). Redo with Ctrl+Shift+Z / Cmd+Shift+Z")
        self._btn_load_slides = QPushButton("Load Slides...")
        self._btn_save_slides = QPushButton("Save Slides...")
        for button in (self._btn_lock, self._btn_undo, self._btn_load_slides, self._btn_save_slides):
            row.addWidget(button)
            row.addSpacing(6)
        return nav

    def _build_ui(self) -> None:
        central = QWidget()
        shell = self._shell = QVBoxLayout(central)
        shell.setContentsMargins(0, 0, 0, 0)
        shell.setSpacing(0)

        # ---- Top Navigation Bar ----
        self._top_nav = self._build_top_nav()
        shell.addWidget(self._top_nav)

        # ---- Second row: screens within the current mode ----
        self._sub_nav = QFrame()
        self._sub_nav.setObjectName("TopNav")
        self._sub_nav.setStyleSheet(_TOP_NAV_QSS)
        sub = QHBoxLayout(self._sub_nav)
        sub.setContentsMargins(18, 0, 18, 0)
        self._nav_group = QButtonGroup(self)
        self._nav_group.setExclusive(True)
        self._nav_buttons: list[QPushButton] = []
        for idx, text in enumerate(NAV_LABELS):
            btn = QPushButton(text)
            btn.setObjectName("TopNavBtn")
            btn.setCheckable(True)
            btn.setFixedHeight(40)
            self._nav_group.addButton(btn, idx)
            self._nav_buttons.append(btn)
            sub.addWidget(btn)
        sub.addStretch(1)
        shell.addWidget(self._sub_nav)

        self.stack = _PageStack()
        self.slides_tab = SlidesTab(
            self._project.slides,
            auto_advance=self._project.auto_advance,
            sequence_loop=self._project.sequence_loop,
            fixtures=self._project.fixtures,
            color_presets=self._project.color_presets,
        )
        self.video_tab = VideoTab(
            self._project.zones,
            self._project.look,
            fixtures=self._project.fixtures,
        )
        self.video_tab.apply_config(
            self._project.zones,
            self._project.look,
            loop=self._project.loop,
            speed=self._project.playback_speed,
            muted=self._project.muted,
        )
        self.fixtures_tab = FixturesTab(self._project.fixtures, self._project.zones)
        self.output_tab = OutputTab(self._project.output)
        self.simple_desk_tab = SimpleDeskTab(
            self._project.fixtures, self._project.manual_overrides
        )

        self.stack.addWidget(self.slides_tab)
        self.stack.addWidget(self.video_tab)
        self.stack.addWidget(self.fixtures_tab)
        self.stack.addWidget(self.output_tab)
        self.stack.addWidget(self.simple_desk_tab)
        self.show_view = ShowView(self._project.slides)
        self.stack.addWidget(self.show_view)
        # Short windows scroll the screen instead of squashing it or hiding the control bar.
        screen = QScrollArea()
        screen.setWidgetResizable(True)
        screen.setFrameShape(QFrame.Shape.NoFrame)
        holder = QWidget()
        holder_layout = QVBoxLayout(holder)
        holder_layout.setContentsMargins(0, 0, 0, 0)
        holder_layout.addWidget(self.stack)
        screen.setWidget(holder)
        shell.addWidget(screen, stretch=1)

        self.override_panel = OverridePanel(self._project.fixtures, self._project.manual_overrides)
        self.override_panel.setVisible(False)
        shell.addWidget(self.override_panel)
        self.control_bar = ControlBar(self._project.grand_master)
        self.control_bar.set_override_count(len(self._project.manual_overrides))
        self._btn_quick_play = self.control_bar.btn_play
        self._status_pill = self.control_bar.status_pill
        self._top_fps = self.control_bar.lbl_fps
        self._btn_blackout = self.control_bar.btn_blackout
        shell.addWidget(self.control_bar)
        self.setCentralWidget(central)

        status = QStatusBar()
        msg = (
            "Restored saved configuration."
            if self._restored_state
            else "Ready. Click a slide or press its number to send it live. Edit in Design, patch in Setup."
        )
        status.showMessage(msg)
        self.chk_glass = QCheckBox("Glass theme")
        status.addPermanentWidget(self.chk_glass)
        self.setStatusBar(status)
        status.setContentsMargins(8, 0, 14, 2)  # clear of rounded window corners
        # macOS otherwise lays styled checkboxes out narrower than they are drawn,
        # so one label runs into the next control.
        for check in self.findChildren(QCheckBox):
            check.setAttribute(Qt.WidgetAttribute.WA_LayoutUsesWidgetRect)
        self.chk_glass.setChecked(self._project.ui_theme == "glass")
        self._apply_theme(self.chk_glass.isChecked())
        self.chk_glass.toggled.connect(self._on_glass_toggled)

    def _apply_theme(self, glass: bool) -> None:
        set_glass(glass)
        self.setStyleSheet(GLASS_QSS if glass else "")
        nav_qss = whiten(_TOP_NAV_QSS + _GLASS_NAV_QSS) if glass else _TOP_NAV_QSS
        self._top_nav.setStyleSheet(nav_qss)
        self._sub_nav.setStyleSheet(nav_qss)
        self.slides_tab.refresh_theme()
        self.show_view.refresh_theme()
        self.override_panel.refresh_theme()
        self.fixtures_tab.refresh_theme()
        retheme(self)

        # Glass floats the bars off the window edges and centres the mode switch.
        self._shell.setContentsMargins(*((18, 0, 18, 0) if glass else (0, 0, 0, 0)))
        self._shell.setSpacing(3 if glass else 0)
        self._nav_row.setContentsMargins(*((0, 0, 0, 0) if glass else (18, 0, 18, 0)))
        self._nav_row.setStretch(self._centre_index, 1 if glass else 0)
        self._switch_row.setContentsMargins(*((4, 4, 4, 4) if glass else (0, 0, 0, 0)))
        for button in self._mode_buttons.values():
            if glass:
                button.setMinimumHeight(36)
                button.setMaximumHeight(36)
            else:
                button.setFixedHeight(55)
        self.control_bar.btn_prev.setText("Prev" if glass else "◀ Prev")
        self.control_bar.btn_next.setText("Next" if glass else "Next ▶")
        self.control_bar.set_override_count(len(self._project.manual_overrides))
        self.update()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        # Taller windows get longer faders.
        self.override_panel.setFixedHeight(max(270, min(380, int(self.height() * 0.34))))

    def paintEvent(self, event) -> None:
        if not is_glass():
            super().paintEvent(event)
            return
        # The gradients are drawn once per window size, then only copied.
        if self._backdrop is None or self._backdrop.size() != self.size():
            self._backdrop = QPixmap(self.size())
            cache_painter = QPainter(self._backdrop)
            paint_backdrop(cache_painter, self.width(), self.height())
            cache_painter.end()
        QPainter(self).drawPixmap(event.rect(), self._backdrop, event.rect())

    def _on_glass_toggled(self, glass: bool) -> None:
        self._project.ui_theme = "glass" if glass else "dark"
        self._apply_theme(glass)
        self._schedule_save()

    def switch_page(self, index: int) -> None:
        idx = max(0, min(self.stack.count() - 1, index))
        if self._btn_lock.isChecked():
            idx = SHOW_PAGE
        mode = next(m for m, pages in MODES.items() if idx in pages)
        self._mode_page[mode] = idx
        self._mode_buttons[mode].setChecked(True)
        self._sub_nav.setVisible(len(MODES[mode]) > 1)
        for i, button in enumerate(self._nav_buttons):
            button.setVisible(i in MODES[mode])
        if idx == SHOW_PAGE and self._show_stale:
            self._refresh_show_view()
        self.stack.setCurrentIndex(idx)
        # Only the screen being shown decides how tall the scrollable area must be.
        for i in range(self.stack.count()):
            policy = QSizePolicy.Policy.Preferred if i == idx else QSizePolicy.Policy.Ignored
            self.stack.widget(i).setSizePolicy(policy, policy)
        self.stack.updateGeometry()
        # Hidden tabs are not updated, so refresh the new one straight away.
        if hasattr(self, "_engine"):
            self._update_visible_tab(self._engine.get_snapshot())
        if 0 <= idx < len(self._nav_buttons):
            self._nav_buttons[idx].setChecked(True)

    def _wire_signals(self) -> None:
        self._nav_group.idClicked.connect(self.switch_page)

        # Top-bar saved slides
        self._btn_load_slides.clicked.connect(self._load_slides_dialog)
        self._btn_save_slides.clicked.connect(self._save_slides_dialog)
        self._btn_quick_play.clicked.connect(self._on_play_toggled)
        self._btn_blackout.toggled.connect(self._set_blackout)

        # Slides tab
        self.slides_tab.slidesChanged.connect(self._on_slides_changed)
        self.slides_tab.slideTriggered.connect(self._on_slide_triggered)
        self.slides_tab.hotkeyNotice.connect(lambda text: self.statusBar().showMessage(text))
        self.slides_tab.slideOrderChanged.connect(self._on_slide_order_changed)
        self.slides_tab.presetsChanged.connect(self._on_presets_changed)
        self.show_view.slideTriggered.connect(self._fire_slide)
        self.control_bar.prevRequested.connect(self._on_prev_slide)
        self.control_bar.nextRequested.connect(self._on_next_slide)
        self.control_bar.btn_override.toggled.connect(self.override_panel.setVisible)
        self.control_bar.btn_override.toggled.connect(self.show_view.set_compact)
        self.override_panel.overrideChanged.connect(self._on_panel_override)
        self.override_panel.releaseAllRequested.connect(self._on_release_all)
        self._btn_lock.toggled.connect(self._on_lock_toggled)
        self._btn_undo.clicked.connect(self.undo)
        self.slides_tab.autoAdvanceChanged.connect(self._on_auto_advance_changed)
        self.slides_tab.loopChanged.connect(self._on_seq_loop_changed)
        self.slides_tab.useSlidesModeRequested.connect(self._on_use_slides_mode)
        self.slides_tab.editSlideZonesRequested.connect(self._on_edit_slide_zones)
        self.slides_tab.editSlideAnalysisRequested.connect(self._on_edit_slide_analysis)
        self.control_bar.grandMasterChanged.connect(self._on_grand_master_changed)

        # Video / Analyzer tab
        self.video_tab.openVideoRequested.connect(self._open_video_dialog)
        self.video_tab.videoDropped.connect(self._load_video_path)
        self.video_tab.generateDemoRequested.connect(self._generate_and_load_demo)
        self.video_tab.playToggled.connect(self._on_play_toggled)
        self.video_tab.seekRequested.connect(self._on_seek)
        self.video_tab.loopChanged.connect(self._on_loop_changed)
        self.video_tab.speedChanged.connect(self._on_speed_changed)
        self.video_tab.muteChanged.connect(self._on_mute_changed)
        self.video_tab.lookChanged.connect(self._on_look_changed)
        self.video_tab.zonesChanged.connect(self._on_zones_changed)
        self.video_tab.fixtureZoneAssigned.connect(self._on_fixture_zone_assigned)
        self.video_tab.slideZoneScopeToggled.connect(self._on_slide_zone_scope_toggled)
        self.video_tab.slideAnalysisScopeToggled.connect(self._on_slide_analysis_scope_toggled)

        # Fixtures tab
        self.fixtures_tab.fixturesChanged.connect(self._on_fixtures_changed)

        # Output tab
        self.output_tab.connectRequested.connect(self._on_output_connect)
        self.output_tab.disconnectRequested.connect(self._on_output_disconnect)
        self.output_tab.settingsChanged.connect(self._on_output_settings_changed)

        # Simple Desk tab
        self.simple_desk_tab.overrideChanged.connect(self._on_desk_override)
        self.simple_desk_tab.clearOverridesRequested.connect(self._on_clear_overrides)
        self.simple_desk_tab.blackoutToggled.connect(self._set_blackout)

    def _is_typing(self) -> bool:
        focus = self.focusWidget()
        return isinstance(focus, (QLineEdit, QPlainTextEdit, QAbstractSpinBox, QComboBox, QKeySequenceEdit))

    def _sync_hotkeys(self) -> None:
        """Listen for the keys assigned to slides. Digits are always listened for."""
        wanted = {s.hotkey for s in self._project.slides if s.hotkey and s.hotkey not in "0123456789"}
        for key in set(self._hotkeys) - wanted:
            shortcut = self._hotkeys.pop(key)
            shortcut.setEnabled(False)
            shortcut.deleteLater()
        for key in wanted - set(self._hotkeys):
            shortcut = QShortcut(QKeySequence(key), self)
            shortcut.activated.connect(lambda k=key: self._on_slide_key(k))
            self._hotkeys[key] = shortcut

    def _on_slide_key(self, key: str, default_index: int = -1) -> None:
        if self._is_typing():
            return
        for index, slide in enumerate(self._project.slides):
            if slide.hotkey == key:
                self._fire_slide(index)
                return
        self._fire_slide(default_index)

    def _fire_slide(self, index: int) -> None:
        if 0 <= index < len(self._project.slides):
            self.slides_tab._on_card_clicked(index)

    def _on_lock_toggled(self, locked: bool) -> None:
        self._btn_lock.setText("Show Locked" if locked else "Lock Show")
        for widget in (self._mode_buttons["Design"], self._mode_buttons["Setup"],
                       self._btn_undo, self._btn_load_slides):
            widget.setEnabled(not locked)
        if locked:
            self.switch_page(SHOW_PAGE)

    def _on_slide_order_changed(self, live_index: int) -> None:
        # Follow the live slide to its new position without re-firing it.
        self._engine.set_active_slide_index(live_index)
        self._sync_analyzer_scope(slide_index=live_index)

    def _on_presets_changed(self, presets: list) -> None:
        self._project.color_presets = list(presets)
        self._schedule_save()

    def _refresh_show_view(self) -> None:
        self._show_stale = False
        self.show_view.set_slides(self.slides_tab.current_slides(), self._project.sequence_loop)

    def _mark_show_stale(self) -> None:
        # Rebuilt only when visible, so editing stays quick.
        self._show_stale = True
        self._sync_hotkeys()
        if self.stack.currentIndex() == SHOW_PAGE:
            self._refresh_show_view()

    def _on_desk_override(self, ch: int, val: object) -> None:
        self._on_override_changed(ch, val)
        self.override_panel.apply_overrides(self._project.manual_overrides)

    def _on_panel_override(self, ch: int, val: object) -> None:
        self._on_override_changed(ch, val)
        self.simple_desk_tab.apply_overrides(self._project.manual_overrides)

    def _on_release_all(self) -> None:
        self._on_clear_overrides()
        self.simple_desk_tab.apply_overrides({})

    # ------------------------------------------------------------------
    # Undo
    # ------------------------------------------------------------------

    def undo(self) -> None:
        if self._btn_lock.isChecked():
            return
        self._flush_pending_save()  # include an edit that hasn't been recorded yet
        self._restore(self._history.undo(), "Undone.", "Nothing to undo.")

    def redo(self) -> None:
        if self._btn_lock.isChecked():
            return
        self._flush_pending_save()  # a pending new edit cancels the redo
        self._restore(self._history.redo(), "Redone.", "Nothing to redo.")

    def _restore(self, state: dict | None, done: str, empty: str) -> None:
        if state is None:
            self.statusBar().showMessage(empty)
            return
        data = self._project.to_dict()
        data.update(state)
        restored = ProjectConfig.from_dict(data)
        self._project.slides = restored.slides
        self._project.zones = restored.zones
        self._project.look = restored.look
        self._project.fixtures = restored.fixtures

        self.slides_tab.restore_slides(restored.slides)
        self.video_tab.apply_config(
            restored.zones, restored.look, loop=self._project.loop,
            speed=self._project.playback_speed, muted=self._project.muted,
        )
        self.fixtures_tab.set_zones(restored.zones)
        self.fixtures_tab.apply_fixtures(restored.fixtures)
        self.video_tab.set_fixtures(restored.fixtures)
        self.slides_tab.set_fixtures(restored.fixtures)
        self.simple_desk_tab.set_fixtures(restored.fixtures)
        self.override_panel.set_fixtures(restored.fixtures)
        self._engine.update_slides(restored.slides)
        self._engine.update_zones(restored.zones)
        self._engine.update_look(restored.look)
        self._engine.update_fixtures(restored.fixtures)
        self._sync_analyzer_scope()
        self._mark_show_stale()
        self._persist_state()
        self.statusBar().showMessage(done)

    def _setup_shortcuts(self) -> None:
        QShortcut(QKeySequence(QKeySequence.StandardKey.Undo), self).activated.connect(self.undo)
        redo = QShortcut(self)
        redo.setKeys([QKeySequence("Ctrl+Shift+Z"), QKeySequence("Ctrl+Y")])  # Cmd on macOS
        redo.activated.connect(self.redo)
        QShortcut(QKeySequence(Qt.Key.Key_M), self).activated.connect(
            lambda: None if self._is_typing() else self.control_bar.btn_override.toggle()
        )
        # 1-9 fire slides 1-9 and 0 fires slide 10, unless a slide claims the digit.
        for digit in range(10):
            QShortcut(QKeySequence(str(digit)), self).activated.connect(
                lambda d=str(digit), n=(digit - 1) % 10: self._on_slide_key(d, n)
            )
        self._sync_hotkeys()
        QShortcut(QKeySequence("Ctrl+B"), self).activated.connect(
            lambda: self._btn_blackout.toggle()
        )
        QShortcut(QKeySequence(Qt.Key.Key_Space), self).activated.connect(
            lambda: None if self._is_typing() else self._on_play_toggled()
        )
        QShortcut(QKeySequence(Qt.Key.Key_Right), self).activated.connect(
            lambda: None if self._is_typing() else self._on_next_slide()
        )
        QShortcut(QKeySequence(Qt.Key.Key_Left), self).activated.connect(
            lambda: None if self._is_typing() else self._on_prev_slide()
        )

    # ------------------------------------------------------------------
    # Persistent App State (Auto-Save + Flush on Quit)
    # ------------------------------------------------------------------

    def _collect_project(self) -> ProjectConfig:
        self._project.slides = self.slides_tab.current_slides()
        self._project.fixtures = self.fixtures_tab.current_fixtures()
        self._project.output = self.output_tab.current_settings()
        self._project.manual_overrides = self.simple_desk_tab.current_overrides()
        return self._project

    def _schedule_save(self) -> None:
        if self._closed:
            return
        self._save_timer.start()

    def _persist_state(self) -> bool:
        project = self._collect_project()
        self._history.record(project)
        ok = save_app_state(project, self._state_path)
        if not ok:
            self.statusBar().showMessage(f"Warning: could not save app state to {self._state_path.name}")
        return ok

    def _flush_pending_save(self) -> None:
        if self._save_timer.isActive():
            self._save_timer.stop()
        self._persist_state()

    # ------------------------------------------------------------------
    # Per-Slide & Global Zone / Analysis Routing Helpers
    # ------------------------------------------------------------------

    def _ensure_slide_custom_zones(self, slide) -> None:
        if not slide.custom_zones:
            slide.custom_zones = [
                Zone(z.id, z.name, z.x, z.y, z.w, z.h, z.feather, z.shape).clamped()
                for z in self._project.zones
            ]

    def _ensure_slide_custom_analysis(self, slide) -> None:
        if slide.custom_analysis is None:
            slide.custom_analysis = copy.deepcopy(self._project.look)

    def _sync_analyzer_scope(self, snap=None, slide_index: int | None = None) -> None:
        if snap is None:
            snap = self._engine.get_snapshot()
        in_slides = self._project.source_mode == "slides"
        target_idx = snap.active_slide_index if slide_index is None else slide_index
        idx = max(0, min(len(self._project.slides) - 1, target_idx)) if self._project.slides else 0
        if in_slides and self._project.slides:
            sl = self._project.slides[idx]
            if not sl.use_global_zones:
                self._ensure_slide_custom_zones(sl)
                self.video_tab.set_zone_scope(
                    sl.custom_zones, using_global=False, slide_title=sl.title, in_slides_mode=True
                )
            else:
                self.video_tab.set_zone_scope(
                    self._project.zones, using_global=True, slide_title=sl.title, in_slides_mode=True
                )

            if not sl.use_global_analysis:
                self._ensure_slide_custom_analysis(sl)
                self.video_tab.set_analysis_scope(
                    sl.custom_analysis, using_global=False, slide_title=sl.title, in_slides_mode=True
                )
            else:
                self.video_tab.set_analysis_scope(
                    self._project.look, using_global=True, slide_title=sl.title, in_slides_mode=True
                )
            self._last_synced_slide_idx = idx
            self._last_synced_using_global = bool(sl.use_global_zones)
            self._last_synced_using_global_analysis = bool(sl.use_global_analysis)
            return

        self.video_tab.set_zone_scope(
            self._project.zones, using_global=True, slide_title="", in_slides_mode=False
        )
        self.video_tab.set_analysis_scope(
            self._project.look, using_global=True, slide_title="", in_slides_mode=False
        )

    # ------------------------------------------------------------------
    # Slide Deck Slots
    # ------------------------------------------------------------------

    def _on_slides_changed(self, slides: list) -> None:
        for i, s in enumerate(slides):
            if not s.use_global_zones and not s.custom_zones:
                self._ensure_slide_custom_zones(s)
                self.slides_tab.update_slide_zones(i, False, s.custom_zones)
            if not s.use_global_analysis and s.custom_analysis is None:
                self._ensure_slide_custom_analysis(s)
                self.slides_tab.update_slide_analysis(i, False, s.custom_analysis)
        structural = [s.id for s in slides] != [s.id for s in self._project.slides]
        self._project.slides = slides
        self._engine.update_slides(slides)
        self._sync_analyzer_scope()
        self._mark_show_stale()
        if structural:
            self._persist_state()  # its own undo step: add, delete or reorder
        else:
            self._schedule_save()

    def _on_slide_triggered(self, index: int) -> None:
        self._audio.pause()
        self._project.source_mode = "slides"
        if 0 <= index < len(self._project.slides):
            sl = self._project.slides[index]
            dirty = False
            if not sl.use_global_zones and not sl.custom_zones:
                self._ensure_slide_custom_zones(sl)
                dirty = True
            if not sl.use_global_analysis and sl.custom_analysis is None:
                self._ensure_slide_custom_analysis(sl)
                dirty = True
            if dirty:
                self._engine.update_slides(self._project.slides)
        self._engine.go_to_slide(index, trigger_transition=True)
        self._sync_analyzer_scope(slide_index=index)
        self._schedule_save()

    def _jump_to_slide_editor(self, index: int, panel_key: str) -> None:
        if 0 <= index < len(self._project.slides):
            sl = self._project.slides[index]
            if not sl.use_global_zones:
                self._ensure_slide_custom_zones(sl)
            if not sl.use_global_analysis:
                self._ensure_slide_custom_analysis(sl)
            self._engine.update_slides(self._project.slides)
            self._engine.go_to_slide(index, trigger_transition=True)
            self._project.source_mode = "slides"
            self.slides_tab.update_slide_zones(index, sl.use_global_zones, sl.custom_zones)
            self.slides_tab.update_slide_analysis(index, sl.use_global_analysis, sl.custom_analysis)
            self.video_tab.set_zone_scope(
                self._project.zones if sl.use_global_zones else sl.custom_zones,
                using_global=sl.use_global_zones,
                slide_title=sl.title,
                in_slides_mode=True,
            )
            self.video_tab.set_analysis_scope(
                self._project.look if sl.use_global_analysis else sl.custom_analysis,
                using_global=sl.use_global_analysis,
                slide_title=sl.title,
                in_slides_mode=True,
            )
        self.video_tab.select_panel(panel_key)
        self.switch_page(1)

    def _on_edit_slide_zones(self, index: int) -> None:
        self._jump_to_slide_editor(index, "zones")

    def _on_edit_slide_analysis(self, index: int) -> None:
        self._jump_to_slide_editor(index, "analysis")

    def _on_slide_zone_scope_toggled(self, use_global: bool) -> None:
        if self._project.source_mode != "slides" or not self._project.slides:
            return
        snap = self._engine.get_snapshot()
        idx = max(0, min(len(self._project.slides) - 1, snap.active_slide_index))
        sl = self._project.slides[idx]
        sl.use_global_zones = bool(use_global)
        if not use_global:
            self._ensure_slide_custom_zones(sl)
        self._engine.update_slides(self._project.slides)
        self.slides_tab.update_slide_zones(idx, sl.use_global_zones, sl.custom_zones)
        self._sync_analyzer_scope(snap)
        self._schedule_save()

    def _on_slide_analysis_scope_toggled(self, use_global: bool) -> None:
        if self._project.source_mode != "slides" or not self._project.slides:
            return
        snap = self._engine.get_snapshot()
        idx = max(0, min(len(self._project.slides) - 1, snap.active_slide_index))
        sl = self._project.slides[idx]
        sl.use_global_analysis = bool(use_global)
        if not use_global:
            self._ensure_slide_custom_analysis(sl)
        self._engine.update_slides(self._project.slides)
        self.slides_tab.update_slide_analysis(idx, sl.use_global_analysis, sl.custom_analysis)
        self._sync_analyzer_scope(snap)
        self._schedule_save()

    def _on_prev_slide(self) -> None:
        if self._project.source_mode != "slides":
            self._on_use_slides_mode()
        self._engine.prev_slide()

    def _on_next_slide(self) -> None:
        if self._project.source_mode != "slides":
            self._on_use_slides_mode()
        self._engine.next_slide()

    def _on_auto_advance_changed(self, enabled: bool) -> None:
        self._project.auto_advance = enabled
        self._engine.set_auto_advance(enabled)
        self._schedule_save()

    def _on_seq_loop_changed(self, loop: bool) -> None:
        self._project.sequence_loop = loop
        self._engine.set_sequence_loop(loop)
        self._mark_show_stale()
        self._schedule_save()

    def _on_use_slides_mode(self) -> None:
        self._audio.pause()
        self._project.source_mode = "slides"
        self._engine.set_source_mode("slides")
        self._sync_analyzer_scope()
        self._schedule_save()
        self.statusBar().showMessage("Live source switched to Slide Deck.")

    # ------------------------------------------------------------------
    # Video File & Analyzer Slots
    # ------------------------------------------------------------------

    def _open_video_dialog(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Open Video File",
            "",
            "Video Files (*.mp4 *.mov *.avi *.mkv *.webm *.m4v);;All Files (*)",
        )
        if path:
            self._load_video_path(path)

    def _load_video_path(self, path: str) -> None:
        ok, err = self._engine.load_video(path)
        if ok:
            self._project.source_mode = "video_file"
            self._project.video_path = path
            self._audio.load(path)
            self._audio.set_muted(self._project.muted)
            self._audio.set_speed(self._project.playback_speed)
            self._sync_analyzer_scope()
            self._schedule_save()
            self.statusBar().showMessage(f"Loaded video file: {Path(path).name}")
        else:
            self.statusBar().showMessage(err)

    def _generate_and_load_demo(self) -> None:
        target = app_data_dir() / "test_visuals.mp4"
        self.statusBar().showMessage("Generating demo video...")
        try:
            saved = generate_video(target, duration_s=12.0, fps=30, width=640, height=360)
        except Exception as exc:
            QMessageBox.critical(self, "Demo Video Error", f"Failed to generate test video:\n{exc}")
            self.statusBar().showMessage("Demo video generation failed.")
            return

        self._load_video_path(str(saved))
        self._engine.set_playing(True)
        self.statusBar().showMessage(f"Playing demo video: {saved.name}")

    def _on_play_toggled(self) -> None:
        playing = self._engine.toggle_play()
        if self._project.source_mode == "video_file":
            if playing:
                self._audio.play()
            else:
                self._audio.pause()

    def _on_seek(self, frame_idx: int) -> None:
        self._engine.seek_frame(frame_idx)
        snap = self._engine.get_snapshot()
        if snap.video_fps > 0:
            self._audio.seek_ms(int((frame_idx / snap.video_fps) * 1000))

    def _on_loop_changed(self, loop: bool) -> None:
        self._project.loop = loop
        self._engine.set_loop(loop)
        self._schedule_save()

    def _on_speed_changed(self, speed: float) -> None:
        self._project.playback_speed = speed
        self._engine.set_playback_speed(speed)
        self._audio.set_speed(speed)
        self._schedule_save()

    def _on_mute_changed(self, muted: bool) -> None:
        self._project.muted = muted
        self._audio.set_muted(muted)
        self._schedule_save()

    def _on_look_changed(self, look: LookSettings) -> None:
        snap = self._engine.get_snapshot()
        if self._project.source_mode == "slides" and self._project.slides:
            idx = max(0, min(len(self._project.slides) - 1, snap.active_slide_index))
            sl = self._project.slides[idx]
            if not sl.use_global_analysis:
                sl.custom_analysis = LookSettings(**look.__dict__)
                self._engine.update_slides(self._project.slides)
                self.slides_tab.update_slide_analysis(idx, False, sl.custom_analysis)
                self._schedule_save()
                return

        self._project.look = LookSettings(**look.__dict__)
        self._engine.update_look(self._project.look)
        self._schedule_save()

    def _on_zones_changed(self, zones: list) -> None:
        snap = self._engine.get_snapshot()
        if self._project.source_mode == "slides" and self._project.slides:
            idx = max(0, min(len(self._project.slides) - 1, snap.active_slide_index))
            sl = self._project.slides[idx]
            if not sl.use_global_zones:
                sl.custom_zones = [z.clamped() for z in zones]
                self._engine.update_slides(self._project.slides)
                self.slides_tab.update_slide_zones(idx, False, sl.custom_zones)
                self._schedule_save()
                return

        self._project.zones = [z.clamped() for z in zones]
        self._engine.update_zones(self._project.zones)
        self.fixtures_tab.set_zones(self._project.zones)
        self._schedule_save()

    def _on_fixture_zone_assigned(self, fixture_id: str, zone_id: object) -> None:
        for fx in self._project.fixtures:
            if fx.id == fixture_id:
                fx.zone_id = str(zone_id) if zone_id is not None else None
                break
        self._engine.update_fixtures(self._project.fixtures)
        self.fixtures_tab.apply_fixtures(self._project.fixtures)
        self._schedule_save()

    def _on_fixtures_changed(self, fixtures: list) -> None:
        self._project.fixtures = fixtures
        self._engine.update_fixtures(fixtures)
        self.video_tab.set_fixtures(fixtures)
        self.slides_tab.set_fixtures(fixtures)
        self.simple_desk_tab.set_fixtures(fixtures)
        self.override_panel.set_fixtures(fixtures)
        self._schedule_save()

    def _on_grand_master_changed(self, level: float) -> None:
        self._project.grand_master = level
        self._engine.set_grand_master(level)
        self._schedule_save()

    def _on_output_settings_changed(self, settings) -> None:
        self._project.output = settings
        self._schedule_save()

    def _on_output_connect(self, settings) -> None:
        self._project.output = settings
        ok, err = self._engine.configure_output(settings, reconnect=True)
        self._persist_state()
        if ok:
            self.statusBar().showMessage(f"Connected output backend: {settings.backend}")
        else:
            self.statusBar().showMessage(err or f"Failed to connect {settings.backend}")

    def _on_output_disconnect(self) -> None:
        self._engine.disconnect_output()
        self.statusBar().showMessage("Output backend disconnected.")

    def _on_override_changed(self, ch: int, val: object) -> None:
        if val is None:
            self._project.manual_overrides.pop(str(ch), None)
            self._engine.set_manual_override(ch, None)
        else:
            self._project.manual_overrides[str(ch)] = int(val)
            self._engine.set_manual_override(ch, int(val))
        self.control_bar.set_override_count(len(self._project.manual_overrides))
        self._schedule_save()

    def _on_clear_overrides(self) -> None:
        self._project.manual_overrides.clear()
        self._engine.clear_manual_overrides()
        self.control_bar.set_override_count(0)
        self.override_panel.apply_overrides({})
        self._schedule_save()

    def _set_blackout(self, active: bool) -> None:
        self._engine.set_blackout(active)
        self._btn_blackout.blockSignals(True)
        self._btn_blackout.setChecked(active)
        self._btn_blackout.blockSignals(False)
        self.simple_desk_tab.sync_blackout(active)
        self.statusBar().showMessage(
            "BLACKOUT ACTIVE — All DMX output forced to 0." if active else "Blackout released."
        )

    # ------------------------------------------------------------------
    # Save / Load Slides (with Zones & Analysis Settings)
    # ------------------------------------------------------------------

    def _apply_slide_deck(self, deck: SlideDeckData) -> None:
        """Restore slides, shared zones, shared analysis settings, and sequence flags without wiping fixtures/output."""
        self._project.slides = [s.copy() for s in deck.slides]
        self._project.zones = [z.clamped() for z in deck.zones]
        self._project.look = copy.deepcopy(deck.look)
        self._project.auto_advance = bool(deck.auto_advance)
        self._project.sequence_loop = bool(deck.sequence_loop)
        self._project.source_mode = "slides"

        self.slides_tab.apply_config(
            self._project.slides,
            self._project.auto_advance,
            self._project.sequence_loop,
        )
        self.video_tab.apply_config(
            self._project.zones,
            self._project.look,
            loop=self._project.loop,
            speed=self._project.playback_speed,
            muted=self._project.muted,
        )
        self.fixtures_tab.set_zones(self._project.zones)
        self._engine.update_zones(self._project.zones)
        self._engine.update_look(self._project.look)
        self._engine.update_slides(self._project.slides)
        self._engine.set_auto_advance(self._project.auto_advance)
        self._engine.set_sequence_loop(self._project.sequence_loop)
        self._engine.set_source_mode("slides")
        self._engine.go_to_slide(0, trigger_transition=False)
        self._sync_analyzer_scope()
        self._mark_show_stale()
        self._persist_state()

    def _save_slides_dialog(self) -> None:
        default_file = str(slides_dir() / "show.slides.json")
        path, _ = QFileDialog.getSaveFileName(
            self,
            "Save Slide Deck",
            default_file,
            "Light Slide deck (*.slides.json *.json);;All Files (*)",
        )
        if not path:
            return
        try:
            self._collect_project().to_slide_deck().save_json(path)
            self.statusBar().showMessage(f"Saved slides (with zones & analysis): {Path(path).name}")
        except Exception as exc:
            QMessageBox.critical(self, "Save Failed", f"Could not save slides:\n{exc}")

    def _load_slides_dialog(self) -> None:
        start_dir = slides_dir()
        if not any(start_dir.glob("*.json")) and any(presets_dir().glob("*.json")):
            start_dir = presets_dir()
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Load Slide Deck",
            str(start_dir),
            "Light Slide deck (*.slides.json *.json);;All Files (*)",
        )
        if not path:
            return
        try:
            deck = SlideDeckData.load_json(path)
        except Exception as exc:
            QMessageBox.critical(self, "Load Failed", f"Could not load slides:\n{exc}")
            return

        self._apply_slide_deck(deck)
        if deck.migrated_from_legacy:
            self.statusBar().showMessage(
                f"Migrated slides from legacy file: {Path(path).name} (fixtures & output preserved)"
            )
        else:
            self.statusBar().showMessage(f"Loaded slides: {Path(path).name}")

    # ------------------------------------------------------------------
    # Live Snapshot Tick
    # ------------------------------------------------------------------

    def _update_visible_tab(self, snap) -> None:
        """Only the tab on screen needs redrawing."""
        page = self.stack.currentWidget()
        for tab in (self.slides_tab, self.video_tab, self.output_tab, self.simple_desk_tab, self.show_view):
            if tab is page:
                tab.update_snapshot(snap)

    def _on_tick(self) -> None:
        snap = self._engine.get_snapshot()

        if snap.looped_event != self._last_loop_event:
            self._last_loop_event = snap.looped_event
            self._audio.seek_ms(0)

        # Keep Analyzer & Zones canvas + analysis controls synced when active slide changes
        if (
            snap.source_mode == "slides"
            and (
                snap.active_slide_index != self._last_synced_slide_idx
                or snap.active_slide_using_global_zones != self._last_synced_using_global
                or snap.active_slide_using_global_analysis != self._last_synced_using_global_analysis
            )
        ):
            self._last_synced_slide_idx = snap.active_slide_index
            self._last_synced_using_global = snap.active_slide_using_global_zones
            self._last_synced_using_global_analysis = snap.active_slide_using_global_analysis
            self._sync_analyzer_scope(snap)

        self._update_visible_tab(snap)
        if self.override_panel.isVisible():
            self.override_panel.update_levels(snap.dmx_frame)

        src_tag = "SLIDES" if snap.source_mode == "slides" else "VIDEO"
        if snap.engine_error:
            pill_text, pill_state = "LIGHTING ERROR", "error"
        elif snap.reconnecting:
            pill_text, pill_state = "RECONNECTING…", "error"
        elif snap.blackout:
            pill_text, pill_state = "BLACKOUT", "error"
        elif snap.backend_connected and snap.backend_id == "mock":
            pill_text, pill_state = "TEST MODE · NO LIGHTS", "warn"
        elif snap.backend_connected:
            pill_text, pill_state = f"{src_tag} · {snap.backend_id.upper()}", "ok"
        elif snap.error_message:
            pill_text, pill_state = f"{snap.backend_id.upper()} ERROR", "error"
        else:
            pill_text, pill_state = "NOT CONNECTED", "error"

        if self._status_pill.text() != pill_text:
            self._status_pill.setText(pill_text)
        self._set_pill_state(pill_state)
        if self._status_pill.toolTip() != (snap.engine_error or snap.error_message):
            self._status_pill.setToolTip(snap.engine_error or snap.error_message)

        fps_text = f"Output {snap.output_fps:4.1f} Hz"
        if self._top_fps.text() != fps_text:
            self._top_fps.setText(fps_text)
        play_text = "Pause" if snap.playing else "Play"
        if self._btn_quick_play.text() != play_text:
            self._btn_quick_play.setText(play_text)

    def _set_pill_state(self, state: str) -> None:
        if self._status_pill.property("state") != state:
            self._status_pill.setProperty("state", state)
            self._status_pill.style().unpolish(self._status_pill)
            self._status_pill.style().polish(self._status_pill)

    def closeEvent(self, event) -> None:
        self._closed = True
        self._flush_pending_save()
        self._poll_timer.stop()
        self._audio.stop()
        self._engine.stop()
        super().closeEvent(event)
