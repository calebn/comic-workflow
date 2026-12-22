from __future__ import annotations

import importlib.util
import io
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import preflight_scene

try:
    import bpy as _REAL_BPY  # type: ignore

    _HAS_BPY = True
except ImportError:
    _REAL_BPY = None
    _HAS_BPY = False

try:
    from PIL import Image
    import numpy as np

    _HAS_PIL_NUMPY = True
except ModuleNotFoundError:
    _HAS_PIL_NUMPY = False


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

    @unittest.skipUnless(_HAS_PIL_NUMPY, "Pillow and NumPy required for guide readability test")
    def test_check_prop_guide_readability_pass_and_freestyle_blackened_fail(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            mask_path = root / "mask_prop_Plume.png"
            bright_cel_path = root / "cel_bright.png"
            dark_cel_path = root / "cel_dark.png"

            mask_arr = np.zeros((64, 64), dtype=np.uint8)
            mask_arr[16:40, 20:44] = 255  # 24x24 = 576 visible pixels
            Image.fromarray(mask_arr, mode="L").save(mask_path)

            bright_arr = np.full((64, 64, 3), 40, dtype=np.uint8)
            bright_arr[16:40, 20:44] = (210, 175, 110)
            Image.fromarray(bright_arr, mode="RGB").save(bright_cel_path)

            dark_arr = np.full((64, 64, 3), 120, dtype=np.uint8)
            # Crushed black Freestyle ink bleed inside the plume region
            dark_arr[16:40, 20:44] = (8, 8, 10)
            Image.fromarray(dark_arr, mode="RGB").save(dark_cel_path)

            ok_finding, ok_stats = preflight_scene.check_prop_guide_readability(
                bright_cel_path, mask_path, prop_name="Plume"
            )
            self.assertIsNone(ok_finding)
            self.assertEqual(ok_stats["visible_px"], 576)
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
            Image.fromarray(tiny_arr, mode="L").save(tiny_mask_path)
            occ_finding, occ_stats = preflight_scene.check_prop_guide_readability(
                bright_cel_path, tiny_mask_path, prop_name="Tiny"
            )
            assert occ_finding is not None
            self.assertEqual(occ_finding.code, "prop_occluded")
            self.assertEqual(occ_stats["visible_px"], 4)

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


if __name__ == "__main__":
    unittest.main()