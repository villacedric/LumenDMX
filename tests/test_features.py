"""Tests for per-slide analysis, collapsible inspector sections, color stability, zone context menu, output stability, defaults, Slides save/load, and restart persistence."""

from __future__ import annotations

import json
import sys
import threading
import time
from pathlib import Path

import numpy as np
import pytest
from PySide6.QtCore import QEvent, QPoint, QRect, QSize, Qt
from PySide6.QtGui import QColor, QKeyEvent, QKeySequence
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QCheckBox, QGroupBox, QLineEdit, QScrollArea, QWidget

from lumen_dmx.dmx_mapper import DMXMapper
from lumen_dmx.dmx_output import BACKEND_CHOICES, MockDMXBackend
from lumen_dmx.engine import EngineSnapshot, LightingEngine
from lumen_dmx.models import (
    SLIDES_FILE_FORMAT,
    Fixture,
    LookSettings,
    OutputSettings,
    ProjectConfig,
    SlideDeckData,
    Zone,
    default_project,
    load_app_state,
    save_app_state,
)
from lumen_dmx.slides import Slide, default_slides
from lumen_dmx.ui import theme
from lumen_dmx.ui.control_bar import ControlBar
from lumen_dmx.ui.main_window import SHOW_PAGE, MainWindow
from lumen_dmx.ui.output_tab import OutputTab
from lumen_dmx.ui.slides_tab import SlidesTab
from lumen_dmx.ui.video_tab import VideoTab, clamp_popup_position
from lumen_dmx.video_analyzer import VideoAnalyzer


@pytest.fixture(scope="module")
def qapp() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication(sys.argv)
    return app


# ---------------------------------------------------------------------------
# 1. Default off for auto_advance and show_text (with override preservation)
# ---------------------------------------------------------------------------

def test_defaults_off_for_auto_advance_and_show_text(tmp_path: Path) -> None:
    proj = default_project()
    assert proj.auto_advance is False
    assert all(s.show_text is False for s in proj.slides)
    assert Slide(id="s_new").show_text is False
    assert EngineSnapshot().auto_advance is False

    # Legacy JSON omitting auto_advance and show_text defaults both to False
    legacy_path = tmp_path / "legacy_omit.json"
    legacy_path.write_text(
        json.dumps(
            {
                "version": "1.0",
                "slides": [{"id": "old1", "title": "Old Slide", "text": "HELLO"}],
            }
        ),
        encoding="utf-8",
    )
    loaded_legacy = ProjectConfig.load_json(legacy_path)
    assert loaded_legacy.auto_advance is False
    assert loaded_legacy.slides[0].show_text is False

    # Explicit user overrides (True) MUST be preserved on reload
    override_path = tmp_path / "user_overrides.json"
    override_path.write_text(
        json.dumps(
            {
                "version": "1.1",
                "auto_advance": True,
                "slides": [{"id": "ovr1", "title": "Lyric Slide", "show_text": True}],
            }
        ),
        encoding="utf-8",
    )
    loaded_ovr = ProjectConfig.load_json(override_path)
    assert loaded_ovr.auto_advance is True
    assert loaded_ovr.slides[0].show_text is True


# ---------------------------------------------------------------------------
# 2. Configurable analysis per slide (model, engine, backward compatibility)
# ---------------------------------------------------------------------------

def test_per_slide_analysis_model_engine_and_backward_compat(tmp_path: Path) -> None:
    # Backward compatibility: legacy slide without use_global_analysis/custom_analysis
    legacy = {
        "slides": [{"id": "legacy_s", "title": "Legacy", "color_a": "#ff0000", "color_b": "#ff0000"}]
    }
    p_legacy = tmp_path / "legacy.json"
    p_legacy.write_text(json.dumps(legacy), encoding="utf-8")
    loaded = ProjectConfig.load_json(p_legacy)
    assert loaded.slides[0].use_global_analysis is True
    assert loaded.slides[0].custom_analysis is None

    # Slide.copy() and Slide.clone() must deep-copy custom_analysis & custom_zones
    s = Slide(
        id="s1",
        title="Custom",
        use_global_zones=False,
        custom_zones=[Zone("z1", "Spot", 0.1, 0.1, 0.4, 0.4, 0.2, "circle")],
        use_global_analysis=False,
        custom_analysis=LookSettings(global_mode="dominant", dominant_count=6, master_dimmer=0.25),
    )
    s_copy = s.copy()
    s_copy.custom_analysis.dominant_count = 2
    s_copy.custom_zones[0].name = "Changed"
    assert s.custom_analysis.dominant_count == 6
    assert s.custom_zones[0].name == "Spot"

    s_clone = s.clone()
    assert s_clone.id != s.id
    assert s_clone.custom_analysis.dominant_count == 6

    # Engine applies per-slide custom analysis (e.g. dominant_count=6 and master_dimmer=0.05 vs global 1.0)
    proj = default_project()
    proj.look.dominant_count = 2
    proj.look.master_dimmer = 1.0
    proj.look.attack_ms = 0.0
    proj.look.smoothing_ms = 0.0
    proj.slides[0].use_global_analysis = True
    proj.slides[1].use_global_analysis = False
    proj.slides[1].custom_analysis = LookSettings(
        global_mode="dominant",
        dominant_count=6,
        master_dimmer=0.05,
        attack_ms=0.0,
        smoothing_ms=0.0,
        motion_enabled=False,
    )

    engine = LightingEngine(proj)
    engine.start()
    try:
        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline:
            snap0 = engine.get_snapshot()
            if snap0.analysis is not None and len(snap0.analysis.dominant_colors) == 2:
                break
            time.sleep(0.03)
        snap0 = engine.get_snapshot()
        assert snap0.active_slide_using_global_analysis is True
        assert snap0.analysis is not None and len(snap0.analysis.dominant_colors) == 2

        engine.go_to_slide(1, trigger_transition=False)
        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline:
            snap1 = engine.get_snapshot()
            if (
                snap1.active_slide_index == 1
                and snap1.analysis is not None
                and len(snap1.analysis.dominant_colors) == 6
            ):
                break
            time.sleep(0.03)
        snap1 = engine.get_snapshot()
        assert snap1.active_slide_using_global_analysis is False
        assert snap1.analysis is not None and len(snap1.analysis.dominant_colors) == 6
        # Low master dimmer on slide 1 keeps output much dimmer than slide 0
        assert max(snap1.dmx_frame) < 40
    finally:
        engine.stop()


# ---------------------------------------------------------------------------
# 3. Save Slides (with zones & analysis) instead of Presets + legacy migration
# ---------------------------------------------------------------------------

def test_save_and_load_slides_deck_with_legacy_migration(tmp_path: Path) -> None:
    proj = default_project()
    proj.zones = [Zone("z_shared", "Shared", 0.1, 0.1, 0.8, 0.8, 0.3, "rect")]
    proj.look = LookSettings(global_mode="region", saturation=1.4, dominant_count=3)
    proj.slides[0].title = "Opener"
    proj.slides[0].use_global_zones = False
    proj.slides[0].custom_zones = [Zone("z_op", "Circle Opener", 0.2, 0.2, 0.6, 0.6, 0.2, "circle")]
    proj.slides[0].use_global_analysis = False
    proj.slides[0].custom_analysis = LookSettings(global_mode="motion", saturation=2.1, dominant_count=5)

    deck_path = tmp_path / "show.slides.json"
    proj.to_slide_deck().save_json(deck_path)

    raw = json.loads(deck_path.read_text(encoding="utf-8"))
    assert raw["format"] == SLIDES_FILE_FORMAT
    assert "slides" in raw and "zones" in raw and "look" in raw
    assert "fixtures" not in raw and "output" not in raw

    loaded_deck = SlideDeckData.load_json(deck_path)
    assert loaded_deck.migrated_from_legacy is False
    assert loaded_deck.slides[0].title == "Opener"
    assert loaded_deck.slides[0].custom_zones[0].shape == "circle"
    assert loaded_deck.slides[0].use_global_analysis is False
    assert loaded_deck.slides[0].custom_analysis.global_mode == "motion"
    assert loaded_deck.slides[0].custom_analysis.saturation == pytest.approx(2.1)
    assert loaded_deck.look.saturation == pytest.approx(1.4)

    # Legacy preset JSON migrates cleanly into SlideDeckData
    legacy_path = tmp_path / "old_preset.lumendmx.json"
    legacy_payload = {
        "version": "1.1",
        "slides": [{"id": "leg_1", "title": "Legacy Cue", "use_global_zones": False, "custom_zones": [{"id": "cz1", "name": "Left", "x": 0.0, "y": 0.0, "w": 0.5, "h": 1.0}]}],
        "zones": [{"id": "zg1", "name": "All", "x": 0.0, "y": 0.0, "w": 1.0, "h": 1.0}],
        "look": {"global_mode": "dominant", "dominant_count": 3},
        "fixtures": [{"id": "f9", "name": "Old Fix", "address": 50}],
    }
    legacy_path.write_text(json.dumps(legacy_payload), encoding="utf-8")
    migrated = SlideDeckData.load_json(legacy_path)
    assert migrated.migrated_from_legacy is True
    assert migrated.slides[0].title == "Legacy Cue"
    assert migrated.slides[0].use_global_zones is False
    assert migrated.slides[0].use_global_analysis is True
    assert migrated.slides[0].custom_analysis is None
    assert migrated.slides[0].show_text is False
    assert migrated.auto_advance is False


# ---------------------------------------------------------------------------
# 4. Right-side dropdown windows & right-click context menu on zones
# ---------------------------------------------------------------------------

def test_dropdown_panels_and_zone_context_menu(qapp: QApplication) -> None:
    proj = default_project()
    vtab = VideoTab(proj.zones, proj.look, fixtures=proj.fixtures)
    stab = SlidesTab(proj.slides, auto_advance=False)

    # "Selected Zone" group box must be removed from VideoTab's right inspector
    group_titles = [g.title() for g in vtab.findChildren(QGroupBox)]
    assert "Selected Zone" not in group_titles

    # Slide editor uses independent collapsible sections
    sections = stab._ed_sections
    assert list(sections) == ["cue", "routing", "colors", "text", "timing"]
    for section in sections.values():
        section.set_expanded(True)
        assert not section.body.isHidden()
        section.set_expanded(False)
        assert section.body.isHidden()
    sections["cue"].set_expanded(True)

    # Right-side inspector uses independent collapsible sections
    assert list(vtab._sections) == ["analysis", "motion", "color", "zones"]
    vtab.select_panel("zones")
    assert vtab._sections["zones"].is_expanded()
    assert vtab._sections["analysis"].is_expanded()

    # Reset restores only the Lighting Feel & Color settings
    looks = []
    vtab.lookChanged.connect(looks.append)
    vtab.set_analysis_scope(
        LookSettings(attack_ms=300.0, saturation=2.0, master_dimmer=0.3, dominant_count=6),
        using_global=True,
    )
    vtab._btn_reset_color.click()
    defaults = LookSettings()
    for name in (
        "master_dimmer", "attack_ms", "smoothing_ms", "gamma", "saturation",
        "color_temp_k", "white_extract_amount", "amber_extract_amount", "intensity_floor",
    ):
        assert abs(getattr(looks[-1], name) - getattr(defaults, name)) < 1e-6, name
    assert looks[-1].dominant_count == 6

    # Edge-of-screen popup clamping
    bounds = QRect(0, 0, 1280, 720)
    size = QSize(260, 320)
    assert clamp_popup_position(QPoint(1270, 710), size, bounds, margin=4) == QPoint(1015, 395)
    assert clamp_popup_position(QPoint(-20, -15), size, bounds, margin=4) == QPoint(4, 4)

    # Context menu builds zone controls and dismisses on Escape even when QLineEdit has focus
    zone_id = proj.zones[0].id
    menu = vtab._build_zone_context_menu(zone_id)
    action_texts = [a.text() for a in menu.actions() if a.text()]
    assert any("Rectangle" in t for t in action_texts)
    assert any("Circle" in t for t in action_texts)
    assert "Assigned Fixtures" in action_texts
    assert "+ Add Zone" in action_texts
    assert "Delete Zone" in action_texts

    menu.popup(QPoint(100, 100))
    qapp.processEvents()
    assert menu.isVisible()
    name_edit = menu.findChild(QLineEdit)
    assert name_edit is not None
    esc = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Escape, Qt.KeyboardModifier.NoModifier)
    qapp.sendEvent(name_edit, esc)
    qapp.processEvents()
    assert not menu.isVisible()


# ---------------------------------------------------------------------------
# 5. Output panel: no overlap and no resize/shake across ticks & backends
# ---------------------------------------------------------------------------

def test_output_tab_no_overlap_and_no_shake(qapp: QApplication) -> None:
    tab = OutputTab(OutputSettings())
    tab.resize(1020, 620)
    tab.show()
    qapp.processEvents()

    # Check every backend (with & without error banner) fits cleanly without widget overlap
    for bid, _ in BACKEND_CHOICES:
        s = OutputSettings(
            backend=bid,
            serial_port="/dev/cu.usbserial-VERY-LONG-FTDI-ADAPTER-DESCRIPTION-123456789",
            udmx_device="1:4",
            udmx_channels=128,
        )
        tab.apply_settings(s)
        snap = EngineSnapshot(
            backend_id=bid,
            backend_connected=False,
            backend_status="Disconnected — very long backend diagnostic status message here",
            error_message="Connection failed: adapter is busy in another application.",
            dmx_frame=bytes([i % 256 for i in range(512)]),
            output_fps=34.8,
            packets_sent=12345,
        )
        tab.update_snapshot(snap)
        qapp.processEvents()

        # Check top-level Output Diagnostics & Output Transport cards don't overlap each other or heatmap
        cards = tab.findChildren(QGroupBox)
        assert len(cards) == 3
        rects = [c.geometry() for c in cards]
        for i in range(len(rects)):
            for j in range(i + 1, len(rects)):
                assert not rects[i].intersects(rects[j]), f"Overlap in backend={bid}: {rects[i]} vs {rects[j]}"

    # Simulate 60 rapid ticks with changing values/status lengths -> geometry must NOT shake!
    tab.apply_settings(OutputSettings(backend="mock"))
    tab.update_snapshot(
        EngineSnapshot(backend_id="mock", backend_connected=True, backend_status="Mock / Dry-Run", dmx_frame=bytes(512))
    )
    qapp.processEvents()
    baseline = [(c.geometry().x(), c.geometry().y(), c.geometry().width(), c.geometry().height()) for c in tab.findChildren(QGroupBox)]

    for i in range(60):
        status_str = "OK" if i % 2 == 0 else "Mock / Dry-Run (Active — very long status string)"
        frame = bytes([(i * 7 + ch) % 256 for ch in range(512)])
        tab.update_snapshot(
            EngineSnapshot(
                backend_id="mock",
                backend_connected=True,
                backend_status=status_str,
                dmx_frame=frame,
                output_fps=9.5 + (i % 35),
                packets_sent=10 ** (i % 6),
            )
        )
        qapp.processEvents()
        current = [(c.geometry().x(), c.geometry().y(), c.geometry().width(), c.geometry().height()) for c in tab.findChildren(QGroupBox)]
        assert current == baseline, f"OutputTab layout shifted on tick {i}: {baseline} -> {current}"

    tab.close()


# ---------------------------------------------------------------------------
# 6. Persist configurations across app restarts & corrupt-file recovery
# ---------------------------------------------------------------------------

def test_app_state_persistence_and_restart(qapp: QApplication, tmp_path: Path) -> None:
    state_file = tmp_path / "config.json"

    # Corrupt file is backed up and falls back cleanly without crashing
    state_file.write_text("{not valid json!!!", encoding="utf-8")
    recovered, restored = load_app_state(state_file)
    assert restored is False
    assert state_file.with_name("config.json.corrupt").exists()
    assert recovered.auto_advance is False

    # Session 1: configure output (including unplugged uDMX selector), fixtures, overrides, per-slide analysis & zones
    win1 = MainWindow(state_path=state_file)
    try:
        custom_out = OutputSettings(
            backend="udmx",
            udmx_device="2:7",
            udmx_channels=128,
            universe=3,
            refresh_hz=28.0,
            artnet_host="192.168.1.50",
            qlc_ws_url="ws://192.168.1.10:9999/qlcplusWS",
        )
        win1.output_tab.apply_settings(custom_out)
        win1._on_output_settings_changed(win1.output_tab.current_settings())

        new_fixtures = [
            Fixture(id="fx_a", name="Spot Alpha", profile="DRGB", channels=["D", "R", "G", "B"], universe=3, address=17),
        ]
        win1.fixtures_tab.apply_fixtures(new_fixtures)
        win1._on_fixtures_changed(new_fixtures)
        win1.simple_desk_tab._on_strip_override(12, 200)
        win1.slides_tab._chk_auto.setChecked(True)
        win1._on_slide_analysis_scope_toggled(False)
        win1._on_look_changed(LookSettings(global_mode="motion", saturation=1.85, dominant_count=5))
        win1._on_slide_zone_scope_toggled(False)

        # Verify sidebar labels refactored from Presets -> Slides
        assert win1._btn_save_slides.text() == "Save Slides..."
        assert win1._btn_load_slides.text() == "Load Slides..."
    finally:
        win1.close()

    assert state_file.exists()

    # Session 2: reopen MainWindow from the same state_file -> everything restored!
    win2 = MainWindow(state_path=state_file)
    try:
        out2 = win2.output_tab.current_settings()
        assert out2.backend == "udmx"
        assert out2.udmx_device == "2:7"
        assert out2.udmx_channels == 128
        assert out2.universe == 3
        assert out2.refresh_hz == pytest.approx(28.0)
        assert out2.artnet_host == "192.168.1.50"

        fx2 = win2.fixtures_tab.current_fixtures()
        assert len(fx2) == 1
        assert fx2[0].name == "Spot Alpha"
        assert fx2[0].universe == 3 and fx2[0].address == 17

        assert win2.simple_desk_tab.current_overrides() == {"12": 200}
        assert win2._project.auto_advance is True
        assert win2._project.slides[0].use_global_analysis is False
        assert win2._project.slides[0].custom_analysis.global_mode == "motion"
        assert win2._project.slides[0].custom_analysis.saturation == pytest.approx(1.85)
        assert win2._project.slides[0].use_global_zones is False

        # Loading a Slides file must preserve hardware output and fixtures!
        deck_file = tmp_path / "alt.slides.json"
        alt_proj = default_project()
        alt_proj.slides[0].title = "Restored Deck Slide"
        alt_proj.to_slide_deck().save_json(deck_file)
        win2._apply_slide_deck(SlideDeckData.load_json(deck_file))
        assert win2.slides_tab.current_slides()[0].title == "Restored Deck Slide"
        assert win2.fixtures_tab.current_fixtures()[0].name == "Spot Alpha"
        assert win2.output_tab.current_settings().backend == "udmx"
        assert win2.output_tab.current_settings().udmx_device == "2:7"
    finally:
        win2.close()


# ---------------------------------------------------------------------------
# Dominant color stability
# ---------------------------------------------------------------------------

def _solid(bgr: tuple[int, int, int]) -> np.ndarray:
    return np.full((90, 160, 3), bgr, dtype=np.uint8)


def test_color_stability_ignores_flicker_but_follows_real_changes() -> None:
    red, blue = _solid((0, 0, 255)), _solid((255, 0, 0))

    def first_color(analyzer: VideoAnalyzer, frame: np.ndarray, stability: float):
        return analyzer.analyze_frame(frame, [], color_stability=stability).dominant_colors[0]

    # Stability 0 follows every frame.
    analyzer = VideoAnalyzer()
    first_color(analyzer, red, 0.0)
    assert first_color(analyzer, blue, 0.0)[2] > 0.9

    # A one-frame flash is ignored.
    analyzer = VideoAnalyzer()
    first_color(analyzer, red, 0.5)
    assert first_color(analyzer, blue, 0.5)[0] > 0.9
    assert first_color(analyzer, red, 0.5)[0] > 0.9

    # A lasting change still gets through.
    for _ in range(150):
        color = first_color(analyzer, blue, 0.5)
    assert color[2] > 0.9 and color[0] < 0.1

    # Clearing the history (as seek, open and loop do) shows new colors at once.
    analyzer.close()
    assert first_color(analyzer, red, 0.5)[0] > 0.9


def test_color_stability_is_saved_and_has_a_slider(qapp: QApplication) -> None:
    proj = default_project()
    vtab = VideoTab(proj.zones, proj.look, fixtures=proj.fixtures)
    looks = []
    vtab.lookChanged.connect(looks.append)

    vtab.set_analysis_scope(LookSettings(color_stability=0.8), using_global=True)
    assert abs(vtab._sl_stability.value() - 0.8) < 1e-6
    vtab._sl_stability._slider.setValue(12)  # 12 steps of 0.05
    assert abs(looks[-1].color_stability - 0.6) < 1e-6

    proj.look.color_stability = 0.7
    assert ProjectConfig.from_dict(proj.to_dict()).look.color_stability == 0.7


# ---------------------------------------------------------------------------
# Static slides and grand master
# ---------------------------------------------------------------------------

def test_static_colors_and_grand_master_output() -> None:
    proj = default_project()
    colors = {"fix_1": "#ff0000", "fix_2": "#008000"}

    def render(grand: float, overrides=None):
        _, swatches = (mapper := DMXMapper()).map_frame(
            None, proj.fixtures, proj.look, dt_s=0.025, static_colors=colors,
            grand_master=grand, manual_overrides=overrides,
        )
        return mapper, swatches

    # Colors come out as picked; unlisted fixtures stay off.
    _, full = render(1.0)
    assert (full[0].r, full[0].g, full[0].b) == (255, 0, 0)
    assert (full[1].r, full[1].g, full[1].b) == (0, 128, 0)
    assert (full[2].r, full[2].g, full[2].b) == (0, 0, 0)

    _, half = render(0.5)
    assert half[0].r == 128 and half[1].g == 64

    # The ceiling also limits Simple Desk overrides on fixture channels only.
    dmx, _ = DMXMapper().map_frame(
        None, proj.fixtures, proj.look, dt_s=0.025, grand_master=0.5,
        manual_overrides={"1": 200, "100": 200},
    )
    assert dmx[0] == 100 and dmx[99] == 200


def test_static_slide_editor_and_saving(qapp: QApplication) -> None:
    proj = default_project()
    tab = SlidesTab(proj.slides, fixtures=proj.fixtures)
    tab._btn_add_static.click()
    slide = tab.current_slides()[-1]
    assert slide.kind == "static"
    assert set(slide.fixture_colors) == {fx.id for fx in proj.fixtures}
    assert not tab._fixture_section.isHidden()

    tab._on_fixture_color("fix_1", "#123456")
    proj.slides = tab.current_slides()
    proj.grand_master = 0.4
    loaded = ProjectConfig.from_dict(proj.to_dict())
    assert loaded.slides[-1].fixture_colors["fix_1"] == "#123456"
    assert loaded.grand_master == 0.4

    bar = ControlBar()
    levels = []
    bar.grandMasterChanged.connect(levels.append)
    bar.sl_grand.setValue(25)
    assert levels == [0.25]


def test_editing_redraws_only_the_edited_card(qapp: QApplication) -> None:
    tab = SlidesTab(default_project().slides)
    before = list(tab._cards)
    tab._ed_title.setText("Renamed")
    assert tab._cards[0] is not before[0]
    assert tab._cards[1:] == before[1:]
    assert tab._grid.count() == len(before)


def test_unchanged_static_slide_is_not_reprocessed() -> None:
    proj = default_project()
    proj.slides = [Slide(id="s", kind="static", fixture_colors={"fix_1": "#ff0000"})]
    engine = LightingEngine(proj)
    engine._force_reanalyze = False
    assert engine._step_slides_locked(0.05, 1.0)  # first frame
    assert not engine._step_slides_locked(0.05, 1.0)  # same picture again
    engine._slides[0].fixture_colors["fix_1"] = "#00ff00"
    assert engine._step_slides_locked(0.05, 1.0)


def test_slow_output_send_does_not_block_ui_calls() -> None:
    sending, release = threading.Event(), threading.Event()

    class SlowBackend(MockDMXBackend):
        def send_frame(self, dmx_data):
            sending.set()
            release.wait(5.0)
            return super().send_frame(dmx_data)

    engine = LightingEngine(default_project())
    slow = SlowBackend()
    slow.connect()
    engine._backend = slow
    engine.start()
    try:
        assert sending.wait(2.0)

        # A UI call completes while the send is still stuck.
        started = time.monotonic()
        engine.go_to_slide(1)
        assert time.monotonic() - started < 0.5

        # Disconnecting still waits for the send to finish.
        closer = threading.Thread(target=engine.disconnect_output)
        closer.start()
        closer.join(0.2)
        assert closer.is_alive() and slow.connected
        release.set()
        closer.join(2.0)
        assert not closer.is_alive() and not slow.connected
    finally:
        release.set()
        engine.stop()


# ---------------------------------------------------------------------------
# Show / Design / Setup modes, manual override, undo, presets
# ---------------------------------------------------------------------------

@pytest.fixture
def window(qapp: QApplication, tmp_path: Path):
    win = MainWindow(state_path=tmp_path / "state.json")
    win.show()
    qapp.processEvents()
    yield win
    win.close()


def test_starts_on_show_and_lock_blocks_editing(window: MainWindow) -> None:
    assert window.stack.currentIndex() == SHOW_PAGE
    window.switch_page(2)
    assert window._mode_buttons["Setup"].isChecked()
    assert [b.isVisible() for b in window._nav_buttons] == [False, False, True, True, True]

    window._btn_lock.setChecked(True)
    assert window.stack.currentIndex() == SHOW_PAGE
    window.switch_page(0)
    assert window.stack.currentIndex() == SHOW_PAGE
    assert not window._btn_undo.isEnabled()

    window._btn_lock.setChecked(False)
    window.switch_page(0)
    assert window.stack.currentIndex() == 0


def test_manual_override_from_show_screen(window: MainWindow) -> None:
    window._btn_lock.setChecked(True)  # override stays usable while locked
    window.control_bar.btn_override.setChecked(True)
    assert window.override_panel.isVisible()
    assert window.show_view.swatch_monitor.isHidden()  # compact Show screen

    strip = window.override_panel.strips[1]
    strip.update_live_value(90)  # following the show must not take the channel over
    assert window._engine._manual_overrides == {}
    strip._slider.setSliderPosition(200)  # same path as a drag, click or scroll
    assert window._project.manual_overrides["1"] == 200
    assert window._engine._manual_overrides["1"] == 200
    assert window.simple_desk_tab.current_overrides()["1"] == 200
    assert "(1)" in window.control_bar.btn_override.text()

    window.override_panel.releaseAllRequested.emit()
    assert window._engine._manual_overrides == {}
    assert window.simple_desk_tab.current_overrides() == {}
    assert window.control_bar.btn_override.text() == "Manual Override"


def test_delete_and_fixture_patch_can_be_undone(window: MainWindow) -> None:
    tab = window.slides_tab
    ids = [s.id for s in tab.current_slides()]
    tab._on_card_clicked(1)
    tab._btn_del.click()
    assert [s.id for s in tab.current_slides()] == ids[:1] + ids[2:]

    window.undo()
    assert [s.id for s in tab.current_slides()] == ids
    assert [s.id for s in window._engine._slides] == ids
    window.switch_page(SHOW_PAGE)
    assert len(window.show_view.cards) == len(ids)
    window.switch_page(0)

    fixtures = window.fixtures_tab.current_fixtures()
    old_address = fixtures[0].address
    fixtures[0].address = 100
    window.fixtures_tab.apply_fixtures(fixtures)
    window._on_fixtures_changed(window.fixtures_tab.current_fixtures())
    window._flush_pending_save()
    window.undo()
    assert window.fixtures_tab.current_fixtures()[0].address == old_address


def test_redo_with_ctrl_shift_z(window: MainWindow) -> None:
    def ids() -> list[str]:
        return [s.id for s in window.slides_tab.current_slides()]

    def press(key: Qt.Key, mods: Qt.KeyboardModifier) -> None:
        QTest.keyClick(window, key, mods)
        QApplication.processEvents()

    ctrl = Qt.KeyboardModifier.ControlModifier
    shift = Qt.KeyboardModifier.ShiftModifier
    window.show()
    window.activateWindow()
    assert QTest.qWaitForWindowActive(window)  # shortcuts only fire in the active window
    window.switch_page(0)
    window.setFocus()
    start = ids()
    for _ in range(2):
        window.slides_tab._on_card_clicked(1)
        window.slides_tab._btn_del.click()
        window._flush_pending_save()
    end = ids()

    press(Qt.Key.Key_Z, ctrl)
    press(Qt.Key.Key_Z, ctrl)
    assert ids() == start
    press(Qt.Key.Key_Z, ctrl | shift)
    press(Qt.Key.Key_Z, ctrl | shift)
    assert ids() == end == [s.id for s in window._engine._slides]

    # a new edit after undoing discards what could be redone
    press(Qt.Key.Key_Z, ctrl)
    window.slides_tab._btn_del.click()
    edited = ids()
    press(Qt.Key.Key_Z, ctrl | shift)
    assert ids() == edited
    window.hide()


def test_reorder_keeps_the_same_slide_live(window: MainWindow) -> None:
    ids = [s.id for s in window.slides_tab.current_slides()]
    window._fire_slide(0)
    window.slides_tab.move_slide_to(0, 2)
    assert [s.id for s in window._engine._slides] == ids[1:3] + ids[:1] + ids[3:]
    assert window._engine._active_slide_index == 2


def test_color_presets_apply_to_ticked_fixtures_and_persist(window: MainWindow, tmp_path: Path) -> None:
    tab = window.slides_tab
    tab._btn_add_static.click()
    tab.apply_preset("#112233")
    colors = tab.current_slides()[-1].fixture_colors
    assert set(colors.values()) == {"#112233"}

    tab._on_fixture_color("fix_1", "#abcdef")
    before = list(window._project.color_presets)
    assert not tab._btn_save_preset.isEnabled()  # nothing ticked yet
    tab._color_checks["fix_1"].setChecked(True)
    assert tab._btn_save_preset.isEnabled()
    tab._btn_save_preset.click()
    window._flush_pending_save()
    saved = load_app_state(tmp_path / "state.json")[0]
    assert saved.color_presets == before + ["#abcdef"]


def test_override_panel_shows_all_channels_in_pages_of_16(window: MainWindow) -> None:
    window.control_bar.btn_override.setChecked(True)
    panel = window.override_panel
    patched = sorted(panel.strips)

    panel.btn_all.click()
    assert sorted(panel.strips) == list(range(1, 17))
    panel.btn_next_page.click()
    assert sorted(panel.strips) == list(range(17, 33))
    assert "017" in panel.lbl_range.text() and "032" in panel.lbl_range.text()

    panel.strips[20]._slider.setSliderPosition(128)  # unpatched channel
    assert window._engine._manual_overrides["20"] == 128
    panel.btn_prev_page.click()
    panel.btn_next_page.click()
    assert panel.strips[20]._slider.value() == 128  # still held after paging away

    panel.spin_page.setValue(32)
    assert max(panel.strips) == 512
    panel.btn_all.click()
    assert sorted(panel.strips) == patched


def test_glass_theme_toggles_persists_and_restores_dark(qapp: QApplication, tmp_path: Path) -> None:
    state = tmp_path / "state.json"
    win = MainWindow(state_path=state)
    assert not win.chk_glass.isChecked()  # dark stays the default
    assert theme.surface("#181818") == QColor("#181818")

    win.chk_glass.setChecked(True)
    assert theme.is_glass() and win.styleSheet() == theme.GLASS_QSS
    assert theme.surface("#181818").alpha() < 255
    assert "rgba" in win.show_view.cards[1].styleSheet()
    win.close()

    again = MainWindow(state_path=state)
    assert again.chk_glass.isChecked() and theme.is_glass()
    again.chk_glass.setChecked(False)
    assert not theme.is_glass() and again.styleSheet() == ""
    assert "#181818" in again.show_view.cards[1].styleSheet()
    again.close()


def test_screens_do_not_scroll_at_laptop_size(window: MainWindow) -> None:
    window.resize(1280, 800)
    area = window.stack.parentWidget()
    while not isinstance(area, QScrollArea):
        area = area.parentWidget()
    for page in range(window.stack.count()):
        window.switch_page(page)
        QApplication.processEvents()
        assert area.verticalScrollBar().maximum() == 0, page


def test_glass_theme_has_no_green_accents(window: MainWindow) -> None:
    def green() -> list[str]:
        sheets = [window.styleSheet()] + [w.styleSheet() for w in window.findChildren(QWidget)]
        return [s for s in sheets if theme.whiten(s) != s]

    assert green()  # the dark theme keeps its green
    window.chk_glass.setChecked(True)
    assert not green()
    assert theme.accent() == QColor("#ffffff")

    # styles applied while the show is running stay white too
    window.video_tab.set_analysis_scope(window._project.look, using_global=True)
    assert not green()

    window.chk_glass.setChecked(False)
    assert green()
    assert theme.accent() == QColor("#1db954")
    assert [
        box.text()
        for box in window.findChildren(QCheckBox)
        if not box.testAttribute(Qt.WidgetAttribute.WA_LayoutUsesWidgetRect)
    ] == []


def test_show_screen_scales_with_the_window(window: MainWindow) -> None:
    view = window.show_view
    window.switch_page(SHOW_PAGE)
    window.show()

    def sizes(width: int, height: int) -> tuple[int, int, int]:
        window.resize(width, height)
        for _ in range(5):
            QApplication.processEvents()
        assert view._scroll.verticalScrollBar().maximum() == 0, (width, height)
        return view.cards[0].width(), view.img_now.width(), view.swatch_monitor.height()

    small, large = sizes(1210, 756), sizes(1680, 1020)
    assert all(big > little for little, big in zip(small, large))
    assert sizes(1210, 756) == small  # and they shrink again
    window.hide()


# ---------------------------------------------------------------------------
# Live-show reliability: USB auto-reconnect and a lighting loop that survives
# ---------------------------------------------------------------------------

def _wait_for(condition, seconds: float = 4.0) -> None:
    end = time.monotonic() + seconds
    while not condition():
        assert time.monotonic() < end, "timed out"
        time.sleep(0.02)


class _FlakyUSB(MockDMXBackend):
    backend_id = "udmx"
    plugged = True

    def connect(self) -> tuple[bool, str]:
        self.connected = self.plugged
        return self.connected, "" if self.plugged else "adapter not found"

    def send_frame(self, dmx_data) -> tuple[bool, str]:
        if not self.plugged:
            self.connected = False
            return False, "adapter pulled out"
        return True, ""


def test_usb_adapter_reconnects_after_being_unplugged(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("lumen_dmx.engine.create_backend", lambda settings: _FlakyUSB())
    monkeypatch.setattr("lumen_dmx.engine.RECONNECT_EVERY_S", 0.1)
    engine = LightingEngine(default_project())
    engine.start()
    try:
        _wait_for(lambda: engine.get_snapshot().backend_connected)
        monkeypatch.setattr(_FlakyUSB, "plugged", False)
        _wait_for(lambda: engine.get_snapshot().reconnecting)
        assert engine.get_snapshot().error_message

        monkeypatch.setattr(_FlakyUSB, "plugged", True)
        _wait_for(lambda: engine.get_snapshot().backend_connected)
        _wait_for(lambda: not engine.get_snapshot().error_message)

        engine.disconnect_output()  # on purpose, so it must stay off
        time.sleep(0.4)
        snap = engine.get_snapshot()
        assert not snap.backend_connected and not snap.reconnecting
    finally:
        engine.stop()


def test_lighting_loop_survives_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("lumen_dmx.engine.ERROR_SHOWN_FOR_S", 0.2)
    engine = LightingEngine(default_project())
    engine.start()

    def fail(*args, **kwargs):
        raise ValueError("bad data")

    try:
        _wait_for(lambda: any(engine.get_snapshot().dmx_frame))
        for target, name in ((engine._mapper, "map_frame"), (engine._analyzer, "analyze_frame"),
                             (engine, "_step_slides_locked")):
            with monkeypatch.context() as patch:
                patch.setattr(target, name, fail)
                _wait_for(lambda: "bad data" in engine._engine_error)
                assert engine._thread.is_alive()
                if name == "map_frame":
                    # holds the last look, and Blackout still works
                    assert any(engine.get_snapshot().dmx_frame)
                    engine.set_blackout(True)
                    _wait_for(lambda: not any(engine.get_snapshot().dmx_frame))
                    engine.set_blackout(False)
            _wait_for(lambda: not engine.get_snapshot().engine_error)
    finally:
        engine.stop()


def test_slide_hotkeys(window: MainWindow) -> None:
    tab = window.slides_tab

    def assign(index: int, key: str) -> None:
        tab._on_card_clicked(index)
        tab._ed_hotkey.setKeySequence(QKeySequence(key))

    def press(key: Qt.Key, mods=Qt.KeyboardModifier.NoModifier) -> int:
        QTest.keyClick(window, key, mods)
        QApplication.processEvents()
        return window._engine._active_slide_index

    window.show()
    window.activateWindow()
    assert QTest.qWaitForWindowActive(window)
    window.switch_page(0)

    assign(2, "C")
    assign(3, "Shift+V")
    window._fire_slide(0)
    window.setFocus()
    assert press(Qt.Key.Key_C) == 2
    assert press(Qt.Key.Key_V, Qt.KeyboardModifier.ShiftModifier) == 3
    assert press(Qt.Key.Key_2) == 1  # unclaimed digits still go by position

    assign(4, "2")  # a claimed digit wins over the position
    window.setFocus()
    press(Qt.Key.Key_1)
    assert press(Qt.Key.Key_2) == 4

    assign(5, "C")  # a key moves rather than firing two slides
    assert [s.hotkey for s in tab.current_slides()][2:6] == ["", "Shift+V", "2", "C"]
    assign(5, "Space")  # used by the app
    assert tab.current_slides()[5].hotkey == "C"

    assert tab.current_slides()[5].clone().hotkey == ""
    tab.move_slide_to(5, 0)  # the key follows its slide
    window.setFocus()
    assert press(Qt.Key.Key_C) == 0

    saved = ProjectConfig.from_dict(window._collect_project().to_dict())
    assert saved.slides[0].hotkey == "C"
    window.hide()
