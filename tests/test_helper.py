"""Runs the real AOYTrade helper on an item Unreal cooked."""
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
        self.assertIn(b"AOYPower", names)

    def test_a_box_the_game_cannot_read_is_not_exported(self):
        items = self.folder / "Astro/Content/Mods/AOY/M"
        items.mkdir(parents=True)
        for name in ("OldBody.uasset", "OldBody.uexp"):
            shutil.copy2(DATA / name, items / name.replace("Old", "Lamp"))
        with self.assertRaisesRegex(ValueError, "^Lamp: .*Rebuild All"):
            core._refuse_crashing_items(self.folder)


if __name__ == "__main__":
    unittest.main()
