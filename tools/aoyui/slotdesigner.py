"""Designer for custom item slot types.

Draw the slot's outline on a small grid with straight lines or curved lines.
Right-clicking a dead end turns it into a slotlet (the little dimple).  The
preview beside it shows how the drawn unit repeats along the slot.

The "Choose where (slot name) fits" button opens a small dropdown where the
person picks an item size and then clicks slotlets to say where items of that
size fit: one slotlet for Small (T1), pairs for Medium (T2), groups of four
for Large (T3) and groups of eight for Extra Large (T4).  A size with no spots
chosen can't fit there.
"""
import math

import core
import theme

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import (QColor, QFont, QPainter, QPainterPath, QPen,
                           QPixmap, QPolygonF)
from PySide6.QtWidgets import (
    QButtonGroup, QDialog, QDialogButtonBox, QHBoxLayout, QLabel, QLineEdit,
    QMenu, QMessageBox, QPushButton, QVBoxLayout, QWidget,
)

GRID = core.SLOT_GRID
REPEATS = 3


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
    if not strokes and not slotlets:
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
    cell = (size - 2 * margin) / GRID
    _draw_slot_pattern(painter, strokes, slotlets,
                       QPointF(margin, margin), cell, 1.0, color="#9fe8ff")
    painter.end()
    return pixmap


class SlotCanvas(QWidget):
    """The grid the slot outline is drawn on."""

    changed = Signal()

    def __init__(self, strokes=None, slotlets=None, parent=None):
        super().__init__(parent)
        self.strokes = [[list(p) for p in stroke]
                        for stroke in (strokes or [])]
        self.slotlets = [list(p) for p in (slotlets or [])]
        self.fits = {tier: [] for tier in core.SLOT_FIT_TIERS}
        self.fits_mode = None
        self._pending = []
        self.tool = "line"
        self._start = None
        self._drawing = None
        self.setMinimumSize(300, 300)
        self.setFocusPolicy(Qt.StrongFocus)

    def set_tool(self, tool: str) -> None:
        self.tool = "curve" if tool == "curve" else "line"

    def set_fits(self, fits) -> None:
        """Load the chosen fit spots from saved slot data."""
        self.fits = {tier: [] for tier in core.SLOT_FIT_TIERS}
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
        self.update()

    def fits_data(self) -> dict:
        """The chosen fit spots, ready to be saved."""
        return {f"t{tier}": [[list(point) for point in group]
                             for group in self.fits[tier]]
                for tier in core.SLOT_FIT_TIERS}

    def set_fits_mode(self, tier) -> None:
        """Choose which item size slotlet clicks are for (None to stop)."""
        self.fits_mode = tier if tier in core.SLOT_FIT_TIERS else None
        self._pending = []
        self.update()

    def clear_fits(self, tier=None) -> None:
        """Pick "none" for one item size, or for every size."""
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
        self._pending = []
        self._drawing = None
        self.changed.emit()
        self.update()

    def shape_data(self) -> dict:
        return {"strokes": [[list(p) for p in stroke]
                            for stroke in self.strokes],
                "slotlets": [list(p) for p in self.slotlets]}

    # ---- geometry ----------------------------------------------------
    def _margin(self) -> float:
        return 14.0

    def _cell(self) -> float:
        room = min(self.width(), self.height()) - 2 * self._margin()
        return max(8.0, room / GRID)

    def _at(self, point) -> QPointF:
        margin = self._margin()
        cell = self._cell()
        return QPointF(margin + point[0] * cell, margin + point[1] * cell)

    def _grid_at(self, pos):
        cell = self._cell()
        margin = self._margin()
        gx = round((pos.x() - margin) / cell)
        gy = round((pos.y() - margin) / cell)
        if not (0 <= gx <= GRID and 0 <= gy <= GRID):
            return None
        if math.hypot(pos.x() - (margin + gx * cell),
                      pos.y() - (margin + gy * cell)) > cell * 0.7:
            return None
        return [int(gx), int(gy)]

    def _dead_end_at(self, pos):
        """The nearest stroke endpoint or slotlet to the mouse."""
        best = None
        best_distance = self._cell() * 0.8
        candidates = [stroke[-1] for stroke in self.strokes if stroke]
        candidates += [stroke[0] for stroke in self.strokes if stroke]
        candidates += self.slotlets
        for point in candidates:
            here = self._at(point)
            distance = math.hypot(here.x() - pos.x(), here.y() - pos.y())
            if distance <= best_distance:
                best, best_distance = point, distance
        return best

    def _slotlet_at(self, pos):
        """The drawn slotlet under the mouse, if any."""
        best = None
        best_distance = self._cell() * 0.55
        for point in self.slotlets:
            here = self._at(point)
            distance = math.hypot(here.x() - pos.x(), here.y() - pos.y())
            if distance <= best_distance:
                best, best_distance = list(point), distance
        return best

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

    # ---- mouse -------------------------------------------------------
    def mousePressEvent(self, event):
        pos = event.position()
        if event.button() == Qt.LeftButton and self.fits_mode is not None:
            point = self._slotlet_at(pos)
            if point is not None:
                self._click_fit(point)
            return
        if event.button() == Qt.RightButton:
            if self.fits_mode is not None:
                return
            point = self._dead_end_at(pos)
            if point is not None:
                self._toggle_slotlet(point)
            return
        if event.button() != Qt.LeftButton:
            return
        if self.fits_mode is not None:
            return
        point = self._grid_at(pos)
        if point is None:
            return
        self._start = point
        self._drawing = [list(point)]
        self.update()

    def mouseMoveEvent(self, event):
        if self._drawing is None:
            return
        point = self._grid_at(event.position())
        if point is None:
            return
        if self.tool == "line":
            self._drawing = [list(self._start), list(point)]
        elif point != self._drawing[-1]:
            self._drawing.append(list(point))
            if len(self._drawing) > GRID * GRID:
                del self._drawing[2:-1]
        self.update()

    def mouseReleaseEvent(self, event):
        if event.button() != Qt.LeftButton or self._drawing is None:
            return
        stroke = self._drawing
        self._drawing = None
        self._start = None
        if len(stroke) >= 2 and stroke[0] != stroke[-1]:
            self.strokes.append(stroke)
            self.changed.emit()
        self.update()

    # ---- painting ----------------------------------------------------
    def _paint_fit_group(self, painter: QPainter, group, tier: int,
                         active: bool) -> None:
        cell = self._cell()
        color = QColor(core.SLOT_FIT_COLORS[tier])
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
            wide = QPen(fill, cell * 0.36, Qt.SolidLine, Qt.RoundCap)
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
        painter.setPen(QPen(QColor("#ffffff"), 1.6))
        painter.setBrush(color)
        painter.drawEllipse(middle, 5.2, 5.2)
        painter.setPen(QPen(color))
        painter.setFont(QFont("Segoe UI", 8, QFont.Bold))
        painter.drawText(QPointF(middle.x() + 7, middle.y() - 6),
                         f"T{tier}")

    def _paint_fits(self, painter: QPainter) -> None:
        active = self.fits_mode
        # The size being chosen is drawn on top of the other sizes.
        order = [tier for tier in core.SLOT_FIT_TIERS
                 if tier != active]
        if active in core.SLOT_FIT_TIERS:
            order.append(active)
        for tier in order:
            for group in self.fits[tier]:
                self._paint_fit_group(painter, group, tier, tier == active)
        if active is not None and self._pending:
            cell = self._cell()
            color = QColor("#ffd166")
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
        painter.fillRect(self.rect(), QColor("#101d38"))
        painter.setPen(QPen(QColor("#2b3f68"), 1.5))
        painter.setBrush(Qt.NoBrush)
        painter.drawRect(QRectF(self.rect()).adjusted(1, 1, -1, -1))
        cell = self._cell()
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor("#33476f"))
        for gx in range(GRID + 1):
            for gy in range(GRID + 1):
                center = self._at((gx, gy))
                painter.drawEllipse(center, 1.8, 1.8)
        margin = self._margin()
        origin = QPointF(margin, margin)
        _draw_slot_pattern(painter, self.strokes, self.slotlets, origin, cell)
        self._paint_fits(painter)
        if self._drawing:
            _draw_slot_pattern(painter, [self._drawing], [], origin, cell,
                               color="#ffd166")
        painter.setPen(QPen(QColor("#8ea2c6")))
        painter.setFont(QFont("Segoe UI", 8))
        if self.fits_mode is None:
            words = "Right-click a dead end for a slotlet"
        else:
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
        painter.drawText(QRectF(4, self.height() - 18, self.width() - 8, 16),
                         Qt.AlignHCenter, words)
        painter.end()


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
        painter.fillRect(self.rect(), QColor("#0c1528"))
        painter.setPen(QPen(QColor("#2b3f68"), 1.5))
        painter.drawRect(QRectF(self.rect()).adjusted(1, 1, -1, -1))
        margin = 10.0
        room_w = (self.width() - 2 * margin) / REPEATS
        room_h = self.height() - 2 * margin
        cell = max(4.0, min(room_w, room_h) / GRID)
        width = cell * GRID
        height = cell * GRID
        for copy in range(REPEATS):
            left = margin + copy * room_w + (room_w - width) / 2
            top = margin + (room_h - height) / 2
            _draw_slot_pattern(painter, self.strokes, self.slotlets,
                               QPointF(left, top), cell,
                               color="#7fd6ff" if copy != 1 else "#a9e6ff")
        painter.end()


class SlotDesignerDialog(QDialog):
    """Designs one custom slot type: name, outline, slotlets and fit spots."""

    def __init__(self, slot: dict | None = None, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Slot Type")
        self.setWindowFlags(
            self.windowFlags()
            | Qt.WindowMinMaxButtonsHint
            | Qt.WindowSystemMenuHint
            | Qt.WindowCloseButtonHint)
        self.resize(760, 500)
        self.slot = dict(slot or {})
        self.fits_defined = "fits" in self.slot
        self.active_tier = None
        self.result_slot = None
        self.deleted = False
        layout = QVBoxLayout(self)
        title = QLabel("Slot Type")
        title.setObjectName("title")
        layout.addWidget(title)
        name_row = QHBoxLayout()
        name_row.addWidget(QLabel("Name:"))
        self.name_edit = QLineEdit(str(self.slot.get("name") or "My Slot"))
        self.name_edit.setPlaceholderText("Name, like Socket or Twin Port")
        name_row.addWidget(self.name_edit, 1)
        layout.addLayout(name_row)
        hint = QLabel(
            "Left-drag to draw a straight line or a curved line. Right-click "
            "a dead end to add or remove a slotlet.")
        hint.setObjectName("detailHint")
        hint.setWordWrap(True)
        layout.addWidget(hint)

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
        self.clear_btn = QPushButton("Clear")
        tools.addWidget(self.line_btn)
        tools.addWidget(self.curve_btn)
        tools.addSpacing(12)
        tools.addWidget(self.clear_btn)
        tools.addStretch(1)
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

        body = QHBoxLayout()
        self.canvas = SlotCanvas(self.slot.get("strokes"),
                                 self.slot.get("slotlets"))
        if self.fits_defined:
            self.canvas.set_fits(self.slot.get("fits"))
        body.addWidget(self.canvas, 3)
        side = QVBoxLayout()
        preview_title = QLabel("Repeats like this:")
        preview_title.setObjectName("detailHint")
        side.addWidget(preview_title)
        self.preview = SlotPreview()
        side.addWidget(self.preview, 1)
        side.addStretch(1)
        body.addLayout(side, 2)
        layout.addLayout(body, 1)

        buttons = QDialogButtonBox(QDialogButtonBox.Save
                                   | QDialogButtonBox.Cancel)
        if self.slot.get("id"):
            delete_button = buttons.addButton("Delete Slot Type",
                                              QDialogButtonBox.DestructiveRole)
            delete_button.clicked.connect(self._delete)
        buttons.accepted.connect(self._save)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

        self.line_btn.toggled.connect(self._tool_changed)
        self.curve_btn.toggled.connect(self._tool_changed)
        self.clear_btn.clicked.connect(self.canvas.clear)
        self.canvas.changed.connect(self._sync_preview)
        self.name_edit.textChanged.connect(self._name_changed)
        self.fits_menu.aboutToShow.connect(self._rebuild_fits_menu)
        self.none_fits_btn.clicked.connect(self._none_for_size)
        self.done_fits_btn.clicked.connect(self.stop_fits)
        self._rebuild_fits_menu()
        self._update_fits_button()
        self._sync_preview()

    def set_tool(self, tool: str) -> None:
        self.canvas.set_tool(tool)
        self.line_btn.setChecked(tool != "curve")
        self.curve_btn.setChecked(tool == "curve")

    def _tool_changed(self, _checked=False) -> None:
        self.canvas.set_tool("curve" if self.curve_btn.isChecked() else "line")

    def _slot_name(self) -> str:
        return self.name_edit.text().strip() or "this slot"

    def _name_changed(self, _text="") -> None:
        self._update_fits_button()
        self._update_fits_ui()

    def _update_fits_button(self) -> None:
        self.fits_button.setText(
            f'Choose where "{self._slot_name()}" fits')

    def _rebuild_fits_menu(self) -> None:
        self.fits_menu.clear()
        for tier in core.SLOT_FIT_TIERS:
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

    def choose_fits_size(self, tier: int) -> None:
        """Pick an item size from the dropdown to say where it fits."""
        if tier not in core.SLOT_FIT_TIERS:
            return
        if self.active_tier == tier:
            self.stop_fits()
            return
        self.active_tier = tier
        self.fits_defined = True
        self.canvas.set_fits_mode(tier)
        for button in (self.line_btn, self.curve_btn, self.clear_btn):
            button.setEnabled(False)
        self.fits_bar.setVisible(True)
        self._update_fits_ui()
        self._rebuild_fits_menu()

    def stop_fits(self) -> None:
        self.active_tier = None
        self.canvas.set_fits_mode(None)
        for button in (self.line_btn, self.curve_btn, self.clear_btn):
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
        picked = len(self.canvas._pending)
        words = (f'Choosing where "{self._slot_name()}" fits: '
                 f"{core.SLOT_FIT_NAMES[tier]} uses {size} {word} per spot. "
                 f"{chosen}")
        if picked:
            words += f" Picked {picked} of {size}."
        self.fits_label.setText(words)

    def _sync_preview(self) -> None:
        shape = self.canvas.shape_data()
        self.preview.set_shape(shape["strokes"], shape["slotlets"])
        self._update_fits_ui()
        self._update_fits_button()

    def _delete(self) -> None:
        self.deleted = True
        self.done(2)

    def _data(self) -> dict:
        shape = self.canvas.shape_data()
        data = {"id": str(self.slot.get("id") or ""),
                "name": self.name_edit.text().strip(), **shape}
        if self.fits_defined:
            data["fits"] = self.canvas.fits_data()
        return data

    def _save(self) -> None:
        name = self.name_edit.text().strip()
        if not name:
            QMessageBox.warning(self, "Slot Type Needs a Name",
                                "Give the slot type a name, like Socket or "
                                "Twin Port.")
            return
        self.result_slot = self._data()
        self.accept()

    def slot_data(self) -> dict:
        if self.result_slot is not None:
            return dict(self.result_slot)
        return self._data()
