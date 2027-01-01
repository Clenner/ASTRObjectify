"""Designer for custom item slot types.

Draw the slot's outline on a grid with straight lines or curved lines.
Right-clicking a dead end turns it into a slotlet (the little dimple).  The
preview beside it shows how the drawn unit repeats along the slot.

The grid has no edge: scroll to zoom out and drag with the middle mouse
button (or hold Space and drag) to move around, so a slot can be as big as
needed.  Paste Shape stamps a ready-made slot (Medium to Extra Large, or one
of this mod's own slot types) onto the grid; click again to stamp more.

The "Choose where (slot number) fits" button opens a small dropdown where the
person picks an item size and then clicks slotlets to say where items of that
size fit: one slotlet for Small (T1), pairs for Medium (T2), groups of four
for Large (T3) and groups of eight for Extra Large (T4).  A size with no spots
chosen can't fit there.
"""
import math

import core
import theme

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import (QColor, QFont, QPainter, QPainterPath,
                           QPainterPathStroker, QPen, QPixmap, QPolygonF)
from PySide6.QtWidgets import (
    QButtonGroup, QDialog, QDialogButtonBox, QHBoxLayout, QLabel,
    QMenu, QMessageBox, QPushButton, QVBoxLayout, QWidget,
)

GRID = core.SLOT_GRID
REPEATS = 3
MIN_ZOOM = 0.04
MAX_ZOOM = 8.0
MAX_CURVE_POINTS = 4096


def _smooth_path(points, origin: QPointF, cell: float, scale: float = 1.0):
    """A painter path through grid points: straight for two, curved beyond."""
    path = QPainterPath()

    def at(point):
        return QPointF(origin.x() + point[0] * cell * scale,
                       origin.y() + point[1] * cell * scale)

    if not points:
        return path
    path.moveTo(at(points[0]))
    if len(points) == 2:
        path.lineTo(at(points[1]))
        return path
    for index in range(1, len(points) - 1):
        middle = QPointF((at(points[index]).x() + at(points[index + 1]).x()) / 2,
                         (at(points[index]).y() + at(points[index + 1]).y()) / 2)
        path.quadTo(at(points[index]), middle)
    path.lineTo(at(points[-1]))
    return path


def _draw_slot_pattern(painter: QPainter, strokes, slotlets, origin: QPointF,
                       cell: float, scale: float = 1.0,
                       color: str = "#7fd6ff") -> None:
    for stroke in strokes:
        painter.setBrush(Qt.NoBrush)
        painter.setPen(QPen(QColor(color), max(2.0, cell * scale * 0.14),
                            Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        painter.drawPath(_smooth_path(stroke, origin, cell, scale))
    radius = max(2.6, cell * scale * 0.20)
    for point in slotlets:
        center = QPointF(origin.x() + point[0] * cell * scale,
                         origin.y() + point[1] * cell * scale)
        painter.setPen(QPen(QColor("#ff5a5a"), 2.0))
        painter.setBrush(QColor("#2a0f12"))
        painter.drawEllipse(center, radius, radius)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor("#ff8a7a"))
        painter.drawEllipse(center, radius * 0.42, radius * 0.42)


def slot_preview_pixmap(entry: dict, size: int = 64) -> QPixmap:
    """A little pad showing a slot type's own drawing, for its mod tile."""
    strokes = entry.get("strokes") or []
    slotlets = entry.get("slotlets") or []
    bounds = core.slot_shape_bounds({"strokes": strokes,
                                     "slotlets": slotlets})
    if bounds is None:
        return QPixmap()
    pixmap = QPixmap(size, size)
    pixmap.fill(Qt.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.Antialiasing)
    painter.setPen(QPen(QColor("#7fd6ff"), max(1.5, size * 0.035)))
    painter.setBrush(QColor(20, 34, 58, 230))
    painter.drawRoundedRect(QRectF(1, 1, size - 2, size - 2),
                            size * 0.18, size * 0.18)
    margin = size * 0.10
    room = size - 2 * margin
    min_x, min_y, max_x, max_y = bounds
    span = max(1, max_x - min_x, max_y - min_y)
    cell = room / span
    mid_x = (min_x + max_x) / 2.0
    mid_y = (min_y + max_y) / 2.0
    origin = QPointF(size / 2.0 - mid_x * cell,
                     size / 2.0 - mid_y * cell)
    _draw_slot_pattern(painter, strokes, slotlets, origin, cell, 1.0,
                       color="#9fe8ff")
    painter.end()
    return pixmap


class SlotCanvas(QWidget):
    """The zoomable grid the slot outline is drawn on."""

    changed = Signal()
    paste_stopped = Signal()

    def __init__(self, strokes=None, slotlets=None, parent=None):
        super().__init__(parent)
        self.strokes = [[list(p) for p in stroke]
                        for stroke in (strokes or [])]
        self.slotlets = [list(p) for p in (slotlets or [])]
        self.fits = {tier: [] for tier in core.SLOT_FIT_TIERS}
        self.fits_defined = False
        self.fits_mode = None
        # A game slot's own spots. They can only be turned on and off, and
        # the drawing stays as it is.
        self.spots = None
        self._pending = []
        self.tool = "line"
        self._start = None
        self._drawing = None
        self._hover = None
        self.zoom = 1.0
        self.pan = QPointF(0.0, 0.0)
        self.paste_shape = None
        self.paste_name = ""
        self._paste_at = None
        self._pan_anchor = None
        self._pan_start = None
        self._pan_button = None
        self._space_down = False
        self.setMouseTracking(True)
        self.setMinimumSize(300, 300)
        self.setFocusPolicy(Qt.StrongFocus)

    def set_tool(self, tool: str) -> None:
        self.tool = tool if tool in ("curve", "delete") else "line"
        self._hover = None
        self.update()

    def _load_fits(self, fits) -> None:
        """Fill self.fits from saved slot data (already-cleaned or raw)."""
        self.fits = {tier: [] for tier in core.SLOT_FIT_TIERS}
        self._pending = []
        if not isinstance(fits, dict):
            return
        pool = {tuple(point) for point in self.slotlets}
        for tier in core.SLOT_FIT_TIERS:
            size = core.SLOT_FIT_SLOTLETS[tier]
            groups = []
            for raw in fits.get(f"t{tier}") or []:
                if not isinstance(raw, (list, tuple)):
                    continue
                points = []
                for item in raw:
                    try:
                        xy = [int(round(float(item[0]))),
                              int(round(float(item[1])))]
                    except (TypeError, ValueError, IndexError):
                        continue
                    if tuple(xy) in pool and xy not in points:
                        points.append(xy)
                if len(points) == size:
                    groups.append(points)
            self.fits[tier] = groups

    def set_fits(self, fits) -> None:
        """Load the chosen fit spots from saved slot data."""
        self.fits_defined = isinstance(fits, dict)
        self._load_fits(fits if self.fits_defined else None)
        self.update()

    def fits_data(self) -> dict:
        """The chosen fit spots, ready to be saved."""
        return {f"t{tier}": [[list(point) for point in group]
                             for group in self.fits[tier]]
                for tier in core.SLOT_FIT_TIERS}

    def set_fits_mode(self, tier) -> None:
        """Choose which item size slotlet clicks are for (None to stop)."""
        tier = tier if tier in core.SLOT_FIT_TIERS else None
        if tier is not None and self.paste_shape is not None:
            self.stop_paste()
        self.fits_mode = tier
        self._pending = []
        self.update()

    def clear_fits(self, tier=None) -> None:
        """Pick "none" for one item size, or for every size."""
        self.fits_defined = True
        if tier in core.SLOT_FIT_TIERS:
            self.fits[tier] = []
        else:
            self.fits = {t: [] for t in core.SLOT_FIT_TIERS}
        self._pending = []
        self.changed.emit()
        self.update()

    def clear(self) -> None:
        self.strokes = []
        self.slotlets = []
        self.fits = {tier: [] for tier in core.SLOT_FIT_TIERS}
        self.fits_defined = False
        self._pending = []
        self._drawing = None
        self.changed.emit()
        self.update()

    def shape_data(self) -> dict:
        return {"strokes": [[list(p) for p in stroke]
                            for stroke in self.strokes],
                "slotlets": [list(p) for p in self.slotlets]}

    # ---- pasting shapes ----------------------------------------------
    def start_paste(self, shape) -> None:
        """Get ready to stamp copies of a ready-made shape onto the grid."""
        cleaned = core._clean_slot_shape(shape)
        self.paste_shape = cleaned
        self.paste_name = str(shape.get("name") or "Shape")
        self._paste_at = None
        self._drawing = None
        self._start = None
        self.update()

    def stop_paste(self) -> None:
        """Stop stamping shapes (right-click, Esc or the Done button)."""
        if self.paste_shape is None:
            return
        self.paste_shape = None
        self.paste_name = ""
        self._paste_at = None
        self.update()
        self.paste_stopped.emit()

    def paste_at(self, point) -> None:
        """Stamp the paste shape with its top-left corner at ``point``."""
        if self.paste_shape is None or point is None:
            return
        base = self.shape_data()
        if self.fits_defined:
            base["fits"] = self.fits_data()
        merged = core.merge_slot_shape(base, self.paste_shape, at=point)
        self.strokes = merged["strokes"]
        self.slotlets = merged["slotlets"]
        self._pending = []
        if "fits" in merged:
            self._load_fits(merged["fits"])
            self.fits_defined = True
        else:
            self.fits = {tier: [] for tier in core.SLOT_FIT_TIERS}
            self.fits_defined = False
        self.changed.emit()
        self.update()

    def _ghost_shape(self):
        if self.paste_shape is None or self._paste_at is None:
            return None
        return core.slot_shape_at(self.paste_shape, self._paste_at[0],
                                  self._paste_at[1])

    # ---- geometry ----------------------------------------------------
    def _margin(self) -> float:
        return 14.0

    def _cell(self) -> float:
        """One design square at normal (100%) zoom, in screen pixels."""
        room = min(self.width(), self.height()) - 2 * self._margin()
        return max(8.0, room / GRID)

    def _step(self) -> float:
        """One design square in screen pixels at the current zoom."""
        return self._cell() * self.zoom

    def _origin(self) -> QPointF:
        margin = self._margin()
        return QPointF(margin + self.pan.x(), margin + self.pan.y())

    def _at(self, point) -> QPointF:
        origin = self._origin()
        step = self._step()
        return QPointF(origin.x() + point[0] * step,
                       origin.y() + point[1] * step)

    def _grid_at(self, pos):
        """The nearest whole grid point to the mouse (the grid has no edge)."""
        step = self._step()
        origin = self._origin()
        gx = round((pos.x() - origin.x()) / step)
        gy = round((pos.y() - origin.y()) / step)
        center_x = origin.x() + gx * step
        center_y = origin.y() + gy * step
        if math.hypot(pos.x() - center_x, pos.y() - center_y) > max(
                step * 0.7, 2.5):
            return None
        return [int(gx), int(gy)]

    # ---- view (zoom and pan) -----------------------------------------
    def set_view(self, zoom: float, pan=None) -> None:
        """Set the zoom (1 = normal) and optionally shift the view."""
        self.zoom = max(MIN_ZOOM, min(MAX_ZOOM, float(zoom)))
        if pan is not None:
            self.pan = QPointF(pan)
        self.update()

    def zoom_by(self, factor: float, anchor=None) -> None:
        """Zoom in or out, keeping the grid point under ``anchor`` still."""
        if anchor is None:
            anchor = QPointF(self.width() / 2.0, self.height() / 2.0)
        new_zoom = max(MIN_ZOOM, min(MAX_ZOOM, self.zoom * float(factor)))
        if abs(new_zoom - self.zoom) < 1e-9:
            return
        old_step = self._step()
        origin = self._origin()
        gx = (anchor.x() - origin.x()) / old_step
        gy = (anchor.y() - origin.y()) / old_step
        new_step = self._cell() * new_zoom
        margin = self._margin()
        self.zoom = new_zoom
        self.pan = QPointF(anchor.x() - gx * new_step - margin,
                           anchor.y() - gy * new_step - margin)
        self.update()

    def zoom_in(self) -> None:
        self.zoom_by(1.25)

    def zoom_out(self) -> None:
        self.zoom_by(1.0 / 1.25)

    def fit_view(self) -> None:
        """Zoom and move so everything drawn fits inside the canvas."""
        bounds = core.slot_shape_bounds(self.shape_data())
        if bounds is None:
            self.zoom = 1.0
            self.pan = QPointF(0.0, 0.0)
            self.update()
            return
        min_x, min_y, max_x, max_y = bounds
        pad = 1.5
        span_x = max(2.0, (max_x - min_x) + 2 * pad)
        span_y = max(2.0, (max_y - min_y) + 2 * pad)
        margin = self._margin()
        room_w = max(20.0, self.width() - 2 * margin)
        room_h = max(20.0, self.height() - 2 * margin)
        base = self._cell()
        new_zoom = min(room_w / (span_x * base), room_h / (span_y * base))
        new_zoom = max(MIN_ZOOM, min(MAX_ZOOM, new_zoom))
        new_step = base * new_zoom
        mid_x = (min_x + max_x) / 2.0
        mid_y = (min_y + max_y) / 2.0
        self.zoom = new_zoom
        self.pan = QPointF(self.width() / 2.0 - mid_x * new_step - margin,
                           self.height() / 2.0 - mid_y * new_step - margin)
        self.update()

    def wheelEvent(self, event):
        delta = event.angleDelta().y()
        if not delta:
            return
        self.zoom_by(1.15 ** (delta / 120.0), anchor=event.position())
        event.accept()

    def _dead_end_at(self, pos):
        """The nearest stroke endpoint or slotlet to the mouse."""
        best = None
        best_distance = max(self._step() * 0.8, 10.0)
        candidates = [stroke[-1] for stroke in self.strokes if stroke]
        candidates += [stroke[0] for stroke in self.strokes if stroke]
        candidates += self.slotlets
        for point in candidates:
            here = self._at(point)
            distance = math.hypot(here.x() - pos.x(), here.y() - pos.y())
            if distance <= best_distance:
                best, best_distance = point, distance
        return best

    def _line_at(self, pos):
        """Which drawn line is under the mouse (its number), if any."""
        origin, step = self._origin(), self._step()
        reach = QPainterPathStroker()
        reach.setWidth(max(14.0, step * 0.5))
        for index in reversed(range(len(self.strokes))):
            path = _smooth_path(self.strokes[index], origin, step)
            if reach.createStroke(path).contains(pos):
                return index
        return None

    def delete_line(self, index: int) -> None:
        """Delete one line, and its slotlets if no other line needs them."""
        gone = self.strokes.pop(index)
        ends = [list(point) for stroke in self.strokes
                for point in (stroke[0], stroke[-1])]
        for point in (list(gone[0]), list(gone[-1])):
            if point in self.slotlets and point not in ends:
                self.slotlets.remove(point)
                self._drop_fits_with(point)
        self._hover = None
        self.changed.emit()
        self.update()

    def _delete_at(self, pos) -> None:
        line = self._line_at(pos)
        if line is not None:
            self.delete_line(line)
            return
        point = self._slotlet_at(pos)
        if point is not None:
            self._toggle_slotlet(point)

    def _slotlet_at(self, pos):
        """The drawn slotlet under the mouse, if any."""
        best = None
        best_distance = max(self._step() * 0.55, 9.0)
        for point in self.slotlets:
            here = self._at(point)
            distance = math.hypot(here.x() - pos.x(), here.y() - pos.y())
            if distance <= best_distance:
                best, best_distance = list(point), distance
        return best

    def _spot_at(self, pos):
        """The game slot's spot under the mouse, by its middle or slotlets."""
        best, nearest = None, max(self._step() * 2, 16.0)
        for spot in self.spots[f"t{self.fits_mode}"]:
            places = [self._at(point) for point in spot]
            middle = sum(places, QPointF()) / len(places)
            for place in (middle, *places):
                away = math.hypot(place.x() - pos.x(), place.y() - pos.y())
                if away <= nearest:
                    best, nearest = spot, away
        return best

    def _click_spot(self, pos) -> None:
        """Turn one of a game slot's own spots off or on."""
        spot = self._spot_at(pos)
        if spot is None:
            return
        on = self.fits[self.fits_mode]
        if spot in on:
            on.remove(spot)
        else:
            on.append([list(point) for point in spot])
        self.changed.emit()
        self.update()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self.spots is not None:
            self.fit_view()

    def _toggle_slotlet(self, point) -> None:
        for existing in self.slotlets:
            if existing == point:
                self.slotlets.remove(existing)
                self._drop_fits_with(point)
                break
        else:
            self.slotlets.append(list(point))
        self.changed.emit()
        self.update()

    def _drop_fits_with(self, point) -> None:
        """Forget fit spots that used a slotlet that is no longer drawn."""
        for tier in core.SLOT_FIT_TIERS:
            self.fits[tier] = [group for group in self.fits[tier]
                               if list(point) not in group]
        self._pending = [p for p in self._pending if p != list(point)]

    def _add_fit_group(self, tier, group) -> None:
        self.fits[tier].append([list(point) for point in group])
        here = {tuple(point) for point in group}
        for other in core.SLOT_FIT_TIERS:
            if other == tier:
                continue
            kept = []
            for saved in self.fits[other]:
                keys = {tuple(point) for point in saved}
                if keys & here and not (keys <= here or here <= keys):
                    continue
                kept.append(saved)
            self.fits[other] = kept

    def _click_fit(self, point) -> None:
        """One click on a slotlet while choosing where a size fits."""
        tier = self.fits_mode
        if tier is None:
            return
        self.fits_defined = True
        size = core.SLOT_FIT_SLOTLETS[tier]
        point = list(point)
        if point in self._pending:
            self._pending.remove(point)
        else:
            group = next((saved for saved in self.fits[tier]
                          if point in saved), None)
            if group is not None:
                self.fits[tier].remove(group)
            else:
                self._pending.append(point)
                if len(self._pending) == size:
                    done = list(self._pending)
                    self._pending = []
                    self._add_fit_group(tier, done)
        self.changed.emit()
        self.update()

    # ---- mouse and keys ----------------------------------------------
    def _begin_pan(self, pos, button) -> None:
        self._pan_anchor = QPointF(pos)
        self._pan_start = QPointF(self.pan)
        self._pan_button = button
        self.setCursor(Qt.ClosedHandCursor)

    def _end_pan(self) -> None:
        self._pan_anchor = None
        self._pan_start = None
        self._pan_button = None
        self.setCursor(Qt.OpenHandCursor if self._space_down
                       else Qt.ArrowCursor)

    def mousePressEvent(self, event):
        pos = event.position()
        if event.button() == Qt.MiddleButton or (
                event.button() == Qt.LeftButton and self._space_down):
            self._begin_pan(pos, event.button())
            return
        if event.button() == Qt.LeftButton and self.paste_shape is not None:
            point = self._grid_at(pos)
            if point is not None:
                self.paste_at(point)
            return
        if event.button() == Qt.RightButton:
            if self.paste_shape is not None:
                self.stop_paste()
                return
            if self.fits_mode is not None or self.spots is not None:
                return
            point = self._dead_end_at(pos)
            line = self._line_at(pos)
            if point is not None:
                self._toggle_slotlet(point)
            elif line is not None:
                self.delete_line(line)
            return
        if event.button() != Qt.LeftButton:
            return
        if self.fits_mode is not None and self.spots is not None:
            self._click_spot(pos)
            return
        if self.fits_mode is not None:
            point = self._slotlet_at(pos)
            if point is not None:
                self._click_fit(point)
            return
        if self.spots is not None:
            return
        if self.tool == "delete":
            self._delete_at(pos)
            return
        point = self._grid_at(pos)
        if point is None:
            return
        self._start = point
        self._drawing = [list(point)]
        self.update()

    def mouseMoveEvent(self, event):
        pos = event.position()
        if self._pan_anchor is not None:
            delta = pos - self._pan_anchor
            self.pan = QPointF(self._pan_start.x() + delta.x(),
                               self._pan_start.y() + delta.y())
            self.update()
            return
        if self.paste_shape is not None:
            self._paste_at = self._grid_at(pos)
            self.update()
            return
        if self.tool == "delete" and self.fits_mode is None:
            line = self._line_at(pos)
            if line != self._hover:
                self._hover = line
                self.update()
            return
        if self._drawing is None:
            return
        point = self._grid_at(pos)
        if point is None:
            return
        if self.tool == "line":
            self._drawing = [list(self._start), list(point)]
        elif point != self._drawing[-1]:
            self._drawing.append(list(point))
            if len(self._drawing) > MAX_CURVE_POINTS:
                del self._drawing[2:-1]
        self.update()

    def mouseReleaseEvent(self, event):
        if self._pan_anchor is not None and event.button() == self._pan_button:
            self._end_pan()
            return
        if event.button() != Qt.LeftButton or self._drawing is None:
            return
        stroke = self._drawing
        self._drawing = None
        self._start = None
        if len(stroke) >= 2 and stroke[0] != stroke[-1]:
            self.strokes.append(stroke)
            self.changed.emit()
        self.update()

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Escape and self.paste_shape is not None:
            self.stop_paste()
            event.accept()
            return
        if event.key() == Qt.Key_Space and not event.isAutoRepeat():
            self._space_down = True
            if self._pan_anchor is None:
                self.setCursor(Qt.OpenHandCursor)
            event.accept()
            return
        super().keyPressEvent(event)

    def keyReleaseEvent(self, event):
        if event.key() == Qt.Key_Space and not event.isAutoRepeat():
            self._space_down = False
            if self._pan_anchor is None:
                self.setCursor(Qt.ArrowCursor)
            event.accept()
            return
        super().keyReleaseEvent(event)

    # ---- painting ----------------------------------------------------
    def _paint_fit_group(self, painter: QPainter, group, tier: int,
                         active: bool, off: bool = False) -> None:
        cell = self._step()
        color = QColor(theme.drawn(
            "#ff5a5a" if off else core.SLOT_FIT_COLORS[tier]))
        pen = QPen(color, 2.4 if active else 1.6,
                   Qt.SolidLine if active else Qt.DashLine)
        if not active:
            color.setAlpha(110)
            pen.setColor(color)
        centers = [self._at(point) for point in group]
        cx = sum(c.x() for c in centers) / len(centers)
        cy = sum(c.y() for c in centers) / len(centers)
        middle = QPointF(cx, cy)
        fill = QColor(color)
        fill.setAlpha(70 if active else 32)
        painter.setPen(pen)
        if len(centers) == 1:
            painter.setBrush(fill)
            painter.drawEllipse(centers[0], cell * 0.42, cell * 0.42)
        elif len(centers) == 2:
            wide = QPen(fill, max(2.0, cell * 0.36), Qt.SolidLine,
                        Qt.RoundCap)
            painter.setPen(wide)
            painter.drawLine(centers[0], centers[1])
            painter.setPen(pen)
            painter.setBrush(Qt.NoBrush)
            painter.drawEllipse(centers[0], cell * 0.30, cell * 0.30)
            painter.drawEllipse(centers[1], cell * 0.30, cell * 0.30)
        else:
            gx = sum(p[0] for p in group) / len(group)
            gy = sum(p[1] for p in group) / len(group)
            ordered = sorted(
                group,
                key=lambda p: math.atan2(p[1] - gy, p[0] - gx))
            polygon = QPolygonF([self._at(point) for point in ordered])
            painter.setBrush(fill)
            painter.drawPolygon(polygon)
        # The spot's middle: where the item itself sits.
        radius = max(3.0, min(5.2, cell * 0.3))
        painter.setPen(QPen(QColor("#ffffff"), 1.6))
        painter.setBrush(color)
        painter.drawEllipse(middle, radius, radius)
        painter.setPen(QPen(color))
        painter.setFont(QFont("Segoe UI", 8, QFont.Bold))
        painter.drawText(QPointF(middle.x() + 7, middle.y() - 6),
                         "Off" if off else
                         f"T{tier}" if self.spots is None else "On")

    def _paint_fits(self, painter: QPainter) -> None:
        active = self.fits_mode
        if active is None:
            return                      # Only the drawing itself is shown.
        if self.spots is not None:
            for spot in self.spots[f"t{active}"]:
                self._paint_fit_group(painter, spot, active, True,
                                      off=spot not in self.fits[active])
            return
        # The size being chosen is drawn on top of the other sizes.
        order = [tier for tier in core.SLOT_FIT_TIERS
                 if tier != active]
        if active in core.SLOT_FIT_TIERS:
            order.append(active)
        for tier in order:
            for group in self.fits[tier]:
                self._paint_fit_group(painter, group, tier, tier == active)
        if active is not None and self._pending:
            cell = self._step()
            color = QColor(theme.drawn("#ffd166"))
            centers = [self._at(point) for point in self._pending]
            pen = QPen(color, 2.4)
            painter.setPen(pen)
            painter.setBrush(Qt.NoBrush)
            if len(centers) > 1:
                painter.drawPolyline(QPolygonF(centers))
            for center in centers:
                painter.setBrush(QColor(255, 209, 102, 60))
                painter.drawEllipse(center, cell * 0.34, cell * 0.34)
            if len(centers) > 1:
                middle = QPointF(sum(c.x() for c in centers) / len(centers),
                                 sum(c.y() for c in centers) / len(centers))
                painter.setPen(QPen(QColor("#ffffff"), 1.2))
                painter.setBrush(color)
                painter.drawEllipse(middle, 3.2, 3.2)

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.fillRect(self.rect(), QColor(theme.by_mode("#101d38", "#f6f8fc")))
        painter.setPen(QPen(QColor(theme.by_mode("#2b3f68", "#b4c0d6")), 1.5))
        painter.setBrush(Qt.NoBrush)
        painter.drawRect(QRectF(self.rect()).adjusted(1, 1, -1, -1))
        step = self._step()
        origin = self._origin()
        if step >= 3.0:
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(theme.by_mode("#33476f", "#b9c4d8")))
            left = math.floor((0.0 - origin.x()) / step)
            right = math.ceil((self.width() - origin.x()) / step)
            top = math.floor((0.0 - origin.y()) / step)
            bottom = math.ceil((self.height() - origin.y()) / step)
            for gx in range(left, right + 1):
                for gy in range(top, bottom + 1):
                    painter.drawEllipse(self._at((gx, gy)), 1.8, 1.8)
            painter.setBrush(QColor(theme.by_mode("#5b7ab0", "#6f86ae")))
            painter.drawEllipse(self._at((0, 0)), 2.6, 2.6)
        _draw_slot_pattern(painter, self.strokes, self.slotlets, origin, step,
                           color=theme.drawn("#7fd6ff"))
        if self._hover is not None and self._hover < len(self.strokes):
            _draw_slot_pattern(painter, [self.strokes[self._hover]], [],
                               origin, step, color=theme.drawn("#ff5a5a"))
        self._paint_fits(painter)
        ghost = self._ghost_shape()
        if ghost is not None:
            _draw_slot_pattern(painter, ghost["strokes"], ghost["slotlets"],
                               origin, step, color=theme.drawn("#8fe3a8"))
        if self._drawing:
            _draw_slot_pattern(painter, [self._drawing], [], origin, step,
                               color=theme.drawn("#ffd166"))
        painter.setPen(QPen(QColor(theme.by_mode("#8ea2c6", "#56627a"))))
        painter.setFont(QFont("Segoe UI", 8))
        painter.drawText(QRectF(4, self.height() - 18, self.width() - 8, 16),
                         Qt.AlignHCenter, self.help_words())
        painter.end()

    def help_words(self) -> str:
        """What to do next, shown at the bottom of the grid."""
        if self.spots is not None:
            words = ("Click a spot to turn it off or on."
                     if self.fits_mode is not None else
                     "Press Choose What Fits to begin.")
        elif self.fits_mode is not None:
            tier = self.fits_mode
            size = core.SLOT_FIT_SLOTLETS[tier]
            picked = len(self._pending)
            if picked:
                words = (f"{core.SLOT_FIT_NAMES[tier]}: picked {picked} "
                         f"of {size} slotlets")
            else:
                word = "slotlet" if size == 1 else "slotlets"
                words = (f"{core.SLOT_FIT_NAMES[tier]}: click {size} "
                         f"{word} for a spot")
        elif self.paste_shape is not None:
            words = (f"Click to paste {self.paste_name}. "
                     "Right-click or Esc when done.")
        elif self.tool == "delete":
            words = "Click a line to delete it."
        else:
            words = ("Drag to draw a line, or press Paste Shape to start "
                     "with a ready-made slot."
                     if not self.strokes and not self.slotlets else
                     "Right-click the end of a line to add a slotlet. "
                     "Scroll to zoom, hold the wheel to move.")
        return words


class SlotPreview(QWidget):
    """Shows the drawn unit repeating along a slot."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.strokes = []
        self.slotlets = []
        self.setMinimumSize(220, 130)

    def set_shape(self, strokes, slotlets) -> None:
        self.strokes = [[list(p) for p in stroke] for stroke in strokes]
        self.slotlets = [list(p) for p in slotlets]
        self.update()

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.fillRect(self.rect(), QColor(theme.by_mode("#0c1528", "#f6f8fc")))
        painter.setPen(QPen(QColor(theme.by_mode("#2b3f68", "#b4c0d6")), 1.5))
        painter.drawRect(QRectF(self.rect()).adjusted(1, 1, -1, -1))
        bounds = core.slot_shape_bounds({"strokes": self.strokes,
                                         "slotlets": self.slotlets})
        if bounds is None:
            bounds = (0, 0, GRID, GRID)
        min_x, min_y, max_x, max_y = bounds
        span_x = max(1, max_x - min_x)
        span_y = max(1, max_y - min_y)
        margin = 10.0
        room_w = (self.width() - 2 * margin) / REPEATS
        room_h = self.height() - 2 * margin
        cell = max(2.0, 0.9 * min(room_w / span_x, room_h / span_y))
        mid_x = (min_x + max_x) / 2.0
        mid_y = (min_y + max_y) / 2.0
        for copy in range(REPEATS):
            cx = margin + copy * room_w + room_w / 2.0
            cy = margin + room_h / 2.0
            origin = QPointF(cx - mid_x * cell, cy - mid_y * cell)
            _draw_slot_pattern(painter, self.strokes, self.slotlets,
                               origin, cell,
                               color=theme.drawn(
                                   "#7fd6ff" if copy != 1 else "#a9e6ff"))
        painter.end()


class SlotDesignerDialog(QDialog):
    """Designs one custom slot type: its outline, slotlets and fit spots."""

    def __init__(self, slot: dict | None = None, parent=None,
                 slot_types=None):
        super().__init__(parent)
        self.setWindowFlags(
            self.windowFlags()
            | Qt.WindowMinMaxButtonsHint
            | Qt.WindowSystemMenuHint
            | Qt.WindowCloseButtonHint)
        self.resize(840, 540)
        self.slot = dict(slot or {})
        self.setWindowTitle(self.slot.get("name") or "New Slot")
        self.slot_types = list(slot_types or [])
        self.fits_defined = "fits" in self.slot
        self.active_tier = None
        self.active_paste = None
        self.result_slot = None
        self.deleted = False
        self.back_to_normal = False
        # Only the game's own slots come with the spots they can have.
        self.game_slot = "spots" in self.slot
        layout = QVBoxLayout(self)
        title = QLabel(self.windowTitle())
        title.setObjectName("title")
        layout.addWidget(title)
        if self.game_slot:
            everywhere = QLabel("This changes the slot everywhere in the "
                                "game: on platforms, rovers and machines.")
            everywhere.setObjectName("detailHint")
            everywhere.setWordWrap(True)
            layout.addWidget(everywhere)
        self.steps_label = theme.Explanation(
            "1. Press Choose What Fits and pick an item size.   "
            "2. Click a spot to turn it off or on."
            if self.game_slot else
            "1. Drag on the grid to draw lines, or use Paste Shape.   "
            "2. Right-click the end of a line to put a slotlet there. Items "
            "snap onto slotlets.   "
            "3. Press the Choose where button to say which item sizes fit.")
        layout.addWidget(self.steps_label)

        tools = QHBoxLayout()
        self.line_btn = QPushButton("Straight Line")
        self.line_btn.setCheckable(True)
        self.line_btn.setChecked(True)
        self.curve_btn = QPushButton("Curved Line")
        self.curve_btn.setCheckable(True)
        self.tool_group = QButtonGroup(self)
        self.tool_group.setExclusive(True)
        self.tool_group.addButton(self.line_btn)
        self.tool_group.addButton(self.curve_btn)
        self.delete_line_btn = QPushButton("Delete Line")
        self.delete_line_btn.setCheckable(True)
        self.tool_group.addButton(self.delete_line_btn)
        self.clear_btn = QPushButton("Clear")
        tools.addWidget(self.line_btn)
        tools.addWidget(self.curve_btn)
        tools.addWidget(self.delete_line_btn)
        tools.addSpacing(12)
        tools.addWidget(self.clear_btn)
        tools.addStretch(1)
        self.paste_menu = QMenu(self)
        self.paste_button = QPushButton("Paste Shape")
        self.paste_button.setMenu(self.paste_menu)
        self.paste_button.setToolTip(
            "Stamp a ready-made slot shape onto the grid")
        tools.addWidget(self.paste_button)
        self.fits_menu = QMenu(self)
        self.fits_button = QPushButton()
        self.fits_button.setMenu(self.fits_menu)
        tools.addWidget(self.fits_button)
        layout.addLayout(tools)

        self.fits_bar = QWidget(self)
        fits_row = QHBoxLayout(self.fits_bar)
        fits_row.setContentsMargins(0, 0, 0, 0)
        self.fits_label = QLabel()
        self.fits_label.setObjectName("detailHint")
        self.fits_label.setWordWrap(True)
        fits_row.addWidget(self.fits_label, 1)
        self.none_fits_btn = QPushButton("None - can't fit")
        self.done_fits_btn = QPushButton("Done")
        fits_row.addWidget(self.none_fits_btn)
        fits_row.addWidget(self.done_fits_btn)
        self.fits_bar.setVisible(False)
        layout.addWidget(self.fits_bar)

        self.paste_bar = QWidget(self)
        paste_row = QHBoxLayout(self.paste_bar)
        paste_row.setContentsMargins(0, 0, 0, 0)
        self.paste_label = QLabel()
        self.paste_label.setObjectName("detailHint")
        self.paste_label.setWordWrap(True)
        paste_row.addWidget(self.paste_label, 1)
        self.done_paste_btn = QPushButton("Done Pasting")
        paste_row.addWidget(self.done_paste_btn)
        self.paste_bar.setVisible(False)
        layout.addWidget(self.paste_bar)

        body = QHBoxLayout()
        self.canvas = SlotCanvas(self.slot.get("strokes"),
                                 self.slot.get("slotlets"))
        if self.fits_defined:
            self.canvas.set_fits(self.slot.get("fits"))
        if self.game_slot:
            self.canvas.spots = self.slot["spots"]
        body.addWidget(self.canvas, 3)
        side = QVBoxLayout()
        preview_title = QLabel("Repeats like this:")
        preview_title.setObjectName("detailHint")
        side.addWidget(preview_title)
        self.preview = SlotPreview()
        side.addWidget(self.preview, 1)
        view_row = QHBoxLayout()
        self.zoom_out_btn = QPushButton("Zoom Out")
        self.zoom_in_btn = QPushButton("Zoom In")
        self.fit_btn = QPushButton("Show All")
        self.zoom_out_btn.setToolTip("Zoom out to draw bigger slots")
        self.fit_btn.setToolTip("Zoom and move to show everything drawn")
        view_row.addWidget(self.zoom_out_btn)
        view_row.addWidget(self.zoom_in_btn)
        view_row.addWidget(self.fit_btn)
        side.addLayout(view_row)
        side.addStretch(1)
        body.addLayout(side, 2)
        layout.addLayout(body, 1)

        buttons = QDialogButtonBox(QDialogButtonBox.Save
                                   | QDialogButtonBox.Cancel)
        if self.game_slot:
            for widget in (*self._draw_buttons(), self.paste_button,
                           preview_title, self.preview, self.zoom_out_btn,
                           self.zoom_in_btn, self.fit_btn):
                widget.hide()
            body.setStretch(1, 0)       # The drawing gets all the room.
            if self.slot.get("changed"):
                normal = buttons.addButton("Back to Normal",
                                           QDialogButtonBox.ResetRole)
                normal.clicked.connect(self._back_to_normal)
        elif self.slot.get("id"):
            delete_button = buttons.addButton("Delete Slot",
                                              QDialogButtonBox.DestructiveRole)
            delete_button.clicked.connect(self._delete)
        buttons.accepted.connect(self._save)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

        self.line_btn.toggled.connect(self._tool_changed)
        self.curve_btn.toggled.connect(self._tool_changed)
        self.delete_line_btn.toggled.connect(self._tool_changed)
        self.clear_btn.clicked.connect(self.canvas.clear)
        self.canvas.changed.connect(self._sync_preview)
        self.canvas.paste_stopped.connect(self._paste_stopped)
        self.fits_menu.aboutToShow.connect(self._rebuild_fits_menu)
        self.paste_menu.aboutToShow.connect(self._rebuild_paste_menu)
        self.none_fits_btn.clicked.connect(self._none_for_size)
        self.done_fits_btn.clicked.connect(self.stop_fits)
        self.done_paste_btn.clicked.connect(self.stop_paste)
        self.zoom_out_btn.clicked.connect(self.canvas.zoom_out)
        self.zoom_in_btn.clicked.connect(self.canvas.zoom_in)
        self.fit_btn.clicked.connect(self.canvas.fit_view)
        self._rebuild_fits_menu()
        self._rebuild_paste_menu()
        self._update_fits_button()
        self._sync_preview()

    def set_tool(self, tool: str) -> None:
        self.canvas.set_tool(tool)
        self.line_btn.setChecked(tool not in ("curve", "delete"))
        self.curve_btn.setChecked(tool == "curve")
        self.delete_line_btn.setChecked(tool == "delete")

    def _draw_buttons(self) -> tuple:
        return (self.line_btn, self.curve_btn, self.delete_line_btn,
                self.clear_btn)

    def _tool_changed(self, _checked=False) -> None:
        self.canvas.set_tool(
            "curve" if self.curve_btn.isChecked() else
            "delete" if self.delete_line_btn.isChecked() else "line")

    def _slot_name(self) -> str:
        return self.slot.get("name") or "this slot"

    def _update_fits_button(self) -> None:
        self.fits_button.setText(
            "Choose What Fits" if self.game_slot else
            f"Choose where {self._slot_name()} fits")

    def _rebuild_fits_menu(self) -> None:
        self.fits_menu.clear()
        for tier in core.SLOT_FIT_TIERS:
            if self.game_slot and not self.slot["spots"][f"t{tier}"]:
                continue                # Too big for this slot.
            count = len(self.canvas.fits[tier])
            spots = (f"{count} spot{'s' if count != 1 else ''}" if count
                     else "none")
            size = core.SLOT_FIT_SLOTLETS[tier]
            word = "slotlet" if size == 1 else "slotlets"
            prefix = "\u2713 " if self.active_tier == tier else "    "
            action = self.fits_menu.addAction(
                f"{prefix}{core.SLOT_FIT_NAMES[tier]} - {size} {word}: "
                f"{spots}")
            action.triggered.connect(
                lambda _checked=False, value=tier: self.choose_fits_size(value))
        self.fits_menu.addSeparator()
        stop = self.fits_menu.addAction("Done choosing")
        stop.setEnabled(self.active_tier is not None)
        stop.triggered.connect(self.stop_fits)

    def _rebuild_paste_menu(self) -> None:
        self.paste_menu.clear()
        for shape in core.slot_shapes(self.slot_types):
            active = (self.active_paste is not None
                      and self.active_paste.get("id") == shape.get("id"))
            prefix = "\u2713 " if active else "    "
            label = shape["name"]
            if not shape.get("builtin"):
                label += " (your slot)"
            action = self.paste_menu.addAction(f"{prefix}{label}")
            action.triggered.connect(
                lambda _checked=False, value=shape: self.start_paste(value))
        self.paste_menu.addSeparator()
        stop = self.paste_menu.addAction("Stop Pasting")
        stop.setEnabled(self.active_paste is not None)
        stop.triggered.connect(self.stop_paste)

    def start_paste(self, shape) -> None:
        """Pick a shape to stamp onto the grid until stopped."""
        if self.active_tier is not None:
            self.stop_fits()
        self.active_paste = shape
        self.canvas.start_paste(shape)
        for button in self._draw_buttons():
            button.setEnabled(False)
        self.paste_bar.setVisible(True)
        self._update_paste_ui()
        self._rebuild_paste_menu()

    def stop_paste(self) -> None:
        """Stop stamping shapes and go back to drawing."""
        self.active_paste = None
        if self.canvas.paste_shape is not None:
            self.canvas.stop_paste()
        else:
            self._paste_stopped()

    def _paste_stopped(self) -> None:
        self.active_paste = None
        self.paste_bar.setVisible(False)
        if self.active_tier is None:
            for button in self._draw_buttons():
                button.setEnabled(True)
        self._rebuild_paste_menu()

    def _update_paste_ui(self) -> None:
        shape = self.active_paste
        if shape is None:
            self.paste_bar.setVisible(False)
            return
        name = shape.get("name") or "Shape"
        self.paste_label.setText(
            f'Pasting "{name}": click on the grid where its top-left corner '
            "should go. Keep clicking for more copies. Right-click or Esc "
            "when done.")

    def choose_fits_size(self, tier: int) -> None:
        """Pick an item size from the dropdown to say where it fits."""
        if tier not in core.SLOT_FIT_TIERS:
            return
        if self.active_tier == tier:
            self.stop_fits()
            return
        if self.active_paste is not None or self.canvas.paste_shape is not None:
            self.stop_paste()
        self.active_tier = tier
        self.fits_defined = True
        self.canvas.set_fits_mode(tier)
        for button in self._draw_buttons():
            button.setEnabled(False)
        self.fits_bar.setVisible(True)
        self._update_fits_ui()
        self._rebuild_fits_menu()

    def stop_fits(self) -> None:
        self.active_tier = None
        self.canvas.set_fits_mode(None)
        for button in self._draw_buttons():
            button.setEnabled(True)
        self.fits_bar.setVisible(False)
        self._rebuild_fits_menu()

    def _none_for_size(self) -> None:
        if self.active_tier is None:
            return
        self.fits_defined = True
        self.canvas.clear_fits(self.active_tier)
        self._update_fits_ui()
        self._rebuild_fits_menu()

    def _update_fits_ui(self) -> None:
        tier = self.active_tier
        if tier is None:
            self.fits_bar.setVisible(False)
            return
        size = core.SLOT_FIT_SLOTLETS[tier]
        word = "slotlet" if size == 1 else "slotlets"
        spots = len(self.canvas.fits[tier])
        if spots:
            chosen = f"{spots} spot{'s' if spots != 1 else ''} chosen."
        else:
            chosen = "no spots yet, so it can't fit."
        if self.game_slot:
            every = len(self.slot["spots"][f"t{tier}"])
            self.fits_label.setText(
                f"{core.SLOT_FIT_NAMES[tier]} items: {spots} of {every} "
                f"spot{'s' if every != 1 else ''} on. Click a spot to turn "
                "it off or on.")
            return
        picked = len(self.canvas._pending)
        words = (f"Choosing where {self._slot_name()} fits: "
                 f"{core.SLOT_FIT_NAMES[tier]} uses {size} {word} per spot. "
                 f"{chosen}")
        if picked:
            words += f" Picked {picked} of {size}."
        self.fits_label.setText(words)

    def _sync_preview(self) -> None:
        if self.canvas.fits_defined:
            self.fits_defined = True
        shape = self.canvas.shape_data()
        self.preview.set_shape(shape["strokes"], shape["slotlets"])
        self._update_fits_ui()
        self._update_fits_button()
        self._rebuild_fits_menu()

    def _back_to_normal(self) -> None:
        self.back_to_normal = True
        self.done(2)

    def _delete(self) -> None:
        if QMessageBox.question(
                self, "Delete Slot?",
                f"Delete {self._slot_name()}? This can't be undone.\n\n"
                "Items that have this slot on them get a cable plug there "
                "instead the next time you save them.") \
                != QMessageBox.Yes:
            return
        self.deleted = True
        self.done(2)

    def _data(self) -> dict:
        shape = self.canvas.shape_data()
        data = {"id": str(self.slot.get("id") or ""), **shape}
        if self.fits_defined:
            data["fits"] = self.canvas.fits_data()
        return data

    def _save(self) -> None:
        self.result_slot = self._data()
        self.accept()

    def slot_data(self) -> dict:
        if self.result_slot is not None:
            return dict(self.result_slot)
        return self._data()
