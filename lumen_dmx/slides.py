"""ProPresenter-style editable slide data model and fast headless frame renderer.

Each slide renders into a standard BGR NumPy frame that feeds straight into
`VideoAnalyzer` -> `DMXMapper` -> DMX output, supporting animated gradients,
organic plasma/auras, radial energy pulses, solid colors, images, and looping
videos with smooth crossfade transitions between slides.
"""

from __future__ import annotations

import copy
import math
from dataclasses import dataclass, field
from pathlib import Path

import cv2
import numpy as np

from .models import LookSettings, Zone, make_id


SLIDE_KINDS: list[tuple[str, str]] = [
    ("gradient", "Moving Gradient"),
    ("plasma", "Plasma / Aura"),
    ("pulse", "Beat Pulse"),
    ("solid", "Solid Color"),
    ("static", "Static Fixture Colors"),
    ("image", "Image File"),
    ("video", "Video Loop"),
]

# ProPresenter-style color-coded cue group labels (hex badge accents)
SLIDE_GROUPS: dict[str, str] = {
    "Intro": "#0ea5e9",
    "Verse": "#22c55e",
    "Chorus": "#f97316",
    "Bridge": "#a855f7",
    "Peak": "#ef4444",
    "Outro": "#64748b",
    "Custom": "#eab308",
}

SLIDE_GROUP_NAMES: list[str] = list(SLIDE_GROUPS.keys())


def hex_to_bgr(hex_color: str) -> tuple[int, int, int]:
    """Parse '#RRGGBB' (or 'RRGGBB') into (B, G, R) 0..255 ints safely."""
    s = (hex_color or "").strip().lstrip("#")
    if len(s) == 3:
        s = "".join(ch * 2 for ch in s)
    if len(s) != 6:
        return (200, 140, 40)
    try:
        r = int(s[0:2], 16)
        g = int(s[2:4], 16)
        b = int(s[4:6], 16)
        return (b, g, r)
    except ValueError:
        return (200, 140, 40)


def hex_to_rgb_f32(hex_color: str) -> np.ndarray:
    b, g, r = hex_to_bgr(hex_color)
    return np.array([r, g, b], dtype=np.float32) / 255.0


def hex_to_bgr_f32(hex_color: str) -> np.ndarray:
    b, g, r = hex_to_bgr(hex_color)
    return np.array([b, g, r], dtype=np.float32) / 255.0


@dataclass
class Slide:
    """Single editable, sequentiable visual slide cue."""

    id: str
    title: str = "New Slide"
    group: str = "Verse"
    kind: str = "gradient"  # gradient, plasma, pulse, solid, image, video
    color_a: str = "#0ea5e9"
    color_b: str = "#9333ea"
    text: str = ""
    text_color: str = "#ffffff"
    show_text: bool = False
    angle_deg: float = 25.0
    motion_speed: float = 1.0
    media_path: str = ""
    transition_ms: float = 650.0
    duration_s: float = 6.0  # Auto-advance hold time in seconds (0 = manual hold)
    use_global_zones: bool = True
    custom_zones: list[Zone] = field(default_factory=list)
    use_global_analysis: bool = True
    custom_analysis: LookSettings | None = None
    # "static" slides only: fixture ID -> '#RRGGBB'. Fixtures not listed stay off.
    fixture_colors: dict[str, str] = field(default_factory=dict)
    # Key that puts this slide live, e.g. "C" or "Shift+C"; empty for none.
    hotkey: str = ""

    def copy(self) -> "Slide":
        """Return a deep copy preserving the same slide ID."""
        return Slide(
            id=self.id,
            title=self.title,
            group=self.group,
            kind=self.kind,
            color_a=self.color_a,
            color_b=self.color_b,
            text=self.text,
            text_color=self.text_color,
            show_text=self.show_text,
            angle_deg=self.angle_deg,
            motion_speed=self.motion_speed,
            media_path=self.media_path,
            transition_ms=self.transition_ms,
            duration_s=self.duration_s,
            use_global_zones=self.use_global_zones,
            custom_zones=[z.clamped() for z in self.custom_zones],
            use_global_analysis=self.use_global_analysis,
            custom_analysis=copy.deepcopy(self.custom_analysis) if self.custom_analysis is not None else None,
            fixture_colors=dict(self.fixture_colors),
            hotkey=self.hotkey,
        )

    def clone(self) -> "Slide":
        """Return a deep duplicate with a new ID and ' Copy' suffix."""
        cloned = self.copy()
        cloned.id = make_id("slide")
        cloned.title = f"{self.title} Copy"
        cloned.hotkey = ""  # a key fires one slide only
        return cloned


def default_slides() -> list[Slide]:
    """Starter 6-slide stage lighting sequence inspired by ProPresenter."""
    return [
        Slide(
            id="slide_intro",
            title="Intro Wash",
            group="Intro",
            kind="gradient",
            color_a="#0284c7",
            color_b="#4f46e5",
            text="WELCOME",
            angle_deg=20.0,
            motion_speed=0.9,
            transition_ms=800.0,
            duration_s=5.0,
        ),
        Slide(
            id="slide_verse1",
            title="Verse 1",
            group="Verse",
            kind="plasma",
            color_a="#0d9488",
            color_b="#f59e0b",
            text="VERSE 1",
            angle_deg=45.0,
            motion_speed=0.8,
            transition_ms=700.0,
            duration_s=6.0,
        ),
        Slide(
            id="slide_chorus",
            title="Chorus Drop",
            group="Chorus",
            kind="pulse",
            color_a="#ec4899",
            color_b="#fbbf24",
            text="CHORUS",
            angle_deg=0.0,
            motion_speed=1.3,
            transition_ms=400.0,
            duration_s=6.0,
        ),
        Slide(
            id="slide_bridge",
            title="Bridge Calm",
            group="Bridge",
            kind="gradient",
            color_a="#10b981",
            color_b="#2563eb",
            text="BRIDGE",
            angle_deg=135.0,
            motion_speed=0.6,
            transition_ms=1000.0,
            duration_s=6.0,
        ),
        Slide(
            id="slide_peak",
            title="Peak Energy",
            group="Peak",
            kind="pulse",
            color_a="#ef4444",
            color_b="#22d3ee",
            text="PEAK",
            angle_deg=90.0,
            motion_speed=1.8,
            transition_ms=300.0,
            duration_s=5.0,
        ),
        Slide(
            id="slide_outro",
            title="Outro Fade",
            group="Outro",
            kind="plasma",
            color_a="#6366f1",
            color_b="#1e1b4b",
            text="GOODNIGHT",
            angle_deg=210.0,
            motion_speed=0.4,
            transition_ms=1200.0,
            duration_s=5.0,
        ),
    ]


class SlideRenderer:
    """Fast CPU BGR renderer for animated slides with media caching & video looping."""

    def __init__(self) -> None:
        self._grid_cache: dict[tuple[int, int], tuple[np.ndarray, np.ndarray]] = {}
        self._image_cache: dict[tuple[str, int, int], np.ndarray | None] = {}
        self._video_caps: dict[str, cv2.VideoCapture] = {}
        self._video_frames: dict[str, np.ndarray] = {}

    def close(self) -> None:
        for cap in self._video_caps.values():
            try:
                cap.release()
            except Exception:
                pass
        self._video_caps.clear()
        self._video_frames.clear()
        self._image_cache.clear()

    def _get_grids(self, width: int, height: int) -> tuple[np.ndarray, np.ndarray]:
        key = (width, height)
        cached = self._grid_cache.get(key)
        if cached is not None:
            return cached
        xx = np.linspace(0.0, 1.0, width, dtype=np.float32)[None, :]
        yy = np.linspace(0.0, 1.0, height, dtype=np.float32)[:, None]
        if len(self._grid_cache) > 8:
            self._grid_cache.clear()
        self._grid_cache[key] = (xx, yy)
        return xx, yy

    def _load_image_cover(self, path_str: str, width: int, height: int) -> np.ndarray | None:
        if not path_str:
            return None
        key = (path_str, width, height)
        if key in self._image_cache:
            return self._image_cache[key]
        p = Path(path_str)
        if not p.exists():
            self._image_cache[key] = None
            return None
        img = cv2.imread(str(p), cv2.IMREAD_COLOR)
        if img is None:
            self._image_cache[key] = None
            return None
        # Aspect-fill resize (cover) so there are no black letterbox bars.
        ih, iw = img.shape[:2]
        scale = max(width / max(1, iw), height / max(1, ih))
        nw = max(width, int(round(iw * scale)))
        nh = max(height, int(round(ih * scale)))
        resized = cv2.resize(img, (nw, nh), interpolation=cv2.INTER_AREA)
        x0 = (nw - width) // 2
        y0 = (nh - height) // 2
        cropped = np.ascontiguousarray(resized[y0 : y0 + height, x0 : x0 + width])
        if len(self._image_cache) > 24:
            self._image_cache.clear()
        self._image_cache[key] = cropped
        return cropped

    def _read_video_cover(self, path_str: str, width: int, height: int, advance: bool) -> np.ndarray | None:
        if not path_str:
            return None
        p = Path(path_str)
        if not p.exists():
            return None
        cap = self._video_caps.get(path_str)
        if cap is None or not cap.isOpened():
            cap = cv2.VideoCapture(str(p))
            if not cap.isOpened():
                cap.release()
                return None
            self._video_caps[path_str] = cap
            advance = True

        if advance or path_str not in self._video_frames:
            ok, frame = cap.read()
            if not ok or frame is None:
                cap.set(cv2.CAP_PROP_POS_FRAMES, 0)
                ok, frame = cap.read()
            if not ok or frame is None:
                return self._video_frames.get(path_str)
            self._video_frames[path_str] = frame

        raw = self._video_frames.get(path_str)
        if raw is None:
            return None
        ih, iw = raw.shape[:2]
        scale = max(width / max(1, iw), height / max(1, ih))
        nw = max(width, int(round(iw * scale)))
        nh = max(height, int(round(ih * scale)))
        resized = cv2.resize(raw, (nw, nh), interpolation=cv2.INTER_AREA)
        x0 = (nw - width) // 2
        y0 = (nh - height) // 2
        return np.ascontiguousarray(resized[y0 : y0 + height, x0 : x0 + width])

    def _draw_overlay_text(self, frame: np.ndarray, slide: Slide) -> np.ndarray:
        text = (slide.text or "").strip()
        if not slide.show_text or not text:
            return frame

        h, w = frame.shape[:2]
        font = cv2.FONT_HERSHEY_SIMPLEX
        lines = text.splitlines()[:4]
        scale = max(0.45, min(2.2, (h / 360.0) * (1.25 if len(lines) == 1 else 0.92)))
        thickness = max(1, int(round(scale * 2.4)))
        line_gap = int(round(h * 0.13))
        total_h = (len(lines) - 1) * line_gap
        txt_bgr = hex_to_bgr(slide.text_color)

        for idx, line in enumerate(lines):
            (tw, th), _ = cv2.getTextSize(line, font, scale, thickness)
            if tw > w * 0.90:
                fit_scale = scale * (w * 0.90) / max(1, tw)
                fit_thick = max(1, int(round(fit_scale * 2.3)))
                (tw, th), _ = cv2.getTextSize(line, font, fit_scale, fit_thick)
            else:
                fit_scale = scale
                fit_thick = thickness

            x = max(8, (w - tw) // 2)
            y = int((h // 2) - (total_h // 2) + idx * line_gap + (th // 2))
            # Soft dark drop shadow keeps text legible over bright visuals.
            cv2.putText(frame, line, (x + 2, y + 3), font, fit_scale, (0, 0, 0), fit_thick + 2, cv2.LINE_AA)
            cv2.putText(frame, line, (x, y), font, fit_scale, txt_bgr, fit_thick, cv2.LINE_AA)
        return frame

    def render_slide(
        self,
        slide: Slide,
        t_s: float,
        width: int = 640,
        height: int = 360,
        advance_video: bool = True,
        draw_text: bool = True,
    ) -> np.ndarray:
        """Render a single BGR uint8 frame for `slide` at animation time `t_s`."""
        ca = hex_to_bgr_f32(slide.color_a)
        cb = hex_to_bgr_f32(slide.color_b)
        t = float(t_s) * max(0.0, float(slide.motion_speed))
        xx, yy = self._get_grids(width, height)

        kind = slide.kind
        frame: np.ndarray | None = None

        if kind == "static":
            # One stripe per fixture color, so thumbnails and preview show the look.
            frame = np.zeros((height, width, 3), dtype=np.uint8)
            colors = list(slide.fixture_colors.values())
            for i, hex_color in enumerate(colors):
                x0, x1 = i * width // len(colors), (i + 1) * width // len(colors)
                frame[:, x0:x1] = hex_to_bgr(hex_color)
            return self._draw_overlay_text(frame, slide)

        if kind == "image":
            img = self._load_image_cover(slide.media_path, width, height)
            if img is not None:
                frame = img.copy()
            else:
                kind = "gradient"  # Friendly fallback if image path is missing/empty
        elif kind == "video":
            vid = self._read_video_cover(slide.media_path, width, height, advance=advance_video)
            if vid is not None:
                frame = vid.copy()
            else:
                kind = "gradient"

        if frame is None:
            if kind == "solid":
                # Subtle living breathing shimmer so solid washes feel alive on stage
                pulse = 0.90 + 0.10 * math.sin(t * 2.0)
                solid_col = np.clip(ca * 255.0 * pulse, 0, 255).astype(np.uint8)
                frame = np.empty((height, width, 3), dtype=np.uint8)
                frame[:, :] = solid_col

            elif kind == "plasma":
                # Smooth multi-wave organic aura blending color_a & color_b
                w1 = np.sin(xx * 4.2 + t * 1.1)
                w2 = np.cos(yy * 3.8 - t * 0.9)
                w3 = np.sin((xx + yy) * 3.2 + t * 0.7)
                mix = 0.5 + 0.5 * ((w1 + w2 + w3) / 3.0)
                mix = np.clip(mix, 0.0, 1.0)[:, :, None]
                shimmer = (0.78 + 0.22 * np.sin((xx - yy) * 5.0 - t * 1.3))[:, :, None]
                rgb_f = (ca[None, None, :] * (1.0 - mix) + cb[None, None, :] * mix) * shimmer
                frame = np.clip(rgb_f * 255.0, 0, 255).astype(np.uint8)

            elif kind == "pulse":
                # Energetic radial beat ring expanding every ~0.85s
                beat = (1.0 - (t * 1.15) % 1.0) ** 2.0
                dx = xx - 0.5
                dy = (yy - 0.5) * (height / max(1.0, float(width)))
                dist = np.sqrt(dx * dx + dy * dy)
                ring_pos = 0.05 + (1.0 - beat) * 0.52
                ring = np.exp(-((dist - ring_pos) ** 2) / 0.008)
                core = np.exp(-dist * 2.3) * (0.35 + 0.65 * beat)
                mix = np.clip(dist * 1.65 + 0.25 * np.sin(t * 1.4), 0.0, 1.0)[:, :, None]
                base = ca[None, None, :] * (1.0 - mix) + cb[None, None, :] * mix
                energy = np.clip(0.26 + 0.75 * core + 0.85 * ring, 0.0, 1.25)[:, :, None]
                rgb_f = base * energy + ring[:, :, None] * 0.28
                frame = np.clip(rgb_f * 255.0, 0, 255).astype(np.uint8)

            else:
                # Default: smooth drifting directional gradient
                rad = math.radians(slide.angle_deg)
                proj = (xx - 0.5) * math.cos(rad) + (yy - 0.5) * math.sin(rad)
                wave = 0.5 + 0.5 * np.sin(proj * 4.4 - t * 1.35)
                mix = np.clip(wave, 0.0, 1.0)[:, :, None]
                # Soft secondary sheen sweeps perpendicular for wide Left/Center/Right variety
                sheen = (0.80 + 0.20 * np.cos((xx * 2.6 - yy * 1.8) + t * 0.8))[:, :, None]
                rgb_f = (ca[None, None, :] * (1.0 - mix) + cb[None, None, :] * mix) * sheen
                frame = np.clip(rgb_f * 255.0, 0, 255).astype(np.uint8)

        if draw_text:
            frame = self._draw_overlay_text(frame, slide)
        return np.ascontiguousarray(frame)


def render_slide_thumbnail(slide: Slide, width: int = 160, height: int = 90) -> np.ndarray:
    """Render a crisp RGB preview thumbnail for a ProPresenter-style slide card."""
    renderer = SlideRenderer()
    try:
        bgr = renderer.render_slide(slide, t_s=1.2, width=width, height=height, advance_video=False, draw_text=True)
        return np.ascontiguousarray(cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB))
    finally:
        renderer.close()


def blend_crossfade(frame_a: np.ndarray, frame_b: np.ndarray, progress: float) -> np.ndarray:
    """Smoothstep crossfade between outgoing slide `frame_a` and incoming `frame_b`."""
    p = max(0.0, min(1.0, float(progress)))
    smooth = p * p * (3.0 - 2.0 * p)  # C1 ease-in-out curve
    return cv2.addWeighted(frame_a, 1.0 - smooth, frame_b, smooth, 0.0)
