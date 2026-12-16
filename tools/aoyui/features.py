"""Custom item feature editor: a 3D model viewport plus the logic node graph.

Phase 1: orbit/zoom the model, paint face colours, and drop power-cable input
markers. The logic tab embeds the existing node graph editor. Texture upload
stays in the main item builder.
"""
import tempfile
from pathlib import Path

import numpy as np

import core
from nodegraph import NodeGraphDialog, compile_graph

from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QColor, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (
    QColorDialog, QComboBox, QDialog, QDialogButtonBox, QHBoxLayout, QLabel,
    QMessageBox, QPushButton, QTabWidget, QVBoxLayout, QWidget,
)

RENDER_SIZE = 560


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
        self._tool = "rotate"
        self._color = (0.85, 0.30, 0.24)
        self._face_colors = None
        self._connectors = []
        self._pixmap = None
        self._drag = None
        self.setText("Load a model to edit it here")

    # ---- data -------------------------------------------------------
    def set_mesh(self, source: str) -> None:
        self._source = str(source or "")
        self._face_colors = None
        self._connectors = []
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
        return list(self._connectors)

    def set_connectors(self, connectors) -> None:
        self._connectors = [np.asarray(c, dtype=np.float64)
                            for c in (connectors or [])]
        if self.has_mesh():
            self._render()

    def clear_connectors(self) -> None:
        if not self._connectors:
            return
        self._connectors = []
        if self.has_mesh():
            self._render()

    def paint_changes(self):
        """Changed faces as [index, r, g, b] (base fill is 0.55 grey)."""
        if self._face_colors is None:
            return []
        base = 0.55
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
        self._face_colors = np.full((len(self._tri), 3), 0.55)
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
    def _render(self) -> None:
        if not self.has_mesh():
            return
        try:
            out = core.render_mesh_preview(
                self._source, Path(tempfile.gettempdir()) / "aoy_feature.png",
                size=RENDER_SIZE, yaw=self._yaw, pitch=self._pitch,
                triangles=self._tri, face_colors=self._face_colors)
        except Exception as exc:  # noqa: BLE001
            self.setText(str(exc))
            return
        pixmap = QPixmap(str(out))
        if pixmap.isNull():
            self.setText("Could not render the model.")
            return
        if self._connectors:
            pixmap = self._draw_connectors(pixmap)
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

    def _draw_connectors(self, pixmap: QPixmap) -> QPixmap:
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.Antialiasing)
        for point in self._connectors:
            x, y = self._project(point)
            painter.setPen(QPen(QColor("#4b7bec"), 2))
            painter.setBrush(QColor(75, 123, 236, 120))
            painter.drawEllipse(QPointF(x, y), 8, 8)
        painter.end()
        return pixmap

    # ---- tools ------------------------------------------------------
    def set_tool(self, tool: str) -> None:
        self._tool = tool
        self.setCursor(Qt.CrossCursor if tool != "rotate" else Qt.OpenHandCursor)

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

    def _click(self, pos) -> None:
        if not self.has_mesh():
            return
        mapped = self._to_render(pos)
        if mapped is None:
            return
        hit = core.pick_mesh_triangle(
            self._tri, RENDER_SIZE, self._yaw, self._pitch, mapped[0], mapped[1])
        if hit is None:
            return
        index, point = hit
        if self._tool == "paint":
            if self._face_colors is None:
                self._face_colors = np.full((len(self._tri), 3), 0.55)
            self._face_colors[index] = self._color
            self._render()
        elif self._tool == "input":
            self._connectors.append(np.asarray(point, dtype=np.float64))
            self._render()

    # ---- events -----------------------------------------------------
    def _idle_cursor(self) -> Qt.CursorShape:
        return Qt.OpenHandCursor if self._tool == "rotate" else Qt.CrossCursor

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            if self._tool == "rotate":
                self._drag = event.position().toPoint()
                self.setCursor(Qt.ClosedHandCursor)
            else:
                self._click(event.position().toPoint())
        elif event.button() in (Qt.RightButton, Qt.MiddleButton):
            # Orbit with the right or middle button whatever tool is active, so
            # the model can always be dragged around while painting or placing.
            self._drag = event.position().toPoint()
            self.setCursor(Qt.ClosedHandCursor)
        else:
            return

    def mouseMoveEvent(self, event):
        if self._drag is not None:
            point = event.position().toPoint()
            self._yaw -= (point.x() - self._drag.x()) * 0.5
            self._pitch = max(-89.0, min(89.0,
                self._pitch - (point.y() - self._drag.y()) * 0.35))
            self._drag = point
            self._render()

    def mouseReleaseEvent(self, event):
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
    """Tabs: Model (viewport + paint + power input) and Logic (node graph)."""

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

        model_tab = QWidget()
        model_layout = QVBoxLayout(model_tab)
        bar = QHBoxLayout()
        self.tool_combo = QComboBox()
        self.tool_combo.addItem("Rotate", "rotate")
        self.tool_combo.addItem("Paint", "paint")
        self.tool_combo.addItem("Place Power Input", "input")
        self.tool_combo.currentIndexChanged.connect(self._tool_changed)
        bar.addWidget(QLabel("Tool:"))
        bar.addWidget(self.tool_combo)
        self.color_btn = QPushButton("Paint colour")
        self.color_btn.setStyleSheet("background:#d94f3d;")
        self.color_btn.clicked.connect(self._pick_color)
        bar.addWidget(self.color_btn)
        self.clear_paint_btn = QPushButton("Clear paint")
        self.clear_paint_btn.clicked.connect(lambda: self.canvas.clear_paint())
        bar.addWidget(self.clear_paint_btn)
        self.clear_inputs_btn = QPushButton("Clear inputs")
        self.clear_inputs_btn.clicked.connect(
            lambda: self.canvas.clear_connectors())
        bar.addWidget(self.clear_inputs_btn)
        bar.addStretch(1)
        model_layout.addLayout(bar)
        self.canvas = ModelCanvas()
        model_layout.addWidget(self.canvas, 1)
        self.hint = QLabel(
            "Drag to orbit (right- or middle-drag works with any tool), scroll "
            "to zoom. Paint recolours the face under the cursor and is baked "
            "into the surface texture on save. Place Power Input drops a "
            "connector on the model; Clear inputs removes the ones you placed.")
        self.hint.setObjectName("detailHint")
        self.hint.setWordWrap(True)
        model_layout.addWidget(self.hint)
        self.tabs.addTab(model_tab, "Model")

        self.node_editor = NodeGraphDialog(graph, self)
        self.node_editor.setWindowFlags(Qt.Widget)
        for box in self.node_editor.findChildren(QDialogButtonBox):
            box.hide()
        self.tabs.addTab(self.node_editor, "Logic")

        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self._accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

        if mesh_source:
            self.canvas.set_mesh(mesh_source)
        self.canvas.set_paint(paint or [])
        self.canvas.set_connectors(connectors or [])

    def _tool_changed(self, _index):
        self.canvas.set_tool(self.tool_combo.currentData())

    def _pick_color(self):
        current = self.canvas.current_color()
        chosen = QColorDialog.getColor(
            QColor.fromRgbF(*current), self, "Paint colour")
        if chosen.isValid():
            self.canvas.set_color((chosen.redF(), chosen.greenF(), chosen.blueF()))
            self.color_btn.setStyleSheet(
                "background:#%02x%02x%02x;" % (chosen.red(), chosen.green(),
                                               chosen.blue()))

    def _accept(self):
        graph = self.node_editor.to_graph()
        try:
            compile_graph(graph)
        except ValueError as exc:
            QMessageBox.warning(self, "Logic error", str(exc))
            return
        self.graph = graph
        self.accept()