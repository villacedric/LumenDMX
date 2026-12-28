"""Show mode: fire slides and watch the output, with no editing controls."""

from __future__ import annotations

from PySide6.QtCore import QEvent, Qt, Signal
from PySide6.QtGui import QImage, QPixmap
from PySide6.QtWidgets import QFrame, QGridLayout, QHBoxLayout, QLabel, QScrollArea, QVBoxLayout, QWidget

from ..engine import EngineSnapshot
from ..slides import Slide, render_slide_thumbnail
from .slides_tab import _SlideCard
from .theme import is_glass, rounded
from .widgets import FixtureSwatchMonitor


def _pixmap(rgb) -> QPixmap:
    h, w, ch = rgb.shape
    return QPixmap.fromImage(QImage(rgb.data, w, h, ch * w, QImage.Format.Format_RGB888).copy())


class ShowView(QWidget):
    slideTriggered = Signal(int)

    def __init__(self, slides: list[Slide], parent=None) -> None:
        super().__init__(parent)
        self._slides = list(slides)
        self._live = 0
        self._loop = True
        self._preview_size = (288, 162)
        self._compact = False
        # Sizes follow the window, so they must not become the window's minimum.
        self.setMinimumSize(720, 260)
        self.cards: list[_SlideCard] = []

        root = QVBoxLayout(self)
        top = QHBoxLayout()
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        body = QWidget()
        self._scroll = scroll
        self._grid = QGridLayout(body)
        self._grid.setSpacing(12)
        self._grid.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        scroll.setWidget(body)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.viewport().installEventFilter(self)
        top.addWidget(scroll, stretch=1)

        panel = QFrame()
        panel.setObjectName("SidePanel")
        side = QVBoxLayout(panel)
        side.setContentsMargins(11, 11, 11, 11)
        side.setSpacing(8)
        self.lbl_now = QLabel("NOW")
        self.img_now = QLabel()
        self.lbl_next = QLabel("NEXT")
        self.img_next = QLabel()
        for title, image in ((self.lbl_now, self.img_now), (self.lbl_next, self.img_next)):
            title.setStyleSheet("font-size: 15px; font-weight: 800;")
            title.setFixedWidth(288)
            image.setFixedSize(288, 162)
            image.setAlignment(Qt.AlignmentFlag.AlignCenter)
            image.setObjectName("PreviewFrame")
            side.addWidget(title)
            side.addWidget(image)
        top.addWidget(panel, alignment=Qt.AlignmentFlag.AlignTop)
        root.addLayout(top, stretch=1)

        self.swatch_monitor = FixtureSwatchMonitor()
        self.swatch_monitor.setFixedHeight(110)
        root.addWidget(self.swatch_monitor)
        for title, image in ((self.lbl_now, self.img_now), (self.lbl_next, self.img_next)):
            title.setMinimumWidth(208)
        self._rebuild()

    @staticmethod
    def _word(word: str) -> str:
        return word if is_glass() else word.upper()

    def _name(self, index: int) -> str:
        title = self._slides[index].title
        return title if is_glass() else f"{index + 1}. {title}"

    @staticmethod
    def _styled(picture: QPixmap) -> QPixmap:
        return rounded(picture, 16) if is_glass() else picture

    def refresh_theme(self) -> None:
        self._rebuild()

    def set_compact(self, compact: bool) -> None:
        """Make room for the override faders, which show the live levels themselves."""
        self._compact = compact
        self.swatch_monitor.setVisible(not compact)
        self._relayout()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._relayout()

    def _relayout(self) -> None:
        """Size the previews, fixture tiles and slide cards to fill the window."""
        width, height = self.width(), self.height()
        monitor = 0 if self._compact else max(110, min(190, int(height * 0.19)))
        if monitor:
            self.swatch_monitor.setFixedHeight(monitor)
        top = height - monitor - 30

        # Two 16:9 previews and their titles have to fit beside the slides.
        preview_w = max(208, min(540, int(width * 0.30), int((top - 96) / 2 * 16 / 9)))
        size = (preview_w, preview_w * 9 // 16)
        if size != self._preview_size:
            self._preview_size = size
            for title, image in ((self.lbl_now, self.img_now), (self.lbl_next, self.img_next)):
                title.setFixedWidth(preview_w)
                image.setFixedSize(*size)
            self._update_next()
        self._arrange_cards()

    def eventFilter(self, watched, event) -> bool:
        if watched is self._scroll.viewport() and event.type() == QEvent.Type.Resize:
            self._arrange_cards()
        return super().eventFilter(watched, event)

    def _arrange_cards(self) -> None:
        """Pick the column count that shows every slide as large as possible."""
        count = len(self.cards)
        if not count:
            return
        gap = 12
        room = self._scroll.viewport().size()
        edge = self._grid.contentsMargins()
        width = room.width() - edge.left() - edge.right()
        height = room.height() - edge.top() - edge.bottom()
        overhead = max(c.sizeHint().height() - c.image.height() for c in self.cards) + 1
        best_cols, best_w = 1, 0
        for cols in range(1, count + 1):
            rows = -(-count // cols)
            by_width = (width - gap * (cols - 1)) // cols
            by_height = int(((height - gap * (rows - 1)) / rows - overhead) / 0.54) + 16
            if min(by_width, by_height) > best_w:
                best_cols, best_w = cols, min(by_width, by_height)
        if best_w < 168:  # too many slides to show at once: keep them legible and scroll
            best_cols = max(1, (width + gap) // (168 + gap))
            best_w = (width - gap * (best_cols - 1)) // best_cols
        best_w = min(480, best_w)
        for index, card in enumerate(self.cards):
            card.set_card_width(best_w)
            self._grid.addWidget(card, index // best_cols, index % best_cols)

    def set_slides(self, slides: list[Slide], sequence_loop: bool = True) -> None:
        self._slides = list(slides)
        self._loop = sequence_loop
        self._live = max(0, min(len(self._slides) - 1, self._live))
        self._rebuild()

    def _rebuild(self) -> None:
        while self._grid.count():
            widget = self._grid.takeAt(0).widget()
            if widget is not None:
                widget.hide()  # or a pending show makes it a stray window
                widget.setParent(None)
                widget.deleteLater()
        self.cards = []
        for index, slide in enumerate(self._slides):
            card = _SlideCard(index, slide, is_live=index == self._live, is_selected=False, draggable=False)
            card.clicked.connect(self.slideTriggered.emit)
            self.cards.append(card)
            self._grid.addWidget(card, index // 4, index % 4)
        self._relayout()
        self._update_next()

    def _update_next(self) -> None:
        nxt = self._live + 1
        if nxt >= len(self._slides):
            nxt = 0 if self._loop else None
        if nxt is None or not self._slides:
            self.lbl_next.setText(f"{self._word('Next')} · End of show")
            self.img_next.clear()
            return
        self.lbl_next.setText(f"{self._word('Next')} · {self._name(nxt)}")
        width, height = self._preview_size
        thumb = render_slide_thumbnail(self._slides[nxt], width=width, height=height)
        self.img_next.setPixmap(self._styled(_pixmap(thumb)))

    def update_snapshot(self, snap: EngineSnapshot) -> None:
        if snap.active_slide_index != self._live and 0 <= snap.active_slide_index < len(self._slides):
            self._live = snap.active_slide_index
            self._rebuild()
        if snap.source_mode != "slides":
            self.lbl_now.setText(f"{self._word('Now')} · Video file")
        elif self._slides:
            self.lbl_now.setText(f"{self._word('Now')} · {self._name(self._live)}")
        if snap.preview_rgb is not None:
            picture = _pixmap(snap.preview_rgb).scaled(
                self.img_now.size(), Qt.AspectRatioMode.KeepAspectRatio
            )
            self.img_now.setPixmap(self._styled(picture))
        self.swatch_monitor.set_swatches(snap.swatches)
