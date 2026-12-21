from __future__ import annotations

import contextlib
import hashlib
import importlib.util
import io
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import hero_rigs


def _minimal_hero(**overrides: object) -> dict[str, object]:
    hero: dict[str, object] = {
        "height_meters": 1.80,
        "macro": {"gender": 1.0, "age": 0.65},
        "skin": {"rgba": [0.13, 0.13, 0.145, 1.0]},
        "eyes": {"asset": "high-poly", "rgba": [0.55, 0.04, 0.03, 1.0]},
        "eyebrows": {"asset": "eyebrow002", "rgba": [0.76, 0.77, 0.80, 1.0]},
    }
    hero.update(overrides)
    return hero


def _minimal_spec(**heroes_override: object) -> dict[str, object]:
    heroes = heroes_override if heroes_override else {"Wulfric": _minimal_hero()}
    return {"schema_version": 1, "heroes": heroes}


class HeroRigsValidationTests(unittest.TestCase):
    def test_importable_without_blender_or_pil_without_mutating_module(self):
        spec = importlib.util.spec_from_file_location(
            "_hero_rigs_isolated_test", hero_rigs.__file__
        )
        assert spec is not None and spec.loader is not None
        isolated = importlib.util.module_from_spec(spec)
        with patch.dict(
            sys.modules,
            {
                "bpy": None,
                "bmesh": None,
                "mathutils": None,
                "mpfb": None,
                "PIL": None,
                "numpy": None,
            },
        ):
            spec.loader.exec_module(isolated)
        normalized = isolated.validate_hero_spec(
            _minimal_spec(Wulfric=_minimal_hero(height_inches=72.0, height_meters=None))
        )
        self.assertAlmostEqual(
            normalized["heroes"]["Wulfric"]["height_meters"], 1.8288, places=4
        )

    def test_normalizes_height_defaults_clothes_and_all_attachment_types(self):
        spec = {
            "schema_version": 1,
            "heroes": {
                "Wulfric": _minimal_hero(
                    height_inches=70.866142,
                    height_meters=None,
                    macro={"gender": 1.0, "age": 0.65, "asian": 0.2},
                    targets={"ears/l-ear-shape-pointed": 0.85},
                    eyelashes={"asset": "eyelashes02", "rgba": [0.04, 0.03, 0.03, 1.0]},
                    hair={"asset": "short02", "rgba": [0.76, 0.77, 0.80, 1.0]},
                    clothes=[
                        {
                            "asset": "toigo_male_double-breasted_suit",
                            "rgba": [0.035, 0.038, 0.045, 1.0],
                            "displace": 0.012,
                            "subdiv": 2,
                        },
                        {
                            "asset": "beard01",
                            "rgba": [0.2, 0.2, 0.2, 1.0],
                            "layer": "base_body",
                        },
                    ],
                    attachments=[
                        {
                            "name": "Hat",
                            "type": "hat",
                            "rgba": [0.03, 0.03, 0.035, 1.0],
                        },
                        {
                            "name": "Cloak",
                            "type": "cloak",
                            "hood": True,
                            "wrap_front": True,
                            "rgba": [0.08, 0.09, 0.11, 1.0],
                            "trim_rgba": [0.65, 0.52, 0.22, 1.0],
                        },
                        {
                            "name": "Collar",
                            "type": "collar",
                            "rgba": [0.05, 0.05, 0.06, 1.0],
                        },
                        {
                            "name": "Tail",
                            "type": "tail",
                            "rgba": [0.30, 0.27, 0.48, 1.0],
                        },
                        {
                            "name": "Scarf",
                            "type": "scarf",
                            "rgba": [0.48, 0.06, 0.07, 1.0],
                        },
                        {
                            "name": "CoatSkirt",
                            "type": "coat_skirt",
                            "rgba": [0.04, 0.04, 0.05, 1.0],
                        },
                        {
                            "name": "Pipe",
                            "type": "blend",
                            "blend_path": "props/pipe.blend",
                            "collection": "BriarPipe",
                            "center_origin": True,
                            "scale": 0.85,
                            "offset": [0.0, -0.05, 0.01],
                            "rotation_deg": [0.0, 15.0, 0.0],
                        },
                    ],
                )
            },
        }
        del spec["heroes"]["Wulfric"]["height_meters"]

        out = hero_rigs.validate_hero_spec(spec)
        w = out["heroes"]["Wulfric"]
        self.assertEqual(out["schema_version"], 1)
        self.assertAlmostEqual(w["height_meters"], 1.80, places=4)
        self.assertEqual(w["skin"]["roughness"], 0.72)
        self.assertEqual(w["eyes"]["roughness"], 0.15)
        self.assertEqual(w["eyebrows"]["roughness"], 0.85)
        self.assertEqual(w["eyelashes"]["roughness"], 0.85)
        self.assertEqual(w["hair"]["roughness"], 0.82)
        self.assertEqual(w["clothes"][0]["roughness"], 0.85)
        self.assertEqual(w["clothes"][0]["displace"], 0.012)
        self.assertEqual(w["clothes"][0]["subdiv"], 2)
        self.assertEqual(w["clothes"][0]["layer"], "underlayer")
        self.assertEqual(w["clothes"][1]["layer"], "base_body")

        by_name = {att["name"]: att for att in w["attachments"]}
        self.assertEqual(by_name["Hat"]["bone"], "head")
        self.assertEqual(by_name["Hat"]["layer"], "headgear")
        self.assertEqual(by_name["Hat"]["brim_radius"], 0.22)
        self.assertEqual(by_name["Cloak"]["bone"], "spine01")
        self.assertEqual(by_name["Cloak"]["layer"], "outerwear")
        self.assertTrue(by_name["Cloak"]["hood"])
        self.assertTrue(by_name["Cloak"]["wrap_front"])
        self.assertEqual(by_name["Collar"]["bone"], "neck01")
        self.assertEqual(by_name["Collar"]["layer"], "outerwear")
        self.assertEqual(by_name["Collar"]["flare"], 1.32)
        self.assertEqual(by_name["Tail"]["bone"], "pelvis")
        self.assertEqual(by_name["Tail"]["layer"], "base_body")
        self.assertEqual(by_name["Scarf"]["bone"], "neck01")
        self.assertEqual(by_name["Scarf"]["layer"], "outerwear")
        self.assertEqual(by_name["CoatSkirt"]["bone"], "spine05")
        self.assertEqual(by_name["CoatSkirt"]["layer"], "outerwear")
        self.assertEqual(by_name["CoatSkirt"]["length"], 0.78)
        self.assertEqual(by_name["CoatSkirt"]["waist_radius"], 0.185)
        self.assertEqual(by_name["CoatSkirt"]["hem_flare"], 1.55)
        self.assertEqual(by_name["CoatSkirt"]["front_gap_deg"], 36.0)
        self.assertEqual(by_name["Pipe"]["bone"], "head")
        self.assertEqual(by_name["Pipe"]["layer"], "props")
        self.assertTrue(by_name["Pipe"]["center_origin"])
        self.assertEqual(by_name["Pipe"]["scale"], [0.85, 0.85, 0.85])
        self.assertEqual(by_name["Pipe"]["collection"], "BriarPipe")

        self.assertEqual(hero_rigs.validate_hero_spec(out), out)

    def test_rejects_bad_schema_actors_and_heights(self):
        for bad_sv in (None, 0, 2, "1", True, False):
            with self.assertRaises(ValueError):
                hero_rigs.validate_hero_spec(
                    {"schema_version": bad_sv, "heroes": {"A": _minimal_hero()}}
                )

        with self.assertRaises(ValueError):
            hero_rigs.validate_hero_spec({"schema_version": 1, "heroes": {}})

        for bad_actor in ("", "   ", "../evil", "a/b", "a\\b", "."):
            with self.assertRaises(ValueError):
                hero_rigs.validate_hero_spec(
                    {"schema_version": 1, "heroes": {bad_actor: _minimal_hero()}}
                )

        with self.assertRaises(ValueError):
            hero_rigs.validate_hero_spec(
                {
                    "schema_version": 1,
                    "heroes": {
                        "Wulfric": _minimal_hero(),
                        "wulfric": _minimal_hero(),
                    },
                }
            )

        no_h = _minimal_hero()
        del no_h["height_meters"]
        with self.assertRaises(ValueError):
            hero_rigs.validate_hero_spec(_minimal_spec(Wulfric=no_h))

        both_h = _minimal_hero(height_inches=70.0)
        with self.assertRaises(ValueError):
            hero_rigs.validate_hero_spec(_minimal_spec(Wulfric=both_h))

        for bad_meters in (0.29, 3.01, True, float("nan"), float("inf")):
            with self.assertRaises(ValueError):
                hero_rigs.validate_hero_spec(
                    _minimal_spec(Wulfric=_minimal_hero(height_meters=bad_meters))
                )

        for bad_inches in (11.9, 120.1, False, float("nan")):
            h = _minimal_hero(height_inches=bad_inches)
            del h["height_meters"]
            with self.assertRaises(ValueError):
                hero_rigs.validate_hero_spec(_minimal_spec(Wulfric=h))

    def test_rejects_bad_macro_targets_parts_and_attachments(self):
        for bad_macro in (
            None,
            "bad",
            {"": 0.5},
            {"gender": 1.1},
            {"gender": -0.1},
            {"gender": True},
            {"gender": float("nan")},
            {"race": 0.5},
            {"unknown_macro_key": 0.5},
        ):
            with self.assertRaises(ValueError):
                hero_rigs.validate_hero_spec(
                    _minimal_spec(Wulfric=_minimal_hero(macro=bad_macro))
                )

        for bad_targets in (
            {"../evil": 0.5},
            {"/abs/target": 0.5},
            {"a\\b": 0.5},
            {"ok": 2.1},
            {"ok": -2.1},
            {"ok": True},
        ):
            with self.assertRaises(ValueError):
                hero_rigs.validate_hero_spec(
                    _minimal_spec(Wulfric=_minimal_hero(targets=bad_targets))
                )

        with self.assertRaises(ValueError):
            hero_rigs.validate_hero_spec(
                _minimal_spec(Wulfric=_minimal_hero(skin={"rgba": [0.1, 0.2, 0.3]}))
            )
        with self.assertRaises(ValueError):
            hero_rigs.validate_hero_spec(
                _minimal_spec(
                    Wulfric=_minimal_hero(skin={"rgba": [0.1, 1.2, 0.3, 1.0]})
                )
            )
        with self.assertRaises(ValueError):
            hero_rigs.validate_hero_spec(
                _minimal_spec(
                    Wulfric=_minimal_hero(
                        eyes={"asset": "../bad", "rgba": [0, 0, 0, 1]}
                    )
                )
            )

        for bad_clothes in (
            [{"asset": "shirt", "rgba": [0.5, 0.5, 0.5, 1.0], "subdiv": 3}],
            [{"asset": "shirt", "rgba": [0.5, 0.5, 0.5, 1.0], "subdiv": True}],
            [{"asset": "shirt", "rgba": [0.5, 0.5, 0.5, 1.0], "displace": 0.15}],
            [{"asset": "shirt", "rgba": [0.5, 0.5, 0.5, 1.0], "displace": float("nan")}],
            [{"asset": "shirt", "rgba": [0.5, 0.5, 0.5, 1.0], "layer": "weapons"}],
            [{"asset": "shirt", "rgba": [0.5, 0.5, 0.5, 1.0], "layer": 123}],
        ):
            with self.assertRaises(ValueError):
                hero_rigs.validate_hero_spec(
                    _minimal_spec(Wulfric=_minimal_hero(clothes=bad_clothes))
                )

        bad_attachment_lists = [
            [{"name": "a", "type": "wings", "rgba": [1, 1, 1, 1]}],
            [{"name": "c", "type": "cloak", "layer": "bad_layer", "rgba": [1, 1, 1, 1]}],
            [
                {"name": "Cloak", "type": "cloak", "rgba": [1, 1, 1, 1]},
                {"name": "cloak", "type": "scarf", "rgba": [1, 1, 1, 1]},
            ],
            [
                {
                    "name": "p",
                    "type": "blend",
                    "blend_path": "a.blend",
                    "collection": "C",
                    "objects": ["O"],
                }
            ],
            [{"name": "p", "type": "blend", "blend_path": "../evil.blend"}],
            [{"name": "p", "type": "blend", "blend_path": "/abs/a.blend"}],
            [{"name": "p", "type": "blend", "blend_path": "~/a.blend"}],
            [{"name": "p", "type": "blend", "blend_path": "props/not_a_blend.txt"}],
            [{"name": "p", "type": "blend", "blend_path": "a.blend", "center_origin": "yes"}],
            [{"name": "p", "type": "blend", "blend_path": "a.blend", "scale": 0.0}],
            [{"name": "p", "type": "blend", "blend_path": "a.blend", "scale": [1.0, -1.0, 1.0]}],
            [{"name": "p", "type": "blend", "blend_path": "a.blend", "offset": [1.0, 2.0]}],
            [{"name": "p", "type": "blend", "blend_path": "a.blend", "rotation_deg": [0.0, float("inf"), 0.0]}],
            [{"name": "c", "type": "cloak", "hood": "yes", "rgba": [1, 1, 1, 1]}],
            [{"name": "c", "type": "cloak", "wrap_front": 1, "rgba": [1, 1, 1, 1]}],
            [{"name": "c", "type": "collar", "flare": 2.0, "rgba": [1, 1, 1, 1]}],
            [{"name": "cs", "type": "coat_skirt", "length": 0.2, "rgba": [1, 1, 1, 1]}],
            [{"name": "cs", "type": "coat_skirt", "waist_radius": 0.5, "rgba": [1, 1, 1, 1]}],
            [{"name": "cs", "type": "coat_skirt", "hem_flare": 2.5, "rgba": [1, 1, 1, 1]}],
            [{"name": "cs", "type": "coat_skirt", "front_gap_deg": 5.0, "rgba": [1, 1, 1, 1]}],
            [{"name": "t", "type": "tail", "tip_radius": 0.05, "rgba": [1, 1, 1, 1]}],
            [
                {
                    "name": "t",
                    "type": "tail",
                    "base_radius": 0.01,
                    "tip_radius": 0.02,
                    "rgba": [1, 1, 1, 1],
                }
            ],
            [{"name": "s", "type": "scarf", "tube_radius": 0.005, "rgba": [1, 1, 1, 1]}],
            [{"name": "h", "type": "hat", "brim_radius": 0.5, "rgba": [1, 1, 1, 1]}],
            [
                {
                    "name": "h",
                    "type": "hat",
                    "brim_radius": 0.12,
                    "crown_radius": 0.15,
                    "rgba": [1, 1, 1, 1],
                }
            ],
        ]
        for bad_atts in bad_attachment_lists:
            with self.assertRaises(ValueError):
                hero_rigs.validate_hero_spec(
                    _minimal_spec(Wulfric=_minimal_hero(attachments=bad_atts))
                )


class HeroRigsLookupAndHelperTests(unittest.TestCase):
    def test_resolve_mpfb_data_priority(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            explicit = root / "explicit"
            self.assertEqual(hero_rigs.resolve_mpfb_data(explicit), explicit.resolve())

            data_dir = root / "pack/data"
            (data_dir / "eyes").mkdir(parents=True)
            self.assertEqual(
                hero_rigs.resolve_mpfb_data(
                    env={"COMIC_MPFB_ASSETS_DIR": str(root / "pack")}
                ),
                data_dir.resolve(),
            )
            self.assertEqual(
                hero_rigs.resolve_mpfb_data(
                    env={"COMIC_MPFB_ASSETS_DIR": str(data_dir)}
                ),
                data_dir.resolve(),
            )
            self.assertEqual(
                hero_rigs.resolve_mpfb_data(
                    env={"COMIC_MPFB_ASSETS": str(root / "pack")}
                ),
                data_dir.resolve(),
            )

    def test_find_mhclo_finds_asset_and_blocks_traversal_and_symlink_escape(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            data = root / "mpfb_data"
            target = data / "clothes" / "tunic" / "tunic.mhclo"
            target.parent.mkdir(parents=True)
            target.write_text("name tunic\n", encoding="utf-8")

            nested = data / "hair" / "pack1" / "braid" / "braid.mhclo"
            nested.parent.mkdir(parents=True)
            nested.write_text("name braid\n", encoding="utf-8")

            outside = root / "outside" / "evil.mhclo"
            outside.parent.mkdir(parents=True)
            outside.write_text("name evil\n", encoding="utf-8")
            (data / "clothes" / "evil").mkdir(parents=True)
            (data / "clothes" / "evil" / "evil.mhclo").symlink_to(outside)

            self.assertEqual(hero_rigs.find_mhclo(data, "clothes", "tunic"), target.resolve())
            self.assertEqual(hero_rigs.find_mhclo(data, "hair", "braid"), nested.resolve())

            with self.assertRaises(ValueError):
                hero_rigs.find_mhclo(data, "clothes", "evil")

            for bad_stem in ("../tunic", "a/b", "a\\b", ".", ""):
                with self.assertRaises(ValueError):
                    hero_rigs.find_mhclo(data, "clothes", bad_stem)

            with self.assertRaises(FileNotFoundError):
                hero_rigs.find_mhclo(data, "clothes", "missing")
            with self.assertRaises(FileNotFoundError):
                hero_rigs.find_mhclo(data, "missing_cat", "tunic")

    def test_find_target_exact_matching_and_containment(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            data = root / "mpfb_data"
            local_t = data / "targets" / "ears" / "pointed.target.gz"
            local_t.parent.mkdir(parents=True)
            local_t.write_bytes(b"gz")

            builtin_dir = root / "builtin" / "ears"
            builtin_dir.mkdir(parents=True)
            builtin_ear = builtin_dir / "l-ear-shape-pointed.target.gz"
            builtin_ear.write_bytes(b"gz")
            builtin_prefix = builtin_dir / "l-ear-shape-pointed-extra.target.gz"
            builtin_prefix.write_bytes(b"gz")

            outside_target = root / "outside.target"
            outside_target.write_text("0 0 0 0\n", encoding="utf-8")
            (data / "targets" / "escape.target").symlink_to(outside_target)

            # Prefers local over builtin
            self.assertEqual(
                hero_rigs.find_target(
                    data,
                    "ears/pointed",
                    builtin_lookup=lambda _: builtin_ear,
                ),
                local_t.resolve(),
            )
            # Qualified path does not leak across categories via leaf rglob or builtin_lookup
            self.assertIsNone(
                hero_rigs.find_target(
                    data,
                    "nose/pointed",
                    builtin_lookup=lambda _: builtin_ear,
                )
            )
            # Qualified path resolves matching category in builtin_lookup
            self.assertEqual(
                hero_rigs.find_target(
                    data,
                    "ears/l-ear-shape-pointed",
                    builtin_lookup=lambda name: builtin_ear
                    if name == "l-ear-shape-pointed"
                    else None,
                ),
                builtin_ear,
            )
            # Rejects prefix-matching builtin_lookup responses
            self.assertIsNone(
                hero_rigs.find_target(
                    data,
                    "l-ear-shape-pointed",
                    builtin_lookup=lambda _: builtin_prefix,
                )
            )
            # Symlink escape in targets_dir raises ValueError
            with self.assertRaises(ValueError):
                hero_rigs.find_target(data, "escape")
            for bad in ("../secret", "/abs", "a\\b"):
                with self.assertRaises(ValueError):
                    hero_rigs.find_target(data, bad)

    def test_resolve_rig_bone_supports_pelvis_fallback_and_rejects_unknown(self):
        rig_default = SimpleNamespace(
            name="MPFB_Hero",
            data=SimpleNamespace(bones={"head": object(), "spine01": object(), "root": object()}),
        )
        self.assertEqual(hero_rigs._resolve_rig_bone(rig_default, "head"), "head")
        self.assertEqual(hero_rigs._resolve_rig_bone(rig_default, "pelvis"), "root")

        rig_spine = SimpleNamespace(
            name="MPFB_Hero",
            data=SimpleNamespace(bones={"head": object(), "spine05": object()}),
        )
        self.assertEqual(hero_rigs._resolve_rig_bone(rig_spine, "pelvis"), "spine05")

        with self.assertRaises(ValueError):
            hero_rigs._resolve_rig_bone(rig_default, "nonexistent_bone")

    def test_merge_macro_details_maps_race_keys_without_mutating_default(self):
        default = {
            "gender": 0.5,
            "age": 0.5,
            "race": {"asian": 0.33, "caucasian": 0.33, "african": 0.33},
        }
        merged = hero_rigs._merge_macro_details(default, {"gender": 1.0, "asian": 0.8})
        self.assertEqual(merged["gender"], 1.0)
        self.assertEqual(merged["race"]["asian"], 0.8)
        self.assertEqual(merged["race"]["caucasian"], 0.33)
        self.assertEqual(default["gender"], 0.5)
        self.assertEqual(default["race"]["asian"], 0.33)

    def test_sha256_and_atomic_write_cleanup(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            p = hero_rigs._atomic_write_text(root / "sub" / "out.json", '{"ok": true}\n')
            self.assertEqual(
                hero_rigs.sha256_file(p),
                hashlib.sha256(b'{"ok": true}\n').hexdigest(),
            )
            empty = root / "empty.bin"
            empty.write_bytes(b"")
            with self.assertRaises(ValueError):
                hero_rigs.sha256_file(empty)

            with patch("hero_rigs.os.replace", side_effect=OSError("disk full")):
                with self.assertRaises(OSError):
                    hero_rigs._atomic_write_text(root / "sub" / "fail.json", "data")
            leftovers = [f for f in (root / "sub").iterdir() if f.name.startswith(".fail.json.")]
            self.assertEqual(leftovers, [])

    def test_stitch_turnaround_grid_blender_path_order_and_mismatch(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            tiles = [root / f"{i}.png" for i in range(4)]
            for t in tiles:
                t.write_bytes(b"stub")

            with self.assertRaises(ValueError):
                hero_rigs.stitch_turnaround_grid([tiles[0]], root / "out.png")
            with self.assertRaises(FileNotFoundError):
                hero_rigs.stitch_turnaround_grid(
                    [tiles[0], tiles[1], tiles[2], root / "missing.png"],
                    root / "out.png",
                )

            # Test the Blender + numpy path when PIL is absent using a fake bpy + real numpy
            try:
                import numpy as np  # type: ignore
            except ImportError:
                self.skipTest("numpy not installed in default python3")

            tile_arrays = [
                np.full((2, 2, 4), float(idx + 1) / 10.0, dtype=np.float32)
                for idx in range(4)
            ]
            saved_pixels: list[object] = []

            class FakePixels:
                def __init__(self, data=None):
                    self._data = data

                def foreach_get(self, out_arr):
                    out_arr[:] = self._data.ravel()

                def foreach_set(self, in_arr):
                    saved_pixels.append(in_arr.copy())

            class FakeImage:
                def __init__(self, size, data=None):
                    self.size = size
                    self.pixels = FakePixels(data)
                    self.is_float = False
                    self.colorspace_settings = SimpleNamespace(name="sRGB")
                    self.filepath_raw = ""
                    self.file_format = ""

                def save(self):
                    Path(self.filepath_raw).write_bytes(b"png-bytes")

            tile_map = {str(p): FakeImage((2, 2), arr) for p, arr in zip(tiles, tile_arrays)}
            fake_images = SimpleNamespace(
                load=lambda path, check_existing=False: tile_map[path],
                new=lambda name, width, height, alpha=True, float_buffer=False: FakeImage(
                    (width, height)
                ),
                remove=lambda img: None,
            )
            fake_bpy = SimpleNamespace(data=SimpleNamespace(images=fake_images))
            out_png = root / "turnaround.png"
            with patch.dict(sys.modules, {"PIL": None, "bpy": fake_bpy}):
                hero_rigs.stitch_turnaround_grid(tiles, out_png)

            self.assertTrue(out_png.is_file())
            grid = saved_pixels[0].reshape((4, 4, 4))
            # Blender bottom-up: rows [2:4] top, [0:2] bottom
            self.assertAlmostEqual(float(grid[2, 0, 0]), 0.1, places=5)  # Front top-left
            self.assertAlmostEqual(float(grid[2, 2, 0]), 0.2, places=5)  # 3/4 top-right
            self.assertAlmostEqual(float(grid[0, 0, 0]), 0.3, places=5)  # Rear bottom-left
            self.assertAlmostEqual(float(grid[0, 2, 0]), 0.4, places=5)  # Bust bottom-right

            # Size mismatch raises ValueError
            tile_map[str(tiles[3])] = FakeImage((4, 4), np.zeros((4, 4, 4), dtype=np.float32))
            with patch.dict(sys.modules, {"PIL": None, "bpy": fake_bpy}):
                with self.assertRaises(ValueError):
                    hero_rigs.stitch_turnaround_grid(tiles, out_png)

    def test_append_blend_attachment_security_and_cleanup(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            assets = root / "assets"
            assets.mkdir()
            outside = root / "secret.blend"
            outside.write_bytes(b"blend")
            (assets / "escape.blend").symlink_to(outside)

            fake_rig = SimpleNamespace(
                name="MPFB_Hero",
                data=SimpleNamespace(bones={"head": object()}),
                pose=SimpleNamespace(bones={"head": SimpleNamespace(head=(0.0, 0.0, 1.5))}),
                matrix_world=1,
            )
            fake_col = SimpleNamespace(objects=SimpleNamespace(link=lambda o: None))

            # Requires assets_root
            with patch.dict(sys.modules, {"bpy": SimpleNamespace(), "mathutils": SimpleNamespace(Euler=object, Matrix=object, Vector=object)}):
                with self.assertRaises(ValueError):
                    hero_rigs._append_blend_attachment(
                        {"name": "Prop", "type": "blend", "blend_path": "prop.blend"},
                        fake_rig,
                        "head",
                        fake_col,
                        None,
                    )
                with self.assertRaises(ValueError):
                    hero_rigs._append_blend_attachment(
                        {"name": "Prop", "type": "blend", "blend_path": "escape.blend"},
                        fake_rig,
                        "head",
                        fake_col,
                        assets,
                    )

    def test_build_heroes_partial_failure_does_not_write_receipt(self):
        with TemporaryDirectory() as tmp:
            out_dir = Path(tmp) / "out"
            raw_spec = _minimal_spec(
                Wulfric=_minimal_hero(height_meters=1.80),
                Ru=_minimal_hero(height_meters=1.66),
            )

            def fail_on_second(actor, hero_spec, target_dir, **kwargs):
                if actor == "Ru":
                    raise RuntimeError("boom")
                blend = target_dir / f"{actor}.blend"
                blend.write_bytes(b"blend")
                return {
                    "blend": str(blend),
                    "sha256": hero_rigs.sha256_file(blend),
                    "height_meters": hero_spec["height_meters"],
                    "bones_count": 163,
                    "mesh_count": 5,
                }

            with patch.object(hero_rigs, "build_hero_blend", side_effect=fail_on_second):
                with self.assertRaises(RuntimeError):
                    hero_rigs.build_heroes(raw_spec, out_dir)
            self.assertFalse((out_dir / "heroes_receipt.json").exists())

    def test_build_heroes_and_cli_orchestrate_receipt_and_case_insensitive_actors(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            spec_path = root / "heroes.json"
            out_dir = root / "out"
            raw_spec = _minimal_spec(
                Wulfric=_minimal_hero(height_inches=70.866142, height_meters=None),
                Ru=_minimal_hero(height_meters=1.66),
            )
            del raw_spec["heroes"]["Wulfric"]["height_meters"]
            spec_path.write_text(json.dumps(raw_spec), encoding="utf-8")

            bad_json = root / "bad.json"
            bad_json.write_text("{not valid json", encoding="utf-8")
            with self.assertRaises(ValueError):
                hero_rigs.cli(["validate", "--spec", str(bad_json)])

            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = hero_rigs.cli(["validate", "--spec", str(spec_path)])
            self.assertEqual(rc, 0)
            validated = json.loads(buf.getvalue())
            self.assertAlmostEqual(
                validated["heroes"]["Wulfric"]["height_meters"], 1.80, places=4
            )

            def fake_build(actor, hero_spec, target_dir, **kwargs):
                blend = target_dir / f"{actor}.blend"
                blend.write_bytes(f"blend:{actor}".encode())
                out = {
                    "blend": str(blend),
                    "sha256": hero_rigs.sha256_file(blend),
                    "height_meters": hero_spec["height_meters"],
                    "bones_count": 163,
                    "mesh_count": 6,
                }
                if kwargs.get("turnarounds"):
                    turn = target_dir / f"{actor}_turnaround.png"
                    turn.write_bytes(f"png:{actor}".encode())
                    out["turnaround"] = str(turn)
                    out["turnaround_sha256"] = hero_rigs.sha256_file(turn)
                if kwargs.get("base_turnarounds"):
                    bturn = target_dir / f"{actor}_base_turnaround.png"
                    bturn.write_bytes(f"base_png:{actor}".encode())
                    out["base_turnaround"] = str(bturn)
                    out["base_turnaround_sha256"] = hero_rigs.sha256_file(bturn)
                return out

            with patch.object(
                hero_rigs, "build_hero_blend", side_effect=fake_build
            ) as mock_build:
                buf = io.StringIO()
                with contextlib.redirect_stdout(buf):
                    rc = hero_rigs.cli(
                        [
                            "build",
                            "--spec",
                            str(spec_path),
                            "--out",
                            str(out_dir),
                            "--actors",
                            "wulfric",
                            "--turnarounds",
                            "--base-turnarounds",
                        ]
                    )
                self.assertEqual(rc, 0)
                self.assertEqual(mock_build.call_count, 1)
                self.assertTrue(mock_build.call_args.kwargs["base_turnarounds"])
                receipt = json.loads(buf.getvalue())
                self.assertEqual(receipt["schema_version"], 1)
                self.assertEqual(list(receipt["heroes"].keys()), ["Wulfric"])
                self.assertIn("turnaround_sha256", receipt["heroes"]["Wulfric"])
                self.assertIn("base_turnaround_sha256", receipt["heroes"]["Wulfric"])
                self.assertEqual(
                    json.loads((out_dir / "heroes_receipt.json").read_text(encoding="utf-8")),
                    receipt,
                )

                with self.assertRaises(ValueError):
                    hero_rigs.build_heroes(raw_spec, out_dir, actors=["UnknownHero"])

    def test_is_clothing_mask_modifier_preserves_helper_masks(self):
        helper_hg = SimpleNamespace(type="MASK", name="HideHelper", vertex_group="HelperGeometry")
        helper_body = SimpleNamespace(type="MASK", name="Hide helpers", vertex_group="body")
        cloth_mask = SimpleNamespace(type="MASK", name="delete_suit", vertex_group="delete_suit")
        subsurf = SimpleNamespace(type="SUBSURF", name="Subdiv", vertex_group="")

        self.assertFalse(hero_rigs._is_clothing_mask_modifier(helper_hg))
        self.assertFalse(hero_rigs._is_clothing_mask_modifier(helper_body))
        self.assertFalse(hero_rigs._is_clothing_mask_modifier(subsurf))
        self.assertTrue(hero_rigs._is_clothing_mask_modifier(cloth_mask))

    def test_render_turnaround_restores_world_and_camera_on_error(self):
        prev_world = SimpleNamespace(name="PrevWorld")
        prev_cam = SimpleNamespace(name="PrevCam")
        removed_worlds: list[object] = []

        class BoomWorld:
            def __init__(self, name):
                self.name = name

            @property
            def use_nodes(self):
                return False

            @use_nodes.setter
            def use_nodes(self, _val):
                raise RuntimeError("boom world")

        scene = SimpleNamespace(world=prev_world, camera=prev_cam)
        fake_bpy = SimpleNamespace(
            context=SimpleNamespace(scene=scene),
            data=SimpleNamespace(
                worlds=SimpleNamespace(
                    new=lambda name: BoomWorld(name),
                    remove=lambda w: removed_worlds.append(w),
                ),
            ),
        )
        fake_mathutils = SimpleNamespace(Vector=lambda v: v)
        with TemporaryDirectory() as tmp:
            with patch.dict(sys.modules, {"bpy": fake_bpy, "mathutils": fake_mathutils}):
                with self.assertRaisesRegex(RuntimeError, "boom world"):
                    hero_rigs._render_turnaround("Test", 1.7, Path(tmp) / "t.png")
        self.assertIs(scene.world, prev_world)
        self.assertIs(scene.camera, prev_cam)
        self.assertEqual(len(removed_worlds), 1)
