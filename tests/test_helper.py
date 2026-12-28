"""Runs the real AOYTrade helper on an item Unreal cooked."""
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import core  # noqa: E402

DATA = Path(__file__).resolve().parent / "data"


@unittest.skipIf(core._find_aoytrade() is None, "the helper isn't built")
class BuiltItemTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        for name in ("Lamp_BP.uasset", "Lamp_BP.uexp"):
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

    def test_a_box_the_game_cannot_read_is_not_exported(self):
        items = self.folder / "Astro/Content/Mods/AOY/M"
        items.mkdir(parents=True)
        for name in ("OldBody.uasset", "OldBody.uexp"):
            shutil.copy2(DATA / name, items / name.replace("Old", "Lamp"))
        with self.assertRaisesRegex(ValueError, "^Lamp: .*Rebuild All"):
            core._refuse_crashing_items(self.folder)


if __name__ == "__main__":
    unittest.main()
