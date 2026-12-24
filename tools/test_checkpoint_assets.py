from __future__ import annotations

from contextlib import redirect_stdout
import hashlib
import importlib.util
import io
import json
from pathlib import Path
import shutil
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import checkpoint_assets
import compile_panel_spec


class CheckpointAssetsTests(unittest.TestCase):
    def test_importable_without_bpy_mflux_pil_or_numpy(self):
        spec = importlib.util.spec_from_file_location(
            "_checkpoint_assets_isolated", checkpoint_assets.__file__
        )
        assert spec is not None and spec.loader is not None
        isolated = importlib.util.module_from_spec(spec)
        with patch.dict(
            sys.modules,
            {
                spec.name: isolated,
                "bpy": None,
                "mathutils": None,
                "mflux": None,
                "PIL": None,
                "numpy": None,
            },
        ):
            spec.loader.exec_module(isolated)
        self.assertEqual(isolated.SCHEMA_VERSION, 1)

    def test_package_relocation_proof_tamper_and_absolute_path_rejection(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            scratch_src = root / "scratch_src"
            scratch_src.mkdir(parents=True)

            hero_blend = scratch_src / "HeroA.blend"
            hero_spec = scratch_src / "HeroA.json"
            turn_front = scratch_src / "front.png"
            turn_side = scratch_src / "side.png"
            hero_lora = scratch_src / "hero_a.safetensors"
            hero_lora_spec = scratch_src / "hero_a_train.json"
            style_lora = scratch_src / "ink_style.safetensors"
            style_lora_spec = scratch_src / "ink_style_train.json"

            hero_blend.write_bytes(b"BLENDER-HERO-A-DATA")
            hero_spec.write_text('{"hero": "HeroA"}', encoding="utf-8")
            turn_front.write_bytes(b"PNG-FRONT")
            turn_side.write_bytes(b"PNG-SIDE")
            hero_lora.write_bytes(b"LORA-HERO-A-WEIGHTS-12345")
            hero_lora_spec.write_text('{"rank": 16}', encoding="utf-8")
            style_lora.write_bytes(b"LORA-STYLE-WEIGHTS-67890")
            style_lora_spec.write_text('{"rank": 32}', encoding="utf-8")

            src_profiles = scratch_src / "render_profiles.json"
            src_profiles.write_text(
                json.dumps(
                    {
                        "style_lora": {
                            "path": f"/Users/example/scratch/{style_lora.name}",
                            "scale": 1.0,
                        },
                        "HeroA": {
                            "trigger": "heroa_tok",
                            "lora_path": str(hero_lora),
                            "style_lora_path": str(style_lora),
                            "lora_scale": 0.9,
                            "appearance": "tall traveler with dense scratchboard ink shading",
                        },
                    },
                    indent=2,
                ),
                encoding="utf-8",
            )

            manifest_spec = {
                "source_git_sha": "abc1234def",
                "base_model": "z-image-turbo",
                "profiles": str(src_profiles),
                "style_lora": {
                    "name": "InkStyle",
                    "path": str(style_lora),
                    "spec": str(style_lora_spec),
                    "scale": 1.0,
                },
                "heroes": {
                    "HeroA": {
                        "blend": str(hero_blend),
                        "spec": str(hero_spec),
                        "turnarounds": [str(turn_front), str(turn_side)],
                    }
                },
                "loras": {
                    "HeroA_v1": {
                        "path": str(hero_lora),
                        "spec": str(hero_lora_spec),
                        "trigger": "heroa_tok",
                        "scale": 0.9,
                    }
                },
            }
            manifest_spec_path = scratch_src / "checkpoint_spec.json"
            manifest_spec_path.write_text(json.dumps(manifest_spec, indent=2), encoding="utf-8")

            bundle_a = root / "bundle_a"
            stdout_buf = io.StringIO()
            with redirect_stdout(stdout_buf):
                rc = checkpoint_assets.cli(
                    ["--manifest", str(manifest_spec_path), "--out", str(bundle_a)]
                )
            self.assertEqual(rc, 0)

            # Verify layout and rewritten relative POSIX paths
            self.assertTrue((bundle_a / "Models" / "MPFB" / "HeroA" / "HeroA.blend").is_file())
            self.assertTrue((bundle_a / "Models" / "MPFB" / "HeroA" / "HeroA.json").is_file())
            self.assertTrue(
                (bundle_a / "Models" / "MPFB" / "HeroA" / "turnarounds" / "front.png").is_file()
            )
            self.assertTrue(
                (bundle_a / "Models" / "MPFB" / "HeroA" / "turnarounds" / "side.png").is_file()
            )
            self.assertTrue(
                (bundle_a / "Models" / "LoRAs" / "HeroA_v1" / "hero_a.safetensors").is_file()
            )
            self.assertTrue(
                (bundle_a / "Models" / "LoRAs" / "HeroA_v1" / "hero_a_train.json").is_file()
            )
            self.assertTrue(
                (bundle_a / "Models" / "LoRAs" / "InkStyle" / "ink_style.safetensors").is_file()
            )

            bundled_profiles = json.loads(
                (bundle_a / "Characters" / "render_profiles.json").read_text(encoding="utf-8")
            )
            self.assertEqual(
                bundled_profiles["HeroA"]["lora_path"],
                "../Models/LoRAs/HeroA_v1/hero_a.safetensors",
            )
            self.assertEqual(
                bundled_profiles["style_lora"]["path"],
                "../Models/LoRAs/InkStyle/ink_style.safetensors",
            )
            self.assertEqual(
                bundled_profiles["HeroA"]["style_lora_path"],
                "../Models/LoRAs/InkStyle/ink_style.safetensors",
            )
            # Prose word "scratchboard" is preserved cleanly
            self.assertIn("scratchboard", bundled_profiles["HeroA"]["appearance"])

            cm = json.loads((bundle_a / "checkpoint_manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(cm["schema_version"], 1)
            self.assertEqual(cm["source_git_sha"], "abc1234def")
            self.assertEqual(cm["base_model"], "z-image-turbo")
            relpaths = [entry["relpath"] for entry in cm["files"]]
            self.assertEqual(relpaths, sorted(relpaths))
            self.assertIn("Characters/render_profiles.json", relpaths)
            self.assertIn("Models/LoRAs/HeroA_v1/hero_a.safetensors", relpaths)
            self.assertIn("Models/MPFB/HeroA/HeroA.blend", relpaths)

            # Relocation proof: delete scratch_src completely, move bundle_a -> restored_b, verify restored_b PASSES
            shutil.rmtree(scratch_src)
            self.assertFalse(scratch_src.exists())
            restored_b = root / "relocated" / "restored_b"
            restored_b.parent.mkdir(parents=True)
            shutil.move(str(bundle_a), str(restored_b))
            self.assertFalse(bundle_a.exists())

            verify_buf = io.StringIO()
            with redirect_stdout(verify_buf):
                rc_verify = checkpoint_assets.cli(["--verify", str(restored_b)])
            self.assertEqual(rc_verify, 0)
            verify_out = json.loads(verify_buf.getvalue())
            self.assertEqual(verify_out["verified_files"], len(relpaths))

            # End-to-end compile_panel_spec CLI against restored_b/Characters/render_profiles.json + packet.json
            passes_dir = root / "passes"
            passes_dir.mkdir()
            import struct, zlib

            def _png() -> bytes:
                def chunk(tag: bytes, data: bytes) -> bytes:
                    crc = zlib.crc32(tag + data) & 0xFFFFFFFF
                    return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", crc)

                rows = b"".join(b"\x00" + b"\x11\x22\x33" * 16 for _ in range(16))
                ihdr = struct.pack(">IIBBBBB", 16, 16, 8, 2, 0, 0, 0)
                return (
                    b"\x89PNG\r\n\x1a\n"
                    + chunk(b"IHDR", ihdr)
                    + chunk(b"IDAT", zlib.compress(rows))
                    + chunk(b"IEND", b"")
                )

            (passes_dir / "lit.png").write_bytes(_png())
            (passes_dir / "lineart.png").write_bytes(_png())
            (passes_dir / "mask_HeroA.png").write_bytes(_png())
            passes_manifest = passes_dir / "passes.json"
            passes_manifest.write_text(
                json.dumps(
                    {
                        "width": 16,
                        "height": 16,
                        "lit": "lit.png",
                        "lineart": "lineart.png",
                        "masks": {"HeroA": "mask_HeroA.png"},
                        "actors": {
                            "HeroA": {
                                "camera_azimuth_deg": 0.0,
                                "head_azimuth_deg": 15.0,
                                "head_view": "toward camera",
                            }
                        },
                    }
                ),
                encoding="utf-8",
            )
            packet_path = root / "packet.json"
            packet_path.write_text(
                json.dumps(
                    {
                        "panel": "S07-001",
                        "scene_setting": "stone bridge at dawn",
                        "actors_meta": {
                            "HeroA": {"hood_state": "none", "expression": "steady gaze"}
                        },
                        "selected_traits": {
                            "HeroA": {"scar": {"value": "brow scar", "guide": "Keep crisp"}}
                        },
                    }
                ),
                encoding="utf-8",
            )
            shot_path = root / "shot.json"
            # Omit style_lora in shot.json so style_lora is also resolved portably from restored_b/Characters/render_profiles.json
            shot_path.write_text(json.dumps({"actors": [{"name": "HeroA"}]}), encoding="utf-8")
            out_spec_path = root / "panel_ink.json"
            out_inv_path = root / "invariants.json"
            with redirect_stdout(io.StringIO()):
                rc_compile = compile_panel_spec.cli(
                    [
                        "--shot",
                        str(shot_path),
                        "--profiles",
                        str(restored_b / "Characters" / "render_profiles.json"),
                        "--passes-manifest",
                        str(passes_manifest),
                        "--packet",
                        str(packet_path),
                        "--out-spec",
                        str(out_spec_path),
                        "--out-invariants",
                        str(out_inv_path),
                    ]
                )
            self.assertEqual(rc_compile, 0)
            compiled_spec = json.loads(out_spec_path.read_text(encoding="utf-8"))
            restored_root = restored_b.resolve()
            resolved_style_path = Path(compiled_spec["style_lora"]["path"]).resolve()
            resolved_char_path = Path(compiled_spec["actors"][0]["character_lora"]["path"]).resolve()
            self.assertEqual(compiled_spec["actors"][0]["style_lora_path"], str(resolved_style_path))
            self.assertTrue(resolved_style_path.is_file())
            self.assertTrue(resolved_char_path.is_file())
            self.assertTrue(resolved_style_path.is_relative_to(restored_root))
            self.assertTrue(resolved_char_path.is_relative_to(restored_root))

            # Tamper 1 byte -> verify FAILS
            tampered_lora = restored_b / "Models" / "LoRAs" / "HeroA_v1" / "hero_a.safetensors"
            orig_bytes = tampered_lora.read_bytes()
            tampered_lora.write_bytes(b"X" + orig_bytes[1:])
            with self.assertRaisesRegex(ValueError, "SHA-256 mismatch"):
                checkpoint_assets.verify_bundle(restored_b)
            # Restore bytes
            tampered_lora.write_bytes(orig_bytes)
            checkpoint_assets.verify_bundle(restored_b)

            # Inject /Users/... absolute path into render_profiles.json (even updating manifest hash) -> verify FAILS
            prof_file = restored_b / "Characters" / "render_profiles.json"
            prof_data = json.loads(prof_file.read_text(encoding="utf-8"))
            prof_data["HeroA"]["lora_path"] = "/Users/attacker/evil.safetensors"
            prof_file.write_text(json.dumps(prof_data, indent=2) + "\n", encoding="utf-8")
            cm_file = restored_b / "checkpoint_manifest.json"
            cm_data = json.loads(cm_file.read_text(encoding="utf-8"))
            for item in cm_data["files"]:
                if item["relpath"] == "Characters/render_profiles.json":
                    item["bytes"] = prof_file.stat().st_size
                    item["sha256"] = hashlib.sha256(prof_file.read_bytes()).hexdigest()
            cm_file.write_text(json.dumps(cm_data, indent=2) + "\n", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "forbidden absolute/home path"):
                checkpoint_assets.verify_bundle(restored_b)

            # Inject scratch segment -> verify FAILS
            prof_data["HeroA"]["lora_path"] = "../scratch/hero_a.safetensors"
            prof_file.write_text(json.dumps(prof_data, indent=2) + "\n", encoding="utf-8")
            for item in cm_data["files"]:
                if item["relpath"] == "Characters/render_profiles.json":
                    item["bytes"] = prof_file.stat().st_size
                    item["sha256"] = hashlib.sha256(prof_file.read_bytes()).hexdigest()
            cm_file.write_text(json.dumps(cm_data, indent=2) + "\n", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "scratch"):
                checkpoint_assets.verify_bundle(restored_b)

    def test_path_traversal_and_symlink_escape_rejected(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = root / "src"
            src.mkdir()
            lora = src / "hero.safetensors"
            lora.write_bytes(b"weights")
            outside = root / "outside.safetensors"
            outside.write_bytes(b"outside")

            # Unsafe hero / lora names rejected during packaging
            bad_spec = {
                "profiles": {"HeroA": {"lora_path": str(lora)}},
                "loras": {"../Escape": {"path": str(lora)}},
            }
            with self.assertRaisesRegex(ValueError, "safe single path segment"):
                checkpoint_assets.package_assets(bad_spec, root / "out_bad")

            # Valid bundle, then inject symlink inside bundle escaping root -> verify FAILS
            good_spec = {
                "profiles": {"HeroA": {"lora_path": str(lora)}},
                "loras": {"HeroA": {"path": str(lora)}},
            }
            bundle = root / "good_bundle"
            checkpoint_assets.package_assets(good_spec, bundle)
            packaged_lora = bundle / "Models" / "LoRAs" / "HeroA" / "hero.safetensors"
            packaged_lora.unlink()
            packaged_lora.symlink_to(outside)
            with self.assertRaisesRegex(ValueError, "Symlink not allowed"):
                checkpoint_assets.verify_bundle(bundle)

    def test_model_revisions_and_environment_files_packaged_and_verified(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            lora = root / "hero.safetensors"
            lora.write_bytes(b"fake-lora")
            lock_file = root / "requirements.lock"
            lock_file.write_text("mflux==0.9.0\n", encoding="utf-8")
            spec = {
                "source_git_sha": "abcdef0123456789",
                "base_model": "z-image-turbo-q8",
                "model_revisions": {
                    "z_image": {
                        "base_model_id": "Tongyi-MAI/Z-Image-Turbo",
                        "revision": "rev123",
                        "quant": "q8",
                        "sha256": "a" * 64,
                    }
                },
                "environment": {
                    "blender_version": "5.1.0",
                    "mflux_version": "0.9.0",
                    "python_version": "3.12",
                    "files": [str(lock_file)],
                },
                "profiles": {"HeroA": {"lora_path": str(lora)}},
                "loras": {"HeroA": {"path": str(lora)}},
            }
            bundle = root / "bundle"
            manifest = checkpoint_assets.package_assets(spec, bundle)
            self.assertEqual(manifest["model_revisions"]["z_image"]["quant"], "q8")
            self.assertEqual(manifest["environment"]["files"], ["Environment/requirements.lock"])
            self.assertTrue((bundle / "Environment/requirements.lock").is_file())
            verified = checkpoint_assets.verify_bundle(bundle)
            self.assertEqual(verified["model_revisions"]["z_image"]["revision"], "rev123")
            self.assertEqual(verified["environment"]["blender_version"], "5.1.0")
            # Tampering with packaged environment lockfile fails --verify
            (bundle / "Environment/requirements.lock").write_text("tampered\n", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "Byte size mismatch|SHA-256 mismatch"):
                checkpoint_assets.verify_bundle(bundle)


if __name__ == "__main__":
    unittest.main()
