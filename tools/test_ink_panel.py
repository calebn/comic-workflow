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
        "props = job.get('props', [])\n"
        "prop_boxes = {}\n"
        "prop_outputs = {}\n"
        "for idx, prop in enumerate(props):\n"
        "    pname = prop['name']\n"
        "    px0 = idx * 32\n"
        "    prop_boxes[pname] = [px0, 0, min(w, px0 + 48), min(h, 48)]\n"
        "    if not job.get('prepare_only', False):\n"
        "        pin_p = out_dir / f'prop_{pname}_in.png'\n"
        "        pout_p = out_dir / f'prop_{pname}_out.png'\n"
        "        pin_p.write_bytes(png_bytes)\n"
        "        pout_p.write_bytes(png_bytes)\n"
        "        prop_outputs[pname] = {'input_crop': str(pin_p), 'refined': str(pout_p)}\n"
        "result = {\n"
        "    'schema_version': 1,\n"
        "    'prepare_only': bool(job.get('prepare_only', False)),\n"
        "    'bake_lora': False,\n"
        "    'cel_guide': str(cel_path),\n"
        "    'head_boxes': head_boxes,\n"
        "    'timings': {'cel_guide_seconds': 0.01, 'total_seconds': 0.02},\n"
        "}\n"
        "if prop_boxes:\n"
        "    result['prop_boxes'] = prop_boxes\n"
        "if not job.get('prepare_only', False):\n"
        "    pass1_p = out_dir / 'pass1.png'\n"
        "    comp_p = out_dir / 'final_composite.png'\n"
        "    pass1_p.write_bytes(png_bytes)\n"
        "    comp_p.write_bytes(png_bytes)\n"
        "    result['pass1'] = str(pass1_p)\n"
        "    result['actors'] = actor_outputs\n"
        "    result['final_composite'] = str(comp_p)\n"
        "    result['timings'].update({'pass1_seconds': 0.1, 'actors': {a['name']: 0.05 for a in actors}, 'composite_seconds': 0.01})\n"
        "    if prop_outputs:\n"
        "        result['props'] = prop_outputs\n"
        "        result['timings']['props'] = {p['name']: 0.03 for p in props}\n"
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

    def test_pass3_prop_spec_validation_and_receipt_backwards_compatibility(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            passes_dir = root / "passes"
            passes_dir.mkdir()
            png = _make_png(256, 192)
            (passes_dir / "lit.png").write_bytes(png)
            (passes_dir / "lineart.png").write_bytes(png)
            (passes_dir / "mask_Krustus.png").write_bytes(png)
            (passes_dir / "mask_prop_Plume.png").write_bytes(png)
            (passes_dir / "mask_prop_Charm.png").write_bytes(png)
            (passes_dir / "passes.json").write_text(
                json.dumps(
                    {
                        "width": 256,
                        "height": 192,
                        "lit": "lit.png",
                        "lineart": "lineart.png",
                        "masks": {"Krustus": "mask_Krustus.png"},
                        "prop_masks": {
                            "Plume": "mask_prop_Plume.png",
                            "Charm": "mask_prop_Charm.png",
                        },
                        "prop_bboxes": {
                            "Plume": [20, 12, 68, 72],
                            "Charm": None,
                        },
                    }
                ),
                encoding="utf-8",
            )
            style_lora = root / "style.safetensors"
            style_lora.write_bytes(b"style-weights")
            krustus_lora = root / "krustus.safetensors"
            krustus_lora.write_bytes(b"krustus-weights")

            # Valid manifest spec with Pass 3 prop (and None bbox ignored cleanly)
            spec_data = {
                "schema_version": 1,
                "passes_manifest": "passes/passes.json",
                "style_lora": {"path": "style.safetensors", "scale": 1.0},
                "pass1": {"prompt": "tmr_e5_ink, gothic comic panel"},
                "actors": [{"name": "Krustus", "prompt": "gaunt roguish bard"}],
                "props": [
                    {
                        "name": "Plume",
                        "prompt": "crimson feather plume in hatband",
                        "character_lora": {"path": "krustus.safetensors", "scale": 0.75},
                    },
                    {
                        "name": "Charm",
                        "prompt": "carved bone charm on hat brim",
                        "style_scale": 0.0,
                        "size": 256,
                        "pad_px": 16,
                        "dilate_px": 7,
                        "feather_px": 3.0,
                        "box_margin_px": 6,
                    },
                ],
            }
            spec = ink_panel.validate_panel_spec(spec_data, base_dir=root)
            self.assertEqual(
                spec.prop_masks,
                {
                    "Plume": (passes_dir / "mask_prop_Plume.png").resolve(),
                    "Charm": (passes_dir / "mask_prop_Charm.png").resolve(),
                },
            )
            self.assertEqual(spec.prop_bboxes, {"Plume": (20, 12, 68, 72)})
            self.assertEqual(len(spec.props), 2)
            self.assertEqual(spec.props[0].style_scale, 0.50)
            self.assertEqual(spec.props[0].image_strength, 0.38)
            self.assertEqual(spec.props[0].pad_px, 28)
            self.assertEqual(spec.props[0].guide_blend, 0.25)
            self.assertEqual(spec.props[0].dilate_px, 9)
            self.assertEqual(spec.props[0].feather_px, 5.0)
            self.assertEqual(spec.props[0].character_lora.path, krustus_lora.resolve())
            self.assertIsNone(spec.props[1].character_lora)
            self.assertEqual(spec.props[1].box_margin_px, 6)

            # Explicit mode with prop_masks / prop_bboxes
            explicit_spec = ink_panel.validate_panel_spec(
                {
                    "schema_version": 1,
                    "lit": "passes/lit.png",
                    "lineart": "passes/lineart.png",
                    "masks": {"Krustus": "passes/mask_Krustus.png"},
                    "prop_masks": {"Plume": "passes/mask_prop_Plume.png"},
                    "prop_bboxes": {"Plume": [20, 12, 68, 72], "Charm": None},
                    "pass1": {"prompt": "tmr_e5_ink, gothic panel"},
                    "actors": [{"name": "Krustus", "prompt": "gaunt bard"}],
                    "props": [{"name": "Plume", "prompt": "crimson feather plume"}],
                },
                base_dir=root,
            )
            self.assertEqual(explicit_spec.prop_bboxes, {"Plume": (20, 12, 68, 72)})
            self.assertEqual(explicit_spec.props[0].name, "Plume")

            # Missing prop in prop_masks rejected
            bad_missing = json.loads(json.dumps(spec_data))
            bad_missing["props"] = [{"name": "MissingProp", "prompt": "silver buckle"}]
            with self.assertRaisesRegex(ValueError, "not found in prop_masks"):
                ink_panel.validate_panel_spec(bad_missing, base_dir=root)

            # Duplicate prop in props list rejected
            bad_dup = json.loads(json.dumps(spec_data))
            bad_dup["props"] = [
                {"name": "Plume", "prompt": "crimson feather"},
                {"name": "Plume", "prompt": "duplicate feather"},
            ]
            with self.assertRaisesRegex(ValueError, "Duplicate prop in props list"):
                ink_panel.validate_panel_spec(bad_dup, base_dir=root)

            # Case-folded duplicate in prop_masks rejected
            (passes_dir / "passes_dup_mask.json").write_text(
                json.dumps(
                    {
                        "width": 256,
                        "height": 192,
                        "lit": "lit.png",
                        "lineart": "lineart.png",
                        "masks": {"Krustus": "mask_Krustus.png"},
                        "prop_masks": {"Plume": "mask_prop_Plume.png", "plume": "mask_prop_Plume.png"},
                    }
                ),
                encoding="utf-8",
            )
            with self.assertRaisesRegex(ValueError, "Duplicate key in prop_masks"):
                ink_panel.validate_panel_spec(
                    dict(spec_data, passes_manifest="passes/passes_dup_mask.json", props=[]),
                    base_dir=root,
                )

            # Path traversal in passes.json prop_masks rejected
            (root / "outside.png").write_bytes(png)
            (passes_dir / "passes_escape.json").write_text(
                json.dumps(
                    {
                        "width": 256,
                        "height": 192,
                        "lit": "lit.png",
                        "lineart": "lineart.png",
                        "masks": {"Krustus": "mask_Krustus.png"},
                        "prop_masks": {"Plume": "../outside.png"},
                    }
                ),
                encoding="utf-8",
            )
            with self.assertRaisesRegex(ValueError, "escapes"):
                ink_panel.validate_panel_spec(
                    dict(spec_data, passes_manifest="passes/passes_escape.json", props=[]),
                    base_dir=root,
                )

            # Bad prop_bboxes rejected
            for bad_bbox in ([20, 12, 300, 72], [20, 12, 20, 72], [20, 12, 68], "bad", [True, 0, 10, 10]):
                (passes_dir / "passes_bad_bbox.json").write_text(
                    json.dumps(
                        {
                            "width": 256,
                            "height": 192,
                            "lit": "lit.png",
                            "lineart": "lineart.png",
                            "masks": {"Krustus": "mask_Krustus.png"},
                            "prop_masks": {"Plume": "mask_prop_Plume.png"},
                            "prop_bboxes": {"Plume": bad_bbox},
                        }
                    ),
                    encoding="utf-8",
                )
                with self.assertRaises(ValueError):
                    ink_panel.validate_panel_spec(
                        dict(spec_data, passes_manifest="passes/passes_bad_bbox.json", props=[]),
                        base_dir=root,
                    )

            # Negative phrasing, even dilate_px, non-16 size rejected on props
            bad_prompt = json.loads(json.dumps(spec_data))
            bad_prompt["props"][0]["prompt"] = "feather without beads"
            with self.assertRaisesRegex(ValueError, "without beads"):
                ink_panel.validate_panel_spec(bad_prompt, base_dir=root)

            bad_dilate = json.loads(json.dumps(spec_data))
            bad_dilate["props"][0]["dilate_px"] = 8
            with self.assertRaisesRegex(ValueError, "odd integer"):
                ink_panel.validate_panel_spec(bad_dilate, base_dir=root)

            bad_size = json.loads(json.dumps(spec_data))
            bad_size["props"][0]["size"] = 500
            with self.assertRaisesRegex(ValueError, "multiple of 16"):
                ink_panel.validate_panel_spec(bad_size, base_dir=root)

            # CLI prepare-only and full run with Pass 3 props writes prop_boxes + outputs["props"]
            fake_py = _make_fake_mflux_python(root / "fake_mflux_python")
            spec_file = root / "spec_pass3.json"
            spec_file.write_text(json.dumps(spec_data), encoding="utf-8")

            prep_out = root / "prep_pass3"
            with redirect_stdout(io.StringIO()):
                rc = ink_panel.cli(
                    [
                        "--spec",
                        str(spec_file),
                        "--out",
                        str(prep_out),
                        "--prepare-only",
                        "--mflux-python",
                        str(fake_py),
                    ]
                )
            self.assertEqual(rc, 0)
            plan_p3 = json.loads((prep_out / "plan.json").read_text(encoding="utf-8"))
            self.assertIn("Plume", plan_p3["prop_boxes"])
            self.assertIn("Charm", plan_p3["prop_boxes"])

            full_out = root / "full_pass3"
            with redirect_stdout(io.StringIO()):
                rc = ink_panel.cli(
                    [
                        "--spec",
                        str(spec_file),
                        "--out",
                        str(full_out),
                        "--mflux-python",
                        str(fake_py),
                    ]
                )
            self.assertEqual(rc, 0)
            receipt_p3 = json.loads((full_out / "ink_receipt.json").read_text(encoding="utf-8"))
            self.assertIn("Plume", receipt_p3["prop_boxes"])
            self.assertIn("props", receipt_p3["outputs"])
            self.assertEqual(
                receipt_p3["outputs"]["props"]["Plume"]["refined"]["sha256"],
                hashlib.sha256((full_out / "prop_Plume_out.png").read_bytes()).hexdigest(),
            )
            self.assertEqual(
                receipt_p3["inputs"]["prop_masks"]["Plume"]["sha256"],
                hashlib.sha256((passes_dir / "mask_prop_Plume.png").read_bytes()).hexdigest(),
            )
            self.assertEqual(
                receipt_p3["loras"]["prop_loras"]["Plume"]["sha256"],
                hashlib.sha256(b"krustus-weights").hexdigest(),
            )

            # Without props, existing receipt structure is preserved cleanly
            no_props_file = root / "spec_no_props.json"
            no_props_data = dict(spec_data)
            no_props_data.pop("props")
            no_props_file.write_text(json.dumps(no_props_data), encoding="utf-8")
            no_props_out = root / "full_no_props"
            with redirect_stdout(io.StringIO()):
                rc = ink_panel.cli(
                    [
                        "--spec",
                        str(no_props_file),
                        "--out",
                        str(no_props_out),
                        "--mflux-python",
                        str(fake_py),
                    ]
                )
            self.assertEqual(rc, 0)
            plan_np = json.loads((no_props_out / "plan.json").read_text(encoding="utf-8"))
            receipt_np = json.loads((no_props_out / "ink_receipt.json").read_text(encoding="utf-8"))
            self.assertNotIn("prop_boxes", plan_np)
            self.assertNotIn("props", plan_np)
            self.assertNotIn("prop_boxes", receipt_np)
            self.assertNotIn("props", receipt_np["outputs"])
            self.assertNotIn("prop_masks", receipt_np["inputs"])

    @unittest.skipUnless(HAS_PIL_NUMPY, "PIL and numpy required for image math tests")
    def test_compute_prop_box_3d_bbox_and_2d_fallback(self):
        with TemporaryDirectory() as tmp:
            mask_path = Path(tmp) / "mask_prop_Sword.png"
            mask_arr = np.zeros((192, 256), dtype=np.uint8)
            # Tall vertical prop at right side [180..210, 40..160]
            mask_arr[40:160, 180:210] = 255
            Image.fromarray(mask_arr, mode="L").save(mask_path)

            # 3D prop_bbox takes precedence when provided
            box_3d = ink_panel.compute_prop_box(
                mask_path,
                256,
                192,
                prop_bbox=[20, 30, 50, 70],
                pad_px=28,
            )
            self.assertEqual(
                box_3d,
                ink_panel.square_head_box_from_bbox([20, 30, 50, 70], 256, 192, pad_px=28),
            )

            # None prop_bbox falls back to full 2D mask (head_fraction=1.0)
            box_2d = ink_panel.compute_prop_box(
                mask_path,
                256,
                192,
                prop_bbox=None,
                pad_px=12,
            )
            self.assertEqual(
                box_2d,
                ink_panel.compute_head_box(mask_path, 256, 192, head_fraction=1.0, pad_px=12),
            )
            # Covers full vertical span y=[40..160] (unlike head_fraction=0.44 which stops near y=92)
            self.assertLessEqual(box_2d[1], 40)
            self.assertGreaterEqual(box_2d[3], 160)

    @unittest.skipUnless(HAS_PIL_NUMPY, "PIL and numpy required for image math tests")
    def test_worker_pass3_runs_after_pass2_with_no_bake_lora_and_opaque_composite(self):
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
                prompt = str(kwargs["prompt"])
                if "crimson feather" in prompt:
                    # Pass 3 distinct green color
                    return FakeGenerated(Image.new("RGB", (w, h), (30, 210, 40)))
                if "gaunt bard" in prompt:
                    # Pass 2 distinct blue-cyan color
                    return FakeGenerated(Image.new("RGB", (w, h), (40, 80, 220)))
                # Pass 1 base warm grey
                return FakeGenerated(Image.new("RGB", (w, h), (140, 120, 100)))

        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            passes_dir = root / "passes"
            passes_dir.mkdir()
            Image.new("RGB", (256, 256), (90, 100, 110)).save(passes_dir / "lit.png")
            Image.new("L", (256, 256), 255).save(passes_dir / "lineart.png")

            # Actor mask covers x=[40..160], y=[40..180]
            actor_mask = np.zeros((256, 256), dtype=np.uint8)
            actor_mask[40:180, 40:160] = 255
            Image.fromarray(actor_mask, mode="L").save(passes_dir / "mask_Krustus.png")

            # Prop mask sits inside actor hat region x=[60..90], y=[50..80]
            prop_mask = np.zeros((256, 256), dtype=np.uint8)
            prop_mask[50:80, 60:90] = 255
            Image.fromarray(prop_mask, mode="L").save(passes_dir / "mask_prop_Plume.png")

            (passes_dir / "passes.json").write_text(
                json.dumps(
                    {
                        "width": 256,
                        "height": 256,
                        "lit": "lit.png",
                        "lineart": "lineart.png",
                        "masks": {"Krustus": "mask_Krustus.png"},
                        "actors": {"Krustus": {"head_bbox": [40, 40, 160, 140]}},
                        "prop_masks": {"Plume": "mask_prop_Plume.png"},
                        "prop_bboxes": {"Plume": [60, 50, 90, 80]},
                    }
                ),
                encoding="utf-8",
            )

            style_lora = root / "style.safetensors"
            style_lora.write_bytes(b"style")
            portrait = root / "portrait.safetensors"
            portrait.write_bytes(b"portrait")
            char_lora = root / "krustus.safetensors"
            char_lora.write_bytes(b"krustus")

            spec = ink_panel.validate_panel_spec(
                {
                    "schema_version": 1,
                    "passes_manifest": "passes/passes.json",
                    "style_lora": {"path": "style.safetensors", "scale": 1.25},
                    "pass1": {"prompt": "tmr_e5_ink, tavern panel", "image_strength": 0.16},
                    "actors": [
                        {
                            "name": "Krustus",
                            "prompt": "gaunt bard portrait",
                            "character_lora": {"path": "krustus.safetensors", "scale": 0.9},
                            "style_lora_path": portrait.name,
                            "style_scale": 0.6,
                            "pad_px": 16,
                            "size": 128,
                        }
                    ],
                    "props": [
                        {
                            "name": "Plume",
                            "prompt": "crimson feather tucked in hatband",
                            "character_lora": {"path": "krustus.safetensors", "scale": 0.8},
                            "style_scale": 0.5,
                            "pad_px": 24,
                            "guide_blend": 0.25,
                            "dilate_px": 7,
                            "feather_px": 4.0,
                            "size": 128,
                        }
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

            # Verify call sequence: Pass 1 -> Pass 2 -> Pass 3, all bake_lora=False
            inits = [c["init"] for c in calls if "init" in c]
            gens = [c["generate"] for c in calls if "generate" in c]
            self.assertEqual(len(inits), 3)
            self.assertEqual(len(gens), 3)
            for init_kwargs in inits:
                self.assertIs(init_kwargs["bake_lora"], False)
            self.assertEqual(inits[0]["lora_paths"], [str(style_lora.resolve())])
            self.assertEqual(inits[1]["lora_paths"], [str(portrait.resolve()), str(char_lora.resolve())])
            self.assertEqual(inits[1]["lora_scales"], [0.6, 0.9])
            self.assertEqual(
                inits[2]["lora_paths"],
                [str(style_lora.resolve()), str(char_lora.resolve())],
            )
            self.assertEqual(inits[2]["lora_scales"], [0.5, 0.8])
            self.assertIn("crimson feather", str(gens[2]["prompt"]))

            # Verify Pass 3 cropped the POST-PASS-2 canvas (blue-cyan (40,80,220)) blended 0.25 with cel_guide!
            pbox = tuple(res["prop_boxes"]["Plume"])
            cel_crop = np.asarray(
                Image.open(out_dir / "cel_guide.png").convert("RGB").crop(pbox).resize((128, 128), Image.Resampling.LANCZOS),
                dtype=np.float32,
            )
            pass2_canvas = np.full((128, 128, 3), np.array([40.0, 80.0, 220.0], dtype=np.float32))
            expected_prop_in = np.rint(0.75 * pass2_canvas + 0.25 * cel_crop)
            prop_in_arr = np.asarray(
                Image.open(out_dir / "prop_Plume_in.png").convert("RGB"), dtype=np.float32
            )
            self.assertLessEqual(float(np.max(np.abs(prop_in_arr - expected_prop_in))), 1.0)

            # Verify final_composite.png has 100% opaque Pass 3 green inside prop mask core,
            # while surrounding actor head outside prop halo stays Pass 2 blue-cyan!
            final_arr = np.asarray(Image.open(out_dir / "final_composite.png").convert("RGB"))
            self.assertTrue(
                np.all(final_arr[50:80, 60:90] == np.array([30, 210, 40], dtype=np.uint8))
            )
            self.assertTrue(
                np.all(final_arr[115:135, 115:135] == np.array([40, 80, 220], dtype=np.uint8))
            )
            self.assertIn("Plume", res["props"])
            self.assertIn("Plume", res["timings"]["props"])

    def test_prop_init_source_validation_and_defaults(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            passes_dir = root / "passes"
            passes_dir.mkdir()
            png = _make_png(128, 128)
            (passes_dir / "lit.png").write_bytes(png)
            (passes_dir / "lineart.png").write_bytes(png)
            (passes_dir / "mask_Hero.png").write_bytes(png)
            (passes_dir / "mask_prop_Cog.png").write_bytes(png)
            (passes_dir / "passes.json").write_text(
                json.dumps(
                    {
                        "width": 128,
                        "height": 128,
                        "lit": "lit.png",
                        "lineart": "lineart.png",
                        "masks": {"Hero": "mask_Hero.png"},
                        "prop_masks": {"Cog": "mask_prop_Cog.png"},
                    }
                ),
                encoding="utf-8",
            )
            base_spec = {
                "schema_version": 1,
                "passes_manifest": "passes/passes.json",
                "pass1": {"prompt": "tmr_e5_ink, workshop panel"},
                "actors": [{"name": "Hero", "prompt": "tinkerer portrait"}],
                "props": [{"name": "Cog", "prompt": "brass strap cog"}],
            }

            default_spec = ink_panel.validate_panel_spec(base_spec, base_dir=root)
            self.assertEqual(default_spec.props[0].init_source, "composite")
            self.assertEqual(default_spec.props[0].guide_blend, 0.25)

            cel_spec_raw = json.loads(json.dumps(base_spec))
            cel_spec_raw["props"][0]["init_source"] = "cel_inside_mask"
            cel_spec = ink_panel.validate_panel_spec(cel_spec_raw, base_dir=root)
            self.assertEqual(cel_spec.props[0].init_source, "cel_inside_mask")
            self.assertEqual(cel_spec.props[0].guide_blend, 0.0)

            manifest = ink_panel.verify_mflux_manifest_no_bake(REAL_MFLUX_MANIFEST)
            job_payload = ink_panel._spec_to_job_payload(
                cel_spec, manifest=manifest, out_dir=root / "out", prepare_only=False
            )
            self.assertEqual(job_payload["props"][0]["init_source"], "cel_inside_mask")

            for bad_source in ("cel", "pass1", "", None, True, 42):
                bad_raw = json.loads(json.dumps(base_spec))
                bad_raw["props"][0]["init_source"] = bad_source
                with self.assertRaisesRegex(ValueError, "init_source"):
                    ink_panel.validate_panel_spec(bad_raw, base_dir=root)

    @unittest.skipUnless(HAS_PIL_NUMPY, "PIL and numpy required for image math tests")
    def test_build_prop_pass3_input_composite_vs_cel_inside_mask(self):
        with TemporaryDirectory() as tmp:
            mask_path = Path(tmp) / "mask_prop_Cog.png"
            comp_img = Image.new("RGB", (128, 128), (30, 50, 180))
            cel_img = Image.new("RGB", (128, 128), (220, 160, 40))

            # Draw drifted red ghost inside prop area on comp_img (center of box)
            comp_arr = np.asarray(comp_img).copy()
            comp_arr[48:80, 48:80] = (240, 20, 20)
            comp_img = Image.fromarray(comp_arr, mode="RGB")

            # Mask covers [48:80, 48:80] inside box (24, 24, 104, 104)
            mask_arr = np.zeros((128, 128), dtype=np.uint8)
            mask_arr[48:80, 48:80] = 255
            Image.fromarray(mask_arr, mode="L").save(mask_path)
            box = (24, 24, 104, 104)

            # 1. composite mode preserves drifted comp_img inside prop and blends full crop when guide_blend > 0
            out_comp = ink_panel.build_prop_pass3_input(
                comp_img,
                cel_img,
                box,
                mask_path,
                80,
                init_source="composite",
                guide_blend=0.0,
            )
            out_comp_arr = np.asarray(out_comp)
            self.assertTrue(np.all(out_comp_arr[40, 40] == np.array([240, 20, 20], dtype=np.uint8)))
            self.assertTrue(np.all(out_comp_arr[4, 4] == np.array([30, 50, 180], dtype=np.uint8)))

            out_comp_blend = ink_panel.build_prop_pass3_input(
                comp_img,
                cel_img,
                box,
                mask_path,
                80,
                init_source="composite",
                guide_blend=0.25,
            )
            blend_corner = np.asarray(out_comp_blend)[4, 4]
            self.assertLessEqual(
                int(np.max(np.abs(blend_corner.astype(int) - np.array([78, 78, 145])))),
                1,
            )

            # 2. cel_inside_mask replaces drifted ghost inside mask with cel_img while keeping surroundings intact
            out_cel = ink_panel.build_prop_pass3_input(
                comp_img,
                cel_img,
                box,
                mask_path,
                80,
                init_source="cel_inside_mask",
                guide_blend=0.0,
                dilate_px=9,
                feather_px=5.0,
            )
            out_cel_arr = np.asarray(out_cel)
            # Core inside mask [24..56 in 80x80 crop] is pure cel_img (220, 160, 40)
            self.assertTrue(np.all(out_cel_arr[40, 40] == np.array([220, 160, 40], dtype=np.uint8)))
            # Corners well outside dilated+feathered mask stay pure comp_img (30, 50, 180)
            self.assertTrue(np.all(out_cel_arr[4, 4] == np.array([30, 50, 180], dtype=np.uint8)))
            self.assertTrue(np.all(out_cel_arr[75, 75] == np.array([30, 50, 180], dtype=np.uint8)))

            # 3. cel_inside_mask + optional guide_blend > 0 blends cel_img gently on outer region too
            out_cel_blend = ink_panel.build_prop_pass3_input(
                comp_img,
                cel_img,
                box,
                mask_path,
                80,
                init_source="cel_inside_mask",
                guide_blend=0.20,
                dilate_px=9,
                feather_px=5.0,
            )
            out_cel_blend_arr = np.asarray(out_cel_blend)
            self.assertTrue(
                np.all(out_cel_blend_arr[40, 40] == np.array([220, 160, 40], dtype=np.uint8))
            )
            self.assertLessEqual(
                int(np.max(np.abs(out_cel_blend_arr[4, 4].astype(int) - np.array([68, 72, 152])))),
                1,
            )

            with self.assertRaisesRegex(ValueError, "init_source"):
                ink_panel.build_prop_pass3_input(
                    comp_img, cel_img, box, mask_path, 80, init_source="invalid"  # type: ignore[arg-type]
                )

    @unittest.skipUnless(HAS_PIL_NUMPY, "PIL and numpy required for image math tests")
    def test_worker_pass3_cel_inside_mask_replaces_drifted_prop_in_input_crop(self):
        class FakeGenerated:
            def __init__(self, img: Image.Image) -> None:
                self.image = img

            def save(self, path: str | Path, export_json_metadata: bool = False, overwrite: bool = False) -> None:
                self.image.save(Path(path), format="PNG")

        class FakeZImage:
            def __init__(self, **kwargs):
                pass

            def generate_image(self, **kwargs):
                w = int(kwargs["width"])
                h = int(kwargs["height"])
                prompt = str(kwargs["prompt"])
                if "brass cog" in prompt:
                    return FakeGenerated(Image.new("RGB", (w, h), (240, 200, 40)))
                if "tinkerer" in prompt:
                    return FakeGenerated(Image.new("RGB", (w, h), (40, 80, 220)))
                return FakeGenerated(Image.new("RGB", (w, h), (140, 120, 100)))

        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            passes_dir = root / "passes"
            passes_dir.mkdir()
            # Bright green lit color so cel_guide differs sharply from Pass 2 blue (40, 80, 220)
            Image.new("RGB", (256, 256), (30, 190, 90)).save(passes_dir / "lit.png")
            Image.new("L", (256, 256), 255).save(passes_dir / "lineart.png")

            actor_mask = np.zeros((256, 256), dtype=np.uint8)
            actor_mask[20:220, 20:220] = 255
            Image.fromarray(actor_mask, mode="L").save(passes_dir / "mask_Garrik.png")

            prop_mask = np.zeros((256, 256), dtype=np.uint8)
            prop_mask[110:146, 110:146] = 255
            Image.fromarray(prop_mask, mode="L").save(passes_dir / "mask_prop_Cog.png")

            (passes_dir / "passes.json").write_text(
                json.dumps(
                    {
                        "width": 256,
                        "height": 256,
                        "lit": "lit.png",
                        "lineart": "lineart.png",
                        "masks": {"Garrik": "mask_Garrik.png"},
                        "actors": {"Garrik": {"head_bbox": [20, 20, 220, 220]}},
                        "prop_masks": {"Cog": "mask_prop_Cog.png"},
                        "prop_bboxes": {"Cog": [110, 110, 146, 146]},
                    }
                ),
                encoding="utf-8",
            )
            style_lora = root / "style.safetensors"
            style_lora.write_bytes(b"style")

            spec = ink_panel.validate_panel_spec(
                {
                    "schema_version": 1,
                    "passes_manifest": "passes/passes.json",
                    "style_lora": {"path": "style.safetensors", "scale": 1.0},
                    "pass1": {"prompt": "tmr_e5_ink, workshop"},
                    "actors": [{"name": "Garrik", "prompt": "tinkerer portrait", "size": 128}],
                    "props": [
                        {
                            "name": "Cog",
                            "prompt": "brass cog on strap",
                            "init_source": "cel_inside_mask",
                            "pad_px": 28,
                            "dilate_px": 7,
                            "feather_px": 4.0,
                            "size": 96,
                        }
                    ],
                },
                base_dir=root,
            )
            self.assertEqual(spec.props[0].guide_blend, 0.0)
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

            pbox = tuple(res["prop_boxes"]["Cog"])
            cel_crop = np.asarray(
                Image.open(out_dir / "cel_guide.png").convert("RGB").crop(pbox).resize((96, 96), Image.Resampling.LANCZOS),
                dtype=np.uint8,
            )
            prop_in_arr = np.asarray(
                Image.open(out_dir / "prop_Cog_in.png").convert("RGB"), dtype=np.uint8
            )
            # Center inside prop mask matches cel_guide (NOT Pass 2 blue)
            self.assertTrue(np.all(prop_in_arr[48, 48] == cel_crop[48, 48]))
            self.assertNotEqual(tuple(int(v) for v in prop_in_arr[48, 48]), (40, 80, 220))
            # Outer margin outside prop mask stays pure Pass 2 blue (40, 80, 220)
            self.assertTrue(np.all(prop_in_arr[4, 4] == np.array([40, 80, 220], dtype=np.uint8)))

    @unittest.skipUnless(HAS_PIL_NUMPY, "PIL and numpy required for image math tests")
    def test_build_prop_pass3_input_edge_cases(self):
        comp_img = Image.new("RGB", (128, 128), (30, 50, 180))
        cel_img = Image.new("RGB", (128, 128), (220, 160, 40))

        mask_arr = np.zeros((128, 128), dtype=np.uint8)
        mask_arr[48:80, 48:80] = 255
        mask_img = Image.fromarray(mask_arr, mode="L")
        box = (24, 24, 104, 104)

        # 1. dilate_px=1 and feather_px=0.0 produce a sharp mask with zero dilation or blur bleed
        sharp = ink_panel.build_prop_pass3_input(
            comp_img,
            cel_img,
            box,
            mask_img,
            80,
            init_source="cel_inside_mask",
            guide_blend=0.0,
            dilate_px=1,
            feather_px=0.0,
        )
        sharp_arr = np.asarray(sharp)
        self.assertTrue(np.all(sharp_arr[24:56, 24:56] == np.array([220, 160, 40], dtype=np.uint8)))
        self.assertTrue(np.all(sharp_arr[23, 40] == np.array([30, 50, 180], dtype=np.uint8)))
        self.assertTrue(np.all(sharp_arr[56, 40] == np.array([30, 50, 180], dtype=np.uint8)))
        self.assertTrue(np.all(sharp_arr[40, 23] == np.array([30, 50, 180], dtype=np.uint8)))
        self.assertTrue(np.all(sharp_arr[40, 56] == np.array([30, 50, 180], dtype=np.uint8)))

        # 2. feather_px=0.0 with dilate_px=5 expands by exactly 2px with a hard boundary
        dilated_sharp = ink_panel.build_prop_pass3_input(
            comp_img,
            cel_img,
            box,
            mask_img,
            80,
            init_source="cel_inside_mask",
            guide_blend=0.0,
            dilate_px=5,
            feather_px=0.0,
        )
        dilated_arr = np.asarray(dilated_sharp)
        self.assertTrue(np.all(dilated_arr[22, 40] == np.array([220, 160, 40], dtype=np.uint8)))
        self.assertTrue(np.all(dilated_arr[21, 40] == np.array([30, 50, 180], dtype=np.uint8)))

        # 3. Non-square crop box resizes cleanly to square output with mask preserved
        nonsq_box = (16, 32, 112, 80)  # 96x48
        nonsq_mask = np.zeros((128, 128), dtype=np.uint8)
        nonsq_mask[44:68, 48:80] = 255
        nonsq_out = ink_panel.build_prop_pass3_input(
            comp_img,
            cel_img,
            nonsq_box,
            Image.fromarray(nonsq_mask, mode="L"),
            64,
            init_source="cel_inside_mask",
            guide_blend=0.0,
            dilate_px=1,
            feather_px=0.0,
        )
        self.assertEqual(nonsq_out.size, (64, 64))
        nonsq_arr = np.asarray(nonsq_out)
        self.assertTrue(np.all(nonsq_arr[32, 32] == np.array([220, 160, 40], dtype=np.uint8)))
        self.assertTrue(np.all(nonsq_arr[2, 2] == np.array([30, 50, 180], dtype=np.uint8)))

        # 4. Mismatched raw_mask.size (half-resolution 64x64 mask for 128x128 images) rescales cleanly
        small_mask = np.zeros((64, 64), dtype=np.uint8)
        small_mask[24:40, 24:40] = 255
        mismatched_out = ink_panel.build_prop_pass3_input(
            comp_img,
            cel_img,
            box,
            Image.fromarray(small_mask, mode="L"),
            80,
            init_source="cel_inside_mask",
            guide_blend=0.0,
            dilate_px=1,
            feather_px=0.0,
        )
        self.assertEqual(mismatched_out.size, (80, 80))
        mismatched_arr = np.asarray(mismatched_out)
        self.assertTrue(np.all(mismatched_arr[40, 40] == np.array([220, 160, 40], dtype=np.uint8)))
        self.assertTrue(np.all(mismatched_arr[4, 4] == np.array([30, 50, 180], dtype=np.uint8)))
        self.assertTrue(np.all(mismatched_arr[75, 75] == np.array([30, 50, 180], dtype=np.uint8)))

    @unittest.skipUnless(HAS_PIL_NUMPY, "PIL and numpy required for image math tests")
    def test_worker_pass3_without_actors_succeeds_without_unbound_box_margin(self):
        class FakeGenerated:
            def __init__(self, img: Image.Image) -> None:
                self.image = img

            def save(self, path: str | Path, export_json_metadata: bool = False, overwrite: bool = False) -> None:
                self.image.save(Path(path), format="PNG")

        class FakeZImage:
            def __init__(self, **kwargs):
                pass

            def generate_image(self, **kwargs):
                w = int(kwargs["width"])
                h = int(kwargs["height"])
                prompt = str(kwargs["prompt"])
                if "brass lantern" in prompt:
                    return FakeGenerated(Image.new("RGB", (w, h), (230, 40, 40)))
                return FakeGenerated(Image.new("RGB", (w, h), (90, 110, 130)))

        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            passes_dir = root / "passes"
            passes_dir.mkdir()
            Image.new("RGB", (256, 256), (100, 100, 100)).save(passes_dir / "lit.png")
            Image.new("L", (256, 256), 255).save(passes_dir / "lineart.png")

            actor_mask = np.zeros((256, 256), dtype=np.uint8)
            actor_mask[20:220, 20:220] = 255
            Image.fromarray(actor_mask, mode="L").save(passes_dir / "mask_Hero.png")

            prop_mask = np.zeros((256, 256), dtype=np.uint8)
            prop_mask[100:140, 100:140] = 255
            Image.fromarray(prop_mask, mode="L").save(passes_dir / "mask_prop_Lantern.png")

            (passes_dir / "passes.json").write_text(
                json.dumps(
                    {
                        "width": 256,
                        "height": 256,
                        "lit": "lit.png",
                        "lineart": "lineart.png",
                        "masks": {"Hero": "mask_Hero.png"},
                        "prop_masks": {"Lantern": "mask_prop_Lantern.png"},
                        "prop_bboxes": {"Lantern": [100, 100, 140, 140]},
                    }
                ),
                encoding="utf-8",
            )

            spec = ink_panel.validate_panel_spec(
                {
                    "schema_version": 1,
                    "passes_manifest": "passes/passes.json",
                    "style_lora": None,
                    "pass1": {"prompt": "gothic tavern table"},
                    "actors": [],
                    "props": [
                        {
                            "name": "Lantern",
                            "prompt": "brass lantern on oak table",
                            "pad_px": 20,
                            "dilate_px": 5,
                            "feather_px": 3.0,
                            "size": 96,
                        }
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

            self.assertEqual(res["actors"], {})
            self.assertEqual(res["head_boxes"], {})
            self.assertIn("Lantern", res["props"])
            final_arr = np.asarray(Image.open(out_dir / "final_composite.png").convert("RGB"))
            # Prop core is 100% opaque Pass 3 red; background stays Pass 1 slate
            self.assertTrue(np.all(final_arr[105:135, 105:135] == np.array([230, 40, 40], dtype=np.uint8)))
            self.assertTrue(np.all(final_arr[10, 10] == np.array([90, 110, 130], dtype=np.uint8)))

    @unittest.skipUnless(HAS_PIL_NUMPY, "PIL and numpy required for image math tests")
    def test_worker_pass3_uses_prop_box_margin_instead_of_last_actor(self):
        class FakeGenerated:
            def __init__(self, img: Image.Image) -> None:
                self.image = img

            def save(self, path: str | Path, export_json_metadata: bool = False, overwrite: bool = False) -> None:
                self.image.save(Path(path), format="PNG")

        class FakeZImage:
            def __init__(self, **kwargs):
                pass

            def generate_image(self, **kwargs):
                w = int(kwargs["width"])
                h = int(kwargs["height"])
                prompt = str(kwargs["prompt"])
                if "brass badge" in prompt:
                    return FakeGenerated(Image.new("RGB", (w, h), (240, 30, 30)))
                if "guard portrait" in prompt:
                    return FakeGenerated(Image.new("RGB", (w, h), (40, 80, 220)))
                return FakeGenerated(Image.new("RGB", (w, h), (100, 100, 100)))

        import types

        fake_z_mod = types.ModuleType("mflux.models.z_image.variants.z_image")
        fake_z_mod.ZImage = FakeZImage
        fake_mc_mod = types.ModuleType("mflux.models.common.config.model_config")

        class FakeModelConfig:
            @staticmethod
            def z_image_turbo():
                return "turbo"

        fake_mc_mod.ModelConfig = FakeModelConfig

        fake_modules = {
            "mflux": types.ModuleType("mflux"),
            "mflux.models": types.ModuleType("mflux.models"),
            "mflux.models.common": types.ModuleType("mflux.models.common"),
            "mflux.models.common.config": types.ModuleType("mflux.models.common.config"),
            "mflux.models.common.config.model_config": fake_mc_mod,
            "mflux.models.z_image": types.ModuleType("mflux.models.z_image"),
            "mflux.models.z_image.variants": types.ModuleType("mflux.models.z_image.variants"),
            "mflux.models.z_image.variants.z_image": fake_z_mod,
        }

        def _run_case(
            root: Path,
            case_name: str,
            *,
            actor_box_margin: int,
            prop_box_margin: int | None,
            drop_job_prop_box_margin: bool = False,
        ) -> tuple[np.ndarray, tuple[int, int, int, int]]:
            passes_dir = root / f"passes_{case_name}"
            passes_dir.mkdir()
            Image.new("RGB", (256, 256), (90, 90, 90)).save(passes_dir / "lit.png")
            Image.new("L", (256, 256), 255).save(passes_dir / "lineart.png")

            actor_mask = np.zeros((256, 256), dtype=np.uint8)
            actor_mask[20:236, 20:236] = 255
            Image.fromarray(actor_mask, mode="L").save(passes_dir / "mask_Guard.png")

            # Prop box from bbox [80, 80, 120, 120] + pad_px=16 is (64, 64, 136, 136) (interior on all 4 edges).
            # Fill prop mask across the entire crop box so the interior box edge directly exposes box_margin_px fade.
            prop_mask = np.zeros((256, 256), dtype=np.uint8)
            prop_mask[64:136, 64:136] = 255
            Image.fromarray(prop_mask, mode="L").save(passes_dir / "mask_prop_Badge.png")

            (passes_dir / "passes.json").write_text(
                json.dumps(
                    {
                        "width": 256,
                        "height": 256,
                        "lit": "lit.png",
                        "lineart": "lineart.png",
                        "masks": {"Guard": "mask_Guard.png"},
                        "actors": {"Guard": {"head_bbox": [20, 20, 236, 236]}},
                        "prop_masks": {"Badge": "mask_prop_Badge.png"},
                        "prop_bboxes": {"Badge": [80, 80, 120, 120]},
                    }
                ),
                encoding="utf-8",
            )

            prop_spec: dict[str, object] = {
                "name": "Badge",
                "prompt": "brass badge pinned to cloak",
                "pad_px": 16,
                "dilate_px": 5,
                "feather_px": 0.0,
                "size": 96,
            }
            if prop_box_margin is not None:
                prop_spec["box_margin_px"] = prop_box_margin

            spec = ink_panel.validate_panel_spec(
                {
                    "schema_version": 1,
                    "passes_manifest": f"passes_{case_name}/passes.json",
                    "style_lora": None,
                    "pass1": {"prompt": "gothic street panel"},
                    "actors": [
                        {
                            "name": "Guard",
                            "prompt": "guard portrait",
                            "pad_px": 16,
                            "box_margin_px": actor_box_margin,
                            "size": 128,
                        }
                    ],
                    "props": [prop_spec],
                },
                base_dir=root,
            )
            manifest = ink_panel.verify_mflux_manifest_no_bake(REAL_MFLUX_MANIFEST)
            out_dir = root / f"out_{case_name}"
            out_dir.mkdir()
            payload = ink_panel._spec_to_job_payload(
                spec, manifest=manifest, out_dir=out_dir, prepare_only=False
            )
            if drop_job_prop_box_margin:
                # Exercise run_mlx_worker's pad_px/dilate_px fallback when job omits box_margin_px.
                payload["props"][0].pop("box_margin_px", None)
            job_path = out_dir / "job.json"
            res_path = out_dir / "res.json"
            job_path.write_text(json.dumps(payload), encoding="utf-8")

            with patch.dict(sys.modules, fake_modules):
                res = ink_panel.run_mlx_worker(job_path, res_path)
            final_arr = np.asarray(Image.open(out_dir / "final_composite.png").convert("RGB"))
            return final_arr, tuple(res["prop_boxes"]["Badge"])

        with TemporaryDirectory() as tmp:
            root = Path(tmp)

            # Case A: actor box_margin_px=0, prop uses auto pad_px=16 / dilate_px=5 -> resolved margin 14.
            # Interior top edge of prop box (y0, center_x) MUST fade to Pass 2 blue (40, 80, 220), NOT leak 0!
            arr_a, box_a = _run_case(
                root,
                "actor0_prop_auto",
                actor_box_margin=0,
                prop_box_margin=None,
                drop_job_prop_box_margin=True,
            )
            x0, y0, x1, y1 = box_a
            self.assertEqual((x0, y0, x1, y1), (64, 64, 136, 136))
            self.assertTrue(np.all(arr_a[y0, 100] == np.array([40, 80, 220], dtype=np.uint8)))
            self.assertTrue(np.all(arr_a[100, 100] == np.array([240, 30, 30], dtype=np.uint8)))

            # Case B: actor box_margin_px=20, prop explicit box_margin_px=0.
            # Interior top edge of prop box (y0, center_x) MUST stay 100% opaque Pass 3 red (240, 30, 30), NOT leak 20!
            arr_b, box_b = _run_case(
                root,
                "actor20_prop0",
                actor_box_margin=20,
                prop_box_margin=0,
            )
            self.assertEqual(box_b, (64, 64, 136, 136))
            self.assertTrue(np.all(arr_b[box_b[1], 100] == np.array([240, 30, 30], dtype=np.uint8)))
            self.assertTrue(np.all(arr_b[100, 100] == np.array([240, 30, 30], dtype=np.uint8)))

    def test_square_head_box_from_bbox_pad_top_px(self):
        # Without pad_top_px: symmetric pad around [704, 116, 985, 407]
        sym = ink_panel.square_head_box_from_bbox((704, 116, 985, 407), 1024, 688, pad_px=28)
        self.assertEqual(sym[1], 88)
        # With pad_top_px=90: top expands upward to include tall horns/hats without clipping
        tall = ink_panel.square_head_box_from_bbox(
            (704, 116, 985, 407), 1024, 688, pad_px=28, pad_top_px=90
        )
        self.assertEqual(tall[1], 26)
        self.assertEqual(tall[2] - tall[0], tall[3] - tall[1])
        self.assertGreaterEqual(tall[3], 435)
        # pad_top_px < pad_px keeps pad_px floor; oversized pad_top_px clamps top cleanly to 0
        self.assertEqual(
            ink_panel.square_head_box_from_bbox((704, 116, 985, 407), 1024, 688, pad_px=28, pad_top_px=10),
            sym,
        )
        clamped = ink_panel.square_head_box_from_bbox(
            (704, 116, 985, 407), 1024, 688, pad_px=28, pad_top_px=300
        )
        self.assertEqual(clamped[1], 0)
        for bad in (-1, True, False, 12.5, "10"):
            with self.assertRaises(ValueError):
                ink_panel.square_head_box_from_bbox(
                    (704, 116, 985, 407), 1024, 688, pad_px=28, pad_top_px=bad  # type: ignore[arg-type]
                )

    @unittest.skipUnless(HAS_PIL_NUMPY, "PIL and numpy required for image math tests")
    def test_compute_head_box_and_worker_pad_top_px_fallback(self):
        from PIL import Image

        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            mask_path = root / "mask_Hero.png"
            lit_path = root / "lit.png"
            line_path = root / "line.png"
            mask_img = Image.new("L", (256, 256), 0)
            for y in range(80, 220):
                for x in range(100, 160):
                    mask_img.putpixel((x, y), 255)
            mask_img.save(mask_path)
            Image.new("RGB", (256, 256), (120, 120, 120)).save(lit_path)
            Image.new("RGB", (256, 256), (255, 255, 255)).save(line_path)

            base_box = ink_panel.compute_head_box(mask_path, 256, 256, head_fraction=0.5, pad_px=16)
            tall_box = ink_panel.compute_head_box(
                mask_path, 256, 256, head_fraction=0.5, pad_px=16, pad_top_px=60
            )
            self.assertLess(tall_box[1], base_box[1])

            job_path = root / "job.json"
            res_path = root / "result.json"
            base_job = {
                "bake_lora": False,
                "model": {"bake_lora": False},
                "out_dir": str(root / "out"),
                "width": 256,
                "height": 256,
                "lit": str(lit_path),
                "lineart": str(line_path),
                "masks": {"Hero": str(mask_path)},
                "prepare_only": True,
                "actors": [
                    {
                        "name": "Hero",
                        "head_fraction": 0.5,
                        "pad_px": 16,
                        "pad_top_px": 60,
                        "use_3d_head_bbox": False,
                    }
                ],
            }
            job_path.write_text(json.dumps(base_job), encoding="utf-8")
            result = ink_panel.run_mlx_worker(job_path, res_path)
            self.assertEqual(tuple(result["head_boxes"]["Hero"]), tall_box)

            bad_job = json.loads(json.dumps(base_job))
            bad_job["actors"][0]["pad_top_px"] = True
            job_path.write_text(json.dumps(bad_job), encoding="utf-8")
            with self.assertRaises(ValueError):
                ink_panel.run_mlx_worker(job_path, res_path)

    def test_deterministic_overlay_blends_ambient_tint_and_ink_floor(self):
        try:
            from PIL import Image
            import numpy as np
        except ModuleNotFoundError:
            self.skipTest("PIL/numpy unavailable")

        # Warm golden-brown surrounding ink panel (warm dark sepia ink floor + warm amber midtones)
        base = Image.new("RGB", (96, 96), (170, 120, 60))
        arr_b = np.asarray(base, dtype=np.uint8).copy()
        arr_b[:20, :] = (28, 16, 10)  # warm sepia dark ink floor
        base = Image.fromarray(arr_b, mode="RGB")

        # Overlay: bright neutral grey disc with pure-black outline on transparent background
        ov = Image.new("RGBA", (96, 96), (0, 0, 0, 0))
        arr_o = np.asarray(ov, dtype=np.uint8).copy()
        yy, xx = np.mgrid[0:96, 0:96]
        r2 = (xx - 48) ** 2 + (yy - 48) ** 2
        inside = r2 <= 14 ** 2
        ring = inside & (r2 >= 12 ** 2)
        arr_o[inside] = (180, 180, 180, 255)
        arr_o[ring] = (0, 0, 0, 255)
        ov = Image.fromarray(arr_o, mode="RGBA")

        out_img, meta = ink_panel.composite_deterministic_overlay(
            base, ov, tint_strength=0.6, edge_blend_px=1.0, grain_seed=42
        )
        self.assertTrue(meta["applied"])
        self.assertGreater(meta["opaque_px"], 400)
        out_arr = np.asarray(out_img, dtype=np.float32)
        # Warm ambient tint warms R > B on the neutral grey interior
        center_r, center_g, center_b = out_arr[48, 48]
        self.assertGreater(center_r, center_b + 8.0)
        # Surrounding background corner stays untouched
        np.testing.assert_allclose(out_arr[90, 90], [170, 120, 60], atol=1.0)
        # Pure black contour lifts gently toward local ink floor
        self.assertGreater(float(out_arr[48, 35, 0]), 5.0)

        # Fully opaque overlay does not crash when computing background ring percentile
        full_ov = Image.new("RGBA", (32, 32), (120, 120, 120, 255))
        full_base = Image.new("RGB", (32, 32), (80, 60, 40))
        _, full_meta = ink_panel.composite_deterministic_overlay(full_base, full_ov)
        self.assertTrue(full_meta["applied"])

    def test_deterministic_overlay_preserves_seed_and_validates_prompt(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            passes_dir = root / "passes"
            passes_dir.mkdir()
            png = _make_png(256, 192)
            for fname in ("lit.png", "lineart.png", "mask_Hero.png", "overlay_Charm.png"):
                (passes_dir / fname).write_bytes(png)
            (passes_dir / "passes.json").write_text(
                json.dumps(
                    {
                        "width": 256,
                        "height": 192,
                        "lit": "lit.png",
                        "lineart": "lineart.png",
                        "masks": {"Hero": "mask_Hero.png"},
                        "prop_overlays": {"Charm": {"path": "overlay_Charm.png", "bbox": [10, 10, 30, 30]}},
                    }
                ),
                encoding="utf-8",
            )
            spec = ink_panel.validate_panel_spec(
                {
                    "schema_version": 1,
                    "passes_manifest": "passes/passes.json",
                    "pass1": {"prompt": "gothic ink panel"},
                    "actors": [{"name": "Hero", "prompt": "courier"}],
                    "props": [{"name": "Charm", "mode": "deterministic_overlay", "seed": 17}],
                },
                base_dir=root,
            )
            self.assertEqual(spec.props[0].seed, 17)
            with self.assertRaisesRegex(ValueError, "prompt must be a string"):
                ink_panel.validate_panel_spec(
                    {
                        "schema_version": 1,
                        "passes_manifest": "passes/passes.json",
                        "pass1": {"prompt": "gothic ink panel"},
                        "actors": [{"name": "Hero", "prompt": "courier"}],
                        "props": [{"name": "Charm", "mode": "deterministic_overlay", "prompt": 123}],
                    },
                    base_dir=root,
                )


if __name__ == "__main__":
    unittest.main()
