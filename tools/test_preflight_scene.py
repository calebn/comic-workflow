from __future__ import annotations

import importlib.util
import io
import json
from pathlib import Path
import struct
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
import zlib

import preflight_scene

try:
    import bpy as _REAL_BPY  # type: ignore

    _HAS_BPY = True
except ImportError:
    _REAL_BPY = None
    _HAS_BPY = False

try:
    from PIL import Image

    _HAS_PIL = True
except ModuleNotFoundError:
    Image = None  # type: ignore[assignment]
    _HAS_PIL = False

try:
    import numpy as np

    _HAS_NUMPY = True
except ModuleNotFoundError:
    np = None  # type: ignore[assignment]
    _HAS_NUMPY = False


def _png_chunk(tag: bytes, data: bytes) -> bytes:
    crc = zlib.crc32(tag + data) & 0xFFFFFFFF
    return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", crc)


def _write_rgb_png(path: Path, arr: "np.ndarray") -> None:
    height, width, channels = arr.shape
    assert channels == 3
    raw_rows = b"".join(b"\x00" + arr[y].astype(np.uint8).tobytes() for y in range(height))
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    path.write_bytes(
        b"\x89PNG\r\n\x1a\n"
        + _png_chunk(b"IHDR", ihdr)
        + _png_chunk(b"IDAT", zlib.compress(raw_rows))
        + _png_chunk(b"IEND", b"")
    )


def _write_gray_png(path: Path, arr: "np.ndarray") -> None:
    height, width = arr.shape
    raw_rows = b"".join(b"\x00" + arr[y].astype(np.uint8).tobytes() for y in range(height))
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 0, 0, 0, 0)
    path.write_bytes(
        b"\x89PNG\r\n\x1a\n"
        + _png_chunk(b"IHDR", ihdr)
        + _png_chunk(b"IDAT", zlib.compress(raw_rows))
        + _png_chunk(b"IEND", b"")
    )


class PreflightSceneTests(unittest.TestCase):
    def test_importable_without_blender_pil_or_numpy(self):
        spec = importlib.util.spec_from_file_location(
            "_preflight_scene_isolated_test", preflight_scene.__file__
        )
        assert spec is not None and spec.loader is not None
        isolated = importlib.util.module_from_spec(spec)
        with patch.dict(
            sys.modules,
            {
                spec.name: isolated,
                "bpy": None,
                "bmesh": None,
                "mathutils": None,
                "mathutils.bvhtree": None,
                "PIL": None,
                "PIL.Image": None,
                "numpy": None,
            },
        ):
            spec.loader.exec_module(isolated)
        parsed = isolated.validate_preflight_spec({"prop_readability": ["Plume"]})
        self.assertEqual(parsed.prop_readability, ("Plume",))

    def test_validate_preflight_spec(self):
        default_spec = preflight_scene.validate_preflight_spec({})
        self.assertEqual(default_spec.contacts, ())
        self.assertEqual(default_spec.collisions, ())
        self.assertEqual(default_spec.prop_readability, ())
        self.assertEqual(default_spec.max_dark_fraction, 0.80)
        self.assertEqual(default_spec.dark_luma, 28)
        self.assertEqual(default_spec.min_visible_px, 16)
        self.assertEqual(default_spec.min_bbox_fill_ratio, 0.15)

        spec = preflight_scene.validate_preflight_spec(
            {
                "contacts": [
                    {"actor": "Hero", "bone": "hand.R", "prop": "Lantern", "max_distance_m": 0.03}
                ],
                "collisions": [
                    {"subject_a": "Lantern", "subject_b": "Torso", "max_overlaps": 1}
                ],
                "prop_readability": ["Plume", "Lantern"],
                "max_dark_fraction": 0.75,
                "dark_luma": 30,
                "min_visible_px": 24,
                "min_bbox_fill_ratio": 0.22,
            }
        )
        self.assertEqual(len(spec.contacts), 1)
        self.assertEqual(spec.contacts[0].max_distance_m, 0.03)
        self.assertEqual(len(spec.collisions), 1)
        self.assertEqual(spec.collisions[0].max_overlaps, 1)
        self.assertEqual(spec.prop_readability, ("Plume", "Lantern"))
        self.assertEqual(spec.max_dark_fraction, 0.75)
        self.assertEqual(spec.dark_luma, 30)
        self.assertEqual(spec.min_visible_px, 24)
        self.assertEqual(spec.min_bbox_fill_ratio, 0.22)

        for bad in (
            "not-a-dict",
            {"contacts": "Hero"},
            {"contacts": [{"actor": "", "bone": "hand.R", "prop": "Lantern"}]},
            {"contacts": [{"actor": "Hero", "bone": "hand.R", "prop": "Lantern", "max_distance_m": -0.01}]},
            {"collisions": [{"subject_a": "Torso", "subject_b": "torso"}]},
            {"collisions": [{"subject_a": "A", "subject_b": "B", "max_overlaps": -1}]},
            {"prop_readability": "Plume"},
            {"prop_readability": ["Plume", "plume"]},
            {"max_dark_fraction": 1.2},
            {"dark_luma": 256},
            {"min_visible_px": 0},
            {"min_visible_px": True},
            {"min_bbox_fill_ratio": -0.01},
            {"min_bbox_fill_ratio": 1.05},
            {"min_bbox_fill_ratio": True},
        ):
            with self.assertRaises(ValueError):
                preflight_scene.validate_preflight_spec(bad)  # type: ignore[arg-type]

    def test_evaluate_contacts_and_collisions(self):
        rule = preflight_scene.ContactRule(actor="Hero", bone="hand.R", prop="Lantern", max_distance_m=0.025)
        ck = preflight_scene.contact_key(rule)
        self.assertEqual(preflight_scene.evaluate_contacts({ck: 0.01}, [rule]), [])
        self.assertEqual(preflight_scene.evaluate_contacts({ck: 0.025}, [rule]), [])

        gap_findings = preflight_scene.evaluate_contacts({ck: 0.15}, [rule])
        self.assertEqual(len(gap_findings), 1)
        self.assertEqual(gap_findings[0].code, "contact_gap")
        self.assertEqual(gap_findings[0].severity, "error")
        self.assertAlmostEqual(gap_findings[0].measured or 0.0, 0.15, places=6)

        missing_findings = preflight_scene.evaluate_contacts({ck: None}, [rule])
        self.assertEqual(len(missing_findings), 1)
        self.assertEqual(missing_findings[0].code, "contact_missing")
        self.assertEqual(missing_findings[0].severity, "error")

        pair = preflight_scene.CollisionPair(subject_a="Lantern", subject_b="Torso", max_overlaps=0)
        pk = preflight_scene.collision_key(pair)
        self.assertEqual(preflight_scene.evaluate_collisions({pk: 0}, [pair]), [])

        col_findings = preflight_scene.evaluate_collisions({pk: 4}, [pair])
        self.assertEqual(len(col_findings), 1)
        self.assertEqual(col_findings[0].code, "mesh_collision")
        self.assertEqual(col_findings[0].severity, "error")
        self.assertEqual(col_findings[0].measured, 4.0)

        unmeasured = preflight_scene.evaluate_collisions({}, [pair])
        self.assertEqual(unmeasured[0].code, "collision_unmeasured")

        missing_subject = preflight_scene.evaluate_collisions({pk: None}, [pair])
        self.assertEqual(len(missing_subject), 1)
        self.assertEqual(missing_subject[0].code, "collision_missing")
        self.assertEqual(missing_subject[0].severity, "error")

    def test_build_preflight_report(self):
        warn = preflight_scene.PreflightFinding(
            code="minor_note", severity="warning", subject="Hero", detail="advisory"
        )
        err = preflight_scene.PreflightFinding(
            code="contact_gap", severity="error", subject="Hero:hand.R->Lantern", detail="gap", measured=0.15, limit=0.025
        )
        ok_report = preflight_scene.build_preflight_report([warn], {"contacts": {}})
        self.assertTrue(ok_report.passed)
        bad_report = preflight_scene.build_preflight_report([warn, err], {"contacts": {}})
        self.assertFalse(bad_report.passed)
        serialized = json.loads(json.dumps(bad_report.to_dict()))
        self.assertFalse(serialized["passed"])
        self.assertEqual(len(serialized["findings"]), 2)
        self.assertEqual(serialized["findings"][1]["code"], "contact_gap")

    @unittest.skipUnless(
        _HAS_NUMPY and (_HAS_PIL or _HAS_BPY),
        "NumPy and Pillow or Blender bpy required for guide readability test",
    )
    def test_check_prop_guide_readability_pass_and_freestyle_blackened_fail(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            mask_path = root / "mask_prop_Plume.png"
            bright_cel_path = root / "cel_bright.png"
            dark_cel_path = root / "cel_dark.png"

            # Vertically asymmetric mask (top rows 4..20) to verify top/bottom flip alignment.
            mask_arr = np.zeros((64, 64), dtype=np.uint8)
            mask_arr[4:20, 20:44] = 255  # 16x24 = 384 visible pixels
            _write_gray_png(mask_path, mask_arr)

            bright_arr = np.full((64, 64, 3), 40, dtype=np.uint8)
            bright_arr[4:20, 20:44] = (210, 175, 110)
            # Bottom mirror region is crushed black so an unflipped loader would fail!
            bright_arr[44:60, 20:44] = (5, 5, 5)
            _write_rgb_png(bright_cel_path, bright_arr)

            dark_arr = np.full((64, 64, 3), 120, dtype=np.uint8)
            # Crushed black Freestyle ink bleed inside the plume region
            dark_arr[4:20, 20:44] = (8, 8, 10)
            _write_rgb_png(dark_cel_path, dark_arr)

            ok_finding, ok_stats = preflight_scene.check_prop_guide_readability(
                bright_cel_path, mask_path, prop_name="Plume"
            )
            self.assertIsNone(ok_finding)
            self.assertEqual(ok_stats["visible_px"], 384)
            self.assertEqual(ok_stats["dark_fraction"], 0.0)

            dark_finding, dark_stats = preflight_scene.check_prop_guide_readability(
                dark_cel_path, mask_path, prop_name="Plume"
            )
            assert dark_finding is not None
            self.assertEqual(dark_finding.code, "prop_too_dark")
            self.assertEqual(dark_finding.severity, "error")
            self.assertEqual(dark_stats["dark_fraction"], 1.0)

            # Tiny occluded mask fails min_visible_px
            tiny_mask_path = root / "mask_prop_Tiny.png"
            tiny_arr = np.zeros((64, 64), dtype=np.uint8)
            tiny_arr[0:2, 0:2] = 255  # 4 pixels < 16
            _write_gray_png(tiny_mask_path, tiny_arr)
            occ_finding, occ_stats = preflight_scene.check_prop_guide_readability(
                bright_cel_path, tiny_mask_path, prop_name="Tiny"
            )
            assert occ_finding is not None
            self.assertEqual(occ_finding.code, "prop_occluded")
            self.assertEqual(occ_stats["visible_px"], 4)

            # Hollow 5px crescent rim mask (visible_px >= 16, low bbox_fill_ratio < 0.15) fails prop_mask_too_sparse
            rim_mask_path = root / "mask_prop_Rim.png"
            rim_arr = np.zeros((128, 128), dtype=np.uint8)
            # Thin 2px border around an 80x80 box -> ~624 px / 6400 px = ~0.0975 < 0.15
            rim_arr[20:22, 20:100] = 255
            rim_arr[98:100, 20:100] = 255
            rim_arr[20:100, 20:22] = 255
            rim_arr[20:100, 98:100] = 255
            _write_gray_png(rim_mask_path, rim_arr)
            rim_cel_path = root / "cel_rim.png"
            rim_cel_arr = np.full((128, 128, 3), 180, dtype=np.uint8)
            _write_rgb_png(rim_cel_path, rim_cel_arr)

            sparse_finding, sparse_stats = preflight_scene.check_prop_guide_readability(
                rim_cel_path, rim_mask_path, prop_name="Regnor shield"
            )
            assert sparse_finding is not None
            self.assertEqual(sparse_finding.code, "prop_mask_too_sparse")
            self.assertEqual(sparse_finding.severity, "error")
            self.assertLess(sparse_stats["bbox_fill_ratio"], 0.15)
            self.assertGreaterEqual(sparse_stats["visible_px"], 16)

            # Solid shield mask passes bbox_fill_ratio check cleanly
            solid_mask_path = root / "mask_prop_Solid.png"
            solid_arr = np.zeros((128, 128), dtype=np.uint8)
            solid_arr[20:100, 20:100] = 255
            _write_gray_png(solid_mask_path, solid_arr)
            solid_finding, solid_stats = preflight_scene.check_prop_guide_readability(
                rim_cel_path, solid_mask_path, prop_name="Regnor shield"
            )
            self.assertIsNone(solid_finding)
            self.assertEqual(solid_stats["bbox_fill_ratio"], 1.0)

    @unittest.skipUnless(_HAS_BPY, "Blender bpy required for 3D contact and BVH collision tests")
    def test_blender_preflight_contact_and_collision_pass_and_fail(self):
        import bpy

        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            spec = preflight_scene.validate_preflight_spec(
                {
                    "contacts": [
                        {
                            "actor": "Hero",
                            "bone": "hand.R",
                            "prop": "Lantern",
                            "max_distance_m": 0.025,
                        }
                    ],
                    "collisions": [
                        {
                            "subject_a": "Lantern",
                            "subject_b": "Hero_Torso",
                            "max_overlaps": 0,
                        }
                    ],
                }
            )
            spec_path = root / "preflight.json"
            spec_path.write_text(
                json.dumps(
                    {
                        "contacts": [
                            {
                                "actor": "Hero",
                                "bone": "hand.R",
                                "prop": "Lantern",
                                "max_distance_m": 0.025,
                            }
                        ],
                        "collisions": [
                            {
                                "subject_a": "Lantern",
                                "subject_b": "Hero_Torso",
                                "max_overlaps": 0,
                            }
                        ],
                    }
                ),
                encoding="utf-8",
            )

            def build_scene(lantern_loc: tuple[float, float, float], blend_name: str) -> Path:
                bpy.ops.wm.read_factory_settings(use_empty=True)
                scene = bpy.context.scene

                arm_data = bpy.data.armatures.new("MPFB_Hero_Arm")
                arm_obj = bpy.data.objects.new("MPFB_Hero", arm_data)
                scene.collection.objects.link(arm_obj)
                bpy.context.view_layer.objects.active = arm_obj
                bpy.ops.object.mode_set(mode="EDIT")
                hand_eb = arm_data.edit_bones.new("hand.R")
                hand_eb.head = (0.35, 0.0, 1.0)
                hand_eb.tail = (0.45, 0.0, 1.0)
                bpy.ops.object.mode_set(mode="OBJECT")

                bpy.ops.mesh.primitive_cube_add(size=0.40, location=(0.0, 0.0, 1.0))
                torso = bpy.context.active_object
                torso.name = "Hero_Torso"
                torso.parent = arm_obj

                bpy.ops.mesh.primitive_uv_sphere_add(
                    segments=16, ring_count=12, radius=0.05, location=lantern_loc
                )
                lantern = bpy.context.active_object
                lantern.name = "Held_Lantern"

                path = root / blend_name
                bpy.ops.wm.save_as_mainfile(filepath=str(path))
                return path

            # 1. PASS: lantern surface touches hand.R tail (0.45, 0, 1.0) and clears torso [-0.2..0.2]
            pass_blend = build_scene((0.50, 0.0, 1.0), "pass.blend")
            pass_report = preflight_scene.run_blender_preflight(pass_blend, spec)
            self.assertTrue(pass_report.passed, pass_report.to_dict())
            self.assertEqual(pass_report.findings, ())
            self.assertLessEqual(
                pass_report.checks["contacts"]["Hero:hand.R->Lantern"]["distance_m"],
                0.025,
            )
            self.assertEqual(
                pass_report.checks["collisions"]["Lantern<->Hero_Torso"]["overlaps"],
                0,
            )

            out_receipt = root / "preflight_pass.json"
            buf = io.StringIO()
            with patch("sys.stdout", buf):
                rc_pass = preflight_scene.cli(
                    [
                        "--blend",
                        str(pass_blend),
                        "--spec",
                        str(spec_path),
                        "--out",
                        str(out_receipt),
                    ]
                )
            self.assertEqual(rc_pass, 0)
            self.assertTrue(json.loads(out_receipt.read_text(encoding="utf-8"))["passed"])

            # 2. Contact FAIL: lantern floats 0.15m above hand.R (center z=1.20, radius=0.05 -> min vertex z=1.15)
            gap_blend = build_scene((0.45, 0.0, 1.20), "gap.blend")
            gap_report = preflight_scene.run_blender_preflight(gap_blend, spec)
            self.assertFalse(gap_report.passed)
            self.assertEqual([f.code for f in gap_report.findings], ["contact_gap"])
            self.assertGreater(gap_report.findings[0].measured or 0.0, 0.14)

            buf_fail = io.StringIO()
            with patch("sys.stdout", buf_fail):
                rc_gap = preflight_scene.cli(
                    ["--blend", str(gap_blend), "--spec", str(spec_path)]
                )
            self.assertEqual(rc_gap, 2)

            # 3. Collision FAIL: lantern intersects Hero_Torso
            col_blend = build_scene((0.18, 0.0, 1.0), "collision.blend")
            col_report = preflight_scene.run_blender_preflight(col_blend, spec)
            self.assertFalse(col_report.passed)
            codes = {f.code for f in col_report.findings}
            self.assertIn("mesh_collision", codes)
            self.assertGreater(
                col_report.checks["collisions"]["Lantern<->Hero_Torso"]["overlaps"],
                0,
            )

            # 4. Typo in collision subject_a fails with blocking collision_missing error
            typo_spec = preflight_scene.validate_preflight_spec(
                {
                    "collisions": [
                        {
                            "subject_a": "Lantrn_Typo",
                            "subject_b": "Hero_Torso",
                            "max_overlaps": 0,
                        }
                    ]
                }
            )
            typo_report = preflight_scene.run_blender_preflight(pass_blend, typo_spec)
            self.assertFalse(typo_report.passed)
            self.assertEqual([f.code for f in typo_report.findings], ["collision_missing"])
            self.assertEqual(typo_report.findings[0].severity, "error")
            self.assertEqual(
                typo_report.checks["collisions"]["Lantrn_Typo<->Hero_Torso"]["status"],
                "missing_subject",
            )

    @unittest.skipUnless(_HAS_BPY and _HAS_NUMPY, "Blender bpy and NumPy required for standalone CLI test")
    def test_standalone_blender_cli_subprocess_with_cel_guide_and_manifest(self):
        import bpy

        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            bpy.ops.wm.read_factory_settings(use_empty=True)
            scene = bpy.context.scene
            arm_data = bpy.data.armatures.new("MPFB_Hero_Arm")
            arm_obj = bpy.data.objects.new("MPFB_Hero", arm_data)
            scene.collection.objects.link(arm_obj)
            bpy.context.view_layer.objects.active = arm_obj
            bpy.ops.object.mode_set(mode="EDIT")
            hand_eb = arm_data.edit_bones.new("hand.R")
            hand_eb.head = (0.35, 0.0, 1.0)
            hand_eb.tail = (0.45, 0.0, 1.0)
            bpy.ops.object.mode_set(mode="OBJECT")

            bpy.ops.mesh.primitive_cube_add(size=0.40, location=(0.0, 0.0, 1.0))
            torso = bpy.context.active_object
            torso.name = "Hero_Torso"
            torso.parent = arm_obj

            bpy.ops.mesh.primitive_uv_sphere_add(
                segments=16, ring_count=12, radius=0.05, location=(0.50, 0.0, 1.0)
            )
            lantern = bpy.context.active_object
            lantern.name = "Held_Lantern"

            blend_path = root / "shot.blend"
            bpy.ops.wm.save_as_mainfile(filepath=str(blend_path))

            passes_dir = root / "passes"
            passes_dir.mkdir()
            mask_path = passes_dir / "mask_prop_Lantern.png"
            mask_arr = np.zeros((32, 32), dtype=np.uint8)
            mask_arr[2:14, 4:20] = 255
            _write_gray_png(mask_path, mask_arr)

            manifest_path = passes_dir / "passes.json"
            manifest_path.write_text(
                json.dumps({"prop_masks": {"Lantern": "mask_prop_Lantern.png"}}),
                encoding="utf-8",
            )

            bright_cel = root / "cel_bright.png"
            bright_arr = np.full((32, 32, 3), 20, dtype=np.uint8)
            bright_arr[2:14, 4:20] = (220, 180, 90)
            _write_rgb_png(bright_cel, bright_arr)

            dark_cel = root / "cel_dark.png"
            dark_arr = np.full((32, 32, 3), 200, dtype=np.uint8)
            dark_arr[2:14, 4:20] = (4, 4, 6)
            _write_rgb_png(dark_cel, dark_arr)

            spec_path = root / "preflight.json"
            spec_path.write_text(
                json.dumps(
                    {
                        "contacts": [
                            {"actor": "Hero", "bone": "hand.R", "prop": "Lantern", "max_distance_m": 0.025}
                        ],
                        "collisions": [
                            {"subject_a": "Lantern", "subject_b": "Hero_Torso", "max_overlaps": 0}
                        ],
                        "prop_readability": ["Lantern"],
                    }
                ),
                encoding="utf-8",
            )

            script_path = Path(preflight_scene.__file__).resolve()
            out_pass = root / "out_pass.json"
            proc_pass = subprocess.run(
                [
                    sys.executable,
                    "-B",
                    str(script_path),
                    "--blend",
                    str(blend_path),
                    "--spec",
                    str(spec_path),
                    "--cel-guide",
                    str(bright_cel),
                    "--passes-manifest",
                    str(manifest_path),
                    "--out",
                    str(out_pass),
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc_pass.returncode, 0, proc_pass.stderr + proc_pass.stdout)
            pass_data = json.loads(out_pass.read_text(encoding="utf-8"))
            self.assertTrue(pass_data["passed"])
            self.assertEqual(pass_data["checks"]["prop_readability"]["Lantern"]["visible_px"], 192)
            self.assertEqual(pass_data["checks"]["prop_readability"]["Lantern"]["dark_fraction"], 0.0)

            out_fail = root / "out_fail.json"
            proc_fail = subprocess.run(
                [
                    sys.executable,
                    "-B",
                    str(script_path),
                    "--blend",
                    str(blend_path),
                    "--spec",
                    str(spec_path),
                    "--cel-guide",
                    str(dark_cel),
                    "--passes-manifest",
                    str(manifest_path),
                    "--out",
                    str(out_fail),
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc_fail.returncode, 2, proc_fail.stderr + proc_fail.stdout)
            fail_data = json.loads(out_fail.read_text(encoding="utf-8"))
            self.assertFalse(fail_data["passed"])
            self.assertEqual([f["code"] for f in fail_data["findings"]], ["prop_too_dark"])

    def test_load_prop_masks_from_manifest_containment_and_validation(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            passes_dir = root / "passes"
            passes_dir.mkdir()
            (root / "outside.png").write_bytes(b"png")
            (passes_dir / "subdir").mkdir()
            (passes_dir / "subdir" / "mask_prop_Plume.png").write_bytes(b"png")

            valid_manifest = passes_dir / "passes_valid.json"
            valid_manifest.write_text(
                json.dumps({"prop_masks": {"Plume": "subdir/mask_prop_Plume.png"}}),
                encoding="utf-8",
            )
            loaded = preflight_scene._load_prop_masks_from_manifest(valid_manifest)
            self.assertEqual(
                loaded,
                {"Plume": (passes_dir / "subdir" / "mask_prop_Plume.png").resolve()},
            )

            for bad_masks in (
                {"Plume": "../outside.png"},
                {"Plume": str((root / "outside.png").resolve())},
                {".hidden": "mask_prop_hidden.png"},
                {".": "mask.png"},
                {"..": "mask.png"},
                {"a/b": "mask.png"},
                {"a\\b": "mask.png"},
                {"a..b": "mask.png"},
                {"a\x00b": "mask.png"},
                {"Plume": "a.png", "plume": "b.png"},
            ):
                bad_manifest = passes_dir / "passes_bad.json"
                bad_manifest.write_text(json.dumps({"prop_masks": bad_masks}), encoding="utf-8")
                with self.subTest(bad_masks=bad_masks):
                    with self.assertRaises(ValueError):
                        preflight_scene._load_prop_masks_from_manifest(bad_manifest)

    def test_cli_resolves_passes_manifest_prop_masks(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            blend_path = root / "shot.blend"
            blend_path.write_bytes(b"blend")
            spec_path = root / "preflight.json"
            spec_path.write_text(
                json.dumps({"prop_readability": ["Plume"]}),
                encoding="utf-8",
            )
            passes_dir = root / "passes"
            passes_dir.mkdir()
            manifest_path = passes_dir / "passes.json"
            manifest_path.write_text(
                json.dumps({"prop_masks": {"Plume": "mask_prop_Plume.png"}}),
                encoding="utf-8",
            )
            cel_path = root / "cel_guide.png"
            cel_path.write_bytes(b"png")

            fake_report = preflight_scene.PreflightReport(
                passed=True,
                findings=(),
                checks={"prop_readability": {"Plume": {"visible_px": 100}}},
            )
            with patch.object(
                preflight_scene, "run_blender_preflight", return_value=fake_report
            ) as mock_run:
                buf = io.StringIO()
                with patch("sys.stdout", buf):
                    rc = preflight_scene.cli(
                        [
                            "--blend",
                            str(blend_path),
                            "--spec",
                            str(spec_path),
                            "--cel-guide",
                            str(cel_path),
                            "--passes-manifest",
                            str(manifest_path),
                        ]
                    )
            self.assertEqual(rc, 0)
            mock_run.assert_called_once()
            _, kwargs = mock_run.call_args
            self.assertEqual(kwargs["cel_guide_path"], cel_path)
            self.assertEqual(
                kwargs["prop_masks"],
                {"Plume": (passes_dir / "mask_prop_Plume.png").resolve()},
            )

    @unittest.skipUnless(_HAS_BPY, "Blender bpy required for parented prop ancestor matching preflight test")
    def test_blender_preflight_matches_child_meshes_under_parent_prop(self):
        import bpy

        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            bpy.ops.wm.read_factory_settings(use_empty=True)
            scene = bpy.context.scene

            arm_data = bpy.data.armatures.new("MPFB_Regnor_Arm")
            arm_obj = bpy.data.objects.new("MPFB_Regnor", arm_data)
            scene.collection.objects.link(arm_obj)
            bpy.context.view_layer.objects.active = arm_obj
            bpy.ops.object.mode_set(mode="EDIT")
            hand_eb = arm_data.edit_bones.new("hand.L")
            hand_eb.head = (0.35, 0.0, 1.0)
            hand_eb.tail = (0.45, 0.0, 1.0)
            bpy.ops.object.mode_set(mode="OBJECT")

            bpy.ops.mesh.primitive_cube_add(size=0.30, location=(0.0, 0.0, 1.0))
            torso = bpy.context.active_object
            torso.name = "Regnor_Torso"
            torso.parent = arm_obj

            # Empty parent prop ("Regnor shield") with child mesh ("Blue face") touching hand.L at x=0.45
            shield_parent = bpy.data.objects.new("Regnor shield", None)
            scene.collection.objects.link(shield_parent)
            shield_parent.parent = arm_obj

            bpy.ops.mesh.primitive_uv_sphere_add(
                segments=16, ring_count=12, radius=0.05, location=(0.50, 0.0, 1.0)
            )
            blue_face = bpy.context.active_object
            blue_face.name = "Blue face"
            blue_face.parent = shield_parent

            blend_path = root / "shield_parented.blend"
            bpy.ops.wm.save_as_mainfile(filepath=str(blend_path))

            spec = preflight_scene.validate_preflight_spec(
                {
                    "contacts": [
                        {
                            "actor": "Regnor",
                            "bone": "hand.L",
                            "prop": "Regnor shield",
                            "max_distance_m": 0.025,
                        }
                    ],
                    "collisions": [
                        {
                            "subject_a": "Regnor shield",
                            "subject_b": "Regnor_Torso",
                            "max_overlaps": 0,
                        }
                    ],
                }
            )
            report = preflight_scene.run_blender_preflight(blend_path, spec)
            self.assertTrue(report.passed, report.to_dict())
            self.assertEqual(
                report.checks["contacts"]["Regnor:hand.L->Regnor shield"]["meshes"],
                ["Blue face"],
            )
            self.assertEqual(
                report.checks["collisions"]["Regnor shield<->Regnor_Torso"]["meshes_a"],
                ["Blue face"],
            )

    def test_required_scene_elements_and_surface_contacts_evaluators(self):
        spec = preflight_scene.validate_preflight_spec(
            {
                "surface_contacts": [
                    {
                        "actor": "Garrik",
                        "bone": "hand.L",
                        "surface": "StudyTable",
                        "max_distance_m": 0.05,
                        "min_clearance_m": -0.02,
                    }
                ],
                "required_scene_elements": [
                    {"name": "StudyTable", "mesh_pattern": "Table", "min_px": 500, "max_dark_fraction": 0.75},
                    "WallStatue",
                ],
            }
        )
        ok_surf = preflight_scene.evaluate_surface_contacts(
            {"Garrik:hand.L~>StudyTable": 0.015}, spec.surface_contacts
        )
        self.assertEqual(ok_surf, [])
        gap_surf = preflight_scene.evaluate_surface_contacts(
            {"Garrik:hand.L~>StudyTable": 0.14}, spec.surface_contacts
        )
        self.assertEqual(gap_surf[0].code, "surface_contact_gap")
        pen_surf = preflight_scene.evaluate_surface_contacts(
            {"Garrik:hand.L~>StudyTable": -0.06}, spec.surface_contacts
        )
        self.assertEqual(pen_surf[0].code, "surface_contact_penetration")
        # Separate max_penetrations flags penetration even when nearest clearance looks flush (+0.001m)
        mixed_surf = preflight_scene.evaluate_surface_contacts(
            {"Garrik:hand.L~>StudyTable": 0.001},
            spec.surface_contacts,
            max_penetrations={"Garrik:hand.L~>StudyTable": 0.20},
        )
        self.assertEqual(len(mixed_surf), 1)
        self.assertEqual(mixed_surf[0].code, "surface_contact_penetration")
        self.assertAlmostEqual(mixed_surf[0].measured, -0.20, places=5)

        el_findings = preflight_scene.evaluate_required_scene_elements(
            {
                "StudyTable": {"mesh_found": True, "visible_px": 1800, "dark_fraction": 0.2},
                "WallStatue": {"mesh_found": True, "visible_px": 250, "dark_fraction": 0.94},
            },
            spec.required_scene_elements,
        )
        self.assertEqual(len(el_findings), 1)
        self.assertEqual(el_findings[0].code, "scene_element_too_dark")
        self.assertEqual(el_findings[0].subject, "WallStatue")

    def test_blender_required_scene_element_and_surface_contact(self):
        if not _HAS_BPY:
            self.skipTest("Blender bpy unavailable")
        bpy = _REAL_BPY
        from mathutils import Vector

        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            blend_path = root / "table_scene.blend"
            bpy.ops.wm.read_factory_settings(use_empty=True)
            scene = bpy.context.scene
            bpy.ops.mesh.primitive_cube_add(size=1.0, location=(0.0, 0.0, 0.5))
            table = bpy.context.active_object
            table.name = "StudyTable"
            table.scale = (1.4, 0.8, 0.5)

            arm_data = bpy.data.armatures.new("Garrik")
            rig = bpy.data.objects.new("Garrik", arm_data)
            scene.collection.objects.link(rig)
            bpy.context.view_layer.objects.active = rig
            bpy.ops.object.mode_set(mode="EDIT")
            hb = arm_data.edit_bones.new("hand.L")
            # Cube center z=0.5 with scale.z=0.5 puts tabletop at z=0.75.
            hb.head = (0.0, 0.0, 0.76)
            hb.tail = (0.0, -0.05, 0.76)
            bpy.ops.object.mode_set(mode="OBJECT")

            cd = bpy.data.cameras.new("Cam")
            co = bpy.data.objects.new("Cam", cd)
            scene.collection.objects.link(co)
            scene.camera = co
            co.location = Vector((0.0, -3.5, 1.8))
            co.rotation_euler = (Vector((0.0, 0.0, 0.8)) - co.location).normalized().to_track_quat("-Z", "Y").to_euler()
            bpy.ops.wm.save_as_mainfile(filepath=str(blend_path))

            spec = preflight_scene.validate_preflight_spec(
                {
                    "surface_contacts": [
                        {"actor": "Garrik", "bone": "hand.L", "surface": "StudyTable", "max_distance_m": 0.04}
                    ],
                    "required_scene_elements": [
                        {"name": "StudyTable", "mesh_pattern": "StudyTable", "min_px": 200}
                    ],
                }
            )
            report = preflight_scene.run_blender_preflight(blend_path, spec)
            self.assertTrue(report.passed, report.to_dict())
            self.assertGreater(report.checks["required_scene_elements"]["StudyTable"]["visible_px"], 200)

    def test_blender_required_scene_element_offcenter_persp_and_ortho(self):
        if not _HAS_BPY:
            self.skipTest("Blender bpy unavailable")
        bpy = _REAL_BPY
        from mathutils import Vector

        for cam_type in ("PERSP", "ORTHO"):
            with TemporaryDirectory() as tmp:
                blend_path = Path(tmp) / f"offcenter_{cam_type.lower()}.blend"
                bpy.ops.wm.read_factory_settings(use_empty=True)
                scene = bpy.context.scene
                scene.render.resolution_x = 320
                scene.render.resolution_y = 200

                # Off-center upper-right prop far from the u=v diagonal to catch view_frame() corner swaps.
                bpy.ops.mesh.primitive_cube_add(size=0.45, location=(1.1, 0.0, 0.55))
                prop = bpy.context.active_object
                prop.name = "OffCenterProp"

                cd = bpy.data.cameras.new("Cam")
                cd.type = cam_type
                if cam_type == "ORTHO":
                    cd.ortho_scale = 3.2
                else:
                    cd.lens = 35.0
                co = bpy.data.objects.new("Cam", cd)
                scene.collection.objects.link(co)
                scene.camera = co
                co.location = Vector((0.0, -3.5, 0.0))
                co.rotation_euler = (
                    (Vector((0.0, 0.0, 0.0)) - co.location).normalized().to_track_quat("-Z", "Y").to_euler()
                )
                bpy.ops.wm.save_as_mainfile(filepath=str(blend_path))

                spec = preflight_scene.validate_preflight_spec(
                    {
                        "required_scene_elements": [
                            {"name": "OffCenterProp", "mesh_pattern": "OffCenterProp", "min_px": 500}
                        ]
                    }
                )
                report = preflight_scene.run_blender_preflight(blend_path, spec)
                self.assertTrue(report.passed, (cam_type, report.to_dict()))
                stat = report.checks["required_scene_elements"]["OffCenterProp"]
                self.assertGreater(stat["visible_px"], 1000, (cam_type, stat))

    def test_blender_surface_contact_mixed_endpoints_flags_penetration(self):
        if not _HAS_BPY:
            self.skipTest("Blender bpy unavailable")
        bpy = _REAL_BPY
        from mathutils import Vector

        with TemporaryDirectory() as tmp:
            blend_path = Path(tmp) / "mixed_pen.blend"
            bpy.ops.wm.read_factory_settings(use_empty=True)
            scene = bpy.context.scene
            bpy.ops.mesh.primitive_cube_add(size=1.0, location=(0.0, 0.0, 0.5))
            table = bpy.context.active_object
            table.name = "WorkTable"
            table.scale = (1.4, 0.8, 0.5)  # z bounds: 0.25..0.75 (top at z=0.75)

            arm_data = bpy.data.armatures.new("ActorA")
            rig = bpy.data.objects.new("ActorA", arm_data)
            scene.collection.objects.link(rig)
            bpy.context.view_layer.objects.active = rig
            bpy.ops.object.mode_set(mode="EDIT")
            hb = arm_data.edit_bones.new("hand.L")
            # One endpoint 1mm above tabletop, the other 20cm inside tabletop.
            hb.head = (0.0, 0.0, 0.751)
            hb.tail = (0.0, 0.0, 0.55)
            bpy.ops.object.mode_set(mode="OBJECT")
            bpy.ops.wm.save_as_mainfile(filepath=str(blend_path))

            spec = preflight_scene.validate_preflight_spec(
                {
                    "surface_contacts": [
                        {
                            "actor": "ActorA",
                            "bone": "hand.L",
                            "surface": "WorkTable",
                            "max_distance_m": 0.04,
                            "min_clearance_m": -0.02,
                        }
                    ]
                }
            )
            report = preflight_scene.run_blender_preflight(blend_path, spec)
            self.assertFalse(report.passed, report.to_dict())
            codes = [f.code for f in report.findings]
            self.assertIn("surface_contact_penetration", codes)
            self.assertGreaterEqual(
                report.checks["surface_contacts"]["ActorA:hand.L~>WorkTable"]["max_penetration_m"],
                0.19,
            )

    def test_blender_surface_contact_multimesh_penetration_and_valid_contact(self):
        if not _HAS_BPY:
            self.skipTest("Blender bpy unavailable")
        bpy = _REAL_BPY

        def _build_scene(blend_path: Path, *, head_z: float, tail_z: float, inset_z: float) -> None:
            bpy.ops.wm.read_factory_settings(use_empty=True)
            scene = bpy.context.scene
            # Primary Table: z in [0.25, 0.75] (top at z=0.75).
            bpy.ops.mesh.primitive_cube_add(size=1.0, location=(0.0, 0.0, 0.5))
            table = bpy.context.active_object
            table.name = "Table"
            table.scale = (1.4, 0.8, 0.5)

            # Secondary matching TableInset: thin 2cm slab centered at inset_z (top at inset_z + 0.01).
            bpy.ops.mesh.primitive_cube_add(size=1.0, location=(0.0, 0.0, inset_z))
            inset = bpy.context.active_object
            inset.name = "TableInset"
            inset.scale = (0.4, 0.4, 0.02)

            arm_data = bpy.data.armatures.new("ActorA")
            rig = bpy.data.objects.new("ActorA", arm_data)
            scene.collection.objects.link(rig)
            bpy.context.view_layer.objects.active = rig
            bpy.ops.object.mode_set(mode="EDIT")
            hb = arm_data.edit_bones.new("hand.L")
            hb.head = (0.0, 0.0, head_z)
            hb.tail = (0.0, 0.0, tail_z)
            bpy.ops.object.mode_set(mode="OBJECT")
            bpy.ops.wm.save_as_mainfile(filepath=str(blend_path))

        spec = preflight_scene.validate_preflight_spec(
            {
                "surface_contacts": [
                    {
                        "actor": "ActorA",
                        "bone": "hand.L",
                        "surface": "Table",
                        "max_distance_m": 0.04,
                        "min_clearance_m": -0.02,
                    }
                ]
            }
        )

        with TemporaryDirectory() as tmp:
            # Case 1: tail embedded 20cm inside Table (z=0.55) while TableInset top sits 1mm below it
            # (z=0.549). Nearby TableInset must NOT mask the 20cm penetration into Table.
            pen_blend = Path(tmp) / "multimesh_pen.blend"
            _build_scene(pen_blend, head_z=0.751, tail_z=0.55, inset_z=0.539)
            pen_report = preflight_scene.run_blender_preflight(pen_blend, spec)
            self.assertFalse(pen_report.passed, pen_report.to_dict())
            self.assertIn("surface_contact_penetration", [f.code for f in pen_report.findings])
            pen_check = pen_report.checks["surface_contacts"]["ActorA:hand.L~>Table"]
            self.assertEqual(sorted(pen_check["meshes"]), ["Table", "TableInset"])
            self.assertGreaterEqual(pen_check["max_penetration_m"], 0.19)

            # Case 2: valid contact resting cleanly 5mm above TableInset (top at z=0.77) and above Table.
            ok_blend = Path(tmp) / "multimesh_ok.blend"
            _build_scene(ok_blend, head_z=0.775, tail_z=0.785, inset_z=0.76)
            ok_report = preflight_scene.run_blender_preflight(ok_blend, spec)
            self.assertTrue(ok_report.passed, ok_report.to_dict())
            ok_check = ok_report.checks["surface_contacts"]["ActorA:hand.L~>Table"]
            self.assertEqual(sorted(ok_check["meshes"]), ["Table", "TableInset"])
            self.assertEqual(ok_check["max_penetration_m"], 0.0)
            self.assertAlmostEqual(ok_check["clearance_m"], 0.005, places=3)


if __name__ == "__main__":
    unittest.main()
