from __future__ import annotations

from contextlib import redirect_stdout
import importlib.util
import io
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import prompt_builder


class PromptBuilderTests(unittest.TestCase):
    def test_importable_without_blender_pil_or_mflux(self):
        spec = importlib.util.spec_from_file_location(
            "_prompt_builder_isolated_test", prompt_builder.__file__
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
                "mflux": None,
            },
        ):
            spec.loader.exec_module(isolated)
        self.assertEqual(isolated.project_anatomical_side("R", 0.0), "viewer's left")
        self.assertEqual(isolated.project_anatomical_side("L", 0.0), "viewer's right")

    def test_project_anatomical_side_matches_blender_rig_azimuths(self):
        # 0 deg = front camera at (0, -dist) looking +Y: R (-X) is viewer's left, L (+X) is viewer's right
        self.assertEqual(prompt_builder.project_anatomical_side("R", 0.0), "viewer's left")
        self.assertEqual(prompt_builder.project_anatomical_side("L", 0.0), "viewer's right")

        # +/-38 deg 3/4 bust angles: both sides remain visible
        self.assertEqual(prompt_builder.project_anatomical_side("R", 38.0), "viewer's left")
        self.assertEqual(prompt_builder.project_anatomical_side("L", 38.0), "viewer's right")
        self.assertEqual(prompt_builder.project_anatomical_side("R", -38.0), "viewer's left")
        self.assertEqual(prompt_builder.project_anatomical_side("L", -38.0), "viewer's right")

        # +80 deg (camera orbited toward hero's anatomical left +X): R is occluded on far side
        self.assertEqual(prompt_builder.project_anatomical_side("R", 80.0), "far side")
        self.assertEqual(prompt_builder.project_anatomical_side("L", 80.0), "viewer's right")

        # -80 deg (camera orbited toward hero's anatomical right -X): L is occluded on far side
        self.assertEqual(prompt_builder.project_anatomical_side("L", -80.0), "far side")
        self.assertEqual(prompt_builder.project_anatomical_side("R", -80.0), "viewer's left")

        # +/-180 deg rear view: L (+X) flips to viewer's left, R (-X) flips to viewer's right
        self.assertEqual(prompt_builder.project_anatomical_side("L", 180.0), "viewer's left")
        self.assertEqual(prompt_builder.project_anatomical_side("R", 180.0), "viewer's right")
        self.assertEqual(prompt_builder.project_anatomical_side("L", -180.0), "viewer's left")
        self.assertEqual(prompt_builder.project_anatomical_side("R", -180.0), "viewer's right")

        # Rear 3/4 views (+/-140 deg)
        self.assertEqual(prompt_builder.project_anatomical_side("L", 140.0), "viewer's left")
        self.assertEqual(prompt_builder.project_anatomical_side("R", 140.0), "viewer's right")
        self.assertEqual(prompt_builder.project_anatomical_side("L", -140.0), "viewer's left")
        self.assertEqual(prompt_builder.project_anatomical_side("R", -140.0), "viewer's right")

        # Periodicity outside [-180, 180]
        self.assertEqual(prompt_builder.project_anatomical_side("R", 360.0), "viewer's left")
        self.assertEqual(prompt_builder.project_anatomical_side("L", -270.0), "viewer's right")
        self.assertEqual(prompt_builder.project_anatomical_side("R", -270.0), "far side")
        self.assertEqual(prompt_builder.project_anatomical_side("R", 270.0), "viewer's left")

        for bad_side in ("left", "right", "C", "", None):
            with self.assertRaises(ValueError):
                prompt_builder.project_anatomical_side(bad_side, 0.0)  # type: ignore[arg-type]
        for bad_az in (True, float("nan"), float("inf"), "0"):
            with self.assertRaises(ValueError):
                prompt_builder.project_anatomical_side("L", bad_az)  # type: ignore[arg-type]

    def test_compose_character_prompt_resolves_and_omits_asymmetric_props(self):
        profile = {
            "trigger": "wulfric_char",
            "appearance": "pale tiefling man with ash-grey skin, sharp cheekbones, clean-shaven jaw",
            "hair": "swept-back silver hair off his brow",
            "wardrobe": "charcoal wool coat with high collar",
            "asymmetric_props": [
                {"side": "R", "text": "curved scar on his {side} temple"},
                {"side": "L", "text": "dark leather quiver over {side} shoulder"},
            ],
        }

        front = prompt_builder.compose_character_prompt(
            profile,
            angle_label="front bust portrait",
            camera_azimuth_deg=0.0,
            expression="calm guarded gaze",
            action="hand resting on coat lapel",
        )
        self.assertIn("tmr_ink_style", front)
        self.assertIn("wulfric_char", front)
        self.assertIn("curved scar on his right temple (viewer's left)", front)
        self.assertIn("dark leather quiver over left shoulder (viewer's right)", front)
        self.assertIn("calm guarded gaze", front)
        self.assertIn("hand resting on coat lapel", front)
        self.assertIn("warm amber rim light and deep slate-indigo shadow pools", front)

        # +80 deg profile: R temple scar is occluded on far side and omitted; L quiver remains visible
        left_profile = prompt_builder.compose_character_prompt(
            profile,
            angle_label="three-quarter left profile",
            camera_azimuth_deg=80.0,
        )
        self.assertNotIn("scar", left_profile)
        self.assertIn("dark leather quiver over left shoulder (viewer's right)", left_profile)

        # Rear view 180 deg: L quiver flips to viewer's left, R scar flips to viewer's right
        rear = prompt_builder.compose_character_prompt(
            profile,
            angle_label="rear view",
            camera_azimuth_deg=180.0,
        )
        self.assertIn("curved scar on his right temple (viewer's right)", rear)
        self.assertIn("dark leather quiver over left shoulder (viewer's left)", rear)

    def test_guards_negative_phrases_and_stray_candlelight(self):
        profile = {"appearance": "elf ranger with bare ear"}
        for bad_expr in (
            "bare ear with no earrings",
            "not smiling",
            "portrait without hat",
            "never frowning",
            "avoid soft edges",
            "don't smile",
        ):
            with self.assertRaises(ValueError):
                prompt_builder.compose_character_prompt(
                    profile,
                    angle_label="front portrait",
                    camera_azimuth_deg=0.0,
                    expression=bad_expr,
                )

        # Stray candlelight rejected when scene_has_candle=False
        with self.assertRaisesRegex(ValueError, "candlelight"):
            prompt_builder.compose_character_prompt(
                profile,
                angle_label="front portrait",
                camera_azimuth_deg=0.0,
                lighting="warm amber candlelight",
            )

        # Allowed when scene_has_candle=True
        ok = prompt_builder.compose_character_prompt(
            profile,
            angle_label="front portrait",
            camera_azimuth_deg=0.0,
            lighting="warm amber candlelight",
            scene_has_candle=True,
        )
        self.assertIn("warm amber candlelight", ok)

    def test_cli_outputs_composed_prompt(self):
        with TemporaryDirectory() as tmp:
            profile_path = Path(tmp) / "hero.json"
            profile_path.write_text(
                json.dumps(
                    {
                        "appearance": "tall half-elf ranger",
                        "asymmetric_props": [
                            {"side": "L", "text": "recurve bow slung on {side}"},
                        ],
                    }
                ),
                encoding="utf-8",
            )
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = prompt_builder.cli(
                    [
                        "--profile",
                        str(profile_path),
                        "--angle",
                        "three-quarter bust",
                        "--azimuth",
                        "-38",
                    ]
                )
            self.assertEqual(rc, 0)
            out = buf.getvalue().strip()
            self.assertIn("recurve bow slung on left side (viewer's right)", out)


if __name__ == "__main__":
    unittest.main()
