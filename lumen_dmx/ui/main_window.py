"""Main lighting-console window combining all tabs, top control bar, presets, and engine sync."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, QTimer, QUrl
from PySide6.QtGui import QIcon, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QStatusBar,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from ..demo_video import generate_video
from ..engine import LightingEngine
from ..models import ProjectConfig, default_project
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


class MainWindow(QMainWindow):
    """Top-level QLC+-inspired LumenDMX desktop console."""

    def __init__(self, initial_video: str = "", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("LumenDMX — Video to DMX Lighting")
        self.resize(1280, 820)
        self.setMinimumSize(980, 660)
        icon_file = resource_path("assets/lumen_dmx_icon.png")
        if icon_file.exists():
            self.setWindowIcon(QIcon(str(icon_file)))

        self._project = default_project()
        self._last_loop_event = 0
        self._audio = _OptionalAudioPlayer()

        self._engine = LightingEngine(self._project)

        self._build_ui()
        self._wire_signals()
        self._setup_shortcuts()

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
        root = QVBoxLayout(central)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # ---- Top Persistent Console Bar ----
        bar = QFrame()
        bar.setObjectName("ConsoleBar")
        bl = QHBoxLayout(bar)
        bl.setContentsMargins(14, 8, 14, 8)
        bl.setSpacing(10)

        brand_col = QVBoxLayout()
        brand_col.setSpacing(0)
        brand = QLabel("LumenDMX")
        brand.setObjectName("AppBrand")
        sub = QLabel("VIDEO → DMX CONSOLE")
        sub.setObjectName("BrandSub")
        brand_col.addWidget(brand)
        brand_col.addWidget(sub)
        bl.addLayout(brand_col)

        bl.addSpacing(14)

        self._btn_load_proj = QPushButton("Load Preset")
        self._btn_save_proj = QPushButton("Save Preset")
        self._btn_quick_play = QPushButton("Play / Pause")
        bl.addWidget(self._btn_load_proj)
        bl.addWidget(self._btn_save_proj)
        bl.addWidget(self._btn_quick_play)

        bl.addStretch(1)

        self._status_pill = QLabel("Dry-Run")
        self._status_pill.setObjectName("StatusPill")
        self._status_pill.setProperty("state", "ok")

        self._top_fps = QLabel("OUT -- Hz")
        self._top_fps.setObjectName("FpsBadge")

        self._btn_blackout = QPushButton("BLACKOUT")
        self._btn_blackout.setObjectName("BlackoutBtn")
        self._btn_blackout.setCheckable(True)
        self._btn_blackout.setToolTip("Instant global DMX zero override (Ctrl+B)")

        bl.addWidget(self._status_pill)
        bl.addWidget(self._top_fps)
        bl.addWidget(self._btn_blackout)
        root.addWidget(bar)

        # ---- Tabbed Lighting Console Workspace ----
        self.tabs = QTabWidget()
        self.slides_tab = SlidesTab(
            self._project.slides,
            auto_advance=self._project.auto_advance,
            sequence_loop=self._project.sequence_loop,
        )
        self.video_tab = VideoTab(self._project.zones, self._project.look)
        self.fixtures_tab = FixturesTab(self._project.fixtures, self._project.zones)
        self.output_tab = OutputTab(self._project.output)
        self.simple_desk_tab = SimpleDeskTab(
            self._project.fixtures, self._project.manual_overrides
        )

        self.tabs.addTab(self.slides_tab, "Slides && Deck")
        self.tabs.addTab(self.video_tab, "Analyzer && Zones")
        self.tabs.addTab(self.fixtures_tab, "Fixtures / Patch")
        self.tabs.addTab(self.output_tab, "Output / USB-DMX")
        self.tabs.addTab(self.simple_desk_tab, "Simple Desk")
        root.addWidget(self.tabs, stretch=1)

        self.setCentralWidget(central)

        status = QStatusBar()
        status.showMessage("Ready — Click any slide to fire it live, edit colors/text on the right, or press ← / → to step cues.")
        self.setStatusBar(status)

    def _wire_signals(self) -> None:
        # Top bar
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
    # Slots
    # ------------------------------------------------------------------

    # ---- ProPresenter Slide Deck Slots ----

    def _on_slides_changed(self, slides: list) -> None:
        self._project.slides = slides
        self._engine.update_slides(slides)

    def _on_slide_triggered(self, index: int) -> None:
        self._audio.pause()
        self._project.source_mode = "slides"
        self._engine.go_to_slide(index, trigger_transition=True)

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
        self.statusBar().showMessage("Live source switched to Slide Deck.")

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
        self._project.zones = zones
        self._engine.update_zones(zones)
        self.fixtures_tab.set_zones(zones)

    def _on_fixtures_changed(self, fixtures: list) -> None:
        self._project.fixtures = fixtures
        self._engine.update_fixtures(fixtures)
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
        self.statusBar().showMessage("BLACKOUT ACTIVE — All DMX output forced to 0." if active else "Blackout released.")

    # ------------------------------------------------------------------
    # JSON Presets
    # ------------------------------------------------------------------

    def _collect_project(self) -> ProjectConfig:
        self._project.slides = self.slides_tab.current_slides()
        self._project.zones = self.video_tab.current_zones()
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
        self.fixtures_tab.set_zones(cfg.zones)
        self.fixtures_tab.apply_fixtures(cfg.fixtures)
        self.output_tab.apply_settings(cfg.output)
        self.simple_desk_tab.set_fixtures(cfg.fixtures)
        self.simple_desk_tab.apply_overrides(cfg.manual_overrides)
        self._engine.apply_project(cfg)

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

        self.slides_tab.update_snapshot(snap)
        self.video_tab.update_snapshot(snap)
        self.output_tab.update_snapshot(snap)
        self.simple_desk_tab.update_snapshot(snap)

        # Update top console status pill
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
