"""Real-time threaded playback, analysis, mapping, and DMX output engine.

Threading Model:
----------------
A single dedicated daemon thread (`LightingEngine._loop`) runs at `output.refresh_hz`
(default 35 Hz, well inside DMX512's 44 Hz maximum universe refresh rate):

  1. Snapshots shared config (fixtures, zones, look settings, overrides, blackout)
     under `self._lock`, keeping lock hold times to microseconds.
  2. Advances video playback using `time.monotonic()` pacing at
     `video_fps * playback_speed`, decoding frames only when due (prevents CPU waste
     when paused or on high-Hz DMX output).
  3. Runs `VideoAnalyzer.analyze_frame()` whenever a new video frame arrives (or
     when zones/mode change while paused), updating `last_analysis`.
  4. Runs `DMXMapper.map_frame(..., dt_s)` EVERY tick so:
       - Exponential smoothing glides stay silky smooth even between video frames.
       - Simple Desk manual override faders respond instantaneously when video is paused.
       - Blackout drops DMX channels to 0 within a single tick (~28 ms).
  5. Sends the 512-byte buffer to the active `DMXBackend` (mock / USB-DMX / Art-Net / sACN / QLC+).
  6. Stores the latest `EngineSnapshot` atomically so the Qt GUI thread simply polls
     it on a ~30 FPS `QTimer` — completely decoupling UI repaints from DMX timing!
"""

from __future__ import annotations

import copy
import threading
import time
from dataclasses import dataclass, field

import cv2
import numpy as np

from .dmx_mapper import DMXMapper, FixtureOutputState
from .dmx_output import DMXBackend, MockDMXBackend, create_backend
from .models import Fixture, LookSettings, OutputSettings, ProjectConfig, Zone
from .video_analyzer import FrameAnalysis, VideoAnalyzer


@dataclass
class EngineSnapshot:
    """Thread-safe snapshot of live engine telemetry consumed by the UI."""

    preview_rgb: np.ndarray | None = None
    analysis: FrameAnalysis | None = None
    swatches: list[FixtureOutputState] = field(default_factory=list)
    dmx_frame: bytes = bytes(512)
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
    looped_event: int = 0  # Increments whenever playback wraps around (audio resync hint)


class LightingEngine:
    """Coordinates OpenCV video analysis, DMX mapping, and pluggable hardware output."""

    def __init__(self, project: ProjectConfig | None = None) -> None:
        self._lock = threading.RLock()
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None

        self._analyzer = VideoAnalyzer()
        self._mapper = DMXMapper()
        self._backend: DMXBackend = MockDMXBackend()

        cfg = project if project is not None else ProjectConfig()
        self._zones: list[Zone] = copy.deepcopy(cfg.zones)
        self._fixtures: list[Fixture] = copy.deepcopy(cfg.fixtures)
        self._look: LookSettings = copy.deepcopy(cfg.look)
        self._output: OutputSettings = copy.deepcopy(cfg.output)
        self._manual_overrides: dict[str, int] = dict(cfg.manual_overrides)
        self._playback_speed: float = float(cfg.playback_speed)
        self._loop_video: bool = bool(cfg.loop)
        self._playing: bool = False
        self._blackout: bool = False

        # Pending one-shot commands from the UI thread
        self._pending_seek: int | None = None
        self._force_reanalyze: bool = False
        self._current_bgr: np.ndarray | None = None
        self._current_rgb_preview: np.ndarray | None = None
        self._last_analysis: FrameAnalysis | None = None
        self._video_error: str = ""
        self._output_error: str = ""
        self._looped_event: int = 0

        self._snapshot = EngineSnapshot()
        self._snapshot_lock = threading.Lock()

        # Connect initial mock backend safely so Dry-Run works out of the box.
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
            self._backend.disconnect()
            self._analyzer.close()

    def get_snapshot(self) -> EngineSnapshot:
        with self._snapshot_lock:
            return self._snapshot

    # ------------------------------------------------------------------
    # Video Controls
    # ------------------------------------------------------------------

    def load_video(self, path: str) -> tuple[bool, str]:
        with self._lock:
            self._playing = False
            ok, err = self._analyzer.open(path)
            if not ok:
                self._video_error = err
                self._current_bgr = None
                self._current_rgb_preview = None
                self._last_analysis = None
                self._mapper.reset()
                self._publish_snapshot(bytes(512), [], 0.0, 0.0)
                return False, err

            self._video_error = ""
            self._mapper.reset()
            first = self._analyzer.seek(0)
            self._set_current_frame(first)
            self._force_reanalyze = True
            return True, ""

    def set_playing(self, playing: bool) -> None:
        with self._lock:
            if playing and not self._analyzer.is_open:
                return
            self._playing = bool(playing)

    def toggle_play(self) -> bool:
        with self._lock:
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
        with self._lock:
            self._backend.disconnect()
            self._output_error = ""

    def _connect_backend_locked(self, settings: OutputSettings) -> tuple[bool, str]:
        self._backend.disconnect()
        self._backend = create_backend(settings)
        ok, err = self._backend.connect()
        self._output_error = "" if ok else err
        return ok, err

    def apply_project(self, project: ProjectConfig) -> None:
        with self._lock:
            self._zones = [z.clamped() for z in project.zones]
            self._fixtures = copy.deepcopy(project.fixtures)
            self._look = copy.deepcopy(project.look)
            self._output = copy.deepcopy(project.output)
            self._manual_overrides = dict(project.manual_overrides)
            self._playback_speed = float(project.playback_speed)
            self._loop_video = bool(project.loop)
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
        # Cap preview dimensions to keep Qt QImage uploads crisp and fast.
        h, w = bgr.shape[:2]
        max_w = 960
        if w > max_w:
            scale = max_w / float(w)
            resized = cv2.resize(bgr, (max_w, max(1, int(h * scale))), interpolation=cv2.INTER_AREA)
        else:
            resized = bgr
        self._current_rgb_preview = np.ascontiguousarray(cv2.cvtColor(resized, cv2.COLOR_BGR2RGB))

    def _publish_snapshot(
        self,
        dmx_frame: bytes,
        swatches: list[FixtureOutputState],
        analysis_fps: float,
        output_fps: float,
    ) -> None:
        snap = EngineSnapshot(
            preview_rgb=self._current_rgb_preview,
            analysis=self._last_analysis,
            swatches=swatches,
            dmx_frame=dmx_frame,
            position_frame=self._analyzer.position_frame,
            frame_count=self._analyzer.frame_count,
            position_s=self._analyzer.position_s,
            duration_s=self._analyzer.duration_s,
            video_fps=self._analyzer.fps if self._analyzer.is_open else 0.0,
            video_size=(self._analyzer.width, self._analyzer.height),
            analysis_fps=analysis_fps,
            output_fps=output_fps,
            playing=self._playing,
            blackout=self._blackout,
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
                self._force_reanalyze = False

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
                    # Skip at most 2 frames if decoding lags behind real time.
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

                current_bgr = self._current_bgr

                # Analyze only when a new frame arrived or user tweaked zones/palette count.
                if current_bgr is not None and (new_frame_ready or force_reanalyze):
                    self._last_analysis = self._analyzer.analyze_frame(
                        current_bgr,
                        zones=zones,
                        dominant_count=look.dominant_count,
                        motion_weight=look.motion_weight,
                        motion_sensitivity=look.motion_sensitivity,
                    )
                    ana_fps_counter += 1

                analysis = self._last_analysis

            # Compute smoothed DMX values outside the lock so UI never stalls.
            dmx_buf, swatches = self._mapper.map_frame(
                analysis=analysis,
                fixtures=fixtures,
                look=look,
                dt_s=dt,
                universe=output_cfg.universe,
                manual_overrides=overrides,
                blackout=blackout,
            )
            dmx_bytes = bytes(dmx_buf)

            # Transmit to active backend safely.
            with self._lock:
                if self._backend.connected:
                    ok, err = self._backend.send_frame(dmx_bytes)
                    if not ok and err:
                        self._output_error = err
                out_fps_counter += 1

                if now - fps_window_start >= 0.5:
                    elapsed = now - fps_window_start
                    measured_out_fps = out_fps_counter / elapsed
                    measured_ana_fps = ana_fps_counter / elapsed
                    out_fps_counter = 0
                    ana_fps_counter = 0
                    fps_window_start = now

                self._publish_snapshot(dmx_bytes, swatches, measured_ana_fps, measured_out_fps)

            # Sleep remaining time to hit configured DMX refresh rate.
            target_period = 1.0 / max(5.0, min(44.0, float(output_cfg.refresh_hz)))
            work_time = time.monotonic() - now
            sleep_time = target_period - work_time
            if sleep_time > 0.001:
                self._stop_event.wait(timeout=sleep_time)
