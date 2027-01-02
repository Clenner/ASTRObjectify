"""Regression tests for core.py. Run: python -m unittest discover -s tests"""
import contextlib
import io
import json
import math
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import core  # noqa: E402

ITEM_SUFFIXES = ("_BP", "_IT", "Mesh", "Body", "Icon", "Badge", "Surface",
                 "SurfaceMat")


class WorkspaceCase(unittest.TestCase):
    """Every test works in its own throwaway project root."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.addCleanup(core.clear_all_undo)
        self.root = Path(tmp.name).resolve()

    def package(self, workspace):
        return workspace / core.read_mod_metafile(
            workspace, self.root)["package_folder"]

    def package_dirs(self, workspace):
        return [p.name for p in workspace.iterdir() if p.is_dir()]

    def metadata(self, workspace):
        return json.loads((self.package(workspace) / "metadata.json")
                          .read_text(encoding="utf-8"))

    def stage_item(self, workspace, name, module):
        """Write the files a kit build stages; return its build result."""
        rel = f"Astro/Content/Mods/AOY/{module}"
        folder = self.package(workspace) / rel
        folder.mkdir(parents=True, exist_ok=True)
        for suffix in ITEM_SUFFIXES:
            for ext in (".uasset", ".uexp"):
                (folder / f"{name}{suffix}{ext}").write_bytes(b"x")
        return {
            "it_rel": f"{rel}/{name}_IT.uasset",
            "bp_rel": f"{rel}/{name}_BP.uasset",
            "it_ref": f"/Game/Mods/AOY/{module}/{name}_IT",
            "bp_ref": f"/Game/Mods/AOY/{module}/{name}_BP",
        }

    def add_items(self, workspace, module, *names):
        items = []
        for name in names:
            built = self.stage_item(workspace, name, module)
            items.append({
                "id": name, "class_name": name, "display_name": name,
                "asset_rel": built["it_rel"], "actor_rel": built["bp_rel"],
                "it_ref": built["it_ref"], "bp_ref": built["bp_ref"],
            })
        plan = {"items": items}
        core.sync_custom_item_integrator(workspace, plan, self.root)
        core.write_item_plan(workspace, plan, self.root)

    def item_files(self, workspace, module):
        folder = (self.package(workspace) / "Astro/Content/Mods/AOY" / module)
        return sorted(p.name for p in folder.glob("*"))


class DeleteCustomItemTests(WorkspaceCase):
    def test_keeps_items_that_share_a_name_prefix(self):
        others = ("LampBig", "Lamp_Big", "LampMesh")
        workspace = core.create_mod_workspace("Mod", self.root)
        self.add_items(workspace, "Mod", "Lamp", *others)

        core.delete_custom_item(workspace, "Lamp", self.root)

        expected = sorted(f"{name}{suffix}{ext}" for name in others
                          for suffix in ITEM_SUFFIXES
                          for ext in (".uasset", ".uexp"))
        self.assertEqual(self.item_files(workspace, "Mod"), expected)

    def test_removes_files_after_the_mod_is_renamed(self):
        workspace = core.create_mod_workspace("Before", self.root)
        self.add_items(workspace, "Before", "Lamp")
        workspace = core.update_mod_metafile(
            workspace, 0, "After", "0.1.0", self.root)

        removed = core.delete_custom_item(workspace, "Lamp", self.root)

        self.assertEqual(len(removed), 2 * len(ITEM_SUFFIXES))
        self.assertEqual(self.item_files(workspace, "Before"), [])

    def test_ignores_recorded_paths_outside_the_package(self):
        workspace = core.create_mod_workspace("Mod", self.root)
        outside = workspace / "Lamp_IT.uasset"
        outside.write_bytes(b"x")
        core.write_item_plan(workspace, {"items": [
            {"id": "Lamp", "asset_rel": "../Lamp_IT.uasset"}]}, self.root)

        core.delete_custom_item(workspace, "Lamp", self.root)

        self.assertTrue(outside.is_file())


class CustomItemOutputTests(WorkspaceCase):
    """Custom items as something printers make and trades give."""
    LAMP = "/Game/Mods/AOY/Mod/Lamp"

    def setUp(self):
        super().setUp()
        self.workspace = core.create_mod_workspace("Mod", self.root)
        self.add_items(self.workspace, "Mod", "Lamp", "Rock")

    def printers_with(self, ref):
        return [name for name in core.PRINTER_TARGETS if ref in
                core.read_printer_additions(self.workspace, name, self.root)]

    def test_the_printer_editor_offers_custom_items(self):
        stock = {"blueprint_path": "/Game/A_BP", "item_path": "/Game/A/A"}
        plan = core.read_item_plan(self.workspace, self.root)
        plan["items"][0].update(display_name="My lamp", recipe=[
            {"item_path": "/Game/Items/Organic/Organic", "count": 2}])
        core.write_item_plan(self.workspace, plan, self.root)
        with mock.patch.object(core, "effective_printer_recipes",
                               lambda *_a: [dict(stock)]), \
                mock.patch.object(core, "printer_catalog_rows",
                                  return_value={}), \
                mock.patch.object(core, "item_display_names",
                                  return_value={}):
            prep = core.printer_editor_prep(
                self.workspace, list(core.PRINTER_TARGETS), False)
        entry = prep["catalog"][self.LAMP + "_BP"]
        self.assertEqual((entry["display_name"], entry["item_path"],
                          entry["custom"]),
                         ("My lamp", self.LAMP + "_IT/Lamp_IT", True))
        self.assertEqual([(g["item_name"], g["count"])
                          for g in entry["ingredients"]], [("Organic", 2)])
        shown = [e["display_name"] for e in prep["open_state"][
            "Backpack Printer"] if e.get("custom")]
        self.assertCountEqual(shown, ["My lamp", "Rock"])
        self.assertEqual(prep["custom_refs"],
                         {self.LAMP + "_BP", "/Game/Mods/AOY/Mod/Rock_BP"})

    def test_the_catalog_page_follows_the_printer(self):
        def pick(name):
            with mock.patch.object(core, "_write_spot") as write:
                core.set_custom_item_printers(
                    self.workspace, {name: [self.LAMP + "_BP"]}, self.root)
            return [(c.args[1]["id"], c.args[2]["category"].rsplit("_", 1)[-1])
                    for c in write.call_args_list]

        self.assertEqual(pick("Small Printer (T1)"), [("Lamp", "SmFab")])
        self.assertEqual(pick("Small Printer (T1)"), [])     # Already there.
        plan = core.read_item_plan(self.workspace, self.root)
        next(i for i in plan["items"] if i["id"] == "Lamp")["category"] = \
            "/Game/Page/Page"
        core.write_item_plan(self.workspace, plan, self.root)
        self.assertEqual(pick("Medium Printer (T2)"), [])    # Picked by hand.

    def test_a_custom_item_stays_in_the_printers_you_pick(self):
        ref = self.LAMP + "_BP"
        self.assertEqual(self.printers_with(ref), ["Backpack Printer"])
        with mock.patch.object(core, "_write_spot", side_effect=OSError), \
                self.assertRaises(OSError):      # A file that can't be read.
            core.set_custom_item_printers(self.workspace, {
                "Backpack Printer": ["/Game/Mods/AOY/Mod/Rock_BP"],
                "Small Printer (T1)": [ref, "/Game/A_BP"]}, self.root)
        self.assertEqual(self.printers_with(ref), ["Small Printer (T1)"])
        # Only the mod's own items are handled here.
        self.assertEqual(self.printers_with("/Game/A_BP"), [])
        # Saving or adding any item later keeps the choice.
        core.sync_custom_item_integrator(
            self.workspace, core.read_item_plan(self.workspace, self.root),
            self.root)
        self.assertEqual(self.printers_with(ref), ["Small Printer (T1)"])
        core.delete_custom_item(self.workspace, "Lamp", self.root)
        self.assertEqual(self.printers_with(ref), [])

    def test_reverting_the_printers_keeps_custom_items_in_the_backpack(self):
        ref = self.LAMP + "_BP"
        with mock.patch.object(core, "_write_spot") as write:
            core.set_custom_item_printers(
                self.workspace, {"Medium Printer (T2)": [ref]}, self.root)
            core.mark_workspace_editor(self.workspace, "printers", {"x"},
                                       self.root)
            core.revert_workspace_editor(self.workspace, "printers", self.root)
        self.assertEqual(self.printers_with(ref), ["Backpack Printer"])
        # Its catalog page goes there and back with it.
        self.assertEqual([c.args[2]["category"].rsplit("_", 1)[-1]
                          for c in write.call_args_list], ["MedFab", "Backpack"])

    def test_reverting_the_printers_never_deletes_a_custom_item(self):
        entry = {"item_path": self.LAMP + "_IT/Lamp_IT",
                 "catalog_variation": 0}
        group = {"category": "/Game/Cat", "sequence": 3, "base_package": "",
                 "entries": [(0, entry)]}
        with mock.patch.object(core, "_aoytrade_json", return_value={}):
            touched = core.apply_printer_catalog_order(
                self.workspace, "Small Printer (T1)", [group], self.root,
                current_categories={})
        self.assertEqual(touched, [])

    def test_trades_can_give_custom_items(self):
        self.assertEqual(
            [(i["display_name"], i["name"], i["path"]) for i in
             core.custom_item_outputs(self.workspace, self.root)],
            [("Lamp", "Lamp_IT", self.LAMP + "_IT/Lamp_IT"),
             ("Rock", "Rock_IT", "/Game/Mods/AOY/Mod/Rock_IT/Rock_IT")])

    def test_deleting_an_item_removes_its_trades(self):
        table = self.package(self.workspace) / "Astro/Content/Globals" / (
            core.TRADE_VALUE_TABLE_LEAF + ".uasset")
        table.parent.mkdir(parents=True)
        table.write_bytes(b"x")
        rows = [{"ref": -5, "path": "/Game/A", "value": 1.0},
                {"ref": -6, "path": self.LAMP + "_IT", "value": 2.0}]
        with mock.patch.object(core, "read_trade_sections",
                               return_value=[{"rows": rows}]), \
                mock.patch.object(core, "remove_trade_row") as remove:
            core.delete_custom_item(self.workspace, "Lamp", self.root)
        remove.assert_called_once_with(table, 0, -6)

    def test_trades_follow_an_item_whose_mod_was_renamed(self):
        table = self.package(self.workspace) / "Astro/Content/Globals" / (
            core.TRADE_VALUE_TABLE_LEAF + ".uasset")
        table.parent.mkdir(parents=True)
        table.write_bytes(b"x")
        rows = [{"ref": -6, "path": self.LAMP + "_IT", "value": 2.0}]
        with mock.patch.object(core, "read_trade_sections",
                               return_value=[{"rows": rows}]), \
                mock.patch.object(core, "remove_trade_row") as remove, \
                mock.patch.object(core, "add_trade_rows_bulk") as add:
            core.move_item_trades(self.workspace, self.LAMP + "_IT",
                                  "/Game/Mods/AOY/New/Lamp_IT", self.root)
        remove.assert_called_once_with(table, 0, -6)
        add.assert_called_once_with(table, 0, [{
            "name": "Lamp_IT", "value": 2.0,
            "path": "/Game/Mods/AOY/New/Lamp_IT/Lamp_IT"}])

    def test_custom_items_are_listed_where_they_really_are(self):
        with mock.patch.object(core, "item_display_names", return_value={}):
            listed = core.list_item_types(self.workspace, self.root)
        self.assertEqual([e["path"] for e in listed][0],
                         self.LAMP + "_IT/Lamp_IT")
        with self.assertRaisesRegex(ValueError, "ingredients"):
            core.set_recipe_ingredients("x", "y", [
                {"item_path": listed[0]["path"], "count": 1}])


class CatalogEditorTests(WorkspaceCase):
    """Moving items around the research catalog has to survive a save."""
    BAG, LAB = "/Game/Pages/Bag/Bag", "/Game/Pages/Lab/Lab"

    def setUp(self):
        super().setUp()
        self.workspace = core.create_mod_workspace("Mod", self.root)
        self.add_items(self.workspace, "Mod", "Lamp")
        self.lamp = "/Game/Mods/AOY/Mod/Lamp_IT"
        self.items = []
        for name, base, page, seq, var in (
                ("A", "", self.BAG, 1, 0), ("B", "A", "", 0, 1),
                ("C", "A", "", 0, 2), ("X", "", self.BAG, 4, 0),
                ("Y", "X", "", 0, 1), ("Z", "", self.LAB, 0, 0),
                ("Lamp", "", "", 0, 3)):
            package = self.lamp if name == "Lamp" else "/Game/" + name
            self.items.append({
                "display_name": name, "item_path": package, "has_catalog": True,
                "asset_rel": core._game_rel_for_package(package),
                "custom": name == "Lamp", "category": page, "icon_path": "",
                "base_item": base and f"/Game/{base}/{base}",
                "category_sequence": seq, "variation_sequence": var,
                "unlock_cost": 0 if name == "Lamp" else 500,
                "creative_only": name == "B",
                "variant_side": "right" if base else "left"})
        self.data = {"items": self.items, "categories": [
            {"path": self.BAG, "label": "Bag"}, {"path": self.LAB, "label": "Lab"},
            {"path": "/Game/Pages/ItemCategory_All/ItemCategory_All",
             "label": "All"}]}

    def load(self, listed="ABCXYZ"):
        with mock.patch.object(core, "item_editor_data", return_value=self.data), \
                mock.patch.object(core, "_listed_items", return_value={
                    "/Game/" + name for name in listed}):
            pages = core.read_catalog(self.workspace, self.root)
        # Bag and Lab first; the lamp's own page is the real Backpack one.
        return sorted(pages, key=lambda p: ("Bag", "Lab").index(p["label"])
                      if p["label"] in ("Bag", "Lab") else 9)

    def names(self, pages):
        return {page["label"]: [[item["name"] for item in place["items"]]
                                for place in page["places"]] for page in pages}

    def save(self, pages):
        written, self.costs = {}, []
        with mock.patch.object(core, "stage_game_asset"), \
                mock.patch.object(core, "apply_catalog_int_ops",
                                  self.costs.extend), \
                mock.patch.object(
                    core, "_write_item_settings",
                    lambda path, values: written.update(
                        {Path(path).stem: values})):
            self.touched = core.save_catalog(self.workspace, pages, self.root)
        return written

    def test_the_pages_look_like_the_game(self):
        pages = self.load()
        self.assertEqual(self.names(pages[:2]), {
            "Bag": [["A", "B", "C"], ["X", "Y"]], "Lab": [["Z"]]})
        self.assertNotIn("All", self.names(pages))
        self.assertEqual(pages[0]["places"][0]["items"][0]["cost"], 500)
        self.assertIsNone(pages[0]["places"][0]["items"][1]["cost"])

    def test_items_the_game_never_lists_are_marked(self):
        items = self.load("ABXYZ")[0]["places"][0]["items"]
        self.assertEqual([item["shown"] for item in items], [True, True, False])

    def test_the_exploration_page_only_shows_what_you_put_there(self):
        page = "/Game/X/ItemCategory_Exploration/ItemCategory_Exploration"
        self.data["categories"].append({"path": page, "label": "Exploration"})
        self.items[5].update(category=page, item_path=
                             "/Game/GlitchShelter_T4_Starter_IT")
        listed = ["GlitchShelter_T4_Starter_IT", *"ABCXY"]
        places = next(p for p in self.load(listed)
                      if p["path"] == page)["places"]
        self.assertEqual([i["shown"] for i in places[0]["items"]], [False])
        self.items[3]["category"] = page
        places = next(p for p in self.load() if p["path"] == page)["places"]
        self.assertTrue(any(i["shown"] for p in places for i in p["items"]))

    def test_every_list_of_items_players_can_have_counts(self):
        def read(_op, path):
            return {"items": [{"item_path": "/Game/" + Path(path).stem}]}
        with mock.patch.object(core, "_aoytrade_json", side_effect=read), \
                mock.patch.object(Path, "is_file", return_value=True):
            self.assertEqual(core._listed_items(self.root), {
                "/Game/MasterItemList", "/Game/BaseGameInitialKnownItemList",
                "/Game/GW_InitialKnownItemList"})

    def test_nothing_is_written_when_nothing_moved(self):
        self.items.pop()                # The lamp still needs a page.
        self.assertEqual(self.save(self.load()), {})
        self.assertEqual((self.touched, self.costs), ([], []))

    def test_an_item_joins_another_row(self):
        pages = self.load()
        first, second = pages[0]["places"][:2]
        second["items"].append(first["items"].pop(1))
        written = self.save(pages)
        self.assertEqual(written["B"], {
            "base_item": "/Game/X/X", "category": None, "side": "right",
            "category_sequence": 4, "variation_sequence": 2})
        self.assertEqual(set(written) - {"Lamp_IT"}, {"B"})
        self.assertEqual(self.touched, ["Astro/Content/B.uasset"])

    def test_the_rest_of_a_row_stays_when_its_first_item_leaves(self):
        pages = self.load()
        first = pages[0]["places"][0]["items"].pop(0)
        pages[1]["places"].append({"items": [first]})
        written = self.save(pages)
        self.assertEqual(written["B"], {
            "base_item": None, "category": self.BAG,
            "category_sequence": 1, "variation_sequence": 0})
        self.assertEqual(written["C"]["base_item"], "/Game/B/B")
        self.assertEqual((written["A"]["category"],
                          written["A"]["category_sequence"]), (self.LAB, 1))

    def test_swapping_changes_only_what_swapped(self):
        pages = self.load()
        places = pages[0]["places"]
        places[0], places[1] = places[1], places[0]
        places[1]["items"][1:] = places[1]["items"][:0:-1]
        written = self.save(pages)
        written.pop("Lamp_IT", None)
        self.assertEqual(written, {
            "X": {"category_sequence": 1}, "A": {"category_sequence": 4},
            "C": {"variation_sequence": 1}, "B": {"variation_sequence": 2}})

    def test_your_item_never_leads_the_games_items(self):
        pages = self.load()
        lamp = pages[2]["places"].pop()
        pages[1]["places"][0]["items"].insert(0, lamp["items"][0])
        written = self.save(pages)
        self.assertEqual(written["Lamp_IT"]["base_item"], "/Game/Z/Z")
        self.assertNotIn("Z", written)
        entry = core.read_item_plan(self.workspace, self.root)["items"][0]
        self.assertEqual(entry["spot"]["base_item"], "/Game/Z/Z")
        self.assertNotIn(entry["asset_rel"], self.touched)

    def test_an_item_from_an_older_build_gets_the_page_for_its_size(self):
        plan = core.read_item_plan(self.workspace, self.root)
        plan["items"][0]["size"] = 3
        core.write_item_plan(self.workspace, plan, self.root)
        page = self.load()[2]
        self.assertTrue(page["path"].endswith("ItemCategory_MedFab"))
        written = self.save([page])["Lamp_IT"]
        self.assertEqual((written["category"], written["category_sequence"]),
                         (page["path"], 90))

    def test_reverting_the_catalog_puts_your_items_back(self):
        plan = core.read_item_plan(self.workspace, self.root)
        plan["items"][0].update(spot={"base_item": "/Game/Z/Z"},
                                printers=["Small Printer (T1)"])
        core.write_item_plan(self.workspace, plan, self.root)
        core.mark_workspace_editor(self.workspace, "catalog",
                                   ["Astro/Content/A.uasset"], self.root)
        with mock.patch.object(core, "_write_item_settings") as write:
            core.revert_workspace_editor(self.workspace, "catalog", self.root)
        self.assertIsNone(write.call_args.args[1]["base_item"])
        entry = core.read_item_plan(self.workspace, self.root)["items"][0]
        self.assertNotIn("spot", entry)
        self.assertEqual(entry["printers"], ["Small Printer (T1)"])

    def test_a_new_cost_is_saved(self):
        pages = self.load()
        pages[0]["places"][0]["items"][0]["cost"] = 0
        self.save(pages)
        self.assertEqual([(op["prop"], op["value"]) for op in self.costs],
                         [("UnlockCost", 0)])
        self.assertEqual(self.touched, ["Astro/Content/A.uasset"])

    def test_your_own_item_can_have_a_price_and_keeps_it(self):
        lamp = lambda pages: pages[2]["places"][0]["items"][0]  # noqa: E731
        pages = self.load()
        self.assertEqual(lamp(pages)["cost"], 0)
        lamp(pages)["cost"] = 750
        self.save(pages)
        self.assertEqual([op["value"] for op in self.costs], [750])
        self.assertEqual(self.touched, [])
        entry = core.read_item_plan(self.workspace, self.root)["items"][0]
        self.assertEqual(entry["unlock_cost"], 750)
        # Building it again asks for the same price.
        with mock.patch.object(core, "_kit_spec_from_changes",
                               side_effect=OSError("stop")) as spec:
            with self.assertRaisesRegex(OSError, "stop"):
                core.update_custom_item(self.workspace, "Lamp", {}, self.root)
        self.assertEqual(spec.call_args.args[0]["unlock_cost"], 750)

    def test_reverting_the_catalog_makes_your_items_free_again(self):
        plan = core.read_item_plan(self.workspace, self.root)
        plan["items"][0]["unlock_cost"] = 750
        core.write_item_plan(self.workspace, plan, self.root)
        core.mark_workspace_editor(self.workspace, "catalog",
                                   ["Astro/Content/A.uasset"], self.root)
        with mock.patch.object(core, "apply_catalog_int_ops") as ops:
            core.revert_workspace_editor(self.workspace, "catalog", self.root)
        self.assertEqual(ops.call_args.args[0][0]["value"], 0)
        entry = core.read_item_plan(self.workspace, self.root)["items"][0]
        self.assertNotIn("unlock_cost", entry)

    def test_a_row_reads_left_first_item_right_like_the_game(self):
        a, b, c = self.items[:3]
        a["variation_sequence"] = 9     # The first item's own is not used.
        self.assertEqual(self.names(self.load())["Bag"][0], ["A", "B", "C"])
        b["variant_side"] = c["variant_side"] = "left"
        self.assertEqual(self.names(self.load())["Bag"][0], ["C", "B", "A"])
        self.items.pop()
        self.assertEqual(self.save(self.load()), {})

    def test_your_item_between_the_games_lands_right_of_the_first(self):
        pages = self.load()
        lamp = pages[2]["places"].pop()["items"][0]
        pages[0]["places"][0]["items"].insert(1, lamp)
        written = self.save(pages)
        self.assertEqual((written["Lamp_IT"]["side"],
                          written["Lamp_IT"]["variation_sequence"]),
                         ("right", 1))
        self.assertEqual((written["B"], written["C"]), (
            {"variation_sequence": 2}, {"variation_sequence": 3}))

    def test_your_item_before_the_first_goes_to_its_left(self):
        pages = self.load()
        lamp = pages[2]["places"].pop()["items"][0]
        pages[1]["places"][0]["items"].insert(0, lamp)
        written = self.save(pages)
        self.assertEqual((written["Lamp_IT"]["side"],
                          written["Lamp_IT"]["variation_sequence"]), ("left", 1))
        self.assertEqual(set(written), {"Lamp_IT"})

    def test_a_game_item_moved_to_the_front_becomes_the_first(self):
        pages = self.load()
        items = pages[0]["places"][0]["items"]
        items.insert(0, items.pop(1))
        written = self.save(pages)
        self.assertIsNone(written["B"]["base_item"])
        self.assertEqual(written["A"]["base_item"], "/Game/B/B")
        self.assertEqual([written[n]["side"] for n in "AC"], ["right"] * 2)
        self.assertLess(written["A"]["variation_sequence"],
                        written["C"].get("variation_sequence", 2))

    def test_an_item_moved_before_this_fix_is_put_right(self):
        lamp = self.items[-1]
        lamp.update(base_item="/Game/A/A", variation_sequence=2,
                    variant_side="left")
        self.items[2]["variation_sequence"] = 3
        plan = core.read_item_plan(self.workspace, self.root)
        spot = {"base_item": "/Game/A/A", "category": None,
                "category_sequence": 1, "variation_sequence": 2}
        plan["items"][0]["spot"] = spot
        core.write_item_plan(self.workspace, plan, self.root)
        pages = self.load()
        self.assertEqual(self.names(pages)["Bag"][0], ["A", "B", "Lamp", "C"])
        self.assertEqual(self.save(pages)["Lamp_IT"]["side"], "right")
        with mock.patch.object(core, "_write_item_settings") as write:
            core._write_spot(self.workspace, plan["items"][0], spot, self.root)
        self.assertEqual(write.call_args.args[1]["side"], "right")

    def test_editing_an_item_keeps_the_place_it_was_moved_to(self):
        spot = {"base_item": "/Game/Z/Z", "category": None,
                "category_sequence": 4, "variation_sequence": 2}
        same = {"category": "", "category_sequence": 4, "variation_sequence": 2}
        self.assertFalse(core._picks_place(same, spot))
        self.assertFalse(core._picks_place({}, spot))
        self.assertTrue(core._picks_place({**same, "category": self.BAG}, spot))
        self.assertTrue(core._picks_place(
            {**same, "category": ""}, {**spot, "category": self.BAG}))


class MovePrinterItemTests(WorkspaceCase):
    """Moving items between a printer's categories has to survive a save."""
    CAT = "/Game/Cat"

    def setUp(self):
        super().setUp()
        self.workspace = core.create_mod_workspace("Mod", self.root)
        self.add_items(self.workspace, "Mod", "Lamp")
        self.lamp = "/Game/Mods/AOY/Mod/Lamp_IT"
        # Two rows: A (A, B, and C that no printer makes) and X (X, Y).
        self.known = {}
        for name, base, seq, var in (("A", "", 1, 0), ("B", "A", 0, 1),
                                     ("C", "A", 0, 2), ("X", "", 2, 0),
                                     ("Y", "X", 0, 1), ("Lamp", "", 0, 0)):
            package = self.lamp if name == "Lamp" else "/Game/" + name
            self.known[package] = {
                "package": package, "base_item": base and "/Game/" + base,
                "category": "" if base or name == "Lamp" else self.CAT,
                "category_sequence": seq, "variation_sequence": var}

    def item(self, package, variation, base, moved=False):
        return (0, {"item_path": f"{package}/{package.rsplit('/', 1)[-1]}",
                    "catalog_variation": variation, "catalog_moved": moved,
                    "catalog_base_package": base})

    def row(self, key, base, sequence, *entries, category=CAT):
        return {"key": key, "category": category, "sequence": sequence,
                "base_package": base, "entries": list(entries)}

    def save(self, *rows):
        """Save the rows and give the settings written for each item."""
        written = {}

        def write(path, settings):
            written.setdefault(Path(path).stem, {}).update(settings)

        with mock.patch.object(core, "_catalog_packages",
                               return_value=self.known), \
                mock.patch.object(core, "stage_game_asset"), \
                mock.patch.object(core, "apply_catalog_int_ops"), \
                mock.patch.object(core, "_write_item_settings", write):
            self.touched = core.apply_printer_catalog_order(
                self.workspace, "Small Printer (T1)", rows, self.root)
        return written

    def test_a_moved_item_joins_the_other_category(self):
        written = self.save(
            self.row("a", "/Game/A", 1, self.item("/Game/A", 0, "/Game/A")),
            self.row("x", "/Game/X", 2, self.item("/Game/X", 0, "/Game/X"),
                     self.item("/Game/Y", 1, "/Game/X"),
                     self.item("/Game/B", 2, "/Game/X", True)))
        self.assertEqual(written, {"B": {
            "base_item": "/Game/X/X", "category": None,
            "category_sequence": 2, "variation_sequence": 2,
            "side": "right"}})
        self.assertEqual(self.touched, ["Astro/Content/B.uasset"])

    def test_the_rest_stay_when_the_first_item_moves_away(self):
        written = self.save(
            self.row("a", "/Game/A", 1, self.item("/Game/B", 1, "/Game/A")),
            self.row("x", "/Game/X", 2, self.item("/Game/X", 0, "/Game/X"),
                     self.item("/Game/A", 1, "/Game/X", True)))
        self.assertEqual(written["A"]["base_item"], "/Game/X/X")
        self.assertEqual((written["B"]["base_item"], written["B"]["category"],
                          written["B"]["category_sequence"]),
                         (None, "/Game/Cat/Cat", 1))
        self.assertEqual(written["C"], {"base_item": "/Game/B/B",
                                        "category": None})
        self.assertEqual(set(written), {"A", "B", "C"})

    def test_a_new_category_is_saved(self):
        written = self.save(
            self.row("a", "/Game/A", 1, self.item("/Game/A", 0, "/Game/A")),
            self.row("__blank1", "", 10 ** 9, category="", *[
                self.item("/Game/B", 0, "", True),
                self.item("/Game/Y", 1, "", True)]))
        self.assertEqual((written["B"]["category"],
                          written["B"]["category_sequence"]),
                         ("/Game/Cat/Cat", 3))
        self.assertEqual(written["Y"]["base_item"], "/Game/B/B")

    def test_your_own_item_keeps_its_new_place(self):
        written = self.save(self.row(
            "x", "/Game/X", 2, self.item("/Game/X", 0, "/Game/X"),
            self.item(self.lamp, 1, "/Game/X", True)))
        self.assertEqual(written["Lamp_IT"]["base_item"], "/Game/X/X")
        # Not listed, so Revert Changes can't delete the item's file.
        self.assertEqual(self.touched, [])

        def build(ws, name, _spec, _root=None):
            return self.stage_item(ws, name, "Mod")

        with mock.patch.object(core, "build_kit_item", build), \
                mock.patch.object(core, "_write_item_settings") as write:
            core.update_custom_item(self.workspace, "Lamp", {}, self.root)
            self.assertEqual(write.call_args.args[1], written["Lamp_IT"])
            write.reset_mock()
            core.mark_workspace_editor(self.workspace, "printers", {"x"},
                                       self.root)
            core.revert_workspace_editor(self.workspace, "printers", self.root)
            self.assertIsNone(write.call_args.args[1]["base_item"])
            write.reset_mock()
            core.update_custom_item(self.workspace, "Lamp", {}, self.root)
            write.assert_not_called()

    def test_vanilla_items_never_hang_on_your_own_item(self):
        self.known[self.lamp]["category"] = self.CAT
        written = self.save(self.row(
            "l", self.lamp, 0, self.item(self.lamp, 0, self.lamp),
            self.item("/Game/B", 1, self.lamp, True)))
        self.assertIsNone(written["B"]["base_item"])
        self.assertEqual(written["Lamp_IT"]["base_item"], "/Game/B/B")


class UpdateRenamedItemTests(WorkspaceCase):
    def test_rebuild_after_rename_moves_the_item_to_the_new_mod_path(self):
        workspace = core.create_mod_workspace("Before", self.root)
        self.add_items(workspace, "Before", "Lamp", "LampBig")
        workspace = core.update_mod_metafile(
            workspace, 0, "After", "0.1.0", self.root)

        # The real build needs Unreal and the ModdingKit.
        def build(ws, name, _spec, _root=None):
            return self.stage_item(ws, name, "After")

        with mock.patch.object(core, "build_kit_item", build):
            core.update_custom_item(workspace, "Lamp", {}, self.root)

        old_files = self.item_files(workspace, "Before")
        self.assertEqual(len(old_files), 2 * len(ITEM_SUFFIXES))
        self.assertTrue(all(n.startswith("LampBig") for n in old_files))
        self.assertIn("Lamp_IT.uasset", self.item_files(workspace, "After"))
        entries = self.metadata(workspace)["integrator"]["item_list_entries"]
        self.assertEqual(entries[core.MASTER_ITEM_LIST]["ItemTypes"],
                         ["/Game/Mods/AOY/After/Lamp_IT",
                          "/Game/Mods/AOY/Before/LampBig_IT"])


class RebuildAllTests(WorkspaceCase):
    GAME_ITEM = "Astro/Content/Items/ItemTypes/Components/Shelter_T2_IT.uasset"

    def rebuild(self, *names, fail="", spot=None, broken_recipe="", uses=None,
                missions=(), ready_made=""):
        workspace = core.create_mod_workspace("Mod", self.root)
        self.add_items(workspace, "Mod", *names)
        changed = core.mod_game_asset(workspace, self.GAME_ITEM, self.root)
        changed.parent.mkdir(parents=True, exist_ok=True)
        changed.write_bytes(b"x")
        core.mark_workspace_editor(workspace, "printers", [self.GAME_ITEM],
                                   self.root)
        self.steps = []
        if spot:
            plan = core.read_item_plan(workspace, self.root)
            plan["items"][0]["spot"] = spot
            core.write_item_plan(workspace, plan, self.root)
        if ready_made:
            plan = core.read_item_plan(workspace, self.root)
            for item in plan["items"]:
                item["ready_made"] = item["id"] == ready_made
            core.write_item_plan(workspace, plan, self.root)
        if uses:
            plan = core.read_item_plan(workspace, self.root)
            by_id = {item["id"]: item for item in plan["items"]}
            for name, used in uses.items():
                by_id[name]["logic"] = {"nodes": [
                    {"item": by_id[used]["it_ref"]}]}
            core.write_item_plan(workspace, plan, self.root)
        if missions:
            core.write_mission_plan(workspace, {"missions": list(missions)},
                                    self.root)
        self.specs, self.said = {}, []
        self.workspace = workspace

        def build(ws, name, spec, _root=None):
            if name == fail:
                raise OSError("Unreal said no")
            self.specs[name] = spec
            self.steps.append(f"build {name}")
            return self.stage_item(ws, name, "Mod")

        def mission(_template, plan, out):
            self.steps.append(f"mission {plan[0]['id']}")
            self.assertEqual(out.name, "AOYCustomMissions.uasset")

        def scan(command, content, listing=None, **_kwargs):
            if command == "resave-assets":
                self.steps.append("save everything")
                self.assertTrue((Path(content) / "Items").is_dir())
                return {"saved": [], "failed": [
                    {"file": "Items/Odd.uasset", "error": "unreadable"}]
                    if fail == "Odd" else []}
            self.assertEqual(command, "item-scan")
            files = json.loads(Path(listing).read_text(encoding="utf-8"))
            return {"items": [{"file": f, "category_sequence": 7,
                               "variation_sequence": 2} for f in files]}

        def read(path, _export):
            return [{"item_ref": -3, "item_path": "/Game/Made/" +
                     Path(path).stem, "count": 4}]

        def save(path, _export, wanted, **_kwargs):
            name = Path(path).stem
            if name == broken_recipe:
                raise OSError("bad recipe")
            self.steps.append(f"recipe {name}")
            self.saved[name] = wanted

        self.saved = {}
        with mock.patch.object(core, "build_kit_item", build), \
                mock.patch.object(core, "_write_spot"), \
                mock.patch.object(core, "read_asset_recipe", read), \
                mock.patch.object(core, "set_recipe_ingredients", save), \
                mock.patch.object(core, "apply_item_logic"), \
                mock.patch.object(core, "build_mission_asset", mission), \
                mock.patch.object(core, "_aoytrade_json", side_effect=scan):
            failed = core.rebuild_all_assets(
                workspace, self.said.append, self.root)
        self.entries = core.read_item_plan(workspace, self.root)["items"]
        return failed

    def test_every_item_is_rebuilt_where_it_was_in_the_catalog(self):
        self.assertEqual(self.rebuild("Lamp", "Rock"), [])
        self.assertEqual([(n, s["category_sequence"], s["variation_sequence"])
                          for n, s in self.specs.items()],
                         [("Lamp", 7, 2), ("Rock", 7, 2)])
        self.assertIn("Lamp (1 of 2)", self.said[0])
        self.assertIn("Rock (2 of 2)", self.said[1])

    def test_recipes_are_saved_again_after_all_the_items(self):
        self.assertEqual(self.rebuild("Lamp", "Rock"), [])
        self.assertEqual(self.steps, [
            "build Lamp", "build Rock", "recipe Lamp_IT", "recipe Rock_IT",
            "recipe Shelter_T2_IT", "save everything"])
        self.assertTrue(any("recipes" in words for words in self.said))
        # The recipe in the item's file wins: the printer editor changes it
        # there. Numbers inside a rebuilt file differ, so only the path counts.
        wanted = [{"item_path": "/Game/Made/Lamp_IT", "count": 4}]
        self.assertEqual(self.specs["Lamp"]["recipe"], wanted)
        self.assertEqual(self.saved["Lamp_IT"], wanted)
        self.assertEqual(self.entries[0]["recipe"], wanted)

    def test_a_ready_made_item_is_left_as_it_is(self):
        # It was made outside AOY, which would build a plain item over it.
        self.assertEqual(self.rebuild("Aero", "Rock", ready_made="Aero"), [])
        self.assertEqual(list(self.specs), ["Rock"])
        self.assertIn("Rock (1 of 1)", self.said[0])
        self.assertIn("Aero_IT.uasset", self.item_files(self.workspace, "Mod"))
        with mock.patch.object(core, "build_kit_item") as build, \
                self.assertRaisesRegex(ValueError, "ready-made"):
            core.update_custom_item(self.workspace, "Aero", {"name": "B"},
                                    self.root)
        build.assert_not_called()

    def test_an_item_another_one_uses_is_built_first(self):
        self.assertEqual(self.rebuild(
            "Lamp", "LampBig", "Rock",
            uses={"Lamp": "Rock", "Rock": "LampBig"}), [])
        self.assertEqual(self.steps[:3],
                         ["build LampBig", "build Rock", "build Lamp"])
        # Two that use each other still get built, once each.
        self.root = self.root / "again"
        self.root.mkdir()
        self.rebuild("Lamp", "Rock", uses={"Lamp": "Rock", "Rock": "Lamp"})
        self.assertCountEqual(self.steps[:2], ["build Lamp", "build Rock"])

    def test_missions_are_built_after_the_items_and_before_the_last_save(self):
        self.assertEqual(self.rebuild("Lamp", missions=[{"id": "M1"}]), [])
        self.assertEqual(self.steps, [
            "build Lamp", "recipe Lamp_IT", "recipe Shelter_T2_IT",
            "mission M1", "save everything"])
        self.assertEqual(self.metadata(self.workspace)["integrator"]
                         ["mission_trailheads"],
                         ["/Game/Missions/AOYCustomMissions"])

    def test_changed_game_slots_are_made_before_the_items(self):
        with mock.patch.object(core, "rebuild_game_slots", side_effect=(
                lambda *_: self.steps.append("game slots"))):
            self.rebuild("Lamp")
        self.assertEqual(self.steps[:2], ["game slots", "build Lamp"])

    def test_mission_gamerules_are_made_again(self):
        rules = {"MissionsInCreative": True}

        def rebuild():
            with mock.patch.object(core, "apply_mission_gamerules") as apply:
                self.assertEqual(self.rebuild(), [])
            return apply

        self.assertFalse(rebuild().called)       # This mod has no such rules.
        create = core.create_mod_workspace

        def create_with_rules(*args):
            workspace = create(*args)
            (workspace / ".aoy_gamerules.json").write_text(json.dumps(rules))
            return workspace

        self.root = self.root / "again"
        self.root.mkdir()
        with mock.patch.object(core, "create_mod_workspace",
                               create_with_rules):
            rebuild().assert_called_once_with(
                self.workspace, True, True, self.root)

    def test_a_mod_without_items_is_rebuilt_too(self):
        self.assertEqual(self.rebuild(), [])
        self.assertEqual(self.steps, ["recipe Shelter_T2_IT",
                                      "save everything"])

    def test_a_file_that_cant_be_saved_is_named_without_its_folder(self):
        self.assertEqual(self.rebuild(fail="Odd"), ["Odd: unreadable"])

    def test_a_broken_recipe_is_named_and_the_others_still_save(self):
        self.assertEqual(self.rebuild("Lamp", "Rock", broken_recipe="Lamp_IT"),
                         ["Recipe of Lamp: bad recipe"])
        self.assertIn("recipe Rock_IT", self.steps)

    def test_a_place_picked_in_the_printer_editor_stays(self):
        spot = {"category": "/Game/C", "category_sequence": 3,
                "variation_sequence": 0, "base_item": None}
        self.rebuild("Lamp", spot=spot)
        self.assertEqual(self.entries[0]["spot"], spot)

    def test_one_broken_item_does_not_stop_the_others(self):
        self.assertEqual(self.rebuild("Lamp", "Rock", fail="Lamp"),
                         ["Lamp: Unreal said no"])
        self.assertEqual(list(self.specs), ["Rock"])


class UndoTests(WorkspaceCase):
    def edited_then_changed(self, priority, version):
        workspace = core.create_mod_workspace("Mod", self.root)
        asset = self.package(workspace) / "asset.txt"
        asset.write_text("old")
        core.backup_workspace(workspace, "save", self.root)
        asset.write_text("new")
        return core.update_mod_metafile(
            workspace, priority, "Mod", version, self.root)

    def test_undo_after_version_change_keeps_one_package(self):
        workspace = self.edited_then_changed(0, "0.2.0")

        core.restore_workspace_undo(workspace, self.root)

        self.assertEqual(self.package_dirs(workspace), ["000-Mod-0.2.0"])
        self.assertEqual(
            (self.package(workspace) / "asset.txt").read_text(), "old")
        self.assertEqual(self.metadata(workspace)["version"], "0.2.0")

    def test_undo_after_priority_change_keeps_one_package(self):
        workspace = self.edited_then_changed(7, "0.1.0")

        core.restore_workspace_undo(workspace, self.root)

        self.assertEqual(self.package_dirs(workspace), ["007-Mod-0.1.0"])
        self.assertEqual(
            (self.package(workspace) / "asset.txt").read_text(), "old")


    def test_undoing_an_item_deletion_restores_its_registration(self):
        workspace = core.create_mod_workspace("Mod", self.root)
        self.add_items(workspace, "Mod", "Lamp")
        core.backup_workspace(workspace, "Delete Item", self.root)
        core.delete_custom_item(workspace, "Lamp", self.root)

        core.restore_workspace_undo(workspace, self.root)

        plan = core.read_item_plan(workspace, self.root)
        self.assertEqual([i["id"] for i in plan["items"]], ["Lamp"])

    def test_undoing_an_item_creation_removes_its_registration(self):
        workspace = core.create_mod_workspace("Mod", self.root)
        core.backup_workspace(workspace, "Create Item", self.root)
        self.add_items(workspace, "Mod", "Lamp")

        core.restore_workspace_undo(workspace, self.root)

        plan = core.read_item_plan(workspace, self.root)
        self.assertEqual(plan["items"], [])


class KitBuildTests(WorkspaceCase):
    def test_build_script_only_deletes_the_items_own_kit_assets(self):
        unreal = mock.MagicMock()
        library = unreal.EditorAssetLibrary
        library.list_assets.return_value = [
            f"/Game/Mods/AOY/Mod/{n}.{n}"
            for n in ("Lamp_BP", "LampMesh", "LampBig_BP", "Lamp_Big_IT")]
        script = core._kit_item_script(
            "/Game/Mods/AOY/Mod", "Lamp", {},
            (self.root / "result.json").as_posix())

        with mock.patch.dict(sys.modules, unreal=unreal), \
                mock.patch("os._exit"):
            exec(compile(script, "build_item.py", "exec"), {})

        deleted = [c.args[0] for c in library.delete_asset.call_args_list]
        self.assertEqual(deleted, ["/Game/Mods/AOY/Mod/Lamp_BP.Lamp_BP",
                                   "/Game/Mods/AOY/Mod/LampMesh.LampMesh"])

    LOOK = {"icon_object": "/Game/UI/Star/Star",
            "mesh_object": "/Game/Models/Rock/Rock",
            "category": "/Game/Pages/Tools/Tools",
            "square_icon_background": True, "surface_source": "C:/a.png"}

    def looked(self, spec):
        """What the helper is asked to put on a freshly built item."""
        asked = {}

        def helper(command, _asset, data, **_options):
            asked[command] = json.loads(Path(data).read_text("utf-8"))
            return {}

        with mock.patch.object(core, "_aoytrade_json", helper):
            core._apply_item_look(self.root / "Lamp_IT.uasset", spec)
        return asked

    def test_game_icons_and_models_are_put_on_the_built_item(self):
        asked = self.looked(self.LOOK)
        self.assertEqual(asked["item-set"], {
            "icon": "/Game/UI/Star/Star", "crate_icon": True,
            "catalog_mesh": "/Game/Models/Rock/Rock",
            "category": "/Game/Pages/Tools/Tools",
            "square_icon_background": True})

    def bodied(self, spec, bounds=((0, 0, 10), (350, 175, 100))):
        """What the helper is asked to add so the item can stand and plug in."""
        model = self.root / "game" / "Astro/Content/Models/Rock.uasset"
        model.parent.mkdir(parents=True, exist_ok=True)
        model.write_bytes(b"x")
        asked = {}

        def helper(command, _asset, *data, **_options):
            if command == "mesh-bounds":
                return {"origin": list(bounds[0]), "extent": list(bounds[1])}
            asked[command] = json.loads(Path(data[-1]).read_text("utf-8"))
            return {}

        with mock.patch.object(core, "_aoytrade_json", helper), \
                mock.patch.object(core, "get_extracted_game_path",
                                  lambda *_args: self.root / "game"):
            core._add_item_body(self.root / "Lamp_BP.uasset",
                                "/Game/Mods/AOY/Mod", "Lamp", spec, self.root)
        return asked

    def test_a_huge_model_is_shrunk_to_the_chosen_size(self):
        small = core.fit_model((0, 0, 10), (350, 175, 100), 1)
        self.assertAlmostEqual(small["half"][0] * 2, 100)
        self.assertAlmostEqual(small["scale"], 1 / 7)
        # Its lowest point ends up on the ground.
        self.assertAlmostEqual(small["offset"][2], 90 / 7)
        widths = [core.fit_model((0, 0, 0), (1, 1, .1), n)["half"][0]
                  for n in range(5)]
        self.assertEqual(widths, sorted(set(widths)))
        tall = core.fit_model((0, 0, 0), (1, 1, 100), 1)
        self.assertLess(tall["half"][2] * 2, 130)

    def test_the_model_is_only_for_looks_and_sits_in_a_solid_body(self):
        asked = self.bodied({**self.LOOK, "size": 1})
        part, = asked["bp-add-components"]["components"]
        props = {p["name"]: p for p in part["props"]}
        self.assertEqual(props["StaticMesh"]["value"], "/Game/Models/Rock/Rock")
        self.assertAlmostEqual(props["RelativeScale3D"]["value"][0], 1 / 7)
        self.assertEqual(props["BodyInstance"]["type"], "no_collision")
        self.assertEqual(props["OverrideMaterials"]["value"],
                         "/Game/Mods/AOY/Mod/LampSurfaceMat/LampSurfaceMat")

    def test_every_item_gets_a_base_of_its_size_to_stand_on(self):
        bases = set()
        for size in range(1, 5):
            asked = self.bodied({**self.LOOK, "size": size})
            base = asked["bp-add-child-slots"]["slots"][0]
            self.assertEqual(base["name"], "BodySlot")
            self.assertEqual(base["rotation"], [0, 0, 180])
            bases.add(base["slot_class"])
            self.assertEqual(asked["bp-add-function"],
                             {"return_slot": "BodySlot"})
        self.assertEqual(len(bases), 4)

    def test_an_io_is_a_real_cable_plug_and_follows_the_shrunk_model(self):
        asked = self.bodied({**self.LOOK, "size": 1,
                             "connectors": [[70, 0, 10, 90, 0, 0, "1"]]})
        plug = asked["bp-add-child-slots"]["slots"][1]
        self.assertEqual(plug["name"], "IO1")
        self.assertEqual(plug["slot_class"],
                         "/Game/Slots/PowerSlot_StreamingCable")
        for got, wanted in zip(plug["location"], (10, 0, 100 / 7)):
            self.assertAlmostEqual(got, wanted)
        self.assertEqual(plug["rotation"], [90, 0, 0])

    def test_a_plug_can_have_a_longer_or_shorter_cable(self):
        asked = self.bodied({**self.LOOK, "size": 1, "connectors": [
            [0, 0, 0, 0, 0, 0, "1", "cable_plug", "20"],
            [0, 0, 0, 0, 0, 0, "2", "cable_plug", "12"],
            [0, 0, 0, 0, 0, 0, "3", "cable_plug", "power_io"],
            [0, 0, 0, 0, 0, 0, "4", "cable_plug", "99999"],
            [0, 0, 0, 0, 0, 0, "5", "t2", "20"]]})
        game = "/Game/Slots/PowerSlot_StreamingCable"
        self.assertEqual(
            [slot["slot_class"] for slot in
             asked["bp-add-child-slots"]["slots"][1:]],
            ["/Game/Mods/AOY/Mod/AOYPlug_20", game, game,
             f"/Game/Mods/AOY/Mod/AOYPlug_{core.CABLE_METERS[1]}",
             "/Game/Mods/AOY/Mod/AOYOff_ChassisSlot"])

    def test_a_cable_is_dragged_as_far_as_asked_and_snaps_later(self):
        script = core._kit_item_script("/Game/Mods/AOY/Mod", "Lamp", {
            "cables": [20, 5]}, "result.json")
        compile(script, "build_item.py", "exec")
        for words in ("'AOYCable_20'", "'AOYPlug_20'", "'AOYCable_5'",
                      "'DragDistance': 2000.0", "'BreakDistance': 2100.0",
                      "'DragDistance': 500.0", "'BreakDistance': 600.0"):
            self.assertIn(words, script)

    def test_an_io_slot_type_picks_its_game_slot_class(self):
        asked = self.bodied({**self.LOOK, "size": 1, "connectors": [
            [70, 0, 10, 0, 0, 0, "1", "t2"],
            [70, 0, 10, 0, 0, 0, "2", "t4"],
            [70, 0, 10, 0, 0, 0, "3", "cable_plug"]]})
        slots = asked["bp-add-child-slots"]["slots"][1:]
        self.assertEqual(
            [slot["slot_class"] for slot in slots],
            ["/Game/Mods/AOY/Mod/AOYOff_ChassisSlot",
             "/Game/Mods/AOY/Mod/AOYOff_XLChassisSlot_Extended",
             "/Game/Slots/PowerSlot_StreamingCable"])
        self.assertTrue(all(slot.get("variable") for slot in slots))

    def test_a_custom_slot_type_uses_the_generic_game_slot(self):
        asked = self.bodied({**self.LOOK, "size": 1,
                             "slot_types": [{"id": "twin_port",
                                             "name": "Twin Port"}],
                             "connectors": [
                                 [70, 0, 10, 0, 0, 0, "1", "twin_port"],
                                 [70, 0, 10, 0, 0, 0, "2", "t2"]]})
        slots = asked["bp-add-child-slots"]["slots"][1:]
        self.assertEqual(
            [slot["slot_class"] for slot in slots],
            ["/Game/Mods/AOY/Mod/AOYOff_Any_Slot",
             "/Game/Mods/AOY/Mod/AOYOff_ChassisSlot"])
        self.assertEqual([slot["name"] for slot in slots], ["IO1", "IO2"])

    def test_only_what_a_board_links_carries_power(self):
        drawn = {"id": "9", "slot_class": "/Game/Mods/AOY/Mod/AOYSlot_9"}
        spec = {**self.LOOK, "size": 2, "slot_types": [drawn], "connectors": [
            [0, 0, 0, 0, 0, 0, "1", "t2"], [0, 0, 0, 0, 0, 0, "2", "9"]]}

        def classes(linked):
            asked = self.bodied({**spec, "power_links": linked})
            return [slot["slot_class"].rsplit("/", 1)[-1]
                    for slot in asked["bp-add-child-slots"]["slots"]]

        self.assertEqual(classes([]), ["AOYOff_Chassis_BodySlot",
                                       "AOYOff_ChassisSlot", "AOYSlot_9_Off"])
        self.assertEqual(classes(["1", "2", "base"]),
                         ["Chassis_BodySlot", "ChassisSlot", "AOYSlot_9"])
        # Nothing to cut off on an item without IOs.
        asked = self.bodied({**self.LOOK, "size": 2})
        self.assertEqual(asked["bp-add-child-slots"]["slots"][0]["slot_class"],
                         "/Game/Slots/ChassisSlots/Chassis_BodySlot")

    def test_slots_without_power_are_made_from_the_games_own(self):
        script = core._kit_item_script("/Game/Mods/AOY/Mod", "Lamp", {
            "off_slots": [{"name": "AOYOff_ChassisSlot",
                           "parent": "/Game/Slots/ChassisSlots/ChassisSlot"}],
            "slot_builds": [{"name": "AOYSlot_9_Off", "off": True,
                             "mesh_source": "C:/slot.obj"}]}, "result.json")
        compile(script, "build_item.py", "exec")
        self.assertIn("'/Game/Slots/ChassisSlots/ChassisSlot.ChassisSlot_C'",
                      script)
        self.assertEqual(script.count("unreal.SlotType.UNPOWERED"), 2)

    def test_a_custom_slot_type_uses_its_own_visual_slot_class(self):
        asked = self.bodied({
            **self.LOOK, "size": 1,
            "slot_types": [{
                "id": "twin_port", "name": "Twin Port",
                "slot_class": "/Game/Mods/AOY/Mod/AOYSlot_twin_port"}],
            "connectors": [[70, 0, 10, 0, 0, 0, "1", "twin_port"]]})
        slot = asked["bp-add-child-slots"]["slots"][1]
        self.assertEqual(slot["slot_class"],
                         "/Game/Mods/AOY/Mod/AOYSlot_twin_port_Off")

    def test_a_slot_build_adds_a_mesh_and_duplicates_the_game_slot(self):
        script = core._kit_item_script(
            "/Game/Mods/AOY/Mod", "Lamp",
            {"slot_builds": [{"name": "AOYSlot_twin",
                              "mesh_source": "C:/slot.obj"}]},
            "result.json")
        for line in ("imp('C:/slot.obj', 'AOYSlot_twinMesh')",
                     "duplicate_asset('/Game/Slots/Any_Slot'",
                     "slot_fac.set_editor_property('parent_class', "
                     "unreal.ItemSlot)",
                     "slot_mesh.set_editor_property('has_navigation_data', "
                     "False)",
                     "PKG + '/AOYSlot_twin'"):
            self.assertIn(line, script)

    def test_a_slot_visual_gets_its_mesh_component(self):
        asked = {}

        def helper(command, _asset, *data, **_options):
            asked[command] = json.loads(Path(data[-1]).read_text("utf-8"))
            return {}

        bp = self.root / "Astro/Content/Mods/AOY/Mod/AOYSlot_twin.uasset"
        bp.parent.mkdir(parents=True, exist_ok=True)
        bp.write_bytes(b"x")
        with mock.patch.object(core, "_aoytrade_json", helper), \
                mock.patch.object(core, "fill_mesh_materials") as fill:
            core._add_slot_visual(self.root, bp, "/Game/Mods/AOY/Mod",
                                  "AOYSlot_twin", self.root)
        part, _touch = asked["bp-add-components"]["components"]
        self.assertEqual((part["name"], part["class"], part["parent"],
                          part["native"]),
                         ("Visible Mesh", "/Script/Engine/StaticMeshComponent",
                          "Root", True))
        props = {p["name"]: p for p in part["props"]}
        self.assertEqual(props["StaticMesh"]["value"],
                         "/Game/Mods/AOY/Mod/AOYSlot_twinMesh/"
                         "AOYSlot_twinMesh")
        self.assertEqual(props["BodyInstance"]["type"], "no_collision")
        fill.assert_called_once_with(
            self.root, "/Game/Mods/AOY/Mod/AOYSlot_twinMesh/AOYSlot_twinMesh",
            root=self.root)

    def test_a_slot_build_cooks_the_slots_assets_too(self):
        project = self.root / "Kit" / "Astro.uproject"
        made = project.parent / "Content/Mods/AOY/M"
        made.mkdir(parents=True)
        for name in ("Lamp_BP", "Lamp_IT", "AOYSlot_twin",
                     "AOYSlot_twinMesh", "Other_BP"):
            (made / f"{name}.uasset").write_bytes(b"")
        asked = []

        def run(command, _timeout=None):
            asked.append(command)
            return mock.Mock(returncode=0, stdout="")

        with mock.patch.object(core, "_run", side_effect=run), \
                mock.patch.object(core, "_resolve_project",
                                  return_value=project), \
                mock.patch.object(core, "_resolve_editor", return_value="ue"):
            core._cook_kit_item(project, "/Game/Mods/AOY/M", "Lamp",
                                ["Lamp"], self.root / "out", 60,
                                extra_names=["AOYSlot_twin",
                                             "AOYSlot_twinMesh"])
        cooked = next(a for a in asked[0] if a.startswith("-MAP="))[5:]
        self.assertEqual(set(cooked.split("+")), {
            f"/Game/Mods/AOY/M/{n}" for n in (
                "Lamp_BP", "Lamp_IT", "AOYSlot_twin", "AOYSlot_twinMesh")})

    def test_every_io_slot_type_has_a_label_and_a_game_slot(self):
        for name, entry in core.IO_SLOT_TYPES.items():
            with self.subTest(name):
                self.assertTrue(entry["label"])
                self.assertTrue(entry["slot_class"].startswith("/Game/Slots/"))
        self.assertEqual(
            list(core.IO_SLOT_TYPES),
            ["cable_plug", "t1", "t2", "t3", "t4"])
        self.assertFalse(core.IO_SLOT_TYPES["cable_plug"]["storage"])
        self.assertTrue(core.IO_SLOT_TYPES["t2"]["storage"])
        self.assertEqual(core.io_slot_class("t3"),
                         "/Game/Slots/ChassisSlots/LargeChassisSlot")
        self.assertEqual(core.io_slot_class("take"),
                         "/Game/Slots/PowerSlot_StreamingCable")

    def test_plugs_on_your_own_model_go_where_unreal_puts_the_model(self):
        # Unreal mirrors .obj files: (x, y, z) becomes (x, -y, z).
        (point, rotation, *_rest), = core._connector_slot_specs(
            "C:/m.obj", [[1, 2, 3, 10, 20, 30, "1"]])
        self.assertEqual((point, rotation), ((1, -2, 3), (10, -20, -30)))
        (point, rotation, _id, _type, _cable), = core._connector_slot_specs(
            "C:/m.fbx", [[1, 2, 3, 10, 20, 30, "1", "t2"]])
        self.assertEqual((point, rotation, _type), ((1, 2, 3), (10, 20, 30),
                                                    "t2"))

    def test_models_unreal_exports_stand_upright(self):
        # Its .obj files are written as X, Z, Y.
        exported = self.root / "preview.obj"
        exported.write_text("v 1 3 2\nvt 0 1\nv 4 6 5\nv 7 9 8\nf 1/1 2/1 3/1\n",
                            encoding="utf-8")
        core._stand_up_obj(exported, self.root / "up.obj")
        self.assertEqual(
            core._load_preview_mesh(self.root / "up.obj").tolist(),
            [[[1, 2, 3], [4, 5, 6], [7, 8, 9]]])

    def test_size_pickup_and_subtitle_reach_the_build(self):
        spec = core._kit_spec_from_changes({}, "Lamp")
        self.assertEqual((spec["size"], spec["movable"],
                          spec["tooltip_subtitle"]), (1, True, ""))
        script = core._kit_item_script("/Game/Mods/AOY/Mod", "Lamp",
                                       core._kit_spec_from_changes({
                                           "size": 3, "movable": False,
                                           "tooltip_subtitle": "Lamp thing",
                                       }, "Lamp"), "result.json")
        for line in ("'ToolMoveTier', 3", "'IsMovable', False",
                     "'TooltipSubtitle', unreal.Text('Lamp thing')"):
            self.assertIn(line, script)
        self.assertNotIn("AOY Item", core._kit_item_script(
            "/Game/Mods/AOY/Mod", "Lamp", spec, "result.json"))

    def test_the_use_button_is_only_there_when_it_does_something(self):
        def script(logic):
            return core._kit_item_script(
                "/Game/Mods/AOY/Mod", "Lamp",
                core._kit_spec_from_changes({"logic": logic}, "Lamp"),
                "result.json")
        use = {"id": 1, "kind": "event", "event": "use"}
        wired = {"nodes": [use, {"id": 2, "kind": "lock"}],
                 "edges": [{"from": [1, "exec"], "to": [2, "exec"]}]}
        setting = "'has_use_interaction_by_default', "
        self.assertIn(setting + "True", script(wired))
        for logic in (None, {}, {"nodes": [use], "edges": []}):
            self.assertIn(setting + "False", script(logic))

    def test_an_item_without_a_size_settles_on_the_ground(self):
        # The game's platforms and solar arrays use this base; the one for
        # small resources lets an item roll around.
        self.assertEqual(core.ITEM_SIZES[core.NO_SIZE][2],
                         "/Game/Slots/ChassisSlots/Platform_BodySlot")

    def test_an_item_without_a_size_keeps_its_own_and_skips_game_slots(self):
        def script(size):
            return core._kit_item_script(
                "/Game/Mods/AOY/Mod", "Lamp", core._kit_spec_from_changes(
                    {"size": size, "blocked_slots": ["twin"]}, "Lamp"),
                "result.json")
        none = script(core.NO_SIZE)
        self.assertIn("'IsUnslottable', True", none)
        self.assertIn("'ToolMoveTier', 1", none)
        self.assertIn(core.OWN_SLOTS_TAG, none)
        self.assertIn(core.slot_block_tag("twin"), none)
        for word in ("IsUnslottable", core.OWN_SLOTS_TAG):
            self.assertNotIn(word, script(1))
        fit = core.fit_model((0, 0, 10), (350, 175, 100), core.NO_SIZE)
        self.assertEqual((fit["scale"], fit["offset"]), (1.0, [0, 0, 90]))
        self.assertEqual(core.catalog_spot({"size": core.NO_SIZE}),
                         core.catalog_spot({"size": 1}))

    def test_an_item_without_a_size_fills_the_whole_slot(self):
        def slot(name, **fits):
            return {"id": name, "slotlets": [[1, 1], [7, 1], [1, 7], [7, 7]],
                    "fits": fits}

        def tier(*slots, size=core.NO_SIZE, blocked=()):
            script = core._kit_item_script(
                "/Game/Mods/AOY/Mod", "Lamp", {**core._kit_spec_from_changes(
                    {"size": size, "blocked_slots": list(blocked)}, "Lamp"),
                    "slot_types": list(slots)}, "result.json")
            return int(re.search(r"'ToolMoveTier', (\d+)", script)[1])
        corners = slot("four", t1=[[[1, 1]], [[7, 1]], [[1, 7]], [[7, 7]]])
        whole = core.slot_fit_plan(corners)["slot_tier"]
        self.assertEqual(whole, 3)
        self.assertEqual(tier(corners), whole)
        # Items with a size keep taking one spot of that size.
        self.assertEqual(tier(corners, size=1), 1)
        # A slot it was kept out of, or one that takes nothing, doesn't count.
        self.assertEqual(tier(corners, blocked=["four"]), 1)
        self.assertEqual(tier(slot("none")), 1)
        pair = slot("pair", t1=[[[1, 1]]])
        self.assertLess(core.slot_fit_plan(pair)["slot_tier"], whole)
        self.assertEqual(tier(corners, pair),
                         core.slot_fit_plan(pair)["slot_tier"])

    def test_a_none_item_is_refused_by_every_slot_that_is_not_ticked(self):
        slots = [{"id": "1"}, {"id": "2"}, {"id": "3"}]
        none = {"size": core.NO_SIZE, "allowed_slots": ["2"]}
        self.assertEqual(core.refused_slots(none, slots), ["1", "3"])
        self.assertEqual(core.refused_slots(
            {**none, "allowed_slots": []}, slots), ["1", "2", "3"])
        # Items from before the ticks, and items with a size.
        self.assertEqual(core.refused_slots(
            {"size": core.NO_SIZE, "blocked_slots": ["3"]}, slots), ["3"])
        self.assertEqual(core.refused_slots(
            {"size": 1, "allowed_slots": [], "blocked_slots": ["1"]}, slots),
            ["1"])

    def test_each_slot_gets_the_list_of_items_it_refuses(self):
        folder = self.root / "slots"
        folder.mkdir()
        for name in ("AOYSlot_1List", "AOYSlot_2List", "AOYSlot_2_OffList"):
            (folder / f"{name}.uasset").write_bytes(b"x")
        plan = {"items": [
            {"it_ref": "/Game/M/Rock_IT", "size": core.NO_SIZE,
             "allowed_slots": ["1"]},
            {"it_ref": "/Game/M/Lamp_IT", "size": 1, "blocked_slots": ["1"]}]}
        told = {}

        def helper(command, asset, data):
            self.assertEqual(command, "item-list-set")
            told[Path(asset).stem] = json.loads(Path(data).read_text("utf-8"))
            return {}

        with mock.patch.object(core, "_aoytrade_json", helper), \
                mock.patch.object(core, "_staged_slot_folder",
                                  return_value=folder), \
                mock.patch.object(core, "list_slot_types", return_value=[
                    {"id": "1"}, {"id": "2"}, {"id": "3"}]):
            core.refresh_slot_lists(self.root, plan, self.root)
        self.assertEqual(told, {"AOYSlot_1List": ["/Game/M/Lamp_IT"],
                                "AOYSlot_2List": ["/Game/M/Rock_IT"],
                                "AOYSlot_2_OffList": ["/Game/M/Rock_IT"]})

    def test_everything_a_slot_is_built_from_is_known(self):
        made = core.slot_part_names([{"id": "1"}], [
            "AOYSlot_1", "AOYSlot_1Mesh", "AOYSlot_1List", "AOYSlot_1_Off",
            "AOYSlot_1_OffMesh", "AOYSlot_1_OffList", "AOYOff_ChassisSlot",
            "AOYPlug_20", "AOYCable_20", "Lamp", "AOYSlot_7"])
        self.assertNotIn("Lamp", made)
        self.assertNotIn("AOYSlot_7", made)
        self.assertEqual(len(made), 9)

    def test_an_item_without_a_size_fits_slots_of_any_size(self):
        pair = {"slotlets": [[1, 1], [7, 1]],
                "fits": {"t2": [[[1, 1], [7, 1]]]}}
        self.assertTrue(core.slot_accepts_size(pair, core.NO_SIZE))
        self.assertFalse(core.slot_accepts_size(pair, 1))
        self.assertFalse(core.slot_accepts_size(
            {**pair, "fits": {}}, core.NO_SIZE))

    def test_size_picks_the_slot_and_never_changes_the_model(self):
        bounds = [[0, 0, 0], [350, 175, 100]]
        looks, bases = [], []
        for size in (core.NO_SIZE, 1, 2, 3, 4):
            asked = self.bodied({**self.LOOK, "mesh_bounds": bounds,
                                 "size": size, "model_size": 1})
            part, = asked["bp-add-components"]["components"]
            looks.append(next(p["value"] for p in part["props"]
                              if p["name"] == "RelativeScale3D"))
            bases.append(asked["bp-add-child-slots"]["slots"][0]["slot_class"])
        self.assertEqual(looks, [looks[0]] * 5)
        self.assertAlmostEqual(looks[0][0], 1 / 7)
        self.assertEqual(bases, [core.ITEM_SIZES[n][2]
                                 for n in (core.NO_SIZE, 1, 2, 3, 4)])
        # The solid box around it follows the model, not the slot.
        script = core._kit_item_script(
            "/Game/Mods/AOY/Mod", "Lamp",
            {**core._kit_spec_from_changes(
                {"size": core.NO_SIZE, "model_size": 2,
                 "catalog_mesh": "/Game/M/M"}, "Lamp"),
             "mesh_bounds": bounds}, "result.json")
        self.assertIn("fit_model(*bounds, 2)", script)
        self.assertIn("'IsUnslottable', True", script)

    def test_a_game_model_is_as_big_as_the_real_thing(self):
        picture = "/Game/Icons/Catalog_Icon_Thing/Catalog_Icon_Thing"
        with mock.patch.object(core, "_blueprint_components") as read:
            read.return_value = ({}, [{"SlotTemplate":
                                       "/Game/Slots/LargeChassis_BodySlot"}])
            self.assertEqual(core.real_model_size(picture, "/Game/A"), 3)
            read.return_value = ({"Base": {"ChildSlotClass":
                                 "/Game/Slots/Chassis_BodySlot"}}, [])
            self.assertEqual(core.real_model_size(picture, "/Game/A"), 2)
            read.side_effect = OSError
            self.assertEqual(core.real_model_size(
                picture, "/Game/A", "Large Shredder"), 3)
        self.assertEqual(core.real_model_size(picture + "_T2"), 2)
        self.assertEqual(core.real_model_size(picture), 1)
        # Only the catalog's own pictures are made bigger than they are.
        self.assertEqual(core.real_model_size("/Game/Models/Rock/Rock"),
                         core.NO_SIZE)

    def test_items_from_before_model_size_keep_a_sensible_one(self):
        self.assertEqual(core.model_size({"size": 3}), 3)
        self.assertEqual(core.model_size({"size": core.NO_SIZE}), core.NO_SIZE)
        self.assertEqual(core.model_size({}), 1)
        # The pictures' models are made huge; their name says the real size.
        huge = "/Game/T/catalog_icon_button_T1/catalog_icon_button_T1"
        self.assertEqual(core.model_size(
            {"size": core.NO_SIZE, "catalog_mesh": huge}), 1)
        self.assertEqual(core.model_size(
            {"size": 1, "model_size": core.NO_SIZE}), core.NO_SIZE)

    def test_slots_an_item_should_not_fit_are_marked_on_it(self):
        plain = core._kit_spec_from_changes({}, "Lamp")
        self.assertEqual(plain["blocked_slots"], [])
        self.assertNotIn("'tags'", core._kit_item_script(
            "/Game/Mods/AOY/Mod", "Lamp", plain, "result.json"))
        script = core._kit_item_script(
            "/Game/Mods/AOY/Mod", "Lamp", core._kit_spec_from_changes(
                {"blocked_slots": ["twin", "twin", ""]}, "Lamp"),
            "result.json")
        self.assertIn(f"'tags', [unreal.Name({core.slot_block_tag('twin')!r})]",
                      script)

    def test_the_invisible_box_has_no_walking_path_data(self):
        script = core._kit_item_script(
            "/Game/Mods/AOY/Mod", "Lamp",
            {"mesh_object": "/Game/Models/Rock/Rock"}, "result.json")
        off = script.index("body.set_editor_property('has_navigation_data', False)")
        self.assertLess(off, script.index("save_packages([body."))

    def test_size_pickup_and_subtitle_are_remembered(self):
        workspace = core.create_mod_workspace("Sizes", self.root)
        chosen = {"name": "Lamp", "size": 2, "movable": False,
                  "tooltip_subtitle": "Glowy", "blocked_slots": ["twin"]}

        def build(ws, name, spec, *_args):
            self.spec = spec
            return self.stage_item(ws, name, "Sizes")

        with mock.patch.object(core, "build_kit_item", build), \
                mock.patch.object(core, "sync_custom_item_integrator"):
            core.create_custom_item(workspace, "", "AOY_Lamp", chosen, self.root)
            entry = core.update_custom_item(
                workspace, "AOY_Lamp", {"name": "Lamp 2"}, self.root)
        for where in (self.spec, entry):
            self.assertEqual((where["size"], where["movable"],
                              where["tooltip_subtitle"]), (2, False, "Glowy"))
            self.assertEqual(where["blocked_slots"], ["twin"])

    def test_the_users_own_files_are_left_to_unreal(self):
        asked = self.looked({"icon_source": "C:/i.png",
                             "icon_object": "/Game/UI/Star/Star",
                             "mesh_source": "C:/m.obj"})
        self.assertEqual(asked, {})

    def test_a_missing_game_model_is_an_error_instead_of_an_invisible_item(self):
        with self.assertRaisesRegex(OSError, "Gone"):
            self.bodied({"mesh_object": "/Game/Models/Gone/Gone"})

    def badge(self, **changes):
        spec = core._kit_spec_from_changes(changes, "Lamp")
        return core._badge_look(spec, "/Game/Mods/AOY/Mod/Lamp_BP")

    def test_the_badge_colors_reach_the_tooltip(self):
        look = self.badge(icon_color="#ff0000", icon_background="#00ff00")
        self.assertEqual(look["color"], [1.0, 0.0, 0.0, 1.0])
        self.assertEqual(look["background"],
                         "/Game/Mods/AOY/Mod/LampBadge/LampBadge")
        self.assertTrue(look["chosen"])
        white = self.badge(icon_color="#129af0", icon_background="#ffffff")
        self.assertEqual(white["background"], core.WHITE_BADGE)
        self.assertFalse(white["chosen"])       # The game does this itself.
        self.assertEqual(self.badge(icon_color="#ffffff",
                                    icon_background="")["background"], "")

    def test_older_items_keep_the_badge_they_had(self):
        self.assertEqual(self.badge(square_icon_background=False),
                         {"color": [1.0] * 4, "background": "",
                          "chosen": False})
        self.assertEqual(self.badge(square_icon_background=True)["background"],
                         core.WHITE_BADGE)

    def test_a_colored_background_is_a_rounded_tile_of_that_color(self):
        from PIL import Image
        core._badge_tile(self.root / "tile.png", "#336699")
        tile = Image.open(self.root / "tile.png")
        self.assertEqual(tile.getpixel((64, 64)), (0x33, 0x66, 0x99, 255))
        self.assertEqual(tile.getpixel((0, 0))[3], 0)
        script = core._kit_item_script("/Game/Mods/AOY/Mod", "Lamp",
                                       {"badge_source": "C:/tile.png"},
                                       "result.json")
        self.assertIn("imp('C:/tile.png', 'LampBadge')", script)

    def test_updating_aoy_while_it_is_open_does_not_break_a_build(self):
        # The file on disk no longer matches the code that is running.
        with mock.patch("inspect.getsource", return_value="    oops(:"):
            script = core._kit_item_script(
                "/Game/Mods/AOY/Mod", "Lamp",
                {"mesh_object": "/Game/Models/Lamp"}, "result.json")
        compile(script, "build_item.py", "exec")

    def test_a_broken_script_stops_before_unreal_opens(self):
        script = self.root / "build.py"
        script.write_text("try:\nx = 1\n", encoding="utf-8")
        with mock.patch.object(core, "_run") as run:
            with self.assertRaisesRegex(OSError, "Reopen AOY"):
                core._run_in_unreal("UE4Editor-Cmd.exe", "Astro.uproject",
                                    script, 60)
        run.assert_not_called()

    def test_a_build_only_cooks_the_items_own_files(self):
        project = self.root / "Kit" / "Astro.uproject"
        made = project.parent / "Content/Mods/AOY/M"
        made.mkdir(parents=True)
        for name in ("Lamp_BP", "Lamp_IT", "LampBody", "Other_BP"):
            (made / f"{name}.uasset").write_bytes(b"")
        asked = []

        def run(command, _timeout=None):
            asked.append(command)
            return mock.Mock(returncode=0, stdout="")

        with mock.patch.object(core, "_run", side_effect=run), \
                mock.patch.object(core, "_resolve_project",
                                  return_value=project), \
                mock.patch.object(core, "_resolve_editor", return_value="ue"):
            folder = core._cook_kit_item(project, "/Game/Mods/AOY/M", "Lamp",
                                         ["Lamp", "Other"],
                                         self.root / "out", 60)
        self.assertEqual(folder,
                         self.root / "out/Astro/Content/Mods/AOY/M")
        self.assertIn("-cooksinglepackagenorefs", asked[0])
        self.assert_no_vr(asked[0])
        cooked = next(a for a in asked[0] if a.startswith("-MAP="))[5:]
        self.assertEqual(set(cooked.split("+")), {
            f"/Game/Mods/AOY/M/{n}" for n in ("LampBody", "Lamp_BP", "Lamp_IT")})

    def assert_no_vr(self, command):
        """Unreal's VR plugins open SteamVR while an item is built."""
        self.assertIn("-nohmd", command)
        plugins = [a for a in command if a.startswith("-DisablePlugins=")]
        self.assertEqual(len(plugins), 1)       # Unreal reads only the first.
        self.assertIn("SteamVR", plugins[0])

    def test_a_frozen_unreal_is_given_up_on_with_a_clear_message(self):
        with self.assertRaisesRegex(OSError, "took too long"):
            core._run([sys.executable, "-c", "import time; time.sleep(30)"],
                      0.5)

    def test_scripts_run_without_the_whole_editor_and_always_close_it(self):
        script = self.root / "build.py"
        script.write_text("import os\nos._exit(0)\n", encoding="utf-8")
        with mock.patch.object(core, "_run") as run:
            core._run_in_unreal("ue", "Astro.uproject", script, 60)
        command = run.call_args.args[0]
        self.assertIn("-run=pythonscript", command)
        self.assert_no_vr(command)
        self.assertIn(f"-script={script.as_posix()}", command)
        self.assertIn("TerminateProcess", script.read_text("utf-8"))
        compile(script.read_text("utf-8"), "build.py", "exec")

    def test_every_item_gets_a_place_in_the_catalog(self):
        for size, page in ((0, "Backpack"), (1, "Backpack"), (2, "SmFab"),
                           (3, "MedFab"), (4, "LgFab")):
            spot = core.catalog_spot({"size": size, "category": "",
                                      "category_sequence": 0,
                                      "variation_sequence": 3})
            self.assertTrue(spot["category"].endswith(f"ItemCategory_{page}"))
            # The game's own places end at 20; sharing one hides the item
            # behind another.
            self.assertGreater(spot["category_sequence"], 20)
            self.assertEqual(spot["variation_sequence"], 0)
        # The catalog's pages are printers, so the picked printer decides.
        small = {"size": 1, "printers": ["Small Printer (T1)"]}
        self.assertIn("ItemCategory_SmFab", core.catalog_spot(small)["category"])
        both = {"size": 2, "printers": ["Backpack Printer",
                                        "Small Printer (T1)"]}
        self.assertIn("ItemCategory_Backpack",
                      core.catalog_spot(both)["category"])
        picked = {"category": "/Game/Page/Page", "category_sequence": 4,
                  "variation_sequence": 2}
        self.assertEqual(core.catalog_spot(picked), picked)

    def test_a_build_without_a_page_still_lands_in_the_catalog(self):
        workspace = core.create_mod_workspace("Cat", self.root)
        with mock.patch.object(core, "_run_in_unreal",
                               side_effect=OSError("stop")) as run, \
                mock.patch.object(core, "_resolve_editor", return_value="ue"), \
                mock.patch.object(core, "aoy_kit_project"), \
                mock.patch.object(core, "_resolve_project",
                                  return_value=Path("Astro.uproject")), \
                mock.patch.object(core, "_kit_item_script",
                                  return_value="") as script:
            with self.assertRaisesRegex(OSError, "stop"):
                core.build_kit_item(workspace, "Lamp",
                                    core._kit_spec_from_changes({}, "Lamp"),
                                    self.root)
        run.assert_called_once()
        self.assertTrue(script.call_args.args[2]["category"]
                        .endswith("ItemCategory_Backpack"))

    def test_the_square_behind_the_icon_reaches_the_build(self):
        spec = core._kit_spec_from_changes(
            {"square_icon_background": False}, "Lamp")
        self.assertIs(spec["square_icon_background"], False)

    def test_unreal_gets_addresses_it_understands(self):
        script = core._kit_item_script("/Game/Mods/AOY/Mod", "Lamp",
                                       self.LOOK, "result.json")
        for path in ("/Game/UI/Star.Star", "/Game/Models/Rock.Rock",
                     "/Game/Pages/Tools.Tools"):
            self.assertIn(repr(path), script)

    def test_everything_the_build_makes_is_staged(self):
        cooked = [Path(f"Lamp{suffix}.uasset") for suffix in ITEM_SUFFIXES]
        self.assertEqual(core._own_cooked_files(cooked, "Lamp", ["Lamp"]),
                         cooked)

    def test_staging_skips_files_of_items_with_a_longer_name(self):
        cooked = [Path(n + ".uasset") for n in (
            "Lamp_BP", "LampMesh", "Lamp_Big_BP", "LampMesh_BP", "Other_BP")]

        own = core._own_cooked_files(
            cooked, "Lamp", ["Lamp", "Lamp_Big", "LampMesh"])

        self.assertEqual([p.stem for p in own], ["Lamp_BP", "LampMesh"])


def node(node_id, kind, **data):
    return {"id": node_id, "kind": kind, **data}


def wire(source, port, target, target_port):
    return {"from": [source, port], "to": [target, target_port]}


class BoardTests(unittest.TestCase):
    """A Link node links IOs; everything it doesn't link has no power."""
    IOS = [{"id": "1", "type": "cable_plug"}, {"id": "2", "type": "t2"},
           {"id": "3", "type": "cable_plug"}, {"id": "4", "type": "9"}]

    def links(self, *boards, nodes=(), **more):
        made = [{"id": n, "kind": "board", "ios": ios, **more}
                for n, ios in enumerate(boards, 50)]
        graph = {"nodes": [*nodes, *made], "edges": []}
        found = core.power_links(graph, self.IOS)
        core.compile_logic_graph(graph, self.IOS)
        return found

    def test_nothing_is_linked_without_a_board(self):
        self.assertEqual(core.power_links(None, self.IOS), set())

    def test_a_board_links_plugs_slots_and_what_the_item_sits_on(self):
        self.assertEqual(self.links(["1", "2", "4", "base"]),
                         {"1", "2", "4", "base"})

    def test_an_io_node_keeps_its_plug_but_gives_a_slot_no_power(self):
        nodes = [{"id": 1, "kind": "event", "event": "use"},
                 {"id": 2, "kind": "io", "io_id": "1"},
                 {"id": 3, "kind": "io", "io_id": "2"}]
        self.assertEqual(
            core.power_links({"nodes": nodes, "edges": []}, self.IOS), {"1"})

    def test_boards_that_share_an_io_are_one_group(self):
        self.assertEqual(self.links(["1", "2"], ["2", "3"]), {"1", "2", "3"})

    def test_an_item_only_has_one_group_of_power(self):
        with self.assertRaisesRegex(ValueError, "one Link node"):
            self.links(["1", "2"], ["3", "4"])
        with self.assertRaisesRegex(ValueError, "IO 1 .*IO node"):
            self.links(["2", "3"], nodes=[
                {"id": 1, "kind": "event", "event": "use"},
                {"id": 2, "kind": "io", "io_id": "1"}])

    def test_a_board_says_what_is_wrong_with_it(self):
        for ios, words in ((["1", ""], "empty"), (["1"], "two"),
                           (["1", "1"], "twice"), (["1", "8"], "IO 8")):
            with self.subTest(words), self.assertRaisesRegex(ValueError, words):
                self.links(ios)
        with self.assertRaisesRegex(ValueError, "Storage"):
            self.links(["1", "2"], board_type="storage")

    def test_a_board_needs_no_event(self):
        made = core.compile_logic_graph({"nodes": [
            {"id": 1, "kind": "board", "ios": ["1", "2"]}], "edges": []},
            self.IOS)
        self.assertEqual((made["ops"], made["tick_ops"], made["prompt"]),
                         ([], [], None))


class LogicGraphTests(unittest.TestCase):
    IOS = ["1"]

    def compile(self, nodes, edges):
        return core.compile_logic_graph({
            "nodes": [node(1, "event", event="use")] + nodes,
            "edges": edges}, self.IOS)

    def power(self, node_id, amount="5", amount_type="float"):
        return node(node_id, "output_io", io_id="1", amount_value=amount,
                    amount_type=amount_type)

    def test_value_loop_is_a_friendly_error(self):
        with self.assertRaisesRegex(ValueError, "loop"):
            self.compile(
                [node(2, "if"), node(3, "bool", op="not"),
                 node(4, "bool", op="not")],
                [wire(1, "exec", 2, "exec"), wire(3, "value", 2, "cond"),
                 wire(4, "value", 3, "a"), wire(3, "value", 4, "a")])

    def test_action_loop_is_a_friendly_error(self):
        with self.assertRaisesRegex(ValueError, "loop"):
            self.compile(
                [self.power(2), self.power(3)],
                [wire(1, "exec", 2, "exec"), wire(2, "exec", 3, "exec"),
                 wire(3, "exec", 2, "exec")])

    def test_true_false_values_cannot_be_ordered(self):
        with self.assertRaisesRegex(ValueError, "is the same as"):
            self.compile(
                [node(2, "if"), node(3, "cmp", op="gt"),
                 node(4, "constant", const_type="bool", const_value="true"),
                 node(5, "constant", const_type="bool", const_value="false")],
                [wire(1, "exec", 2, "exec"), wire(3, "value", 2, "cond"),
                 wire(4, "value", 3, "a"), wire(5, "value", 3, "b")])

    def test_one_io_node_both_moves_power_and_reads_it(self):
        body = self.compile(
            [node(2, "io", io_id="1", io_mode="output", amount_value="3",
                  amount_type="float"),
             node(3, "if"), node(4, "cmp", op="gt"),
             node(5, "constant", const_type="int", const_value="0"),
             node(6, "destroy")],
            [wire(1, "exec", 2, "exec"), wire(2, "exec", 3, "exec"),
             wire(2, "value", 4, "a"), wire(5, "value", 4, "b"),
             wire(4, "value", 3, "cond"), wire(3, "exec", 6, "exec")])
        self.assertEqual(body["ops"][0]["power_set"]["mode"], "output")
        self.assertEqual(body["ops"][1]["if"]["a"],
                         {"io_input": "1", "type": "number"})

    def use(self, *inputs):
        """Compile On Use -> Destroy with (pin, type, value) plugged in."""
        nodes, wires = [node(2, "destroy")], [wire(1, "exec", 2, "exec")]
        for number, (pin, kind, value) in enumerate(inputs, 3):
            nodes.append(node(number, "constant", const_type=kind,
                              const_value=value))
            wires.append(wire(number, "value", 1, pin))
        return self.compile(nodes, wires)

    def test_on_use_runs_as_before_with_nothing_plugged_in(self):
        body = self.use()
        self.assertEqual(body["ops"], [{"destroy": True}])
        self.assertEqual(body["tick_ops"], [])
        self.assertIsNone(body["prompt"])

    def test_on_use_takes_a_text(self):
        body = self.use(("text", "str", "Open"))
        self.assertEqual(body["prompt"], {"text": "Open", "action": "Use"})
        self.assertEqual(body["ops"], [{"destroy": True}])

    def test_on_use_takes_a_key(self):
        body = self.use(("text", "str", "Open"), ("key", "key", "G"))
        self.assertEqual(body["ops"], [])
        step = body["tick_ops"][-1]
        self.assertEqual(step["if"], {"local_player": True, "type": "bool"})
        step = step["then"][0]
        self.assertEqual(step["if"], {"looked_at": True, "type": "bool"})
        step = step["then"][0]
        self.assertEqual(step["if"], {"key_pressed": "G", "type": "bool"})
        self.assertEqual(step["then"], [{"destroy": True}])
        self.assertEqual(body["prompt"]["text"], "Open")
        self.assertEqual(body["prompt"]["action"], "AOY_G")
        self.assertEqual(self.use(("key", "key", "ThumbMouseButton"))
                         ["prompt"]["text"], "[Mouse 4] Use")

    def test_choosing_the_games_own_key_changes_nothing(self):
        body = self.use(("key", "key", "F"))
        self.assertEqual(body["ops"], [{"destroy": True}])
        self.assertIsNone(body["prompt"])

    def test_on_use_inputs_only_take_their_own_kind(self):
        for pin, kind, value in (("text", "int", "1"), ("key", "str", "G"),
                                 ("key", "key", ""), ("key", "key", "Nope")):
            with self.subTest(pin=pin, kind=kind), \
                    self.assertRaisesRegex(ValueError, "On Use"):
                self.use((pin, kind, value))

    def test_a_key_is_only_for_on_use(self):
        with self.assertRaises(ValueError):
            self.compile(
                [node(2, "if"), node(3, "cmp", op="eq"),
                 node(4, "constant", const_type="key", const_value="G"),
                 node(5, "constant", const_type="key", const_value="H")],
                [wire(1, "exec", 2, "exec"), wire(3, "value", 2, "cond"),
                 wire(4, "value", 3, "a"), wire(5, "value", 3, "b")])

    def test_a_lock_node_holds_the_item_in_place_and_remembers_it(self):
        body = self.compile(
            [node(2, "lock"), node(3, "destroy")],
            [wire(1, "exec", 2, "exec"), wire(2, "exec", 3, "exec")])
        locked = {"toggled": "AOYToggle2", "type": "bool"}
        self.assertEqual(body["ops"], [
            {"toggle": "AOYToggle2"},
            {"movable": {"bool": "not", "a": locked, "type": "bool"}},
            {"destroy": True}])
        # Whether it is locked is saved, and it never starts out locked.
        self.assertEqual((body["switches_on"], body["switches_unsaved"]),
                         ([], []))
        text = self.compile(
            [node(2, "lock"), node(4, "if"),
             node(5, "constant", const_type="str", const_value="Unlock"),
             node(6, "constant", const_type="str", const_value="Lock")],
            [wire(1, "exec", 2, "exec"), wire(2, "value", 4, "cond"),
             wire(5, "value", 4, "true"), wire(6, "value", 4, "false"),
             wire(4, "any", 1, "text")])
        self.assertIn(locked, core._find_in(text["tick_ops"], "b")
                      + core._find_in(text["tick_ops"], "a"))

    def test_a_toggle_flips_on_use_and_can_be_read_on_tick(self):
        body = self.compile(
            [node(2, "toggle"), node(3, "event", event="tick"), node(4, "if"),
             node(5, "destroy"), node(6, "toggle"), node(7, "destroy")],
            [wire(1, "exec", 2, "exec"), wire(2, "exec", 6, "exec"),
             wire(6, "exec", 7, "exec"), wire(3, "exec", 4, "exec"),
             wire(2, "value", 4, "cond"), wire(4, "exec", 5, "exec")])
        first, second, last = body["ops"]
        self.assertEqual(last, {"destroy": True})
        self.assertNotEqual(first["toggle"], second["toggle"])
        self.assertEqual(body["tick_ops"][0]["if"],
                         {"toggled": first["toggle"], "type": "bool"})

    def test_the_io_amount_comes_in_through_a_pin(self):
        io = node(2, "io", io_id="1", io_mode="take")
        body = self.compile(
            [io, node(3, "math", op="multiply"),
             node(4, "constant", const_type="int", const_value="5"),
             node(5, "constant", const_type="float", const_value="0.5")],
            [wire(1, "exec", 2, "exec"), wire(3, "value", 2, "amount"),
             wire(4, "value", 3, "a"), wire(5, "value", 3, "b")])
        power = body["ops"][0]["power_set"]
        self.assertEqual(power["mode"], "take")
        self.assertEqual((power["amount"]["math"], power["amount"]["type"]),
                         ("multiply", "number"))
        with self.assertRaisesRegex(ValueError, "Amount"):
            self.compile([io], [wire(1, "exec", 2, "exec")])
        with self.assertRaisesRegex(ValueError, "number"):
            self.compile(
                [io, node(3, "constant", const_type="str", const_value="5")],
                [wire(1, "exec", 2, "exec"), wire(3, "value", 2, "amount")])

    def test_an_if_passes_on_whatever_is_plugged_into_any(self):
        yes = node(3, "constant", const_type="bool", const_value="true")
        body = self.compile(
            [node(2, "if"), yes, node(4, "destroy")],
            [wire(1, "exec", 2, "any"), wire(3, "value", 2, "cond"),
             wire(2, "any", 4, "exec")])
        self.assertEqual(body["ops"], [
            {"if": {"const": True, "type": "bool"},
             "then": [{"destroy": True}]}])
        for kind, value, saved in (("int", "7", 7), ("float", "1.5", 1.5),
                                   ("number", "2.5", 2.5),
                                   ("str", "hi", "hi"), ("bool", "true", True)):
            with self.subTest(kind=kind):
                body = self.compile(
                    [node(2, "if"), yes, node(4, "destroy"),
                     node(5, "if"), node(6, "cmp", op="eq"),
                     node(7, "constant", const_type=kind, const_value=value)],
                    [wire(1, "exec", 2, "any"), wire(6, "value", 2, "cond"),
                     wire(2, "any", 4, "exec"), wire(7, "value", 5, "any"),
                     wire(3, "value", 5, "cond"), wire(5, "any", 6, "a"),
                     wire(7, "value", 6, "b")])
                if kind in ("int", "float", "number"):
                    expected = {
                        "only_if": {"const": True, "type": "bool"},
                        "a": {"const": saved, "type": "number"},
                        "else": {"const": 0.0, "type": "number"},
                        "type": "number"}
                else:
                    expected = {
                        "only_if": {"const": True, "type": "bool"},
                        "a": {"const": saved, "type": kind},
                        "else": {"const": type(saved)(), "type": kind},
                        "type": kind}
                self.assertEqual(body["ops"][0]["if"]["a"], expected)

    def choose(self, kind, *sides):
        """An If (node 2) on a Toggle, comparing or feeding what it passes."""
        nodes = [node(2, "if"), node(3, "toggle")]
        edges = [wire(3, "value", 2, "cond")]
        for number, (pin, const_type, value) in enumerate(sides, 4):
            nodes.append(node(number, "constant", const_type=const_type,
                              const_value=value))
            edges.append(wire(number, "value", 2, pin))
        if kind == "io":
            nodes.append(node(9, "io", io_id="1", io_mode="take"))
            edges += [wire(1, "exec", 9, "exec"), wire(2, "any", 9, "amount")]
        else:
            nodes += [node(9, "destroy"), node(8, "constant", const_type="key",
                                               const_value="J")]
            edges += [wire(1, "exec", 9, "exec"), wire(2, "any", 1, "text"),
                      wire(8, "value", 1, "key")]
        return self.compile(nodes, edges)

    TOGGLE = {"toggled": "AOYToggle3", "type": "bool"}

    def test_an_if_picks_its_true_or_false_input(self):
        amount = lambda *sides: self.choose("io", *sides)[
            "ops"][0]["power_set"]["amount"]
        self.assertEqual(
            amount(("true", "int", "5"), ("false", "int", "9")),
            {"only_if": self.TOGGLE, "a": {"const": 5, "type": "number"},
             "else": {"const": 9, "type": "number"}, "type": "number"})
        # An empty side is 0.
        self.assertEqual(amount(("false", "float", "9"))["a"],
                         {"const": 0.0, "type": "number"})
        # Whole and decimal numbers are one number kind.
        mixed = amount(("true", "int", "5"), ("false", "float", "0.5"))
        self.assertEqual([mixed["type"], mixed["a"]["type"],
                          mixed["else"]["type"]], ["number"] * 3)
        with self.assertRaisesRegex(ValueError, "same kind"):
            amount(("true", "int", "5"), ("false", "str", "a"))
        with self.assertRaisesRegex(ValueError, "True"):
            amount()

    def test_a_toggle_can_start_on(self):
        body = self.compile(
            [node(2, "toggle", starts_on=True), node(3, "toggle"),
             node(4, "toggle", starts_on=False)],
            [wire(1, "exec", 2, "exec"), wire(2, "exec", 3, "exec")])
        self.assertEqual(body["switches_on"], ["AOYToggle2"])

    def test_a_toggle_and_its_power_are_saved_unless_turned_off(self):
        def saved(**choice):
            return self.compile(
                [node(2, "toggle", **choice),
                 node(3, "io", io_id="1", io_mode="take"),
                 node(4, "constant", const_type="int", const_value="5")],
                [wire(1, "exec", 2, "exec"), wire(2, "exec", 3, "exec"),
                 wire(4, "value", 3, "amount")])

        for body in (saved(), saved(save_state=True)):
            self.assertEqual(body["switches_unsaved"], [])
            self.assertTrue(body["tick_ops"][-1]["power_apply"]["keep"])
        body = saved(save_state=False)
        self.assertEqual(body["switches_unsaved"], ["AOYToggle2"])
        self.assertFalse(body["tick_ops"][-1]["power_apply"]["keep"])

    def test_power_is_switched_like_the_games_own_machines(self):
        def part(*modes):
            nodes = [node(n, "io", io_id="1", io_mode=mode)
                     for n, mode in enumerate(modes, 2)]
            amount = node(9, "constant", const_type="int", const_value="50")
            wires = [wire(n - 1, "exec", n, "exec")
                     for n in range(2, len(modes) + 2)]
            wires += [wire(9, "value", n, "amount")
                      for n in range(2, len(modes) + 2)]
            body = self.compile(nodes + [amount], wires)
            props = {p["name"]: p["value"]
                     for p in core._power_part(body)["props"]}
            return body["tick_ops"][-1]["power_apply"]["both"], props
        both, props = part("take", "take")
        self.assertFalse(both)
        self.assertEqual((props["bIsLoad"], props["bIsGenerator"],
                          props["NetPowerOutput"], props["Enabled"]),
                         (True, False, -50.0, False))
        both, props = part("output")
        self.assertFalse(both)
        self.assertEqual((props["bIsLoad"], props["bIsGenerator"],
                          props["NetPowerOutput"]), (False, True, 50.0))
        self.assertTrue(part("take", "output")[0])

    def test_a_cable_plug_can_pick_give_or_take_with_a_number(self):
        body = self.compile(
            [node(2, "io", io_id="1"),
             node(9, "constant", const_type="number", const_value="50"),
             node(10, "constant", const_type="number", const_value="1")],
            [wire(1, "exec", 2, "exec"), wire(9, "value", 2, "amount"),
             wire(10, "value", 2, "mode")])
        self.assertEqual(body["ops"], [{"power_set": {
            "mode": "choose", "choose": {"const": 1.0, "type": "number"},
            "amount": {"const": 50.0, "type": "number"}}}])
        self.assertEqual(body["tick_ops"][-1],
                         {"power_apply": {"both": True, "keep": False}})
        props = {p["name"]: p["value"]
                 for p in core._power_part(body)["props"]}
        self.assertEqual((props["bIsGenerator"], props["bIsLoad"],
                          props["NetPowerOutput"]), (True, True, 50.0))

    def test_a_cable_plug_io_gives_the_networks_power_totals(self):
        body = self.compile(
            [node(2, "io", io_id="1", io_mode="output"),
             node(9, "constant", const_type="number", const_value="1"),
             node(3, "setvar", var_name="Gen", var_type="number"),
             node(4, "setvar", var_name="Use", var_type="number"),
             node(5, "setvar", var_name="Store", var_type="number")],
            [wire(1, "exec", 2, "exec"), wire(9, "value", 2, "amount"),
             wire(2, "exec", 3, "exec"), wire(3, "exec", 4, "exec"),
             wire(4, "exec", 5, "exec"),
             wire(2, "generated", 3, "value"),
             wire(2, "consumed", 4, "value"),
             wire(2, "stored", 5, "value")])
        values = {step["set_var"]: step["value"]
                  for step in body["ops"] if "set_var" in step}
        self.assertEqual(values, {
            "AOYVar_gen": {"power_total": "generated", "type": "number"},
            "AOYVar_use": {"power_total": "consumed", "type": "number"},
            "AOYVar_store": {"power_total": "stored", "type": "number"}})

    def test_a_cable_plug_io_without_a_mode_choice_is_an_error(self):
        with self.assertRaisesRegex(ValueError, "Mode"):
            self.compile(
                [node(2, "io", io_id="1"),
                 node(9, "constant", const_type="number", const_value="5")],
                [wire(1, "exec", 2, "exec"),
                 wire(9, "value", 2, "amount")])

    def test_the_cable_plug_mode_number_must_be_a_number(self):
        with self.assertRaisesRegex(ValueError, "Mode"):
            self.compile(
                [node(2, "io", io_id="1"),
                 node(9, "constant", const_type="number", const_value="50"),
                 node(10, "constant", const_type="str", const_value="give")],
                [wire(1, "exec", 2, "exec"), wire(9, "value", 2, "amount"),
                 wire(10, "value", 2, "mode")])

    def test_an_item_that_only_has_a_cable_does_nothing_with_power(self):
        props = {p["name"]: p["value"] for p in
                 core._power_part({"ops": [], "tick_ops": []})["props"]}
        self.assertFalse(props["Enabled"])
        self.assertNotIn("NetPowerOutput", props)

    def test_a_white_arrow_into_false_goes_on_when_it_is_false(self):
        body = self.compile(
            [node(2, "if"), node(3, "toggle"), node(4, "destroy")],
            [wire(1, "exec", 2, "false"), wire(3, "value", 2, "cond"),
             wire(2, "any", 4, "exec")])
        self.assertEqual(body["ops"], [
            {"if": {"bool": "not", "a": self.TOGGLE, "type": "bool"},
             "then": [{"destroy": True}]}])

    def test_the_use_text_switches_with_one_if(self):
        body = self.choose("text", ("true", "str", "Turn off"),
                           ("false", "str", "Turn on"))
        prompt = body["prompt"]
        self.assertEqual(prompt["text"], "Turn on")
        self.assertEqual((prompt["action"], body["tick_ops"][0]),
                         ("AOY_J", {"add_key": "J", "action": "AOY_J"}))
        self.assertEqual(prompt["choices"], ["Turn off", "Turn on"])
        self.assertEqual([step["then"][0] for step in body["tick_ops"][1:3]],
                         [{"prompt": 0}, {"prompt": 1}])
        only_true = self.choose("text", ("true", "str", "Turn off"))["prompt"]
        self.assertEqual(only_true["choices"], ["Turn off", "Use"])

    def test_a_key_without_a_picture_is_said_in_words(self):
        for key, words in (("J", "Use"), ("Tilde", "[~] Use")):
            body = self.compile(
                [node(2, "constant", const_type="key", const_value=key)],
                [wire(2, "value", 1, "key")])
            self.assertEqual(body["prompt"]["text"], words)

    def test_the_use_text_must_be_typed_in_somewhere(self):
        with self.assertRaisesRegex(ValueError, "On Use"):
            self.choose("text", ("true", "int", "1"), ("false", "int", "2"))

    def test_several_ifs_saved_on_one_pin_become_a_chain(self):
        body = self.compile(
            [node(2, "if", y=200), node(3, "if", y=0),
             node(4, "constant", const_type="str", const_value="Open"),
             node(5, "constant", const_type="str", const_value="Close"),
             node(6, "toggle"), node(7, "toggle")],
            [wire(4, "value", 2, "any"), wire(5, "value", 3, "any"),
             wire(6, "value", 2, "cond"), wire(7, "value", 3, "cond"),
             wire(2, "any", 1, "text"), wire(3, "any", 1, "text")])
        self.assertEqual(body["prompt"]["choices"], ["Close", "Open", "Use"])

    def test_two_values_in_one_pin_are_refused(self):
        with self.assertRaisesRegex(ValueError, "Several wires"):
            self.compile(
                [node(2, "if"), node(3, "destroy"),
                 node(4, "constant", const_type="bool", const_value="true"),
                 node(5, "constant", const_type="bool", const_value="true")],
                [wire(1, "exec", 2, "true"), wire(2, "any", 3, "exec"),
                 wire(4, "value", 2, "cond"), wire(5, "value", 2, "cond")])

    def test_two_white_arrows_can_lead_to_the_same_action(self):
        body = self.compile(
            [node(2, "event", event="tick"), node(3, "destroy")],
            [wire(1, "exec", 3, "exec"), wire(2, "exec", 3, "exec")])
        self.assertEqual(body["ops"], body["tick_ops"])

    def test_the_use_prompt_cannot_change_while_playing(self):
        with self.assertRaisesRegex(ValueError, "On Use"):
            self.compile(
                [node(2, "if"), node(3, "constant", const_type="bool",
                                     const_value="true"),
                 node(4, "constant", const_type="key", const_value="G")],
                [wire(4, "value", 2, "any"), wire(3, "value", 2, "cond"),
                 wire(2, "any", 1, "key")])

    def test_unusable_amounts_are_rejected(self):
        for amount, kind in (("nan", "number"), ("inf", "number"),
                             ("1e39", "number"), ("1e39", "int")):
            with self.subTest(amount=amount), self.assertRaises(ValueError):
                self.compile([self.power(2, amount, kind)],
                             [wire(1, "exec", 2, "exec")])

    def test_unusable_number_nodes_are_rejected(self):
        for value, kind in (("nan", "number"), ("1e39", "number"),
                            ("1e39", "int")):
            with self.subTest(value=value), self.assertRaises(ValueError):
                self.compile(
                    [node(2, "if"), node(3, "cmp", op="gt"),
                     node(4, "constant", const_type=kind, const_value=value)],
                    [wire(1, "exec", 2, "exec"), wire(3, "value", 2, "cond"),
                     wire(4, "value", 3, "a"), wire(4, "value", 3, "b")])

    def test_long_action_chains_compile(self):
        count = 200
        body = self.compile(
            [self.power(i) for i in range(2, count + 2)],
            [wire(i, "exec", i + 1, "exec") for i in range(1, count + 1)])
        self.assertEqual(len(body["ops"]), count)

    def test_a_number_variable_remembers_a_value(self):
        body = self.compile(
            [node(2, "setvar", var_name="Count", var_type="float"),
             node(3, "constant", const_type="int", const_value="7")],
            [wire(1, "exec", 2, "exec"), wire(3, "value", 2, "value")])
        self.assertEqual(body["ops"], [{
            "set_var": "AOYVar_count", "type": "number",
            "value": {"const": 7, "type": "number"}}])

    def test_a_number_variable_can_be_read_and_changed(self):
        body = self.compile(
            [node(2, "setvar", var_name="Count", var_type="float"),
             node(3, "math", op="add"),
             node(4, "getvar", var_name="Count", var_type="float"),
             node(5, "constant", const_type="int", const_value="1")],
            [wire(1, "exec", 2, "exec"), wire(3, "value", 2, "value"),
             wire(4, "value", 3, "a"), wire(5, "value", 3, "b")])
        self.assertEqual(body["ops"], [{
            "set_var": "AOYVar_count", "type": "number",
            "value": {"math": "add",
                      "a": {"var": "AOYVar_count", "type": "number"},
                      "b": {"const": 1, "type": "number"},
                      "type": "number"}}])

    def test_a_true_false_variable_can_be_set_and_checked(self):
        body = self.compile(
            [node(2, "setvar", var_name="Ready", var_type="bool"),
             node(3, "toggle"), node(4, "if"),
             node(6, "getvar", var_name="Ready", var_type="bool"),
             node(7, "destroy")],
            [wire(1, "exec", 2, "exec"), wire(3, "value", 2, "value"),
             wire(2, "exec", 4, "exec"), wire(6, "value", 4, "cond"),
             wire(4, "exec", 7, "exec")])
        self.assertEqual(body["ops"][0], {
            "set_var": "AOYVar_ready", "type": "bool",
            "value": {"toggled": "AOYToggle3", "type": "bool"}})
        self.assertEqual(body["ops"][1]["if"],
                         {"var": "AOYVar_ready", "type": "bool"})

    def test_variable_names_ignore_case_and_keep_spaces_apart(self):
        def prop(name):
            body = self.compile(
                [node(2, "setvar", var_name=name, var_type="float"),
                 node(3, "constant", const_type="int", const_value="1")],
                [wire(1, "exec", 2, "exec"), wire(3, "value", 2, "value")])
            return body["ops"][0]["set_var"]
        self.assertEqual(prop("Count"), "AOYVar_count")
        self.assertEqual(prop(" count "), prop("COUNT"))
        self.assertEqual(prop("My Count"), "AOYVar_my_20count")
        self.assertNotEqual(prop("My Count"), prop("My_Count"))
        self.assertNotEqual(prop("My Count"), prop("MyCount"))

    def test_a_variable_keeps_one_type_across_the_graph(self):
        with self.assertRaisesRegex(ValueError, "same type"):
            self.compile(
                [node(2, "setvar", var_name="Count", var_type="float"),
                 node(3, "constant", const_type="int", const_value="1"),
                 node(4, "getvar", var_name="count", var_type="bool"),
                 node(5, "if"), node(6, "destroy")],
                [wire(1, "exec", 2, "exec"), wire(3, "value", 2, "value"),
                 wire(2, "exec", 5, "exec"), wire(4, "value", 5, "cond"),
                 wire(5, "exec", 6, "exec")])

    def test_set_variable_needs_a_matching_value(self):
        with self.assertRaisesRegex(ValueError, "Value"):
            self.compile([node(2, "setvar", var_name="Count")],
                         [wire(1, "exec", 2, "exec")])
        for var_type, kind, value in (("float", "bool", "true"),
                                      ("bool", "int", "1"),
                                      ("bool", "str", "yes")):
            with self.subTest(var_type=var_type, kind=kind), \
                    self.assertRaisesRegex(ValueError, "variable"):
                self.compile(
                    [node(2, "setvar", var_name="Thing", var_type=var_type),
                     node(3, "constant", const_type=kind, const_value=value)],
                    [wire(1, "exec", 2, "exec"), wire(3, "value", 2, "value")])

    def test_a_variable_needs_a_name(self):
        for name in ("", "   "):
            with self.subTest(name=name), \
                    self.assertRaisesRegex(ValueError, "name"):
                self.compile([node(2, "getvar", var_name=name,
                                   var_type="float")], [])
        with self.assertRaisesRegex(ValueError, "too long"):
            self.compile([node(2, "getvar", var_name="x" * 40,
                               var_type="float")], [])

    def test_a_timer_runs_its_white_arrow_every_few_seconds(self):
        body = core.compile_logic_graph({
            "nodes": [node(1, "timer", seconds="5"), node(2, "destroy")],
            "edges": [wire(1, "exec", 2, "exec")]}, self.IOS)
        self.assertEqual(body["ops"], [])
        self.assertEqual(body["tick_ops"], [{
            "timer": "AOYTimer1",
            "seconds": {"const": 5.0, "type": "number"},
            "then": [{"destroy": True}]}])

    def test_a_timer_can_run_alongside_on_tick_and_on_use(self):
        body = core.compile_logic_graph({
            "nodes": [node(1, "event", event="use"), node(2, "destroy"),
                      node(3, "event", event="tick"), node(4, "toggle"),
                      node(5, "timer", seconds="2.5"), node(6, "toggle")],
            "edges": [wire(1, "exec", 2, "exec"), wire(3, "exec", 4, "exec"),
                      wire(5, "exec", 6, "exec")]}, self.IOS)
        self.assertEqual(body["ops"], [{"destroy": True}])
        self.assertEqual(body["tick_ops"][0], {
            "timer": "AOYTimer5",
            "seconds": {"const": 2.5, "type": "number"},
            "then": [{"toggle": "AOYToggle6"}]})
        self.assertEqual(body["tick_ops"][1], {"toggle": "AOYToggle4"})

    def test_a_timer_can_take_its_seconds_from_a_wire(self):
        body = core.compile_logic_graph({
            "nodes": [node(1, "timer", seconds="5"),
                      node(2, "constant", const_type="int", const_value="3"),
                      node(3, "destroy")],
            "edges": [wire(2, "value", 1, "every"),
                      wire(1, "exec", 3, "exec")]}, self.IOS)
        self.assertEqual(body["tick_ops"][0]["seconds"],
                         {"const": 3, "type": "number"})

    def test_a_timer_needs_more_than_zero_seconds(self):
        for seconds in ("", "abc", "0", "-2", "nan", "inf"):
            with self.subTest(seconds=seconds), \
                    self.assertRaisesRegex(ValueError, "Timer"):
                core.compile_logic_graph({
                    "nodes": [node(1, "timer", seconds=seconds)],
                    "edges": []}, self.IOS)
        for kind, value in (("bool", "true"), ("int", "0"), ("float", "-1"),
                            ("str", "5")):
            with self.subTest(kind=kind), \
                    self.assertRaisesRegex(ValueError, "Timer"):
                core.compile_logic_graph({
                    "nodes": [node(1, "timer", seconds="1"),
                              node(2, "constant", const_type=kind,
                                   const_value=value)],
                    "edges": [wire(2, "value", 1, "every")]}, self.IOS)

    def test_a_timed_io_still_turns_on_the_items_power(self):
        body = core.compile_logic_graph({
            "nodes": [node(1, "timer", seconds="1"),
                      node(2, "io", io_id="1", io_mode="output"),
                      node(3, "constant", const_type="int", const_value="5")],
            "edges": [wire(1, "exec", 2, "exec"),
                      wire(3, "value", 2, "amount")]}, self.IOS)
        self.assertEqual(body["tick_ops"][0]["timer"], "AOYTimer1")
        self.assertEqual(body["tick_ops"][-1],
                         {"power_apply": {"both": False, "keep": False}})
        props = {p["name"]: p["value"] for p in core._power_part(body)["props"]}
        self.assertEqual((props["bIsGenerator"], props["NetPowerOutput"]),
                         (True, 5.0))


class StationEditorTests(unittest.TestCase):
    def test_stations_saved_together_are_split_up(self):
        import tempfile
        with tempfile.TemporaryDirectory() as folder:
            types = "Astro/Content/Items/ItemTypes/"
            files = {
                "smelter": [core.STATION_OUTPUT_LISTS["Smelting Furnace"],
                            types + "Intermediates/Copper.uasset"],
                "chemistry": [core.STATION_OUTPUT_LISTS["Chemistry Lab"],
                              types + "Composites/Rubber.uasset",
                              types + "Intermediates/Plastic.uasset"],
                "centrifuge": [core.SOIL_CONVERSION_TABLE],
                "condenser": [core.CONDENSER_ASSET]}
            workspace = core.create_mod_workspace("Mod", folder)
            path = core._workspace_editors_path(workspace, folder)
            path.write_text(json.dumps({"stations": [
                rel for rels in files.values() for rel in rels]}))
            self.assertEqual(
                core.read_workspace_editors(workspace, folder), files)
            # Saving one keeps the others.
            core.mark_workspace_editor(workspace, "condenser", ["x"], folder)
            self.assertEqual(
                {**files, "condenser": [core.CONDENSER_ASSET, "x"]},
                core.read_workspace_editors(workspace, folder))
            self.assertNotIn("stations", json.loads(path.read_text()))


class ModDependencyTests(unittest.TestCase):
    """A mod can say which other installed mods it needs."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.mods = self.root / "Saved" / "Mods"
        self.mods.mkdir(parents=True)
        self.workspace = core.create_mod_workspace("Lamp", self.root)

    def pak(self, folder, name):
        (folder / name).write_text("pak " + name, encoding="utf-8")

    def test_installed_mods_are_picked_from_the_mods_folder(self):
        for name in ("001-Other-1.0.0_P.pak", "002-Other-2.1.0_P.pak",
                     "003-Third-0.2.0_P.pak",
                     "999-AstroModIntegrator_P.pak",
                     "004-Lamp-0.1.0_P.pak", "notes.txt",
                     "000-Broken_P.pak"):
            self.pak(self.mods, name)
        mods = core.installed_game_mods(self.mods)
        self.assertEqual(
            [(mod["mod_id"], mod["version"]) for mod in mods
             if mod["mod_id"] != "Lamp"],
            [("Other", "2.1.0"), ("Third", "0.2.0")])
        self.assertEqual(
            [(mod["mod_id"], mod["version"])
             for mod in core.installed_game_mods(self.mods,
                                                 exclude="Lamp")],
            [("Other", "2.1.0"), ("Third", "0.2.0")])

    def test_dependencies_go_into_metadata_like_the_mod_loader_reads_them(self):
        deps = {"Other": "1.2.0", "Third": "0.1.0"}
        core.set_mod_dependencies(self.workspace, deps, self.root)
        meta = core.read_mod_metadata(self.workspace, self.root)["metadata"]
        self.assertEqual(meta["dependencies"], deps)
        self.assertEqual(core.read_mod_dependencies(self.workspace, self.root),
                         deps)
        # The mod loader also allows a version inside an object.
        path = (self.root / "Workspaces" / "Lamp"
                / core.read_mod_metafile(self.workspace, self.root)[
                    "package_folder"] / "metadata.json")
        data = json.loads(path.read_text(encoding="utf-8"))
        data["dependencies"]["Other"] = {"version": "1.2.0"}
        path.write_text(json.dumps(data), encoding="utf-8")
        self.assertEqual(core.read_mod_dependencies(self.workspace, self.root),
                         deps)
        # Saving again keeps everything else in the metadata.
        core.set_mod_dependencies(self.workspace, {"Third": "0.1.0"},
                                  self.root)
        meta = core.read_mod_metadata(self.workspace, self.root)["metadata"]
        self.assertEqual(meta["mod_id"], "Lamp")
        self.assertEqual(meta["dependencies"], {"Third": "0.1.0"})
        core.set_mod_dependencies(self.workspace, {}, self.root)
        meta = core.read_mod_metadata(self.workspace, self.root)["metadata"]
        self.assertNotIn("dependencies", meta)
        with self.assertRaises(ValueError):
            core.set_mod_dependencies(self.workspace, {"Lamp": "1.0.0"},
                                      self.root)
        with self.assertRaises(ValueError):
            core.set_mod_dependencies(self.workspace, {"Other": "new"},
                                      self.root)

    def test_validate_warns_when_a_needed_mod_is_missing_or_too_old(self):
        for name in ("002-Other-1.5.0_P.pak", "003-Third-2.0.0_P.pak"):
            self.pak(self.mods, name)
        core.set_mod_dependencies(
            self.workspace, {"Other": "2.0.0", "Gone": "1.0.0"}, self.root)
        with mock.patch.dict(os.environ, {
                "AOY_GAME_MODS": str(self.mods)}):
            issues = core.check_mod_dependencies(self.workspace, root=self.root)
            report = core.validate_mod(self.workspace, self.root, fix=False)
        text = "\n".join(issue["message"] for issue in issues)
        self.assertIn("Other 1.5.0 is too old", text)
        self.assertIn("Gone isn't installed", text)
        self.assertNotIn("Third", text)
        self.assertTrue(all(issue["severity"] == "warning"
                            for issue in issues))
        warnings = "\n".join(
            issue["message"] for issue in report["issues"]
            if issue["severity"] == "warning")
        self.assertIn("Other 1.5.0 is too old", warnings)
        self.assertIn("Gone isn't installed", warnings)
        # A new enough installed mod gives no warning.
        core.set_mod_dependencies(self.workspace, {"Third": "2.0.0"},
                                  self.root)
        with mock.patch.dict(os.environ, {
                "AOY_GAME_MODS": str(self.mods)}):
            self.assertEqual(
                core.check_mod_dependencies(self.workspace, root=self.root),
                [])


class SafeLaunchTests(unittest.TestCase):
    """Only ever on a made-up game folder, never on the real one."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.saved = Path(tmp.name) / "Saved"
        self.paks = self.saved / "Paks"
        (self.saved / "Mods").mkdir(parents=True)
        (self.paks / "UE4SS").mkdir(parents=True)
        for name in ("001-Other_P.pak", "999-AstroModIntegrator_P.pak",
                     "UE4SS/mods.txt"):
            (self.paks / name).write_text("mine " + name)
        (self.saved / "Mods" / "000-Other_P.pak").write_text("mine")
        self.before = self.files()
        self.pak = Path(tmp.name) / "000-Lamp-0.1.0_P.pak"
        self.pak.write_text("lamp")
        for patch in (
                mock.patch.dict(os.environ, {
                    "AOY_GAME_MODS": str(self.saved / "Mods")}),
                mock.patch.object(core, "_integrate_mods", self.integrate),
                mock.patch.object(core, "game_running",
                                  side_effect=lambda: self.running)):
            patch.start()
            self.addCleanup(patch.stop)
        self.running = False

    def integrate(self, folder):
        (folder / "999-AstroModIntegrator_P.pak").write_text("for lamp")

    def files(self):
        return {str(p.relative_to(self.saved)): p.read_text()
                for p in self.saved.rglob("*") if p.is_file()}

    def test_only_this_mod_is_on_and_then_all_is_as_before(self):
        core.start_safe_mods(self.pak)
        self.assertEqual(sorted(p.name for p in self.paks.rglob("*.pak")),
                         ["000-Lamp-0.1.0_P.pak",
                          "999-AstroModIntegrator_P.pak"])
        self.assertTrue(core.safe_mods_active())
        self.assertTrue(core.end_safe_mods())
        self.assertEqual(self.files(), self.before)
        self.assertFalse(core.safe_mods_active())
        self.assertFalse(core.end_safe_mods())

    def test_a_failure_changes_nothing(self):
        with mock.patch.object(core, "_integrate_mods",
                               side_effect=OSError("no")), \
                self.assertRaises(OSError):
            core.start_safe_mods(self.pak)
        self.assertEqual(self.files(), self.before)
        real = Path.rename

        def stuck(path, target):        # Putting the new folder in place.
            if path.name == core.SAFE_NEW:
                raise PermissionError("in use")
            return real(path, target)

        with mock.patch.object(Path, "rename", stuck), \
                self.assertRaises(OSError):
            core.start_safe_mods(self.pak)
        self.assertEqual(self.files(), self.before)

    def test_nothing_moves_while_the_game_is_open(self):
        self.running = True
        with self.assertRaisesRegex(OSError, "Close Astroneer"):
            core.start_safe_mods(self.pak)
        self.running = False
        core.start_safe_mods(self.pak)
        self.running = True
        self.assertFalse(core.end_safe_mods())
        self.assertTrue(core.safe_mods_active())

    def test_a_second_start_keeps_the_first_set_of_mods(self):
        core.start_safe_mods(self.pak)
        core.start_safe_mods(self.pak)
        core.end_safe_mods()
        self.assertEqual(self.files(), self.before)

    def test_it_recovers_from_stopping_halfway(self):
        # AOY closed right after the real folder was set aside.
        self.paks.rename(self.saved / core.SAFE_KEPT)
        self.assertTrue(core.end_safe_mods())
        self.assertEqual(self.files(), self.before)

    def test_files_that_appeared_meanwhile_are_not_deleted(self):
        core.start_safe_mods(self.pak)
        (self.paks / "005-New_P.pak").write_text("only here")
        core.end_safe_mods()
        after = self.files()
        self.assertIn("only here", after.values())
        for name, text in self.before.items():
            self.assertEqual(after[name], text)

    def test_waiting_ends_when_the_game_closes_or_never_opens(self):
        for seen, wanted in (([False, True, True, False, False], True),
                             ([False] * 50, False)):
            core.start_safe_mods(self.pak)
            states = iter(seen)
            with mock.patch.object(core, "game_running",
                                   side_effect=lambda: next(states, False)):
                self.assertEqual(
                    core.wait_for_game(start_within=.05, every=.001), wanted)
            self.assertEqual(self.files(), self.before)

    def test_needed_mods_stay_on_and_everything_is_restored(self):
        # One needed mod is already switched on, another only sits in Mods.
        (self.paks / "002-Helper-1.2.0_P.pak").write_text("helper")
        (self.saved / "Mods" / "002-Helper-1.2.0_P.pak").write_text("helper")
        (self.saved / "Mods" / "004-Hidden-1.0.0_P.pak").write_text("hidden")
        before = self.files()
        root = Path(self.pak).parent
        workspace = core.create_mod_workspace("Lamp", root)
        core.set_mod_dependencies(
            workspace, {"Helper": "1.2.0", "Hidden": "1.0.0",
                        "Gone": "1.0.0"}, root)
        extra = core.safe_launch_extra_paks(workspace, root=root)
        self.assertEqual(
            sorted(p.name for p in extra),
            ["002-Helper-1.2.0_P.pak", "004-Hidden-1.0.0_P.pak"])
        core.start_safe_mods(self.pak, extra)
        self.assertEqual(
            sorted(p.name for p in self.paks.rglob("*.pak")),
            ["000-Lamp-0.1.0_P.pak", "002-Helper-1.2.0_P.pak",
             "004-Hidden-1.0.0_P.pak", "999-AstroModIntegrator_P.pak"])
        self.assertTrue(core.end_safe_mods())
        self.assertEqual(self.files(), before)
        self.assertFalse(core.safe_mods_active())


class TurningTests(unittest.TestCase):
    def test_angles_mean_the_same_as_in_the_game(self):
        # Pitch lifts the front, yaw turns it, roll tips the top sideways.
        for angles, axis, wanted in (
                ((90, 0, 0), 0, (0, 0, 1)), ((0, 90, 0), 0, (0, 1, 0)),
                ((0, 0, 90), 2, (0, 1, 0)), ((90, 0, 180), 2, (1, 0, 0))):
            column = core.rotation_matrix(*angles)[:, axis]
            self.assertLess(abs(column - wanted).max(), 1e-9, angles)

    def test_angles_survive_a_round_trip(self):
        for angles in ((10, 20, 30), (-80, 170, -95), (90, 0, 180),
                       (90, 40, 0), (-90, 25, 60), (0, 0, 180)):
            turned = core.rotation_matrix(*angles)
            again = core.rotation_matrix(*core.rotation_angles(turned))
            self.assertLess(abs(turned - again).max(), 1e-6, angles)


class GameSlotTests(WorkspaceCase):
    def setUp(self):
        super().setUp()
        self.workspace = core.create_mod_workspace("Mod", self.root)
        self.asked = []

        def stage(_workspace, rel, _root=None, **_kwargs):
            target = core.mod_game_asset(self.workspace, rel, self.root)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(b"from the game")

        def helper(command, path, data, **_kwargs):
            self.asked.append((command, Path(path).stem, json.loads(
                Path(data).read_text(encoding="utf-8"))))
        for name, fake in (("override_asset_from_game", stage),
                           ("_aoytrade_json", helper)):
            patch = mock.patch.object(core, name, fake)
            patch.start()
            self.addCleanup(patch.stop)

    def slot(self, slot_id):
        return next(s for s in core.list_game_slots(self.workspace, self.root)
                    if s["id"] == slot_id)

    def files(self):
        return sorted(f.stem for f in
                      core.mod_asset_files(self.workspace, self.root))

    def test_the_games_slots_start_with_every_spot(self):
        slots = core.list_game_slots(self.workspace, self.root)
        self.assertEqual([(s["id"], s["name"], s["changed"]) for s in slots],
                         [("t2", "Medium (T2)", False),
                          ("t3", "Large (T3)", False),
                          ("t4", "Extra Large (T4)", False)])
        self.assertEqual(
            [[len(s["fits"][f"t{n}"]) for n in (1, 2, 3, 4)] for s in slots],
            [[2, 1, 0, 0], [4, 2, 1, 0], [8, 4, 2, 1]])
        for slot in slots:
            self.assertEqual(slot["spots"], slot["fits"])
            self.assertEqual(core._clean_slot_shape(slot)["fits"],
                             slot["fits"])

    def test_a_size_with_no_spots_is_refused_and_the_tree_stays(self):
        slot = self.slot("t2")
        core.save_game_slot(self.workspace, "t2",
                            {**slot["fits"], "t1": []}, self.root)
        self.assertEqual([(c, n) for c, n, _ in self.asked],
                         [("bp-slot-tree", "ChassisSlot"),
                          ("bp-slot-tree", "ChassisSlot_Tier2")])
        self.assertEqual(self.asked[0][2], {"slot_tier": 2, "tree": None,
                                            "refused": [1]})
        self.assertEqual(self.files(), ["ChassisSlot", "ChassisSlot_Tier2"])
        again = self.slot("t2")
        self.assertTrue(again["changed"])
        self.assertEqual(again["fits"]["t1"], [])

    def test_one_spot_turned_off_leaves_the_others_where_they_are(self):
        slot = self.slot("t3")
        core.save_game_slot(self.workspace, "t3", {
            **slot["fits"], "t1": slot["fits"]["t1"][1:],
            "t2": slot["fits"]["t2"][:1]}, self.root)
        self.assertEqual(self.asked[0][2], {
            "slot_tier": 3, "refused": [], "tree": {
                "slots": ["Subslot 1", None], "subs": [
                    {"slots": [None, "Subslot 1_2"], "subs": []},
                    {"slots": ["Subslot 2_1", "Subslot 2_2"], "subs": []}]}})

    def test_back_to_normal_takes_the_slot_out_of_the_mod(self):
        slot = self.slot("t4")
        core.save_game_slot(self.workspace, "t4",
                            {**slot["fits"], "t4": []}, self.root)
        self.assertEqual(self.files(),
                         ["XLChassisSlot", "XLChassisSlot_Extended"])
        # Turning every spot on again is the same as Back to Normal.
        core.save_game_slot(self.workspace, "t4", slot["spots"], self.root)
        self.assertEqual(self.files(), [])
        self.assertFalse(self.slot("t4")["changed"])
        self.assertEqual(core.read_workspace_editors(
            self.workspace, self.root), {})

    def test_undo_brings_the_old_choice_back(self):
        slot = self.slot("t2")
        core.backup_workspace(self.workspace, "Edit Slot", self.root)
        core.save_game_slot(self.workspace, "t2",
                            {**slot["fits"], "t1": []}, self.root)
        core.restore_workspace_undo(self.workspace, self.root)
        self.assertFalse(self.slot("t2")["changed"])
        self.assertEqual(self.files(), [])


class SlotTypeTests(WorkspaceCase):
    def setUp(self):
        super().setUp()
        self.workspace = core.create_mod_workspace("Slots", self.root)

    def test_slots_are_numbered_instead_of_named(self):
        entry = core.save_slot_type(self.workspace, {
            "strokes": [[[1, 1], [7, 1]], [[4, 1], [4, 6]]],
            "slotlets": [[1, 1], [7, 1], [4, 6]]}, self.root)
        self.assertEqual((entry["id"], entry["number"], entry["name"]),
                         ("1", 1, "Slot 1"))
        self.assertEqual(len(entry["strokes"]), 2)
        changed = core.save_slot_type(self.workspace, {
            "id": "1", "name": "Socket",
            "strokes": [[[0, 0], [99, 2]]], "slotlets": [[-4, 9]]},
            self.root)
        self.assertEqual(changed["name"], "Slot 1")
        # The design grid has no edge: far-away points are kept as drawn.
        self.assertEqual(changed["strokes"], [[[0, 0], [99, 2]]])
        self.assertEqual(changed["slotlets"], [[-4, 9]])
        self.assertEqual(core.list_slot_types(self.workspace, self.root),
                         [changed])
        self.assertEqual(core.save_slot_type(self.workspace, {}, self.root)
                         ["id"], "2")
        self.assertFalse(core.delete_slot_type(self.workspace, "missing",
                                               self.root))

    def test_a_deleted_slots_number_is_never_used_again(self):
        # An item could still have the old slot on it.
        for _ in range(2):
            core.save_slot_type(self.workspace, {}, self.root)
        for slot_id in ("2", "1"):
            self.assertTrue(core.delete_slot_type(self.workspace, slot_id,
                                                  self.root))
        self.assertEqual(core.list_slot_types(self.workspace, self.root), [])
        self.assertEqual(core.save_slot_type(self.workspace, {}, self.root)
                         ["id"], "3")

    def test_slots_from_when_they_had_names_get_a_number_that_stays(self):
        # Items point at the old ids, so those are kept.
        core._slot_types_path(self.workspace, self.root).write_text(
            json.dumps({"slots": [{"id": "my_slot", "name": "My Slot"},
                                  {"id": "twin", "name": "Twin"}]}),
            encoding="utf-8")

        def listed():
            return [(s["id"], s["name"]) for s in
                    core.list_slot_types(self.workspace, self.root)]
        self.assertEqual(listed(), [("my_slot", "Slot 1"), ("twin", "Slot 2")])
        core.delete_slot_type(self.workspace, "my_slot", self.root)
        core.save_slot_type(self.workspace, {}, self.root)
        self.assertEqual(listed(), [("twin", "Slot 2"), ("3", "Slot 3")])

    def test_custom_types_use_a_game_slot(self):
        slots = [{"id": "socket", "name": "Socket"}]
        self.assertEqual(core.io_slot_class("socket", slots),
                         "/Game/Slots/Any_Slot")
        self.assertEqual(core.io_slot_class("socket"),
                         core.io_slot_class("cable_plug"))
        self.assertEqual(core.io_slot_class("t2"),
                         "/Game/Slots/ChassisSlots/ChassisSlot")

    def test_custom_slot_types_get_their_own_slot_class_in_the_mod(self):
        core.save_slot_type(self.workspace, {
            "strokes": [[[1, 1], [7, 1]]]}, self.root)
        self.assertEqual(
            core.custom_slot_class(self.workspace, "1", self.root),
            "/Game/Mods/AOY/Slots/AOYSlot_1")
        announced = core._slot_types_for_workspace(self.workspace, self.root)
        self.assertEqual(announced[0]["id"], "1")
        self.assertEqual(announced[0]["slot_class"],
                         "/Game/Mods/AOY/Slots/AOYSlot_1")
        self.assertEqual(
            core.io_slot_class("1", announced),
            "/Game/Mods/AOY/Slots/AOYSlot_1")

    def test_a_slot_drawing_becomes_a_mesh_for_the_game(self):
        obj = core.slot_mesh_obj({"strokes": [[[1, 1], [7, 1]]],
                                  "slotlets": [[4, 4]]})
        verts, texcoords, faces = [], [], []
        for line in obj.splitlines():
            if line.startswith("v "):
                verts.append(tuple(float(n) for n in line.split()[1:4]))
            elif line.startswith("vt "):
                texcoords.append(line)
            elif line.startswith("f "):
                faces.append([int(part.split("/")[0])
                              for part in line.split()[1:]])
        self.assertTrue(verts)
        self.assertTrue(texcoords)
        self.assertTrue(faces)
        self.assertTrue(all(len(face) in (3, 4) for face in faces))
        self.assertTrue(all(1 <= i <= len(verts)
                            for face in faces for i in face))
        self.assertTrue(all(-34.01 <= x <= 34.01 and -34.01 <= y <= 34.01
                            and -0.001 <= z <= 12.0
                            for x, y, z in verts))
        plain = core.slot_mesh_obj({"strokes": [[[0, 0], [8, 2]]],
                                    "slotlets": []})
        self.assertLess(plain.count("\nf "), obj.count("\nf "))
        empty = core.slot_mesh_obj({})
        self.assertIn("\nf ", empty)
        self.assertNotEqual(plain, obj)

    def test_a_slot_can_be_designed_past_the_old_starter_square(self):
        points = [[20, 30], [-6, 14]]
        entry = core.save_slot_type(self.workspace, {
            "name": "Far", "strokes": [[[0, 20], [24, 20]]],
            "slotlets": points, "fits": {"t1": [[p] for p in points]}},
            self.root)
        self.assertEqual(entry["strokes"], [[[0, 20], [24, 20]]])
        self.assertEqual(entry["slotlets"], points)
        plan = core.slot_fit_plan(entry)
        spots = {c["name"]: c["location"] for c in plan["components"]}
        # Measured from the middle of the drawing, 8.5 for each square.
        self.assertEqual(spots["Subslot1"], [93.5, 68.0, 3.0])
        self.assertEqual(spots["Subslot2"], [-127.5, -68.0, 3.0])
        obj = core.slot_mesh_obj(entry)
        xs = [float(line.split()[1]) for line in obj.splitlines()
              if line.startswith("v ")]
        self.assertLess(min(xs), -127.5)
        self.assertGreater(max(xs), 93.5)

    def test_a_drawn_slot_sits_in_the_middle_wherever_it_was_drawn(self):
        def made(move):
            corners = [[x + move, y + move] for x, y in
                       ((0, 0), (6, 0), (0, 4), (6, 4))]
            return {"id": "1", "strokes": [[corners[0], corners[3]]],
                    "slotlets": corners, "fits": {"t1": [[c] for c in corners]}}
        near, far = made(0), made(30)
        self.assertEqual(core.slot_mesh_obj(near), core.slot_mesh_obj(far))
        self.assertEqual(core.slot_fit_plan(near), core.slot_fit_plan(far))
        pad = core.slot_triangles("1", [far]).reshape(-1, 3)
        self.assertLess(abs(pad.min(0) + pad.max(0))[:2].max(), 0.01)
        spots = [c["location"] for c in core.slot_fit_plan(far)["components"]
                 if abs(c["location"][0]) > 1 and abs(c["location"][1]) > 1]
        self.assertEqual(sorted(map(tuple, spots)), sorted(
            (x, y, 3.0) for x in (-25.5, 25.5) for y in (-17.0, 17.0)))

    def test_a_drawn_slotlet_sits_where_its_item_will_go(self):
        # The pad mesh and the fit spot tree have to agree on the spot.
        point = [1, 7]
        entry = core._clean_slot_shape({
            "slotlets": [point, [5, 1]], "fits": {"t1": [[point]]}})
        plan = core.slot_fit_plan(entry)
        spot = plan["components"][0]["location"]
        self.assertEqual(spot[:2], [-17.0, 25.5])
        ring = []
        for line in core.slot_mesh_obj(entry).splitlines():
            if not line.startswith("v "):
                continue
            x, y, z = (float(n) for n in line.split()[1:4])
            y = -y                      # Unreal mirrors .obj files.
            if abs(z - (core.SLOT_PAD_TOP + 1.4)) < 0.001 and y > 0:
                ring.append((x, y))
        self.assertTrue(ring)
        center = spot[:2]
        near = [math.hypot(x - center[0], y - center[1]) for x, y in ring]
        self.assertTrue(any(abs(distance - 4.0) < 0.001 for distance in near))
        self.assertTrue(all(distance <= 4.001 for distance in near))

    def test_pasting_slot_shapes_offers_medium_to_extra_large_and_own_types(self):
        shapes = core.slot_shapes()
        # Small (T1) is just a single slotlet, so it can't be pasted.
        self.assertEqual([(s["id"], s["name"]) for s in shapes],
                         [("t2", "Medium (T2)"), ("t3", "Large (T3)"),
                          ("t4", "Extra Large (T4)")])
        self.assertTrue(all(shape.get("builtin") for shape in shapes))
        counts = {
            "t2": (2, {"t1": 2, "t2": 1}),
            "t3": (4, {"t1": 4, "t2": 2, "t3": 1}),
            "t4": (8, {"t1": 8, "t2": 4, "t3": 2, "t4": 1}),
        }
        for shape in shapes:
            slotlets, fits = counts[shape["id"]]
            self.assertEqual(len(shape["slotlets"]), slotlets)
            for tier in (1, 2, 3, 4):
                self.assertEqual(
                    len(shape["fits"][f"t{tier}"]), fits.get(f"t{tier}", 0))
            # Every shape survives the designer's cleaning untouched.
            cleaned = core._clean_slot_shape(shape)
            self.assertEqual(cleaned["fits"], shape["fits"])
            # Straight lines have two points; more would draw as a curve.
            self.assertTrue(all(len(stroke) == 2
                                for stroke in shape["strokes"]))
        by_id = {shape["id"]: shape for shape in shapes}
        self.assertEqual(by_id["t2"]["strokes"], [[[0, 0], [18, 0]]])
        # Large is an H: two Medium lines joined through their middles.
        self.assertEqual(by_id["t3"]["strokes"], [
            [[0, 0], [0, 18]], [[34, 0], [34, 18]], [[0, 9], [34, 9]]])
        # Extra Large is two Large ones on their side, joined the same way.
        self.assertEqual(len(by_id["t4"]["strokes"]), 7)
        self.assertIn([[9, 17], [56, 17]], by_id["t4"]["strokes"])
        for shape in shapes:
            # Only the slot's own lines: nothing is drawn around them.
            self.assertEqual(
                core.slot_shape_bounds(shape),
                core.slot_shape_bounds({"strokes": [],
                                        "slotlets": shape["slotlets"]}))
            ends = [p for stroke in shape["strokes"] for p in stroke]
            self.assertTrue(all(p in ends for p in shape["slotlets"]))

    def test_pasted_slots_are_as_big_as_the_games_own(self):
        by_id = {s["id"]: s["slotlets"] for s in core.slot_shapes()}
        # Measured in ChassisSlot, LargeChassisSlot and XLChassisSlot.
        size = lambda a, b: math.dist(a, b) * core.SLOT_CELL
        self.assertAlmostEqual(size(*by_id["t2"]), 145, delta=10)
        t3, t4 = by_id["t3"], by_id["t4"]
        self.assertAlmostEqual(size(t3[0], t3[2]), 284, delta=10)
        self.assertAlmostEqual(size(t4[0], t4[2]), 280, delta=10)
        self.assertAlmostEqual(size(t4[0], t4[4]), 402, delta=10)

    def test_own_slot_types_can_be_pasted(self):
        own = core.slot_shapes([{
            "id": "twin_port", "name": "Twin Port",
            "strokes": [[[0, 0], [4, 0]]], "slotlets": [[2, 1], [2, 3]]}])
        self.assertEqual(len(own), 4)
        self.assertEqual((own[-1]["id"], own[-1]["name"],
                          own[-1]["builtin"]), ("twin_port", "Twin Port", False))
        self.assertNotIn("fits", own[-1])

    def test_a_pasted_shape_lands_with_its_top_left_where_asked(self):
        shapes = {shape["id"]: shape for shape in core.slot_shapes()}
        medium = shapes["t2"]
        moved = core.slot_shape_at(medium, 10, 20)
        self.assertEqual(moved["slotlets"], [[10, 20], [28, 20]])
        self.assertEqual(moved["strokes"][0][0], [10, 20])
        self.assertEqual(moved["fits"]["t1"], [[[10, 20]], [[28, 20]]])
        self.assertEqual(moved["fits"]["t2"], [[[10, 20], [28, 20]]])
        # Pasting adds to what is already drawn without removing it.
        base = core.merge_slot_shape(
            {}, {"slotlets": [[2, 2]], "fits": {"t1": [[[2, 2]]]}})
        self.assertEqual(base["slotlets"], [[2, 2]])
        self.assertEqual(len(base["fits"]["t1"]), 1)
        merged = core.merge_slot_shape(base, medium, at=[10, 20])
        self.assertEqual(merged["slotlets"], [[2, 2], [10, 20], [28, 20]])
        self.assertEqual(len(merged["strokes"]), 1)
        self.assertEqual(len(merged["fits"]["t1"]), 3)
        self.assertEqual(len(merged["fits"]["t2"]), 1)
        # A shape drawn without fit spots pasted onto a plain drawing adds none.
        plain = core.merge_slot_shape({}, {"strokes": [], "slotlets": [[1, 1]]})
        self.assertNotIn("fits", plain)

    def test_two_pasted_extra_large_shapes_make_an_xxl_slot(self):
        xl = next(shape for shape in core.slot_shapes()
                  if shape["id"] == "t4")
        one = core.merge_slot_shape({}, xl, at=[0, 0])
        two = core.merge_slot_shape(one, xl, at=[80, 0])
        self.assertEqual(len(two["slotlets"]), 16)
        self.assertEqual(len(two["fits"]["t4"]), 2)
        self.assertEqual(len(two["fits"]["t3"]), 4)
        self.assertEqual(len(two["fits"]["t2"]), 8)
        self.assertEqual(len(two["fits"]["t1"]), 16)
        self.assertEqual(len(two["strokes"]), 14)
        plan = core.slot_fit_plan(two)
        self.assertEqual((plan["slot_tier"], plan["allowed"]),
                         (5, [1, 2, 3, 4]))
        # Two Extra Large spots, each with its whole nested tree of spots.
        self.assertEqual(len(plan["components"]), 30)
        self.assertTrue(all(plan["tree"]["slots"]))
        spots = [component["location"] for component in plan["components"]]
        # The two Extra Large middles, side by side, and the first one's two
        # Large middles.
        for x in (32.5, 112.5, 9, 56):
            self.assertIn([(x - 72.5) * core.SLOT_CELL, 0, 3.0],
                          spots)
        # And the whole XXL slot is saved and loaded back as drawn.
        saved = core.save_slot_type(self.workspace, {
            "name": "XXL", **two}, self.root)
        self.assertEqual(core.list_slot_types(self.workspace, self.root)[0]
                         ["slotlets"], two["slotlets"])

    def test_a_slot_type_keeps_where_each_size_fits(self):
        points = [[1, 1], [7, 1], [1, 7], [7, 7], [4, 4], [4, 1]]
        saved = core.save_slot_type(self.workspace, {
            "name": "Fits", "slotlets": points,
            "fits": {
                "t1": [[[1, 1]], [[1, 1]], [[4, 4]], [[3, 3]]],
                "t2": [[[1, 1], [7, 1]], [[1, 1], [7, 7]],
                       [[1, 1]], [[4, 4], [99, 99]]],
                "t3": [[[7, 7], [1, 7], [4, 4], [4, 1]]],
                "t4": []}}, self.root)
        fits = saved["fits"]
        # A slotlet can only be one T1 spot, once; unknown ones are dropped.
        self.assertEqual(fits["t1"], [[[1, 1]], [[4, 4]]])
        # The second pair shares its slotlet with the first; the short group
        # and the one with a slotlet nobody drew are dropped.
        self.assertEqual(fits["t2"], [[[1, 1], [7, 1]]])
        self.assertEqual(fits["t3"], [[[7, 7], [1, 7], [4, 4], [4, 1]]])
        # Two sizes that overlap without one containing the other can't both
        # be kept; the bigger size wins.
        conflict = core._clean_slot_fits(
            {"t2": [[[1, 1], [7, 1]]],
             "t3": [[[1, 1], [7, 7], [1, 7], [4, 4]]]}, points)
        self.assertEqual(conflict["t3"], [[[1, 1], [7, 7], [1, 7], [4, 4]]])
        self.assertEqual(conflict["t2"], [])
        listed = core.list_slot_types(self.workspace, self.root)[0]
        self.assertEqual(listed["fits"], fits)
        legacy = core.save_slot_type(self.workspace, {
            "name": "Old", "slotlets": points}, self.root)
        self.assertNotIn("fits", legacy)
        self.assertIsNone(core.slot_fit_plan(legacy))

    def test_fit_spots_become_the_games_slot_tree(self):
        points = [[1, 1], [7, 1], [1, 7], [7, 7]]
        entry = core._clean_slot_shape({
            "slotlets": points, "fits": {
                "t1": [[p] for p in points],
                "t2": [[[1, 1], [7, 1]], [[1, 7], [7, 7]]],
                "t3": [[[1, 1], [7, 1], [1, 7], [7, 7]]]}})
        plan = core.slot_fit_plan(entry)
        # One tier above the biggest spots, like the game's larger slots.
        self.assertEqual(plan["slot_tier"], 4)
        self.assertEqual(plan["allowed"], [1, 2, 3])
        spots = {c["name"]: c["location"] for c in plan["components"]}
        self.assertEqual(len(spots), 7)
        # Leaves sit on the drawn slotlets; each spot's middle is between
        # the slotlets it holds.
        self.assertEqual(spots["Subslot1"], [-25.5, -25.5, 3.0])
        self.assertEqual(spots["Subslot3"], [0.0, -25.5, 3.0])
        self.assertEqual(spots["Subslot7"], [0.0, 0.0, 3.0])
        tree = plan["tree"]
        self.assertEqual(tree["slots"], ["Subslot7", None])
        large, empty = tree["subs"]
        self.assertEqual(len(empty["slots"]), 2)
        self.assertEqual(empty["slots"], [None, None])
        self.assertEqual(large["slots"], ["Subslot3", "Subslot6"])
        below, above = large["subs"]
        self.assertEqual(below["slots"], ["Subslot1", "Subslot2"])
        self.assertEqual(above["slots"], ["Subslot4", "Subslot5"])
        self.assertEqual((below["subs"], above["subs"]), ([], []))

    def test_fit_spots_can_be_left_off_or_block_every_size(self):
        points = [[1, 1], [7, 1]]
        none = core._clean_slot_shape({
            "slotlets": points, "fits": {"t1": [], "t2": [], "t3": [],
                                          "t4": []}})
        plan = core.slot_fit_plan(none)
        self.assertEqual((plan["slot_tier"], plan["allowed"]), (2, []))
        self.assertEqual(plan["components"], [])
        # A single Medium pair gets its own middle between the two slotlets.
        pair = core._clean_slot_shape({
            "slotlets": points, "fits": {"t2": [[[1, 1], [7, 1]]]}})
        plan = core.slot_fit_plan(pair)
        self.assertEqual((plan["slot_tier"], plan["allowed"]), (3, [2]))
        self.assertEqual(plan["tree"]["slots"], ["Subslot3", None])
        self.assertEqual(plan["tree"]["subs"][0]["slots"],
                         ["Subslot1", "Subslot2"])
        self.assertEqual(plan["components"][2]["location"],
                         [0.0, 0.0, 3.0])

    def test_a_slot_visual_also_places_its_fit_spots(self):
        asked = []

        def helper(command, _asset, *data, **_options):
            asked.append((command, json.loads(Path(data[-1])
                                              .read_text("utf-8"))))
            return {}

        bp = self.root / "Astro/Content/Mods/AOY/Mod/AOYSlot_quad.uasset"
        bp.parent.mkdir(parents=True, exist_ok=True)
        bp.write_bytes(b"x")
        points = [[1, 1], [7, 1], [1, 7], [7, 7]]
        entry = core._clean_slot_shape({
            "slotlets": points, "fits": {
                "t2": [[[1, 1], [7, 1]], [[1, 7], [7, 7]]],
                "t3": [points]}})
        with mock.patch.object(core, "_aoytrade_json", helper), \
                mock.patch.object(core, "fill_mesh_materials"):
            core._add_slot_visual(self.root, bp, "/Game/Mods/AOY/Mod",
                                  "AOYSlot_quad", self.root, entry=entry)
        self.assertEqual([name for name, _ in asked],
                         ["bp-add-components", "bp-slot-tree"])
        parts = asked[0][1]["components"]
        self.assertEqual(parts[0]["name"], "Visible Mesh")
        # Like the game's slots: the box the cursor hits, around the whole pad.
        box = parts[1]
        self.assertEqual((box["name"], box["class"]),
                         ("Collision", "/Script/Engine/BoxComponent"))
        size = {prop["name"]: prop["value"] for prop in box["props"]}
        pad = [[float(word) for word in line.split()[1:]]
               for line in core.slot_mesh_obj(entry).splitlines()
               if line.startswith("v ")]
        for axis in (0, 1):
            self.assertAlmostEqual(
                size["RelativeScale3D"][axis] * 32,
                (max(p[axis] for p in pad) - min(p[axis] for p in pad)) / 2)
        reach = size["RelativeScale3D"][2] * 32
        self.assertLess(size["RelativeLocation"][2] - reach, 3)
        self.assertGreater(size["RelativeLocation"][2] + reach, 50)
        spot_parts = {part["name"]: part for part in parts[2:]}
        self.assertEqual(len(spot_parts), 7)
        self.assertTrue(all(part["class"] == "/Script/Engine/SceneComponent"
                            and part["variable"] is True
                            for part in spot_parts.values()))
        tree = asked[1][1]
        self.assertEqual((tree["slot_tier"], tree["allowed"]), (4, [2, 3]))
        self.assertEqual(tree["tree"]["slots"], ["Subslot7", None])

    def test_a_built_slot_gets_its_fit_spots(self):
        workspace = core.create_mod_workspace("Mod", self.root)
        points = [[1, 1], [7, 1]]
        core.save_slot_type(workspace, {
            "name": "Pair", "slotlets": points,
            "fits": {"t2": [[[1, 1], [7, 1]]]}}, self.root)
        def run_unreal(_editor, _project, _script, _timeout):
            # The kit script writes its result next to itself and cook
            # output appears in the temp folder; fake both here.
            script = Path(_script)
            (script.parent / "cooked" / "Mod" / "Content" / "Mods" / "AOY"
             / "Mod").mkdir(parents=True, exist_ok=True)
            for name in ("Lamp_IT", "Lamp_BP", "AOYSlot_1",
                         "AOYSlot_1Mesh"):
                (script.parent / "cooked" / "Mod" / "Content" / "Mods"
                 / "AOY" / "Mod" / f"{name}.uasset").write_bytes(b"x")
            (script.parent / "result.json").write_text(
                json.dumps({"ok": True}), encoding="utf-8")
            return mock.Mock(returncode=0, stdout="", stderr="")

        seen = {}

        def add_slot(ws, bp, package, name, root=None, entry=None):
            seen[name] = entry

        def cook(project, package, class_name, item_names, out, timeout=None,
                 extra_names=()):
            folder = out / project.stem / "Content" / "Mods" / "AOY" / "Mod"
            folder.mkdir(parents=True, exist_ok=True)
            for name in (class_name + "_IT", class_name + "_BP",
                         *extra_names):
                (folder / f"{name}.uasset").write_bytes(b"x")
            return folder

        with mock.patch.object(core, "_resolve_project",
                               return_value=self.root / "Kit/Astro.uproject"), \
                mock.patch.object(core, "_resolve_editor",
                                  return_value="ue"), \
                mock.patch.object(core, "_run_in_unreal", run_unreal), \
                mock.patch.object(core, "_cook_kit_item", cook), \
                mock.patch.object(core, "_apply_item_look"), \
                mock.patch.object(core, "_add_item_body"), \
                mock.patch.object(core, "_add_slot_visual", add_slot), \
                mock.patch.object(core, "mod_game_asset",
                                  side_effect=lambda ws, rel, root=None:
                                  workspace / rel):
            spec = core._kit_spec_from_changes(
                {"connectors": [[70, 0, 10, 0, 0, 0, "1", "1"],
                                [70, 0, 10, 0, 0, 0, "2", "1"],
                                [70, 0, 10, 0, 0, 0, "3", "cable_plug"]],
                 "logic": {"nodes": [{"id": 1, "kind": "board",
                                      "ios": ["1", "3"]}], "edges": []}},
                "Lamp")
            spec["slot_types"] = core._slot_types_for_workspace(
                workspace, self.root)
            core.build_kit_item(workspace, "Lamp", spec, self.root)
        # One with power for IO 1, and one without for IO 2.
        for name in ("AOYSlot_1", "AOYSlot_1_Off"):
            self.assertEqual(seen[name]["fits"]["t2"], [[[1, 1], [7, 1]]])


class CondenserPlanetTests(WorkspaceCase):
    """The Atmospheric Condenser's gases can be changed for each planet."""
    GASES = ("Hydrogen", "Argon", "Methane", "Nitrogen", "Sulfur", "Helium")
    DENSITIES = {
        "T2_Planet_Terran": [0.75, 0, 0, 1, 0, 0],
        "T2_Planet_TerranMoon": [0, 0, 0, 0, 0, 0],
        "T2_Planet_Arid": [0.5, 0, 0, 0, 1, 0],
        "T2_Planet_Exotic": [1, 0.5, 0, 0.75, 0, 0],
        "T2_Planet_ExoticMoon": [0.25, 0, 0.75, 0, 0, 0],
        "T2_Planet_Tundra": [0, 1, 0, 0, 0, 0],
        "T2_Planet_Radiated": [0, 0, 1, 0.5, 0.75, 0.25],
        "T2_Planet_U32_Expansion": [1, 1, 1, 1, 1, 1],
    }

    def gas_path(self, name):
        return f"/Game/Items/ItemTypes/Gases/{name}/{name}"

    def resources(self, file_stem, densities=None):
        values = (self.DENSITIES[file_stem] if densities is None
                  else densities)
        return {"resources": [
            {"item_name": name, "item_path": self.gas_path(name),
             "density": float(density)}
            for name, density in zip(self.GASES, values)]}

    def fake_game(self, planets=None):
        game = self.root / "local" / "Astro-WindowsNoEditor"
        for name, rel in core.CONDENSER_PLANETS:
            if planets is not None and name not in planets:
                continue
            target = game / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(b"planet")
            target.with_suffix(".uexp").write_bytes(b"planet-exp")
        return game

    def test_every_planet_lists_its_six_gases_as_ppu(self):
        workspace = core.create_mod_workspace("Mod", self.root)
        self.fake_game()
        calls = []

        def fake(op, *args, **kwargs):
            self.assertEqual(op, "atmosphere-get")
            calls.append(Path(args[0]).stem)
            return self.resources(Path(args[0]).stem)

        with mock.patch.object(core, "_aoytrade_json", side_effect=fake):
            planets = core.list_condenser_planets(workspace, self.root)
        self.assertEqual(
            [planet["name"] for planet in planets],
            ["Sylva", "Desolo", "Calidor", "Vesania", "Novus", "Glacio",
             "Atrox", "Aeoluz"])
        self.assertEqual(len(calls), 8)
        sylva = planets[0]
        self.assertEqual(
            sylva["asset_rel"],
            "Astro/Content/Planets/PlanetAssets/T2_Planet_Terran.uasset")
        self.assertEqual([gas["name"] for gas in sylva["gases"]],
                         list(self.GASES))
        self.assertEqual(
            {gas["name"]: gas["ppu"] for gas in sylva["gases"]},
            {"Hydrogen": 75, "Argon": 0, "Methane": 0, "Nitrogen": 100,
             "Sulfur": 0, "Helium": 0})
        self.assertEqual(sylva["gases"][0]["item_path"],
                         self.gas_path("Hydrogen"))
        self.assertEqual(sylva["gases"][0]["display_name"], "Hydrogen")
        atrox = next(planet for planet in planets
                     if planet["name"] == "Atrox")
        self.assertEqual(
            {gas["name"]: gas["ppu"] for gas in atrox["gases"]},
            {"Hydrogen": 0, "Argon": 0, "Methane": 100, "Nitrogen": 50,
             "Sulfur": 75, "Helium": 25})
        aeoluz = planets[-1]
        self.assertEqual(
            aeoluz["asset_rel"],
            "Astro/Content/U32_Expansion/Planets/GlitchPlanet/"
            "T2_Planet_U32_Expansion.uasset")
        self.assertEqual([gas["ppu"] for gas in aeoluz["gases"]], [100] * 6)

    def test_planets_missing_from_the_game_are_left_out(self):
        workspace = core.create_mod_workspace("Mod", self.root)
        self.fake_game(planets={"Sylva", "Atrox"})
        with mock.patch.object(core, "_aoytrade_json",
                               side_effect=lambda op, *args, **kw:
                               self.resources(Path(args[0]).stem)):
            planets = core.list_condenser_planets(workspace, self.root)
        self.assertEqual([planet["name"] for planet in planets],
                         ["Sylva", "Atrox"])

    def test_editing_a_planets_amounts_stages_that_planet_only(self):
        workspace = core.create_mod_workspace("Mod", self.root)
        game = self.fake_game()
        rel = core.CONDENSER_PLANET_ASSETS["Sylva"]
        source = game / rel
        calls = []

        def fake(op, *args, **kwargs):
            if op == "atmosphere-get":
                return self.resources(Path(args[0]).stem)
            if op == "atmosphere-set":
                payload = json.loads(Path(args[1]).read_text(encoding="utf-8"))
                calls.append((Path(args[0]), payload))
                return {"count": len(payload)}
            raise AssertionError(op)

        with mock.patch.object(core, "_aoytrade_json", side_effect=fake):
            result = core.set_condenser_planet(
                workspace, "Sylva",
                {"Hydrogen": 200, "Nitrogen": 0, "Argon": 25}, self.root)
        self.assertEqual(len(calls), 1)
        staged, payload = calls[0]
        self.assertEqual(staged, self.package(workspace) / rel)
        self.assertEqual(
            [(row["path"].rsplit("/", 1)[-1], row["density"])
             for row in payload],
            [("Hydrogen", 2.0), ("Argon", 0.25), ("Methane", 0.0),
             ("Nitrogen", 0.0), ("Sulfur", 0.0), ("Helium", 0.0)])
        self.assertTrue(staged.is_file())
        self.assertTrue(staged.with_suffix(".uexp").is_file())
        self.assertEqual(source.read_bytes(), b"planet")
        planets_dir = self.package(workspace) / "Astro" / "Content"
        staged_planets = sorted(
            path.name for path in planets_dir.rglob("T2_Planet_*.uasset"))
        self.assertEqual(staged_planets, ["T2_Planet_Terran.uasset"])
        self.assertEqual(result["planet"], "Sylva")
        self.assertEqual(result["asset_rel"], rel)
        self.assertEqual(result["gases"],
                         {"Hydrogen": 200, "Argon": 25, "Methane": 0,
                          "Nitrogen": 0, "Sulfur": 0, "Helium": 0})

    def test_a_planet_can_be_set_to_make_no_gas_at_all(self):
        workspace = core.create_mod_workspace("Mod", self.root)
        self.fake_game()
        calls = []

        def fake(op, *args, **kwargs):
            if op == "atmosphere-get":
                return self.resources(Path(args[0]).stem)
            payload = json.loads(Path(args[1]).read_text(encoding="utf-8"))
            calls.append(payload)
            return {"count": len(payload)}

        with mock.patch.object(core, "_aoytrade_json", side_effect=fake):
            result = core.set_condenser_planet(
                workspace, "Atrox", {name: 0 for name in self.GASES},
                self.root)
        self.assertEqual([row["density"] for row in calls[0]], [0.0] * 6)
        self.assertEqual(set(result["gases"].values()), {0})

    def test_bad_planet_gas_names_and_amounts_are_refused(self):
        workspace = core.create_mod_workspace("Mod", self.root)
        self.fake_game()
        with mock.patch.object(core, "_aoytrade_json",
                               side_effect=lambda op, *args, **kw:
                               self.resources(Path(args[0]).stem)):
            with self.assertRaises(ValueError):
                core.set_condenser_planet(workspace, "Pluto",
                                          {"Hydrogen": 10}, self.root)
            with self.assertRaises(ValueError):
                core.set_condenser_planet(workspace, "Sylva",
                                          {"Unobtainium": 10}, self.root)
            with self.assertRaises(ValueError):
                core.set_condenser_planet(workspace, "Sylva",
                                          {"Hydrogen": -5}, self.root)
            with self.assertRaises(ValueError):
                core.set_condenser_planet(
                    workspace, "Sylva",
                    {"Hydrogen": core.CONDENSER_PPU_MAX + 1}, self.root)
            with self.assertRaises(ValueError):
                core.set_condenser_planet(workspace, "Sylva", {},
                                          self.root)
        self.assertFalse(
            (self.package(workspace) / "Astro").exists())

    def test_condenser_planets_come_from_the_staged_copy_when_there_is_one(self):
        workspace = core.create_mod_workspace("Mod", self.root)
        self.fake_game(planets={"Sylva"})
        rel = core.CONDENSER_PLANET_ASSETS["Sylva"]
        staged = self.package(workspace) / rel
        staged.parent.mkdir(parents=True)
        staged.write_bytes(b"planet")
        staged.with_suffix(".uexp").write_bytes(b"planet-exp")
        asked = []

        def fake(op, *args, **kwargs):
            asked.append(Path(args[0]))
            return self.resources(Path(args[0]).stem)

        with mock.patch.object(core, "_aoytrade_json", side_effect=fake):
            core.list_condenser_planets(workspace, self.root)
        self.assertEqual(asked, [staged.resolve()])


class NumberTypeTests(unittest.TestCase):
    def test_whole_and_decimal_numbers_are_the_same_number_kind(self):
        body = core.compile_logic_graph({
            "nodes": [
                {"id": 1, "kind": "event", "event": "use"},
                {"id": 2, "kind": "if"},
                {"id": 3, "kind": "cmp", "op": "gt"},
                {"id": 4, "kind": "constant", "const_type": "number",
                 "const_value": "2"},
                {"id": 5, "kind": "constant", "const_type": "float",
                 "const_value": "0.5"}],
            "edges": [{"from": [1, "exec"], "to": [2, "exec"]},
                      {"from": [3, "value"], "to": [2, "cond"]},
                      {"from": [4, "value"], "to": [3, "a"]},
                      {"from": [5, "value"], "to": [3, "b"]}]})
        condition = body["ops"][0]["if"]
        self.assertEqual(condition["operand"], "number")
        self.assertEqual(condition["a"], {"const": 2.0, "type": "number"})
        self.assertEqual(condition["b"], {"const": 0.5, "type": "number"})

    def test_old_number_variable_types_load_as_number(self):
        body = core.compile_logic_graph({
            "nodes": [
                {"id": 1, "kind": "event", "event": "use"},
                {"id": 2, "kind": "setvar", "var_name": "Count",
                 "var_type": "float"},
                {"id": 3, "kind": "constant", "const_type": "int",
                 "const_value": "1"}],
            "edges": [{"from": [1, "exec"], "to": [2, "exec"]},
                      {"from": [3, "value"], "to": [2, "value"]}]})
        self.assertEqual(body["ops"], [{
            "set_var": "AOYVar_count", "type": "number",
            "value": {"const": 1, "type": "number"}}])


class StorageIOTests(unittest.TestCase):
    IOS = [{"id": "1", "type": "t2"}]

    def compile(self, action, *inputs):
        nodes = [node(1, "event", event="use"),
                 node(2, "io", io_id="1", io_action=action)]
        edges = [wire(1, "exec", 2, "exec")]
        for number, (pin, kind, value) in enumerate(inputs, 3):
            nodes.append(node(number, "constant", const_type=kind,
                              const_value=value))
            edges.append(wire(number, "value", 2, pin))
        return core.compile_logic_graph({"nodes": nodes, "edges": edges},
                                        self.IOS)

    def test_storage_io_actions_compile(self):
        remove = self.compile("remove", ("number", "number", "1"))
        self.assertEqual(remove["ops"], [{"storage_io": {
            "io": "1", "action": "remove",
            "number": {"const": 1.0, "type": "number"}}}])
        add = self.compile("add", ("item", "item", "/Game/A/B"))
        self.assertEqual(add["ops"], [{"storage_io": {
            "io": "1", "action": "add",
            "item": {"item": "/Game/A/B", "type": "item"}}}])
        modify = self.compile("modify", ("number", "number", "0.5"))
        self.assertEqual(modify["ops"][0]["storage_io"]["action"], "modify")
        replace = self.compile("replace", ("number", "number", "0"),
                               ("item", "item", "/Game/A/B"))
        step = replace["ops"][0]["storage_io"]
        self.assertEqual((step["action"], step["io"]), ("replace", "1"))
        self.assertEqual(step["number"], {"const": 0.0, "type": "number"})
        self.assertEqual(step["item"], {"item": "/Game/A/B", "type": "item"})

    def test_storage_io_needs_its_pins(self):
        with self.assertRaisesRegex(ValueError, "Number"):
            self.compile("remove")
        with self.assertRaisesRegex(ValueError, "Item"):
            self.compile("add")
        with self.assertRaisesRegex(ValueError, "Item"):
            self.compile("add", ("item", "number", "2"))

    def test_a_storage_io_does_not_move_power(self):
        body = self.compile("remove", ("number", "number", "0"))
        self.assertEqual(core._find_in(body["ops"], "power_set"), [])
        self.assertFalse(core._power_part(body)["props"][1]["value"])


class ListValueTests(unittest.TestCase):
    IOS = [{"id": "1", "type": "t1"}]

    def compile(self, nodes, edges):
        return core.compile_logic_graph({"nodes": nodes, "edges": edges},
                                        self.IOS)

    def test_the_items_on_a_storage_slot_can_be_counted(self):
        body = self.compile([
            node(1, "event", event="use"),
            node(2, "io", io_id="1", io_action="modify"),
            node(3, "constant", const_type="number", const_value="0.5"),
            node(4, "if"), node(5, "cmp", op="gte"),
            node(6, "constant", const_type="number", const_value="3"),
            node(7, "list_count"), node(8, "destroy")],
            [wire(1, "exec", 2, "exec"),
             wire(3, "value", 2, "number"),
             wire(2, "exec", 4, "exec"),
             wire(2, "list", 7, "list"),
             wire(7, "value", 5, "a"), wire(6, "value", 5, "b"),
             wire(5, "value", 4, "cond"), wire(4, "any", 8, "exec")])
        self.assertEqual(body["ops"][1], {
            "if": {"cmp": "gte", "operand": "number", "type": "bool",
                   "a": {"list_count": {"storage_list": "1", "type": "list"},
                         "type": "number"},
                   "b": {"const": 3.0, "type": "number"}},
            "then": [{"destroy": True}]})

    def test_an_item_can_be_read_from_the_list_by_position(self):
        body = self.compile([
            node(1, "event", event="use"),
            node(2, "io", io_id="1", io_action="add"),
            node(3, "list_item"),
            node(4, "io", io_id="1", io_action="modify"),
            node(5, "constant", const_type="number", const_value="0")],
            [wire(1, "exec", 2, "exec"), wire(2, "exec", 4, "exec"),
             wire(4, "list", 3, "list"), wire(5, "value", 3, "number"),
             wire(3, "value", 2, "item"), wire(5, "value", 4, "number")])
        self.assertEqual(body["ops"][0], {"storage_io": {
            "io": "1", "action": "add",
            "item": {"list_item": {"storage_list": "1", "type": "list"},
                     "at": {"const": 0.0, "type": "number"},
                     "type": "item"}}})

    def test_items_can_be_compared(self):
        body = self.compile([
            node(1, "event", event="use"), node(2, "if"),
            node(3, "cmp", op="eq"), node(4, "list_item"),
            node(5, "constant", const_type="item",
                 const_value="/Game/Items/Astronium"),
            node(6, "destroy"),
            node(7, "io", io_id="1", io_action="modify"),
            node(8, "constant", const_type="number", const_value="0.5"),
            node(9, "constant", const_type="number", const_value="0")],
            [wire(1, "exec", 7, "exec"), wire(8, "value", 7, "number"),
             wire(7, "exec", 2, "exec"), wire(7, "list", 4, "list"),
             wire(9, "value", 4, "number"), wire(4, "value", 3, "a"),
             wire(5, "value", 3, "b"), wire(3, "value", 2, "cond"),
             wire(2, "any", 6, "exec")])
        condition = body["ops"][1]["if"]
        self.assertEqual((condition["cmp"], condition["operand"]),
                         ("eq", "item"))
        self.assertEqual(condition["b"],
                         {"item": "/Game/Items/Astronium", "type": "item"})
        self.assertEqual(condition["a"]["type"], "item")

    def test_items_can_only_be_compared_as_the_same_or_different(self):
        body = self.compile([
            node(1, "event", event="use"), node(2, "io", io_id="1",
                                                io_action="modify"),
            node(3, "constant", const_type="number", const_value="0.5"),
            node(4, "if"), node(5, "cmp", op="neq"), node(6, "destroy"),
            node(7, "list_item"), node(8, "constant", const_type="number",
                                         const_value="0"),
            node(9, "constant", const_type="item",
                 const_value="/Game/Items/Astronium")],
            [wire(1, "exec", 2, "exec"), wire(3, "value", 2, "number"),
             wire(2, "exec", 4, "exec"), wire(2, "list", 7, "list"),
             wire(8, "value", 7, "number"), wire(7, "value", 5, "a"),
             wire(9, "value", 5, "b"), wire(5, "value", 4, "cond"),
             wire(4, "any", 6, "exec")])
        self.assertEqual(body["ops"][1]["if"]["cmp"], "neq")
        self.assertEqual(body["ops"][1]["if"]["operand"], "item")
        with self.assertRaisesRegex(ValueError, "Item"):
            self.compile([
                node(1, "event", event="use"), node(2, "io", io_id="1",
                                                    io_action="modify"),
                node(3, "constant", const_type="number", const_value="0.5"),
                node(4, "if"), node(5, "cmp", op="gt"), node(6, "destroy"),
                node(7, "constant", const_type="item",
                     const_value="/Game/Items/Astronium"),
                node(8, "constant", const_type="item",
                     const_value="/Game/Items/Resin")],
                [wire(1, "exec", 2, "exec"), wire(3, "value", 2, "number"),
                 wire(2, "exec", 4, "exec"), wire(7, "value", 5, "a"),
                 wire(8, "value", 5, "b"), wire(5, "value", 4, "cond"),
                 wire(4, "any", 6, "exec")])

    def test_list_nodes_need_the_right_pins(self):
        with self.assertRaisesRegex(ValueError, "List"):
            self.compile([
                node(1, "event", event="use"), node(2, "destroy"),
                node(3, "if"), node(4, "list_count"),
                node(5, "constant", const_type="number", const_value="1")],
                [wire(1, "exec", 3, "exec"),
                 wire(5, "value", 4, "list"),
                 wire(4, "value", 3, "cond"), wire(3, "any", 2, "exec")])
        with self.assertRaisesRegex(ValueError, "Number"):
            self.compile([
                node(1, "event", event="use"), node(2, "io", io_id="1",
                                                    io_action="add"),
                node(3, "list_item")],
                [wire(1, "exec", 2, "exec"),
                 wire(2, "list", 3, "list"),
                 wire(3, "value", 2, "item")])

    def test_an_if_cannot_pass_list_or_item_values(self):
        for kind in ("list", "item"):
            with self.subTest(kind):
                nodes = [node(1, "event", event="use"), node(2, "if"),
                         node(3, "io", io_id="1", io_action="modify"),
                         node(4, "constant", const_type="number",
                              const_value="0.5"),
                         node(5, "constant", const_type="bool",
                              const_value="true"),
                         node(6, "setvar", var_name="Taken", var_type="bool")]
                edges = [wire(1, "exec", 3, "exec"),
                         wire(4, "value", 3, "number"),
                         wire(3, "exec", 6, "exec"),
                         wire(5, "value", 2, "cond"),
                         wire(2, "any", 6, "value")]
                if kind == "list":
                    edges.append(wire(3, "list", 2, "true"))
                else:
                    nodes.append(node(7, "constant", const_type="item",
                                      const_value="/Game/Items/Astronium"))
                    edges.append(wire(7, "value", 2, "true"))
                with self.assertRaisesRegex(ValueError, "If"):
                    self.compile(nodes, edges)


class ChangeAttributeTests(unittest.TestCase):
    def compile(self, attribute, text):
        return core.compile_logic_graph({
            "nodes": [
                {"id": 1, "kind": "event", "event": "use"},
                {"id": 2, "kind": "setattr", "attribute": attribute,
                 "text": text},
                {"id": 3, "kind": "destroy"}],
            "edges": [{"from": [1, "exec"], "to": [2, "exec"]},
                      {"from": [2, "exec"], "to": [3, "exec"]}]})

    def test_it_changes_the_title_description_or_subtitle(self):
        for attribute, text in (("title", "Old Lamp"),
                                ("description", "It glows."),
                                ("subtitle", "Made on Sylva")):
            with self.subTest(attribute):
                body = self.compile(attribute, text)
                self.assertEqual(body["ops"], [
                    {"set_attr": attribute, "text": text},
                    {"destroy": True}])

    def test_it_passes_on_the_white_arrow_and_takes_any_text(self):
        body = self.compile("title", "A very long name " * 10)
        self.assertEqual(body["ops"][1], {"destroy": True})
        self.assertEqual(self.compile("description", "")["ops"][0],
                         {"set_attr": "description", "text": ""})

    def test_it_needs_a_known_attribute(self):
        with self.assertRaisesRegex(ValueError, "Title"):
            self.compile("colour", "red")


class ExportTests(WorkspaceCase):
    def pack(self, findings):
        source = self.root / "mod"
        (source / "Astro/Content/Mods/AOY/M").mkdir(parents=True,
                                                    exist_ok=True)
        repak = self.root / "repak.exe"
        repak.write_bytes(b"")
        with mock.patch.object(core, "_aoytrade_json", side_effect=findings) as self.helper, \
                mock.patch.object(core, "_run") as run:
            core.pack_pak(source, self.root / "out.pak", repak)
        return run

    def test_an_item_that_would_crash_the_game_is_not_exported(self):
        broken = {"rel": "M/A_BP.uasset", "prop": "Logic",
                  "message": "Open the item and press Save Item."}
        with self.assertRaisesRegex(ValueError, "A: .*Save Item"):
            self.pack([{"value_issues": [broken]}])

    def test_an_item_with_a_broken_model_is_not_exported(self):
        broken = {"rel": "M/A_BP.uasset", "prop": "Model",
                  "message": "Open the item and press Save Item."}
        with self.assertRaisesRegex(ValueError, "A: .*Save Item"):
            self.pack([{"value_issues": [broken]}])

    def test_other_mods_still_export(self):
        self.pack([{"value_issues": []}, {}]).assert_called_once()
        self.assertEqual([call.args[0] for call in self.helper.call_args_list],
                         ["audit-assets", "link-assets"])
        self.pack(OSError("no helper")).assert_called_once()


class ToolLookupTests(WorkspaceCase):
    def setUp(self):
        super().setUp()
        home = mock.patch.object(core.Path, "home", return_value=self.root)
        home.start()
        self.addCleanup(home.stop)
        local = mock.patch.object(core, "_settings_dir",
                                  return_value=self.root / "local")
        local.start()
        self.addCleanup(local.stop)
        steam = mock.patch.object(core, "_steam_registry_folder",
                                  return_value=None, create=True)
        steam.start()
        self.addCleanup(steam.stop)
        env = mock.patch.dict(core.os.environ, clear=True)
        env.start()
        self.addCleanup(env.stop)

    def make_game(self, folder):
        pak = (folder / "Astro/Content/Paks/Astro-WindowsNoEditor.pak")
        pak.parent.mkdir(parents=True)
        pak.write_bytes(b"x")
        return pak

    def test_finds_the_game_in_an_extra_steam_library_on_linux(self):
        library = self.root / "games"
        vdf = self.root / ".local/share/Steam/steamapps/libraryfolders.vdf"
        vdf.parent.mkdir(parents=True)
        vdf.write_text('"libraryfolders" { "1" { "path" "%s" } }'
                       % str(library).replace("\\", "\\\\"))
        self.make_game(library / "steamapps/common/ASTRONEER")
        self.assertIn(library / "steamapps/common/ASTRONEER",
                      core._steam_game_dirs())

    def test_steam_says_where_it_is_installed(self):
        steam = self.root / "Jogos/Steam"
        pak = self.make_game(steam / "steamapps/common/ASTRONEER")
        with mock.patch.object(core, "_steam_registry_folder",
                               return_value=steam):
            self.assertEqual(core.find_game_pak(), pak)

    def test_epic_says_where_unreal_is_installed(self):
        for rel in ("Win64/UE4Editor-Cmd.exe", "Linux/UE4Editor-Cmd"):
            exe = self.root / "Motor/Engine/Binaries" / rel
            exe.parent.mkdir(parents=True)
            exe.write_bytes(b"x")
        listed = self.root / "Epic/UnrealEngineLauncher/LauncherInstalled.dat"
        listed.parent.mkdir(parents=True)
        listed.write_text(json.dumps({"InstallationList": [
            {"AppName": "UE_5.5", "InstallLocation": "C:/Other"},
            {"AppName": "UE_4.27",
             "InstallLocation": str(self.root / "Motor")}]}),
            encoding="utf-8")
        with mock.patch.dict(core.os.environ, ProgramData=str(self.root)):
            self.assertEqual(core._epic_unreal_folder(), self.root / "Motor")
            listed.write_text("{broken", encoding="utf-8")
            self.assertIsNone(core._epic_unreal_folder())

    def test_saved_game_folder_is_used_first(self):
        pak = self.make_game(self.root / "My Games/ASTRONEER")
        core.save_game_folder(self.root / "My Games/ASTRONEER")
        self.assertEqual(core.find_game_pak(), pak)

    def test_saving_a_folder_without_the_game_is_rejected(self):
        with self.assertRaises(ValueError):
            core.save_game_folder(self.root)

    def test_saved_unreal_folder_is_used(self):
        for rel in ("Win64/UE4Editor-Cmd.exe", "Linux/UE4Editor-Cmd"):
            exe = self.root / "UE/Engine/Binaries" / rel
            exe.parent.mkdir(parents=True)
            exe.write_bytes(b"x")
        core.save_unreal_folder(self.root / "UE")
        self.assertEqual(core.find_unreal_cmd().parent.parent,
                         self.root / "UE/Engine/Binaries")

    def test_dotnet_installed_in_the_home_folder_is_found(self):
        name = "dotnet.exe" if sys.platform == "win32" else "dotnet"
        exe = self.root / ".dotnet" / name
        exe.parent.mkdir()
        exe.write_bytes(b"x")
        with mock.patch.object(core.shutil, "which", return_value=None):
            self.assertEqual(core._dotnet(), str(exe))

    def test_proton_mods_folder_is_found(self):
        base = self.root / ".local/share/Steam/steamapps"
        self.make_game(base / "common/ASTRONEER")
        saved = (base / "compatdata/361420/pfx/drive_c/users/steamuser"
                 / "AppData/Local/Astro/Saved")
        saved.mkdir(parents=True)
        self.assertEqual(core.game_mods_dir(), saved / "Mods")


class ModNoteTests(WorkspaceCase):
    """Notes ride inside the mod pak without touching the game's content."""

    def setUp(self):
        super().setUp()
        self.workspace = core.create_mod_workspace("Notes", self.root)
        self.package = self.package(self.workspace)

    def source(self, name: str, text: str = "hello") -> Path:
        path = self.root / "pick" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def test_a_note_goes_in_the_pak_but_outside_the_game_content(self):
        note = core.add_mod_note(
            self.workspace, self.source("Read me.md", "# Hi"), self.root)
        target = self.package / "notes" / "Read me.md"
        self.assertEqual((note["name"], note["rel"]),
                         ("Read me.md", "notes/Read me.md"))
        self.assertEqual(target.read_text(encoding="utf-8"), "# Hi")
        self.assertFalse(str(target).startswith(str(self.package / "Astro")))
        listed = core.list_mod_notes(self.workspace, self.root)
        self.assertEqual([entry["name"] for entry in listed], ["Read me.md"])

    def test_only_text_and_markdown_files_can_be_notes(self):
        for name in ("picture.png", "program.exe", "notes"):
            with self.subTest(name), \
                    self.assertRaisesRegex(ValueError, "txt"):
                core.add_mod_note(self.workspace, self.source(name), self.root)

    def test_a_note_with_the_same_name_is_only_replaced_when_asked(self):
        core.add_mod_note(self.workspace, self.source("note.txt", "one"),
                          self.root)
        with self.assertRaises(FileExistsError):
            core.add_mod_note(self.workspace, self.source("note.txt", "two"),
                              self.root)
        target = self.package / "notes" / "note.txt"
        self.assertEqual(target.read_text(encoding="utf-8"), "one")
        core.add_mod_note(self.workspace, self.source("note.txt", "two"),
                          self.root, overwrite=True)
        self.assertEqual(target.read_text(encoding="utf-8"), "two")

    def test_removing_the_last_note_removes_the_folder(self):
        core.add_mod_note(self.workspace, self.source("note.txt"), self.root)
        self.assertTrue(core.remove_mod_note(self.workspace, "note.txt",
                                             self.root))
        self.assertFalse((self.package / "notes").exists())
        self.assertFalse(core.remove_mod_note(self.workspace, "note.txt",
                                              self.root))
        with self.assertRaises(ValueError):
            core.remove_mod_note(self.workspace, "../metadata.json", self.root)

    def test_notes_survive_cleanup_and_count_as_something_added(self):
        core.add_mod_note(self.workspace, self.source("note.md", "hi"),
                          self.root)
        self.assertEqual(core.cleanup_workspace(self.workspace, self.root), [])
        report = core.validate_mod(self.workspace, fix=False, root=self.root)
        self.assertNotIn("Nothing has been added", str(report["issues"]))
        self.assertFalse([issue for issue in report["issues"]
                          if "notes" in str(issue).lower()])

    @unittest.skipIf(core._find_repak() is None, "repak isn't installed")
    def test_a_note_ends_up_in_the_exported_pak(self):
        core.add_mod_note(self.workspace, self.source("hello.txt", "for later"),
                          self.root)
        out = self.root / "mod.pak"
        packed = core.pack_pak(self.package, out)
        self.assertEqual(packed.returncode, 0, packed.stderr)
        unpacked = self.root / "unpacked"
        result = core.unpack_pak(out, unpacked)
        self.assertEqual(result.returncode, 0, result.stderr)
        found = list(unpacked.rglob("hello.txt"))
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0].read_text(encoding="utf-8"), "for later")
        self.assertIn("notes", found[0].relative_to(unpacked).parts)


class PreviewCoverageTests(WorkspaceCase):
    """The preview library covers every catalog mesh and icon it can."""

    def setUp(self):
        super().setUp()
        self.game = self.root / "local" / "Astro-WindowsNoEditor"
        self.content = self.game / "Astro" / "Content"
        self.content.mkdir(parents=True)
        self.cache = self.root / "cache"
        self.library = self.root / "library"
        self.cache.mkdir()
        self.library.mkdir()
        for name, value in (("get_extracted_game_path", self.game),
                            ("_preview_cache_dir", self.cache),
                            ("preview_library_dir", self.library)):
            patcher = mock.patch.object(core, name, return_value=value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def asset(self, object_path, data=b"Default__Texture2D"):
        target = self.game / core._game_rel_from_object_path(object_path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        return target

    def test_icon_choices_skip_materials_that_are_not_pictures(self):
        icons = self.content / "UI" / "Textures" / "Icons"
        icons.mkdir(parents=True)
        for name, data in (("Good", b"Default__Texture2D"),
                           ("Bad", b"Default__Material")):
            (icons / f"{name}.uasset").write_bytes(data)
        listed = core.list_mission_icons(self.root)
        self.assertEqual([entry["path"] for entry in listed],
                         ["/Game/UI/Textures/Icons/Good/Good"])

    def test_a_missing_catalog_mesh_falls_back_to_its_lettered_variant(self):
        variant = ("/Game/TestContent/Content/Icons/"
                   "Catalog_Icon_Thing_A/Catalog_Icon_Thing_A")
        self.asset(variant)
        self.assertEqual(
            core._resolve_mesh_object_path(
                "/Game/TestContent/Content/Icons/"
                "Catalog_Icon_Thing/Catalog_Icon_Thing", self.root),
            variant)

    def test_a_missing_game_mesh_fails_fast_without_unreal(self):
        with mock.patch.object(core, "_export_object_for_preview") as unreal, \
                mock.patch.object(core, "export_mesh_pskx") as export:
            with self.assertRaises(FileNotFoundError):
                core.preview_mesh_path(
                    "/Game/TestContent/Content/Icons/"
                    "Catalog_Icon_Gone/Catalog_Icon_Gone", self.root)
        unreal.assert_not_called()
        export.assert_not_called()

    def test_a_missing_mesh_has_no_uvs_without_unreal(self):
        with mock.patch.object(core, "_export_object_for_preview") as unreal:
            self.assertIsNone(core.load_mesh_uvs(
                "/Game/TestContent/Content/Icons/"
                "Catalog_Icon_Gone/Catalog_Icon_Gone", self.root))
        unreal.assert_not_called()

    def test_a_mod_mesh_still_uses_the_kit_exporter(self):
        with mock.patch.object(core, "export_mesh_pskx",
                               side_effect=OSError("not in the game")), \
                mock.patch.object(core, "_export_object_for_preview",
                                  return_value=Path("out.obj")) as unreal:
            out = core.preview_mesh_path(
                "/Game/Mods/AOY/Mod/Lamp/Lamp", self.root)
        self.assertEqual(out, Path("out.obj"))
        unreal.assert_called_once()

    def test_an_exported_mesh_is_reused_from_the_cache(self):
        mesh = ("/Game/TestContent/Content/Icons/"
                "Catalog_Icon_Thing_A/Catalog_Icon_Thing_A")
        tool = self.root / "AOYMesh.exe"
        tool.write_bytes(b"")
        runs = []

        def run(command, timeout):
            runs.append(command)
            out = Path(command[command.index("--out") + 1])
            made = out / "Astro" / "Content" / "Thing.pskx"
            made.parent.mkdir(parents=True, exist_ok=True)
            made.write_bytes(b"pskx")
            return subprocess.CompletedProcess(command, 0, b"", b"")

        with mock.patch.object(core, "_find_aoymesh", return_value=tool), \
                mock.patch.object(core, "_run", run):
            first = core.export_mesh_pskx(mesh, self.root)
            second = core.export_mesh_pskx(mesh, self.root)
        self.assertEqual(first, second)
        self.assertEqual(len(runs), 1)

    def test_rendering_everything_skips_bad_assets_without_the_kit(self):
        good_mesh = "/Game/TestContent/Content/Icons/Good/Good"
        gone_mesh = "/Game/TestContent/Content/Icons/Gone/Gone"
        good_icon = "/Game/UI/Textures/Icons/Good/Good"
        gone_icon = "/Game/UI/Textures/Icons/Gone/Gone"
        material = "/Game/UI/Textures/Icons/Bad/Bad"
        self.asset(good_mesh)
        self.asset(good_icon)
        self.asset(material, b"Default__Material")

        def export(path, root=None, timeout=600):
            out = self.cache / "mesh.pskx"
            out.write_bytes(b"pskx")
            return out

        def render(source, target, size=256):
            Path(target).write_bytes(b"png")

        def decode(path, target, root=None):
            if "Bad" in path:
                raise OSError("Cooked texture does not name a pixel format.")
            Path(target).write_bytes(b"png")
            return Path(target)

        with mock.patch.object(core, "export_mesh_pskx", export), \
                mock.patch.object(core, "render_mesh_preview", render), \
                mock.patch.object(core, "decode_cooked_texture", decode), \
                mock.patch.object(core, "_export_object_for_preview",
                                  side_effect=AssertionError("Unreal")), \
                mock.patch.object(core, "_export_texture_bmp",
                                  side_effect=AssertionError("Unreal")):
            result = core.build_preview_library(
                [good_mesh, gone_mesh], [good_icon, gone_icon, material],
                root=self.root)
        self.assertEqual(result["count"], 2)
        problems = {key.replace(".", "/"): value
                    for key, value in result["problems"].items()}
        self.assertEqual(set(problems), {gone_mesh, gone_icon, material})
        self.assertIn("not found", problems[gone_mesh])
        self.assertIn("not found", problems[gone_icon])
        self.assertIn("pixel format", problems[material])


class GameExtractionTests(WorkspaceCase):
    def extract(self, returncode):
        """Run extraction with a stand-in for the repak executable."""
        self.target = self.root / "game"
        pak = self.root / "game.pak"
        pak.write_bytes(b"x")

        def repak(command, **_kwargs):
            (self.target / "file.uasset").write_bytes(b"x")
            return subprocess.CompletedProcess(command, returncode, b"", b"bad")

        for name, value in (("get_extracted_game_path", self.target),
                            ("find_game_pak", pak),
                            ("_find_repak", Path("repak")),
                            ("get_game_version", "1.0")):
            patcher = mock.patch.object(core, name, return_value=value)
            patcher.start()
            self.addCleanup(patcher.stop)
        with mock.patch.object(core.subprocess, "run", repak), \
                contextlib.redirect_stdout(io.StringIO()):
            return core.ensure_game_extracted()

    def test_failed_extraction_is_retried_next_start(self):
        self.assertIsNone(self.extract(returncode=1))
        self.assertTrue(core.game_extraction_pending())
        self.assertFalse((self.target / "file.uasset").exists())

    def test_successful_extraction_is_not_repeated(self):
        self.assertEqual(self.extract(returncode=0), self.target)
        self.assertFalse(core.game_extraction_pending())


if __name__ == "__main__":
    unittest.main()
