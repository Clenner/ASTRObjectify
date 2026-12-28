"""Colours, stylesheet and the animated home-screen backdrop."""
import math
import random
from pathlib import Path

import effects

from PySide6.QtCore import QPointF, QSizeF, Qt, QTimer
from PySide6.QtGui import (QColor, QLinearGradient, QPainter, QPainterPath,
                           QPixmap, QRadialGradient)
from PySide6.QtSvgWidgets import QSvgWidget
from PySide6.QtWidgets import QWidget

ACCENT = "#ffb454"

HERE = Path(__file__).resolve().parent
CHECK = (HERE / "check.svg").as_posix()

STYLE = """
QWidget { background-color: #151a24; color: #eef1f7; font-size: 14px; }
QLabel, QCheckBox, QRadioButton { background: transparent; }
QCheckBox::indicator { width: 16px; height: 16px; border: 1px solid #5479c4;
    border-radius: 5px; background-color: #0f1420; }
QCheckBox::indicator:checked { background-color: #ffb454;
    border-color: #ffcf8f; image: url("%CHECK%"); }
QCheckBox::indicator:disabled { border-color: #2b3a5a; }
QLabel#subtitle { font-size: 15px; color: #a9b7d3; }
QLabel#sync { padding: 3px 10px; font-weight: 600; background: #0f1420;
    border-radius: 10px; }
QLabel#pageTitle { font-size: 24px; font-weight: 700; }
QLabel#detailHint { color: #8e9bb3; }
QLabel#warning { color: #e8c46a; }
QLabel#detailTitle { font-size: 22px; font-weight: 600; }
QLabel#detailRecipe { font-size: 15px; color: #c7d2e6; }

QPushButton { background-color: #1a2745; border: 1px solid #2c4270;
    border-radius: 9px; padding: 8px 16px; }
QPushButton:hover { background-color: #24375f; border-color: #5479c4; }
QPushButton:pressed { background-color: #0f1930; }
QPushButton:focus { border-color: #7fa4ee; }
QPushButton:checked { background-color: #2b4680; border-color: #8fb1f5; }
QPushButton:disabled { color: #66718a; background-color: #161d2c;
    border-color: #232c40; }
QPushButton:default { border-color: #ffb454; }
QPushButton#home { font-size: 17px; padding: 14px 18px; border-radius: 14px;
    background-color: rgba(26, 39, 69, 225); }
QPushButton#home:hover { background-color: #2a4070; border-color: #8fb1f5; }
QPushButton#primary, QPushButton#homePrimary { background-color: #ffb454;
    color: #20160a; border: 1px solid #ffcf8f; font-weight: 700; }
QPushButton#homePrimary { font-size: 17px; padding: 14px 18px;
    border-radius: 14px; }
QPushButton#primary:hover, QPushButton#homePrimary:hover {
    background-color: #ffc67d; }
QPushButton#primary:pressed, QPushButton#homePrimary:pressed {
    background-color: #e79b3b; }
QPushButton#recent { padding: 6px 12px; font-size: 13px;
    background-color: rgba(26, 39, 69, 190); }
QPushButton#rowbtn { padding: 4px 8px; font-size: 13px; border-radius: 6px; }
QPushButton#navbtn { text-align: left; padding: 8px 12px; }
QPushButton#module { text-align: left; border-radius: 16px; }
QPushButton#square { border-radius: 6px; padding: 0; border-color: #4d6fb5; }
QPushButton#square:checked { background-color: #6f93e0; border-color: #a9c1f0; }
QPushButton#pip { border-radius: 9px; padding: 0; border-color: #4d6fb5; }
QPushButton#pip:checked { background-color: #eef1f7; border-color: #eef1f7; }

QLineEdit, QPlainTextEdit, QTextEdit, QTextBrowser, QComboBox, QSpinBox,
QDoubleSpinBox { background-color: #0f1420; border: 1px solid #2b3a5a;
    border-radius: 7px; padding: 5px 8px; selection-background-color: #3f66b5; }
QLineEdit:focus, QPlainTextEdit:focus, QTextEdit:focus, QComboBox:focus,
QSpinBox:focus, QDoubleSpinBox:focus { border-color: #7fa4ee; }
QLineEdit:disabled, QComboBox:disabled, QSpinBox:disabled,
QDoubleSpinBox:disabled { color: #66718a; background-color: #131925; }
QComboBox QAbstractItemView, QListView { background-color: #0f1420;
    border: 1px solid #2b3a5a; selection-background-color: #2b4680; }
QListWidget, QTableWidget, QTreeWidget { background-color: #0f1420;
    border: 1px solid #2b3a5a; border-radius: 8px; outline: 0; }
QListWidget::item { padding: 6px; border-radius: 6px; }
QListWidget::item:hover { background-color: #1a2745; }
QListWidget::item:selected { background-color: #2b4680; color: #ffffff; }
QHeaderView::section { background-color: #1a2234; border: none; padding: 6px; }
QScrollArea { border: none; }

QTabWidget::pane { border: none; border-top: 1px solid #2b3a5a; top: -1px; }
QTabBar::tab { background: #131925; color: #a9b7d3; border: 1px solid #2b3a5a;
    border-bottom: none; border-top-left-radius: 8px;
    border-top-right-radius: 8px; padding: 9px 26px; margin-right: 4px;
    font-weight: 600; }
QTabBar::tab:hover { color: #ffffff; }
QTabBar::tab:selected { background: #24375f; color: #ffffff; }

QScrollBar:vertical { background: transparent; width: 12px; margin: 2px; }
QScrollBar:horizontal { background: transparent; height: 12px; margin: 2px; }
QScrollBar::handle { background: #324568; border-radius: 4px; }
QScrollBar::handle:vertical { min-height: 32px; }
QScrollBar::handle:horizontal { min-width: 32px; }
QScrollBar::handle:hover { background: #4d6fb5; }
QScrollBar::add-line, QScrollBar::sub-line { width: 0; height: 0; }
QScrollBar::add-page, QScrollBar::sub-page { background: transparent; }

QProgressBar { background: #0f1420; border: 1px solid #2b3a5a;
    border-radius: 7px; min-height: 12px; text-align: center; }
QProgressBar::chunk { background: #ffb454; border-radius: 6px; }
QToolTip { background-color: #232d43; color: #eef1f7; border: 1px solid #4d6fb5;
    padding: 5px; }

QMenuBar { background-color: #10141d; padding: 2px 6px;
    border-bottom: 1px solid #27324a; }
QMenuBar::item { background: transparent; padding: 6px 12px;
    border-radius: 6px; margin: 2px; }
QMenuBar::item:selected { background-color: #24375f; }
QMenu { background-color: #1a2132; border: 1px solid #33456b; padding: 6px; }
QMenu::item { background: transparent; padding: 7px 28px 7px 30px;
    border-radius: 6px; }
QMenu::item:selected { background-color: #2b4680; }
QMenu::item:disabled { color: #66718a; }
QMenu::separator { height: 1px; background: #33405a; margin: 6px 10px; }
QMenu::icon { padding-left: 8px; }
QMenu::indicator { width: 14px; height: 14px; margin-left: 8px;
    border: 1px solid #5479c4; border-radius: 4px; background: #0f1420; }
QMenu::indicator:checked { background: #ffb454; border-color: #ffcf8f;
    image: url("%CHECK%"); }
""".replace("%CHECK%", CHECK)


class Title(QSvgWidget):
    """The app's name in lettering that matches Astroneer's A emblem."""

    def __init__(self, parent=None):
        super().__init__(str(HERE / "logo.svg"), parent)
        self.setStyleSheet("background: transparent;")
        self.setAccessibleName("ASTRObjectify")
        shape = self.renderer().viewBoxF()
        self.setFixedSize(460, round(460 * shape.height() / shape.width()))


class SpaceBackdrop(QWidget):
    """Home-screen background: drifting stars and a slowly turning Sylva."""

    LAND = ("#2f9c5c", "#4fb06a", "#1f7f74", "#56b98a", "#a8654e", "#6a4f98")

    def __init__(self, parent=None):
        super().__init__(parent)
        pick = random.Random(7)
        self._stars = [(pick.random(), pick.random(), pick.uniform(0.5, 1.8),
                        pick.uniform(0, math.tau)) for _ in range(130)]
        # Surface marks: (angle, height, size, colour), spread evenly.
        def spot():
            return pick.uniform(0, math.tau), math.sin(
                pick.uniform(-1.35, 1.35)) * 0.96

        self._marks = [(*spot(), pick.uniform(0.08, 0.2), pick.choice(self.LAND))
                       for _ in range(90)]
        for _ in range(95):             # Clouds: clumps with a blue underside.
            angle, level = spot()
            puffs = [(angle + pick.uniform(-0.16, 0.16),
                      max(-0.97, min(0.97, level + pick.uniform(-0.08, 0.08))),
                      pick.uniform(0.045, 0.085)) for _puff in range(3)]
            self._marks += [(a + 0.015, min(0.98, y + 0.025), size, "#8fb4d8")
                            for a, y, size in puffs]
            self._marks += [(*puff, "#eef6ff") for puff in puffs]
        self._time = 0.0
        self._timer = QTimer(self)
        self._timer.setInterval(66)
        self._planet = None         # (what it shows, picture)
        self._timer.timeout.connect(self._tick)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._timer.start()

    def hideEvent(self, event) -> None:
        super().hideEvent(event)
        self._timer.stop()

    def _tick(self) -> None:
        if effects.motion_on() and self.window().isActiveWindow():
            self._time += self._timer.interval() / 1000.0
            self.update()

    def paintEvent(self, _event) -> None:
        width, height = self.width(), self.height()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        sky = QLinearGradient(0, 0, width * 0.3, height)
        sky.setColorAt(0.0, QColor("#0c1020"))
        sky.setColorAt(0.6, QColor("#1a2140"))
        sky.setColorAt(1.0, QColor("#33284e"))
        painter.fillRect(self.rect(), sky)

        painter.setPen(Qt.NoPen)
        for x, y, size, phase in self._stars:
            glow = 0.55 + 0.45 * math.sin(self._time * 1.3 + phase)
            painter.setBrush(QColor(225, 233, 255, int(70 + 160 * glow)))
            drift = (x + self._time * 0.0012 * size) % 1.0
            painter.drawEllipse(QPointF(drift * width, y * height), size, size)
        radius = min(width, height) * 0.27
        picture = self._planet_picture(radius)
        side = radius * 2.5
        painter.drawPixmap(QPointF(width * 0.87 - side / 2,
                                   height * 0.74 - side / 2), picture)
        painter.end()

    def _planet_picture(self, radius: float) -> QPixmap:
        """The planet turns slowly, so redraw it only about 4 times a second."""
        ratio = self.devicePixelRatioF()
        key = (int(self._time * 4), radius, ratio)
        if self._planet is None or self._planet[0] != key:
            side = radius * 2.5
            picture = QPixmap(QSizeF(side * ratio, side * ratio).toSize())
            picture.setDevicePixelRatio(ratio)
            picture.fill(Qt.transparent)
            painter = QPainter(picture)
            painter.setRenderHint(QPainter.Antialiasing)
            self._paint_planet(painter, QPointF(side / 2, side / 2), radius)
            painter.end()
            self._planet = (key, picture)
        return self._planet[1]

    def surface(self, radius: float):
        """Visible surface marks as (x, y, width, height, colour)."""
        for angle, level, size, color in self._marks:
            turn = angle + self._time * 0.03
            facing = math.cos(turn)
            if facing > 0:
                across = math.sqrt(1 - level * level)
                yield (math.sin(turn) * across * radius, level * radius,
                       size * radius * max(0.2, facing),
                       size * radius * max(0.35, across), color)

    def _paint_planet(self, painter, center, radius) -> None:
        painter.setPen(Qt.NoPen)
        glow = QRadialGradient(center, radius * 1.25)
        glow.setColorAt(0.78, QColor(110, 205, 255, 130))
        glow.setColorAt(1.0, QColor(110, 205, 255, 0))
        painter.setBrush(glow)
        painter.drawEllipse(center, radius * 1.25, radius * 1.25)

        painter.save()
        disc = QPainterPath()
        disc.addEllipse(center, radius, radius)
        painter.setClipPath(disc)
        painter.fillPath(disc, QColor("#277f7c"))
        for x, y, width, height, color in self.surface(radius):
            painter.setBrush(QColor(color))
            painter.drawEllipse(center + QPointF(x, y), width, height)
        shade = QRadialGradient(center - QPointF(radius * 0.4, radius * 0.45),
                                radius * 1.6)
        shade.setColorAt(0.0, QColor(255, 255, 255, 30))
        shade.setColorAt(0.45, QColor(20, 40, 90, 40))
        shade.setColorAt(1.0, QColor(10, 12, 45, 225))
        painter.fillPath(disc, shade)
        painter.restore()
