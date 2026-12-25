"""Unit and integration tests for LumenDMX core modules and DMX framing."""

from __future__ import annotations

import math
import struct
import time
from pathlib import Path

import numpy as np

from lumen_dmx.dmx_mapper import (
    DMXMapper,
    apply_gamma,
    boost_saturation,
    ema_alpha,
    extract_rgbwa,
    kelvin_to_rgb_gain,
)
from lumen_dmx.dmx_output.artnet import ARTNET_HEADER, ARTNET_OPCODE_DMX, build_artnet_packet
from lumen_dmx.dmx_output.mock import MockDMXBackend
from lumen_dmx.dmx_output.qlc_ws import build_qlc_channel_message
from lumen_dmx.dmx_output.sacn import ACN_PID, build_sacn_packet, sacn_multicast_ip
from lumen_dmx.dmx_output.usb_dmx import (
    PRO_END_DELIMITER,
    PRO_LABEL_OUTPUT_DMX,
    PRO_START_DELIMITER,
    build_open_dmx_payload,
    build_pro_dmx_packet,
)
from lumen_dmx.engine import LightingEngine
from lumen_dmx.models import (
    Fixture,
    LookSettings,
    ProjectConfig,
    Zone,
    default_project,
    find_address_overlaps,
)
from lumen_dmx.qxw_importer import load_qxw_fixtures
from lumen_dmx.video_analyzer import VideoAnalyzer


def test_open_and_pro_dmx_framing() -> None:
    dmx = bytearray(512)
    dmx[0] = 255
    dmx[3] = 128
    dmx[511] = 42

    raw = build_open_dmx_payload(dmx)
    assert len(raw) == 513
    assert raw[0] == 0x00  # Start code
    assert raw[1] == 255
    assert raw[4] == 128
    assert raw[512] == 42

    pro = build_pro_dmx_packet(dmx)
    assert len(pro) == 518
    assert pro[0] == PRO_START_DELIMITER
    assert pro[1] == PRO_LABEL_OUTPUT_DMX
    length = struct.unpack("<H", pro[2:4])[0]
    assert length == 513
    assert pro[4] == 0x00
    assert pro[5] == 255
    assert pro[516] == 42
    assert pro[-1] == PRO_END_DELIMITER


def test_artnet_sacn_and_qlc_ws_packets() -> None:
    dmx = bytearray(512)
    dmx[0] = 200
    dmx[1] = 100

    art = build_artnet_packet(dmx, universe=5, sequence=7)
    assert len(art) == 530
    assert art[:8] == ARTNET_HEADER
    assert struct.unpack("<H", art[8:10])[0] == ARTNET_OPCODE_DMX
    assert struct.unpack(">H", art[10:12])[0] == 14
    assert art[12] == 7
    assert art[14] == 5 and art[15] == 0
    assert struct.unpack(">H", art[16:18])[0] == 512
    assert art[18] == 200 and art[19] == 100

    sacn = build_sacn_packet(dmx, universe=2, sequence=9, priority=120)
    assert len(sacn) == 638
    assert sacn[4:16] == ACN_PID
    assert sacn_multicast_ip(2) == "239.255.0.2"
    assert sacn[113:115] == struct.pack(">H", 2)
    assert sacn[125] == 0x00
    assert sacn[126] == 200 and sacn[127] == 100

    assert build_qlc_channel_message(1, 255) == "CH|1|255"
    assert build_qlc_channel_message(12, 300) == "CH|12|255"


def test_ema_alpha_and_color_math() -> None:
    # After dt == tau, EMA reaches 1 - e^-1 (~0.6321)
    alpha = ema_alpha(dt_s=0.1, tau_ms=100.0)
    assert math.isclose(alpha, 1.0 - math.exp(-1.0), rel_tol=1e-4)
    assert ema_alpha(dt_s=0.03, tau_ms=0.0) == 1.0

    # Neutral gray stays neutral when boosting saturation
    r, g, b = boost_saturation(0.5, 0.5, 0.5, 2.0)
    assert math.isclose(r, 0.5, abs_tol=1e-4)
    assert math.isclose(g, 0.5, abs_tol=1e-4)
    assert math.isclose(b, 0.5, abs_tol=1e-4)

    # Warm CCT pulls blue lower than red
    kr, _, kb = kelvin_to_rgb_gain(3000.0)
    assert kr > kb

    # Gamma curve darkens midtones smoothly
    assert apply_gamma(0.5, 2.0) < 0.5

    # RGBW extraction pulls neutral white into W channel
    er, eg, eb, ew, _ = extract_rgbwa(0.8, 0.8, 0.8, True, False, 1.0, 0.0, 5500.0)
    assert ew > 0.7
    assert er < 0.2 and eg < 0.2 and eb < 0.2

    # RGBA extraction pulls warm orange overlap into A channel
    _, _, _, _, ea = extract_rgbwa(1.0, 0.5, 0.0, False, True, 0.0, 0.9, 4000.0)
    assert ea > 0.5


def test_video_analyzer_zones_dominant_and_motion() -> None:
    analyzer = VideoAnalyzer()
    # Left half pure red, right half pure blue (BGR format for OpenCV)
    frame = np.zeros((180, 320, 3), dtype=np.uint8)
    frame[:, :160] = (0, 0, 255)
    frame[:, 160:] = (255, 0, 0)

    zones = [
        Zone(id="zl", name="Left", x=0.0, y=0.0, w=0.45, h=1.0, feather=0.1),
        Zone(id="zr", name="Right", x=0.55, y=0.0, w=0.45, h=1.0, feather=0.1),
    ]
    a1 = analyzer.analyze_frame(frame, zones=zones, dominant_count=2)
    assert a1.zone_colors["zl"][0] > 0.9 and a1.zone_colors["zl"][2] < 0.1
    assert a1.zone_colors["zr"][2] > 0.9 and a1.zone_colors["zr"][0] < 0.1
    assert len(a1.dominant_colors) == 2
    assert a1.motion == 0.0  # first frame has no motion history

    # Invert frame => high motion delta!
    frame2 = 255 - frame
    a2 = analyzer.analyze_frame(frame2, zones=zones, dominant_count=2)
    assert a2.motion > 0.5


def test_dmx_mapper_packing_overrides_and_blackout() -> None:
    analyzer = VideoAnalyzer()
    frame = np.full((90, 160, 3), (0, 0, 255), dtype=np.uint8)  # pure red (BGR)
    zone = Zone(id="z1", name="All", x=0.0, y=0.0, w=1.0, h=1.0, feather=0.0)
    analysis = analyzer.analyze_frame(frame, [zone], dominant_count=2)

    fixtures = [
        Fixture(id="f1", name="PAR1", profile="RGB", channels=["R", "G", "B"], universe=1, address=1, zone_id="z1"),
        Fixture(id="f2", name="PAR2", profile="DRGB", channels=["D", "R", "G", "B"], universe=1, address=4, zone_id="z1"),
    ]
    look = LookSettings(
        global_mode="region",
        motion_enabled=False,
        attack_ms=0.0,
        smoothing_ms=0.0,
        gamma=1.0,
        saturation=1.0,
        master_dimmer=0.5,
        color_temp_k=5500.0,
    )
    mapper = DMXMapper()
    dmx, swatches = mapper.map_frame(analysis, fixtures, look, dt_s=0.03, universe=1)
    # PAR1 has no D channel => R is pre-multiplied by 0.5 (~128)
    assert 115 <= dmx[0] <= 135
    assert dmx[1] < 10 and dmx[2] < 10
    # PAR2 has dedicated D channel => D is ~128, R stays near full 255!
    assert 115 <= dmx[3] <= 135
    assert dmx[4] > 235
    assert len(swatches) == 2

    # Manual override takes priority over video engine
    dmx_ovr, _ = mapper.map_frame(
        analysis, fixtures, look, dt_s=0.03, universe=1, manual_overrides={"2": 199}
    )
    assert dmx_ovr[1] == 199

    # Blackout zeros everything
    dmx_bo, sw_bo = mapper.map_frame(
        analysis, fixtures, look, dt_s=0.03, universe=1, manual_overrides={"2": 199}, blackout=True
    )
    assert all(b == 0 for b in dmx_bo)
    assert all(s.dimmer == 0 and s.r == 0 for s in sw_bo)


def test_qxw_importer_and_project_json(tmp_path: Path) -> None:
    qxw_xml = """<?xml version="1.0" encoding="UTF-8"?>
<Workspace>
  <Engine>
    <Fixture>
      <Manufacturer>Generic</Manufacturer>
      <Model>Generic RGBW</Model>
      <Mode>RGBW</Mode>
      <ID>0</ID>
      <Name>Front Left</Name>
      <Universe>0</Universe>
      <Address>0</Address>
      <Channels>4</Channels>
    </Fixture>
    <Fixture>
      <Manufacturer>Showtec</Manufacturer>
      <Model>LED Bar</Model>
      <Mode>DRGB</Mode>
      <ID>1</ID>
      <Name>Back Bar</Name>
      <Universe>0</Universe>
      <Address>4</Address>
      <Channels>4</Channels>
    </Fixture>
    <Function ID="0" Type="Scene" Name="Test Scene">
      <FixtureVal ID="0">0,255,1,0</FixtureVal>
    </Function>
  </Engine>
</Workspace>
"""
    qxw_file = tmp_path / "sample.qxw"
    qxw_file.write_text(qxw_xml, encoding="utf-8")

    fixtures = load_qxw_fixtures(qxw_file)
    assert len(fixtures) == 2
    assert fixtures[0].universe == 1 and fixtures[0].address == 1
    assert fixtures[0].profile == "RGBW"
    assert fixtures[1].address == 5 and fixtures[1].profile == "DRGB"
    assert find_address_overlaps(fixtures) == []

    # Trigger overlap detection
    fixtures[1].address = 3
    overlaps = find_address_overlaps(fixtures)
    assert len(overlaps) == 1

    # JSON round-trip
    proj = default_project()
    proj.manual_overrides["1"] = 177
    preset_path = tmp_path / "preset.json"
    proj.save_json(preset_path)
    loaded = ProjectConfig.load_json(preset_path)
    assert len(loaded.fixtures) == len(proj.fixtures)
    assert loaded.manual_overrides["1"] == 177


def test_engine_end_to_end_with_synthetic_video(tmp_path: Path) -> None:
    from scripts.generate_test_video import generate_video

    vid_path = generate_video(tmp_path / "demo.mp4", duration_s=1.0, fps=15, width=320, height=180)
    proj = default_project()
    engine = LightingEngine(proj)
    engine.start()
    try:
        ok, err = engine.load_video(str(vid_path))
        assert ok, err
        engine.set_playing(True)
        time.sleep(0.35)
        snap = engine.get_snapshot()
        assert snap.backend_connected is True
        assert snap.packets_sent > 0
        assert snap.preview_rgb is not None
        assert len(snap.swatches) == 4
        assert any(v > 0 for v in snap.dmx_frame)

        engine.set_blackout(True)
        time.sleep(0.12)
        snap_bo = engine.get_snapshot()
        assert all(v == 0 for v in snap_bo.dmx_frame)
    finally:
        engine.stop()


def test_mock_backend_contract() -> None:
    mock = MockDMXBackend()
    ok, _ = mock.connect()
    assert ok
    ok, _ = mock.send_frame(bytes([1, 2, 3]))
    assert ok
    assert len(mock.last_frame) == 512
    assert mock.last_frame[:3] == b"\x01\x02\x03"
    mock.disconnect()
    assert not mock.connected


def test_slide_renderer_crossfade_and_persistence(tmp_path: Path) -> None:
    from lumen_dmx.slides import (
        Slide,
        SlideRenderer,
        blend_crossfade,
        default_slides,
        render_slide_thumbnail,
    )

    renderer = SlideRenderer()
    try:
        for kind in ("gradient", "plasma", "pulse", "solid"):
            s = Slide(id=f"s_{kind}", title=kind, kind=kind, color_a="#ff0055", color_b="#00aaff", text="TEST")
            frame = renderer.render_slide(s, t_s=0.5, width=160, height=90)
            assert frame.shape == (90, 160, 3)
            assert frame.dtype == np.uint8

        a = np.zeros((90, 160, 3), dtype=np.uint8)
        b = np.full((90, 160, 3), 200, dtype=np.uint8)
        mid = blend_crossfade(a, b, 0.5)
        assert 95 <= int(mid.mean()) <= 105

        thumb = render_slide_thumbnail(default_slides()[0])
        assert thumb.shape == (90, 160, 3)
    finally:
        renderer.close()

    # JSON round-trip preserves slides and sequence options
    proj = default_project()
    proj.slides[0].title = "Opening Look"
    proj.slides[0].color_a = "#ff5500"
    proj.auto_advance = False
    path = tmp_path / "slides_preset.json"
    proj.save_json(path)
    loaded = ProjectConfig.load_json(path)
    assert loaded.source_mode == "slides"
    assert loaded.auto_advance is False
    assert loaded.slides[0].title == "Opening Look"
    assert loaded.slides[0].color_a == "#ff5500"


def test_engine_slide_deck_sequencing() -> None:
    proj = default_project()
    proj.slides[0].duration_s = 0.35
    proj.slides[1].duration_s = 5.0
    proj.slides[0].transition_ms = 50.0
    proj.slides[1].transition_ms = 50.0
    proj.auto_advance = True
    engine = LightingEngine(proj)
    engine.start()
    try:
        # Wait up to 2.0s for first analyzed slide frame and non-zero DMX output
        deadline = time.monotonic() + 2.0
        snap0 = engine.get_snapshot()
        while time.monotonic() < deadline:
            snap0 = engine.get_snapshot()
            if snap0.preview_rgb is not None and any(v > 0 for v in snap0.dmx_frame):
                break
            time.sleep(0.03)
        assert snap0.source_mode == "slides"
        assert snap0.preview_rgb is not None
        assert any(v > 0 for v in snap0.dmx_frame)

        # Wait up to 2.0s for auto-advance from slide 0 -> slide 1
        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline:
            if engine.get_snapshot().active_slide_index == 1:
                break
            time.sleep(0.03)
        assert engine.get_snapshot().active_slide_index == 1

        # Manual jump works immediately
        engine.go_to_slide(3)
        time.sleep(0.1)
        assert engine.get_snapshot().active_slide_index == 3
    finally:
        engine.stop()


def test_circle_zone_and_per_slide_custom_zones(tmp_path: Path) -> None:
    analyzer = VideoAnalyzer()
    # Center circle red, outer corners blue (BGR)
    frame = np.full((180, 320, 3), (255, 0, 0), dtype=np.uint8)
    frame[50:130, 110:210] = (0, 0, 255)
    c_zone = Zone(id="zc", name="Spot", x=0.34, y=0.28, w=0.32, h=0.44, feather=0.1, shape="circle")
    analysis = analyzer.analyze_frame(frame, zones=[c_zone], dominant_count=2)
    assert analysis.zone_colors["zc"][0] > 0.85
    assert analysis.zone_colors["zc"][2] < 0.15

    # Per-slide custom zone persistence & engine routing
    proj = default_project()
    proj.slides[0].use_global_zones = False
    proj.slides[0].custom_zones = [
        Zone(id="zone_1", name="Custom Circle", x=0.25, y=0.25, w=0.5, h=0.5, feather=0.2, shape="circle")
    ]
    preset_path = tmp_path / "custom_zones.json"
    proj.save_json(preset_path)
    loaded = ProjectConfig.load_json(preset_path)
    assert loaded.slides[0].use_global_zones is False
    assert loaded.slides[0].custom_zones[0].shape == "circle"

    engine = LightingEngine(loaded)
    engine.start()
    try:
        deadline = time.monotonic() + 2.0
        snap = engine.get_snapshot()
        while time.monotonic() < deadline:
            snap = engine.get_snapshot()
            if snap.active_zones and snap.active_zones[0].name == "Custom Circle":
                break
            time.sleep(0.03)
        assert snap.active_slide_using_global_zones is False
        assert snap.active_zones[0].shape == "circle"
    finally:
        engine.stop()


def test_udmx_libusb_protocol_and_backend(monkeypatch, tmp_path: Path) -> None:
    from lumen_dmx.dmx_output.udmx import (
        UDMX_CMD_SET_CHANNEL_RANGE,
        UDMX_CTRL_OUT,
        UDMXBackend,
        build_udmx_transfer_args,
        get_libusb_backend,
    )

    assert get_libusb_backend() is not None

    dmx = bytearray(512)
    dmx[0] = 255
    dmx[15] = 77
    bm, req, wval, widx, payload = build_udmx_transfer_args(dmx, channel_count=64, start_channel=0)
    assert bm == UDMX_CTRL_OUT
    assert req == UDMX_CMD_SET_CHANNEL_RANGE
    assert wval == 64
    assert widx == 0
    assert len(payload) == 64
    assert payload[0] == 255 and payload[15] == 77

    # Mock USB device to verify connect/send_frame/disconnect without physical dongle
    sent_transfers = []

    class FakeUSBDev:
        bus = 1
        address = 4

        def get_active_configuration(self):
            return object()

        def ctrl_transfer(self, bmRequestType, bRequest, wValue, wIndex, data_or_wLength=None, timeout=None):
            sent_transfers.append((bmRequestType, bRequest, wValue, wIndex, bytes(data_or_wLength), timeout))
            return len(data_or_wLength)

    fake = FakeUSBDev()
    backend = UDMXBackend(device_selector="1:4", max_channels=32)
    monkeypatch.setattr(backend, "_find_target_device", lambda: fake)

    ok, err = backend.connect()
    assert ok, err
    ok, err = backend.send_frame(dmx)
    assert ok, err
    assert backend.packets_sent == 1
    assert len(sent_transfers) == 1
    assert sent_transfers[0][2] == 32
    assert sent_transfers[0][4][0] == 255
    backend.disconnect()
    assert not backend.connected

    # OutputSettings persistence for uDMX
    proj = default_project()
    proj.output.backend = "udmx"
    proj.output.udmx_device = "1:4"
    proj.output.udmx_channels = 128
    pfile = tmp_path / "udmx_preset.json"
    proj.save_json(pfile)
    loaded = ProjectConfig.load_json(pfile)
    assert loaded.output.backend == "udmx"
    assert loaded.output.udmx_device == "1:4"
    assert loaded.output.udmx_channels == 128
