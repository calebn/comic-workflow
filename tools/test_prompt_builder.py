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

    def test_default_style_prefix_uses_ink_edition_5_phrasing(self):
        prefix = prompt_builder.DEFAULT_E5_STYLE_PREFIX
        self.assertIn("tmr_e5_ink", prefix)
        self.assertIn("directional scratchboard pen hatching", prefix)
        self.assertIn("golden-orange rim highlights", prefix)
        self.assertNotIn("tmr_e5_etched", prefix)
        self.assertNotIn("cel-shaded", prefix.lower())
        self.assertNotIn("flat", prefix.lower())
        self.assertNotIn("tmr_ink_style", prefix)

    def test_resolve_asymmetric_prop_uses_viewer_side_only(self):
        resolved_r = prompt_builder.resolve_asymmetric_prop(
            {"side": "R", "text": "hatband knot above his {side} temple"},
            0.0,
        )
        self.assertEqual(resolved_r, "hatband knot above his viewer's left temple")
        assert resolved_r is not None
        self.assertNotIn("right", resolved_r.lower())

        resolved_l = prompt_builder.resolve_asymmetric_prop(
            {"side": "L", "text": "recurve bow slung on {viewer_side}"},
            0.0,
        )
        self.assertEqual(resolved_l, "recurve bow slung on viewer's right")
        assert resolved_l is not None
        self.assertNotIn("left", resolved_l.lower())

        resolved_untemplated = prompt_builder.resolve_asymmetric_prop(
            {"side": "R", "text": "feather tucked in hatband"},
            0.0,
        )
        self.assertEqual(resolved_untemplated, "feather tucked in hatband (viewer's left)")
        assert resolved_untemplated is not None
        self.assertNotIn("right", resolved_untemplated.lower())

        self.assertIsNone(
            prompt_builder.resolve_asymmetric_prop(
                {"side": "R", "text": "hatband knot above his {side} temple"},
                80.0,
            )
        )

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
        self.assertIn("tmr_e5_ink", front)
        self.assertIn("wulfric_char", front)
        self.assertIn("curved scar on his viewer's left temple", front)
        self.assertIn("dark leather quiver over viewer's right shoulder", front)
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
        self.assertIn("dark leather quiver over viewer's right shoulder", left_profile)

        # Rear view 180 deg: L quiver flips to viewer's left, R scar flips to viewer's right
        rear = prompt_builder.compose_character_prompt(
            profile,
            angle_label="rear view",
            camera_azimuth_deg=180.0,
        )
        self.assertIn("curved scar on his viewer's right temple", rear)
        self.assertIn("dark leather quiver over viewer's left shoulder", rear)

    def test_hood_state_appends_expected_phrase_and_validates(self):
        profile = {"appearance": "elf ranger with pointed ears", "wardrobe": "forest cloak"}

        none_default = prompt_builder.compose_character_prompt(
            profile,
            angle_label="three-quarter bust",
            camera_azimuth_deg=38.0,
        )
        self.assertNotIn("hood", none_default.lower())

        none_explicit = prompt_builder.compose_character_prompt(
            profile,
            angle_label="three-quarter bust",
            camera_azimuth_deg=38.0,
            hood_state="none",
        )
        self.assertEqual(none_explicit, none_default)

        lowered = prompt_builder.compose_character_prompt(
            profile,
            angle_label="three-quarter bust",
            camera_azimuth_deg=38.0,
            hood_state="lowered",
        )
        self.assertTrue(lowered.endswith("lowered hood folded behind the neck, bareheaded"))

        raised = prompt_builder.compose_character_prompt(
            profile,
            angle_label="three-quarter bust",
            camera_azimuth_deg=38.0,
            hood_state="raised",
        )
        self.assertTrue(
            raised.endswith(
                "wide loose draped hood pulled up over the crown with a deep shadowed "
                "front opening framing the face cleanly inside the smooth unbroken outer hood fabric"
            )
        )

        for bad_hood in ("up", "down", "", None, True, 1):
            with self.assertRaises(ValueError):
                prompt_builder.compose_character_prompt(
                    profile,
                    angle_label="three-quarter bust",
                    camera_azimuth_deg=38.0,
                    hood_state=bad_hood,  # type: ignore[arg-type]
                )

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
            self.assertIn("recurve bow slung on viewer's right", out)
            self.assertNotIn("hood", out.lower())

            buf_lowered = io.StringIO()
            with redirect_stdout(buf_lowered):
                rc_lowered = prompt_builder.cli(
                    [
                        "--profile",
                        str(profile_path),
                        "--angle",
                        "three-quarter bust",
                        "--azimuth",
                        "-38",
                        "--hood-state",
                        "lowered",
                    ]
                )
            self.assertEqual(rc_lowered, 0)
            self.assertTrue(
                buf_lowered.getvalue().strip().endswith("lowered hood folded behind the neck, bareheaded")
            )

    def test_pass1_vs_pass2_prompt_split_and_validation(self):
        garrik = {
            "trigger": "garrik_char",
            "pass1_appearance": "burly scarred human warrior with broad jaw",
            "appearance": "burly scarred human warrior with exaggerated hook nose and bulbous brow",
            "hair": "close-cropped salt-and-pepper hair",
            "wardrobe": "dented steel breastplate over dark wool tunic",
        }
        p1_garrik = prompt_builder.compose_character_prompt(
            garrik,
            angle_label="three-quarter bust",
            camera_azimuth_deg=38.0,
            prompt_pass="pass1",
        )
        self.assertNotIn("garrik_char", p1_garrik)
        self.assertIn("burly scarred human warrior with broad jaw", p1_garrik)
        self.assertNotIn("exaggerated hook nose", p1_garrik)
        self.assertNotIn("bulbous brow", p1_garrik)

        p2_garrik = prompt_builder.compose_character_prompt(
            garrik,
            angle_label="three-quarter bust",
            camera_azimuth_deg=38.0,
            prompt_pass="pass2",
        )
        self.assertIn("garrik_char", p2_garrik)
        self.assertIn("exaggerated hook nose and bulbous brow", p2_garrik)
        self.assertNotIn("broad jaw", p2_garrik)

        full_garrik = prompt_builder.compose_character_prompt(
            garrik,
            angle_label="three-quarter bust",
            camera_azimuth_deg=38.0,
        )
        self.assertEqual(full_garrik, p2_garrik)

        # Fallback when pass1_appearance / pass1_wardrobe are absent
        simple = {
            "lora_trigger": "ru_char",
            "appearance": "lithe half-elf scout",
            "wardrobe": "moss-green travel cloak",
        }
        p1_simple = prompt_builder.compose_character_prompt(
            simple,
            angle_label="front bust",
            camera_azimuth_deg=0.0,
            prompt_pass="pass1",
        )
        self.assertNotIn("ru_char", p1_simple)
        self.assertIn("lithe half-elf scout", p1_simple)
        self.assertIn("moss-green travel cloak", p1_simple)

        # Krustus-style pass_scope + pass1_wardrobe separation
        krustus = {
            "trigger": "krustus_char",
            "appearance": "gaunt roguish bard with sly grin",
            "pass1_wardrobe": "wide-brimmed dark felt tricorne hat",
            "wardrobe": "wide-brimmed dark felt tricorne hat with braided gold band",
            "asymmetric_props": [
                {
                    "side": "R",
                    "text": "crimson plume feather tucked into {side} hatband",
                    "pass_scope": "pass2",
                },
                {
                    "side": "L",
                    "text": "silver lute strap across {side} shoulder",
                    "pass_scope": "both",
                },
                {
                    "side": "L",
                    "text": "plain silhouette cloak fold on {side}",
                    "pass_scope": "pass1",
                },
            ],
        }
        p1_krustus = prompt_builder.compose_character_prompt(
            krustus,
            angle_label="front bust",
            camera_azimuth_deg=0.0,
            prompt_pass="pass1",
        )
        self.assertNotIn("krustus_char", p1_krustus)
        self.assertIn("wide-brimmed dark felt tricorne hat", p1_krustus)
        self.assertNotIn("braided gold band", p1_krustus)
        self.assertNotIn("plume feather", p1_krustus)
        self.assertIn("silver lute strap across viewer's right shoulder", p1_krustus)
        self.assertIn("plain silhouette cloak fold on viewer's right", p1_krustus)

        p2_krustus = prompt_builder.compose_character_prompt(
            krustus,
            angle_label="front bust",
            camera_azimuth_deg=0.0,
            prompt_pass="pass2",
        )
        self.assertIn("krustus_char", p2_krustus)
        self.assertIn("braided gold band", p2_krustus)
        self.assertIn("crimson plume feather tucked into viewer's left hatband", p2_krustus)
        self.assertIn("silver lute strap across viewer's right shoulder", p2_krustus)
        self.assertNotIn("plain silhouette cloak fold", p2_krustus)

        full_krustus = prompt_builder.compose_character_prompt(
            krustus,
            angle_label="front bust",
            camera_azimuth_deg=0.0,
            prompt_pass="full",
        )
        self.assertIn("crimson plume feather tucked into viewer's left hatband", full_krustus)
        self.assertIn("plain silhouette cloak fold on viewer's right", full_krustus)

        for bad_pass in ("pass3", "", None, True, 1):
            with self.assertRaises(ValueError):
                prompt_builder.compose_character_prompt(
                    krustus,
                    angle_label="front bust",
                    camera_azimuth_deg=0.0,
                    prompt_pass=bad_pass,  # type: ignore[arg-type]
                )

        for bad_scope in ("pass3", "all", "", None, True, 1):
            bad_profile = {
                "appearance": "bard",
                "asymmetric_props": [
                    {"side": "R", "text": "feather on {side}", "pass_scope": bad_scope}
                ],
            }
            with self.assertRaises(ValueError):
                prompt_builder.compose_character_prompt(
                    bad_profile,
                    angle_label="front bust",
                    camera_azimuth_deg=0.0,
                    prompt_pass="full",
                )

        # CLI --pass support
        with TemporaryDirectory() as tmp:
            p_path = Path(tmp) / "krustus.json"
            p_path.write_text(json.dumps(krustus), encoding="utf-8")
            for mode in ("pass1", "pass2", "full"):
                buf = io.StringIO()
                with redirect_stdout(buf):
                    rc = prompt_builder.cli(
                        [
                            "--profile",
                            str(p_path),
                            "--angle",
                            "front bust",
                            "--azimuth",
                            "0",
                            "--pass",
                            mode,
                        ]
                    )
                self.assertEqual(rc, 0)
                out = buf.getvalue().strip()
                if mode == "pass1":
                    self.assertNotIn("krustus_char", out)
                    self.assertNotIn("plume feather", out)
                else:
                    self.assertIn("krustus_char", out)
                    self.assertIn("crimson plume feather tucked into viewer's left hatband", out)

    def test_raised_hood_overrides_appearance_and_hair(self):
        aethel = {
            "trigger": "aethel_char",
            "pass1_appearance": "slender half-elf ranger with pointed elf ears",
            "appearance": "slender half-elf ranger with emerald eyes and pointed elf ears",
            "pass1_raised_hood_appearance": "slender hooded ranger",
            "raised_hood_appearance": "slender hooded ranger with emerald eyes",
            "hair": "long braided auburn hair",
            "raised_hood_hair": "",
            "wardrobe": "moss-green travel cloak",
        }

        lowered_p2 = prompt_builder.compose_character_prompt(
            aethel,
            angle_label="three-quarter bust",
            camera_azimuth_deg=38.0,
            hood_state="lowered",
            prompt_pass="pass2",
        )
        self.assertIn("pointed elf ears", lowered_p2)
        self.assertIn("long braided auburn hair", lowered_p2)

        raised_p2 = prompt_builder.compose_character_prompt(
            aethel,
            angle_label="three-quarter bust",
            camera_azimuth_deg=38.0,
            hood_state="raised",
            prompt_pass="pass2",
        )
        self.assertIn("slender hooded ranger with emerald eyes", raised_p2)
        self.assertNotIn("pointed elf ears", raised_p2)
        self.assertNotIn("long braided auburn hair", raised_p2)

        raised_p1 = prompt_builder.compose_character_prompt(
            aethel,
            angle_label="three-quarter bust",
            camera_azimuth_deg=38.0,
            hood_state="raised",
            prompt_pass="pass1",
        )
        self.assertIn("slender hooded ranger", raised_p1)
        self.assertNotIn("emerald eyes", raised_p1)
        self.assertNotIn("pointed elf ears", raised_p1)
        self.assertNotIn("long braided auburn hair", raised_p1)

        # Fallback to raised_hood_appearance in pass1 when pass1_raised_hood_appearance is absent
        no_p1_override = {
            "pass1_appearance": "elf with pointed elf ears",
            "appearance": "elf with green eyes and pointed elf ears",
            "raised_hood_appearance": "hooded ranger with green eyes",
            "hair": "loose silver hair",
            "raised_hood_hair": "silver strands framing brow inside hood",
        }
        fallback_p1 = prompt_builder.compose_character_prompt(
            no_p1_override,
            angle_label="front bust",
            camera_azimuth_deg=0.0,
            hood_state="raised",
            prompt_pass="pass1",
        )
        self.assertIn("hooded ranger with green eyes", fallback_p1)
        self.assertIn("silver strands framing brow inside hood", fallback_p1)
        self.assertNotIn("pointed elf ears", fallback_p1)
        self.assertNotIn("loose silver hair", fallback_p1)


if __name__ == "__main__":
    unittest.main()
