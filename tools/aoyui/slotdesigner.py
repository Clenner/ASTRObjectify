"""Designer for custom item slot types.

Draw the slot's outline on a small grid with straight lines or curved lines.
Right-clicking a dead end turns it into a slotlet (the little dimple).  The
preview beside it shows how the drawn unit repeats along the slot.
"""
import math

import core
import theme

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import (QColor, QFont, QPainter, QPainterPath, QPen,
                           QPixmap)
from PySide6.QtWidgets import (
    QButtonGroup, QDialog, QDialogButtonBox, QHBoxLayout, QLabel, QLineEdit,
    QMessageBox, QPushButton, QVBoxLayout, QWidget,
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
        self.tool = "line"
        self._start = None
        self._drawing = None
        self.setMinimumSize(300, 300)
        self.setFocusPolicy(Qt.StrongFocus)

    def set_tool(self, tool: str) -> None:
        self.tool = "curve" if tool == "curve" else "line"

    def clear(self) -> None:
        self.strokes = []
        self.slotlets = []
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

    def _toggle_slotlet(self, point) -> None:
        for existing in self.slotlets:
            if existing == point:
                self.slotlets.remove(existing)
                break
        else:
            self.slotlets.append(list(point))
        self.changed.emit()
        self.update()

    # ---- mouse -------------------------------------------------------
    def mousePressEvent(self, event):
        pos = event.position()
        if event.button() == Qt.RightButton:
            point = self._dead_end_at(pos)
            if point is not None:
                self._toggle_slotlet(point)
            return
        if event.button() != Qt.LeftButton:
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
        if self._drawing:
            _draw_slot_pattern(painter, [self._drawing], [], origin, cell,
                               color="#ffd166")
        painter.setPen(QPen(QColor("#8ea2c6")))
        painter.setFont(QFont("Segoe UI", 8))
        painter.drawText(QRectF(4, self.height() - 18, self.width() - 8, 16),
                         Qt.AlignHCenter, "Right-click a dead end for a slotlet")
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
    """Designs one custom slot type: name, outline and slotlets."""

    def __init__(self, slot: dict | None = None, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Slot Type")
        self.setWindowFlags(
            self.windowFlags()
            | Qt.WindowMinMaxButtonsHint
            | Qt.WindowSystemMenuHint
            | Qt.WindowCloseButtonHint)
        self.resize(720, 460)
        self.slot = dict(slot or {})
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
        layout.addLayout(tools)

        body = QHBoxLayout()
        self.canvas = SlotCanvas(self.slot.get("strokes"),
                                 self.slot.get("slotlets"))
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
        self._sync_preview()

    def set_tool(self, tool: str) -> None:
        self.canvas.set_tool(tool)
        self.line_btn.setChecked(tool != "curve")
        self.curve_btn.setChecked(tool == "curve")

    def _tool_changed(self, _checked=False) -> None:
        self.canvas.set_tool("curve" if self.curve_btn.isChecked() else "line")

    def _sync_preview(self) -> None:
        shape = self.canvas.shape_data()
        self.preview.set_shape(shape["strokes"], shape["slotlets"])

    def _delete(self) -> None:
        self.deleted = True
        self.done(2)

    def _save(self) -> None:
        name = self.name_edit.text().strip()
        if not name:
            QMessageBox.warning(self, "Slot Type Needs a Name",
                                "Give the slot type a name, like Socket or "
                                "Twin Port.")
            return
        shape = self.canvas.shape_data()
        self.result_slot = {"id": str(self.slot.get("id") or ""),
                            "name": name, **shape}
        self.accept()

    def slot_data(self) -> dict:
        if self.result_slot is not None:
            return dict(self.result_slot)
        shape = self.canvas.shape_data()
        return {"id": str(self.slot.get("id") or ""),
                "name": self.name_edit.text().strip(), **shape}
