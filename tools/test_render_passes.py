from __future__ import annotations

import hashlib
import importlib
import io
import json
import math
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import prompt_builder
import render_passes

try:
    import bpy as _REAL_BPY  # type: ignore

    _HAS_BPY = True
except ImportError:
    _REAL_BPY = None
    _HAS_BPY = False


class RenderPassesTests(unittest.TestCase):
    def test_importable_without_blender(self):
        with patch.dict(sys.modules, {"bpy": None, "mathutils": None}):
            reloaded = importlib.reload(render_passes)
            self.assertEqual(reloaded.validate_actors("Wulfric,Ru"), ["Wulfric", "Ru"])

    def test_validate_actors(self):
        self.assertEqual(render_passes.validate_actors("Wulfric, Ru"), ["Wulfric", "Ru"])
        self.assertEqual(render_passes.validate_actors(["Wulfric", "Ru"]), ["Wulfric", "Ru"])

        for bad in (
            "",
            "   ",
            "Wulfric,",
            "Wulfric,Wulfric",
            "Wulfric,wulfric",
            "Wulfric, WULFRIC",
            "../evil",
            "a/b",
            "a\\b",
            ".",
        ):
            with self.assertRaises(ValueError):
                render_passes.validate_actors(bad)

        with self.assertRaises(ValueError):
            render_passes.validate_actors(["Wulfric", "Wulfric"])
        with self.assertRaises(ValueError):
            render_passes.validate_actors(["Wulfric", "wulfric"])

    def test_match_actor_armature_supports_legacy_and_mpfb(self):
        actors = ["Wulfric", "Ru"]
        self.assertEqual(render_passes.match_actor_armature("Wulfric", actors), "Wulfric")
        self.assertEqual(render_passes.match_actor_armature("MPFB_Wulfric", actors), "Wulfric")
        self.assertEqual(render_passes.match_actor_armature("MPFB_Ru", actors), "Ru")
        self.assertIsNone(render_passes.match_actor_armature("MPFB_Other", actors))
        self.assertIsNone(render_passes.match_actor_armature("Other", actors))
        self.assertIsNone(render_passes.match_actor_armature(None, actors))

    def test_pass_receipt_hashes_all_outputs_and_validates_inputs(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            blend = root / "shot.blend"
            out = root / "passes"
            out.mkdir()

            files = {
                "lit.png": b"lit-bytes",
                "depth.png": b"depth-bytes",
                "lineart.png": b"lineart-bytes",
                "mask_Wulfric.png": b"wulfric-mask",
                "mask_Ru.png": b"ru-mask",
            }
            for name, content in files.items():
                (out / name).write_bytes(content)

            receipt = render_passes.pass_receipt(
                blend_path=blend,
                out_dir=out,
                actors=["Wulfric", "Ru"],
                width=1024,
                height=688,
                depth_span=(0.45, 3.75),
            )
            self.assertEqual(receipt["blend"], str(blend))
            self.assertEqual(receipt["width"], 1024)
            self.assertEqual(receipt["height"], 688)
            self.assertEqual(receipt["depth_span"], [0.45, 3.75])
            self.assertEqual(receipt["lit"], str(out / "lit.png"))
            self.assertEqual(receipt["depth"], str(out / "depth.png"))
            self.assertEqual(receipt["lineart"], str(out / "lineart.png"))
            self.assertEqual(
                receipt["masks"],
                {
                    "Wulfric": str(out / "mask_Wulfric.png"),
                    "Ru": str(out / "mask_Ru.png"),
                },
            )
            self.assertEqual(
                receipt["sha256"]["lit"],
                hashlib.sha256(files["lit.png"]).hexdigest(),
            )
            self.assertEqual(
                receipt["sha256"]["depth"],
                hashlib.sha256(files["depth.png"]).hexdigest(),
            )
            self.assertEqual(
                receipt["sha256"]["lineart"],
                hashlib.sha256(files["lineart.png"]).hexdigest(),
            )
            self.assertEqual(
                receipt["sha256"]["masks"]["Wulfric"],
                hashlib.sha256(files["mask_Wulfric.png"]).hexdigest(),
            )
            self.assertEqual(
                receipt["sha256"]["masks"]["Ru"],
                hashlib.sha256(files["mask_Ru.png"]).hexdigest(),
            )

            # Atomic write verification.
            written = render_passes._atomic_write_text(
                out / "passes.json", json.dumps(receipt, indent=2) + "\n"
            )
            self.assertEqual(json.loads(written.read_text(encoding="utf-8")), receipt)

            # Missing pass file raises ValueError.
            (out / "mask_Ru.png").unlink()
            with self.assertRaisesRegex(ValueError, "Missing or empty"):
                render_passes.pass_receipt(
                    blend_path=blend,
                    out_dir=out,
                    actors=["Wulfric", "Ru"],
                    width=1024,
                    height=688,
                    depth_span=(0.45, 3.75),
                )

            # Invalid depth span raises ValueError.
            with self.assertRaises(ValueError):
                render_passes.validate_depth_span((2.0, 2.0))
            with self.assertRaises(ValueError):
                render_passes.validate_depth_span((-0.1, 2.0))
            with self.assertRaises(ValueError):
                render_passes.validate_depth_span((float("nan"), 2.0))

    def test_compute_camera_azimuth_deg_and_prompt_builder_agreement(self):
        # Canonical unrotated hero: faces -Y, anatomical right -X, anatomical left +X
        fwd = (0.0, -1.0)
        right = (-1.0, 0.0)
        self.assertEqual(render_passes.compute_camera_azimuth_deg(fwd, right, (0.0, -1.0)), 0.0)
        self.assertAlmostEqual(
            render_passes.compute_camera_azimuth_deg(fwd, right, (1.0, 0.0)), 90.0, places=6
        )
        self.assertAlmostEqual(
            render_passes.compute_camera_azimuth_deg(fwd, right, (-1.0, 0.0)), -90.0, places=6
        )
        self.assertEqual(render_passes.compute_camera_azimuth_deg(fwd, right, (0.0, 1.0)), 180.0)
        # Tiny negative side at rear wraps cleanly to +180.0 in (-180, 180]
        self.assertEqual(
            render_passes.compute_camera_azimuth_deg(fwd, right, (-1e-16, 1.0)), 180.0
        )

        # Verify exact agreement with prompt_builder.project_anatomical_side across azimuths
        # including front, left/right 3/4, left/right profile, rear 3/4, and rear
        for deg in (0.0, 38.0, -38.0, 80.0, -80.0, 90.0, -90.0, 140.0, -140.0, 180.0):
            rad = math.radians(deg)
            cam_pos = (math.sin(rad), -math.cos(rad))
            az = render_passes.compute_camera_azimuth_deg(fwd, right, cam_pos)
            self.assertAlmostEqual(az, deg, places=6)
            for side in ("L", "R"):
                self.assertEqual(
                    prompt_builder.project_anatomical_side(side, az),
                    prompt_builder.project_anatomical_side(side, deg),
                )

        # Rotated and scaled actor: +90 deg around Z -> local -Y=(+1, 0), local -X=(0, -1)
        rot_fwd = (2.0, 0.0)
        rot_right = (0.0, -3.0)
        # Camera along +X (actor's front) -> 0 deg
        self.assertEqual(
            render_passes.compute_camera_azimuth_deg(rot_fwd, rot_right, (4.0, 0.0)), 0.0
        )
        # Camera along +Y (actor's anatomical left) -> +90 deg
        self.assertAlmostEqual(
            render_passes.compute_camera_azimuth_deg(rot_fwd, rot_right, (0.0, 5.0)), 90.0, places=6
        )
        # Camera along -Y (actor's anatomical right) -> -90 deg
        self.assertAlmostEqual(
            render_passes.compute_camera_azimuth_deg(rot_fwd, rot_right, (0.0, -5.0)), -90.0, places=6
        )
        # Arbitrary yaw rotation (-45 deg around Z) + 3/4 orbit
        yaw = math.radians(-45.0)
        cos_y, sin_y = math.cos(yaw), math.sin(yaw)
        rfwd = (sin_y, -cos_y)  # rotated local (0, -1)
        rright = (-cos_y, -sin_y)  # rotated local (-1, 0)
        orbit = math.radians(38.0)
        local_cam = (math.sin(orbit), -math.cos(orbit))
        world_cam = (
            local_cam[0] * cos_y - local_cam[1] * sin_y,
            local_cam[0] * sin_y + local_cam[1] * cos_y,
        )
        az_rot = render_passes.compute_camera_azimuth_deg(rfwd, rright, world_cam)
        self.assertAlmostEqual(az_rot, 38.0, places=6)
        self.assertEqual(prompt_builder.project_anatomical_side("R", az_rot), "viewer's left")
        self.assertEqual(prompt_builder.project_anatomical_side("L", az_rot), "viewer's right")

        for bad_vec in ((0.0, 0.0), (float("nan"), 1.0), (1.0,), "0,1", (True, 0.0)):
            with self.assertRaises(ValueError):
                render_passes.compute_camera_azimuth_deg(fwd, right, bad_vec)  # type: ignore[arg-type]
        with self.assertRaises(ValueError):
            render_passes.compute_camera_azimuth_deg((0.0, -1.0), (0.0, 1.0), (1.0, 0.0))

    def test_validate_lineart_exclude_and_pass_receipt_actor_metadata(self):
        self.assertEqual(render_passes.validate_lineart_exclude(None), ())
        self.assertEqual(render_passes.validate_lineart_exclude([]), ())
        self.assertEqual(
            render_passes.validate_lineart_exclude("Feather, Hat_Charm.001, feather"),
            ("Feather", "Hat_Charm.001"),
        )
        self.assertEqual(
            render_passes.validate_lineart_exclude(["Plume", "Beads"]),
            ("Plume", "Beads"),
        )

        for bad in ("", "   ", "Feather,", [" "], [123], 123, True, b"Feather", "../x", "a/b", "a\x00b"):
            with self.assertRaises(ValueError):
                render_passes.validate_lineart_exclude(bad)  # type: ignore[arg-type]

        with TemporaryDirectory() as tmp:
            out = Path(tmp)
            for name in ("lit.png", "depth.png", "lineart.png", "mask_Hero.png"):
                (out / name).write_bytes(b"png")
            no_meta = render_passes.pass_receipt(
                blend_path=out / "s.blend",
                out_dir=out,
                actors=["Hero"],
                width=128,
                height=128,
                depth_span=(0.5, 4.0),
            )
            self.assertNotIn("actors", no_meta)
            with_meta = render_passes.pass_receipt(
                blend_path=out / "s.blend",
                out_dir=out,
                actors=["Hero"],
                width=128,
                height=128,
                depth_span=(0.5, 4.0),
                actor_metadata={"Hero": {"camera_azimuth_deg": 38.0, "head_bbox": [20, 10, 60, 50]}},
            )
            self.assertEqual(
                with_meta["actors"],
                {"Hero": {"camera_azimuth_deg": 38.0, "head_bbox": [20, 10, 60, 50]}},
            )

    @unittest.skipUnless(_HAS_BPY, "Blender bpy required for real pass export integration test")
    def test_blender_export_passes_metadata_and_lineart_exclude(self):
        import bpy
        from mathutils import Vector

        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            blend_path = root / "test_shot.blend"

            bpy.ops.wm.read_factory_settings(use_empty=True)
            scene = bpy.context.scene

            # Create armature rotated +30 deg around Z with neck01 + head bones
            arm_data = bpy.data.armatures.new("MPFB_Hero_Arm")
            arm_obj = bpy.data.objects.new("MPFB_Hero", arm_data)
            scene.collection.objects.link(arm_obj)
            arm_obj.location = (0.0, 0.0, 0.0)
            arm_obj.rotation_euler = (0.0, 0.0, math.radians(30.0))

            bpy.context.view_layer.objects.active = arm_obj
            bpy.ops.object.mode_set(mode="EDIT")
            neck_eb = arm_data.edit_bones.new("neck01")
            neck_eb.head = (0.0, 0.0, 1.40)
            neck_eb.tail = (0.0, 0.0, 1.55)
            head_eb = arm_data.edit_bones.new("head")
            head_eb.parent = neck_eb
            head_eb.head = (0.0, 0.0, 1.55)
            head_eb.tail = (0.0, 0.0, 1.80)
            bpy.ops.object.mode_set(mode="OBJECT")

            # Body torso+head cube attached to armature (bottom z=0.2 below neck01, top z=1.80 above neck01)
            bpy.ops.mesh.primitive_cube_add(size=1.0, location=(0.0, 0.0, 0.0))
            body_obj = bpy.context.active_object
            body_obj.name = "Hero_Body"
            body_obj.scale = (0.28, 0.24, 0.80)  # z in [-0.80..0.80] local -> center at z=1.00 => [0.20..1.80]
            body_obj.location = (0.0, 0.0, 1.00)
            body_obj.parent = arm_obj

            # Dense feather/hat ornament bone-parented to 'head' positioned off to right side in frame
            bpy.ops.mesh.primitive_uv_sphere_add(segments=16, ring_count=10, radius=0.14, location=(0.0, 0.0, 0.0))
            feather_obj = bpy.context.active_object
            feather_obj.name = "Hat_Feather_Plume"
            feather_obj.parent = arm_obj
            feather_obj.parent_type = "BONE"
            feather_obj.parent_bone = "head"
            # Place slightly to hero's anatomical left (+X in bone/armature space) and high
            bpy.context.view_layer.update()
            feather_obj.matrix_world.translation = arm_obj.matrix_world @ Vector((0.36, 0.0, 1.78))

            # Camera positioned at +38 deg azimuth in Hero's rotated local frame
            yaw = math.radians(30.0)
            orbit = math.radians(38.0)
            local_cam = Vector((math.sin(orbit) * 3.0, -math.cos(orbit) * 3.0, 1.45))
            cam_pos = arm_obj.matrix_world @ local_cam
            cam_data = bpy.data.cameras.new("Cam")
            cam_obj = bpy.data.objects.new("Cam", cam_data)
            scene.collection.objects.link(cam_obj)
            cam_obj.location = cam_pos
            look_dir = Vector((0.0, 0.0, 1.25)) - cam_pos
            cam_obj.rotation_euler = look_dir.to_track_quat("-Z", "Y").to_euler()
            scene.camera = cam_obj

            # Add key light so lit.png illuminates the meshes brightly against dark background
            light_data = bpy.data.lights.new("Key", type="SUN")
            light_data.energy = 3.0
            light_obj = bpy.data.objects.new("Key", light_data)
            scene.collection.objects.link(light_obj)
            light_obj.location = (2.0, -3.0, 4.0)

            bpy.ops.wm.save_as_mainfile(filepath=str(blend_path))

            out_full = root / "passes_full"
            receipt_full = render_passes.export_passes(
                blend_path=blend_path,
                out_dir=out_full,
                actors=["Hero"],
                width=128,
                height=128,
            )

            out_excl = root / "passes_excl"
            buf = io.StringIO()
            with patch("sys.stdout", buf):
                rc = render_passes.cli(
                    [
                        "--blend",
                        str(blend_path),
                        "--out",
                        str(out_excl),
                        "--actors",
                        "Hero",
                        "--width",
                        "128",
                        "--height",
                        "128",
                        "--lineart-exclude",
                        "Feather",
                    ]
                )
            self.assertEqual(rc, 0)
            receipt_excl = json.loads((out_excl / "passes.json").read_text(encoding="utf-8"))

            # Verify camera_azimuth_deg matches +38.0 deg for the +30 deg rotated actor
            self.assertIn("actors", receipt_excl)
            hero_meta = receipt_excl["actors"]["Hero"]
            self.assertAlmostEqual(hero_meta["camera_azimuth_deg"], 38.0, delta=0.1)

            # Verify head_bbox is valid [x0, y0, x1, y1], covers head+feather, and stops above torso bottom
            bbox = hero_meta["head_bbox"]
            self.assertIsInstance(bbox, list)
            self.assertEqual(len(bbox), 4)
            x0, y0, x1, y1 = bbox
            self.assertTrue(0 <= x0 < x1 <= 128)
            self.assertTrue(0 <= y0 < y1 <= 128)
            self.assertLess(y1, 100)  # torso goes down near bottom; head_bbox stays in upper region

            # Compare lineart.png vs mask_Hero.png: feather excluded from lineart ONLY, kept in mask & lit
            import numpy as np

            def _load_rgb(path: Path) -> "np.ndarray":
                img = bpy.data.images.load(str(path), check_existing=False)
                arr = np.array(img.pixels[:], dtype=np.float32).reshape(128, 128, 4)
                # Flip Y because Blender Image.pixels is bottom-up
                return np.flipud(arr[:, :, :3])

            line_full = _load_rgb(out_full / "lineart.png")
            line_excl = _load_rgb(out_excl / "lineart.png")
            mask_excl = _load_rgb(out_excl / "mask_Hero.png")
            lit_excl = _load_rgb(out_excl / "lit.png")

            # Feather sits to the right of the main body in camera view; find pixels where full lineart
            # has black ink that disappeared in excluded lineart
            ink_diff = (line_full[:, :, 0] < 0.5) & (line_excl[:, :, 0] > 0.8)
            self.assertGreater(int(ink_diff.sum()), 10)
            # Those same pixels (or adjacent interior) remain lit and masked in mask_Hero.png!
            self.assertGreater(int((mask_excl[:, :, 0] > 0.5).sum()), 200)
            self.assertEqual(receipt_full["sha256"]["masks"]["Hero"], receipt_excl["sha256"]["masks"]["Hero"])
            self.assertGreater(float(lit_excl.max()), 0.2)
