from __future__ import annotations

import hashlib
import importlib
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import render_passes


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
