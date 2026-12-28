"""Offscreen checks for colours, backgrounds and the home-screen planet."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "tools" / "aoyui")]

import numpy as np  # noqa: E402
from PySide6.QtCore import QSettings  # noqa: E402
from PySide6.QtGui import QColor, QImage  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402
import appearance  # noqa: E402
import theme  # noqa: E402

APP = QApplication.instance() or QApplication([])


def shot(widget):
    image = QImage(widget.size(), QImage.Format_RGB32)
    widget.render(image)
    return np.array(image.constBits()).reshape(
        image.height(), image.width(), 4)[..., :3].astype(int)


class LookTests(unittest.TestCase):
    def setUp(self):
        self.addCleanup(theme.apply, theme.Look())
        theme.apply(theme.Look())

    def backdrop(self, **changes):
        view = theme.SpaceBackdrop(look=theme.Look(stars=False, **changes))
        view.resize(700, 500)
        return view

    def test_planet_moves_a_little_on_every_frame(self):
        view = self.backdrop()
        frames = []
        for _ in range(6):
            frames.append(shot(view))
            view.advance(view.FRAME / 1000)
        moves = [np.abs(b - a).mean() for a, b in zip(frames, frames[1:])]
        self.assertGreater(min(moves), 0)
        self.assertLess(max(moves), 2.0 * min(moves))

    def test_a_pause_does_not_make_the_planet_jump(self):
        view = self.backdrop()
        view.advance(30.0)
        self.assertLessEqual(view.time, 0.1)

    def test_every_planet_looks_different(self):
        shots = {name: shot(self.backdrop(planet=name))
                 for name in (*theme.PLANETS, theme.PLATFORM, "")}
        self.assertIn("Aeoluz", shots)
        names = list(shots)
        for i, first in enumerate(names):
            for second in names[i + 1:]:
                self.assertGreater(
                    np.abs(shots[first] - shots[second]).mean(), 1,
                    (first, second))

    def test_the_platform_turns_smoothly_over_the_planet_it_orbits(self):
        orbits = [shot(self.backdrop(planet=theme.PLATFORM, orbiting=name))
                  for name in ("Glacio", "Calidor")]
        self.assertGreater(np.abs(orbits[0] - orbits[1]).mean(), 1)
        view = self.backdrop(planet=theme.PLATFORM)
        frames = []
        for _ in range(6):
            frames.append(shot(view))
            view.advance(view.FRAME / 1000)
        moves = [np.abs(b - a).mean() for a, b in zip(frames, frames[1:])]
        self.assertGreater(min(moves), 0)
        self.assertLess(max(moves), 2.0 * min(moves))

    def test_the_platform_only_orbits_real_planets(self):
        look = theme.Look(planet=theme.PLATFORM, orbiting="Atrox")
        self.assertEqual(theme.Look.load(look.dump()), look)
        for bad in (theme.PLATFORM, "", "Earth"):
            stored = theme.Look(planet=theme.PLATFORM, orbiting=bad).dump()
            self.assertEqual(theme.Look.load(stored).orbiting, "Sylva")

    def test_chosen_colours_reach_the_stylesheet(self):
        theme.apply(theme.Look(accent="#12ab34", background="#203040"))
        self.assertIn("#12ab34", APP.styleSheet())
        self.assertIn("#203040", APP.styleSheet())
        self.assertNotIn("$", APP.styleSheet())

    def test_words_stay_readable_in_every_preset(self):
        for name, look in theme.PRESETS.items():
            tones = theme.tones(look)
            for front, back in (("text", "bg"), ("text", "button"),
                                ("dim", "bg"), ("on_accent", "accent"),
                                ("text", "picked"), ("text", "field")):
                self.assertGreaterEqual(
                    theme.contrast(tones[front], tones[back]), 4.0,
                    (name, front, back))

    def test_a_look_survives_saving_and_bad_data(self):
        look = theme.Look(accent="#00ffcc", planet="Atrox", spin=40)
        self.assertEqual(theme.Look.load(look.dump()), look)
        for bad in ("", None, "{", "[]", '{"accent": "nope"}',
                    '{"planet": 4, "spin": "x", "junk": 1}'):
            self.assertEqual(theme.Look.load(bad), theme.Look(), bad)

    def test_a_picture_can_be_the_background(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = str(Path(tmp) / "back.png")
            image = QImage(40, 30, QImage.Format_RGB32)
            image.fill(QColor(200, 20, 20))
            image.save(path)
            red = shot(self.backdrop(planet="", picture=path, dim=0))
            self.assertEqual(red[250, 350].tolist(), [20, 20, 200])
            darker = shot(self.backdrop(planet="", picture=path, dim=50))
            self.assertLess(darker[250, 350, 2], 120)
        gone = shot(self.backdrop(planet="", picture=path))
        self.assertTrue((gone == shot(self.backdrop(planet=""))).all())


class AppearanceWindowTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.addCleanup(theme.apply, theme.Look())
        theme.apply(theme.Look())
        self.settings = QSettings(str(Path(tmp.name) / "a.ini"),
                                  QSettings.IniFormat)

    def test_changes_show_at_once_and_save(self):
        window = appearance.AppearanceDialog(self.settings)
        window.set_color("accent", "#12ab34")
        self.assertIn("#12ab34", APP.styleSheet())
        window.accept()
        saved = theme.Look.load(self.settings.value(theme.SETTING))
        self.assertEqual(saved.accent, "#12ab34")

    def test_cancel_puts_everything_back(self):
        window = appearance.AppearanceDialog(self.settings)
        window.set_color("accent", "#12ab34")
        window.reject()
        self.assertEqual(theme.current(), theme.Look())
        self.assertIsNone(self.settings.value(theme.SETTING))

    def test_what_the_platform_orbits_can_be_picked(self):
        window = appearance.AppearanceDialog(self.settings)
        self.assertTrue(window.orbiting.isHidden())
        window.planet.setCurrentText(theme.PLATFORM)
        self.assertFalse(window.orbiting.isHidden())
        window.orbiting.setCurrentText("Aeoluz")
        self.assertEqual((theme.current().planet, theme.current().orbiting),
                         (theme.PLATFORM, "Aeoluz"))

    def test_a_preset_keeps_the_chosen_planet(self):
        window = appearance.AppearanceDialog(self.settings)
        window.planet.setCurrentText("Glacio")
        window.use_preset("Daylight")
        self.assertEqual(theme.current().planet, "Glacio")
        self.assertEqual(theme.current().background,
                         theme.PRESETS["Daylight"].background)


if __name__ == "__main__":
    unittest.main()
