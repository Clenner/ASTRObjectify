"""Offscreen checks for the item feature editor."""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "tools" / "aoyui"),
                str(ROOT / "tests")]

from PySide6.QtCore import QEvent, QPoint, QPointF, QSettings, Qt  # noqa: E402
from PySide6.QtGui import (QColor, QContextMenuEvent, QImage,  # noqa: E402
                           QMouseEvent, QPainter, QPixmap, QWheelEvent)
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import (QAbstractButton, QApplication,  # noqa: E402
                               QComboBox, QDialog, QLabel, QLineEdit,
                               QListWidget, QMenu, QPushButton,
                               QVBoxLayout, QWidget)
import core  # noqa: E402
import features  # noqa: E402
import interface  # noqa: E402
import itembuilder  # noqa: E402
import modelview  # noqa: E402
import nodegraph  # noqa: E402
import slotdesigner  # noqa: E402
from test_view import CUBE  # noqa: E402

APP = QApplication.instance() or QApplication([])


class FeatureEditorTests(unittest.TestCase):
    def test_clicking_an_io_opens_its_edit_window(self):
        dialog = features.FeaturesDialog(connectors=[
            [0, 0, 0, 0, 0, 0, "1", "take", "cable_plug"]])
        opened = []

        def run(window):
            opened.append(window.windowTitle())
            return QDialog.Rejected

        with mock.patch.object(QDialog, "exec", run):
            dialog.canvas.io_edit_requested(0)
        self.assertEqual(opened, ["Edit IO"])

    def test_palette_stays_small_with_one_logic_node(self):
        entries = [e for _group, group in nodegraph.CATALOG for e in group]
        kinds = [e["kind"] for e in entries]
        self.assertEqual(len(entries), 18)
        self.assertEqual([len(group) for _title, group in nodegraph.CATALOG],
                         [3, 8, 7])
        self.assertEqual(kinds.count("bool"), 1)
        self.assertEqual(kinds.count("setvar"), 1)
        self.assertEqual(kinds.count("getvar"), 1)
        self.assertEqual(kinds.count("timer"), 1)
        self.assertEqual(kinds.count("setattr"), 1)
        self.assertEqual(kinds.count("list_count"), 1)
        self.assertEqual(kinds.count("list_item"), 1)
        self.assertFalse({"and", "or", "not", "call"} & set(kinds))
        self.assertEqual([e["event"] for e in entries if e["kind"] == "event"],
                         ["use", "tick"])

    def test_edit_io_lets_you_pick_the_slot_type(self):
        dialog = features.FeaturesDialog(connectors=[
            [1, 2, 3, 0, 0, 0, "1", "take", "power_io"],
            [1, 2, 3, 0, 0, 0, "2", "output", "cable_plug"]])
        window, id_edit, slot_combo = dialog._build_edit_io_dialog(0)
        self.assertEqual(
            [slot_combo.itemData(i) for i in range(slot_combo.count())],
            ["cable_plug", "t1", "t2", "t3", "t4"])
        self.assertEqual(
            [slot_combo.itemText(i) for i in range(slot_combo.count())],
            ["Cable Plug", "T1 Slot", "T2 Slot", "T3 Slot", "T4 Slot"])
        self.assertEqual(id_edit.text(), "1")

        def run(w):
            w.findChild(QComboBox).setCurrentIndex(
                w.findChild(QComboBox).findData("t2"))
            return QDialog.Accepted

        with mock.patch.object(QDialog, "exec", run):
            dialog._open_edit_io(0)
        saved = dialog.canvas.connectors()
        self.assertEqual([item[6:] for item in saved],
                         [["1", "t2"], ["2", "cable_plug"]])
        self.assertEqual(dialog.canvas.io_summaries(),
                         [{"id": "1", "type": "t2"},
                          {"id": "2", "type": "cable_plug"}])

    def test_edit_io_sets_how_far_a_cable_reaches(self):
        dialog = features.FeaturesDialog(connectors=[
            [1, 2, 3, 0, 0, 0, "1", "cable_plug"],
            [1, 2, 3, 0, 0, 0, "2", "t1"],
            [1, 2, 3, 0, 0, 0, "3", "cable_plug", "30"]])

        def edit(index, meters=None, kind=None):
            def run(window):
                if kind:
                    box = window.findChild(QComboBox)
                    box.setCurrentIndex(box.findData(kind))
                if meters:
                    window.cable_spin.setValue(meters)
                self.seen = (window.cable_spin.value(),
                             window.cable_spin.isHidden())
                return QDialog.Accepted
            with mock.patch.object(QDialog, "exec", run):
                dialog._open_edit_io(index)
            return dialog.canvas.connectors()[index][6:]

        # A normal plug is saved like before.
        self.assertEqual(edit(0), ["1", "cable_plug"])
        self.assertEqual(self.seen, (core.CABLE_NORMAL, False))
        self.assertEqual(edit(0, 20), ["1", "cable_plug", "20"])
        self.assertEqual(edit(1), ["2", "t1"])
        self.assertTrue(self.seen[1])
        self.assertEqual(edit(2), ["3", "cable_plug", "30"])
        self.assertEqual(edit(2, kind="t1"), ["3", "t1"])

    def test_slot_ios_are_drawn_differently_on_the_model(self):
        canvas = features.ModelCanvas()
        canvas.set_connectors([[0, 0, 0, 0, 0, 0, "1", "cable_plug"],
                               [0, 0, 0, 0, 0, 0, "2", "t2"]])
        self.assertEqual([io.type for io in canvas._ios],
                         ["cable_plug", "t2"])
        image = QPixmap(220, 220)
        image.fill(QColor("#101522"))
        painter = QPainter(image)
        painted = []
        canvas._project = lambda point: (100.0, 100.0)
        canvas._paint_cable = lambda *a, **k: painted.append(a[3].type)
        canvas._paint_slot = lambda *a, **k: painted.append(a[3].type)
        canvas.paint_overlay(painter)
        painter.end()
        self.assertEqual(painted, ["cable_plug", "t2"])


class ModDependencyPickerTests(unittest.TestCase):
    def test_installed_mods_are_ticked_and_the_result_is_read_back(self):
        picker = interface.ModDependencyPicker(
            [{"mod_id": "Other", "version": "2.1.0"},
             {"mod_id": "Third", "version": "0.2.0"}],
            {"Other": "1.2.0", "Gone": "1.0.0"})
        self.addCleanup(picker.deleteLater)
        labels = [picker.list.item(row).text()
                  for row in range(picker.list.count())]
        self.assertEqual(labels, ["Other (2.1.0)", "Third (0.2.0)",
                                  "Gone (1.0.0) - not installed"])
        self.assertEqual(
            {picker.list.item(row).data(Qt.UserRole):
             picker.list.item(row).checkState()
             for row in range(picker.list.count())},
            {"Other": Qt.Checked, "Third": Qt.Unchecked, "Gone": Qt.Checked})
        self.assertEqual(picker.dependencies(),
                         {"Other": "2.1.0", "Gone": "1.0.0"})
        picker.set_checked("Third", True)
        picker.set_checked("Gone", False)
        self.assertEqual(picker.dependencies(),
                         {"Other": "2.1.0", "Third": "0.2.0"})


class CondenserPlanetEditorTests(unittest.TestCase):
    PLANETS = [
        {"name": "Sylva", "asset_rel": "a", "gases": [
            {"name": "Hydrogen", "item_path": "h", "ppu": 75},
            {"name": "Argon", "item_path": "a", "ppu": 0},
            {"name": "Methane", "item_path": "m", "ppu": 0},
            {"name": "Nitrogen", "item_path": "n", "ppu": 100},
            {"name": "Sulfur", "item_path": "s", "ppu": 0},
            {"name": "Helium", "item_path": "he", "ppu": 0}]},
        {"name": "Atrox", "asset_rel": "b", "gases": [
            {"name": "Hydrogen", "item_path": "h", "ppu": 0},
            {"name": "Argon", "item_path": "a", "ppu": 0},
            {"name": "Methane", "item_path": "m", "ppu": 100},
            {"name": "Nitrogen", "item_path": "n", "ppu": 50},
            {"name": "Sulfur", "item_path": "s", "ppu": 75},
            {"name": "Helium", "item_path": "he", "ppu": 25}]},
    ]
    ORDER = ["Sylva", "Desolo", "Calidor", "Vesania", "Novus", "Glacio",
             "Atrox", "Orbital Platform", "Aeoluz", "Sun Room",
             "Unidentified Satellite"]

    def test_choosing_a_planet_shows_its_gases_and_ppu(self):
        editor = interface.CondenserPlanetEditor(self.PLANETS)
        self.assertEqual(
            [editor.planet_combo.itemText(i)
             for i in range(editor.planet_combo.count())],
            self.ORDER)
        self.assertEqual(editor.planet_combo.currentText(), "Sylva")
        spins = editor.amount_spins()
        self.assertEqual(sorted(spins),
                         ["Argon", "Helium", "Hydrogen", "Methane",
                          "Nitrogen", "Sulfur"])
        self.assertEqual(spins["Hydrogen"].value(), 75)
        self.assertEqual(spins["Nitrogen"].value(), 100)
        self.assertEqual(spins["Argon"].value(), 0)
        self.assertEqual(spins["Hydrogen"].suffix(), " PPU")
        self.assertEqual(spins["Argon"].specialValueText(), "Doesn't produce")
        self.assertEqual(spins["Hydrogen"].maximum(), core.CONDENSER_PPU_MAX)
        self.assertEqual(editor.dirty_planets(), {})
        editor.set_planet("Atrox")
        spins = editor.amount_spins()
        self.assertEqual(spins["Methane"].value(), 100)
        self.assertEqual(spins["Helium"].value(), 25)
        self.assertEqual(spins["Hydrogen"].value(), 0)

    def test_only_changed_planets_are_reported_for_saving(self):
        editor = interface.CondenserPlanetEditor(self.PLANETS)
        editor.amount_spins()["Hydrogen"].setValue(150)
        editor.amount_spins()["Argon"].setValue(25)
        self.assertEqual(
            editor.dirty_planets(),
            {"Sylva": {"Hydrogen": 150, "Argon": 25, "Methane": 0,
                       "Nitrogen": 100, "Sulfur": 0, "Helium": 0}})
        editor.set_planet("Atrox")
        editor.amount_spins()["Methane"].setValue(0)
        self.assertEqual(sorted(editor.dirty_planets()), ["Atrox", "Sylva"])
        editor.set_planet("Sylva")
        editor.amount_spins()["Hydrogen"].setValue(75)
        editor.amount_spins()["Argon"].setValue(0)
        self.assertEqual(sorted(editor.dirty_planets()), ["Atrox"])

    def test_the_condenser_screen_only_has_the_planet_amounts(self):
        window = interface.AOYWindow()
        self.addCleanup(window.close)
        seen = []

        def look(dialog):
            seen.append((len(dialog.findChildren(interface.QTableWidget)),
                         " ".join(label.text() for label in
                                  dialog.findChildren(interface.QLabel))))

        window.active_mod = Path("nowhere")
        with mock.patch.object(interface.QDialog, "exec", look), \
                mock.patch.object(core, "list_condenser_planets",
                                  return_value=self.PLANETS):
            window.edit_station_recipes("Atmospheric Condenser")
        self.assertEqual(seen[0][0], 1)
        self.assertNotIn("allowed to produce", seen[0][1])

    def test_space_places_have_a_no_gas_switch_for_each_gas(self):
        place = {"name": "Orbital Platform", "asset_rel": "c", "gases": [
            {"name": "Hydrogen", "item_path": "h", "ppu": 0},
            {"name": "Argon", "item_path": "a", "ppu": 40}]}
        editor = interface.CondenserPlanetEditor(self.PLANETS + [place])
        table = editor.amount_table
        self.assertTrue(table.isColumnHidden(2))
        editor.set_planet("Orbital Platform")
        self.assertFalse(table.isColumnHidden(2))
        switches, spins = editor.no_gas_switches(), editor.amount_spins()
        self.assertEqual(switches["Hydrogen"].text(), "No gas")
        self.assertTrue(switches["Hydrogen"].isChecked())
        self.assertFalse(spins["Hydrogen"].isEnabled())
        self.assertFalse(switches["Argon"].isChecked())
        self.assertEqual(spins["Argon"].value(), 40)
        self.assertEqual(editor.dirty_planets(), {})
        switches["Hydrogen"].setChecked(False)
        self.assertTrue(spins["Hydrogen"].isEnabled())
        self.assertEqual(spins["Hydrogen"].value(), 50)
        switches["Argon"].setChecked(True)
        self.assertEqual(editor.dirty_planets(), {
            "Orbital Platform": {"Hydrogen": 50, "Argon": 0}})
        # Changing your mind brings the amount back.
        switches["Argon"].setChecked(False)
        self.assertEqual(spins["Argon"].value(), 40)
        editor.set_planet("Sylva")
        self.assertTrue(table.isColumnHidden(2))
        self.assertTrue(editor.amount_spins()["Argon"].isEnabled())
        self.assertTrue(all(switch.isHidden() for switch in
                            editor.no_gas_switches().values()))
        self.assertEqual(sorted(editor.dirty_planets()), ["Orbital Platform"])

    def test_a_place_that_could_not_be_read_says_so(self):
        editor = interface.CondenserPlanetEditor(self.PLANETS)
        editor.set_planet("Sun Room")
        self.assertTrue(editor.amount_table.isHidden())
        self.assertFalse(editor.note_label.isHidden())
        self.assertEqual(editor.dirty_planets(), {})


class SimpleWordsTests(unittest.TestCase):
    def test_the_slot_designer_says_what_to_do_in_three_steps(self):
        dialog = slotdesigner.SlotDesignerDialog()
        self.addCleanup(dialog.deleteLater)
        words = dialog.steps_label.text()
        for step in ("1.", "2.", "3."):
            self.assertIn(step, words)
        self.assertLess(len(words), 260)
        self.assertIn("Paste Shape", dialog.canvas.help_words())
        dialog.canvas.strokes = [[[1, 1], [7, 1]]]
        self.assertNotIn("Paste Shape", dialog.canvas.help_words())

    def test_deleting_a_slot_type_asks_first(self):
        dialog = slotdesigner.SlotDesignerDialog({"id": "a", "name": "A"})
        self.addCleanup(dialog.deleteLater)
        box = slotdesigner.QMessageBox
        with mock.patch.object(box, "question", return_value=box.No):
            dialog._delete()
        self.assertFalse(dialog.deleted)
        with mock.patch.object(box, "question", return_value=box.Yes):
            dialog._delete()
        self.assertTrue(dialog.deleted)

    def test_the_logic_editor_keeps_its_long_help_behind_a_button(self):
        dialog = nodegraph.NodeGraphDialog()
        self.addCleanup(dialog.deleteLater)
        self.assertLess(len(dialog.hint.text()), 200)
        with mock.patch.object(nodegraph.QMessageBox, "information") as told:
            dialog.controls_btn.click()
        for word in ("Ctrl+Z", "zoom", "green", "right-click"):
            self.assertIn(word.casefold(), told.call_args.args[2].casefold())
        for _group, entries in nodegraph.CATALOG:
            for entry in entries:
                for jargon in ("dt", "frame", "XOR", "0 is first"):
                    self.assertNotIn(jargon, entry["label"])


class SlotDesignerTests(unittest.TestCase):
    def test_drawing_lines_curves_and_slotlets_on_the_grid(self):
        canvas = slotdesigner.SlotCanvas()
        canvas.resize(360, 360)
        cell = canvas._cell()
        margin = canvas._margin()

        def at(gx, gy):
            return QPointF(margin + gx * cell, margin + gy * cell).toPoint()

        QTest.mousePress(canvas, Qt.LeftButton, pos=at(1, 1))
        QTest.mouseMove(canvas, at(4, 1))
        QTest.mouseMove(canvas, at(7, 1))
        QTest.mouseRelease(canvas, Qt.LeftButton, pos=at(7, 1))
        self.assertEqual(canvas.shape_data()["strokes"],
                         [[[1, 1], [7, 1]]])
        QTest.mouseClick(canvas, Qt.RightButton, pos=at(7, 1))
        self.assertEqual(canvas.shape_data()["slotlets"], [[7, 1]])
        QTest.mouseClick(canvas, Qt.RightButton, pos=at(7, 1))
        self.assertEqual(canvas.shape_data()["slotlets"], [])
        canvas.set_tool("curve")
        QTest.mousePress(canvas, Qt.LeftButton, pos=at(1, 4))
        for x, y in ((2, 5), (3, 6), (5, 6)):
            QTest.mouseMove(canvas, at(x, y))
        QTest.mouseRelease(canvas, Qt.LeftButton, pos=at(5, 6))
        self.assertEqual(canvas.shape_data()["strokes"][1],
                         [[1, 4], [2, 5], [3, 6], [5, 6]])
        canvas.clear()
        self.assertEqual(canvas.shape_data(),
                         {"strokes": [], "slotlets": []})

    def test_a_slot_type_tile_icon_shows_its_drawing(self):
        pixmap = slotdesigner.slot_preview_pixmap({
            "id": "twin", "name": "Twin Port",
            "strokes": [[[1, 1], [7, 1]]], "slotlets": [[4, 4]]})
        self.assertFalse(pixmap.isNull())
        self.assertTrue(slotdesigner.slot_preview_pixmap({"id": "blank"}).isNull())
        image = pixmap.toImage()
        stroke = QColor("#9fe8ff")
        painted = sum(1 for y in range(image.height())
                      for x in range(image.width())
                      if image.pixelColor(x, y) == stroke)
        self.assertGreater(painted, 3)

    def test_choosing_where_each_item_size_fits(self):
        points = [[1, 1], [7, 1], [1, 7], [7, 7]]
        dialog = slotdesigner.SlotDesignerDialog({
            "id": "quad", "name": "Slot 4", "strokes": [],
            "slotlets": points})
        self.addCleanup(dialog.deleteLater)
        self.assertEqual(dialog.fits_button.text(),
                         'Choose where Slot 4 fits')
        self.assertIs(dialog.fits_button.menu(), dialog.fits_menu)
        self.assertFalse(dialog.fits_defined)
        self.assertNotIn("fits", dialog.slot_data())
        dialog.choose_fits_size(1)
        self.assertTrue(dialog.fits_defined)
        self.assertTrue(dialog.fits_bar.isVisibleTo(dialog))
        self.assertFalse(dialog.line_btn.isEnabled())
        canvas = dialog.canvas
        canvas.resize(360, 360)

        def click(point):
            QTest.mouseClick(canvas, Qt.LeftButton,
                             pos=canvas._at(point).toPoint())

        for point in points:
            click(point)
        # Small items use one slotlet each; every clicked slotlet is a spot.
        self.assertEqual(len(canvas.fits[1]), 4)
        self.assertEqual(canvas.fits[1][0], [[1, 1]])
        # Medium items use pairs of slotlets.
        dialog.choose_fits_size(2)
        click([1, 1])
        self.assertEqual(canvas._pending, [[1, 1]])
        self.assertIn("Picked 1 of 2", dialog.fits_label.text())
        click([7, 1])
        self.assertEqual(canvas.fits[2], [[[1, 1], [7, 1]]])
        self.assertEqual(canvas._pending, [])
        # Clicking a slotlet of a spot removes that whole spot.
        click([1, 1])
        self.assertEqual(canvas.fits[2], [])
        click([1, 1])
        click([7, 1])
        # Large items use groups of four; a pair inside the four stays.
        dialog.choose_fits_size(3)
        for point in points:
            click(point)
        self.assertEqual(canvas.fits[3], [points])
        self.assertEqual(canvas.fits[2], [[[1, 1], [7, 1]]])
        # "None - can't fit" clears the chosen size.
        dialog.choose_fits_size(1)
        dialog.none_fits_btn.click()
        self.assertEqual(canvas.fits[1], [])
        self.assertIn("can't fit", dialog.fits_label.text())
        data = dialog.slot_data()
        self.assertEqual(data["fits"]["t1"], [])
        self.assertEqual(data["fits"]["t2"], [[[1, 1], [7, 1]]])
        self.assertEqual(data["fits"]["t3"], [points])
        # The dropdown lists every size with how many spots it has.
        dialog._rebuild_fits_menu()
        labels = [action.text() for action in dialog.fits_menu.actions()]
        medium = next(a for a in dialog.fits_menu.actions()
                      if "Medium (T2)" in a.text())
        self.assertIn("1 spot", medium.text())
        self.assertIn("Small (T1) - 1 slotlet: none", labels[0])
        medium.trigger()
        self.assertEqual(dialog.active_tier, 2)
        # Picking another size switches to it; picking it again stops.
        dialog.choose_fits_size(3)
        self.assertEqual(dialog.active_tier, 3)
        self.assertTrue(dialog.fits_bar.isVisibleTo(dialog))
        dialog.choose_fits_size(3)
        self.assertIsNone(dialog.active_tier)
        self.assertFalse(dialog.fits_bar.isVisibleTo(dialog))
        self.assertTrue(dialog.line_btn.isEnabled())
        self.assertTrue(dialog.canvas.fits_mode is None)

    def test_the_slot_view_draws_where_each_size_fits(self):
        points = [[1, 1], [7, 1], [1, 7], [7, 7]]
        canvas = slotdesigner.SlotCanvas([], points)
        canvas.resize(360, 360)
        canvas.set_fits({"t2": [[[1, 1], [7, 1]]],
                         "t3": [points]})
        canvas.set_fits_mode(2)
        image = canvas.grab().toImage()
        # The Medium spot marks the middle between its two slotlets.
        middle = canvas._at([4, 1]).toPoint()
        self.assertEqual(image.pixelColor(middle.x(), middle.y()),
                         QColor(core.SLOT_FIT_COLORS[2]))
        # The first of eight Extra Large picks is remembered until the
        # group is done or another size is chosen.
        canvas.set_fits_mode(4)
        QTest.mouseClick(canvas, Qt.LeftButton,
                         pos=canvas._at([1, 1]).toPoint())
        self.assertEqual(canvas._pending, [[1, 1]])
        self.assertTrue(canvas.grab().toImage().size().isValid())
        canvas.set_fits_mode(2)
        self.assertEqual(canvas._pending, [])

    def test_a_new_fit_spot_drops_smaller_spots_it_would_cut(self):
        points = [[1, 1], [7, 1], [1, 7], [7, 7], [4, 4]]
        dialog = slotdesigner.SlotDesignerDialog({
            "id": "five", "name": "Five", "strokes": [],
            "slotlets": points})
        self.addCleanup(dialog.deleteLater)
        canvas = dialog.canvas
        canvas.resize(360, 360)

        def click(point):
            QTest.mouseClick(canvas, Qt.LeftButton,
                             pos=canvas._at(point).toPoint())

        dialog.choose_fits_size(2)
        click([1, 1])
        click([7, 1])
        self.assertEqual(canvas.fits[2], [[[1, 1], [7, 1]]])
        dialog.choose_fits_size(3)
        for point in ([1, 1], [4, 4], [1, 7], [7, 7]):
            click(point)
        # The Large spot only shares one slotlet with the Medium pair, so
        # the pair can't stay.
        self.assertEqual(canvas.fits[2], [])
        self.assertEqual(canvas.fits[3], [[[1, 1], [4, 4], [1, 7], [7, 7]]])

    def test_scrolling_zooms_out_to_far_away_grid_points(self):
        canvas = slotdesigner.SlotCanvas()
        canvas.resize(360, 360)
        # Zooming out shows grid points far past the old 8 x 8 square.
        canvas.set_view(0.1, QPointF(0, 0))
        self.assertLess(canvas.zoom, 0.2)
        far = canvas._at([60, 40]).toPoint()
        self.assertTrue(0 <= far.x() < 360 and 0 <= far.y() < 360)
        QTest.mousePress(canvas, Qt.LeftButton,
                         pos=canvas._at([60, 20]).toPoint())
        QTest.mouseMove(canvas, canvas._at([72, 40]).toPoint())
        QTest.mouseRelease(canvas, Qt.LeftButton,
                           pos=canvas._at([72, 40]).toPoint())
        self.assertEqual(canvas.shape_data()["strokes"],
                         [[[60, 20], [72, 40]]])
        # Zooming in keeps the grid point under the mouse in place.
        canvas.set_view(1.0, QPointF(0, 0))
        anchor = canvas._at([3, 4])
        canvas.zoom_by(0.5, anchor=anchor)
        self.assertEqual(canvas._at([3, 4]).toPoint(), anchor.toPoint())
        # Scrolling the mouse wheel zooms too.
        before = canvas.zoom
        event = QWheelEvent(QPointF(150, 150), QPointF(150, 150),
                            QPoint(0, 0), QPoint(0, 120), Qt.NoButton,
                            Qt.NoModifier, Qt.NoScrollPhase, False)
        canvas.wheelEvent(event)
        self.assertGreater(canvas.zoom, before)
        # Zoomed in far, a drawing past the old square still saves.
        canvas.set_view(0.05, QPointF(0, 0))
        QTest.mouseClick(canvas, Qt.RightButton,
                         pos=canvas._at([90, 30]).toPoint())
        self.assertEqual(canvas.shape_data()["slotlets"], [])
        QTest.mousePress(canvas, Qt.LeftButton,
                         pos=canvas._at([90, 30]).toPoint())
        QTest.mouseMove(canvas, canvas._at([95, 30]).toPoint())
        QTest.mouseRelease(canvas, Qt.LeftButton,
                           pos=canvas._at([95, 30]).toPoint())
        self.assertIn([[90, 30], [95, 30]], canvas.shape_data()["strokes"])
        QTest.mouseClick(canvas, Qt.RightButton,
                         pos=canvas._at([95, 30]).toPoint())
        self.assertIn([95, 30], canvas.shape_data()["slotlets"])

    def test_fit_view_and_middle_drag_show_a_big_drawing(self):
        canvas = slotdesigner.SlotCanvas()
        canvas.resize(360, 360)
        xl = next(shape for shape in core.slot_shapes()
                  if shape["id"] == "t4")
        two = core.merge_slot_shape(
            core.merge_slot_shape({}, xl, at=[0, 0]), xl, at=[80, 0])
        canvas.strokes = two["strokes"]
        canvas.slotlets = two["slotlets"]
        canvas.fit_view()
        self.assertLess(canvas.zoom, 0.3)
        for stroke in two["strokes"]:
            for point in stroke:
                here = canvas._at(point)
                self.assertTrue(0 <= here.x() <= canvas.width())
                self.assertTrue(0 <= here.y() <= canvas.height())
        # The middle mouse button drags the view around.
        before = QPointF(canvas.pan)
        QTest.mousePress(canvas, Qt.MiddleButton, pos=QPoint(100, 100))
        QTest.mouseMove(canvas, QPoint(130, 80))
        QTest.mouseRelease(canvas, Qt.MiddleButton, pos=QPoint(130, 80))
        self.assertAlmostEqual(canvas.pan.x(), before.x() + 30, places=3)
        self.assertAlmostEqual(canvas.pan.y(), before.y() - 20, places=3)
        canvas.clear()
        canvas.fit_view()
        self.assertEqual(canvas.zoom, 1.0)
        self.assertEqual((canvas.pan.x(), canvas.pan.y()), (0.0, 0.0))

    def test_pasting_two_extra_large_shapes_in_the_designer(self):
        dialog = slotdesigner.SlotDesignerDialog(
            {"name": "XXL", "strokes": [], "slotlets": []})
        self.addCleanup(dialog.deleteLater)
        canvas = dialog.canvas
        canvas.resize(420, 420)
        dialog.paste_menu.aboutToShow.emit()
        labels = [a.text().strip() for a in dialog.paste_menu.actions()]
        # Small (T1) is just a single slotlet, so it isn't on the paste menu.
        self.assertEqual(labels[:3], ["Medium (T2)", "Large (T3)",
                                      "Extra Large (T4)"])
        self.assertNotIn("Small (T1)", labels)
        xl_action = next(a for a in dialog.paste_menu.actions()
                         if "Extra Large (T4)" in a.text())
        xl_action.trigger()
        self.assertIsNotNone(dialog.active_paste)
        self.assertIsNotNone(canvas.paste_shape)
        self.assertTrue(dialog.paste_bar.isVisibleTo(dialog))
        self.assertFalse(dialog.line_btn.isEnabled())
        self.assertIn("Extra Large", dialog.paste_label.text())
        canvas.set_view(0.05, QPointF(0, 0))
        # A ghost of the shape follows the mouse without drawing yet.
        hover = QMouseEvent(QEvent.MouseMove, canvas._at([0, 0]).toPoint(),
                            Qt.NoButton, Qt.NoButton, Qt.NoModifier)
        QApplication.sendEvent(canvas, hover)
        self.assertEqual(canvas._paste_at, [0, 0])
        self.assertTrue(canvas.grab().toImage().size().isValid())
        self.assertEqual(canvas.shape_data()["slotlets"], [])
        QTest.mouseClick(canvas, Qt.LeftButton,
                         pos=canvas._at([0, 0]).toPoint())
        self.assertEqual(len(canvas.slotlets), 8)
        self.assertEqual(len(canvas.fits[4]), 1)
        self.assertTrue(canvas.fits_defined)
        self.assertTrue(dialog.fits_defined)
        # A second click stamps a second Extra Large shape beside the first.
        QTest.mouseClick(canvas, Qt.LeftButton,
                         pos=canvas._at([80, 0]).toPoint())
        self.assertEqual(len(canvas.slotlets), 16)
        self.assertEqual(len(canvas.fits[4]), 2)
        self.assertEqual(len(canvas.fits[3]), 4)
        self.assertEqual(len(canvas.fits[2]), 8)
        self.assertEqual(len(canvas.fits[1]), 16)
        data = dialog.slot_data()
        self.assertEqual(len(data["strokes"]), 14)
        self.assertEqual(len(data["fits"]["t4"]), 2)
        self.assertNotIn("fits", dialog.canvas.shape_data())
        # Still pasting: right-click stops pasting and changes nothing.
        QTest.mouseClick(canvas, Qt.RightButton,
                         pos=canvas._at([100, 100]).toPoint())
        self.assertIsNone(canvas.paste_shape)
        self.assertIsNone(dialog.active_paste)
        self.assertFalse(dialog.paste_bar.isVisibleTo(dialog))
        self.assertTrue(dialog.line_btn.isEnabled())
        self.assertEqual(len(canvas.slotlets), 16)

    def xl_canvas(self):
        dialog = slotdesigner.SlotDesignerDialog(
            {"name": "XL", "strokes": [], "slotlets": []})
        self.addCleanup(dialog.deleteLater)
        dialog.canvas.resize(420, 420)
        dialog.canvas.start_paste(core.slot_shapes()[-1])
        dialog.canvas.paste_at([0, 0])
        dialog.canvas.stop_paste()
        dialog.canvas.fit_view()
        return dialog, dialog.canvas

    def test_pasting_shows_only_the_lines_until_you_choose_fits(self):
        dialog, canvas = self.xl_canvas()
        with mock.patch.object(canvas, "_paint_fit_group") as spot:
            canvas.grab()
            spot.assert_not_called()
            dialog.choose_fits_size(4)
            canvas.grab()
            spot.assert_called()

    def test_one_line_can_be_deleted_at_a_time(self):
        dialog, canvas = self.xl_canvas()
        dialog.delete_line_btn.click()
        # The top left line, with its two slotlets and the fits they made.
        QTest.mouseClick(canvas, Qt.LeftButton,
                         pos=canvas._at([5, 0]).toPoint())
        self.assertEqual(len(canvas.strokes), 6)
        self.assertNotIn([[0, 0], [18, 0]], canvas.strokes)
        self.assertEqual(len(canvas.slotlets), 6)
        self.assertEqual(len(canvas.fits[4]), 0)
        self.assertEqual(len(canvas.fits[2]), 3)
        # Empty space deletes nothing and draws nothing.
        QTest.mouseClick(canvas, Qt.LeftButton,
                         pos=canvas._at([30, 5]).toPoint())
        self.assertEqual(len(canvas.strokes), 6)
        # A right-click does it too, without picking the button first.
        dialog.line_btn.click()
        QTest.mouseClick(canvas, Qt.RightButton,
                         pos=canvas._at([30, 17]).toPoint())
        self.assertNotIn([[9, 17], [56, 17]], canvas.strokes)
        self.assertEqual(len(canvas.slotlets), 6)

    def test_a_line_sharing_a_slotlet_leaves_it_there(self):
        canvas = slotdesigner.SlotCanvas(
            [[[0, 0], [4, 0]], [[4, 0], [4, 4]]], [[0, 0], [4, 0]])
        canvas.resize(360, 360)
        canvas.delete_line(0)
        self.assertEqual(canvas.slotlets, [[4, 0]])

    def test_paste_menu_lists_own_slot_types_and_switches_modes(self):
        own = [{"id": "twin_port", "name": "Twin Port",
                "strokes": [[[1, 1], [7, 1]]], "slotlets": [[4, 1]]}]
        dialog = slotdesigner.SlotDesignerDialog(
            {"id": "mine", "name": "Mine", "strokes": [], "slotlets": []},
            slot_types=own)
        self.addCleanup(dialog.deleteLater)
        dialog.paste_menu.aboutToShow.emit()
        labels = [a.text().strip() for a in dialog.paste_menu.actions()]
        self.assertIn("Twin Port (your slot)", labels)
        canvas = dialog.canvas
        canvas.resize(360, 360)
        dialog.start_paste(core.slot_shapes(own)[-1])
        QTest.mouseClick(canvas, Qt.LeftButton,
                         pos=canvas._at([0, 0]).toPoint())
        self.assertEqual(canvas.strokes[-1], [[0, 0], [6, 0]])
        self.assertEqual(canvas.slotlets, [[3, 0]])
        # The pasted shape had no fit spots, so none were added.
        self.assertFalse(canvas.fits_defined)
        self.assertNotIn("fits", dialog.slot_data())
        # Esc stops pasting.
        QTest.keyClick(canvas, Qt.Key_Escape)
        self.assertIsNone(canvas.paste_shape)
        self.assertIsNone(dialog.active_paste)
        self.assertFalse(dialog.paste_bar.isVisibleTo(dialog))
        # Choosing a fit size stops pasting, and pasting stops fit choosing.
        dialog.start_paste(core.slot_shapes()[0])
        dialog.choose_fits_size(1)
        self.assertIsNone(canvas.paste_shape)
        self.assertFalse(dialog.paste_bar.isVisibleTo(dialog))
        self.assertEqual(dialog.active_tier, 1)
        dialog.start_paste(core.slot_shapes()[0])
        self.assertIsNone(dialog.active_tier)
        self.assertFalse(dialog.fits_bar.isVisibleTo(dialog))
        self.assertIsNotNone(canvas.paste_shape)
        dialog.done_paste_btn.click()
        self.assertIsNone(canvas.paste_shape)
        self.assertFalse(dialog.paste_bar.isVisibleTo(dialog))
        self.assertTrue(dialog.line_btn.isEnabled())

    def test_big_slot_drawings_fit_their_preview_and_tile_icon(self):
        shapes = {shape["id"]: shape for shape in core.slot_shapes()}
        two = core.merge_slot_shape(
            core.merge_slot_shape({}, shapes["t4"], at=[0, 0]),
            shapes["t4"], at=[80, 0])
        pixmap = slotdesigner.slot_preview_pixmap(
            {"id": "xxl", "name": "XXL", **two})
        self.assertFalse(pixmap.isNull())
        image = pixmap.toImage()
        # The pad border is around the edge; the pasted drawing is inside.
        painted = 0
        for y in range(18, 46):
            for x in range(4, 60):
                color = image.pixelColor(x, y)
                if (color.blue() > 150 and color.green() > 110
                        and color.red() < 200):
                    painted += 1
        self.assertGreater(painted, 10)
        preview = slotdesigner.SlotPreview()
        preview.resize(260, 160)
        preview.set_shape(two["strokes"], two["slotlets"])
        self.assertTrue(preview.grab().toImage().size().isValid())

    def test_a_slot_type_saved_with_fits_loads_them_back(self):
        dialog = slotdesigner.SlotDesignerDialog({
            "id": "pad", "name": "Pad", "strokes": [],
            "slotlets": [[1, 1], [7, 1], [1, 7], [7, 7]],
            "fits": {"t2": [[[1, 1], [7, 1]]],
                     "t3": [], "t4": [], "t1": []}})
        self.addCleanup(dialog.deleteLater)
        self.assertTrue(dialog.fits_defined)
        self.assertEqual(dialog.canvas.fits[2], [[[1, 1], [7, 1]]])
        self.assertEqual(dialog.slot_data()["fits"]["t2"],
                         [[[1, 1], [7, 1]]])
        new = slotdesigner.SlotDesignerDialog()
        self.addCleanup(new.deleteLater)
        self.assertEqual(new.fits_button.text(), "Choose where this slot fits")
        self.assertFalse(hasattr(new, "name_edit"))
        # Dropping a slotlet from the drawing drops spots that used it.
        dialog.canvas._toggle_slotlet([1, 1])
        self.assertEqual(dialog.canvas.fits[2], [])

    def test_a_game_slot_can_only_have_its_spots_turned_on_and_off(self):
        shape = core.GAME_SLOTS["t3"]["shape"]
        dialog = slotdesigner.SlotDesignerDialog({
            **shape, "id": "t3", "name": "Large (T3)", "changed": True,
            "spots": shape["fits"]})
        self.addCleanup(dialog.deleteLater)
        words = [button.text() for button in
                 dialog.findChildren(interface.QPushButton)
                 if not button.isHidden()]
        for gone in ("Straight Line", "Curved Line", "Delete Line", "Clear",
                     "Paste Shape", "Delete Slot"):
            self.assertNotIn(gone, words)
        self.assertIn("Back to Normal", words)
        sizes = [a.text() for a in dialog.fits_menu.actions()]
        self.assertFalse(any("T4" in size for size in sizes))
        canvas = dialog.canvas
        canvas.resize(360, 360)
        canvas.fit_view()
        point = canvas.slotlets[0]
        pos = canvas._at(point).toPoint()
        for button in (Qt.RightButton, Qt.LeftButton):
            QTest.mouseClick(canvas, button, pos=pos)
        QTest.mouseMove(canvas, pos + QPointF(60, 60).toPoint())
        self.assertEqual(canvas.shape_data(), {
            "strokes": shape["strokes"], "slotlets": shape["slotlets"]})
        # One click picks the whole place a Medium item takes.
        dialog.choose_fits_size(2)
        QTest.mouseClick(canvas, Qt.LeftButton, pos=pos)
        left = dialog.slot_data()["fits"]["t2"]
        self.assertEqual(len(left), 1)
        self.assertNotIn(point, left[0])
        QTest.mouseClick(canvas, Qt.LeftButton, pos=pos)
        self.assertCountEqual(dialog.slot_data()["fits"]["t2"],
                              shape["fits"]["t2"])
        # The middle of a place works as well as its ends.
        spot = shape["fits"]["t2"][0]
        middle = (canvas._at(spot[0]) + canvas._at(spot[1])) / 2
        QTest.mouseClick(canvas, Qt.LeftButton, pos=middle.toPoint())
        self.assertNotIn(spot, dialog.slot_data()["fits"]["t2"])

    def test_a_game_slot_is_shown_whole_when_it_opens(self):
        shape = core.GAME_SLOTS["t4"]["shape"]
        dialog = slotdesigner.SlotDesignerDialog({
            **shape, "id": "t4", "name": "Extra Large (T4)",
            "changed": False, "spots": shape["fits"]})
        self.addCleanup(dialog.deleteLater)
        dialog.show()
        interface.QApplication.processEvents()
        room = dialog.canvas.rect()
        for point in dialog.canvas.slotlets:
            self.assertTrue(room.contains(dialog.canvas._at(point).toPoint()))

    def test_custom_slot_types_can_be_picked_for_ios(self):
        slots = [{"id": "twin_port", "name": "Twin Port",
                  "strokes": [], "slotlets": []}]
        dialog = features.FeaturesDialog(
            connectors=[[0, 0, 0, 0, 0, 0, "1"]], slot_types=slots)
        window, id_edit, slot_combo = dialog._build_edit_io_dialog(0)
        self.assertIn("twin_port", [slot_combo.itemData(i)
                                    for i in range(slot_combo.count())])
        self.assertEqual(
            slot_combo.itemText(slot_combo.findData("twin_port")),
            "Twin Port")
        editor = dialog.node_editor
        editor.set_ios([{"id": "1", "type": "twin_port"}])
        node = editor.add_node_at("io", QPointF(0, 0))
        self.assertEqual({p.name for p in node.ports if p.isVisible()},
                         {"exec", "number", "list"})


class LogicEditorTests(unittest.TestCase):
    IOS = [{"id": "1", "type": "cable_plug"}, {"id": "2", "type": "cable_plug"}]

    def make(self, graph=None, ios=IOS, items=()):
        editor = nodegraph.NodeGraphDialog(graph, ios=ios, items=items)
        self.addCleanup(editor.deleteLater)
        return editor

    def test_the_old_power_nodes_become_io_nodes(self):
        editor = self.make({"nodes": [
            {"id": 1, "kind": "event", "event": "tick"},
            {"id": 2, "kind": "output_io", "io_id": "2", "io_mode": "output",
             "amount_type": "int", "amount_value": "7"},
            {"id": 3, "kind": "input_io", "io_id": "1", "amount_type": "int"},
            {"id": 4, "kind": "if"}, {"id": 5, "kind": "cmp"}],
            "edges": [{"from": [1, "exec"], "to": [2, "exec"]},
                      {"from": [2, "exec"], "to": [4, "exec"]},
                      {"from": [3, "value"], "to": [5, "a"]}]})
        saved = editor.to_graph()
        nodes = {item["id"]: item for item in saved["nodes"]}
        self.assertEqual(nodes[2]["kind"], "io")
        self.assertEqual((nodes[2]["io_id"], nodes[2]["io_mode"]),
                         ("2", "output"))
        self.assertEqual((nodes[3]["kind"], nodes[3]["io_id"]), ("io", "1"))
        # The amount that was typed in the node is now a Value wired into it.
        amount, = [edge["from"] for edge in saved["edges"]
                   if edge["to"] == [2, "amount"]]
        self.assertEqual((nodes[amount[0]]["const_type"],
                          nodes[amount[0]]["const_value"]), ("number", "7"))
        self.assertEqual((len(nodes), len(saved["edges"])), (6, 4))
        again = self.make(saved).to_graph()
        self.assertEqual(len(again["nodes"]), 6)
        kinds = [e["kind"] for _g, group in nodegraph.CATALOG for e in group]
        self.assertEqual(kinds.count("io"), 1)
        self.assertFalse({"input_io", "output_io"} & set(kinds))

    def test_an_io_node_only_shows_what_its_io_type_offers(self):
        editor = self.make()
        node = editor.add_node_at("io", QPointF(0, 0))
        self.assertEqual({p.name for p in node.ports if p.isVisible()},
                         {"exec", "amount", "mode", "generated",
                          "consumed", "stored"})
        # Power available is no longer a built-in pin on the IO node.
        self.assertFalse(node.port("value", False).isVisible())
        self.assertFalse([p for p in node.proxies
                          if isinstance(p.widget(), QLineEdit)])
        # Unknown slot types act like a cable plug; storage slots show
        # their own pins instead.
        editor.set_ios([{"id": "1", "type": "something_new"}])
        self.assertEqual({p.name for p in node.ports if p.isVisible()},
                         {"exec", "amount", "mode", "generated",
                          "consumed", "stored"})
        editor.set_ios([{"id": "2", "type": "t3"}])
        node._select_io("2")
        self.assertEqual({p.name for p in node.ports if p.isVisible()},
                         {"exec", "number", "list"})
        editor.set_ios(self.IOS)
        self.assertFalse(node.port("value", False).isVisible())

    def test_a_cable_plug_io_can_take_its_mode_from_a_number(self):
        editor = self.make(ios=[{"id": "1", "type": "cable_plug"}])
        io = editor.add_node_at("io", QPointF(0, 0))
        self.assertTrue(io.port("mode", True).isVisible())
        self.assertEqual(io.pin_kind(io.port("mode", True)), "number")
        self.assertEqual(io.port("mode", True).label,
                         "Mode (1 give, 2 take)")
        self.assertEqual(
            {p.name for p in io.ports if p.is_input and p.isVisible()},
            {"exec", "amount", "mode"})
        editor.set_ios([{"id": "2", "type": "t2"}])
        io._select_io("2")
        self.assertFalse(io.port("mode", True).isVisible())
        editor.set_ios([{"id": "1", "type": "cable_plug"}])
        io._select_io("1")
        self.assertTrue(io.port("mode", True).isVisible())
        # The give/take dropdown is gone; one IO dropdown stays.
        self.assertFalse(hasattr(io, "mode_combo"))
        self.assertIsNotNone(io.io_combo)
        self.assertEqual(io.control_data(), {"io_id": "1"})
        outputs = {p.name: p for p in io.ports
                   if not p.is_input and p.isVisible() and p.name != "exec"}
        self.assertEqual(set(outputs), {"generated", "consumed", "stored"})
        self.assertEqual(outputs["generated"].label, "Power generated")
        self.assertEqual(outputs["consumed"].label, "Power consumed")
        self.assertEqual(outputs["stored"].label, "Power stored")
        self.assertEqual(io.pin_kind(outputs["generated"]), "number")

    def board(self, ids=("1", "2", "3")):
        editor = self.make(ios=[{"id": n, "type": "cable_plug"} for n in ids])
        return editor, editor.add_node_at("board", QPointF(0, 0))

    def test_a_board_grows_and_shrinks_with_its_buttons(self):
        editor, board = self.board()
        self.assertEqual(board.ports, [])
        self.assertEqual(len(board.board_combos), 2)
        self.assertFalse(board.fewer_button.isEnabled())
        height = board.height
        board.more_button.click()
        board.more_button.click()
        # Three IOs and the slot the item sits on is all there is to link.
        self.assertEqual(len(board.board_combos), 4)
        self.assertFalse(board.more_button.isEnabled())
        self.assertGreater(board.height, height)
        board.fewer_button.click()
        self.assertEqual(len(board.board_combos), 3)
        editor.undo()
        again = next(n for n in editor._nodes.values() if n.kind == "board")
        self.assertEqual(len(again.board_combos), 4)

    def test_a_board_offers_every_io_and_never_the_same_one_twice(self):
        _editor, board = self.board()
        first, second = board.board_combos
        offered = [first.itemData(n) for n in range(first.count())]
        self.assertEqual(offered, ["", "1", "2", "3", "base"])
        first.setCurrentIndex(first.findData("2"))
        self.assertFalse(
            second.model().item(second.findData("2")).isEnabled())
        first.setCurrentIndex(first.findData("3"))
        self.assertTrue(second.model().item(second.findData("2")).isEnabled())

    def test_a_board_is_for_power_and_storage_is_grayed_out(self):
        _editor, board = self.board()
        kinds = board.board_type_combo
        self.assertEqual(kinds.currentData(), "power")
        self.assertFalse(
            kinds.model().item(kinds.findData("storage")).isEnabled())

    def test_a_board_is_saved_and_opened_again(self):
        editor, board = self.board()
        for combo, io_id in zip(board.board_combos, ("3", "base")):
            combo.setCurrentIndex(combo.findData(io_id))
        graph = editor.to_graph()
        saved = next(n for n in graph["nodes"] if n["kind"] == "board")
        self.assertEqual((saved["board_type"], saved["ios"]),
                         ("power", ["3", "base"]))
        editor.load_graph(graph)
        self.assertEqual(editor.to_graph(), graph)
        # An IO that was removed is still named, so it can be found.
        editor.set_ios([{"id": "1", "type": "t2"}])
        board = next(n for n in editor._nodes.values() if n.kind == "board")
        self.assertIn("not on this item", board.board_combos[0].currentText())
        self.assertEqual(editor.to_graph(), graph)

    def test_an_unfinished_board_says_so_even_without_ios(self):
        for ids in ((), ("1", "2")):
            editor, _board = self.board(ids)
            editor.try_accept()
            self.assertIn("Link", editor.status.text())

    def test_box_selecting_nodes_with_the_mouse(self):
        editor = self.make()
        editor.show()
        APP.processEvents()
        use = next(n for n in editor._nodes.values() if n.kind == "event")
        use.setPos(0, 0)
        value = editor.add_node_at("constant", QPointF(300, 0))
        sums = editor.add_node_at("math", QPointF(0, 250))
        editor.view.centerOn(150, 150)
        APP.processEvents()
        before = {n.node_id: n.pos() for n in editor._nodes.values()}
        view = editor.view
        viewport = view.viewport()
        start = view.mapFromScene(QPointF(-60, -60))
        middle = view.mapFromScene(QPointF(150, 150))
        end = view.mapFromScene(QPointF(380, 420))
        QTest.mousePress(viewport, Qt.LeftButton, Qt.NoModifier, start)
        APP.processEvents()
        self.assertIsNotNone(view._band)
        QTest.mouseMove(viewport, middle)
        APP.processEvents()
        QTest.mouseMove(viewport, end)
        APP.processEvents()
        QTest.mouseRelease(viewport, Qt.LeftButton, Qt.NoModifier, end)
        APP.processEvents()
        self.assertIsNone(view._band)
        selected = {item.node_id for item in view.scene_.selectedItems()
                    if isinstance(item, nodegraph.NodeItem)}
        self.assertEqual(selected, {use.node_id, value.node_id,
                                    sums.node_id})
        self.assertEqual({n.node_id: n.pos() for n in editor._nodes.values()},
                         before)

    def test_undo_and_redo_with_ctrl_z_and_ctrl_y(self):
        editor = self.make()
        editor.show()
        APP.processEvents()
        editor.view.setFocus()
        start = editor.to_graph()
        added = editor.add_node_at("math", QPointF(120, 90))
        self.assertEqual(len(editor.to_graph()["nodes"]), 2)
        QTest.keyClick(editor.view, Qt.Key_Z, Qt.ControlModifier)
        APP.processEvents()
        self.assertEqual(editor.to_graph(), start)
        QTest.keyClick(editor.view, Qt.Key_Y, Qt.ControlModifier)
        APP.processEvents()
        self.assertEqual(len(editor.to_graph()["nodes"]), 2)
        # Deleting a node can be undone and redone too.
        math = next(n for n in editor._nodes.values() if n.kind == "math")
        editor.delete_node(math)
        self.assertEqual(len(editor.to_graph()["nodes"]), 1)
        editor.undo()
        self.assertEqual(len(editor.to_graph()["nodes"]), 2)
        editor.redo()
        self.assertEqual(len(editor.to_graph()["nodes"]), 1)

    def test_undo_and_redo_wires_and_control_changes(self):
        editor = self.make({"nodes": [
            {"id": 1, "kind": "event", "event": "tick"},
            {"id": 2, "kind": "if"}], "edges": []})
        value = editor.add_node_at("constant", QPointF(-100, 100))
        check = next(n for n in editor._nodes.values() if n.kind == "if")
        self.assertTrue(nodegraph.connect(
            value.port("value", False), check.port("cond", True)))
        editor.record()
        self.assertEqual(len(editor.to_graph()["edges"]), 1)
        editor.undo()
        self.assertEqual(editor.to_graph()["edges"], [])
        editor.redo()
        self.assertEqual(len(editor.to_graph()["edges"]), 1)
        # Changing a control box is one undo step.
        constant = next(n for n in editor._nodes.values()
                        if n.kind == "constant")
        constant.value_edit.setText("7")
        constant.value_edit.editingFinished.emit()
        saved = {n["id"]: n for n in editor.to_graph()["nodes"]}
        self.assertEqual(saved[constant.node_id]["const_value"], "7")
        editor.undo()
        restored = next(n for n in editor._nodes.values()
                        if n.kind == "constant")
        self.assertEqual(restored.value_edit.text(), "1")

    def test_wires_survive_opening_an_io_node_before_its_ios_are_known(self):
        editor = self.make({"nodes": [
            {"id": 1, "kind": "event", "event": "tick"},
            {"id": 2, "kind": "io", "io_id": "1"}],
            "edges": [{"from": [1, "exec"], "to": [2, "exec"]}]}, ios=[])
        editor.set_ios(self.IOS)
        self.assertEqual(len(editor.to_graph()["edges"]), 1)

    def test_a_wire_reaches_its_pin_without_going_behind_the_node(self):
        editor = self.make()
        use = next(iter(editor._nodes.values()))
        use.setPos(0, 0)
        for x, y in ((400, -120), (400, 200), (260, 0)):
            node = editor.add_node_at("io", QPointF(0, 0))
            node.setPos(x, y)
            target = node.port("exec", True)
            self.assertTrue(nodegraph.connect(use.port("exec", False), target))
            edge = target.edges[0]
            edge.refresh()
            path, pin = edge.path(), target.scene_center()
            self.assertEqual(path.pointAtPercent(1), pin)
            self.assertLessEqual(
                max(path.pointAtPercent(i / 50).x() for i in range(51)),
                pin.x() + 0.01)

    def test_a_toggle_node_saves_with_its_wires(self):
        editor = self.make()
        use = next(iter(editor._nodes.values()))
        toggle = editor.add_node_at("toggle", QPointF(300, 0))
        check = editor.add_node_at("if", QPointF(600, 0))
        self.assertTrue(nodegraph.connect(use.port("exec", False),
                                          toggle.port("exec", True)))
        self.assertTrue(nodegraph.connect(toggle.port("value", False),
                                          check.port("cond", True)))
        again = self.make(editor.to_graph()).to_graph()
        self.assertIn("toggle", [item["kind"] for item in again["nodes"]])
        self.assertEqual(len(again["edges"]), 2)

    def wired(self):
        """An editor on screen with On Use wired to a Toggle."""
        editor = self.make()
        editor.resize(1000, 700)
        editor.show()
        use = next(iter(editor._nodes.values()))
        use.setPos(0, 0)
        toggle = editor.add_node_at("toggle", QPointF(0, 0))
        toggle.setPos(350, 60)
        out, into = use.port("exec", False), toggle.port("exec", True)
        self.assertTrue(nodegraph.connect(out, into))
        out.edges[0].refresh()
        editor.view.centerOn(290, 60)
        return editor, out, into

    def drag(self, view, start, end):
        QTest.mousePress(view.viewport(), Qt.LeftButton, pos=start)
        QTest.mouseMove(view.viewport(), end)
        QTest.mouseRelease(view.viewport(), Qt.LeftButton, pos=end)

    def test_pulling_a_wire_off_its_pin_removes_it(self):
        editor, out, into = self.wired()
        view = editor.view
        pin = view.mapFromScene(into.scene_center())
        self.drag(view, pin, pin)               # Let go on the same pin.
        self.assertEqual(len(editor.to_graph()["edges"]), 1)
        self.drag(view, pin, view.mapFromScene(QPointF(290, 260)))
        self.assertEqual(editor.to_graph()["edges"], [])
        self.assertEqual((out.edges, into.edges), ([], []))

    def test_right_clicking_a_wire_or_pin_offers_to_remove_it(self):
        for spot in ("wire", "pin"):
            with self.subTest(spot=spot):
                editor, out, into = self.wired()
                view = editor.view
                place = view.mapFromScene(
                    out.edges[0].path().pointAtPercent(0.5) + QPointF(0, 4)
                    if spot == "wire" else into.scene_center())
                shown = []

                class Menu(QMenu):
                    def exec(self, *_args):     # A real one would wait.
                        shown.extend(a.text() for a in self.actions())
                        self.actions()[0].trigger()

                with mock.patch.object(nodegraph, "QMenu", Menu):
                    view.contextMenuEvent(QContextMenuEvent(
                        QContextMenuEvent.Mouse, place,
                        view.viewport().mapToGlobal(place)))
                self.assertEqual(shown[0], "Remove wire")
                self.assertEqual(editor.to_graph()["edges"], [])

    def test_an_if_has_a_bool_a_true_and_a_false_in_and_one_out(self):
        editor = self.make()
        check = editor.add_node_at("if", QPointF(0, 0))
        self.assertEqual([(p.name, p.is_input) for p in check.ports],
                         [("cond", True), ("true", True), ("false", True),
                          ("any", False)])

    def test_the_any_pins_become_what_is_plugged_in(self):
        editor = self.make()
        use = next(iter(editor._nodes.values()))
        add = lambda kind: editor.add_node_at(kind, QPointF(0, 0))
        first, second, gone, value, sums = map(
            add, ("if", "if", "destroy", "constant", "math"))
        into, out = first.port("true", True), first.port("any", False)
        self.assertTrue(nodegraph.connect(out, second.port("true", True)))
        # White arrows go through both Ifs...
        self.assertTrue(nodegraph.connect(use.port("exec", False), into))
        self.assertTrue(second.port("any", False).is_exec)
        self.assertFalse(nodegraph.connect(second.port("any", False),
                                           sums.port("a", True)))
        self.assertTrue(nodegraph.connect(second.port("any", False),
                                          gone.port("exec", True)))
        # ...and a number can't replace them while an action waits behind.
        number = value.port("value", False)
        self.assertFalse(nodegraph.connect(number, into))
        nodegraph.disconnect(gone.port("exec", True).edges[0])
        self.assertTrue(nodegraph.connect(number, into))
        self.assertFalse(second.port("any", False).is_exec)
        self.assertEqual(second.port("any", False).color(), number.color())
        self.assertTrue(nodegraph.connect(second.port("any", False),
                                          sums.port("a", True)))
        self.assertFalse(nodegraph.connect(second.port("any", False),
                                           gone.port("exec", True)))

    def test_an_open_list_is_in_front_of_other_boxes_and_nodes(self):
        editor = self.make()
        editor.resize(1000, 700)
        editor.show()
        node = editor.add_node_at("io", QPointF(0, 0))
        node.setPos(0, 0)
        below = editor.add_node_at("constant", QPointF(0, 0))
        below.setPos(0, node.height + 4)
        scene = editor.view.scene_
        APP.processEvents()             # Settle first: focus closes lists.
        for combo in (node.io_combo,):
            combo.showPopup()
            popup, = combo.graphicsProxyWidget().childItems()
            area = popup.sceneBoundingRect()
            for part in (0.2, 0.5, 0.8):
                top = scene.items(QPointF(
                    area.center().x(), area.top() + area.height() * part))[0]
                self.assertEqual(top, popup)
            combo.hidePopup()
            APP.processEvents()
        self.assertEqual(node.zValue(), below.zValue())

    def test_both_sides_of_an_if_carry_the_same_sort_of_thing(self):
        editor = self.make()
        use = next(iter(editor._nodes.values()))
        check = editor.add_node_at("if", QPointF(0, 0))
        words = editor.add_node_at("constant", QPointF(0, 0))
        words.restore_controls({"const_type": "str", "const_value": "a"})
        value = words.port("value", False)
        self.assertTrue(nodegraph.connect(value, check.port("true", True)))
        self.assertFalse(nodegraph.connect(use.port("exec", False),
                                           check.port("false", True)))
        self.assertTrue(nodegraph.connect(value, check.port("false", True)))
        self.assertEqual(len(value.edges), 2)

    def test_several_ifs_saved_on_one_pin_open_as_a_chain(self):
        edge = lambda a, b, c, d: {"from": [a, b], "to": [c, d]}
        saved = self.make({"nodes": [
            {"id": 1, "kind": "event", "event": "use"},
            {"id": 2, "kind": "if", "y": 200}, {"id": 3, "kind": "if", "y": 0},
            {"id": 4, "kind": "constant", "const_type": "str",
             "const_value": "a"}],
            "edges": [edge(4, "value", 2, "any"), edge(4, "value", 3, "any"),
                      edge(2, "any", 1, "text"), edge(3, "any", 1, "text")],
        }).to_graph()
        self.assertCountEqual(saved["edges"], [
            edge(4, "value", 2, "true"), edge(4, "value", 3, "true"),
            edge(2, "any", 3, "false"), edge(3, "any", 1, "text")])

    def test_a_lock_node_can_be_added_wired_and_opened_again(self):
        editor = self.make()
        lock = editor.add_node_at("lock", QPointF(0, 0))
        use = next(n for n in editor._nodes.values() if n.kind == "event")
        self.assertTrue(nodegraph.connect(use.port("exec", False),
                                          lock.port("exec", True)))
        again = self.make(editor.to_graph())
        self.assertIn("lock", [n.kind for n in again._nodes.values()])
        self.assertIsNotNone(lock.port("value", False))

    def test_a_toggle_starts_off_unless_you_pick_on(self):
        editor = self.make()
        switch = editor.add_node_at("toggle", QPointF(0, 0))
        self.assertEqual(switch.control_data(),
                         {"starts_on": False, "save_state": True})
        switch.start_combo.setCurrentIndex(
            switch.start_combo.findData(True))
        switch.save_check.setChecked(False)
        again = self.make(editor.to_graph())
        switch = next(n for n in again._nodes.values() if n.kind == "toggle")
        self.assertEqual(switch.control_data(),
                         {"starts_on": True, "save_state": False})

    def test_not_has_no_b_pin(self):
        editor = self.make()
        gate = editor.add_node_at("bool", QPointF(0, 0))
        switch = editor.add_node_at("toggle", QPointF(0, 0))
        b = gate.port("b", True)
        pick = lambda op: gate.op_combo.setCurrentIndex(
            gate.op_combo.findData(op))
        for op in ("and", "or", "xor"):
            pick(op)
            self.assertTrue(b.isVisible())
        nodegraph.connect(switch.port("value", False), b)
        old = editor.to_graph()
        pick("not")
        self.assertFalse(b.isVisible())
        self.assertEqual(editor.to_graph()["edges"], [])
        # Also when opening an item saved with something still plugged in.
        for saved in old["nodes"]:
            if saved["kind"] == "bool":
                saved["op"] = "not"
        again = self.make(old)
        gate = next(n for n in again._nodes.values() if n.kind == "bool")
        self.assertFalse(gate.port("b", True).isVisible())
        self.assertEqual(again.to_graph()["edges"], [])

    def test_variable_nodes_save_and_change_their_pin_kind(self):
        editor = self.make()
        setter = editor.add_node_at("setvar", QPointF(0, 0))
        getter = editor.add_node_at("getvar", QPointF(0, 0))
        self.assertEqual([(p.name, p.is_input) for p in setter.ports],
                         [("exec", True), ("value", True), ("exec", False)])
        self.assertEqual([(p.name, p.is_input) for p in getter.ports],
                         [("value", False)])
        self.assertEqual(setter.control_data(),
                         {"var_name": "", "var_type": "number"})
        self.assertEqual(getter.control_data(),
                         {"var_name": "", "var_type": "number"})
        setter.name_edit.setText("Count")
        getter.name_edit.setText("Ready")
        getter.var_type_combo.setCurrentIndex(
            getter.var_type_combo.findData("bool"))
        self.assertEqual(setter.control_data(),
                         {"var_name": "Count", "var_type": "number"})
        self.assertEqual(getter.control_data(),
                         {"var_name": "Ready", "var_type": "bool"})
        # Number pins are green, true/false pins are red.
        self.assertEqual(setter.pin_kind(setter.port("value", True)),
                         "number")
        self.assertEqual(setter.port("value", True).color().name(),
                         QColor(nodegraph.PIN_COLORS["number"]).name())
        self.assertEqual(getter.pin_kind(getter.port("value", False)), "bool")
        self.assertEqual(getter.port("value", False).color().name(),
                         QColor(nodegraph.PIN_COLORS["bool"]).name())
        saved = editor.to_graph()
        by_kind = {n["kind"]: n for n in saved["nodes"]}
        self.assertEqual((by_kind["setvar"]["var_name"],
                          by_kind["setvar"]["var_type"]), ("Count", "number"))
        self.assertEqual((by_kind["getvar"]["var_name"],
                          by_kind["getvar"]["var_type"]), ("Ready", "bool"))
        again = self.make(saved)
        setter = next(n for n in again._nodes.values() if n.kind == "setvar")
        getter = next(n for n in again._nodes.values() if n.kind == "getvar")
        self.assertEqual(setter.name_edit.text(), "Count")
        self.assertEqual(setter.var_type_combo.currentData(), "number")
        self.assertEqual(getter.name_edit.text(), "Ready")
        self.assertEqual(getter.var_type_combo.currentData(), "bool")
        self.assertEqual(getter.pin_kind(getter.port("value", False)), "bool")

    def test_a_timer_node_has_a_seconds_box_and_pin(self):
        editor = self.make()
        timer = editor.add_node_at("timer", QPointF(0, 0))
        destroy = editor.add_node_at("destroy", QPointF(0, 0))
        self.assertEqual([(p.name, p.is_input) for p in timer.ports],
                         [("every", True), ("exec", False)])
        self.assertEqual(timer.control_data(), {"seconds": "5"})
        self.assertTrue(timer.port("exec", False).is_exec)
        box, = [proxy.widget() for proxy in timer.proxies]
        self.assertEqual([label.text() for label in box.findChildren(QLabel)],
                         ["Every", "seconds"])
        self.assertEqual(timer.seconds_edit.text(), "5")
        self.assertTrue(nodegraph.connect(timer.port("exec", False),
                                          destroy.port("exec", True)))
        timer.seconds_edit.setText("2.5")
        self.assertEqual(timer.control_data(), {"seconds": "2.5"})
        saved = editor.to_graph()
        node = next(n for n in saved["nodes"] if n["kind"] == "timer")
        self.assertEqual(node["seconds"], "2.5")
        self.assertEqual(saved["edges"], [
            {"from": [timer.node_id, "exec"],
             "to": [destroy.node_id, "exec"]}])
        again = self.make(saved)
        timer = next(n for n in again._nodes.values() if n.kind == "timer")
        self.assertEqual(timer.seconds_edit.text(), "2.5")
        self.assertEqual(timer.control_data(), {"seconds": "2.5"})
        self.assertEqual(len(again.to_graph()["edges"]), 1)

    def test_variables_and_a_timer_round_trip_through_the_editor(self):
        editor = self.make({
            "nodes": [
                {"id": 1, "kind": "event", "event": "use"},
                {"id": 2, "kind": "setvar", "var_name": "Count",
                 "var_type": "float"},
                {"id": 3, "kind": "math", "op": "add"},
                {"id": 4, "kind": "getvar", "var_name": "Count",
                 "var_type": "float"},
                {"id": 5, "kind": "constant", "const_type": "int",
                 "const_value": "1"},
                {"id": 6, "kind": "timer", "seconds": "2"},
                {"id": 7, "kind": "setvar", "var_name": "Ready",
                 "var_type": "bool"},
                {"id": 8, "kind": "constant", "const_type": "bool",
                 "const_value": "true"}],
            "edges": [
                {"from": [1, "exec"], "to": [2, "exec"]},
                {"from": [3, "value"], "to": [2, "value"]},
                {"from": [4, "value"], "to": [3, "a"]},
                {"from": [5, "value"], "to": [3, "b"]},
                {"from": [6, "exec"], "to": [7, "exec"]},
                {"from": [8, "value"], "to": [7, "value"]}]})
        saved = editor.to_graph()
        self.assertEqual(len(saved["nodes"]), 8)
        self.assertEqual(len(saved["edges"]), 6)
        editor.try_accept()
        self.assertEqual(editor.status.text(), "")
        self.assertIsNotNone(editor.graph)
        compiled = core.compile_logic_graph(saved)
        self.assertEqual(compiled["ops"][0]["set_var"], "AOYVar_count")
        self.assertEqual(compiled["tick_ops"][0]["timer"], "AOYTimer6")

    def test_a_value_node_can_be_an_item_picked_from_the_game(self):
        items = [
            {"name": "Astronium",
             "value": "/Game/Items/ItemTypes/Minables/Astronium"},
            {"name": "Resin",
             "value": "/Game/Items/ItemTypes/Compounds/Resin"}]
        editor = self.make(items=items)
        value = editor.add_node_at("constant", QPointF(0, 0))
        self.assertEqual(
            [value.type_combo.itemData(i)
             for i in range(value.type_combo.count())],
            ["number", "bool", "str", "key", "item"])
        value.type_combo.setCurrentIndex(value.type_combo.findData("item"))
        self.assertTrue(value.item_button.isVisible())
        self.assertFalse(value.value_edit.isVisible())

        def pick(dialog):
            listing = dialog.findChild(QListWidget)
            search = dialog.findChild(QLineEdit)
            search.setText("res")
            self.assertEqual([listing.item(i).isHidden()
                              for i in range(2)], [True, False])
            listing.setCurrentRow(1)
            return QDialog.Accepted

        with mock.patch.object(QDialog, "exec", pick):
            value.item_button.click()
        self.assertEqual(value.control_data(), {
            "const_type": "item",
            "const_value": "/Game/Items/ItemTypes/Compounds/Resin"})
        self.assertEqual(value.item_button.text(), "Resin")
        self.assertEqual(value.pin_kind(value.port("value", False)), "item")
        saved = editor.to_graph()
        node = next(n for n in saved["nodes"] if n["kind"] == "constant")
        self.assertEqual((node["const_type"], node["const_value"]),
                         ("item", "/Game/Items/ItemTypes/Compounds/Resin"))
        again = self.make(saved, items=items)
        node = next(n for n in again._nodes.values() if n.kind == "constant")
        self.assertEqual(node.type_combo.currentData(), "item")
        self.assertEqual(node.item_button.text(), "Resin")
        self.assertEqual(node.const_value,
                         "/Game/Items/ItemTypes/Compounds/Resin")

    def test_list_nodes_count_and_pick_items_from_a_storage_slot(self):
        editor = self.make(ios=[{"id": "1", "type": "t1"}])
        count = editor.add_node_at("list_count", QPointF(0, 0))
        self.assertEqual(count.pin_kind(count.port("value", False)), "number")
        self.assertEqual(count.pin_kind(count.port("list", True)), "list")
        pick = editor.add_node_at("list_item", QPointF(0, 0))
        self.assertEqual(pick.pin_kind(pick.port("value", False)), "item")
        self.assertEqual(pick.pin_kind(pick.port("list", True)), "list")
        self.assertEqual(pick.pin_kind(pick.port("number", True)), "number")
        io = editor.add_node_at("io", QPointF(0, 0))
        self.assertTrue(nodegraph.connect(io.port("list", False),
                                          pick.port("list", True)))
        saved = editor.to_graph()
        self.assertEqual(
            sorted(n["kind"] for n in saved["nodes"]),
            ["event", "io", "list_count", "list_item"])
        compiled = nodegraph.compile_graph(saved, [{"id": "1", "type": "t1"}])
        self.assertEqual(compiled["ops"], [])

    def test_storage_io_node_has_actions_and_item_pins(self):
        ios = [{"id": "1", "type": "t2"}]
        editor = self.make(ios=ios)
        io = editor.add_node_at("io", QPointF(0, 0))
        self.assertEqual(io.current_io_id(), "1")
        visible = {p.name for p in io.ports if p.isVisible()}
        self.assertEqual(visible, {"exec", "number", "list"})
        self.assertFalse(io.port("item", True).isVisible())
        self.assertEqual(io.pin_kind(io.port("item", True)), "item")
        self.assertEqual(io.pin_kind(io.port("number", True)), "number")
        self.assertEqual(io.pin_kind(io.port("list", False)), "list")
        self.assertEqual(io.control_data(),
                         {"io_id": "1", "io_action": "remove"})
        io.action_combo.setCurrentIndex(io.action_combo.findData("modify"))
        self.assertFalse(io.port("item", True).isVisible())
        self.assertTrue(io.port("number", True).isVisible())
        io.action_combo.setCurrentIndex(io.action_combo.findData("add"))
        self.assertFalse(io.port("number", True).isVisible())
        self.assertTrue(io.port("item", True).isVisible())
        self.assertEqual(io.control_data(),
                         {"io_id": "1", "io_action": "add"})
        io.action_combo.setCurrentIndex(io.action_combo.findData("replace"))
        self.assertTrue(io.port("number", True).isVisible())
        self.assertTrue(io.port("item", True).isVisible())
        saved = editor.to_graph()
        node = next(n for n in saved["nodes"] if n["kind"] == "io")
        self.assertEqual((node["io_id"], node["io_action"]),
                         ("1", "replace"))
        again = self.make(saved, ios=ios)
        io = next(n for n in again._nodes.values() if n.kind == "io")
        self.assertEqual(io.action_combo.currentData(), "replace")
        self.assertTrue(io.port("number", True).isVisible())

    def test_numbers_are_one_cable_and_list_item_cables_exist(self):
        editor = self.make()
        value = editor.add_node_at("constant", QPointF(0, 0))
        self.assertEqual(
            [value.type_combo.itemData(i)
             for i in range(value.type_combo.count())],
            ["number", "bool", "str", "key", "item"])
        self.assertEqual(value.control_data(),
                         {"const_type": "number", "const_value": "1"})
        self.assertEqual(value.pin_kind(value.port("value", False)), "number")
        self.assertIn("list", nodegraph.PIN_COLORS)
        self.assertIn("item", nodegraph.PIN_COLORS)
        self.assertNotIn("int", nodegraph.PIN_COLORS)
        self.assertNotIn("float", nodegraph.PIN_COLORS)
        again = self.make({"nodes": [
            {"id": 1, "kind": "event", "event": "use"},
            {"id": 2, "kind": "constant", "const_type": "float",
             "const_value": "2.5"}], "edges": []})
        old = next(n for n in again._nodes.values() if n.kind == "constant")
        self.assertEqual(old.type_combo.currentData(), "number")
        self.assertEqual(old.pin_kind(old.port("value", False)), "number")

    def test_change_attribute_node_has_a_dropdown_and_a_text_box(self):
        editor = self.make()
        change = editor.add_node_at("setattr", QPointF(0, 0))
        self.assertEqual([(p.name, p.is_input) for p in change.ports],
                         [("exec", True), ("exec", False)])
        self.assertEqual(change.control_data(),
                         {"attribute": "title", "text": ""})
        self.assertEqual(
            [change.attr_combo.itemData(i)
             for i in range(change.attr_combo.count())],
            ["title", "description", "subtitle"])
        change.attr_combo.setCurrentIndex(
            change.attr_combo.findData("subtitle"))
        change.attr_edit.setText("Glows softly")
        self.assertEqual(change.control_data(),
                         {"attribute": "subtitle", "text": "Glows softly"})
        saved = editor.to_graph()
        node = next(n for n in saved["nodes"] if n["kind"] == "setattr")
        self.assertEqual((node["attribute"], node["text"]),
                         ("subtitle", "Glows softly"))
        again = self.make(saved)
        change = next(n for n in again._nodes.values()
                      if n.kind == "setattr")
        self.assertEqual(change.attr_combo.currentData(), "subtitle")
        self.assertEqual(change.attr_edit.text(), "Glows softly")
        self.assertEqual(change.control_data(),
                         {"attribute": "subtitle", "text": "Glows softly"})

    def test_a_value_pin_keeps_one_wire(self):
        editor = self.make()
        use = next(iter(editor._nodes.values()))
        one = editor.add_node_at("if", QPointF(0, 0))
        two = editor.add_node_at("if", QPointF(0, 0))
        text = use.port("text", True)
        for check in (one, two):
            self.assertTrue(nodegraph.connect(check.port("any", False), text))
        self.assertEqual([wire.source.node for wire in text.edges], [two])

    def test_several_white_arrows_can_lead_to_one_action(self):
        editor = self.make()
        use = next(iter(editor._nodes.values()))
        toggle = editor.add_node_at("toggle", QPointF(0, 0))
        gone = editor.add_node_at("destroy", QPointF(0, 0))
        for node in (use, toggle):
            nodegraph.connect(node.port("exec", False), gone.port("exec", True))
        self.assertEqual(len(gone.port("exec", True).edges), 2)

    def test_ifs_wired_in_a_circle_do_not_hang(self):
        editor = self.make()
        one = editor.add_node_at("if", QPointF(0, 0))
        two = editor.add_node_at("if", QPointF(0, 0))
        nodegraph.connect(one.port("any", False), two.port("true", True))
        nodegraph.connect(two.port("any", False), one.port("true", True))
        self.assertFalse(one.port("true", True).is_exec)

    def test_a_saved_white_arrow_if_still_opens(self):
        editor = self.make({"nodes": [
            {"id": 1, "kind": "event", "event": "use"},
            {"id": 2, "kind": "if"}, {"id": 3, "kind": "destroy"}],
            "edges": [{"from": [2, "exec"], "to": [3, "exec"]},
                      {"from": [1, "exec"], "to": [2, "exec"]}]})
        self.assertCountEqual(editor.to_graph()["edges"], [
            {"from": [1, "exec"], "to": [2, "true"]},
            {"from": [2, "any"], "to": [3, "exec"]}])

    def test_a_key_value_only_plugs_into_the_key_pin(self):
        editor = self.make()
        use = next(iter(editor._nodes.values()))
        value = editor.add_node_at("constant", QPointF(0, 0))
        value.restore_controls({"const_type": "key", "const_value": "G"})
        out = value.port("value", False)
        self.assertFalse(nodegraph.connect(out, use.port("text", True)))
        self.assertTrue(nodegraph.connect(out, use.port("key", True)))
        self.assertEqual(value.control_data(),
                         {"const_type": "key", "const_value": "G"})

    def test_any_key_or_mouse_button_can_be_chosen_by_pressing_it(self):
        button = nodegraph.KeyButton()
        self.addCleanup(button.deleteLater)
        button.show()
        for key, name in ((Qt.Key_G, "G"), (Qt.Key_5, "Five"),
                          (Qt.Key_Space, "SpaceBar"), (Qt.Key_Tab, "Tab"),
                          (Qt.Key_F7, "F7"), (Qt.Key_Left, "Left"),
                          (Qt.Key_Escape, "Escape")):
            button.click()
            QTest.keyClick(button, key)
            self.assertEqual(button.key(), name)
        for mouse, name in ((Qt.RightButton, "RightMouseButton"),
                            (Qt.MiddleButton, "MiddleMouseButton"),
                            (Qt.LeftButton, "LeftMouseButton")):
            button.click()
            QTest.mouseClick(button, mouse)
            self.assertEqual(button.key(), name)
        for name in nodegraph.QT_KEYS.values():
            self.assertIn(name, core.LOGIC_KEYS)

    def test_arrows_move_and_minus_and_equals_zoom(self):
        editor = self.make()
        editor.resize(900, 600)
        editor.show()
        view = editor.view
        view.setFocus()
        middle = lambda: view.mapToScene(view.viewport().rect().center())
        for key, axis, sign in ((Qt.Key_Right, "x", 1), (Qt.Key_Left, "x", -1),
                                (Qt.Key_Down, "y", 1), (Qt.Key_Up, "y", -1)):
            before = getattr(middle(), axis)()
            QTest.keyClick(view, key)
            self.assertGreater(sign * (getattr(middle(), axis)() - before), 5)
        start, spot = view.transform().m11(), middle()
        QTest.keyClick(view, Qt.Key_Equal)
        self.assertGreater(view.transform().m11(), start)
        self.assertLess((middle() - spot).manhattanLength(), 4)
        QTest.keyClick(view, Qt.Key_Minus)
        self.assertAlmostEqual(view.transform().m11(), start)
        for _ in range(60):
            QTest.keyClick(view, Qt.Key_Minus)
        self.assertGreater(view.transform().m11(), 0.1)

    def test_typing_in_a_node_does_not_move_or_zoom(self):
        editor = self.make()
        editor.show()
        node = editor.add_node_at("constant", QPointF(0, 0))
        node.restore_controls({"const_type": "str", "const_value": "a"})
        view = editor.view
        view.setFocus()
        node.value_edit.setFocus()
        start = view.transform().m11()
        QTest.keyClick(view.viewport(), Qt.Key_Minus)
        self.assertEqual(view.transform().m11(), start)
        self.assertEqual(node.value_edit.text(), "a-")


class ModelCanvasTests(unittest.TestCase):
    def setUp(self):
        self.canvas = features.ModelCanvas()
        self.canvas.resize(500, 500)
        with mock.patch.object(core, "load_mesh_triangles", return_value=CUBE):
            self.canvas.set_mesh("cube.obj")
        self.canvas.show()
        QApplication.processEvents()

    def drag(self, *points):
        QTest.mousePress(self.canvas, Qt.LeftButton, pos=QPoint(*points[0]))
        for point in points[1:]:
            QTest.mouseMove(self.canvas, QPoint(*point))
        QTest.mouseRelease(self.canvas, Qt.LeftButton, pos=QPoint(*points[-1]))

    def test_starting_paint_is_the_default_gray(self):
        self.assertEqual(self.canvas.current_color(), (core.MESH_GRAY,) * 3)
        self.drag((250, 250))
        self.assertEqual(self.canvas.paint_changes(), [])

    def test_dragging_paints_every_face_it_crosses_and_undo_reverts_it(self):
        self.canvas.set_color((1.0, 0.0, 0.0))
        self.drag((330, 300), (180, 300), (250, 150))
        painted = self.canvas.paint_changes()
        self.assertGreaterEqual(len(painted), 3)
        self.assertEqual({tuple(face[1:]) for face in painted}, {(1.0, 0.0, 0.0)})
        self.canvas.undo_paint()
        self.assertEqual(self.canvas.paint_changes(), [])

    def test_spawned_io_sits_on_the_clicked_spot(self):
        self.canvas.set_tool("io")
        self.drag((250, 250))
        point = self.canvas._ios[0].point
        x, y = self.canvas._project(point)
        self.assertAlmostEqual(x, features.RENDER_SIZE / 2, delta=1.5)
        self.assertAlmostEqual(y, features.RENDER_SIZE / 2, delta=1.5)

    def test_plugs_are_shown_as_big_as_they_will_be_on_the_item(self):
        plug = CUBE * 0.5
        for tall, wanted in ((1, 7.0), (.1, 7.0), (2, 1400 / 120)):
            canvas = features.ModelCanvas()
            canvas.item_size = 1
            low, high = CUBE.reshape(-1, 3).min(0), CUBE.reshape(-1, 3).max(0)
            shape = (CUBE - (low + high) / 2) / (high - low) * 700
            shape = shape * (1, 1, tall)
            with mock.patch.object(core, "load_mesh_triangles",
                                   return_value=shape):
                canvas.set_mesh("cube.obj")
            canvas._looks = {"cable_plug": plug}
            canvas.set_connectors([[0, 0, 350, 0, 0, 0, "1"]])
            marker, = canvas.markers()
            self.assertAlmostEqual(marker["scale"], wanted, places=4)
            self.assertEqual(list(marker["point"]), [0, 0, 350])

    def test_slots_are_shown_as_their_own_models(self):
        canvas = features.ModelCanvas()
        with mock.patch.object(core, "load_mesh_triangles",
                               return_value=CUBE * 50):
            canvas.set_mesh("cube.obj")
        with mock.patch.object(core, "slot_triangles",
                               side_effect=lambda kind, _types: {
                                   "t3": CUBE, "cable_plug": CUBE * 2}[kind]):
            canvas.set_connectors([[0, 0, 5, 0, 90, 0, "1", "t3"],
                                   [0, 0, 5, 0, 0, 0, "2", "cable_plug"],
                                   [0, 0, 5, 0, 0, 0, "3", "t4"]])
            shown = canvas.markers()
        # A slot whose model can't be read is still drawn as a flat pad.
        self.assertEqual(len(shown), 2)
        self.assertIs(shown[0]["triangles"], CUBE)
        self.assertFalse(shown[0]["centered"])
        painted = []
        canvas._paint_slot = lambda *a, **k: painted.append(a[3].id)
        image = QPixmap(90, 90)
        painter = QPainter(image)
        canvas.paint_overlay(painter)
        painter.end()
        self.assertEqual(painted, ["3"])

    def test_an_item_without_logic_can_be_saved(self):
        def saved(change, graph=None):
            editor = features.FeaturesDialog("", graph)
            self.addCleanup(editor.deleteLater)
            change(editor.node_editor)
            with mock.patch.object(features.QMessageBox, "warning") as warn:
                editor._accept()
            return editor, warn.called

        def empty(nodes):
            for node in list(nodes._nodes.values()):
                nodes.delete_node(node)

        # Nothing at all, and the On Use every new item starts with.
        for change in (empty, lambda nodes: None):
            editor, warned = saved(change)
            self.assertFalse(warned)
            self.assertEqual(editor.result(), QDialog.Accepted)
            self.assertIsNone(editor.graph)
        # Nodes that never start running still need a word about it.
        editor, warned = saved(lambda nodes: (
            empty(nodes), nodes._add("destroy", 0, 0)))
        self.assertTrue(warned)
        self.assertEqual(editor.result(), QDialog.Rejected)

    def test_a_custom_slot_pad_shows_its_own_drawing(self):
        canvas = features.ModelCanvas()
        canvas.slot_types = [
            {"id": "twin", "name": "Twin Port",
             "strokes": [[[1, 1], [7, 1]]], "slotlets": [[4, 4]]},
            {"id": "plain", "name": "Plain"}]

        def rendered(kind):
            image = QImage(90, 90, QImage.Format_ARGB32)
            image.fill(0)
            painter = QPainter(image)
            io = features.IOPoint((0, 0, 0), (0, 0, 0), io_id="1",
                                  io_type=kind)
            canvas._paint_slot(painter, 45, 45, io, False)
            painter.end()
            return image

        def count(image, color):
            return sum(1 for y in range(image.height())
                       for x in range(image.width())
                       if image.pixelColor(x, y) == color)

        stroke = QColor("#9fe8ff")
        self.assertGreater(count(rendered("twin"), stroke), 10)
        self.assertEqual(count(rendered("plain"), stroke), 0)

    def test_many_mouse_moves_draw_one_picture(self):
        with mock.patch.object(core.MeshView, "render", autospec=True,
                               side_effect=core.MeshView.render) as render:
            QTest.mousePress(self.canvas, Qt.RightButton, pos=QPoint(200, 200))
            for step in range(20):
                self.canvas.orbit(QPoint(step, 0))
            self.assertEqual(render.call_count, 0)
            self.canvas.grab()
            self.assertEqual(render.call_count, 1)


class PreviewTests(unittest.TestCase):
    def test_message_replaces_the_old_picture(self):
        box = modelview.PreviewBox()
        with tempfile.TemporaryDirectory() as tmp:
            icon = Path(tmp) / "icon.png"
            core.render_mesh_preview("", icon, triangles=CUBE, size=32)
            box.set_resolved(str(icon), True)
        self.assertTrue(box.has_picture())
        box.setText("No icon yet.")
        box.resize(500, 500)
        self.assertFalse(box.has_picture())
        self.assertEqual(box.text(), "No icon yet.")


class WindowTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        settings = QSettings(str(self.root / "aoy.ini"), QSettings.IniFormat)
        for patch in (mock.patch.object(interface, "QSettings",
                                        return_value=settings),
                      mock.patch.object(core, "game_extraction_pending",
                                        return_value=False),
                      mock.patch.object(core, "ensure_game_extracted")):
            patch.start()
            self.addCleanup(patch.stop)
        self.window = interface.AOYWindow()
        self.workspace = core.create_mod_workspace("Dots", self.root)

    def labels(self, menu):
        return [action.text() for action in menu.actions()]

    def safe_launch(self, reports=({}, {}), failed=(), answer=True):
        """Press Safe Launch with every slow or outside step replaced."""
        steps = []

        def step(name, result=None):
            def work(*_args, **_more):
                steps.append(name)
                return result
            return work

        checks = iter(reports)

        def check(*_args, **_more):
            steps.append("check")
            return next(checks)

        self.window.open_mod_workspace(self.workspace)
        with mock.patch.object(core, "validate_mod", check), \
                mock.patch.object(core, "rebuild_all_assets",
                                  step("rebuild", list(failed))), \
                mock.patch.object(self.window, "_build_mod_pak",
                                  step("export", Path("a.pak"))), \
                mock.patch.object(core, "start_safe_mods",
                                  step("only this mod")), \
                mock.patch.object(core, "launch_game", step("launch")), \
                mock.patch.object(core, "wait_for_game", step("wait", True)), \
                mock.patch.object(core, "game_running", lambda: False), \
                mock.patch.object(core, "safe_mods_active", lambda: False), \
                mock.patch.object(self.window, "_confirm_safe_launch",
                                  lambda: answer), \
                mock.patch.object(self.window, "_show_validation_report",
                                  step("report")), \
                mock.patch.object(interface.QMessageBox, "warning",
                                  step("warning")), \
                mock.patch.object(interface.QMessageBox, "critical",
                                  step("error")):
            self.window.safe_launch()
            if self.window._safe_wait is not None:
                self.window._safe_wait.join(5)
        return steps

    def test_scrolling_past_a_dropdown_does_not_change_it(self):
        from PySide6.QtCore import QEvent
        from PySide6.QtWidgets import QComboBox
        class Scroll(QEvent):
            def __init__(self):
                super().__init__(QEvent.Wheel)
        box, event = QComboBox(), Scroll()
        watcher = interface.effects._Watcher()
        self.assertTrue(watcher.eventFilter(box, event))
        self.assertFalse(event.isAccepted())

    def test_windows_fit_on_a_small_screen(self):
        from PySide6.QtCore import QRect
        dialog = QDialog()
        self.addCleanup(dialog.deleteLater)
        dialog.setMinimumSize(1040, 720)
        interface.effects.fit_screen(dialog, QRect(0, 0, 1000, 600))
        self.assertLessEqual(dialog.width(), 1000)
        self.assertLess(dialog.height(), 600)
        self.assertGreaterEqual(dialog.y(), 0)
        # A window that fits is left alone.
        dialog.setMinimumSize(300, 200)
        dialog.resize(400, 300)
        interface.effects.fit_screen(dialog, QRect(0, 0, 1000, 600))
        self.assertEqual((dialog.width(), dialog.height()), (400, 300))

    def test_safe_launch_does_every_step_in_order(self):
        self.assertIn("Safe Launch...", self.labels(self.window.file_menu))
        self.assertEqual(self.safe_launch(), [
            "check", "rebuild", "check", "export", "only this mod", "launch",
            "wait"])

    def test_edit_metadata_lets_you_pick_needed_mods(self):
        mods = self.root / "Mods"
        mods.mkdir()
        (mods / "001-Other-2.1.0_P.pak").write_text("mod")
        (mods / "002-Dots-0.1.0_P.pak").write_text("self")
        self.window.open_mod_workspace(self.workspace)
        seen = {}

        def look(dialog):
            picker = dialog.findChild(interface.ModDependencyPicker)
            seen["labels"] = [picker.list.item(row).text()
                              for row in range(picker.list.count())]
            picker.set_checked("Other", True)
            dialog.accept()
            return QDialog.Accepted

        with mock.patch.dict(os.environ, {
                "AOY_GAME_MODS": str(mods)}), \
                mock.patch.object(interface.QDialog, "exec", look), \
                mock.patch.object(self.window, "open_mod_workspace"):
            self.window.edit_metadata()
        self.assertEqual(seen["labels"], ["Other (2.1.0)"])
        self.assertEqual(core.read_mod_dependencies(self.workspace),
                         {"Other": "2.1.0"})

    def test_safe_launch_stops_at_the_first_problem(self):
        bad = {"issues": [{"severity": "error", "message": "Broken"}]}
        self.assertEqual(self.safe_launch((bad,)), ["check", "report"])
        self.assertEqual(self.safe_launch(({}, bad)),
                         ["check", "rebuild", "check", "report"])
        self.assertEqual(self.safe_launch(failed=["Lamp: no"]),
                         ["check", "rebuild", "warning"])
        self.assertEqual(self.safe_launch(answer=False), [])

    def test_every_station_has_a_window_of_its_own(self):
        self.window.open_mod_workspace(self.workspace)
        seen = []

        def look(dialog):
            names = [dialog.windowTitle()]
            for box in dialog.findChildren(interface.QComboBox):
                names += [box.itemText(i) for i in range(box.count())]
            seen.append(names)

        with mock.patch.object(interface.QDialog, "exec", look), \
                mock.patch.object(core, "list_station_outputs",
                                  return_value=[]), \
                mock.patch.object(core, "list_soil_conversions",
                                  return_value=[]), \
                mock.patch.object(core, "list_condenser_planets",
                                  return_value=[]):
            for station in core.STATION_EDITORS:
                self.window.edit_station_recipes(station)
        self.assertEqual([names[0] for names in seen],
                         list(core.STATION_EDITORS))
        for names in seen:                  # No way to switch in there.
            self.assertEqual([name for name in names[1:]
                              if name in core.STATION_EDITORS], [])

    def test_every_station_has_its_own_picture(self):
        icons = {interface.TILE_ICONS[key]
                 for key in core.STATION_EDITORS.values()}
        self.assertEqual(len(icons), len(core.STATION_EDITORS))

    def test_every_changed_station_has_a_tile_of_its_own(self):
        core.mark_workspace_editor(self.workspace, "chemistry", ["a.uasset"])
        core.mark_workspace_editor(self.workspace, "condenser", ["b.uasset"])
        self.window.open_mod_workspace(self.workspace)
        self.assertEqual([tile.heading for tile in self.window.tiles],
                         ["Chemistry Lab", "Atmospheric Condenser"])
        with mock.patch.object(self.window, "edit_station_recipes") as opened:
            for tile in self.window.tiles:
                tile.click()
        self.assertEqual([call.args[0] for call in opened.call_args_list],
                         ["Chemistry Lab", "Atmospheric Condenser"])

    def test_a_slots_own_files_are_not_a_tile_of_their_own(self):
        slot = core.save_slot_type(self.workspace, {"slotlets": [[1, 1]]})
        name = core._custom_slot_asset_name(slot["id"])
        package = self.workspace / core.read_mod_metafile(
            self.workspace)["package_folder"]
        folder = package / "Astro/Content/Mods/AOY/Dots"
        folder.mkdir(parents=True)
        for made in (name, name + "Mesh"):
            for suffix in (".uasset", ".uexp"):
                (folder / (made + suffix)).write_bytes(b"x")
        self.window.open_mod_workspace(self.workspace)
        self.assertEqual([tile.heading for tile in self.window.tiles],
                         ["Slot 1"])
        # Files nobody else owns still get their tile.
        (folder / "Something.uasset").write_bytes(b"x")
        self.window._refresh_workspace()
        self.assertIn("Files", [tile.heading for tile in self.window.tiles])

    def test_fetus_mode_hides_the_explanations_when_off(self):
        import theme
        self.addCleanup(theme.explain, True)
        switch = self.window.fetus_action
        self.assertIn(switch, self.window.view_menu.actions())
        switch.setChecked(True)
        host = QWidget()
        box = QVBoxLayout(host)
        old = theme.Explanation("Drag to turn it.")
        plain = QLabel("Power output:")
        box.addWidget(old)
        box.addWidget(plain)
        host.show()
        self.assertTrue(old.isVisible())
        switch.setChecked(False)        # Windows that are open change too.
        new = theme.Explanation("Scroll to zoom.")
        box.addWidget(new)
        host.hide()
        host.show()
        self.assertEqual([w.isVisible() for w in (old, plain, new)],
                         [False, True, False])
        self.assertFalse(self.window._setting_on("fetusMode"))
        switch.setChecked(True)
        self.assertTrue(old.isVisible() and new.isVisible())

    def test_slot_warnings_stay_without_fetus_mode(self):
        import slotdesigner
        import theme
        self.addCleanup(theme.explain, True)
        theme.explain(False)
        slot = next(s for s in core.list_game_slots(self.workspace))
        dialog = slotdesigner.SlotDesignerDialog(slot)
        self.addCleanup(dialog.close)
        dialog.show()
        shown = " ".join(w.text() for w in dialog.findChildren(QLabel)
                         if w.isVisible())
        self.assertIn("everywhere in the game", shown)
        self.assertNotIn("Press Choose", shown)

    def test_the_mission_icon_chooser_is_the_same_picker_as_add_item(self):
        self.window.open_mod_workspace(self.workspace)
        icons = [{"name": "Rocket", "path": "/Game/UI/Icons/Rocket/Rocket"},
                 {"name": "Beacon", "path": "/Game/UI/Icons/Beacon/Beacon"}]
        seen = {}

        def fake_pick(title, entries, current="", parent=None):
            seen["calls"] = seen.get("calls", 0) + 1
            seen["title"] = title
            seen["entries"] = list(entries)
            seen["current"] = current
            return "/Game/UI/Icons/Beacon/Beacon"

        def run(dialog):
            if dialog.windowTitle() == "Missions":
                button = next(b for b in dialog.findChildren(QPushButton)
                              if b.text() == "Choose...")
                button.click()
                seen["icon"] = next(
                    edit.text() for edit in dialog.findChildren(QLineEdit)
                    if edit.placeholderText().startswith("/Game/..."))
            return QDialog.Rejected

        mission = {"id": "M1", "title": "First", "icon": "",
                   "description": "", "category": "Crafting",
                   "priority": 1000, "dependencies": [], "tasks": [],
                   "rewards": []}
        with mock.patch.object(core, "read_mission_plan",
                               return_value={"missions": [mission]}), \
                mock.patch.object(core, "list_mission_icons",
                                  return_value=icons), \
                mock.patch.object(itembuilder, "pick", fake_pick), \
                mock.patch.object(QDialog, "exec", run):
            self.window.edit_missions()
        self.assertEqual(seen.get("calls"), 1)
        self.assertEqual(seen["title"], "Pick an Icon")
        self.assertEqual(seen["current"], "")
        self.assertEqual(seen["entries"], [
            {"name": "Beacon", "value": "/Game/UI/Icons/Beacon/Beacon",
             "picture": "/Game/UI/Icons/Beacon/Beacon"},
            {"name": "Rocket", "value": "/Game/UI/Icons/Rocket/Rocket",
             "picture": "/Game/UI/Icons/Rocket/Rocket"}])
        self.assertEqual(seen["icon"], "/Game/UI/Icons/Beacon/Beacon")

    def test_the_mission_editor_has_no_category_field(self):
        self.window.open_mod_workspace(self.workspace)
        seen = {}

        def run(dialog):
            if dialog.windowTitle() == "Missions":
                seen["labels"] = [label.text() for label in
                                  dialog.findChildren(QLabel)]
                seen["placeholders"] = [edit.placeholderText() for edit in
                                        dialog.findChildren(QLineEdit)]
            return QDialog.Rejected

        mission = {"id": "M1", "title": "First", "icon": "",
                   "description": "", "category": "Crafting",
                   "priority": 1000, "dependencies": [], "tasks": [],
                   "rewards": []}
        with mock.patch.object(core, "read_mission_plan",
                               return_value={"missions": [mission]}), \
                mock.patch.object(QDialog, "exec", run):
            self.window.edit_missions()
        self.assertNotIn("Category:", seen["labels"])
        self.assertFalse(any("Crafting, Exploration" in text
                             for text in seen["placeholders"]))

    def test_locate_actions_live_in_the_file_menu(self):
        wanted = {"Locate Game Folder...", "Locate Unreal Engine..."}
        self.assertLessEqual(wanted, set(self.labels(self.window.file_menu)))
        self.assertFalse(wanted & set(self.labels(self.window.advanced_menu)))

    def test_rebuild_all_rebuilds_the_items_and_says_what_failed(self):
        action = next(a for a in self.window.edit_menu.actions()
                      if a.text() == "Rebuild All")
        self.window.open_mod_workspace(self.workspace)
        with mock.patch.object(core, "kit_available", return_value=True), \
                mock.patch.object(core, "mod_asset_files", return_value=[]), \
                mock.patch.object(core, "rebuild_all_assets",
                                  return_value=["Lamp: no"]) as rebuild, \
                mock.patch.object(core, "read_item_plan", side_effect=[
                    {"items": []}, {"items": [{"id": "Lamp"}]}]), \
                mock.patch.object(self.window, "_refresh_workspace"), \
                mock.patch.object(interface.QMessageBox, "information") as told, \
                mock.patch.object(interface.QMessageBox, "warning") as warned:
            action.trigger()
            rebuild.assert_not_called()
            told.assert_called_once()
            action.trigger()
        self.assertEqual(rebuild.call_args.args[0], self.window.active_mod)
        self.assertIn("Lamp: no", warned.call_args.args[2])

    def test_rebuild_all_needs_no_unreal_without_items_of_your_own(self):
        self.window.open_mod_workspace(self.workspace)
        with mock.patch.object(core, "kit_available", return_value=False), \
                mock.patch.object(core, "mod_asset_files", return_value=["a"]), \
                mock.patch.object(core, "rebuild_all_assets",
                                  return_value=[]) as rebuild, \
                mock.patch.object(self.window, "_locate_kit_project") as asked, \
                mock.patch.object(interface.QMessageBox, "information"):
            self.window.rebuild_all()
        rebuild.assert_called_once()
        asked.assert_not_called()

    def test_render_all_previews_is_in_the_advanced_menu(self):
        action = next(a for a in self.window.advanced_menu.actions()
                      if a.text() == "Render All Previews")
        result = {"rendered": 445, "meshes": 238, "icons": 207,
                  "skipped": 0, "problems": {}}
        with mock.patch.object(core, "render_all_previews",
                               return_value=result) as render, \
                mock.patch.object(interface.QMessageBox, "information") as told, \
                mock.patch.object(interface.QMessageBox, "warning") as warned:
            action.trigger()
        render.assert_called_once()
        told.assert_called_once()
        self.assertIn("445", told.call_args.args[2])
        warned.assert_not_called()

    def test_add_note_puts_a_text_or_markdown_file_in_the_mod(self):
        self.window.open_mod_workspace(self.workspace)
        source = self.root / "hello.md"
        source.write_text("# Notes", encoding="utf-8")
        action = next(a for a in self.window.edit_menu.actions()
                      if a.text() == "Add Note...")

        def use_file(dialog):
            next(b for b in dialog.findChildren(QAbstractButton)
                 if b.text() == "Use a File...").click()
            return dialog.result()

        with mock.patch.object(interface.QFileDialog, "getOpenFileName",
                               return_value=(str(source), "")), \
                mock.patch.object(QDialog, "exec", use_file):
            action.trigger()
        package = (self.workspace / core.read_mod_metafile(
            self.workspace)["package_folder"])
        self.assertEqual((package / "notes" / "hello.md").read_text(
            encoding="utf-8"), "# Notes")
        self.assertIn("Notes", [tile.heading for tile in self.window.tiles])

    def test_a_note_can_be_written_and_changed_right_in_aoy(self):
        self.window.open_mod_workspace(self.workspace)

        def write(name, text):
            def run(dialog):
                dialog.findChild(interface.QLineEdit).setText(name)
                box = dialog.findChild(interface.QPlainTextEdit)
                seen.append(box.toPlainText())
                box.setPlainText(text)
                dialog.accept()
                return dialog.result()
            return run

        seen = []
        with mock.patch.object(QDialog, "exec", write("Read me", "hi")):
            self.window.add_note()
        with mock.patch.object(QDialog, "exec", write("Credits", "by me")):
            self.window.edit_note("Read me.txt")
        self.assertEqual(seen, ["", "hi"])
        notes = core.list_mod_notes(self.workspace)
        self.assertEqual([note["name"] for note in notes], ["Credits.txt"])
        self.assertEqual(Path(notes[0]["path"]).read_text(encoding="utf-8"),
                         "by me")

    def test_writing_a_note_over_another_one_asks_first(self):
        self.window.open_mod_workspace(self.workspace)
        core.write_mod_note(self.workspace, "a", "old")

        def run(dialog):
            dialog.findChild(interface.QLineEdit).setText("a")
            dialog.findChild(interface.QPlainTextEdit).setPlainText("new")
            dialog.accept()
            return dialog.result()

        with mock.patch.object(QDialog, "exec", run), \
                mock.patch.object(interface.QMessageBox, "question",
                                  return_value=interface.QMessageBox.No) as ask:
            self.window.add_note()
        ask.assert_called_once()
        note = core.list_mod_notes(self.workspace)[0]
        self.assertEqual(Path(note["path"]).read_text(encoding="utf-8"), "old")

    def test_the_notes_tile_lists_and_removes_notes(self):
        self.window.open_mod_workspace(self.workspace)
        source = self.root / "hello.txt"
        source.write_text("hi", encoding="utf-8")
        core.add_mod_note(self.workspace, source, self.root)
        self.window._refresh_workspace()
        tile = next(t for t in self.window.tiles if t.heading == "Notes")
        self.assertEqual(tile.subtitle, "1 note")
        seen = []

        def drive(dialog):
            listing = dialog.findChild(QListWidget)
            seen.append([listing.item(i).text()
                         for i in range(listing.count())])
            listing.setCurrentRow(0)
            next(b for b in dialog.findChildren(QAbstractButton)
                 if b.text() == "Remove").click()
            return QDialog.Accepted

        with mock.patch.object(QDialog, "exec", drive), \
                mock.patch.object(interface.QMessageBox, "question",
                                  return_value=interface.QMessageBox.Yes):
            self.window.show_notes()
        self.assertEqual(seen, [["hello.txt"]])
        package = (self.workspace / core.read_mod_metafile(
            self.workspace)["package_folder"])
        self.assertFalse((package / "notes" / "hello.txt").exists())
        self.assertNotIn("Notes", [t.heading for t in self.window.tiles])

    def test_slots_are_saved_as_numbered_tiles_and_can_be_edited(self):
        self.window.open_mod_workspace(self.workspace)

        def design(dialog):
            dialog.canvas.strokes = [[[1, 1], [7, 1]]]
            dialog.canvas.slotlets = [[1, 1], [7, 1]]
            dialog._sync_preview()
            dialog._save()
            return QDialog.Accepted

        with mock.patch.object(QDialog, "exec", design):
            self.window.add_slot_type()
        stored = core.list_slot_types(self.workspace)
        self.assertEqual([(s["id"], s["name"]) for s in stored],
                         [("1", "Slot 1")])
        self.assertEqual(stored[0]["strokes"], [[[1, 1], [7, 1]]])
        self.assertIn("Slot 1", [tile.heading for tile in self.window.tiles])

        def change(dialog):
            self.assertEqual(dialog.windowTitle(), "Slot 1")
            dialog.canvas.slotlets = [[1, 1]]
            dialog._save()
            return QDialog.Accepted

        with mock.patch.object(QDialog, "exec", change):
            self.window.edit_slot_type("1")
        changed, = core.list_slot_types(self.workspace)
        self.assertEqual((changed["name"], changed["slotlets"]),
                         ("Slot 1", [[1, 1]]))

    def test_edit_slot_lists_the_games_slots_and_your_own(self):
        self.window.open_mod_workspace(self.workspace)
        menu = self.window.advanced_menu
        menu.aboutToShow.emit()
        self.assertNotIn("Delete Slot", self.labels(menu))
        edit = next(a for a in menu.actions() if a.text() == "Edit Slot")

        def listed():
            return [a.text() for a in edit.menu().actions() if a.text()]
        game = ["Medium (T2)", "Large (T3)", "Extra Large (T4)"]
        self.assertEqual(listed(), game)
        core.save_slot_type(self.workspace, {"slotlets": [[1, 1]]})
        menu.aboutToShow.emit()
        menu.aboutToShow.emit()
        self.assertEqual(listed(), game + ["Slot 1"])
        actions = {a.text(): a for a in edit.menu().actions()}
        with mock.patch.object(self.window, "edit_slot_type") as own, \
                mock.patch.object(self.window, "edit_game_slot") as games:
            actions["Slot 1"].trigger()
            actions["Large (T3)"].trigger()
        own.assert_called_once_with("1")
        games.assert_called_once_with("t3")

    def test_a_changed_game_slot_is_saved_and_gets_a_tile(self):
        self.window.open_mod_workspace(self.workspace)
        changed = {"now": False}

        def slots(*_args):
            shape = core.GAME_SLOTS["t2"]["shape"]
            return [{**shape, "id": "t2", "name": "Medium (T2)",
                     "spots": shape["fits"], "changed": changed["now"]}]

        def pick(dialog):
            dialog.choose_fits_size(1)
            dialog._none_for_size()
            dialog._save()
            return QDialog.Accepted

        def normal(dialog):
            next(b for b in dialog.findChildren(interface.QPushButton)
                 if b.text() == "Back to Normal").click()
            return dialog.result()

        def save(_workspace, slot_id, fits):
            self.assertEqual((slot_id, fits["t1"]), ("t2", []))
            changed["now"] = True

        with mock.patch.object(core, "list_game_slots", slots), \
                mock.patch.object(core, "save_game_slot", save), \
                mock.patch.object(core, "reset_game_slot") as reset:
            with mock.patch.object(QDialog, "exec", pick):
                self.window.edit_game_slot("t2")
            self.assertIn("Medium (T2)",
                          [tile.heading for tile in self.window.tiles])
            with mock.patch.object(QDialog, "exec", normal):
                self.window.edit_game_slot("t2")
        reset.assert_called_once_with(self.window.active_mod, "t2")

    def test_dots_only_show_who_needs_the_mod(self):
        self.window.open_mod_workspace(self.workspace)
        self.assertEqual(self.window.mod_sync(), "none")
        core.mark_workspace_editor(self.workspace, "printers", ["a/b.uasset"])
        self.window._refresh_workspace()
        self.assertEqual([tile.sync for tile in self.window.tiles], ["common"])
        self.assertEqual(self.window.mod_sync(), "common")
        self.assertIn("Common", self.window.compat_summary.text())
        # A click on the dot opens the tile, like anywhere else on it.
        tile = self.window.tiles[0]
        opened = []
        tile.clicked.disconnect()
        tile.clicked.connect(lambda: opened.append(True))
        with mock.patch.object(interface.QMenu, "exec") as menu:
            QTest.mouseClick(tile, Qt.LeftButton,
                             pos=tile._dot_rect().center().toPoint())
            self.window._show_tile_menu(tile, tile.rect().center(),
                                        "custom:Lamp")
        self.assertEqual(opened, [True])
        menu.assert_not_called()

    def test_adding_your_own_item_to_a_printer_saves_where_it_is_made(self):
        ref = "/Game/Mods/AOY/Dots/Lamp_BP"
        lamp = {"display_name": "My lamp", "blueprint_path": ref,
                "item_path": "/Game/Mods/AOY/Dots/Lamp_IT/Lamp_IT",
                "item_name": "Lamp_IT", "custom": True, "ingredients": []}
        stock = {"display_name": "Rock", "blueprint_path": "/Game/A",
                 "item_path": "/Game/B/B", "item_name": "Rock",
                 "ingredients": []}
        prep = {"vanilla_refs": {"One": ["/Game/A"], "Two": ["/Game/A"]},
                "catalog": {"/Game/A": stock, ref: lamp},
                "additions": {"One": [], "Two": []}, "compat_mode": False,
                "custom_refs": {ref}, "ingredient_names": {},
                "open_state": {"One": [dict(stock), dict(lamp)],
                               "Two": [dict(stock)]},
                "initial_refs": {"One": ["/Game/A", ref],
                                 "Two": ["/Game/A"]}}
        self.window.open_mod_workspace(self.workspace)

        def click(window, text):
            next(b for b in reversed(window.findChildren(QAbstractButton))
                 if b.text() == text).click()

        def run(window):
            if window.windowTitle().startswith("Add Item"):
                self.assertEqual(window.findChild(QComboBox).currentText(),
                                 "My lamp")
                return QDialog.Accepted
            click(window, "Two")
            click(window, "+ Add Item")
            click(window, "Save")
            return QDialog.Accepted

        with mock.patch.object(QDialog, "exec", run), \
                mock.patch.object(interface.QMessageBox, "information"), \
                mock.patch.object(core, "set_custom_item_printers") as keep, \
                mock.patch.object(core, "set_printer_blueprints") as asset:
            self.window._show_printer_editor(prep, ["One", "Two"])
        keep.assert_called_once_with(self.workspace,
                                     {"One": [ref], "Two": [ref]})
        # The game's own printer file has no reason to change.
        asset.assert_not_called()

    def printer_window(self, drive):
        """Open a printer with rows a (A1 A2), Other (O) and x (X1)."""
        def item(name, row, category="/Game/Cat", variation=0):
            return {"display_name": name, "blueprint_path": "/Game/" + name,
                    "item_path": f"/Game/{name}/{name}", "item_name": name,
                    "ingredients": [], "catalog_row": row,
                    "catalog_label": row or "Other",
                    "catalog_category": category if row else "",
                    "catalog_sequence": {"a": 1, "x": 2}.get(row, 10 ** 9),
                    "catalog_variation": variation,
                    "catalog_base_package": f"/Game/{row}"}
        items = [item("A1", "a"), item("A2", "a", variation=1),
                 item("O", None), item("X1", "x", "/Game/Zed")]
        refs = [i["blueprint_path"] for i in items]
        prep = {"vanilla_refs": {"One": refs}, "additions": {"One": []},
                "catalog": {i["blueprint_path"]: i for i in items},
                "compat_mode": False, "custom_refs": set(),
                "ingredient_names": {}, "open_state": {"One": items},
                "initial_refs": {"One": refs}}
        self.window.open_mod_workspace(self.workspace)

        def run(window):
            drive(window)
            return QDialog.Rejected

        with mock.patch.object(QDialog, "exec", run):
            self.window._show_printer_editor(prep, ["One"])
        return items

    def move_button(self, window, text):
        return next(b for b in reversed(window.findChildren(QAbstractButton))
                    if b.text() == text)

    def test_move_buttons_move_a_printer_item(self):
        def state(window):
            return {t: self.move_button(window, "Move " + t).isEnabled()
                    for t in ("Up", "Down", "Left", "Right")}

        def drive(window):
            self.assertEqual(state(window), {"Up": False, "Down": True,
                                             "Left": False, "Right": True})
            self.move_button(window, "Move Right").click()
            self.assertEqual(state(window), {"Up": False, "Down": True,
                                             "Left": True, "Right": False})
            # "Other" isn't a real category, so Down skips it.
            self.move_button(window, "Move Down").click()
            self.assertEqual(state(window), {"Up": True, "Down": False,
                                             "Left": True, "Right": False})

        items = self.printer_window(drive)
        self.assertEqual([(i["display_name"], i["catalog_row"])
                          for i in items if i["catalog_row"] == "x"],
                         [("X1", "x"), ("A1", "x")])
        self.assertEqual((items[-1]["catalog_variation"],
                          items[-1]["catalog_base_package"],
                          items[-1]["catalog_moved"]), (1, "/Game/x", True))

    def test_recipes_are_not_dragged(self):
        def drive(window):
            dots = [b for b in window.findChildren(interface.ReorderButton)
                    if b.toolTip() in ("A1", "A2")]
            self.assertEqual(dots, [])

        self.printer_window(drive)

    def test_title_and_status_sit_at_the_right_of_the_top_bar(self):
        window = self.window
        window.resize(900, 600)
        window.show()
        window.open_mod_workspace(self.workspace)
        APP.processEvents()
        bar = window.menuBar()
        self.assertTrue(bar.isAncestorOf(window.page_title))
        self.assertTrue(bar.isAncestorOf(window.compat_summary))
        right = window.compat_summary.mapTo(
            bar, window.compat_summary.rect().topRight()).x()
        self.assertGreater(right, bar.width() - 30)
        self.assertEqual(window.page_title.text(), "Dots")
        words = [w.text() for w in window.workspace_screen.findChildren(
            QAbstractButton)] + [w.text() for w in
                                 window.workspace_screen.findChildren(QLabel)]
        for gone in ("Add a Change", "Validate", "Export", "No changes yet."):
            self.assertNotIn(gone, words)

    def test_a_long_title_leaves_room_for_the_menus(self):
        window = self.window
        window.resize(900, 440)
        window.show()
        window.open_mod_workspace(core.create_mod_workspace("W" * 60, self.root))
        APP.processEvents()
        bar = window.menuBar()
        left = window.page_title.mapTo(bar, QPoint(0, 0)).x()
        last = bar.actionGeometry(window.help_menu.menuAction())
        self.assertGreater(last.width(), 0)
        self.assertGreaterEqual(left, last.right())

    def test_an_empty_mod_offers_gamerules(self):
        with mock.patch.object(interface.AOYWindow, "edit_gamerules") as run:
            window = interface.AOYWindow()
            buttons = {button.text(): button for button in
                       window.empty_state.findChildren(QAbstractButton)}
            self.assertNotIn("Rename an item", buttons)
            self.assertIn("Gamerules", buttons)
            buttons["Gamerules"].click()
        run.assert_called_once()

    def test_tiles_show_when_animations_are_off(self):
        self.addCleanup(self.window.motion_action.setChecked, True)
        self.window.motion_action.setChecked(False)
        core.mark_workspace_editor(self.workspace, "printers", ["a/b.uasset"])
        self.window.show()
        self.window.open_mod_workspace(self.workspace)
        QTest.qWait(150)
        self.assertEqual([tile._appear for tile in self.window.tiles], [1.0])

    def test_sounds_and_animations_can_be_turned_off(self):
        self.window.sound_action.setChecked(False)
        self.window.motion_action.setChecked(False)
        self.assertFalse(interface.effects.sounds_on())
        self.assertFalse(interface.effects.motion_on())
        self.window.sound_action.setChecked(True)
        self.assertTrue(interface.effects.sounds_on())


if __name__ == "__main__":
    unittest.main()
