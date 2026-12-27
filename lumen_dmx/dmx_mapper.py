"""Expressive video-feature to DMX512 channel mapper.

Key lighting-feel math implemented here:
  1. Asymmetric Exponential Moving Average (EMA) smoothing:
       alpha = 1 - exp(-dt / tau)
     Using a shorter `attack_ms` than `smoothing_ms` (release) lets lights snap cleanly
     to bright hits while gliding smoothly down instead of flickering.
     Because alpha is derived from elapsed `dt`, fade speed is independent of frame rate.
  2. Color feel shaping: HSV saturation boost + Tanner-Helland Kelvin white balance.
  3. Perceptual LED gamma curve: out = x ** gamma (gamma ~ 1.8 matches human eye response).
  4. RGBW / RGBA / RGBWA white & amber channel extraction to keep saturated hues crisp
     while letting real white/amber emitters carry neutral or warm light.
"""

from __future__ import annotations

import colorsys
import math
from dataclasses import dataclass

from .models import Fixture, LookSettings
from .slides import hex_to_bgr
from .video_analyzer import FrameAnalysis


@dataclass
class FixtureOutputState:
    """Live smoothed color & dimmer snapshot used for UI swatch previews."""

    fixture_id: str
    name: str
    universe: int
    address: int
    end_address: int
    r: int  # 0..255 preview RGB (after dimmer)
    g: int
    b: int
    w: int
    a: int
    dimmer: int  # 0..255
    mode_used: str


@dataclass
class _SmoothColor:
    r: float = 0.0
    g: float = 0.0
    b: float = 0.0
    dimmer: float = 0.0


def ema_alpha(dt_s: float, tau_ms: float) -> float:
    """Compute frame-rate-independent exponential smoothing coefficient.

    Given elapsed step `dt_s` (seconds) and time constant `tau_ms` (milliseconds):
      - After 1 * tau, output moves ~63.2% of the way to target.
      - After 3 * tau, output moves ~95.0% of the way to target.
      - When tau <= 0, returns 1.0 (instant response, no smoothing).
    """
    if tau_ms <= 0.5:
        return 1.0
    dt = max(1e-4, float(dt_s))
    tau_s = max(5e-4, float(tau_ms) / 1000.0)
    return 1.0 - math.exp(-dt / tau_s)


def _asymmetric_ema(current: float, target: float, dt_s: float, attack_ms: float, release_ms: float) -> float:
    tau = attack_ms if target >= current else release_ms
    alpha = ema_alpha(dt_s, tau)
    return current + alpha * (target - current)


def kelvin_to_rgb_gain(kelvin: float) -> tuple[float, float, float]:
    """Approximate RGB balance multipliers relative to a neutral 5500K reference.

    Based on Tanner Helland's blackbody approximation (2000K..10000K).
    Warm (<5500K) gently pulls blue down and leans amber; cool (>5500K) leans crisp blue.
    """

    def _raw(k: float) -> tuple[float, float, float]:
        temp = max(20.0, min(120.0, k / 100.0))
        if temp <= 66.0:
            r = 255.0
            g = 99.4708025861 * math.log(temp) - 161.1195681661
            b = 0.0 if temp <= 19.0 else 138.5177312231 * math.log(temp - 10.0) - 305.0447927307
        else:
            r = 329.698727446 * ((temp - 60.0) ** -0.1332047592)
            g = 288.1221695283 * ((temp - 60.0) ** -0.0755148492)
            b = 255.0
        return (
            max(0.0, min(255.0, r)) / 255.0,
            max(0.0, min(255.0, g)) / 255.0,
            max(0.0, min(255.0, b)) / 255.0,
        )

    cr, cg, cb = _raw(kelvin)
    nr, ng, nb = _raw(5500.0)
    # Blend 60% toward neutral so shifting CCT feels musical rather than crushing blue/red.
    blend = 0.60
    gr = (1.0 - blend) + blend * (cr / max(1e-3, nr))
    gg = (1.0 - blend) + blend * (cg / max(1e-3, ng))
    gb = (1.0 - blend) + blend * (cb / max(1e-3, nb))
    mx = max(gr, gg, gb, 1e-3)
    return gr / mx, gg / mx, gb / mx


def boost_saturation(r: float, g: float, b: float, saturation_mult: float) -> tuple[float, float, float]:
    """Scale HSV saturation while preserving hue and value."""
    h, s, v = colorsys.rgb_to_hsv(max(0.0, min(1.0, r)), max(0.0, min(1.0, g)), max(0.0, min(1.0, b)))
    s = max(0.0, min(1.0, s * max(0.0, saturation_mult)))
    return colorsys.hsv_to_rgb(h, s, v)


def apply_gamma(value: float, gamma: float) -> float:
    """Apply perceptual LED dimming curve."""
    v = max(0.0, min(1.0, value))
    return v ** max(0.2, min(4.0, gamma))


def extract_rgbwa(
    r: float,
    g: float,
    b: float,
    has_white: bool,
    has_amber: bool,
    white_amount: float,
    amber_amount: float,
    kelvin: float,
) -> tuple[float, float, float, float, float]:
    """Derive W (white) and A (amber) channels from normalized RGB while subtracting overlap.

    Subtracting extracted W/A from RGB avoids muddy pastel washes on RGBW/RGBA fixtures.
    """
    w = 0.0
    a = 0.0
    rr, gg, bb = r, g, b

    if has_white and white_amount > 0.0:
        # Neutral component = minimum of R, G, B.
        neutral = min(rr, gg, bb)
        # Slightly emphasize white extraction under neutral/warm color temperatures.
        temp_bias = 1.0 + max(-0.15, min(0.20, (5500.0 - kelvin) / 14000.0))
        w = max(0.0, min(1.0, neutral * white_amount * temp_bias))
        # Pull extracted white out of RGB proportionally so hue stays clean.
        rr = max(0.0, rr - w * 0.85)
        gg = max(0.0, gg - w * 0.85)
        bb = max(0.0, bb - w * 0.85)

    if has_amber and amber_amount > 0.0:
        # Amber sits around ~2:1 R:G with minimal B; isolate that warm overlap cleanly.
        if rr > bb and gg > bb:
            warm_overlap = min(rr, gg * 1.45) * (1.0 - min(1.0, bb / max(rr, 1e-4)))
            # Boost slightly when CCT is warm (<4500K).
            warm_bias = 1.0 + max(0.0, (4800.0 - kelvin) / 5000.0) * 0.35
            a = max(0.0, min(1.0, warm_overlap * amber_amount * warm_bias))
            rr = max(0.0, rr - a * 0.65)
            gg = max(0.0, gg - a * 0.38)

    return (
        max(0.0, min(1.0, rr)),
        max(0.0, min(1.0, gg)),
        max(0.0, min(1.0, bb)),
        max(0.0, min(1.0, w)),
        max(0.0, min(1.0, a)),
    )


class DMXMapper:
    """Translates FrameAnalysis into a smoothed 512-channel DMX universe frame."""

    def __init__(self) -> None:
        self._states: dict[str, _SmoothColor] = {}
        self._smooth_energy: float = 0.0

    def reset(self) -> None:
        """Clear smoothing history (e.g., on video load or scene reset)."""
        self._states.clear()
        self._smooth_energy = 0.0

    def _resolve_target(
        self,
        fixture: Fixture,
        analysis: FrameAnalysis,
        look: LookSettings,
        smooth_energy: float,
    ) -> tuple[float, float, float, float, str]:
        """Select raw target (r, g, b, dimmer, mode_name) for a fixture."""
        mode = look.global_mode if fixture.analysis_mode == "inherit" else fixture.analysis_mode

        if mode == "dominant" and analysis.dominant_colors:
            idx = fixture.dominant_index % len(analysis.dominant_colors)
            r, g, b = analysis.dominant_colors[idx]
        elif mode == "region" and fixture.zone_id and fixture.zone_id in analysis.zone_colors:
            r, g, b = analysis.zone_colors[fixture.zone_id]
        elif mode == "motion":
            # Drive expressive intensity pulses using the frame's dominant/zone hue normalized bright.
            base = (
                analysis.zone_colors.get(fixture.zone_id)
                if fixture.zone_id
                else None
            ) or (analysis.dominant_colors[0] if analysis.dominant_colors else analysis.mean_color)
            peak = max(base[0], base[1], base[2], 1e-4)
            r, g, b = base[0] / peak, base[1] / peak, base[2] / peak
        else:
            r, g, b = analysis.mean_color

        # Base dimmer comes from global master * per-fixture trim.
        dimmer = max(0.0, min(1.0, look.master_dimmer)) * max(0.0, min(1.0, fixture.dimmer_scale))

        # Apply expressive energy / motion modulation.
        if look.motion_enabled or mode == "motion":
            floor = max(0.0, min(1.0, look.intensity_floor))
            if mode == "motion":
                # Pure motion mode uses a wider dynamic range for punchy beats.
                floor *= 0.45
            energy_gain = floor + (1.0 - floor) * smooth_energy
            dimmer *= energy_gain

        return r, g, b, dimmer, mode

    def map_frame(
        self,
        analysis: FrameAnalysis | None,
        fixtures: list[Fixture],
        look: LookSettings,
        dt_s: float,
        universe: int = 1,
        manual_overrides: dict[str, int] | None = None,
        blackout: bool = False,
        grand_master: float = 1.0,
        static_colors: dict[str, str] | None = None,
        static_fade_ms: float = 0.0,
    ) -> tuple[bytearray, list[FixtureOutputState]]:
        """Compute a 512-byte DMX buffer for `universe` and preview swatches for all fixtures."""
        dmx = bytearray(512)
        swatches: list[FixtureOutputState] = []

        # Smooth global energy envelope so motion hits don't jitter wildly.
        raw_energy = analysis.energy if analysis is not None else 0.0
        self._smooth_energy = _asymmetric_ema(
            self._smooth_energy, raw_energy, dt_s, look.attack_ms, look.smoothing_ms
        )

        # Keep only states for active fixture IDs.
        active_ids = {f.id for f in fixtures}
        for stale_id in list(self._states.keys()):
            if stale_id not in active_ids:
                del self._states[stale_id]

        kr, kg, kb = kelvin_to_rgb_gain(look.color_temp_k)
        grand = max(0.0, min(1.0, float(grand_master)))
        static = static_colors is not None
        # Static looks fade over the slide's crossfade time (~95% after that long).
        attack_ms = static_fade_ms / 3.0 if static else look.attack_ms
        release_ms = static_fade_ms / 3.0 if static else look.smoothing_ms
        # Channels the grand master also limits when Simple Desk overrides them.
        intensity_channels: set[int] = set()

        for fx in fixtures:
            st = self._states.setdefault(fx.id, _SmoothColor())

            if static and fx.enabled:
                # Colors are used as picked: no analysis, saturation, CCT or motion.
                b8, g8, r8 = hex_to_bgr(static_colors.get(fx.id, "#000000"))
                tr, tg, tb, mode_used = r8 / 255.0, g8 / 255.0, b8 / 255.0, "static"
                tdim = max(0.0, min(1.0, look.master_dimmer)) * max(0.0, min(1.0, fx.dimmer_scale))
            elif analysis is not None and fx.enabled:
                tr, tg, tb, tdim, mode_used = self._resolve_target(
                    fx, analysis, look, self._smooth_energy
                )
                # Shape saturation and color temperature before smoothing for natural transitions.
                tr, tg, tb = boost_saturation(tr, tg, tb, look.saturation)
                tr = min(1.0, tr * kr)
                tg = min(1.0, tg * kg)
                tb = min(1.0, tb * kb)
            else:
                tr, tg, tb, tdim, mode_used = 0.0, 0.0, 0.0, 0.0, "off"

            # Asymmetric EMA smoothing (fast attack, smooth release glide).
            st.r = _asymmetric_ema(st.r, tr, dt_s, attack_ms, release_ms)
            st.g = _asymmetric_ema(st.g, tg, dt_s, attack_ms, release_ms)
            st.b = _asymmetric_ema(st.b, tb, dt_s, attack_ms, release_ms)
            st.dimmer = _asymmetric_ema(st.dimmer, tdim, dt_s, attack_ms, release_ms)

            # Apply perceptual LED gamma curve to color channels, and keep dimmer smooth
            # without double-crushing midtones.
            gamma = 1.0 if static else look.gamma
            gr = apply_gamma(st.r, gamma)
            gg = apply_gamma(st.g, gamma)
            gb = apply_gamma(st.b, gamma)
            # Applied after smoothing so the grand master responds immediately.
            gdim = apply_gamma(st.dimmer, 1.05) * grand

            has_w = "W" in fx.channels
            has_a = "A" in fx.channels
            has_d = "D" in fx.channels

            er, eg, eb, ew, ea = extract_rgbwa(
                gr,
                gg,
                gb,
                has_white=has_w,
                has_amber=has_a,
                white_amount=look.white_extract_amount,
                amber_amount=look.amber_extract_amount,
                kelvin=look.color_temp_k,
            )

            # Preview values always reflect effective output intensity (zeroed during blackout).
            if blackout or not fx.enabled:
                pr, pg, pb, pw, pa, pdim = 0, 0, 0, 0, 0, 0
            else:
                pdim = int(round(max(0.0, min(1.0, gdim)) * 255))
                pr = int(round(max(0.0, min(1.0, gr * gdim)) * 255))
                pg = int(round(max(0.0, min(1.0, gg * gdim)) * 255))
                pb = int(round(max(0.0, min(1.0, gb * gdim)) * 255))
                pw = int(round(max(0.0, min(1.0, ew * gdim)) * 255))
                pa = int(round(max(0.0, min(1.0, ea * gdim)) * 255))

            swatches.append(
                FixtureOutputState(
                    fixture_id=fx.id,
                    name=fx.name,
                    universe=fx.universe,
                    address=fx.address,
                    end_address=fx.end_address,
                    r=pr,
                    g=pg,
                    b=pb,
                    w=pw,
                    a=pa,
                    dimmer=pdim,
                    mode_used=mode_used,
                )
            )

            # Write fixture channels to the DMX buffer only for the active universe.
            if fx.universe != universe or not fx.enabled or blackout:
                continue

            for offset, code in enumerate(fx.channels):
                index = (fx.address - 1) + offset
                if code == "D" or ("D" not in fx.channels and code in ("R", "G", "B", "W", "A")):
                    intensity_channels.add(index)

            # If fixture has a dedicated Dimmer channel, keep full 8-bit color on RGBWA
            # and apply intensity via D; otherwise pre-multiply color by dimmer.
            scale = 1.0 if has_d else gdim
            # Dimmer-only fixtures reflect perceptual luminance * dimmer.
            luma_dim = gdim * max(0.0, min(1.0, 0.2126 * gr + 0.7152 * gg + 0.0722 * gb))
            if set(fx.channels) == {"D"}:
                dim_val = int(round(max(0.0, min(1.0, luma_dim)) * 255))
            else:
                dim_val = int(round(max(0.0, min(1.0, gdim)) * 255))

            ch_values = {
                "R": int(round(max(0.0, min(1.0, er * scale)) * 255)),
                "G": int(round(max(0.0, min(1.0, eg * scale)) * 255)),
                "B": int(round(max(0.0, min(1.0, eb * scale)) * 255)),
                "W": int(round(max(0.0, min(1.0, ew * scale)) * 255)),
                "A": int(round(max(0.0, min(1.0, ea * scale)) * 255)),
                "D": dim_val,
                "S": 0,
            }

            for offset, code in enumerate(fx.channels):
                dmx_index = (fx.address - 1) + offset
                if 0 <= dmx_index < 512:
                    dmx[dmx_index] = ch_values.get(code, 0)

        # Apply Simple Desk manual channel overrides (unless global blackout is active).
        if not blackout and manual_overrides:
            for ch_str, val in manual_overrides.items():
                try:
                    idx = int(ch_str) - 1
                    if 0 <= idx < 512:
                        level = max(0, min(255, int(val)))
                        if idx in intensity_channels:
                            level = int(round(level * grand))
                        dmx[idx] = level
                except (TypeError, ValueError):
                    continue

        return dmx, swatches
