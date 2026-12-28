"""The Megatech Orbital Platform, built from flat pieces and drawn turning."""
import math
from functools import lru_cache

import numpy as np

from PySide6.QtCore import QPointF
from PySide6.QtGui import QColor, QPainter, QPen, QPolygonF

WIDEST = 1.32               # How far the arms reach; the ring's edge is 1.
PITCH, ROLL = math.radians(27), math.radians(-13)
LIGHT = np.array((-0.45, 0.35, 0.82)) / math.hypot(0.45, 0.35, 0.82)
WHITE, PALE, GRAY, DARK = "#eef1f6", "#c9d1de", "#8d97a9", "#454d60"
BLUE, YELLOW, SCREEN = "#2f7fe0", "#ffbe3d", "#7fe3ff"


def _ring():
    """The flat ring: (four corners, colour) for every plate."""
    sides = 32
    bands = ((0.45, 0.50, BLUE, BLUE), (0.50, 0.55, DARK, DARK),
             (0.55, 0.88, WHITE, PALE), (0.88, 0.91, GRAY, GRAY),
             (0.91, 1.0, PALE, WHITE))

    def at(step, radius, z):
        angle = step * math.tau / sides
        return math.cos(angle) * radius, math.sin(angle) * radius, z

    for i in range(sides):
        for inner, outer, one, two in bands:
            yield ((at(i, inner, 0), at(i, outer, 0),
                    at(i + 1, outer, 0), at(i + 1, inner, 0)),
                   one if i // 2 % 2 else two)
        yield ((at(i, 1, 0), at(i, 1, -0.07), at(i + 1, 1, -0.07),
                at(i + 1, 1, 0)), YELLOW if i % 8 == 0 else GRAY)
        yield ((at(i + 1, 0.45, 0), at(i + 1, 0.45, -0.10),
                at(i, 0.45, -0.10), at(i, 0.45, 0)), GRAY)


def _tube(start, end, radius, end_radius, color, tip=None, sides=8):
    """A closed tube between two points."""
    start, end = np.array(start, float), np.array(end, float)
    along = (end - start) / np.linalg.norm(end - start)
    across = np.cross(along, (0, 0, 1) if abs(along[2]) < 0.9 else (1, 0, 0))
    across /= np.linalg.norm(across)
    other = np.cross(along, across)
    turns = [(i + 0.5) * math.tau / sides for i in range(sides)]
    rim = [across * math.cos(a) + other * math.sin(a) for a in turns]
    low = [start + spot * radius for spot in rim]
    high = [end + spot * end_radius for spot in rim]
    for i in range(sides):
        j = (i + 1) % sides
        yield (low[i], low[j], high[j], high[i]), color
    yield tuple(high), tip or color
    yield tuple(reversed(low)), tip or color


def _arm(way: int):
    """One of the two arms lying across the ring."""
    def at(x, y=0.0, z=0.11):
        return way * x, way * y, z

    yield from _tube(at(0.42), at(0.52), 0.07, 0.07, DARK, SCREEN)
    yield from _tube(at(0.52), at(0.80), 0.075, 0.095, WHITE)
    yield from _tube(at(0.80), at(0.85), 0.105, 0.105, BLUE)
    yield from _tube(at(0.85), at(1.05), 0.105, 0.105, WHITE)
    yield from _tube(at(1.05), at(1.09), 0.12, 0.12, YELLOW)
    yield from _tube(at(1.09), at(1.20), 0.12, 0.09, PALE, DARK)
    yield from _tube(at(1.10, 0.10, 0.13), at(1.17, 0.27, 0.15),
                     0.03, 0.05, WHITE, DARK)
    yield from _tube(at(1.10, -0.10, 0.13), at(1.17, -0.27, 0.15),
                     0.03, 0.05, WHITE, DARK)
    yield from _tube(at(1.13, 0, 0.20), at(1.17, 0, 0.37),
                     0.03, 0.05, WHITE, DARK)


@lru_cache(maxsize=1)
def _pieces():
    """All plates at once: corners in one long list, and for each plate where
    its corners start, its colour, the way it faces and its layer."""
    spots, starts, colors, facings, layers = [], [0], [], [], []
    for layer, parts in enumerate((_ring(), (*_arm(1), *_arm(-1)))):
        for corners, color in parts:
            corners = np.array(corners, float)
            facing = np.cross(corners[1] - corners[0], corners[2] - corners[0])
            spots.extend(corners)
            starts.append(len(spots))
            colors.append(QColor(color).getRgb()[:3])
            facings.append(facing / np.linalg.norm(facing))
            layers.append(layer)
    return (np.array(spots), np.array(starts), np.array(colors, float),
            np.array(facings), np.array(layers))


def _view(turn: float):
    """Rows giving a point's place across, down and towards the viewer."""
    c, s = math.cos(turn), math.sin(turn)
    yaw = np.array(((c, -s, 0), (s, c, 0), (0, 0, 1)))
    low, high = math.sin(PITCH), math.cos(PITCH)
    tip = np.array(((1, 0, 0), (0, low, -high), (0, high, low)))
    c, s = math.cos(ROLL), math.sin(ROLL)
    roll = np.array(((c, -s, 0), (s, c, 0), (0, 0, 1)))
    return yaw, roll @ tip


def draw(painter: QPainter, center: QPointF, radius: float,
         turn: float) -> None:
    """Draw the platform with its arms reaching ``radius`` from the centre."""
    spots, starts, colors, facings, layers = _pieces()
    yaw, tip = _view(turn)
    facings = facings @ yaw.T
    spots = spots @ (tip @ yaw).T
    depth = np.add.reduceat(spots[:, 2], starts[:-1]) / np.diff(starts)
    order = np.lexsort((depth, layers))
    order = order[(facings @ tip.T)[order, 2] > 0]      # Not seen from behind.
    light = 0.42 + 0.58 * np.maximum(0.0, facings @ LIGHT)
    # Shadows in space lean blue.
    tones = (colors * np.stack((light, light * 0.96 + 0.04,
                                light * 0.85 + 0.15), axis=1)).astype(int)
    size = radius / WIDEST
    points = [QPointF(x, y) for x, y in
              (spots[:, :2] * size + (center.x(), center.y())).tolist()]
    starts, tones = starts.tolist(), tones.tolist()
    painter.save()
    painter.setRenderHint(QPainter.Antialiasing)
    for piece in order.tolist():
        tone = QColor(*tones[piece])
        painter.setBrush(tone)
        # A thin edge in the same colour hides the gaps between plates.
        painter.setPen(QPen(tone, 0.6))
        painter.drawPolygon(QPolygonF(
            points[starts[piece]:starts[piece + 1]]))
    painter.restore()
