"""Offscreen checks for the loading window and the Add Item window."""
import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "tools" / "aoyui")]

from PySide6.QtCore import QEvent, QSettings, QTimer  # noqa: E402
from PySide6.QtGui import QAction, QColor, QPixmap  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import (QApplication, QLabel, QLineEdit,  # noqa: E402
                               QListWidget, QMessageBox, QProgressBar, QWidget)
import core  # noqa: E402
import interface  # noqa: E402
import itembuilder  # noqa: E402
import loading  # noqa: E402
import nodegraph  # noqa: E402
import theme  # noqa: E402

APP = QApplication.instance() or QApplication([])
ICON = "/Game/UI/Textures/Icons/ui_icon_comp_beacon/ui_icon_comp_beacon"
MESH = "/Game/TestContent/Content/Catalog_Icon_Beacon/Catalog_Icon_Beacon"
ROCKET = "/Game/TestContent/Content/Catalog_Icon_Rocket/Catalog_Icon_Rocket"
PAGE = "/Game/Items/Pages/Tools/Tools"
DATA = {
    "items": [
        {"display_name": "Beacon", "name_text": "Beacon", "internal_name":
         "Beacon", "asset_rel": "Astro/Content/Beacon.uasset", "icon_path": ICON,
         "catalog_mesh": MESH, "pickup_actor": "/Game/B/B",
         "description_text": "Shows the way.",
         "square_background": True, "category": PAGE, "category_sequence": 2,
         "variation_sequence": 1}],
    "categories": [{"label": "Tools", "path": PAGE}],
    "meshes": [{"label": "Beacon", "path": MESH},
               {"label": "big rocket T3", "path": ROCKET}],
    "icons": [{"name": "Ui icon comp beacon", "path": ICON}],
}


def wait_until(done, seconds=5):
    """Keep the app going until ``done``; a long QTest.qWait holds threads back."""
    end = time.time() + seconds
    while not done() and time.time() < end:
        QTest.qWait(1)
        time.sleep(0.005)


class LoadingTests(unittest.TestCase):
    def setUp(self):
        self.addCleanup(theme.apply, theme.Look())

    def test_it_gives_back_the_result_while_the_window_stays_alive(self):
        ticks = []
        timer = QTimer()
        timer.timeout.connect(lambda: ticks.append(1))
        timer.start(10)
        result = loading.run(None, "Working", lambda: time.sleep(0.2) or 42)
        self.assertEqual(result, 42)
        self.assertGreater(len(ticks), 5)

    def test_it_passes_errors_on(self):
        def fail():
            raise ValueError("broken")
        with self.assertRaisesRegex(ValueError, "broken"):
            loading.run(None, "Working", fail)

    def test_background_work_reports_back_unless_its_window_is_gone(self):
        owner, gone, seen = QWidget(), QWidget(), []
        loading.later(owner, lambda: 7, seen.append, seen.append)
        loading.later(owner, lambda: 1 / 0, seen.append,
                      lambda error: seen.append(type(error)))
        loading.later(gone, lambda: time.sleep(0.05), seen.append, seen.append)
        gone.deleteLater()
        wait_until(lambda: not loading._running)
        self.assertCountEqual(seen, [7, ZeroDivisionError])
        self.assertFalse(loading._running)

    def test_it_can_show_progress_text(self):
        seen = []
        real = loading.LoadingWindow.say
        with mock.patch.object(loading.LoadingWindow, "say",
                               lambda w, text: (seen.append(text),
                                                real(w, text))):
            loading.run(None, "Working", lambda say: say("Step 2"), talks=True)
        self.assertIn("Step 2", seen)

    def test_the_setting_swaps_the_bar_for_dots(self):
        for style, dots in (("bar", False), ("circle", True), ("shapes", True)):
            theme.apply(theme.Look(loader=style))
            window = loading.LoadingWindow(None, "Working")
            self.assertEqual(bool(window.findChildren(loading.DotGrid)), dots)
            self.assertEqual(bool(window.findChildren(QProgressBar)), not dots)
        self.assertEqual(theme.Look.load('{"loader": "disco"}').loader, "bar")

    def test_every_animation_moves_100_dots_individually(self):
        for name, shape in {**loading.SHAPES,
                            "circle": loading.Wander(seed=3)}.items():
            frames = [shape(t / 10) for t in range(32)]
            for frame in frames:
                self.assertEqual(frame.shape, (10, 10), name)
                self.assertGreaterEqual(frame.min(), 0, name)
                self.assertLessEqual(frame.max(), 1, name)
            self.assertTrue(any(len(set(f.round(2).ravel())) > 1
                                for f in frames), name)
            self.assertGreater(
                max(abs(b - a).max() for a, b in zip(frames, frames[1:])),
                0.05, name)

    def test_the_circle_wanders_over_the_whole_grid(self):
        wander = loading.Wander(seed=5)
        reached = sum((wander(t / 5) > 0.5).astype(int) for t in range(600))
        self.assertGreater((reached > 0).mean(), 0.9)


class BuilderTests(unittest.TestCase):
    def make(self, entry=None, item=None, taken=(), **more):
        self.built = []
        with mock.patch.object(itembuilder.ItemBuilder, "show_model"):
            window = itembuilder.ItemBuilder(
                DATA, lambda *call: self.built.append(call), taken=taken,
                entry=entry, item=item, **more)
        window.show_model = lambda: None
        self.addCleanup(window.close)
        return window

    def words(self, window):
        for widget in window.findChildren(QWidget):
            for name in ("text", "toolTip", "placeholderText", "toPlainText"):
                if hasattr(widget, name) and not (
                        name == "text" and isinstance(widget, itembuilder.Card)):
                    yield str(getattr(widget, name)())

    def test_no_file_paths_are_shown_anywhere(self):
        window = self.make()
        window.more.setChecked(True)
        window.use_model_file("C:/stuff/ship.obj")
        self.assertFalse([w for w in self.words(window)
                          if "/Game" in w or "/stuff" in w])
        self.assertIn("ship.obj", list(self.words(window)))

    def test_a_name_is_all_a_new_item_needs(self):
        window = self.make()
        window.save()
        self.assertEqual(self.built, [])
        self.assertIn("name", window.problem.text().lower())
        window.name.setText("Super Lamp!")
        window.save()
        (action, payload), = self.built
        self.assertEqual(action, "create")
        self.assertEqual(payload["class_name"], "AOY_Super_Lamp")
        changes = payload["changes"]
        self.assertEqual(changes["name"], "Super Lamp!")
        self.assertEqual((changes["icon"], changes["catalog_mesh"]),
                         (ICON, MESH))

    def test_internal_names_are_always_valid_and_free(self):
        window = self.make(taken=("AOY_Lamp", "AOY_Lamp2"))
        for typed, wanted in (("Lamp", "AOY_Lamp3"), ("\u2605\u00e9", "AOY_Item"),
                              ("x" * 90, "AOY_" + "x" * 40)):
            window.name.setText(typed)
            self.assertEqual(window.internal.text(), wanted)

    def test_starting_from_an_item_copies_it(self):
        window = self.make()
        window.start_from("Astro/Content/Beacon.uasset")
        self.assertEqual(window.name.text(), "Beacon")
        changes = window.changes()
        self.assertEqual(changes["description"], "Shows the way.")
        self.assertEqual(changes["category"], PAGE)
        self.assertEqual((changes["category_sequence"],
                          changes["variation_sequence"]), (2, 1))

    def test_a_game_model_replaces_an_uploaded_one(self):
        window = self.make()
        window.use_model_file("C:/stuff/ship.obj")
        self.assertEqual(window.changes()["mesh_source"], "C:/stuff/ship.obj")
        self.assertEqual(window.changes()["catalog_mesh"], "")
        window.use_model(ROCKET)
        self.assertEqual(window.changes()["mesh_source"], "")
        self.assertEqual(window.changes()["catalog_mesh"], ROCKET)

    PLATFORM = {"mesh": "/Game/Models/P/P", "size": core.NO_SIZE,
                "connectors": [[0, 0, 160, 0, 90, 0, "1", "t3"]],
                "powered": ["1"]}

    def picked(self, window, found):
        with mock.patch.object(core, "game_item_model",
                               side_effect=lambda _ref: found), \
                mock.patch.object(core, "slot_triangles"):
            window.use_model(MESH)
            wait_until(lambda: not window.finding)
        self.assertFalse(window.finding)

    def test_a_platform_model_brings_its_slots(self):
        window = self.make()
        self.picked(window, self.PLATFORM)
        changes = window.changes()
        self.assertEqual(changes["catalog_mesh"], "/Game/Models/P/P")
        self.assertEqual(changes["connectors"], self.PLATFORM["connectors"])
        self.assertEqual(changes["size"], core.NO_SIZE)
        # Its slots only line up while the model is as big as it is made.
        self.assertEqual(changes["model_size"], core.NO_SIZE)
        self.assertIn("1 IO", window.feature_text.text())
        # It is still called what was picked, and never by its path.
        self.assertIn("Beacon", list(self.words(window)))
        # Slots nobody touched aren't worth a question.
        with mock.patch.object(QMessageBox, "question") as ask:
            window.use_model(ROCKET)
        ask.assert_not_called()
        self.assertEqual(window.changes()["connectors"], [])
        self.assertEqual(window.changes()["size"], 1)
        self.assertEqual(window.changes()["model_size"], 1)

    def test_a_model_without_slots_stays_as_picked(self):
        window = self.make()
        self.picked(window, None)
        self.assertEqual(window.changes()["catalog_mesh"], MESH)
        self.assertEqual(window.changes()["connectors"], [])

    def test_a_late_answer_does_not_change_a_newer_choice(self):
        window = self.make()
        with mock.patch.object(core, "slot_triangles"), \
                mock.patch.object(core, "game_item_model", side_effect=(
                    lambda _ref: time.sleep(.1) or self.PLATFORM)):
            window.use_model(MESH)
            window.use_model(ROCKET)
            wait_until(lambda: not loading._running)
        self.assertEqual(window.changes()["catalog_mesh"], ROCKET)
        self.assertEqual(window.changes()["connectors"], [])

    def test_an_item_saved_with_a_platform_opens_with_its_name(self):
        window = self.make(entry={
            "id": "AOY_P", "class_name": "AOY_P", "display_name": "Pad",
            "catalog_mesh": "/Game/Models/P/P", "picked_model": MESH,
            "connectors": [[0, 0, 5, 0, 0, 0, "1", "t3"]]}, item={})
        self.assertEqual(window.changes()["catalog_mesh"], "/Game/Models/P/P")
        self.assertEqual(window.changes()["picked_model"], MESH)
        self.assertIn("Beacon", list(self.words(window)))

    def test_editing_keeps_everything_that_was_not_touched(self):
        entry = {"id": "AOY_Lamp", "class_name": "AOY_Lamp",
                 "display_name": "Lamp", "icon_source": "C:/a/i.png",
                 "mesh_source": "C:/a/m.obj", "surface_source": "C:/a/baked.png",
                 "surface_base": "C:/a/s.png", "logic": {"nodes": [1]},
                 "connectors": [[0, 0, 0, 0, 0, 0, "1", "take"]],
                 "paint": [[1, [1, 0, 0]]]}
        item = {"name_text": "Lamp", "description_text": "Glows",
                "icon_path": "/Game/Mods/AOY/i", "square_background": False,
                "category": PAGE, "category_sequence": 7,
                "variation_sequence": 3}
        window = self.make(entry, item, taken=("AOY_Lamp",))
        window.save()
        (action, payload), = self.built
        self.assertEqual((action, payload["id"]), ("update", "AOY_Lamp"))
        changes = payload["changes"]
        for key, wanted in {
                "name": "Lamp", "description": "Glows",
                "icon": "/Game/Mods/AOY/i", "icon_source": "C:/a/i.png",
                "mesh_source": "C:/a/m.obj", "surface_source": "C:/a/s.png",
                "square_icon_background": False, "category": PAGE,
                "category_sequence": 7, "variation_sequence": 3,
                "logic": entry["logic"], "connectors": entry["connectors"],
                "paint": entry["paint"]}.items():
            self.assertEqual(changes[key], wanted, key)

    def test_the_icon_and_its_background_can_be_colored(self):
        entry = {"id": "AOY_Lamp", "class_name": "AOY_Lamp",
                 "display_name": "Lamp", "icon": ICON, "catalog_mesh": MESH}
        window = self.make(entry, {"name_text": "Lamp",
                                   "square_background": False})
        self.assertEqual((window.icon_color, window.icon_background),
                         ("#ffffff", ""))
        with mock.patch.object(itembuilder.QColorDialog, "getColor",
                               side_effect=[QColor("#ff8800"),
                                            QColor("#112233"), QColor()]):
            window.pick_icon_color()
            window.pick_icon_background()
            window.pick_icon_color()            # Closed without picking.
        self.assertTrue(window.icon_tab.isChecked())
        window.save()
        changes = self.built[0][1]["changes"]
        self.assertEqual((changes["icon_color"], changes["icon_background"],
                          changes["square_icon_background"]),
                         ("#ff8800", "#112233", True))
        again = self.make({**entry, **changes}, {"name_text": "Lamp"})
        self.assertEqual((again.icon_color, again.icon_background),
                         ("#ff8800", "#112233"))
        again.set_badge(background="")
        self.assertFalse(again.changes()["square_icon_background"])

    def test_the_badge_picture_uses_both_colors(self):
        icon = QPixmap(32, 32)
        icon.fill(QColor("white"))
        shown = itembuilder.badge_picture(icon, "#ff0000", "#0000ff").toImage()
        side = shown.width()
        self.assertEqual(shown.pixelColor(side // 2, side // 2).name(), "#ff0000")
        self.assertEqual(shown.pixelColor(side // 2, 6).name(), "#0000ff")
        self.assertEqual(shown.pixelColor(0, 0).alpha(), 0)

    def test_the_catalog_page_can_be_left_to_aoy(self):
        window = self.make()
        self.assertEqual(window.page.itemText(0), "Automatic")
        window.page.setCurrentIndex(0)
        self.assertFalse(window.place.isEnabled())
        window.page.setCurrentIndex(1)
        self.assertTrue(window.place.isEnabled())
        entry = {"id": "AOY_Lamp", "class_name": "AOY_Lamp", "category": "",
                 "display_name": "Lamp", "icon": ICON, "catalog_mesh": MESH}
        built = {"name_text": "Lamp", "category": PAGE, "category_sequence": 90}
        self.assertEqual(self.make(entry, built).changes()["category"], "")
        # A place picked in the printer editor is kept.
        moved = self.make({**entry, "spot": {"category": PAGE}}, built)
        self.assertEqual(moved.changes()["category"], PAGE)

    def test_the_saved_choices_show_even_if_the_built_item_lost_them(self):
        entry = {"id": "AOY_Lamp", "class_name": "AOY_Lamp",
                 "display_name": "Lamp", "icon": ICON, "icon_source": "",
                 "catalog_mesh": MESH, "category": PAGE}
        window = self.make(entry, {"name_text": "Lamp", "icon_path": "",
                                   "category": ""})
        self.assertNotEqual(window.icon_card.name.text(), "None")
        window.save()
        changes = self.built[0][1]["changes"]
        self.assertEqual((changes["icon"], changes["catalog_mesh"],
                          changes["category"]), (ICON, MESH, PAGE))

    def test_size_pickup_and_subtitle_can_be_chosen(self):
        window = self.make()
        first = window.changes()
        self.assertEqual((first["size"], first["movable"],
                          first["tooltip_subtitle"]), (1, True, ""))
        self.assertEqual([window.size_box.itemText(n)[:2]
                          for n in range(window.size_box.count())],
                         ["No", "T1", "T2", "T3", "T4"])
        window.size_box.setCurrentIndex(3)
        window.movable.setChecked(False)
        window.subtitle.setText(" Shiny ")
        changed = window.changes()
        self.assertEqual((changed["size"], changed["movable"],
                          changed["tooltip_subtitle"]), (3, False, "Shiny"))
        entry = {"id": "AOY_Lamp", "class_name": "AOY_Lamp", "size": 4,
                 "movable": False, "tooltip_subtitle": "Glowy"}
        again = self.make(entry, {"name_text": "Lamp"}).changes()
        self.assertEqual((again["size"], again["movable"],
                          again["tooltip_subtitle"]), (4, False, "Glowy"))

    def test_t0_is_a_grayed_out_checkbox(self):
        window = self.make()
        self.assertIn("T0", window.tiny.text())
        self.assertFalse(window.tiny.isEnabled())
        self.assertFalse(window.tiny.isChecked())
        # An item from when T0 was a size opens as the smallest size left.
        old = self.make({"id": "AOY_Lamp", "class_name": "AOY_Lamp",
                         "size": 0}, {"name_text": "Lamp"})
        self.assertEqual(old.changes()["size"], 1)

    def test_a_checkbox_that_cant_be_used_looks_gray(self):
        self.addCleanup(APP.setStyleSheet, APP.styleSheet())
        theme.apply(theme.Look())
        box = itembuilder.QCheckBox("Tiny")
        for checked in (False, True):
            pictures = []
            for enabled in (True, False):
                box.setChecked(checked)
                box.setEnabled(enabled)
                box.ensurePolished()
                box.resize(box.sizeHint())
                pictures.append(box.grab().toImage())
            bright = [max(picture.pixelColor(x, y).value()
                          for x in range(0 if checked else 22, picture.width())
                          for y in range(picture.height()))
                      for picture in pictures]
            self.assertLess(bright[1], bright[0] - 40)

    def test_a_platform_comes_with_a_board_like_in_the_game(self):
        window = self.make()
        plugs = [[0, 0, 9, 0, 0, 0, n, "cable_plug"] for n in ("2", "3")]
        self.picked(window, {**self.PLATFORM, "connectors": [
            *self.PLATFORM["connectors"], *plugs], "powered": ["1", "2", "3"]})
        changes = window.changes()
        board, = changes["logic"]["nodes"]
        self.assertEqual((board["kind"], board["ios"]),
                         ("board", ["1", "2", "3"]))
        self.assertEqual(core.power_links(
            changes["logic"], core._item_ios(changes["connectors"])),
            {"1", "2", "3"})
        # Opening and saving it changes nothing, so it leaves with the slots.
        editor = nodegraph.NodeGraphDialog(
            changes["logic"], ios=core._item_ios(changes["connectors"]))
        self.assertEqual(editor.to_graph(), changes["logic"])
        window.use_model(ROCKET)
        self.assertFalse(window.changes()["logic"])

    def test_logic_of_your_own_is_kept_when_a_platform_is_picked(self):
        window = self.make()
        window.logic = mine = {"nodes": [
            {"id": 1, "kind": "event", "event": "use"}], "edges": []}
        self.picked(window, {**self.PLATFORM, "powered": ["1", "base"]})
        self.assertEqual(window.logic["nodes"][0], mine["nodes"][0])
        self.assertEqual(window.logic["nodes"][1]["ios"], ["1", "base"])
        window.use_model(ROCKET)
        self.assertEqual(window.logic, mine)

    def test_nobody_is_asked_how_big_an_item_looks(self):
        window = self.make()
        self.assertFalse(hasattr(window, "model_box"))
        self.assertNotIn("How big does it look?", list(self.words(window)))
        window.size_box.setCurrentIndex(window.size_box.findData(3))
        self.assertEqual(window.changes()["model_size"], 1)
        # A model of your own is as big as you made it.
        window.use_model_file("C:/lamp.obj")
        self.assertEqual(window.changes()["model_size"], core.NO_SIZE)
        again = self.make({"id": "AOY_Lamp", "class_name": "AOY_Lamp",
                           "size": 3, "model_size": 4}, {"name_text": "Lamp"})
        self.assertEqual(again.changes()["model_size"], 4)

    def test_none_is_a_size_that_only_your_own_slots_can_take(self):
        window = self.make(slot_types=self.SLOTS)
        window.size_box.setCurrentIndex(0)
        self.assertTrue(window.size_box.currentText().startswith("None"))
        boxes = window.slot_checks
        self.assertTrue(boxes["socket"].isEnabled())
        # It takes up a whole slot, so the sizes of the spots don't matter.
        self.assertTrue(boxes["twin"].isEnabled())
        # A plain game slot refuses it, whatever its size.
        self.assertFalse(boxes["old"].isChecked())
        size = window.changes()["size"]
        self.assertEqual(size, core.NO_SIZE)
        again = self.make({"id": "AOY_Lamp", "class_name": "AOY_Lamp",
                           "size": size}, {"name_text": "Lamp"})
        self.assertEqual(again.changes()["size"], core.NO_SIZE)

    def test_a_none_item_only_goes_in_the_slots_that_are_ticked(self):
        window = self.make(slot_types=self.SLOTS)
        window.size_box.setCurrentIndex(0)
        boxes = window.slot_checks
        self.assertFalse(boxes["socket"].isChecked() or
                         boxes["twin"].isChecked())
        self.assertEqual(window.changes()["allowed_slots"], [])
        boxes["twin"].setChecked(True)
        self.assertEqual(window.changes()["allowed_slots"], ["twin"])
        # Other sizes keep their own ticks.
        window.size_box.setCurrentIndex(1)
        self.assertTrue(boxes["socket"].isChecked())
        window.size_box.setCurrentIndex(0)
        self.assertFalse(boxes["socket"].isChecked())
        self.assertTrue(boxes["twin"].isChecked())

    def test_a_none_item_from_before_keeps_its_ticks(self):
        window = self.make({"id": "AOY_Lamp", "class_name": "AOY_Lamp",
                            "size": core.NO_SIZE,
                            "blocked_slots": ["socket"]},
                           {"name_text": "Lamp"}, slot_types=self.SLOTS)
        self.assertFalse(window.slot_checks["socket"].isChecked())
        self.assertTrue(window.slot_checks["twin"].isChecked())
        self.assertEqual(window.changes()["allowed_slots"], ["twin"])

    SLOTS = [
        {"id": "socket", "name": "Socket", "strokes": [], "slotlets": [[1, 1]],
         "fits": {"t1": [[[1, 1]]], "t2": [], "t3": [], "t4": []}},
        {"id": "twin", "name": "Twin", "strokes": [],
         "slotlets": [[1, 1], [7, 1]],
         "fits": {"t1": [], "t2": [[[1, 1], [7, 1]]], "t3": [], "t4": []}},
        {"id": "old", "name": "Old", "strokes": [], "slotlets": [[1, 1]]}]

    def test_each_custom_slot_has_a_checkbox_for_whether_the_item_fits(self):
        window = self.make(slot_types=self.SLOTS)
        boxes = window.slot_checks
        self.assertEqual([box.text() for box in boxes.values()],
                         ["Socket", "Twin", "Old"])
        self.assertTrue(boxes["socket"].isEnabled())
        self.assertTrue(boxes["socket"].isChecked())
        # Nothing of this size fits there, so there is nothing to choose.
        self.assertFalse(boxes["twin"].isEnabled())
        self.assertFalse(boxes["twin"].isChecked())
        # A slot with no sizes chosen takes everything.
        self.assertFalse(boxes["old"].isEnabled())
        self.assertTrue(boxes["old"].isChecked())
        self.assertEqual(window.changes()["blocked_slots"], [])
        boxes["socket"].setChecked(False)
        self.assertEqual(window.changes()["blocked_slots"], ["socket"])
        window.size_box.setCurrentIndex(2)
        self.assertFalse(boxes["socket"].isEnabled())
        self.assertTrue(boxes["twin"].isChecked())
        boxes["twin"].setChecked(False)
        window.size_box.setCurrentIndex(1)
        self.assertFalse(boxes["socket"].isChecked())
        self.assertEqual(window.changes()["blocked_slots"], ["socket", "twin"])
        again = self.make({"id": "AOY_Lamp", "class_name": "AOY_Lamp",
                           "blocked_slots": ["socket"]},
                          {"name_text": "Lamp"}, slot_types=self.SLOTS)
        self.assertFalse(again.slot_checks["socket"].isChecked())
        self.assertTrue(self.make().slots_heading.isHidden())

    def test_slots_can_be_edited_from_the_item(self):
        done = []
        left = list(self.SLOTS)

        def edit(slot_id, _parent):
            done.append(slot_id)
            left[0] = {**left[0], "name": "Changed"}
            return left[:2]

        window = self.make(slot_types=self.SLOTS, edit_slot=edit)
        window.slot_checks["socket"].setChecked(False)
        words = [b.text() for b in
                 window.findChildren(itembuilder.QPushButton)]
        self.assertEqual(words.count("Edit Slot"), 3)
        self.assertNotIn("Delete Slot", words)
        window.slot_buttons["socket"].click()
        self.assertEqual(window.slot_checks["socket"].text(), "Changed")
        self.assertFalse(window.slot_checks["socket"].isChecked())
        self.assertEqual(list(window.slot_checks), ["socket", "twin"])
        self.assertEqual(done, ["socket"])

    def test_the_form_is_never_wider_than_its_side_of_the_window(self):
        window = self.make()
        window.size_box.addItem("A size with a very long name " * 5, 9)
        window.show()
        QTest.qWait(30)
        self.assertLessEqual(window._scroll.widget().minimumSizeHint().width(),
                             window._scroll.viewport().width())

    def test_a_long_choice_is_not_cut_off(self):
        window = self.make()
        window.resize(820, 560)
        window.show()
        card = window.model_card
        card.setFixedWidth(220)
        card.show_choice("Button Repeater With Quite A Long Name\nwrapped in "
                         "a picture that also has a long name.png",
                         QPixmap(ICON), True)
        QTest.qWait(60)
        label = card.name
        self.assertGreaterEqual(label.height(),
                                label.heightForWidth(label.width()))

    def test_a_failed_build_keeps_the_window_open(self):
        window = self.make()
        window._build = mock.Mock(side_effect=OSError("no Unreal"))
        window.name.setText("Lamp")
        with mock.patch.object(QMessageBox, "critical") as warned:
            window.save()
        warned.assert_called_once()
        self.assertNotEqual(window.result(), window.DialogCode.Accepted)

    def test_the_picker_uses_real_names_and_search(self):
        entries = itembuilder.model_choices(DATA)
        self.assertEqual([e["name"] for e in entries],
                         ["Beacon", "Big rocket T3"])
        self.assertEqual(entries[0]["picture"], ICON)
        self.assertEqual(itembuilder.icon_choices(DATA)[0]["name"], "Beacon")
        picker = itembuilder.Picker("Pick", entries, ROCKET)
        self.assertEqual(picker.chosen(), ROCKET)
        picker.findChild(QLineEdit).setText("beac")
        listing = picker.findChild(QListWidget)
        self.assertEqual([listing.item(i).isHidden() for i in range(2)],
                         [False, True])
        self.assertNotIn("/Game", "".join(
            listing.item(i).toolTip() + listing.item(i).text()
            for i in range(2)))
        picker.close()

    def test_a_model_without_its_own_item_borrows_a_family_picture(self):
        plant = "/Game/TestContent/Content/PlantIcons/"
        data = {
            "items": [{
                "display_name": "Seed", "internal_name": "Seed",
                "asset_rel": "Astro/Content/Seed.uasset", "icon_path": ICON,
                "catalog_mesh": plant + "Catalog_Icon_Plant_Hazard/"
                                        "Catalog_Icon_Plant_Hazard"}],
            "meshes": [
                {"label": "Plant Hazard A",
                 "path": plant + "Catalog_Icon_Plant_Hazard_A/"
                                 "Catalog_Icon_Plant_Hazard_A"},
                {"label": "Plant Hazard C",
                 "path": plant + "Catalog_Icon_Plant_Hazard_C/"
                                 "Catalog_Icon_Plant_Hazard_C"},
                {"label": "Unrelated Thing",
                 "path": plant + "Catalog_Icon_Unrelated/"
                                 "Catalog_Icon_Unrelated"}],
            "icons": [],
        }
        entries = {e["name"]: e for e in itembuilder.model_choices(data)}
        self.assertEqual(entries["Plant Hazard C"]["picture"], ICON)
        self.assertEqual(entries["Unrelated Thing"]["picture"], "")


class WindowTests(unittest.TestCase):
    def setUp(self):
        # A real message box would wait for a click forever.
        for kind in ("critical", "warning", "question", "information"):
            patch = mock.patch.object(QMessageBox, kind,
                                      side_effect=self.message)
            patch.start()
            self.addCleanup(patch.stop)
        self.window = interface.AOYWindow()
        self.addCleanup(self.window.deleteLater)
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.window.active_mod = Path(folder.name)

    def message(self, _parent, title, text, *_rest):
        if "Could Not" in title or "Failed" in title:
            raise AssertionError(f"{title}: {text}")

    def test_the_home_button_only_offers_the_last_mod_while_it_exists(self):
        window, folder = self.window, self.window.active_mod
        window.settings = QSettings(str(folder / "s.ini"), QSettings.IniFormat)
        last, other = folder / "Last", folder / "Other"
        last.mkdir()
        other.mkdir()
        window.settings.setValue("recentMod", str(last))
        with mock.patch.object(interface.core, "latest_workspace", create=True,
                               return_value=other):
            window._refresh_recent_button()
            self.assertEqual(window.recent_button.text(), "Last")
            self.assertFalse(window.recent_button.isHidden())
            last.rmdir()                # Deleted outside the app.
            QApplication.sendEvent(window, QEvent(QEvent.ActivationChange))
            self.assertTrue(window.recent_button.isHidden())
            self.assertIsNone(window._get_recent_mod_path())

    def test_export_only_touches_the_window_from_the_main_thread(self):
        threads = {}
        note = lambda name, result=None: mock.Mock(side_effect=lambda *a, **k: (
            threads.__setitem__(name, threading.current_thread()), result)[1])
        self.window._refresh_workspace = note("refresh")
        self.window._build_mod_pak = note("pack", Path("out.pak"))
        with mock.patch.object(interface.core, "cleanup_workspace",
                               return_value=["old.tmp"]), \
                mock.patch.object(interface.core, "prune_workspace_editors",
                                  return_value=[]), \
                mock.patch.object(interface.QDialog, "exec"):
            self.window.export_mod()
        self.assertIs(threads["refresh"], threading.main_thread())
        self.assertIsNot(threads["pack"], threading.main_thread())

    def test_edit_items_shows_names_instead_of_paths_and_saves_choices(self):
        item = dict(DATA["items"][0], has_name=True, has_description=True,
                    has_icon=True, has_square=True, has_catalog=True,
                    has_category=True, has_category_sequence=True,
                    has_variation_sequence=True, has_catalog_mesh=True,
                    item_path="/Game/Items/Beacon")
        self.window._load_item_data = lambda: dict(DATA, items=[item])
        self.window._refresh_workspace = self.window._backup_before_save = \
            lambda *a: None
        words = []

        def drive(dialog):
            for widget in dialog.findChildren(QWidget):
                for name in ("text", "toolTip", "placeholderText"):
                    if hasattr(widget, name):
                        words.append(str(getattr(widget, name)()))
            listing = dialog.findChild(QListWidget)
            words.append(listing.item(0).text() + listing.item(0).toolTip())
            pick = next(a for a in dialog.findChildren(QAction)
                        if a.text() == "Pick a Game Model...")
            with mock.patch.object(itembuilder, "pick", return_value=ROCKET):
                pick.trigger()
            words.extend(label.text() for label in dialog.findChildren(QLabel))
            dialog.findChild(interface.QDialogButtonBox).accepted.emit()

        with mock.patch.object(interface.QDialog, "exec", drive), \
                mock.patch.object(interface.core, "mark_workspace_editor"), \
                mock.patch.object(interface.core, "set_item_details") as saved, \
                mock.patch.object(loading, "run",
                                  lambda _p, _t, work, **_k: work()):
            self.window.edit_items()
        self.assertFalse([word for word in words if "/Game" in word])
        self.assertIn("Big rocket T3", words)
        self.assertEqual(saved.call_args.args[2], {"catalog_mesh": ROCKET})


if __name__ == "__main__":
    unittest.main()
