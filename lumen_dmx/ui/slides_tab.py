"""ProPresenter-style editable & sequentiable slide deck tab driving live DMX lighting."""

from __future__ import annotations

from pathlib import Path

import numpy as np
from PySide6.QtCore import QEvent, QEvent, QMimeData, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QDrag, QImage, QKeyEvent, QMouseEvent, QPixmap, QKeySequence
from PySide6.QtWidgets import (
    QCheckBox,
    QColorDialog,
    QComboBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QGridLayout,
    QApplication,
    QHBoxLayout,
    QKeySequenceEdit,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSlider,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from ..engine import EngineSnapshot
from ..models import DEFAULT_COLOR_PRESETS, Fixture, LookSettings, make_id
from ..slides import (
    SLIDE_GROUP_NAMES,
    SLIDE_GROUPS,
    SLIDE_KINDS,
    Slide,
    render_slide_thumbnail,
)
from .theme import is_glass, rounded, set_style
from .widgets import FixtureSwatchMonitor


class _ColorButton(QPushButton):
    """Clickable hex color swatch button opening QColorDialog."""

    colorChanged = Signal(str)

    def __init__(self, hex_color: str = "#0ea5e9", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._hex = hex_color
        self.setFixedHeight(26)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.clicked.connect(self._pick)
        self._apply_style()

    def color_hex(self) -> str:
        return self._hex

    def set_color_hex(self, hex_color: str) -> None:
        self._hex = hex_color
        self._apply_style()

    def _apply_style(self) -> None:
        qc = QColor(self._hex)
        if not qc.isValid():
            qc = QColor("#0ea5e9")
        luma = 0.2126 * qc.redF() + 0.7152 * qc.greenF() + 0.0722 * qc.blueF()
        fg = "#0f172a" if luma > 0.56 else "#f8fafc"
        self.setText(qc.name().upper())
        self.setStyleSheet(
            f"QPushButton {{ background-color: {qc.name()}; color: {fg}; "
            f"border: 1px solid #475569; border-radius: 4px; font-family: 'JetBrains Mono', monospace; "
            f"font-weight: 700; font-size: 13px; }}"
        )

    def _pick(self) -> None:
        chosen = QColorDialog.getColor(QColor(self._hex), self, "Choose Slide Color")
        if chosen.isValid():
            self._hex = chosen.name()
            self._apply_style()
            self.colorChanged.emit(self._hex)


# Keys the app already uses, so a slide can't take them.
RESERVED_KEYS = frozenset({
    "Space", "Left", "Right", "Up", "Down", "Return", "Enter", "Tab", "Backtab", "Esc",
    "Backspace", "Del", "M", "Ctrl+B", "Ctrl+Z", "Ctrl+Shift+Z", "Ctrl+Y",
})


def _key_name(hotkey: str) -> str:
    """The hotkey as this computer writes it (Ctrl shows as the Command sign on macOS)."""
    return QKeySequence(hotkey).toString(QKeySequence.SequenceFormat.NativeText)


class _SlideCard(QFrame):
    """ProPresenter-style slide tile with color-coded group header, thumbnail, and live badge."""

    clicked = Signal(int)
    moved = Signal(int, int)  # (from_index, to_index)

    def __init__(
        self,
        index: int,
        slide: Slide,
        is_live: bool,
        is_selected: bool,
        parent: QWidget | None = None,
        draggable: bool = True,
    ) -> None:
        super().__init__(parent)
        self._index = index
        self._draggable = draggable
        self._press_pos = None
        self.setAcceptDrops(draggable)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setMinimumWidth(168)
        self.setMaximumWidth(260)

        group_hex = SLIDE_GROUPS.get(slide.group, "#64748b")
        if is_live:
            border = "2px solid #1db954"
            bg = "#18261d"
        elif is_selected:
            border = "2px solid #ffffff"
            bg = "#242424"
        else:
            border = "1px solid #282828"
            bg = "#181818"

        radius = 8
        if is_glass():
            radius = 22
            top = 62 if (is_live or is_selected) else 41
            bg = (f"qlineargradient(x1:0, y1:0, x2:0.4, y2:1, stop:0 rgba(255,255,255,{top}), "
                  "stop:1 rgba(255,255,255,13))")
            if is_live:
                border = "2px solid #ffffff"
            elif not is_selected:
                border = "1px solid rgba(255,255,255,56)"

        self.setObjectName("SlideCard")
        self.setStyleSheet(
            f"QFrame#SlideCard {{ background-color: {bg}; border: {border}; border-radius: {radius}px; }}"
        )

        lay = QVBoxLayout(self)
        if is_glass():
            self._build_glass_card(lay, index, slide, group_hex, is_live, draggable)
            return
        lay.setContentsMargins(0, 0, 0, 7)
        lay.setSpacing(5)

        # Group header strip
        hdr = QFrame()
        hdr.setFixedHeight(20)
        hdr.setStyleSheet(
            f"background-color: {group_hex}; border-top-left-radius: {radius - 2}px; "
            f"border-top-right-radius: {radius - 2}px;"
        )
        hl = QHBoxLayout(hdr)
        hl.setContentsMargins(8, 0, 6, 0)
        lbl_grp = QLabel(f"{index + 1} · {slide.group.upper()}")
        lbl_grp.setStyleSheet("background: transparent; color: #000000; font-size: 11px; font-weight: 800;")
        hl.addWidget(lbl_grp)
        if slide.hotkey:
            key_chip = QLabel(_key_name(slide.hotkey))
            key_chip.setObjectName("HotkeyChip")
            key_chip.setStyleSheet(
                "background: #ffffff; color: #000000; border-radius: 3px; padding: 0px 5px; "
                "font-size: 11px; font-weight: 800;"
            )
            hl.addWidget(key_chip)
        hl.addStretch(1)
        if not slide.use_global_zones:
            cz_chip = QLabel("CUSTOM ZONES")
            cz_chip.setStyleSheet(
                "background: rgba(0,0,0,0.65); color: #fde68a; border-radius: 3px; padding: 0px 4px; "
                "font-size: 10px; font-weight: 800;"
            )
            hl.addWidget(cz_chip)
        if not slide.use_global_analysis:
            ca_chip = QLabel("CUSTOM LOOK")
            ca_chip.setStyleSheet(
                "background: rgba(0,0,0,0.65); color: #67e8f9; border-radius: 3px; padding: 0px 4px; "
                "font-size: 10px; font-weight: 800;"
            )
            hl.addWidget(ca_chip)
        if is_live:
            live_chip = QLabel("LIVE")
            set_style(live_chip, 
                "background: #000000; color: #1ed760; border-radius: 3px; padding: 0px 5px; "
                "font-size: 10px; font-weight: 800;"
            )
            hl.addWidget(live_chip)
        lay.addWidget(hdr)

        # Thumbnail image
        thumb_rgb = render_slide_thumbnail(slide, width=384, height=216)
        h, w, ch = thumb_rgb.shape
        qimg = QImage(thumb_rgb.data, w, h, ch * w, QImage.Format.Format_RGB888).copy()
        lbl_img = QLabel()
        lbl_img.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lbl_img.setPixmap(QPixmap.fromImage(qimg))
        lbl_img.setScaledContents(True)
        lbl_img.setFixedHeight(96)
        self.image = lbl_img
        lbl_img.setStyleSheet("margin: 0 6px; border-radius: 4px; background: transparent;")
        lay.addWidget(lbl_img)

        # Footer: title + hold time
        foot = QHBoxLayout()
        foot.setContentsMargins(8, 0, 8, 0)
        title_lbl = QLabel(slide.title)
        title_lbl.setStyleSheet("background: transparent; color: #ffffff; font-weight: 600; font-size: 13px;")
        dur_text = f"{slide.duration_s:.1f}s" if slide.duration_s > 0.05 else "HOLD"
        dur_lbl = QLabel(dur_text)
        dur_lbl.setStyleSheet(
            "background: #282828; color: #b3b3b3; border-radius: 4px; padding: 1px 5px; "
            "font-family: 'JetBrains Mono', monospace; font-size: 11px;"
        )
        foot.addWidget(title_lbl, stretch=1)
        foot.addWidget(dur_lbl)
        lay.addLayout(foot)

    def set_card_width(self, width: int) -> None:
        """Scale the card and its picture together."""
        self.setFixedWidth(width)
        self.image.setFixedHeight(round((width - 16) * 0.54))

    def _build_glass_card(self, lay, index, slide, group_hex, is_live, draggable) -> None:
        lay.setContentsMargins(8, 8, 8, 8)
        lay.setSpacing(8)

        thumb_rgb = render_slide_thumbnail(slide, width=420, height=224)  # sharp when enlarged
        h, w, ch = thumb_rgb.shape
        qimg = QImage(thumb_rgb.data, w, h, ch * w, QImage.Format.Format_RGB888).copy()
        image = QLabel()
        image.setPixmap(rounded(QPixmap.fromImage(qimg), 30))
        image.setScaledContents(True)
        image.setFixedHeight(104)
        self.image = image
        lay.addWidget(image)

        foot = QHBoxLayout()
        foot.setContentsMargins(6, 0, 4, 0)
        foot.setSpacing(8)
        dot = QLabel()
        dot.setFixedSize(8, 8)
        dot.setStyleSheet(f"background: {group_hex}; border-radius: 4px;")
        dot.setToolTip(slide.group)
        title = QLabel(f"{index + 1}. {slide.title}")
        title.setMinimumWidth(20)
        title.setToolTip(slide.title)
        title.setStyleSheet("font-weight: 600; font-size: 13px;")
        foot.addWidget(dot)
        foot.addWidget(title, stretch=1)
        def chip(text: str, color: str, background: str) -> QLabel:
            label = QLabel(text)
            label.setFixedHeight(18)
            label.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
            label.setStyleSheet(
                f"color: {color}; background: {background}; border-radius: 9px; padding: 0 7px; "
                "font-size: 11px; font-weight: 700;"
            )
            return label

        if slide.hotkey:
            key_chip = chip(_key_name(slide.hotkey), "#ffffff", "rgba(255,255,255,45)")
            key_chip.setObjectName("HotkeyChip")
            foot.addWidget(key_chip)
        if draggable:  # Design cards; the Show screen leaves editing details off
            # Custom-setting tags sit on the picture, so the title row has room.
            tags = QHBoxLayout(image)
            tags.setContentsMargins(6, 6, 6, 6)
            tags.setSpacing(4)
            tags.addStretch(1)
            if not slide.use_global_zones:
                tags.addWidget(chip("ZONES", "#fde68a", "rgba(0,0,0,190)"), alignment=Qt.AlignmentFlag.AlignTop)
            if not slide.use_global_analysis:
                tags.addWidget(chip("LOOK", "#67e8f9", "rgba(0,0,0,190)"), alignment=Qt.AlignmentFlag.AlignTop)
            duration = f"{slide.duration_s:.1f}s" if slide.duration_s > 0.05 else "HOLD"
            foot.addWidget(chip(duration, "#d8d8e8", "rgba(0,0,0,70)"))
        elif is_live:  # Design cards mark the live slide with the ring only
            foot.addWidget(chip("LIVE", "#0b0b16", "#ffffff"))
        lay.addLayout(foot)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._press_pos = event.position().toPoint()
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        # Fire on release, so that starting a drag doesn't send the slide live.
        if event.button() == Qt.MouseButton.LeftButton and self._press_pos is not None:
            self._press_pos = None
            self.clicked.emit(self._index)
        super().mouseReleaseEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if not self._draggable or self._press_pos is None:
            return
        if (event.position().toPoint() - self._press_pos).manhattanLength() < QApplication.startDragDistance():
            return
        self._press_pos = None
        data = QMimeData()
        data.setData("application/x-lumen-slide", str(self._index).encode())
        drag = QDrag(self)
        drag.setMimeData(data)
        drag.setPixmap(self.grab().scaledToWidth(140))
        drag.exec(Qt.DropAction.MoveAction)

    def dragEnterEvent(self, event) -> None:
        if event.mimeData().hasFormat("application/x-lumen-slide"):
            event.acceptProposedAction()

    def dropEvent(self, event) -> None:
        source = int(bytes(event.mimeData().data("application/x-lumen-slide")).decode())
        event.acceptProposedAction()
        # Deferred: the drag is still running on a card this move will delete.
        QTimer.singleShot(0, lambda s=source, t=self._index, sig=self.moved: sig.emit(s, t))


class _SectionHeader(QToolButton):
    """Full-width disclosure button that keeps Space/Enter for itself while focused."""

    _KEYS = (Qt.Key.Key_Space, Qt.Key.Key_Return, Qt.Key.Key_Enter)

    def event(self, event: QEvent) -> bool:
        # Stop the window-wide Space (play/pause) shortcut from stealing the key.
        if event.type() == QEvent.Type.ShortcutOverride and event.key() in self._KEYS:
            event.accept()
            return True
        return super().event(event)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.click()
            return
        super().keyPressEvent(event)


class _CollapsibleSection(QFrame):
    """Card with a clickable header that shows or hides its body."""

    def __init__(self, title: str, expanded: bool = False, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("Section")
        set_style(self, 
            "QToolButton#SectionHeader { background: transparent; color: #ffffff; border: 1px solid transparent; "
            "border-radius: 7px; padding: 9px 8px; font-size: 13px; font-weight: 700; }"
            "QToolButton#SectionHeader:hover { background: #222222; }"
            "QToolButton#SectionHeader:focus { border-color: #1db954; }"
        )
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)

        self.header = _SectionHeader()
        self.header.setObjectName("SectionHeader")
        self.header.setText(title.replace("&", "&&"))
        self.header.setAccessibleName(f"{title} section")
        self.header.setCheckable(True)
        self.header.setCursor(Qt.CursorShape.PointingHandCursor)
        self.header.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.header.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.header.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        lay.addWidget(self.header)

        self.body = QWidget()
        self.body_layout = QVBoxLayout(self.body)
        self.body_layout.setContentsMargins(12, 4, 12, 12)
        self.body_layout.setSpacing(8)
        lay.addWidget(self.body)

        self.header.toggled.connect(self._apply_state)
        self.header.setChecked(expanded)
        self._apply_state(expanded)

    def is_expanded(self) -> bool:
        return self.header.isChecked()

    def set_expanded(self, expanded: bool) -> None:
        self.header.setChecked(expanded)

    def _apply_state(self, expanded: bool) -> None:
        self.header.setArrowType(Qt.ArrowType.DownArrow if expanded else Qt.ArrowType.RightArrow)
        self.body.setVisible(expanded)


class SlidesTab(QWidget):
    """ProPresenter-style slide deck, sequencer controls, live output preview, and slide editor."""

    slidesChanged = Signal(list)  # list[Slide]
    slideTriggered = Signal(int)  # Jump live output to slide index
    hotkeyNotice = Signal(str)  # For the status bar
    prevRequested = Signal()
    nextRequested = Signal()
    playToggled = Signal()
    autoAdvanceChanged = Signal(bool)
    loopChanged = Signal(bool)
    useSlidesModeRequested = Signal()
    editSlideZonesRequested = Signal(int)  # Jump to Analyzer & Zones for slide index
    editSlideAnalysisRequested = Signal(int)  # Jump to Analyzer & Zones (Analysis Mode) for slide index
    slideOrderChanged = Signal(int)  # new index of the live slide after a drag
    presetsChanged = Signal(list)  # list[str] of '#RRGGBB'

    def __init__(
        self,
        slides: list[Slide],
        auto_advance: bool = False,
        sequence_loop: bool = True,
        parent: QWidget | None = None,
        fixtures: list[Fixture] | None = None,
        color_presets: list[str] | None = None,
    ) -> None:
        super().__init__(parent)
        self._fixtures: list[Fixture] = list(fixtures or [])
        self._color_buttons: dict[str, _ColorButton] = {}
        self._color_checks: dict[str, QCheckBox] = {}
        self._presets: list[str] = list(color_presets or DEFAULT_COLOR_PRESETS)
        self._slides: list[Slide] = [s.copy() for s in slides]
        self._selected_idx: int = 0 if self._slides else -1
        self._live_idx: int = 0
        self._cards: list[_SlideCard] = []
        self._loading_editor = False
        self._last_thumb_refresh_key = None

        root = QHBoxLayout(self)
        root.setContentsMargins(10, 10, 10, 10)
        root.setSpacing(10)

        # ---- Left Main Area: Sequence Toolbar + Slide Grid + Live Preview Strip ----
        left = QVBoxLayout()
        left.setSpacing(8)

        # Sequence control bar
        bar = QHBoxLayout()
        bar.setSpacing(5)

        self._chk_auto = QCheckBox("Auto-Advance")
        self._chk_auto.setChecked(auto_advance)
        self._chk_auto.toggled.connect(self.autoAdvanceChanged.emit)

        self._chk_loop = QCheckBox("Loop")
        self._chk_loop.setChecked(sequence_loop)
        self._chk_loop.toggled.connect(self.loopChanged.emit)

        self._btn_add = QPushButton("+ Slide")
        self._btn_add.setStyleSheet("padding: 5px 10px;")
        self._btn_add.clicked.connect(self._add_slide)
        self._btn_add_static = QPushButton("+ Static Slide")
        self._btn_add_static.setStyleSheet("padding: 5px 10px;")
        self._btn_add_static.setToolTip("Add a slide that holds each fixture at a color you choose")
        self._btn_add_static.clicked.connect(self._add_static_slide)
        self._btn_dup = QPushButton("Duplicate")
        self._btn_dup.setStyleSheet("padding: 5px 10px;")
        self._btn_dup.clicked.connect(self._duplicate_slide)
        self._btn_del = QPushButton("Delete")
        self._btn_del.setToolTip("Delete the selected slide (Undo brings it back)")
        self._btn_del.setStyleSheet("padding: 5px 10px; color: #f87171;")
        self._btn_del.clicked.connect(self._delete_slide)
        self._btn_left = QPushButton("←")
        self._btn_left.setToolTip("Move selected slide earlier in sequence")
        self._btn_left.setFixedWidth(32)
        self._btn_left.setStyleSheet("padding: 5px 0px;")
        self._btn_left.clicked.connect(lambda: self._move_slide(-1))
        self._btn_right = QPushButton("→")
        self._btn_right.setToolTip("Move selected slide later in sequence")
        self._btn_right.setFixedWidth(32)
        self._btn_right.setStyleSheet("padding: 5px 0px;")
        self._btn_right.clicked.connect(lambda: self._move_slide(1))

        bar.addWidget(self._chk_auto)
        bar.addSpacing(10)
        bar.addWidget(self._chk_loop)
        bar.addStretch(1)
        bar.addWidget(self._btn_add)
        bar.addWidget(self._btn_add_static)
        bar.addWidget(self._btn_dup)
        bar.addWidget(self._btn_left)
        bar.addWidget(self._btn_right)
        bar.addSpacing(32)
        bar.addWidget(self._btn_del)
        left.addLayout(bar)

        # Slide Deck banner (only visible when user switched to standalone video file mode)
        self._mode_banner = QFrame()
        self._mode_banner.setObjectName("WarnBanner")
        mb = QHBoxLayout(self._mode_banner)
        mb.setContentsMargins(10, 5, 10, 5)
        mb.addWidget(QLabel("Standalone Video File is currently driving DMX output."))
        mb.addStretch(1)
        btn_back_slides = QPushButton("Switch Live Output to Slides")
        btn_back_slides.clicked.connect(self.useSlidesModeRequested.emit)
        mb.addWidget(btn_back_slides)
        self._mode_banner.setVisible(False)
        left.addWidget(self._mode_banner)

        # Scrollable ProPresenter Slide Grid
        self._grid_scroll = QScrollArea()
        self._grid_scroll.setWidgetResizable(True)
        self._grid_scroll.setObjectName("SlideGrid")
        self._grid_container = QWidget()
        self._grid_container.setObjectName("SlideGridBody")
        self._grid_scroll.viewport().installEventFilter(self)
        self._grid = QGridLayout(self._grid_container)
        self._grid.setContentsMargins(12, 12, 12, 12)
        self._grid.setSpacing(12)
        self._grid.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        self._grid_scroll.setWidget(self._grid_container)
        left.addWidget(self._grid_scroll, stretch=1)

        # Sequence progress row
        prog_row = QHBoxLayout()
        prog_row.setSpacing(8)
        self._seq_lbl = QLabel("Slide 1 / 6")
        set_style(self._seq_lbl, 
            "font-family: 'JetBrains Mono', monospace; color: #1ed760; font-weight: 700;"
        )
        self._seq_prog = QProgressBar()
        self._seq_prog.setRange(0, 100)
        self._seq_prog.setFixedHeight(6)
        self._seq_time_lbl = QLabel("0.0s / 5.0s")
        self._seq_time_lbl.setMinimumWidth(112)
        self._seq_time_lbl.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self._seq_time_lbl.setStyleSheet("font-family: 'JetBrains Mono', monospace; color: #b3b3b3;")
        prog_row.addWidget(self._seq_lbl)
        prog_row.addWidget(self._seq_prog, stretch=1)
        prog_row.addWidget(self._seq_time_lbl)
        left.addLayout(prog_row)

        # Compact Live Output Preview + Fixture Swatch Monitor
        bot_row = QHBoxLayout()
        bot_row.setSpacing(10)

        prev_box = QVBoxLayout()
        prev_lbl = QLabel("LIVE SLIDE OUTPUT")
        prev_lbl.setStyleSheet("font-size: 12px; font-weight: 700; color: #a0a0ae; letter-spacing: 0.9px;")
        self._live_preview = QLabel("Awaiting slide...")
        self._live_preview.setFixedSize(224, 126)
        self._live_preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._live_preview.setObjectName("PreviewFrame")
        prev_box.addWidget(prev_lbl)
        prev_box.addWidget(self._live_preview)
        bot_row.addLayout(prev_box)

        sw_box = QVBoxLayout()
        sw_lbl = QLabel("LIVE DMX FIXTURE MONITOR")
        sw_lbl.setStyleSheet("font-size: 12px; font-weight: 700; color: #a0a0ae; letter-spacing: 0.9px;")
        self.swatch_monitor = FixtureSwatchMonitor()
        self.swatch_monitor.setFixedHeight(126)
        sw_box.addWidget(sw_lbl)
        sw_box.addWidget(self.swatch_monitor)
        bot_row.addLayout(sw_box, stretch=1)

        left.addLayout(bot_row)
        root.addLayout(left, stretch=3)

        # ---- Right Dock: Collapsible Slide Editor Sections ----
        right_col = QVBoxLayout()
        right_col.setContentsMargins(0, 0, 0, 0)
        right_col.setSpacing(8)

        ed_hdr = QLabel("SLIDE EDITOR")
        ed_hdr.setStyleSheet("font-size: 12px; font-weight: 700; color: #a0a0ae; letter-spacing: 0.9px; background: transparent;")
        right_col.addWidget(ed_hdr)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFixedWidth(348)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._ed_scroll = scroll

        editor = QWidget()
        ed_lay = QVBoxLayout(editor)
        ed_lay.setContentsMargins(0, 0, 2, 0)
        ed_lay.setSpacing(6)
        self._ed_sections: dict[str, _CollapsibleSection] = {}
        for key, title in (
            ("cue", "Slide Cue Editor"),
            ("routing", "Zones & Analysis"),
            ("colors", "Colors & Motion"),
            ("text", "Slide Text Overlay"),
            ("timing", "Transition & Timing"),
        ):
            section = _CollapsibleSection(title, expanded=(key == "cue"))
            section.header.toggled.connect(
                lambda on, sec=section: self._reveal_section(sec) if on else None
            )
            self._ed_sections[key] = section
            ed_lay.addWidget(section)

        # Shown instead of zones/colors when the selected slide is static.
        self._fixture_section = _CollapsibleSection("Fixture Colors", expanded=True)
        ed_lay.insertWidget(1, self._fixture_section)
        ed_lay.addStretch(1)

        # Section: Slide Cue Editor
        form = QFormLayout()
        form.setSpacing(7)

        self._ed_title = QLineEdit()
        self._ed_title.textChanged.connect(self._on_editor_changed)

        self._ed_group = QComboBox()
        self._ed_group.addItems(SLIDE_GROUP_NAMES)
        self._ed_group.currentIndexChanged.connect(self._on_editor_changed)

        self._ed_kind = QComboBox()
        for key, label in SLIDE_KINDS:
            self._ed_kind.addItem(label, key)
        self._ed_kind.currentIndexChanged.connect(self._on_kind_changed)

        self._media_row = QWidget()
        mr = QHBoxLayout(self._media_row)
        mr.setContentsMargins(0, 0, 0, 0)
        mr.setSpacing(4)
        self._ed_media_lbl = QLineEdit()
        self._ed_media_lbl.setPlaceholderText("None")
        self._ed_media_lbl.setReadOnly(True)
        btn_pick_media = QPushButton("Browse")
        btn_pick_media.setStyleSheet("padding: 5px 10px;")
        btn_pick_media.clicked.connect(self._pick_slide_media)
        mr.addWidget(self._ed_media_lbl, stretch=1)
        mr.addWidget(btn_pick_media)

        self._ed_hotkey = QKeySequenceEdit()
        self._ed_hotkey.setMaximumSequenceLength(1)
        self._ed_hotkey.setClearButtonEnabled(True)
        self._ed_hotkey.setToolTip("Click here, then press the key that should put this slide live")
        self._ed_hotkey.keySequenceChanged.connect(self._on_hotkey_edited)

        form.addRow("Title:", self._ed_title)
        form.addRow("Cue Group:", self._ed_group)
        form.addRow("Visual Style:", self._ed_kind)
        form.addRow("Media File:", self._media_row)
        form.addRow("Hotkey:", self._ed_hotkey)
        cue_lay = self._ed_sections["cue"].body_layout
        cue_lay.addLayout(form)
        tip = QLabel("Tip: Click any slide to fire it live with a smooth crossfade. Use ← / → arrow keys during shows.")
        tip.setWordWrap(True)
        tip.setStyleSheet("color: #a0a0ae; font-size: 12px; background: transparent;")
        cue_lay.addWidget(tip)

        # Section: Zones & Per-Slide Analysis Routing
        routing_lay = self._ed_sections["routing"].body_layout
        sub_qss = "color: #b3b3b3; font-size: 13px; font-weight: 700; background: transparent;"
        zone_hdr = QLabel("Sampling Zones")
        zone_hdr.setStyleSheet(sub_qss)
        routing_lay.addWidget(zone_hdr)
        z_pills = QHBoxLayout()
        z_pills.setSpacing(6)
        self._btn_z_global = QPushButton("Global Zones")
        self._btn_z_global.setObjectName("PillBtn")
        self._btn_z_global.setCheckable(True)
        self._btn_z_global.setToolTip("Use the shared global zone layout across this slide.")
        self._btn_z_global.clicked.connect(lambda: self._on_slide_zone_mode_clicked(True))

        self._btn_z_custom = QPushButton("Custom for Slide")
        self._btn_z_custom.setObjectName("PillBtn")
        self._btn_z_custom.setCheckable(True)
        self._btn_z_custom.setToolTip("Define custom zone positions/shapes exclusively for this slide.")
        self._btn_z_custom.clicked.connect(lambda: self._on_slide_zone_mode_clicked(False))

        z_pills.addWidget(self._btn_z_global, stretch=1)
        z_pills.addWidget(self._btn_z_custom, stretch=1)
        routing_lay.addLayout(z_pills)

        self._z_summary_lbl = QLabel("Using shared Global Zones")
        self._z_summary_lbl.setStyleSheet("color: #b3b3b3; font-size: 13px; background: transparent;")
        self._z_summary_lbl.setWordWrap(True)
        routing_lay.addWidget(self._z_summary_lbl)

        self._btn_edit_zones = QPushButton("Edit Zones on Canvas →")
        self._btn_edit_zones.clicked.connect(self._on_edit_zones_clicked)
        routing_lay.addWidget(self._btn_edit_zones)

        routing_lay.addSpacing(6)
        an_hdr = QLabel("Analysis Settings")
        an_hdr.setStyleSheet(sub_qss)
        routing_lay.addWidget(an_hdr)
        a_pills = QHBoxLayout()
        a_pills.setSpacing(6)
        self._btn_a_global = QPushButton("Global Analysis")
        self._btn_a_global.setObjectName("PillBtn")
        self._btn_a_global.setCheckable(True)
        self._btn_a_global.setToolTip("Use the shared global analysis settings for this slide.")
        self._btn_a_global.clicked.connect(lambda: self._on_slide_analysis_mode_clicked(True))

        self._btn_a_custom = QPushButton("Custom for Slide")
        self._btn_a_custom.setObjectName("PillBtn")
        self._btn_a_custom.setCheckable(True)
        self._btn_a_custom.setToolTip("Store custom analysis mode, energy, and color settings exclusively for this slide.")
        self._btn_a_custom.clicked.connect(lambda: self._on_slide_analysis_mode_clicked(False))

        a_pills.addWidget(self._btn_a_global, stretch=1)
        a_pills.addWidget(self._btn_a_custom, stretch=1)
        routing_lay.addLayout(a_pills)

        self._a_summary_lbl = QLabel("Using shared Global Analysis")
        self._a_summary_lbl.setStyleSheet("color: #b3b3b3; font-size: 13px; background: transparent;")
        self._a_summary_lbl.setWordWrap(True)
        routing_lay.addWidget(self._a_summary_lbl)

        self._btn_edit_analysis = QPushButton("Edit Analysis Settings →")
        self._btn_edit_analysis.clicked.connect(self._on_edit_analysis_clicked)
        routing_lay.addWidget(self._btn_edit_analysis)

        # Section: Colors & Motion
        lf = QFormLayout()
        lf.setSpacing(7)
        self._ed_color_a = _ColorButton("#0ea5e9")
        self._ed_color_a.colorChanged.connect(self._on_editor_changed)
        self._ed_color_b = _ColorButton("#9333ea")
        self._ed_color_b.colorChanged.connect(self._on_editor_changed)

        ang_box = QHBoxLayout()
        self._ed_angle = QSlider(Qt.Orientation.Horizontal)
        self._ed_angle.setRange(0, 360)
        self._ed_angle.valueChanged.connect(self._on_editor_changed)
        self._ed_angle_lbl = QLabel("25°")
        self._ed_angle_lbl.setFixedWidth(34)
        ang_box.addWidget(self._ed_angle, stretch=1)
        ang_box.addWidget(self._ed_angle_lbl)

        spd_box = QHBoxLayout()
        self._ed_speed = QSlider(Qt.Orientation.Horizontal)
        self._ed_speed.setRange(0, 30)  # 0.0 .. 3.0x
        self._ed_speed.valueChanged.connect(self._on_editor_changed)
        self._ed_speed_lbl = QLabel("1.0x")
        self._ed_speed_lbl.setFixedWidth(34)
        spd_box.addWidget(self._ed_speed, stretch=1)
        spd_box.addWidget(self._ed_speed_lbl)

        lf.addRow("Color A:", self._ed_color_a)
        lf.addRow("Color B:", self._ed_color_b)
        lf.addRow("Gradient Angle:", ang_box)
        lf.addRow("Motion Speed:", spd_box)
        self._ed_sections["colors"].body_layout.addLayout(lf)

        # Section: Slide Text Overlay
        self._ed_show_text = QCheckBox("Show text on slide")
        self._ed_show_text.toggled.connect(self._on_editor_changed)
        self._ed_text = QPlainTextEdit()
        self._ed_text.setPlaceholderText("Optional cue text or lyric line...")
        self._ed_text.setFixedHeight(64)
        self._ed_text.textChanged.connect(self._on_editor_changed)
        tc_row = QHBoxLayout()
        tc_row.addWidget(QLabel("Text Color:"))
        self._ed_text_color = _ColorButton("#ffffff")
        self._ed_text_color.colorChanged.connect(self._on_editor_changed)
        tc_row.addWidget(self._ed_text_color, stretch=1)
        text_lay = self._ed_sections["text"].body_layout
        text_lay.addWidget(self._ed_show_text)
        text_lay.addWidget(self._ed_text)
        text_lay.addLayout(tc_row)

        # Section: Transition & Timing
        tf = QFormLayout()
        tf.setSpacing(7)
        self._ed_trans = QDoubleSpinBox()
        self._ed_trans.setRange(0.0, 5000.0)
        self._ed_trans.setSingleStep(50.0)
        self._ed_trans.setSuffix(" ms")
        self._ed_trans.valueChanged.connect(self._on_editor_changed)

        self._ed_dur = QDoubleSpinBox()
        self._ed_dur.setRange(0.0, 300.0)
        self._ed_dur.setSingleStep(0.5)
        self._ed_dur.setSuffix(" s")
        self._ed_dur.setSpecialValueText("Manual Hold")
        self._ed_dur.valueChanged.connect(self._on_editor_changed)

        tf.addRow("Crossfade:", self._ed_trans)
        tf.addRow("Auto-Advance:", self._ed_dur)
        self._ed_sections["timing"].body_layout.addLayout(tf)

        scroll.setWidget(editor)
        right_col.addWidget(scroll, stretch=1)
        root.addLayout(right_col)

        self._build_fixture_rows()
        self._rebuild_grid()
        self._load_editor_from_selected()

    def _reveal_section(self, section: _CollapsibleSection) -> None:
        """Scroll a newly opened section into view once the layout has settled."""
        QTimer.singleShot(50, lambda: self._ed_scroll.ensureWidgetVisible(section, 0, 0))

    # ------------------------------------------------------------------
    # Grid & Card Management
    # ------------------------------------------------------------------

    def _rebuild_grid(self) -> None:
        while self._grid.count():
            item = self._grid.takeAt(0)
            w = item.widget()
            if w is not None:
                w.hide()  # or a pending show makes it a stray window
                w.setParent(None)
                w.deleteLater()
        self._cards.clear()

        cols, width = self._grid_shape()
        for idx in range(len(self._slides)):
            card = self._make_card(idx)
            card.set_card_width(width)
            self._cards.append(card)
            self._grid.addWidget(card, idx // cols, idx % cols)

    def _grid_shape(self) -> tuple[int, int]:
        """Columns and card width that fill the grid at its present size."""
        room = self._grid_scroll.viewport().width() - 24
        spacing = max(0, self._grid.horizontalSpacing())
        cols = max(3, room // 290)
        width = (room - spacing * (cols - 1)) // cols
        return cols, max(168, min(360, width))

    def eventFilter(self, watched, event) -> bool:
        if watched is self._grid_scroll.viewport() and event.type() == QEvent.Type.Resize and self._cards:
            cols, width = self._grid_shape()
            for idx, card in enumerate(self._cards):
                card.set_card_width(width)
                self._grid.addWidget(card, idx // cols, idx % cols)
        return super().eventFilter(watched, event)

    def _make_card(self, index: int) -> _SlideCard:
        card = _SlideCard(
            index=index,
            slide=self._slides[index],
            is_live=(index == self._live_idx),
            is_selected=(index == self._selected_idx),
        )
        card.clicked.connect(self._on_card_clicked)
        card.moved.connect(self.move_slide_to)
        return card

    def _refresh_card(self, index: int) -> None:
        """Redraw one card after an edit, leaving the rest of the grid alone."""
        if not (0 <= index < len(self._cards)):
            return
        old = self._cards[index]
        row, col, _, _ = self._grid.getItemPosition(self._grid.indexOf(old))
        self._grid.removeWidget(old)
        old.hide()  # or a pending show makes it a stray window
        old.setParent(None)
        old.deleteLater()
        self._cards[index] = self._make_card(index)
        self._cards[index].set_card_width(self._grid_shape()[1])
        self._grid.addWidget(self._cards[index], row, col)

    def _on_card_clicked(self, index: int) -> None:
        self._selected_idx = index
        self._live_idx = index
        self._load_editor_from_selected()
        self._rebuild_grid()
        self.slideTriggered.emit(index)

    # ------------------------------------------------------------------
    # Editor Sync
    # ------------------------------------------------------------------

    def _load_editor_from_selected(self) -> None:
        if not (0 <= self._selected_idx < len(self._slides)):
            return
        s = self._slides[self._selected_idx]
        self._loading_editor = True
        try:
            self._ed_title.setText(s.title)
            self._ed_hotkey.setKeySequence(QKeySequence(s.hotkey))
            gidx = self._ed_group.findText(s.group)
            self._ed_group.setCurrentIndex(max(0, gidx))
            kidx = self._ed_kind.findData(s.kind)
            self._ed_kind.setCurrentIndex(max(0, kidx))
            self._ed_media_lbl.setText(Path(s.media_path).name if s.media_path else "")
            self._media_row.setEnabled(s.kind in ("image", "video"))
            self._ed_color_a.set_color_hex(s.color_a)
            self._ed_color_b.set_color_hex(s.color_b)
            self._ed_angle.setValue(int(round(s.angle_deg)) % 361)
            self._ed_angle_lbl.setText(f"{int(round(s.angle_deg))}°")
            self._ed_speed.setValue(int(round(max(0.0, min(3.0, s.motion_speed)) * 10)))
            self._ed_speed_lbl.setText(f"{s.motion_speed:.1f}x")
            self._ed_show_text.setChecked(s.show_text)
            self._ed_text.setPlainText(s.text)
            self._ed_text_color.set_color_hex(s.text_color)
            self._ed_trans.setValue(s.transition_ms)
            self._ed_dur.setValue(s.duration_s)
            self._sync_zone_ui(s)
            self._sync_analysis_ui(s)
            self._sync_static_ui(s)
        finally:
            self._loading_editor = False

    def _on_hotkey_edited(self, sequence: QKeySequence) -> None:
        if self._loading_editor or not (0 <= self._selected_idx < len(self._slides)):
            return
        slide = self._slides[self._selected_idx]
        key = sequence.toString(QKeySequence.SequenceFormat.PortableText)
        if key == slide.hotkey:
            return
        if key in RESERVED_KEYS:
            self.hotkeyNotice.emit(f"{_key_name(key)} is already used by the app. Pick another key.")
            self._loading_editor = True
            self._ed_hotkey.setKeySequence(QKeySequence(slide.hotkey))
            self._loading_editor = False
            return
        notice = f"{_key_name(key)} now fires '{slide.title}'." if key else "Hotkey removed."
        for other in self._slides:
            if key and other is not slide and other.hotkey == key:
                other.hotkey = ""
                notice = f"{_key_name(key)} moved from '{other.title}' to '{slide.title}'."
        slide.hotkey = key
        if key:
            self._ed_hotkey.clearFocus()  # so the next press fires the slide
        self._rebuild_grid()
        self.slidesChanged.emit(self.current_slides())
        self.hotkeyNotice.emit(notice)

    # ------------------------------------------------------------------
    # Static Slide Fixture Colors
    # ------------------------------------------------------------------

    def _build_fixture_rows(self) -> None:
        layout = self._fixture_section.body_layout
        while layout.count():
            widget = layout.takeAt(0).widget()
            if widget is not None:
                widget.hide()  # or a pending show makes it a stray window
                widget.setParent(None)
                widget.deleteLater()
        self._color_buttons.clear()
        self._color_checks.clear()

        if not self._fixtures:
            layout.addWidget(QLabel("No fixtures patched."))
            return

        tools = QWidget()
        tl = QHBoxLayout(tools)
        tl.setContentsMargins(0, 0, 0, 0)
        select_all = QPushButton("Select All")
        select_all.clicked.connect(self._toggle_select_all)
        color_selected = QPushButton("Color Selected...")
        color_selected.clicked.connect(self._pick_for_selected)
        tl.addWidget(select_all)
        tl.addWidget(color_selected)
        layout.addWidget(tools)

        for fx in self._fixtures:
            row = QWidget()
            lay = QHBoxLayout(row)
            lay.setContentsMargins(0, 0, 0, 0)
            check = QCheckBox(fx.name)
            check.setAttribute(Qt.WidgetAttribute.WA_LayoutUsesWidgetRect)
            check.setMinimumWidth(120)
            button = _ColorButton("#000000")
            button.setAccessibleName(f"Color for {fx.name}")
            button.colorChanged.connect(lambda color, fid=fx.id: self._on_fixture_color(fid, color))
            self._color_checks[fx.id] = check
            self._color_buttons[fx.id] = button
            lay.addWidget(check)
            lay.addWidget(button, stretch=1)
            layout.addWidget(row)

        layout.addWidget(QLabel("Presets (ticked fixtures, or all if none)"))
        presets = QWidget()
        grid = QGridLayout(presets)
        grid.setContentsMargins(0, 0, 0, 0)
        for i, color in enumerate(self._presets):
            swatch = QPushButton()
            swatch.setFixedSize(40, 30)
            swatch.setStyleSheet(f"background: {color}; border: 1px solid #555; border-radius: 4px;")
            swatch.setAccessibleName(f"Preset {color}")
            swatch.setToolTip(f"{color}. Right-click to remove.")
            swatch.clicked.connect(lambda _=False, c=color: self.apply_preset(c))
            swatch.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
            swatch.customContextMenuRequested.connect(lambda _, c=color: self.remove_preset(c))
            grid.addWidget(swatch, i // 5, i % 5)
        layout.addWidget(presets)
        save = self._btn_save_preset = QPushButton("Save Ticked Color as Preset")
        save.setToolTip("Tick a fixture first, then save its color")
        save.setEnabled(False)
        save.clicked.connect(self.save_preset)
        for check in self._color_checks.values():
            check.toggled.connect(lambda _=False: save.setEnabled(bool(self._ticked())))
        layout.addWidget(save)

    def _ticked(self) -> list[str]:
        return [fid for fid, check in self._color_checks.items() if check.isChecked()]

    def _toggle_select_all(self) -> None:
        on = len(self._ticked()) < len(self._color_checks)
        for check in self._color_checks.values():
            check.setChecked(on)

    def _pick_for_selected(self) -> None:
        if not self._ticked():
            return
        chosen = QColorDialog.getColor(QColor("#ffffff"), self, "Color for Ticked Fixtures")
        if chosen.isValid():
            self.apply_preset(chosen.name())

    def apply_preset(self, color: str) -> None:
        """Color the ticked fixtures, or every fixture if none are ticked."""
        if not (0 <= self._selected_idx < len(self._slides)):
            return
        slide = self._slides[self._selected_idx]
        if slide.kind != "static":
            return
        for fid in self._ticked() or list(self._color_checks):
            slide.fixture_colors[fid] = color
        self._sync_static_ui(slide)
        self._refresh_card(self._selected_idx)
        self.slidesChanged.emit(self.current_slides())

    def save_preset(self) -> None:
        ticked = self._ticked()
        if not ticked or not (0 <= self._selected_idx < len(self._slides)):
            return
        saved = self._slides[self._selected_idx].fixture_colors.get(ticked[0])
        color = (saved or self._color_buttons[ticked[0]].color_hex()).lower()
        if color not in self._presets:
            self._set_presets((self._presets + [color])[-20:])

    def remove_preset(self, color: str) -> None:
        self._set_presets([c for c in self._presets if c != color])

    def _set_presets(self, presets: list[str]) -> None:
        self._presets = presets
        ticked = self._ticked()
        self._build_fixture_rows()
        for fid in ticked:
            self._color_checks[fid].setChecked(True)
        if 0 <= self._selected_idx < len(self._slides):
            self._sync_static_ui(self._slides[self._selected_idx])
        self.presetsChanged.emit(list(presets))

    def _sync_static_ui(self, s: Slide) -> None:
        static = s.kind == "static"
        self._fixture_section.setVisible(static)
        self._ed_sections["routing"].setVisible(not static)
        self._ed_sections["colors"].setVisible(not static)
        for fid, button in self._color_buttons.items():
            button.set_color_hex(s.fixture_colors.get(fid, "#000000"))

    def _on_fixture_color(self, fixture_id: str, color: str) -> None:
        if not (0 <= self._selected_idx < len(self._slides)):
            return
        self._slides[self._selected_idx].fixture_colors[fixture_id] = color
        self._refresh_card(self._selected_idx)
        self.slidesChanged.emit(self.current_slides())

    def set_fixtures(self, fixtures: list[Fixture]) -> None:
        self._fixtures = list(fixtures)
        self._build_fixture_rows()
        if 0 <= self._selected_idx < len(self._slides):
            self._sync_static_ui(self._slides[self._selected_idx])

    def _sync_zone_ui(self, s: Slide) -> None:
        self._btn_z_global.setChecked(s.use_global_zones)
        self._btn_z_custom.setChecked(not s.use_global_zones)
        if s.use_global_zones:
            self._z_summary_lbl.setText("Using shared Global Zones (same layout for all slides).")
        else:
            cnt = len(s.custom_zones)
            self._z_summary_lbl.setText(
                f"Custom layout for '{s.title}' ({cnt} zone{'s' if cnt != 1 else ''})."
            )

    def _sync_analysis_ui(self, s: Slide) -> None:
        self._btn_a_global.setChecked(s.use_global_analysis)
        self._btn_a_custom.setChecked(not s.use_global_analysis)
        if s.use_global_analysis:
            self._a_summary_lbl.setText("Using shared Global Analysis (same settings for all slides).")
        elif s.custom_analysis is not None:
            ca = s.custom_analysis
            self._a_summary_lbl.setText(
                f"Custom for '{s.title}': {ca.global_mode.title()}, dom {ca.dominant_count}, "
                f"sat {ca.saturation:.2f}x, master {ca.master_dimmer:.0%}."
            )
        else:
            self._a_summary_lbl.setText(f"Custom analysis enabled for '{s.title}'.")

    def _on_slide_zone_mode_clicked(self, use_global: bool) -> None:
        if not (0 <= self._selected_idx < len(self._slides)):
            return
        s = self._slides[self._selected_idx]
        s.use_global_zones = bool(use_global)
        self._sync_zone_ui(s)
        self._refresh_card(self._selected_idx)
        self.slidesChanged.emit(self.current_slides())

    def _on_slide_analysis_mode_clicked(self, use_global: bool) -> None:
        if not (0 <= self._selected_idx < len(self._slides)):
            return
        s = self._slides[self._selected_idx]
        s.use_global_analysis = bool(use_global)
        self._sync_analysis_ui(s)
        self._refresh_card(self._selected_idx)
        self.slidesChanged.emit(self.current_slides())

    def _on_edit_zones_clicked(self) -> None:
        if not (0 <= self._selected_idx < len(self._slides)):
            return
        self.editSlideZonesRequested.emit(self._selected_idx)

    def _on_edit_analysis_clicked(self) -> None:
        if not (0 <= self._selected_idx < len(self._slides)):
            return
        self.editSlideAnalysisRequested.emit(self._selected_idx)

    def update_slide_zones(self, index: int, use_global: bool, custom_zones: list) -> None:
        if 0 <= index < len(self._slides):
            s = self._slides[index]
            badge_changed = (s.use_global_zones != bool(use_global))
            s.use_global_zones = bool(use_global)
            s.custom_zones = [z.clamped() for z in custom_zones]
            if index == self._selected_idx:
                self._sync_zone_ui(s)
            if badge_changed:
                self._refresh_card(index)

    def update_slide_analysis(
        self,
        index: int,
        use_global: bool,
        custom_analysis: LookSettings | None,
    ) -> None:
        if 0 <= index < len(self._slides):
            s = self._slides[index]
            badge_changed = (s.use_global_analysis != bool(use_global))
            s.use_global_analysis = bool(use_global)
            s.custom_analysis = LookSettings(**custom_analysis.__dict__) if custom_analysis is not None else None
            if index == self._selected_idx:
                self._sync_analysis_ui(s)
            if badge_changed:
                self._refresh_card(index)

    def _on_kind_changed(self) -> None:
        kind = str(self._ed_kind.currentData())
        self._media_row.setEnabled(kind in ("image", "video"))
        self._on_editor_changed()

    def _on_editor_changed(self) -> None:
        if self._loading_editor or not (0 <= self._selected_idx < len(self._slides)):
            return
        s = self._slides[self._selected_idx]
        s.title = self._ed_title.text().strip() or f"Slide {self._selected_idx + 1}"
        s.group = self._ed_group.currentText()
        s.kind = str(self._ed_kind.currentData())
        if s.kind == "static" and not s.fixture_colors:
            s.fixture_colors = {fx.id: "#ffffff" for fx in self._fixtures}
        self._sync_static_ui(s)
        s.color_a = self._ed_color_a.color_hex()
        s.color_b = self._ed_color_b.color_hex()
        s.angle_deg = float(self._ed_angle.value())
        s.motion_speed = self._ed_speed.value() / 10.0
        s.show_text = self._ed_show_text.isChecked()
        s.text = self._ed_text.toPlainText()
        s.text_color = self._ed_text_color.color_hex()
        s.transition_ms = self._ed_trans.value()
        s.duration_s = self._ed_dur.value()

        self._ed_angle_lbl.setText(f"{int(s.angle_deg)}°")
        self._ed_speed_lbl.setText(f"{s.motion_speed:.1f}x")
        self._refresh_card(self._selected_idx)
        self.slidesChanged.emit(self.current_slides())

    def _pick_slide_media(self) -> None:
        if not (0 <= self._selected_idx < len(self._slides)):
            return
        s = self._slides[self._selected_idx]
        if s.kind == "video":
            flt = "Video Files (*.mp4 *.mov *.avi *.mkv *.webm);;All Files (*)"
        else:
            flt = "Image Files (*.png *.jpg *.jpeg *.webp *.bmp);;All Files (*)"
        path, _ = QFileDialog.getOpenFileName(self, "Choose Slide Media", "", flt)
        if not path:
            return
        s.media_path = path
        self._ed_media_lbl.setText(Path(path).name)
        self._refresh_card(self._selected_idx)
        self.slidesChanged.emit(self.current_slides())

    # ------------------------------------------------------------------
    # Sequence Editing Operations
    # ------------------------------------------------------------------

    def _add_slide(self) -> None:
        new_s = Slide(
            id=make_id("slide"),
            title=f"Slide {len(self._slides) + 1}",
            group="Verse",
            kind="gradient",
            color_a="#0ea5e9",
            color_b="#f97316",
            text=f"SLIDE {len(self._slides) + 1}",
            duration_s=5.0,
        )
        self._slides.append(new_s)
        self._selected_idx = len(self._slides) - 1
        self._load_editor_from_selected()
        self._rebuild_grid()
        self.slidesChanged.emit(self.current_slides())

    def _add_static_slide(self) -> None:
        new_s = Slide(
            id=make_id("slide"),
            title=f"Static {len(self._slides) + 1}",
            group="Custom",
            kind="static",
            duration_s=0.0,  # hold until the operator moves on
            fixture_colors={fx.id: "#ffffff" for fx in self._fixtures},
        )
        self._slides.append(new_s)
        self._selected_idx = len(self._slides) - 1
        self._load_editor_from_selected()
        self._rebuild_grid()
        self.slidesChanged.emit(self.current_slides())

    def _duplicate_slide(self) -> None:
        if not (0 <= self._selected_idx < len(self._slides)):
            return
        cloned = self._slides[self._selected_idx].clone()
        insert_at = self._selected_idx + 1
        self._slides.insert(insert_at, cloned)
        self._selected_idx = insert_at
        self._load_editor_from_selected()
        self._rebuild_grid()
        self.slidesChanged.emit(self.current_slides())

    def _delete_slide(self) -> None:
        if len(self._slides) <= 1 or not (0 <= self._selected_idx < len(self._slides)):
            return
        del self._slides[self._selected_idx]
        self._selected_idx = max(0, min(len(self._slides) - 1, self._selected_idx))
        self._live_idx = max(0, min(len(self._slides) - 1, self._live_idx))
        self._load_editor_from_selected()
        self._rebuild_grid()
        self.slidesChanged.emit(self.current_slides())
        self.slideTriggered.emit(self._live_idx)

    def move_slide_to(self, source: int, target: int) -> None:
        """Drag-and-drop reorder."""
        count = len(self._slides)
        if not (0 <= source < count and 0 <= target < count) or source == target:
            return
        live = self._slides[self._live_idx].id
        moving = self._slides.pop(source)
        self._slides.insert(target, moving)
        self._live_idx = next(i for i, s in enumerate(self._slides) if s.id == live)
        self._selected_idx = target
        self._load_editor_from_selected()
        self._rebuild_grid()
        self.slidesChanged.emit(self.current_slides())
        self.slideOrderChanged.emit(self._live_idx)

    def refresh_theme(self) -> None:
        self._rebuild_grid()

    def restore_slides(self, slides: list[Slide]) -> None:
        """Replace the deck (used by Undo) while keeping the selection."""
        self._slides = [s.copy() for s in slides]
        self._selected_idx = max(0, min(len(self._slides) - 1, self._selected_idx))
        self._live_idx = max(0, min(len(self._slides) - 1, self._live_idx))
        self._load_editor_from_selected()
        self._rebuild_grid()

    def _move_slide(self, delta: int) -> None:
        idx = self._selected_idx
        target = idx + delta
        if not (0 <= idx < len(self._slides) and 0 <= target < len(self._slides)):
            return
        self._slides[idx], self._slides[target] = self._slides[target], self._slides[idx]
        if self._live_idx == idx:
            self._live_idx = target
        elif self._live_idx == target:
            self._live_idx = idx
        self._selected_idx = target
        self._rebuild_grid()
        self.slidesChanged.emit(self.current_slides())

    # ------------------------------------------------------------------
    # Public Sync API
    # ------------------------------------------------------------------

    def current_slides(self) -> list[Slide]:
        return [s.copy() for s in self._slides]

    def apply_config(self, slides: list[Slide], auto_advance: bool = False, sequence_loop: bool = True) -> None:
        self._slides = [s.copy() for s in slides]
        self._selected_idx = 0 if self._slides else -1
        self._live_idx = 0
        self._chk_auto.blockSignals(True)
        self._chk_auto.setChecked(auto_advance)
        self._chk_auto.blockSignals(False)
        self._chk_loop.blockSignals(True)
        self._chk_loop.setChecked(sequence_loop)
        self._chk_loop.blockSignals(False)
        self._load_editor_from_selected()
        self._rebuild_grid()

    def update_snapshot(self, snap: EngineSnapshot) -> None:
        self._mode_banner.setVisible(snap.source_mode != "slides")

        if snap.active_slide_index != self._live_idx and 0 <= snap.active_slide_index < len(self._slides):
            self._live_idx = snap.active_slide_index
            self._rebuild_grid()

        if self._slides and 0 <= self._live_idx < len(self._slides):
            active = self._slides[self._live_idx]
            self._seq_lbl.setText(f"Slide {self._live_idx + 1}/{len(self._slides)} · {active.title}")
            if snap.slide_duration_s > 0.05 and snap.auto_advance:
                pct = int(min(100, (snap.slide_elapsed_s / snap.slide_duration_s) * 100))
                self._seq_prog.setValue(pct)
                self._seq_time_lbl.setText(f"{snap.slide_elapsed_s:.1f}s / {snap.slide_duration_s:.1f}s")
            else:
                self._seq_prog.setValue(0)
                self._seq_time_lbl.setText("HOLD")

        # Update compact live preview image
        if snap.preview_rgb is not None:
            rgb: np.ndarray = snap.preview_rgb
            h, w, ch = rgb.shape
            qimg = QImage(rgb.data, w, h, ch * w, QImage.Format.Format_RGB888).copy()
            pix = QPixmap.fromImage(qimg).scaled(
                self._live_preview.size(),
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.FastTransformation,
            )
            self._live_preview.setPixmap(rounded(pix, 16) if is_glass() else pix)

        self.swatch_monitor.set_swatches(snap.swatches)
