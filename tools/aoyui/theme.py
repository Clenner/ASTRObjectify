"""Colours, stylesheet and the animated home-screen backdrop."""
import colorsys
import json
import math
import random
import time
from dataclasses import asdict, dataclass, fields, replace
from functools import lru_cache
from pathlib import Path
from string import Template

import effects
import orbital
from planets import PLANETS, Ball

from PySide6.QtCore import QObject, QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import (QBrush, QColor, QImage, QLinearGradient, QPainter,
                           QPixmap, QRadialGradient, QTransform)
from PySide6.QtSvgWidgets import QSvgWidget
from PySide6.QtWidgets import QApplication, QLabel, QWidget

HERE = Path(__file__).resolve().parent
SETTING = "appearance"
LOADERS = {"bar": "Bar", "circle": "Dots: wandering circle",
           "shapes": "Dots: changing animations"}


PLATFORM = "Megatech Orbital Platform"      # Shown in place of a planet.


@dataclass(frozen=True)
class Look:
    """Everything the Appearance window can change."""

    accent: str = "#ffb454"
    background: str = "#151a24"
    button: str = "#1a2745"
    text: str = "#eef1f7"
    sky_top: str = "#0c1020"
    sky_middle: str = "#1a2140"
    sky_bottom: str = "#33284e"
    planet: str = "Sylva"       # Empty for no planet; or PLATFORM.
    orbiting: str = "Sylva"     # The planet behind the platform.
    spin: int = 30              # 0 (still) to 100.
    stars: bool = True
    picture: str = ""           # Path of a picture shown instead of the sky.
    dim: int = 35               # How much the picture is darkened, in percent.
    loader: str = "bar"         # What moves while loading, from LOADERS.

    def dump(self) -> str:
        return json.dumps(asdict(self))

    @classmethod
    def load(cls, stored) -> "Look":
        """Read a saved look, using the default for anything unusable."""
        try:
            data = json.loads(stored)
        except (TypeError, ValueError):
            return cls()
        if not isinstance(data, dict):
            return cls()
        good = {}
        for field in fields(cls):
            value = data.get(field.name)
            if type(value) is not type(field.default):
                continue
            if isinstance(field.default, str) and field.default[:1] == "#":
                if not QColor.isValidColorName(value):
                    continue
                value = QColor(value).name()
            elif (field.name == "planet"
                  and value not in ("", PLATFORM, *PLANETS)):
                continue
            elif field.name == "orbiting" and value not in PLANETS:
                continue
            elif field.name == "loader" and value not in LOADERS:
                continue
            elif field.name in ("spin", "dim"):
                value = max(0, min(100, value))
            good[field.name] = value
        return cls(**good)


COLORS = ("accent", "background", "button", "text",
          "sky_top", "sky_middle", "sky_bottom")


def _preset(*colors) -> Look:
    return Look(**dict(zip(COLORS, colors)))


PRESETS = {
    "Default": Look(),
    "Midnight": _preset("#7aa2ff", "#0b0c10", "#191c26", "#eceef4",
                        "#030407", "#0a0d18", "#161a2e"),
    "Violet": _preset("#f08cff", "#1a1426", "#33224f", "#f4eefb",
                      "#120a22", "#2c1748", "#5a2a6a"),
    "Desert": _preset("#ff8f4a", "#211713", "#472a1e", "#fbf0e8",
                      "#1a0d0b", "#45201a", "#8a4526"),
    "Ice": _preset("#6fe3e1", "#10201f", "#173c42", "#eafaf9",
                   "#06141c", "#0f3542", "#1f6a70"),
    "Toxic": _preset("#c8e04a", "#171b12", "#2f3a1c", "#f2f6e6",
                     "#0c1209", "#24331a", "#4d5a22"),
}
# Presets with a light mode of their own; the others are turned around.
LIGHT = {"Default": _preset("#d9701a", "#eef1f6", "#d5def0", "#1c2436",
                            "#8fb8ea", "#c0d8f4", "#f6dcc6")}


# ---- Colour maths ---------------------------------------------------------
def mix(first: str, second: str, amount: float) -> str:
    """``amount`` of the way from the first colour to the second."""
    a, b = QColor(first), QColor(second)
    return QColor(*(round(x + (y - x) * amount) for x, y in
                    zip(a.getRgb()[:3], b.getRgb()[:3]))).name()


def _light(color: str) -> float:
    parts = [v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4
             for v in QColor(color).getRgbF()[:3]]
    return 0.2126 * parts[0] + 0.7152 * parts[1] + 0.0722 * parts[2]


def contrast(first: str, second: str) -> float:
    """How well two colours stand apart: 1 (not at all) to 21."""
    high, low = sorted((_light(first), _light(second)), reverse=True)
    return (high + 0.05) / (low + 0.05)


@lru_cache(maxsize=256)
def readable(color: str, back: str, wanted: float = 4.5) -> str:
    """The colour, pushed towards black or white until it can be read."""
    end = max(("#000000", "#ffffff"), key=lambda c: contrast(c, back))
    for step in range(11):
        tried = mix(color, end, step / 10)
        if contrast(tried, back) >= wanted:
            return tried
    return end


def _bright(color: str) -> str:
    """A clearly visible version of a colour, for lines and highlights."""
    red, green, blue = QColor(color).getRgbF()[:3]
    hue, strength, value = colorsys.rgb_to_hsv(red, green, blue)
    value = 0.77 if value < 0.6 else 0.55
    return QColor.fromRgbF(*colorsys.hsv_to_rgb(hue, strength * 0.92,
                                                value)).name()


# ---- Light and dark mode --------------------------------------------------
def is_light(look: Look) -> bool:
    return _light(look.background) >= 0.2


def _turned(color: str) -> str:
    """The same colour, as light as it was dark. Twice gives it back."""
    parts = QColor(color).getRgb()[:3]
    move = 255 - max(parts) - min(parts)
    return QColor(*(part + move for part in parts)).name()


def _colors(look: Look) -> dict:
    return {name: getattr(look, name) for name in COLORS}


def in_mode(look: Look, light: bool) -> Look:
    """The same look in light or dark mode."""
    if is_light(look) == light:
        return look
    for title, other in LIGHT.items():
        pair = PRESETS[title], other
        if _colors(look) == _colors(pair[not light]):
            return replace(look, **_colors(pair[light]))
    turned = replace(look, **{name: _turned(color) for name, color
                              in _colors(look).items() if name != "accent"})
    if is_light(turned) == light:
        return turned
    # A middling grey stays the same when turned around.
    default = LIGHT["Default"] if light else PRESETS["Default"]
    return replace(look, **{**_colors(default), "accent": look.accent})


def by_mode(dark: str, light: str) -> str:
    """Whichever of two colours belongs to the mode the app is in."""
    return light if is_light(_current) else dark


def drawn(color: str, back: str = "#ffffff") -> str:
    """A bright line colour, made darker where light mode needs it."""
    return readable(color, back, 3) if is_light(_current) else color


@lru_cache(maxsize=2)
def _picture(path: str, _stamp) -> QImage:
    return QImage(path)


def picture(look: Look) -> QImage:
    """The chosen background picture; empty when there is none."""
    try:
        stamp = Path(look.picture).stat().st_mtime if look.picture else 0
    except OSError:
        return QImage()
    return _picture(look.picture, stamp) if look.picture else QImage()


def _sky(look: Look) -> str:
    """Roughly the colour behind the home-screen title."""
    image = picture(look)
    if image.isNull():
        return mix(look.sky_top, look.sky_middle, 0.6)
    average = image.scaled(1, 1, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
    return mix(average.pixelColor(0, 0).name(), "#000000", look.dim / 100)


@lru_cache(maxsize=16)
def tones(look: Look) -> dict[str, str]:
    """Every colour the app uses, worked out from the chosen ones."""
    bg, button, accent = look.background, look.button, look.accent
    dark = _light(bg) < 0.2
    line = _bright(button)
    text = readable(look.text, bg)
    field = mix(bg, "#000000", 0.27) if dark else mix(bg, "#ffffff", 0.6)
    picked = mix(button, line, 0.36)
    sky = _sky(look)
    glass = QColor(button)
    return {
        "bg": bg, "field": field, "text": text,
        "panel": mix(bg, button, 0.45),
        "edge": mix(bg, line, 0.3),
        "soft": readable(mix(text, bg, 0.3), bg),
        "dim": readable(mix(text, bg, 0.42), bg),
        "off": mix(text, bg, 0.6), "off_fill": mix(bg, field, 0.4),
        "warn": readable("#e8c46a", bg), "bad": readable("#ff9b8a", bg),
        "button": button, "on_button": readable(look.text, button),
        "button_soft": readable(mix(readable(look.text, button), button, 0.3),
                                button),
        "button_edge": mix(button, line, 0.32),
        "hover": mix(button, line, 0.2),
        "pressed": mix(button, "#000000", 0.35 if dark else 0.12),
        "picked": picked, "on_picked": readable(look.text, picked),
        "line": line, "focus": mix(line, text, 0.3),
        "glass": f"rgba({glass.red()}, {glass.green()}, {glass.blue()}, 225)",
        "accent": accent, "accent_edge": mix(accent, "#ffffff", 0.4),
        "accent_hi": mix(accent, "#ffffff", 0.25),
        "accent_lo": mix(accent, "#000000", 0.12),
        "on_accent": max(("#20160a", "#ffffff"),
                         key=lambda c: contrast(c, accent)),
        "sky_text": readable("#ffffff" if _light(sky) < 0.35 else "#101522",
                             sky),
        "sky_soft": readable(mix("#ffffff" if _light(sky) < 0.35 else
                                 "#101522", sky, 0.28), sky),
    }


def tinted(picture: QPixmap, name: str) -> QPixmap:
    """The game's icons are white; on light colours, draw them dark."""
    color = QColor(tone(name))
    if color.lightnessF() > 0.5:
        return picture
    result = QPixmap(picture)
    painter = QPainter(result)
    painter.setCompositionMode(QPainter.CompositionMode_SourceIn)
    painter.fillRect(result.rect(), color)
    painter.end()
    return result


# ---- Applying a look ------------------------------------------------------
class _Signals(QObject):
    changed = Signal()


signals = _Signals()
_current = Look()


def current() -> Look:
    return _current


def tone(name: str) -> str:
    """One of the current colours, by its name in :func:`tones`."""
    return tones(_current)[name]


def apply(look: Look) -> None:
    """Show a look everywhere, straight away."""
    global _current
    _current = look
    colors = tones(look)
    check = "check" if colors["on_accent"] == "#20160a" else "check-light"
    style = Template(STYLE).substitute(
        colors, check=(HERE / f"{check}.svg").as_posix(),
        arrow=(HERE / "arrow.svg").as_posix())
    app = QApplication.instance()
    if app.styleSheet() != style:
        app.setStyleSheet(style)
    signals.changed.emit()


STYLE = """
QWidget { background-color: $bg; color: $text; font-size: 14px; }
QLabel, QCheckBox, QRadioButton { background: transparent; }
QCheckBox::indicator { width: 16px; height: 16px; border: 1px solid $line;
    border-radius: 5px; background-color: $field; }
QCheckBox::indicator:checked { background-color: $accent;
    border-color: $accent_edge; image: url("$check"); }
QCheckBox:disabled { color: $off; }
QCheckBox::indicator:disabled { border-color: $edge;
    background-color: $off_fill; }
QCheckBox::indicator:checked:disabled { background-color: $off; }
QLabel#subtitle { font-size: 15px; color: $sky_soft; }
QLabel#sync { padding: 3px 10px; font-weight: 600; background: $button;
    color: $on_button;
    border-radius: 10px; }
QLabel#pageTitle { font-size: 15px; font-weight: 700; }
QLabel#detailHint { color: $dim; }
QLabel#warning { color: $warn; }
QLabel#section { font-size: 16px; font-weight: 600; }
QLabel#cardTitle { font-size: 13px; color: $button_soft; }
QLabel#cardText { font-size: 15px; font-weight: 600; color: $on_button; }
QLabel#detailTitle { font-size: 22px; font-weight: 600; }
QLabel#detailRecipe { font-size: 15px; color: $soft; }

QPushButton { background-color: $button; color: $on_button; border: 1px solid $button_edge;
    border-radius: 9px; padding: 8px 16px; }
QPushButton:hover { background-color: $hover; border-color: $line; }
QPushButton:pressed { background-color: $pressed; }
QPushButton:focus { border-color: $focus; }
QPushButton:checked { background-color: $picked; color: $on_picked; border-color: $focus; }
QPushButton:disabled { color: $off; background-color: $off_fill;
    border-color: $edge; }
QPushButton:default { border-color: $accent; }
QPushButton#home { font-size: 17px; padding: 14px 18px; border-radius: 14px;
    background-color: $glass; }
QPushButton#home:hover { background-color: $hover; border-color: $focus; }
QPushButton#primary, QPushButton#homePrimary { background-color: $accent;
    color: $on_accent; border: 1px solid $accent_edge; font-weight: 700; }
QPushButton#homePrimary { font-size: 17px; padding: 14px 18px;
    border-radius: 14px; }
QPushButton#primary:hover, QPushButton#homePrimary:hover {
    background-color: $accent_hi; }
QPushButton#primary:pressed, QPushButton#homePrimary:pressed {
    background-color: $accent_lo; }
QPushButton#recent { padding: 6px 12px; font-size: 13px;
    background-color: $glass; }
QPushButton#rowbtn { padding: 4px 8px; font-size: 13px; border-radius: 6px; }
QToolButton#tile { background-color: $button; color: $on_button;
    border: 1px solid $button_edge; border-radius: 9px; padding: 4px;
    font-size: 12px; }
QToolButton#tile:hover { background-color: $hover; }
QToolButton#tile:checked { background-color: $picked; color: $on_picked;
    border: 2px solid $focus; }
QPushButton#navbtn { text-align: left; padding: 8px 12px; }
QPushButton#module { text-align: left; border-radius: 16px; }
QPushButton#quiet { background: transparent; border: none; padding: 4px 0;
    color: $soft; text-decoration: underline; }
QPushButton#quiet:hover { color: $text; }
QPushButton#square { border-radius: 6px; padding: 0; border-color: $line; }
QPushButton#square:checked { background-color: $focus; border-color: $focus; }
QPushButton#pip { border-radius: 9px; padding: 0; border-color: $line; }
QPushButton#pip:checked { background-color: $text; border-color: $text; }

QLineEdit, QPlainTextEdit, QTextEdit, QTextBrowser, QComboBox, QSpinBox,
QDoubleSpinBox { background-color: $field; border: 1px solid $edge;
    border-radius: 7px; padding: 5px 8px; selection-background-color: $picked;
    selection-color: $on_picked; }
QLineEdit:focus, QPlainTextEdit:focus, QTextEdit:focus, QComboBox:focus,
QSpinBox:focus, QDoubleSpinBox:focus { border-color: $focus; }
QLineEdit:disabled, QComboBox:disabled, QSpinBox:disabled,
QDoubleSpinBox:disabled { color: $off; background-color: $off_fill; }
QComboBox QAbstractItemView, QListView { background-color: $field;
    border: 1px solid $edge; selection-background-color: $picked; }
QListWidget, QTableWidget, QTreeWidget { background-color: $field;
    border: 1px solid $edge; border-radius: 8px; outline: 0; }
QListWidget::item { padding: 6px; border-radius: 6px; }
QListWidget::item:hover { background-color: $button; }
QListWidget::item:selected { background-color: $picked; color: $on_picked; }
QHeaderView::section { background-color: $panel; border: none; padding: 6px; }
QScrollArea { border: none; }
QComboBox::drop-down { border: none; width: 24px; }
QComboBox::down-arrow { image: url("$arrow"); width: 12px; height: 12px; }
QSlider { background: transparent; min-height: 22px; }
QSlider::groove:horizontal { height: 6px; border-radius: 3px;
    background: $button_edge; }
QSlider::sub-page:horizontal { border-radius: 3px; background: $accent; }
QSlider::handle:horizontal { width: 16px; margin: -5px 0; border-radius: 8px;
    background: $text; }
QSlider::sub-page:horizontal:disabled,
QSlider::groove:horizontal:disabled { background: $edge; }
QSlider::handle:horizontal:disabled { background: $off; }

QTabWidget::pane { border: none; border-top: 1px solid $edge; top: -1px; }
QTabBar::tab { background: $off_fill; color: $soft; border: 1px solid $edge;
    border-bottom: none; border-top-left-radius: 8px;
    border-top-right-radius: 8px; padding: 9px 26px; margin-right: 4px;
    font-weight: 600; }
QTabBar::tab:hover { color: $text; }
QTabBar::tab:selected { background: $picked; color: $on_picked; }

QScrollBar:vertical { background: transparent; width: 12px; margin: 2px; }
QScrollBar:horizontal { background: transparent; height: 12px; margin: 2px; }
QScrollBar::handle { background: $button_edge; border-radius: 4px; }
QScrollBar::handle:vertical { min-height: 32px; }
QScrollBar::handle:horizontal { min-width: 32px; }
QScrollBar::handle:hover { background: $line; }
QScrollBar::add-line, QScrollBar::sub-line { width: 0; height: 0; }
QScrollBar::add-page, QScrollBar::sub-page { background: transparent; }

QProgressBar { background: $field; border: 1px solid $edge;
    border-radius: 7px; min-height: 12px; text-align: center; }
QProgressBar::chunk { background: $accent; border-radius: 6px; }
QToolTip { background-color: $panel; color: $text; border: 1px solid $line;
    padding: 5px; }

QMenuBar { background-color: $field; padding: 2px 6px;
    border-bottom: 1px solid $edge; }
QMenuBar::item { background: transparent; padding: 6px 12px;
    border-radius: 6px; margin: 2px; }
QMenuBar::item:selected { background-color: $picked;
    color: $on_picked; }
QMenu { background-color: $panel; border: 1px solid $button_edge; padding: 6px; }
QMenu::item { background: transparent; padding: 7px 28px 7px 30px;
    border-radius: 6px; }
QMenu::item:selected { background-color: $picked; color: $on_picked; }
QMenu::item:disabled { color: $off; }
QMenu::separator { height: 1px; background: $edge; margin: 6px 10px; }
QMenu::icon { padding-left: 8px; }
QMenu::indicator { width: 14px; height: 14px; margin-left: 8px;
    border: 1px solid $line; border-radius: 4px; background: $field; }
QMenu::indicator:checked { background: $accent; border-color: $accent_edge;
    image: url("$check"); }
"""


_explaining = True


class Explanation(QLabel):
    """Words that only explain how something works.

    Turning Fetus Mode off hides these. Warnings and facts are plain labels,
    so they always stay.
    """

    def __init__(self, text: str = "", parent=None):
        super().__init__(text, parent)
        self.setObjectName("detailHint")
        self.setWordWrap(True)
        if not _explaining:
            self.hide()


def explain(on: bool) -> None:
    """Show or hide every explanation, also in windows that are open."""
    global _explaining
    _explaining = bool(on)
    for widget in QApplication.allWidgets():
        if isinstance(widget, Explanation):
            widget.setVisible(_explaining)


class Title(QSvgWidget):
    """The app's name in lettering that matches Astroneer's A emblem."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setStyleSheet("background: transparent;")
        self.setAccessibleName("ASTRObjectify")
        self._drawing = (HERE / "logo.svg").read_text(encoding="utf-8")
        self._recolor()
        signals.changed.connect(self._recolor)
        shape = self.renderer().viewBoxF()
        self.setFixedSize(460, round(460 * shape.height() / shape.width()))

    def _recolor(self) -> None:
        white, accent = tone("sky_text"), tone("accent")
        drawing = self._drawing
        # The O sits halfway between the two colours around it.
        for old, new in (("#ffdaaa", mix(white, accent, 0.5)),
                         ("#ffb454", accent), ("#fff", white)):
            drawing = drawing.replace(f'fill="{old}"', f'fill="{new}"')
        self.load(drawing.encode("utf-8"))


class SpaceBackdrop(QWidget):
    """A sky or picture with stars and a smoothly turning planet."""

    FRAME = 33                  # Milliseconds between frames.
    BALL = 640                  # Largest planet drawn; bigger ones are scaled.

    def __init__(self, parent=None, look: Look | None = None):
        super().__init__(parent)
        self._look = look       # None follows the app's current look.
        pick = random.Random(7)
        self._stars = [(pick.random(), pick.random(), pick.uniform(0.5, 1.8),
                        pick.uniform(0, math.tau)) for _ in range(130)]
        self.time = 0.0
        self._turn = 0.0
        self._seen = None       # When the last frame was shown.
        self._ball = self._ball_key = self._shade = None
        self._still = self._still_key = None
        self._timer = QTimer(self)
        self._timer.setTimerType(Qt.PreciseTimer)
        self._timer.setInterval(self.FRAME)
        self._timer.timeout.connect(self._tick)
        signals.changed.connect(self.update)

    def look(self) -> Look:
        return self._look or _current

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._seen = None
        self._timer.start()

    def hideEvent(self, event) -> None:
        super().hideEvent(event)
        self._timer.stop()

    def _tick(self) -> None:
        now = time.perf_counter()
        if not (effects.motion_on() and self.window().isActiveWindow()):
            self._seen = None
            return
        if self._seen is not None:
            self.advance(now - self._seen)
            self.update()
        self._seen = now

    def advance(self, seconds: float) -> None:
        """Move by real time, but never jump after a hold-up."""
        seconds = min(seconds, 0.1)
        self.time += seconds
        self._turn += seconds * self.look().spin / 1000

    def _backdrop(self, look: Look) -> QPixmap:
        """The parts that don't move."""
        ratio = self.devicePixelRatioF()
        image = picture(look)
        key = (look, image.cacheKey(), self.size(), ratio)
        if self._still_key == key:
            return self._still
        still = QPixmap(self.size() * ratio)
        still.setDevicePixelRatio(ratio)
        painter = QPainter(still)
        width, height = self.width(), self.height()
        if image.isNull():
            sky = QLinearGradient(0, 0, width * 0.3, height)
            sky.setColorAt(0.0, QColor(look.sky_top))
            sky.setColorAt(0.6, QColor(look.sky_middle))
            sky.setColorAt(1.0, QColor(look.sky_bottom))
            painter.fillRect(self.rect(), sky)
        else:                   # Fill the window and crop what sticks out.
            painter.setRenderHint(QPainter.SmoothPixmapTransform)
            scale = min(image.width() / width, image.height() / height)
            part = QRectF(0, 0, width * scale, height * scale)
            part.moveCenter(QRectF(image.rect()).center())
            painter.drawImage(QRectF(self.rect()), image, part)
            painter.fillRect(self.rect(),
                             QColor(0, 0, 0, round(look.dim * 2.55)))
        if look.planet:
            center, radius = self._planet_place()
            painter.setRenderHint(QPainter.Antialiasing)
            painter.setPen(Qt.NoPen)
            air = QColor(PLANETS[self._ball_name(look)][5])
            glow = QRadialGradient(center, radius * 1.25)
            air.setAlpha(130)
            glow.setColorAt(0.78, air)
            air.setAlpha(0)
            glow.setColorAt(1.0, air)
            painter.setBrush(glow)
            painter.drawEllipse(center, radius * 1.25, radius * 1.25)
        painter.end()
        self._still, self._still_key = still, key
        return still

    def paintEvent(self, _event) -> None:
        look = self.look()
        width, height = self.width(), self.height()
        painter = QPainter(self)
        painter.drawPixmap(0, 0, self._backdrop(look))
        painter.setRenderHints(QPainter.Antialiasing
                               | QPainter.SmoothPixmapTransform)
        painter.setPen(Qt.NoPen)
        if look.stars:
            for x, y, size, phase in self._stars:
                glow = 0.55 + 0.45 * math.sin(self.time * 1.3 + phase)
                painter.setBrush(QColor(225, 233, 255, int(70 + 160 * glow)))
                drift = (x + self.time * 0.0012 * size) % 1.0
                painter.drawEllipse(QPointF(drift * width, y * height),
                                    size, size)
        if look.planet:
            center, radius = self._planet_place()
            self._paint_planet(painter, self._ball_name(look), center, radius)
            if look.planet == PLATFORM:
                orbital.draw(painter, center + QPointF(-0.55, 0.12) * radius,
                             radius * 1.15, self._turn)
        painter.end()

    @staticmethod
    def _ball_name(look: Look) -> str:
        return look.orbiting if look.planet == PLATFORM else look.planet

    def _planet_place(self) -> tuple[QPointF, float]:
        """Centre and radius, on whole pixels so no smoothing is needed."""
        width, height = self.width(), self.height()
        return (QPointF(round(width * 0.87), round(height * 0.74)),
                max(4, round(min(width, height) * 0.27)))

    def _paint_planet(self, painter, name, center, radius) -> None:
        size = max(8, min(self.BALL,
                          round(radius * 2 * self.devicePixelRatioF())))
        if self._ball_key != (name, size):
            self._ball, self._ball_key = Ball(name, size), (name, size)
            self._shade = self._shading(size)

        # Painting the picture as a brush keeps the planet's edge smooth.
        surface = QBrush(self._ball.picture(self._turn))
        corner = center - QPointF(radius, radius)
        scale = radius * 2 / size
        surface.setTransform(QTransform(scale, 0, 0, scale,
                                        corner.x(), corner.y()))
        painter.setBrush(surface)
        painter.drawEllipse(center, radius, radius)
        painter.drawPixmap(QRectF(corner.x(), corner.y(), radius * 2,
                                  radius * 2),
                           self._shade, QRectF(self._shade.rect()))

    @staticmethod
    def _shading(size: int) -> QPixmap:
        """Light from the upper left and night on the far side."""
        picture = QPixmap(size, size)
        picture.fill(Qt.transparent)
        radius = size / 2
        shade = QRadialGradient(QPointF(radius * 0.6, radius * 0.55),
                                radius * 1.6)
        shade.setColorAt(0.0, QColor(255, 255, 255, 30))
        shade.setColorAt(0.45, QColor(20, 40, 90, 40))
        shade.setColorAt(1.0, QColor(10, 12, 45, 225))
        painter = QPainter(picture)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(Qt.NoPen)
        painter.setBrush(shade)
        painter.drawEllipse(picture.rect())
        painter.end()
        return picture
