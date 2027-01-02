"""Sound effects and small animations for the whole app.

The sounds are generated on first use, so the project ships no audio files.
Both sounds and animations can be switched off, and a computer without audio
support simply stays silent.
"""
import wave
from pathlib import Path

import numpy as np

from PySide6.QtCore import (QEasingCurve, QEvent, QObject, QPropertyAnimation,
                            Qt, QUrl, QVariantAnimation)
from PySide6.QtGui import QPainter
from PySide6.QtWidgets import (QAbstractButton, QComboBox, QDialog,
                               QMessageBox, QWidget)

try:
    from PySide6.QtMultimedia import QSoundEffect
except ImportError:
    QSoundEffect = None

RATE = 44100
SOUND_DIR = Path(__file__).resolve().parents[2] / "local" / "sounds-v1"
# name: (volume, notes), where a note is (start s, length s, from Hz, to Hz).
SOUNDS = {
    "hover": (0.10, [(0.0, 0.035, 1250, 1350)]),
    "click": (0.35, [(0.0, 0.07, 620, 880)]),
    "open": (0.30, [(0.0, 0.11, 392, 523), (0.06, 0.16, 587, 784)]),
    "success": (0.35, [(0.0, 0.16, 523, 523), (0.09, 0.16, 659, 659),
                       (0.18, 0.34, 784, 784)]),
    "error": (0.35, [(0.0, 0.16, 330, 294), (0.13, 0.28, 233, 208)]),
}
MESSAGE_SOUNDS = {
    QMessageBox.Information: "success",
    QMessageBox.Warning: "error",
    QMessageBox.Critical: "error",
}

_state = {"sound": False, "motion": False}
_players: dict = {}


def sounds_on() -> bool:
    return _state["sound"]


def motion_on() -> bool:
    return _state["motion"]


def set_sounds(enabled: bool) -> None:
    _state["sound"] = bool(enabled)


def set_motion(enabled: bool) -> None:
    _state["motion"] = bool(enabled)


def synthesize(name: str):
    """16-bit samples of one sound: soft sine notes with a little sparkle."""
    _volume, notes = SOUNDS[name]
    total = max(start + length for start, length, _low, _high in notes) + 0.02
    out = np.zeros(int(total * RATE))
    for start, length, low, high in notes:
        count = int(length * RATE)
        t = np.linspace(0.0, 1.0, count, endpoint=False)
        phase = 2 * np.pi * np.cumsum(low + (high - low) * t) / RATE
        tone = np.sin(phase) + 0.18 * np.sin(2 * phase)
        fade = np.minimum(1.0, t * length / 0.004) * (1.0 - t) ** 2
        first = int(start * RATE)
        out[first:first + count] += tone * fade
    return (out / np.abs(out).max() * 0.9 * 32767).astype("<i2")


def _player(name: str):
    if name not in _players:
        path = SOUND_DIR / f"{name}.wav"
        if not path.is_file():
            SOUND_DIR.mkdir(parents=True, exist_ok=True)
            with wave.open(str(path), "wb") as out:
                out.setnchannels(1)
                out.setsampwidth(2)
                out.setframerate(RATE)
                out.writeframes(synthesize(name).tobytes())
        player = QSoundEffect()
        player.setSource(QUrl.fromLocalFile(str(path)))
        player.setVolume(SOUNDS[name][0])
        _players[name] = player
    return _players[name]


def play(name: str) -> None:
    if not _state["sound"] or QSoundEffect is None:
        return
    try:
        _player(name).play()
    except OSError:
        _state["sound"] = False     # Nowhere to keep the files: stay silent.


def animate(owner: QObject, step, duration: int = 160, start: float = 0.0,
            end: float = 1.0, done=None) -> None:
    """Call ``step(value)`` smoothly from start to end, or jump to the end."""
    if not motion_on():         # Qt skips the value of a zero-length one.
        step(float(end))
        if done is not None:
            done()
        return
    animation = QVariantAnimation(owner)
    animation.setStartValue(float(start))
    animation.setEndValue(float(end))
    animation.setDuration(duration)
    animation.setEasingCurve(QEasingCurve.OutCubic)
    animation.valueChanged.connect(step)
    if done is not None:
        animation.finished.connect(done)
    animation.start(QVariantAnimation.DeleteWhenStopped)


class _Snapshot(QWidget):
    """The old look of a widget, fading away on top of the new one."""

    def __init__(self, target: QWidget):
        super().__init__(target)
        self._old = target.grab()
        self._opacity = 1.0
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.setGeometry(target.rect())
        self.show()
        self.raise_()

    def fade(self, value) -> None:
        self._opacity = 1.0 - value
        self.update()

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setOpacity(self._opacity)
        painter.drawPixmap(0, 0, self._old)
        painter.end()


def crossfade(target: QWidget) -> None:
    """Call right before changing ``target`` to fade from its old look."""
    if not motion_on() or not target.isVisible():
        return
    cover = _Snapshot(target)
    animate(cover, cover.fade, 220, done=cover.deleteLater)


def fit_screen(window: QWidget, room=None) -> None:
    """Keep a window, and its buttons, inside a small or zoomed-in screen."""
    room = room or window.screen().availableGeometry()
    widest, tallest = room.width() - 16, room.height() - 48     # Its frame.
    least = window.minimumSize()
    if least.width() > widest or least.height() > tallest:
        window.setMinimumSize(min(least.width(), widest),
                              min(least.height(), tallest))
    if window.width() > widest or window.height() > tallest:
        window.resize(min(window.width(), widest),
                      min(window.height(), tallest))
        window.move(room.x() + (room.width() - window.width()) // 2,
                    room.y() + 36)


class _Watcher(QObject):
    """Adds sounds to every button and an entrance to every dialog."""

    def eventFilter(self, target, event):
        kind = event.type()
        if kind == QEvent.Wheel and isinstance(target, QComboBox):
            # Scrolling past a dropdown must not change what is chosen in it.
            event.ignore()
            return True                 # What it sits on scrolls instead.
        if kind == QEvent.Enter:
            if isinstance(target, QAbstractButton) and target.isEnabled():
                play("hover")
        elif kind == QEvent.MouseButtonPress:
            if isinstance(target, QAbstractButton) and target.isEnabled():
                play("click")
        elif kind == QEvent.Show and isinstance(target, QDialog):
            if target.isWindow() and not event.spontaneous():
                fit_screen(target)
            if (target.isWindow() and not event.spontaneous()
                    and not getattr(target, "QUIET", False)):
                sound = "open"
                if isinstance(target, QMessageBox):
                    sound = MESSAGE_SOUNDS.get(target.icon(), "open")
                play(sound)
                if motion_on():
                    fade = QPropertyAnimation(target, b"windowOpacity", target)
                    fade.setDuration(150)
                    fade.setStartValue(0.3)
                    fade.setEndValue(1.0)
                    fade.start(QPropertyAnimation.DeleteWhenStopped)
        return False


def install(app) -> None:
    """Start watching the app's buttons and dialogs (once)."""
    if getattr(app, "_aoy_watcher", None) is None:
        app._aoy_watcher = _Watcher(app)
        app.installEventFilter(app._aoy_watcher)
