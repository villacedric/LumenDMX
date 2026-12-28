"""Show mode: fire slides and watch the output, with no editing controls."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QImage, QPixmap
from PySide6.QtWidgets import QGridLayout, QHBoxLayout, QLabel, QScrollArea, QVBoxLayout, QWidget

from ..engine import EngineSnapshot
from ..slides import Slide, render_slide_thumbnail
from .slides_tab import _SlideCard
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
        self.cards: list[_SlideCard] = []

        root = QVBoxLayout(self)
        top = QHBoxLayout()
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        body = QWidget()
        self._grid = QGridLayout(body)
        self._grid.setSpacing(12)
        self._grid.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        scroll.setWidget(body)
        top.addWidget(scroll, stretch=1)

        side = QVBoxLayout()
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
        side.addStretch(1)
        top.addLayout(side)
        root.addLayout(top, stretch=1)

        self.swatch_monitor = FixtureSwatchMonitor()
        self.swatch_monitor.setFixedHeight(110)
        root.addWidget(self.swatch_monitor)
        self._rebuild()

    def refresh_theme(self) -> None:
        self._rebuild()

    def set_compact(self, compact: bool) -> None:
        """Make room for the override faders, which show the live levels themselves."""
        width, height = self._preview_size = (208, 117) if compact else (288, 162)
        self.swatch_monitor.setVisible(not compact)
        for title, image in ((self.lbl_now, self.img_now), (self.lbl_next, self.img_next)):
            title.setFixedWidth(width)
            image.setFixedSize(width, height)
        self._update_next()

    def set_slides(self, slides: list[Slide], sequence_loop: bool = True) -> None:
        self._slides = list(slides)
        self._loop = sequence_loop
        self._live = max(0, min(len(self._slides) - 1, self._live))
        self._rebuild()

    def _rebuild(self) -> None:
        while self._grid.count():
            widget = self._grid.takeAt(0).widget()
            if widget is not None:
                widget.setParent(None)
                widget.deleteLater()
        self.cards = []
        for index, slide in enumerate(self._slides):
            card = _SlideCard(index, slide, is_live=index == self._live, is_selected=False, draggable=False)
            card.clicked.connect(self.slideTriggered.emit)
            self.cards.append(card)
            self._grid.addWidget(card, index // 4, index % 4)
        self._update_next()

    def _update_next(self) -> None:
        nxt = self._live + 1
        if nxt >= len(self._slides):
            nxt = 0 if self._loop else None
        if nxt is None or not self._slides:
            self.lbl_next.setText("NEXT · End of show")
            self.img_next.clear()
            return
        self.lbl_next.setText(f"NEXT · {nxt + 1}. {self._slides[nxt].title}")
        width, height = self._preview_size
        thumb = render_slide_thumbnail(self._slides[nxt], width=width, height=height)
        self.img_next.setPixmap(_pixmap(thumb))

    def update_snapshot(self, snap: EngineSnapshot) -> None:
        if snap.active_slide_index != self._live and 0 <= snap.active_slide_index < len(self._slides):
            self._live = snap.active_slide_index
            self._rebuild()
        if snap.source_mode != "slides":
            self.lbl_now.setText("NOW · Video file")
        elif self._slides:
            self.lbl_now.setText(f"NOW · {self._live + 1}. {self._slides[self._live].title}")
        if snap.preview_rgb is not None:
            self.img_now.setPixmap(
                _pixmap(snap.preview_rgb).scaled(
                    self.img_now.size(), Qt.AspectRatioMode.KeepAspectRatio
                )
            )
        self.swatch_monitor.set_swatches(snap.swatches)
