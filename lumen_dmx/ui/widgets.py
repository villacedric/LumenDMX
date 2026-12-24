"""Custom visual preview widgets: zone overlay canvas, dominant palette bar, fixture swatches, DMX grid."""

from __future__ import annotations

import numpy as np
from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QImage, QMouseEvent, QPainter, QPen
from PySide6.QtWidgets import QSizePolicy, QToolTip, QWidget

from ..dmx_mapper import FixtureOutputState
from ..models import Zone


class VideoZoneCanvas(QWidget):
    """Displays the live video frame with subtle, draggable/resizable zone overlays."""

    zonesChanged = Signal(list)  # Emits updated list[Zone]
    zoneSelected = Signal(str)  # Emits selected zone ID
    videoDropped = Signal(str)  # Emits local path when user drops a video file
    emptyClicked = Signal()  # Emits when user clicks the empty placeholder

    HANDLE_SIZE = 10.0

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setMinimumSize(420, 240)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setMouseTracking(True)
        self.setAcceptDrops(True)

        self._qimage: QImage | None = None
        self._zones: list[Zone] = []
        self._zone_colors: dict[str, tuple[float, float, float]] = {}
        self._show_overlays: bool = True
        self._selected_zone_id: str | None = None

        self._drag_mode: str | None = None  # "move" or "resize"
        self._drag_zone_idx: int = -1
        self._drag_start_norm: tuple[float, float] = (0.0, 0.0)
        self._drag_orig_zone: Zone | None = None

        self._video_rect = QRectF()

    def set_frame(self, rgb_frame: np.ndarray | None) -> None:
        if rgb_frame is None:
            self._qimage = None
        else:
            h, w, ch = rgb_frame.shape
            bytes_per_line = ch * w
            # Copy to decouple QImage lifetime from engine buffer swaps.
            self._qimage = QImage(
                rgb_frame.data, w, h, bytes_per_line, QImage.Format.Format_RGB888
            ).copy()
        self.update()

    def set_zones(self, zones: list[Zone]) -> None:
        self._zones = [z.clamped() for z in zones]
        self.update()

    def set_zone_colors(self, colors: dict[str, tuple[float, float, float]]) -> None:
        self._zone_colors = colors
        self.update()

    def set_show_overlays(self, show: bool) -> None:
        self._show_overlays = bool(show)
        self.update()

    def set_selected_zone(self, zone_id: str | None) -> None:
        self._selected_zone_id = zone_id
        self.update()

    def _compute_video_rect(self) -> QRectF:
        w = float(self.width())
        h = float(self.height())
        if self._qimage is None or self._qimage.isNull():
            aspect = 16.0 / 9.0
        else:
            aspect = max(0.1, self._qimage.width() / float(max(1, self._qimage.height())))
        if w / max(1.0, h) > aspect:
            vh = h
            vw = vh * aspect
        else:
            vw = w
            vh = vw / aspect
        vx = (w - vw) * 0.5
        vy = (h - vh) * 0.5
        return QRectF(vx, vy, vw, vh)

    def _zone_rect(self, zone: Zone, vrect: QRectF) -> QRectF:
        return QRectF(
            vrect.x() + zone.x * vrect.width(),
            vrect.y() + zone.y * vrect.height(),
            zone.w * vrect.width(),
            zone.h * vrect.height(),
        )

    def _to_norm(self, pos: QPointF) -> tuple[float, float]:
        vr = self._video_rect
        if vr.width() <= 1.0 or vr.height() <= 1.0:
            return 0.0, 0.0
        nx = (pos.x() - vr.x()) / vr.width()
        ny = (pos.y() - vr.y()) / vr.height()
        return max(0.0, min(1.0, nx)), max(0.0, min(1.0, ny))

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.fillRect(self.rect(), QColor("#0c0e13"))

        vrect = self._compute_video_rect()
        self._video_rect = vrect

        if self._qimage is not None and not self._qimage.isNull():
            painter.drawImage(vrect, self._qimage)
        else:
            painter.fillRect(vrect, QColor("#151922"))
            painter.setPen(QPen(QColor("#38bdf8"), 1.5, Qt.PenStyle.DashLine))
            painter.drawRoundedRect(vrect.adjusted(10, 10, -10, -10), 10, 10)
            painter.setPen(QColor("#e2e8f0"))
            f = QFont(self.font())
            f.setPointSize(13)
            f.setBold(True)
            painter.setFont(f)
            painter.drawText(
                vrect.adjusted(20, -24, -20, -24),
                Qt.AlignmentFlag.AlignCenter,
                "Welcome to LumenDMX",
            )
            painter.setPen(QColor("#94a3b8"))
            f2 = QFont(self.font())
            f2.setPointSize(10)
            painter.setFont(f2)
            painter.drawText(
                vrect.adjusted(20, 26, -20, 26),
                Qt.AlignmentFlag.AlignCenter,
                "Drag & drop a video file here, click to browse,\nor press 'Demo Video' below to preview instantly",
            )

        if not self._show_overlays or not self._zones:
            painter.end()
            return

        label_font = QFont(self.font())
        label_font.setPointSize(9)
        label_font.setBold(True)
        painter.setFont(label_font)

        for zone in self._zones:
            zr = self._zone_rect(zone, vrect)
            selected = zone.id == self._selected_zone_id
            col_f = self._zone_colors.get(zone.id, (0.22, 0.74, 0.97))
            sampled = QColor(
                int(col_f[0] * 255),
                int(col_f[1] * 255),
                int(col_f[2] * 255),
            )

            # Subtle tinted fill reflecting the sampled zone color
            fill = QColor(sampled)
            fill.setAlpha(42 if selected else 26)
            painter.fillRect(zr, fill)

            border_color = QColor("#38bdf8") if selected else QColor(226, 232, 240, 170)
            pen = QPen(border_color, 2.0 if selected else 1.25, Qt.PenStyle.DashLine if not selected else Qt.PenStyle.SolidLine)
            painter.setPen(pen)
            painter.drawRoundedRect(zr, 4, 4)

            # Top-left pill label + live sampled swatch dot
            pill_w = min(zr.width() - 6, max(54.0, len(zone.name) * 6.8 + 26.0))
            pill = QRectF(zr.x() + 4, zr.y() + 4, pill_w, 18)
            painter.fillRect(pill, QColor(12, 15, 20, 195))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(sampled)
            painter.drawEllipse(QRectF(pill.x() + 4, pill.y() + 4, 10, 10))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QColor("#f1f5f9"))
            painter.drawText(
                pill.adjusted(18, 0, -2, 0),
                Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                zone.name,
            )

            # Bottom-right resize grip
            grip = QRectF(
                zr.right() - self.HANDLE_SIZE,
                zr.bottom() - self.HANDLE_SIZE,
                self.HANDLE_SIZE,
                self.HANDLE_SIZE,
            )
            painter.fillRect(grip, border_color)

        painter.end()

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() != Qt.MouseButton.LeftButton:
            return
        if self._qimage is None or self._qimage.isNull():
            self.emptyClicked.emit()
            return
        if not self._show_overlays:
            return
        pos = event.position()
        for idx in range(len(self._zones) - 1, -1, -1):
            zone = self._zones[idx]
            zr = self._zone_rect(zone, self._video_rect)
            grip = QRectF(
                zr.right() - self.HANDLE_SIZE - 4,
                zr.bottom() - self.HANDLE_SIZE - 4,
                self.HANDLE_SIZE + 8,
                self.HANDLE_SIZE + 8,
            )
            if grip.contains(pos):
                self._selected_zone_id = zone.id
                self._drag_mode = "resize"
                self._drag_zone_idx = idx
                self._drag_start_norm = self._to_norm(pos)
                self._drag_orig_zone = zone.clamped()
                self.zoneSelected.emit(zone.id)
                self.update()
                return
            if zr.contains(pos):
                self._selected_zone_id = zone.id
                self._drag_mode = "move"
                self._drag_zone_idx = idx
                self._drag_start_norm = self._to_norm(pos)
                self._drag_orig_zone = zone.clamped()
                self.zoneSelected.emit(zone.id)
                self.update()
                return

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        pos = event.position()
        if self._drag_mode is None or self._drag_orig_zone is None or self._drag_zone_idx < 0:
            # Hover cursor feedback
            cursor = Qt.CursorShape.ArrowCursor
            if self._show_overlays:
                for zone in reversed(self._zones):
                    zr = self._zone_rect(zone, self._video_rect)
                    grip = QRectF(
                        zr.right() - self.HANDLE_SIZE - 4,
                        zr.bottom() - self.HANDLE_SIZE - 4,
                        self.HANDLE_SIZE + 8,
                        self.HANDLE_SIZE + 8,
                    )
                    if grip.contains(pos):
                        cursor = Qt.CursorShape.SizeFDiagCursor
                        break
                    if zr.contains(pos):
                        cursor = Qt.CursorShape.OpenHandCursor
                        break
            self.setCursor(cursor)
            return

        nx, ny = self._to_norm(pos)
        sx, sy = self._drag_start_norm
        dx = nx - sx
        dy = ny - sy
        orig = self._drag_orig_zone

        if self._drag_mode == "move":
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
            new_z = Zone(
                id=orig.id,
                name=orig.name,
                x=orig.x + dx,
                y=orig.y + dy,
                w=orig.w,
                h=orig.h,
                feather=orig.feather,
            ).clamped()
        else:
            self.setCursor(Qt.CursorShape.SizeFDiagCursor)
            new_z = Zone(
                id=orig.id,
                name=orig.name,
                x=orig.x,
                y=orig.y,
                w=max(0.08, orig.w + dx),
                h=max(0.08, orig.h + dy),
                feather=orig.feather,
            ).clamped()

        self._zones[self._drag_zone_idx] = new_z
        self.zonesChanged.emit(list(self._zones))
        self.update()

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        self._drag_mode = None
        self._drag_zone_idx = -1
        self._drag_orig_zone = None
        self.setCursor(Qt.CursorShape.ArrowCursor)

    def dragEnterEvent(self, event) -> None:
        if event.mimeData().hasUrls():
            for url in event.mimeData().urls():
                if url.isLocalFile():
                    event.acceptProposedAction()
                    return
        event.ignore()

    def dropEvent(self, event) -> None:
        for url in event.mimeData().urls():
            if url.isLocalFile():
                self.videoDropped.emit(url.toLocalFile())
                event.acceptProposedAction()
                return
        event.ignore()


class DominantPaletteBar(QWidget):
    """Proportional horizontal swatch strip displaying extracted dominant frame colors."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFixedHeight(32)
        self._colors: list[tuple[float, float, float]] = []
        self._weights: list[float] = []

    def set_palette(
        self,
        colors: list[tuple[float, float, float]],
        weights: list[float],
    ) -> None:
        self._colors = colors
        self._weights = weights
        self.update()

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = self.rect().adjusted(0, 0, -1, -1)
        painter.fillRect(rect, QColor("#11141a"))
        painter.setPen(QColor("#2b3140"))
        painter.drawRect(rect)

        if not self._colors:
            painter.setPen(QColor("#64748b"))
            painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, "Dominant Palette (awaiting frame)")
            painter.end()
            return

        total = sum(self._weights) if self._weights else float(len(self._colors))
        total = max(1e-4, total)
        x = 1.0
        inner_w = float(self.width() - 2)
        h = float(self.height() - 2)

        f = QFont(self.font())
        f.setPointSize(8)
        f.setBold(True)
        painter.setFont(f)

        for idx, col in enumerate(self._colors):
            w_frac = (self._weights[idx] / total) if idx < len(self._weights) else (1.0 / len(self._colors))
            seg_w = max(24.0, w_frac * inner_w)
            if idx == len(self._colors) - 1:
                seg_w = max(0.0, float(self.width() - 1) - x)
            seg = QRectF(x, 1.0, seg_w, h)
            qcol = QColor(int(col[0] * 255), int(col[1] * 255), int(col[2] * 255))
            painter.fillRect(seg, qcol)

            luma = 0.2126 * col[0] + 0.7152 * col[1] + 0.0722 * col[2]
            painter.setPen(QColor("#0f172a") if luma > 0.56 else QColor("#f8fafc"))
            if seg_w >= 46:
                painter.drawText(
                    seg,
                    Qt.AlignmentFlag.AlignCenter,
                    f"#{idx + 1} {int(w_frac * 100)}%",
                )
            x += seg_w

        painter.end()


class FixtureSwatchMonitor(QWidget):
    """Real-time stage-wash swatch cards showing live DMX output per fixture."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setMinimumHeight(88)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self._swatches: list[FixtureOutputState] = []

    def set_swatches(self, swatches: list[FixtureOutputState]) -> None:
        self._swatches = swatches
        self.update()

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.fillRect(self.rect(), QColor("#101318"))
        painter.setPen(QColor("#282e3b"))
        painter.drawRoundedRect(self.rect().adjusted(0, 0, -1, -1), 5, 5)

        if not self._swatches:
            painter.setPen(QColor("#64748b"))
            painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "No fixtures patched")
            painter.end()
            return

        n = len(self._swatches)
        pad = 8.0
        gap = 6.0
        avail_w = max(40.0, float(self.width()) - pad * 2.0 - gap * (n - 1))
        card_w = min(160.0, max(52.0, avail_w / n))
        card_h = float(self.height()) - pad * 2.0
        start_x = pad + max(0.0, (avail_w - card_w * n) * 0.5)

        title_f = QFont(self.font())
        title_f.setPointSize(9)
        title_f.setBold(True)
        meta_f = QFont(self.font())
        meta_f.setPointSize(8)

        for i, sw in enumerate(self._swatches):
            cx = start_x + i * (card_w + gap)
            if cx + card_w > self.width() - 4:
                break
            card = QRectF(cx, pad, card_w, card_h)
            painter.fillRect(card, QColor("#181c24"))
            painter.setPen(QColor("#2f3747"))
            painter.drawRoundedRect(card, 5, 5)

            # Live color beam swatch
            lamp_rect = QRectF(cx + 8, pad + 6, card_w - 16, card_h - 38)
            rgb = QColor(sw.r, sw.g, sw.b)
            # Soft glow halo when lit
            if sw.r + sw.g + sw.b > 30:
                glow = QColor(sw.r, sw.g, sw.b, 55)
                painter.fillRect(lamp_rect.adjusted(-3, -3, 3, 3), glow)
            painter.setBrush(rgb)
            painter.setPen(QColor("#334155"))
            painter.drawRoundedRect(lamp_rect, 4, 4)

            # Tiny W / A indicator chips inside top-right if active
            if sw.w > 2 or sw.a > 2:
                painter.setFont(meta_f)
                badge_text = ""
                if sw.w > 2:
                    badge_text += f"W{sw.w} "
                if sw.a > 2:
                    badge_text += f"A{sw.a}"
                painter.setPen(QColor("#f8fafc") if (sw.r + sw.g + sw.b) < 380 else QColor("#0f172a"))
                painter.drawText(
                    lamp_rect.adjusted(2, 2, -3, -2),
                    Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignRight,
                    badge_text.strip(),
                )

            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setFont(title_f)
            painter.setPen(QColor("#e2e8f0"))
            painter.drawText(
                QRectF(cx + 4, card.bottom() - 30, card_w - 8, 15),
                Qt.AlignmentFlag.AlignCenter,
                sw.name[:14],
            )
            painter.setFont(meta_f)
            painter.setPen(QColor("#94a3b8"))
            pct = int(round((sw.dimmer / 255.0) * 100))
            painter.drawText(
                QRectF(cx + 4, card.bottom() - 16, card_w - 8, 14),
                Qt.AlignmentFlag.AlignCenter,
                f"U{sw.universe}:{sw.address:03d} · {pct}%",
            )

        painter.end()


class DMXUniverseGrid(QWidget):
    """Compact 32x16 visual heatmap of all 512 DMX channels."""

    COLS = 32
    ROWS = 16

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setMinimumHeight(140)
        self.setMouseTracking(True)
        self._frame: bytes = bytes(512)

    def set_frame(self, dmx_frame: bytes) -> None:
        self._frame = dmx_frame if len(dmx_frame) == 512 else bytes(512)
        self.update()

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor("#0f1218"))
        w = float(self.width())
        h = float(self.height())
        cell_w = w / self.COLS
        cell_h = h / self.ROWS

        for ch in range(512):
            val = self._frame[ch]
            r = ch // self.COLS
            c = ch % self.COLS
            rect = QRectF(c * cell_w + 1, r * cell_h + 1, max(1.0, cell_w - 2), max(1.0, cell_h - 2))
            if val == 0:
                color = QColor("#1a1f29")
            else:
                # Cool slate -> electric cyan brightness ramp
                t = val / 255.0
                color = QColor(
                    int(20 + 40 * t),
                    int(50 + 150 * t),
                    int(80 + 170 * t),
                )
            painter.fillRect(rect, color)
        painter.end()

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        pos = event.position()
        c = int(pos.x() / max(1.0, self.width() / self.COLS))
        r = int(pos.y() / max(1.0, self.height() / self.ROWS))
        if 0 <= c < self.COLS and 0 <= r < self.ROWS:
            ch = r * self.COLS + c
            val = self._frame[ch]
            QToolTip.showText(event.globalPosition().toPoint(), f"DMX Ch {ch + 1:03d}: {val} ({int(val / 2.55)}%)")
