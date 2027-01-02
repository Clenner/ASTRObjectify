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

    def test_an_item_without_a_size_gets_the_hidden_platform_base(self):
        lamp = self.folder / "Lamp_BP.uasset"
        core._add_item_body(
            lamp, "/Game/Mods/AOY/M", "Lamp",
            {"mesh_source": "C:/lamp.obj", "size": core.NO_SIZE,
             "mesh_bounds": [[0, 0, 0], [300, 300, 50]], "connectors": []})
        parts, links, _exports = core._read_parts(lamp)
        base = parts["BodySlot_GEN_VARIABLE"]
        self.assertIn("Platform_BodySlot",
                      links[str(base["ChildSlotClass"])])
        self.assertEqual((base["SlotVisible"], base["bVisible"]),
                         ("False", "False"))
        audit = core._aoytrade_json("audit-assets", self.folder)
        self.assertEqual((audit["failures"], audit["value_issues"]), ([], []))

    def test_a_drawn_slot_on_an_item_knows_its_list_of_refused_items(self):
        lamp = self.folder / "Lamp_BP.uasset"
        slot = {"id": "1", "slot_class": "/Game/Mods/AOY/M/AOYSlot_1"}
        core._add_item_body(
            lamp, "/Game/Mods/AOY/M", "Lamp",
            {"mesh_source": "C:/lamp.obj", "size": 1, "slot_types": [slot],
             "mesh_bounds": [[0, 0, 0], [30, 30, 5]],
             "connectors": [[0, 0, 1, 0, 0, 0, "1", "1"],
                            [0, 0, 1, 0, 0, 0, "2"]]})
        parts, links, _exports = core._read_parts(lamp)
        lists = [part for part in parts.values()
                 if "SlottableItemsFiltrationList" in part]
        self.assertEqual(len(lists), 1)     # Not on the plug or the base.
        self.assertIn("AOYSlot_1_OffList",
                      links[str(lists[0]["SlottableItemsFiltrationList"])])
        self.assertIn("Blacklist",
                      lists[0]["SlottableItemsFiltrationListBehavior"])
        audit = core._aoytrade_json("audit-assets", self.folder)
        self.assertEqual((audit["failures"], audit["value_issues"]), ([], []))

    def test_an_item_list_holds_just_the_items_it_was_given(self):
        game = core.get_extracted_game_path()
        made = Path(game) / ("Astro/Content/Components_Large/"
                             "SmelterOutputItemList.uasset")
        if not made.is_file():
            self.skipTest("the game's files aren't here")
        for suffix in (".uasset", ".uexp"):
            shutil.copy2(made.with_suffix(suffix), self.folder)
        mine = self.folder / made.name
        data = self.folder / "refs.json"
        for refs in (["/Game/M/Rock_IT", "/Game/M/Lamp_IT"],
                     ["/Game/M/Rock_IT"], []):
            data.write_text(json.dumps(refs))
            core._aoytrade_json("item-list-set", mine, data)
            parts, links, _exports = core._read_parts(mine)
            held = next(v for k, v in parts.items()
                        if k.startswith("Default__")).get("ItemTypes") or []
            self.assertEqual([links[str(n)].rsplit("/", 1)[0] for n in held],
                             refs)
            audit = core._aoytrade_json("audit-assets", self.folder)
            self.assertEqual((audit["failures"], audit["value_issues"]),
                             ([], []))

    def test_a_lock_node_switches_whether_the_item_can_be_moved(self):
        names = self.finish({
            "nodes": [{"id": 1, "kind": "event", "event": "use"},
                      {"id": 2, "kind": "lock"}],
            "edges": [{"from": [1, "exec"], "to": [2, "exec"]}]})
        self.assertIn(b"IsMovable", names)
        audit = core._aoytrade_json("audit-assets", self.folder)
        self.assertEqual((audit["failures"], audit["value_issues"]), ([], []))

    def test_an_own_items_recipe_changes_in_its_file_and_in_the_plan(self):
        lamp = self.folder / "Lamp_IT.uasset"
        plan = {"items": [{"id": "Lamp", "asset_rel": "Lamp_IT.uasset"}]}
        with mock.patch.object(core, "_resolve_workspace"), \
                mock.patch.object(core, "read_item_plan", return_value=plan), \
                mock.patch.object(core, "write_item_plan") as write, \
                mock.patch.object(core, "mod_game_asset", return_value=lamp):
            core.set_custom_item_recipe("mod", "Lamp_IT.uasset", [{
                "item_path": "/Game/Items/ItemTypes/Minables/Resin/Resin",
                "count": 3}])
        saved = write.call_args.args[1]["items"][0]["recipe"]
        self.assertEqual([(part["item_path"], float(part["count"]))
                          for part in saved],
                         [("/Game/Items/ItemTypes/Minables/Resin", 3.0)])

    def test_saving_everything_saves_what_a_file_uses_first(self):
        # Inside the files the lamp is called AOY_LookTest.
        folder = self.folder / "Content/Mods/AOY/AOYLookTest"
        folder.mkdir(parents=True)
        for name, used_as in (("Lamp_IT", "AAA_UsesTheOther"),
                              ("Lamp_BP", "AOY_LookTest_BP")):
            for suffix in (".uasset", ".uexp"):
                shutil.copy2(DATA / (name + suffix),
                             folder / (used_as + suffix))
        broken = folder / "Broken.uasset"
        broken.write_bytes(b"not an asset")
        result = core._aoytrade_json("resave-assets", self.folder / "Content")
        self.assertEqual([Path(file).stem for file in result["saved"]],
                         ["AOY_LookTest_BP", "AAA_UsesTheOther"])
        self.assertEqual([Path(f["file"]).name for f in result["failed"]],
                         ["Broken.uasset"])
        self.assertEqual(broken.read_bytes(), b"not an asset")
        for name in ("AOY_LookTest_BP", "AAA_UsesTheOther"):
            self.assertTrue(core._aoytrade_json(
                "verify", folder / f"{name}.uasset")["binary_equal"])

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

    def test_only_plugs_that_nothing_links_are_cut_off(self):
        plugs = [[0, 0, n, 0, 0, 0, str(n)] for n in range(1, 5)]
        names = self.finish({"nodes": [
            {"id": 1, "kind": "board", "ios": ["1", "3"]}], "edges": []}, plugs)
        self.assertIn(b"InterruptPowerConnectionComponent", names)
        lamp = self.folder / "Lamp_BP.uasset"
        parts, _links, _exports = core._read_parts(lamp)
        cut = next(part for name, part in parts.items()
                   if name.startswith("PowerCut"))
        self.assertEqual(cut["bConnectionInterrupted"], "True")
        script = json.dumps(next(
            made for made in core._aoytrade_json("bytecode", lamp)["functions"]
            if made["name"] == "UserConstructionScript"))
        for plug, is_cut in (("IO1", False), ("IO2", True),
                             ("IO3", False), ("IO4", True)):
            self.assertEqual(f'"{plug}"' in script, is_cut, plug)
        self.assertIn('"PowerSlots"', script)

    def test_nothing_is_cut_off_when_everything_is_linked(self):
        names = self.finish({"nodes": [
            {"id": 1, "kind": "board", "ios": ["1", "2"]}], "edges": []},
            [[0, 0, n, 0, 0, 0, str(n)] for n in (1, 2)])
        self.assertNotIn(b"InterruptPowerConnectionComponent", names)

    def test_a_file_can_be_pointed_at_another_slot_of_the_game(self):
        lamp = self.folder / "Lamp_BP.uasset"
        core._add_item_body(
            lamp, "/Game/Mods/AOY/M", "Lamp",
            {"mesh_source": "C:/lamp.obj", "size": 2, "connectors": [],
             "mesh_bounds": [[0, 0, 0], [1, 1, 1]]})
        core._aoytrade_json("rename-refs", lamp, "Chassis_BodySlot",
                            "XLChassis_BodySlot")
        parts, links, _exports = core._read_parts(lamp)
        self.assertEqual(
            links[str(parts["BodySlot_GEN_VARIABLE"]["ChildSlotClass"])],
            "/Game/Slots/ChassisSlots/XLChassis_BodySlot/XLChassis_BodySlot")
        # It can be in another folder too.
        core._aoytrade_json("rename-refs", lamp, "XLChassis_BodySlot",
                            "PowerSlot_Body", "/Game/Slots/")
        parts, links, _exports = core._read_parts(lamp)
        self.assertEqual(
            links[str(parts["BodySlot_GEN_VARIABLE"]["ChildSlotClass"])],
            "/Game/Slots/PowerSlot_Body/PowerSlot_Body")
        audit = core._aoytrade_json("audit-assets", self.folder)
        self.assertEqual((audit["failures"], audit["value_issues"]), ([], []))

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
@unittest.skipIf(core._find_aoytrade() is None, "the helper isn't built")
class SlotTreeTests(unittest.TestCase):
    """Builds a custom slot type's fit spots into a cooked game slot."""

    def setUp(self):
        source = (core.get_extracted_game_path(None)
                  / "Astro/Content/Slots/Any_Slot.uasset")
        if not source.is_file():
            self.skipTest("the game's slot blueprints aren't extracted here")
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        for suffix in (".uasset", ".uexp"):
            shutil.copy2(source.with_suffix(suffix),
                         self.folder / ("Any_Slot" + suffix))

    def build(self, fits, slotlets):
        entry = core._clean_slot_shape({"slotlets": slotlets, "fits": fits})
        entry["id"] = "twin"
        with mock.patch.object(core, "fill_mesh_materials"):
            core._add_slot_visual(self.folder,
                                  self.folder / "Any_Slot.uasset",
                                  "/Game/Mods/AOY/Mod", "AOYSlot_test",
                                  self.folder, entry=entry)
        audit = core._aoytrade_json("audit-assets", self.folder)
        self.assertEqual((audit["failures"], audit["value_issues"]), ([], []))
        return self.folder / "Any_Slot.uasset"

    def test_fit_spots_build_into_the_slots_own_tree(self):
        points = [[1, 1], [7, 1], [1, 7], [7, 7]]
        bp = self.build({
            "t1": [[p] for p in points],
            "t2": [[[1, 1], [7, 1]], [[1, 7], [7, 7]]],
            "t3": [points]}, points)
        ucs = core._aoytrade_json("bytecode", bp,
                                  "UserConstructionScript")["functions"][0]
        script = ucs["script"]
        self.assertEqual(script[-1]["Inst"], "EndOfScript")
        self.assertEqual(script[-2]["Inst"], "Return")
        self.assertEqual(script[-3]["Inst"], "LetObj")
        self.assertEqual(script[-3]["Variable"]["Variable Name"], "SubSlot")
        calls = [step for step in script
                 if "MakeSubslot" in json.dumps(step)]
        self.assertEqual(len(calls), 7)
        self.assertEqual([step["Inst"] for step in script[:3]],
                         ["SetArray", "SetArray", "LetObj"])
        debug = core._aoytrade_json("func-debug", bp,
                                    "UserConstructionScript")
        self.assertEqual(
            debug["flags"],
            "FUNC_Event, FUNC_Public, FUNC_HasDefaults, "
            "FUNC_BlueprintCallable, FUNC_BlueprintEvent")
        # The slot's own tier is one above the biggest spots it fits.
        rows = core._aoytrade_json("dump", bp)["rows"]
        cdo = {row["prop"]["name"]: row["prop"].get("value")
               for row in rows
               if str(row.get("table", "")).startswith("Default__")}
        self.assertEqual((cdo["SlotTier"], cdo["SlotTierCount"]), ("4", "1"))
        spots = {row["table"] for row in rows
                 if row["prop"]["name"] == "RelativeLocation"
                 and row["table"].startswith("Subslot")}
        self.assertEqual(len(spots), 7)

    def spots(self, bp):
        """The places items go, read the way the game does it.

        The game walks through the parts inside each other and only counts
        the ones whose name starts with "subslot". A spot's size is one
        smaller than the size of the spot it is in.
        """
        parts, _links, exports = core._read_parts(bp.resolve())
        names = [export["name"] for export in exports]
        tier = int(next(part for name, part in parts.items() if name
                        .startswith("Default__")).get("SlotTier", 1))
        found = []

        def walk(nodes, size, at):
            for number in nodes:
                node = parts[names[int(number) - 1]]
                name = node["InternalVariableName"]
                if not name.lower().startswith("subslot"):
                    continue
                place = parts[name + "_GEN_VARIABLE"]["RelativeLocation"]
                here = tuple(a + float(b)
                             for a, b in zip(at, place.split(",")))
                found.append((size, here))
                if size > 1:
                    walk(node.get("ChildNodes") or [], size - 1, here)

        tree = next(part for name, part in parts.items()
                    if name.startswith("SimpleConstructionScript"))
        walk(tree["RootNodes"], tier - 1, (0, 0, 0))
        for number in tree["RootNodes"]:
            node = parts[names[int(number) - 1]]
            self.assertEqual((node["ParentComponentOrVariableName"],
                              node["bIsParentComponentNative"]),
                             ("Root", "True"))
        return sorted(found)

    def test_the_game_finds_every_spot_at_the_right_size(self):
        points = [[1, 1], [7, 1], [1, 7], [7, 7]]
        bp = self.build({"t1": [[point] for point in points]}, points)
        small = [place for size, place in self.spots(bp) if size == 1]
        self.assertEqual(small, [(x, y, 3.0) for x in (-25.5, 25.5)
                                 for y in (-25.5, 25.5)])

    def test_bigger_spots_are_found_around_the_small_ones(self):
        points = [[1, 1], [7, 1], [1, 7], [7, 7]]
        bp = self.build({"t1": [[p] for p in points],
                         "t2": [[[1, 1], [7, 1]], [[1, 7], [7, 7]]],
                         "t3": [points]}, points)
        spots = self.spots(bp)
        self.assertEqual([place for size, place in spots if size == 2],
                         [(0.0, -25.5, 3.0), (0.0, 25.5, 3.0)])
        self.assertEqual([place for size, place in spots if size == 3],
                         [(0.0, 0.0, 3.0)])
        self.assertEqual(len([1 for size, _place in spots if size == 1]), 4)

    def test_the_games_own_slot_reads_the_same_way(self):
        game = core.get_extracted_game_path()
        slot = Path(game) / ("Astro/Content/Slots/ChassisSlots/"
                             "LargeChassisSlot.uasset")
        if not slot.is_file():
            self.skipTest("the game's files aren't here")
        sizes = [size for size, _place in self.spots(slot)]
        self.assertEqual(sizes, [1, 1, 1, 1, 2, 2])

    def test_the_cursor_can_hit_a_drawn_slot(self):
        bp = self.build({"t1": [[[1, 1]], [[7, 1]]]}, [[1, 1], [7, 1]])
        parts, links, _exports = core._read_parts(bp)
        node = next(part for part in parts.values()
                    if part.get("InternalVariableName") == "Collision")
        self.assertEqual(links[str(node["ComponentClass"])],
                         "/Script/Engine/BoxComponent")
        size = [float(v) * 32 for v in
                parts["Collision_GEN_VARIABLE"]["RelativeScale3D"].split(",")]
        self.assertEqual(size, [34.0, 8.5, 30.0])

    def test_only_the_chosen_item_sizes_can_fit(self):
        points = [[1, 1], [7, 1]]
        bp = self.build({"t2": [[[1, 1], [7, 1]]]}, points)
        accepts = core._aoytrade_json("bytecode", bp,
                                      "AcceptsItem")["functions"][0]
        script = accepts["script"]
        self.assertEqual([step["Inst"] for step in script],
                         ["LetBool", "Return", "EndOfScript"])
        text = json.dumps(script)
        self.assertIn("ToolMoveTier", text)
        self.assertIn("EqualEqual_IntInt", text)
        # Items with this slot unticked carry a mark the slot looks for.
        self.assertIn("ActorHasTag", text)
        self.assertIn("Not_PreBool", text)
        self.assertIn(core.slot_block_tag("twin"), text)
        # Items without a size are let in, but not the game's own ones.
        self.assertIn("IsUnslottable", text)
        # Their size is the whole slot's, so the mark also skips the sizes.
        self.assertEqual(text.count(core.OWN_SLOTS_TAG), 2)
        defaults = {row["prop"]["name"]: str(row["prop"].get("value"))
                    for row in core._aoytrade_json("dump", bp)["rows"]
                    if str(row.get("table", "")).startswith("Default__")}
        self.assertEqual(defaults.get("CanAcceptUnslottableItems"), "True")
        debug = core._aoytrade_json("func-debug", bp, "AcceptsItem")
        self.assertEqual(
            debug["flags"],
            "FUNC_Event, FUNC_Public, FUNC_HasOutParms, "
            "FUNC_BlueprintCallable, FUNC_BlueprintEvent")
        self.assertEqual([p["name"] for p in debug["props"][:2]],
                         ["Item", "ReturnValue"])
        self.assertEqual([p["flagValue"] for p in debug["props"][:2]],
                         [148, 1408])

    def test_the_games_own_slots_keep_their_places_and_their_own_rules(self):
        game = core.get_extracted_game_path(None) / "Astro/Content/Slots"
        workspace = core.create_mod_workspace("Mod", self.folder)
        for slot in core.list_game_slots(workspace, self.folder):
            tiers = core.GAME_SLOTS[slot["id"]]
            fits = {**slot["fits"], "t1": slot["fits"]["t1"][1:],
                    f"t{tiers['tier']}": []}
            with mock.patch.object(core, "get_extracted_game_path",
                                   return_value=game.parents[2]):
                core.save_game_slot(workspace, slot["id"], fits, self.folder)
            for rel in tiers["files"]:
                bp = core.mod_game_asset(workspace, rel, self.folder)
                original = game.parents[2] / rel
                self.assertTrue(core._aoytrade_json("verify", bp)
                                ["binary_equal"])

                def places(file):
                    return sorted((row["table"], json.dumps(row["prop"]))
                                  for row in core._aoytrade_json(
                                      "dump", file)["rows"]
                                  if row["table"].startswith("Subslot"))
                self.assertEqual(places(bp), places(original))

                def script(file, name):
                    return json.dumps(core._aoytrade_json(
                        "bytecode", file, name)["functions"][0]["script"])
                old = script(original, "UserConstructionScript")
                new = script(bp, "UserConstructionScript")
                self.assertEqual(new.count("MakeSubslot"),
                                 old.count('"Function": "MakeSubslot"')
                                 or old.count("MakeSubslot"))
                self.assertEqual(old.count('"Variable Name": "Subslot '),
                                 new.count('"Variable Name": "Subslot ') + 1)
                accepts = script(bp, "AcceptsItem")
                # The game's own answer still counts.
                self.assertIn("FinalFunction", accepts)
                self.assertIn("NotEqual_IntInt", accepts)
                self.assertNotIn("EqualEqual_IntInt", accepts.replace(
                    "NotEqual_IntInt", ""))

    def test_none_chosen_for_every_size_fits_nothing(self):
        bp = self.build({"t1": [], "t2": [], "t3": [], "t4": []},
                        [[1, 1], [7, 1]])
        accepts = core._aoytrade_json("bytecode", bp,
                                      "AcceptsItem")["functions"][0]
        script = accepts["script"]
        self.assertEqual(script[0]["Expression"]["Inst"], "False")
        ucs = core._aoytrade_json("bytecode", bp,
                                  "UserConstructionScript")["functions"][0]
        # An empty slot tree is built from two empty arrays, nothing else.
        calls = [step for step in ucs["script"]
                 if "MakeSubslot" in json.dumps(step)]
        self.assertEqual(len(calls), 1)
        spot_parts = [row for row in core._aoytrade_json("dump", bp)["rows"]
                      if row["prop"]["name"] == "RelativeLocation"
                      and row["table"].startswith("Subslot")]
        self.assertEqual(spot_parts, [])

    def test_extra_large_spots_get_their_own_middle(self):
        points = [[1, 1], [3, 1], [5, 1], [7, 1],
                  [1, 7], [3, 7], [5, 7], [7, 7]]
        bp = self.build({"t4": [points],
                         "t3": [[p for p in points if p[0] < 4],
                                [p for p in points if p[0] > 4]]}, points)
        ucs = core._aoytrade_json("bytecode", bp,
                                  "UserConstructionScript")["functions"][0]
        calls = [step for step in ucs["script"]
                 if "MakeSubslot" in json.dumps(step)]
        self.assertEqual(len(calls), 15)
        rows = core._aoytrade_json("dump", bp)["rows"]
        cdo = {row["prop"]["name"]: row["prop"].get("value")
               for row in rows
               if str(row.get("table", "")).startswith("Default__")}
        self.assertEqual(cdo["SlotTier"], "5")
        spots = [row for row in rows
                 if row["prop"]["name"] == "RelativeLocation"
                 and row["table"].startswith("Subslot")]
        self.assertEqual(len(spots), 15)
        # One of the spots sits in the middle of the eight Extra Large
        # slotlets: grid middle row y=4 is game y=0.
        locations = []
        for row in spots:
            value = row["prop"]["fields"][0]["value"]
            locations.append([float(n) for n in value.split(",")])
        self.assertIn([0.0, 0.0, 3.0], locations)

    def test_two_extra_large_shapes_build_an_xxl_slot_tree(self):
        xl = next(shape for shape in core.slot_shapes()
                  if shape["id"] == "t4")
        one = core.merge_slot_shape({}, xl, at=[0, 0])
        two = core.merge_slot_shape(one, xl, at=[80, 0])
        bp = self.build(two["fits"], two["slotlets"])
        ucs = core._aoytrade_json(
            "bytecode", bp, "UserConstructionScript")["functions"][0]
        calls = [step for step in ucs["script"]
                 if "MakeSubslot" in json.dumps(step)]
        self.assertEqual(len(calls), 15)
        rows = core._aoytrade_json("dump", bp)["rows"]
        cdo = {row["prop"]["name"]: row["prop"].get("value")
               for row in rows
               if str(row.get("table", "")).startswith("Default__")}
        self.assertEqual(cdo["SlotTier"], "5")
        spots = [row for row in rows
                 if row["prop"]["name"] == "RelativeLocation"
                 and row["table"].startswith("Subslot")]
        self.assertEqual(len(spots), 30)


@unittest.skipUnless((core.get_extracted_game_path(None) / "Astro/Content/Slots"
                      / "Pads").is_dir(), "needs the extracted game")
class ModelSlotTests(unittest.TestCase):
    PADS = "/Game/Slots/Pads/"
    ACTORS = {
        "Large Gas Canister":
            "/Game/Items/Canisters/LargeGasCanister_BP/LargeGasCanister_BP",
        "Medium Storage":
            "/Game/Components_Medium/Storage_Medium/Storage_Medium",
        "Trailer":
            "/Game/Vehicles/RoverT2B/RoverT2B",
        "Composter":
            "/Game/Update_2026/Composter/BP_Composter/BP_Composter",
        "Tall Storage":
            "/Game/Components_Medium/Storage_Tall_T2_T1x3_BP/Storage_Tall_T2_T1x3_BP",
        "Medium Print Filter":
            "/Game/Components_Medium/PrinterCatagoryFilter_Plinth_T2/PrinterCatagoryFilter_Plinth_T2",
    }

    def model(self, name):
        return core.game_item_model(f"{name}/{name.rsplit('/', 1)[-1]}")

    def test_large_platform_a_brings_its_slot_and_plugs(self):
        found = self.model(self.PADS + "Platform_Standard_T3x1_P4")
        # The upright model from the world, not the leaning catalog one.
        self.assertEqual(found["mesh"], "/Game/Models/BasePlatforms/"
                         "platform_standard_t3x1_p4/platform_standard_t3x1_p4")
        self.assertEqual(found["size"], core.NO_SIZE)
        slot, *plugs = found["connectors"]
        self.assertEqual(slot[6:], ["1", "t3"])
        for have, want in zip(slot[:3], (0, 0, 160.218)):
            self.assertAlmostEqual(have, want, places=2)
        self.assertEqual([p[6:] for p in plugs],
                         [[str(n), "cable_plug"] for n in range(2, 6)])
        for plug in plugs:          # Each one faces away from the middle.
            out = core.rotation_matrix(*plug[3:6])[:, 2]
            x, y = plug[:2]
            self.assertGreater((out[0] * x + out[1] * y)
                               / (x * x + y * y) ** .5, .99)

    def test_every_platform_brings_all_of_its_slots(self):
        for name, wanted in (("Platform_Standard_T4x1_T3x2_P4",
                              {"t4": 1, "t3": 2, "cable_plug": 4}),
                             ("Breadboard_T3",
                              {"t3": 1, "t2": 2, "cable_plug": 4}),
                             ("Platform_Standard_T2x10_P4",
                              {"t2": 10, "cable_plug": 4}),
                             ("Platform_Standard_T1x64",
                              {"t1": 64, "cable_plug": 4})):
            kinds = [c[7] for c in self.model(self.PADS + name)["connectors"]]
            self.assertEqual({k: kinds.count(k) for k in kinds}, wanted, name)

    def test_models_made_of_several_pieces_bring_nothing(self):
        for name in ("Medium Storage", "Trailer", "Composter"):
            self.assertIsNone(core.game_item_model(self.ACTORS[name]), name)

    def test_a_model_squashed_by_its_size_keeps_its_own(self):
        found = core.game_item_model(self.ACTORS["Tall Storage"])
        self.assertTrue(found["powered"])
        self.assertEqual(found["size"], core.NO_SIZE)
        found = core.game_item_model(self.ACTORS["Medium Print Filter"])
        self.assertEqual(found["size"], 2)

    def test_things_without_one_solid_model_bring_nothing(self):
        for name in ("/Game/Slots/Pads/Nothing_Here",
                     "/Game/Components_Small/Beacon"):
            self.assertIsNone(self.model(name))

    def test_game_models_are_not_mirrored(self):
        # The game's own canister leans to one side.
        found = core.game_item_model(self.ACTORS["Large Gas Canister"])
        middle, _half = core._mesh_bounds(core._game_model_file(found["mesh"]))
        corners = core.load_mesh_triangles(found["mesh"]).reshape(-1, 3)
        self.assertGreater(abs(middle[1]), 30)
        self.assertLess(abs((corners.min(0) + corners.max(0)) / 2
                            - middle).max(), .5)

    def test_slots_look_like_the_ones_in_the_game(self):
        wide = []
        for kind in ("t1", "t2", "t3", "t4"):
            corners = core.slot_triangles(kind).reshape(-1, 3)
            low, high = corners.min(0), corners.max(0)
            self.assertLess(abs(low + high)[:2].max(), 6, kind)
            wide.append(max((high - low)[:2]))
        self.assertEqual(wide, sorted(wide))
        plug = core.slot_triangles("cable_plug")
        self.assertGreater(len(plug), 0)
        own = {"id": "9", "strokes": [[[0, 0], [18, 0]]],
               "slotlets": [[0, 0], [18, 0]]}
        drawn = core.slot_triangles("9", [own]).reshape(-1, 3)
        self.assertGreater((drawn.max(0) - drawn.min(0))[0], 18 * 8)


@unittest.skipIf(core._find_aoytrade() is None, "the helper isn't built")
class PlanetAtmosphereTests(unittest.TestCase):
    """Reads and writes the gases in a cooked planet blueprint."""
    GASES = ("Hydrogen", "Argon", "Methane", "Nitrogen", "Sulfur", "Helium")

    def setUp(self):
        self.game = core.get_extracted_game_path(None) / "Astro" / "Content"
        source = (self.game / "Planets/PlanetAssets/T2_Planet_Terran.uasset")
        if not source.is_file():
            self.skipTest("the game's planet files aren't extracted here")
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        for suffix in (".uasset", ".uexp"):
            shutil.copy2(source.with_suffix(suffix),
                         self.folder / ("T2_Planet_Terran" + suffix))
        self.planet = self.folder / "T2_Planet_Terran.uasset"

    def test_a_planets_gases_and_rates_are_read_from_its_file(self):
        data = core._aoytrade_json("atmosphere-get", self.planet)
        resources = data["resources"]
        self.assertEqual(
            [item["item_path"].rsplit("/", 1)[-1] for item in resources],
            list(self.GASES))
        self.assertEqual(
            [round(item["density"] * 100) for item in resources],
            [75, 0, 0, 100, 0, 0])
        self.assertEqual(resources[0]["item_path"],
                         "/Game/Items/ItemTypes/Gases/Hydrogen/Hydrogen")

    def test_new_rates_keep_all_six_gases_and_the_file_stays_clean(self):
        before = self.planet.with_suffix(".uexp").read_bytes()
        imports_before = core._aoytrade_json(
            "imports", self.planet)["imports"]
        paths = [f"/Game/Items/ItemTypes/Gases/{name}/{name}"
                 for name in self.GASES]
        rows = [{"path": path, "density": density}
                for path, density in zip(paths, [1.25, 0, 0.5, 0, 0, 0.25])]
        payload = self.folder / "rows.json"
        payload.write_text(json.dumps(rows), encoding="utf-8")
        result = core._aoytrade_json("atmosphere-set", self.planet, payload)
        self.assertEqual(result["count"], 6)
        data = core._aoytrade_json("atmosphere-get", self.planet)
        self.assertEqual([item["item_path"] for item in data["resources"]],
                         paths)
        self.assertEqual([item["density"] for item in data["resources"]],
                         [1.25, 0, 0.5, 0, 0, 0.25])
        imports_after = core._aoytrade_json(
            "imports", self.planet)["imports"]
        self.assertEqual(len(imports_after), len(imports_before))
        audit = core._aoytrade_json("audit-assets", self.folder)
        self.assertEqual((audit["failures"], audit["value_issues"]), ([], []))
        # Cooked property values live in the .uexp half.
        self.assertNotEqual(self.planet.with_suffix(".uexp").read_bytes(),
                            before)

    def test_a_workspace_edit_reads_back_and_passes_validation(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name).resolve()
        game = root / "local" / "Astro-WindowsNoEditor" / "Astro" / "Content"
        rel = core.CONDENSER_PLANET_ASSETS["Sylva"]
        copied = game / "Planets" / "PlanetAssets" / "T2_Planet_Terran.uasset"
        copied.parent.mkdir(parents=True)
        for suffix in (".uasset", ".uexp"):
            shutil.copy2(self.planet.with_suffix(suffix),
                         copied.with_suffix(suffix))
        workspace = core.create_mod_workspace("Mod", root)
        planets = core.list_condenser_planets(workspace, root)
        self.assertEqual([planet["name"] for planet in planets], ["Sylva"])
        core.set_condenser_planet(
            workspace, "Sylva", {"Hydrogen": 150, "Argon": 25,
                                 "Nitrogen": 0}, root)
        core.mark_workspace_editor(workspace, "condenser", [rel], root)
        edited = core.list_condenser_planets(workspace, root)[0]
        self.assertEqual(
            {gas["name"]: gas["ppu"] for gas in edited["gases"]},
            {"Hydrogen": 150, "Argon": 25, "Methane": 0, "Nitrogen": 0,
             "Sulfur": 0, "Helium": 0})
        report = core.validate_mod(workspace, fix=False, root=root)
        problems = [issue for issue in report["issues"]
                    if str(issue.get("level")) == "error"]
        self.assertEqual(problems, [])


@unittest.skipIf(core._find_aoytrade() is None, "the helper isn't built")
class SpaceGasTests(unittest.TestCase):
    """Gas on places that aren't planets, run on the game's own condenser."""
    GAME = Path(core.__file__).parent / "local" / "Astro-WindowsNoEditor"
    PLACE_IDS = {"Unidentified Satellite": 2, "Sun Room": 3,
                 "Orbital Platform": 4}

    def setUp(self):
        if not (self.GAME / core.CONDENSER_ASSET).is_file():
            self.skipTest("the game's files aren't extracted")
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        game = self.root / "local" / "Astro-WindowsNoEditor"
        for rel in (core.CONDENSER_ASSET, core.CONDENSER_SCREEN_ASSET):
            (game / rel).parent.mkdir(parents=True, exist_ok=True)
            for suffix in (".uasset", ".uexp"):
                shutil.copy2((self.GAME / rel).with_suffix(suffix),
                             (game / rel).with_suffix(suffix))
        self.workspace = core.create_mod_workspace("Mod", self.root)

    def staged(self, rel):
        return core.mod_game_asset(self.workspace, rel, self.root)

    def script(self, rel, name):
        found = core._aoytrade_json("bytecode", self.staged(rel), name)
        return next(f["script"] for f in found["functions"]
                    if f["name"] == name)

    def amounts(self):
        return {place["name"]: {gas["name"]: gas["ppu"]
                                for gas in place["gases"]}
                for place in core.list_condenser_planets(
                    self.workspace, self.root)}

    def give(self, place, **gases):
        core.set_condenser_planet(self.workspace, place, gases, self.root)

    def test_places_start_with_no_gas_and_keep_what_they_are_given(self):
        none = dict.fromkeys(("Hydrogen", "Argon", "Methane", "Nitrogen",
                              "Sulfur", "Helium"), 0)
        self.assertEqual(self.amounts(), {
            "Orbital Platform": none, "Sun Room": none,
            "Unidentified Satellite": none})
        self.give("Orbital Platform", Hydrogen=75, Helium=25)
        self.give("Sun Room", Argon=100)
        self.give("Orbital Platform", Helium=0)
        self.assertEqual(self.amounts(), {
            "Orbital Platform": {**none, "Hydrogen": 75},
            "Sun Room": {**none, "Argon": 100},
            "Unidentified Satellite": none})
        audit = core._aoytrade_json(
            "audit-assets", self.staged(core.CONDENSER_ASSET).parent)
        self.assertEqual((audit["failures"], audit["value_issues"]), ([], []))
        report = core.validate_mod(self.workspace, fix=False, root=self.root)
        self.assertEqual([issue for issue in report["issues"]
                          if issue.get("level") == "error"], [])

    def test_the_condenser_makes_the_chosen_gas_on_each_place(self):
        self.give("Orbital Platform", Hydrogen=100, Helium=50)
        self.give("Sun Room", Argon=100)
        game = CondenserSim(self)
        game.place = self.PLACE_IDS["Orbital Platform"]
        game.step()
        self.assertFalse(game.ticking)
        self.assertEqual(game.screen(), ("Hydrogen", 1.0, 0, 2, 2))
        self.assertFalse(game.power_on)
        game.press("OnActivatedThroughControlPanel")
        game.step()
        self.assertEqual(game.state(), 3)
        self.assertTrue(game.power_on)
        # 100 PPU at the game's own speed: one canister fill in 10 seconds.
        game.step(97)
        self.assertEqual(game.made, [])
        game.step(5)
        self.assertEqual(game.made, [("Hydrogen", 138600)])
        game.press("OnCycleRight")
        game.step()
        self.assertEqual(game.screen()[:4], ("Helium", 0.5, 1, 2))
        game.press("OnCycleRight")
        game.step()
        self.assertEqual(game.screen()[0], "Hydrogen")
        game.press("OnCycleLeft")
        game.step()
        self.assertEqual(game.screen()[0], "Helium")
        game.place = self.PLACE_IDS["Sun Room"]
        game.step()
        self.assertEqual(game.screen()[:4], ("Argon", 1.0, 0, 1))

    def test_it_waits_for_power_and_stops_at_a_full_canister(self):
        self.give("Unidentified Satellite", Sulfur=100)
        game = CondenserSim(self)
        game.place = self.PLACE_IDS["Unidentified Satellite"]
        game.step()
        game.press("OnActivatedThroughControlPanel")
        game.available = 0.0
        game.step(300)
        self.assertEqual((game.state(), game.made), (4, []))
        game.available = 5.0
        game.has_canister, game.capacity = True, 2
        game.step(400)
        self.assertEqual(len(game.made), 2)
        self.assertEqual(game.state(), 1)
        self.assertFalse(game.power_on)
        game.press("OnActivatedThroughControlPanel")
        game.step(5)
        self.assertEqual(game.state(), 1)

    def test_planets_and_no_gas_places_keep_the_games_own_condenser(self):
        self.give("Orbital Platform", Hydrogen=100)
        game = CondenserSim(self)
        game.planet = "Sylva"
        game.place = 1
        game.step(3)
        self.assertTrue(game.ticking)
        game.press("OnCycleRight")
        self.assertEqual(game.original, ["OnCycleRight"])
        game.planet, game.place = None, self.PLACE_IDS["Sun Room"]
        game.step(3)
        self.assertTrue(game.ticking)
        game.place = self.PLACE_IDS["Orbital Platform"]
        game.step()
        self.assertFalse(game.ticking)
        game.planet, game.place = "Sylva", 1
        game.step()
        self.assertTrue(game.ticking)
        # A condenser the game itself put to sleep is left asleep.
        game.ticking = False
        game.step()
        self.assertFalse(game.ticking)

    def test_players_who_joined_do_not_run_it(self):
        self.give("Orbital Platform", Hydrogen=100)
        game = CondenserSim(self)
        game.place, game.authority = self.PLACE_IDS["Orbital Platform"], False
        game.step(3)
        self.assertTrue(game.ticking)

    def test_it_starts_with_the_condenser_and_the_screen_shows_the_gas(self):
        self.give("Orbital Platform", Hydrogen=100)
        start = self.script(core.CONDENSER_ASSET, "ReceiveBeginPlay")
        text = json.dumps(start)
        self.assertEqual(text.count("K2_SetTimer"), 1)
        self.assertIn("AOYSpaceGas", text)
        self.assertIn("2764", text)
        screen = self.script(core.CONDENSER_SCREEN_ASSET, "UpdateInfo")
        at = {s["StatementIndex"]: i for i, s in enumerate(screen)}
        first = next(s for s in screen if s["Inst"] == "JumpIfNot")
        extra = screen[at[first["Offset"]]:]
        self.assertEqual([s["Inst"] for s in extra[:4]],
                         ["JumpIfNot", "Context", "CallMath", "Jump"])
        self.assertIn("IsValidClass", json.dumps(extra[0]))
        self.assertIn("299", json.dumps(extra[0]["Offset"]))
        self.assertIn("IsValidClass",
                      json.dumps(screen[at[extra[3]["Offset"]]]))
        # Saving again changes the amounts only.
        self.give("Orbital Platform", Hydrogen=50)
        self.assertEqual(
            self.script(core.CONDENSER_ASSET, "ReceiveBeginPlay"), start)
        self.assertEqual(
            self.script(core.CONDENSER_SCREEN_ASSET, "UpdateInfo"), screen)


class CondenserSim:
    """Runs AOY's condenser steps the way the game would."""

    def __init__(self, case):
        self.case = case
        found = core._aoytrade_json(
            "bytecode", case.staged(core.CONDENSER_ASSET))
        self.scripts = {f["name"]: f["script"] for f in found["functions"]}
        defaults = core._aoytrade_json(
            "space-gas-get", case.staged(core.CONDENSER_ASSET))["values"]
        self.v = {"BaseProductionRate": 0.1, "bLoopProduction": False,
                  "CurrentHarvestedAtmosphereAmount": 0.0,
                  "ReplicationData": {"CurrentAtmosphericResource": {}},
                  **defaults}
        self.planet, self.place = None, 0
        self.ticking = self.authority = True
        self.power_on = self.has_canister = False
        self.available, self.capacity = 5.0, 10 ** 6
        self.made, self.original = [], []

    def step(self, times=1):
        for _ in range(times):
            self.run("AOYSpaceGas")

    def press(self, name):
        self.pressed = name
        self.run(name)

    def state(self):
        return self.v["ReplicationData"]["CondenserState"]

    def screen(self):
        data = self.v["ReplicationData"]
        gas = data["CurrentAtmosphericResource"]
        return (gas["ResourceItemType"], gas["Density"],
                data["SelectedOuputResourceIndex"],
                data["NumPossibleProductionOutputs"], data["CondenserState"])

    def run(self, name):
        script = self.scripts[name]
        at = {s["StatementIndex"]: i for i, s in enumerate(script)}
        i = 0
        while True:
            s = script[i]
            i += 1
            if s["Inst"] == "Return":
                return
            if s["Inst"] == "Jump":
                i = at[s["Offset"]]
            elif s["Inst"] == "JumpIfNot":
                if not self.ev(s["Condition"]):
                    i = at[s["Offset"]]
            elif s["Inst"] in ("Let", "LetBool", "LetObj"):
                self.put(s["Variable"], self.ev(s["Expression"]))
            else:
                self.ev(s)

    def put(self, where, value):
        if where["Inst"] == "StructMemberContext":
            self.ev(where["StructExpression"])[where["Property Name"]] = value
        else:
            self.v[where["Variable Name"]] = value

    def ev(self, e):
        kind = e["Inst"]
        if kind == "InstanceVariable":
            name = e["Variable Name"]
            if name == "CurrentAvailablePower":
                return self.available
            if name == "NetActualLoad":
                return -5.0 if self.power_on else 0.0
            return self.v.get(
                name, 0.0 if name.startswith("AOYSpace") else name)
        if kind == "StructMemberContext":
            return self.ev(e["StructExpression"]).get(e["Property Name"])
        if kind == "Context":
            return self.ev(e["Expression"])
        if kind in ("True", "False"):
            return kind == "True"
        if kind == "Self":
            return "self"
        if kind in ("NoObject", "Nothing"):
            return None
        if kind == "ObjectConst":
            return str(e["Object"]).rsplit(".", 1)[-1].removesuffix("_C")
        if "Value" in e:
            value = e["Value"]
            return (value.rsplit(".", 1)[-1].removesuffix("_C")
                    if isinstance(value, str) else value)
        name = e.get("Function") or e.get("FunctionName")
        return getattr(self, "f_" + name)(*map(self.ev, e["Parameters"]))

    def f_HasAuthority(self): return self.authority
    def f_GetPlanet(self, who, bounds): return self.planet
    def f_GetSolarBody(self, who, bounds): return self.place
    def f_GetSolarBodyIdentifier(self, body): return body
    def f_IsValid(self, thing): return bool(thing)
    def f_SetActorTickEnabled(self, on): self.ticking = on
    def f_GetSlotPrimaryItem(self, slot):
        return "canister" if self.has_canister else None
    def f_GetNetPowerOutput(self): return -5.0
    def f_SetEnabled(self, on): self.power_on = on
    def f_HandleReplicatedData(self, force): pass
    def f_ExecuteUbergraph_AtmosphericCondenser(self, at):
        self.original.append(self.pressed)

    def f_AddItem(self, *args):
        if len(args) == 3:        # asking a canister how much would fit
            return int(len(self.made) < self.capacity)
        self.made.append((args[1], args[2]))
        return args[2]

    def f_SelectFloat(self, a, b, pick): return a if pick else b
    def f_SelectClass(self, a, b, pick): return a if pick else b
    def f_BooleanAND(self, a, b): return a and b
    def f_BooleanOR(self, a, b): return a or b
    def f_Not_PreBool(self, a): return not a
    def f_Greater_FloatFloat(self, a, b): return a > b
    def f_Less_FloatFloat(self, a, b): return a < b
    def f_GreaterEqual_FloatFloat(self, a, b): return a >= b
    def f_LessEqual_FloatFloat(self, a, b): return a <= b
    def f_EqualEqual_FloatFloat(self, a, b): return a == b
    def f_EqualEqual_IntInt(self, a, b): return a == b
    def f_EqualEqual_ByteByte(self, a, b): return a == b
    def f_Add_FloatFloat(self, a, b): return a + b
    def f_Subtract_FloatFloat(self, a, b): return a - b
    def f_Multiply_FloatFloat(self, a, b): return a * b
    def f_Divide_FloatFloat(self, a, b): return a / b if b else 0.0
    def f_Abs(self, a): return abs(a)
    def f_FFloor(self, a): return int(a // 1)
    def f_Conv_IntToFloat(self, a): return float(a)
    def f_K2_SetTimer(self, *args): pass
    def f_Conv_IntToByte(self, a): return a
    def f_Conv_ByteToInt(self, a): return a


@unittest.skipIf(core._find_aoytrade() is None, "the helper isn't built")
class CreativeMissionTests(unittest.TestCase):
    """The game only loads its missions while a world that isn't in creative
    mode starts, so switching them on later needs all of that again."""
    def test_the_game_loads_its_missions_again_in_creative(self):
        game = core.get_extracted_game_path(None)
        for rel in core.MISSION_GAMERULE_TARGETS:
            if not (game / rel).is_file():
                self.skipTest("the game's files aren't here")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            workspace = core.create_mod_workspace("Mod", root)
            with mock.patch.object(core, "get_extracted_game_path",
                                   return_value=game):
                made = core.apply_mission_gamerules(workspace, True, True, root)
            self.assertEqual(made, list(core.MISSION_GAMERULE_TARGETS))
            for rel in made:
                with self.subTest(rel):
                    signals = {
                        found["item_name"]: found["class_name"]
                        for found in core._aoytrade_json(
                            "imports", core.mod_game_asset(
                                workspace, rel, root))["imports"]
                        if found["item_name"].endswith("DelegateSignature")}
                    for name in ("Signal", "EnableSignal"):
                        self.assertEqual(signals.get(
                            name + "__DelegateSignature"), "DelegateFunction")
                    self.check(core._aoytrade_json(
                        "bytecode", core.mod_game_asset(workspace, rel, root),
                        "ReceiveTick")["functions"][0]["script"])

    def check(self, script):
        steps = [json.dumps(step) for step in script]

        def step(*words):
            found = [i for i, text in enumerate(steps)
                     if all(word in text for word in words)]
            self.assertTrue(found, words)
            return found[0]

        kept = [step('"Let"', name) for name in (
            "CompletedMissions", "ActiveMissions", "CompletedCustomTags",
            "ReclaimableRewards")]
        order = [
            step("JumpIfNot", "IsCreativeMode"),
            step("JumpIfNot", "bMissionsIntitialized"),
            step("LetBool", "bCreativeModeActive", '"False"'),
            step("BeginDeferredActorSpawnFromClass", "AstroMissionsManager"),
            *kept,                      # What was done in this world before.
            step("FinishSpawningActor"),
            step("LetBool", "bCreativeModeActive", '"True"'),
            step("OnRep_MissionsManager"),
            # The mission log waits for the old manager to say it is ready.
            step("CallMulticastDelegate", "OnMissionsInitialized",
                 "AOYOldMissions"),
            step("K2_DestroyActor"),
            # Also when creative was switched on later. It ends the repeating.
            step("LetBool", "bMissionsDisabled", '"False"'),
            # Its screen only looks again when it's told about creative mode.
            step("CallMulticastDelegate", "OnCreativeModeEnabledChanged"),
            step("SetVisibility", "MissionLogActor"),
            step("SetActorEnableCollision", "MissionLogActor"),
        ]
        self.assertEqual(order, sorted(order))


@unittest.skipIf(core._find_aoytrade() is None, "the helper isn't built")
class OtherComputerTests(unittest.TestCase):
    def test_messages_keep_letters_from_every_language(self):
        with self.assertRaisesRegex((OSError, ValueError), "maçã-日本-ёж"):
            core._aoytrade_json("dump", "C:/nowhere/maçã-日本-ёж.uasset")

    def test_numbers_and_newer_dotnet_work_everywhere(self):
        # Many countries write 0,5 for 0.5, which must not reach the files.
        settings = json.loads(core._find_aoytrade().with_name(
            "AOYTrade.runtimeconfig.json").read_text(
                encoding="utf-8"))["runtimeOptions"]
        self.assertTrue(settings["configProperties"][
            "System.Globalization.Invariant"])
        self.assertEqual(settings["rollForward"], "Major")


@unittest.skipIf(core._find_aoytrade() is None, "the helper isn't built")
@unittest.skipUnless((SNAILS / "ShellSnail_Atrox_IT.uasset").is_file(),
                     "the game isn't extracted")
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
