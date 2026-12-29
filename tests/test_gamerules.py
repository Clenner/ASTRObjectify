"""Checks for the Gamerule Editor and its rule list."""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "tools" / "aoyui")]

from PySide6.QtCore import QSettings  # noqa: E402
from PySide6.QtWidgets import (QApplication, QCheckBox, QDialog,  # noqa: E402
                               QDoubleSpinBox, QPushButton, QSpinBox)
import core  # noqa: E402
import gamerules  # noqa: E402
import interface  # noqa: E402

APP = QApplication.instance() or QApplication([])
EXTRACTED = core.get_extracted_game_path(None) / "Astro" / "Content"


class RuleListTests(unittest.TestCase):
    def test_every_integer_rule_has_a_min_and_a_max(self):
        for entry in gamerules.GAMERULES:
            if entry["kind"] != "int":
                continue
            with self.subTest(entry["id"]):
                self.assertIn("min", entry)
                self.assertIn("max", entry)
                self.assertLess(entry["min"], entry["max"])

    def test_rule_ids_and_labels_are_unique(self):
        ids = [entry["id"] for entry in gamerules.GAMERULES]
        labels = [entry["label"] for entry in gamerules.GAMERULES]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertEqual(len(labels), len(set(labels)))

    def test_the_requested_groups_of_rules_are_there(self):
        groups = {entry.get("group") for entry in gamerules.GAMERULES}
        for wanted in ("Printers & Research", "Oxygen & Tethers",
                       "Rovers & Trains", "Tools & Shredder", "Missions"):
            self.assertIn(wanted, groups)
        kinds = {entry["kind"] for entry in gamerules.GAMERULES}
        self.assertLessEqual({"bool", "int", "float"}, kinds)

    def test_the_two_mission_switches_are_boolean_rules(self):
        by_id = {entry["id"]: entry for entry in gamerules.GAMERULES}
        for rule_id in ("MissionsEnabled", "MissionsInCreative"):
            self.assertEqual(by_id[rule_id]["kind"], "bool")

    def test_rules_custom_games_already_covers_are_gone(self):
        ids = {entry["id"] for entry in gamerules.GAMERULES}
        self.assertFalse(ids & {"TerrainToolStrength", "TerrainToolSize",
                                "ResearchMaxSpeed"})
        self.assertIn("ShredderPowerTime", ids)


class RuleWritingTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.workspace = core.create_mod_workspace("Rules", self.root)

    def write(self, rule_id, value):
        calls = []

        def helper(command, *args, **_kwargs):
            calls.append((command, args))
            return {}

        with mock.patch.object(core, "stage_game_asset"), \
                mock.patch.object(core, "mod_game_asset",
                                  return_value=self.root / "x.uasset"), \
                mock.patch.object(core, "_aoytrade_json", helper):
            touched = gamerules.set_gamerule(self.workspace, rule_id, value)
        return touched, calls

    def test_an_integer_rule_is_clamped_to_its_min_and_max(self):
        entry = gamerules.rule("RoverTrainCap")
        touched, calls = self.write("RoverTrainCap", 10 ** 9)
        self.assertEqual(len(touched), len(entry["targets"]))
        for command, args in calls:
            self.assertEqual(command, "set")
            self.assertEqual(args[2], str(entry["max"]))
        _touched, calls = self.write("RoverTrainCap", -50)
        self.assertEqual(calls[0][1][2], str(entry["min"]))

    def test_a_boolean_rule_is_written_as_true_or_false(self):
        entry = gamerules.rule("RoverTrains")
        touched, calls = self.write("RoverTrains", True)
        self.assertEqual(len(touched), len(entry["targets"]))
        for command, args in calls:
            self.assertEqual((command, args[2]), ("set", "true"))
        _touched, calls = self.write("RoverTrains", False)
        self.assertTrue(all(args[2] == "false" for _c, args in calls))

    def test_a_float_rule_is_clamped_to_its_range(self):
        entry = gamerules.rule("TetherPostRange")
        _touched, calls = self.write("TetherPostRange", 10 ** 12)
        self.assertEqual(calls[0][1][2], repr(float(entry["max"])))
        _touched, calls = self.write("TetherPostRange", -5)
        self.assertEqual(calls[0][1][2], repr(float(entry["min"])))

    @unittest.skipUnless((EXTRACTED / "Components_Small/Oxygen_Tank_Small.uasset").is_file(),
                         "needs the extracted game files")
    def test_every_rule_reads_a_real_value_from_the_game(self):
        for entry in gamerules.GAMERULES:
            if not entry.get("targets"):
                continue
            with self.subTest(entry["id"]):
                for rel, _prop in entry["targets"]:
                    self.assertTrue((EXTRACTED.parent.parent / rel).is_file(), rel)
                self.assertIsNotNone(
                    gamerules.read_gamerule(self.workspace, entry["id"]))

    def test_mission_switches_start_like_vanilla_and_are_remembered(self):
        self.assertTrue(gamerules.read_gamerule(self.workspace,
                                                "MissionsEnabled"))
        self.assertFalse(gamerules.read_gamerule(self.workspace,
                                                 "MissionsInCreative"))
        with mock.patch.object(core, "apply_mission_gamerules",
                               return_value=[]) as apply:
            gamerules.set_gamerule(self.workspace, "MissionsInCreative", True)
        apply.assert_called_once_with(self.workspace, True, True)
        self.assertTrue(gamerules.read_gamerule(self.workspace,
                                                "MissionsInCreative"))
        with mock.patch.object(core, "apply_mission_gamerules",
                               return_value=[]) as apply:
            gamerules.set_gamerule(self.workspace, "MissionsEnabled", False)
        apply.assert_called_once_with(self.workspace, False, True)
        self.assertFalse(gamerules.read_gamerule(self.workspace,
                                                 "MissionsEnabled"))

    def test_missions_on_and_not_in_creative_need_no_mission_patch(self):
        calls = []
        with mock.patch.object(core, "_aoytrade_json",
                               lambda *a, **k: calls.append(a)):
            touched = core.apply_mission_gamerules(self.workspace)
        self.assertEqual((touched, calls), ([], []))

    def test_mission_rules_patch_the_game_modes_and_undo_that(self):
        game = self.root / "local" / "Astro-WindowsNoEditor"
        rel = "Astro/Content/Globals/AstroGameModeInstance.uasset"
        target = game / rel
        target.parent.mkdir(parents=True)
        target.write_bytes(b"mode")
        target.with_suffix(".uexp").write_bytes(b"exp")
        package = (self.workspace / core.read_mod_metafile(
            self.workspace, self.root)["package_folder"])
        calls = []

        def helper(command, *args, **_kwargs):
            calls.append((command, args))
            return {"statements": 3}

        patches = [mock.patch.object(core, "get_extracted_game_path",
                                     return_value=game),
                   core.mark_workspace_editor(self.workspace, "gamerules",
                                              [rel])]
        with patches[0], mock.patch.object(core, "_aoytrade_json", helper):
            self.addCleanup(core.revert_workspace_editor, self.workspace,
                            "gamerules", self.root)
            touched = core.apply_mission_gamerules(self.workspace, True,
                                                   True, self.root)
            self.assertEqual(touched, [rel])
            self.assertEqual(calls[0][0], "bp-add-function")
            self.assertEqual(str(calls[0][1][0]), str(package / rel))
            self.assertEqual(calls[0][1][1], "ReceiveTick")
            self.assertTrue((package / rel).is_file())
            self.assertEqual(
                core.read_workspace_editors(self.workspace).get("gamerules"),
                [rel])
            calls.clear()
            again = core.apply_mission_gamerules(self.workspace, True, False,
                                                 self.root)
        self.assertEqual(again, [])
        self.assertEqual(calls, [])
        self.assertFalse((package / rel).exists())
        self.assertFalse((package / rel).with_suffix(".uexp").exists())
        self.assertNotIn("gamerules",
                         core.read_workspace_editors(self.workspace))


class RuleEditorTests(unittest.TestCase):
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
        self.addCleanup(self.window.deleteLater)
        self.workspace = core.create_mod_workspace("Rules", self.root)
        self.window.open_mod_workspace(self.workspace)

    def open_rule(self, label):
        seen = {}

        def run(dialog):
            if dialog.windowTitle() == "Gamerule Editor":
                button = next(b for b in dialog.findChildren(QPushButton)
                              if b.text().startswith(label + "\n"))
                button.click()
            else:
                seen["form"] = dialog
                return QDialog.Rejected
            return QDialog.Rejected

        with mock.patch.object(gamerules, "read_gamerule", return_value=None), \
                mock.patch.object(QDialog, "exec", run):
            self.window.edit_gamerules()
        return seen["form"]

    def test_the_gamerule_editor_has_no_category_headings(self):
        labels = []

        def run(dialog):
            if dialog.windowTitle() == "Gamerule Editor":
                from PySide6.QtWidgets import QLabel
                labels.extend(label.text()
                              for label in dialog.findChildren(QLabel))
            return QDialog.Rejected

        with mock.patch.object(gamerules, "read_gamerule", return_value=None), \
                mock.patch.object(QDialog, "exec", run):
            self.window.edit_gamerules()
        groups = {entry.get("group") for entry in gamerules.GAMERULES
                  if entry.get("group")}
        self.assertFalse(groups & set(labels))
        self.assertNotIn("Printers & Research", labels)

    def test_boolean_rules_get_a_checkbox(self):
        form = self.open_rule("Rover Trains")
        self.assertIsNotNone(form)
        self.assertEqual(len(form.findChildren(QCheckBox)), 1)
        self.assertEqual(len(form.findChildren(QSpinBox)), 0)

    def test_integer_rules_get_a_spin_box_with_their_limits(self):
        entry = gamerules.rule("RoverTrainCap")
        form = self.open_rule(entry["label"])
        box = form.findChild(QSpinBox)
        self.assertIsNotNone(box)
        self.assertEqual((box.minimum(), box.maximum()),
                         (entry["min"], entry["max"]))

    def test_float_rules_get_a_decimal_box_with_their_limits(self):
        entry = gamerules.rule("TetherPostRange")
        form = self.open_rule(entry["label"])
        box = form.findChild(QDoubleSpinBox)
        self.assertIsNotNone(box)
        self.assertEqual((box.minimum(), box.maximum()),
                         (float(entry["min"]), float(entry["max"])))

    def test_saving_a_boolean_rule_marks_the_mod(self):
        def run(dialog):
            if dialog.windowTitle() == "Gamerule Editor":
                button = next(b for b in dialog.findChildren(QPushButton)
                              if b.text().startswith("Print Without Power\n"))
                button.click()
            else:
                dialog.findChild(QCheckBox).setChecked(True)
                return QDialog.Accepted
            return QDialog.Rejected

        with mock.patch.object(gamerules, "read_gamerule", return_value=None), \
                mock.patch.object(gamerules, "set_gamerule",
                                  return_value=["x.uasset"]) as saved, \
                mock.patch.object(core, "mark_workspace_editor") as marked, \
                mock.patch.object(QDialog, "exec", run):
            self.window.edit_gamerules()
        saved.assert_called_once_with(self.window.active_mod,
                                      "PrintWithoutPower", True)
        marked.assert_called_once()


if __name__ == "__main__":
    unittest.main()
