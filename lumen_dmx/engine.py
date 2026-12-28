"""Real-time threaded playback, slide rendering, analysis, mapping, and DMX output engine.

Threading Model:
----------------
A single dedicated daemon thread (`LightingEngine._loop`) runs at `output.refresh_hz`
(default 35 Hz, well inside DMX512's 44 Hz maximum universe refresh rate):

  1. Snapshots shared config (slides, zones, fixtures, look settings, overrides, blackout)
     under `self._lock`, keeping lock hold times to microseconds.
  2. Produces the current visual frame from either:
       - **Slide Deck mode (`source_mode="slides"`, default):** renders the active
         ProPresenter-style slide (with smooth ease-in-out crossfade transitions and
         optional auto-advance sequencing).
       - **Video File mode (`source_mode="video_file"`):** decodes video frames paced
         via `time.monotonic()` at `video_fps * playback_speed`.
  3. Runs `VideoAnalyzer.analyze_frame()` whenever a new frame arrives (or when
     zones/mode/slide edit changes), updating `last_analysis`.
  4. Runs `DMXMapper.map_frame(..., dt_s)` EVERY tick so:
       - Exponential smoothing glides stay silky smooth even between frames.
       - Simple Desk manual override faders respond instantaneously when paused.
       - Blackout drops DMX channels to 0 within a single tick (~28 ms).
  5. Sends the 512-byte buffer to the active `DMXBackend` (mock / USB-DMX / Art-Net / sACN / QLC+).
  6. Stores the latest `EngineSnapshot` atomically so the Qt GUI thread simply polls
     it on a ~30 FPS `QTimer` — completely decoupling UI repaints from DMX timing!
"""

from __future__ import annotations

import copy
import logging
import threading
import time
from dataclasses import dataclass, field

import cv2
import numpy as np

from .dmx_mapper import DMXMapper, FixtureOutputState
from .dmx_output import DMXBackend, MockDMXBackend, create_backend
from .models import Fixture, LookSettings, OutputSettings, ProjectConfig, Zone
from .slides import Slide, SlideRenderer, blend_crossfade, default_slides
from .video_analyzer import FrameAnalysis, VideoAnalyzer


logger = logging.getLogger(__name__)

# USB adapters drop their connection on a failed send (loose cable, hub hiccup).
USB_BACKENDS = ("udmx", "open_dmx", "dmx_usb_pro")
RECONNECT_EVERY_S = 2.0
ERROR_SHOWN_FOR_S = 5.0

SLIDE_RENDER_W = 640
SLIDE_RENDER_H = 360


@dataclass
class EngineSnapshot:
    """Thread-safe snapshot of live engine telemetry consumed by the UI."""

    preview_rgb: np.ndarray | None = None
    analysis: FrameAnalysis | None = None
    swatches: list[FixtureOutputState] = field(default_factory=list)
    dmx_frame: bytes = bytes(512)
    source_mode: str = "slides"  # "slides" or "video_file"
    active_slide_index: int = 0
    slide_count: int = 0
    slide_elapsed_s: float = 0.0
    slide_duration_s: float = 0.0
    slide_playing: bool = True
    auto_advance: bool = False
    active_slide_using_global_zones: bool = True
    active_slide_using_global_analysis: bool = True
    active_zones: list[Zone] = field(default_factory=list)
    position_frame: int = 0
    frame_count: int = 0
    position_s: float = 0.0
    duration_s: float = 0.0
    video_fps: float = 0.0
    video_size: tuple[int, int] = (0, 0)
    analysis_fps: float = 0.0
    output_fps: float = 0.0
    playing: bool = False
    blackout: bool = False
    backend_id: str = "mock"
    backend_connected: bool = False
    backend_status: str = "Disconnected"
    packets_sent: int = 0
    error_message: str = ""
    video_error: str = ""
    reconnecting: bool = False  # A USB adapter is gone and being retried
    engine_error: str = ""  # Something went wrong inside the lighting loop
    looped_event: int = 0  # Increments whenever video playback wraps around


class LightingEngine:
    """Coordinates slide deck & OpenCV playback, analysis, DMX mapping, and hardware output."""

    def __init__(self, project: ProjectConfig | None = None) -> None:
        self._lock = threading.RLock()
        # Guards sending, connecting and disconnecting the output backend, so a
        # slow send doesn't hold up the UI. If both are needed, take _lock first.
        self._io_lock = threading.RLock()
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None

        self._analyzer = VideoAnalyzer()
        self._slide_renderer = SlideRenderer()
        self._mapper = DMXMapper()
        self._backend: DMXBackend = MockDMXBackend()

        cfg = project if project is not None else ProjectConfig()
        self._source_mode: str = cfg.source_mode if cfg.source_mode in ("slides", "video_file") else "slides"
        self._slides: list[Slide] = copy.deepcopy(cfg.slides) if cfg.slides else default_slides()
        self._active_slide_index: int = 0
        self._prev_slide_frame: np.ndarray | None = None
        self._transition_elapsed_s: float = 999.0
        self._transition_duration_s: float = 0.0
        self._slide_anim_t: float = 0.0
        self._slide_elapsed_s: float = 0.0
        self._slide_playing: bool = True  # Slides breathe & sequence smoothly right on launch!
        self._auto_advance: bool = bool(cfg.auto_advance)
        self._sequence_loop: bool = bool(cfg.sequence_loop)
        self._slide_frame_accum: float = 0.0

        self._zones: list[Zone] = copy.deepcopy(cfg.zones)
        self._fixtures: list[Fixture] = copy.deepcopy(cfg.fixtures)
        self._look: LookSettings = copy.deepcopy(cfg.look)
        self._output: OutputSettings = copy.deepcopy(cfg.output)
        self._manual_overrides: dict[str, int] = dict(cfg.manual_overrides)
        self._playback_speed: float = float(cfg.playback_speed)
        self._loop_video: bool = bool(cfg.loop)
        self._playing: bool = False
        self._blackout: bool = False
        self._grand_master: float = float(cfg.grand_master)

        # Pending one-shot commands from the UI thread
        self._pending_seek: int | None = None
        self._force_reanalyze: bool = True
        self._current_bgr: np.ndarray | None = None
        self._current_rgb_preview: np.ndarray | None = None
        self._last_analysis: FrameAnalysis | None = None
        self._last_analysis_params: tuple[int, float, float] | None = None
        self._last_analysis_time: float = 0.0
        self._video_error: str = ""
        self._output_error: str = ""
        self._auto_reconnect = True  # off after a manual disconnect
        self._next_reconnect = 0.0
        self._engine_error: str = ""
        self._engine_error_until = 0.0
        self._last_good_dmx = bytes(512)
        self._last_good_swatches: list[FixtureOutputState] = []
        self._looped_event: int = 0

        self._snapshot = EngineSnapshot()
        self._snapshot_lock = threading.Lock()

        # Connect initial backend safely so Dry-Run works out of the box.
        self._connect_backend_locked(self._output)

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._loop, name="LumenDMX-Engine", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=1.5)
        self._thread = None
        with self._lock:
            with self._io_lock:
                self._backend.disconnect()
            self._analyzer.close()
            self._slide_renderer.close()

    def get_snapshot(self) -> EngineSnapshot:
        with self._snapshot_lock:
            return self._snapshot

    # ------------------------------------------------------------------
    # Source Mode & ProPresenter Slide Controls
    # ------------------------------------------------------------------

    def set_source_mode(self, mode: str) -> None:
        with self._lock:
            if mode not in ("slides", "video_file"):
                return
            if mode == self._source_mode:
                return
            self._source_mode = mode
            self._analyzer.reset_motion_history()
            self._force_reanalyze = True

    def update_slides(self, slides: list[Slide]) -> None:
        with self._lock:
            self._slides = copy.deepcopy(slides)
            if not self._slides:
                self._active_slide_index = 0
                self._current_bgr = None
                self._current_rgb_preview = None
            else:
                self._active_slide_index = max(0, min(len(self._slides) - 1, self._active_slide_index))
            self._force_reanalyze = True

    def go_to_slide(self, index: int, trigger_transition: bool = True) -> None:
        with self._lock:
            if not self._slides:
                return
            new_idx = max(0, min(len(self._slides) - 1, int(index)))
            if trigger_transition and self._current_bgr is not None and self._source_mode == "slides":
                self._prev_slide_frame = self._current_bgr.copy()
                self._transition_elapsed_s = 0.0
                self._transition_duration_s = max(0.0, float(self._slides[new_idx].transition_ms) / 1000.0)
            else:
                self._prev_slide_frame = None
                self._transition_duration_s = 0.0
                self._transition_elapsed_s = 999.0
            self._active_slide_index = new_idx
            self._slide_elapsed_s = 0.0
            self._source_mode = "slides"
            self._force_reanalyze = True

    def set_active_slide_index(self, index: int) -> None:
        """Follow a reordered deck without restarting or crossfading the live slide."""
        with self._lock:
            if 0 <= index < len(self._slides):
                self._active_slide_index = index

    def next_slide(self) -> int:
        with self._lock:
            if not self._slides:
                return 0
            nxt = self._active_slide_index + 1
            if nxt >= len(self._slides):
                nxt = 0 if self._sequence_loop else len(self._slides) - 1
            self.go_to_slide(nxt, trigger_transition=True)
            return nxt

    def prev_slide(self) -> int:
        with self._lock:
            if not self._slides:
                return 0
            prv = self._active_slide_index - 1
            if prv < 0:
                prv = len(self._slides) - 1 if self._sequence_loop else 0
            self.go_to_slide(prv, trigger_transition=True)
            return prv

    def set_slide_playing(self, playing: bool) -> None:
        with self._lock:
            self._slide_playing = bool(playing)

    def toggle_slide_play(self) -> bool:
        with self._lock:
            self._slide_playing = not self._slide_playing
            return self._slide_playing

    def set_auto_advance(self, enabled: bool) -> None:
        with self._lock:
            self._auto_advance = bool(enabled)

    def set_sequence_loop(self, loop: bool) -> None:
        with self._lock:
            self._sequence_loop = bool(loop)

    # ------------------------------------------------------------------
    # Video File Controls
    # ------------------------------------------------------------------

    def load_video(self, path: str, switch_mode: bool = True) -> tuple[bool, str]:
        with self._lock:
            self._playing = False
            ok, err = self._analyzer.open(path)
            if not ok:
                self._video_error = err
                if switch_mode:
                    self._source_mode = "video_file"
                    self._current_bgr = None
                    self._current_rgb_preview = None
                    self._last_analysis = None
                self._mapper.reset()
                self._publish_snapshot(bytes(512), [], 0.0, 0.0)
                return False, err

            self._video_error = ""
            if switch_mode:
                self._source_mode = "video_file"
            self._mapper.reset()
            first = self._analyzer.seek(0)
            if self._source_mode == "video_file":
                self._set_current_frame(first)
            self._force_reanalyze = True
            return True, ""

    def set_playing(self, playing: bool) -> None:
        with self._lock:
            if self._source_mode == "slides":
                self._slide_playing = bool(playing)
                return
            if playing and not self._analyzer.is_open:
                return
            self._playing = bool(playing)

    def toggle_play(self) -> bool:
        with self._lock:
            if self._source_mode == "slides":
                self._slide_playing = not self._slide_playing
                return self._slide_playing
            if not self._playing and not self._analyzer.is_open:
                return False
            self._playing = not self._playing
            return self._playing

    def seek_frame(self, frame_index: int) -> None:
        with self._lock:
            self._pending_seek = int(frame_index)

    def set_loop(self, loop: bool) -> None:
        with self._lock:
            self._loop_video = bool(loop)

    def set_playback_speed(self, speed: float) -> None:
        with self._lock:
            self._playback_speed = max(0.1, min(4.0, float(speed)))

    # ------------------------------------------------------------------
    # Lighting / Patch / Output Configuration
    # ------------------------------------------------------------------

    def update_zones(self, zones: list[Zone]) -> None:
        with self._lock:
            self._zones = [z.clamped() for z in zones]
            self._force_reanalyze = True

    def update_fixtures(self, fixtures: list[Fixture]) -> None:
        with self._lock:
            self._fixtures = copy.deepcopy(fixtures)

    def update_look(self, look: LookSettings) -> None:
        with self._lock:
            prev_k = self._look.dominant_count
            self._look = copy.deepcopy(look)
            if look.dominant_count != prev_k:
                self._force_reanalyze = True

    def set_blackout(self, blackout: bool) -> None:
        with self._lock:
            self._blackout = bool(blackout)

    def set_grand_master(self, level: float) -> None:
        with self._lock:
            self._grand_master = max(0.0, min(1.0, float(level)))

    def set_manual_override(self, channel_1_indexed: int, value: int | None) -> None:
        with self._lock:
            key = str(int(channel_1_indexed))
            if value is None:
                self._manual_overrides.pop(key, None)
            else:
                self._manual_overrides[key] = max(0, min(255, int(value)))

    def clear_manual_overrides(self) -> None:
        with self._lock:
            self._manual_overrides.clear()

    def set_manual_overrides(self, overrides: dict[str, int]) -> None:
        with self._lock:
            self._manual_overrides = dict(overrides)

    def configure_output(self, settings: OutputSettings, reconnect: bool = True) -> tuple[bool, str]:
        with self._lock:
            self._output = copy.deepcopy(settings)
            if not reconnect:
                return self._backend.connected, self._output_error
            return self._connect_backend_locked(settings)

    def disconnect_output(self) -> None:
        with self._lock, self._io_lock:
            self._auto_reconnect = False
            self._backend.disconnect()
            self._output_error = ""

    def _connect_backend_locked(self, settings: OutputSettings) -> tuple[bool, str]:
        with self._io_lock:
            self._auto_reconnect = True
            self._next_reconnect = time.monotonic() + RECONNECT_EVERY_S
            self._backend.disconnect()
            self._backend = create_backend(settings)
            ok, err = self._backend.connect()
        self._output_error = "" if ok else err
        return ok, err

    def apply_project(self, project: ProjectConfig) -> None:
        with self._lock:
            self._source_mode = project.source_mode if project.source_mode in ("slides", "video_file") else "slides"
            self._slides = copy.deepcopy(project.slides) if project.slides else default_slides()
            self._active_slide_index = 0
            self._slide_elapsed_s = 0.0
            self._auto_advance = bool(project.auto_advance)
            self._sequence_loop = bool(project.sequence_loop)
            self._zones = [z.clamped() for z in project.zones]
            self._fixtures = copy.deepcopy(project.fixtures)
            self._look = copy.deepcopy(project.look)
            self._output = copy.deepcopy(project.output)
            self._manual_overrides = dict(project.manual_overrides)
            self._playback_speed = float(project.playback_speed)
            self._loop_video = bool(project.loop)
            self._grand_master = float(project.grand_master)
            self._force_reanalyze = True
            self._mapper.reset()
            self._connect_backend_locked(self._output)

    # ------------------------------------------------------------------
    # Internal Loop
    # ------------------------------------------------------------------

    def _set_current_frame(self, bgr: np.ndarray | None) -> None:
        self._current_bgr = bgr
        if bgr is None:
            self._current_rgb_preview = None
            return
        h, w = bgr.shape[:2]
        max_w = 960
        if w > max_w:
            scale = max_w / float(w)
            resized = cv2.resize(bgr, (max_w, max(1, int(h * scale))), interpolation=cv2.INTER_AREA)
        else:
            resized = bgr
        self._current_rgb_preview = np.ascontiguousarray(cv2.cvtColor(resized, cv2.COLOR_BGR2RGB))

    def _needs_reconnect(self) -> bool:
        return (
            self._auto_reconnect
            and not self._backend.connected
            and self._backend.backend_id in USB_BACKENDS
        )

    def _try_reconnect(self, now: float) -> None:
        """Reopen a lost USB adapter. Runs on the engine thread."""
        with self._io_lock:
            if not self._needs_reconnect() or now < self._next_reconnect:
                return
            self._next_reconnect = now + RECONNECT_EVERY_S
            backend = self._backend
            try:
                ok, err = backend.connect()
            except Exception as exc:
                ok, err = False, str(exc)
        with self._lock:
            if backend is self._backend:
                self._output_error = "" if ok else err
        if ok:
            logger.info("DMX adapter reconnected")

    def _report_error(self, where: str, exc: Exception) -> None:
        message = f"{where} failed: {type(exc).__name__}: {exc}"
        if message != self._engine_error:  # once, not at every tick
            logger.error(message, exc_info=exc)
        self._engine_error = message
        self._engine_error_until = time.monotonic() + ERROR_SHOWN_FOR_S

    def _publish_snapshot(
        self,
        dmx_frame: bytes,
        swatches: list[FixtureOutputState],
        analysis_fps: float,
        output_fps: float,
    ) -> None:
        active_dur = 0.0
        using_global = True
        using_global_analysis = True
        active_zones = [z.clamped() for z in self._zones]
        if self._slides and 0 <= self._active_slide_index < len(self._slides):
            sl = self._slides[self._active_slide_index]
            active_dur = float(sl.duration_s)
            if self._source_mode == "slides":
                using_global = bool(sl.use_global_zones)
                if not using_global and sl.custom_zones:
                    active_zones = [z.clamped() for z in sl.custom_zones]
                using_global_analysis = bool(sl.use_global_analysis) or sl.custom_analysis is None

        is_playing = self._slide_playing if self._source_mode == "slides" else self._playing
        snap = EngineSnapshot(
            preview_rgb=self._current_rgb_preview,
            analysis=self._last_analysis,
            swatches=swatches,
            dmx_frame=dmx_frame,
            source_mode=self._source_mode,
            active_slide_index=self._active_slide_index,
            slide_count=len(self._slides),
            slide_elapsed_s=self._slide_elapsed_s,
            slide_duration_s=active_dur,
            slide_playing=self._slide_playing,
            auto_advance=self._auto_advance,
            active_slide_using_global_zones=using_global,
            active_slide_using_global_analysis=using_global_analysis,
            active_zones=active_zones,
            position_frame=self._analyzer.position_frame,
            frame_count=self._analyzer.frame_count,
            position_s=self._analyzer.position_s,
            duration_s=self._analyzer.duration_s,
            video_fps=30.0 if self._source_mode == "slides" else (self._analyzer.fps if self._analyzer.is_open else 0.0),
            video_size=(SLIDE_RENDER_W, SLIDE_RENDER_H) if self._source_mode == "slides" else (self._analyzer.width, self._analyzer.height),
            analysis_fps=analysis_fps,
            output_fps=output_fps,
            playing=is_playing,
            blackout=self._blackout,
            reconnecting=self._needs_reconnect(),
            engine_error=self._engine_error,
            backend_id=self._backend.backend_id,
            backend_connected=self._backend.connected,
            backend_status=self._backend.status_summary(),
            packets_sent=self._backend.packets_sent,
            error_message=self._output_error,
            video_error=self._video_error,
            looped_event=self._looped_event,
        )
        with self._snapshot_lock:
            self._snapshot = snap

    def _step_slides_locked(self, dt: float, speed: float) -> bool:
        """Advance animated slide renderer and auto-advance cue sequence."""
        if not self._slides:
            self._current_bgr = None
            self._current_rgb_preview = None
            return False

        slide_idx = max(0, min(len(self._slides) - 1, self._active_slide_index))
        self._active_slide_index = slide_idx
        active_slide = self._slides[slide_idx]

        # Advance slide animation & auto-advance hold clock when playing.
        if self._slide_playing:
            self._slide_anim_t += dt * speed
            if self._auto_advance and active_slide.duration_s > 0.05:
                self._slide_elapsed_s += dt
                if self._slide_elapsed_s >= active_slide.duration_s:
                    nxt = slide_idx + 1
                    if nxt >= len(self._slides):
                        if self._sequence_loop:
                            nxt = 0
                        else:
                            nxt = slide_idx
                            self._slide_playing = False
                    if nxt != slide_idx:
                        if self._current_bgr is not None:
                            self._prev_slide_frame = self._current_bgr.copy()
                            self._transition_elapsed_s = 0.0
                            self._transition_duration_s = max(0.0, float(self._slides[nxt].transition_ms) / 1000.0)
                        self._active_slide_index = nxt
                        self._slide_elapsed_s = 0.0
                        active_slide = self._slides[nxt]

        # Advance transition clock smoothly even if auto-advance is paused.
        in_transition = False
        if self._prev_slide_frame is not None and self._transition_duration_s > 0.01:
            self._transition_elapsed_s += dt
            if self._transition_elapsed_s < self._transition_duration_s:
                in_transition = True
            else:
                self._prev_slide_frame = None

        # Render slide frame at ~30 FPS cap (saves CPU while keeping DMX smooth at 35 Hz).
        self._slide_frame_accum += dt
        if self._slide_frame_accum < (1.0 / 32.0) and self._current_bgr is not None and not in_transition and not self._force_reanalyze:
            return False
        self._slide_frame_accum = 0.0

        rendered = self._slide_renderer.render_slide(
            active_slide,
            t_s=self._slide_anim_t,
            width=SLIDE_RENDER_W,
            height=SLIDE_RENDER_H,
            advance_video=self._slide_playing,
            draw_text=True,
        )
        if in_transition and self._prev_slide_frame is not None:
            progress = self._transition_elapsed_s / max(1e-4, self._transition_duration_s)
            rendered = blend_crossfade(self._prev_slide_frame, rendered, progress)
        elif (
            active_slide.kind == "static"
            and self._current_bgr is not None
            and np.array_equal(rendered, self._current_bgr)
        ):
            return False  # Nothing changed, so there is nothing to re-analyze.

        self._set_current_frame(rendered)
        return True

    def _loop(self) -> None:
        last_tick = time.monotonic()
        last_video_time = last_tick
        video_accum = 0.0

        out_fps_counter = 0
        ana_fps_counter = 0
        fps_window_start = last_tick
        measured_out_fps = 0.0
        measured_ana_fps = 0.0

        while not self._stop_event.is_set():
            try:
                now = time.monotonic()
                dt = max(1e-4, min(0.25, now - last_tick))
                last_tick = now

                new_frame_ready = False

                with self._lock:
                    zones = list(self._zones)
                    fixtures = list(self._fixtures)
                    look = copy.deepcopy(self._look)
                    output_cfg = copy.deepcopy(self._output)
                    overrides = dict(self._manual_overrides)
                    blackout = self._blackout
                    playing = self._playing
                    speed = self._playback_speed
                    loop_video = self._loop_video
                    pending_seek = self._pending_seek
                    self._pending_seek = None
                    force_reanalyze = self._force_reanalyze
                    source_mode = self._source_mode
                    grand_master = self._grand_master
                    static_colors: dict[str, str] | None = None
                    static_fade_ms = 0.0

                    if source_mode == "slides":
                        prev_idx = self._active_slide_index
                        new_frame_ready = self._step_slides_locked(dt, speed)
                        if self._active_slide_index != prev_idx:
                            force_reanalyze = True
                        last_video_time = now
                        video_accum = 0.0
                        if self._slides and 0 <= self._active_slide_index < len(self._slides):
                            active_sl = self._slides[self._active_slide_index]
                            if not active_sl.use_global_zones and active_sl.custom_zones:
                                zones = [z.clamped() for z in active_sl.custom_zones]
                            if active_sl.kind == "static":
                                static_colors = dict(active_sl.fixture_colors)
                                static_fade_ms = float(active_sl.transition_ms)
                            elif not active_sl.use_global_analysis and active_sl.custom_analysis is not None:
                                look = copy.deepcopy(active_sl.custom_analysis)
                    else:
                        # Handle scrub/seek immediately
                        if pending_seek is not None and self._analyzer.is_open:
                            seeked = self._analyzer.seek(pending_seek)
                            if seeked is not None:
                                self._set_current_frame(seeked)
                                new_frame_ready = True
                            video_accum = 0.0
                            last_video_time = now

                        # Advance playback frame clock when playing
                        if playing and self._analyzer.is_open:
                            frame_period = 1.0 / max(1.0, self._analyzer.fps * speed)
                            video_accum += min(0.25, now - last_video_time)
                            last_video_time = now
                            steps = 0
                            while video_accum >= frame_period and steps < 3:
                                ok, frame, looped = self._analyzer.read_frame(loop=loop_video)
                                video_accum -= frame_period
                                steps += 1
                                if looped:
                                    self._looped_event += 1
                                if ok and frame is not None:
                                    self._set_current_frame(frame)
                                    new_frame_ready = True
                                elif not loop_video:
                                    self._playing = False
                                    video_accum = 0.0
                                    break
                        else:
                            last_video_time = now
                            video_accum = 0.0

                    self._force_reanalyze = False
                    current_bgr = self._current_bgr
                    analysis_params = (
                        int(look.dominant_count),
                        float(look.motion_weight),
                        float(look.motion_sensitivity),
                    )
                    if analysis_params != self._last_analysis_params:
                        force_reanalyze = True

                    if current_bgr is not None and (new_frame_ready or force_reanalyze):
                        try:
                            analysis_dt = now - self._last_analysis_time
                            self._last_analysis_time = now
                            self._last_analysis = self._analyzer.analyze_frame(
                                current_bgr,
                                zones=zones,
                                dominant_count=look.dominant_count,
                                motion_weight=look.motion_weight,
                                motion_sensitivity=look.motion_sensitivity,
                                # A static look has no flicker to smooth, and easing would
                                # stall once unchanged frames stop being analyzed.
                                color_stability=0.0 if static_colors is not None else look.color_stability,
                                dt_s=analysis_dt,
                            )
                            self._last_analysis_params = analysis_params
                            ana_fps_counter += 1
                        except Exception as exc:
                            self._report_error("Frame analysis", exc)

                    analysis = self._last_analysis

                # Compute smoothed DMX values outside the lock so UI never stalls.
                try:
                    dmx_buf, swatches = self._mapper.map_frame(
                        analysis=analysis,
                        fixtures=fixtures,
                        look=look,
                        dt_s=dt,
                        universe=output_cfg.universe,
                        manual_overrides=overrides,
                        blackout=blackout,
                        grand_master=grand_master,
                        static_colors=static_colors,
                        static_fade_ms=static_fade_ms,
                    )
                    dmx_bytes = bytes(dmx_buf)
                    self._last_good_dmx, self._last_good_swatches = dmx_bytes, swatches
                except Exception as exc:
                    self._report_error("Color mapping", exc)  # hold the last good look
                    dmx_bytes = bytes(512) if blackout else self._last_good_dmx
                    swatches = self._last_good_swatches

                self._try_reconnect(now)

                # Transmit to active backend safely.
                # Only _io_lock is held here, so the UI isn't blocked while sending.
                send_error = ""
                with self._io_lock:
                    backend = self._backend
                    if backend.connected:
                        try:
                            ok, err = backend.send_frame(dmx_bytes)
                        except Exception as exc:
                            ok, err = False, str(exc)
                            if backend.backend_id in USB_BACKENDS:
                                backend.disconnect()
                        if not ok:
                            send_error = err

                with self._lock:
                    # Ignore errors from a backend that has since been replaced.
                    if send_error and backend is self._backend:
                        self._output_error = send_error
                        self._next_reconnect = now + RECONNECT_EVERY_S
                    if self._engine_error and now >= self._engine_error_until:
                        self._engine_error = ""
                    out_fps_counter += 1

                    if now - fps_window_start >= 0.5:
                        elapsed = now - fps_window_start
                        measured_out_fps = out_fps_counter / elapsed
                        measured_ana_fps = ana_fps_counter / elapsed
                        out_fps_counter = 0
                        ana_fps_counter = 0
                        fps_window_start = now

                    self._publish_snapshot(dmx_bytes, swatches, measured_ana_fps, measured_out_fps)

                target_period = 1.0 / max(5.0, min(44.0, float(output_cfg.refresh_hz)))
                work_time = time.monotonic() - now
                sleep_time = target_period - work_time
                if sleep_time > 0.001:
                    self._stop_event.wait(timeout=sleep_time)
            except Exception as exc:
                # Never let the thread die: the lights would freeze with no warning.
                self._report_error("Lighting loop", exc)
                self._stop_event.wait(timeout=0.1)
