"""Custom item feature editor: a 3D model viewport plus the logic node graph.

The viewport has two tools: Paint (face colours) and IO (power-cable
connectors). IO points are drawn as small cable models and can be spawned,
edited, rotated and moved. The logic tab embeds the existing node graph editor.
Texture upload stays in the main item builder.
"""
import math
import tempfile
from pathlib import Path

import numpy as np

import core
from nodegraph import NodeGraphDialog, compile_graph

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import (QColor, QFont, QIntValidator, QPainter,
                           QPainterPath, QPen, QPixmap, QPolygonF)
from PySide6.QtWidgets import (
    QButtonGroup, QColorDialog, QComboBox, QDialog, QDialogButtonBox,
    QFormLayout, QHBoxLayout, QLabel, QLineEdit, QMessageBox, QPushButton,
    QTabWidget, QVBoxLayout, QWidget,
)

RENDER_SIZE = 560
BASE_GREY = 0.55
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

    __slots__ = ("point", "matrix", "id", "mode", "io_type")

    def __init__(self, point, rotation=(0.0, 0.0, 0.0), matrix=None,
                 io_id="", mode="take", io_type="cable_plug"):
        values = [float(value) for value in point]
        self.point = np.asarray(values[:3], dtype=np.float64)
        self.id = str(io_id or "")
        self.mode = "output" if str(mode or "").lower() == "output" else "take"
        self.io_type = ("power_io" if str(io_type or "").lower() == "power_io"
                        else "cable_plug")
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


class ModelCanvas(QLabel):
    """Software-rendered, orbitable model view with pick-based tools."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAlignment(Qt.AlignCenter)
        self.setMinimumSize(420, 420)
        self.setStyleSheet(
            "background:#17181c; border:1px solid #2b2d36; color:#8b909c;")
        self._source = ""
        self._tri = None
        self._yaw = 35.0
        self._pitch = 22.0
        self._zoom = 1.0
        self._tool = "paint"
        self._io_mode = "spawn"
        self._color = (0.5, 0.5, 0.5)
        self._face_colors = None
        self._ios: list[IOPoint] = []
        self._marker_tri = None
        self._marker_tried = False
        self._selected = -1
        self._drag = None
        self._gizmo = None
        self.io_edit_requested = None
        self._pixmap = None
        self.setText("Load a model to edit it here")

    # ---- data -------------------------------------------------------
    def set_mesh(self, source: str) -> None:
        self._source = str(source or "")
        self._face_colors = None
        self._ios = []
        self._selected = -1
        self._drag = None
        self._gizmo = None
        self._pixmap = None
        if not self._source:
            self._tri = None
            self.setText("No model yet. Upload or choose a model first.")
            return
        try:
            self._tri = core.load_mesh_triangles(self._source)
        except Exception as exc:  # noqa: BLE001
            self._tri = None
            self.setText(str(exc))
            return
        self._render()

    def has_mesh(self) -> bool:
        return self._tri is not None and len(self._tri) > 0

    def connectors(self):
        """Saved form: [x, y, z, pitch, yaw, roll, id, mode, type]."""
        return [[float(io.point[0]), float(io.point[1]), float(io.point[2]),
                 float(io.rotation[0]), float(io.rotation[1]),
                 float(io.rotation[2]), io.id, io.mode, io.io_type]
                for io in self._ios]

    def io_summaries(self):
        """Small dicts for the logic editor's IO dropdowns."""
        return [{"id": str(io.id or "").strip(), "mode": io.mode,
                 "type": io.io_type} for io in self._ios]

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
            mode = "take"
            io_type = "cable_plug"
            if isinstance(item, dict):
                point = item.get("point") or item.get("location") or (0, 0, 0)
                rotation = item.get("rotation") or (0, 0, 0)
                io_id = str(item.get("id") or io_id)
                mode = str(item.get("mode") or "take")
                io_type = str(item.get("type") or item.get("io_type")
                              or "cable_plug")
            else:
                values = list(item or [])
                point = values[:3]
                rotation = values[3:6] if len(values) >= 6 else (0, 0, 0)
                if len(values) > 6 and str(values[6]).strip():
                    io_id = str(values[6])
                if len(values) > 7 and isinstance(values[7], str):
                    mode = values[7]
                if len(values) > 8 and isinstance(values[8], str):
                    io_type = values[8]
            try:
                self._ios.append(IOPoint(
                    point, rotation, io_id=io_id, mode=mode,
                    io_type=io_type))
            except (TypeError, ValueError, IndexError):
                continue
        self._selected = -1
        if self.has_mesh():
            self._render()

    def paint_changes(self):
        """Changed faces as [index, r, g, b] (base fill is 0.55 grey)."""
        if self._face_colors is None:
            return []
        base = BASE_GREY
        out = []
        for index, color in enumerate(self._face_colors):
            if (abs(color[0] - base) > 1e-4 or abs(color[1] - base) > 1e-4
                    or abs(color[2] - base) > 1e-4):
                out.append([index, round(float(color[0]), 4),
                            round(float(color[1]), 4), round(float(color[2]), 4)])
        return out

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

    def clear_paint(self) -> None:
        self._face_colors = None
        if self.has_mesh():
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

    def _marker_layout(self):
        """Marker mesh, scale and slightly surface-raised points for each IO."""
        marker = self._marker_mesh()
        if marker is None or not len(marker) or not self.has_mesh():
            return None
        flat = self._tri.reshape(-1, 3)
        m_flat = marker.reshape(-1, 3)
        marker_extent = max(float((m_flat.max(0) - m_flat.min(0)).max()), 1e-6)
        factor = 1.0  # Native game size: both meshes are in the same units.
        center = (flat.min(0) + flat.max(0)) / 2.0
        points = []
        for io in self._ios:
            direction = io.point - center
            distance = float(np.linalg.norm(direction))
            if distance > 1e-9:
                # Nudge the plug out of the surface so it is not half-buried.
                direction = direction / distance * (marker_extent * 0.25)
            else:
                direction = np.zeros(3)
            points.append(io.point + direction)
        return marker, factor, points

    def _markers(self):
        layout = self._marker_layout()
        if layout is None:
            return []
        marker, factor, points = layout
        out = []
        for index, io in enumerate(self._ios):
            out.append({
                "triangles": marker,
                "point": points[index],
                "matrix": io.matrix,
                "scale": factor,
                "color": ((0.92, 0.55, 0.18) if index == self._selected
                          else (0.68, 0.17, 0.14)),
            })
        return out

    def _render(self) -> None:
        if not self.has_mesh():
            return
        try:
            out = core.render_mesh_preview(
                self._source, Path(tempfile.gettempdir()) / "aoy_feature.png",
                size=RENDER_SIZE, yaw=self._yaw, pitch=self._pitch,
                triangles=self._tri, face_colors=self._face_colors,
                markers=self._markers())
        except Exception as exc:  # noqa: BLE001
            self.setText(str(exc))
            return
        pixmap = QPixmap(str(out))
        if pixmap.isNull():
            self.setText("Could not render the model.")
            return
        if self._ios:
            pixmap = self._draw_ios(pixmap)
        self._pixmap = pixmap
        self._apply_zoom()

    def _apply_zoom(self) -> None:
        if self._pixmap is None or self._pixmap.isNull():
            return
        self.setPixmap(self._pixmap.scaled(
            self.size() * self._zoom, Qt.KeepAspectRatio,
            Qt.SmoothTransformation))

    def _project(self, point):
        tri = self._tri
        flat = tri.reshape(-1, 3)
        lo, hi = flat.min(0), flat.max(0)
        center = (lo + hi) / 2.0
        extent = max(float((hi - lo).max()), 1e-6)
        scale = 0.86 * RENDER_SIZE / extent
        ang = np.radians(self._yaw)
        rz = np.array([[np.cos(ang), -np.sin(ang), 0],
                       [np.sin(ang), np.cos(ang), 0], [0, 0, 1]])
        tilt = np.radians(self._pitch)
        rx = np.array([[1, 0, 0], [0, np.cos(tilt), -np.sin(tilt)],
                       [0, np.sin(tilt), np.cos(tilt)]])
        v = (np.asarray(point, dtype=np.float64) - center) @ rz.T @ rx.T
        return v[0] * scale + RENDER_SIZE / 2.0, -v[2] * scale + RENDER_SIZE / 2.0

    def _draw_ios(self, pixmap: QPixmap) -> QPixmap:
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.Antialiasing)
        layout = self._marker_layout()
        use_mesh = layout is not None
        points = layout[2] if use_mesh else []
        radius = 12.0
        if use_mesh:
            marker, factor, _points = layout
            m_flat = marker.reshape(-1, 3)
            marker_size = max(
                float((m_flat.max(0) - m_flat.min(0)).max()) * factor, 1e-6)
            flat = self._tri.reshape(-1, 3)
            model_extent = max(
                float((flat.max(0) - flat.min(0)).max()), 1e-6)
            radius = max(8.0, marker_size * (0.86 * RENDER_SIZE
                                             / model_extent) * 0.7)
        gizmo = (self._tool == "io" and self._io_mode in ("rotate", "move")
                 and 0 <= self._selected < len(self._ios))
        label_font = QFont("Segoe UI", 8, QFont.Bold)
        for index, io in enumerate(self._ios):
            x, y = self._project(points[index] if use_mesh else io.point)
            if use_mesh:
                if index == self._selected and not gizmo:
                    painter.save()
                    painter.translate(x, y)
                    painter.setBrush(Qt.NoBrush)
                    painter.setPen(QPen(QColor("#ffd166"), 2, Qt.DashLine))
                    painter.drawEllipse(QPointF(0, 0), radius, radius)
                    painter.restore()
            else:
                self._paint_cable(painter, x, y, io, index == self._selected)
            if io.id:
                painter.setFont(label_font)
                painter.setPen(QPen(QColor("#eef1f7")))
                painter.drawText(QRectF(x - 40, y + 12, 80, 15),
                                 Qt.AlignHCenter | Qt.AlignTop, io.id)
        if gizmo:
            self._draw_gizmo(painter, self._ios[self._selected])
        painter.end()
        return pixmap

    # ---- transform gizmo -------------------------------------------
    def _pixels_per_world(self) -> float:
        flat = self._tri.reshape(-1, 3)
        extent = max(float((flat.max(0) - flat.min(0)).max()), 1e-6)
        return 0.86 * RENDER_SIZE / extent

    def _gizmo_radius(self) -> float:
        return 55.0 / max(self._pixels_per_world(), 1e-9)

    def _ring_points(self, io, axis_index: int, radius: float):
        u = np.asarray(AXES[(axis_index + 1) % 3], dtype=np.float64)
        v = np.asarray(AXES[(axis_index + 2) % 3], dtype=np.float64)
        points = []
        for step in range(73):
            angle = 2.0 * math.pi * step / 72.0
            world = io.point + radius * (math.cos(angle) * u
                                         + math.sin(angle) * v)
            x, y = self._project(world)
            points.append(QPointF(x, y))
        return points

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

    def _to_render(self, pos):
        pixmap = self.pixmap()
        if pixmap is None or pixmap.isNull():
            return None
        width, height = pixmap.width(), pixmap.height()
        ox = (self.width() - width) / 2.0
        oy = (self.height() - height) / 2.0
        scale = width / RENDER_SIZE
        return (pos.x() - ox) / scale, (pos.y() - oy) / scale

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
        return core.pick_mesh_triangle(
            self._tri, RENDER_SIZE, self._yaw, self._pitch,
            mapped[0], mapped[1])

    def _click(self, pos) -> None:
        if not self.has_mesh():
            return
        mapped = self._to_render(pos)
        if mapped is None:
            return
        if self._tool == "paint":
            hit = self._pick(mapped)
            if hit is None:
                return
            index, _point = hit
            if self._face_colors is None:
                self._face_colors = np.full((len(self._tri), 3), BASE_GREY)
            self._face_colors[index] = self._color
            self._render()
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
        if self._tool == "io" and self._io_mode in ("rotate", "move"):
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
            self._yaw -= (point.x() - self._drag.x()) * 0.5
            self._pitch = max(-89.0, min(89.0,
                self._pitch - (point.y() - self._drag.y()) * 0.35))
            self._drag = point
            self._render()

    def mouseReleaseEvent(self, event):
        if self._gizmo is not None:
            self._gizmo = None
            self.setCursor(self._idle_cursor())
        if self._drag is not None:
            self._drag = None
            self.setCursor(self._idle_cursor())

    def wheelEvent(self, event):
        if event.angleDelta().y() > 0:
            self._zoom = min(4.0, self._zoom * 1.15)
        else:
            self._zoom = max(0.4, self._zoom / 1.15)
        self._apply_zoom()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._apply_zoom()


class FeaturesDialog(QDialog):
    """Tabs: Model (viewport + paint + IO) and Logic (node graph)."""

    def __init__(self, mesh_source="", graph=None, parent=None, connectors=None,
                 paint=None):
        super().__init__(parent)
        self.setWindowTitle("Edit Features")
        # A real window frame: minimise, maximise, system menu and close.
        self.setWindowFlags(
            self.windowFlags()
            | Qt.WindowMinMaxButtonsHint
            | Qt.WindowSystemMenuHint
            | Qt.WindowCloseButtonHint)
        self.setStyleSheet("""
            QDialog, QWidget { background-color: #191d26; color: #eef1f7; }
            QLabel { background: transparent; }
            QLabel#detailHint { color: #8e9bb3; }
            QPushButton { background-color: #101d38; color: #eef1f7;
                          border: 1px solid #263b63; border-radius: 10px;
                          padding: 12px 18px; font-size: 16px; }
            QPushButton:hover { background-color: #1b2e52; }
            QPushButton:pressed { background-color: #0b1427; }
            QPushButton:checked { background-color: #1b2e52;
                                  border: 2px solid #4d6fb5; }
        """)
        self.resize(980, 700)
        self.graph = graph
        layout = QVBoxLayout(self)
        self.tabs = QTabWidget()
        self.tabs.setStyleSheet(
            "QTabWidget::pane { border: 1px solid #33405a;"
            " border-radius: 8px; top: -1px; }"
            " QTabBar::tab { background: #101d38; color: #aab6cc;"
            " border: 1px solid #263b63; border-bottom: none;"
            " border-top-left-radius: 8px; border-top-right-radius: 8px;"
            " padding: 10px 26px; margin-right: 4px; min-width: 110px;"
            " font-size: 15px; font-weight: 600; }"
            " QTabBar::tab:selected { background: #1b2e52; color: #ffffff;"
            " border-color: #4d6fb5; }"
            " QTabBar::tab:hover { background: #1b2e52; color: #eef1f7; }")
        layout.addWidget(self.tabs, 1)

        self.canvas = ModelCanvas()
        self.canvas.io_edit_requested = self._open_edit_io

        model_tab = QWidget()
        model_layout = QVBoxLayout(model_tab)
        bar = QHBoxLayout()

        tool_style = (
            "QPushButton { padding: 8px 18px; font-size: 14px;"
            " font-weight: 600; border-radius: 8px; }"
            " QPushButton:checked { background-color: #1b2e52;"
            " border: 2px solid #4d6fb5; }")
        compact_style = (
            "QPushButton { padding: 6px 12px; font-size: 13px;"
            " border-radius: 8px; }"
            " QPushButton:checked { background-color: #1b2e52;"
            " border: 2px solid #4d6fb5; }")

        bar.addWidget(QLabel("Tool:"))
        self.paint_tool_btn = QPushButton("Paint")
        self.paint_tool_btn.setCheckable(True)
        self.paint_tool_btn.setChecked(True)
        self.paint_tool_btn.setStyleSheet(tool_style)
        self.io_tool_btn = QPushButton("IO")
        self.io_tool_btn.setCheckable(True)
        self.io_tool_btn.setStyleSheet(tool_style)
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
        self.clear_paint_btn.setStyleSheet(compact_style)
        self.clear_paint_btn.clicked.connect(lambda: self.canvas.clear_paint())
        paint_row.addWidget(self.color_btn)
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
            button.setStyleSheet(compact_style)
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
        self.hint = QLabel(
            "Paint: click a face to colour it (Paint Color / Clear All Paint). "
            "IO: Spawn IO drops a numbered power-cable socket where you click. "
            "Click Edit IO, then click a socket to change its number, choose "
            "Cable Plug or Power IO, or set its default power action. Rotate "
            "shows three axis rings; Move shows three axis arrows (click an IO "
            "first). Hold Shift while rotating to snap to 22.5 degrees. Hold "
            "the right mouse button and drag to orbit; scroll zooms.")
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
            graph, self, ios=self.canvas.io_summaries())
        self.node_editor.setWindowFlags(Qt.Widget)
        for box in self.node_editor.findChildren(QDialogButtonBox):
            box.hide()
        self.tabs.addTab(self.node_editor, "Logic")
        self.tabs.currentChanged.connect(self._tab_changed)

        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self._accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _tool_changed(self, _checked=False):
        if self.paint_tool_btn.isChecked():
            self.canvas.set_tool("paint")
            self.paint_tools.show()
            self.io_tools.hide()
        elif self.io_tool_btn.isChecked():
            self.canvas.set_tool("io")
            self.paint_tools.hide()
            self.io_tools.show()
            self._io_mode_changed(self.io_mode_group.checkedButton())

    def _io_mode_changed(self, button=None):
        if button is None:
            button = self.io_mode_group.checkedButton()
        if button is not None and button.property("ioMode"):
            self.canvas.set_io_mode(button.property("ioMode"))

    def _tab_changed(self, index):
        if self.tabs.widget(index) is getattr(self, "node_editor", None):
            self.node_editor.set_ios(self.canvas.io_summaries())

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
        dialog.resize(480, 330)
        dialog.setStyleSheet(
            "QDialog { background:#171b24; }"
            " QLabel { color:#eef1f7; background:transparent; }"
            " QLabel#ioHint { color:#9fb0cc; }"
            " QLineEdit, QComboBox { background:#101d38; color:#eef1f7;"
            " border:1px solid #263b63; border-radius:6px; padding:6px; }"
            " QPushButton { background:#101d38; color:#eef1f7;"
            " border:1px solid #263b63; border-radius:8px; padding:8px 16px; }"
            " QPushButton:hover { background:#1b2e52; }")
        layout = QVBoxLayout(dialog)
        intro = QLabel(
            "An IO is a power-cable socket on your item. Logic nodes in the "
            "Logic tab pick this socket by its ID number.")
        intro.setObjectName("ioHint")
        intro.setWordWrap(True)
        layout.addWidget(intro)
        form = QFormLayout()
        id_edit = QLineEdit(io.id)
        id_edit.setValidator(QIntValidator(1, 999999, id_edit))
        id_edit.setPlaceholderText(str(index + 1))
        id_edit.setToolTip(
            "A number (1, 2, 3...) that logic nodes use to find this socket.")
        type_combo = QComboBox()
        type_combo.addItem("Cable Plug (power socket)", "cable_plug")
        type_combo.addItem("Power IO (socket for logic)", "power_io")
        type_combo.setCurrentIndex(1 if io.io_type == "power_io" else 0)
        type_combo.setToolTip(
            "Both types can connect cables and both work with logic nodes. "
            "Pick Power IO for sockets your item's logic uses.")
        mode_combo = QComboBox()
        mode_combo.addItem("Take Power (default for logic)", "take")
        mode_combo.addItem("Output Power (default for logic)", "output")
        mode_combo.setCurrentIndex(1 if io.mode == "output" else 0)
        mode_combo.setToolTip(
            "This only sets the starting choice when you drop a new Give / "
            "Take Power node. You can still change it on the node itself.")
        form.addRow("IO ID", id_edit)
        form.addRow("Socket type", type_combo)
        form.addRow("Default power action", mode_combo)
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
        return dialog, id_edit, mode_combo, type_combo

    def _open_edit_io(self, index):
        if not (0 <= index < len(self.canvas._ios)):
            return
        io = self.canvas._ios[index]
        dialog, id_edit, mode_combo, type_combo = (
            self._build_edit_io_dialog(index))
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
        io.mode = str(mode_combo.currentData() or "take")
        io.io_type = str(type_combo.currentData() or "cable_plug")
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
        io_types = {str(io["id"]): str(io["type"])
                    for io in self.canvas.io_summaries() if io["id"]}
        try:
            compile_graph(graph, io_types)
        except ValueError as exc:
            QMessageBox.warning(self, "Logic needs a fix", str(exc))
            return
        self.graph = graph
        self.accept()