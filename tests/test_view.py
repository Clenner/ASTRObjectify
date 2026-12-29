"""Checks for icon decoding, the 3D view and compatibility settings."""
import json
import sys
import tempfile
import time
import unittest
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import core  # noqa: E402

CUBE_FACES = ((0, 1, 2), (0, 2, 3), (4, 6, 5), (4, 7, 6), (0, 4, 5), (0, 5, 1),
              (1, 5, 6), (1, 6, 2), (2, 6, 7), (2, 7, 3), (3, 7, 4), (3, 4, 0))
CORNERS = np.array([(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0),
                    (0, 0, 1), (1, 0, 1), (1, 1, 1), (0, 1, 1)], dtype=float)
CUBE = CORNERS[np.array(CUBE_FACES)] * 10


def sphere(steps):
    a, b = np.meshgrid(np.linspace(0, 2 * np.pi, steps * 2 + 1),
                       np.linspace(0, np.pi, steps + 1))
    p = np.stack([np.cos(a) * np.sin(b), np.sin(a) * np.sin(b), np.cos(b)], 2)
    q = [p[:-1, :-1], p[1:, :-1], p[1:, 1:], p[:-1, 1:]]
    return np.concatenate([np.stack([q[0], q[1], q[2]], 2).reshape(-1, 3, 3),
                           np.stack([q[0], q[2], q[3]], 2).reshape(-1, 3, 3)])


def cooked(mips, fmt=b"PF_B8G8R8A8", inline=0x48):
    """Cooked UE4 texture payload: header, mips, then a 12-byte footer."""
    i32 = lambda *v: np.array(v, dtype="<i4").tobytes()  # noqa: E731
    out = i32(0x10001, 1, 13, 0, 0, 0, mips[0][0], mips[0][1], 1)
    out += i32(len(fmt) + 1) + fmt + b"\0" + i32(0, len(mips))
    for width, height, data in mips:
        out += i32(1, inline, len(data), len(data), 0, 0) + data
        out += i32(width, height, 1)
    return out + i32(0, 0, 0)


class TextureTests(unittest.TestCase):
    def test_pixels_are_read_from_where_the_mip_starts(self):
        pixels = np.arange(8 * 4 * 4, dtype=np.uint8).reshape(4, 8, 4)
        image = core.decode_texture_payload(cooked([(8, 4, pixels.tobytes())]))
        self.assertTrue((image == pixels[:, :, [2, 1, 0, 3]]).all())

    def test_biggest_mip_of_a_chain_is_used(self):
        big = np.full((8, 8, 4), 200, np.uint8)
        small = np.full((4, 4, 4), 10, np.uint8)
        image = core.decode_texture_payload(
            cooked([(8, 8, big.tobytes()), (4, 4, small.tobytes())]))
        self.assertEqual(image.shape, (8, 8, 4))
        self.assertEqual(int(image.min()), 200)

    def test_unreadable_data_is_reported(self):
        for data in (b"", b"nothing here", cooked([(8, 4, b"x" * 128)])[:90]):
            with self.assertRaises(OSError):
                core.decode_texture_payload(data)


class MeshViewTests(unittest.TestCase):
    def test_visible_face_matches_exact_picking(self):
        view = core.MeshView(CUBE)
        faces = view.faces(35, 22, 200)
        for x, y in ((100, 100), (60, 110), (140, 110), (100, 50), (2, 2)):
            hit = view.pick(35, 22, 200, x, y)
            self.assertEqual(int(faces[y, x]), -1 if hit is None else hit[0])

    def test_whole_model_stays_in_frame(self):
        view = core.MeshView(CUBE)
        for yaw, pitch in ((45, 35), (45, -35), (0, 45), (10, 80)):
            faces = view.faces(yaw, pitch, 200)
            edge = np.concatenate([faces[0], faces[-1], faces[:, 0], faces[:, -1]])
            self.assertTrue((edge == -1).all(), (yaw, pitch))

    def test_default_picture_looks_down_at_a_lit_model(self):
        view = core.MeshView(CUBE)
        top = view.faces(35, -22, 200)
        self.assertIn(2, set(top.ravel().tolist()))      # a top (+Z) face
        self.assertNotIn(0, set(top.ravel().tolist()))   # a bottom face
        flipped = core.MeshView(CUBE[:, ::-1])
        self.assertTrue((view.render(35, -22, 200)
                         == flipped.render(35, -22, 200)).all())

    def test_unpainted_model_is_gray(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = core.render_mesh_preview("", Path(tmp) / "a.png",
                                           triangles=CUBE, size=120)
            from PIL import Image
            with Image.open(out) as image:
                r, g, b = image.convert("RGB").getpixel((60, 60))
        self.assertEqual((r, g), (g, b))

    def test_paint_only_changes_that_face(self):
        view = core.MeshView(CUBE)
        colors = np.full((12, 3), 0.55)
        before = view.render(35, 22, 200, colors).copy()
        face = int(view.faces(35, 22, 200)[100, 100])
        colors[face] = (1, 0, 0)
        changed = view.render(35, 22, 200, colors) != before
        self.assertTrue(changed.any())
        self.assertTrue((view.faces(35, 22, 200)[changed] == face).all())

    def test_markers_hide_behind_the_model(self):
        view = core.MeshView(CUBE)
        plain = view.render(0, 0, 200).copy()
        marker = {"triangles": CUBE * 0.1, "color": (1, 0, 0)}
        # Larger view depth (+Y at yaw 0) is nearer to the camera.
        behind = view.render(0, 0, 200, markers=[{**marker, "point": (5, -5, 5)}])
        self.assertTrue((behind == plain).all())
        front = view.render(0, 0, 200, markers=[{**marker, "point": (5, 15, 5)}])
        self.assertTrue((front != plain).any())
        self.assertTrue((view.render(0, 0, 200) == plain).all())

    def test_turning_a_detailed_model_is_fast(self):
        view = core.MeshView(sphere(50))
        view.render(0, 0, 560)
        times = []
        for step in range(5):
            start = time.perf_counter()
            view.render(10 + step, 20, 560)
            times.append(time.perf_counter() - start)
        self.assertLess(min(times), 0.12)


class CompatibilityTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.workspace = core.create_mod_workspace("Dots", self.root)

    def metadata(self):
        core.rebuild_integrator(self.workspace, self.root)
        package = core.read_mod_metafile(self.workspace, self.root)["package_folder"]
        return json.loads((self.workspace / package / "metadata.json")
                          .read_text(encoding="utf-8"))

    def test_mod_value_combines_its_parts(self):
        for parts, expected in (([], "none"), (["none"], "none"),
                                (["client", "none"], "client"),
                                (["server", "server"], "server"),
                                (["server", "client"], "common"),
                                (["common", "client"], "common")):
            self.assertEqual(core.combine_sync(parts), expected, parts)

    def sync(self, key, refs=()):
        return core.module_sync(self.workspace, key, self.root, refs)

    def add_file(self, name, *classes):
        package = core.read_mod_metafile(self.workspace,
                                         self.root)["package_folder"]
        file = self.workspace / package / f"Astro/Content/{name}.uasset"
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_bytes(b"\0".join([b"", *classes, b""]))
        return "/Game/" + name

    def test_everything_aoy_edits_is_needed_by_everyone(self):
        for key in (*core.WORKSPACE_EDITORS, "custom:Lamp"):
            self.assertEqual(self.sync(key), "common", key)

    def test_a_dot_picked_in_an_older_version_is_ignored(self):
        (self.workspace / core.COMPAT_FILE).write_text(
            '{"modules": {"printers": "client", "files": "none"}}',
            encoding="utf-8")
        self.assertEqual(self.sync("printers"), "common")
        self.assertEqual(self.sync("files"), "common")

    def test_files_that_only_change_looks_are_for_the_client(self):
        picture = self.add_file("T_Rock", b"/Script/Engine", b"Texture2D")
        paint = self.add_file("MI_Rock", b"MaterialInstanceConstant")
        model = self.add_file("SM_Rock", b"StaticMesh", b"Material")
        data = self.add_file("Rules", b"/Script/Astro", b"Texture2D")
        self.assertEqual(self.sync("files", [picture, paint]), "client")
        for other in (model, data, "/Game/Missing"):
            self.assertEqual(self.sync("files", [picture, other]), "common")

    def test_choice_reaches_the_exported_metadata(self):
        for sync, stored in (("client", "client"), ("server", "server"),
                             ("common", "serverclient"), ("none", "none")):
            core.apply_mod_sync(self.workspace, sync, self.root)
            self.assertEqual(self.metadata()["sync"], stored)
        issues = core.validate_mod(self.workspace, fix=False, root=self.root)
        self.assertNotIn("Unknown compatibility", str(issues))

    def test_a_mod_with_only_a_custom_item_has_no_false_warnings(self):
        def warnings():
            return str(core.validate_mod(self.workspace, fix=False,
                                         root=self.root))
        self.assertIn("Nothing has been added", warnings())
        package = core.read_mod_metafile(self.workspace,
                                         self.root)["package_folder"]
        item = self.workspace / package / "Astro/Content/Mods/AOY/M/A_IT.uasset"
        item.parent.mkdir(parents=True)
        item.write_bytes(b"")
        paint = core._paint_baked_path(self.workspace, "A")
        paint.parent.mkdir(parents=True)
        paint.write_bytes(b"")
        self.assertNotIn("Nothing has been added", warnings())
        self.assertNotIn("Unexpected file or folder", warnings())

    def test_imported_mods_keep_their_own_setting_for_plain_files(self):
        core.rebuild_integrator(self.workspace, self.root)
        core.apply_mod_sync(self.workspace, "client", self.root)
        (self.workspace / core.COMPAT_FILE).unlink()
        self.assertEqual(core.module_sync(self.workspace, "files", self.root),
                         "client")
        core.apply_mod_sync(self.workspace, "common", self.root)
        for key in ("files", "files:items", "files:blueprints"):
            self.assertEqual(self.sync(key), "client")


if __name__ == "__main__":
    unittest.main()
