from __future__ import annotations

from contextlib import redirect_stdout
import hashlib
import importlib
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

import ink_panel

try:
    from PIL import Image
    import numpy as np

    HAS_PIL_NUMPY = True
except ModuleNotFoundError:
    HAS_PIL_NUMPY = False

REPO_ROOT = Path(__file__).resolve().parents[1]
REAL_MFLUX_MANIFEST = REPO_ROOT / "runtime/mflux.json"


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


def _make_fake_mflux_python(script_path: Path) -> Path:
    script = (
        f"#!{sys.executable}\n"
        "import json, sys\n"
        "from pathlib import Path\n"
        "args = sys.argv[1:]\n"
        "job_idx = args.index('--worker-job') + 1\n"
        "out_idx = args.index('--worker-out') + 1\n"
        "job = json.loads(Path(args[job_idx]).read_text(encoding='utf-8'))\n"
        "assert job['bake_lora'] is False, 'bake_lora must be False'\n"
        "assert job['model']['bake_lora'] is False, 'model.bake_lora must be False'\n"
        "out_dir = Path(job['out_dir'])\n"
        "out_dir.mkdir(parents=True, exist_ok=True)\n"
        "png_bytes = Path(job['lit']).read_bytes()\n"
        "cel_path = out_dir / 'cel_guide.png'\n"
        "cel_path.write_bytes(png_bytes)\n"
        "w = int(job['width'])\n"
        "h = int(job['height'])\n"
        "actors = job.get('actors', [])\n"
        "head_boxes = {}\n"
        "actor_outputs = {}\n"
        "for idx, actor in enumerate(actors):\n"
        "    name = actor['name']\n"
        "    x0 = idx * (w // 2)\n"
        "    head_boxes[name] = [x0, 0, min(w, x0 + 64), min(h, 64)]\n"
        "    if not job.get('prepare_only', False):\n"
        "        in_p = out_dir / f'actor_{name}_in.png'\n"
        "        head_p = out_dir / f'actor_{name}_head.png'\n"
        "        in_p.write_bytes(png_bytes)\n"
        "        head_p.write_bytes(png_bytes)\n"
        "        actor_outputs[name] = {'input_crop': str(in_p), 'head': str(head_p)}\n"
        "result = {\n"
        "    'schema_version': 1,\n"
        "    'prepare_only': bool(job.get('prepare_only', False)),\n"
        "    'bake_lora': False,\n"
        "    'cel_guide': str(cel_path),\n"
        "    'head_boxes': head_boxes,\n"
        "    'timings': {'cel_guide_seconds': 0.01, 'total_seconds': 0.02},\n"
        "}\n"
        "if not job.get('prepare_only', False):\n"
        "    pass1_p = out_dir / 'pass1.png'\n"
        "    comp_p = out_dir / 'final_composite.png'\n"
        "    pass1_p.write_bytes(png_bytes)\n"
        "    comp_p.write_bytes(png_bytes)\n"
        "    result['pass1'] = str(pass1_p)\n"
        "    result['actors'] = actor_outputs\n"
        "    result['final_composite'] = str(comp_p)\n"
        "    result['timings'].update({'pass1_seconds': 0.1, 'actors': {a['name']: 0.05 for a in actors}, 'composite_seconds': 0.01})\n"
        "Path(args[out_idx]).write_text(json.dumps(result, indent=2) + '\\n', encoding='utf-8')\n"
    )
    script_path.write_text(script, encoding="utf-8")
    script_path.chmod(0o755)
    return script_path


class InkPanelTests(unittest.TestCase):
    def test_importable_without_pil_numpy_or_mflux(self):
        with patch.dict(
            sys.modules,
            {"PIL": None, "PIL.Image": None, "numpy": None, "mflux": None},
        ):
            reloaded = importlib.reload(ink_panel)
            self.assertEqual(
                reloaded.validate_positive_prompt("warm amber candlelight"),
                "warm amber candlelight",
            )

    def test_positive_only_prompt_guard_rejects_negative_traps(self):
        good = (
            "tmr_ink_style, close-up graphic novel portrait, bare long pointed elf ear, "
            "clean-shaven jaw, warm amber candlelight"
        )
        self.assertEqual(ink_panel.validate_positive_prompt(good), good)

        bad_cases = (
            ("bare ear with NO earrings", "NO earrings"),
            ("bare ear with no-earrings", "no-earrings"),
            ("not smiling in this shot", "not smiling"),
            ("portrait without hat", "without hat"),
            ("never smile in this frame", "never smile"),
            ("avoid soft shading", "avoid soft"),
            ("do not draw jewelry", "do not"),
            ("don't add beard", "don't"),
            ("cannot wear gold", "cannot"),
            ("can't show rings", "can't"),
            ("won't look away", "won't"),
            ("doesn't blink", "doesn't"),
            ("isn't smiling", "isn't"),
            ("aren't blurry", "aren't"),
        )
        for prompt, phrase in bad_cases:
            with self.assertRaisesRegex(ValueError, phrase):
                ink_panel.validate_positive_prompt(prompt)

        allowed = ink_panel.validate_positive_prompt(
            "bare ear with NO earrings",
            allow_negative_phrases=True,
        )
        self.assertIn("NO earrings", allowed)

    def test_spec_validation_manifest_and_explicit_modes(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            passes_dir = root / "passes"
            passes_dir.mkdir()
            png = _make_png(256, 192)
            (passes_dir / "lit.png").write_bytes(png)
            (passes_dir / "lineart.png").write_bytes(png)
            (passes_dir / "mask_Wulfric.png").write_bytes(png)
            (passes_dir / "mask_Ru.png").write_bytes(png)
            passes_json = passes_dir / "passes.json"
            passes_json.write_text(
                json.dumps(
                    {
                        "width": 256,
                        "height": 192,
                        "lit": "lit.png",
                        "lineart": "lineart.png",
                        "masks": {"Wulfric": "mask_Wulfric.png", "Ru": "mask_Ru.png"},
                    }
                ),
                encoding="utf-8",
            )
            style_lora = root / "style.safetensors"
            style_lora.write_bytes(b"style-weights")
            char_lora = root / "ru.safetensors"
            char_lora.write_bytes(b"ru-weights")

            spec_data = {
                "schema_version": 1,
                "passes_manifest": "passes/passes.json",
                "style_lora": {"path": "style.safetensors", "scale": 1.25},
                "cel_guide": {
                    "warm_light": {
                        "center": [0.46, 0.78],
                        "radius": [0.25, 0.32],
                        "rgb": [65.0, 38.0, 10.0],
                    }
                },
                "pass1": {"prompt": "tmr_ink_style, gothic graphic novel panel"},
                "actors": [
                    {
                        "name": "Wulfric",
                        "prompt": "dark elf man, bare pointed ear",
                    },
                    {
                        "name": "Ru",
                        "prompt": "tiefling woman, curved horns",
                        "character_lora": {"path": "ru.safetensors", "scale": 0.85},
                        "style_scale": 0.9,
                        "guide_blend": 0.25,
                    },
                ],
            }
            spec = ink_panel.validate_panel_spec(spec_data, base_dir=root)
            self.assertEqual(spec.width, 256)
            self.assertEqual(spec.height, 192)
            self.assertEqual(spec.cel_guide.median_size, 5)
            self.assertEqual(spec.cel_guide.posterize_bits, 4)
            self.assertIsNotNone(spec.cel_guide.warm_light)
            self.assertEqual(spec.actors[1].character_lora.path, char_lora.resolve())
            self.assertEqual(spec.actors[1].guide_blend, 0.25)

            # Explicit mode with style_lora=null
            explicit_spec = ink_panel.validate_panel_spec(
                {
                    "schema_version": 1,
                    "lit": "passes/lit.png",
                    "lineart": "passes/lineart.png",
                    "masks": {"Wulfric": "passes/mask_Wulfric.png"},
                    "style_lora": None,
                    "pass1": {"prompt": "clean inked comic panel"},
                    "actors": [{"name": "Wulfric", "prompt": "dark elf portrait"}],
                },
                base_dir=root,
            )
            self.assertIsNone(explicit_spec.style_lora)
            self.assertEqual(explicit_spec.width, 256)
            self.assertEqual(explicit_spec.height, 192)

            # Mixing passes_manifest + explicit lit fails
            bad_mix = dict(spec_data, lit="passes/lit.png")
            with self.assertRaisesRegex(ValueError, "not both"):
                ink_panel.validate_panel_spec(bad_mix, base_dir=root)

            # Bad actor name not in masks
            bad_actor = json.loads(json.dumps(spec_data))
            bad_actor["actors"][0]["name"] = "Ghost"
            with self.assertRaisesRegex(ValueError, "not found in passes.masks"):
                ink_panel.validate_panel_spec(bad_actor, base_dir=root)

            # Even dilate_px rejected
            bad_dilate = json.loads(json.dumps(spec_data))
            bad_dilate["actors"][0]["dilate_px"] = 16
            with self.assertRaisesRegex(ValueError, "odd integer"):
                ink_panel.validate_panel_spec(bad_dilate, base_dir=root)

            # Non-multiple-of-16 size rejected
            bad_size = json.loads(json.dumps(spec_data))
            bad_size["actors"][0]["size"] = 500
            with self.assertRaisesRegex(ValueError, "multiple of 16"):
                ink_panel.validate_panel_spec(bad_size, base_dir=root)

            # Non-multiple-of-16 panel dimensions rejected
            bad_dim_spec = {
                "schema_version": 1,
                "lit": "passes/lit.png",
                "lineart": "passes/lineart.png",
                "masks": {"Wulfric": "passes/mask_Wulfric.png"},
                "width": 250,
                "height": 192,
                "pass1": {"prompt": "clean inked comic panel"},
                "actors": [{"name": "Wulfric", "prompt": "dark elf portrait"}],
            }
            with self.assertRaisesRegex(ValueError, "multiple of 16"):
                ink_panel.validate_panel_spec(bad_dim_spec, base_dir=root)

            # passes_manifest path traversal rejected
            outside_png = root / "outside.png"
            outside_png.write_bytes(png)
            bad_manifest = passes_dir / "bad_passes.json"
            bad_manifest.write_text(
                json.dumps(
                    {
                        "width": 256,
                        "height": 192,
                        "lit": "../outside.png",
                        "lineart": "lineart.png",
                        "masks": {"Wulfric": "mask_Wulfric.png"},
                    }
                ),
                encoding="utf-8",
            )
            bad_manifest_spec = dict(spec_data, passes_manifest="passes/bad_passes.json")
            with self.assertRaisesRegex(ValueError, "escapes"):
                ink_panel.validate_panel_spec(bad_manifest_spec, base_dir=root)

            # Negative phrasing trap rejected
            bad_prompt = json.loads(json.dumps(spec_data))
            bad_prompt["actors"][0]["prompt"] = "dark elf man, bare ear with no earrings"
            with self.assertRaisesRegex(ValueError, "no earrings"):
                ink_panel.validate_panel_spec(bad_prompt, base_dir=root)

            # auto box_margin_px clamps cleanly from pad_px - dilate_px // 2
            self.assertEqual(ink_panel.resolve_box_margin_px(36, 17, None), 20)
            self.assertEqual(ink_panel.resolve_box_margin_px(16, 17, None), 8)
            self.assertEqual(ink_panel.resolve_box_margin_px(4, 17, None), 0)
            self.assertEqual(ink_panel.resolve_box_margin_px(16, 17, 12), 12)

    def test_overlap_detection_and_allow_overlap(self):
        ink_panel.assert_non_overlapping_boxes(
            {"A": (0, 0, 100, 100), "B": (100, 0, 200, 100)}
        )
        with self.assertRaisesRegex(ValueError, "overlap between 'A'.*and 'B'"):
            ink_panel.assert_non_overlapping_boxes(
                {"A": (0, 0, 120, 100), "B": (100, 0, 220, 100)}
            )
        ink_panel.assert_non_overlapping_boxes(
            {"A": (0, 0, 120, 100), "B": (100, 0, 220, 100)},
            allow_overlap={"A": False, "B": True},
        )

    def test_bake_lora_false_enforced_against_manifest_and_worker(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            bad_manifest = root / "mflux.json"
            data = json.loads(REAL_MFLUX_MANIFEST.read_text(encoding="utf-8"))
            data["default_model"]["bake_lora"] = True
            bad_manifest.write_text(json.dumps(data), encoding="utf-8")

            with self.assertRaisesRegex(ValueError, "bake_lora"):
                ink_panel.verify_mflux_manifest_no_bake(bad_manifest)

            bad_job = root / "job.json"
            bad_job.write_text(
                json.dumps(
                    {
                        "schema_version": 1,
                        "bake_lora": True,
                        "model": {"bake_lora": False},
                        "out_dir": str(root / "out"),
                        "width": 64,
                        "height": 64,
                        "lit": str(root / "lit.png"),
                        "lineart": str(root / "line.png"),
                        "masks": {},
                    }
                ),
                encoding="utf-8",
            )
            with self.assertRaisesRegex(ValueError, "bake_lora"):
                ink_panel.run_mlx_worker(bad_job, root / "res.json")

            # Unsafe direct worker actor name rejected
            unsafe_job = root / "unsafe_job.json"
            unsafe_job.write_text(
                json.dumps(
                    {
                        "schema_version": 1,
                        "bake_lora": False,
                        "model": {"bake_lora": False},
                        "out_dir": str(root / "out"),
                        "width": 64,
                        "height": 64,
                        "lit": str(root / "lit.png"),
                        "lineart": str(root / "line.png"),
                        "masks": {"../evil": str(root / "line.png")},
                        "actors": [{"name": "../evil"}],
                    }
                ),
                encoding="utf-8",
            )
            with self.assertRaisesRegex(ValueError, "safe single path segment"):
                ink_panel.run_mlx_worker(unsafe_job, root / "unsafe_res.json")

    def test_sanitized_child_env_strips_tokens_and_credentials(self):
        cleaned = ink_panel._sanitized_child_env(
            {
                "PATH": "/usr/bin",
                "HF_HOME": "/tmp/hf",
                "HF_TOKEN": "secret1",
                "HUGGING_FACE_HUB_TOKEN": "secret2",
                "COMIC_ASSET_KEY": "secret3",
                "AWS_SECRET_ACCESS_KEY": "secret4",
            }
        )
        self.assertEqual(cleaned, {"PATH": "/usr/bin", "HF_HOME": "/tmp/hf"})

    def test_cli_prepare_only_and_mocked_full_run_write_plan_and_receipt(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            passes_dir = root / "passes"
            passes_dir.mkdir()
            lit_bytes = _make_png(128, 128, (80, 90, 100))
            line_bytes = _make_png(128, 128, (255, 255, 255))
            mask_w = _make_png(128, 128, (255, 255, 255))
            mask_r = _make_png(128, 128, (255, 255, 255))
            (passes_dir / "lit.png").write_bytes(lit_bytes)
            (passes_dir / "lineart.png").write_bytes(line_bytes)
            (passes_dir / "mask_Wulfric.png").write_bytes(mask_w)
            (passes_dir / "mask_Ru.png").write_bytes(mask_r)
            (passes_dir / "passes.json").write_text(
                json.dumps(
                    {
                        "width": 128,
                        "height": 128,
                        "lit": "lit.png",
                        "lineart": "lineart.png",
                        "masks": {"Wulfric": "mask_Wulfric.png", "Ru": "mask_Ru.png"},
                    }
                ),
                encoding="utf-8",
            )
            style_lora = root / "tmr_style.safetensors"
            style_lora.write_bytes(b"style-lora-data")
            char_lora = root / "ru_char.safetensors"
            char_lora.write_bytes(b"ru-lora-data")

            spec_path = root / "panel_ink.json"
            spec_path.write_text(
                json.dumps(
                    {
                        "schema_version": 1,
                        "passes_manifest": "passes/passes.json",
                        "style_lora": {"path": "tmr_style.safetensors", "scale": 1.25},
                        "pass1": {"prompt": "tmr_ink_style, gothic comic panel"},
                        "actors": [
                            {"name": "Wulfric", "prompt": "dark elf portrait"},
                            {
                                "name": "Ru",
                                "prompt": "tiefling portrait",
                                "character_lora": {"path": "ru_char.safetensors", "scale": 0.85},
                            },
                        ],
                    }
                ),
                encoding="utf-8",
            )

            fake_py = _make_fake_mflux_python(root / "fake_mflux_python")

            # --dry-run
            dry_buf = io.StringIO()
            with redirect_stdout(dry_buf):
                rc = ink_panel.cli(["--spec", str(spec_path), "--dry-run"])
            self.assertEqual(rc, 0)
            dry_payload = json.loads(dry_buf.getvalue())
            self.assertTrue(dry_payload["dry_run"])
            self.assertFalse(dry_payload["bake_lora"])

            # --prepare-only
            prep_out = root / "prep_out"
            prep_buf = io.StringIO()
            with redirect_stdout(prep_buf):
                rc = ink_panel.cli(
                    [
                        "--spec",
                        str(spec_path),
                        "--out",
                        str(prep_out),
                        "--prepare-only",
                        "--mflux-python",
                        str(fake_py),
                    ]
                )
            self.assertEqual(rc, 0)
            plan_file = prep_out / "plan.json"
            self.assertTrue(plan_file.is_file())
            self.assertTrue((prep_out / "cel_guide.png").is_file())
            self.assertFalse((prep_out / "ink_receipt.json").exists())
            plan = json.loads(plan_file.read_text(encoding="utf-8"))
            self.assertFalse(plan["bake_lora"])
            self.assertIn("Wulfric", plan["head_boxes"])
            self.assertIn("Ru", plan["head_boxes"])

            # Full mocked run writing ink_receipt.json
            full_out = root / "full_out"
            full_buf = io.StringIO()
            with redirect_stdout(full_buf):
                rc = ink_panel.cli(
                    [
                        "--spec",
                        str(spec_path),
                        "--out",
                        str(full_out),
                        "--mflux-python",
                        str(fake_py),
                    ]
                )
            self.assertEqual(rc, 0)
            receipt_file = full_out / "ink_receipt.json"
            self.assertTrue(receipt_file.is_file())
            receipt = json.loads(receipt_file.read_text(encoding="utf-8"))
            self.assertFalse(receipt["bake_lora"])
            self.assertFalse(receipt["model"]["bake_lora"])
            self.assertEqual(
                receipt["inputs"]["lit"]["sha256"],
                hashlib.sha256(lit_bytes).hexdigest(),
            )
            self.assertEqual(
                receipt["loras"]["style_lora"]["sha256"],
                hashlib.sha256(b"style-lora-data").hexdigest(),
            )
            self.assertEqual(
                receipt["loras"]["character_loras"]["Ru"]["sha256"],
                hashlib.sha256(b"ru-lora-data").hexdigest(),
            )
            self.assertEqual(
                receipt["outputs"]["final_composite"]["sha256"],
                hashlib.sha256((full_out / "final_composite.png").read_bytes()).hexdigest(),
            )
            # Per-run .ink_ipc_* temp directory cleaned up (no stale .worker_result.json left behind)
            leftovers = [p.name for p in full_out.iterdir() if p.name.startswith(".ink_ipc") or "worker" in p.name]
            self.assertEqual(leftovers, [])

            # Worker returning output path outside out_dir must fail containment check
            escape_py = root / "escape_mflux_python"
            escape_py.write_text(
                f"#!{sys.executable}\n"
                "import json, sys\n"
                "from pathlib import Path\n"
                "args = sys.argv[1:]\n"
                "job = json.loads(Path(args[args.index('--worker-job') + 1]).read_text(encoding='utf-8'))\n"
                "out_dir = Path(job['out_dir'])\n"
                "cel = out_dir / 'cel_guide.png'\n"
                "cel.write_bytes(Path(job['lit']).read_bytes())\n"
                "outside = out_dir.parent / 'escaped.png'\n"
                "outside.write_bytes(Path(job['lit']).read_bytes())\n"
                "res = {'schema_version': 1, 'prepare_only': False, 'bake_lora': False, "
                "'cel_guide': str(cel), 'pass1': str(cel), 'final_composite': str(outside), "
                "'actors': {}, 'head_boxes': {}}\n"
                "Path(args[args.index('--worker-out') + 1]).write_text(json.dumps(res), encoding='utf-8')\n",
                encoding="utf-8",
            )
            escape_py.chmod(0o755)
            with self.assertRaisesRegex(ValueError, "escapes"):
                ink_panel.cli(
                    [
                        "--spec",
                        str(spec_path),
                        "--out",
                        str(root / "escape_out"),
                        "--mflux-python",
                        str(escape_py),
                    ]
                )

    @unittest.skipUnless(HAS_PIL_NUMPY, "PIL and numpy required for image math tests")
    def test_compute_head_box_ignores_low_antialias_noise_below_threshold(self):
        # 512x256 mask: real actor head on left [40..120, 40..200], plus stray AA noise (v=40, v=128) far right!
        mask_arr = np.zeros((256, 512), dtype=np.uint8)
        mask_arr[40:200, 40:120] = 255
        mask_arr[10:20, 470:500] = 40
        mask_arr[220:240, 420:490] = 128  # boundary <= threshold (v > 128 excludes 128!)
        mask_img = Image.fromarray(mask_arr, mode="L")

        box = ink_panel.compute_head_box(mask_img, 512, 256, head_fraction=0.44, pad_px=20, threshold=128)
        x0, y0, x1, y1 = box
        self.assertEqual(x1 - x0, y1 - y0)
        self.assertLess(x1, 200)  # must stay tight on left actor, never pulled right by v<=128 noise
        self.assertLessEqual(x0, 40)
        self.assertGreaterEqual(x1, 120)

    @unittest.skipUnless(HAS_PIL_NUMPY, "PIL and numpy required for image math tests")
    def test_build_cel_inked_guide_flattens_darkens_bg_warm_light_and_inks_lines(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            yy, xx = np.mgrid[0:64, 0:64]
            lit_arr = np.stack(
                [
                    np.full((64, 64), 190, dtype=np.uint8),
                    (120 + (xx % 40)).astype(np.uint8),
                    (130 + (yy % 40)).astype(np.uint8),
                ],
                axis=-1,
            )
            line_arr = np.full((64, 64), 255, dtype=np.uint8)
            line_arr[32, :] = 0  # black horizontal ink line (will dilate by 1px with filter=3)
            m1 = np.zeros((64, 64), dtype=np.uint8)
            m1[10:25, 10:25] = 255
            m2 = np.zeros((64, 64), dtype=np.uint8)
            m2[10:25, 38:52] = 255

            lit_p = root / "lit.png"
            line_p = root / "lineart.png"
            m1_p = root / "mask_A.png"
            m2_p = root / "mask_B.png"
            out_p = root / "cel_guide.png"
            Image.fromarray(lit_arr, mode="RGB").save(lit_p)
            Image.fromarray(line_arr, mode="L").save(line_p)
            Image.fromarray(m1, mode="L").save(m1_p)
            Image.fromarray(m2, mode="L").save(m2_p)

            cfg = {
                "line_thickness_filter": 3,
                "warm_light": {"center": [0.85, 0.85], "radius": [0.25, 0.25], "rgb": [90.0, 50.0, 10.0]},
            }
            ink_panel.build_cel_inked_guide(
                lit_p, line_p, {"A": m1_p, "B": m2_p}, out_p, cfg=cfg, size=(64, 64)
            )
            self.assertTrue(out_p.is_file())
            out_arr = np.asarray(Image.open(out_p).convert("RGB"))
            # Both actors in union mask stay bright vs cold upper-left background
            self.assertGreater(float(out_arr[17, 17].mean()), float(out_arr[5, 5].mean()) * 1.4)
            self.assertGreater(float(out_arr[17, 45].mean()), float(out_arr[5, 5].mean()) * 1.4)
            # Warm light raises red channel at bottom-right background relative to cold bottom-left background
            self.assertGreater(int(out_arr[54, 54, 0]), int(out_arr[54, 5, 0]) + 30)
            # Line thickness filter=3 widens 1px black line to adjacent rows (y=31,32,33)
            self.assertEqual(tuple(int(c) for c in out_arr[31, 20]), (0, 0, 0))
            self.assertEqual(tuple(int(c) for c in out_arr[32, 20]), (0, 0, 0))
            self.assertEqual(tuple(int(c) for c in out_arr[33, 20]), (0, 0, 0))

    @unittest.skipUnless(HAS_PIL_NUMPY, "PIL and numpy required for image math tests")
    def test_composite_head_opaque_interior_smooth_halo_and_edge_fade(self):
        base = Image.new("RGB", (240, 240), (0, 0, 255))
        box = (40, 40, 200, 200)  # 160x160 interior box
        refined = Image.new("RGB", (160, 160), (255, 0, 0))

        # Actor head silhouette strictly inside box interior (margin > 20px from all 4 box edges)
        mask_arr = np.zeros((240, 240), dtype=np.uint8)
        mask_arr[90:150, 90:150] = 255
        mask_img = Image.fromarray(mask_arr, mode="L")

        comp = ink_panel.composite_head_opaque_interior(
            base,
            refined,
            box,
            mask_img,
            dilate_px=17,
            feather_px=8,
            box_margin_px=20,
            threshold=128,
        )
        comp_arr = np.asarray(comp, dtype=np.int16)

        # Actor interior AND dilated 8px silhouette rim must be 100% opaque refined color (ZERO base bleed)
        core_region = comp_arr[82:158, 82:158]
        self.assertTrue(np.all(core_region == np.array([255, 0, 0], dtype=np.int16)))

        # Verify smooth alpha continuity across dilated_core boundary (zero 87-level cliff!)
        # With pure red (255,0,0) over pure blue (0,0,255), red channel equals alpha directly!
        red_crop = comp_arr[40:200, 40:200, 0]
        max_1px_jump = max(
            int(np.max(np.abs(np.diff(red_crop, axis=0)))),
            int(np.max(np.abs(np.diff(red_crop, axis=1)))),
        )
        self.assertLessEqual(max_1px_jump, 45)

        # Box border on background wall must stay pure base color (ZERO hard rectangle seam)
        self.assertEqual(tuple(int(c) for c in comp_arr[40, 40]), (0, 0, 255))
        self.assertEqual(tuple(int(c) for c in comp_arr[41, 120]), (0, 0, 255))
        self.assertEqual(tuple(int(c) for c in comp_arr[199, 120]), (0, 0, 255))

        # Interior bottom edge y1 fade fires when mask touches y1 (neck/collar exit),
        # while pad_px=16 with auto box_margin_px=8 keeps left/right/top dilated core 100% opaque,
        # and x0=0 canvas-flush edge is NOT faded!
        neck_mask = np.zeros((240, 240), dtype=np.uint8)
        neck_mask[56:205, 16:100] = 255  # 16px from top (56 vs y0=40) and left (16 vs x0=0), exits y1=200
        comp_neck = ink_panel.composite_head_opaque_interior(
            base,
            Image.new("RGB", (160, 160), (255, 0, 0)),
            (0, 40, 160, 200),
            Image.fromarray(neck_mask, mode="L"),
            dilate_px=17,
            feather_px=8,
            box_margin_px=ink_panel.resolve_box_margin_px(16, 17, None),  # 8
            threshold=128,
        )
        neck_arr = np.asarray(comp_neck)
        # Left/top padded dilated core (margin >= 8px from y0=40) stays 100% opaque red
        self.assertTrue(np.all(neck_arr[48:180, 8:108] == np.array([255, 0, 0], dtype=np.uint8)))
        # Canvas-flush left edge x=0 (where mask reaches x=8 -> dilated to x=0) is NOT faded
        self.assertEqual(tuple(int(c) for c in neck_arr[100, 0]), (255, 0, 0))
        # Interior bottom edge y=199 (where neck crosses y1=200) fades smoothly to base blue
        self.assertEqual(tuple(int(c) for c in neck_arr[199, 50]), (0, 0, 255))

    @unittest.skipUnless(HAS_PIL_NUMPY, "PIL and numpy required for image math tests")
    def test_worker_with_mocked_zimage_enforces_no_bake_and_stacks_loras(self):
        calls: list[dict[str, object]] = []

        class FakeGenerated:
            def __init__(self, img: Image.Image) -> None:
                self.image = img

            def save(self, path: str | Path, export_json_metadata: bool = False, overwrite: bool = False) -> None:
                self.image.save(Path(path), format="PNG")

        class FakeZImage:
            def __init__(self, **kwargs):
                calls.append({"init": kwargs})

            def generate_image(self, **kwargs):
                calls.append({"generate": kwargs})
                w = int(kwargs["width"])
                h = int(kwargs["height"])
                return FakeGenerated(Image.new("RGB", (w, h), (180, 60, 40)))

        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            passes_dir = root / "passes"
            passes_dir.mkdir()
            Image.new("RGB", (384, 192), (90, 100, 110)).save(passes_dir / "lit.png")
            Image.new("L", (384, 192), 255).save(passes_dir / "lineart.png")
            mw = np.zeros((192, 384), dtype=np.uint8)
            mw[30:170, 16:64] = 255
            mr = np.zeros((192, 384), dtype=np.uint8)
            mr[30:170, 168:216] = 255
            mc = np.zeros((192, 384), dtype=np.uint8)
            mc[30:170, 320:368] = 255
            Image.fromarray(mw, mode="L").save(passes_dir / "mask_Wulfric.png")
            Image.fromarray(mr, mode="L").save(passes_dir / "mask_Ru.png")
            Image.fromarray(mc, mode="L").save(passes_dir / "mask_Corin.png")

            style_lora = root / "style.safetensors"
            style_lora.write_bytes(b"style")
            ru_lora = root / "ru.safetensors"
            ru_lora.write_bytes(b"ru")

            spec = ink_panel.validate_panel_spec(
                {
                    "schema_version": 1,
                    "lit": "passes/lit.png",
                    "lineart": "passes/lineart.png",
                    "masks": {
                        "Wulfric": "passes/mask_Wulfric.png",
                        "Ru": "passes/mask_Ru.png",
                        "Corin": "passes/mask_Corin.png",
                    },
                    "style_lora": {"path": "style.safetensors", "scale": 1.25},
                    "pass1": {"prompt": "tmr_ink_style, gothic panel", "image_strength": 0.16},
                    "actors": [
                        {
                            "name": "Wulfric",
                            "prompt": "dark elf man",
                            "style_scale": 1.0,
                            "pad_px": 16,
                            "size": 128,
                        },
                        {
                            "name": "Ru",
                            "prompt": "tiefling woman",
                            "character_lora": {"path": "ru.safetensors", "scale": 0.85},
                            "style_scale": 0.9,
                            "guide_blend": 0.3,
                            "pad_px": 16,
                            "size": 128,
                        },
                        {
                            "name": "Corin",
                            "prompt": "human guard",
                            "style_scale": 1.0,
                            "pad_px": 16,
                            "size": 128,
                        },
                    ],
                },
                base_dir=root,
            )
            manifest = ink_panel.verify_mflux_manifest_no_bake(REAL_MFLUX_MANIFEST)
            out_dir = root / "out"
            out_dir.mkdir()
            job_path = out_dir / "job.json"
            res_path = out_dir / "res.json"
            job_path.write_text(
                json.dumps(
                    ink_panel._spec_to_job_payload(
                        spec, manifest=manifest, out_dir=out_dir, prepare_only=False
                    )
                ),
                encoding="utf-8",
            )

            import types

            fake_z_mod = types.ModuleType("mflux.models.z_image.variants.z_image")
            fake_z_mod.ZImage = FakeZImage
            fake_mc_mod = types.ModuleType("mflux.models.common.config.model_config")

            class FakeModelConfig:
                @staticmethod
                def z_image_turbo():
                    return "turbo"

            fake_mc_mod.ModelConfig = FakeModelConfig

            with patch.dict(
                sys.modules,
                {
                    "mflux": types.ModuleType("mflux"),
                    "mflux.models": types.ModuleType("mflux.models"),
                    "mflux.models.common": types.ModuleType("mflux.models.common"),
                    "mflux.models.common.config": types.ModuleType("mflux.models.common.config"),
                    "mflux.models.common.config.model_config": fake_mc_mod,
                    "mflux.models.z_image": types.ModuleType("mflux.models.z_image"),
                    "mflux.models.z_image.variants": types.ModuleType("mflux.models.z_image.variants"),
                    "mflux.models.z_image.variants.z_image": fake_z_mod,
                },
            ):
                res = ink_panel.run_mlx_worker(job_path, res_path)

            self.assertFalse(res["bake_lora"])
            self.assertTrue((out_dir / "final_composite.png").is_file())
            # Pass 1 (1.25) + [Wulfric, Corin] grouped (1.0) + Ru (0.9, 0.85) = 3 inits, not 4!
            inits = [c["init"] for c in calls if "init" in c]
            self.assertEqual(len(inits), 3)
            for init_kwargs in inits:
                self.assertIs(init_kwargs["bake_lora"], False)
            self.assertEqual(inits[0]["lora_scales"], [1.25])
            self.assertEqual(inits[1]["lora_scales"], [1.0])
            self.assertEqual(inits[2]["lora_paths"], [str(style_lora.resolve()), str(ru_lora.resolve())])
            self.assertEqual(inits[2]["lora_scales"], [0.9, 0.85])

            # Verify guide_blend actually mixed cel_guide into Ru's actor_Ru_in.png crop
            ru_box = tuple(res["head_boxes"]["Ru"])
            p1_crop = np.asarray(
                Image.open(out_dir / "pass1.png").convert("RGB").crop(ru_box).resize((128, 128), Image.Resampling.LANCZOS),
                dtype=np.float32,
            )
            cel_crop = np.asarray(
                Image.open(out_dir / "cel_guide.png").convert("RGB").crop(ru_box).resize((128, 128), Image.Resampling.LANCZOS),
                dtype=np.float32,
            )
            ru_in = np.asarray(Image.open(out_dir / "actor_Ru_in.png").convert("RGB"), dtype=np.float32)
            expected_blend = np.rint(0.7 * p1_crop + 0.3 * cel_crop)
            self.assertLessEqual(float(np.max(np.abs(ru_in - expected_blend))), 1.0)

    @unittest.skipUnless(HAS_PIL_NUMPY, "PIL and numpy required for image math tests")
    def test_real_cli_prepare_only_and_overlap_failure(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            passes_dir = root / "passes"
            passes_dir.mkdir()
            Image.new("RGB", (256, 192), (100, 110, 120)).save(passes_dir / "lit.png")
            Image.new("L", (256, 192), 255).save(passes_dir / "lineart.png")

            mw = np.zeros((192, 256), dtype=np.uint8)
            mw[30:170, 20:80] = 255
            mr = np.zeros((192, 256), dtype=np.uint8)
            mr[30:170, 176:236] = 255
            Image.fromarray(mw, mode="L").save(passes_dir / "mask_Wulfric.png")
            Image.fromarray(mr, mode="L").save(passes_dir / "mask_Ru.png")

            spec_path = root / "panel_ink.json"
            spec_path.write_text(
                json.dumps(
                    {
                        "schema_version": 1,
                        "lit": "passes/lit.png",
                        "lineart": "passes/lineart.png",
                        "masks": {
                            "Wulfric": "passes/mask_Wulfric.png",
                            "Ru": "passes/mask_Ru.png",
                        },
                        "style_lora": None,
                        "pass1": {"prompt": "gothic ink panel"},
                        "actors": [
                            {"name": "Wulfric", "prompt": "dark elf man", "pad_px": 16},
                            {"name": "Ru", "prompt": "tiefling woman", "pad_px": 16},
                        ],
                    }
                ),
                encoding="utf-8",
            )
            out_dir = root / "prep"
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = ink_panel.cli(
                    [
                        "--spec",
                        str(spec_path),
                        "--out",
                        str(out_dir),
                        "--prepare-only",
                        "--mflux-python",
                        sys.executable,
                    ]
                )
            self.assertEqual(rc, 0)
            plan = json.loads((out_dir / "plan.json").read_text(encoding="utf-8"))
            self.assertTrue((out_dir / "cel_guide.png").is_file())
            self.assertLessEqual(plan["head_boxes"]["Wulfric"][2], plan["head_boxes"]["Ru"][0])

            # Overlapping masks must fail in real worker --prepare-only with stderr mentioning overlap
            mr_overlap = np.zeros((192, 256), dtype=np.uint8)
            mr_overlap[30:170, 50:110] = 255
            Image.fromarray(mr_overlap, mode="L").save(passes_dir / "mask_Ru.png")
            with self.assertRaises(subprocess.CalledProcessError) as err_ctx:
                ink_panel.cli(
                    [
                        "--spec",
                        str(spec_path),
                        "--out",
                        str(root / "prep_fail"),
                        "--prepare-only",
                        "--mflux-python",
                        sys.executable,
                    ]
                )
            self.assertIn("overlap", (err_ctx.exception.stderr or "").lower())

    def test_square_head_box_from_bbox_and_validation(self):
        # Centered bbox -> square padded by pad_px
        self.assertEqual(
            ink_panel.square_head_box_from_bbox([100, 80, 160, 160], 512, 512, pad_px=20),
            (70, 60, 190, 180),
        )
        # Edge clamping near top-left preserves square dimensions
        box_tl = ink_panel.square_head_box_from_bbox([2, 3, 42, 53], 512, 512, pad_px=20)
        self.assertEqual(box_tl, (0, 0, 90, 90))
        # Edge clamping near bottom-right preserves square dimensions
        box_br = ink_panel.square_head_box_from_bbox([470, 460, 510, 505], 512, 512, pad_px=20)
        self.assertEqual(box_br, (427, 427, 512, 512))
        # Oversized bbox clamps square side to min(full_w, full_h)
        self.assertEqual(
            ink_panel.square_head_box_from_bbox([10, 10, 200, 180], 256, 192, pad_px=50),
            (9, 0, 201, 192),
        )

        for bad_box in (
            [10, 20, 30],
            [10, 20, 10, 50],
            [10, 20, 50, 20],
            [-30, 10, -5, 50],
            "10,20,30,40",
            [True, 0, 10, 10],
        ):
            with self.assertRaises(ValueError):
                ink_panel.square_head_box_from_bbox(bad_box, 256, 256)  # type: ignore[arg-type]

    def test_passes_manifest_head_bbox_parsing_and_validation(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            passes_dir = root / "passes"
            passes_dir.mkdir()
            png = _make_png(256, 192)
            (passes_dir / "lit.png").write_bytes(png)
            (passes_dir / "lineart.png").write_bytes(png)
            (passes_dir / "mask_Wulfric.png").write_bytes(png)
            (passes_dir / "mask_Ru.png").write_bytes(png)
            (passes_dir / "passes.json").write_text(
                json.dumps(
                    {
                        "width": 256,
                        "height": 192,
                        "lit": "lit.png",
                        "lineart": "lineart.png",
                        "masks": {"Wulfric": "mask_Wulfric.png", "Ru": "mask_Ru.png"},
                        "actors": {
                            "Wulfric": {"camera_azimuth_deg": 0.0, "head_bbox": [24, 16, 72, 64]},
                            "Ru": {"camera_azimuth_deg": -38.0, "head_bbox": None},
                        },
                    }
                ),
                encoding="utf-8",
            )

            spec = ink_panel.validate_panel_spec(
                {
                    "schema_version": 1,
                    "passes_manifest": "passes/passes.json",
                    "pass1": {"prompt": "tmr_e5_ink, gothic comic panel"},
                    "actors": [
                        {"name": "Wulfric", "prompt": "dark elf portrait"},
                        {"name": "Ru", "prompt": "tiefling portrait", "use_3d_head_bbox": False},
                    ],
                },
                base_dir=root,
            )
            self.assertEqual(spec.actor_head_bboxes, {"Wulfric": (24, 16, 72, 64)})
            self.assertTrue(spec.actors[0].use_3d_head_bbox)
            self.assertFalse(spec.actors[1].use_3d_head_bbox)

            # Invalid head_bbox in passes.json rejected
            for bad_bbox in ([24, 16, 300, 64], [24, 16, 24, 64], [24, 16, 72], "bad"):
                (passes_dir / "passes_bad.json").write_text(
                    json.dumps(
                        {
                            "width": 256,
                            "height": 192,
                            "lit": "lit.png",
                            "lineart": "lineart.png",
                            "masks": {"Wulfric": "mask_Wulfric.png"},
                            "actors": {"Wulfric": {"head_bbox": bad_bbox}},
                        }
                    ),
                    encoding="utf-8",
                )
                with self.assertRaises(ValueError):
                    ink_panel.validate_panel_spec(
                        {
                            "schema_version": 1,
                            "passes_manifest": "passes/passes_bad.json",
                            "pass1": {"prompt": "gothic comic panel"},
                            "actors": [{"name": "Wulfric", "prompt": "dark elf"}],
                        },
                        base_dir=root,
                    )

    @unittest.skipUnless(HAS_PIL_NUMPY, "PIL and numpy required for image math tests")
    def test_use_3d_head_bbox_dispatch_and_fallback(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            passes_dir = root / "passes"
            passes_dir.mkdir()
            Image.new("RGB", (256, 192), (100, 110, 120)).save(passes_dir / "lit.png")
            Image.new("L", (256, 192), 255).save(passes_dir / "lineart.png")

            # Mask sits on the RIGHT side (x=[160..220], y=[40..170]) while 3D head_bbox
            # explicitly targets LEFT side [24, 16, 72, 64] so dispatch difference is unambiguous.
            mw = np.zeros((192, 256), dtype=np.uint8)
            mw[40:170, 160:220] = 255
            Image.fromarray(mw, mode="L").save(passes_dir / "mask_Wulfric.png")

            (passes_dir / "passes.json").write_text(
                json.dumps(
                    {
                        "width": 256,
                        "height": 192,
                        "lit": "lit.png",
                        "lineart": "lineart.png",
                        "masks": {"Wulfric": "mask_Wulfric.png"},
                        "actors": {
                            "Wulfric": {"camera_azimuth_deg": 0.0, "head_bbox": [24, 16, 72, 64]}
                        },
                    }
                ),
                encoding="utf-8",
            )

            spec_3d = root / "spec_3d.json"
            spec_3d.write_text(
                json.dumps(
                    {
                        "schema_version": 1,
                        "passes_manifest": "passes/passes.json",
                        "style_lora": None,
                        "pass1": {"prompt": "gothic ink panel"},
                        "actors": [{"name": "Wulfric", "prompt": "dark elf man", "pad_px": 16}],
                    }
                ),
                encoding="utf-8",
            )
            out_3d = root / "out_3d"
            ink_panel.run_panel_pipeline(
                spec_path=spec_3d,
                out_dir=out_3d,
                prepare_only=True,
                mflux_python=Path(sys.executable),
            )
            plan_3d = json.loads((out_3d / "plan.json").read_text(encoding="utf-8"))
            self.assertEqual(
                tuple(plan_3d["head_boxes"]["Wulfric"]),
                ink_panel.square_head_box_from_bbox([24, 16, 72, 64], 256, 192, pad_px=16),
            )

            # use_3d_head_bbox=False forces 2D mask compute_head_box fallback
            spec_2d = root / "spec_2d.json"
            spec_2d.write_text(
                json.dumps(
                    {
                        "schema_version": 1,
                        "passes_manifest": "passes/passes.json",
                        "style_lora": None,
                        "pass1": {"prompt": "gothic ink panel"},
                        "actors": [
                            {
                                "name": "Wulfric",
                                "prompt": "dark elf man",
                                "pad_px": 16,
                                "head_fraction": 0.44,
                                "use_3d_head_bbox": False,
                            }
                        ],
                    }
                ),
                encoding="utf-8",
            )
            out_2d = root / "out_2d"
            ink_panel.run_panel_pipeline(
                spec_path=spec_2d,
                out_dir=out_2d,
                prepare_only=True,
                mflux_python=Path(sys.executable),
            )
            plan_2d = json.loads((out_2d / "plan.json").read_text(encoding="utf-8"))
            self.assertEqual(
                tuple(plan_2d["head_boxes"]["Wulfric"]),
                ink_panel.compute_head_box(
                    passes_dir / "mask_Wulfric.png", 256, 192, head_fraction=0.44, pad_px=16
                ),
            )
            self.assertNotEqual(plan_3d["head_boxes"]["Wulfric"], plan_2d["head_boxes"]["Wulfric"])


if __name__ == "__main__":
    unittest.main()
