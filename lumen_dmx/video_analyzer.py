"""Real-time video decoding and expressive frame analysis engine.

Rather than strict 1:1 pixel mapping, this module summarizes each video frame into:
  1. Soft Gaussian-feathered region/zone RGB averages (no harsh edge flicker).
  2. Top-N dominant colors extracted via fast k-means clustering on a downsampled frame.
  3. Luminance brightness and inter-frame motion energy metrics for expressive dimmer pulses.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import cv2
import numpy as np

from .models import Zone


# Analysis runs on a compact frame for low latency (< 2 ms/frame on CPU).
ANALYSIS_WIDTH = 160
ANALYSIS_HEIGHT = 90
KMEANS_WIDTH = 64
KMEANS_HEIGHT = 36


@dataclass
class FrameAnalysis:
    """Extracted lighting features for a single video frame."""

    zone_colors: dict[str, tuple[float, float, float]] = field(default_factory=dict)
    dominant_colors: list[tuple[float, float, float]] = field(default_factory=list)
    dominant_weights: list[float] = field(default_factory=list)
    mean_color: tuple[float, float, float] = (0.0, 0.0, 0.0)
    brightness: float = 0.0  # 0..1 perceptual luminance
    motion: float = 0.0  # 0..1 inter-frame motion delta
    energy: float = 0.0  # 0..1 combined brightness + motion metric


class VideoAnalyzer:
    """OpenCV video reader paired with cached soft-zone and dominant-color analyzers."""

    def __init__(self) -> None:
        self._cap: cv2.VideoCapture | None = None
        self.path: str = ""
        self.fps: float = 30.0
        self.frame_count: int = 0
        self.width: int = 0
        self.height: int = 0
        self.position_frame: int = 0
        self.last_error: str = ""

        # Previous grayscale working frame for inter-frame motion delta.
        self._prev_gray: np.ndarray | None = None
        # Cached soft 2D Gaussian-feathered masks keyed by zone geometry.
        self._mask_cache: dict[tuple[float, float, float, float, float, int, int], np.ndarray] = {}

    @property
    def is_open(self) -> bool:
        return self._cap is not None and self._cap.isOpened()

    @property
    def duration_s(self) -> float:
        if self.fps <= 0.0 or self.frame_count <= 0:
            return 0.0
        return self.frame_count / self.fps

    @property
    def position_s(self) -> float:
        if self.fps <= 0.0:
            return 0.0
        return self.position_frame / self.fps

    def open(self, path: str | Path) -> tuple[bool, str]:
        """Open a video file gracefully, reporting missing files or unsupported codecs."""
        self.close()
        target = Path(path)
        if not target.exists():
            self.last_error = f"Video file not found: {target}"
            return False, self.last_error

        cap = cv2.VideoCapture(str(target))
        if not cap.isOpened():
            cap.release()
            self.last_error = (
                f"Could not open '{target.name}'. "
                "The codec may be missing or unsupported by this OpenCV/FFmpeg build."
            )
            return False, self.last_error

        # Verify we can actually decode the first frame (catches broken/codec-less files).
        ok, first_frame = cap.read()
        if not ok or first_frame is None:
            cap.release()
            self.last_error = (
                f"Opened '{target.name}', but failed to decode its first frame. "
                "Try re-encoding to H.264/MP4 or MJPEG/AVI."
            )
            return False, self.last_error

        cap.set(cv2.CAP_PROP_POS_FRAMES, 0)
        self._cap = cap
        self.path = str(target)
        raw_fps = float(cap.get(cv2.CAP_PROP_FPS) or 0.0)
        self.fps = raw_fps if 1.0 <= raw_fps <= 240.0 else 30.0
        self.frame_count = max(1, int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0))
        self.width = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH) or first_frame.shape[1])
        self.height = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT) or first_frame.shape[0])
        self.position_frame = 0
        self._prev_gray = None
        self.last_error = ""
        return True, ""

    def close(self) -> None:
        if self._cap is not None:
            try:
                self._cap.release()
            except Exception:
                pass
        self._cap = None
        self.path = ""
        self.frame_count = 0
        self.width = 0
        self.height = 0
        self.position_frame = 0
        self._prev_gray = None

    def reset_motion_history(self) -> None:
        self._prev_gray = None

    def seek(self, frame_index: int) -> np.ndarray | None:
        """Seek to a frame index (0-based) and return the decoded BGR frame if available."""
        if not self.is_open or self._cap is None:
            return None
        target = max(0, min(max(0, self.frame_count - 1), int(frame_index)))
        self._cap.set(cv2.CAP_PROP_POS_FRAMES, target)
        ok, frame = self._cap.read()
        if not ok or frame is None:
            return None
        self.position_frame = target
        self._prev_gray = None  # Avoid a false motion spike after a jump/scrub.
        return frame

    def read_frame(self, loop: bool = True) -> tuple[bool, np.ndarray | None, bool]:
        """Read the next BGR frame.

        Returns:
            (success, frame, looped_around)
        """
        if not self.is_open or self._cap is None:
            return False, None, False

        ok, frame = self._cap.read()
        if ok and frame is not None:
            pos = int(self._cap.get(cv2.CAP_PROP_POS_FRAMES) or (self.position_frame + 1))
            self.position_frame = max(0, pos - 1)
            return True, frame, False

        if loop:
            self._cap.set(cv2.CAP_PROP_POS_FRAMES, 0)
            ok, frame = self._cap.read()
            if ok and frame is not None:
                self.position_frame = 0
                self._prev_gray = None
                return True, frame, True

        return False, None, False

    def _get_zone_mask(self, zone: Zone, height: int, width: int) -> np.ndarray:
        """Build or fetch a normalized soft-edged 2D weight mask for a zone.

        Supports both `rect` (separable box falloff) and `circle` (radial elliptical
        spotlight falloff). Using a feathered cosine taper prevents sudden color
        jumps when bright objects cross a zone boundary.
        """
        z = zone.clamped()
        key = (
            round(z.x, 3),
            round(z.y, 3),
            round(z.w, 3),
            round(z.h, 3),
            round(z.feather, 3),
            z.shape,
            height,
            width,
        )
        cached = self._mask_cache.get(key)
        if cached is not None:
            return cached

        # Prevent unbounded cache growth when dragging a box continuously.
        if len(self._mask_cache) > 128:
            self._mask_cache.clear()

        yy = np.linspace(0.0, 1.0, height, dtype=np.float32)[:, None]
        xx = np.linspace(0.0, 1.0, width, dtype=np.float32)[None, :]

        cx = z.x + z.w * 0.5
        cy = z.y + z.h * 0.5
        half_w = max(0.025, z.w * 0.5)
        half_h = max(0.025, z.h * 0.5)

        dx = np.abs(xx - cx) / half_w
        dy = np.abs(yy - cy) / half_h

        if z.shape == "circle":
            dist = np.sqrt(dx * dx + dy * dy)
            if z.feather <= 0.01:
                mask = (dist <= 1.0).astype(np.float32)
            else:
                inner = max(0.0, 1.0 - z.feather)
                outer = 1.0 + z.feather * 0.40
                w_rad = np.clip((outer - dist) / max(1e-4, outer - inner), 0.0, 1.0)
                mask = (0.5 - 0.5 * np.cos(w_rad * np.pi)).astype(np.float32)
        else:
            if z.feather <= 0.01:
                mask = (
                    (xx >= z.x) & (xx <= z.x + z.w) & (yy >= z.y) & (yy <= z.y + z.h)
                ).astype(np.float32)
            else:
                inner = max(0.0, 1.0 - z.feather)
                outer = 1.0 + z.feather * 0.45
                wx = np.clip((outer - dx) / max(1e-4, outer - inner), 0.0, 1.0)
                wy = np.clip((outer - dy) / max(1e-4, outer - inner), 0.0, 1.0)
                wx = 0.5 - 0.5 * np.cos(wx * np.pi)
                wy = 0.5 - 0.5 * np.cos(wy * np.pi)
                mask = (wx * wy).astype(np.float32)

        total = float(mask.sum())
        if total <= 1e-6:
            px = min(width - 1, max(0, int(cx * width)))
            py = min(height - 1, max(0, int(cy * height)))
            mask = np.zeros((height, width), dtype=np.float32)
            mask[py, px] = 1.0
            total = 1.0

        norm_mask = mask / total
        self._mask_cache[key] = norm_mask
        return norm_mask

    def analyze_frame(
        self,
        bgr_frame: np.ndarray,
        zones: list[Zone],
        dominant_count: int = 4,
        motion_weight: float = 0.55,
        motion_sensitivity: float = 1.8,
    ) -> FrameAnalysis:
        """Analyze a BGR video frame into zone colors, dominant palette, and energy."""
        small_bgr = cv2.resize(
            bgr_frame, (ANALYSIS_WIDTH, ANALYSIS_HEIGHT), interpolation=cv2.INTER_AREA
        )
        small_rgb = cv2.cvtColor(small_bgr, cv2.COLOR_BGR2RGB).astype(np.float32) / 255.0

        # 1. Perceptual luminance brightness (Rec. 709 coefficients).
        luma = (
            0.2126 * small_rgb[:, :, 0]
            + 0.7152 * small_rgb[:, :, 1]
            + 0.0722 * small_rgb[:, :, 2]
        )
        brightness = float(np.mean(luma))

        # 2. Motion delta against previous frame's luminance.
        if self._prev_gray is None or self._prev_gray.shape != luma.shape:
            motion = 0.0
        else:
            diff = np.abs(luma - self._prev_gray)
            raw_motion = float(np.mean(diff))
            # Scale subtle frame-to-frame motion into an expressive 0..1 curve.
            motion = float(np.clip(raw_motion * motion_sensitivity * 4.0, 0.0, 1.0))
        self._prev_gray = luma.copy()

        mw = max(0.0, min(1.0, float(motion_weight)))
        energy = float(np.clip((1.0 - mw) * brightness + mw * motion, 0.0, 1.0))

        # 3. Frame average color.
        mean_rgb = small_rgb.mean(axis=(0, 1))
        mean_color = (float(mean_rgb[0]), float(mean_rgb[1]), float(mean_rgb[2]))

        # 4. Soft-zone weighted averages.
        zone_colors: dict[str, tuple[float, float, float]] = {}
        for zone in zones:
            mask = self._get_zone_mask(zone, ANALYSIS_HEIGHT, ANALYSIS_WIDTH)
            r = float(np.sum(small_rgb[:, :, 0] * mask))
            g = float(np.sum(small_rgb[:, :, 1] * mask))
            b = float(np.sum(small_rgb[:, :, 2] * mask))
            zone_colors[zone.id] = (
                float(np.clip(r, 0.0, 1.0)),
                float(np.clip(g, 0.0, 1.0)),
                float(np.clip(b, 0.0, 1.0)),
            )

        # 5. Dominant color extraction via compact k-means clustering.
        k = max(1, min(8, int(dominant_count)))
        dominant_colors, dominant_weights = self._extract_dominant_colors(small_rgb, k)

        return FrameAnalysis(
            zone_colors=zone_colors,
            dominant_colors=dominant_colors,
            dominant_weights=dominant_weights,
            mean_color=mean_color,
            brightness=float(np.clip(brightness, 0.0, 1.0)),
            motion=motion,
            energy=energy,
        )

    def _extract_dominant_colors(
        self, rgb_norm: np.ndarray, k: int
    ) -> tuple[list[tuple[float, float, float]], list[float]]:
        """Extract top-K dominant colors sorted by perceptual prominence (coverage * vibrance)."""
        tiny = cv2.resize(rgb_norm, (KMEANS_WIDTH, KMEANS_HEIGHT), interpolation=cv2.INTER_AREA)
        pixels = tiny.reshape(-1, 3).astype(np.float32)

        # Avoid OpenCV assertion errors if frame has fewer unique colors than k.
        if len(pixels) < k:
            mean = pixels.mean(axis=0)
            col = (float(mean[0]), float(mean[1]), float(mean[2]))
            return [col] * k, [1.0 / k] * k

        # Fast check for nearly uniform frames.
        if float(pixels.std()) < 1e-3:
            mean = pixels.mean(axis=0)
            col = (float(mean[0]), float(mean[1]), float(mean[2]))
            return [col] * k, [1.0 / k] * k

        criteria = (cv2.TERM_CRITERIA_EPS + cv2.TERM_CRITERIA_MAX_ITER, 10, 0.01)
        # Deterministic seed keeps dominant swatches from jumping randomly across frames.
        cv2.setRNGSeed(42)
        try:
            _, labels, centers = cv2.kmeans(
                pixels, k, None, criteria, 1, cv2.KMEANS_PP_CENTERS
            )
        except cv2.error:
            mean = pixels.mean(axis=0)
            col = (float(mean[0]), float(mean[1]), float(mean[2]))
            return [col] * k, [1.0 / k] * k

        counts = np.bincount(labels.flatten(), minlength=k).astype(np.float32)
        total = max(1.0, float(counts.sum()))
        weights = counts / total

        # Score clusters so vivid, lit regions outrank tiny dark background shadows slightly,
        # while still honoring overall frame coverage.
        entries: list[tuple[float, tuple[float, float, float], float]] = []
        for idx in range(k):
            c = np.clip(centers[idx], 0.0, 1.0)
            r, g, b = float(c[0]), float(c[1]), float(c[2])
            mx = max(r, g, b)
            mn = min(r, g, b)
            sat = (mx - mn) / mx if mx > 1e-4 else 0.0
            prominence = float(weights[idx]) * (0.45 + 0.55 * (0.5 * sat + 0.5 * mx))
            entries.append((prominence, (r, g, b), float(weights[idx])))

        entries.sort(key=lambda item: item[0], reverse=True)
        colors = [item[1] for item in entries]
        sorted_weights = [item[2] for item in entries]
        return colors, sorted_weights
