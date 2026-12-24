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
            self.assertNotIn("prop_masks", no_meta)
            self.assertNotIn("prop_bboxes", no_meta)
            self.assertNotIn("prop_masks", no_meta["sha256"])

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

            plume_mask = out / "mask_prop_Plume.png"
            plume_mask.write_bytes(b"plume-mask-bytes")
            with_props = render_passes.pass_receipt(
                blend_path=out / "s.blend",
                out_dir=out,
                actors=["Hero"],
                width=128,
                height=128,
                depth_span=(0.5, 4.0),
                prop_masks={"Plume": plume_mask},
                prop_bboxes={"Plume": [70, 12, 105, 44]},
            )
            self.assertEqual(with_props["prop_masks"], {"Plume": str(plume_mask)})
            self.assertEqual(with_props["prop_bboxes"], {"Plume": [70, 12, 105, 44]})
            self.assertEqual(
                with_props["sha256"]["prop_masks"]["Plume"],
                hashlib.sha256(b"plume-mask-bytes").hexdigest(),
            )

            with self.assertRaises(ValueError):
                render_passes.pass_receipt(
                    blend_path=out / "s.blend",
                    out_dir=out,
                    actors=["Hero"],
                    width=128,
                    height=128,
                    depth_span=(0.5, 4.0),
                    prop_bboxes={"Plume": [70, 12, 105, 44]},
                )

    def test_validate_props_and_prop_mask_filename(self):
        self.assertEqual(render_passes.validate_props(None), ())
        self.assertEqual(render_passes.validate_props([]), ())
        self.assertEqual(render_passes.validate_props("Plume, Lantern"), ("Plume", "Lantern"))
        self.assertEqual(render_passes.validate_props(["Plume", "Hat_Charm.001"]), ("Plume", "Hat_Charm.001"))
        self.assertEqual(render_passes.prop_mask_filename("Plume"), "mask_prop_Plume.png")
        self.assertEqual(render_passes.prop_mask_filename("Hat_Charm.001"), "mask_prop_Hat_Charm_001.png")

        for bad in (
            "",
            "   ",
            "Plume,",
            "Plume, plume",
            ["Plume", "PLUME"],
            ["Hat-Plume", "Hat_Plume"],
            "---",
            "../evil",
            "a/b",
            "a\\b",
            "a\x00b",
            ".",
            ".hidden",
            [".hidden"],
            [123],
            123,
            b"Plume",
        ):
            with self.assertRaises(ValueError):
                render_passes.validate_props(bad)  # type: ignore[arg-type]

        with self.assertRaises(ValueError):
            render_passes.validate_props([".hidden"])

    def test_parse_prop_specs_grouped_syntax_and_validation(self):
        self.assertEqual(render_passes.parse_prop_specs(None), ())
        self.assertEqual(render_passes.parse_prop_specs([]), ())
        self.assertEqual(
            render_passes.parse_prop_specs("Regnor shield"),
            (("Regnor shield", ("Regnor shield",)),),
        )
        self.assertEqual(
            render_passes.parse_prop_specs("Pipe=Bowl+Brass rim+Briar stem+Well"),
            (("Pipe", ("Bowl", "Brass rim", "Briar stem", "Well")),),
        )
        self.assertEqual(
            render_passes.parse_prop_specs("Regnor shield, Pipe=Bowl+Brass rim+bowl"),
            (
                ("Regnor shield", ("Regnor shield",)),
                ("Pipe", ("Bowl", "Brass rim")),
            ),
        )
        self.assertEqual(
            render_passes.parse_prop_specs(["Regnor shield", "Pipe=Bowl+Stem"]),
            (
                ("Regnor shield", ("Regnor shield",)),
                ("Pipe", ("Bowl", "Stem")),
            ),
        )
        self.assertEqual(
            render_passes.validate_props("Regnor shield, Pipe=Bowl+Brass rim+Briar stem+Well"),
            ("Regnor shield", "Pipe"),
        )

        for bad in (
            "Pipe=",
            "=Bowl",
            "Pipe=   ",
            "Pipe=A++B",
            "Pipe=+A",
            "Pipe=A+",
            "Pipe=A+../B",
            "Pipe=A+B/C",
            "Pipe=A+B\\C",
            "Pipe=A+B\x00C",
            "Pipe=A+B\nC",
            "Pipe=A+B\rC",
            "Pipe=A, pipe=B",
            "Pipe=A, Pipe",
            "Hat-Pipe=A, Hat_Pipe=B",
            ".hidden=A",
            "../evil=A",
            ["Pipe=A", "pipe=B"],
            [123],
        ):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    render_passes.parse_prop_specs(bad)  # type: ignore[arg-type]

        with TemporaryDirectory() as tmp:
            out = Path(tmp)
            for name in ("lit.png", "depth.png", "lineart.png", "mask_Hero.png"):
                (out / name).write_bytes(b"png")
            mask_p = out / "mask_prop_Pipe.png"
            mask_p.write_bytes(b"pipe-mask")
            with self.assertRaisesRegex(ValueError, "clean prop name"):
                render_passes.pass_receipt(
                    blend_path=out / "s.blend",
                    out_dir=out,
                    actors=["Hero"],
                    width=128,
                    height=128,
                    depth_span=(0.5, 4.0),
                    prop_masks={"Pipe=Bowl": mask_p},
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
                try:
                    arr = np.array(img.pixels[:], dtype=np.float32).reshape(128, 128, 4)
                    # Flip Y because Blender Image.pixels is bottom-up
                    return np.flipud(arr[:, :, :3])
                finally:
                    bpy.data.images.remove(img)

            line_full = _load_rgb(out_full / "lineart.png")
            line_excl = _load_rgb(out_excl / "lineart.png")
            mask_full = _load_rgb(out_full / "mask_Hero.png")
            mask_excl = _load_rgb(out_excl / "mask_Hero.png")
            lit_excl = _load_rgb(out_excl / "lit.png")

            # Feather sits to the right of the main body in camera view; find pixels where full lineart
            # has black ink that disappeared in excluded lineart
            ink_diff = (line_full[:, :, 0] < 0.5) & (line_excl[:, :, 0] > 0.8)
            self.assertGreater(int(ink_diff.sum()), 10)
            # Those same pixels (or adjacent interior) remain lit and masked in mask_Hero.png!
            self.assertGreater(int((mask_excl[:, :, 0] > 0.5).sum()), 200)
            # Compare decoded pixels (ignoring PNG tEXt Date timestamp chunks across sequential renders)
            self.assertTrue(np.array_equal(mask_full, mask_excl))
            self.assertEqual(
                receipt_excl["sha256"]["masks"]["Hero"],
                render_passes.sha256_file(out_excl / "mask_Hero.png"),
            )
            self.assertGreater(float(lit_excl.max()), 0.2)

            # Multi-lineset --lineart-exclude and --props Plume verification
            bpy.ops.wm.open_mainfile(filepath=str(blend_path), load_ui=False, use_scripts=False)
            vl = bpy.context.view_layer
            fs = vl.freestyle_settings
            if not fs.linesets:
                fs.linesets.new("InkLines")
            extra_col = bpy.data.collections.new("ExtraExcludeCol")
            bpy.context.scene.collection.children.link(extra_col)
            extra_ls = fs.linesets.new("ExtraLines")
            extra_ls.select_silhouette = True
            extra_ls.select_contour = True
            extra_ls.select_by_collection = True
            extra_ls.collection = extra_col
            extra_ls.collection_negation = "EXCLUSIVE"
            blend_multi = root / "test_shot_multi.blend"
            bpy.ops.wm.save_as_mainfile(filepath=str(blend_multi))

            out_props = root / "passes_props"
            buf_props = io.StringIO()
            with patch("sys.stdout", buf_props):
                rc_props = render_passes.cli(
                    [
                        "--blend",
                        str(blend_multi),
                        "--out",
                        str(out_props),
                        "--actors",
                        "Hero",
                        "--width",
                        "128",
                        "--height",
                        "128",
                        "--lineart-exclude",
                        "Feather",
                        "--props",
                        "Plume, MissingProp",
                    ]
                )
            self.assertEqual(rc_props, 0)

            # Both linesets were restored after render
            restored_extra = bpy.context.view_layer.freestyle_settings.linesets["ExtraLines"]
            self.assertTrue(restored_extra.select_by_collection)
            self.assertEqual(restored_extra.collection_negation, "EXCLUSIVE")
            self.assertEqual(restored_extra.collection.name, "ExtraExcludeCol")

            # ExtraLines did NOT draw Freestyle lines on excluded Feather either
            line_multi_excl = _load_rgb(out_props / "lineart.png")
            ink_diff_multi = (line_full[:, :, 0] < 0.5) & (line_multi_excl[:, :, 0] > 0.8)
            self.assertGreater(int(ink_diff_multi.sum()), 10)

            # Prop mask, prop bbox, and SHA-256 receipt checks
            receipt_props = json.loads((out_props / "passes.json").read_text(encoding="utf-8"))
            plume_mask_path = (out_props / "mask_prop_Plume.png").resolve()
            missing_mask_path = (out_props / "mask_prop_MissingProp.png").resolve()
            self.assertTrue(plume_mask_path.is_file())
            self.assertTrue(missing_mask_path.is_file())
            self.assertEqual(
                receipt_props["prop_masks"],
                {
                    "Plume": str(plume_mask_path),
                    "MissingProp": str(missing_mask_path),
                },
            )
            self.assertEqual(
                receipt_props["sha256"]["prop_masks"]["Plume"],
                hashlib.sha256(plume_mask_path.read_bytes()).hexdigest(),
            )
            self.assertEqual(
                receipt_props["sha256"]["prop_masks"]["MissingProp"],
                hashlib.sha256(missing_mask_path.read_bytes()).hexdigest(),
            )
            self.assertIsNone(receipt_props["prop_bboxes"]["MissingProp"])
            plume_bbox = receipt_props["prop_bboxes"]["Plume"]
            self.assertIsInstance(plume_bbox, list)
            self.assertEqual(len(plume_bbox), 4)
            px0, py0, px1, py1 = plume_bbox
            self.assertTrue(0 <= px0 < px1 <= 128)
            self.assertTrue(0 <= py0 < py1 <= 128)

            plume_mask_rgb = _load_rgb(plume_mask_path)
            plume_white_px = int((plume_mask_rgb[:, :, 0] > 0.5).sum())
            hero_white_px = int((mask_excl[:, :, 0] > 0.5).sum())
            self.assertGreater(plume_white_px, 20)
            self.assertLess(plume_white_px, hero_white_px)

    def test_matches_object_or_ancestor_stops_before_armature(self):
        class Node:
            def __init__(self, name: str, node_type: str = "MESH", parent: "Node | None" = None):
                self.name = name
                self.type = node_type
                self.parent = parent

        arm = Node("MPFB_Regnor", "ARMATURE")
        shield = Node("Regnor shield", "EMPTY", parent=arm)
        blue_face = Node("Blue face", "MESH", parent=shield)
        unrelated_body = Node("Body_Mesh", "MESH", parent=arm)

        self.assertTrue(render_passes._matches_object_or_ancestor(blue_face, ("regnor shield",)))
        self.assertTrue(render_passes._matches_object_or_ancestor(shield, ("Regnor shield",)))
        # Must NOT walk past ARMATURE ("MPFB_Regnor") to match "Regnor" on unrelated child meshes
        self.assertFalse(render_passes._matches_object_or_ancestor(unrelated_body, ("Regnor",)))

        # Cycle safety
        cyc_a = Node("LoopA", "EMPTY")
        cyc_b = Node("LoopB", "MESH", parent=cyc_a)
        cyc_a.parent = cyc_b
        self.assertFalse(render_passes._matches_object_or_ancestor(cyc_b, ("Missing",)))

    @unittest.skipUnless(_HAS_BPY, "Blender bpy required for parented prop mask and lineart exclusion test")
    def test_blender_parented_prop_ancestor_matching_for_masks_bboxes_and_lineart(self):
        import bpy
        import numpy as np

        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            blend_path = root / "parented_prop.blend"

            bpy.ops.wm.read_factory_settings(use_empty=True)
            scene = bpy.context.scene

            arm_data = bpy.data.armatures.new("MPFB_Hero_Arm")
            arm_obj = bpy.data.objects.new("MPFB_Hero", arm_data)
            scene.collection.objects.link(arm_obj)

            # Actor torso mesh on viewer's left
            bpy.ops.mesh.primitive_cube_add(size=0.5, location=(-0.55, 0.0, 1.0))
            body_obj = bpy.context.active_object
            body_obj.name = "Hero_Body"
            body_obj.parent = arm_obj

            # Parent prop mesh ("Regnor shield") and child mesh ("Blue face") on viewer's right
            bpy.ops.mesh.primitive_cube_add(size=0.26, location=(0.28, 0.0, 1.0))
            shield_parent = bpy.context.active_object
            shield_parent.name = "Regnor shield"
            shield_parent.parent = arm_obj

            bpy.ops.mesh.primitive_cube_add(size=0.28, location=(0.68, 0.0, 1.0))
            blue_face = bpy.context.active_object
            blue_face.name = "Blue face"
            blue_face.parent = shield_parent

            cam_data = bpy.data.cameras.new("Cam")
            cam_obj = bpy.data.objects.new("Cam", cam_data)
            scene.collection.objects.link(cam_obj)
            cam_obj.location = (0.0, -3.2, 1.0)
            look_dir = (arm_obj.location - cam_obj.location)
            look_dir.z = 0.0
            cam_obj.rotation_euler = look_dir.to_track_quat("-Z", "Y").to_euler()
            scene.camera = cam_obj

            light_data = bpy.data.lights.new("Key", type="SUN")
            light_data.energy = 3.0
            light_obj = bpy.data.objects.new("Key", light_data)
            scene.collection.objects.link(light_obj)
            light_obj.location = (0.0, -3.0, 3.0)

            bpy.ops.wm.save_as_mainfile(filepath=str(blend_path))

            out_full = root / "full"
            render_passes.export_passes(
                blend_path=blend_path,
                out_dir=out_full,
                actors=["Hero"],
                width=128,
                height=128,
            )

            out_prop = root / "with_prop"
            receipt = render_passes.export_passes(
                blend_path=blend_path,
                out_dir=out_prop,
                actors=["Hero"],
                width=128,
                height=128,
                lineart_exclude="Regnor shield",
                props="Regnor shield",
            )

            def _load_rgb(path: Path) -> "np.ndarray":
                img = bpy.data.images.load(str(path), check_existing=False)
                try:
                    arr = np.array(img.pixels[:], dtype=np.float32).reshape(128, 128, 4)
                    return np.flipud(arr[:, :, :3])
                finally:
                    bpy.data.images.remove(img)

            # Both parent ("Regnor shield") and child ("Blue face") contribute to prop_bboxes & mask
            bbox = receipt["prop_bboxes"]["Regnor shield"]
            self.assertIsNotNone(bbox)
            assert bbox is not None
            x0, y0, x1, y1 = bbox
            # Parent sits near x~0.28 (center+right) and child extends further right past x=90
            self.assertGreater(x1 - x0, 28)

            prop_mask = _load_rgb(out_prop / "mask_prop_Regnor_shield.png")
            white_ys, white_xs = np.nonzero(prop_mask[:, :, 0] > 0.5)
            self.assertGreater(int(white_xs.size), 200)
            # Child "Blue face" on right half (x >= 85) is solid white in mask
            self.assertGreater(int((white_xs >= 85).sum()), 50)
            # Actor body on left half (x <= 50) is NOT in prop mask
            self.assertEqual(int((white_xs <= 50).sum()), 0)

            # Freestyle lineart excludes BOTH parent and child "Blue face" while preserving Hero_Body lines
            line_full = _load_rgb(out_full / "lineart.png")
            line_excl = _load_rgb(out_prop / "lineart.png")
            # On right half (Blue face / shield), full lineart has ink that disappears when excluded
            right_removed = (line_full[:, 70:, 0] < 0.5) & (line_excl[:, 70:, 0] > 0.8)
            self.assertGreater(int(right_removed.sum()), 20)
            # On left half (Hero_Body), black Freestyle lines remain intact
            self.assertGreater(int((line_excl[:, :55, 0] < 0.5).sum()), 20)

    @unittest.skipUnless(_HAS_BPY, "Blender bpy required for grouped prop mask export test")
    def test_blender_grouped_prop_spec_combines_parts_into_single_mask_and_bbox(self):
        import bpy
        import numpy as np

        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            blend_path = root / "grouped_prop.blend"

            bpy.ops.wm.read_factory_settings(use_empty=True)
            scene = bpy.context.scene

            arm_data = bpy.data.armatures.new("MPFB_Hero_Arm")
            arm_obj = bpy.data.objects.new("MPFB_Hero", arm_data)
            scene.collection.objects.link(arm_obj)

            # Actor body near center-top
            bpy.ops.mesh.primitive_cube_add(size=0.45, location=(0.0, 0.0, 1.55))
            body_obj = bpy.context.active_object
            body_obj.name = "Hero_Body"
            body_obj.parent = arm_obj

            # Two separate prop parts on viewer's left and viewer's right (unparented to each other)
            bpy.ops.mesh.primitive_cube_add(size=0.30, location=(-0.65, 0.0, 0.85))
            part_a = bpy.context.active_object
            part_a.name = "PartA_Bowl"
            part_a.parent = arm_obj

            bpy.ops.mesh.primitive_cube_add(size=0.30, location=(0.65, 0.0, 0.85))
            part_b = bpy.context.active_object
            part_b.name = "PartB_Stem"
            part_b.parent = arm_obj

            from mathutils import Vector

            cam_data = bpy.data.cameras.new("Cam")
            cam_obj = bpy.data.objects.new("Cam", cam_data)
            scene.collection.objects.link(cam_obj)
            cam_obj.location = (0.0, -3.2, 1.15)
            look_dir = Vector((0.0, 0.0, 1.15)) - cam_obj.location
            cam_obj.rotation_euler = look_dir.to_track_quat("-Z", "Y").to_euler()
            scene.camera = cam_obj

            light_data = bpy.data.lights.new("Key", type="SUN")
            light_data.energy = 3.0
            light_obj = bpy.data.objects.new("Key", light_data)
            scene.collection.objects.link(light_obj)
            light_obj.location = (0.0, -3.0, 3.0)

            bpy.ops.wm.save_as_mainfile(filepath=str(blend_path))

            out_dir = root / "passes_grouped"
            buf = io.StringIO()
            with patch("sys.stdout", buf):
                rc = render_passes.cli(
                    [
                        "--blend",
                        str(blend_path),
                        "--out",
                        str(out_dir),
                        "--actors",
                        "Hero",
                        "--width",
                        "128",
                        "--height",
                        "128",
                        "--props",
                        "Combo=PartA+PartB",
                    ]
                )
            self.assertEqual(rc, 0)

            receipt = json.loads((out_dir / "passes.json").read_text(encoding="utf-8"))
            combo_mask_path = (out_dir / "mask_prop_Combo.png").resolve()
            self.assertTrue(combo_mask_path.is_file())
            self.assertEqual(receipt["prop_masks"], {"Combo": str(combo_mask_path)})
            self.assertEqual(
                receipt["sha256"]["prop_masks"]["Combo"],
                hashlib.sha256(combo_mask_path.read_bytes()).hexdigest(),
            )
            bbox = receipt["prop_bboxes"]["Combo"]
            self.assertIsNotNone(bbox)
            assert bbox is not None
            x0, y0, x1, y1 = bbox
            # Bbox spans across both PartA (left) and PartB (right)
            self.assertLess(x0, 45)
            self.assertGreater(x1, 83)

            img = bpy.data.images.load(str(combo_mask_path), check_existing=False)
            try:
                arr = np.flipud(
                    np.array(img.pixels[:], dtype=np.float32).reshape(128, 128, 4)[:, :, :3]
                )
            finally:
                bpy.data.images.remove(img)
            # Both left (PartA) and right (PartB) halves contain white mask pixels; top Hero_Body has none
            self.assertGreater(int((arr[:, :50, 0] > 0.5).sum()), 40)
            self.assertGreater(int((arr[:, 78:, 0] > 0.5).sum()), 40)
            self.assertEqual(int((arr[:35, :, 0] > 0.5).sum()), 0)

    @unittest.skipUnless(_HAS_BPY, "Blender bpy required for lineart-exclude occlusion test")
    def test_blender_lineart_exclude_occludes_background_lines(self):
        import bpy
        import numpy as np
        from mathutils import Vector

        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            blend_path = root / "occl.blend"

            bpy.ops.wm.read_factory_settings(use_empty=True)
            scene = bpy.context.scene

            arm_data = bpy.data.armatures.new("MPFB_Hero_Arm")
            arm_obj = bpy.data.objects.new("MPFB_Hero", arm_data)
            scene.collection.objects.link(arm_obj)

            # Background horizontal bar spanning across camera center (produces strong Freestyle horizontal lines)
            bpy.ops.mesh.primitive_cube_add(size=1.0, location=(0.0, 2.5, 1.2))
            bg_bar = bpy.context.active_object
            bg_bar.name = "BgShelf"
            bg_bar.scale = (4.0, 0.2, 0.08)

            # Foreground excluded prop sitting directly in front of the background bar center
            bpy.ops.mesh.primitive_plane_add(size=0.9, location=(0.0, -0.5, 1.2))
            fg_prop = bpy.context.active_object
            fg_prop.name = "ExcludedFeather"
            fg_prop.rotation_euler = (math.pi / 2.0, 0.0, 0.0)
            fg_prop.parent = arm_obj

            cam_data = bpy.data.cameras.new("Cam")
            cam_obj = bpy.data.objects.new("Cam", cam_data)
            scene.collection.objects.link(cam_obj)
            cam_obj.location = (0.0, -3.2, 1.2)
            look_dir = Vector((0.0, 0.0, 1.2)) - cam_obj.location
            cam_obj.rotation_euler = look_dir.to_track_quat("-Z", "Y").to_euler()
            scene.camera = cam_obj

            bpy.ops.wm.save_as_mainfile(filepath=str(blend_path))

            out_dir = root / "passes_occl"
            buf = io.StringIO()
            with patch("sys.stdout", buf):
                rc = render_passes.cli(
                    [
                        "--blend",
                        str(blend_path),
                        "--out",
                        str(out_dir),
                        "--actors",
                        "Hero",
                        "--width",
                        "128",
                        "--height",
                        "128",
                        "--lineart-exclude",
                        "ExcludedFeather",
                    ]
                )
            self.assertEqual(rc, 0)

            img = bpy.data.images.load(str(out_dir / "lineart.png"), check_existing=False)
            try:
                line = np.flipud(
                    np.array(img.pixels[:], dtype=np.float32).reshape(128, 128, 4)[:, :, :3]
                )
            finally:
                bpy.data.images.remove(img)
            # Background horizontal lines remain visible at left and right flanks
            self.assertGreater(int((line[52:76, :20, 0] < 0.5).sum()), 10)
            self.assertGreater(int((line[52:76, 108:, 0] < 0.5).sum()), 10)
            # Foreground excluded prop center must NOT have background horizontal lines bleeding through it
            self.assertEqual(int((line[54:74, 54:74, 0] < 0.5).sum()), 0)
            self.assertFalse((out_dir / ".lineart_exclude_mask.tmp.png").exists())
            self.assertFalse((out_dir / ".lineart.png.occl.tmp.png").exists())

            # Adding a non-excluded foreground occluder in front of the excluded plane keeps its own lines intact
            bpy.ops.wm.open_mainfile(filepath=str(blend_path), load_ui=False, use_scripts=False)
            bpy.ops.mesh.primitive_cube_add(size=0.32, location=(0.0, -1.2, 1.2))
            front_box = bpy.context.active_object
            front_box.name = "FrontActorBox"
            front_box.parent = bpy.data.objects["MPFB_Hero"]
            bpy.ops.wm.save_as_mainfile(filepath=str(blend_path))
            out_dir2 = root / "passes_occl_front"
            with patch("sys.stdout", io.StringIO()):
                rc2 = render_passes.cli(
                    [
                        "--blend", str(blend_path), "--out", str(out_dir2),
                        "--actors", "Hero", "--width", "128", "--height", "128",
                        "--lineart-exclude", "ExcludedFeather",
                    ]
                )
            self.assertEqual(rc2, 0)
            img2 = bpy.data.images.load(str(out_dir2 / "lineart.png"), check_existing=False)
            try:
                line2 = np.flipud(
                    np.array(img2.pixels[:], dtype=np.float32).reshape(128, 128, 4)[:, :, :3]
                )
            finally:
                bpy.data.images.remove(img2)
            # Non-excluded front box silhouette edges survive in center region
            self.assertGreater(int((line2[48:80, 48:80, 0] < 0.5).sum()), 12)
            self.assertFalse((out_dir2 / ".lineart_exclude_mask.tmp.png").exists())
            self.assertFalse((out_dir2 / ".lineart.png.occl.tmp.png").exists())

    def test_classify_view_direction_and_pass_receipt_head_validation(self):
        # Ray points from camera to target: camera at (0, -3, 0) -> target (0, 0, 0) gives ray (0, 1, 0).
        self.assertEqual(
            render_passes.classify_view_direction((0.0, -1.0, 0.0), (0.0, 3.0, 0.0)),
            "toward camera",
        )
        self.assertEqual(
            render_passes.classify_view_direction((0.0, 1.0, 0.0), (0.0, 3.0, 0.0)),
            "away from camera",
        )
        self.assertEqual(
            render_passes.classify_view_direction((1.0, 0.0, 0.0), (0.0, 3.0, 0.0)),
            "profile",
        )
        self.assertEqual(
            render_passes.classify_view_direction((-0.5, -0.5, 0.0), (0.0, 1.0, 0.0)),
            "toward camera",
        )
        self.assertEqual(
            render_passes.classify_view_direction((0.6, -0.6, 0.0), (0.0, 1.0, 0.0)),
            "toward camera",
        )
        self.assertEqual(
            render_passes.classify_view_direction((0.8, -0.5, 0.0), (0.0, 1.0, 0.0)),
            "profile",
        )
        for bad in ((0.0, 0.0, 0.0), (1.0, 0.0), (float("nan"), 0.0, 1.0), "bad"):
            with self.assertRaises(ValueError):
                render_passes.classify_view_direction(bad, (0.0, 1.0, 0.0))

        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            blend = root / "shot.blend"
            out = root / "passes"
            out.mkdir()
            for fname in ("lit.png", "depth.png", "lineart.png", "mask_HeroA.png"):
                (out / fname).write_bytes(b"png")

            # Backwards compatible when head_azimuth_deg and head_view are omitted
            legacy = render_passes.pass_receipt(
                blend_path=blend,
                out_dir=out,
                actors=["HeroA"],
                width=64,
                height=64,
                depth_span=(0.5, 4.0),
                actor_metadata={"HeroA": {"camera_azimuth_deg": 25.0, "head_bbox": [8, 8, 32, 32]}},
            )
            self.assertEqual(legacy["actors"]["HeroA"]["camera_azimuth_deg"], 25.0)
            self.assertNotIn("head_azimuth_deg", legacy["actors"]["HeroA"])

            # Valid optional head metadata passes
            with_head = render_passes.pass_receipt(
                blend_path=blend,
                out_dir=out,
                actors=["HeroA"],
                width=64,
                height=64,
                depth_span=(0.5, 4.0),
                actor_metadata={
                    "HeroA": {
                        "camera_azimuth_deg": 180.0,
                        "head_azimuth_deg": -90.0,
                        "head_view": "profile",
                        "head_bbox": [8, 8, 32, 32],
                    }
                },
            )
            self.assertEqual(with_head["actors"]["HeroA"]["head_azimuth_deg"], -90.0)
            self.assertEqual(with_head["actors"]["HeroA"]["head_view"], "profile")

            # None values are allowed
            with_none = render_passes.pass_receipt(
                blend_path=blend,
                out_dir=out,
                actors=["HeroA"],
                width=64,
                height=64,
                depth_span=(0.5, 4.0),
                actor_metadata={
                    "HeroA": {
                        "camera_azimuth_deg": 0.0,
                        "head_azimuth_deg": None,
                        "head_view": None,
                    }
                },
            )
            self.assertIsNone(with_none["actors"]["HeroA"]["head_azimuth_deg"])
            self.assertIsNone(with_none["actors"]["HeroA"]["head_view"])

            # Invalid head_azimuth_deg or head_view raises ValueError
            for bad_az in (181.0, -181.0, float("nan"), True, "90"):
                with self.assertRaises(ValueError):
                    render_passes.pass_receipt(
                        blend_path=blend,
                        out_dir=out,
                        actors=["HeroA"],
                        width=64,
                        height=64,
                        depth_span=(0.5, 4.0),
                        actor_metadata={"HeroA": {"head_azimuth_deg": bad_az}},
                    )
            for bad_view in ("front", "rear", 123, True):
                with self.assertRaises(ValueError):
                    render_passes.pass_receipt(
                        blend_path=blend,
                        out_dir=out,
                        actors=["HeroA"],
                        width=64,
                        height=64,
                        depth_span=(0.5, 4.0),
                        actor_metadata={"HeroA": {"head_view": bad_view}},
                    )

    @unittest.skipUnless(_HAS_BPY, "Blender bpy required for independent head-bone orientation test")
    def test_blender_independent_head_bone_orientation_export(self):
        import bpy
        from mathutils import Euler, Vector

        def _build_rig_with_head(
            blend_path: Path,
            *,
            armature_yaw_deg: float,
            head_yaw_deg: float,
            include_head_bone: bool = True,
        ) -> None:
            bpy.ops.wm.read_factory_settings(use_empty=True)
            scene = bpy.context.scene

            arm_data = bpy.data.armatures.new("MPFB_HeroA_Arm")
            arm_obj = bpy.data.objects.new("MPFB_HeroA", arm_data)
            scene.collection.objects.link(arm_obj)
            bpy.context.view_layer.objects.active = arm_obj

            if include_head_bone:
                bpy.ops.object.mode_set(mode="EDIT")
                bone = arm_data.edit_bones.new("Head")
                bone.head = (0.0, 0.0, 1.5)
                bone.tail = (0.0, 0.0, 1.8)
                bpy.ops.object.mode_set(mode="OBJECT")

            arm_obj.rotation_euler = Euler((0.0, 0.0, math.radians(armature_yaw_deg)), "XYZ")

            if include_head_bone:
                bpy.ops.object.mode_set(mode="POSE")
                head_pb = arm_obj.pose.bones["Head"]
                head_pb.rotation_mode = "XYZ"
                # A vertical bone's local +Y axis is world +Z, so yawing the head rotates around local Y.
                head_pb.rotation_euler = Euler((0.0, math.radians(head_yaw_deg), 0.0), "XYZ")
                bpy.ops.object.mode_set(mode="OBJECT")

            bpy.ops.mesh.primitive_cube_add(size=0.4, location=(0.0, 0.0, 1.6))
            mesh_obj = bpy.context.active_object
            mesh_obj.name = "HeroA_HeadMesh"
            mesh_obj.parent = arm_obj

            cam_data = bpy.data.cameras.new("Cam")
            cam_obj = bpy.data.objects.new("Cam", cam_data)
            scene.collection.objects.link(cam_obj)
            cam_obj.location = (0.0, -3.5, 1.6)
            look_dir = Vector((0.0, 0.0, 1.6)) - cam_obj.location
            cam_obj.rotation_euler = look_dir.to_track_quat("-Z", "Y").to_euler()
            scene.camera = cam_obj

            light_data = bpy.data.lights.new("Key", type="SUN")
            light_data.energy = 2.0
            light_obj = bpy.data.objects.new("Key", light_data)
            scene.collection.objects.link(light_obj)
            light_obj.location = (0.0, -3.0, 3.0)

            bpy.ops.wm.save_as_mainfile(filepath=str(blend_path))

        with TemporaryDirectory() as tmp:
            root = Path(tmp)

            # Case 1: Armature rotated 180 deg (body away), Head pose bone rotated 90 deg to profile
            blend_profile = root / "body_away_head_profile.blend"
            _build_rig_with_head(blend_profile, armature_yaw_deg=180.0, head_yaw_deg=90.0)
            receipt_profile = render_passes.export_passes(
                blend_path=blend_profile,
                out_dir=root / "out_profile",
                actors=["HeroA"],
                width=64,
                height=64,
            )
            meta_profile = receipt_profile["actors"]["HeroA"]
            self.assertAlmostEqual(abs(meta_profile["camera_azimuth_deg"]), 180.0, delta=1.0)
            self.assertAlmostEqual(abs(meta_profile["head_azimuth_deg"]), 90.0, delta=1.0)
            self.assertEqual(meta_profile["head_view"], "profile")

            # Case 2: Armature facing camera (0 deg), Head pose bone rotated 150 deg away
            blend_head_away = root / "body_front_head_away.blend"
            _build_rig_with_head(blend_head_away, armature_yaw_deg=0.0, head_yaw_deg=150.0)
            receipt_away = render_passes.export_passes(
                blend_path=blend_head_away,
                out_dir=root / "out_away",
                actors=["HeroA"],
                width=64,
                height=64,
            )
            meta_away = receipt_away["actors"]["HeroA"]
            self.assertAlmostEqual(meta_away["camera_azimuth_deg"], 0.0, delta=1.0)
            self.assertGreater(abs(meta_away["head_azimuth_deg"]), 115.0)
            self.assertEqual(meta_away["head_view"], "away from camera")

            # Case 3: Missing Head bone exports None cleanly without failing
            blend_no_head = root / "no_head_bone.blend"
            _build_rig_with_head(
                blend_no_head, armature_yaw_deg=0.0, head_yaw_deg=0.0, include_head_bone=False
            )
            receipt_no_head = render_passes.export_passes(
                blend_path=blend_no_head,
                out_dir=root / "out_no_head",
                actors=["HeroA"],
                width=64,
                height=64,
            )
            meta_no_head = receipt_no_head["actors"]["HeroA"]
            self.assertAlmostEqual(meta_no_head["camera_azimuth_deg"], 0.0, delta=1.0)
            self.assertIsNone(meta_no_head["head_azimuth_deg"])
            self.assertIsNone(meta_no_head["head_view"])

    def test_overlay_props_blender_holdout_occlusion_and_comic_ink_rgba(self):
        if not _HAS_BPY:
            self.skipTest("Blender bpy unavailable")
        bpy = _REAL_BPY
        import numpy as np
        from mathutils import Vector

        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            blend_path = root / "holdout_scene.blend"
            bpy.ops.wm.read_factory_settings(use_empty=True)
            scene = bpy.context.scene
            # Back prop sphere on left/center (bright red); occluder cube in front on RIGHT half only!
            bpy.ops.mesh.primitive_uv_sphere_add(radius=0.35, location=(0.0, 0.0, 1.0))
            prop = bpy.context.active_object
            prop.name = "TargetGem"
            mat_p = bpy.data.materials.new("GemRed")
            mat_p.use_nodes = True
            bsdf = next(n for n in mat_p.node_tree.nodes if n.type == "BSDF_PRINCIPLED")
            bsdf.inputs["Base Color"].default_value = (0.9, 0.1, 0.1, 1.0)
            prop.data.materials.append(mat_p)

            bpy.ops.mesh.primitive_cube_add(size=0.8, location=(0.42, -0.7, 1.0))
            occluder = bpy.context.active_object
            occluder.name = "FrontWall"
            # Minimal armature so export_passes matches actor
            arm_data = bpy.data.armatures.new("HeroA")
            rig = bpy.data.objects.new("HeroA", arm_data)
            scene.collection.objects.link(rig)

            ld = bpy.data.lights.new("Key", "AREA")
            ld.energy = 250.0
            ld.size = 1.5
            lo = bpy.data.objects.new("Key", ld)
            scene.collection.objects.link(lo)
            lo.location = Vector((-1.2, -2.2, 2.2))
            lo.rotation_euler = (Vector((0.0, 0.0, 1.0)) - lo.location).normalized().to_track_quat("-Z", "Y").to_euler()

            cd = bpy.data.cameras.new("Cam")
            co = bpy.data.objects.new("Cam", cd)
            scene.collection.objects.link(co)
            scene.camera = co
            co.location = Vector((0.0, -2.6, 1.0))
            co.rotation_euler = (Vector((0.0, 0.0, 1.0)) - co.location).normalized().to_track_quat("-Z", "Y").to_euler()
            bpy.ops.wm.save_as_mainfile(filepath=str(blend_path))

            out_dir = root / "out_ov"
            receipt = render_passes.export_passes(
                blend_path=blend_path,
                out_dir=out_dir,
                actors=["HeroA"],
                width=96,
                height=96,
                overlay_props="Gem=TargetGem",
                overlay_supersample=2,
            )
            self.assertIn("prop_overlays", receipt)
            self.assertIn("Gem", receipt["prop_overlays"])
            self.assertIn("Gem", receipt["sha256"]["prop_overlays"])
            ov_path = Path(receipt["prop_overlays"]["Gem"]["path"])
            self.assertTrue(ov_path.is_file())
            img = bpy.data.images.load(str(ov_path), check_existing=False)
            try:
                self.assertEqual(tuple(img.size), (96, 96))
                arr = np.flipud(np.asarray(img.pixels[:], dtype=np.float32).reshape((96, 96, 4)))
                # Left side of sphere is visible (opaque red + contour ink); right half is occluded by FrontWall (transparent!)
                self.assertGreater(float(arr[48, 36, 3]), 0.8)
                self.assertLess(float(arr[48, 56, 3]), 0.05)
                # Corners are transparent
                self.assertLess(float(arr[2, 2, 3]), 0.01)
            finally:
                bpy.data.images.remove(img)

    def test_overlay_props_preserves_dark_world_instead_of_white_ambient_leak(self):
        if not _HAS_BPY:
            self.skipTest("Blender bpy unavailable")
        bpy = _REAL_BPY
        import numpy as np
        from mathutils import Vector

        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            blend_path = root / "dark_world.blend"
            bpy.ops.wm.read_factory_settings(use_empty=True)
            scene = bpy.context.scene
            # Pure-black world and zero scene lights: if RenderPassesWhite leaks, white diffuse sphere glows bright.
            world = bpy.data.worlds.new("PitchBlackWorld")
            world.use_nodes = True
            bg = world.node_tree.nodes.get("Background")
            bg.inputs["Color"].default_value = (0.0, 0.0, 0.0, 1.0)
            bg.inputs["Strength"].default_value = 0.0
            scene.world = world

            bpy.ops.mesh.primitive_uv_sphere_add(radius=0.4, location=(0.0, 0.0, 1.0))
            prop = bpy.context.active_object
            prop.name = "TargetBall"
            mat_p = bpy.data.materials.new("MatteWhite")
            mat_p.use_nodes = True
            bsdf = next(n for n in mat_p.node_tree.nodes if n.type == "BSDF_PRINCIPLED")
            bsdf.inputs["Base Color"].default_value = (0.95, 0.95, 0.95, 1.0)
            bsdf.inputs["Roughness"].default_value = 1.0
            prop.data.materials.append(mat_p)

            arm_data = bpy.data.armatures.new("HeroA")
            rig = bpy.data.objects.new("HeroA", arm_data)
            scene.collection.objects.link(rig)

            cd = bpy.data.cameras.new("Cam")
            co = bpy.data.objects.new("Cam", cd)
            scene.collection.objects.link(co)
            scene.camera = co
            co.location = Vector((0.0, -2.5, 1.0))
            co.rotation_euler = (Vector((0.0, 0.0, 1.0)) - co.location).normalized().to_track_quat("-Z", "Y").to_euler()
            bpy.ops.wm.save_as_mainfile(filepath=str(blend_path))

            receipt = render_passes.export_passes(
                blend_path=blend_path,
                out_dir=root / "out_dark",
                actors=["HeroA"],
                width=64,
                height=64,
                overlay_props="Ball=TargetBall",
                overlay_supersample=2,
            )
            ov_path = Path(receipt["prop_overlays"]["Ball"]["path"])
            img = bpy.data.images.load(str(ov_path), check_existing=False)
            try:
                arr = np.flipud(np.asarray(img.pixels[:], dtype=np.float32).reshape((64, 64, 4)))
                vis = arr[:, :, 3] > 0.8
                self.assertGreater(int(vis.sum()), 50)
                self.assertLess(float(arr[vis, :3].mean()), 0.15)
            finally:
                bpy.data.images.remove(img)

    def test_overlay_props_material_id_pass_resets_exposure_for_boundary_ink(self):
        if not _HAS_BPY:
            self.skipTest("Blender bpy unavailable")
        bpy = _REAL_BPY
        import numpy as np
        from mathutils import Vector

        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            blend_path = root / "exposure_id.blend"
            bpy.ops.wm.read_factory_settings(use_empty=True)
            scene = bpy.context.scene
            # Strongly negative exposure would crush Pass B raw linear material IDs below mat_edge_threshold.
            scene.view_settings.view_transform = "Standard"
            scene.view_settings.exposure = -2.5
            scene.view_settings.gamma = 0.6

            bpy.ops.mesh.primitive_plane_add(size=1.2, location=(0.0, 0.0, 1.0))
            plane = bpy.context.active_object
            plane.name = "SplitProp"
            plane.rotation_euler = (math.pi / 2.0, 0.0, 0.0)
            bpy.ops.object.mode_set(mode="EDIT")
            bpy.ops.mesh.subdivide(number_cuts=1)
            bpy.ops.object.mode_set(mode="OBJECT")

            # Identical bright gray color on both halves so ONLY the material-ID boundary draws the center ink line.
            mat_a = bpy.data.materials.new("MatA")
            mat_b = bpy.data.materials.new("MatB")
            for m in (mat_a, mat_b):
                m.use_nodes = True
                bsdf = next(n for n in m.node_tree.nodes if n.type == "BSDF_PRINCIPLED")
                bsdf.inputs["Base Color"].default_value = (0.8, 0.8, 0.8, 1.0)
                bsdf.inputs["Emission Color"].default_value = (0.8, 0.8, 0.8, 1.0)
                bsdf.inputs["Emission Strength"].default_value = 4.0
                bsdf.inputs["Roughness"].default_value = 1.0
                plane.data.materials.append(m)
            for poly in plane.data.polygons:
                poly.material_index = 0 if poly.center.x < 0.0 else 1

            arm_data = bpy.data.armatures.new("HeroA")
            rig = bpy.data.objects.new("HeroA", arm_data)
            scene.collection.objects.link(rig)

            ld = bpy.data.lights.new("Key", "AREA")
            ld.energy = 800.0
            ld.size = 2.0
            lo = bpy.data.objects.new("Key", ld)
            scene.collection.objects.link(lo)
            lo.location = Vector((0.0, -2.5, 1.0))
            lo.rotation_euler = (Vector((0.0, 0.0, 1.0)) - lo.location).normalized().to_track_quat("-Z", "Y").to_euler()

            cd = bpy.data.cameras.new("Cam")
            co = bpy.data.objects.new("Cam", cd)
            scene.collection.objects.link(co)
            scene.camera = co
            co.location = Vector((0.0, -2.2, 1.0))
            co.rotation_euler = (Vector((0.0, 0.0, 1.0)) - co.location).normalized().to_track_quat("-Z", "Y").to_euler()
            bpy.ops.wm.save_as_mainfile(filepath=str(blend_path))

            receipt = render_passes.export_passes(
                blend_path=blend_path,
                out_dir=root / "out_exp",
                actors=["HeroA"],
                width=96,
                height=96,
                overlay_props="Split=SplitProp",
                overlay_supersample=2,
            )
            ov_path = Path(receipt["prop_overlays"]["Split"]["path"])
            img = bpy.data.images.load(str(ov_path), check_existing=False)
            try:
                arr = np.flipud(np.asarray(img.pixels[:], dtype=np.float32).reshape((96, 96, 4)))
                # Vertical center seam (x=46..50, interior y=30..66) must carry dark material-ID ink relative to adjacent flats.
                seam_luma = float(arr[30:66, 47:49, :3].mean(axis=(0, 2)).min())
                side_luma = float(arr[30:66, 30:40, :3].mean())
                self.assertGreater(side_luma - seam_luma, 0.10, (side_luma, seam_luma))
            finally:
                bpy.data.images.remove(img)


if __name__ == "__main__":
    unittest.main()
