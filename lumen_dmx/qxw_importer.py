"""Basic QLC+ (.qxw) workspace fixture patch importer.

QLC+ stores workspaces as XML with a <Fixture> block per patched light:
    <Fixture>
        <Manufacturer>Generic</Manufacturer>
        <Model>Generic RGBW</Model>
        <Mode>RGBW</Mode>
        <ID>0</ID>
        <Name>Front Wash 1</Name>
        <Universe>0</Universe>   <!-- 0-indexed in .qxw -->
        <Address>0</Address>     <!-- 0-indexed in .qxw -->
        <Channels>4</Channels>
    </Fixture>
"""

from __future__ import annotations

import xml.etree.ElementTree as ET
from pathlib import Path

from .models import FIXTURE_PROFILES, Fixture, Zone, make_id


def _infer_profile(mode: str, model: str, channel_count: int) -> tuple[str, list[str]]:
    """Infer a best-effort channel layout from QLC+ Mode/Model strings and channel count."""
    hint = f"{mode} {model}".upper()
    if channel_count == 1 or "DIMMER" in hint:
        if channel_count == 1:
            return "DIMMER", list(FIXTURE_PROFILES["DIMMER"])
    if channel_count == 5:
        if "RGBWA" in hint or ("W" in hint and "A" in hint):
            return "RGBWA", list(FIXTURE_PROFILES["RGBWA"])
        if "DRGBW" in hint or "DIM" in hint:
            return "DRGBW", list(FIXTURE_PROFILES["DRGBW"])
        if "STROBE" in hint:
            return "DRGBS", list(FIXTURE_PROFILES["DRGBS"])
        return "RGBWA", list(FIXTURE_PROFILES["RGBWA"])
    if channel_count == 4:
        if "RGBA" in hint or "AMBER" in hint:
            return "RGBA", list(FIXTURE_PROFILES["RGBA"])
        if "DRGB" in hint or "DIM" in hint:
            return "DRGB", list(FIXTURE_PROFILES["DRGB"])
        return "RGBW", list(FIXTURE_PROFILES["RGBW"])
    if channel_count == 3:
        return "RGB", list(FIXTURE_PROFILES["RGB"])

    # Fallback: preserve exact channel count so DMX addressing remains accurate.
    if channel_count > 5:
        # Keep extra unknown channels mapped as 'S' (safe zero) so we don't trigger macros/strobes.
        channels = ["R", "G", "B", "W"] + ["S"] * max(0, channel_count - 4)
        return "CUSTOM", channels[:channel_count]
    if channel_count == 2:
        return "CUSTOM", ["D", "S"]
    return "RGB", list(FIXTURE_PROFILES["RGB"])


def _strip_ns(tag: str) -> str:
    return tag.split("}", 1)[-1] if "}" in tag else tag


def load_qxw_fixtures(path: str | Path, zones: list[Zone] | None = None) -> list[Fixture]:
    """Parse <Fixture> entries from a QLC+ .qxw file into LumenDMX Fixture objects."""
    tree = ET.parse(Path(path))
    root = tree.getroot()

    fixtures: list[Fixture] = []
    idx = 0
    for elem in root.iter():
        if _strip_ns(elem.tag) != "Fixture":
            continue

        fields: dict[str, str] = {}
        for child in elem:
            fields[_strip_ns(child.tag)] = (child.text or "").strip()

        # Skip <Fixture> references inside <Function>/<Scene> (they use ID/FixtureVal without Address)
        if "Address" not in fields or "Channels" not in fields:
            continue

        try:
            # QLC+ XML stores Universe and Address as 0-indexed integers.
            universe = int(fields.get("Universe", "0")) + 1
            address = int(fields.get("Address", "0")) + 1
            channel_count = max(1, int(fields.get("Channels", "3")))
        except ValueError:
            continue

        name = fields.get("Name") or fields.get("Model") or f"QLC Fixture {idx + 1}"
        manufacturer = fields.get("Manufacturer", "Generic")
        model = fields.get("Model", "QLC Fixture")
        qxw_mode = fields.get("Mode", "")
        profile, channels = _infer_profile(qxw_mode, model, channel_count)

        zone_id = zones[idx % len(zones)].id if zones else None
        fixtures.append(
            Fixture(
                id=make_id("qxw"),
                name=name,
                profile=profile,
                channels=channels,
                universe=max(1, universe),
                address=max(1, min(512, address)),
                zone_id=zone_id,
                dominant_index=idx,
                analysis_mode="inherit",
                manufacturer=manufacturer,
                model=model,
                qxw_mode=qxw_mode,
            )
        )
        idx += 1

    fixtures.sort(key=lambda f: (f.universe, f.address))
    return fixtures
