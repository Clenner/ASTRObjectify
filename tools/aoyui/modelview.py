"""A picture box for 3D models and images, shared by the preview and editor.

Drawing happens when Qt repaints, so any number of mouse moves between two
frames costs a single render. While the model turns it is drawn smaller, then
sharpened as soon as it stops.
"""
import math

import core
import loading

from PySide6.QtCore import QRectF, Qt, QTimer
from PySide6.QtGui import QImage, QKeySequence, QPainter, QPixmap, QShortcut
from PySide6.QtWidgets import QLabel

RENDER_SIZE = 560       # Picture coordinates used by clicks and overlays.
MOVING_SIZE = 400
SHARP_SIZE = 1120
START_YAW, START_PITCH = 35.0, -22.0


class ModelView(QLabel):
    """Shows a mesh that can be turned and zoomed, an image, or a message."""

    def __init__(self, text: str, parent=None):
        super().__init__(parent)
        self.setAlignment(Qt.AlignCenter)
        self.setWordWrap(True)
        self.set_backdrop("#191c21")
        self._mesh = None
        self._image = None
        self._pixels = None
        self._dirty = False
        self._size = SHARP_SIZE
        self._yaw, self._pitch, self._zoom = START_YAW, START_PITCH, 1.0
        self._settle = QTimer(self)
        self._settle.setSingleShot(True)
        self._settle.setInterval(140)
        self._settle.timeout.connect(self._sharpen)
        self.setText(text)

    # ---- content ----------------------------------------------------
    def set_backdrop(self, color: str) -> None:
        self.setStyleSheet(
            f"background:{color}; border:1px solid #2b3a5a;"
            " border-radius:10px; color:#8e9bb3;")

    def setText(self, text: str) -> None:
        """Show a message instead of the current picture."""
        self._mesh = self._image = self._pixels = None
        self._dirty = False
        super().setText(text)

    def show_mesh(self, triangles) -> None:
        mesh = core.MeshView(triangles)
        self.setText("")
        self._mesh = mesh
        self.invalidate()

    def show_image(self, path: str) -> bool:
        image = QImage(str(path))
        self.setText("Could not read that image." if image.isNull() else "")
        self._image = None if image.isNull() else image
        self.update()
        return self._image is not None

    def has_picture(self) -> bool:
        return self._mesh is not None or self._image is not None

    # ---- hooks for the editor ---------------------------------------
    def face_colors(self):
        return None

    def markers(self):
        return []

    def paint_overlay(self, painter: QPainter) -> None:
        """Draw on top of the model, in RENDER_SIZE coordinates."""

    # ---- view -------------------------------------------------------
    def invalidate(self) -> None:
        """Redraw the model at the next repaint."""
        self._dirty = self._mesh is not None
        self.update()

    def orbit(self, delta) -> None:
        self._yaw -= delta.x() * 0.5
        self._pitch = max(-89.0, min(89.0, self._pitch - delta.y() * 0.35))
        self._size = MOVING_SIZE
        self._settle.start()
        self.invalidate()

    def _sharpen(self) -> None:
        self._size = SHARP_SIZE
        self.invalidate()

    def reset_view(self) -> None:
        self._yaw, self._pitch, self._zoom = START_YAW, START_PITCH, 1.0
        self.invalidate()

    def set_zoom(self, value: float) -> None:
        self._zoom = max(0.4, min(8.0, value))
        self.update()

    def wheelEvent(self, event) -> None:
        if self.has_picture():
            self.set_zoom(self._zoom * math.pow(1.15, event.angleDelta().y() / 120))
        event.accept()

    def picture_rect(self) -> QRectF:
        width = height = RENDER_SIZE
        if self._mesh is None and self._image is not None:
            width, height = self._image.width(), self._image.height()
        scale = self._zoom * min(self.width() / width, self.height() / height)
        rect = QRectF(0, 0, width * scale, height * scale)
        rect.moveCenter(QRectF(self.rect()).center())
        return rect

    def _to_render(self, pos):
        """Widget position to picture coordinates."""
        if self._mesh is None:
            return None
        rect = self.picture_rect()
        scale = rect.width() / RENDER_SIZE
        return (pos.x() - rect.x()) / scale, (pos.y() - rect.y()) / scale

    def _project(self, point):
        x, y, _depth, _view = self._mesh.project(
            point, self._yaw, self._pitch, RENDER_SIZE)
        return x, y

    def _draw_model(self) -> None:
        size = self._size
        self._pixels = self._mesh.render(
            self._yaw, self._pitch, size, self.face_colors(), self.markers(),
            background=0)
        self._image = QImage(self._pixels.data, size, size, size * 4,
                             QImage.Format_ARGB32_Premultiplied)
        self._dirty = False

    def paintEvent(self, event) -> None:
        super().paintEvent(event)
        if self._dirty:
            self._draw_model()
        if self._image is None:
            return
        painter = QPainter(self)
        painter.setRenderHints(QPainter.SmoothPixmapTransform
                               | QPainter.Antialiasing)
        painter.setClipRect(self.rect().adjusted(2, 2, -2, -2))
        rect = self.picture_rect()
        painter.drawImage(rect, self._image)
        if self._mesh is not None:
            painter.translate(rect.topLeft())
            painter.scale(rect.width() / RENDER_SIZE, rect.width() / RENDER_SIZE)
            self.paint_overlay(painter)
        painter.end()


class PreviewBox(ModelView):
    """Inline preview of a model or image; drag to rotate a model."""

    def __init__(self, parent=None):
        self._mark = None
        super().__init__("", parent)
        self.setMinimumSize(340, 380)
        self._last = None
        self._dark = True
        self.setFocusPolicy(Qt.StrongFocus)
        # Keyboard zoom for people without a mouse wheel.
        for sequence, factor in (("=", 1.2), ("+", 1.2),
                                 ("-", 1 / 1.2), ("_", 1 / 1.2)):
            shortcut = QShortcut(QKeySequence(sequence), self)
            shortcut.setContext(Qt.WidgetShortcut)
            shortcut.activated.connect(
                lambda f=factor: self.set_zoom(self._zoom * f))

    def set_resolved(self, target: str, texture: bool) -> None:
        """Show a prepared asset: a PNG for textures, a mesh for geometry."""
        if texture:
            self.show_image(target)
            return
        try:
            self.show_model(core.load_mesh_triangles(target))
        except Exception as exc:  # noqa: BLE001
            self.setText(str(exc))

    def show_model(self, triangles) -> None:
        self.show_mesh(triangles)
        self.setCursor(Qt.OpenHandCursor)

    def show_picture(self, picture: QPixmap) -> None:
        self.setText("")
        self._image = picture.toImage()
        self.update()

    def set_busy(self, busy: bool) -> None:
        """Show the loading animation in the middle of the preview."""
        if self._mark is not None:
            self._mark.deleteLater()
            self._mark = None
        if busy:
            self.setText("")
            self._mark = loading.indicator(self, 110)
            self._mark.show()
            self._place_mark()

    def _place_mark(self) -> None:
        if self._mark is not None:
            self._mark.adjustSize()
            self._mark.move(self.rect().center() - self._mark.rect().center())

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._place_mark()

    def setText(self, text: str) -> None:
        self.set_busy(False)
        super().setText(text)
        self.setCursor(Qt.ArrowCursor)

    def toggle_background(self) -> None:
        """Swap the preview backdrop between dark and white."""
        self._dark = not self._dark
        self.set_backdrop("#191c21" if self._dark else "#ffffff")

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton and self._mesh is not None:
            self._last = event.position().toPoint()
            self.setCursor(Qt.ClosedHandCursor)

    def mouseMoveEvent(self, event):
        if self._last is not None:
            point = event.position().toPoint()
            self.orbit(point - self._last)
            self._last = point

    def mouseReleaseEvent(self, _event):
        if self._last is not None:
            self._last = None
            self.setCursor(Qt.OpenHandCursor)

    def mouseDoubleClickEvent(self, _event):
        self.reset_view()


def game_icon(object_path: str) -> QPixmap:
    """A game texture as a pixmap; empty when it can't be read."""
    if not str(object_path).startswith("/Game/"):
        return QPixmap()
    try:
        return QPixmap(str(core.preview_texture_path(object_path, use_kit=False)))
    except Exception:  # Pictures are a bonus; never let one block the editor.
        return QPixmap()
