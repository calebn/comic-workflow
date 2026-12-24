from __future__ import annotations

from contextlib import redirect_stdout
import hashlib
import importlib.util
import io
import json
from pathlib import Path
import struct
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
import zlib

import compile_panel_spec
import ink_panel
import prompt_builder


def _make_png(width: int, height: int, rgb: tuple[int, int, int] = (0x22, 0x33, 0x44)) -> bytes:
    def chunk(tag: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(tag + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", crc)

    pixel = bytes(rgb)
    raw_rows = b"".join(b"\x00" + pixel * width for _ in range(height))
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", ihdr)
        + chunk(b"IDAT", zlib.compress(raw_rows))
        + chunk(b"IEND", b"")
    )


def _write_passes_fixture(
    passes_dir: Path,
    *,
    actors: dict[str, dict[str, object]],
    prop_masks: dict[str, str] | None = None,
    prop_bboxes: dict[str, list[int] | None] | None = None,
) -> Path:
    passes_dir.mkdir(parents=True, exist_ok=True)
    png = _make_png(256, 192)
    (passes_dir / "lit.png").write_bytes(png)
    (passes_dir / "lineart.png").write_bytes(png)
    masks: dict[str, str] = {}
    for actor in actors:
        fname = f"mask_{actor}.png"
        (passes_dir / fname).write_bytes(png)
        masks[actor] = fname

    manifest: dict[str, object] = {
        "width": 256,
        "height": 192,
        "lit": "lit.png",
        "lineart": "lineart.png",
        "masks": masks,
        "actors": actors,
    }
    if prop_masks is not None:
        for prop_fname in prop_masks.values():
            (passes_dir / prop_fname).write_bytes(png)
        manifest["prop_masks"] = prop_masks
    if prop_bboxes is not None:
        manifest["prop_bboxes"] = prop_bboxes

    manifest_path = passes_dir / "passes.json"
    manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return manifest_path


class CompilePanelSpecTests(unittest.TestCase):
    def test_pass2_profile_style_and_guide_are_local_to_actor(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            passes = _write_passes_fixture(
                root / "passes",
                actors={name: {"camera_azimuth_deg": 15} for name in ("A", "B", "C")},
                prop_masks={"Pin": "pin.png"},
                prop_bboxes={"Pin": [30, 32, 38, 50]},
            )
            catalog = root / "catalog"
            catalog.mkdir()
            portrait = catalog / "portrait.safetensors"
            portrait.write_bytes(b"portrait")
            panel = root / "panel.safetensors"
            panel.write_bytes(b"panel")
            profile = {
                "appearance": "traveler",
                "style_lora_path": portrait.name,
                "pass2_style_prefix": "portrait_ink, fine shading",
                "style_scale": 0.82,
                "pass2_guide_blend": 0.28,
            }
            profiles = catalog / "profiles.json"
            profiles.write_text(json.dumps({"profiles": {
                "A": profile, "B": {"appearance": "merchant"}, "C": profile,
            }}))
            shot = root / "shot.json"
            shot.write_text(json.dumps({
                "panel_id": "Demo",
                "scene_setting": "market",
                "style_lora": {"path": panel.name, "scale": 0.9},
                "style_prefix": "scene_ink, broad lines",
                "actors": [
                    {"name": "A"}, {"name": "B"},
                    {"name": "C", "style_scale": 0.0, "guide_blend": 0.0},
                ],
                "props": [{"name": "Pin", "prompt": "gold pin"}],
            }))
            spec = root / "out" / "ink.json"
            args = [
                "--shot", str(shot), "--profiles", str(profiles),
                "--passes-manifest", str(passes), "--out-spec", str(spec),
                "--out-invariants", str(root / "invariants.json"),
            ]
            with redirect_stdout(io.StringIO()):
                self.assertEqual(compile_panel_spec.cli(args), 0)
            ink = json.loads(spec.read_text())
            a, b, c = ink["actors"]
            self.assertTrue(ink["pass1"]["prompt"].startswith("scene_ink, broad lines,"))
            self.assertNotIn("portrait_ink", ink["pass1"]["prompt"])
            self.assertTrue(a["prompt"].startswith("portrait_ink, fine shading,"))
            self.assertNotIn("scene_ink", a["prompt"])
            self.assertTrue(b["prompt"].startswith("scene_ink, broad lines,"))
            self.assertEqual(ink["props"][0]["prompt"], "gold pin")
            self.assertEqual(a["style_lora_path"], str(portrait.resolve()))
            self.assertEqual((a["style_scale"], a["guide_blend"]), (0.82, 0.28))
            self.assertEqual((b["style_scale"], b["guide_blend"]), (0.50, 0.18))
            self.assertNotIn("style_lora_path", b)
            self.assertEqual((c["style_scale"], c["guide_blend"]), (0.0, 0.0))
            self.assertEqual(ink["style_lora"], {"path": str(panel.resolve()), "scale": 0.9})
            result = ink_panel.run_panel_pipeline(spec_path=spec, out_dir=None, dry_run=True)
            self.assertEqual(result["loras"]["actor_style_loras"], {
                "A": {"path": str(portrait.resolve()), "scale": 0.82,
                      "sha256": hashlib.sha256(b"portrait").hexdigest()},
            })
            portrait.rename(passes.parent / portrait.name)
            with self.assertRaises(ValueError):
                compile_panel_spec.cli(args)

    def test_invalid_profile_style_values(self):
        with TemporaryDirectory() as tmp:
            passes = _write_passes_fixture(
                Path(tmp), actors={"A": {"camera_azimuth_deg": 0}}
            )
            shot = {"panel_id": "Demo", "scene_setting": "market", "actors": [{"name": "A"}]}
            for key, value in (("style_scale", -1), ("pass2_guide_blend", 1.01),
                               ("style_lora_path", "mask_A.png"), ("pass2_style_prefix", 3)):
                with self.subTest(key=key), self.assertRaises(ValueError):
                    compile_panel_spec.compile_panel(
                        shot, {"A": {"appearance": "traveler", key: value}}, passes
                    )

    def test_importable_without_bpy_mflux_pil_or_numpy(self):
        spec = importlib.util.spec_from_file_location(
            "_compile_panel_spec_isolated", compile_panel_spec.__file__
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
                "mflux": None,
                "PIL": None,
                "PIL.Image": None,
                "numpy": None,
            },
        ):
            spec.loader.exec_module(isolated)
        self.assertEqual(
            isolated.POP_B_CEL_GUIDE,
            {
                "median_size": 3,
                "saturation": 1.35,
                "contrast": 1.30,
                "posterize_bits": 5,
                "line_thickness_filter": 3,
            },
        )

    def test_compile_two_hero_scene_pass1_pass2_split_and_invariants(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            passes_path = _write_passes_fixture(
                root / "passes",
                actors={
                    "Garrik": {"camera_azimuth_deg": 38.0, "head_bbox": [24, 18, 78, 76]},
                    "Krustus": {"camera_azimuth_deg": -38.0, "head_bbox": [168, 22, 226, 80]},
                },
            )
            style_lora = root / "tmr_e5_style.safetensors"
            garrik_lora = root / "garrik.safetensors"
            krustus_lora = root / "krustus.safetensors"
            for p in (style_lora, garrik_lora, krustus_lora):
                p.write_bytes(b"weights")

            profiles = {
                "Garrik": {
                    "trigger": "garrik_char",
                    "lora_path": str(garrik_lora),
                    "lora_scale": 0.92,
                    "pass1_appearance": "stocky bearded human artificer with broad brow",
                    "appearance": "stocky bearded dwarf artificer with broad brow and ten-tooth iron cog",
                    "hair": "thick wavy dark hair",
                    "wardrobe": "grease-stained leather apron over russet tunic",
                },
                "Krustus": {
                    "trigger": "krustus_char",
                    "lora_path": str(krustus_lora),
                    "lora_scale": 0.88,
                    "appearance": "gaunt roguish bard with warm kind smiling eyes",
                    "pass1_wardrobe": "weathered stitched leather coat and wide-brimmed felt tricorne hat",
                    "wardrobe": "weathered stitched leather coat and wide-brimmed felt tricorne hat with braided band",
                    "asymmetric_props": [
                        {
                            "side": "R",
                            "text": "crimson plume feather and bone charm tucked into {side} hatband",
                            "pass_scope": "pass2",
                        }
                    ],
                },
            }

            shot_spec = {
                "panel_id": "S02-004",
                "scene_setting": "inside a timber-framed tavern booth",
                "scene_lighting": "warm amber lantern glow and cool slate-indigo shadows",
                "style_lora": {"path": str(style_lora), "scale": 1.0},
                "scene_has_candle": False,
                "actors": [
                    {
                        "name": "Garrik",
                        "position_phrase": "On viewer's left",
                        "angle_label": "three-quarter bust",
                        "expression": "skeptical squint",
                        "action": "tapping brass calipers",
                    },
                    {
                        "name": "Krustus",
                        "position_phrase": "On viewer's right",
                        "angle_label": "three-quarter bust",
                        "expression": "warm conspiratorial smile",
                        "image_strength": 0.36,
                    },
                ],
            }

            identity_catalog = {
                "Garrik": {
                    "references": ["Art/Characters/Garrik.png"],
                    "traits": {
                        "ears": {"value": "small rounded ears", "guide": "No pointed elf ears"},
                        "cog": {"value": "10-tooth iron cog", "guide": "Verify cog teeth", "critical": True},
                    },
                },
                "Krustus": {
                    "references": ["Art/Characters/Krustus.png"],
                    "traits": {
                        "eyes": {"value": "warm kind smiling eyes", "guide": "Soft crinkles, friendly gaze"},
                    },
                },
            }

            ink_spec, invariants = compile_panel_spec.compile_panel(
                shot_spec,
                profiles,
                passes_path,
                identity_catalog=identity_catalog,
            )

            # Deterministic repeat call produces identical output
            ink_spec_2, invariants_2 = compile_panel_spec.compile_panel(
                shot_spec,
                profiles,
                passes_path,
                identity_catalog=identity_catalog,
            )
            self.assertEqual(ink_spec, ink_spec_2)
            self.assertEqual(invariants, invariants_2)

            # Accepted by ink_panel.validate_panel_spec
            validated = ink_panel.validate_panel_spec(ink_spec, base_dir=passes_path.parent)
            self.assertEqual(len(validated.actors), 2)
            self.assertEqual(ink_spec["cel_guide"], compile_panel_spec.POP_B_CEL_GUIDE)

            # Pass 1 omits Garrik's 'dwarf', omits triggers, and omits Krustus's hat feather
            p1_prompt = ink_spec["pass1"]["prompt"]
            self.assertIn(prompt_builder.DEFAULT_E5_STYLE_PREFIX, p1_prompt)
            self.assertIn("inside a timber-framed tavern booth", p1_prompt)
            self.assertIn("On viewer's left", p1_prompt)
            self.assertIn("On viewer's right", p1_prompt)
            self.assertIn("stocky bearded human artificer", p1_prompt)
            self.assertNotIn("dwarf", p1_prompt)
            self.assertNotIn("garrik_char", p1_prompt)
            self.assertNotIn("krustus_char", p1_prompt)
            self.assertNotIn("plume feather", p1_prompt)
            self.assertNotIn("braided band", p1_prompt)

            # Pass 2 includes triggers, full appearance ('dwarf'), and viewer's left feather
            garrik_p2, krustus_p2 = ink_spec["actors"]
            self.assertIn("garrik_char", garrik_p2["prompt"])
            self.assertIn("dwarf", garrik_p2["prompt"])
            self.assertEqual(garrik_p2["character_lora"]["path"], str(garrik_lora.resolve()))
            self.assertEqual(garrik_p2["character_lora"]["scale"], 0.92)
            self.assertTrue(garrik_p2["use_3d_head_bbox"])
            self.assertEqual(garrik_p2["style_scale"], 0.50)
            self.assertEqual(garrik_p2["image_strength"], 0.40)
            self.assertEqual(garrik_p2["steps"], 10)
            self.assertEqual(garrik_p2["size"], 512)
            self.assertEqual(garrik_p2["pad_px"], 28)
            self.assertEqual(garrik_p2["guide_blend"], 0.18)
            self.assertEqual(garrik_p2["dilate_px"], 17)
            self.assertEqual(garrik_p2["feather_px"], 8.0)

            self.assertIn("krustus_char", krustus_p2["prompt"])
            self.assertIn("crimson plume feather and bone charm tucked into viewer's left hatband", krustus_p2["prompt"])
            self.assertEqual(krustus_p2["image_strength"], 0.36)  # per-actor override preserved
            self.assertTrue(krustus_p2["use_3d_head_bbox"])

            # Invariants verification
            self.assertEqual(invariants["schema_version"], 1)
            self.assertEqual(invariants["panel_id"], "S02-004")
            checks_by_id = {c["id"]: c for c in invariants["checks"]}
            self.assertEqual(checks_by_id["prop_side:Krustus:0"]["category"], "prop_side")
            self.assertEqual(checks_by_id["prop_side:Krustus:0"]["actor"], "Krustus")
            self.assertEqual(checks_by_id["prop_side:Krustus:0"]["expected"], "viewer's left")
            self.assertTrue(checks_by_id["prop_side:Krustus:0"]["critical"])
            self.assertTrue(checks_by_id["no_stray_candles"]["critical"])
            self.assertTrue(checks_by_id["no_extra_limbs"]["critical"])
            self.assertEqual(checks_by_id["comic_ink_finish"]["category"], "craft")
            self.assertTrue(checks_by_id["comic_ink_finish"]["critical"])
            self.assertEqual(checks_by_id["clean_hands_and_pose"]["category"], "craft")
            self.assertTrue(checks_by_id["clean_hands_and_pose"]["critical"])
            self.assertEqual(checks_by_id["skin_tone_and_expression"]["category"], "craft")
            self.assertTrue(checks_by_id["skin_tone_and_expression"]["critical"])
            self.assertTrue(checks_by_id["identity_trait:Garrik:ears"]["critical"])
            self.assertTrue(checks_by_id["identity_trait:Garrik:cog"]["critical"])
            self.assertTrue(checks_by_id["identity_trait:Krustus:eyes"]["critical"])
            self.assertEqual(checks_by_id["identity_trait:Krustus:eyes"]["expected"], "warm kind smiling eyes")

    def test_continuity_override_flips_hood_state_and_rig_states(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            passes_path = _write_passes_fixture(
                root / "passes",
                actors={"Aethelgard": {"camera_azimuth_deg": 38.0, "head_bbox": [80, 20, 140, 80]}},
            )
            profiles = {
                "Aethelgard": {
                    "trigger": "aethelgard_char",
                    "default_hood_state": "lowered",
                    "appearance": "tall half-elf ranger with pointed ears",
                    "wardrobe": "woodland moss-green cloak",
                    "asymmetric_props": [{"side": "L", "text": "recurve bow slung on {side}"}],
                }
            }
            shot_spec = {
                "panel_id": "S03-002",
                "scene_setting": "misty pine trail",
                "actors": [{"name": "Aethelgard", "angle_label": "three-quarter bust"}],
            }

            # 1. Default from profile -> lowered
            spec_low, inv_low = compile_panel_spec.compile_panel(shot_spec, profiles, passes_path)
            self.assertEqual(
                inv_low["rig_states"]["Aethelgard"],
                {"hood_up": False, "hood_state": "lowered"},
            )
            low_checks = {c["id"]: c for c in inv_low["checks"]}
            self.assertEqual(low_checks["hood_state:Aethelgard"]["expected"], "lowered")
            self.assertTrue(low_checks["hood_state:Aethelgard"]["critical"])
            self.assertIn("lowered hood folded behind the neck", spec_low["actors"][0]["prompt"])

            # 2. Continuity override -> raised
            continuity = {"actors": {"Aethelgard": {"hood_state": "raised"}}}
            spec_raised, inv_raised = compile_panel_spec.compile_panel(
                shot_spec,
                profiles,
                passes_path,
                continuity_state=continuity,
            )
            self.assertEqual(
                inv_raised["rig_states"]["Aethelgard"],
                {"hood_up": True, "hood_state": "raised"},
            )
            raised_checks = {c["id"]: c for c in inv_raised["checks"]}
            self.assertEqual(raised_checks["hood_state:Aethelgard"]["expected"], "raised")
            self.assertIn("wide loose draped hood pulled up over the crown", spec_raised["pass1"]["prompt"])
            self.assertIn("wide loose draped hood pulled up over the crown", spec_raised["actors"][0]["prompt"])

            # 3. Shot-level override beats continuity
            shot_override = json.loads(json.dumps(shot_spec))
            shot_override["actors"][0]["hood_state"] = "lowered"
            _, inv_shot = compile_panel_spec.compile_panel(
                shot_override,
                profiles,
                passes_path,
                continuity_state=continuity,
            )
            self.assertEqual(
                inv_shot["rig_states"]["Aethelgard"],
                {"hood_up": False, "hood_state": "lowered"},
            )

    def test_pass3_prop_refinement_compiles_and_validates(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            passes_path = _write_passes_fixture(
                root / "passes",
                actors={"Krustus": {"camera_azimuth_deg": 0.0, "head_bbox": [90, 24, 156, 90]}},
                prop_masks={"Plume": "mask_prop_Plume.png"},
                prop_bboxes={"Plume": [76, 16, 108, 52]},
            )
            krustus_lora = root / "krustus.safetensors"
            krustus_lora.write_bytes(b"weights")
            profiles = {
                "Krustus": {
                    "trigger": "krustus_char",
                    "lora_path": str(krustus_lora),
                    "appearance": "gaunt roguish bard",
                    "wardrobe": "dark felt tricorne hat",
                }
            }
            shot_spec = {
                "panel_id": "S04-001",
                "scene_setting": "lantern-lit alley",
                "actors": [{"name": "Krustus", "angle_label": "front bust"}],
                "props": [
                    {
                        "name": "Plume",
                        "prompt": "tmr_e5_ink, crimson feather plume with red berries and carved bone tooth tucked into hatband",
                        "character_lora_owner": "Krustus",
                        "lora_scale": 0.7,
                        "pad_px": 24,
                    }
                ],
            }

            ink_spec, invariants = compile_panel_spec.compile_panel(shot_spec, profiles, passes_path)
            validated = ink_panel.validate_panel_spec(ink_spec, base_dir=passes_path.parent)
            self.assertEqual(len(validated.props), 1)
            self.assertEqual(validated.props[0].name, "Plume")
            self.assertEqual(validated.props[0].pad_px, 24)
            self.assertIsNotNone(validated.props[0].character_lora)
            assert validated.props[0].character_lora is not None
            self.assertEqual(validated.props[0].character_lora.scale, 0.7)

            checks_by_id = {c["id"]: c for c in invariants["checks"]}
            self.assertIn("prop_detail:Plume", checks_by_id)
            self.assertTrue(checks_by_id["prop_detail:Plume"]["critical"])
            self.assertEqual(checks_by_id["prop_detail:Plume"]["actor"], "Krustus")

            # Missing prop in passes.prop_masks fails cleanly
            bad_shot = json.loads(json.dumps(shot_spec))
            bad_shot["props"][0]["name"] = "AbsentProp"
            with self.assertRaisesRegex(ValueError, "prop_masks"):
                compile_panel_spec.compile_panel(bad_shot, profiles, passes_path)

    def test_azimuth_fallback_occlusion_candle_and_validation_errors(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            passes_path = _write_passes_fixture(
                root / "passes",
                actors={"Hero": {"head_bbox": [80, 20, 140, 80]}},  # omits camera_azimuth_deg
            )
            profiles = {
                "Hero": {
                    "appearance": "weathered scout",
                    "asymmetric_props": [
                        {"side": "R", "text": "scar above {side} brow"},
                        {"side": "L", "text": "quiver on {side} shoulder"},
                    ],
                }
            }

            # Missing azimuth in both passes.json and shot_spec raises ValueError
            with self.assertRaisesRegex(ValueError, "camera_azimuth_deg"):
                compile_panel_spec.compile_panel(
                    {"panel_id": "S05-001", "actors": [{"name": "Hero"}]},
                    profiles,
                    passes_path,
                )

            # Explicit azimuth=80.0 falls back cleanly, omits occluded 'R' scar from prompt & invariants
            ink_spec, invariants = compile_panel_spec.compile_panel(
                {
                    "panel_id": "S05-001",
                    "scene_has_candle": True,
                    "scene_lighting": "warm amber candlelight",
                    "actors": [{"name": "Hero", "camera_azimuth_deg": 80.0}],
                },
                profiles,
                passes_path,
            )
            self.assertNotIn("scar", ink_spec["actors"][0]["prompt"])
            self.assertIn("quiver on viewer's right shoulder", ink_spec["actors"][0]["prompt"])
            check_ids = {c["id"] for c in invariants["checks"]}
            self.assertNotIn("prop_side:Hero:0", check_ids)
            self.assertIn("prop_side:Hero:1", check_ids)
            self.assertNotIn("no_stray_candles", check_ids)

            # Stray candlelight when scene_has_candle=False rejected
            with self.assertRaisesRegex(ValueError, "candlelight"):
                compile_panel_spec.compile_panel(
                    {
                        "panel_id": "S05-002",
                        "scene_has_candle": False,
                        "scene_lighting": "warm amber candlelight",
                        "actors": [{"name": "Hero", "camera_azimuth_deg": 0.0}],
                    },
                    profiles,
                    passes_path,
                )

    def test_cli_writes_spec_and_invariants_atomically(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            passes_path = _write_passes_fixture(
                root / "passes",
                actors={"Regnor": {"camera_azimuth_deg": 0.0, "head_bbox": [80, 20, 140, 80]}},
                prop_masks={"Shield": "mask_prop_Shield.png"},
                prop_bboxes={"Shield": [40, 70, 110, 150]},
            )
            loras_dir = root / "loras"
            loras_dir.mkdir()
            style_lora = loras_dir / "style.safetensors"
            regnor_lora = loras_dir / "regnor.safetensors"
            style_lora.write_bytes(b"style")
            regnor_lora.write_bytes(b"regnor")

            configs_dir = root / "configs"
            configs_dir.mkdir()
            shot_path = configs_dir / "shot.json"
            profiles_path = configs_dir / "profiles.json"
            continuity_path = configs_dir / "continuity.json"
            identity_path = configs_dir / "identity.json"

            shot_path.write_text(
                json.dumps(
                    {
                        "panel_id": "S06-003",
                        "scene_setting": "torchlit watchpost",
                        "style_lora": {"path": "../loras/style.safetensors", "scale": 1.0},
                        "actors": [{"name": "Regnor", "angle_label": "front bust"}],
                        "props": [
                            {
                                "name": "Shield",
                                "prompt": "riveted navy heater shield with gold sunburst emblem",
                                "character_lora_owner": "Regnor",
                            }
                        ],
                    }
                ),
                encoding="utf-8",
            )
            profiles_path.write_text(
                json.dumps(
                    {
                        "Regnor": {
                            "trigger": "regnor_char",
                            "lora_path": "../loras/regnor.safetensors",
                            "default_hood_state": "raised",
                            "appearance": "broad-shouldered human watchman",
                            "wardrobe": "woven chainmail and ivory cloak",
                        }
                    }
                ),
                encoding="utf-8",
            )
            continuity_path.write_text(
                json.dumps({"actors": {"Regnor": {"hood_state": "lowered"}}}),
                encoding="utf-8",
            )
            identity_path.write_text(
                json.dumps(
                    {
                        "Regnor": {
                            "traits": {
                                "shield": {"value": "single navy heater shield", "guide": "One shield only"},
                            }
                        }
                    }
                ),
                encoding="utf-8",
            )

            out_spec = root / "out" / "panel_ink.json"
            out_inv = root / "out" / "invariants.json"
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = compile_panel_spec.cli(
                    [
                        "--shot",
                        str(shot_path),
                        "--profiles",
                        str(profiles_path),
                        "--passes-manifest",
                        str(passes_path),
                        "--continuity",
                        str(continuity_path),
                        "--identity",
                        str(identity_path),
                        "--out-spec",
                        str(out_spec),
                        "--out-invariants",
                        str(out_inv),
                    ]
                )
            self.assertEqual(rc, 0)
            summary = json.loads(buf.getvalue())
            self.assertEqual(summary["panel_id"], "S06-003")
            self.assertEqual(summary["actors"], ["Regnor"])
            self.assertEqual(summary["props"], ["Shield"])

            # Load written spec from out_spec location via ink_panel.load_spec_file
            loaded = ink_panel.load_spec_file(out_spec)
            self.assertEqual(loaded.actors[0].name, "Regnor")
            self.assertEqual(loaded.props[0].name, "Shield")

            written_inv = json.loads(out_inv.read_text(encoding="utf-8"))
            self.assertEqual(
                written_inv["rig_states"]["Regnor"],
                {"hood_up": False, "hood_state": "lowered"},
            )

    def test_cross_dir_output_resolves_canonical_paths_and_primary_beats_fallback(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            passes_dir = root / "passes"
            passes_path = _write_passes_fixture(
                passes_dir,
                actors={"Hero": {"camera_azimuth_deg": 0.0, "head_bbox": [80, 20, 140, 80]}},
            )
            passes_style = passes_dir / "style.safetensors"
            passes_hero = passes_dir / "hero.safetensors"
            passes_style.write_bytes(b"passes-style")
            passes_hero.write_bytes(b"passes-hero")

            shot_payload = {
                "panel_id": "S07-001",
                "scene_setting": "moonlit courtyard",
                "style_lora": {"path": "style.safetensors", "scale": 1.0},
                "actors": [{"name": "Hero", "angle_label": "front bust"}],
            }
            profiles_payload = {
                "Hero": {
                    "trigger": "hero_char",
                    "lora_path": "hero.safetensors",
                    "appearance": "weathered courier",
                    "wardrobe": "dark wool cloak",
                }
            }

            # 1. All inputs in passes/ and --out-spec in compiled/ elsewhere -> ink_panel.load_spec_file succeeds.
            shot_in_passes = passes_dir / "shot.json"
            profiles_in_passes = passes_dir / "profiles.json"
            shot_in_passes.write_text(json.dumps(shot_payload), encoding="utf-8")
            profiles_in_passes.write_text(json.dumps(profiles_payload), encoding="utf-8")

            compiled_dir = root / "compiled"
            out_spec = compiled_dir / "panel_ink.json"
            out_inv = compiled_dir / "invariants.json"
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = compile_panel_spec.cli(
                    [
                        "--shot",
                        str(shot_in_passes),
                        "--profiles",
                        str(profiles_in_passes),
                        "--passes-manifest",
                        str(passes_path),
                        "--out-spec",
                        str(out_spec),
                        "--out-invariants",
                        str(out_inv),
                    ]
                )
            self.assertEqual(rc, 0)
            loaded = ink_panel.load_spec_file(out_spec)
            assert loaded.style_lora is not None
            self.assertEqual(loaded.style_lora.path, passes_style.resolve())
            assert loaded.actors[0].character_lora is not None
            self.assertEqual(loaded.actors[0].character_lora.path, passes_hero.resolve())
            self.assertEqual(loaded.passes_manifest, passes_path.resolve())

            # 2. Direct Python API compile_panel also writes canonical resolved paths back into ink_spec.
            direct_spec, _ = compile_panel_spec.compile_panel(
                shot_payload,
                profiles_payload,
                passes_path,
            )
            self.assertEqual(direct_spec["style_lora"]["path"], str(passes_style.resolve()))
            self.assertEqual(
                direct_spec["actors"][0]["character_lora"]["path"],
                str(passes_hero.resolve()),
            )
            self.assertEqual(direct_spec["passes_manifest"], str(passes_path.resolve()))
            direct_out = compiled_dir / "direct_panel_ink.json"
            direct_out.write_text(json.dumps(direct_spec, indent=2), encoding="utf-8")
            self.assertEqual(ink_panel.load_spec_file(direct_out).style_lora.path, passes_style.resolve())  # type: ignore[union-attr]

            # 3. When both primary_dir (configs/) and fallback_dir (passes/) have same filename, primary_dir wins!
            configs_dir = root / "configs"
            configs_dir.mkdir()
            primary_style = configs_dir / "style.safetensors"
            primary_hero = configs_dir / "hero.safetensors"
            primary_style.write_bytes(b"primary-style")
            primary_hero.write_bytes(b"primary-hero")
            shot_in_configs = configs_dir / "shot.json"
            profiles_in_configs = configs_dir / "profiles.json"
            shot_in_configs.write_text(json.dumps(shot_payload), encoding="utf-8")
            profiles_in_configs.write_text(json.dumps(profiles_payload), encoding="utf-8")

            out_primary_spec = compiled_dir / "primary_panel_ink.json"
            out_primary_inv = compiled_dir / "primary_invariants.json"
            with redirect_stdout(io.StringIO()):
                rc_primary = compile_panel_spec.cli(
                    [
                        "--shot",
                        str(shot_in_configs),
                        "--profiles",
                        str(profiles_in_configs),
                        "--passes-manifest",
                        str(passes_path),
                        "--out-spec",
                        str(out_primary_spec),
                        "--out-invariants",
                        str(out_primary_inv),
                    ]
                )
            self.assertEqual(rc_primary, 0)
            loaded_primary = ink_panel.load_spec_file(out_primary_spec)
            assert loaded_primary.style_lora is not None
            self.assertEqual(loaded_primary.style_lora.path, primary_style.resolve())
            assert loaded_primary.actors[0].character_lora is not None
            self.assertEqual(loaded_primary.actors[0].character_lora.path, primary_hero.resolve())

    def test_pass1_defaults_strict_unknown_keys_action_split_and_raised_hood(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            passes_path = _write_passes_fixture(
                root / "passes",
                actors={"Aethelgard": {"camera_azimuth_deg": 38.0, "head_bbox": [80, 20, 140, 80]}},
                prop_masks={"Bow": "mask_prop_Bow.png"},
                prop_bboxes={"Bow": [20, 40, 60, 120]},
            )
            profiles = {
                "Aethelgard": {
                    "trigger": "aethel_char",
                    "pass1_appearance": "tall half-elf ranger with pointed elf ears",
                    "appearance": "tall half-elf ranger with green eyes and pointed elf ears",
                    "pass1_raised_hood_appearance": "tall hooded ranger",
                    "raised_hood_appearance": "tall hooded ranger with green eyes",
                    "hair": "long copper braid",
                    "raised_hood_hair": "",
                    "wardrobe": "forest green cloak",
                }
            }
            shot_spec = {
                "panel_id": "S08-001",
                "scene_setting": "rainy cobblestone gate",
                "actors": [
                    {
                        "name": "Aethelgard",
                        "angle_label": "three-quarter head close-up",
                        "pass1_angle_label": "three-quarter medium figure",
                        "expression": "watchful focus",
                        "action": "raising brass lantern in left hand",
                        "pass2_action": "chin tilted slightly upward",
                        "hood_state": "raised",
                    }
                ],
                "props": [
                    {
                        "name": "Bow",
                        "prompt": "carved yew recurve bow",
                    }
                ],
            }

            ink_spec, _ = compile_panel_spec.compile_panel(shot_spec, profiles, passes_path)
            self.assertEqual(ink_spec["pass1"]["image_strength"], 0.27)
            self.assertEqual(ink_spec["pass1"]["steps"], 10)

            p1_prompt = ink_spec["pass1"]["prompt"]
            p2_prompt = ink_spec["actors"][0]["prompt"]
            self.assertIn("three-quarter medium figure", p1_prompt)
            self.assertNotIn("head close-up", p1_prompt)
            self.assertIn("raising brass lantern in left hand", p1_prompt)
            self.assertNotIn("chin tilted slightly upward", p1_prompt)
            self.assertIn("tall hooded ranger", p1_prompt)
            self.assertNotIn("pointed elf ears", p1_prompt)
            self.assertNotIn("long copper braid", p1_prompt)

            self.assertIn("three-quarter head close-up", p2_prompt)
            self.assertNotIn("raising brass lantern in left hand", p2_prompt)
            self.assertIn("chin tilted slightly upward", p2_prompt)
            self.assertIn("tall hooded ranger with green eyes", p2_prompt)
            self.assertNotIn("pointed elf ears", p2_prompt)
            self.assertNotIn("long copper braid", p2_prompt)

            # Strict unknown-key rejection across shot_spec, pass1, actors[*], and props[*]
            bad_cases = [
                {**shot_spec, "pass1_image_strength": 0.27},
                {**shot_spec, "pass1": {"image_strength": 0.27, "bogus_pass1": 1}},
                {
                    **shot_spec,
                    "actors": [{"name": "Aethelgard", "unknown_actor_flag": True}],
                },
                {
                    **shot_spec,
                    "props": [{"name": "Bow", "prompt": "yew bow", "unknown_prop_key": 5}],
                },
            ]
            for bad_shot in bad_cases:
                with self.subTest(bad_shot=bad_shot):
                    with self.assertRaisesRegex(ValueError, "Unknown key"):
                        compile_panel_spec.compile_panel(bad_shot, profiles, passes_path)

    def test_high_pass1_guardrail_pass3_scope_and_identity_critical_default(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            passes_path = _write_passes_fixture(
                root / "passes",
                actors={"Hero": {"camera_azimuth_deg": 0.0, "head_bbox": [80, 20, 140, 80]}},
            )
            profiles = {
                "Hero": {
                    "trigger": "hero_char",
                    "appearance": "tall traveler",
                    "hair": "dark hair",
                    "wardrobe": "plain smooth wool cloak",
                    "asymmetric_props": [
                        {
                            "side": "R",
                            "text": "brass clasp on {side} shoulder",
                            "pass_scope": "pass3",
                        }
                    ],
                }
            }
            identity_catalog = {
                "Hero": {
                    "traits": {
                        "face": {"value": "warm oval face"},
                        "wardrobe": {"value": "intact wool cloak"},
                        "scarf": "crimson wool scarf",
                        "scars": {"value": "brow scar", "critical": False},
                        "optional_note": {"value": "subtle cuff stitch"},
                    }
                }
            }
            base_shot = {
                "panel_id": "S09-001",
                "scene_setting": "stone courtyard",
                "actors": [{"name": "Hero"}],
            }

            for bad_strength in (0.3401, 0.35, 0.46, True, False):
                with self.subTest(bad_strength=bad_strength):
                    with self.assertRaises(ValueError):
                        compile_panel_spec.compile_panel(
                            {**base_shot, "pass1": {"image_strength": bad_strength}},
                            profiles,
                            passes_path,
                            identity_catalog=identity_catalog,
                        )
            for bad_override in (1, "true", None):
                with self.subTest(bad_override=bad_override):
                    with self.assertRaises(ValueError):
                        compile_panel_spec.compile_panel(
                            {
                                **base_shot,
                                "allow_high_pass1_strength": bad_override,
                                "pass1": {"image_strength": 0.46},
                            },
                            profiles,
                            passes_path,
                            identity_catalog=identity_catalog,
                        )

            ok_edge, inv = compile_panel_spec.compile_panel(
                {**base_shot, "pass1": {"image_strength": 0.34}},
                profiles,
                passes_path,
                identity_catalog=identity_catalog,
            )
            self.assertEqual(ok_edge["pass1"]["image_strength"], 0.34)
            # pass_scope="pass3" omits the prop from Pass 1 and Pass 2 prompts while keeping its critical invariant.
            self.assertNotIn("brass clasp", ok_edge["pass1"]["prompt"])
            self.assertNotIn("brass clasp", ok_edge["actors"][0]["prompt"])
            checks = {c["id"]: c for c in inv["checks"]}
            self.assertTrue(checks["prop_side:Hero:0"]["critical"])
            self.assertEqual(checks["prop_side:Hero:0"]["expected"], "viewer's left")
            for craft_id in (
                "comic_ink_finish",
                "clean_hands_and_pose",
                "skin_tone_and_expression",
            ):
                self.assertTrue(checks[craft_id]["critical"])
                self.assertEqual(checks[craft_id]["category"], "craft")
            self.assertTrue(checks["identity_trait:Hero:face"]["critical"])
            self.assertTrue(checks["identity_trait:Hero:wardrobe"]["critical"])
            self.assertTrue(checks["identity_trait:Hero:scarf"]["critical"])
            self.assertTrue(checks["identity_trait:Hero:optional_note"]["critical"])
            self.assertFalse(checks["identity_trait:Hero:scars"]["critical"])

            override_spec, _ = compile_panel_spec.compile_panel(
                {
                    **base_shot,
                    "allow_high_pass1_strength": True,
                    "pass1": {"image_strength": 0.46},
                },
                profiles,
                passes_path,
                identity_catalog=identity_catalog,
            )
            self.assertEqual(override_spec["pass1"]["image_strength"], 0.46)

    def test_prop_init_source_defaults_and_pass2_profile_overrides(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            passes_path = _write_passes_fixture(
                root / "passes",
                actors={"Regnor": {"camera_azimuth_deg": -38.0, "head_bbox": [80, 20, 140, 80]}},
                prop_masks={
                    "Regnor shield": "mask_prop_Regnor_shield.png",
                    "Clasp": "mask_prop_Clasp.png",
                },
                prop_bboxes={
                    "Regnor shield": [20, 40, 70, 120],
                    "Clasp": [85, 90, 110, 115],
                },
            )
            profiles = {
                "Regnor": {
                    "trigger": "regnor_char",
                    "pass1_appearance": "broad warrior with clean-shaven jaw",
                    "pass2_appearance": "warrior close-up with crooked nose and steel-blue eyes",
                    "appearance": "tall warrior with crooked nose",
                    "pass2_hair": "parted dark brown hair",
                    "hair": "shoulder-length dark brown hair",
                    "pass2_wardrobe": "high ivory cloak collar",
                    "wardrobe": "ivory cloak and dark navy shield",
                }
            }
            shot_spec = {
                "panel_id": "S09-001",
                "scene_setting": "moonlit alley",
                "actors": [{"name": "Regnor"}],
                "props": [
                    {
                        "name": "Regnor shield",
                        "prompt": "round dark navy shield with brass rim",
                        "init_source": "cel_inside_mask",
                    },
                    {
                        "name": "Clasp",
                        "prompt": "brass eye clasp on cloak",
                    },
                    {
                        "name": "Regnor shield",
                    },
                ],
            }
            # Remove duplicate third entry before valid compile check
            valid_shot = json.loads(json.dumps(shot_spec))
            valid_shot["props"] = valid_shot["props"][:2]

            ink_spec, _ = compile_panel_spec.compile_panel(valid_shot, profiles, passes_path)
            p1_prompt = ink_spec["pass1"]["prompt"]
            p2_prompt = ink_spec["actors"][0]["prompt"]
            self.assertIn("broad warrior with clean-shaven jaw", p1_prompt)
            self.assertNotIn("steel-blue eyes", p1_prompt)
            self.assertIn("warrior close-up with crooked nose and steel-blue eyes", p2_prompt)
            self.assertIn("parted dark brown hair", p2_prompt)
            self.assertIn("high ivory cloak collar", p2_prompt)
            self.assertNotIn("dark navy shield", p2_prompt)

            # init_source == "cel_inside_mask" defaults guide_blend to 0.0 when omitted; "composite" keeps 0.25
            shield_prop, clasp_prop = ink_spec["props"]
            self.assertEqual(shield_prop["init_source"], "cel_inside_mask")
            self.assertEqual(shield_prop["guide_blend"], 0.0)
            self.assertEqual(clasp_prop["init_source"], "composite")
            self.assertEqual(clasp_prop["guide_blend"], 0.25)

            # Explicit guide_blend overrides the 0.0 default for cel_inside_mask
            explicit_blend_shot = json.loads(json.dumps(valid_shot))
            explicit_blend_shot["props"][0]["guide_blend"] = 0.12
            ink_explicit, _ = compile_panel_spec.compile_panel(
                explicit_blend_shot, profiles, passes_path
            )
            self.assertEqual(ink_explicit["props"][0]["guide_blend"], 0.12)

            # Invalid init_source rejected strictly
            for bad_source in ("cel", "pass2", "", None, True, 5):
                bad_shot = json.loads(json.dumps(valid_shot))
                bad_shot["props"][0]["init_source"] = bad_source
                with self.assertRaisesRegex(ValueError, "init_source"):
                    compile_panel_spec.compile_panel(bad_shot, profiles, passes_path)

    def test_adaptive_min_crop_px_cel_inside_mask_defaults_and_macro_guard(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            passes_path = _write_passes_fixture(
                root / "passes",
                actors={"Garrik": {"camera_azimuth_deg": 38.0, "head_bbox": [80, 20, 140, 80]}},
                prop_masks={
                    "TinyCog": "mask_prop_TinyCog.png",
                    "LargeShield": "mask_prop_LargeShield.png",
                    "MissingBoxProp": "mask_prop_MissingBoxProp.png",
                },
                prop_bboxes={
                    "TinyCog": [100, 80, 125, 105],       # 25x25 -> needed_pad = ceil((220-25)/2) = 98
                    "LargeShield": [10, 10, 210, 180],    # 200x170 -> needed_pad = 10 -> base 28 wins
                    "MissingBoxProp": None,
                },
            )
            profiles = {
                "Garrik": {
                    "trigger": "garrik_char",
                    "appearance": "stocky bearded dwarf artificer",
                    "wardrobe": "indigo cloak with diagonal brown leather strap",
                }
            }
            shot_spec = {
                "panel_id": "S10-001",
                "scene_setting": "arcane workshop",
                "actors": [
                    {
                        "name": "Garrik",
                        "angle_label": "three-quarter close-up",  # Pass 2 close-up MUST stay allowed!
                        "pass2_action": "close-up focus",
                    }
                ],
                "props": [
                    {
                        "name": "TinyCog",
                        "prompt": "tmr_e5_ink, ten-tooth six-spoke bronze cog badge riveted on leather strap",
                        "init_source": "cel_inside_mask",
                    },
                    {
                        "name": "LargeShield",
                        "prompt": "tmr_e5_ink, iron-rimmed wooden shield",
                        "init_source": "composite",
                    },
                    {
                        "name": "MissingBoxProp",
                        "prompt": "tmr_e5_ink, brass buckle",
                        "init_source": "cel_inside_mask",
                        "style_scale": 0.72,
                        "steps": 13,
                        "image_strength": 0.44,
                        "guide_blend": 0.15,
                        "dilate_px": 5,
                        "feather_px": 2.5,
                        "pad_px": 16,
                    },
                ],
            }

            ink_spec, _ = compile_panel_spec.compile_panel(shot_spec, profiles, passes_path)
            cog, shield, buckle = ink_spec["props"]

            # 1. Adaptive min_crop_px=220 expands small prop when pad_px omitted
            self.assertEqual(cog["pad_px"], 98)
            self.assertEqual(shield["pad_px"], 28)

            # 2. Calibrated cel_inside_mask defaults vs composite defaults + explicit overrides
            self.assertEqual(cog["guide_blend"], 0.0)
            self.assertEqual(cog["style_scale"], 1.0)
            self.assertEqual(cog["steps"], 11)
            self.assertEqual(cog["image_strength"], 0.48)
            self.assertEqual(cog["dilate_px"], 3)
            self.assertEqual(cog["feather_px"], 1.5)

            self.assertEqual(shield["guide_blend"], 0.25)
            self.assertEqual(shield["style_scale"], 0.50)
            self.assertEqual(shield["steps"], 9)
            self.assertEqual(shield["image_strength"], 0.38)
            self.assertEqual(shield["dilate_px"], 9)
            self.assertEqual(shield["feather_px"], 5.0)

            # Explicit overrides on cel_inside_mask always win
            self.assertEqual(buckle["style_scale"], 0.72)
            self.assertEqual(buckle["steps"], 13)
            self.assertEqual(buckle["image_strength"], 0.44)
            self.assertEqual(buckle["guide_blend"], 0.15)
            self.assertEqual(buckle["dilate_px"], 5)
            self.assertEqual(buckle["feather_px"], 2.5)
            self.assertEqual(buckle["pad_px"], 16)

            # 3. Explicit pad_px without min_crop_px stays backwards-compatible (does not expand)
            explicit_pad_shot = json.loads(json.dumps(shot_spec))
            explicit_pad_shot["props"][0]["pad_px"] = 20
            ink_explicit_pad, _ = compile_panel_spec.compile_panel(
                explicit_pad_shot, profiles, passes_path
            )
            self.assertEqual(ink_explicit_pad["props"][0]["pad_px"], 20)

            # 4. Explicit pad_px WITH explicit min_crop_px expands to max(pad_px, needed_pad)
            explicit_both_shot = json.loads(json.dumps(shot_spec))
            explicit_both_shot["props"][0]["pad_px"] = 20
            explicit_both_shot["props"][0]["min_crop_px"] = 220
            ink_both, _ = compile_panel_spec.compile_panel(
                explicit_both_shot, profiles, passes_path
            )
            self.assertEqual(ink_both["props"][0]["pad_px"], 98)

            # 5. Explicit min_crop_px=0 disables adaptive expansion when pad_px omitted
            opt_out_shot = json.loads(json.dumps(shot_spec))
            opt_out_shot["props"][0]["min_crop_px"] = 0
            ink_opt_out, _ = compile_panel_spec.compile_panel(
                opt_out_shot, profiles, passes_path
            )
            self.assertEqual(ink_opt_out["props"][0]["pad_px"], 28)

            # 6. Pass 3 macro-blur prompt guard rejects triggers unless allow_macro_triggers=True
            for bad_prompt in (
                "close-up of bronze cog",
                "close up bronze cog",
                "closeup bronze cog",
                "macro view of bronze cog",
                "bronze cog with soft bokeh",
                "bronze cog in shallow depth of field",
            ):
                bad_macro_shot = json.loads(json.dumps(shot_spec))
                bad_macro_shot["props"][0]["prompt"] = bad_prompt
                with self.subTest(bad_prompt=bad_prompt):
                    with self.assertRaisesRegex(ValueError, "allow_macro_triggers"):
                        compile_panel_spec.compile_panel(bad_macro_shot, profiles, passes_path)

                    bad_macro_shot["allow_macro_triggers"] = True
                    allowed_spec, _ = compile_panel_spec.compile_panel(
                        bad_macro_shot, profiles, passes_path
                    )
                    self.assertEqual(allowed_spec["props"][0]["prompt"], bad_prompt)

            # Invalid min_crop_px / allow_macro_triggers rejected
            for bad_min_crop in (-1, True, 1.5, "220"):
                bad_shot = json.loads(json.dumps(shot_spec))
                bad_shot["props"][0]["min_crop_px"] = bad_min_crop
                with self.assertRaises(ValueError):
                    compile_panel_spec.compile_panel(bad_shot, profiles, passes_path)

            bad_flag_shot = json.loads(json.dumps(shot_spec))
            bad_flag_shot["allow_macro_triggers"] = "yes"
            with self.assertRaises(ValueError):
                compile_panel_spec.compile_panel(bad_flag_shot, profiles, passes_path)

            # min_crop_px is prop-only and MUST be rejected on actors[*] as an unknown key
            bad_actor_min_crop = json.loads(json.dumps(shot_spec))
            bad_actor_min_crop["actors"][0]["min_crop_px"] = 220
            with self.assertRaisesRegex(ValueError, "Unknown key"):
                compile_panel_spec.compile_panel(bad_actor_min_crop, profiles, passes_path)

            # pad_top_px passes through cleanly on actors[*] for tall horns/hats and rejects bad values
            tall_head_shot = json.loads(json.dumps(shot_spec))
            tall_head_shot["actors"][0]["pad_top_px"] = 88
            tall_spec, _ = compile_panel_spec.compile_panel(tall_head_shot, profiles, passes_path)
            self.assertEqual(tall_spec["actors"][0]["pad_top_px"], 88)
            tall_head_shot["actors"][0]["pad_top_px"] = None
            none_spec, _ = compile_panel_spec.compile_panel(tall_head_shot, profiles, passes_path)
            self.assertIsNone(none_spec["actors"][0]["pad_top_px"])
            for bad_pad in (-1, True, False, 12.5):
                bad_pad_shot = json.loads(json.dumps(shot_spec))
                bad_pad_shot["actors"][0]["pad_top_px"] = bad_pad
                with self.assertRaises(ValueError):
                    compile_panel_spec.compile_panel(bad_pad_shot, profiles, passes_path)

    def test_packet_ingestion_visible_traits_off_camera_and_provenance(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            passes_path = _write_passes_fixture(
                root / "passes",
                actors={
                    "HeroA": {"camera_azimuth_deg": 20.0, "head_bbox": [20, 20, 80, 80]},
                    "HeroB": {"camera_azimuth_deg": -25.0, "head_bbox": [160, 20, 220, 80]},
                },
                prop_masks={"BrassKey": "mask_prop_BrassKey.png"},
                prop_bboxes={"BrassKey": [100, 100, 130, 130]},
            )
            style_lora = root / "style.safetensors"
            lora_a = root / "hero_a.safetensors"
            lora_b = root / "hero_b.safetensors"
            for p in (style_lora, lora_a, lora_b):
                p.write_bytes(b"weights")

            profiles = {
                "HeroA": {
                    "trigger": "heroa_tok",
                    "lora_path": str(lora_a),
                    "appearance": "tall traveler in wool cloak",
                    "wardrobe": "cobalt wool cloak",
                },
                "HeroB": {
                    "trigger": "herob_tok",
                    "lora_path": str(lora_b),
                    "appearance": "short artisan in leather apron",
                    "wardrobe": "brown leather apron",
                },
            }
            identity_catalog = {
                "HeroA": {
                    "traits": {
                        "jaw_scar": {"value": "crescent jaw scar", "guide": "Left jaw"},
                        "back_mark": {"value": "hidden shoulder brand", "critical": True},
                        "cuff_stitch": {"value": "silver cuff stitch", "critical": False},
                    }
                },
                "HeroB": {
                    "traits": {
                        "goggles": {"value": "brass goggles", "guide": "On forehead"},
                        "boot_buckle": {"value": "iron boot buckle", "critical": True},
                    }
                },
                "Ash": {
                    "traits": {
                        "eyepatch": {"value": "leather eyepatch", "critical": True},
                    }
                },
            }
            packet = {
                "panel": "S05-012",
                "scene_setting": "mossy stone archway at dusk",
                "scene_lighting": "cool twilight rim light",
                "scene_has_candle": False,
                "actors_meta": {
                    "HeroA": {
                        "hood_state": "lowered",
                        "expression": "watchful stare",
                        "visible_props": ["BrassKey"],
                    },
                    "HeroB": {
                        "hood_state": "none",
                        "expression": "focused brow",
                    },
                },
                "selected_traits": {
                    "HeroA": {
                        "jaw_scar": {"value": "crescent jaw scar", "guide": "Left jaw"},
                        "cuff_stitch": {"value": "silver cuff stitch"},
                        "packet_only_badge": {
                            "value": "bronze guild pin",
                            "guide": "On collar",
                            "critical": False,
                        },
                    },
                    "HeroB": {},
                },
                "contacts": {
                    "key_grip": {
                        "holder": "HeroA",
                        "status": "secure",
                        "view": "front",
                        "contact": "HeroA right hand holds BrassKey ring",
                        "clearance": "fingers clear of cloak hem",
                    },
                    "hidden_sheath": {
                        "holder": "HeroB",
                        "status": "hidden",
                        "occlusion": "sheath stays obscured behind HeroB cloak fold",
                    },
                },
                "contact_references": {"key_grip": "refs/key_grip.png"},
                "lit_guide": "guides/S05-012_lit.png",
                "camera_reference": "refs/S05-012_cam.png",
                "pose_brief": "briefs/S05-012_pose.md",
                "evidence_sha256": {"pose_brief": "abc123"},
                "prompt_sha256": "def456",
                "take": "take_02",
                "direction": {"beat": "handoff"},
            }

            # 1. Synthesize panel_id, scene defaults, actors order, hood_state & expression from packet
            minimal_shot = {
                "style_lora": {"path": str(style_lora), "scale": 1.0},
            }
            ink_spec, invariants = compile_panel_spec.compile_panel(
                minimal_shot,
                profiles,
                passes_path,
                identity_catalog=identity_catalog,
                packet=packet,
            )
            validated = ink_panel.validate_panel_spec(ink_spec, base_dir=passes_path.parent)
            self.assertEqual([a.name for a in validated.actors], ["HeroA", "HeroB"])
            self.assertEqual(invariants["panel_id"], "S05-012")
            self.assertIn("mossy stone archway at dusk", ink_spec["pass1"]["prompt"])
            self.assertIn("cool twilight rim light", ink_spec["pass1"]["prompt"])
            self.assertIn("watchful stare", ink_spec["actors"][0]["prompt"])
            self.assertIn("lowered hood folded behind the neck", ink_spec["actors"][0]["prompt"])
            self.assertIn("focused brow", ink_spec["actors"][1]["prompt"])

            # Visible-trait scoping: ONLY selected_traits emitted (never unselected back_mark/goggles/boot_buckle)
            check_map = {c["id"]: c for c in invariants["checks"]}
            self.assertIn("identity_trait:HeroA:jaw_scar", check_map)
            self.assertIn("identity_trait:HeroA:cuff_stitch", check_map)
            self.assertIn("identity_trait:HeroA:packet_only_badge", check_map)
            self.assertNotIn("identity_trait:HeroA:back_mark", check_map)
            self.assertNotIn("identity_trait:HeroB:goggles", check_map)
            self.assertNotIn("identity_trait:HeroB:boot_buckle", check_map)
            self.assertNotIn("identity_trait:Ash:eyepatch", check_map)
            self.assertTrue(check_map["identity_trait:HeroA:jaw_scar"]["critical"])
            # Inherits critical=False from identity_catalog and from selected_traits
            self.assertFalse(check_map["identity_trait:HeroA:cuff_stitch"]["critical"])
            self.assertFalse(check_map["identity_trait:HeroA:packet_only_badge"]["critical"])

            # Contact invariant & provenance on both outputs
            self.assertIn("contact:key_grip", check_map)
            self.assertEqual(check_map["contact:key_grip"]["category"], "contact")
            self.assertEqual(check_map["contact:key_grip"]["actor"], "HeroA")
            self.assertEqual(check_map["contact:key_grip"]["expected"], "secure")
            self.assertTrue(check_map["contact:key_grip"]["critical"])
            self.assertIn("HeroA right hand holds BrassKey ring", check_map["contact:key_grip"]["description"])
            self.assertIn("contact:hidden_sheath", check_map)
            self.assertEqual(check_map["contact:hidden_sheath"]["expected"], "hidden")
            self.assertEqual(
                check_map["contact:hidden_sheath"]["description"],
                "sheath stays obscured behind HeroB cloak fold",
            )
            self.assertEqual(ink_spec["packet_provenance"]["panel"], "S05-012")
            self.assertEqual(ink_spec["packet_provenance"]["take"], "take_02")
            self.assertEqual(ink_spec["packet_provenance"]["prompt_sha256"], "def456")
            self.assertEqual(ink_spec["packet_provenance"], invariants["packet_provenance"])

            # 2. Visible-trait scoping works WITHOUT identity_catalog
            _, inv_no_cat = compile_panel_spec.compile_panel(
                minimal_shot,
                profiles,
                passes_path,
                packet=packet,
            )
            no_cat_map = {c["id"]: c for c in inv_no_cat["checks"]}
            self.assertIn("identity_trait:HeroA:jaw_scar", no_cat_map)
            self.assertIn("identity_trait:HeroA:cuff_stitch", no_cat_map)
            self.assertTrue(no_cat_map["identity_trait:HeroA:cuff_stitch"]["critical"])
            self.assertFalse(no_cat_map["identity_trait:HeroA:packet_only_badge"]["critical"])

            # 3. Shot overrides packet defaults, and panel mismatch or off-cast actor is rejected
            override_shot = {
                "panel_id": "S05-012",
                "scene_setting": "torchlit courtyard",
                "actors": [{"name": "HeroA", "expression": "grim frown"}],
            }
            ink_over, _ = compile_panel_spec.compile_panel(
                override_shot, profiles, passes_path, packet=packet
            )
            self.assertIn("torchlit courtyard", ink_over["pass1"]["prompt"])
            self.assertIn("grim frown", ink_over["actors"][0]["prompt"])
            self.assertEqual([a["name"] for a in ink_over["actors"]], ["HeroA"])

            with self.assertRaisesRegex(ValueError, "does not match packet.panel"):
                compile_panel_spec.compile_panel(
                    {"panel_id": "S99-999"}, profiles, passes_path, packet=packet
                )
            with self.assertRaisesRegex(ValueError, "not in packet visible cast"):
                compile_panel_spec.compile_panel(
                    {"actors": [{"name": "Intruder"}]}, profiles, passes_path, packet=packet
                )

            # 4. Off-camera character name rejection (word-boundary, case-insensitive)
            # Substring "ashes" must pass; word-boundary "ash" / "Ash" in Pass 1/2/3 must fail
            ok_ashes_shot = {
                "panel_id": "S05-012",
                "scene_setting": "courtyard scattered with grey ashes",
            }
            compile_panel_spec.compile_panel(
                ok_ashes_shot, profiles, passes_path, identity_catalog=identity_catalog, packet=packet
            )
            for bad_field_shot in (
                {"panel_id": "S05-012", "scene_setting": "waiting beside Ash at the gate"},
                {"panel_id": "S05-012", "actors": [{"name": "HeroA", "pass2_action": "glancing toward ash"}]},
                {
                    "panel_id": "S05-012",
                    "props": [{"name": "BrassKey", "prompt": "engraved key forged by Ash"}],
                },
            ):
                with self.assertRaisesRegex(ValueError, "off-camera character 'Ash'"):
                    compile_panel_spec.compile_panel(
                        bad_field_shot,
                        profiles,
                        passes_path,
                        identity_catalog=identity_catalog,
                        packet=packet,
                    )

            # 5. CLI --packet integration
            shot_file = root / "shot.json"
            profiles_file = root / "profiles.json"
            packet_file = root / "packet.json"
            out_spec = root / "out" / "panel_ink.json"
            out_inv = root / "out" / "invariants.json"
            shot_file.write_text(json.dumps(minimal_shot), encoding="utf-8")
            profiles_file.write_text(json.dumps(profiles), encoding="utf-8")
            packet_file.write_text(json.dumps(packet), encoding="utf-8")
            stdout_buf = io.StringIO()
            with redirect_stdout(stdout_buf):
                rc = compile_panel_spec.cli(
                    [
                        "--shot",
                        str(shot_file),
                        "--profiles",
                        str(profiles_file),
                        "--passes-manifest",
                        str(passes_path),
                        "--packet",
                        str(packet_file),
                        "--out-spec",
                        str(out_spec),
                        "--out-invariants",
                        str(out_inv),
                    ]
                )
            self.assertEqual(rc, 0)
            written_spec = json.loads(out_spec.read_text(encoding="utf-8"))
            written_inv = json.loads(out_inv.read_text(encoding="utf-8"))
            self.assertEqual(written_spec["packet_provenance"]["panel"], "S05-012")
            self.assertEqual(written_inv["packet_provenance"]["take"], "take_02")

    def test_independent_head_orientation_rear_facing_pass2_guard_matrix(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            style_lora = root / "style.safetensors"
            hero_lora = root / "hero.safetensors"
            style_lora.write_bytes(b"weights")
            hero_lora.write_bytes(b"weights")

            profiles = {
                "HeroA": {
                    "trigger": "heroa_tok",
                    "lora_path": str(hero_lora),
                    "appearance": "rangy courier",
                    "wardrobe": "linen coat",
                    "asymmetric_props": [
                        {
                            "side": "L",
                            "text": "brass satchel strap across {side} shoulder",
                            "pass_scope": "both",
                        }
                    ],
                }
            }

            # Case 1: Body away (camera_azimuth_deg=165), Head profile (head_azimuth_deg=75 AND pose_axes.Head.view="profile") -> Pass 2 RUNS!
            passes_case1 = _write_passes_fixture(
                root / "passes_c1",
                actors={
                    "HeroA": {
                        "camera_azimuth_deg": 165.0,
                        "head_azimuth_deg": 75.0,
                        "head_view": "profile",
                        "head_bbox": [80, 20, 140, 80],
                    }
                },
            )
            shot_c1 = {
                "panel_id": "S06-001",
                "scene_setting": "alleyway",
                "style_lora": {"path": str(style_lora), "scale": 1.0},
                "actors": [{"name": "HeroA"}],
            }
            ink_c1, inv_c1 = compile_panel_spec.compile_panel(shot_c1, profiles, passes_case1)
            self.assertEqual([a["name"] for a in ink_c1["actors"]], ["HeroA"])
            self.assertNotIn("skipped_rear_head_actors", ink_c1)
            # Pass 1 keeps body rear view and Pass 2 torso prop uses camera_azimuth_deg=165 ("viewer's left" for L;
            # head_azimuth_deg=75 would have flipped L to "viewer's right"), while Pass 2 angle_label uses
            # head_azimuth_deg=75 ("side profile").
            self.assertIn("rear view", ink_c1["pass1"]["prompt"])
            self.assertIn("side profile", ink_c1["actors"][0]["prompt"])
            self.assertIn("viewer's left", ink_c1["actors"][0]["prompt"])
            self.assertNotIn("viewer's right", ink_c1["actors"][0]["prompt"])
            self.assertFalse(inv_c1["rig_states"]["HeroA"].get("pass2_skipped_rear_head", False))
            ink_panel.validate_panel_spec(ink_c1, base_dir=passes_case1.parent)

            # Case 1b: Body away (165) in legacy passes without head_azimuth_deg, but packet pose_axes.Head.view="profile" -> Pass 2 RUNS!
            passes_c1_pkt = _write_passes_fixture(
                root / "passes_c1_pkt",
                actors={"HeroA": {"camera_azimuth_deg": 165.0, "head_bbox": [80, 20, 140, 80]}},
            )
            pkt_c1 = {
                "panel": "S06-001",
                "actors_meta": {"HeroA": {"hood_state": "none"}},
                "pose_axes": {"HeroA": {"Head": {"facing": "left", "view": "profile"}}},
            }
            ink_c1_pkt, _ = compile_panel_spec.compile_panel(
                shot_c1, profiles, passes_c1_pkt, packet=pkt_c1
            )
            self.assertEqual([a["name"] for a in ink_c1_pkt["actors"]], ["HeroA"])
            self.assertIn("rear view", ink_c1_pkt["pass1"]["prompt"])
            self.assertIn("side profile", ink_c1_pkt["actors"][0]["prompt"])

            # Case 1c: Body away (165) in legacy passes without head_azimuth_deg, packet pose_axes.Head.view="toward camera" -> Pass 2 uses "front view"
            pkt_c1_front = {
                "panel": "S06-001",
                "actors_meta": {"HeroA": {"hood_state": "none"}},
                "pose_axes": {"HeroA": {"Head": {"facing": "front", "view": "toward camera"}}},
            }
            ink_c1_front, _ = compile_panel_spec.compile_panel(
                shot_c1, profiles, passes_c1_pkt, packet=pkt_c1_front
            )
            self.assertEqual([a["name"] for a in ink_c1_front["actors"]], ["HeroA"])
            self.assertIn("rear view", ink_c1_front["pass1"]["prompt"])
            self.assertIn("front view", ink_c1_front["actors"][0]["prompt"])

            # Case 2: Body front (camera_azimuth_deg=0), Head away (head_azimuth_deg=150 AND pose_axes.Head.view="away from camera") -> Pass 2 SKIPPED!
            passes_c2 = _write_passes_fixture(
                root / "passes_c2",
                actors={
                    "HeroA": {
                        "camera_azimuth_deg": 0.0,
                        "head_azimuth_deg": 150.0,
                        "head_view": "away from camera",
                        "head_bbox": [80, 20, 140, 80],
                    }
                },
            )
            ink_c2, inv_c2 = compile_panel_spec.compile_panel(shot_c1, profiles, passes_c2)
            self.assertEqual(ink_c2["actors"], [])
            self.assertIn("rangy courier", ink_c2["pass1"]["prompt"])
            self.assertEqual(len(ink_c2["skipped_rear_head_actors"]), 1)
            self.assertEqual(ink_c2["skipped_rear_head_actors"][0]["name"], "HeroA")
            self.assertEqual(ink_c2["skipped_rear_head_actors"][0]["head_azimuth_deg"], 150.0)
            self.assertEqual(ink_c2["skipped_rear_head_actors"][0]["camera_azimuth_deg"], 0.0)
            self.assertTrue(inv_c2["rig_states"]["HeroA"]["pass2_skipped_rear_head"])
            self.assertEqual(inv_c2["rig_states"]["HeroA"]["head_azimuth_deg"], 150.0)
            ink_panel.validate_panel_spec(ink_c2, base_dir=passes_c2.parent)

            # Case 2b: Body front (0) in passes without head_azimuth_deg, packet pose_axes.Head.view="away from camera" -> Pass 2 SKIPPED!
            passes_c2_pkt = _write_passes_fixture(
                root / "passes_c2_pkt",
                actors={"HeroA": {"camera_azimuth_deg": 0.0, "head_bbox": [80, 20, 140, 80]}},
            )
            pkt_c2 = {
                "panel": "S06-001",
                "actors_meta": {"HeroA": {"hood_state": "none"}},
                "pose_axes": {"HeroA": {"Head": {"facing": "back", "view": "away from camera"}}},
            }
            ink_c2_pkt, inv_c2_pkt = compile_panel_spec.compile_panel(
                shot_c1, profiles, passes_c2_pkt, packet=pkt_c2
            )
            self.assertEqual(ink_c2_pkt["actors"], [])
            self.assertEqual(ink_c2_pkt["skipped_rear_head_actors"][0]["head_view"], "away from camera")
            self.assertTrue(inv_c2_pkt["rig_states"]["HeroA"]["pass2_skipped_rear_head"])

            # Case 3: Both away (170, 165) -> Pass 2 SKIPPED; force_pass2_rear_head=True overrides and runs Pass 2!
            passes_c3 = _write_passes_fixture(
                root / "passes_c3",
                actors={
                    "HeroA": {
                        "camera_azimuth_deg": 170.0,
                        "head_azimuth_deg": 165.0,
                        "head_view": "away from camera",
                        "head_bbox": [80, 20, 140, 80],
                    }
                },
            )
            ink_c3_skip, inv_c3_skip = compile_panel_spec.compile_panel(shot_c1, profiles, passes_c3)
            self.assertEqual(ink_c3_skip["actors"], [])
            self.assertTrue(inv_c3_skip["rig_states"]["HeroA"]["pass2_skipped_rear_head"])

            shot_c3_force = json.loads(json.dumps(shot_c1))
            shot_c3_force["actors"][0]["force_pass2_rear_head"] = True
            ink_c3_force, inv_c3_force = compile_panel_spec.compile_panel(
                shot_c3_force, profiles, passes_c3
            )
            self.assertEqual([a["name"] for a in ink_c3_force["actors"]], ["HeroA"])
            self.assertNotIn("skipped_rear_head_actors", ink_c3_force)
            self.assertNotIn("pass2_skipped_rear_head", inv_c3_force["rig_states"]["HeroA"])

            # Case 4: Legacy passes.json with no head orientation and no pose_axes -> falls back cleanly to camera_azimuth_deg
            passes_c4_rear = _write_passes_fixture(
                root / "passes_c4_rear",
                actors={"HeroA": {"camera_azimuth_deg": 160.0, "head_bbox": [80, 20, 140, 80]}},
            )
            ink_c4_rear, inv_c4_rear = compile_panel_spec.compile_panel(shot_c1, profiles, passes_c4_rear)
            self.assertEqual(ink_c4_rear["actors"], [])
            self.assertTrue(inv_c4_rear["rig_states"]["HeroA"]["pass2_skipped_rear_head"])

            passes_c4_front = _write_passes_fixture(
                root / "passes_c4_front",
                actors={"HeroA": {"camera_azimuth_deg": 45.0, "head_bbox": [80, 20, 140, 80]}},
            )
            ink_c4_front, inv_c4_front = compile_panel_spec.compile_panel(shot_c1, profiles, passes_c4_front)
            self.assertEqual([a["name"] for a in ink_c4_front["actors"]], ["HeroA"])
            self.assertNotIn("pass2_skipped_rear_head", inv_c4_front["rig_states"]["HeroA"])

            # Threshold validation on rear_head_azimuth_deg
            with self.assertRaises(ValueError):
                compile_panel_spec.compile_panel(
                    {**shot_c1, "rear_head_azimuth_deg": 0.0}, profiles, passes_c4_front
                )
            with self.assertRaises(ValueError):
                compile_panel_spec.compile_panel(
                    {**shot_c1, "rear_head_azimuth_deg": 181.0}, profiles, passes_c4_front
                )

    def test_phase2_3_overlay_mode_pose_fidelity_expression_and_scene_elements(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            passes_dir = root / "passes"
            passes_path = _write_passes_fixture(
                passes_dir,
                actors={"HeroA": {"camera_azimuth_deg": 12.0, "head_bbox": [80, 20, 140, 80]}},
            )
            ov_path = passes_dir / "overlay_Charm.png"
            ov_path.write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 32)
            pdata = json.loads(passes_path.read_text(encoding="utf-8"))
            pdata["prop_overlays"] = {
                "Charm": {"path": str(ov_path), "bbox": [10, 10, 40, 40], "supersample": 2}
            }
            passes_path.write_text(json.dumps(pdata), encoding="utf-8")

            profiles = {"HeroA": {"appearance": "hero", "hair": "dark", "wardrobe": "cloak"}}
            shot = {
                "panel_id": "P_NEW",
                "scene_setting": "stone hall",
                "required_scene_elements": [
                    "StudyTable",
                    {
                        "name": "HallStatue",
                        "mesh_pattern": "Statue",
                        "description": "Stone statue visible behind hero",
                    },
                ],
                "actors": [{"name": "HeroA", "expression": "grim determined scowl"}],
                "props": [{"name": "Charm", "mode": "deterministic_overlay", "tint_strength": 0.5}],
            }
            ink_spec, invariants = compile_panel_spec.compile_panel(shot, profiles, passes_path)
            self.assertEqual(ink_spec["props"][0]["mode"], "deterministic_overlay")
            check_ids = {c["id"]: c for c in invariants["checks"]}
            self.assertIn("pose_and_silhouette_fidelity", check_ids)
            self.assertTrue(check_ids["pose_and_silhouette_fidelity"]["critical"])
            self.assertIn("actor_expression:HeroA", check_ids)
            self.assertTrue(check_ids["actor_expression:HeroA"]["critical"])
            self.assertIn("grim determined scowl", check_ids["actor_expression:HeroA"]["expected"])
            self.assertIn("required_scene_geometry:StudyTable", check_ids)
            self.assertIn("required_scene_geometry:HallStatue", check_ids)
            self.assertTrue(check_ids["required_scene_geometry:StudyTable"]["critical"])

            # Missing overlay entry in passes.json rejects deterministic_overlay cleanly
            with self.assertRaisesRegex(ValueError, "prop_overlays"):
                compile_panel_spec.compile_panel(
                    {**shot, "props": [{"name": "Missing", "mode": "deterministic_overlay"}]},
                    profiles,
                    passes_path,
                )

    def test_actor_expression_check_omitted_for_rear_head_and_preserved_for_profile(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            profiles = {"HeroA": {"appearance": "scout", "hair": "dark", "wardrobe": "cloak"}}
            base_shot = {
                "panel_id": "P_EXPR",
                "scene_setting": "stone courtyard",
                "actors": [{"name": "HeroA", "expression": "tense watchful glare"}],
            }

            # 150-degree rear-facing head skips Pass 2 -> omit actor_expression check
            passes_rear = _write_passes_fixture(
                root / "passes_rear",
                actors={
                    "HeroA": {
                        "camera_azimuth_deg": 150.0,
                        "head_azimuth_deg": 150.0,
                        "head_view": "away from camera",
                        "head_bbox": [80, 20, 140, 80],
                    }
                },
            )
            _, inv_rear = compile_panel_spec.compile_panel(base_shot, profiles, passes_rear)
            rear_ids = {c["id"] for c in inv_rear["checks"]}
            self.assertTrue(inv_rear["rig_states"]["HeroA"].get("pass2_skipped_rear_head"))
            self.assertNotIn("actor_expression:HeroA", rear_ids)

            # Glancing-back profile (body away 165 deg, head profile 75 deg) runs Pass 2 -> keep critical expression check
            passes_profile = _write_passes_fixture(
                root / "passes_profile",
                actors={
                    "HeroA": {
                        "camera_azimuth_deg": 165.0,
                        "head_azimuth_deg": 75.0,
                        "head_view": "profile",
                        "head_bbox": [80, 20, 140, 80],
                    }
                },
            )
            _, inv_prof = compile_panel_spec.compile_panel(base_shot, profiles, passes_profile)
            prof_checks = {c["id"]: c for c in inv_prof["checks"]}
            self.assertFalse(inv_prof["rig_states"]["HeroA"].get("pass2_skipped_rear_head", False))
            self.assertIn("actor_expression:HeroA", prof_checks)
            self.assertTrue(prof_checks["actor_expression:HeroA"]["critical"])
            self.assertEqual(prof_checks["actor_expression:HeroA"]["expected"], "tense watchful glare")


if __name__ == "__main__":
    unittest.main()
