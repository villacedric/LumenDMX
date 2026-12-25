"""Main lighting-console window with Spotify-inspired minimalist layout, sidebar nav, and per-slide zone routing."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, QTimer, QUrl
from PySide6.QtGui import QIcon, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QButtonGroup,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QStackedWidget,
    QStatusBar,
    QVBoxLayout,
    QWidget,
)

from ..demo_video import generate_video
from ..engine import LightingEngine
from ..models import ProjectConfig, Zone, default_project
from ..paths import app_data_dir, presets_dir, resource_path
from .fixtures_tab import FixturesTab
from .output_tab import OutputTab
from .simple_desk_tab import SimpleDeskTab
from .slides_tab import SlidesTab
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


PAGE_TITLES: list[str] = [
    "Slides & Deck",
    "Analyzer & Zones",
    "Fixtures / Patch",
    "Output / USB-DMX",
    "Simple Desk",
]


class MainWindow(QMainWindow):
    """Top-level minimalist Spotify-inspired LumenDMX desktop console."""

    def __init__(self, initial_video: str = "", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("LumenDMX")
        self.resize(1320, 840)
        self.setMinimumSize(1020, 680)
        icon_file = resource_path("assets/lumen_dmx_icon.png")
        if icon_file.exists():
            self.setWindowIcon(QIcon(str(icon_file)))

        self._project = default_project()
        self._last_loop_event = 0
        self._last_synced_slide_idx = -1
        self._last_synced_using_global = True
        self._audio = _OptionalAudioPlayer()

        self._engine = LightingEngine(self._project)

        self._build_ui()
        self._wire_signals()
        self._setup_shortcuts()
        self._sync_analyzer_zone_scope()

        self._engine.start()

        # Poll engine snapshots on the GUI thread at ~30 FPS.
        self._poll_timer = QTimer(self)
        self._poll_timer.setInterval(33)
        self._poll_timer.timeout.connect(self._on_tick)
        self._poll_timer.start()

        if initial_video:
            self._load_video_path(initial_video)

    def _build_ui(self) -> None:
        central = QWidget()
        shell = QHBoxLayout(central)
        shell.setContentsMargins(0, 0, 0, 0)
        shell.setSpacing(0)

        # ---- Left Spotify-Style Navigation Sidebar ----
        sidebar = QFrame()
        sidebar.setObjectName("Sidebar")
        sidebar.setFixedWidth(208)
        sb = QVBoxLayout(sidebar)
        sb.setContentsMargins(12, 18, 12, 14)
        sb.setSpacing(6)

        brand_row = QHBoxLayout()
        brand_row.setSpacing(4)
        brand = QLabel("LumenDMX")
        brand.setObjectName("AppBrand")
        dot = QLabel("●")
        dot.setObjectName("BrandDot")
        brand_row.addWidget(brand)
        brand_row.addWidget(dot)
        brand_row.addStretch(1)
        sb.addLayout(brand_row)

        sub = QLabel("SLIDES TO DMX")
        sub.setObjectName("BrandSub")
        sb.addWidget(sub)
        sb.addSpacing(16)

        self._nav_group = QButtonGroup(self)
        self._nav_group.setExclusive(True)
        self._nav_buttons: list[QPushButton] = []
        nav_labels = [
            "Slides && Deck",
            "Analyzer && Zones",
            "Fixtures / Patch",
            "Output / DMX",
            "Simple Desk",
        ]
        for idx, text in enumerate(nav_labels):
            btn = QPushButton(text)
            btn.setObjectName("NavBtn")
            btn.setCheckable(True)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            if idx == 0:
                btn.setChecked(True)
            self._nav_group.addButton(btn, idx)
            self._nav_buttons.append(btn)
            sb.addWidget(btn)

        sb.addStretch(1)

        preset_hdr = QLabel("SHOW PRESETS")
        preset_hdr.setStyleSheet("font-size: 10px; font-weight: 700; color: #727272; letter-spacing: 1px; background: transparent;")
        sb.addWidget(preset_hdr)
        self._btn_load_proj = QPushButton("Load Preset...")
        self._btn_save_proj = QPushButton("Save Preset...")
        sb.addWidget(self._btn_load_proj)
        sb.addWidget(self._btn_save_proj)

        shell.addWidget(sidebar)

        # ---- Main Content Area (Top Header Bar + Page Stack) ----
        content = QWidget()
        cl = QVBoxLayout(content)
        cl.setContentsMargins(0, 0, 0, 0)
        cl.setSpacing(0)

        bar = QFrame()
        bar.setObjectName("ConsoleBar")
        bl = QHBoxLayout(bar)
        bl.setContentsMargins(18, 10, 18, 10)
        bl.setSpacing(10)

        self._page_title = QLabel(PAGE_TITLES[0])
        self._page_title.setObjectName("PageTitle")
        bl.addWidget(self._page_title)
        bl.addStretch(1)

        self._btn_quick_play = QPushButton("Pause")
        self._btn_quick_play.setObjectName("PrimaryBtn")
        self._btn_quick_play.setMinimumWidth(84)

        self._status_pill = QLabel("SLIDES · MOCK")
        self._status_pill.setObjectName("StatusPill")
        self._status_pill.setProperty("state", "ok")

        self._top_fps = QLabel("OUT -- Hz")
        self._top_fps.setObjectName("FpsBadge")

        self._btn_blackout = QPushButton("BLACKOUT")
        self._btn_blackout.setObjectName("BlackoutBtn")
        self._btn_blackout.setCheckable(True)
        self._btn_blackout.setToolTip("Instant global DMX zero override (Ctrl+B / Cmd+B)")

        bl.addWidget(self._btn_quick_play)
        bl.addWidget(self._status_pill)
        bl.addWidget(self._top_fps)
        bl.addWidget(self._btn_blackout)
        cl.addWidget(bar)

        self.stack = QStackedWidget()
        self.slides_tab = SlidesTab(
            self._project.slides,
            auto_advance=self._project.auto_advance,
            sequence_loop=self._project.sequence_loop,
        )
        self.video_tab = VideoTab(
            self._project.zones,
            self._project.look,
            fixtures=self._project.fixtures,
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
        cl.addWidget(self.stack, stretch=1)

        shell.addWidget(content, stretch=1)
        self.setCentralWidget(central)

        status = QStatusBar()
        status.showMessage("Ready — Click any slide to fire it live, or open Analyzer & Zones to click zones, reshape circles, and assign lights.")
        self.setStatusBar(status)

    def switch_page(self, index: int) -> None:
        idx = max(0, min(self.stack.count() - 1, index))
        self.stack.setCurrentIndex(idx)
        self._page_title.setText(PAGE_TITLES[idx])
        if 0 <= idx < len(self._nav_buttons):
            self._nav_buttons[idx].setChecked(True)

    def _wire_signals(self) -> None:
        self._nav_group.idClicked.connect(self.switch_page)

        # Top bar & sidebar presets
        self._btn_load_proj.clicked.connect(self._load_project_dialog)
        self._btn_save_proj.clicked.connect(self._save_project_dialog)
        self._btn_quick_play.clicked.connect(self._on_play_toggled)
        self._btn_blackout.toggled.connect(self._set_blackout)

        # Slides tab
        self.slides_tab.slidesChanged.connect(self._on_slides_changed)
        self.slides_tab.slideTriggered.connect(self._on_slide_triggered)
        self.slides_tab.prevRequested.connect(self._on_prev_slide)
        self.slides_tab.nextRequested.connect(self._on_next_slide)
        self.slides_tab.playToggled.connect(self._on_play_toggled)
        self.slides_tab.autoAdvanceChanged.connect(self._on_auto_advance_changed)
        self.slides_tab.loopChanged.connect(self._on_seq_loop_changed)
        self.slides_tab.useSlidesModeRequested.connect(self._on_use_slides_mode)
        self.slides_tab.editSlideZonesRequested.connect(self._on_edit_slide_zones)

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

        # Fixtures tab
        self.fixtures_tab.fixturesChanged.connect(self._on_fixtures_changed)

        # Output tab
        self.output_tab.connectRequested.connect(self._on_output_connect)
        self.output_tab.disconnectRequested.connect(self._on_output_disconnect)

        # Simple Desk tab
        self.simple_desk_tab.overrideChanged.connect(self._on_override_changed)
        self.simple_desk_tab.clearOverridesRequested.connect(self._on_clear_overrides)
        self.simple_desk_tab.blackoutToggled.connect(self._set_blackout)

    def _is_typing(self) -> bool:
        focus = self.focusWidget()
        return isinstance(focus, (QLineEdit, QPlainTextEdit))

    def _setup_shortcuts(self) -> None:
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
    # Per-Slide & Global Zone Routing Helpers
    # ------------------------------------------------------------------

    def _ensure_slide_custom_zones(self, slide) -> None:
        if not slide.custom_zones:
            slide.custom_zones = [
                Zone(z.id, z.name, z.x, z.y, z.w, z.h, z.feather, z.shape).clamped()
                for z in self._project.zones
            ]

    def _sync_analyzer_zone_scope(self, snap=None) -> None:
        if snap is None:
            snap = self._engine.get_snapshot()
        in_slides = self._project.source_mode == "slides"
        idx = max(0, min(len(self._project.slides) - 1, snap.active_slide_index)) if self._project.slides else 0
        if in_slides and self._project.slides:
            sl = self._project.slides[idx]
            if not sl.use_global_zones:
                self._ensure_slide_custom_zones(sl)
                self.video_tab.set_zone_scope(
                    sl.custom_zones, using_global=False, slide_title=sl.title, in_slides_mode=True
                )
                return
            self.video_tab.set_zone_scope(
                self._project.zones, using_global=True, slide_title=sl.title, in_slides_mode=True
            )
            return

        self.video_tab.set_zone_scope(
            self._project.zones, using_global=True, slide_title="", in_slides_mode=False
        )

    # ------------------------------------------------------------------
    # Slide Deck Slots
    # ------------------------------------------------------------------

    def _on_slides_changed(self, slides: list) -> None:
        for i, s in enumerate(slides):
            if not s.use_global_zones and not s.custom_zones:
                self._ensure_slide_custom_zones(s)
                self.slides_tab.update_slide_zones(i, False, s.custom_zones)
        self._project.slides = slides
        self._engine.update_slides(slides)
        self._sync_analyzer_zone_scope()

    def _on_slide_triggered(self, index: int) -> None:
        self._audio.pause()
        self._project.source_mode = "slides"
        if 0 <= index < len(self._project.slides):
            sl = self._project.slides[index]
            if not sl.use_global_zones:
                self._ensure_slide_custom_zones(sl)
                self._engine.update_slides(self._project.slides)
        self._engine.go_to_slide(index, trigger_transition=True)
        self._sync_analyzer_zone_scope()

    def _on_edit_slide_zones(self, index: int) -> None:
        if 0 <= index < len(self._project.slides):
            sl = self._project.slides[index]
            if not sl.use_global_zones:
                self._ensure_slide_custom_zones(sl)
            self._engine.update_slides(self._project.slides)
            self._engine.go_to_slide(index, trigger_transition=True)
            self._project.source_mode = "slides"
            self.slides_tab.update_slide_zones(index, sl.use_global_zones, sl.custom_zones)
            self.video_tab.set_zone_scope(
                self._project.zones if sl.use_global_zones else sl.custom_zones,
                using_global=sl.use_global_zones,
                slide_title=sl.title,
                in_slides_mode=True,
            )
        self.switch_page(1)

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
        self._sync_analyzer_zone_scope(snap)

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

    def _on_seq_loop_changed(self, loop: bool) -> None:
        self._project.sequence_loop = loop
        self._engine.set_sequence_loop(loop)

    def _on_use_slides_mode(self) -> None:
        self._audio.pause()
        self._project.source_mode = "slides"
        self._engine.set_source_mode("slides")
        self._sync_analyzer_zone_scope()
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
            self._sync_analyzer_zone_scope()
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

    def _on_speed_changed(self, speed: float) -> None:
        self._project.playback_speed = speed
        self._engine.set_playback_speed(speed)
        self._audio.set_speed(speed)

    def _on_mute_changed(self, muted: bool) -> None:
        self._project.muted = muted
        self._audio.set_muted(muted)

    def _on_look_changed(self, look) -> None:
        self._project.look = look
        self._engine.update_look(look)

    def _on_zones_changed(self, zones: list) -> None:
        snap = self._engine.get_snapshot()
        if self._project.source_mode == "slides" and self._project.slides:
            idx = max(0, min(len(self._project.slides) - 1, snap.active_slide_index))
            sl = self._project.slides[idx]
            if not sl.use_global_zones:
                sl.custom_zones = [z.clamped() for z in zones]
                self._engine.update_slides(self._project.slides)
                self.slides_tab.update_slide_zones(idx, False, sl.custom_zones)
                return

        self._project.zones = [z.clamped() for z in zones]
        self._engine.update_zones(self._project.zones)
        self.fixtures_tab.set_zones(self._project.zones)

    def _on_fixture_zone_assigned(self, fixture_id: str, zone_id: object) -> None:
        for fx in self._project.fixtures:
            if fx.id == fixture_id:
                fx.zone_id = str(zone_id) if zone_id is not None else None
                break
        self._engine.update_fixtures(self._project.fixtures)
        self.fixtures_tab.apply_fixtures(self._project.fixtures)

    def _on_fixtures_changed(self, fixtures: list) -> None:
        self._project.fixtures = fixtures
        self._engine.update_fixtures(fixtures)
        self.video_tab.set_fixtures(fixtures)
        self.simple_desk_tab.set_fixtures(fixtures)

    def _on_output_connect(self, settings) -> None:
        self._project.output = settings
        ok, err = self._engine.configure_output(settings, reconnect=True)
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

    def _on_clear_overrides(self) -> None:
        self._project.manual_overrides.clear()
        self._engine.clear_manual_overrides()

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
    # JSON Presets
    # ------------------------------------------------------------------

    def _collect_project(self) -> ProjectConfig:
        self._project.slides = self.slides_tab.current_slides()
        self._project.look = self.video_tab.current_look()
        self._project.fixtures = self.fixtures_tab.current_fixtures()
        self._project.output = self.output_tab.current_settings()
        self._project.manual_overrides = self.simple_desk_tab.current_overrides()
        return self._project

    def _save_project_dialog(self) -> None:
        default_file = str(presets_dir() / "preset.lumendmx.json")
        path, _ = QFileDialog.getSaveFileName(
            self,
            "Save LumenDMX Project Preset",
            default_file,
            "JSON Presets (*.json);;All Files (*)",
        )
        if not path:
            return
        try:
            self._collect_project().save_json(path)
            self.statusBar().showMessage(f"Saved preset: {Path(path).name}")
        except Exception as exc:
            QMessageBox.critical(self, "Save Failed", f"Could not save preset:\n{exc}")

    def _load_project_dialog(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Load LumenDMX Project Preset",
            str(presets_dir()),
            "JSON Presets (*.json);;All Files (*)",
        )
        if not path:
            return
        try:
            cfg = ProjectConfig.load_json(path)
        except Exception as exc:
            QMessageBox.critical(self, "Load Failed", f"Could not load preset:\n{exc}")
            return

        self._project = cfg
        self.slides_tab.apply_config(cfg.slides, cfg.auto_advance, cfg.sequence_loop)
        self.video_tab.apply_config(cfg.zones, cfg.look, cfg.loop, cfg.playback_speed, cfg.muted)
        self.video_tab.set_fixtures(cfg.fixtures)
        self.fixtures_tab.set_zones(cfg.zones)
        self.fixtures_tab.apply_fixtures(cfg.fixtures)
        self.output_tab.apply_settings(cfg.output)
        self.simple_desk_tab.set_fixtures(cfg.fixtures)
        self.simple_desk_tab.apply_overrides(cfg.manual_overrides)
        self._engine.apply_project(cfg)
        self._sync_analyzer_zone_scope()

        if cfg.source_mode == "video_file" and cfg.video_path:
            if Path(cfg.video_path).exists():
                self._load_video_path(cfg.video_path)
            else:
                self.statusBar().showMessage(f"Preset loaded (missing video: {cfg.video_path})")
        else:
            self.statusBar().showMessage(f"Loaded preset: {Path(path).name}")

    # ------------------------------------------------------------------
    # Live Snapshot Tick
    # ------------------------------------------------------------------

    def _on_tick(self) -> None:
        snap = self._engine.get_snapshot()

        if snap.looped_event != self._last_loop_event:
            self._last_loop_event = snap.looped_event
            self._audio.seek_ms(0)

        # Keep Analyzer & Zones canvas synced when auto-advance steps onto a slide with custom zones
        if (
            snap.source_mode == "slides"
            and (
                snap.active_slide_index != self._last_synced_slide_idx
                or snap.active_slide_using_global_zones != self._last_synced_using_global
            )
        ):
            self._last_synced_slide_idx = snap.active_slide_index
            self._last_synced_using_global = snap.active_slide_using_global_zones
            self._sync_analyzer_zone_scope(snap)

        self.slides_tab.update_snapshot(snap)
        self.video_tab.update_snapshot(snap)
        self.output_tab.update_snapshot(snap)
        self.simple_desk_tab.update_snapshot(snap)

        src_tag = "SLIDES" if snap.source_mode == "slides" else "VIDEO"
        if snap.blackout:
            self._status_pill.setText("BLACKOUT")
            self._set_pill_state("error")
        elif snap.backend_connected:
            self._status_pill.setText(f"{src_tag} · {snap.backend_id.upper()}")
            self._set_pill_state("ok")
        elif snap.error_message:
            self._status_pill.setText(f"{snap.backend_id.upper()} ERROR")
            self._set_pill_state("error")
        else:
            self._status_pill.setText("OFFLINE")
            self._set_pill_state("")

        self._top_fps.setText(f"OUT {snap.output_fps:4.1f} Hz")
        self._btn_quick_play.setText("Pause" if snap.playing else "Play")

    def _set_pill_state(self, state: str) -> None:
        if self._status_pill.property("state") != state:
            self._status_pill.setProperty("state", state)
            self._status_pill.style().unpolish(self._status_pill)
            self._status_pill.style().polish(self._status_pill)

    def closeEvent(self, event) -> None:
        self._poll_timer.stop()
        self._audio.stop()
        self._engine.stop()
        super().closeEvent(event)
