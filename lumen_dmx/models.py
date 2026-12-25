"""Core data models, fixture profiles, zone presets, and JSON project serialization."""

from __future__ import annotations

import json
import uuid
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any


# Standard DMX fixture channel layouts used by common stage washes, PARs, and bars.
# Channel codes:
#   R = Red, G = Green, B = Blue, W = White, A = Amber, D = Dimmer, S = Strobe (held at 0 / open)
FIXTURE_PROFILES: dict[str, list[str]] = {
    "RGB": ["R", "G", "B"],
    "RGBW": ["R", "G", "B", "W"],
    "RGBA": ["R", "G", "B", "A"],
    "RGBWA": ["R", "G", "B", "W", "A"],
    "DRGB": ["D", "R", "G", "B"],
    "DRGBW": ["D", "R", "G", "B", "W"],
    "RGBD": ["R", "G", "B", "D"],
    "RGBDS": ["R", "G", "B", "D", "S"],
    "DRGBS": ["D", "R", "G", "B", "S"],
    "DIMMER": ["D"],
}

ANALYSIS_MODES: list[tuple[str, str]] = [
    ("region", "Region / Zone Sampling"),
    ("dominant", "Dominant Color Extraction"),
    ("motion", "Motion / Energy Pulse"),
]

CHANNEL_COLORS: dict[str, str] = {
    "R": "#e05252",
    "G": "#4caf6e",
    "B": "#4a90e2",
    "W": "#dfe6ee",
    "A": "#f0a03a",
    "D": "#a78bfa",
    "S": "#64748b",
}


def make_id(prefix: str = "id") -> str:
    return f"{prefix}_{uuid.uuid4().hex[:8]}"


@dataclass
class Zone:
    """Normalized soft sampling region (0..1 coordinates) over a video frame."""

    id: str
    name: str
    x: float
    y: float
    w: float
    h: float
    feather: float = 0.35
    shape: str = "rect"  # "rect" or "circle"

    def clamped(self) -> "Zone":
        w = max(0.05, min(1.0, float(self.w)))
        h = max(0.05, min(1.0, float(self.h)))
        x = max(0.0, min(1.0 - w, float(self.x)))
        y = max(0.0, min(1.0 - h, float(self.y)))
        feather = max(0.0, min(1.0, float(self.feather)))
        shape = self.shape if self.shape in ("rect", "circle") else "rect"
        return Zone(id=self.id, name=self.name, x=x, y=y, w=w, h=h, feather=feather, shape=shape)


def build_zone_preset(preset_name: str) -> list[Zone]:
    """Return a clean list of normalized sampling zones for common stage layouts."""
    if preset_name == "Left / Center / Right":
        return [
            Zone(id="zone_l", name="Left", x=0.02, y=0.10, w=0.32, h=0.80, feather=0.40),
            Zone(id="zone_c", name="Center", x=0.34, y=0.10, w=0.32, h=0.80, feather=0.40),
            Zone(id="zone_r", name="Right", x=0.66, y=0.10, w=0.32, h=0.80, feather=0.40),
        ]
    if preset_name == "Top / Bottom":
        return [
            Zone(id="zone_top", name="Top Sky", x=0.05, y=0.04, w=0.90, h=0.44, feather=0.40),
            Zone(id="zone_bot", name="Bottom Floor", x=0.05, y=0.52, w=0.90, h=0.44, feather=0.40),
        ]
    if preset_name == "2x2 Grid":
        return [
            Zone(id="zone_tl", name="Top-Left", x=0.03, y=0.04, w=0.45, h=0.44, feather=0.35),
            Zone(id="zone_tr", name="Top-Right", x=0.52, y=0.04, w=0.45, h=0.44, feather=0.35),
            Zone(id="zone_bl", name="Bot-Left", x=0.03, y=0.52, w=0.45, h=0.44, feather=0.35),
            Zone(id="zone_br", name="Bot-Right", x=0.52, y=0.52, w=0.45, h=0.44, feather=0.35),
        ]
    if preset_name == "Full Frame":
        return [
            Zone(id="zone_full", name="Full Frame", x=0.05, y=0.05, w=0.90, h=0.90, feather=0.50),
        ]
    # Default: 4-zone stage wash row (matches default 4 fixtures nicely)
    return [
        Zone(id="zone_1", name="Stage L", x=0.02, y=0.12, w=0.23, h=0.76, feather=0.40),
        Zone(id="zone_2", name="Stage CL", x=0.26, y=0.12, w=0.23, h=0.76, feather=0.40),
        Zone(id="zone_3", name="Stage CR", x=0.51, y=0.12, w=0.23, h=0.76, feather=0.40),
        Zone(id="zone_4", name="Stage R", x=0.75, y=0.12, w=0.23, h=0.76, feather=0.40),
    ]


ZONE_PRESET_NAMES: list[str] = [
    "4-Zone Stage Wash",
    "Left / Center / Right",
    "Top / Bottom",
    "2x2 Grid",
    "Full Frame",
]


@dataclass
class Fixture:
    """Patched DMX lighting fixture definition."""

    id: str
    name: str
    profile: str = "RGBW"
    channels: list[str] = field(default_factory=lambda: ["R", "G", "B", "W"])
    universe: int = 1
    address: int = 1  # 1-indexed DMX address (1..512)
    zone_id: str | None = None
    dominant_index: int = 0
    analysis_mode: str = "inherit"  # "inherit", "region", "dominant", "motion"
    dimmer_scale: float = 1.0
    enabled: bool = True
    manufacturer: str = "Generic"
    model: str = "LED Wash"
    qxw_mode: str = ""

    @property
    def channel_count(self) -> int:
        return len(self.channels)

    @property
    def end_address(self) -> int:
        return min(512, self.address + max(0, self.channel_count - 1))

    def channel_label(self, offset: int) -> str:
        if 0 <= offset < len(self.channels):
            return self.channels[offset]
        return "?"


@dataclass
class LookSettings:
    """Global video-analysis and expressive lighting-feel parameters."""

    global_mode: str = "region"  # "region", "dominant", "motion"
    dominant_count: int = 4
    motion_enabled: bool = True
    motion_weight: float = 0.35  # 0.0 = luminance only, 1.0 = motion delta only
    motion_sensitivity: float = 2.2
    intensity_floor: float = 0.45
    attack_ms: float = 85.0  # Fast rise time constant (ms)
    smoothing_ms: float = 280.0  # Smooth glide/release time constant (ms)
    gamma: float = 1.6  # Perceptual LED gamma curve
    saturation: float = 1.25  # HSV saturation multiplier
    master_dimmer: float = 1.0
    color_temp_k: float = 5500.0  # 2700K warm .. 6500K cool
    white_extract_amount: float = 0.85  # RGB desaturation -> W channel
    amber_extract_amount: float = 0.70  # Warm R+G overlap -> A channel


@dataclass
class OutputSettings:
    """DMX output backend configuration."""

    backend: str = "mock"  # "mock", "udmx", "open_dmx", "dmx_usb_pro", "artnet", "sacn", "qlc_ws"
    serial_port: str = ""
    udmx_device: str = ""
    udmx_channels: int = 512
    universe: int = 1
    refresh_hz: float = 35.0
    artnet_host: str = "127.0.0.1"
    artnet_port: int = 6454
    artnet_universe: int = 0
    sacn_host: str = ""  # Empty => multicast 239.255.0.U
    sacn_universe: int = 1
    sacn_priority: int = 100
    qlc_ws_url: str = "ws://localhost:9999/qlcplusWS"
    qlc_universe_offset: int = 0


@dataclass
class ProjectConfig:
    """Complete serializable project preset."""

    version: str = "1.1"
    source_mode: str = "slides"  # "slides" or "video_file"
    video_path: str = ""
    playback_speed: float = 1.0
    loop: bool = True
    muted: bool = False
    auto_advance: bool = True
    sequence_loop: bool = True
    slides: list[Any] = field(default_factory=list)  # list[Slide]
    zones: list[Zone] = field(default_factory=lambda: build_zone_preset("4-Zone Stage Wash"))
    fixtures: list[Fixture] = field(default_factory=list)
    look: LookSettings = field(default_factory=LookSettings)
    output: OutputSettings = field(default_factory=OutputSettings)
    manual_overrides: dict[str, int] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not self.slides:
            from .slides import default_slides

            self.slides = default_slides()

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "ProjectConfig":
        from .slides import Slide, default_slides

        zones = [Zone(**z).clamped() for z in data.get("zones", [])]
        if not zones:
            zones = build_zone_preset("4-Zone Stage Wash")

        slides: list[Slide] = []
        for s in data.get("slides", []):
            s_fields = {k: v for k, v in s.items() if k in Slide.__dataclass_fields__}
            if "id" not in s_fields:
                s_fields["id"] = make_id("slide")
            raw_cz = s_fields.get("custom_zones") or []
            s_fields["custom_zones"] = [
                Zone(**{k: v for k, v in cz.items() if k in Zone.__dataclass_fields__}).clamped()
                for cz in raw_cz
                if isinstance(cz, dict)
            ]
            slides.append(Slide(**s_fields))
        if not slides:
            slides = default_slides()

        fixtures: list[Fixture] = []
        for f in data.get("fixtures", []):
            profile = f.get("profile", "RGBW")
            channels = list(f.get("channels") or FIXTURE_PROFILES.get(profile, ["R", "G", "B"]))
            fixtures.append(
                Fixture(
                    id=f.get("id", make_id("fix")),
                    name=f.get("name", "Fixture"),
                    profile=profile,
                    channels=channels,
                    universe=max(1, int(f.get("universe", 1))),
                    address=max(1, min(512, int(f.get("address", 1)))),
                    zone_id=f.get("zone_id"),
                    dominant_index=max(0, int(f.get("dominant_index", 0))),
                    analysis_mode=f.get("analysis_mode", "inherit"),
                    dimmer_scale=max(0.0, min(1.0, float(f.get("dimmer_scale", 1.0)))),
                    enabled=bool(f.get("enabled", True)),
                    manufacturer=f.get("manufacturer", "Generic"),
                    model=f.get("model", "LED Wash"),
                    qxw_mode=f.get("qxw_mode", ""),
                )
            )

        look_raw = data.get("look", {})
        look_fields = {k: v for k, v in look_raw.items() if k in LookSettings.__dataclass_fields__}
        out_raw = data.get("output", {})
        out_fields = {k: v for k, v in out_raw.items() if k in OutputSettings.__dataclass_fields__}

        overrides: dict[str, int] = {}
        for k, v in (data.get("manual_overrides") or {}).items():
            try:
                ch = int(k)
                if 1 <= ch <= 512:
                    overrides[str(ch)] = max(0, min(255, int(v)))
            except (TypeError, ValueError):
                continue

        source_mode = str(data.get("source_mode", "slides"))
        if source_mode not in ("slides", "video_file"):
            source_mode = "slides"

        return cls(
            version=str(data.get("version", "1.1")),
            source_mode=source_mode,
            video_path=str(data.get("video_path", "")),
            playback_speed=max(0.1, min(4.0, float(data.get("playback_speed", 1.0)))),
            loop=bool(data.get("loop", True)),
            muted=bool(data.get("muted", False)),
            auto_advance=bool(data.get("auto_advance", True)),
            sequence_loop=bool(data.get("sequence_loop", True)),
            slides=slides,
            zones=zones,
            fixtures=fixtures,
            look=LookSettings(**look_fields),
            output=OutputSettings(**out_fields),
            manual_overrides=overrides,
        )

    def save_json(self, path: str | Path) -> None:
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(self.to_dict(), indent=2), encoding="utf-8")

    @classmethod
    def load_json(cls, path: str | Path) -> "ProjectConfig":
        raw = json.loads(Path(path).read_text(encoding="utf-8"))
        return cls.from_dict(raw)


def find_address_overlaps(fixtures: list[Fixture]) -> list[tuple[str, str, int]]:
    """Return list of (fixture_a_name, fixture_b_name, universe) for overlapping DMX addresses."""
    occupied: dict[tuple[int, int], Fixture] = {}
    overlaps: set[tuple[str, str, int]] = set()
    for fx in fixtures:
        for ch in range(fx.address, min(512, fx.address + fx.channel_count - 1) + 1):
            key = (fx.universe, ch)
            if key in occupied:
                other = occupied[key]
                pair = tuple(sorted((other.name, fx.name)))
                overlaps.add((pair[0], pair[1], fx.universe))
            else:
                occupied[key] = fx
    return sorted(overlaps)


def default_project() -> ProjectConfig:
    """Create a starter project with 4 patched stage fixtures mapped to 4 soft zones."""
    zones = build_zone_preset("4-Zone Stage Wash")
    fixtures = [
        Fixture(
            id="fix_1",
            name="Wash L",
            profile="RGBW",
            channels=list(FIXTURE_PROFILES["RGBW"]),
            universe=1,
            address=1,
            zone_id=zones[0].id,
            dominant_index=0,
            model="LED PAR RGBW",
        ),
        Fixture(
            id="fix_2",
            name="Wash CL",
            profile="RGBW",
            channels=list(FIXTURE_PROFILES["RGBW"]),
            universe=1,
            address=5,
            zone_id=zones[1].id,
            dominant_index=1,
            model="LED PAR RGBW",
        ),
        Fixture(
            id="fix_3",
            name="Wash CR",
            profile="RGBW",
            channels=list(FIXTURE_PROFILES["RGBW"]),
            universe=1,
            address=9,
            zone_id=zones[2].id,
            dominant_index=2,
            model="LED PAR RGBW",
        ),
        Fixture(
            id="fix_4",
            name="Wash R",
            profile="RGBW",
            channels=list(FIXTURE_PROFILES["RGBW"]),
            universe=1,
            address=13,
            zone_id=zones[3].id,
            dominant_index=3,
            model="LED PAR RGBW",
        ),
    ]
    return ProjectConfig(zones=zones, fixtures=fixtures)
