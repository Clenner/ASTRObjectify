"""Astroneer's planets, painted once as a map and wrapped around a ball.

The map is stored with extra in-between columns, so the ball can turn by a small
fraction of a pixel on every frame instead of in visible steps.
"""
import math
import random
from functools import lru_cache

import numpy as np

from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import (QColor, QImage, QPainter, QPainterPath, QPen,
                           QPolygonF)

MAP_W, MAP_H = 2048, 1024
FINE = 4                    # In-between columns stored per map pixel.
PART = 6                    # Bits kept below a column, so that pixels change
                            # one after another and never all at once.
TILT = math.radians(14)

# name: (ground, terrain colours, cover shape, cover colour, its shadow, glow)
PLANETS = {
    "Sylva": ("#277f7c", ("#2f9c5c", "#4fb06a", "#1f7f74", "#56b98a",
                          "#a8654e", "#6a4f98"),
              "clouds", "#eef6ff", "#8fb4d8", "#6ecdff"),
    "Desolo": ("#8a8286", ("#a59c98", "#767082", "#c99a2e", "#b9ada4",
                           "#6b6a7c", "#d9a83a"),
               "", "", "", "#c9c2d6"),
    "Calidor": ("#c2571f", ("#e08a2c", "#a8341f", "#f0a63c", "#8c2a22",
                            "#d96f24"),
                "dunes", "#f6d9b8", "#b9794f", "#ffb070"),
    "Vesania": ("#6b3fa8", ("#8a4fc4", "#4b3a9c", "#a35ad0", "#4a7fd0",
                            "#7a3a92"),
                "swirls", "#f3c6f2", "#a878c4", "#e79cff"),
    "Novus": ("#6a4fae", ("#e0633f", "#8f63c9", "#4a3f9c", "#d9784f",
                          "#7a4fa0", "#3f58b0"),
              "", "", "", "#8fe0e6"),
    "Glacio": ("#1f8f8c", ("#2bb3a6", "#17706f", "#3fc9bd", "#1a5f78",
                           "#54b8c9"),
               "clouds", "#e4fbf8", "#8ccfd2", "#8ff0ff"),
    "Atrox": ("#6f7f2a", ("#4f9a34", "#8f6a2c", "#a7c23a", "#6b4a3c",
                          "#5fae3a"),
              "blobs", "#dcd069", "#9a8f3c", "#d8f07a"),
    # From the game's own colours for it; its storms are dark and glow pink.
    "Aeoluz": ("#3d8a6c", ("#6860ca", "#7f7bc2", "#3fae8c", "#d15a45",
                           "#e0813f", "#ed7eb4", "#47a5a8"),
               "storms", "#3a2036", "#ff4f8b", "#ff8fc4"),
}


def _spot(pick):
    """An evenly spread place on the ball, as (longitude, latitude)."""
    return pick.uniform(0, math.tau), math.asin(pick.uniform(-0.985, 0.985))


def _place(lon, lat, x, y):
    """Map position of a small offset (in radians) from a place."""
    lat2 = max(-1.5, min(1.5, lat + y))
    stretch = 1 / max(0.12, math.cos(lat2))
    return QPointF((lon + x * stretch) / math.tau * MAP_W,
                   (lat2 / math.pi + 0.5) * MAP_H)


def _shapes(name: str):
    """Everything on a planet as (kind, points, colour, width)."""
    _ground, land, cover, color, shadow, _glow = PLANETS[name]
    pick = random.Random(name)
    for _ in range(240 if not cover else 170):
        lon, lat = _spot(pick)
        size, turn = pick.uniform(0.09, 0.26), pick.uniform(0, math.tau)
        sides = pick.randint(4, 6)
        yield "fill", [_place(lon, lat,
                              math.cos(turn + i * math.tau / sides) * size
                              * pick.uniform(0.6, 1.0),
                              math.sin(turn + i * math.tau / sides) * size
                              * pick.uniform(0.6, 1.0))
                       for i in range(sides)], pick.choice(land), 0

    lines = []
    if cover in ("clouds", "blobs", "storms"):
        big = 1.0 if cover == "clouds" else 1.5
        for _ in range({"clouds": 150, "blobs": 110, "storms": 34}[cover]):
            lon, lat = _spot(pick)
            heading = pick.uniform(0, math.tau)
            points = []
            x = y = 0.0
            for _step in range(pick.randint(2, 5)):
                points.append(_place(lon, lat, x, y))
                heading += pick.uniform(-0.9, 0.9)
                x += math.cos(heading) * 0.075 * big
                y += math.sin(heading) * 0.075 * big
            lines.append((points, pick.uniform(0.07, 0.13) * big))
    elif cover == "dunes":
        for _ in range(46):
            lon, lat = _spot(pick)
            phase, tilt = pick.uniform(0, math.tau), pick.uniform(-0.25, 0.25)
            length = pick.uniform(0.6, 1.5)
            lines.append(([_place(lon, lat, t * length,
                                  tilt * t + 0.09 * math.sin(phase + t * 5))
                           for t in (i / 24 for i in range(25))],
                          pick.uniform(0.02, 0.05)))
    elif cover == "swirls":
        for _ in range(60):
            lon, lat = _spot(pick)
            start, way = pick.uniform(0, math.tau), pick.choice((-1, 1))
            size = pick.uniform(0.13, 0.27)
            lines.append(([_place(lon, lat,
                                  size * t * math.cos(start + way * t * 11),
                                  size * t * math.sin(start + way * t * 11))
                           for t in (i / 44 for i in range(3, 45))], 0.045))
    for points, width in lines:
        lower = [point + QPointF(3, 11) for point in points]
        yield "line", lower, shadow, width
        yield "line", points, color, width


@lru_cache(maxsize=2)
def planet_map(name: str) -> np.ndarray:
    """The planet's flat map as packed pixels, FINE times wider."""
    image = QImage(MAP_W, MAP_H, QImage.Format_RGB32)
    image.fill(QColor(PLANETS[name][0]))
    painter = QPainter(image)
    painter.setRenderHint(QPainter.Antialiasing)
    for kind, points, color, width in _shapes(name):
        if kind == "fill":
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(color))
        else:
            painter.setBrush(Qt.NoBrush)
            painter.setPen(QPen(QColor(color), width / math.pi * MAP_H,
                                Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
            path = QPainterPath(points[0])
            for point in points[1:]:
                path.lineTo(point)
        xs = [point.x() for point in points]
        for shift in (-MAP_W, 0, MAP_W):        # Wrap around the seam.
            if max(xs) + shift < -200 or min(xs) + shift > MAP_W + 200:
                continue
            painter.save()
            painter.translate(shift, 0)
            if kind == "fill":
                painter.drawPolygon(QPolygonF(points))
            else:
                painter.drawPath(path)
            painter.restore()
    painter.end()
    pixels = np.frombuffer(image.constBits(), np.uint8).reshape(
        MAP_H, MAP_W, 4).astype(np.uint16)
    after = np.roll(pixels, -1, axis=1)
    fine = np.empty((MAP_H, MAP_W * FINE, 4), np.uint8)
    for step in range(FINE):
        fine[:, step::FINE] = (pixels * (FINE - step) + after * step) >> 2
    return fine.view(np.uint32).reshape(MAP_H, MAP_W * FINE)


class Ball:
    """Turns a planet map into a ball picture ``size`` pixels wide."""

    def __init__(self, name: str, size: int):
        self.size = size
        self._map = planet_map(name).ravel()
        axis = (np.arange(size) + 0.5) / size * 2 - 1
        x, y = np.meshgrid(axis, axis)
        far = np.maximum(1.0, np.hypot(x, y) / 0.9995)
        x, y = x / far, y / far
        z = np.sqrt(np.maximum(0.0, 1 - x * x - y * y))
        side = x * math.cos(TILT) - y * math.sin(TILT)
        up = x * math.sin(TILT) + y * math.cos(TILT)
        lat = np.arcsin(np.clip(up, -1, 1))
        row = np.clip((lat / math.pi + 0.5) * MAP_H, 0, MAP_H - 1)
        across = MAP_W * FINE << PART
        self._row = row.astype(np.intp) * MAP_W * FINE
        self._col = (np.round(np.arctan2(side, z) / math.tau * across)
                     .astype(np.intp))
        self._at = np.empty_like(self._col)
        self._pixels = np.empty((size, size), np.uint32)

    def picture(self, turn: float) -> QImage:
        """The ball after turning ``turn`` radians; valid until the next call."""
        across = MAP_W * FINE << PART
        shift = round((-turn % math.tau) / math.tau * across)
        np.add(self._col, shift, out=self._at)
        np.bitwise_and(self._at, across - 1, out=self._at)
        np.right_shift(self._at, PART, out=self._at)
        np.add(self._at, self._row, out=self._at)
        self._map.take(self._at, out=self._pixels, mode="clip")
        return QImage(self._pixels.data, self.size, self.size, self.size * 4,
                      QImage.Format_RGB32)
