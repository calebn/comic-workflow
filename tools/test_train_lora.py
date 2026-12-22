from __future__ import annotations

from contextlib import redirect_stdout
import hashlib
import importlib
import io
import json
import os
from pathlib import Path
import stat
import struct
import subprocess
import sys
from tempfile import TemporaryDirectory
import types
import unittest
from unittest.mock import patch
import zipfile
import zlib

import train_lora


def _make_png(width: int, height: int) -> bytes:
    def chunk(tag: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(tag + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", crc)

    raw_rows = b"".join(b"\x00" + b"\x11\x22\x33" * width for _ in range(height))
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", ihdr)
        + chunk(b"IDAT", zlib.compress(raw_rows))
        + chunk(b"IEND", b"")
    )


def _make_zip(path: Path, entries: dict[str, bytes], symlinks: dict[str, str] | None = None) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, data in entries.items():
            zf.writestr(name, data)
        for name, target in (symlinks or {}).items():
            info = zipfile.ZipInfo(name)
            info.create_system = 3
            info.external_attr = (stat.S_IFLNK | 0o777) << 16
            zf.writestr(info, target.encode("utf-8"))


class TrainLoraTests(unittest.TestCase):
    def test_importable_without_pil_or_mflux(self):
        with patch.dict(sys.modules, {"PIL": None, "PIL.Image": None, "mflux": None}):
            reloaded = importlib.reload(train_lora)
            self.assertEqual(
                reloaded.clean_caption_text("**Caption** — *Rain falls.*"),
                "Rain falls.",
            )

    def test_clean_caption_text_handles_comic_markdown_markers(self):
        self.assertEqual(
            train_lora.clean_caption_text("**Wulfric** — Hold the lantern."),
            "Wulfric: Hold the lantern.",
        )
        self.assertEqual(
            train_lora.clean_caption_text("**Caption** — **Night** *falls* over `the alley`."),
            "Night falls over the alley.",
        )
        self.assertEqual(
            train_lora.clean_caption_text("**Ru, whispered** — __Watch__ the door."),
            "Ru, whispered: Watch the door.",
        )

    def test_tsv_prepare_filters_aspect_and_min_size_and_writes_safe_train_json(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            panels_dir = root / "Panels"
            (panels_dir / "P01").mkdir(parents=True)
            (panels_dir / "P01/clean.png").write_bytes(_make_png(512, 512))
            (panels_dir / "P02.png").write_bytes(_make_png(960, 320))  # aspect 3.0 <= 3.2 (kept)
            (panels_dir / "P03_small.png").write_bytes(_make_png(279, 512))  # min < 280 (skip)
            (panels_dir / "P04_wide.png").write_bytes(_make_png(1000, 300))  # aspect 3.33 > 3.2 (skip)

            tsv_path = root / "panels.tsv"
            tsv_path.write_text(
                "panel_id\tscene_or_line\tcontinuity\n"
                "P01\t**Wulfric** — Hold steady.\tLantern light in fog\n"
                "P02\t**Caption** — *Dawn breaks.*\tRooftop skyline\n"
                "P03_small\tTiny insert\tClose-up hand\n"
                "P04_wide\tPanoramic banner\tHarbor horizon\n"
                "P05_missing\tUninked beat\tEmpty alley\n",
                encoding="utf-8",
            )

            out_dir = root / "run_style"
            summary = train_lora.prepare_from_tsv(
                panels_tsv=tsv_path,
                panels_dir=panels_dir,
                out_dir=out_dir,
                trigger="mists_ink",
                style_prefix="watercolor and ink comic panel",
            )
            self.assertEqual(summary["kept_count"], 2)
            self.assertEqual(summary["skipped_count"], 3)

            dataset_dir = out_dir / "dataset"
            self.assertTrue((dataset_dir / "P01.png").is_file())
            self.assertTrue((dataset_dir / "P02.png").is_file())
            self.assertFalse((dataset_dir / "P03_small.png").exists())
            self.assertFalse((dataset_dir / "P04_wide.png").exists())
            self.assertTrue((dataset_dir / "preview.txt").is_file())

            p01_txt = (dataset_dir / "P01.txt").read_text(encoding="utf-8").strip()
            self.assertEqual(
                p01_txt,
                "mists_ink, watercolor and ink comic panel, Lantern light in fog, Wulfric: Hold steady.",
            )
            p02_txt = (dataset_dir / "P02.txt").read_text(encoding="utf-8").strip()
            self.assertEqual(
                p02_txt,
                "mists_ink, watercolor and ink comic panel, Rooftop skyline, Dawn breaks.",
            )

            manifest = json.loads((out_dir / "dataset_manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(manifest["mode"], "panels_tsv")
            self.assertEqual(manifest["kept_count"], 2)
            self.assertEqual(
                [s["reason"] for s in manifest["skipped"]],
                ["min_edge_below_280", "extreme_aspect_ratio", "missing_image"],
            )

            train_cfg = json.loads((out_dir / "train.json").read_text(encoding="utf-8"))
            self.assertEqual(train_cfg["model"], "z-image-turbo")
            self.assertEqual(train_cfg["model_path"], "mflux-community/z-image-turbo-mflux-q8")
            self.assertIsNone(train_cfg["quantize"])
            self.assertEqual(train_cfg["max_resolution"], 512)
            self.assertTrue(train_cfg["low_ram"])
            self.assertEqual(train_cfg["cache_limit_gb"], 6.0)
            self.assertTrue(train_cfg["gradient_checkpointing"])
            self.assertEqual(train_cfg["guidance"], 0.0)
            self.assertEqual(train_cfg["steps"], 9)
            self.assertEqual(train_cfg["data"], "dataset")
            self.assertEqual(len(train_cfg["lora_layers"]["targets"]), 4)
            self.assertEqual(
                [t["module_path"] for t in train_cfg["lora_layers"]["targets"]],
                [
                    "layers.{block}.attention.to_q",
                    "layers.{block}.attention.to_k",
                    "layers.{block}.attention.to_v",
                    "layers.{block}.attention.to_out.0",
                ],
            )

    def test_spec_prepare_normalized_crop_and_hyperparameters(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            src_img = root / "sheet.png"
            src_img.write_bytes(_make_png(1000, 800))

            spec_path = root / "character_spec.json"
            spec_path.write_text(
                json.dumps(
                    {
                        "trigger": "wulfric_char",
                        "preview_prompt": "wulfric_char, half-body portrait, torchlight",
                        "epochs": 30,
                        "save_frequency": 25,
                        "learning_rate": 5e-5,
                        "rank": 8,
                        "alpha": 16.0,
                        "max_resolution": 512,
                        "seed": 99,
                        "preview_size": [640, 640],
                        "items": [
                            {
                                "name": "front_crop",
                                "source": "sheet.png",
                                "crop": [0.1, 0.25, 0.6, 0.75],
                                "caption": "front-facing portrait, leather coat",
                            },
                            {
                                "name": "full_sheet",
                                "source": "sheet.png",
                                "caption": "wulfric_char, full standing pose",
                            },
                        ],
                    }
                ),
                encoding="utf-8",
            )

            recorded_crops: list[tuple[int, int, int, int]] = []

            class FakeImageObj:
                def __init__(self, width: int, height: int) -> None:
                    self.width = width
                    self.height = height

                def __enter__(self) -> "FakeImageObj":
                    return self

                def __exit__(self, *args: object) -> None:
                    return None

                def crop(self, box: tuple[int, int, int, int]) -> "FakeImageObj":
                    recorded_crops.append(box)
                    return FakeImageObj(box[2] - box[0], box[3] - box[1])

                def save(self, target: Path, format: str = "PNG") -> None:
                    Path(target).write_bytes(_make_png(self.width, self.height))

            fake_image_mod = types.ModuleType("PIL.Image")
            fake_image_mod.open = lambda path: FakeImageObj(1000, 800)  # type: ignore[attr-defined]
            fake_pil_pkg = types.ModuleType("PIL")
            fake_pil_pkg.Image = fake_image_mod  # type: ignore[attr-defined]

            out_dir = root / "out_char"
            with patch.dict(sys.modules, {"PIL": fake_pil_pkg, "PIL.Image": fake_image_mod}):
                summary = train_lora.prepare_from_spec(spec_path=spec_path, out_dir=out_dir)

            self.assertEqual(summary["kept_count"], 2)
            self.assertEqual(recorded_crops, [(100, 200, 600, 600)])
            self.assertEqual(
                train_lora._read_png_dimensions(out_dir / "dataset/front_crop.png"),
                (500, 400),
            )
            self.assertEqual(
                (out_dir / "dataset/front_crop.txt").read_text(encoding="utf-8").strip(),
                "wulfric_char, front-facing portrait, leather coat",
            )
            self.assertEqual(
                (out_dir / "dataset/full_sheet.txt").read_text(encoding="utf-8").strip(),
                "wulfric_char, full standing pose",
            )
            self.assertEqual(
                (out_dir / "dataset/preview.txt").read_text(encoding="utf-8").strip(),
                "wulfric_char, half-body portrait, torchlight",
            )

            train_cfg = json.loads((out_dir / "train.json").read_text(encoding="utf-8"))
            self.assertEqual(train_cfg["training_loop"]["num_epochs"], 30)
            self.assertEqual(train_cfg["checkpoint"]["save_frequency"], 25)
            self.assertEqual(train_cfg["optimizer"]["learning_rate"], 5e-5)
            self.assertEqual(train_cfg["seed"], 99)
            self.assertEqual(train_cfg["monitoring"]["preview_width"], 640)
            self.assertEqual(train_cfg["monitoring"]["preview_height"], 640)
            self.assertEqual(train_cfg["lora_layers"]["targets"][0]["rank"], 8)
            self.assertEqual(train_cfg["lora_layers"]["targets"][0]["alpha"], 16.0)

            # Cropping without PIL fails clearly.
            out_dir_no_pil = root / "out_no_pil"
            with patch.dict(sys.modules, {"PIL": None, "PIL.Image": None}):
                with self.assertRaisesRegex(ValueError, "Pillow"):
                    train_lora.prepare_from_spec(spec_path=spec_path, out_dir=out_dir_no_pil)

    def test_rejects_path_traversal_reserved_preview_and_bad_crops(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            img = root / "img.png"
            img.write_bytes(_make_png(400, 400))

            for bad_name in ("../evil", "sub/evil", "..", ".hidden", "preview", "preview_01"):
                spec = root / "bad.json"
                spec.write_text(
                    json.dumps(
                        {
                            "trigger": "tok",
                            "items": [{"name": bad_name, "source": "img.png", "caption": "ok"}],
                        }
                    ),
                    encoding="utf-8",
                )
                with self.assertRaises(ValueError):
                    train_lora.prepare_from_spec(spec_path=spec, out_dir=root / "out")

            for bad_crop in ([-0.1, 0.0, 0.5, 0.5], [0.5, 0.0, 0.5, 0.5], [0.0, 0.0, 1.2, 1.0], [0.1, 0.2]):
                with self.assertRaises(ValueError):
                    train_lora.validate_normalized_crop(bad_crop)

            # TSV path escape in explicit image column is rejected.
            panels_dir = root / "panels"
            panels_dir.mkdir()
            tsv = root / "escape.tsv"
            tsv.write_text("panel_id\timage\tcontinuity\nP1\t../img.png\tscene\n", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "escapes"):
                train_lora.prepare_from_tsv(
                    panels_tsv=tsv,
                    panels_dir=panels_dir,
                    out_dir=root / "out_esc",
                    trigger="tok",
                )

    def test_extract_checkpoints_rejects_zip_slip_and_writes_sha256_receipt(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            run_dir = root / "run"
            run_dir.mkdir(parents=True)
            ckpt_dir = run_dir / "training/checkpoints"
            adapter_bytes = b"safetensors-adapter-step-100"
            optimizer_bytes = b"optimizer-state-ignored"

            (run_dir / "dataset_manifest.json").write_text(
                json.dumps({"trigger": "mists_ink"}), encoding="utf-8"
            )
            _make_zip(
                ckpt_dir / "0000100_checkpoint.zip",
                {
                    "checkpoint.json": json.dumps(
                        {"files": {"lora_adapter": "0000100_adapter.safetensors"}}
                    ).encode("utf-8"),
                    "0000100_adapter.safetensors": adapter_bytes,
                    "0000100_optimizer.safetensors": optimizer_bytes,
                },
            )

            receipt = train_lora.extract_checkpoints(run_dir)
            out_lora = run_dir / "loras/mists_ink_step100.safetensors"
            self.assertTrue(out_lora.is_file())
            self.assertEqual(out_lora.read_bytes(), adapter_bytes)
            expected_sha = hashlib.sha256(adapter_bytes).hexdigest()
            self.assertEqual(receipt["loras"][0]["sha256"], expected_sha)
            self.assertEqual(receipt["loras"][0]["step"], 100)
            receipt_file = run_dir / "lora_receipt.json"
            self.assertTrue(receipt_file.is_file())
            self.assertEqual(
                json.loads(receipt_file.read_text(encoding="utf-8"))["loras"][0]["sha256"],
                expected_sha,
            )

            # Malicious zips (traversal, absolute, Windows drive, symlink) must fail cleanly.
            for label, bad_entries, bad_symlinks in (
                ("traversal", {"../../evil.safetensors": b"x"}, None),
                ("absolute", {"/tmp/evil.safetensors": b"x"}, None),
                ("windows", {"C:\\evil.safetensors": b"x"}, None),
                ("symlink", {"0000200_adapter.safetensors": b"x"}, {"evil_link": "/etc/passwd"}),
            ):
                bad_run = root / f"bad_{label}"
                _make_zip(
                    bad_run / "checkpoints/0000200_checkpoint.zip",
                    bad_entries,
                    symlinks=bad_symlinks,
                )
                with self.assertRaises(ValueError):
                    train_lora.extract_checkpoints(bad_run, trigger="tok")
                self.assertFalse((bad_run / "lora_receipt.json").exists())

    def test_cli_prepare_only_extract_only_and_train(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            img = root / "panel.png"
            img.write_bytes(_make_png(400, 400))
            spec = root / "spec.json"
            spec.write_text(
                json.dumps(
                    {
                        "trigger": "ru_char",
                        "items": [{"name": "ru_01", "source": "panel.png", "caption": "portrait"}],
                    }
                ),
                encoding="utf-8",
            )
            out_dir = root / "cli_run"

            buf = io.StringIO()
            with (
                patch.object(train_lora.subprocess, "run") as mock_run,
                redirect_stdout(buf),
            ):
                code = train_lora.cli(
                    ["--prepare-only", "--spec", str(spec), "--out", str(out_dir)]
                )
            self.assertEqual(code, 0)
            mock_run.assert_not_called()
            self.assertTrue((out_dir / "train.json").is_file())

            fake_bin = root / "mflux-train"
            fake_bin.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
            fake_bin.chmod(0o755)

            seen_cmds: list[tuple[list[str], dict[str, str]]] = []

            def fake_train_run(cmd, *args, **kwargs):
                seen_cmds.append(([str(c) for c in cmd], dict(kwargs.get("env") or {})))
                return subprocess.CompletedProcess(cmd, 0)

            train_buf = io.StringIO()
            with (
                patch.dict(
                    os.environ,
                    {"HF_TOKEN": "hf-secret", "AWS_ACCESS_KEY_ID": "aws-secret", "COMIC_ASSET_KEY": "ca"},
                ),
                patch.object(train_lora.subprocess, "run", side_effect=fake_train_run),
                redirect_stdout(train_buf),
            ):
                code2 = train_lora.cli(
                    [
                        "--train",
                        "--spec",
                        str(spec),
                        "--out",
                        str(out_dir),
                        "--mflux-bin",
                        str(fake_bin),
                        "--cache-limit-gb",
                        "6.0",
                    ]
                )
            self.assertEqual(code2, 0)
            self.assertEqual(len(seen_cmds), 1)
            cmd, child_env = seen_cmds[0]
            self.assertEqual(
                cmd,
                [
                    str(fake_bin.resolve()),
                    "--config",
                    str((out_dir / "train.json").resolve()),
                    "--low-ram",
                    "--mlx-cache-limit-gb",
                    "6.0",
                ],
            )
            self.assertNotIn("HF_TOKEN", child_env)
            self.assertNotIn("AWS_ACCESS_KEY_ID", child_env)
            self.assertNotIn("COMIC_ASSET_KEY", child_env)

            # Create checkpoint zip and test --extract-only CLI.
            lora_bytes = b"trained-lora-weights"
            _make_zip(
                out_dir / "training/checkpoints/0000050_checkpoint.zip",
                {"0000050_adapter.safetensors": lora_bytes},
            )
            ext_buf = io.StringIO()
            with redirect_stdout(ext_buf):
                code3 = train_lora.cli(["--extract-only", str(out_dir)])
            self.assertEqual(code3, 0)
            ext_payload = json.loads(ext_buf.getvalue())
            self.assertEqual(
                ext_payload["loras"][0]["filename"],
                "ru_char_step50.safetensors",
            )
            self.assertEqual(
                ext_payload["loras"][0]["sha256"],
                hashlib.sha256(lora_bytes).hexdigest(),
            )

    def test_run_training_resolves_mflux_bin_from_runtime_root(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            mflux_home = root / "mflux-home"
            mflux_bin = mflux_home / "venv/bin/mflux-train"
            mflux_bin.parent.mkdir(parents=True)
            mflux_bin.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
            mflux_bin.chmod(0o755)

            run_dir = root / "run"
            run_dir.mkdir()
            train_json = run_dir / "train.json"
            train_json.write_text("{}", encoding="utf-8")

            seen: list[list[str]] = []

            def fake_run(cmd, *args, **kwargs):
                seen.append([str(c) for c in cmd])
                return subprocess.CompletedProcess(cmd, 0)

            with patch.object(train_lora.subprocess, "run", side_effect=fake_run):
                res = train_lora.run_training(
                    train_config=train_json,
                    mflux_root=mflux_home,
                )
            self.assertEqual(Path(res["mflux_bin"]), mflux_bin.resolve())
            self.assertEqual(seen[0][0], str(mflux_bin.resolve()))

    def test_default_targets_propagates_manifest_value_error(self):
        with TemporaryDirectory() as tmp:
            bad_manifest = Path(tmp) / "mflux.json"
            bad_manifest.write_text(
                json.dumps(
                    {
                        "schema_version": 1,
                        "python_min": "3.12",
                        "venv_packages": {"mflux": "0.25.0"},
                        "default_model": {
                            "id": "z-image-turbo-q8",
                            "model": "z-image-turbo",
                            "repo": "mflux-community/z-image-turbo-mflux-q8",
                            "license": "Apache-2.0",
                            "quantize": None,
                            "guidance": 0.0,
                            "default_steps": 9,
                            "bake_lora": True,
                        },
                        "default_lora_targets": [
                            {
                                "module_path": "layers.{block}.attention.to_q",
                                "blocks": {"start": 0, "end": 30},
                                "rank": 16,
                                "alpha": 16.0,
                            }
                        ],
                    }
                ),
                encoding="utf-8",
            )
            runtime_mflux = train_lora._import_runtime_mflux()
            with patch.object(runtime_mflux, "manifest_path", return_value=bad_manifest):
                with self.assertRaisesRegex(ValueError, "bake_lora"):
                    train_lora._default_targets(rank=16, alpha=16.0)

            missing_manifest = Path(tmp) / "missing.json"
            with patch.object(runtime_mflux, "manifest_path", return_value=missing_manifest):
                targets = train_lora._default_targets(rank=8, alpha=16.0)
                self.assertEqual(len(targets), 4)
                self.assertEqual(targets[0]["rank"], 8)

    def test_tsv_fallback_symlink_escape_rejected(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            outside = root / "outside.png"
            outside.write_bytes(_make_png(512, 512))
            panels_dir = root / "panels"
            (panels_dir / "P01").mkdir(parents=True)
            (panels_dir / "P01/clean.png").symlink_to(outside)

            tsv = root / "panels.tsv"
            tsv.write_text("panel_id\tcontinuity\nP01\tscene\n", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "escapes panels_dir"):
                train_lora.prepare_from_tsv(
                    panels_tsv=tsv,
                    panels_dir=panels_dir,
                    out_dir=root / "out",
                    trigger="tok",
                )

    def test_extract_checkpoints_duplicate_step_collision_writes_nothing(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            run_dir = root / "run"
            ckpt_dir = run_dir / "training/checkpoints"
            _make_zip(
                ckpt_dir / "0000100_checkpoint.zip",
                {"0000100_adapter.safetensors": b"a"},
            )
            _make_zip(
                ckpt_dir / "step_100_alt.zip",
                {"0000100_adapter.safetensors": b"b"},
            )
            with self.assertRaisesRegex(ValueError, "Duplicate extracted LoRA step"):
                train_lora.extract_checkpoints(run_dir, trigger="tok")
            self.assertFalse((run_dir / "loras").exists())
            self.assertFalse((run_dir / "lora_receipt.json").exists())

            # Non-dict checkpoint.json is rejected.
            bad_json_run = root / "bad_ckpt_json"
            _make_zip(
                bad_json_run / "checkpoints/0000050_checkpoint.zip",
                {
                    "checkpoint.json": b"[]",
                    "0000050_adapter.safetensors": b"x",
                },
            )
            with self.assertRaisesRegex(ValueError, "JSON object"):
                train_lora.extract_checkpoints(bad_json_run, trigger="tok")

    def test_run_training_honors_spec_low_ram_false_and_cache_limit_without_cli_override(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            img = root / "panel.png"
            img.write_bytes(_make_png(400, 400))
            spec = root / "spec.json"
            spec.write_text(
                json.dumps(
                    {
                        "trigger": "ru_char",
                        "low_ram": False,
                        "cache_limit_gb": 8.5,
                        "items": [{"name": "ru_01", "source": "panel.png", "caption": "portrait"}],
                    }
                ),
                encoding="utf-8",
            )
            fake_bin = root / "mflux-train"
            fake_bin.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
            fake_bin.chmod(0o755)
            out_dir = root / "out"

            cmds: list[list[str]] = []

            def fake_run(cmd, *args, **kwargs):
                cmds.append([str(c) for c in cmd])
                return subprocess.CompletedProcess(cmd, 0)

            with (
                patch.object(train_lora.subprocess, "run", side_effect=fake_run),
                redirect_stdout(io.StringIO()),
            ):
                code = train_lora.cli(
                    [
                        "--train",
                        "--spec",
                        str(spec),
                        "--out",
                        str(out_dir),
                        "--mflux-bin",
                        str(fake_bin),
                    ]
                )
            self.assertEqual(code, 0)
            self.assertNotIn("--low-ram", cmds[0])
            self.assertIn("--mlx-cache-limit-gb", cmds[0])
            idx = cmds[0].index("--mlx-cache-limit-gb")
            self.assertEqual(cmds[0][idx + 1], "8.5")

            # CLI --cache-limit-gb overrides spec's cache_limit_gb.
            with (
                patch.object(train_lora.subprocess, "run", side_effect=fake_run),
                redirect_stdout(io.StringIO()),
            ):
                train_lora.cli(
                    [
                        "--train",
                        "--spec",
                        str(spec),
                        "--out",
                        str(out_dir),
                        "--mflux-bin",
                        str(fake_bin),
                        "--cache-limit-gb",
                        "4.0",
                    ]
                )
            idx2 = cmds[1].index("--mlx-cache-limit-gb")
            self.assertEqual(cmds[1][idx2 + 1], "4.0")

    def test_rerun_prunes_stale_dataset_files_casefold_duplicates_and_rgb_convert(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            p1 = root / "p1.png"
            p2 = root / "p2.png"
            p1.write_bytes(_make_png(400, 400))
            p2.write_bytes(_make_png(400, 400))

            spec1 = root / "spec1.json"
            spec1.write_text(
                json.dumps(
                    {
                        "trigger": "tok",
                        "items": [
                            {"name": "Hero_One", "source": "p1.png", "caption": "a"},
                            {"name": "Old_Drop", "source": "p2.png", "caption": "b"},
                        ],
                    }
                ),
                encoding="utf-8",
            )
            out_dir = root / "out"
            train_lora.prepare_from_spec(spec_path=spec1, out_dir=out_dir)
            self.assertTrue((out_dir / "dataset/Old_Drop.png").is_file())
            self.assertTrue((out_dir / "dataset/Old_Drop.txt").is_file())

            # Rerun without Old_Drop prunes stale files.
            spec2 = root / "spec2.json"
            spec2.write_text(
                json.dumps(
                    {
                        "trigger": "tok",
                        "items": [{"name": "Hero_One", "source": "p1.png", "caption": "a"}],
                    }
                ),
                encoding="utf-8",
            )
            train_lora.prepare_from_spec(spec_path=spec2, out_dir=out_dir)
            self.assertFalse((out_dir / "dataset/Old_Drop.png").exists())
            self.assertFalse((out_dir / "dataset/Old_Drop.txt").exists())
            self.assertTrue((out_dir / "dataset/Hero_One.png").is_file())
            self.assertTrue((out_dir / "dataset/preview.txt").is_file())

            # Casefold duplicate item names rejected.
            spec_dup = root / "spec_dup.json"
            spec_dup.write_text(
                json.dumps(
                    {
                        "trigger": "tok",
                        "items": [
                            {"name": "Hero", "source": "p1.png", "caption": "a"},
                            {"name": "hero", "source": "p2.png", "caption": "b"},
                        ],
                    }
                ),
                encoding="utf-8",
            )
            with self.assertRaisesRegex(ValueError, "duplicate item name"):
                train_lora.prepare_from_spec(spec_path=spec_dup, out_dir=root / "out_dup")

            # Non-PNG RGBA image is converted to RGB before saving.
            jpg_src = root / "photo.jpg"
            jpg_src.write_bytes(b"fake-jpg")
            converted_modes: list[str] = []

            class FakeRgbaImage:
                width = 400
                height = 400
                mode = "RGBA"

                def __enter__(self):
                    return self

                def __exit__(self, *args):
                    return None

                def convert(self, mode: str):
                    converted_modes.append(mode)
                    out = FakeRgbaImage()
                    out.mode = mode
                    return out

                def save(self, target: Path, format: str = "PNG") -> None:
                    Path(target).write_bytes(_make_png(400, 400))

            fake_image_mod = types.ModuleType("PIL.Image")
            fake_image_mod.open = lambda path: FakeRgbaImage()  # type: ignore[attr-defined]
            fake_pil_pkg = types.ModuleType("PIL")
            fake_pil_pkg.Image = fake_image_mod  # type: ignore[attr-defined]
            with patch.dict(sys.modules, {"PIL": fake_pil_pkg, "PIL.Image": fake_image_mod}):
                w, h = train_lora._write_dataset_image(jpg_src, root / "converted.png")
            self.assertEqual((w, h), (400, 400))
            self.assertEqual(converted_modes, ["RGB"])


if __name__ == "__main__":
    unittest.main()
