"""Runs the real AOYTrade helper on an item Unreal cooked."""
import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import core  # noqa: E402

DATA = Path(__file__).resolve().parent / "data"


@unittest.skipIf(core._find_aoytrade() is None, "the helper isn't built")
class BuiltItemTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        for name in ("Lamp_BP.uasset", "Lamp_BP.uexp",
                     "Lamp_IT.uasset", "Lamp_IT.uexp"):
            shutil.copy2(DATA / name, self.folder)

    def test_a_finished_item_does_not_crash_the_game_while_loading(self):
        core._add_item_body(
            self.folder / "Lamp_BP.uasset", "/Game/Mods/AOY/M", "Lamp",
            {"mesh_source": "C:/lamp.obj", "size": 2,
             "mesh_bounds": [[0, 0, 0], [1, 1, 1]],
             "connectors": [[0, 0, 1, 0, 0, 0, "1"]]})
        audit = core._aoytrade_json("audit-assets", self.folder)
        self.assertEqual(audit["failures"], [])
        self.assertEqual(audit["value_issues"], [])

    def finish(self, graph, connectors=(), badge=None):
        """Put logic on the lamp; returns the names in its file."""
        lamp = self.folder / "Lamp_BP.uasset"
        with mock.patch.object(core, "_resolve_workspace"), \
                mock.patch.object(core, "read_mod_metafile", return_value={}), \
                mock.patch.object(core, "mod_game_asset", return_value=lamp):
            core.apply_item_logic("", "Lamp", graph, connectors=connectors,
                                  badge=badge)
        audit = core._aoytrade_json("audit-assets", self.folder)
        self.assertEqual((audit["failures"], audit["value_issues"]), ([], []))
        return lamp.read_bytes()

    def test_a_cable_plug_gets_the_node_that_carries_its_power(self):
        plug = [[0, 0, 1, 0, 0, 0, "1"]]
        names = self.finish({}, plug)
        for name in (b"ActorStreamingPowerNodeComponent",
                     b"StreamingPowerNodeComponentContainer",
                     b"LinkedActorComponentName"):
            self.assertIn(name, names)

    def test_the_badge_is_written_with_and_without_logic(self):
        badge = {"color": [1, 0, 0, 1], "background": core.WHITE_BADGE,
                 "chosen": True}
        names = self.finish({}, badge=badge)
        for name in (b"BadgeColor", b"ui_kb_num_blank", b"AOY_Prompt"):
            self.assertIn(name, names)

    def test_power_is_remembered_with_a_saved_toggle(self):
        names = self.finish({
            "nodes": [{"id": 1, "kind": "event", "event": "use"},
                      {"id": 2, "kind": "toggle"},
                      {"id": 3, "kind": "io", "io_id": "1", "io_mode": "take"},
                      {"id": 4, "kind": "constant", "const_type": "int",
                       "const_value": "5"}],
            "edges": [{"from": [1, "exec"], "to": [2, "exec"]},
                      {"from": [2, "exec"], "to": [3, "exec"]},
                      {"from": [4, "value"], "to": [3, "amount"]}]},
            [[0, 0, 1, 0, 0, 0, "1"]])
        for name in (b"AOYPower", b"SetEnabled", b"bIsLoad", b"Enabled"):
            self.assertIn(name, names)
        # Only the game's character finds its power part this way.
        self.assertNotIn(b"ActorPowerComponent", names)

    def test_cable_plug_power_totals_build_into_the_item(self):
        names = self.finish({
            "nodes": [{"id": 1, "kind": "event", "event": "use"},
                      {"id": 2, "kind": "io", "io_id": "1",
                       "io_mode": "output"},
                      {"id": 3, "kind": "constant", "const_type": "number",
                       "const_value": "5"},
                      {"id": 4, "kind": "setvar", "var_name": "Gen",
                       "var_type": "number"},
                      {"id": 5, "kind": "setvar", "var_name": "Use",
                       "var_type": "number"},
                      {"id": 6, "kind": "setvar", "var_name": "Store",
                       "var_type": "number"}],
            "edges": [{"from": [1, "exec"], "to": [2, "exec"]},
                      {"from": [3, "value"], "to": [2, "amount"]},
                      {"from": [2, "exec"], "to": [4, "exec"]},
                      {"from": [4, "exec"], "to": [5, "exec"]},
                      {"from": [5, "exec"], "to": [6, "exec"]},
                      {"from": [2, "generated"], "to": [4, "value"]},
                      {"from": [2, "consumed"], "to": [5, "value"]},
                      {"from": [2, "stored"], "to": [6, "value"]}]},
            [[0, 0, 1, 0, 0, 0, "1"]])
        for name in (b"EntityLinkComponent",
                     b"StreamingPowerNodeComponentContainer",
                     b"FindStreamingPowerNodeComponent", b"PowerGenerators",
                     b"PowerConsumers", b"Batteries", b"NetPowerOutput",
                     b"CurrentCharge", b"AOYNetGenerated", b"AOYNetStored"):
            self.assertIn(name, names)

    def test_a_cable_plug_mode_can_be_chosen_by_a_number(self):
        names = self.finish({
            "nodes": [{"id": 1, "kind": "event", "event": "use"},
                      {"id": 2, "kind": "io", "io_id": "1"},
                      {"id": 3, "kind": "constant", "const_type": "number",
                       "const_value": "50"},
                      {"id": 4, "kind": "constant", "const_type": "number",
                       "const_value": "2"}],
            "edges": [{"from": [1, "exec"], "to": [2, "exec"]},
                      {"from": [3, "value"], "to": [2, "amount"]},
                      {"from": [4, "value"], "to": [2, "mode"]}]},
            [[0, 0, 1, 0, 0, 0, "1"]])
        for name in (b"EqualEqual_IntInt", b"FFloor", b"SelectFloat",
                     b"bIsGenerator", b"bIsLoad"):
            self.assertIn(name, names)

    def test_variables_and_a_timer_build_into_the_item(self):
        names = self.finish({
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
        for name in (b"AOYVar_count", b"AOYVar_ready", b"AOYTimer6",
                     b"GetWorldDeltaSeconds"):
            self.assertIn(name, names)

    def test_changing_the_title_builds_into_the_item(self):
        names = self.finish({
            "nodes": [
                {"id": 1, "kind": "event", "event": "use"},
                {"id": 2, "kind": "setattr", "attribute": "title",
                 "text": "Glow Lamp"},
                {"id": 3, "kind": "setattr", "attribute": "description",
                 "text": "It glows."},
                {"id": 4, "kind": "setattr", "attribute": "subtitle",
                 "text": "From Sylva"}],
            "edges": [
                {"from": [1, "exec"], "to": [2, "exec"]},
                {"from": [2, "exec"], "to": [3, "exec"]},
                {"from": [3, "exec"], "to": [4, "exec"]}]})
        for name in (b"SetTooltipTitle", b"GetFunctionalItemTypeCDO",
                     b"UpdateWidgetOverrideDescriptionText",
                     b"UpdateWidgetOverrideSubtitleText", b"ControlSymbol"):
            self.assertIn(name, names)

    def test_a_storage_io_can_remove_modify_add_and_replace_items(self):
        lamp = self.folder / "Lamp_BP.uasset"
        slots_file = self.folder / "slots.json"
        slots_file.write_text(json.dumps({"slots": [{
            "name": "IO1", "variable": True,
            "slot_class": "/Game/Slots/Any_Slot",
            "location": [0, 0, 0], "rotation": [0, 0, 0]}]}),
            encoding="utf-8")
        core._aoytrade_json("bp-add-child-slots", lamp, slots_file)
        graph = {
            "nodes": [
                {"id": 1, "kind": "event", "event": "use"},
                {"id": 2, "kind": "io", "io_id": "1", "io_action": "remove"},
                {"id": 3, "kind": "constant", "const_type": "number",
                 "const_value": "0"},
                {"id": 4, "kind": "io", "io_id": "1", "io_action": "modify"},
                {"id": 5, "kind": "constant", "const_type": "number",
                 "const_value": "0.5"},
                {"id": 6, "kind": "io", "io_id": "1", "io_action": "add"},
                {"id": 7, "kind": "constant", "const_type": "item",
                 "const_value":
                     "/Game/Items/ItemTypes/Minables/Astronium/Astronium"},
                {"id": 8, "kind": "io", "io_id": "1", "io_action": "replace"},
                {"id": 9, "kind": "constant", "const_type": "number",
                 "const_value": "1"}],
            "edges": [
                {"from": [1, "exec"], "to": [2, "exec"]},
                {"from": [2, "exec"], "to": [4, "exec"]},
                {"from": [4, "exec"], "to": [6, "exec"]},
                {"from": [6, "exec"], "to": [8, "exec"]},
                {"from": [3, "value"], "to": [2, "number"]},
                {"from": [5, "value"], "to": [4, "number"]},
                {"from": [7, "value"], "to": [6, "item"]},
                {"from": [7, "value"], "to": [8, "item"]},
                {"from": [9, "value"], "to": [8, "number"]}]}
        names = self.finish(graph, [[0, 0, 0, 0, 0, 0, "1", "t1"]])
        for name in (b"GetSlotItem", b"GetSlotPrimaryItem",
                     b"SetAmountUsingFullness", b"MakeReference",
                     b"AddItem", b"K2_DestroyActor", b"AOYSlot", b"IO1"):
            self.assertIn(name, names)

    def test_list_values_count_and_pick_items_on_a_storage_slot(self):
        lamp = self.folder / "Lamp_BP.uasset"
        slots_file = self.folder / "slots.json"
        slots_file.write_text(json.dumps({"slots": [{
            "name": "IO1", "variable": True,
            "slot_class": "/Game/Slots/Any_Slot",
            "location": [0, 0, 0], "rotation": [0, 0, 0]}]}),
            encoding="utf-8")
        core._aoytrade_json("bp-add-child-slots", lamp, slots_file)
        graph = {
            "nodes": [
                {"id": 1, "kind": "event", "event": "use"},
                {"id": 2, "kind": "io", "io_id": "1", "io_action": "add"},
                {"id": 3, "kind": "list_item"},
                {"id": 4, "kind": "constant", "const_type": "number",
                 "const_value": "0"},
                {"id": 5, "kind": "io", "io_id": "1", "io_action": "modify"},
                {"id": 6, "kind": "constant", "const_type": "number",
                 "const_value": "0.5"},
                {"id": 7, "kind": "if"},
                {"id": 8, "kind": "cmp", "op": "gte"},
                {"id": 9, "kind": "list_count"},
                {"id": 10, "kind": "constant", "const_type": "number",
                 "const_value": "1"},
                {"id": 11, "kind": "destroy"},
                {"id": 12, "kind": "constant", "const_type": "item",
                 "const_value":
                     "/Game/Items/ItemTypes/Minables/Astronium/Astronium"},
                {"id": 13, "kind": "cmp", "op": "eq"},
                {"id": 14, "kind": "bool", "op": "and"}],
            "edges": [
                {"from": [1, "exec"], "to": [2, "exec"]},
                {"from": [2, "exec"], "to": [5, "exec"]},
                {"from": [5, "exec"], "to": [7, "exec"]},
                {"from": [5, "list"], "to": [3, "list"]},
                {"from": [4, "value"], "to": [3, "number"]},
                {"from": [3, "value"], "to": [2, "item"]},
                {"from": [6, "value"], "to": [5, "number"]},
                {"from": [5, "list"], "to": [9, "list"]},
                {"from": [9, "value"], "to": [8, "a"]},
                {"from": [10, "value"], "to": [8, "b"]},
                {"from": [3, "value"], "to": [13, "a"]},
                {"from": [12, "value"], "to": [13, "b"]},
                {"from": [8, "value"], "to": [14, "a"]},
                {"from": [13, "value"], "to": [14, "b"]},
                {"from": [14, "value"], "to": [7, "cond"]},
                {"from": [7, "any"], "to": [11, "exec"]}]}
        names = self.finish(graph, [[0, 0, 0, 0, 0, 0, "1", "t1"]])
        for name in (b"KismetArrayLibrary", b"Default__KismetArrayLibrary",
                     b"Array_Length", b"Array_Get", b"Conv_IntToFloat",
                     b"FFloor", b"GetFunctionalItemTypeClass",
                     b"EqualEqual_ClassClass"):
            self.assertIn(name, names)

    def test_power_totals_are_worked_out_before_an_if_branch(self):
        plug = [[0, 0, 1, 0, 0, 0, "1"]]
        self.finish({
            "nodes": [{"id": 1, "kind": "event", "event": "use"},
                      {"id": 2, "kind": "if"},
                      {"id": 3, "kind": "cmp", "op": "gt"},
                      {"id": 4, "kind": "io", "io_id": "1",
                       "io_mode": "output"},
                      {"id": 5, "kind": "constant", "const_type": "number",
                       "const_value": "5"},
                      {"id": 6, "kind": "setvar", "var_name": "Total",
                       "var_type": "number"}],
            "edges": [{"from": [1, "exec"], "to": [2, "exec"]},
                      {"from": [2, "any"], "to": [6, "exec"]},
                      {"from": [4, "generated"], "to": [3, "a"]},
                      {"from": [5, "value"], "to": [3, "b"]},
                      {"from": [3, "value"], "to": [2, "cond"]},
                      {"from": [4, "generated"], "to": [6, "value"]}]}, plug)
        code = core._aoytrade_json("bytecode", self.folder / "Lamp_BP.uasset",
                                   "AOY_OnUse")
        script = code["functions"][0]["script"]
        # The totals are added at the top of the function, not after the If's
        # jump, so every read sees totals from this run.
        self.assertNotEqual(script[0]["Inst"], "JumpIfNot")
        first_jump = next(i for i, step in enumerate(script)
                          if step["Inst"] == "JumpIfNot")
        first_read = next(i for i, step in enumerate(script)
                          if "AOYNetGenerated" in json.dumps(step))
        self.assertLess(first_read, first_jump)

    def test_the_side_and_price_of_an_item_can_be_read_back(self):
        lamp = self.folder / "Lamp_IT.uasset"
        core._write_item_settings(lamp, {"side": "right"})
        core.apply_catalog_int_ops([{"file": str(lamp), "export": "*",
                                     "prop": "UnlockCost", "value": 750}])
        listing = self.folder / "list.json"

        def read():
            listing.write_text(json.dumps([str(lamp)]), encoding="utf-8")
            item = core._aoytrade_json("item-scan", self.folder, listing)[
                "items"][0]
            return item["variant_side"], item["unlock_cost"]
        self.assertEqual(read(), ("right", 750))
        core._write_item_settings(lamp, {"side": "left"})
        self.assertEqual(read(), ("left", 750))
        audit = core._aoytrade_json("audit-assets", self.folder)
        self.assertEqual((audit["failures"], audit["value_issues"]), ([], []))

    def test_a_box_the_game_cannot_read_is_not_exported(self):
        items = self.folder / "Astro/Content/Mods/AOY/M"
        items.mkdir(parents=True)
        for name in ("OldBody.uasset", "OldBody.uexp"):
            shutil.copy2(DATA / name, items / name.replace("Old", "Lamp"))
        with self.assertRaisesRegex(ValueError, "^Lamp: .*Rebuild All"):
            core._refuse_crashing_items(self.folder)


SNAILS = (core.get_extracted_game_path(None) / "Astro" / "Content"
          / "Items" / "Snails")


@unittest.skipIf(core._find_aoytrade() is None, "the helper isn't built")
@unittest.skipUnless((SNAILS / "ShellSnail_Atrox_IT.uasset").is_file(),
                     "needs the extracted game files")
class InheritedIconTests(unittest.TestCase):
    def test_an_item_without_its_own_icon_inherits_its_parents(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            snails = folder / "Astro" / "Content" / "Items" / "Snails"
            snails.mkdir(parents=True)
            for name in ("ShellSnail_BASE_IT", "ShellSnail_Atrox_IT"):
                for ext in (".uasset", ".uexp"):
                    shutil.copy2(SNAILS / f"{name}{ext}", snails / f"{name}{ext}")
            listing = folder / "list.json"
            listing.write_text(
                json.dumps([str(snails / "ShellSnail_Atrox_IT.uasset")]),
                encoding="utf-8")
            item = core._aoytrade_json(
                "item-scan", folder / "Astro" / "Content",
                listing)["items"][0]
        self.assertTrue(item["has_icon"])
        self.assertEqual(
            item["icon_path"],
            "/Game/UI/Textures/Icons/Items/ui_icon_item_shell/"
            "ui_icon_item_shell")


if __name__ == "__main__":
    unittest.main()
