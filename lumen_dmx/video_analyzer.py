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
KMEANS_WIDTH = 96
KMEANS_HEIGHT = 54

# Dominant-color tuning.
CANDIDATE_CLUSTERS = 12  # over-cluster so small accents get their own group
MIN_ACCENT_WEIGHT = 0.008  # ignore clusters under 0.8% of the frame (specks, noise)
DISTINCT_DISTANCE = 45.0  # Lab a/b distance at which two colors count as fully different
SATURATION_BOOST = 1.5  # 1.0 = colors as sampled; higher = richer light output

# Temporal stabilization (scaled by the 0..1 color stability setting).
JUMP_DISTANCE = 0.25  # RGB distance beyond which a change counts as a new color
MAX_FADE_S = 1.5  # easing time constant at full stability
MAX_HOLD_S = 2.0  # how long a new color must persist at full stability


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
        # One entry per palette slot, remembered between frames.
        self._slots: list[dict] = []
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
        self._slots = []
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
        self._slots = []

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
        self._slots = []  # Show the new position's colors immediately.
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
                self._slots = []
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
        color_stability: float = 0.0,
        dt_s: float = 1.0 / 30.0,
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

        dominant_colors, dominant_weights = self._stabilize_colors(
            dominant_colors, dominant_weights, color_stability, dt_s
        )

        return FrameAnalysis(
            zone_colors=zone_colors,
            dominant_colors=dominant_colors,
            dominant_weights=dominant_weights,
            mean_color=mean_color,
            brightness=float(np.clip(brightness, 0.0, 1.0)),
            motion=motion,
            energy=energy,
        )

    def _stabilize_colors(
        self,
        colors: list[tuple[float, float, float]],
        weights: list[float],
        stability: float,
        dt_s: float,
    ) -> tuple[list[tuple[float, float, float]], list[float]]:
        """Keep each palette slot steady from frame to frame.

        Small changes are eased in. A very different color must persist for a
        while before the slot moves to it, so brief flickers are ignored.
        """
        stability = max(0.0, min(1.0, float(stability)))
        new = [np.array(c, dtype=np.float32) for c in colors]
        if stability <= 0.0 or len(self._slots) != len(new):
            self._slots = [
                {"color": c, "weight": w, "pending": None, "held": 0.0, "away": 0.0}
                for c, w in zip(new, weights)
            ]
            return colors, weights

        # Pair new colors with slots by similarity, not by ranking order.
        pairs = sorted(
            (float(np.linalg.norm(slot["color"] - c)), i, j)
            for i, slot in enumerate(self._slots)
            for j, c in enumerate(new)
        )
        match: dict[int, int] = {}
        for _, i, j in pairs:
            if i not in match and j not in match.values():
                match[i] = j

        dt_s = max(0.0, min(0.25, float(dt_s)))
        blend = 1.0 - float(np.exp(-dt_s / (stability * MAX_FADE_S)))
        hold_s = stability * MAX_HOLD_S

        for i, slot in enumerate(self._slots):
            target = new[match[i]]
            if np.linalg.norm(target - slot["color"]) <= JUMP_DISTANCE:
                slot.update(pending=None, held=0.0, away=0.0)
                move = True
            else:
                slot["away"] += dt_s
                pending = slot["pending"]
                if pending is not None and np.linalg.norm(target - pending) <= JUMP_DISTANCE:
                    slot["held"] += dt_s
                else:
                    slot.update(pending=target, held=0.0)
                # "away" stops constantly changing footage from freezing a slot.
                move = slot["held"] >= hold_s or slot["away"] >= 3.0 * hold_s
            if move:
                slot["color"] = slot["color"] + blend * (target - slot["color"])
                slot["weight"] += blend * (weights[match[i]] - slot["weight"])

        return (
            [tuple(float(v) for v in s["color"]) for s in self._slots],
            [float(s["weight"]) for s in self._slots],
        )

    def _extract_dominant_colors(
        self, rgb_norm: np.ndarray, k: int
    ) -> tuple[list[tuple[float, float, float]], list[float]]:
        """Pick K colors: the main scene color first, then vivid, distinct accents."""
        tiny = cv2.resize(rgb_norm, (KMEANS_WIDTH, KMEANS_HEIGHT), interpolation=cv2.INTER_AREA)
        pixels = tiny.reshape(-1, 3).astype(np.float32)

        # Avoid OpenCV assertion errors if frame has fewer unique colors than k.
        if len(pixels) < k:
            mean = pixels.mean(axis=0)
            col = (float(mean[0]), float(mean[1]), float(mean[2]))
            return [col] * k, [1.0 / k] * k

        # Fast check for nearly uniform frames.
        if float(pixels.std(axis=0).max()) < 1e-3:
            mean = pixels.mean(axis=0)
            col = (float(mean[0]), float(mean[1]), float(mean[2]))
            return [col] * k, [1.0 / k] * k

        # Cluster in Lab, where distance roughly matches perceived color difference.
        # Lightness is down-weighted so shades of one hue don't use up the clusters.
        lab = cv2.cvtColor(pixels.reshape(1, -1, 3), cv2.COLOR_RGB2LAB).reshape(-1, 3)
        features = (lab * np.array([0.5, 1.0, 1.0], dtype=np.float32)).astype(np.float32)
        n = min(max(CANDIDATE_CLUSTERS, k), len(pixels))

        criteria = (cv2.TERM_CRITERIA_EPS + cv2.TERM_CRITERIA_MAX_ITER, 10, 0.5)
        # Deterministic seed keeps dominant swatches from jumping randomly across frames.
        cv2.setRNGSeed(42)
        try:
            _, labels, _ = cv2.kmeans(features, n, None, criteria, 1, cv2.KMEANS_PP_CENTERS)
        except cv2.error:
            mean = pixels.mean(axis=0)
            col = (float(mean[0]), float(mean[1]), float(mean[2]))
            return [col] * k, [1.0 / k] * k
        labels = labels.ravel()

        # How colorful each pixel looks: saturation times brightness (= max - min).
        chroma = pixels.max(axis=1) - pixels.min(axis=1)

        colors: list[np.ndarray] = []
        weights: list[float] = []
        ab: list[np.ndarray] = []
        for idx in range(n):
            members = np.flatnonzero(labels == idx)
            if members.size == 0:
                continue
            # Represent the cluster by its most colorful 10%, so averaging
            # doesn't wash a glowing accent into mud.
            vivid = members[chroma[members] >= np.percentile(chroma[members], 90)]
            colors.append(pixels[vivid].mean(axis=0))
            weights.append(members.size / len(pixels))
            ab.append(lab[vivid, 1:].mean(axis=0))

        col_arr = np.array(colors)
        w = np.array(weights)
        ab_arr = np.array(ab)
        vibrance = col_arr.max(axis=1) - col_arr.min(axis=1)

        # First pick: the main color of the scene (coverage matters most).
        chosen = [int(np.argmax(w * (0.3 + vibrance)))]
        nearest = np.linalg.norm(ab_arr - ab_arr[chosen[0]], axis=1)

        # Later picks: vivid colors that differ from those already chosen.
        # The fourth root lets a small bright accent compete with a large background.
        base = np.power(w, 0.25) * np.square(vibrance + 0.05)
        base[w < MIN_ACCENT_WEIGHT] *= 0.05
        while len(chosen) < min(k, len(colors)):
            distinct = np.clip(nearest / DISTINCT_DISTANCE, 0.0, 1.0)
            score = base * (0.05 + distinct**2)
            score[chosen] = -1.0
            best = int(np.argmax(score))
            chosen.append(best)
            nearest = np.minimum(nearest, np.linalg.norm(ab_arr - ab_arr[best], axis=1))

        # Weight = share of the frame closest to each chosen color.
        dist = np.linalg.norm(pixels[:, None, :] - col_arr[chosen][None, :, :], axis=2)
        share = np.bincount(dist.argmin(axis=1), minlength=len(chosen)) / len(pixels)

        # Push each color away from gray, keeping its brightest channel unchanged.
        picked = col_arr[chosen]
        peak = picked.max(axis=1, keepdims=True)
        boosted = np.clip(peak - (peak - picked) * SATURATION_BOOST, 0.0, 1.0)
        out_colors = [tuple(float(v) for v in c) for c in boosted]
        out_weights = [float(v) for v in share]
        # Keep the documented length of k.
        while len(out_colors) < k:
            out_colors.append(out_colors[0])
            out_weights.append(0.0)
        return out_colors, out_weights
