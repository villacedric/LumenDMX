"""Built-in synthetic demo video generator (moving gradients, white orb, beat pulses).

Living inside the `lumen_dmx` package ensures PyInstaller always bundles it
cleanly into standalone `.app` / `.exe` builds.
"""

from __future__ import annotations

import math
from pathlib import Path

import cv2
import numpy as np


def _hsv_to_bgr_grid(hue: np.ndarray, sat: np.ndarray, val: np.ndarray) -> np.ndarray:
    """Convert normalized H [0..1), S [0..1], V [0..1] arrays into uint8 BGR image."""
    hue_b, sat_b, val_b = np.broadcast_arrays(hue, sat, val)
    hsv = np.zeros((hue_b.shape[0], hue_b.shape[1], 3), dtype=np.uint8)
    hsv[:, :, 0] = (np.mod(hue_b, 1.0) * 179.0).astype(np.uint8)
    hsv[:, :, 1] = (np.clip(sat_b, 0.0, 1.0) * 255.0).astype(np.uint8)
    hsv[:, :, 2] = (np.clip(val_b, 0.0, 1.0) * 255.0).astype(np.uint8)
    return cv2.cvtColor(hsv, cv2.COLOR_HSV2BGR)


def render_frame(t: float, total_s: float, width: int, height: int) -> np.ndarray:
    """Render one expressive stage-visual frame at time `t` seconds."""
    yy = np.linspace(0.0, 1.0, height, dtype=np.float32)[:, None]
    xx = np.linspace(0.0, 1.0, width, dtype=np.float32)[None, :]
    phase = (t / max(0.001, total_s)) * 3.0

    if phase < 1.0:
        hue = xx * 0.85 + t * 0.18 + 0.08 * np.sin(yy * np.pi * 2.0 + t * 2.2)
        sat = np.full_like(hue, 0.92)
        wave = 0.72 + 0.28 * np.sin((xx * 2.0 - t * 0.9) * np.pi * 2.0)
        val = np.clip(wave, 0.18, 1.0)
        frame = _hsv_to_bgr_grid(hue, sat, val)
        label = "CHAPTER 1: STAGE GRADIENT SWEEP"
    elif phase < 2.0:
        local_t = t - total_s / 3.0
        split = 0.5 + 0.22 * math.sin(local_t * 1.4)
        blend = np.clip((xx - split) * 4.5 + 0.5, 0.0, 1.0)
        left_hue = 0.05 + 0.05 * math.sin(local_t * 0.9)
        right_hue = 0.56 + 0.16 * math.cos(local_t * 0.7)
        hue = (1.0 - blend) * left_hue + blend * right_hue
        sat = 0.88 - 0.35 * np.exp(-((yy - 0.5) ** 2) / 0.04)
        val = np.clip(0.55 + 0.45 * np.sin(yy * np.pi), 0.15, 1.0)
        frame = _hsv_to_bgr_grid(hue, sat, val)
        cx = int((0.5 + 0.38 * math.sin(local_t * 1.8)) * width)
        cy = int((0.5 + 0.22 * math.cos(local_t * 2.6)) * height)
        cv2.circle(frame, (cx, cy), int(min(width, height) * 0.13), (245, 240, 225), -1)
        frame = cv2.GaussianBlur(frame, (21, 21), 0)
        label = "CHAPTER 2: WARM/COOL + WHITE ORB"
    else:
        local_t = t - (2.0 * total_s / 3.0)
        beat = (1.0 - (local_t * 2.0) % 1.0) ** 2.2
        base_hue = (local_t * 0.22 + 0.75) % 1.0
        dist = np.sqrt((xx - 0.5) ** 2 + ((yy - 0.5) * (height / width)) ** 2)
        ring = np.exp(-((dist - (0.05 + (1.0 - beat) * 0.48)) ** 2) / 0.008)
        hue = base_hue + 0.18 * xx + 0.12 * ring
        sat = np.clip(0.95 - 0.35 * ring, 0.2, 1.0)
        val = np.clip(0.10 + 0.85 * beat * np.exp(-dist * 1.6) + 0.85 * ring, 0.06, 1.0)
        frame = _hsv_to_bgr_grid(hue, sat, val)
        for i in range(4):
            bx = int((0.12 + i * 0.25) * width)
            bar_h = int((0.18 + 0.65 * abs(math.sin(local_t * 3.5 + i * 1.2))) * height)
            col = _hsv_to_bgr_grid(
                np.array([[base_hue + i * 0.2]], dtype=np.float32),
                np.array([[0.95]], dtype=np.float32),
                np.array([[0.3 + 0.7 * beat]], dtype=np.float32),
            )[0, 0]
            cv2.rectangle(
                frame,
                (bx - 18, height - bar_h),
                (bx + 18, height - 10),
                tuple(int(c) for c in col),
                -1,
            )
        label = "CHAPTER 3: ENERGY / MOTION PULSES"

    cv2.putText(
        frame,
        label,
        (16, 28),
        cv2.FONT_HERSHEY_SIMPLEX,
        0.58,
        (255, 255, 255),
        2,
        cv2.LINE_AA,
    )
    return frame


def generate_video(
    output_path: str | Path,
    duration_s: float = 12.0,
    fps: int = 30,
    width: int = 640,
    height: int = 360,
) -> Path:
    """Write a synthetic stage-visual video, falling back to MJPG/AVI if MP4 is unavailable."""
    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)

    fourcc_candidates = [("mp4v", out), ("avc1", out), ("MJPG", out.with_suffix(".avi"))]
    writer = None
    final_path = out
    for code, candidate in fourcc_candidates:
        fourcc = cv2.VideoWriter_fourcc(*code)
        w = cv2.VideoWriter(str(candidate), fourcc, float(fps), (width, height))
        if w.isOpened():
            writer = w
            final_path = candidate
            break
        w.release()

    if writer is None:
        raise RuntimeError("Could not initialize OpenCV VideoWriter with mp4v, avc1, or MJPG codecs.")

    total_frames = max(1, int(duration_s * fps))
    try:
        for i in range(total_frames):
            frame = render_frame(i / float(fps), duration_s, width, height)
            writer.write(frame)
    finally:
        writer.release()

    return final_path
