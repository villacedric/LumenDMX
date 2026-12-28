"""Custom visual preview widgets: intuitive zone canvas, palette strip, fixture swatches, DMX grid."""

from __future__ import annotations

import numpy as np
from PySide6.QtCore import QPoint, QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QContextMenuEvent, QFont, QImage, QLinearGradient, QMouseEvent, QPainter, QPen
from PySide6.QtWidgets import QSizePolicy, QToolTip, QWidget

from ..dmx_mapper import FixtureOutputState
from ..models import Zone
from .theme import accent, is_glass, surface


class VideoZoneCanvas(QWidget):
    """Displays the live frame with intuitive draggable/resizable rect & circle zones."""

    zonesChanged = Signal(list)  # Emits updated list[Zone]
    zoneSelected = Signal(str)  # Emits selected zone ID
    zoneContextMenuRequested = Signal(str, object)  # (zone_id or "", global QPoint)
    videoDropped = Signal(str)  # Emits local path when user drops a video file
    emptyClicked = Signal()  # Emits when user clicks the empty placeholder

    HANDLE_SIZE = 10.0

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setMinimumSize(420, 240)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setMouseTracking(True)
        self.setAcceptDrops(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

        self._qimage: QImage | None = None
        self._zones: list[Zone] = []
        self._zone_colors: dict[str, tuple[float, float, float]] = {}
        self._zone_fixtures: dict[str, list[str]] = {}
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

    def set_zone_fixtures(self, mapping: dict[str, list[str]]) -> None:
        self._zone_fixtures = mapping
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

    def _hit_zone(self, zone: Zone, zr: QRectF, pos: QPointF) -> bool:
        if not zr.contains(pos):
            return False
        if zone.shape == "circle":
            cx = zr.center().x()
            cy = zr.center().y()
            rx = max(1.0, zr.width() * 0.5)
            ry = max(1.0, zr.height() * 0.5)
            nx = (pos.x() - cx) / rx
            ny = (pos.y() - cy) / ry
            return (nx * nx + ny * ny) <= 1.08
        return True

    def _grip_rect(self, zone: Zone, zr: QRectF) -> QRectF:
        if zone.shape == "circle":
            # Place handle neatly along the bottom-right rim of the bounding box
            gx = zr.right() - self.HANDLE_SIZE
            gy = zr.bottom() - self.HANDLE_SIZE
        else:
            gx = zr.right() - self.HANDLE_SIZE
            gy = zr.bottom() - self.HANDLE_SIZE
        return QRectF(gx, gy, self.HANDLE_SIZE, self.HANDLE_SIZE)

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
        painter.fillRect(self.rect(), QColor("#0a0a0a"))

        vrect = self._compute_video_rect()
        self._video_rect = vrect

        if self._qimage is not None and not self._qimage.isNull():
            painter.drawImage(vrect, self._qimage)
        else:
            painter.fillRect(vrect, surface("#181818"))
            painter.setPen(QPen(accent(), 1.5, Qt.PenStyle.DashLine))
            painter.drawRoundedRect(vrect.adjusted(10, 10, -10, -10), 12, 12)
            painter.setPen(QColor("#ffffff"))
            f = QFont(self.font())
            f.setPointSize(14)
            f.setBold(True)
            painter.setFont(f)
            painter.drawText(
                vrect.adjusted(20, -24, -20, -24),
                Qt.AlignmentFlag.AlignCenter,
                "Drop a video or switch to Slides & Deck",
            )
            painter.setPen(QColor("#b3b3b3"))
            f2 = QFont(self.font())
            f2.setPointSize(10)
            painter.setFont(f2)
            painter.drawText(
                vrect.adjusted(20, 26, -20, 26),
                Qt.AlignmentFlag.AlignCenter,
                "Drag & drop an MP4/MOV file here, click to browse,\nor press 'Demo Video' below to test immediately",
            )

        if not self._show_overlays or not self._zones:
            painter.end()
            return

        label_font = QFont(self.font())
        label_font.setPointSize(9)
        label_font.setBold(True)
        sub_font = QFont(self.font())
        sub_font.setPointSize(8)

        for zone in self._zones:
            zr = self._zone_rect(zone, vrect)
            selected = zone.id == self._selected_zone_id
            col_f = self._zone_colors.get(zone.id, (0.11, 0.73, 0.33))
            sampled = QColor(
                int(max(0.0, min(1.0, col_f[0])) * 255),
                int(max(0.0, min(1.0, col_f[1])) * 255),
                int(max(0.0, min(1.0, col_f[2])) * 255),
            )

            # Projected color fill inside the zone shape
            fill = QColor(sampled)
            fill.setAlpha(68 if selected else 32)
            painter.setBrush(fill)

            border_color = accent() if selected else QColor(255, 255, 255, 175)
            pen = QPen(
                border_color,
                2.4 if selected else 1.25,
                Qt.PenStyle.SolidLine if selected else Qt.PenStyle.DashLine,
            )
            painter.setPen(pen)

            if zone.shape == "circle":
                painter.drawEllipse(zr)
            else:
                painter.drawRoundedRect(zr, 8, 8)

            # Selected zone: subtle dashed bounding hint for circle resize handle
            if selected and zone.shape == "circle":
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.setPen(QPen(accent(90), 1.0, Qt.PenStyle.DotLine))
                painter.drawRect(zr)

            # Top label pill (centered at top for circles, top-left for rectangles)
            fx_names = self._zone_fixtures.get(zone.id, [])
            label_str = zone.name
            if fx_names:
                label_str += f" ({len(fx_names)})"

            pill_w = min(zr.width() - 8, max(64.0, len(label_str) * 6.8 + 30.0))
            if zone.shape == "circle":
                pill_x = zr.center().x() - pill_w * 0.5
                pill_y = max(vrect.top() + 4, zr.top() + 8)
            else:
                pill_x = zr.x() + 6
                pill_y = zr.y() + 6
            pill = QRectF(pill_x, pill_y, pill_w, 20)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(18, 18, 18, 220))
            painter.drawRoundedRect(pill, 10, 10)

            # Projected color dot inside pill
            painter.setBrush(sampled)
            painter.drawEllipse(QRectF(pill.x() + 5, pill.y() + 5, 10, 10))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setFont(label_font)
            painter.setPen(QColor("#ffffff"))
            painter.drawText(
                pill.adjusted(19, 0, -5, 0),
                Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                label_str,
            )

            # Selected zone projected-color preview chip at bottom-center
            if selected and zr.height() >= 70 and zr.width() >= 90:
                chip = QRectF(zr.center().x() - 38, zr.bottom() - 26, 76, 18)
                painter.setPen(QPen(QColor(255, 255, 255, 140), 1.0))
                painter.setBrush(sampled)
                painter.drawRoundedRect(chip, 9, 9)
                luma = 0.2126 * col_f[0] + 0.7152 * col_f[1] + 0.0722 * col_f[2]
                painter.setFont(sub_font)
                painter.setPen(QColor("#000000") if luma > 0.55 else QColor("#ffffff"))
                painter.drawText(chip, Qt.AlignmentFlag.AlignCenter, sampled.name().upper())

            # Bottom-right resize grip
            grip = self._grip_rect(zone, zr)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(border_color)
            painter.drawRoundedRect(grip, 3, 3)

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
            grip = self._grip_rect(zone, zr).adjusted(-5, -5, 5, 5)
            if grip.contains(pos):
                self._selected_zone_id = zone.id
                self._drag_mode = "resize"
                self._drag_zone_idx = idx
                self._drag_start_norm = self._to_norm(pos)
                self._drag_orig_zone = zone.clamped()
                self.zoneSelected.emit(zone.id)
                self.update()
                return
            if self._hit_zone(zone, zr, pos):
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
            cursor = Qt.CursorShape.ArrowCursor
            if self._show_overlays:
                for zone in reversed(self._zones):
                    zr = self._zone_rect(zone, self._video_rect)
                    grip = self._grip_rect(zone, zr).adjusted(-5, -5, 5, 5)
                    if grip.contains(pos):
                        cursor = Qt.CursorShape.SizeFDiagCursor
                        break
                    if self._hit_zone(zone, zr, pos):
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
                shape=orig.shape,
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
                shape=orig.shape,
            ).clamped()

        self._zones[self._drag_zone_idx] = new_z
        self.zonesChanged.emit(list(self._zones))
        self.update()

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        self._drag_mode = None
        self._drag_zone_idx = -1
        self._drag_orig_zone = None
        self.setCursor(Qt.CursorShape.ArrowCursor)

    def contextMenuEvent(self, event: QContextMenuEvent) -> None:
        if not self._show_overlays:
            return
        if event.reason() == QContextMenuEvent.Reason.Keyboard:
            # Keyboard context menu opens at the currently selected zone center.
            target_id = self._selected_zone_id or ""
            global_pos = self.mapToGlobal(self.rect().center())
            for zone in self._zones:
                if zone.id == target_id:
                    zr = self._zone_rect(zone, self._compute_video_rect())
                    global_pos = self.mapToGlobal(zr.center().toPoint())
                    break
            self.zoneContextMenuRequested.emit(target_id, global_pos)
            event.accept()
            return

        pos = QPointF(event.pos())
        vrect = self._compute_video_rect()
        self._video_rect = vrect
        for idx in range(len(self._zones) - 1, -1, -1):
            zone = self._zones[idx]
            zr = self._zone_rect(zone, vrect)
            if self._hit_zone(zone, zr, pos):
                self._selected_zone_id = zone.id
                self.zoneSelected.emit(zone.id)
                self.update()
                self.zoneContextMenuRequested.emit(zone.id, event.globalPos())
                event.accept()
                return

        self.zoneContextMenuRequested.emit("", event.globalPos())
        event.accept()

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
    """Minimalist pill swatch strip displaying extracted dominant frame colors."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFixedHeight(30)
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
        painter.setBrush(surface("#181818"))
        painter.setPen(surface("#282828"))
        painter.drawRoundedRect(rect, 6, 6)

        if not self._colors:
            painter.setPen(QColor("#727272"))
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
            painter.setPen(QColor("#000000") if luma > 0.56 else QColor("#ffffff"))
            if seg_w >= 46:
                painter.drawText(
                    seg,
                    Qt.AlignmentFlag.AlignCenter,
                    f"#{idx + 1} · {int(w_frac * 100)}%",
                )
            x += seg_w

        painter.end()


class FixtureSwatchMonitor(QWidget):
    """Minimalist Spotify-card style fixture monitor showing live DMX output."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setMinimumHeight(92)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self._swatches: list[FixtureOutputState] = []

    def set_swatches(self, swatches: list[FixtureOutputState]) -> None:
        self._swatches = swatches
        self.update()

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setBrush(surface("#181818"))
        painter.setPen(surface("#262626"))
        glass = is_glass()
        if not glass:  # the glass look floats the tiles with no tray behind them
            painter.drawRoundedRect(self.rect().adjusted(0, 0, -1, -1), 8, 8)

        if not self._swatches:
            painter.setPen(QColor("#727272"))
            painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "No fixtures patched")
            painter.end()
            return

        n = len(self._swatches)
        pad = 8.0
        gap = 14.0 if is_glass() else 8.0
        avail_w = max(40.0, float(self.width()) - pad * 2.0 - gap * (n - 1))
        scale = max(1.0, min(1.7, self.height() / 110.0))  # bigger tiles on bigger screens
        card_w = min(172.0 * scale, max(54.0, avail_w / n))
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
            if glass:
                sheen = QLinearGradient(card.topLeft(), card.bottomRight())
                sheen.setColorAt(0.0, QColor(255, 255, 255, 45))
                sheen.setColorAt(1.0, QColor(255, 255, 255, 14))
                painter.setBrush(sheen)
                painter.setPen(QColor(255, 255, 255, 55))
            else:
                painter.setBrush(surface("#202020"))
                painter.setPen(surface("#2d2d2d"))
            painter.drawRoundedRect(card, 20 if glass else 7, 20 if glass else 7)

            lamp_rect = QRectF(cx + 8, pad + 7, card_w - 16, card_h - 40)
            rgb = QColor(sw.r, sw.g, sw.b)
            if sw.r + sw.g + sw.b > 30:
                glow = QColor(sw.r, sw.g, sw.b, 50)
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(glow)
                if glass:  # a wider, softer halo
                    glow.setAlpha(28)
                    painter.setBrush(glow)
                    for spread in (7, 5, 3):
                        painter.drawRoundedRect(lamp_rect.adjusted(-spread, -spread, spread, spread), 17, 17)
                else:
                    painter.drawRoundedRect(lamp_rect.adjusted(-2, -2, 2, 2), 6, 6)
            painter.setBrush(rgb)
            painter.setPen(QColor("#333333"))
            painter.drawRoundedRect(lamp_rect, 13 if glass else 5, 13 if glass else 5)

            if sw.w > 2 or sw.a > 2:
                painter.setFont(meta_f)
                badge_text = ""
                if sw.w > 2:
                    badge_text += f"W{sw.w} "
                if sw.a > 2:
                    badge_text += f"A{sw.a}"
                painter.setPen(QColor("#ffffff") if (sw.r + sw.g + sw.b) < 380 else QColor("#000000"))
                painter.drawText(
                    lamp_rect.adjusted(2, 2, -4, -2),
                    Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignRight,
                    badge_text.strip(),
                )

            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setFont(title_f)
            painter.setPen(QColor("#ffffff"))
            painter.drawText(
                QRectF(cx + 4, card.bottom() - 31, card_w - 8, 15),
                Qt.AlignmentFlag.AlignCenter,
                sw.name[:15],
            )
            painter.setFont(meta_f)
            painter.setPen(QColor("#b3b3b3"))
            pct = int(round((sw.dimmer / 255.0) * 100))
            painter.drawText(
                QRectF(cx + 4, card.bottom() - 17, card_w - 8, 14),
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
        self.setMinimumSize(320, 140)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setMouseTracking(True)
        self._frame: bytes = bytes(512)

    def set_frame(self, dmx_frame: bytes) -> None:
        self._frame = dmx_frame if len(dmx_frame) == 512 else bytes(512)
        self.update()

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.fillRect(self.rect(), surface("#121212"))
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
                color = QColor("#1d1d1d")
            elif is_glass():
                color = QColor(255, 255, 255, int(45 + 210 * val / 255.0))
            else:
                t = val / 255.0
                # Spotify emerald brightness ramp
                color = QColor(
                    int(16 + 15 * t),
                    int(55 + 145 * t),
                    int(35 + 65 * t),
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
