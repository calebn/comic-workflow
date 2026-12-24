from __future__ import annotations

import contextlib
import hashlib
import importlib.util
import io
import json
import math
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import hero_rigs

try:
    import bpy as _REAL_BPY  # type: ignore

    _HAS_BPY = True
except ImportError:
    _REAL_BPY = None
    _HAS_BPY = False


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
        bp_spec = isolated.validate_hero_spec(
            _minimal_spec(
                Garrik=_minimal_hero(
                    attachments=[
                        {
                            "name": "StrapCog",
                            "type": "blend",
                            "blend_path": "props/cog.blend",
                            "ink_backplate": {"scale": 1.08, "solid_disc_radius": 0.01},
                        }
                    ]
                )
            )
        )
        self.assertEqual(bp_spec["heroes"]["Garrik"]["attachments"][0]["ink_backplate"][0]["scale"], 1.08)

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
                            "tint_texture": True,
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
                            "material_overrides": {
                                "Briar": {
                                    "rgba": [0.22, 0.09, 0.04],
                                    "metallic": 0.0,
                                    "roughness": 0.65,
                                },
                                "GoldBand": {"rgba": [0.92, 0.70, 0.18, 1.0]},
                            },
                        },
                        {
                            "name": "Earrings",
                            "type": "earrings",
                            "drops": [
                                {
                                    "offset": [0.075, 0.0, -0.015],
                                    "radius": 0.008,
                                    "shape": "coin",
                                    "rgba": [0.92, 0.68, 0.16],
                                },
                                {
                                    "offset": [0.075, -0.012, -0.025],
                                    "radius": 0.005,
                                    "shape": "teardrop",
                                    "rgba": [0.58, 0.04, 0.04, 1.0],
                                    "metallic": 0.05,
                                    "roughness": 0.18,
                                    "hook_length": 0.0,
                                },
                            ],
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
        self.assertFalse(w["clothes"][0]["tint_texture"])
        self.assertEqual(w["clothes"][1]["layer"], "base_body")
        self.assertTrue(w["clothes"][1]["tint_texture"])

        by_name = {att["name"]: att for att in w["attachments"]}
        self.assertEqual(by_name["Hat"]["bone"], "head")
        self.assertEqual(by_name["Hat"]["layer"], "headgear")
        self.assertEqual(by_name["Hat"]["brim_radius"], 0.22)
        self.assertEqual(by_name["Cloak"]["bone"], "spine01")
        self.assertEqual(by_name["Cloak"]["layer"], "outerwear")
        self.assertTrue(by_name["Cloak"]["hood"])
        self.assertFalse(by_name["Cloak"]["hood_up"])
        self.assertIsNone(by_name["Cloak"]["hood_clearance"])
        self.assertIsNone(by_name["Cloak"]["hood_overhang"])
        self.assertTrue(by_name["Cloak"]["wrap_front"])
        self.assertEqual(by_name["Cloak"]["yoke_depth"], 0.19)
        self.assertEqual(by_name["Cloak"]["shoulder_drop"], 0.095)
        self.assertEqual(by_name["Cloak"]["fold_amplitude"], 0.016)
        self.assertIsNone(by_name["Cloak"]["clasp_rgba"])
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
        self.assertEqual(
            by_name["Pipe"]["material_overrides"]["Briar"],
            {"rgba": [0.22, 0.09, 0.04, 1.0], "metallic": 0.0, "roughness": 0.65},
        )
        self.assertEqual(
            by_name["Pipe"]["material_overrides"]["GoldBand"],
            {"rgba": [0.92, 0.70, 0.18, 1.0]},
        )

        ear = by_name["Earrings"]
        self.assertEqual(ear["bone"], "head")
        self.assertEqual(ear["layer"], "props")
        self.assertTrue(ear["mirror"])
        self.assertEqual(len(ear["drops"]), 2)
        self.assertAlmostEqual(ear["drops"][0]["thickness"], 0.008 * 0.35, places=6)
        self.assertEqual(ear["drops"][0]["rgba"], [0.92, 0.68, 0.16, 1.0])
        self.assertEqual(ear["drops"][0]["metallic"], 0.22)
        self.assertEqual(ear["drops"][0]["roughness"], 0.32)
        self.assertEqual(ear["drops"][0]["hook_length"], 0.008)
        self.assertEqual(ear["drops"][0]["hook_rgba"], [0.92, 0.68, 0.16, 1.0])
        self.assertEqual(ear["drops"][1]["hook_length"], 0.0)
        self.assertEqual(ear["drops"][1]["metallic"], 0.05)
        self.assertEqual(ear["drops"][1]["roughness"], 0.18)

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
            [{"asset": "shirt", "rgba": [0.5, 0.5, 0.5, 1.0], "tint_texture": 1}],
            [{"asset": "shirt", "rgba": [0.5, 0.5, 0.5, 1.0], "tint_texture": "yes"}],
            [{"asset": "shirt", "rgba": [0.5, 0.5, 0.5, 1.0], "tint_texture": None}],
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
            [{"name": "c", "type": "cloak", "hood_up": "yes", "rgba": [1, 1, 1, 1]}],
            [{"name": "c", "type": "cloak", "hood_up": 1, "hood": True, "rgba": [1, 1, 1, 1]}],
            [{"name": "c", "type": "cloak", "hood_up": True, "rgba": [1, 1, 1, 1]}],
            [{"name": "c", "type": "cloak", "hood": False, "hood_up": True, "rgba": [1, 1, 1, 1]}],
            [{"name": "c", "type": "cloak", "hood": True, "hood_clearance": 0.032, "rgba": [1, 1, 1, 1]}],
            [{"name": "c", "type": "cloak", "hood": True, "hood_overhang": 0.035, "rgba": [1, 1, 1, 1]}],
            [{"name": "c", "type": "cloak", "hood": True, "hood_up": True, "hood_clearance": 0.014, "rgba": [1, 1, 1, 1]}],
            [{"name": "c", "type": "cloak", "hood": True, "hood_up": True, "hood_clearance": 0.081, "rgba": [1, 1, 1, 1]}],
            [{"name": "c", "type": "cloak", "hood": True, "hood_up": True, "hood_clearance": True, "rgba": [1, 1, 1, 1]}],
            [{"name": "c", "type": "cloak", "hood": True, "hood_up": True, "hood_clearance": float("nan"), "rgba": [1, 1, 1, 1]}],
            [{"name": "c", "type": "cloak", "hood": True, "hood_up": True, "hood_overhang": -0.001, "rgba": [1, 1, 1, 1]}],
            [{"name": "c", "type": "cloak", "hood": True, "hood_up": True, "hood_overhang": 0.091, "rgba": [1, 1, 1, 1]}],
            [{"name": "c", "type": "cloak", "hood": True, "hood_up": True, "hood_overhang": True, "rgba": [1, 1, 1, 1]}],
            [{"name": "c", "type": "cloak", "hood": True, "hood_up": True, "hood_overhang": float("inf"), "rgba": [1, 1, 1, 1]}],
            [{"name": "c", "type": "cloak", "wrap_front": 1, "rgba": [1, 1, 1, 1]}],
            [{"name": "c", "type": "cloak", "yoke_depth": 0.19, "rgba": [1, 1, 1, 1]}],
            [{"name": "c", "type": "cloak", "wrap_front": False, "yoke_depth": 0.19, "rgba": [1, 1, 1, 1]}],
            [{"name": "c", "type": "cloak", "clasp_rgba": [0.8, 0.6, 0.2], "rgba": [1, 1, 1, 1]}],
            [{"name": "c", "type": "cloak", "wrap_front": False, "clasp_rgba": [0.8, 0.6, 0.2], "rgba": [1, 1, 1, 1]}],
            [{"name": "c", "type": "cloak", "wrap_front": True, "yoke_depth": 0.07, "rgba": [1, 1, 1, 1]}],
            [{"name": "c", "type": "cloak", "wrap_front": True, "yoke_depth": 0.36, "rgba": [1, 1, 1, 1]}],
            [{"name": "c", "type": "cloak", "wrap_front": True, "yoke_depth": float("nan"), "rgba": [1, 1, 1, 1]}],
            [{"name": "c", "type": "cloak", "wrap_front": True, "yoke_depth": float("inf"), "rgba": [1, 1, 1, 1]}],
            [{"name": "c", "type": "cloak", "wrap_front": True, "yoke_depth": True, "rgba": [1, 1, 1, 1]}],
            [{"name": "c", "type": "cloak", "shoulder_drop": 0.095, "rgba": [1, 1, 1, 1]}],
            [{"name": "c", "type": "cloak", "wrap_front": False, "shoulder_drop": 0.095, "rgba": [1, 1, 1, 1]}],
            [{"name": "c", "type": "cloak", "wrap_front": True, "shoulder_drop": 0.0, "rgba": [1, 1, 1, 1]}],
            [{"name": "c", "type": "cloak", "wrap_front": True, "shoulder_drop": 0.26, "rgba": [1, 1, 1, 1]}],
            [{"name": "c", "type": "cloak", "wrap_front": True, "shoulder_drop": True, "rgba": [1, 1, 1, 1]}],
            [{"name": "c", "type": "cloak", "wrap_front": True, "shoulder_drop": float("nan"), "rgba": [1, 1, 1, 1]}],
            [{"name": "c", "type": "cloak", "fold_amplitude": 0.008, "rgba": [1, 1, 1, 1]}],
            [{"name": "c", "type": "cloak", "wrap_front": True, "fold_amplitude": -0.001, "rgba": [1, 1, 1, 1]}],
            [{"name": "c", "type": "cloak", "wrap_front": True, "fold_amplitude": 0.06, "rgba": [1, 1, 1, 1]}],
            [{"name": "c", "type": "cloak", "wrap_front": True, "clasp_rgba": [1.0, 0.5], "rgba": [1, 1, 1, 1]}],
            [{"name": "c", "type": "cloak", "wrap_front": True, "clasp_rgba": [1.5, 0.0, 0.0], "rgba": [1, 1, 1, 1]}],
            [{"name": "c", "type": "cloak", "wrap_front": True, "clasp_rgba": "gold", "rgba": [1, 1, 1, 1]}],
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
            [{"name": "p", "type": "blend", "blend_path": "a.blend", "material_overrides": []}],
            [{"name": "p", "type": "blend", "blend_path": "a.blend", "rgba": [1, 1, 1, 1], "material_overrides": {"Gold": {"rgba": [1, 0, 0, 1]}}}],
            [{"name": "p", "type": "blend", "blend_path": "a.blend", "material_overrides": {"Gold": {"rgba": [1, 0, 0, 1]}, " gold ": {"rgba": [0, 1, 0, 1]}}}],
            [{"name": "p", "type": "blend", "blend_path": "a.blend", "material_overrides": {"": {"rgba": [1, 1, 1, 1]}}}],
            [{"name": "p", "type": "blend", "blend_path": "a.blend", "material_overrides": {"Gold": {}}}],
            [{"name": "p", "type": "blend", "blend_path": "a.blend", "material_overrides": {"Gold": {"rgba": [1, 1, 1, 1], "metallic": 1.2}}}],
            [{"name": "p", "type": "blend", "blend_path": "a.blend", "material_overrides": {"Gold": {"rgba": [1, 1, 1, 1], "roughness": -0.1}}}],
            [{"name": "p", "type": "blend", "blend_path": "a.blend", "material_overrides": {"Gold": {"rgba": [1, 1, 1, 1], "metallic": True}}}],
            [{"name": "e", "type": "earrings", "drops": []}],
            [{"name": "e", "type": "earrings", "mirror": "yes", "drops": [{"offset": [0.07, 0, 0], "radius": 0.008, "shape": "coin", "rgba": [1, 1, 1, 1]}]}],
            [{"name": "e", "type": "earrings", "drops": [{"offset": [0.07, 0], "radius": 0.008, "shape": "coin", "rgba": [1, 1, 1, 1]}]}],
            [{"name": "e", "type": "earrings", "drops": [{"offset": [0.07, 0, 0], "radius": 0.001, "shape": "coin", "rgba": [1, 1, 1, 1]}]}],
            [{"name": "e", "type": "earrings", "drops": [{"offset": [0.07, 0, 0], "radius": 0.06, "shape": "coin", "rgba": [1, 1, 1, 1]}]}],
            [{"name": "e", "type": "earrings", "drops": [{"offset": [0.07, 0, 0], "radius": 0.008, "thickness": 0.0005, "shape": "coin", "rgba": [1, 1, 1, 1]}]}],
            [{"name": "e", "type": "earrings", "drops": [{"offset": [0.07, 0, 0], "radius": 0.008, "thickness": 0.03, "shape": "coin", "rgba": [1, 1, 1, 1]}]}],
            [{"name": "e", "type": "earrings", "drops": [{"offset": [0.07, 0, 0], "radius": 0.008, "shape": "cube", "rgba": [1, 1, 1, 1]}]}],
            [{"name": "e", "type": "earrings", "drops": [{"offset": [0.07, 0, 0], "radius": 0.008, "shape": "coin", "rgba": [1, 1]}]}],
            [{"name": "e", "type": "earrings", "drops": [{"offset": [0.07, 0, 0], "radius": 0.008, "shape": "coin", "rgba": [1, 1, 1, 1], "metallic": 1.1}]}],
            [{"name": "e", "type": "earrings", "drops": [{"offset": [0.07, 0, 0], "radius": 0.008, "shape": "coin", "rgba": [1, 1, 1, 1], "roughness": -0.1}]}],
            [{"name": "e", "type": "earrings", "drops": [{"offset": [0.07, 0, 0], "radius": 0.008, "shape": "coin", "rgba": [1, 1, 1, 1], "hook_length": 0.05}]}],
            [{"name": "e", "type": "earrings", "drops": [{"offset": [0.07, 0, 0], "radius": 0.008, "shape": "coin", "rgba": [1, 1, 1, 1], "hook_rgba": [1, 2, 0, 1]}]}],
            [{"name": "p", "type": "blend", "blend_path": "a.blend", "ink_backplate": []}],
            [{"name": "p", "type": "blend", "blend_path": "a.blend", "ink_backplate": "bad"}],
            [{"name": "p", "type": "blend", "blend_path": "a.blend", "ink_backplate": {"unknown_key": 1}}],
            [{"name": "p", "type": "blend", "blend_path": "a.blend", "ink_backplate": {"target_mesh": ""}}],
            [{"name": "p", "type": "blend", "blend_path": "a.blend", "ink_backplate": {"scale": 1.0}}],
            [{"name": "p", "type": "blend", "blend_path": "a.blend", "ink_backplate": {"scale": 1.55}}],
            [{"name": "p", "type": "blend", "blend_path": "a.blend", "ink_backplate": {"scale": True}}],
            [{"name": "p", "type": "blend", "blend_path": "a.blend", "ink_backplate": {"recess_m": -0.001}}],
            [{"name": "p", "type": "blend", "blend_path": "a.blend", "ink_backplate": {"recess_m": 0.06}}],
            [{"name": "p", "type": "blend", "blend_path": "a.blend", "ink_backplate": {"lift_m": -0.025}}],
            [{"name": "p", "type": "blend", "blend_path": "a.blend", "ink_backplate": {"lift_m": 0.06}}],
            [{"name": "p", "type": "blend", "blend_path": "a.blend", "ink_backplate": {"solid_disc_radius": -0.01}}],
            [{"name": "p", "type": "blend", "blend_path": "a.blend", "ink_backplate": {"solid_disc_radius": 0.3}}],
            [{"name": "p", "type": "blend", "blend_path": "a.blend", "ink_backplate": {"front_axis": [0.0, 0.0, 0.0]}}],
            [{"name": "p", "type": "blend", "blend_path": "a.blend", "ink_backplate": {"front_axis": [0.0, -1.0]}}],
            [{"name": "p", "type": "blend", "blend_path": "a.blend", "ink_backplate": {"name_suffix": "../escape"}}],
        ]
        for bad_atts in bad_attachment_lists:
            with self.assertRaises(ValueError):
                hero_rigs.validate_hero_spec(
                    _minimal_spec(Wulfric=_minimal_hero(attachments=bad_atts))
                )


    def test_earrings_validation_boundary_and_defaults(self):
        spec = hero_rigs.validate_hero_spec(
            _minimal_spec(
                Ru=_minimal_hero(
                    attachments=[
                        {
                            "name": "RuEarrings",
                            "type": "earrings",
                            "bone": "head",
                            "layer": "headgear",
                            "mirror": False,
                            "drops": [
                                {
                                    "offset": [0.072, -0.004, -0.02],
                                    "radius": 0.0012,
                                    "shape": "coin",
                                    "rgba": [0.95, 0.72, 0.18, 1.0],
                                }
                            ],
                        }
                    ]
                )
            )
        )
        ear = spec["heroes"]["Ru"]["attachments"][0]
        self.assertFalse(ear["mirror"])
        self.assertEqual(ear["layer"], "headgear")
        # Tiny radius clamps default thickness strictly above 0.0005 so spec remains idempotent
        self.assertGreater(ear["drops"][0]["thickness"], 0.0005)
        self.assertEqual(hero_rigs.validate_hero_spec(spec), spec)

    def test_ink_backplate_validation_dict_and_list_without_blender(self):
        single = hero_rigs.validate_hero_spec(
            _minimal_spec(
                Garrik=_minimal_hero(
                    attachments=[
                        {
                            "name": "StrapCog",
                            "type": "blend",
                            "blend_path": "props/cog.blend",
                            "ink_backplate": {
                                "solid_disc_radius": 0.012,
                                "front_axis": [0.0, -2.0, 0.0],
                            },
                        }
                    ]
                )
            )
        )["heroes"]["Garrik"]["attachments"][0]
        self.assertEqual(
            single["ink_backplate"],
            [
                {
                    "scale": 1.08,
                    "recess_m": 0.0014,
                    "lift_m": 0.0018,
                    "solid_disc_radius": 0.012,
                    "front_axis": [0.0, -1.0, 0.0],
                    "name_suffix": "_InkBackplate",
                }
            ],
        )

        multi = hero_rigs.validate_hero_spec(
            _minimal_spec(
                Krustus=_minimal_hero(
                    attachments=[
                        {
                            "name": "HatCluster",
                            "type": "blend",
                            "blend_path": "props/hat_cluster.blend",
                            "ink_backplate": [
                                {"target_mesh": "Tooth", "scale": 1.10},
                                {
                                    "target_mesh": "TreeCharm",
                                    "scale": 1.12,
                                    "recess_m": 0.0016,
                                    "lift_m": 0.0020,
                                    "solid_disc_radius": 0.008,
                                    "name_suffix": "_Rim",
                                },
                            ],
                        }
                    ]
                )
            )
        )["heroes"]["Krustus"]["attachments"][0]
        self.assertEqual(len(multi["ink_backplate"]), 2)
        self.assertEqual(multi["ink_backplate"][0]["target_mesh"], "Tooth")
        self.assertEqual(multi["ink_backplate"][0]["scale"], 1.10)
        self.assertEqual(multi["ink_backplate"][1]["target_mesh"], "TreeCharm")
        self.assertEqual(multi["ink_backplate"][1]["name_suffix"], "_Rim")
        self.assertEqual(multi["ink_backplate"][1]["solid_disc_radius"], 0.008)

    def test_new_attachments_and_options_validation_and_defaults(self):
        spec = hero_rigs.validate_hero_spec(
            _minimal_spec(
                Aethelgard=_minimal_hero(
                    hair={"asset": "bob01", "rgba": [0.15, 0.1, 0.08, 1.0], "tuck_ears": True},
                    attachments=[
                        {
                            "name": "BlackHat",
                            "type": "blend",
                            "blend_path": "props/hat.blend",
                            "smooth_shading": True,
                        },
                        {
                            "name": "CrimsonScarf",
                            "type": "scarf",
                            "rgba": [0.48, 0.05, 0.06, 1.0],
                            "trim_rgba": [0.85, 0.65, 0.15],
                            "tail_length": 0.55,
                        },
                        {
                            "name": "GoldBangles",
                            "type": "cuffs",
                            "rgba": [0.92, 0.70, 0.18],
                            "metallic": 0.22,
                        },
                        {
                            "name": "SingleBracer",
                            "type": "cuffs",
                            "mirror": False,
                            "side": "L",
                            "count": 1,
                            "start_frac": 0.60,
                            "end_frac": 0.60,
                            "band_width": 0.11,
                            "rgba": [0.22, 0.12, 0.06, 1.0],
                        },
                        {
                            "name": "LeatherHarness",
                            "type": "harness",
                            "pouch_side": "R",
                            "rgba": [0.20, 0.10, 0.05],
                        },
                        {
                            "name": "CoinTrim",
                            "type": "bodice_ornaments",
                            "rows": [
                                {"z_offset": 0.05, "accent_every": 3},
                                {
                                    "z_offset": -0.10,
                                    "sag": 0.04,
                                    "y_front": -0.16,
                                    "x_span": 0.12,
                                    "count": 11,
                                    "radius": 0.01,
                                    "accent_every": 0,
                                },
                            ],
                            "rgba": [0.92, 0.70, 0.18, 1.0],
                        },
                        {
                            "name": "QuiverAndBow",
                            "type": "archery_carry",
                            "quiver_rgba": [0.22, 0.11, 0.06],
                            "bow_rgba": [0.35, 0.20, 0.09],
                        },
                    ],
                ),
                BareHair=_minimal_hero(
                    hair={"asset": "bob01", "rgba": [0.15, 0.1, 0.08, 1.0]},
                    attachments=[
                        {
                            "name": "PlainBlend",
                            "type": "blend",
                            "blend_path": "props/a.blend",
                        },
                        {
                            "name": "PlainScarf",
                            "type": "scarf",
                            "rgba": [0.4, 0.1, 0.1, 1.0],
                        },
                    ],
                ),
            )
        )
        h = spec["heroes"]["Aethelgard"]
        self.assertTrue(h["hair"]["tuck_ears"])
        self.assertFalse(h["hair"]["sweep_back"])
        self.assertFalse(spec["heroes"]["BareHair"]["hair"]["tuck_ears"])
        self.assertFalse(spec["heroes"]["BareHair"]["hair"]["sweep_back"])

        by_name = {a["name"]: a for a in h["attachments"]}
        self.assertTrue(by_name["BlackHat"]["smooth_shading"])
        self.assertFalse(spec["heroes"]["BareHair"]["attachments"][0]["smooth_shading"])
        self.assertEqual(by_name["CrimsonScarf"]["trim_rgba"], [0.85, 0.65, 0.15, 1.0])
        self.assertEqual(by_name["CrimsonScarf"]["tail_length"], 0.55)
        self.assertEqual(spec["heroes"]["BareHair"]["attachments"][1]["tail_length"], 0.0)
        self.assertNotIn("trim_rgba", spec["heroes"]["BareHair"]["attachments"][1])

        bangles = by_name["GoldBangles"]
        self.assertEqual(bangles["layer"], "underlayer")
        self.assertEqual(bangles["bone"], "lowerarm02")
        self.assertTrue(bangles["mirror"])
        self.assertEqual(bangles["side"], "R")
        self.assertEqual(bangles["count"], 4)
        self.assertEqual(bangles["radius"], 0.030)
        self.assertEqual(bangles["band_width"], 0.007)
        self.assertEqual(bangles["start_frac"], 0.55)
        self.assertEqual(bangles["end_frac"], 0.88)
        self.assertEqual(bangles["rgba"], [0.92, 0.70, 0.18, 1.0])
        self.assertEqual(bangles["metallic"], 0.22)
        self.assertEqual(bangles["roughness"], 0.75)

        bracer = by_name["SingleBracer"]
        self.assertFalse(bracer["mirror"])
        self.assertEqual(bracer["side"], "L")
        self.assertEqual(bracer["count"], 1)

        harness = by_name["LeatherHarness"]
        self.assertEqual(harness["layer"], "outerwear")
        self.assertEqual(harness["bone"], "spine01")
        self.assertTrue(harness["cross_strap"])
        self.assertEqual(harness["strap_side"], "R")
        self.assertTrue(harness["waist_belt"])
        self.assertEqual(harness["pouch_side"], "R")
        self.assertEqual(harness["chest_depth_ratio"], 0.86)
        self.assertEqual(harness["buckle_rgba"], [0.72, 0.50, 0.14, 1.0])

        bodice = by_name["CoinTrim"]
        self.assertEqual(bodice["layer"], "props")
        self.assertEqual(bodice["bone"], "spine01")
        self.assertEqual(bodice["accent_rgba"], [0.75, 0.04, 0.06, 1.0])
        self.assertEqual(bodice["rows"][0]["count"], 9)
        self.assertEqual(bodice["rows"][0]["sag"], 0.02)
        self.assertEqual(bodice["rows"][0]["y_front"], -0.22)

        archery = by_name["QuiverAndBow"]
        self.assertEqual(archery["layer"], "props")
        self.assertEqual(archery["bone"], "spine01")
        self.assertEqual(archery["side"], "L")
        self.assertEqual(archery["quiver_length"], 0.50)
        self.assertEqual(archery["bow_length"], 1.18)
        self.assertEqual(archery["fletching_rgba"], [0.78, 0.74, 0.64, 1.0])

        # Idempotent re-validation
        self.assertEqual(hero_rigs.validate_hero_spec(spec), spec)

    def test_rejects_bad_new_attachment_and_hair_options(self):
        for bad_tuck in ("yes", 1, []):
            with self.assertRaises(ValueError):
                hero_rigs.validate_hero_spec(
                    _minimal_spec(
                        Ru=_minimal_hero(
                            hair={"asset": "bob01", "rgba": [0.1, 0.1, 0.1, 1.0], "tuck_ears": bad_tuck}
                        )
                    )
                )
            with self.assertRaises(ValueError):
                hero_rigs.validate_hero_spec(
                    _minimal_spec(
                        Ru=_minimal_hero(
                            hair={"asset": "short02", "rgba": [0.1, 0.1, 0.1, 1.0], "sweep_back": bad_tuck}
                        )
                    )
                )

        bad_atts = [
            {"name": "p", "type": "blend", "blend_path": "a.blend", "smooth_shading": "yes"},
            {"name": "s", "type": "scarf", "rgba": [1, 0, 0, 1], "tail_length": -0.1},
            {"name": "s", "type": "scarf", "rgba": [1, 0, 0, 1], "tail_length": 1.3},
            {"name": "s", "type": "scarf", "rgba": [1, 0, 0, 1], "tail_length": True},
            {"name": "s", "type": "scarf", "rgba": [1, 0, 0, 1], "trim_rgba": [1, 0]},
            {"name": "c", "type": "cuffs", "rgba": [1, 1, 1], "mirror": "yes"},
            {"name": "c", "type": "cuffs", "rgba": [1, 1, 1], "side": "M"},
            {"name": "c", "type": "cuffs", "rgba": [1, 1, 1], "count": 0},
            {"name": "c", "type": "cuffs", "rgba": [1, 1, 1], "count": 9},
            {"name": "c", "type": "cuffs", "rgba": [1, 1, 1], "count": True},
            {"name": "c", "type": "cuffs", "rgba": [1, 1, 1], "radius": 0.01},
            {"name": "c", "type": "cuffs", "rgba": [1, 1, 1], "radius": 0.09},
            {"name": "c", "type": "cuffs", "rgba": [1, 1, 1], "band_width": 0.002},
            {"name": "c", "type": "cuffs", "rgba": [1, 1, 1], "band_width": 0.15},
            {"name": "c", "type": "cuffs", "rgba": [1, 1, 1], "start_frac": 0.8, "end_frac": 0.6},
            {"name": "c", "type": "cuffs", "rgba": [1, 1, 1], "count": 2, "start_frac": 0.6, "end_frac": 0.6},
            {"name": "c", "type": "cuffs", "rgba": [1, 1, 1], "bone": "lowerarm02.R"},
            {"name": "c", "type": "cuffs", "rgba": [1, 1, 1], "bone": "lowerarm02.L"},
            {"name": "c", "type": "cuffs", "rgba": [1, 1, 1], "radius": float("nan")},
            {"name": "c", "type": "cuffs", "rgba": [1, 1, 1], "start_frac": True},
            {"name": "c", "type": "cuffs", "rgba": [1, 1, 1], "metallic": 1.1},
            {"name": "h", "type": "harness", "rgba": [0.2, 0.1, 0.1], "cross_strap": "yes"},
            {"name": "h", "type": "harness", "rgba": [0.2, 0.1, 0.1], "waist_belt": 1},
            {"name": "h", "type": "harness", "rgba": [0.2, 0.1, 0.1], "cross_strap": False, "waist_belt": False, "pouch_side": None},
            {"name": "h", "type": "harness", "rgba": [0.2, 0.1, 0.1], "strap_side": "C"},
            {"name": "h", "type": "harness", "rgba": [0.2, 0.1, 0.1], "pouch_side": "X"},
            {"name": "h", "type": "harness", "rgba": [0.2, 0.1, 0.1], "chest_radius": 0.09},
            {"name": "h", "type": "harness", "rgba": [0.2, 0.1, 0.1], "chest_radius": float("inf")},
            {"name": "h", "type": "harness", "rgba": [0.2, 0.1, 0.1], "chest_radius": True},
            {"name": "h", "type": "harness", "rgba": [0.2, 0.1, 0.1], "chest_depth_ratio": 0.40},
            {"name": "h", "type": "harness", "rgba": [0.2, 0.1, 0.1], "chest_depth_ratio": 1.21},
            {"name": "h", "type": "harness", "rgba": [0.2, 0.1, 0.1], "chest_depth_ratio": True},
            {"name": "h", "type": "harness", "rgba": [0.2, 0.1, 0.1], "chest_depth_ratio": float("nan")},
            {"name": "h", "type": "harness", "rgba": [0.2, 0.1, 0.1], "waist_radius": 0.31},
            {"name": "h", "type": "harness", "rgba": [0.2, 0.1, 0.1], "strap_width": 0.01},
            {"name": "h", "type": "harness", "rgba": [0.2, 0.1, 0.1], "belt_width": 0.11},
            {"name": "h", "type": "harness", "rgba": [0.2, 0.1, 0.1], "buckle_rgba": [2.0, 0, 0]},
            {"name": "b", "type": "bodice_ornaments", "rgba": [1, 1, 1], "rows": []},
            {"name": "b", "type": "bodice_ornaments", "rgba": [1, 1, 1], "rows": [{}]},
            {"name": "b", "type": "bodice_ornaments", "rgba": [1, 1, 1], "rows": [{"z_offset": -0.7}]},
            {"name": "b", "type": "bodice_ornaments", "rgba": [1, 1, 1], "rows": [{"z_offset": float("nan")}]},
            {"name": "b", "type": "bodice_ornaments", "rgba": [1, 1, 1], "rows": [{"z_offset": True}]},
            {"name": "b", "type": "bodice_ornaments", "rgba": [1, 1, 1], "rows": [{"z_offset": 0.0, "y_front": -0.01}]},
            {"name": "b", "type": "bodice_ornaments", "rgba": [1, 1, 1], "rows": [{"z_offset": 0.0, "y_front": -0.45}]},
            {"name": "b", "type": "bodice_ornaments", "rgba": [1, 1, 1], "rows": [{"z_offset": 0.0, "y_front": float("inf")}]},
            {"name": "b", "type": "bodice_ornaments", "rgba": [1, 1, 1], "rows": [{"z_offset": 0.0, "count": 1}]},
            {"name": "b", "type": "bodice_ornaments", "rgba": [1, 1, 1], "rows": [{"z_offset": 0.0, "accent_every": 13}]},
            {"name": "b", "type": "bodice_ornaments", "rgba": [1, 1, 1], "rows": [{"z_offset": 0.0}], "accent_rgba": [1, 2, 0]},
            {"name": "a", "type": "archery_carry", "quiver_rgba": [0.2, 0.1, 0.1], "bow_rgba": [0.3, 0.2, 0.1], "side": "M"},
            {"name": "a", "type": "archery_carry", "quiver_rgba": [0.2, 0.1, 0.1], "bow_rgba": [0.3, 0.2, 0.1], "quiver_length": 0.2},
            {"name": "a", "type": "archery_carry", "quiver_rgba": [0.2, 0.1, 0.1], "bow_rgba": [0.3, 0.2, 0.1], "quiver_length": float("nan")},
            {"name": "a", "type": "archery_carry", "quiver_rgba": [0.2, 0.1, 0.1], "bow_rgba": [0.3, 0.2, 0.1], "bow_length": True},
            {"name": "a", "type": "archery_carry", "quiver_rgba": [0.2, 0.1, 0.1], "bow_rgba": [0.3, 0.2, 0.1], "bow_length": 1.6},
            {"name": "a", "type": "archery_carry", "quiver_rgba": [0.2, 0.1, 0.1], "bow_rgba": [0.3, 0.2, 0.1], "fletching_rgba": [1, 0]},
        ]
        for att in bad_atts:
            with self.subTest(att=att):
                with self.assertRaises(ValueError):
                    hero_rigs.validate_hero_spec(
                        _minimal_spec(Ru=_minimal_hero(attachments=[att]))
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

    @unittest.skipUnless(
        _HAS_BPY and (hero_rigs.DEFAULT_MPFB_ASSETS_ROOT / "data").is_dir(),
        "requires Blender bpy and local MPFB2 assets",
    )
    def test_hero_texture_survives_relocation_without_source(self):
        bpy = _REAL_BPY
        self.addCleanup(bpy.ops.wm.read_factory_settings, use_empty=True)
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "fabric.png"
            spec = hero_rigs.validate_hero_spec(_minimal_spec(Scout=_minimal_hero()))
            matte = hero_rigs._set_matte_material

            def textured_skin(obj, name, rgba, roughness):
                mat = matte(obj, name, rgba, roughness)
                if name != "MPFB_Scout_skin":
                    return mat
                swatch = bpy.data.images.new("swatch", width=2, height=2)
                swatch.generated_color = (0.1, 0.75, 0.2, 1.0)
                swatch.save(filepath=str(source))
                tree = mat.node_tree
                color = tree.nodes["Principled BSDF"].inputs["Base Color"]
                texture = tree.nodes.new("ShaderNodeTexImage")
                texture.image = bpy.data.images.load(str(source))
                tree.links.new(texture.outputs["Color"], color)
                unused = tree.nodes.new("ShaderNodeTexImage")
                unused.image = bpy.data.images.load(str(source), check_existing=False)
                unused.image.filepath = str(root / "unconnected.png")
                return mat

            with patch.object(hero_rigs, "_set_matte_material", textured_skin):
                entry = hero_rigs.build_hero_blend("Scout", spec["heroes"]["Scout"], root / "build")
            expected = source.read_bytes()
            source.unlink()
            moved = Path(entry["blend"]).rename(root / "relocated.blend")
            bpy.ops.wm.read_factory_settings(use_empty=True)
            bpy.ops.wm.open_mainfile(filepath=str(moved), use_scripts=False)
            tree = bpy.data.objects["MPFB_Scout_body"].active_material.node_tree
            image = tree.nodes["Principled BSDF"].inputs["Base Color"].links[0].from_node.image
            self.assertIsNotNone(image.packed_file)
            self.assertEqual(bytes(image.packed_file.data), expected)
            self.assertGreater(image.pixels[1], image.pixels[0])

    @unittest.skipUnless(_HAS_BPY, "requires Blender bpy")
    def test_nested_material_requires_source_only_until_packed(self):
        bpy = _REAL_BPY
        bpy.ops.wm.read_factory_settings(use_empty=True)
        self.addCleanup(bpy.ops.wm.read_factory_settings, use_empty=True)
        bpy.ops.mesh.primitive_cube_add()
        obj = bpy.context.object
        tree = hero_rigs._set_matte_material(obj, "Cloth", (1, 1, 1, 1), 0.5).node_tree
        group = tree.nodes.new("ShaderNodeGroup")
        group.node_tree = shader = bpy.data.node_groups.new("Fabric", "ShaderNodeTree")
        shader.interface.new_socket(name="Color", in_out="OUTPUT", socket_type="NodeSocketColor")
        out = shader.nodes.new("NodeGroupOutput")
        tex = shader.nodes.new("ShaderNodeTexImage")
        shader.links.new(tex.outputs["Color"], out.inputs["Color"])
        tree.links.new(group.outputs["Color"], tree.nodes["Principled BSDF"].inputs["Base Color"])
        with TemporaryDirectory() as tmp:
            source = Path(tmp) / "cloth.png"
            bpy.data.images.new("cloth", width=2, height=2).save(filepath=str(source))
            tex.image = bpy.data.images.load(str(source))
            expected = source.read_bytes()
            source.unlink()
            with self.assertRaises(FileNotFoundError) as err:
                hero_rigs._pack_material_images(bpy.context.scene.collection)
            self.assertIn(source.name, str(err.exception))
            tex.image.pack(data=expected, data_len=len(expected))
            hero_rigs._pack_material_images(bpy.context.scene.collection)
            self.assertEqual(bytes(tex.image.packed_file.data), expected)

    def test_make_and_set_eye_material_builds_uv_iris_sclera_pupil_and_cornea(self):
        class FakeSocket:
            def __init__(self, node, name, index):
                self.node = node
                self.name = name
                self.index = index
                self.default_value = None

        class FakeSocketList(list):
            def __getitem__(self, key):
                if isinstance(key, str):
                    for item in self:
                        if item.name == key:
                            return item
                    raise KeyError(key)
                return super().__getitem__(key)

            def __contains__(self, key):
                if isinstance(key, str):
                    return any(item.name == key for item in self)
                return super().__contains__(key)

        class FakeColorRampElement:
            def __init__(self, position):
                self.position = position
                self.color = None

        class FakeColorRampElements(list):
            def new(self, position):
                elem = FakeColorRampElement(position)
                self.append(elem)
                self.sort(key=lambda e: e.position)
                return elem

            def remove(self, elem):
                super().remove(elem)

        node_socket_specs = {
            "ShaderNodeOutputMaterial": (["Surface", "Volume", "Displacement", "Thickness"], []),
            "ShaderNodeTexCoord": ([], ["Generated", "Normal", "UV", "Object", "Camera", "Window", "Reflection"]),
            "ShaderNodeSeparateXYZ": (["Vector"], ["X", "Y", "Z"]),
            "ShaderNodeMath": (["Value", "Value", "Value"], ["Value"]),
            "ShaderNodeVectorMath": (["Vector", "Vector", "Vector", "Scale"], ["Vector", "Value"]),
            "ShaderNodeMapRange": (["Value", "From Min", "From Max", "To Min", "To Max", "Steps"], ["Result"]),
            "ShaderNodeValToRGB": (["Factor"], ["Color", "Alpha"]),
            "ShaderNodeBsdfPrincipled": (["Base Color", "Roughness", "Specular IOR Level"], ["BSDF"]),
            "ShaderNodeBsdfTransparent": (["Color", "Weight"], ["BSDF"]),
            "ShaderNodeLayerWeight": (["Blend", "Normal"], ["Fresnel", "Facing"]),
            "ShaderNodeBsdfGlossy": (["Color", "Roughness"], ["BSDF"]),
            "ShaderNodeMixShader": (["Factor", "Shader", "Shader"], ["Shader"]),
        }

        class FakeNode:
            def __init__(self, node_type):
                if node_type not in node_socket_specs:
                    raise ValueError(f"Unexpected node type: {node_type}")
                in_names, out_names = node_socket_specs[node_type]
                self.type = node_type
                self.bl_idname = node_type
                self.operation = None
                self.clamp = False
                self.inputs = FakeSocketList(
                    [FakeSocket(self, sname, idx) for idx, sname in enumerate(in_names)]
                )
                self.outputs = FakeSocketList(
                    [FakeSocket(self, sname, idx) for idx, sname in enumerate(out_names)]
                )
                if node_type == "ShaderNodeValToRGB":
                    self.color_ramp = SimpleNamespace(
                        interpolation="LINEAR",
                        elements=FakeColorRampElements(
                            [FakeColorRampElement(0.0), FakeColorRampElement(1.0)]
                        ),
                    )

        class FakeNodeCollection(list):
            def new(self, node_type):
                node = FakeNode(node_type)
                self.append(node)
                return node

        class FakeLinks(list):
            def new(self, from_socket, to_socket):
                link = SimpleNamespace(from_socket=from_socket, to_socket=to_socket)
                self.append(link)
                return link

        created_mats: list[object] = []

        def new_material(name):
            nt = SimpleNamespace(nodes=FakeNodeCollection(), links=FakeLinks())
            mat = SimpleNamespace(name=name, use_nodes=False, node_tree=nt)
            created_mats.append(mat)
            return mat

        fake_bpy = SimpleNamespace(
            data=SimpleNamespace(materials=SimpleNamespace(new=new_material))
        )
        obj = SimpleNamespace(data=SimpleNamespace(materials=["OldMat"]))
        iris_rgba = [0.48, 0.03, 0.02, 1.0]

        with patch.dict(sys.modules, {"bpy": fake_bpy}):
            # high-poly cornea dome path + roughness=0.0 floor check
            mat_hi = hero_rigs._set_eye_material(
                obj, "Wulfric_eyes", iris_rgba, roughness=0.0, has_cornea_dome=True
            )
            # low-poly single-shell path
            mat_lo = hero_rigs._make_eye_material(
                "Wulfric_lowpoly_eyes", iris_rgba, roughness=0.0, has_cornea_dome=False
            )

        self.assertIs(mat_hi, created_mats[0])
        self.assertTrue(mat_hi.use_nodes)
        self.assertEqual(obj.data.materials, [mat_hi])

        nodes_hi = mat_hi.node_tree.nodes
        ramps = [n for n in nodes_hi if n.bl_idname == "ShaderNodeValToRGB"]
        self.assertEqual(len(ramps), 1)
        self.assertEqual(ramps[0].color_ramp.interpolation, "LINEAR")
        stops = [
            (round(e.position, 3), tuple(round(c, 4) for c in e.color))
            for e in ramps[0].color_ramp.elements
        ]
        self.assertEqual(
            stops,
            [
                (0.24, (0.01, 0.01, 0.01, 1.0)),
                (0.267, (0.48, 0.03, 0.02, 1.0)),
                (0.587, (0.48, 0.03, 0.02, 1.0)),
                (0.64, (0.12, 0.0075, 0.005, 1.0)),
                (0.693, (0.12, 0.0075, 0.005, 1.0)),
                (0.733, (0.76, 0.75, 0.73, 1.0)),
            ],
        )

        # Verify inner eyeball roughness/spec and cornea glossy floor (0.01 when roughness=0.0)
        bsdf_hi = next(n for n in nodes_hi if n.bl_idname == "ShaderNodeBsdfPrincipled")
        self.assertAlmostEqual(bsdf_hi.inputs["Roughness"].default_value, 0.30, places=5)
        self.assertAlmostEqual(bsdf_hi.inputs["Specular IOR Level"].default_value, 0.15, places=5)
        glossy_hi = next(n for n in nodes_hi if n.bl_idname == "ShaderNodeBsdfGlossy")
        self.assertAlmostEqual(glossy_hi.inputs["Roughness"].default_value, 0.01, places=5)

        # Verify key graph edges for high-poly
        edge_set_hi = {
            (
                lk.from_socket.node.bl_idname,
                lk.from_socket.name,
                lk.to_socket.node.bl_idname,
                lk.to_socket.name,
                lk.to_socket.index,
            )
            for lk in mat_hi.node_tree.links
        }
        self.assertIn(("ShaderNodeMapRange", "Result", "ShaderNodeValToRGB", "Factor", 0), edge_set_hi)
        self.assertIn(("ShaderNodeValToRGB", "Color", "ShaderNodeBsdfPrincipled", "Base Color", 0), edge_set_hi)
        self.assertIn(("ShaderNodeMixShader", "Shader", "ShaderNodeOutputMaterial", "Surface", 0), edge_set_hi)
        self.assertIn(("ShaderNodeBsdfPrincipled", "BSDF", "ShaderNodeMixShader", "Shader", 1), edge_set_hi)

        # Verify low-poly (has_cornea_dome=False) keeps glossy inner surface directly linked to Output
        nodes_lo = mat_lo.node_tree.nodes
        self.assertEqual([n for n in nodes_lo if n.bl_idname == "ShaderNodeMixShader"], [])
        self.assertEqual([n for n in nodes_lo if n.bl_idname == "ShaderNodeBsdfGlossy"], [])
        bsdf_lo = next(n for n in nodes_lo if n.bl_idname == "ShaderNodeBsdfPrincipled")
        self.assertAlmostEqual(bsdf_lo.inputs["Roughness"].default_value, 0.01, places=5)
        self.assertAlmostEqual(bsdf_lo.inputs["Specular IOR Level"].default_value, 0.5, places=5)
        edge_set_lo = {
            (
                lk.from_socket.node.bl_idname,
                lk.from_socket.name,
                lk.to_socket.node.bl_idname,
                lk.to_socket.name,
            )
            for lk in mat_lo.node_tree.links
        }
        self.assertIn(("ShaderNodeBsdfPrincipled", "BSDF", "ShaderNodeOutputMaterial", "Surface"), edge_set_lo)

    @unittest.skipUnless(_HAS_BPY, "requires Blender bpy")
    def test_make_eye_material_real_bpy_graph(self):
        iris_rgba = [0.48, 0.03, 0.02, 1.0]
        mat_hi = hero_rigs._make_eye_material(
            "TestRealEyeHigh", iris_rgba, roughness=0.08, has_cornea_dome=True
        )
        mat_lo = hero_rigs._make_eye_material(
            "TestRealEyeLow", iris_rgba, roughness=0.0, has_cornea_dome=False
        )
        try:
            nt_hi = mat_hi.node_tree
            self.assertEqual(
                {n.bl_idname for n in nt_hi.nodes},
                {
                    "ShaderNodeOutputMaterial",
                    "ShaderNodeTexCoord",
                    "ShaderNodeVectorMath",
                    "ShaderNodeMath",
                    "ShaderNodeMapRange",
                    "ShaderNodeValToRGB",
                    "ShaderNodeBsdfPrincipled",
                    "ShaderNodeSeparateXYZ",
                    "ShaderNodeBsdfTransparent",
                    "ShaderNodeLayerWeight",
                    "ShaderNodeBsdfAnisotropic",
                    "ShaderNodeMixShader",
                },
            )
            ramp_hi = next(n for n in nt_hi.nodes if n.bl_idname == "ShaderNodeValToRGB")
            positions = [round(e.position, 3) for e in ramp_hi.color_ramp.elements]
            self.assertEqual(positions, [0.24, 0.267, 0.587, 0.64, 0.693, 0.733])
            hi_links = {
                (lk.from_node.bl_idname, lk.from_socket.name, lk.to_node.bl_idname, lk.to_socket.name)
                for lk in nt_hi.links
            }
            self.assertIn(("ShaderNodeMapRange", "Result", "ShaderNodeValToRGB", "Factor"), hi_links)
            self.assertIn(("ShaderNodeMixShader", "Shader", "ShaderNodeOutputMaterial", "Surface"), hi_links)

            nt_lo = mat_lo.node_tree
            self.assertNotIn("ShaderNodeMixShader", {n.bl_idname for n in nt_lo.nodes})
            bsdf_lo = next(n for n in nt_lo.nodes if n.bl_idname == "ShaderNodeBsdfPrincipled")
            self.assertAlmostEqual(bsdf_lo.inputs["Roughness"].default_value, 0.01, places=5)
            self.assertAlmostEqual(bsdf_lo.inputs["Specular IOR Level"].default_value, 0.5, places=5)
            lo_links = {
                (lk.from_node.bl_idname, lk.from_socket.name, lk.to_node.bl_idname, lk.to_socket.name)
                for lk in nt_lo.links
            }
            self.assertIn(("ShaderNodeBsdfPrincipled", "BSDF", "ShaderNodeOutputMaterial", "Surface"), lo_links)
        finally:
            _REAL_BPY.data.materials.remove(mat_hi)
            _REAL_BPY.data.materials.remove(mat_lo)

    def test_build_hero_blend_dispatches_eye_shader_only_for_eyes(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            mpfb_data = root / "mpfb_data"
            for cat, stem in (
                ("eyes", "high-poly"),
                ("eyes", "low-poly"),
                ("eyebrows", "eyebrow002"),
                ("clothes", "shirt"),
            ):
                p = mpfb_data / cat / stem / f"{stem}.mhclo"
                p.parent.mkdir(parents=True)
                p.write_text(f"name {stem}\n", encoding="utf-8")

            out_dir = root / "out"
            spec = hero_rigs.validate_hero_spec(
                _minimal_spec(
                    Wulfric=_minimal_hero(
                        clothes=[
                            {
                                "asset": "shirt",
                                "rgba": [0.1, 0.1, 0.12, 1.0],
                                "roughness": 0.85,
                            }
                        ]
                    )
                )
            )["heroes"]["Wulfric"]
            spec_low = hero_rigs.validate_hero_spec(
                _minimal_spec(
                    Wulfric=_minimal_hero(
                        eyes={"asset": "low-poly", "rgba": [0.2, 0.4, 0.6, 1.0], "roughness": 0.10}
                    )
                )
            )["heroes"]["Wulfric"]

            class FakeCollectionObjects(list):
                def link(self, obj):
                    if obj not in self:
                        self.append(obj)

                def unlink(self, obj):
                    if obj in self:
                        self.remove(obj)

            class FakeCollectionChildren(list):
                def link(self, col):
                    if col not in self:
                        self.append(col)

            def make_col(name):
                col = SimpleNamespace(
                    name=name,
                    objects=FakeCollectionObjects(),
                    children=FakeCollectionChildren(),
                    hide_render=False,
                )
                return col

            class FakeObj:
                def __init__(self, name, obj_type="MESH"):
                    self.name = name
                    self.type = obj_type
                    self.parent = None
                    self.users_collection = []
                    self.modifiers = []
                    self.hide_render = False
                    self.material_slots = []
                    self.data = SimpleNamespace(bones={"head": object()}, materials=[])

            scene_col = make_col("Scene Collection")
            created_cols = []

            def new_col(name):
                col = make_col(name)
                created_cols.append(col)
                return col

            body_obj = FakeObj("body")
            rig_obj = FakeObj("rig", obj_type="ARMATURE")
            rig_obj.scale = (1.0, 1.0, 1.0)
            rig_obj.location = SimpleNamespace(z=0.0)
            part_objs = {}

            def add_mhclo_asset(mhclo_path, bm, asset_type="", subdiv_levels=0, set_up_rigging=True):
                obj = FakeObj(f"part_{asset_type}")
                part_objs[asset_type] = obj
                return obj

            def fake_save_as_mainfile(filepath):
                Path(filepath).write_bytes(b"fake-blend")

            fake_bpy = SimpleNamespace(
                ops=SimpleNamespace(
                    wm=SimpleNamespace(
                        read_factory_settings=lambda use_empty=True: None,
                        save_as_mainfile=fake_save_as_mainfile,
                    )
                ),
                context=SimpleNamespace(
                    scene=SimpleNamespace(collection=scene_col),
                    view_layer=SimpleNamespace(update=lambda: None),
                    preferences=SimpleNamespace(filepaths=SimpleNamespace(save_version=0)),
                ),
                data=SimpleNamespace(
                    collections=SimpleNamespace(new=new_col),
                    objects=[],
                ),
            )
            # Attach all_objects dynamically for mesh_count
            def actor_col_new(name):
                col = new_col(name)
                col.all_objects = [body_obj, *part_objs.values()]
                return col

            fake_bpy.data.collections.new = actor_col_new

            fake_human_service = SimpleNamespace(
                create_human=lambda **kwargs: body_obj,
                add_builtin_rig=lambda bm, name: rig_obj,
                add_mhclo_asset=add_mhclo_asset,
            )
            fake_target_service = SimpleNamespace(
                get_default_macro_info_dict=lambda: {"gender": 0.5, "age": 0.5, "race": {}},
                target_full_path=None,
            )
            fake_mpfb = SimpleNamespace(
                services=SimpleNamespace(
                    humanservice=fake_human_service,
                    targetservice=fake_target_service,
                )
            )
            fake_mpfb_services = fake_mpfb.services

            eye_calls = []
            matte_calls = []

            with (
                patch.dict(
                    sys.modules,
                    {
                        "bpy": fake_bpy,
                        "mpfb": fake_mpfb,
                        "mpfb.services": fake_mpfb_services,
                        "mpfb.services.humanservice": SimpleNamespace(HumanService=fake_human_service),
                        "mpfb.services.targetservice": SimpleNamespace(TargetService=fake_target_service),
                    },
                ),
                patch.object(hero_rigs, "init_mpfb_headless"),
                patch.object(hero_rigs, "_compute_rig_bounds", side_effect=[(0.0, 1.80)] * 4),
                patch.object(
                    hero_rigs,
                    "_set_eye_material",
                    side_effect=lambda obj, name, rgba, rough, has_cornea_dome=True: eye_calls.append(
                        (obj, name, list(rgba), rough, has_cornea_dome)
                    ),
                ),
                patch.object(
                    hero_rigs,
                    "_set_matte_material",
                    side_effect=lambda obj, name, rgba, rough: matte_calls.append(
                        (obj, name, list(rgba), rough)
                    ),
                ),
            ):
                entry = hero_rigs.build_hero_blend(
                    "Wulfric",
                    spec,
                    out_dir,
                    mpfb_data=mpfb_data,
                )
                hero_rigs.build_hero_blend(
                    "WulfricLow",
                    spec_low,
                    out_dir,
                    mpfb_data=mpfb_data,
                )

            self.assertEqual(len(eye_calls), 2)
            self.assertEqual(eye_calls[0][1:], ("MPFB_Wulfric_eyes", [0.55, 0.04, 0.03, 1.0], 0.15, True))
            self.assertEqual(eye_calls[1][1:], ("MPFB_WulfricLow_eyes", [0.2, 0.4, 0.6, 1.0], 0.10, False))

            matte_names = [c[1] for c in matte_calls]
            self.assertIn("MPFB_Wulfric_skin", matte_names)
            self.assertIn("MPFB_Wulfric_eyebrows", matte_names)
            self.assertIn("MPFB_Wulfric_clothes_0_shirt", matte_names)
            self.assertNotIn("MPFB_Wulfric_eyes", matte_names)
            self.assertTrue(Path(entry["blend"]).is_file())

    @unittest.skipUnless(_HAS_BPY, "requires Blender bpy")
    def test_build_earrings_mesh_real_bpy_mirrored_and_unmirrored(self):
        bpy = _REAL_BPY
        arm = bpy.data.armatures.new("TestEarringArm")
        rig = bpy.data.objects.new("TestEarringRig", arm)
        col = bpy.data.collections.new("TestEarringProps")
        bpy.context.scene.collection.objects.link(rig)
        bpy.context.scene.collection.children.link(col)

        created_objs = [rig]
        try:
            bpy.context.view_layer.objects.active = rig
            bpy.ops.object.mode_set(mode="EDIT")
            bone = arm.edit_bones.new("head")
            bone.head = (0.0, 0.0, 1.5)
            bone.tail = (0.0, 0.0, 1.7)
            bpy.ops.object.mode_set(mode="OBJECT")

            rig.scale = (0.8, 0.8, 0.8)
            rig.location = (0.0, 0.0, 0.1)
            bpy.context.view_layer.update()

            att = hero_rigs.validate_hero_spec(
                _minimal_spec(
                    Ru=_minimal_hero(
                        attachments=[
                            {
                                "name": "RuEarrings",
                                "type": "earrings",
                                "mirror": True,
                                "drops": [
                                    {
                                        "offset": [0.08, 0.0, -0.02],
                                        "radius": 0.008,
                                        "thickness": 0.003,
                                        "shape": "coin",
                                        "rgba": [0.92, 0.68, 0.16, 1.0],
                                        "metallic": 0.25,
                                        "roughness": 0.30,
                                        "hook_length": 0.010,
                                        "hook_rgba": [0.95, 0.75, 0.20, 1.0],
                                    },
                                    {
                                        "offset": [0.08, -0.015, -0.03],
                                        "radius": 0.005,
                                        "shape": "teardrop",
                                        "rgba": [0.62, 0.04, 0.04, 1.0],
                                        "metallic": 0.05,
                                        "roughness": 0.18,
                                        "hook_length": 0.008,
                                        "hook_rgba": [0.95, 0.75, 0.20, 1.0],
                                    },
                                ],
                            }
                        ]
                    )
                )
            )["heroes"]["Ru"]["attachments"][0]

            ear_obj = hero_rigs._build_earrings_mesh("Ru_Earrings", rig, "head", att, col)
            created_objs.append(ear_obj)

            self.assertEqual(ear_obj.type, "MESH")
            self.assertIs(ear_obj.parent, rig)
            self.assertEqual(ear_obj.parent_type, "BONE")
            self.assertEqual(ear_obj.parent_bone, "head")
            self.assertIn(ear_obj, list(col.objects))

            # Scaled world X center for offset 0.08 at rig.scale=0.8 is +/-0.064
            xs = [v.co.x for v in ear_obj.data.vertices]
            pos_xs = [x for x in xs if x > 0.03]
            neg_xs = [x for x in xs if x < -0.03]
            self.assertTrue(pos_xs and neg_xs)
            self.assertAlmostEqual(max(pos_xs), 0.064 + 0.8 * 0.005, places=4)
            self.assertAlmostEqual(min(neg_xs), -0.064 - 0.8 * 0.005, places=4)

            # Coin + hook + teardrop materials assigned to polygons
            mats = list(ear_obj.data.materials)
            self.assertEqual(len(mats), 3)
            used_slots = {p.material_index for p in ear_obj.data.polygons}
            self.assertEqual(used_slots, {0, 1, 2})

            bsdf_coin = mats[0].node_tree.nodes.get("Principled BSDF")
            self.assertAlmostEqual(bsdf_coin.inputs["Base Color"].default_value[0], 0.92, places=4)
            self.assertAlmostEqual(bsdf_coin.inputs["Metallic"].default_value, 0.25, places=4)
            self.assertAlmostEqual(bsdf_coin.inputs["Roughness"].default_value, 0.30, places=4)
            self.assertAlmostEqual(bsdf_coin.inputs["Alpha"].default_value, 1.0, places=4)

            bsdf_hook = mats[1].node_tree.nodes.get("Principled BSDF")
            self.assertAlmostEqual(bsdf_hook.inputs["Base Color"].default_value[0], 0.95, places=4)
            self.assertAlmostEqual(bsdf_hook.inputs["Base Color"].default_value[1], 0.75, places=4)
            self.assertAlmostEqual(bsdf_hook.inputs["Base Color"].default_value[2], 0.20, places=4)
            self.assertAlmostEqual(bsdf_hook.inputs["Metallic"].default_value, 0.25, places=4)
            self.assertAlmostEqual(bsdf_hook.inputs["Roughness"].default_value, 0.28, places=4)
            self.assertAlmostEqual(bsdf_hook.inputs["Alpha"].default_value, 1.0, places=4)

            bsdf_gem = mats[2].node_tree.nodes.get("Principled BSDF")
            self.assertAlmostEqual(bsdf_gem.inputs["Base Color"].default_value[0], 0.62, places=4)
            self.assertAlmostEqual(bsdf_gem.inputs["Metallic"].default_value, 0.05, places=4)
            self.assertAlmostEqual(bsdf_gem.inputs["Roughness"].default_value, 0.18, places=4)

            # Unmirrored single-side check
            att_single = dict(att, mirror=False)
            single_obj = hero_rigs._build_earrings_mesh("Ru_EarringSingle", rig, "head", att_single, col)
            created_objs.append(single_obj)
            self.assertTrue(all(v.co.x > 0.03 for v in single_obj.data.vertices))

            # Rotated rig orientation + Alpha < 1.0 check: +90 deg Z maps local +X/-X into world +Y/-Y
            rig.rotation_euler = (0.0, 0.0, math.radians(90.0))
            bpy.context.view_layer.update()
            att_rot = hero_rigs.validate_hero_spec(
                _minimal_spec(
                    Ru=_minimal_hero(
                        attachments=[
                            {
                                "name": "RuEarringsRot",
                                "type": "earrings",
                                "mirror": True,
                                "drops": [
                                    {
                                        "offset": [0.08, 0.0, -0.02],
                                        "radius": 0.008,
                                        "thickness": 0.003,
                                        "shape": "coin",
                                        "rgba": [0.5, 0.1, 0.1, 0.65],
                                        "hook_length": 0.0,
                                    }
                                ],
                            }
                        ]
                    )
                )
            )["heroes"]["Ru"]["attachments"][0]
            rot_obj = hero_rigs._build_earrings_mesh("Ru_EarringsRot", rig, "head", att_rot, col)
            created_objs.append(rot_obj)
            rot_ys = [v.co.y for v in rot_obj.data.vertices]
            rot_xs = [abs(v.co.x) for v in rot_obj.data.vertices]
            self.assertTrue(any(y > 0.05 for y in rot_ys) and any(y < -0.05 for y in rot_ys))
            # Coin disc normal rotated from world X to world Y, so X extent is now radius (0.8 * 0.008 = 0.0064)
            self.assertAlmostEqual(max(rot_xs), 0.8 * 0.008, places=4)
            bsdf_rot = rot_obj.data.materials[0].node_tree.nodes.get("Principled BSDF")
            self.assertAlmostEqual(bsdf_rot.inputs["Alpha"].default_value, 0.65, places=4)
        finally:
            for obj in created_objs:
                data = obj.data
                bpy.data.objects.remove(obj, do_unlink=True)
                if data is not None and data.users == 0:
                    if isinstance(data, bpy.types.Armature):
                        bpy.data.armatures.remove(data)
                    elif isinstance(data, bpy.types.Mesh):
                        for m in list(data.materials):
                            if m is not None and m.users <= 1:
                                bpy.data.materials.remove(m)
                        bpy.data.meshes.remove(data)
            bpy.data.collections.remove(col)

    @unittest.skipUnless(_HAS_BPY, "requires Blender bpy")
    def test_apply_blend_material_overrides_real_bpy(self):
        bpy = _REAL_BPY
        mesh = bpy.data.meshes.new("TestHornMesh")
        obj = bpy.data.objects.new("TestHorns", mesh)
        bpy.context.scene.collection.objects.link(obj)

        def _make_mat(name, rgba, metallic, roughness, *, link_color=False, link_alpha=False):
            mat = bpy.data.materials.new(name)
            if getattr(mat, "node_tree", None) is None and not getattr(mat, "use_nodes", False):
                mat.use_nodes = True
            nt = mat.node_tree
            bsdf = nt.nodes.get("Principled BSDF")
            bsdf.inputs["Base Color"].default_value = rgba
            bsdf.inputs["Metallic"].default_value = metallic
            bsdf.inputs["Roughness"].default_value = roughness
            if link_color:
                rgb_node = nt.nodes.new("ShaderNodeRGB")
                rgb_node.outputs[0].default_value = rgba
                nt.links.new(rgb_node.outputs[0], bsdf.inputs["Base Color"])
            if link_alpha:
                val_node = nt.nodes.new("ShaderNodeValue")
                val_node.outputs[0].default_value = 0.2
                nt.links.new(val_node.outputs[0], bsdf.inputs["Alpha"])
            return mat

        mat_gold = _make_mat(
            "Antique gold", (0.2, 0.2, 0.2, 1.0), 0.9, 0.8, link_color=True, link_alpha=True
        )
        mat_gold_dup = _make_mat("Antique gold.001", (0.2, 0.2, 0.2, 1.0), 0.9, 0.8)
        mat_horn = _make_mat("grooved horn", (0.5, 0.5, 0.5, 1.0), 0.5, 0.1)
        mat_other = _make_mat("Unmatched Silver", (0.7, 0.7, 0.75, 1.0), 0.85, 0.22)
        mat_diffuse = bpy.data.materials.new("NonPrincipledMat")
        if getattr(mat_diffuse, "node_tree", None) is None and not getattr(mat_diffuse, "use_nodes", False):
            mat_diffuse.use_nodes = True
        mat_diffuse.node_tree.nodes.clear()
        out_n = mat_diffuse.node_tree.nodes.new("ShaderNodeOutputMaterial")
        diff_n = mat_diffuse.node_tree.nodes.new("ShaderNodeBsdfDiffuse")
        mat_diffuse.node_tree.links.new(diff_n.outputs["BSDF"], out_n.inputs["Surface"])

        for m in (mat_gold, mat_gold_dup, mat_horn, mat_other, mat_diffuse):
            mesh.materials.append(m)

        try:
            overrides = {
                "Antique gold": {
                    "rgba": [0.92, 0.70, 0.18, 0.75],
                    "metallic": 0.20,
                    "roughness": 0.30,
                },
                "Grooved horn": {
                    "rgba": [0.04, 0.04, 0.05, 1.0],
                    "metallic": 0.0,
                    "roughness": 0.72,
                },
                "NonPrincipledMat": {
                    "rgba": [0.3, 0.4, 0.5, 1.0],
                },
                "TypoMissingMat": {
                    "rgba": [0.1, 0.2, 0.3, 1.0],
                },
            }
            with self.assertWarnsRegex(UserWarning, "TypoMissingMat"):
                updated = hero_rigs._apply_blend_material_overrides([obj], overrides)
            # NonPrincipledMat has no BSDF_PRINCIPLED node so it is not counted in updated
            self.assertEqual(updated, 3)

            for gold_mat in (mat_gold, mat_gold_dup):
                bsdf = gold_mat.node_tree.nodes.get("Principled BSDF")
                self.assertFalse(bsdf.inputs["Base Color"].is_linked)
                self.assertFalse(bsdf.inputs["Alpha"].is_linked)
                self.assertAlmostEqual(bsdf.inputs["Base Color"].default_value[0], 0.92, places=4)
                self.assertAlmostEqual(bsdf.inputs["Base Color"].default_value[1], 0.70, places=4)
                self.assertAlmostEqual(bsdf.inputs["Base Color"].default_value[2], 0.18, places=4)
                self.assertAlmostEqual(bsdf.inputs["Alpha"].default_value, 0.75, places=4)
                self.assertAlmostEqual(bsdf.inputs["Metallic"].default_value, 0.20, places=4)
                self.assertAlmostEqual(bsdf.inputs["Roughness"].default_value, 0.30, places=4)

            bsdf_horn = mat_horn.node_tree.nodes.get("Principled BSDF")
            self.assertAlmostEqual(bsdf_horn.inputs["Base Color"].default_value[0], 0.04, places=4)
            self.assertAlmostEqual(bsdf_horn.inputs["Metallic"].default_value, 0.0, places=4)
            self.assertAlmostEqual(bsdf_horn.inputs["Roughness"].default_value, 0.72, places=4)
            self.assertAlmostEqual(bsdf_horn.inputs["Alpha"].default_value, 1.0, places=4)

            bsdf_other = mat_other.node_tree.nodes.get("Principled BSDF")
            self.assertAlmostEqual(bsdf_other.inputs["Base Color"].default_value[0], 0.7, places=4)
            self.assertAlmostEqual(bsdf_other.inputs["Metallic"].default_value, 0.85, places=4)
            self.assertAlmostEqual(bsdf_other.inputs["Roughness"].default_value, 0.22, places=4)
        finally:
            bpy.data.objects.remove(obj, do_unlink=True)
            bpy.data.meshes.remove(mesh)
            for m in (mat_gold, mat_gold_dup, mat_horn, mat_other, mat_diffuse):
                bpy.data.materials.remove(m)

    def test_tuck_hair_behind_ears_pure_logic_and_dispatch(self):
        class FakeVec:
            def __init__(self, x, y, z):
                self.x = x
                self.y = y
                self.z = z

        updated = []

        class FakeHairData:
            def __init__(self, verts):
                self.vertices = verts

            def update(self):
                updated.append(True)

        head_local = (0.0, -0.04, 1.50)
        v_left_ear = SimpleNamespace(co=FakeVec(0.08, -0.03, 1.52))
        v_right_ear = SimpleNamespace(co=FakeVec(-0.08, 0.0, 1.51))
        v_falloff = SimpleNamespace(co=FakeVec(0.0465, -0.03, 1.52))  # inside ax=(0.025, 0.068) ramp
        v_top_crown = SimpleNamespace(co=FakeVec(0.08, -0.02, 1.65))  # rz > 0.135 -> untouched
        v_bangs = SimpleNamespace(co=FakeVec(0.02, -0.05, 1.52))  # abs(rx) < 0.025 -> untouched
        hair_obj = SimpleNamespace(
            data=FakeHairData([v_left_ear, v_right_ear, v_falloff, v_top_crown, v_bangs])
        )
        rig = SimpleNamespace(
            name="FakeRig",
            data=SimpleNamespace(bones={"head": SimpleNamespace(head_local=head_local)}),
        )

        moved = hero_rigs._tuck_hair_behind_ears(hair_obj, rig)
        self.assertEqual(moved, 3)
        self.assertEqual(len(updated), 1)
        self.assertAlmostEqual(v_left_ear.co.x, 0.08 - 0.016, places=6)
        self.assertAlmostEqual(v_left_ear.co.y, -0.03 + 0.038, places=6)
        self.assertAlmostEqual(v_right_ear.co.x, -0.08 + 0.016, places=6)
        self.assertAlmostEqual(v_right_ear.co.y, 0.0 + 0.038, places=6)
        falloff_dx = v_falloff.co.x - 0.0465
        falloff_dy = v_falloff.co.y - (-0.03)
        self.assertGreater(abs(falloff_dx), 0.0)
        self.assertLess(abs(falloff_dx), 0.016)
        self.assertGreater(falloff_dy, 0.0)
        self.assertLess(falloff_dy, 0.038)
        self.assertAlmostEqual(v_top_crown.co.x, 0.08, places=6)
        self.assertAlmostEqual(v_top_crown.co.y, -0.02, places=6)
        self.assertAlmostEqual(v_bangs.co.x, 0.02, places=6)
        self.assertAlmostEqual(v_bangs.co.y, -0.05, places=6)

        no_head_rig = SimpleNamespace(
            name="NoHeadRig",
            data=SimpleNamespace(bones={"spine01": SimpleNamespace(head_local=(0.0, 0.0, 1.0))}),
        )
        with self.assertRaises(ValueError):
            hero_rigs._tuck_hair_behind_ears(hair_obj, no_head_rig)

    def test_sweep_hair_off_forehead_pure_logic_and_dispatch(self):
        class FakeVec:
            def __init__(self, x, y, z):
                self.x = x
                self.y = y
                self.z = z

        updated = []

        class FakeHairData:
            def __init__(self, verts):
                self.vertices = verts

            def update(self):
                updated.append(True)

        head_local = (0.0, -0.04, 1.50)
        v_bangs = SimpleNamespace(co=FakeVec(0.01, -0.13, 1.55))
        v_side_bangs = SimpleNamespace(co=FakeVec(-0.07, -0.12, 1.56))
        v_back_hair = SimpleNamespace(co=FakeVec(0.0, 0.05, 1.55))
        v_side_ear = SimpleNamespace(co=FakeVec(0.11, -0.06, 1.53))
        hair_obj = SimpleNamespace(
            data=FakeHairData([v_bangs, v_side_bangs, v_back_hair, v_side_ear])
        )
        rig = SimpleNamespace(
            name="FakeRig",
            data=SimpleNamespace(bones={"head": SimpleNamespace(head_local=head_local)}),
        )

        moved = hero_rigs._sweep_hair_off_forehead(hair_obj, rig)
        self.assertEqual(moved, 2)
        self.assertEqual(len(updated), 1)
        self.assertGreater(v_bangs.co.y, -0.13)
        self.assertGreater(v_bangs.co.z, 1.55)
        self.assertGreater(v_side_bangs.co.y, -0.12)
        self.assertGreater(v_side_bangs.co.z, 1.56)
        self.assertAlmostEqual(v_back_hair.co.y, 0.05, places=6)
        self.assertAlmostEqual(v_back_hair.co.z, 1.55, places=6)
        self.assertAlmostEqual(v_side_ear.co.y, -0.06, places=6)
        self.assertAlmostEqual(v_side_ear.co.z, 1.53, places=6)

        no_head_rig = SimpleNamespace(
            name="NoHeadRig",
            data=SimpleNamespace(bones={"spine01": SimpleNamespace(head_local=(0.0, 0.0, 1.0))}),
        )
        with self.assertRaises(ValueError):
            hero_rigs._sweep_hair_off_forehead(hair_obj, no_head_rig)

    @unittest.skipUnless(_HAS_BPY, "requires Blender bpy")
    def test_append_blend_attachment_smooth_shading_real_bpy(self):
        bpy = _REAL_BPY
        with TemporaryDirectory() as tmp:
            blend_file = Path(tmp) / "flat_hat.blend"
            bpy.ops.wm.read_factory_settings(use_empty=True)
            bpy.ops.mesh.primitive_cube_add(size=0.2)
            cube = bpy.context.active_object
            cube.name = "FlatHatMesh"
            for p in cube.data.polygons:
                p.use_smooth = False
            bpy.ops.wm.save_as_mainfile(filepath=str(blend_file))

            bpy.ops.wm.read_factory_settings(use_empty=True)
            arm = bpy.data.armatures.new("TestHatArm")
            rig = bpy.data.objects.new("TestHatRig", arm)
            col = bpy.data.collections.new("TestHatProps")
            bpy.context.scene.collection.objects.link(rig)
            bpy.context.scene.collection.children.link(col)
            bpy.context.view_layer.objects.active = rig
            bpy.ops.object.mode_set(mode="EDIT")
            bone = arm.edit_bones.new("head")
            bone.head = (0.0, 0.0, 1.5)
            bone.tail = (0.0, 0.0, 1.7)
            bpy.ops.object.mode_set(mode="OBJECT")

            try:
                spec_smooth = hero_rigs.validate_hero_spec(
                    _minimal_spec(
                        Wulfric=_minimal_hero(
                            attachments=[
                                {
                                    "name": "SmoothHat",
                                    "type": "blend",
                                    "blend_path": "flat_hat.blend",
                                    "smooth_shading": True,
                                }
                            ]
                        )
                    )
                )["heroes"]["Wulfric"]["attachments"][0]
                objs_smooth = hero_rigs._append_blend_attachment(
                    spec_smooth, rig, "head", col, Path(tmp)
                )
                self.assertEqual(len(objs_smooth), 1)
                self.assertTrue(all(p.use_smooth for p in objs_smooth[0].data.polygons))

                spec_flat = dict(spec_smooth, name="FlatHat", smooth_shading=False)
                objs_flat = hero_rigs._append_blend_attachment(
                    spec_flat, rig, "head", col, Path(tmp)
                )
                self.assertTrue(all(not p.use_smooth for p in objs_flat[0].data.polygons))
            finally:
                bpy.ops.wm.read_factory_settings(use_empty=True)

    @unittest.skipUnless(_HAS_BPY, "requires Blender bpy")
    def test_scarf_cuffs_harness_bodice_archery_builders_real_bpy(self):
        bpy = _REAL_BPY
        bpy.ops.wm.read_factory_settings(use_empty=True)
        arm = bpy.data.armatures.new("PartyTestArm")
        rig = bpy.data.objects.new("PartyTestRig", arm)
        col = bpy.data.collections.new("PartyTestProps")
        bpy.context.scene.collection.objects.link(rig)
        bpy.context.scene.collection.children.link(col)

        bpy.context.view_layer.objects.active = rig
        bpy.ops.object.mode_set(mode="EDIT")
        bones_def = {
            "head": ((0.0, -0.04, 1.51), (0.0, -0.04, 1.66)),
            "neck01": ((0.0, -0.005, 1.41), (0.0, -0.016, 1.44)),
            "spine01": ((0.0, 0.019, 1.24), (0.0, -0.005, 1.41)),
            "spine05": ((0.0, -0.013, 0.87), (0.0, 0.025, 0.95)),
            "clavicle.R": ((-0.023, -0.022, 1.34), (-0.099, -0.022, 1.36)),
            "clavicle.L": ((0.023, -0.022, 1.34), (0.099, -0.022, 1.36)),
            "lowerarm02.R": ((-0.39, -0.10, 1.08), (-0.45, -0.18, 1.02)),
            "lowerarm02.L": ((0.39, -0.10, 1.08), (0.45, -0.18, 1.02)),
        }
        for bname, (head, tail) in bones_def.items():
            eb = arm.edit_bones.new(bname)
            eb.head = head
            eb.tail = tail
        bpy.ops.object.mode_set(mode="OBJECT")
        bpy.context.view_layer.update()

        try:
            validated = hero_rigs.validate_hero_spec(
                _minimal_spec(
                    Hero=_minimal_hero(
                        attachments=[
                            {
                                "name": "PlainScarf",
                                "type": "scarf",
                                "rgba": [0.48, 0.06, 0.07, 1.0],
                            },
                            {
                                "name": "TrimmedScarf",
                                "type": "scarf",
                                "rgba": [0.48, 0.06, 0.07, 1.0],
                                "trim_rgba": [0.88, 0.68, 0.16],
                                "tail_length": 0.55,
                            },
                            {
                                "name": "RuBangles",
                                "type": "cuffs",
                                "count": 4,
                                "band_width": 0.007,
                                "metallic": 0.22,
                                "rgba": [0.92, 0.70, 0.18],
                            },
                            {
                                "name": "LeftBracer",
                                "type": "cuffs",
                                "mirror": False,
                                "side": "L",
                                "count": 1,
                                "start_frac": 0.35,
                                "end_frac": 0.80,
                                "band_width": 0.11,
                                "rgba": [0.22, 0.12, 0.06],
                            },
                            {
                                "name": "RangerHarness",
                                "type": "harness",
                                "cross_strap": True,
                                "strap_side": "R",
                                "waist_belt": True,
                                "pouch_side": "R",
                                "rgba": [0.20, 0.10, 0.05],
                            },
                            {
                                "name": "WaistBeltOnly",
                                "type": "harness",
                                "cross_strap": False,
                                "waist_belt": True,
                                "rgba": [0.20, 0.10, 0.05],
                            },
                            {
                                "name": "RuCoins",
                                "type": "bodice_ornaments",
                                "rows": [
                                    {"z_offset": 0.02, "count": 9, "accent_every": 3},
                                ],
                                "rgba": [0.92, 0.70, 0.18],
                            },
                            {
                                "name": "UnreachableAccentCoins",
                                "type": "bodice_ornaments",
                                "rows": [
                                    {"z_offset": 0.02, "count": 2, "accent_every": 5},
                                ],
                                "rgba": [0.92, 0.70, 0.18],
                            },
                            {
                                "name": "AethelgardArchery",
                                "type": "archery_carry",
                                "side": "L",
                                "quiver_rgba": [0.24, 0.12, 0.06],
                                "bow_rgba": [0.35, 0.20, 0.09],
                            },
                        ]
                    )
                )
            )["heroes"]["Hero"]["attachments"]
            by_name = {a["name"]: a for a in validated}

            plain_scarf = hero_rigs._build_scarf_mesh(
                "Hero_PlainScarf", rig, "neck01", by_name["PlainScarf"], col
            )
            trimmed_scarf = hero_rigs._build_scarf_mesh(
                "Hero_TrimmedScarf", rig, "neck01", by_name["TrimmedScarf"], col
            )
            self.assertEqual(len(plain_scarf.data.materials), 1)
            self.assertEqual(len(trimmed_scarf.data.materials), 2)
            self.assertEqual(trimmed_scarf.data.materials[1].name, "Hero_TrimmedScarf_trim_mat")
            self.assertEqual({p.material_index for p in trimmed_scarf.data.polygons}, {0, 1})
            self.assertGreater(
                len(trimmed_scarf.data.vertices), len(plain_scarf.data.vertices)
            )
            self.assertLess(
                min(v.co.z for v in trimmed_scarf.data.vertices),
                min(v.co.z for v in plain_scarf.data.vertices) - 0.35,
            )
            self.assertEqual(trimmed_scarf.parent_bone, "neck01")
            # Draped collarbone wrap: front (-Y) dips lower than nape (+Y), ribbon taller than radial thickness
            front_ring_z = sum(
                v.co.z for v in plain_scarf.data.vertices if v.co.y < -0.08
            ) / max(1, sum(1 for v in plain_scarf.data.vertices if v.co.y < -0.08))
            nape_ring_z = sum(
                v.co.z for v in plain_scarf.data.vertices if v.co.y > 0.06
            ) / max(1, sum(1 for v in plain_scarf.data.vertices if v.co.y > 0.06))
            self.assertLess(front_ring_z, nape_ring_z - 0.035)
            side_ring_verts = [v.co for v in plain_scarf.data.vertices if v.co.x > 0.09 and abs(v.co.y) < 0.03]
            self.assertTrue(side_ring_verts)
            self.assertGreater(
                max(c.z for c in side_ring_verts) - min(c.z for c in side_ring_verts),
                (max(c.x for c in side_ring_verts) - min(c.x for c in side_ring_verts)) * 1.3,
            )

            bangles = hero_rigs._build_cuffs_mesh(
                "Hero_RuBangles", rig, by_name["RuBangles"], col
            )
            self.assertEqual(len(bangles), 2)
            self.assertEqual(bangles[0].parent_bone, "lowerarm02.R")
            self.assertEqual(bangles[1].parent_bone, "lowerarm02.L")
            self.assertGreater(len(bangles[0].data.polygons), 100)
            bracer = hero_rigs._build_cuffs_mesh(
                "Hero_LeftBracer", rig, by_name["LeftBracer"], col
            )
            self.assertEqual(len(bracer), 1)
            self.assertEqual(bracer[0].parent_bone, "lowerarm02.L")

            harness = hero_rigs._build_harness_mesh(
                "Hero_RangerHarness", rig, "spine01", by_name["RangerHarness"], col
            )
            self.assertEqual(harness.parent_bone, "spine01")
            self.assertEqual(len(harness.data.materials), 2)
            self.assertEqual({p.material_index for p in harness.data.polygons}, {0, 1})
            # Right hip pouch sits at negative X outside waist_radius
            self.assertLess(min(v.co.x for v in harness.data.vertices), -0.18)

            belt_only = hero_rigs._build_harness_mesh(
                "Hero_WaistBeltOnly", rig, "spine01", by_name["WaistBeltOnly"], col
            )
            self.assertEqual(belt_only.parent_bone, "spine05")

            bodice = hero_rigs._build_bodice_ornaments_mesh(
                "Hero_RuCoins", rig, "spine01", by_name["RuCoins"], col
            )
            self.assertEqual(bodice.parent_bone, "spine01")
            self.assertEqual(len(bodice.data.materials), 2)
            self.assertEqual({p.material_index for p in bodice.data.polygons}, {0, 1})
            self.assertTrue(all(v.co.y < 0.0 for v in bodice.data.vertices))

            unaccented = hero_rigs._build_bodice_ornaments_mesh(
                "Hero_UnreachableAccentCoins",
                rig,
                "spine01",
                by_name["UnreachableAccentCoins"],
                col,
            )
            self.assertEqual(len(unaccented.data.materials), 1)
            self.assertEqual({p.material_index for p in unaccented.data.polygons}, {0})

            archery = hero_rigs._build_archery_carry_mesh(
                "Hero_AethelgardArchery", rig, "spine01", by_name["AethelgardArchery"], col
            )
            self.assertEqual(archery.parent_bone, "spine01")
            self.assertEqual(len(archery.data.materials), 3)
            self.assertEqual({p.material_index for p in archery.data.polygons}, {0, 1, 2})
            # Behind back (+Y) and bow extends outside quiver on anatomical left (+X)
            self.assertTrue(all(v.co.y > 0.05 for v in archery.data.vertices))
            self.assertGreater(max(v.co.x for v in archery.data.vertices), 0.22)
        finally:
            bpy.ops.wm.read_factory_settings(use_empty=True)

    @unittest.skipUnless(
        _HAS_BPY and (hero_rigs.DEFAULT_MPFB_ASSETS_ROOT / "data").is_dir(),
        "requires Blender bpy and local MPFB2 assets",
    )
    def test_build_hero_blend_real_mpfb2_tuck_ears_and_new_attachments(self):
        bpy = _REAL_BPY
        with TemporaryDirectory() as tmp:
            out_dir = Path(tmp) / "out"
            spec = hero_rigs.validate_hero_spec(
                _minimal_spec(
                    Aethelgard=_minimal_hero(
                        height_meters=1.72,
                        hair={
                            "asset": "bob01",
                            "rgba": [0.16, 0.11, 0.08, 1.0],
                            "tuck_ears": True,
                        },
                        attachments=[
                            {
                                "name": "Scarf",
                                "type": "scarf",
                                "rgba": [0.48, 0.06, 0.07, 1.0],
                                "trim_rgba": [0.85, 0.65, 0.15],
                                "tail_length": 0.45,
                            },
                            {
                                "name": "Bangles",
                                "type": "cuffs",
                                "count": 4,
                                "rgba": [0.92, 0.70, 0.18],
                                "metallic": 0.22,
                            },
                            {
                                "name": "Harness",
                                "type": "harness",
                                "pouch_side": "L",
                                "rgba": [0.22, 0.12, 0.06],
                            },
                            {
                                "name": "Coins",
                                "type": "bodice_ornaments",
                                "rows": [{"z_offset": 0.02, "accent_every": 3}],
                                "rgba": [0.92, 0.70, 0.18],
                            },
                            {
                                "name": "Archery",
                                "type": "archery_carry",
                                "quiver_rgba": [0.22, 0.12, 0.06],
                                "bow_rgba": [0.35, 0.20, 0.09],
                            },
                        ],
                    )
                )
            )
            try:
                tuck_counts = []
                orig_tuck = hero_rigs._tuck_hair_behind_ears

                def spy_tuck(hair_obj, rig):
                    count = orig_tuck(hair_obj, rig)
                    tuck_counts.append(count)
                    return count

                with patch.object(hero_rigs, "_tuck_hair_behind_ears", side_effect=spy_tuck):
                    entry = hero_rigs.build_hero_blend(
                        "Aethelgard",
                        spec["heroes"]["Aethelgard"],
                        out_dir,
                    )
                self.assertTrue(Path(entry["blend"]).is_file())
                self.assertEqual(len(tuck_counts), 1)
                self.assertGreater(tuck_counts[0], 0)
                # body + eyes + eyebrows + hair + scarf + 2 cuffs + harness + coins + archery = 10
                self.assertGreaterEqual(entry["mesh_count"], 10)
            finally:
                bpy.ops.wm.read_factory_settings(use_empty=True)

    @unittest.skipUnless(
        _HAS_BPY and (hero_rigs.DEFAULT_MPFB_ASSETS_ROOT / "data").is_dir(),
        "requires Blender bpy and local MPFB2 assets",
    )
    def test_real_mpfb2_ear_tuck_edge_bound_and_zero_chest_torso_clipping(self):
        bpy = _REAL_BPY
        from mathutils import Vector
        from mathutils.bvhtree import BVHTree

        def build_world_body_bvh(body_obj):
            deps = bpy.context.evaluated_depsgraph_get()
            eval_body = body_obj.evaluated_get(deps)
            body_mesh = eval_body.to_mesh()
            try:
                bm_mw = body_obj.matrix_world
                b_verts = [bm_mw @ v.co for v in body_mesh.vertices]
                b_polys = [list(p.vertices) for p in body_mesh.polygons]
                return BVHTree.FromPolygons(b_verts, b_polys)
            finally:
                eval_body.to_mesh_clear()

        def measure_clearance(mesh_obj, body_bvh):
            mmw = mesh_obj.matrix_world
            m_verts = [mmw @ v.co for v in mesh_obj.data.vertices]
            m_polys = [list(p.vertices) for p in mesh_obj.data.polygons]
            mesh_bvh = BVHTree.FromPolygons(m_verts, m_polys)
            overlaps = len(body_bvh.overlap(mesh_bvh))
            dirs = (
                Vector((1.0, 0.0, 0.0)),
                Vector((-1.0, 0.0, 0.0)),
                Vector((0.0, 1.0, 0.0)),
                Vector((0.0, -1.0, 0.0)),
                Vector((0.0, 0.0, 1.0)),
                Vector((0.0, 0.0, -1.0)),
            )
            inside = 0
            for pt in m_verts:
                votes = 0
                for d in dirs:
                    hits = 0
                    origin = pt + d * 1e-5
                    for _ in range(32):
                        loc, _norm, _idx, _dist = body_bvh.ray_cast(origin, d)
                        if loc is None:
                            break
                        hits += 1
                        origin = loc + d * 1e-5
                    if hits % 2 == 1:
                        votes += 1
                if votes >= 4:
                    inside += 1
            return inside, overlaps

        attachment_specs = [
            {"name": "Harness", "type": "harness", "rgba": [0.22, 0.12, 0.06], "pouch_side": "R"},
            {
                "name": "HarnessL",
                "type": "harness",
                "rgba": [0.22, 0.12, 0.06],
                "strap_side": "L",
                "pouch_side": "L",
            },
            {
                "name": "BeltOnly",
                "type": "harness",
                "rgba": [0.22, 0.12, 0.06],
                "cross_strap": False,
                "waist_belt": True,
            },
            {
                "name": "StrapOnlyR",
                "type": "harness",
                "rgba": [0.22, 0.12, 0.06],
                "cross_strap": True,
                "strap_side": "R",
                "waist_belt": False,
            },
            {
                "name": "StrapOnlyL",
                "type": "harness",
                "rgba": [0.22, 0.12, 0.06],
                "cross_strap": True,
                "strap_side": "L",
                "waist_belt": False,
            },
            {
                "name": "PouchOnlyR",
                "type": "harness",
                "rgba": [0.22, 0.12, 0.06],
                "cross_strap": False,
                "waist_belt": False,
                "pouch_side": "R",
            },
            {
                "name": "PouchOnlyL",
                "type": "harness",
                "rgba": [0.22, 0.12, 0.06],
                "cross_strap": False,
                "waist_belt": False,
                "pouch_side": "L",
            },
            {
                "name": "Coins",
                "type": "bodice_ornaments",
                "rows": [{"z_offset": 0.02, "accent_every": 3}],
                "rgba": [0.92, 0.70, 0.18],
            },
        ]

        with TemporaryDirectory() as tmp:
            for gender in (0.0, 1.0):
                out_dir = Path(tmp) / f"g_{gender}"
                spec = hero_rigs.validate_hero_spec(
                    _minimal_spec(
                        ClearanceHero=_minimal_hero(
                            height_meters=1.72,
                            macro={"gender": gender},
                            hair={
                                "asset": "bob01",
                                "rgba": [0.16, 0.11, 0.08, 1.0],
                                "tuck_ears": False,
                            },
                            attachments=attachment_specs,
                        )
                    )
                )["heroes"]["ClearanceHero"]
                try:
                    hero_rigs.build_hero_blend("ClearanceHero", spec, out_dir)
                    body = bpy.data.objects["MPFB_ClearanceHero_body"]
                    body_bvh = build_world_body_bvh(body)
                    for att in attachment_specs:
                        att_name = att["name"]
                        att_obj = bpy.data.objects[f"ClearanceHero_{att_name}"]
                        inside, overlaps = measure_clearance(att_obj, body_bvh)
                        self.assertEqual(
                            inside,
                            0,
                            f"{att_name} had {inside} vertices inside bare body for gender={gender}",
                        )
                        self.assertEqual(
                            overlaps,
                            0,
                            f"{att_name} had {overlaps} BVH triangle overlaps with bare body for gender={gender}",
                        )
                    hair = bpy.data.objects["MPFB_ClearanceHero_body.bob01"]
                    rig = bpy.data.objects["MPFB_ClearanceHero"]
                    verts = hair.data.vertices
                    edges_before = [
                        (verts[e.vertices[0]].co - verts[e.vertices[1]].co).length
                        for e in hair.data.edges
                    ]
                    moved = hero_rigs._tuck_hair_behind_ears(hair, rig)
                    self.assertGreater(moved, 0)
                    edges_after = [
                        (verts[e.vertices[0]].co - verts[e.vertices[1]].co).length
                        for e in hair.data.edges
                    ]
                    max_delta = max(a - b for a, b in zip(edges_after, edges_before))
                    max_ratio = max(
                        (a / b if b > 1e-8 else 1.0)
                        for a, b in zip(edges_after, edges_before)
                    )
                    self.assertLess(max_delta, 0.015)
                    self.assertLess(max_ratio, 2.0)
                finally:
                    bpy.ops.wm.read_factory_settings(use_empty=True)

    @unittest.skipUnless(_HAS_BPY, "requires Blender bpy")
    def test_tint_existing_material_textures_fallback_when_no_tex_image(self):
        bpy = _REAL_BPY
        mesh = bpy.data.meshes.new("UntexturedMesh")
        obj = bpy.data.objects.new("UntexturedObj", mesh)
        mat = hero_rigs._make_matte_material("UntexturedMat", [0.8, 0.8, 0.8, 1.0], 0.5)
        mesh.materials.append(mat)
        try:
            self.assertFalse(
                hero_rigs._tint_existing_material_textures(
                    obj, "ReplacedMat", [0.2, 0.3, 0.4, 1.0], 0.6
                )
            )
            empty_mesh = bpy.data.meshes.new("NoMatMesh")
            empty_obj = bpy.data.objects.new("NoMatObj", empty_mesh)
            self.assertFalse(
                hero_rigs._tint_existing_material_textures(
                    empty_obj, "ReplacedMat", [0.2, 0.3, 0.4, 1.0], 0.6
                )
            )
            bpy.data.objects.remove(empty_obj, do_unlink=True)
            bpy.data.meshes.remove(empty_mesh)
        finally:
            bpy.data.objects.remove(obj, do_unlink=True)
            bpy.data.meshes.remove(mesh)
            bpy.data.materials.remove(mat)

    @unittest.skipUnless(_HAS_BPY, "requires Blender bpy")
    def test_tint_existing_material_textures_preserves_normal_and_alpha_links(self):
        bpy = _REAL_BPY
        mesh = bpy.data.meshes.new("NormMesh")
        obj = bpy.data.objects.new("NormObj", mesh)
        mat = bpy.data.materials.new("NormMat")
        mat.use_nodes = True
        nt = mat.node_tree
        bsdf = nt.nodes.get("Principled BSDF")

        diff_img = bpy.data.images.new("DiffImg", width=2, height=2)
        bump_img = bpy.data.images.new("BumpImg", width=2, height=2)
        diff_tex = nt.nodes.new("ShaderNodeTexImage")
        diff_tex.image = diff_img
        bump_tex = nt.nodes.new("ShaderNodeTexImage")
        bump_tex.image = bump_img
        bump_node = nt.nodes.new("ShaderNodeBump")

        nt.links.new(diff_tex.outputs["Color"], bsdf.inputs["Base Color"])
        nt.links.new(diff_tex.outputs["Alpha"], bsdf.inputs["Alpha"])
        nt.links.new(bump_tex.outputs["Color"], bump_node.inputs["Height"])
        nt.links.new(bump_node.outputs["Normal"], bsdf.inputs["Normal"])
        mesh.materials.append(mat)

        tint = [0.3, 0.4, 0.5, 1.0]
        try:
            self.assertTrue(
                hero_rigs._tint_existing_material_textures(obj, "TintedNormMat", tint, 0.62)
            )
            normal_links = [lk for lk in nt.links if lk.to_socket == bsdf.inputs["Normal"]]
            alpha_links = [lk for lk in nt.links if lk.to_socket == bsdf.inputs["Alpha"]]
            self.assertEqual(len(normal_links), 1)
            self.assertEqual(normal_links[0].from_node, bump_node)
            self.assertEqual(len(alpha_links), 1)
            self.assertEqual(alpha_links[0].from_node, diff_tex)

            base_links = [lk for lk in nt.links if lk.to_socket == bsdf.inputs["Base Color"]]
            self.assertEqual(len(base_links), 1)
            mix_node = base_links[0].from_node
            self.assertEqual(mix_node.type, "MIX")
            self.assertEqual(base_links[0].from_socket.identifier, "Result_Color")
            a_links = [
                lk
                for lk in nt.links
                if lk.to_node == mix_node and lk.to_socket.identifier == "A_Color"
            ]
            self.assertEqual(len(a_links), 1)
            self.assertEqual(a_links[0].from_node, diff_tex)
            b_sock = next(s for s in mix_node.inputs if s.identifier == "B_Color")
            self.assertEqual([round(c, 4) for c in b_sock.default_value], tint)
        finally:
            bpy.data.objects.remove(obj, do_unlink=True)
            bpy.data.meshes.remove(mesh)
            bpy.data.materials.remove(mat)
            bpy.data.images.remove(diff_img)
            bpy.data.images.remove(bump_img)

    @unittest.skipUnless(_HAS_BPY, "requires Blender bpy")
    def test_tint_existing_material_textures_ignores_normal_only_without_copying(self):
        bpy = _REAL_BPY
        mesh_a = bpy.data.meshes.new("NormOnlyMeshA")
        mesh_b = bpy.data.meshes.new("NormOnlyMeshB")
        obj_a = bpy.data.objects.new("NormOnlyObjA", mesh_a)
        obj_b = bpy.data.objects.new("NormOnlyObjB", mesh_b)
        mat = bpy.data.materials.new("NormOnlySharedMat")
        mat.use_nodes = True
        nt = mat.node_tree
        bsdf = nt.nodes.get("Principled BSDF")

        bump_img = bpy.data.images.new("NormalOnlyImg", width=2, height=2)
        bump_tex = nt.nodes.new("ShaderNodeTexImage")
        bump_tex.image = bump_img
        norm_map = nt.nodes.new("ShaderNodeNormalMap")
        nt.links.new(bump_tex.outputs["Color"], norm_map.inputs["Color"])
        nt.links.new(norm_map.outputs["Normal"], bsdf.inputs["Normal"])

        mesh_a.materials.append(mat)
        mesh_b.materials.append(mat)
        try:
            self.assertGreater(mat.users, 1)
            self.assertFalse(
                hero_rigs._tint_existing_material_textures(
                    obj_a, "ShouldNotCopy", [0.2, 0.3, 0.4, 1.0], 0.5
                )
            )
            self.assertEqual(obj_a.data.materials[0], mat)
            self.assertEqual(mat.name, "NormOnlySharedMat")
            self.assertFalse(
                any(lk.to_socket == bsdf.inputs["Base Color"] for lk in nt.links)
            )
        finally:
            bpy.data.objects.remove(obj_a, do_unlink=True)
            bpy.data.objects.remove(obj_b, do_unlink=True)
            bpy.data.meshes.remove(mesh_a)
            bpy.data.meshes.remove(mesh_b)
            bpy.data.materials.remove(mat)
            bpy.data.images.remove(bump_img)

    @unittest.skipUnless(_HAS_BPY, "requires Blender bpy")
    def test_tint_existing_material_textures_isolates_shared_material_users(self):
        bpy = _REAL_BPY
        mesh_a = bpy.data.meshes.new("SharedMeshA")
        mesh_b = bpy.data.meshes.new("SharedMeshB")
        obj_a = bpy.data.objects.new("SharedObjA", mesh_a)
        obj_b = bpy.data.objects.new("SharedObjB", mesh_b)
        shared_mat = bpy.data.materials.new("SharedTexMat")
        shared_mat.use_nodes = True
        nt = shared_mat.node_tree
        bsdf = nt.nodes.get("Principled BSDF")

        img = bpy.data.images.new("SharedDiffImg", width=2, height=2)
        tex = nt.nodes.new("ShaderNodeTexImage")
        tex.image = img
        nt.links.new(tex.outputs["Color"], bsdf.inputs["Base Color"])

        mesh_a.materials.append(shared_mat)
        mesh_b.materials.append(shared_mat)
        copied_mat = None
        try:
            self.assertGreater(shared_mat.users, 1)
            self.assertTrue(
                hero_rigs._tint_existing_material_textures(
                    obj_a, "IsolatedTintedMat", [0.4, 0.2, 0.1, 1.0], 0.7
                )
            )
            copied_mat = obj_a.data.materials[0]
            self.assertNotEqual(copied_mat, shared_mat)
            self.assertEqual(copied_mat.name, "IsolatedTintedMat")
            self.assertEqual(obj_b.data.materials[0], shared_mat)
            self.assertEqual(shared_mat.name, "SharedTexMat")

            orig_base_links = [
                lk for lk in shared_mat.node_tree.links if lk.to_socket == bsdf.inputs["Base Color"]
            ]
            self.assertEqual(len(orig_base_links), 1)
            self.assertEqual(orig_base_links[0].from_node, tex)
        finally:
            bpy.data.objects.remove(obj_a, do_unlink=True)
            bpy.data.objects.remove(obj_b, do_unlink=True)
            bpy.data.meshes.remove(mesh_a)
            bpy.data.meshes.remove(mesh_b)
            if copied_mat is not None:
                bpy.data.materials.remove(copied_mat)
            bpy.data.materials.remove(shared_mat)
            bpy.data.images.remove(img)

    @unittest.skipUnless(_HAS_BPY, "requires Blender bpy")
    def test_build_cloak_wrap_front_clasp_slot_without_trim(self):
        bpy = _REAL_BPY
        arm = bpy.data.armatures.new("CloakNoTrimArm")
        rig = bpy.data.objects.new("CloakNoTrimRig", arm)
        col = bpy.data.collections.new("CloakNoTrimCol")
        bpy.context.scene.collection.objects.link(rig)
        bpy.context.scene.collection.children.link(col)
        cloak_obj = None
        try:
            bpy.context.view_layer.objects.active = rig
            bpy.ops.object.mode_set(mode="EDIT")
            spine = arm.edit_bones.new("spine01")
            spine.head = (0.0, 0.02, 1.25)
            spine.tail = (0.0, 0.0, 1.45)
            neck = arm.edit_bones.new("neck01")
            neck.head = (0.0, 0.0, 1.45)
            neck.tail = (0.0, 0.0, 1.50)
            bpy.ops.object.mode_set(mode="OBJECT")
            bpy.context.view_layer.update()

            cloak_spec = hero_rigs.validate_hero_spec(
                _minimal_spec(
                    Hero=_minimal_hero(
                        attachments=[
                            {
                                "name": "Cloak",
                                "type": "cloak",
                                "wrap_front": True,
                                "rgba": [0.12, 0.14, 0.18, 1.0],
                                "clasp_rgba": [0.80, 0.62, 0.22],
                            }
                        ]
                    )
                )
            )["heroes"]["Hero"]["attachments"][0]
            cloak_obj = hero_rigs._build_cloak_mesh(
                "Hero_Cloak", rig, "spine01", cloak_spec, col
            )
            self.assertEqual(len(cloak_obj.data.materials), 2)
            slot_counts = [
                sum(1 for p in cloak_obj.data.polygons if p.material_index == idx)
                for idx in range(2)
            ]
            self.assertGreater(slot_counts[0], 0)
            self.assertGreater(slot_counts[1], 0)
            clasp_bsdf = cloak_obj.data.materials[1].node_tree.nodes.get("Principled BSDF")
            self.assertAlmostEqual(clasp_bsdf.inputs["Metallic"].default_value, 0.35, places=4)
        finally:
            if cloak_obj is not None:
                mesh_data = cloak_obj.data
                mats = list(mesh_data.materials)
                bpy.data.objects.remove(cloak_obj, do_unlink=True)
                bpy.data.meshes.remove(mesh_data)
                for m in mats:
                    bpy.data.materials.remove(m)
            bpy.data.objects.remove(rig, do_unlink=True)
            bpy.data.armatures.remove(arm)
            bpy.data.collections.remove(col)

    @unittest.skipUnless(
        _HAS_BPY and (hero_rigs.DEFAULT_MPFB_ASSETS_ROOT / "data").is_dir(),
        "requires Blender bpy and local MPFB2 assets",
    )
    def test_real_mpfb2_cloak_wrap_front_clearance_and_tint_texture(self):
        bpy = _REAL_BPY
        from mathutils import Vector
        from mathutils.bvhtree import BVHTree

        def build_world_eval_bvh(mesh_obj):
            deps = bpy.context.evaluated_depsgraph_get()
            eval_obj = mesh_obj.evaluated_get(deps)
            eval_mesh = eval_obj.to_mesh()
            try:
                mw = mesh_obj.matrix_world
                verts = [mw @ v.co for v in eval_mesh.vertices]
                polys = [list(p.vertices) for p in eval_mesh.polygons]
                return BVHTree.FromPolygons(verts, polys), verts
            finally:
                eval_obj.to_mesh_clear()

        def measure_clearance(mesh_obj, target_bvh):
            mesh_bvh, m_verts = build_world_eval_bvh(mesh_obj)
            overlaps = len(target_bvh.overlap(mesh_bvh))
            dirs = (
                Vector((1.0, 0.0, 0.0)),
                Vector((-1.0, 0.0, 0.0)),
                Vector((0.0, 1.0, 0.0)),
                Vector((0.0, -1.0, 0.0)),
                Vector((0.0, 0.0, 1.0)),
                Vector((0.0, 0.0, -1.0)),
            )
            inside = 0
            for pt in m_verts:
                votes = 0
                for d in dirs:
                    hits = 0
                    origin = pt + d * 1e-5
                    for _ in range(32):
                        loc, _norm, _idx, _dist = target_bvh.ray_cast(origin, d)
                        if loc is None:
                            break
                        hits += 1
                        origin = loc + d * 1e-5
                    if hits % 2 == 1:
                        votes += 1
                if votes >= 4:
                    inside += 1
            return inside, overlaps

        cloak_spec = {
            "name": "Mantle",
            "type": "cloak",
            "hood": True,
            "wrap_front": True,
            "yoke_depth": 0.19,
            "rgba": [0.10, 0.12, 0.15, 1.0],
            "trim_rgba": [0.65, 0.52, 0.22, 1.0],
            "clasp_rgba": [0.78, 0.60, 0.20],
        }
        tunic_tint = [0.24, 0.26, 0.29, 1.0]

        with TemporaryDirectory() as tmp:
            for gender in (0.0, 1.0):
                out_dir = Path(tmp) / f"g_{gender}"
                spec = hero_rigs.validate_hero_spec(
                    _minimal_spec(
                        MantleHero=_minimal_hero(
                            height_meters=1.72,
                            macro={"gender": gender},
                            clothes=[
                                {
                                    "asset": "rehmanpolanski_viking_tunic",
                                    "rgba": tunic_tint,
                                    "roughness": 0.58,
                                    "displace": 0.008,
                                    "subdiv": 1,
                                    "tint_texture": True,
                                }
                            ],
                            attachments=[cloak_spec],
                        )
                    )
                )["heroes"]["MantleHero"]
                self.assertEqual(spec["attachments"][0]["clasp_rgba"], [0.78, 0.60, 0.20, 1.0])
                try:
                    hero_rigs.build_hero_blend("MantleHero", spec, out_dir)
                    body = bpy.data.objects["MPFB_MantleHero_body"]
                    tunic = bpy.data.objects["MPFB_MantleHero_body.rehmanpolanski_viking_tunic"]
                    cloak = bpy.data.objects["MantleHero_Mantle"]

                    body_bvh, _ = build_world_eval_bvh(body)
                    tunic_bvh, _ = build_world_eval_bvh(tunic)

                    b_in, b_ov = measure_clearance(cloak, body_bvh)
                    t_in, t_ov = measure_clearance(cloak, tunic_bvh)
                    self.assertEqual(b_in, 0, f"gender={gender} bare body inside={b_in}")
                    self.assertEqual(b_ov, 0, f"gender={gender} bare body overlaps={b_ov}")
                    self.assertEqual(t_in, 0, f"gender={gender} tunic inside={t_in}")
                    self.assertEqual(t_ov, 0, f"gender={gender} tunic overlaps={t_ov}")

                    # Cloak material slots: main (0), trim (1), clasp (2) with non-empty polygons
                    self.assertEqual(len(cloak.data.materials), 3)
                    slot_counts = [
                        sum(1 for p in cloak.data.polygons if p.material_index == idx)
                        for idx in range(3)
                    ]
                    self.assertTrue(
                        all(c > 0 for c in slot_counts),
                        f"gender={gender} expected non-zero polygons in all 3 slots, got {slot_counts}",
                    )
                    clasp_mat = cloak.data.materials[2]
                    clasp_bsdf = clasp_mat.node_tree.nodes.get("Principled BSDF")
                    self.assertAlmostEqual(clasp_bsdf.inputs["Metallic"].default_value, 0.35, places=4)
                    self.assertAlmostEqual(clasp_bsdf.inputs["Roughness"].default_value, 0.28, places=4)

                    # Manifoldness (0 non-manifold edges) and positive signed volume per component
                    import bmesh

                    bm_check = bmesh.new()
                    bm_check.from_mesh(cloak.data)
                    non_manifold = sum(1 for e in bm_check.edges if not e.is_manifold)
                    self.assertEqual(non_manifold, 0, f"gender={gender} non_manifold={non_manifold}")
                    bm_check.faces.ensure_lookup_table()
                    visited_faces = set()
                    comp_volumes = []
                    for f in bm_check.faces:
                        if f.index in visited_faces:
                            continue
                        stack = [f]
                        comp = []
                        visited_faces.add(f.index)
                        while stack:
                            cur = stack.pop()
                            comp.append(cur)
                            for edge in cur.edges:
                                for nf in edge.link_faces:
                                    if nf.index not in visited_faces:
                                        visited_faces.add(nf.index)
                                        stack.append(nf)
                        vol = 0.0
                        for cf in comp:
                            vs = [v.co for v in cf.verts]
                            for k in range(1, len(vs) - 1):
                                vol += vs[0].dot(vs[k].cross(vs[k + 1])) / 6.0
                        comp_volumes.append(vol)
                    bm_check.free()
                    self.assertEqual(len(comp_volumes), 3)
                    for idx, vol in enumerate(comp_volumes):
                        self.assertGreater(
                            vol, 0.0, f"gender={gender} component {idx} signed volume={vol}"
                        )

                    # Tunic texture tint graph preserved TEX_IMAGE and wired MIX(MULTIPLY)
                    tunic_mat = tunic.data.materials[0]
                    nt = tunic_mat.node_tree
                    tex_imgs = [
                        n for n in nt.nodes
                        if n.type == "TEX_IMAGE" and n.image and "TUNIC_Viking.png" in n.image.name
                    ]
                    self.assertEqual(len(tex_imgs), 1)
                    self.assertIsNotNone(tex_imgs[0].image.packed_file)
                    bsdf = nt.nodes.get("Principled BSDF")
                    self.assertAlmostEqual(bsdf.inputs["Roughness"].default_value, 0.58, places=4)
                    self.assertAlmostEqual(
                        bsdf.inputs["Specular IOR Level"].default_value, 0.25, places=4
                    )
                    base_links = [lk for lk in nt.links if lk.to_socket == bsdf.inputs["Base Color"]]
                    self.assertEqual(len(base_links), 1)
                    mix_node = base_links[0].from_node
                    self.assertEqual(mix_node.type, "MIX")
                    self.assertEqual(mix_node.data_type, "RGBA")
                    self.assertEqual(mix_node.blend_type, "MULTIPLY")
                    self.assertEqual(base_links[0].from_socket.identifier, "Result_Color")
                    a_links = [
                        lk
                        for lk in nt.links
                        if lk.to_node == mix_node and lk.to_socket.identifier == "A_Color"
                    ]
                    self.assertEqual(len(a_links), 1)
                    factor_sock = next(
                        s for s in mix_node.inputs if s.identifier == "Factor_Float"
                    )
                    self.assertAlmostEqual(factor_sock.default_value, 1.0, places=4)
                    b_sock = next(s for s in mix_node.inputs if s.identifier == "B_Color")
                    self.assertEqual([round(c, 4) for c in b_sock.default_value], tunic_tint)

                    # Sloping deltoid curve on wrap_front cloak (no flat horizontal shoulder pad)
                    neck_z = hero_rigs._bone_world_head(
                        bpy.data.objects["MPFB_MantleHero"], "neck01"
                    ).z
                    cloak_world = [
                        cloak.matrix_world @ v.co for v in cloak.data.vertices
                    ]
                    outer_side_top_z = max(
                        p.z for p in cloak_world if abs(p.x) > 0.25 and abs(p.y) < 0.08
                    )
                    inner_collar_top_z = max(
                        p.z for p in cloak_world if abs(p.x) < 0.14
                    )
                    self.assertLess(
                        outer_side_top_z,
                        inner_collar_top_z - 0.035,
                        f"gender={gender} outer shoulder ({outer_side_top_z:.3f}) should slope well below collar ({inner_collar_top_z:.3f})",
                    )
                    self.assertLess(outer_side_top_z, neck_z)
                finally:
                    bpy.ops.wm.read_factory_settings(use_empty=True)

    @unittest.skipUnless(
        _HAS_BPY and (hero_rigs.DEFAULT_MPFB_ASSETS_ROOT / "data").is_dir(),
        "requires Blender bpy and local MPFB2 assets",
    )
    def test_real_mpfb2_harness_depth_ratio_scarf_clearance_and_sweep_back(self):
        bpy = _REAL_BPY
        from mathutils import Vector
        from mathutils.bvhtree import BVHTree

        def build_world_eval_bvh(mesh_obj):
            deps = bpy.context.evaluated_depsgraph_get()
            eval_obj = mesh_obj.evaluated_get(deps)
            eval_mesh = eval_obj.to_mesh()
            try:
                mw = mesh_obj.matrix_world
                verts = [mw @ v.co for v in eval_mesh.vertices]
                polys = [list(p.vertices) for p in eval_mesh.polygons]
                return BVHTree.FromPolygons(verts, polys), verts
            finally:
                eval_obj.to_mesh_clear()

        def measure_clearance(mesh_obj, target_bvh):
            mesh_bvh, m_verts = build_world_eval_bvh(mesh_obj)
            overlaps = len(target_bvh.overlap(mesh_bvh))
            dirs = (
                Vector((1.0, 0.0, 0.0)),
                Vector((-1.0, 0.0, 0.0)),
                Vector((0.0, 1.0, 0.0)),
                Vector((0.0, -1.0, 0.0)),
                Vector((0.0, 0.0, 1.0)),
                Vector((0.0, 0.0, -1.0)),
            )
            inside = 0
            for pt in m_verts:
                votes = 0
                for d in dirs:
                    hits = 0
                    origin = pt + d * 1e-5
                    for _ in range(32):
                        loc, _norm, _idx, _dist = target_bvh.ray_cast(origin, d)
                        if loc is None:
                            break
                        hits += 1
                        origin = loc + d * 1e-5
                    if hits % 2 == 1:
                        votes += 1
                if votes >= 4:
                    inside += 1
            return inside, overlaps

        with TemporaryDirectory() as tmp:
            for gender in (0.0, 1.0):
                out_dir = Path(tmp) / f"g_{gender}"
                spec = hero_rigs.validate_hero_spec(
                    _minimal_spec(
                        PolishHero=_minimal_hero(
                            height_meters=1.72,
                            macro={"gender": gender},
                            hair={
                                "asset": "short02",
                                "rgba": [0.16, 0.11, 0.08, 1.0],
                                "sweep_back": True,
                            },
                            clothes=[
                                {
                                    "asset": "rehmanpolanski_viking_tunic",
                                    "rgba": [0.24, 0.26, 0.29, 1.0],
                                    "roughness": 0.58,
                                    "displace": 0.008,
                                    "subdiv": 1,
                                }
                            ],
                            attachments=[
                                {
                                    "name": "StrapDefault",
                                    "type": "harness",
                                    "waist_belt": False,
                                    "rgba": [0.22, 0.12, 0.06],
                                },
                                {
                                    "name": "FullHarness",
                                    "type": "harness",
                                    "waist_belt": True,
                                    "pouch_side": "R",
                                    "rgba": [0.22, 0.12, 0.06],
                                },
                                {
                                    "name": "StrapCircular",
                                    "type": "harness",
                                    "waist_belt": False,
                                    "chest_depth_ratio": 1.15,
                                    "rgba": [0.22, 0.12, 0.06],
                                },
                                {
                                    "name": "DrapedScarf",
                                    "type": "scarf",
                                    "rgba": [0.48, 0.06, 0.07, 1.0],
                                    "trim_rgba": [0.85, 0.65, 0.15],
                                    "tail_length": 0.45,
                                },
                            ],
                        )
                    )
                )["heroes"]["PolishHero"]
                try:
                    hero_rigs.build_hero_blend("PolishHero", spec, out_dir)

                    body = bpy.data.objects["MPFB_PolishHero_body"]
                    tunic = bpy.data.objects[
                        "MPFB_PolishHero_body.rehmanpolanski_viking_tunic"
                    ]
                    body_bvh, _ = build_world_eval_bvh(body)
                    tunic_bvh, _ = build_world_eval_bvh(tunic)

                    for att_name in (
                        "PolishHero_StrapDefault",
                        "PolishHero_FullHarness",
                        "PolishHero_DrapedScarf",
                    ):
                        obj = bpy.data.objects[att_name]
                        b_in, b_ov = measure_clearance(obj, body_bvh)
                        t_in, t_ov = measure_clearance(obj, tunic_bvh)
                        self.assertEqual(b_in, 0, f"gender={gender} {att_name} body inside={b_in}")
                        self.assertEqual(b_ov, 0, f"gender={gender} {att_name} body overlaps={b_ov}")
                        self.assertEqual(t_in, 0, f"gender={gender} {att_name} tunic inside={t_in}")
                        self.assertEqual(t_ov, 0, f"gender={gender} {att_name} tunic overlaps={t_ov}")

                    strap_ell = bpy.data.objects["PolishHero_StrapDefault"]
                    strap_circ = bpy.data.objects["PolishHero_StrapCircular"]
                    scarf_obj = bpy.data.objects["PolishHero_DrapedScarf"]
                    scarf_neck = hero_rigs._bone_world_head(
                        bpy.data.objects["MPFB_PolishHero"], "neck01"
                    )
                    front_ring_polys = [
                        (p.material_index, (scarf_obj.matrix_world @ p.center).z)
                        for p in scarf_obj.data.polygons
                        if (scarf_obj.matrix_world @ p.center).z > scarf_neck.z - 0.08
                        and abs((scarf_obj.matrix_world @ p.center).x - scarf_neck.x) < 0.03
                        and (scarf_obj.matrix_world @ p.center).y < scarf_neck.y - 0.06
                    ]
                    front_trim_zs = [z for mat_i, z in front_ring_polys if mat_i == 1]
                    front_main_zs = [z for mat_i, z in front_ring_polys if mat_i == 0]
                    self.assertTrue(front_trim_zs)
                    self.assertTrue(front_main_zs)
                    # Trim sits along the lower draped hem, not the outer mid-ring equator.
                    self.assertLess(
                        max(front_trim_zs),
                        0.5 * (min(front_main_zs) + max(front_main_zs)),
                    )
                    ell_world = [strap_ell.matrix_world @ v.co for v in strap_ell.data.vertices]
                    circ_world = [strap_circ.matrix_world @ v.co for v in strap_circ.data.vertices]
                    ell_x = max(p.x for p in ell_world) - min(p.x for p in ell_world)
                    ell_y = max(p.y for p in ell_world) - min(p.y for p in ell_world)
                    circ_y = max(p.y for p in circ_world) - min(p.y for p in circ_world)
                    self.assertLess(ell_y, ell_x)
                    self.assertLess(ell_y, circ_y - 0.08)

                    # Observable brow-zone clearance + edge-stretch bound vs unswept hair asset
                    hair = bpy.data.objects["MPFB_PolishHero_body.short02"]
                    eyebrows = bpy.data.objects["MPFB_PolishHero_body.eyebrow002"]
                    rig = bpy.data.objects["MPFB_PolishHero"]
                    head_world_y = hero_rigs._bone_world_head(rig, "head").y
                    eb_world_zs = [(eyebrows.matrix_world @ v.co).z for v in eyebrows.data.vertices]
                    brow_top_z = max(eb_world_zs) + 0.008
                    swept_world = [hair.matrix_world @ v.co for v in hair.data.vertices]
                    swept_brow_verts = [
                        p
                        for p in swept_world
                        if abs(p.x) < 0.055 and p.y < head_world_y - 0.04 and p.z <= brow_top_z
                    ]
                    swept_edges = [
                        (hair.data.vertices[e.vertices[0]].co - hair.data.vertices[e.vertices[1]].co).length
                        for e in hair.data.edges
                    ]

                    bpy.ops.wm.read_factory_settings(use_empty=True)
                    unswept_spec = dict(spec, hair=dict(spec["hair"], sweep_back=False), attachments=[])
                    hero_rigs.build_hero_blend("PolishHeroUnswept", unswept_spec, out_dir / "unswept")
                    unswept_hair = bpy.data.objects["MPFB_PolishHeroUnswept_body.short02"]
                    unswept_world = [
                        unswept_hair.matrix_world @ v.co for v in unswept_hair.data.vertices
                    ]
                    unswept_brow_verts = [
                        p
                        for p in unswept_world
                        if abs(p.x) < 0.055 and p.y < head_world_y - 0.04 and p.z <= brow_top_z
                    ]
                    self.assertGreater(len(unswept_brow_verts), 10)
                    self.assertEqual(len(swept_brow_verts), 0)

                    orig_edges = [
                        (
                            unswept_hair.data.vertices[e.vertices[0]].co
                            - unswept_hair.data.vertices[e.vertices[1]].co
                        ).length
                        for e in unswept_hair.data.edges
                    ]
                    max_ratio = max(
                        (a / b if b > 1e-8 else 1.0)
                        for a, b in zip(swept_edges, orig_edges)
                    )
                    self.assertLess(max_ratio, 2.2)
                finally:
                    bpy.ops.wm.read_factory_settings(use_empty=True)

    def test_cloak_hood_up_validation_and_bounds(self):
        with self.assertRaisesRegex(ValueError, "hood_up requires hood=True"):
            hero_rigs.validate_hero_spec(
                _minimal_spec(
                    Elf=_minimal_hero(
                        attachments=[
                            {
                                "name": "Cloak",
                                "type": "cloak",
                                "hood": False,
                                "hood_up": True,
                                "rgba": [0.1, 0.2, 0.1, 1.0],
                            }
                        ]
                    )
                )
            )

        spec = hero_rigs.validate_hero_spec(
            _minimal_spec(
                Elf=_minimal_hero(
                    attachments=[
                        {
                            "name": "CloakMin",
                            "type": "cloak",
                            "hood": True,
                            "hood_up": True,
                            "hood_clearance": 0.015,
                            "hood_overhang": 0.0,
                            "rgba": [0.1, 0.2, 0.1, 1.0],
                        },
                        {
                            "name": "CloakMax",
                            "type": "cloak",
                            "hood": True,
                            "hood_up": True,
                            "hood_clearance": 0.08,
                            "hood_overhang": 0.09,
                            "wrap_front": True,
                            "rgba": [0.1, 0.2, 0.1, 1.0],
                        },
                    ]
                )
            )
        )["heroes"]["Elf"]
        by_name = {att["name"]: att for att in spec["attachments"]}
        self.assertTrue(by_name["CloakMin"]["hood_up"])
        self.assertEqual(by_name["CloakMin"]["hood_clearance"], 0.015)
        self.assertEqual(by_name["CloakMin"]["hood_overhang"], 0.0)
        self.assertTrue(by_name["CloakMax"]["hood_up"])
        self.assertEqual(by_name["CloakMax"]["hood_clearance"], 0.08)
        self.assertEqual(by_name["CloakMax"]["hood_overhang"], 0.09)

    @unittest.skipUnless(
        _HAS_BPY and (hero_rigs.DEFAULT_MPFB_ASSETS_ROOT / "data").is_dir(),
        "requires Blender bpy and local MPFB2 assets",
    )
    def test_real_mpfb2_raised_hood_elf_ear_clearance(self):
        bpy = _REAL_BPY
        import bmesh
        from mathutils.bvhtree import BVHTree

        def build_world_eval_bvh(mesh_obj):
            deps = bpy.context.evaluated_depsgraph_get()
            eval_obj = mesh_obj.evaluated_get(deps)
            eval_mesh = eval_obj.to_mesh()
            try:
                mw = eval_obj.matrix_world
                verts = [mw @ v.co for v in eval_mesh.vertices]
                polys = [list(p.vertices) for p in eval_mesh.polygons]
                return BVHTree.FromPolygons(verts, polys), verts
            finally:
                eval_obj.to_mesh_clear()

        elf_targets = {
            "ears/l-ear-shape-pointed": 1.0,
            "ears/r-ear-shape-pointed": 1.0,
            "ears/l-ear-scale-incr": 1.0,
            "ears/r-ear-scale-incr": 1.0,
            "ears/l-ear-wing-incr": 1.0,
            "ears/r-ear-wing-incr": 1.0,
            "ears/l-ear-scale-depth-incr": 1.0,
            "ears/r-ear-scale-depth-incr": 1.0,
        }
        cloak_rgba = [0.10, 0.18, 0.12, 1.0]
        trim_rgba = [0.58, 0.44, 0.18, 1.0]

        with TemporaryDirectory() as tmp:
            raised_spec = hero_rigs.validate_hero_spec(
                _minimal_spec(
                    Aethel=_minimal_hero(
                        height_meters=1.70,
                        macro={"gender": 0.0, "age": 0.25},
                        targets=elf_targets,
                        hair={
                            "asset": "short02",
                            "rgba": [0.42, 0.16, 0.06, 1.0],
                            "tuck_ears": True,
                            "sweep_back": True,
                        },
                        attachments=[
                            {
                                "name": "RangerCloak",
                                "type": "cloak",
                                "hood": True,
                                "hood_up": True,
                                "wrap_front": True,
                                "rgba": cloak_rgba,
                                "trim_rgba": trim_rgba,
                            }
                        ],
                    )
                )
            )["heroes"]["Aethel"]
            try:
                hero_rigs.build_hero_blend("Aethel", raised_spec, Path(tmp) / "raised")
                rig = bpy.data.objects["MPFB_Aethel"]
                body = bpy.data.objects["MPFB_Aethel_body"]
                hair = bpy.data.objects["MPFB_Aethel_body.short02"]
                cloak = bpy.data.objects["Aethel_RangerCloak"]
                hood = bpy.data.objects["Aethel_RangerCloak_hood"]

                self.assertEqual(hood.type, "MESH")
                self.assertIs(hood.parent, rig)
                self.assertEqual(hood.parent_type, "BONE")
                self.assertEqual(hood.parent_bone, "head")
                self.assertEqual(list(hood.users_collection), list(cloak.users_collection))

                sol = next((m for m in hood.modifiers if m.type == "SOLIDIFY"), None)
                self.assertIsNotNone(sol)
                self.assertAlmostEqual(sol.thickness, 0.006, places=5)
                self.assertAlmostEqual(sol.offset, 1.0, places=5)
                self.assertEqual(sol.material_offset, 1)

                self.assertEqual(len(hood.data.materials), 3)
                outer_bsdf = hood.data.materials[0].node_tree.nodes.get("Principled BSDF")
                lining_bsdf = hood.data.materials[1].node_tree.nodes.get("Principled BSDF")
                trim_bsdf = hood.data.materials[2].node_tree.nodes.get("Principled BSDF")
                self.assertAlmostEqual(outer_bsdf.inputs["Roughness"].default_value, 0.86, places=4)
                self.assertAlmostEqual(lining_bsdf.inputs["Roughness"].default_value, 0.95, places=4)
                self.assertAlmostEqual(trim_bsdf.inputs["Roughness"].default_value, 0.82, places=4)
                for idx in range(3):
                    self.assertAlmostEqual(
                        lining_bsdf.inputs["Base Color"].default_value[idx],
                        cloak_rgba[idx] * 0.38,
                        places=4,
                    )

                body_bvh, body_verts = build_world_eval_bvh(body)
                hair_bvh, _ = build_world_eval_bvh(hair)
                hood_bvh, hood_verts = build_world_eval_bvh(hood)
                self.assertEqual(hood_bvh.overlap(body_bvh), [])
                self.assertEqual(hood_bvh.overlap(hair_bvh), [])

                deps = bpy.context.evaluated_depsgraph_get()
                eval_hood = hood.evaluated_get(deps)
                eval_mesh = eval_hood.to_mesh()
                try:
                    bm_check = bmesh.new()
                    bm_check.from_mesh(eval_mesh)
                    non_manifold = sum(1 for e in bm_check.edges if not e.is_manifold)
                    bm_check.free()
                    self.assertEqual(non_manifold, 0)
                    slot_counts = [
                        sum(1 for p in eval_mesh.polygons if p.material_index == idx)
                        for idx in range(3)
                    ]
                    self.assertTrue(all(c > 0 for c in slot_counts), f"slot_counts={slot_counts}")
                finally:
                    eval_hood.to_mesh_clear()

                neck_base = hero_rigs._bone_world_head(rig, "neck01")
                head_above = [p for p in body_verts if p.z >= neck_base.z]
                max_head_x = max(abs(p.x - neck_base.x) for p in head_above)
                ear_pts = [p for p in head_above if abs(p.x - neck_base.x) > 0.09]
                self.assertTrue(ear_pts)
                min_ear_clearance = min((hv - ev).length for ev in ear_pts for hv in hood_verts)
                self.assertGreaterEqual(min_ear_clearance, 0.025)

                ear_z_min = min(p.z for p in ear_pts) - 0.01
                ear_z_max = max(p.z for p in ear_pts) + 0.01
                hood_ear_band_x = max(
                    abs(p.x - neck_base.x) for p in hood_verts if ear_z_min <= p.z <= ear_z_max
                )
                self.assertGreaterEqual(hood_ear_band_x - max_head_x, 0.025)
                self.assertLessEqual(min(p.z for p in hood_verts), neck_base.z - 0.032)

                raised_cape_max_y = max(
                    (cloak.matrix_world @ v.co).y
                    for v in cloak.data.vertices
                    if (cloak.matrix_world @ v.co).z >= neck_base.z - 0.05
                )

                bpy.ops.wm.read_factory_settings(use_empty=True)
                lowered_spec = hero_rigs.validate_hero_spec(
                    _minimal_spec(
                        AethelLowered=_minimal_hero(
                            height_meters=1.70,
                            macro={"gender": 0.0, "age": 0.25},
                            targets=elf_targets,
                            attachments=[
                                {
                                    "name": "RangerCloak",
                                    "type": "cloak",
                                    "hood": True,
                                    "hood_up": False,
                                    "wrap_front": True,
                                    "rgba": cloak_rgba,
                                }
                            ],
                        )
                    )
                )["heroes"]["AethelLowered"]
                hero_rigs.build_hero_blend("AethelLowered", lowered_spec, Path(tmp) / "lowered")
                self.assertNotIn("AethelLowered_RangerCloak_hood", bpy.data.objects)
                lowered_cloak = bpy.data.objects["AethelLowered_RangerCloak"]
                lowered_neck_z = hero_rigs._bone_world_head(
                    bpy.data.objects["MPFB_AethelLowered"], "neck01"
                ).z
                lowered_cape_max_y = max(
                    (lowered_cloak.matrix_world @ v.co).y
                    for v in lowered_cloak.data.vertices
                    if (lowered_cloak.matrix_world @ v.co).z >= lowered_neck_z - 0.05
                )
                self.assertLess(raised_cape_max_y, lowered_cape_max_y - 0.02)
            finally:
                bpy.ops.wm.read_factory_settings(use_empty=True)

    @unittest.skipUnless(_HAS_BPY, "requires Blender bpy")
    def test_build_ink_outline_backplate_and_blend_integration_real_bpy(self):
        bpy = _REAL_BPY
        import bmesh

        with TemporaryDirectory() as tmp:
            # 1. Create a multi-mesh blend file (Tooth + TreeCharm) oriented in XZ plane (normal -Y)
            blend_file = Path(tmp) / "cluster.blend"
            bpy.ops.wm.read_factory_settings(use_empty=True)
            bpy.ops.mesh.primitive_cube_add(size=1.0, location=(0.0, 0.0, 0.0))
            tooth = bpy.context.active_object
            tooth.name = "ToothMesh"
            tooth.scale = (0.016, 0.002, 0.028)
            bpy.ops.object.transform_apply(scale=True)

            bpy.ops.mesh.primitive_cylinder_add(vertices=24, radius=0.014, depth=0.002, location=(0.03, 0.0, 0.0))
            charm = bpy.context.active_object
            charm.name = "TreeCharmMesh"
            charm.rotation_euler = (math.radians(90.0), 0.0, 0.0)
            bpy.ops.object.transform_apply(rotation=True)
            bpy.ops.wm.save_as_mainfile(filepath=str(blend_file))

            # 2. Build rig and append with per-submesh ink_backplate configs
            bpy.ops.wm.read_factory_settings(use_empty=True)
            arm = bpy.data.armatures.new("TestClusterArm")
            rig = bpy.data.objects.new("TestClusterRig", arm)
            col = bpy.data.collections.new("TestClusterProps")
            bpy.context.scene.collection.objects.link(rig)
            bpy.context.scene.collection.children.link(col)
            bpy.context.view_layer.objects.active = rig
            bpy.ops.object.mode_set(mode="EDIT")
            bone = arm.edit_bones.new("head")
            bone.head = (0.0, 0.0, 1.5)
            bone.tail = (0.0, 0.0, 1.7)
            bpy.ops.object.mode_set(mode="OBJECT")

            try:
                att_spec = hero_rigs.validate_hero_spec(
                    _minimal_spec(
                        Krustus=_minimal_hero(
                            attachments=[
                                {
                                    "name": "HatCluster",
                                    "type": "blend",
                                    "blend_path": "cluster.blend",
                                    "bone": "head",
                                    "offset": [0.0, -0.1, 0.1],
                                    "ink_backplate": [
                                        {
                                            "target_mesh": "Tooth",
                                            "scale": 1.15,
                                            "recess_m": 0.0014,
                                            "lift_m": 0.0018,
                                        },
                                        {
                                            "target_mesh": "TreeCharm",
                                            "scale": 1.10,
                                            "recess_m": 0.0015,
                                            "lift_m": 0.0020,
                                            "solid_disc_radius": 0.013,
                                            "name_suffix": "_BlackBack",
                                        },
                                    ],
                                }
                            ]
                        )
                    )
                )["heroes"]["Krustus"]["attachments"][0]

                appended = hero_rigs._append_blend_attachment(
                    att_spec, rig, "head", col, Path(tmp)
                )
                by_name = {obj.name: obj for obj in appended}
                self.assertIn("ToothMesh_InkBackplate", by_name)
                self.assertIn("TreeCharmMesh_BlackBack", by_name)

                tooth_obj = by_name["ToothMesh"]
                tooth_bp = by_name["ToothMesh_InkBackplate"]
                charm_obj = by_name["TreeCharmMesh"]
                charm_bp = by_name["TreeCharmMesh_BlackBack"]

                # Parent linkage & shadow flag
                for src, bp in ((tooth_obj, tooth_bp), (charm_obj, charm_bp)):
                    self.assertIs(bp.parent, rig)
                    self.assertEqual(bp.parent_type, "BONE")
                    self.assertEqual(bp.parent_bone, "head")
                    self.assertEqual(bp.parent_type, src.parent_type)
                    self.assertEqual(bp.parent_bone, src.parent_bone)
                    self.assertFalse(bp.visible_shadow)
                    self.assertEqual(list(bp.users_collection), list(src.users_collection))

                    # Jet-black matte material check
                    self.assertEqual(len(bp.data.materials), 1)
                    bsdf = bp.data.materials[0].node_tree.nodes.get("Principled BSDF")
                    self.assertIsNotNone(bsdf)
                    base_col = bsdf.inputs["Base Color"].default_value
                    self.assertAlmostEqual(base_col[0], 0.002, places=4)
                    self.assertAlmostEqual(base_col[1], 0.002, places=4)
                    self.assertAlmostEqual(base_col[2], 0.002, places=4)
                    self.assertAlmostEqual(bsdf.inputs["Roughness"].default_value, 0.99, places=4)
                    if "Specular IOR Level" in bsdf.inputs:
                        self.assertAlmostEqual(
                            bsdf.inputs["Specular IOR Level"].default_value, 0.0, places=4
                        )

                # Verify Tooth bounds: lifted to y=-0.1018, backplate scaled 1.15x in XZ and recessed +0.0014 in Y
                tooth_pts = [tooth_obj.matrix_world @ v.co for v in tooth_obj.data.vertices]
                tooth_bp_pts = [tooth_bp.matrix_world @ v.co for v in tooth_bp.data.vertices]
                tooth_span_x = max(p.x for p in tooth_pts) - min(p.x for p in tooth_pts)
                tooth_bp_span_x = max(p.x for p in tooth_bp_pts) - min(p.x for p in tooth_bp_pts)
                self.assertAlmostEqual(tooth_bp_span_x / tooth_span_x, 1.15, places=4)
                tooth_min_y = min(p.y for p in tooth_pts)
                tooth_bp_min_y = min(p.y for p in tooth_bp_pts)
                self.assertAlmostEqual(tooth_min_y, -0.1028, places=4)
                self.assertAlmostEqual(tooth_bp_min_y - tooth_min_y, 0.0014, places=4)

                # Verify TreeCharm solid disc added extra verts beyond source mesh
                self.assertGreater(len(charm_bp.data.vertices), len(charm_obj.data.vertices))
                charm_pts = [charm_obj.matrix_world @ v.co for v in charm_obj.data.vertices]
                charm_bp_pts = [charm_bp.matrix_world @ v.co for v in charm_bp.data.vertices]
                charm_min_y = min(p.y for p in charm_pts)
                charm_bp_min_y = min(p.y for p in charm_bp_pts)
                self.assertAlmostEqual(charm_bp_min_y - charm_min_y, 0.0015, places=4)

                # Also verify direct build_ink_outline_backplate call works cleanly
                direct_bp = hero_rigs.build_ink_outline_backplate(
                    bpy,
                    bmesh,
                    tooth_obj,
                    scale=1.05,
                    recess_m=0.001,
                    lift_m=0.0,
                    name_suffix="_DirectBP",
                )
                self.assertEqual(direct_bp.name, "ToothMesh_DirectBP")
                self.assertIs(direct_bp.parent, tooth_obj.parent)

                # Verify degenerate collinear >=3-vertex mesh falls back to front_axis instead of nullspace
                collinear_mesh = bpy.data.meshes.new("CollinearLine")
                collinear_mesh.from_pydata(
                    [(0.0, 0.0, 0.0), (0.0, 0.0, 0.01), (0.0, 0.0, 0.02)],
                    [(0, 1), (1, 2)],
                    [],
                )
                collinear_obj = bpy.data.objects.new("CollinearLine", collinear_mesh)
                col.objects.link(collinear_obj)
                collinear_obj.location = (0.05, -0.10, 1.50)
                bpy.context.view_layer.update()

                collinear_bp = hero_rigs.build_ink_outline_backplate(
                    bpy,
                    bmesh,
                    collinear_obj,
                    scale=1.10,
                    recess_m=0.0014,
                    lift_m=0.0018,
                    front_axis=(0.0, -1.0, 0.0),
                    name_suffix="_FallbackBP",
                )
                col_pts = [collinear_obj.matrix_world @ v.co for v in collinear_obj.data.vertices]
                col_bp_pts = [collinear_bp.matrix_world @ v.co for v in collinear_bp.data.vertices]
                # Lifted strictly along front_axis (0, -1, 0) with zero X drift
                for p in col_pts:
                    self.assertAlmostEqual(p.x, 0.05, places=5)
                    self.assertAlmostEqual(p.y, -0.1018, places=5)
                # Recessed strictly along -front_axis (+Y) by recess_m=0.0014 with zero X drift
                for p in col_bp_pts:
                    self.assertAlmostEqual(p.x, 0.05, places=5)
                    self.assertAlmostEqual(p.y, -0.1004, places=5)

                # Verify overlapping ink_backplate rules do not cumulatively lift the same mesh twice
                overlap_spec = hero_rigs.validate_hero_spec(
                    _minimal_spec(
                        Krustus=_minimal_hero(
                            attachments=[
                                {
                                    "name": "OverlapCluster",
                                    "type": "blend",
                                    "blend_path": "cluster.blend",
                                    "bone": "head",
                                    "offset": [0.2, -0.1, 0.1],
                                    "ink_backplate": [
                                        {
                                            "target_mesh": "Tooth",
                                            "scale": 1.08,
                                            "recess_m": 0.0014,
                                            "lift_m": 0.0020,
                                            "name_suffix": "_BP1",
                                        },
                                        {
                                            "target_mesh": "Tooth",
                                            "scale": 1.12,
                                            "recess_m": 0.0020,
                                            "lift_m": 0.0020,
                                            "name_suffix": "_BP2",
                                        },
                                    ],
                                }
                            ]
                        )
                    )
                )["heroes"]["Krustus"]["attachments"][0]
                overlap_appended = hero_rigs._append_blend_attachment(
                    overlap_spec, rig, "head", col, Path(tmp)
                )
                overlap_tooth = next(
                    obj
                    for obj in overlap_appended
                    if obj.type == "MESH"
                    and obj.name.startswith("ToothMesh")
                    and not obj.name.endswith(("_BP1", "_BP2"))
                )
                overlap_pts = [
                    overlap_tooth.matrix_world @ v.co for v in overlap_tooth.data.vertices
                ]
                # Offset y=-0.1, half-thickness=0.001, single lift=0.0020 -> min_y = -0.1030 (NOT -0.1050)
                self.assertAlmostEqual(min(p.y for p in overlap_pts), -0.1030, places=4)
            finally:
                bpy.ops.wm.read_factory_settings(use_empty=True)

    def test_hand_and_eye_clasp_and_rounded_beard_and_scarf_fringe_real_bpy(self):
        try:
            import bmesh
            import bpy
        except ModuleNotFoundError:
            self.skipTest("bpy not installed in system python")

        bpy.ops.wm.read_factory_settings(use_empty=True)
        try:
            col = bpy.context.scene.collection
            arm_data = bpy.data.armatures.new("TestArm")
            rig = bpy.data.objects.new("TestRig", arm_data)
            col.objects.link(rig)
            bpy.context.view_layer.objects.active = rig
            bpy.ops.object.mode_set(mode="EDIT")
            bone = arm_data.edit_bones.new("neck01")
            bone.head = (0.0, 0.0, 1.50)
            bone.tail = (0.0, 0.0, 1.60)
            bpy.ops.object.mode_set(mode="OBJECT")

            # 1. Hand-and-eye clasp: low splayed thumb on viewer-left (-X), mirror flips to +X, exact translation
            clasp = hero_rigs.build_hand_and_eye_clasp(
                bpy, bmesh, name="ClaspTest", parent=rig, parent_bone="neck01",
                location=(0.0, -0.15, 1.50), scale=1.0, collection=col, mirror_thumb=False,
            )
            self.assertAlmostEqual(clasp.matrix_world.translation.x, 0.0, places=4)
            self.assertAlmostEqual(clasp.matrix_world.translation.y, -0.15, places=4)
            self.assertAlmostEqual(clasp.matrix_world.translation.z, 1.50, places=4)
            pts = [clasp.matrix_world @ v.co for v in clasp.data.vertices]
            min_x = min(p.x for p in pts)
            max_x = max(p.x for p in pts)
            self.assertLess(min_x, -0.050)  # splayed viewer-left thumb reaches past -0.05
            self.assertGreater(max_x, 0.020)
            self.assertLess(max_x, 0.035)   # no splayed thumb on viewer-right
            self.assertEqual(len(clasp.data.materials), 4)
            clasp_mir = hero_rigs.build_hand_and_eye_clasp(
                bpy, bmesh, name="ClaspMir", scale=1.0, collection=col, mirror_thumb=True,
            )
            mpts = [clasp_mir.matrix_world @ v.co for v in clasp_mir.data.vertices]
            self.assertGreater(max(p.x for p in mpts), 0.050)

            # 2. Rounded beard widening lower V-tapered silhouette, lifting bottom apex, leaving upper verts intact,
            #    and validating parameters/edge cases before early returns
            with self.assertRaises(ValueError):
                hero_rigs.reshape_rounded_beard(bpy, rig, rig)
            bm_empty = bmesh.new()
            beard_empty = hero_rigs._create_bmesh_object("BeardEmpty", bm_empty, col)
            self.assertEqual(hero_rigs.reshape_rounded_beard(bpy, beard_empty, None), 0)
            with self.assertRaises(ValueError):
                hero_rigs.reshape_rounded_beard(bpy, beard_empty, None, lower_width_scale=0.5)
            with self.assertRaises(ValueError):
                hero_rigs.reshape_rounded_beard(bpy, beard_empty, None, chin_lift_m=-0.01)

            bm = bmesh.new()
            for z, hw in ((1.40, 0.02), (1.45, 0.05), (1.50, 0.08)):
                for x in (-hw, 0.0, hw):
                    bm.verts.new((x, -0.10, z))
            beard = hero_rigs._create_bmesh_object("BeardTest", bm, col)
            upper_before = [(v.co.x, v.co.y, v.co.z) for v in beard.data.vertices if v.co.z >= 1.49]
            before_w = max(v.co.x for v in beard.data.vertices if abs(v.co.z - 1.45) < 0.005) - min(
                v.co.x for v in beard.data.vertices if abs(v.co.z - 1.45) < 0.005
            )
            before_apex_z = min(v.co.z for v in beard.data.vertices if abs(v.co.x) < 0.005)
            changed = hero_rigs.reshape_rounded_beard(bpy, beard, rig, lower_width_scale=1.30, chin_lift_m=0.015)
            self.assertGreater(changed, 0)
            upper_after = [(v.co.x, v.co.y, v.co.z) for v in beard.data.vertices if v.co.z >= 1.49]
            self.assertEqual(upper_before, upper_after)
            after_w = max(v.co.x for v in beard.data.vertices if v.co.z < 1.47 and v.co.z > 1.43) - min(
                v.co.x for v in beard.data.vertices if v.co.z < 1.47 and v.co.z > 1.43
            )
            after_apex_z = min(v.co.z for v in beard.data.vertices if abs(v.co.x) < 0.005)
            self.assertGreater(after_w, before_w * 1.14)
            self.assertGreater(after_apex_z, before_apex_z + 0.010)
            # Short beard clamp: chin_lift_m larger than lower band height must never lift above z_split
            bm_short = bmesh.new()
            for z in (1.40, 1.41, 1.42):
                bm_short.verts.new((0.0, -0.10, z))
            beard_short = hero_rigs._create_bmesh_object("BeardShort", bm_short, col)
            hero_rigs.reshape_rounded_beard(bpy, beard_short, rig, chin_lift_m=0.06, lower_fraction=0.65)
            self.assertLessEqual(
                beard_short.data.vertices[0].co.z, 1.40 + 0.02 * 0.65 + 1e-6
            )

            # 3. Scarf fringe: trim faces attached inside collar tube (top inside collar bbox, bottom hanging below),
            #    manifold closed shells, material_index == 1, plus trailing tail fringe when tail_length > 0.0
            plain = hero_rigs._build_scarf_mesh(
                "ScarfPlain", rig, "neck01",
                {"radius": 0.10, "tube_radius": 0.02, "tail_length": 0.0, "rgba": [0.5, 0.1, 0.1, 1.0]},
                col,
            )
            trimmed = hero_rigs._build_scarf_mesh(
                "ScarfTrimmed", rig, "neck01",
                {"radius": 0.10, "tube_radius": 0.02, "tail_length": 0.0, "rgba": [0.5, 0.1, 0.1, 1.0], "trim_rgba": [0.9, 0.7, 0.1, 1.0]},
                col,
            )
            plain_min_z = min(v.co.z for v in plain.data.vertices)
            self.assertLess(min(v.co.z for v in trimmed.data.vertices), plain_min_z - 0.012)
            # Fringe tab geometry is closed (every edge has 2 linked faces) and every hanging tab
            # component (min_z < plain_min_z) anchors strictly inside the collar tube (max_z > plain_min_z)
            bm_check = bmesh.new()
            try:
                bm_check.from_mesh(trimmed.data)
                non_manifold = [e for e in bm_check.edges if len(e.link_faces) != 2]
                self.assertEqual(len(non_manifold), 0)
                seen_v = set()
                tab_components = []
                for v in bm_check.verts:
                    if v in seen_v:
                        continue
                    stack = [v]
                    comp = []
                    seen_v.add(v)
                    while stack:
                        cur = stack.pop()
                        comp.append(cur)
                        for edge in cur.link_edges:
                            nxt = edge.other_vert(cur)
                            if nxt not in seen_v:
                                seen_v.add(nxt)
                                stack.append(nxt)
                    if min(cv.co.z for cv in comp) < plain_min_z:
                        tab_components.append(comp)
                self.assertGreater(len(tab_components), 0)
                for comp in tab_components:
                    # Exclude the collar tube itself (which has many vertices); every tab must penetrate above plain_min_z
                    if len(comp) == 8:
                        self.assertGreater(max(cv.co.z for cv in comp), plain_min_z + 0.002)
            finally:
                bm_check.free()
            tail_plain = hero_rigs._build_scarf_mesh(
                "ScarfTailPlain", rig, "neck01",
                {"radius": 0.10, "tube_radius": 0.02, "tail_length": 0.40, "rgba": [0.5, 0.1, 0.1, 1.0]},
                col,
            )
            tail_trimmed = hero_rigs._build_scarf_mesh(
                "ScarfTailTrimmed", rig, "neck01",
                {"radius": 0.10, "tube_radius": 0.02, "tail_length": 0.40, "rgba": [0.5, 0.1, 0.1, 1.0], "trim_rgba": [0.9, 0.7, 0.1, 1.0]},
                col,
            )
            self.assertLess(
                min(v.co.z for v in tail_trimmed.data.vertices),
                min(v.co.z for v in tail_plain.data.vertices) - 0.025,
            )
            bm_tail = bmesh.new()
            try:
                bm_tail.from_mesh(tail_trimmed.data)
                self.assertEqual(len([e for e in bm_tail.edges if len(e.link_faces) != 2]), 0)
            finally:
                bm_tail.free()
        finally:
            bpy.ops.wm.read_factory_settings(use_empty=True)

    def test_phase1_rig_validation_primitives(self):
        spec = hero_rigs.validate_hero_spec(
            _minimal_spec(
                Hero=_minimal_hero(
                    clothes=[
                        {
                            "asset": "beard",
                            "rgba": [0.5, 0.5, 0.5, 1.0],
                            "round_beard": {
                                "lower_width_scale": 1.32,
                                "chin_lift_m": 0.016,
                                "lower_fraction": 0.66,
                            },
                        }
                    ],
                    attachments=[
                        {
                            "name": "Sleeves",
                            "type": "billowy_sleeves",
                            "rgba": [0.85, 0.80, 0.68, 1.0],
                            "trim_rgba": [0.82, 0.58, 0.14, 1.0],
                        },
                        {
                            "name": "EarDrops",
                            "type": "earrings",
                            "anchor_to_ears": True,
                            "drops": [
                                {
                                    "anchor": "lobe",
                                    "radius": 0.009,
                                    "shape": "coin",
                                    "rgba": [0.95, 0.72, 0.14, 1.0],
                                },
                                {
                                    "anchor": "tip",
                                    "radius": 0.007,
                                    "shape": "teardrop",
                                    "rgba": [0.86, 0.05, 0.08, 1.0],
                                },
                            ],
                        },
                        {
                            "name": "Archery",
                            "type": "archery_carry",
                            "side": "L",
                            "quiver_rgba": [0.1, 0.05, 0.02, 1.0],
                            "bow_rgba": [0.18, 0.08, 0.03, 1.0],
                            "cloak_clearance": 0.032,
                        },
                        {
                            "name": "ThroatClasp",
                            "type": "hand_and_eye_clasp",
                            "offset": [0.0, -0.22, 0.14],
                            "scale": 1.15,
                            "ink_backplate": {"scale": 1.12, "recess_m": 0.0012},
                        },
                        {
                            "name": "BrowScar",
                            "type": "brow_scar",
                            "side": "R",
                            "rgba": [0.42, 0.34, 0.30, 1.0],
                        },
                        {
                            "name": "Hat",
                            "type": "blend",
                            "blend_path": "props/hat.blend",
                            "child_tweaks": [
                                {
                                    "match": "medallion",
                                    "rotate_deg": [0.0, 0.0, 50.0],
                                    "offset": [0.02, -0.01, 0.015],
                                }
                            ],
                        },
                    ],
                )
            )
        )
        atts = {a["name"]: a for a in spec["heroes"]["Hero"]["attachments"]}
        self.assertEqual(atts["Sleeves"]["type"], "billowy_sleeves")
        self.assertTrue(atts["EarDrops"]["anchor_to_ears"])
        self.assertAlmostEqual(atts["Archery"]["cloak_clearance"], 0.032)
        self.assertEqual(atts["ThroatClasp"]["type"], "hand_and_eye_clasp")
        self.assertEqual(atts["BrowScar"]["side"], "R")
        self.assertEqual(atts["Hat"]["child_tweaks"][0]["match"], "medallion")
        self.assertAlmostEqual(
            spec["heroes"]["Hero"]["clothes"][0]["round_beard"]["lower_width_scale"], 1.32
        )
        with self.assertRaises(ValueError):
            hero_rigs.validate_hero_spec(
                _minimal_spec(
                    Bad=_minimal_hero(
                        attachments=[
                            {
                                "name": "BadEar",
                                "type": "earrings",
                                "anchor_to_ears": False,
                                "drops": [
                                    {
                                        "anchor": "tip",
                                        "offset": [0.08, 0.0, 0.0],
                                        "radius": 0.006,
                                        "shape": "coin",
                                        "rgba": [0.9, 0.7, 0.1, 1.0],
                                    }
                                ],
                            }
                        ]
                    )
                )
            )

    def test_phase1_blender_sleeves_ears_archery_and_scar(self):
        if not _HAS_BPY:
            self.skipTest("Blender bpy unavailable")
        bpy = _REAL_BPY
        import bmesh
        from mathutils import Vector

        bpy.ops.wm.read_factory_settings(use_empty=True)
        try:
            arm_data = bpy.data.armatures.new("TestArm")
            rig = bpy.data.objects.new("TestArm", arm_data)
            bpy.context.scene.collection.objects.link(rig)
            bpy.context.view_layer.objects.active = rig
            bpy.ops.object.mode_set(mode="EDIT")
            for bname, head, tail in (
                ("spine01", (0.0, 0.0, 1.15), (0.0, 0.0, 1.42)),
                ("head", (0.0, 0.0, 1.52), (0.0, 0.0, 1.72)),
                ("upperarm01.L", (0.16, 0.0, 1.38), (0.34, 0.0, 1.24)),
                ("lowerarm01.L", (0.34, 0.0, 1.24), (0.46, 0.0, 1.12)),
                ("lowerarm02.L", (0.46, 0.0, 1.12), (0.56, 0.0, 1.02)),
                ("upperarm01.R", (-0.16, 0.0, 1.38), (-0.34, 0.0, 1.24)),
                ("lowerarm01.R", (-0.34, 0.0, 1.24), (-0.46, 0.0, 1.12)),
                ("lowerarm02.R", (-0.46, 0.0, 1.12), (-0.56, 0.0, 1.02)),
            ):
                eb = arm_data.edit_bones.new(bname)
                eb.head = head
                eb.tail = tail
            bpy.ops.object.mode_set(mode="OBJECT")
            col = bpy.context.scene.collection

            # 1. Billowy sleeves: closed manifold + armature modifier + bone weights
            sleeves = hero_rigs._build_billowy_sleeves_mesh(
                "TestSleeves",
                rig,
                {
                    "mirror": True,
                    "side": "L",
                    "shoulder_radius": 0.056,
                    "bicep_radius": 0.082,
                    "elbow_radius": 0.076,
                    "wrist_radius": 0.038,
                    "fold_amp": 0.007,
                    "rgba": [0.85, 0.80, 0.68, 1.0],
                    "roughness": 0.88,
                },
                col,
            )
            self.assertEqual(len(sleeves), 2)
            for s_obj in sleeves:
                bm_s = bmesh.new()
                try:
                    bm_s.from_mesh(s_obj.data)
                    self.assertEqual(len([e for e in bm_s.edges if len(e.link_faces) != 2]), 0)
                finally:
                    bm_s.free()
                self.assertTrue(any(m.type == "ARMATURE" for m in s_obj.modifiers))
                self.assertGreaterEqual(len(s_obj.vertex_groups), 3)

            # 2. Ear-anchored earrings sit flush against synthetic ears vertex group
            bm_body = bmesh.new()
            bmesh.ops.create_icosphere(bm_body, subdivisions=2, radius=0.09)
            bmesh.ops.translate(bm_body, verts=bm_body.verts, vec=Vector((0.0, 0.0, 1.60)))
            body_obj = hero_rigs._create_bmesh_object("TestBody", bm_body, col)
            body_obj.parent = rig
            vg_ears = body_obj.vertex_groups.new(name="ears")
            ear_l_idxs = [v.index for v in body_obj.data.vertices if v.co.x > 0.075]
            ear_r_idxs = [v.index for v in body_obj.data.vertices if v.co.x < -0.075]
            vg_ears.add(ear_l_idxs + ear_r_idxs, 1.0, "REPLACE")
            ear_obj = hero_rigs._build_earrings_mesh(
                "TestEarrings",
                rig,
                "head",
                {
                    "mirror": True,
                    "anchor_to_ears": True,
                    "drops": [
                        {
                            "anchor": "tip",
                            "anchor_shift": [0.0, 0.0, 0.0],
                            "offset": [0.0, 0.0, 0.0],
                            "radius": 0.006,
                            "thickness": 0.002,
                            "shape": "teardrop",
                            "rgba": [0.9, 0.05, 0.08, 1.0],
                            "metallic": 0.1,
                            "roughness": 0.2,
                            "hook_length": 0.009,
                            "hook_rgba": [0.95, 0.72, 0.14, 1.0],
                        }
                    ],
                },
                col,
                body_obj=body_obj,
            )
            tip_l = max((body_obj.matrix_world @ body_obj.data.vertices[i].co for i in ear_l_idxs), key=lambda p: abs(p.x))
            ear_top_l = max((ear_obj.matrix_world @ v.co for v in ear_obj.data.vertices if (ear_obj.matrix_world @ v.co).x > 0), key=lambda p: p.z)
            self.assertLess((ear_top_l - tip_l).length, 0.005)

            # 3. Archery carry automatically clears a rear cloak slab
            bm_cloak = bmesh.new()
            bmesh.ops.create_cube(bm_cloak, size=0.40)
            bmesh.ops.translate(bm_cloak, verts=bm_cloak.verts, vec=Vector((0.0, 0.25, 1.25)))
            cloak_obj = hero_rigs._create_bmesh_object("TestCloak", bm_cloak, col)
            cloak_max_y = max((cloak_obj.matrix_world @ v.co).y for v in cloak_obj.data.vertices)
            archery = hero_rigs._build_archery_carry_mesh(
                "TestArchery",
                rig,
                "spine01",
                {
                    "side": "L",
                    "quiver_rgba": [0.1, 0.05, 0.02, 1.0],
                    "bow_rgba": [0.18, 0.08, 0.03, 1.0],
                    "fletching_rgba": [0.8, 0.76, 0.68, 1.0],
                    "quiver_length": 0.50,
                    "bow_length": 1.18,
                    "cloak_clearance": 0.03,
                },
                col,
                cloak_objs=(cloak_obj,),
            )
            archery_max_y = max((archery.matrix_world @ v.co).y for v in archery.data.vertices)
            self.assertGreater(archery_max_y, cloak_max_y + 0.025)

            # 4. Brow scar projects flush onto forehead skin
            scar = hero_rigs._build_brow_scar_mesh(
                "TestScar",
                rig,
                "head",
                {
                    "side": "R",
                    "rgba": [0.44, 0.36, 0.32, 1.0],
                    "roughness": 0.88,
                    "scale": 1.0,
                    "include_cheek_cuts": True,
                },
                col,
                body_obj=body_obj,
            )
            self.assertGreater(len(scar.data.vertices), 20)
        finally:
            bpy.ops.wm.read_factory_settings(use_empty=True)

    def test_child_tweaks_rotate_and_offset(self):
        if not _HAS_BPY:
            self.skipTest("Blender bpy unavailable")
        bpy = _REAL_BPY
        import bmesh
        from mathutils import Vector

        bpy.ops.wm.read_factory_settings(use_empty=True)
        try:
            bm = bmesh.new()
            bmesh.ops.create_cube(bm, size=0.10)
            cube = hero_rigs._create_bmesh_object("Bronze tree charm", bm, bpy.context.scene.collection)
            before_center = sum((cube.matrix_world @ v.co for v in cube.data.vertices), Vector()) / len(cube.data.vertices)
            hero_rigs._apply_child_tweaks(
                [cube],
                [{"match": "Bronze tree", "rotate_deg": [0.0, 0.0, 45.0], "offset": [0.02, -0.01, 0.03]}],
            )
            after_center = sum((cube.matrix_world @ v.co for v in cube.data.vertices), Vector()) / len(cube.data.vertices)
            self.assertAlmostEqual(after_center.x - before_center.x, 0.02, places=4)
            self.assertAlmostEqual(after_center.y - before_center.y, -0.01, places=4)
            self.assertAlmostEqual(after_center.z - before_center.z, 0.03, places=4)
        finally:
            bpy.ops.wm.read_factory_settings(use_empty=True)

    def test_rigid_cluster_moves_as_one_unit_with_anchor(self):
        if not _HAS_BPY:
            self.skipTest("Blender bpy unavailable")
        bpy = _REAL_BPY
        import bmesh
        from mathutils import Euler, Vector

        bpy.ops.wm.read_factory_settings(use_empty=True)
        try:
            col = bpy.context.scene.collection
            def _mk(name, pos):
                bm = bmesh.new()
                bmesh.ops.create_cube(bm, size=0.04)
                bmesh.ops.translate(bm, verts=bm.verts, vec=Vector(pos))
                return hero_rigs._create_bmesh_object(name, bm, col)

            band = _mk("04 • Hemp band", (-0.10, 0.0, 1.70))
            m1 = _mk("05 • Feather", (-0.14, 0.0, 1.78))
            m2 = _mk("08 • Tree charm", (-0.12, -0.02, 1.72))
            bp = _mk("08 • Tree charm_InkBackplate", (-0.12, -0.018, 1.72))
            bp.parent = m2
            bp.matrix_parent_inverse = m2.matrix_world.inverted()

            appended = [band, m1, m2, bp]
            assembly = hero_rigs._assemble_rigid_cluster(
                appended,
                {
                    "name": "HatClusterAssembly",
                    "anchor_match": "04",
                    "anchor_side": "R",
                    "members": ["05", "08"],
                    "lock_transforms": True,
                },
                col,
            )
            self.assertIs(assembly.parent, band)
            self.assertIs(m1.parent, assembly)
            self.assertIs(m2.parent, assembly)
            self.assertIs(bp.parent, m2)
            self.assertTrue(all(m1.lock_location))
            d_before = (
                sum((m1.matrix_world @ v.co for v in m1.data.vertices), Vector()) / len(m1.data.vertices)
                - sum((m2.matrix_world @ v.co for v in m2.data.vertices), Vector()) / len(m2.data.vertices)
            ).length
            band.rotation_euler = Euler((0.2, -0.3, 0.8), "XYZ")
            band.location += Vector((0.25, -0.10, 0.05))
            bpy.context.view_layer.update()
            d_after = (
                sum((m1.matrix_world @ v.co for v in m1.data.vertices), Vector()) / len(m1.data.vertices)
                - sum((m2.matrix_world @ v.co for v in m2.data.vertices), Vector()) / len(m2.data.vertices)
            ).length
            self.assertAlmostEqual(d_before, d_after, places=5)
        finally:
            bpy.ops.wm.read_factory_settings(use_empty=True)
