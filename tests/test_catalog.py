"""Offscreen checks for the Research Catalog window."""
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "tools" / "aoyui")]

from PySide6.QtWidgets import QApplication, QLabel, QPushButton  # noqa: E402
import catalog  # noqa: E402

APP = QApplication.instance() or QApplication([])


def item(name, shown=True, cost=100):
    return {"name": name, "package": "/Game/" + name, "icon": "", "cost": cost,
            "custom": name == "Lamp", "shown": shown, "was": {"cost": cost}}


def layout():
    def place(*items):
        return {"items": list(items), "base": items[0]["package"]}
    return [
        {"path": "bag", "label": "Backpack", "places": [
            place(item("A"), item("B"), item("Ghost", False), item("C")),
            place(item("Hidden", False)), place(item("X"), item("Lamp"))]},
        {"path": "lab", "label": "Small Fabricator", "places": [
            place(item("Z", cost=None))]}]


class CatalogWindowTests(unittest.TestCase):
    def setUp(self):
        self.window = catalog.CatalogWindow(layout())
        self.addCleanup(self.window.close)

    def rows(self, page=0):
        return [[i["name"] for i in place["items"]]
                for place in self.window.pages[page]["places"]]

    def pick(self, name):
        self.window.find(name)
        self.assertEqual(self.window.item["name"], name)

    def test_only_what_the_game_shows_has_a_tile(self):
        self.assertEqual([t.text() for t in self.window.tiles],
                         ["A", "B", "C", "X", "Lamp"])

    def test_left_and_right_skip_hidden_items(self):
        self.pick("C")
        self.assertFalse(self.window.right.isEnabled())
        self.window.left.click()
        self.assertEqual(self.rows()[0], ["A", "C", "Ghost", "B"])
        self.assertEqual(self.window.item["name"], "C")

    def test_up_and_down_go_to_the_end_of_the_next_row(self):
        self.pick("B")
        self.assertFalse(self.window.up.isEnabled())
        self.window.down.click()
        self.assertEqual(self.rows()[2], ["X", "Lamp", "B"])
        self.assertFalse(self.window.down.isEnabled())
        self.window.up.click()
        self.assertEqual(self.rows()[0], ["A", "Ghost", "C", "B"])

    def test_a_whole_row_moves_together(self):
        self.pick("X")
        self.window.whole.setChecked(True)
        self.assertFalse(self.window.left.isEnabled())
        self.window.up.click()
        self.assertEqual(self.rows()[0], ["X", "Lamp"])
        self.window.send_to(1)
        self.assertEqual(self.rows(1), [["Z"], ["X", "Lamp"]])
        self.assertEqual(self.window.page, 1)

    def test_an_item_can_go_to_another_page_or_its_own_row(self):
        self.pick("B")
        self.window.send_to(1)
        self.assertEqual(self.rows(1), [["Z"], ["B"]])
        self.pick("A")
        self.window.own_row.click()
        self.assertEqual(self.rows()[-1], ["A"])
        self.assertFalse(self.window.own_row.isEnabled())

    def test_the_last_item_leaving_takes_its_row_away(self):
        self.pick("Z")
        self.window.send_to(0)
        self.assertEqual(self.rows(1), [])
        self.assertEqual(self.rows()[-1], ["Z"])

    def test_costs_for_one_item_a_page_or_everything(self):
        self.pick("Z")
        self.assertFalse(self.window.cost.isEnabled())
        self.pick("A")
        self.window.cost.setValue(5)
        self.assertEqual(self.window.item["cost"], 5)
        self.window.set_costs(self.window.costed([self.window.pages[0]]), 7)
        self.assertEqual(self.window.cost.value(), 7)
        self.assertIsNone(self.window.pages[1]["places"][0]["items"][0]["cost"])

    def test_an_item_is_free_or_has_a_price(self):
        self.pick("Lamp")
        self.assertFalse(self.window.free.isChecked())
        self.window.free.setChecked(True)
        self.assertEqual(self.window.item["cost"], 0)
        self.assertFalse(self.window.cost.isEnabled())
        self.window.free.setChecked(False)
        self.assertEqual(self.window.item["cost"], 1000)
        self.assertTrue(self.window.cost.isEnabled())
        self.window.set_costs([self.window.item], 0)
        self.assertTrue(self.window.free.isChecked())
        self.pick("Z")
        self.assertFalse(self.window.free.isEnabled())
        self.assertIn("Creative", self.window.cost.text())

    def test_it_knows_when_something_changed(self):
        self.assertFalse(self.window.changed())
        self.pick("B")
        self.window.left.click()
        self.assertTrue(self.window.changed())
        self.window.right.click()
        self.assertFalse(self.window.changed())

    def test_an_item_without_a_page_can_be_saved_as_it_is(self):
        self.window.pages[0]["places"][2]["items"][1]["was"]["new"] = True
        self.assertTrue(self.window.changed())

    def test_a_page_the_game_never_shows_is_left_out(self):
        pages = layout()
        pages[1]["places"][0]["items"][0]["shown"] = False
        window = catalog.CatalogWindow(pages)
        self.addCleanup(window.close)
        self.assertEqual([b.isHidden() for b in window.page_buttons],
                         [False, True])

    def test_searching_for_nothing_known_says_so(self):
        self.window.find("zzz")
        self.assertIn("zzz", self.window.title.text())

    def test_it_talks_like_a_person(self):
        words = " ".join(w.text() + w.toolTip() for kind in (QLabel, QPushButton)
                         for w in self.window.findChildren(kind))
        for bad in ("Sequence", "/Game", "BaseItem", "uasset"):
            self.assertNotIn(bad, words)


class OpenCatalogTests(unittest.TestCase):
    def open(self, act, answer):
        """Run the menu entry; ``act`` stands in for the person using it."""
        import interface
        window = mock.Mock(active_mod="mod")
        real = catalog.CatalogWindow

        def use(dialog):
            act(dialog)
            return answer
        with mock.patch.object(interface.core, "read_catalog",
                               return_value=layout()), \
                mock.patch.object(interface.core, "save_catalog",
                                  return_value=["a"]) as save, \
                mock.patch.object(interface.core,
                                  "mark_workspace_editor") as mark, \
                mock.patch.object(interface.loading, "run",
                                  lambda _w, _t, work: work()), \
                mock.patch.object(interface.catalog, "CatalogWindow",
                                  lambda pages, _parent:
                                  real(pages)), \
                mock.patch.object(real, "exec", use), \
                mock.patch.object(interface.QMessageBox, "information"):
            interface.AOYWindow.edit_catalog(window)
        return window, save, mark

    def test_a_move_is_backed_up_and_saved(self):
        def move(dialog):
            dialog.find("B")
            dialog.send_to(1)
        window, save, mark = self.open(move, catalog.QDialog.Accepted)
        window._backup_before_save.assert_called_once()
        self.assertEqual(len(save.call_args.args[1][1]["places"]), 2)
        mark.assert_called_once_with("mod", "catalog", ["a"])
        _w, save, _m = self.open(move, catalog.QDialog.Rejected)
        save.assert_not_called()

    def test_saving_without_changes_writes_nothing(self):
        _w, save, _m = self.open(lambda _d: None, catalog.QDialog.Accepted)
        save.assert_not_called()


if __name__ == "__main__":
    unittest.main()
