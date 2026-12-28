"""The loading window: a bar, or a 10x10 grid of dots that swell and shrink."""
import math
import random
import time

import numpy as np

import theme

from PySide6.QtCore import QPointF, QSize, Qt, QThread, QTimer, Signal
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import (QDialog, QLabel, QProgressBar, QVBoxLayout,
                               QWidget)
from shiboken6 import isValid

DOTS = 10
_Y, _X = np.mgrid[0:DOTS, 0:DOTS].astype(float)
_CX, _CY = _X - 4.5, _Y - 4.5           # Measured from the middle.
_FAR = np.hypot(_CX, _CY)
_ANGLE = np.arctan2(_CY, _CX)
_DROPS = random.Random(4)
_RAIN = np.array([[_DROPS.uniform(0, 14), _DROPS.uniform(5, 9)]
                  for _ in range(DOTS)])



def _drawing(*rows):
    return np.array([[float(mark == "x") for mark in row] for row in rows])


_HEARTS = (
    _drawing("..........", "..........", "..xx..xx..", ".xxxxxxxx.",
             ".xxxxxxxx.", "..xxxxxx..", "...xxxx...", "....xx....",
             "..........", ".........."),
    _drawing("..........", ".xxx..xxx.", "xxxxxxxxxx", "xxxxxxxxxx",
             "xxxxxxxxxx", ".xxxxxxxx.", "..xxxxxx..", "...xxxx...",
             "....xx....", ".........."))


# ---- Animations: seconds in, a 10x10 grid of sizes from 0 to 1 out --------
def _ripple(t):
    return 0.5 + 0.5 * np.sin(_FAR * 1.25 - t * 5)


def _wave(t):
    return np.clip(1 - np.abs(_CY - 3 * np.sin(_X * 0.7 + t * 3.2)) / 2.6, 0, 1)


def _spiral(t):
    return (0.5 + 0.5 * np.sin(_ANGLE * 2 + _FAR * 0.9 - t * 4)) ** 1.5


def _rain(t):
    head = (_RAIN[:, 0] + _RAIN[:, 1] * t) % 14
    behind = head[None, :] - _Y         # Drops leave a fading tail.
    return np.where(behind >= 0, np.exp(-behind / 2.2), 0)


def _heart(t):
    beat = max(0.0, math.sin(t * 5)) ** 2
    return _HEARTS[0] * (1 - beat) * 0.75 + _HEARTS[1] * beat


def _radar(t):
    return np.exp(-((t * 2.6 - _ANGLE) % math.tau) / 1.1)


def _squares(t):
    return 0.5 + 0.5 * np.cos(np.maximum(np.abs(_CX), np.abs(_CY)) * 1.6 + t * 4)


def _orbit(t):
    size = np.zeros((DOTS, DOTS))
    for index in range(3):
        angle = t * 2.4 + index * math.tau / 3
        size = np.maximum(size, np.exp(-((_CX - 3.2 * math.cos(angle)) ** 2
                                         + (_CY - 3.2 * math.sin(angle)) ** 2)
                                       / 2.2))
    return size


SHAPES = {"ripple": _ripple, "wave": _wave, "spiral": _spiral, "rain": _rain,
          "heart": _heart, "radar": _radar, "squares": _squares,
          "orbit": _orbit}


class Wander:
    """A circle drifting about at random, swelling the dots it passes over."""

    def __init__(self, seed=None):
        self._pick = random.Random(seed)
        self._stops = [self._stop(None) for _ in range(4)]
        self._first = 0                 # Number of the first stop kept.

    def _stop(self, last):
        while True:
            stop = (self._pick.uniform(-0.5, 9.5), self._pick.uniform(-0.5, 9.5))
            if last is None or math.dist(stop, last) > 4:
                return stop

    def __call__(self, t):
        step, along = divmod(t * 1.5, 1)
        while self._first < step:       # Forget old stops and add new ones.
            self._stops = self._stops[1:] + [self._stop(self._stops[-1])]
            self._first += 1
        a, b, c, d = self._stops        # A smooth curve through the stops.
        x, y = (0.5 * (2 * q + (r - p) * along
                       + (2 * p - 5 * q + 4 * r - s) * along ** 2
                       + (3 * q - p - 3 * r + s) * along ** 3)
                for p, q, r, s in zip(a, b, c, d))
        x, y = min(9.5, max(-0.5, x)), min(9.5, max(-0.5, y))
        return np.exp(-((_X - x) ** 2 + (_Y - y) ** 2) / 5.0)


class Changing:
    """Shows one shape after another, melting between them."""

    HOLD, MELT = 3.0, 0.7

    def __init__(self):
        self._order = list(SHAPES.values())
        random.shuffle(self._order)

    def __call__(self, t):
        number, into = divmod(t, self.HOLD)
        now = self._order[int(number) % len(self._order)](t)
        if into <= self.HOLD - self.MELT:
            return now
        after = self._order[int(number + 1) % len(self._order)](t)
        mix = (into - self.HOLD + self.MELT) / self.MELT
        mix = mix * mix * (3 - 2 * mix)
        return now * (1 - mix) + after * mix


class DotGrid(QWidget):
    def __init__(self, style: str, parent=None, side: int = 150):
        super().__init__(parent)
        self.setFixedSize(QSize(side, side))
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self._shape = Wander() if style == "circle" else Changing()
        self._start = time.perf_counter()
        timer = QTimer(self)
        timer.setTimerType(Qt.PreciseTimer)
        timer.timeout.connect(self.update)
        timer.start(25)

    def paintEvent(self, _event) -> None:
        sizes = self._shape(time.perf_counter() - self._start)
        cell = self.width() / DOTS
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(Qt.NoPen)
        color = QColor(theme.tone("accent"))
        for row in range(DOTS):
            for column in range(DOTS):
                size = float(sizes[row, column])
                color.setAlphaF(0.25 + 0.75 * size)
                painter.setBrush(color)
                radius = cell * (0.09 + 0.36 * size)
                painter.drawEllipse(QPointF((column + 0.5) * cell,
                                            (row + 0.5) * cell), radius, radius)
        painter.end()


def indicator(parent=None, side: int = 150) -> QWidget:
    """The moving part, in the style chosen under Appearance."""
    style = theme.current().loader
    if style != "bar":
        return DotGrid(style, parent, side)
    bar = QProgressBar(parent)
    bar.setRange(0, 0)
    bar.setTextVisible(False)
    bar.setFixedWidth(side * 2)
    return bar


class LoadingWindow(QDialog):
    """Says what is happening; closes by itself and never by hand."""

    QUIET = True                # No opening sound or fade.

    def __init__(self, parent, text: str):
        super().__init__(parent, Qt.Dialog | Qt.CustomizeWindowHint
                         | Qt.WindowTitleHint)
        self.setWindowTitle("ASTRObjectify")
        self.setModal(True)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(34, 26, 34, 24)
        layout.setSpacing(18)
        layout.addWidget(indicator(self), alignment=Qt.AlignHCenter)
        self._text = QLabel(text)
        self._text.setAlignment(Qt.AlignCenter)
        self._text.setWordWrap(True)
        self._text.setMinimumWidth(320)
        layout.addWidget(self._text)

    def say(self, text: str) -> None:
        self._text.setText(text)

    def reject(self) -> None:           # Escape must not abandon the work.
        pass


class _Job(QThread):
    said = Signal(str)

    def __init__(self, work, talks: bool):
        super().__init__()
        self._work, self._talks = work, talks
        self.result = self.error = None

    def run(self) -> None:
        try:
            self.result = (self._work(self.said.emit) if self._talks
                           else self._work())
        except Exception as error:      # Handed to whoever asked.
            self.error = error


def run(parent, text: str, work, talks: bool = False):
    """Do ``work`` beside the window, and return or raise what it does.

    With ``talks``, work gets a function that changes the text.
    """
    window = LoadingWindow(parent, text)
    job = _Job(work, talks)
    job.said.connect(window.say)
    job.finished.connect(window.accept)
    # Quick jobs finish before anything is seen, so the screen doesn't flash.
    window.setWindowOpacity(0.0)
    QTimer.singleShot(180, window, lambda: window.setWindowOpacity(1.0))
    job.start()
    window.exec()
    job.wait()
    window.deleteLater()
    if job.error is not None:
        raise job.error
    return job.result


_running: set = set()


def later(owner, work, done, failed) -> None:
    """Do ``work`` in the background; ignored if ``owner`` closes first."""
    job = _Job(work, False)
    _running.add(job)                   # Keep it alive until it is finished.

    def finish() -> None:
        _running.discard(job)
        if not isValid(owner):
            return
        failed(job.error) if job.error is not None else done(job.result)

    job.finished.connect(finish)
    job.start()
