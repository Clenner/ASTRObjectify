"""Offscreen checks for the item feature editor."""
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "tools" / "aoyui")]

from PySide6.QtWidgets import QApplication, QDialog  # noqa: E402
import features  # noqa: E402
import nodegraph  # noqa: E402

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


if __name__ == "__main__":
    unittest.main()
