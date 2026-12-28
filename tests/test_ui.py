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

from PySide6.QtCore import QPoint, QSettings, Qt  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import (QAbstractButton, QApplication,  # noqa: E402
                               QComboBox, QDialog, QLabel)
import core  # noqa: E402
import features  # noqa: E402
import interface  # noqa: E402
import modelview  # noqa: E402
import nodegraph  # noqa: E402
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
        self.assertLessEqual(len(entries), 10)
        self.assertEqual(kinds.count("bool"), 1)
        self.assertFalse({"and", "or", "not", "call"} & set(kinds))
        self.assertEqual([e["event"] for e in entries if e["kind"] == "event"],
                         ["use", "tick"])

    def test_there_is_only_one_kind_of_io(self):
        dialog = features.FeaturesDialog(connectors=[
            [1, 2, 3, 0, 0, 0, "1", "take", "power_io"],
            [1, 2, 3, 0, 0, 0, "2", "output", "cable_plug"]])
        window = dialog._build_edit_io_dialog(0)[0]
        self.assertEqual(len(window.findChildren(QComboBox)), 1)
        saved = dialog.canvas.connectors()
        self.assertEqual([item[6:] for item in saved],
                         [["1", "take"], ["2", "output"]])
        self.assertEqual(dialog.canvas.io_summaries(),
                         [{"id": "1", "mode": "take"},
                          {"id": "2", "mode": "output"}])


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

    def test_locate_actions_live_in_the_file_menu(self):
        wanted = {"Locate Game Folder...", "Locate Unreal Engine..."}
        self.assertLessEqual(wanted, set(self.labels(self.window.file_menu)))
        self.assertFalse(wanted & set(self.labels(self.window.advanced_menu)))

    def test_dots_follow_the_choice_and_the_mod_total(self):
        self.window.open_mod_workspace(self.workspace)
        self.assertEqual(self.window.mod_sync(), "none")
        core.mark_workspace_editor(self.workspace, "printers", ["a/b.uasset"])
        self.window._refresh_workspace()
        self.assertEqual([tile.sync for tile in self.window.tiles], ["common"])
        self.window._set_tile_sync("printers", "client")
        self.assertEqual([tile.sync for tile in self.window.tiles], ["client"])
        self.assertEqual(self.window.mod_sync(), "client")
        self.assertIn("Client", self.window.compat_summary.text())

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
