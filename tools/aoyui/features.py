"""Custom item feature editor: a 3D model viewport plus the logic node graph.

The viewport has two tools: Paint (face colours) and IO (power-cable
connectors). IO points are drawn as small cable models and can be spawned,
edited, rotated and moved. The logic tab embeds the existing node graph editor.
Texture upload stays in the main item builder.
"""
import math

import numpy as np

import core
import effects
from modelview import RENDER_SIZE, ModelView
from nodegraph import CABLE_PLUG, IO_TYPES, NodeGraphDialog, compile_graph

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import (QColor, QFont, QIntValidator, QKeySequence, QPainter,
                           QPainterPath, QPen, QPolygonF)
from PySide6.QtWidgets import (
    QButtonGroup, QColorDialog, QComboBox, QDialog, QDialogButtonBox,
    QFormLayout, QHBoxLayout, QLabel, QLineEdit, QMessageBox, QPushButton,
    QTabWidget, QVBoxLayout, QWidget,
)

BASE_GREY = core.MESH_GRAY
PAINT_UNDO_STEPS = 50
AXES = ((1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0))
AXIS_COLORS = ("#ff6b6b", "#6bff9a", "#6b9aff")


def _euler_to_matrix(pitch, yaw, roll):
    """Match the marker renderer: Rz(yaw) @ Rx(pitch) @ Ry(roll)."""
    p = math.radians(float(pitch))
    y = math.radians(float(yaw))
    r = math.radians(float(roll))
    rz = np.array([[math.cos(y), -math.sin(y), 0.0],
                   [math.sin(y), math.cos(y), 0.0], [0.0, 0.0, 1.0]])
    rx = np.array([[1.0, 0.0, 0.0],
                   [0.0, math.cos(p), -math.sin(p)],
                   [0.0, math.sin(p), math.cos(p)]])
    ry = np.array([[math.cos(r), 0.0, math.sin(r)], [0.0, 1.0, 0.0],
                   [-math.sin(r), 0.0, math.cos(r)]])
    return rz @ rx @ ry


def _matrix_to_euler(matrix):
    m = np.asarray(matrix, dtype=np.float64)
    sp = max(-1.0, min(1.0, float(m[2, 1])))
    pitch = math.degrees(math.asin(sp))
    if abs(sp) < 0.999999:
        yaw = math.degrees(math.atan2(-m[0, 1], m[1, 1]))
        roll = math.degrees(math.atan2(-m[2, 0], m[2, 2]))
    else:
        yaw = 0.0
        roll = math.degrees(math.atan2(m[1, 0], m[0, 0]))
    return [pitch, yaw, roll]


def _axis_angle_matrix(axis, angle):
    axis = np.asarray(axis, dtype=np.float64)
    axis = axis / max(float(np.linalg.norm(axis)), 1e-12)
    x, y, z = axis
    c = math.cos(angle)
    s = math.sin(angle)
    t = 1.0 - c
    return np.array([
        [t * x * x + c, t * x * y - s * z, t * x * z + s * y],
        [t * x * y + s * z, t * y * y + c, t * y * z - s * x],
        [t * x * z - s * y, t * y * z + s * x, t * z * z + c],
    ])


def _segment_distance(point, start, end) -> float:
    px, py = point
    ax, ay = start.x(), start.y()
    bx, by = end.x(), end.y()
    dx, dy = bx - ax, by - ay
    denom = dx * dx + dy * dy
    if denom < 1e-12:
        return math.hypot(px - ax, py - ay)
    t = max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / denom))
    return math.hypot(px - (ax + t * dx), py - (ay + t * dy))


class IOPoint:
    """One IO connector: a point on the mesh plus its cable orientation."""

    __slots__ = ("point", "matrix", "id", "type")

    def __init__(self, point, rotation=(0.0, 0.0, 0.0), matrix=None,
                 io_id="", io_type=CABLE_PLUG):
        values = [float(value) for value in point]
        self.point = np.asarray(values[:3], dtype=np.float64)
        self.id = str(io_id or "")
        # Older saves have a power direction here; those were all cable plugs.
        self.type = str(io_type or "").strip().lower() or CABLE_PLUG
        if matrix is not None:
            self.matrix = np.asarray(matrix, dtype=np.float64).reshape(3, 3)
        else:
            turn = [float(value) for value in (rotation or ())]
            turn = (turn + [0.0, 0.0, 0.0])[:3]
            self.matrix = _euler_to_matrix(*turn)

    @property
    def rotation(self):
        return _matrix_to_euler(self.matrix)

    @rotation.setter
    def rotation(self, value):
        turn = [float(item) for item in (value or ())]
        turn = (turn + [0.0, 0.0, 0.0])[:3]
        self.matrix = _euler_to_matrix(*turn)


class ModelCanvas(ModelView):
    """The editable model: painting plus the IO tools."""

    def __init__(self, parent=None):
        super().__init__("Load a model to edit it here", parent)
        self.setMinimumSize(420, 420)
        self._tri = None
        self._tool = "paint"
        self._io_mode = "spawn"
        self._color = (BASE_GREY,) * 3
        self._face_colors = None
        self._paint_undo = []
        self._ios: list[IOPoint] = []
        self._marker_tri = None
        self._marker_tried = False
        self._selected = -1
        self._drag = None
        self._gizmo = None
        self._stroke = None
        self.io_edit_requested = None
        self.item_size = None
        self.slot_types = []
        self._plug_scale = 1.0

    def _known_type(self, kind: str) -> str:
        kind = str(kind or "").strip().lower()
        if kind in core.IO_SLOT_TYPES:
            return kind
        if any(str(entry.get("id") or "") == kind
               for entry in self.slot_types):
            return kind
        return CABLE_PLUG

    # ---- data -------------------------------------------------------
    def set_mesh(self, source: str) -> None:
        self._face_colors = None
        self._paint_undo = []
        self._ios = []
        self._selected = -1
        self._drag = self._gizmo = self._stroke = None
        self._tri = None
        if not source:
            self.setText("No model yet. Upload or choose a model first.")
            return
        try:
            self._tri = core.load_mesh_triangles(str(source))
            self.show_mesh(self._tri)
            self._plug_scale = self._find_plug_scale()
        except Exception as exc:  # noqa: BLE001
            self._tri = None
            self.setText(str(exc))

    def has_mesh(self) -> bool:
        return self._tri is not None and len(self._tri) > 0

    def connectors(self):
        """Saved form: [x, y, z, pitch, yaw, roll, id, type]."""
        return [[float(io.point[0]), float(io.point[1]), float(io.point[2]),
                 float(io.rotation[0]), float(io.rotation[1]),
                 float(io.rotation[2]), io.id, io.type]
                for io in self._ios]

    def io_summaries(self):
        """Small dicts for the logic editor's IO dropdowns."""
        return [{"id": str(io.id or "").strip(), "type": io.type}
                for io in self._ios]

    def next_io_id(self) -> str:
        used = {str(io.id).strip() for io in self._ios if str(io.id).strip()}
        number = 1
        while str(number) in used:
            number += 1
        return str(number)

    def set_connectors(self, connectors) -> None:
        self._ios = []
        for index, item in enumerate(connectors or []):
            io_id = str(index + 1)
            io_type = CABLE_PLUG
            if isinstance(item, dict):
                point = item.get("point") or item.get("location") or (0, 0, 0)
                rotation = item.get("rotation") or (0, 0, 0)
                io_id = str(item.get("id") or io_id)
                io_type = str(item.get("type") or CABLE_PLUG)
            else:
                values = list(item or [])
                point = values[:3]
                rotation = values[3:6] if len(values) >= 6 else (0, 0, 0)
                if len(values) > 6 and str(values[6]).strip():
                    io_id = str(values[6])
                if len(values) > 7 and isinstance(values[7], str):
                    io_type = values[7]
            try:
                entry = IOPoint(
                    point, rotation, io_id=io_id, io_type=io_type)
                entry.type = self._known_type(entry.type)
                self._ios.append(entry)
            except (TypeError, ValueError, IndexError):
                continue
        self._selected = -1
        if self.has_mesh():
            self._render()

    def paint_changes(self):
        """Painted faces as [index, r, g, b]; plain gray ones are left out."""
        if self._face_colors is None:
            return []
        painted = np.where(
            (np.abs(self._face_colors - BASE_GREY) > 1e-4).any(axis=1))[0]
        return [[int(index)] + [round(float(value), 4)
                                for value in self._face_colors[index]]
                for index in painted]

    def set_paint(self, changes) -> None:
        if not changes or not self.has_mesh():
            return
        self._face_colors = np.full((len(self._tri), 3), BASE_GREY)
        for entry in changes:
            try:
                index = int(entry[0])
                self._face_colors[index] = (float(entry[1]), float(entry[2]),
                                            float(entry[3]))
            except (IndexError, TypeError, ValueError):
                continue
        self._render()

    def _remember_paint(self) -> None:
        self._paint_undo.append(
            None if self._face_colors is None else self._face_colors.copy())
        del self._paint_undo[:-PAINT_UNDO_STEPS]

    def undo_paint(self) -> None:
        if self._paint_undo:
            self._face_colors = self._paint_undo.pop()
            self._render()

    def clear_paint(self) -> None:
        if self._face_colors is None:
            return
        self._remember_paint()
        self._face_colors = None
        self._render()

    def _paint_to(self, mapped) -> None:
        """Paint every face between the last brush position and this one."""
        if mapped is None:
            return
        size = self._size
        faces = self._mesh.faces(self._yaw, self._pitch, size)
        start = self._stroke or mapped
        self._stroke = mapped
        distance = math.hypot(mapped[0] - start[0], mapped[1] - start[1])
        steps = np.linspace(0.0, 1.0, max(2, int(distance) + 1))[:, None]
        path = np.asarray(start) + steps * (np.asarray(mapped) - np.asarray(start))
        path = np.rint(path * size / RENDER_SIZE).astype(int)
        path = path[((path >= 0) & (path < size)).all(axis=1)]
        hit = np.unique(faces[path[:, 1], path[:, 0]])
        hit = hit[hit >= 0]
        if not len(hit):
            return
        if self._face_colors is None:
            self._face_colors = np.full((len(self._tri), 3), BASE_GREY)
        if (self._face_colors[hit] != self._color).any():
            self._face_colors[hit] = self._color
            self._render()

    # ---- rendering --------------------------------------------------
    def _marker_mesh(self):
        """The game's cable-plug mesh, or None when it cannot be read."""
        if not self._marker_tried:
            self._marker_tried = True
            try:
                self._marker_tri = core.load_mesh_triangles(
                    "/Game/Models/PowerParts/cable_plug/cable_plug")
            except Exception:  # noqa: BLE001
                self._marker_tri = None
        return self._marker_tri

    def _find_plug_scale(self) -> float:
        """How big a plug looks on the model, which is made to fit its size."""
        if self.item_size is None or not self.has_mesh():
            return 1.0
        corners = self._tri.reshape(-1, 3)
        low, high = corners.min(0), corners.max(0)
        half = (high - low) / 2
        return 1.0 / core.fit_model((0, 0, 0), half, self.item_size)["scale"]

    def _marker_layout(self):
        """Marker mesh, its scale and the point of each IO."""
        marker = self._marker_mesh()
        if marker is None or not len(marker) or not self.has_mesh():
            return None
        return marker, self._plug_scale, [io.point for io in self._ios]

    def markers(self):
        layout = self._marker_layout()
        if layout is None:
            return []
        marker, factor, points = layout
        out = []
        for index, io in enumerate(self._ios):
            if io.type != CABLE_PLUG:
                continue        # Slots are drawn as pads over the model.
            out.append({
                "triangles": marker,
                "point": points[index],
                "matrix": io.matrix,
                "scale": factor,
                "color": ((0.92, 0.55, 0.18) if index == self._selected
                          else (0.68, 0.17, 0.14)),
            })
        return out

    def face_colors(self):
        return self._face_colors

    def _render(self) -> None:
        self.invalidate()

    def paint_overlay(self, painter: QPainter) -> None:
        if not self._ios:
            return
        layout = self._marker_layout()
        use_mesh = layout is not None
        points = layout[2] if use_mesh else []
        radius = 12.0
        if use_mesh:
            marker, factor, _points = layout
            m_flat = marker.reshape(-1, 3)
            marker_size = float((m_flat.max(0) - m_flat.min(0)).max()) * factor
            radius = max(8.0, marker_size * self._pixels_per_world() * 0.7)
        gizmo = (self._tool == "io" and self._io_mode in ("rotate", "move")
                 and 0 <= self._selected < len(self._ios))
        label_font = QFont("Segoe UI", 8, QFont.Bold)
        for index, io in enumerate(self._ios):
            if io.type == CABLE_PLUG:
                x, y = self._project(points[index] if use_mesh else io.point)
                if use_mesh:
                    if index == self._selected and not gizmo:
                        painter.setBrush(Qt.NoBrush)
                        painter.setPen(QPen(QColor("#ffd166"), 2, Qt.DashLine))
                        painter.drawEllipse(QPointF(x, y), radius, radius)
                else:
                    self._paint_cable(painter, x, y, io, index == self._selected)
            else:
                x, y = self._project(io.point)
                self._paint_slot(painter, x, y, io, index == self._selected)
            if io.id:
                painter.setFont(label_font)
                painter.setPen(QPen(QColor("#eef1f7")))
                painter.drawText(QRectF(x - 40, y + 12, 80, 15),
                                 Qt.AlignHCenter | Qt.AlignTop, io.id)
        if gizmo:
            self._draw_gizmo(painter, self._ios[self._selected])

    def _paint_slot(self, painter: QPainter, x: float, y: float,
                    io: IOPoint, selected: bool) -> None:
        """A storage slot pad: rounded square, four slotlets and its tier."""
        custom = None
        if str(io.type) in core.IO_SLOT_TYPES:
            tier = str(io.type).upper()
        else:
            custom = next((entry for entry in self.slot_types
                           if entry.get("id") == io.type), None)
            tier = (str(custom.get("number") or "Slot")[:3].upper()
                    if custom else "IO")
        size = {"T1": 11.0, "T2": 13.0, "T3": 15.0, "T4": 17.0}.get(tier, 13.0)
        painter.save()
        painter.translate(x, y)
        edge = QColor("#ffd166" if selected else "#7fd6ff")
        painter.setPen(QPen(edge, 2.4 if selected else 1.8))
        painter.setBrush(QColor(20, 34, 58, 225))
        painter.drawRoundedRect(QRectF(-size, -size, size * 2, size * 2),
                                size * 0.45, size * 0.45)
        if custom is not None and (custom.get("strokes")
                                   or custom.get("slotlets")):
            self._paint_custom_drawing(painter, custom, size, selected)
        else:
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor("#ffd166" if selected else "#ff5a5a"))
            for dx in (-1, 1):
                for dy in (-1, 1):
                    painter.drawEllipse(
                        QPointF(dx * size * 0.55, dy * size * 0.55), 2.2, 2.2)
            painter.setFont(QFont("Segoe UI", 7, QFont.Bold))
            painter.setPen(QPen(QColor("#eef1f7")))
            painter.drawText(QRectF(-size, -size, size * 2, size * 2),
                             Qt.AlignCenter, tier)
        if selected:
            painter.setBrush(Qt.NoBrush)
            painter.setPen(QPen(QColor("#7fb2ff"), 2, Qt.DashLine))
            painter.drawEllipse(QPointF(0, 0), size + 7, size + 7)
        painter.restore()

    @staticmethod
    def _paint_custom_drawing(painter: QPainter, entry: dict,
                              size: float, selected: bool) -> None:
        """Draw a custom slot type's own lines and slotlets on its pad."""
        inner = size * 0.82
        bounds = core.slot_shape_bounds(entry) or (
            0, 0, core.SLOT_GRID, core.SLOT_GRID)
        min_x, min_y, max_x, max_y = bounds
        span = max(1, max_x - min_x, max_y - min_y)
        cell = 2.0 * inner / span
        mid_x = (min_x + max_x) / 2.0
        mid_y = (min_y + max_y) / 2.0

        def point(xy):
            return QPointF((float(xy[0]) - mid_x) * cell,
                           (float(xy[1]) - mid_y) * cell)

        painter.setBrush(Qt.NoBrush)
        painter.setPen(QPen(QColor("#ffd166" if selected else "#9fe8ff"),
                            max(1.6, size * 0.15), Qt.SolidLine,
                            Qt.RoundCap, Qt.RoundJoin))
        for stroke in entry.get("strokes") or []:
            if len(stroke) < 2:
                continue
            path = QPainterPath(point(stroke[0]))
            if len(stroke) == 2:
                path.lineTo(point(stroke[1]))
            else:
                for index in range(1, len(stroke) - 1):
                    here = point(stroke[index])
                    following = point(stroke[index + 1])
                    middle = QPointF((here.x() + following.x()) / 2.0,
                                     (here.y() + following.y()) / 2.0)
                    path.quadTo(here, middle)
                path.lineTo(point(stroke[-1]))
            painter.drawPath(path)
        radius = max(1.8, size * 0.17)
        for slotlet in entry.get("slotlets") or []:
            center = point(slotlet)
            painter.setPen(QPen(QColor("#ff5a5a"), 1.4))
            painter.setBrush(QColor("#2a0f12"))
            painter.drawEllipse(center, radius, radius)
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor("#ff8a7a"))
            painter.drawEllipse(center, radius * 0.42, radius * 0.42)

    # ---- transform gizmo -------------------------------------------
    def _pixels_per_world(self) -> float:
        return self._mesh.scale(RENDER_SIZE)

    def _gizmo_radius(self) -> float:
        return 55.0 / max(self._pixels_per_world(), 1e-9)

    def _ring_points(self, io, axis_index: int, radius: float):
        u = np.asarray(AXES[(axis_index + 1) % 3], dtype=np.float64)
        v = np.asarray(AXES[(axis_index + 2) % 3], dtype=np.float64)
        angles = np.linspace(0.0, 2.0 * math.pi, 73)[:, None]
        xs, ys = self._project(
            io.point + radius * (np.cos(angles) * u + np.sin(angles) * v))
        return [QPointF(x, y) for x, y in zip(xs, ys)]

    def _gizmo_handle_at(self, mapped):
        if (mapped is None or self._tool != "io"
                or self._io_mode not in ("rotate", "move")
                or not (0 <= self._selected < len(self._ios))):
            return None
        io = self._ios[self._selected]
        radius = self._gizmo_radius()
        if self._io_mode == "rotate":
            best = None
            best_distance = 8.0
            for axis_index in range(3):
                ring = self._ring_points(io, axis_index, radius)
                for start, end in zip(ring, ring[1:] + ring[:1]):
                    distance = _segment_distance(mapped, start, end)
                    if distance < best_distance:
                        best_distance = distance
                        best = axis_index
            return ("rotate", best) if best is not None else None
        center = self._project(io.point)
        if math.hypot(mapped[0] - center[0], mapped[1] - center[1]) < 12.0:
            return None
        best = None
        best_distance = 10.0
        for axis_index, axis in enumerate(AXES):
            start = self._project(io.point - np.asarray(axis) * radius)
            end = self._project(io.point + np.asarray(axis) * radius)
            distance = _segment_distance(mapped, QPointF(*start), QPointF(*end))
            if distance < best_distance:
                best_distance = distance
                best = axis_index
        return ("move", best) if best is not None else None

    def _draw_gizmo(self, painter: QPainter, io) -> None:
        radius = self._gizmo_radius()
        active = self._gizmo.get("axis") if self._gizmo else None
        if self._io_mode == "rotate":
            painter.setBrush(Qt.NoBrush)
            for axis_index in range(3):
                color = QColor(AXIS_COLORS[axis_index])
                color.setAlpha(235)
                painter.setPen(QPen(color, 4.0 if active == axis_index else 2.5))
                painter.drawPolygon(QPolygonF(
                    self._ring_points(io, axis_index, radius)))
        else:
            for axis_index, axis in enumerate(AXES):
                color = QColor(AXIS_COLORS[axis_index])
                color.setAlpha(235)
                painter.setPen(QPen(color, 4.0 if active == axis_index else 2.5))
                start = self._project(io.point - np.asarray(axis) * radius)
                end = self._project(io.point + np.asarray(axis) * radius)
                painter.drawLine(QPointF(*start), QPointF(*end))
                self._draw_arrowhead(painter, end, start, color)
                self._draw_arrowhead(painter, start, end, color)
        center = self._project(io.point)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor("#eef1f7"))
        painter.drawEllipse(QPointF(*center), 3.0, 3.0)

    def _draw_arrowhead(self, painter: QPainter, tip, tail, color: QColor) -> None:
        dx = tip[0] - tail[0]
        dy = tip[1] - tail[1]
        length = math.hypot(dx, dy)
        if length < 1e-6:
            return
        ux, uy = dx / length, dy / length
        size = 10.0
        left = QPointF(tip[0] - ux * size - uy * size * 0.45,
                       tip[1] - uy * size + ux * size * 0.45)
        right = QPointF(tip[0] - ux * size + uy * size * 0.45,
                        tip[1] - uy * size - ux * size * 0.45)
        painter.setPen(Qt.NoPen)
        painter.setBrush(color)
        painter.drawPolygon(QPolygonF([QPointF(*tip), left, right]))

    def _paint_cable(self, painter: QPainter, x: float, y: float,
                     io: IOPoint, selected: bool) -> None:
        painter.save()
        painter.translate(x, y)
        painter.rotate(-float(io.rotation[1]))

        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(0, 0, 0, 100))
        painter.drawEllipse(QPointF(0, 11), 19, 9)

        # Cable trailing away from the plug.
        cable = QPainterPath(QPointF(0, 7))
        cable.cubicTo(QPointF(-12, 24), QPointF(17, 31), QPointF(24, 47))
        painter.setBrush(Qt.NoBrush)
        painter.setPen(QPen(QColor("#0b0d12"), 10, Qt.SolidLine,
                            Qt.RoundCap, Qt.RoundJoin))
        painter.drawPath(cable)
        painter.setPen(QPen(QColor("#3f74c9"), 4.5, Qt.SolidLine,
                            Qt.RoundCap, Qt.RoundJoin))
        painter.drawPath(cable)

        # Plug housing.
        painter.setPen(QPen(QColor("#9db7e8" if selected else "#4b6fa8"), 2.5))
        painter.setBrush(QColor("#1b2b46" if selected else "#141d2c"))
        painter.drawRoundedRect(QRectF(-12, -16, 24, 23), 5, 5)

        # Metal prongs, band and status light.
        painter.setPen(QPen(QColor("#d8deea"), 3, Qt.SolidLine, Qt.RoundCap))
        painter.drawLine(QPointF(-5.5, -16), QPointF(-5.5, -23))
        painter.drawLine(QPointF(5.5, -16), QPointF(5.5, -23))
        painter.setPen(QPen(QColor("#2a3d5c"), 2.5))
        painter.drawLine(QPointF(-12, -8), QPointF(12, -8))
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor("#69d2ff"))
        painter.drawEllipse(QPointF(0, -5), 3.2, 3.2)

        if selected:
            painter.setBrush(Qt.NoBrush)
            painter.setPen(QPen(QColor("#7fb2ff"), 2, Qt.DashLine))
            painter.drawEllipse(QPointF(0, -3), 24, 28)
        painter.restore()

    # ---- tools ------------------------------------------------------
    def set_tool(self, tool: str) -> None:
        self._tool = "io" if tool == "input" else tool
        self._gizmo = None
        self.setCursor(self._idle_cursor())

    def set_io_mode(self, mode: str) -> None:
        self._io_mode = mode
        self._gizmo = None
        if self._tool == "io":
            self.setCursor(self._idle_cursor())

    def set_color(self, rgb) -> None:
        self._color = tuple(rgb)

    def current_color(self):
        return self._color

    def _io_at(self, mapped) -> int:
        if mapped is None:
            return -1
        best = -1
        best_distance = 24.0
        for index, io in enumerate(self._ios):
            x, y = self._project(io.point)
            distance = math.hypot(x - mapped[0], y - mapped[1])
            if distance <= best_distance:
                best = index
                best_distance = distance
        return best

    def _pick(self, mapped):
        if mapped is None:
            return None
        return self._mesh.pick(self._yaw, self._pitch, RENDER_SIZE, *mapped)

    def _click(self, pos) -> None:
        if not self.has_mesh():
            return
        mapped = self._to_render(pos)
        if mapped is None:
            return
        if self._tool == "paint":
            self._remember_paint()
            self._paint_to(mapped)
            return
        if self._tool != "io":
            return
        if self._io_mode == "spawn":
            hit = self._pick(mapped)
            if hit is None:
                return
            _index, point = hit
            self._ios.append(IOPoint(point, io_id=self.next_io_id()))
            self._selected = len(self._ios) - 1
            effects.play("click")
            self._render()
            return
        index = self._io_at(mapped)
        if index < 0:
            self._selected = -1
            self._render()
            return
        self._selected = index
        self._render()
        if self._io_mode == "edit" and callable(self.io_edit_requested):
            self.io_edit_requested(index)

    # ---- events -----------------------------------------------------
    def _idle_cursor(self) -> Qt.CursorShape:
        if self._tool == "io":
            if self._io_mode == "edit":
                return Qt.PointingHandCursor
            if self._io_mode in ("rotate", "move"):
                return Qt.SizeAllCursor
        return Qt.CrossCursor

    def _modifiers(self, event):
        getter = getattr(event, "modifiers", None)
        return getter() if getter else Qt.NoModifier

    def mousePressEvent(self, event):
        pos = event.position().toPoint()
        if event.button() == Qt.RightButton:
            # Right mouse button is the only way to orbit the model.
            self._drag = pos
            self.setCursor(Qt.ClosedHandCursor)
            return
        if event.button() != Qt.LeftButton:
            return
        if (self.has_mesh() and self._tool == "io"
                and self._io_mode in ("rotate", "move")):
            mapped = self._to_render(pos)
            handle = self._gizmo_handle_at(mapped)
            if handle is not None:
                io = self._ios[self._selected]
                mode, axis_index = handle
                axis = np.asarray(AXES[axis_index], dtype=np.float64)
                center = self._project(io.point)
                if mode == "rotate":
                    self._gizmo = {
                        "mode": "rotate",
                        "axis": axis_index,
                        "center": center,
                        "last_angle": math.atan2(mapped[1] - center[1],
                                                 mapped[0] - center[0]),
                        "accumulated": 0.0,
                        "matrix": io.matrix.copy(),
                    }
                else:
                    radius = self._gizmo_radius()
                    end = self._project(io.point + axis * radius)
                    self._gizmo = {
                        "mode": "move",
                        "axis": axis_index,
                        "mouse": mapped,
                        "point": io.point.copy(),
                        "screen_axis": (end[0] - center[0],
                                        end[1] - center[1]),
                        "radius": radius,
                    }
                self.setCursor(Qt.ClosedHandCursor)
                return
            self._selected = self._io_at(mapped)
            self._render()
            return
        self._click(pos)

    def mouseMoveEvent(self, event):
        point = event.position().toPoint()
        if self._gizmo is not None:
            mapped = self._to_render(point)
            if mapped is None:
                return
            io = self._ios[self._selected]
            if self._gizmo["mode"] == "rotate":
                cx, cy = self._gizmo["center"]
                angle = math.atan2(mapped[1] - cy, mapped[0] - cx)
                delta = angle - self._gizmo["last_angle"]
                while delta > math.pi:
                    delta -= 2.0 * math.pi
                while delta < -math.pi:
                    delta += 2.0 * math.pi
                self._gizmo["last_angle"] = angle
                self._gizmo["accumulated"] += delta
                total = self._gizmo["accumulated"]
                if self._modifiers(event) & Qt.ShiftModifier:
                    step = math.radians(22.5)
                    total = round(total / step) * step
                axis = np.asarray(AXES[self._gizmo["axis"]], dtype=np.float64)
                io.matrix = (_axis_angle_matrix(axis, total)
                             @ self._gizmo["matrix"])
            else:
                sx, sy = self._gizmo["screen_axis"]
                denom = sx * sx + sy * sy
                if denom > 1e-9:
                    start = self._gizmo["mouse"]
                    delta = (((mapped[0] - start[0]) * sx
                              + (mapped[1] - start[1]) * sy)
                             / denom * self._gizmo["radius"])
                    axis = np.asarray(AXES[self._gizmo["axis"]],
                                      dtype=np.float64)
                    io.point = self._gizmo["point"] + axis * delta
            self._render()
            return
        if self._drag is not None:
            self.orbit(point - self._drag)
            self._drag = point
            return
        if self._stroke is not None:
            self._paint_to(self._to_render(point))

    def mouseReleaseEvent(self, event):
        self._stroke = None
        if self._gizmo is not None:
            self._gizmo = None
            self.setCursor(self._idle_cursor())
        if self._drag is not None:
            self._drag = None
            self.setCursor(self._idle_cursor())


class FeaturesDialog(QDialog):
    """Tabs: Model (viewport + paint + IO) and Logic (node graph)."""

    def __init__(self, mesh_source="", graph=None, parent=None, connectors=None,
                 paint=None, size=None, slot_types=(), items=()):
        super().__init__(parent)
        self._slot_types = list(slot_types or ())
        self._items = list(items or ())
        self.setWindowTitle("Edit Features")
        # A real window frame: minimise, maximise, system menu and close.
        self.setWindowFlags(
            self.windowFlags()
            | Qt.WindowMinMaxButtonsHint
            | Qt.WindowSystemMenuHint
            | Qt.WindowCloseButtonHint)
        self.resize(980, 700)
        self.graph = graph
        layout = QVBoxLayout(self)
        self.tabs = QTabWidget()
        layout.addWidget(self.tabs, 1)

        self.canvas = ModelCanvas()
        self.canvas.slot_types = list(self._slot_types)
        self.canvas.item_size = size
        self.canvas.io_edit_requested = self._open_edit_io

        model_tab = QWidget()
        model_layout = QVBoxLayout(model_tab)
        bar = QHBoxLayout()

        bar.addWidget(QLabel("Tool:"))
        self.paint_tool_btn = QPushButton("Paint")
        self.paint_tool_btn.setCheckable(True)
        self.paint_tool_btn.setChecked(True)
        self.io_tool_btn = QPushButton("IO")
        self.io_tool_btn.setCheckable(True)
        self.tool_group = QButtonGroup(self)
        self.tool_group.setExclusive(True)
        self.tool_group.addButton(self.paint_tool_btn)
        self.tool_group.addButton(self.io_tool_btn)
        bar.addWidget(self.paint_tool_btn)
        bar.addWidget(self.io_tool_btn)

        self.paint_tools = QWidget()
        paint_row = QHBoxLayout(self.paint_tools)
        paint_row.setContentsMargins(14, 0, 0, 0)
        self.color_btn = QPushButton("Paint Color")
        self.color_btn.clicked.connect(self._pick_color)
        self.clear_paint_btn = QPushButton("Clear All Paint")
        self.clear_paint_btn.clicked.connect(lambda: self.canvas.clear_paint())
        self.undo_paint_btn = QPushButton("Undo Paint")
        self.undo_paint_btn.setShortcut(QKeySequence.Undo)
        self.undo_paint_btn.setToolTip("Take back the last brush stroke (Ctrl+Z)")
        self.undo_paint_btn.clicked.connect(self.canvas.undo_paint)
        paint_row.addWidget(self.color_btn)
        paint_row.addWidget(self.undo_paint_btn)
        paint_row.addWidget(self.clear_paint_btn)
        bar.addWidget(self.paint_tools)

        self.io_tools = QWidget()
        io_row = QHBoxLayout(self.io_tools)
        io_row.setContentsMargins(14, 0, 0, 0)
        self.io_mode_group = QButtonGroup(self)
        self.io_mode_group.setExclusive(True)
        self.io_mode_buttons = {}
        for label, mode in (("Spawn IO", "spawn"), ("Edit IO", "edit"),
                            ("Rotate", "rotate"), ("Move", "move")):
            button = QPushButton(label)
            button.setCheckable(True)
            button.setProperty("ioMode", mode)
            self.io_mode_group.addButton(button)
            self.io_mode_buttons[mode] = button
            io_row.addWidget(button)
        self.io_mode_buttons["spawn"].setChecked(True)
        bar.addWidget(self.io_tools)
        bar.addStretch(1)

        self.paint_tool_btn.toggled.connect(self._tool_changed)
        self.io_tool_btn.toggled.connect(self._tool_changed)
        self.io_mode_group.buttonClicked.connect(self._io_mode_changed)

        model_layout.addLayout(bar)
        model_layout.addWidget(self.canvas, 1)
        self.hint = QLabel()
        self.hint.setObjectName("detailHint")
        self.hint.setWordWrap(True)
        model_layout.addWidget(self.hint)
        if mesh_source:
            self.canvas.set_mesh(mesh_source)
        self.canvas.set_paint(paint or [])
        self.canvas.set_connectors(connectors or [])
        self._tool_changed()
        self._sync_color_swatch()
        self.tabs.addTab(model_tab, "Model")

        self.node_editor = NodeGraphDialog(
            graph, self, ios=self.canvas.io_summaries(),
            slot_types=self._slot_types, items=self._items)
        self.node_editor.setWindowFlags(Qt.Widget)
        for box in self.node_editor.findChildren(QDialogButtonBox):
            box.hide()
        self.tabs.addTab(self.node_editor, "Logic")
        self.tabs.currentChanged.connect(self._tab_changed)

        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self._accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    HINTS = {
        "paint": "Click a face to colour it, or hold and drag to paint many.",
        "spawn": "Click the model to add a numbered IO (a cable plug or slot).",
        "edit": "Click an IO to change its number or slot type.",
        "rotate": "Click a socket, then drag a ring to turn it. "
                  "Hold Shift to snap to 22.5 degrees.",
        "move": "Click a socket, then drag an arrow to slide it.",
    }

    def _tool_changed(self, _checked=False):
        painting = self.paint_tool_btn.isChecked()
        self.canvas.set_tool("paint" if painting else "io")
        self.paint_tools.setVisible(painting)
        self.io_tools.setVisible(not painting)
        self._io_mode_changed()

    def _io_mode_changed(self, _button=None):
        mode = self.io_mode_group.checkedButton().property("ioMode")
        self.canvas.set_io_mode(mode)
        hint = self.HINTS["paint" if self.paint_tool_btn.isChecked() else mode]
        self.hint.setText(hint + "  Right-drag turns the model; scroll zooms.")

    def _tab_changed(self, index):
        if self.tabs.widget(index) is getattr(self, "node_editor", None):
            self.node_editor.set_ios(self.canvas.io_summaries())
            self.node_editor.view.setFocus()    # Arrow keys move the graph.

    def _build_edit_io_dialog(self, index: int):
        io = self.canvas._ios[index]
        dialog = QDialog(self)
        dialog.setWindowTitle("Edit IO")
        dialog.setWindowFlags(
            dialog.windowFlags()
            | Qt.WindowMinMaxButtonsHint
            | Qt.WindowSystemMenuHint
            | Qt.WindowCloseButtonHint)
        dialog.setModal(True)
        dialog.resize(420, 180)
        layout = QVBoxLayout(dialog)
        intro = QLabel(
            "An IO is a cable plug or an item slot on your item. Logic nodes "
            "in the Logic tab pick it by its ID number.")
        intro.setObjectName("detailHint")
        intro.setWordWrap(True)
        layout.addWidget(intro)
        form = QFormLayout()
        id_edit = QLineEdit(io.id)
        id_edit.setValidator(QIntValidator(1, 999999, id_edit))
        id_edit.setPlaceholderText(str(index + 1))
        id_edit.setToolTip(
            "A number (1, 2, 3...) that logic nodes use to find this IO.")
        form.addRow("IO ID", id_edit)
        slot_combo = QComboBox()
        for name, entry in core.IO_SLOT_TYPES.items():
            slot_combo.addItem(entry["label"], name)
        for custom in self._slot_types:
            slot_combo.addItem(str(custom.get("name") or "Slot Type"),
                               str(custom.get("id") or ""))
        slot_combo.setCurrentIndex(max(0, slot_combo.findData(io.type)))
        slot_combo.setToolTip(
            "What this IO is: a power cable plug, or an item slot of a size.")
        form.addRow("Slot Type", slot_combo)
        layout.addLayout(form)
        buttons = QDialogButtonBox(QDialogButtonBox.Save
                                   | QDialogButtonBox.Cancel)
        delete_button = buttons.addButton("Delete IO",
                                          QDialogButtonBox.DestructiveRole)
        delete_button.clicked.connect(lambda: dialog.done(2))

        def save_io():
            new_id = id_edit.text().strip() or str(index + 1)
            for other_index, other in enumerate(self.canvas._ios):
                if other_index != index and str(other.id).strip() == new_id:
                    QMessageBox.warning(
                        dialog, "Duplicate IO ID",
                        f"Another IO already uses number {new_id}. Pick a "
                        "different number so logic nodes know which one "
                        "you mean.")
                    return
            dialog.accept()

        buttons.accepted.connect(save_io)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        return dialog, id_edit, slot_combo

    def _open_edit_io(self, index):
        if not (0 <= index < len(self.canvas._ios)):
            return
        io = self.canvas._ios[index]
        dialog, id_edit, slot_combo = self._build_edit_io_dialog(index)
        result = dialog.exec()
        if result == 2:
            del self.canvas._ios[index]
            if self.canvas._selected == index:
                self.canvas._selected = -1
            self.canvas._render()
            self.node_editor.set_ios(self.canvas.io_summaries())
            return
        if result != QDialog.Accepted:
            return
        io.id = id_edit.text().strip() or str(index + 1)
        io.type = str(slot_combo.currentData() or CABLE_PLUG)
        self.canvas._render()
        self.node_editor.set_ios(self.canvas.io_summaries())

    def _sync_color_swatch(self):
        red, green, blue = (
            int(round(max(0.0, min(1.0, value)) * 255))
            for value in self.canvas.current_color())
        self.color_btn.setStyleSheet(
            "QPushButton { background:#%02x%02x%02x; color:#111;"
            " padding: 6px 12px; font-size: 13px; border-radius: 8px;"
            " border: 1px solid #4d6fb5; }"
            " QPushButton:hover { border: 2px solid #7fb2ff; }"
            % (red, green, blue))

    def _pick_color(self):
        current = self.canvas.current_color()
        chosen = QColorDialog.getColor(
            QColor.fromRgbF(*current), self, "Paint Color")
        if chosen.isValid():
            self.canvas.set_color((chosen.redF(), chosen.greenF(), chosen.blueF()))
            self._sync_color_swatch()

    def _accept(self):
        graph = self.node_editor.to_graph()
        ios = [io for io in self.canvas.io_summaries() if io["id"]]
        try:
            compile_graph(graph, ios)
        except ValueError as exc:
            QMessageBox.warning(self, "Logic needs a fix", str(exc))
            return
        self.graph = graph
        self.accept()