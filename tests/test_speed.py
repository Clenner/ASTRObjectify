"""Remembered helper results must be fast, and must never be out of date."""
import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import core  # noqa: E402


class HelperMemoryTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.game = self.root / "local" / "Astro-WindowsNoEditor"
        self.content = self.game / "Astro" / "Content"
        self.content.mkdir(parents=True)
        self.stamp = self.game / ".pak_stamp.json"
        self.stamp.write_text('{"size": 1}')
        self.tool = self.root / "AOYTrade.dll"
        self.tool.write_text("one")
        self.asset = self.root / "Mod.uasset"
        self.asset.write_text("a")
        self.asset.with_suffix(".uexp").write_text("a")
        self.runs = []

        def run(command, **_options):
            self.runs.append(command)
            return subprocess.CompletedProcess(
                command, 0, json.dumps({"items": [len(self.runs)]}), "")

        for patch in (
                mock.patch.object(core, "get_extracted_game_path",
                                  lambda root=None: self.game),
                mock.patch.object(core, "_find_aoytrade", lambda: self.tool),
                mock.patch.object(core.subprocess, "run", run)):
            patch.start()
            self.addCleanup(patch.stop)

    def test_the_same_question_runs_the_helper_once(self):
        first = core._aoytrade_json("plants", self.content)
        first["items"].append("changed by the caller")
        self.assertEqual(core._aoytrade_json("plants", self.content),
                         {"items": [1]})
        self.assertEqual(len(self.runs), 1)

    def test_a_game_or_helper_update_asks_again(self):
        core._aoytrade_json("plants", self.content)
        self.stamp.write_text('{"size": 22}')
        core._aoytrade_json("plants", self.content)
        self.assertEqual(len(self.runs), 2)
        self.tool.write_text("newer")
        core._aoytrade_json("plants", self.content)
        self.assertEqual(len(self.runs), 3)
        folders = list((self.root / "local" / "helper_cache").iterdir())
        self.assertEqual(len(folders), 1)       # Old results are cleared.

    def test_a_changed_mod_file_asks_again(self):
        for file in (self.asset, self.asset.with_suffix(".uexp")):
            core._aoytrade_json("dump", self.asset)
            before = len(self.runs)
            old = file.stat()
            file.write_text("b")                # Same size, other content.
            os.utime(file, ns=(old.st_atime_ns, old.st_mtime_ns + 100))
            core._aoytrade_json("dump", self.asset)
            self.assertEqual(len(self.runs), before + 1)

    def test_a_list_file_counts_by_what_it_lists(self):
        for number, expected in ((1, 1), (2, 1)):
            listing = self.root / f"list{number}.json"
            listing.write_text(json.dumps([str(self.asset)]))
            core._aoytrade_json("item-scan", self.content, listing)
            self.assertEqual(len(self.runs), expected)
        self.asset.write_text("longer")
        core._aoytrade_json("item-scan", self.content, listing)
        self.assertEqual(len(self.runs), 2)

    def test_changes_and_unknown_folders_are_never_remembered(self):
        for _ in range(2):
            core._aoytrade_json("item-set", self.asset, self.asset)
        self.assertEqual(len(self.runs), 2)
        other = self.root / "elsewhere"
        other.mkdir()
        for _ in range(2):
            core._aoytrade_json("plants", other)
        self.assertEqual(len(self.runs), 4)

    def test_without_a_game_stamp_nothing_is_remembered(self):
        self.stamp.unlink()
        for _ in range(2):
            core._aoytrade_json("plants", self.content)
        self.assertEqual(len(self.runs), 2)

    def test_a_damaged_memory_file_is_ignored(self):
        core._aoytrade_json("plants", self.content)
        for file in (self.root / "local" / "helper_cache").rglob("*.json"):
            file.write_text("{half")
        self.assertEqual(core._aoytrade_json("plants", self.content),
                         {"items": [2]})

    def test_two_windows_asking_at_once_share_one_run(self):
        threads = [threading.Thread(
            target=core._aoytrade_json, args=("plants", self.content))
            for _ in range(5)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(len(self.runs), 1)

    def test_item_types_are_found_by_name_and_by_content(self):
        core._ITEM_PATH_CACHE.clear()
        self.addCleanup(core._ITEM_PATH_CACHE.clear)
        files = {"Items/ItemTypes/Rock.uasset": b"", "Vehicles/IT_Car.uasset": b"",
                 "Vehicles/Odd.uasset": b"..WidgetIcon..",
                 "Vehicles/Plain.uasset": b"nothing", "Top.uasset": b"WidgetIcon",
                 "Sounds/Hidden.uasset": b"WidgetIcon",
                 "Sounds/X_IT.uasset": b"", "Developers/IT_No.uasset": b""}
        for name, data in files.items():
            path = self.content / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        wanted = ["Items/ItemTypes/Rock", "Sounds/X_IT", "Top",
                  "Vehicles/IT_Car", "Vehicles/Odd"]
        for _ in range(2):          # Fresh, then remembered on disk.
            found = core._item_type_asset_paths(self.content)
            self.assertEqual([p.relative_to(self.content).with_suffix("")
                              .as_posix() for p in found], wanted)
            core._ITEM_PATH_CACHE.clear()


class WarmUpTests(unittest.TestCase):
    READERS = ("item_editor_data", "list_item_types", "resource_trade_items",
               "recipe_usage_index", "list_catalog_costs",
               "list_research_items", "list_generators", "list_power_devices",
               "list_canister_capacities", "list_tappable_plants")

    def test_it_reads_everything_once_and_survives_a_bad_reader(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        readers = {name: mock.Mock() for name in self.READERS}
        readers["list_generators"].side_effect = OSError("missing")
        with mock.patch.object(core, "_game_memory_dir",
                               return_value=Path(tmp.name)), \
                mock.patch.multiple(core, **readers), \
                mock.patch.object(core.subprocess, "Popen") as started:
            core.start_warm_up()
            core.warm_up()
            core.warm_up()
            core.start_warm_up()
        self.assertEqual({r.call_count for r in readers.values()}, {1})
        started.assert_called_once()


if __name__ == "__main__":
    unittest.main()
