"""Core data models, fixture profiles, zone presets, and JSON project serialization."""

from __future__ import annotations

import copy
import json
import logging
import os
import uuid
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

SCHEMA_VERSION = "1.2"
SLIDES_FILE_FORMAT = "lumendmx.slides"


# Standard DMX fixture channel layouts used by common stage washes, PARs, and bars.
# Channel codes:
#   R = Red, G = Green, B = Blue, W = White, A = Amber, D = Dimmer, S = Strobe (held at 0 / open)
DEFAULT_COLOR_PRESETS: list[str] = [
    "#ffffff", "#ffb060", "#ff0000", "#ff7000", "#ffd000",
    "#00ff00", "#00e0ff", "#0000ff", "#a000ff", "#ff00a0",
]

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
    color_stability: float = 0.25  # 0.0 = follow every frame, 1.0 = steadiest dominant colors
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


def _write_json_atomic(path: str | Path, payload: dict[str, Any]) -> None:
    """Write JSON atomically via temp file + fsync + os.replace so crashes cannot corrupt state."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = target.with_name(f".{target.name}.tmp")
    encoded = json.dumps(payload, indent=2)
    with tmp_path.open("w", encoding="utf-8") as fh:
        fh.write(encoded)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp_path, target)


def _deserialize_look(raw: Any) -> LookSettings:
    if not isinstance(raw, dict):
        return LookSettings()
    look_fields = {k: v for k, v in raw.items() if k in LookSettings.__dataclass_fields__}
    return LookSettings(**look_fields)


def _deserialize_zone_list(raw: Any) -> list[Zone]:
    if not isinstance(raw, list):
        return []
    zones: list[Zone] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        z_fields = {k: v for k, v in item.items() if k in Zone.__dataclass_fields__}
        if "id" not in z_fields:
            z_fields["id"] = make_id("zone")
        if "name" not in z_fields:
            z_fields["name"] = "Zone"
        for coord in ("x", "y", "w", "h"):
            if coord not in z_fields:
                z_fields[coord] = 0.25 if coord in ("x", "y") else 0.5
        zones.append(Zone(**z_fields).clamped())
    return zones


def _deserialize_slide(raw: dict[str, Any]) -> Any:
    """Deserialize a single Slide with backward compatibility for legacy saved data."""
    from .slides import Slide

    s_fields = {k: v for k, v in raw.items() if k in Slide.__dataclass_fields__}
    if "id" not in s_fields:
        s_fields["id"] = make_id("slide")
    # Preserve explicit user overrides; default missing show_text to False.
    raw_fc = raw.get("fixture_colors")
    s_fields["fixture_colors"] = (
        {str(k): str(v) for k, v in raw_fc.items()} if isinstance(raw_fc, dict) else {}
    )
    s_fields["hotkey"] = str(raw.get("hotkey") or "")
    s_fields["show_text"] = bool(raw.get("show_text", False))
    s_fields["use_global_zones"] = bool(raw.get("use_global_zones", True))
    s_fields["custom_zones"] = _deserialize_zone_list(raw.get("custom_zones"))

    # Per-slide analysis settings (backward compatible: legacy slides inherit global analysis).
    s_fields["use_global_analysis"] = bool(raw.get("use_global_analysis", True))
    raw_ca = raw.get("custom_analysis")
    if isinstance(raw_ca, dict):
        s_fields["custom_analysis"] = _deserialize_look(raw_ca)
    else:
        s_fields["custom_analysis"] = None
    return Slide(**s_fields)


@dataclass
class SlideDeckData:
    """Saved slide deck containing each slide alongside its zones and analysis settings."""

    slides: list[Any] = field(default_factory=list)  # list[Slide]
    zones: list[Zone] = field(default_factory=lambda: build_zone_preset("4-Zone Stage Wash"))
    look: LookSettings = field(default_factory=LookSettings)
    auto_advance: bool = False
    sequence_loop: bool = True
    version: str = SCHEMA_VERSION
    migrated_from_legacy: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "format": SLIDES_FILE_FORMAT,
            "version": self.version,
            "auto_advance": bool(self.auto_advance),
            "sequence_loop": bool(self.sequence_loop),
            "zones": [asdict(z.clamped()) for z in self.zones],
            "look": asdict(self.look),
            "slides": [asdict(s) for s in self.slides],
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "SlideDeckData":
        from .slides import default_slides

        is_legacy = data.get("format") != SLIDES_FILE_FORMAT
        zones = _deserialize_zone_list(data.get("zones"))
        if not zones:
            zones = build_zone_preset("4-Zone Stage Wash")

        slides = [
            _deserialize_slide(s)
            for s in (data.get("slides") or [])
            if isinstance(s, dict)
        ]
        if not slides:
            slides = default_slides()

        return cls(
            slides=slides,
            zones=zones,
            look=_deserialize_look(data.get("look")),
            auto_advance=bool(data.get("auto_advance", False)),
            sequence_loop=bool(data.get("sequence_loop", True)),
            version=str(data.get("version", SCHEMA_VERSION)),
            migrated_from_legacy=is_legacy,
        )

    def save_json(self, path: str | Path) -> None:
        _write_json_atomic(path, self.to_dict())

    @classmethod
    def load_json(cls, path: str | Path) -> "SlideDeckData":
        raw = json.loads(Path(path).read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            raise ValueError("Slide file root must be a JSON object.")
        return cls.from_dict(raw)


@dataclass
class ProjectConfig:
    """Complete serializable application configuration (persisted across restarts)."""

    version: str = SCHEMA_VERSION
    source_mode: str = "slides"  # "slides" or "video_file"
    video_path: str = ""
    playback_speed: float = 1.0
    loop: bool = True
    muted: bool = False
    auto_advance: bool = False
    sequence_loop: bool = True
    grand_master: float = 1.0  # 0..1 brightness ceiling applied to every fixture
    color_presets: list[str] = field(default_factory=lambda: list(DEFAULT_COLOR_PRESETS))
    ui_theme: str = "dark"  # "dark" or "glass"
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

    def to_slide_deck(self) -> SlideDeckData:
        return SlideDeckData(
            slides=[s.copy() if hasattr(s, "copy") else copy.deepcopy(s) for s in self.slides],
            zones=[z.clamped() for z in self.zones],
            look=copy.deepcopy(self.look),
            auto_advance=bool(self.auto_advance),
            sequence_loop=bool(self.sequence_loop),
            version=SCHEMA_VERSION,
        )

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "ProjectConfig":
        from .slides import default_slides

        zones = _deserialize_zone_list(data.get("zones"))
        if not zones:
            zones = build_zone_preset("4-Zone Stage Wash")

        slides = [
            _deserialize_slide(s)
            for s in (data.get("slides") or [])
            if isinstance(s, dict)
        ]
        if not slides:
            slides = default_slides()

        fixtures: list[Fixture] = []
        for f in (data.get("fixtures") or []):
            if not isinstance(f, dict):
                continue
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

        out_raw = data.get("output") if isinstance(data.get("output"), dict) else {}
        out_fields = {k: v for k, v in out_raw.items() if k in OutputSettings.__dataclass_fields__}

        overrides: dict[str, int] = {}
        for k, v in (data.get("manual_overrides") or {}).items():
            try:
                ch = int(k)
                if 1 <= ch <= 512:
                    overrides[str(ch)] = max(0, min(255, int(v)))
            except (TypeError, ValueError):
                continue

        try:
            grand_master = max(0.0, min(1.0, float(data.get("grand_master", 1.0))))
        except (TypeError, ValueError):
            grand_master = 1.0

        source_mode = str(data.get("source_mode", "slides"))
        if source_mode not in ("slides", "video_file"):
            source_mode = "slides"

        return cls(
            version=str(data.get("version", SCHEMA_VERSION)),
            grand_master=grand_master,
            ui_theme="glass" if data.get("ui_theme") == "glass" else "dark",
            color_presets=[str(c) for c in data.get("color_presets", DEFAULT_COLOR_PRESETS)][:20],
            source_mode=source_mode,
            video_path=str(data.get("video_path", "")),
            playback_speed=max(0.1, min(4.0, float(data.get("playback_speed", 1.0)))),
            loop=bool(data.get("loop", True)),
            muted=bool(data.get("muted", False)),
            auto_advance=bool(data.get("auto_advance", False)),
            sequence_loop=bool(data.get("sequence_loop", True)),
            slides=slides,
            zones=zones,
            fixtures=fixtures,
            look=_deserialize_look(data.get("look")),
            output=OutputSettings(**out_fields),
            manual_overrides=overrides,
        )

    def save_json(self, path: str | Path) -> None:
        _write_json_atomic(path, self.to_dict())

    @classmethod
    def load_json(cls, path: str | Path) -> "ProjectConfig":
        raw = json.loads(Path(path).read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            raise ValueError("Project config root must be a JSON object.")
        return cls.from_dict(raw)


def save_app_state(project: ProjectConfig, path: str | Path) -> bool:
    """Persist full application configuration atomically; returns True on success."""
    try:
        project.version = SCHEMA_VERSION
        project.save_json(path)
        return True
    except Exception:
        logger.exception("Failed to persist LumenDMX app state to %s", path)
        return False


def load_app_state(path: str | Path) -> tuple[ProjectConfig, bool]:
    """Load persisted app state safely.

    Returns `(project, restored_from_disk)`. Corrupt files are backed up to
    `<path>.corrupt` and replaced cleanly with `default_project()` on next save.
    """
    target = Path(path)
    if not target.exists():
        return default_project(), False
    try:
        return ProjectConfig.load_json(target), True
    except Exception:
        logger.exception("Failed to load LumenDMX app state from %s; using defaults", target)
        try:
            backup = target.with_name(f"{target.name}.corrupt")
            if backup.exists():
                backup.unlink()
            os.replace(target, backup)
        except OSError:
            logger.warning("Could not back up corrupt config file %s", target)
        return default_project(), False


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
