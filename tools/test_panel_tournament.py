from __future__ import annotations

from contextlib import redirect_stdout
import importlib.util
import io
import json
import os
from pathlib import Path
import struct
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
import zlib

import compile_panel_spec
import panel_tournament


def _make_png(width: int, height: int, rgb: tuple[int, int, int] = (0x11, 0x22, 0x33)) -> bytes:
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


def _write_panel_fixture(root: Path) -> tuple[Path, Path]:
    passes_dir = root / "passes"
    passes_dir.mkdir(parents=True, exist_ok=True)
    png = _make_png(64, 64)
    (passes_dir / "lit.png").write_bytes(png)
    (passes_dir / "lineart.png").write_bytes(png)
    (passes_dir / "mask_Iris.png").write_bytes(png)
    (passes_dir / "prop_dagger.png").write_bytes(png)

    passes_manifest = {
        "width": 64,
        "height": 64,
        "lit": "lit.png",
        "lineart": "lineart.png",
        "masks": {"Iris": "mask_Iris.png"},
        "prop_masks": {"dagger": "prop_dagger.png"},
        "actors": {
            "Iris": {
                "camera_azimuth_deg": 25.0,
                "head_bbox": [16, 8, 48, 40],
            }
        },
        "prop_bboxes": {"dagger": [20, 32, 44, 56]},
    }
    manifest_path = passes_dir / "passes.json"
    manifest_path.write_text(json.dumps(passes_manifest, indent=2), encoding="utf-8")

    shot_spec = {
        "panel_id": "S02-004",
        "scene_setting": "misty cobbled alley at dusk",
        "actors": [{"name": "Iris", "hood_state": "lowered"}],
        "props": [{"name": "dagger", "prompt": "etched silver dagger hilt"}],
    }
    profiles = {
        "Iris": {
            "appearance": "sharp grey eyes",
            "hair": "braided chestnut hair",
            "wardrobe": "slate ranger cloak",
            "asymmetric_props": [
                {"side": "R", "text": "scar across {side} brow", "pass_scope": "pass2"}
            ],
        }
    }
    ink_spec, invariants = compile_panel_spec.compile_panel(
        shot_spec,
        profiles,
        manifest_path,
    )
    # Use a relative passes_manifest path to verify run_tournament normalizes paths for seed copies.
    ink_spec["passes_manifest"] = os.path.relpath(manifest_path, root)
    spec_path = root / "panel_ink.json"
    invariants_path = root / "invariants.json"
    spec_path.write_text(json.dumps(ink_spec, indent=2), encoding="utf-8")
    invariants_path.write_text(json.dumps(invariants, indent=2), encoding="utf-8")
    return spec_path, invariants_path


def _sample_invariants() -> tuple[panel_tournament.InvariantCheck, ...]:
    return (
        panel_tournament.InvariantCheck(
            id="prop_side:Iris:0",
            category="prop_side",
            description="Scar on viewer's left brow",
            expected="viewer's left",
            critical=True,
            actor="Iris",
        ),
        panel_tournament.InvariantCheck(
            id="no_extra_limbs",
            category="anatomy",
            description="Zero extra hands",
            expected=True,
            critical=True,
        ),
        panel_tournament.InvariantCheck(
            id="mood_highlight",
            category="style",
            description="Warm amber rim highlight",
            expected=True,
            critical=False,
        ),
    )


class PanelTournamentTests(unittest.TestCase):
    def test_importable_without_bpy_mflux_pil_or_numpy(self):
        spec = importlib.util.spec_from_file_location(
            "_panel_tournament_isolated", panel_tournament.__file__
        )
        assert spec is not None and spec.loader is not None
        isolated = importlib.util.module_from_spec(spec)
        with patch.dict(
            sys.modules,
            {
                spec.name: isolated,
                "bpy": None,
                "mflux": None,
                "PIL": None,
                "PIL.Image": None,
                "numpy": None,
            },
        ):
            spec.loader.exec_module(isolated)
        self.assertEqual(isolated.parse_seeds("42,101,202"), (42, 101, 202))

    def test_parse_seeds_validation(self):
        self.assertEqual(panel_tournament.parse_seeds("42, 101, 202"), (42, 101, 202))
        self.assertEqual(panel_tournament.parse_seeds([0, 7, 99]), (0, 7, 99))
        for bad in ("", "   ", "42,,101", "-1,42", "42,42", "42.5", "abc", [], [True], [-1], [5, 5], b"42"):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    panel_tournament.parse_seeds(bad)  # type: ignore[arg-type]

    def test_load_invariants_valid_and_invalid(self):
        raw = {
            "schema_version": 1,
            "panel_id": "S01-002",
            "checks": [
                {
                    "id": "no_extra_limbs",
                    "category": "anatomy",
                    "description": "Zero extra hands",
                    "expected": True,
                    "critical": True,
                    "actor": None,
                },
                {
                    "id": "hood_state:Iris",
                    "category": "hood_state",
                    "description": "Hood raised",
                    "expected": "raised",
                    "actor": "Iris",
                },
            ],
        }
        panel_id, checks = panel_tournament.load_invariants(raw)
        self.assertEqual(panel_id, "S01-002")
        self.assertEqual(len(checks), 2)
        self.assertTrue(checks[1].critical)
        self.assertEqual(checks[1].actor, "Iris")

        invalid_payloads = [
            {**raw, "schema_version": 2},
            {**raw, "schema_version": True},
            {**raw, "panel_id": "  "},
            {**raw, "checks": []},
            {
                **raw,
                "checks": [
                    raw["checks"][0],
                    {**raw["checks"][0]},
                ],
            },
            {
                **raw,
                "checks": [{**raw["checks"][0], "critical": "yes"}],
            },
            {
                **raw,
                "checks": [{k: v for k, v in raw["checks"][0].items() if k != "expected"}],
            },
        ]
        for bad in invalid_payloads:
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    panel_tournament.load_invariants(bad)

    def test_build_seed_specs_immutability_and_deterministic_seeds(self):
        base = {
            "schema_version": 1,
            "pass1": {"prompt": "alley", "seed": 1, "image_strength": 0.16, "steps": 9},
            "actors": [
                {"name": "Iris", "prompt": "iris", "seed": 1},
                {"name": "Bram", "prompt": "bram", "seed": 2},
            ],
            "props": [
                {"name": "dagger", "prompt": "dagger", "seed": 3},
                {"name": "lantern", "prompt": "lantern", "seed": 4},
            ],
        }
        snapshot = json.dumps(base, sort_keys=True)
        built = panel_tournament.build_seed_specs(base, [42, 101])
        self.assertEqual(json.dumps(base, sort_keys=True), snapshot)
        self.assertEqual([seed for seed, _ in built], [42, 101])

        _, spec42 = built[0]
        _, spec101 = built[1]
        self.assertEqual(spec42["pass1"]["seed"], 42)
        self.assertEqual([a["seed"] for a in spec42["actors"]], [42, 43])
        self.assertEqual([p["seed"] for p in spec42["props"]], [142, 143])
        self.assertEqual(spec101["pass1"]["seed"], 101)
        self.assertEqual([a["seed"] for a in spec101["actors"]], [101, 102])
        self.assertEqual([p["seed"] for p in spec101["props"]], [201, 202])

    def test_score_candidate_strict_bool_and_missing_checks(self):
        invs = _sample_invariants()
        judgment = panel_tournament.score_candidate(
            42,
            Path("seed_42/final_composite.png"),
            invs,
            {
                "checks": {
                    "prop_side:Iris:0": True,
                    # Non-bool truthy value must count as False!
                    "no_extra_limbs": 1,
                    # mood_highlight omitted -> counts as False!
                },
                "notes": "non-bool extra limbs",
            },
        )
        self.assertFalse(judgment.passed_critical)
        self.assertEqual(judgment.critical_passed, 1)
        self.assertEqual(judgment.critical_total, 2)
        self.assertEqual(judgment.failed_critical, ("no_extra_limbs",))
        self.assertEqual(judgment.failed_non_critical, ("mood_highlight",))
        self.assertEqual(judgment.checks["no_extra_limbs"], False)
        self.assertEqual(judgment.checks["mood_highlight"], False)
        self.assertEqual(judgment.score, 0.3333)

        passing = panel_tournament.score_candidate(
            101,
            Path("seed_101/final_composite.png"),
            invs,
            {
                "checks": {
                    "prop_side:Iris:0": True,
                    "no_extra_limbs": True,
                    "mood_highlight": False,
                }
            },
        )
        self.assertTrue(passing.passed_critical)
        self.assertEqual(passing.failed_critical, ())
        self.assertEqual(passing.failed_non_critical, ("mood_highlight",))
        self.assertEqual(passing.score, 0.6667)

    def test_select_winner_scenarios_and_deterministic_tiebreak(self):
        invs = _sample_invariants()
        # Case 1: pass_on_shot_1=True, higher-scoring later seed wins while pass_on_shot_1 stays True
        c42_ok = panel_tournament.score_candidate(
            42,
            Path("seed_42.png"),
            invs,
            {"checks": {"prop_side:Iris:0": True, "no_extra_limbs": True, "mood_highlight": False}},
        )
        c101_perfect = panel_tournament.score_candidate(
            101,
            Path("seed_101.png"),
            invs,
            {"checks": {"prop_side:Iris:0": True, "no_extra_limbs": True, "mood_highlight": True}},
        )
        c202_perfect = panel_tournament.score_candidate(
            202,
            Path("seed_202.png"),
            invs,
            {"checks": {"prop_side:Iris:0": True, "no_extra_limbs": True, "mood_highlight": True}},
        )
        res1 = panel_tournament.select_winner("P01", [c42_ok, c101_perfect, c202_perfect])
        self.assertTrue(res1.pass_on_shot_1)
        self.assertTrue(res1.pass_within_n_seeds)
        self.assertFalse(res1.human_intervention_needed)
        self.assertEqual(res1.winning_seed, 101)  # Tie with 202 broken by earliest order
        self.assertEqual(res1.winner_path, Path("seed_101.png"))
        self.assertEqual(res1.best_score, 1.0)
        self.assertEqual(res1.failed_invariants, ())

        # Case 2: pass_on_shot_1=False & pass_within_n_seeds=True
        c42_fail = panel_tournament.score_candidate(
            42,
            Path("seed_42.png"),
            invs,
            {"checks": {"prop_side:Iris:0": False, "no_extra_limbs": True, "mood_highlight": True}},
        )
        c101_ok = panel_tournament.score_candidate(
            101,
            Path("seed_101.png"),
            invs,
            {"checks": {"prop_side:Iris:0": True, "no_extra_limbs": True, "mood_highlight": False}},
        )
        res2 = panel_tournament.select_winner("P02", [c42_fail, c101_ok])
        self.assertFalse(res2.pass_on_shot_1)
        self.assertTrue(res2.pass_within_n_seeds)
        self.assertFalse(res2.human_intervention_needed)
        self.assertEqual(res2.winning_seed, 101)
        self.assertEqual(res2.failed_invariants, ("mood_highlight",))

        # Case 3: all fail -> human_intervention_needed=True, failed_invariants from highest-scoring candidate
        c101_worse = panel_tournament.score_candidate(
            101,
            Path("seed_101.png"),
            invs,
            {"checks": {"prop_side:Iris:0": False, "no_extra_limbs": False, "mood_highlight": False}},
        )
        res3 = panel_tournament.select_winner("P03", [c101_worse, c42_fail])
        self.assertFalse(res3.pass_on_shot_1)
        self.assertFalse(res3.pass_within_n_seeds)
        self.assertTrue(res3.human_intervention_needed)
        self.assertIsNone(res3.winning_seed)
        self.assertIsNone(res3.winner_path)
        self.assertEqual(res3.best_score, c42_fail.score)
        self.assertEqual(res3.failed_invariants, ("prop_side:Iris:0",))
        payload = res3.to_dict()
        self.assertIsNone(payload["winner_path"])
        self.assertEqual(payload["failed_invariants"], ["prop_side:Iris:0"])

    def test_craft_and_core_identity_failures_block_tournament_pass(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            passes_dir = root / "passes"
            passes_dir.mkdir()
            (passes_dir / "lit.png").write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 20)
            (passes_dir / "lineart.png").write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 20)
            (passes_dir / "mask_Krustus.png").write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 20)
            passes_path = passes_dir / "passes.json"
            passes_path.write_text(
                json.dumps(
                    {
                        "lit": "lit.png",
                        "lineart": "lineart.png",
                        "width": 64,
                        "height": 64,
                        "masks": {"Krustus": "mask_Krustus.png"},
                        "actors": {"Krustus": {"camera_azimuth_deg": 0.0}},
                    }
                ),
                encoding="utf-8",
            )
            _, raw_inv = compile_panel_spec.compile_panel(
                {"panel_id": "S02-gk-check", "actors": [{"name": "Krustus"}]},
                {"Krustus": {"trigger": "elder_char", "appearance": "elder monk", "wardrobe": "rust mantle"}},
                passes_path,
                identity_catalog={"Krustus": {"traits": {"face": {"value": "warm elder"}, "wardrobe": {"value": "patched"}}}},
            )
            _, invs = panel_tournament.load_invariants(raw_inv)
            base_checks = {c.id: True for c in invs}
            for fail_id in (
                "comic_ink_finish",
                "clean_hands_and_pose",
                "skin_tone_and_expression",
                "identity_trait:Krustus:face",
                "identity_trait:Krustus:wardrobe",
            ):
                with self.subTest(fail_id=fail_id):
                    obs = {"checks": {**base_checks, fail_id: False}}
                    judgment = panel_tournament.score_candidate(202, root / "cand.png", invs, obs)
                    self.assertFalse(judgment.passed_critical)
                    self.assertIn(fail_id, judgment.failed_critical)
                    res = panel_tournament.select_winner("S02-gk-check", [judgment])
                    self.assertFalse(res.pass_within_n_seeds)
                    self.assertTrue(res.human_intervention_needed)

    def test_append_and_summarize_benchmark_tsv_round_trip(self):
        invs = _sample_invariants()
        c_pass_all = panel_tournament.score_candidate(
            42,
            Path("a.png"),
            invs,
            {"checks": {"prop_side:Iris:0": True, "no_extra_limbs": True, "mood_highlight": True}},
        )
        c_pass_crit = panel_tournament.score_candidate(
            101,
            Path("b.png"),
            invs,
            {"checks": {"prop_side:Iris:0": True, "no_extra_limbs": True, "mood_highlight": False}},
        )
        c_fail_crit = panel_tournament.score_candidate(
            42,
            Path("c.png"),
            invs,
            {"checks": {"prop_side:Iris:0": False, "no_extra_limbs": True, "mood_highlight": True}},
        )

        r1 = panel_tournament.select_winner("S01-001\tbad\n", [c_pass_all])
        r2 = panel_tournament.select_winner("S01-002", [c_fail_crit, c_pass_crit])
        r3 = panel_tournament.select_winner("S01-003", [c_fail_crit])

        with TemporaryDirectory() as tmp:
            tsv_path = Path(tmp) / "golden.tsv"
            panel_tournament.append_benchmark_tsv(
                tsv_path, r1, git_sha="abc123\t", model_tag="e5\nv1", ts="2026-12-22T00:00:00Z"
            )
            panel_tournament.append_benchmark_tsv(
                tsv_path, r2, git_sha="abc123", model_tag="e5", ts="2026-12-22T00:01:00Z"
            )
            panel_tournament.append_benchmark_tsv(
                tsv_path, r3, git_sha="abc123", model_tag="e5", ts="2026-12-22T00:02:00Z"
            )

            lines = tsv_path.read_text(encoding="utf-8").splitlines()
            self.assertEqual(len(lines), 4)
            self.assertEqual(tuple(lines[0].split("\t")), panel_tournament.BENCHMARK_COLUMNS)
            self.assertEqual(lines[1].split("\t")[1], "S01-001 bad")

            summary = panel_tournament.summarize_benchmark_tsv(tsv_path)
            self.assertEqual(summary["total_panels"], 3)
            self.assertEqual(summary["pass_on_shot_1_count"], 1)
            self.assertEqual(summary["pass_on_shot_1_rate"], 0.3333)
            self.assertEqual(summary["pass_within_n_seeds_count"], 2)
            self.assertEqual(summary["pass_within_n_seeds_rate"], 0.6667)
            self.assertEqual(summary["human_intervention_count"], 1)
            self.assertEqual(summary["human_intervention_rate"], 0.3333)
            self.assertEqual(summary["mean_best_score"], 0.7778)
            self.assertEqual(
                summary["invariant_failure_counts"],
                {"mood_highlight": 1, "prop_side:Iris:0": 1},
            )

            bad_tsv = Path(tmp) / "bad.tsv"
            bad_tsv.write_text("wrong\theader\n", encoding="utf-8")
            with self.assertRaises(ValueError):
                panel_tournament.append_benchmark_tsv(bad_tsv, r1)
            with self.assertRaises(ValueError):
                panel_tournament.summarize_benchmark_tsv(bad_tsv)

    def test_dry_run_writes_normalized_seed_specs(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            spec_path, invariants_path = _write_panel_fixture(root / "panel")
            portrait = spec_path.parent / "portrait.safetensors"
            portrait.write_bytes(b"ink")
            source = json.loads(spec_path.read_text())
            source["actors"][0]["style_lora_path"] = portrait.name
            spec_path.write_text(json.dumps(source))
            out_dir = root / "tournament_out"
            plan = panel_tournament.run_tournament(
                spec_path,
                invariants_path,
                out_dir,
                seeds="42,101",
                dry_run=True,
            )
            assert isinstance(plan, dict)
            self.assertTrue(plan["dry_run"])
            self.assertEqual(plan["panel_id"], "S02-004")
            self.assertEqual(plan["seeds"], [42, 101])
            spec_42 = json.loads((out_dir / "seed_42" / "spec.json").read_text(encoding="utf-8"))
            spec_101 = json.loads((out_dir / "seed_101" / "spec.json").read_text(encoding="utf-8"))
            self.assertEqual(spec_42["pass1"]["seed"], 42)
            self.assertEqual(spec_42["actors"][0]["seed"], 42)
            self.assertEqual(spec_42["props"][0]["seed"], 142)
            self.assertEqual(spec_101["pass1"]["seed"], 101)
            self.assertEqual(spec_101["actors"][0]["seed"], 101)
            self.assertEqual(spec_101["props"][0]["seed"], 201)
            self.assertTrue(Path(spec_42["passes_manifest"]).is_absolute())
            for spec in (spec_42, spec_101):
                self.assertEqual(spec["actors"][0]["style_lora_path"], str(portrait.resolve()))

    def test_idempotent_skip_render_and_pluggable_judge_cmd_subprocess(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            spec_path, invariants_path = _write_panel_fixture(root / "panel")
            out_dir = root / "out"
            tsv_path = root / "benchmark.tsv"

            # Pre-seed seed_42 composite to prove idempotent skip of already-rendered seed.
            pre_png = _make_png(64, 64, rgb=(0x42, 0x42, 0x42))
            seed42_dir = out_dir / "seed_42"
            seed42_dir.mkdir(parents=True, exist_ok=True)
            (seed42_dir / "final_composite.png").write_bytes(pre_png)

            render_log = root / "rendered_seeds.txt"
            fake_ink = root / "fake_ink.py"
            fake_ink.write_text(
                "\n".join(
                    [
                        "import argparse, json, os, pathlib, sys",
                        "p = argparse.ArgumentParser()",
                        "p.add_argument('--spec', required=True)",
                        "p.add_argument('--out', required=True)",
                        "p.add_argument('--mflux-python', default=None)",
                        "a = p.parse_args()",
                        "for k in ('HF_TOKEN', 'HUGGING_FACE_HUB_TOKEN', 'COMIC_ASSET_KEY', 'AWS_SECRET_ACCESS_KEY'):",
                        "    assert k not in os.environ, f'leaked {k}'",
                        "spec = json.loads(pathlib.Path(a.spec).read_text())",
                        "seed = spec['pass1']['seed']",
                        f"with open({str(render_log)!r}, 'a') as f: f.write(f'{{seed}}\\n')",
                        "out = pathlib.Path(a.out)",
                        "out.mkdir(parents=True, exist_ok=True)",
                        "if seed == 101:",
                        f"    (out / 'final_composite.png').write_bytes({ _make_png(64, 64, rgb=(0xAA, 0xBB, 0xCC)) !r})",
                        "else:",
                        f"    (out / 'final_composite.png').write_bytes({ _make_png(64, 64, rgb=(0x10, 0x20, 0x30)) !r})",
                    ]
                ),
                encoding="utf-8",
            )

            fake_judge = root / "fake_judge.py"
            fake_judge.write_text(
                "\n".join(
                    [
                        "import argparse, json, os, pathlib",
                        "p = argparse.ArgumentParser()",
                        "p.add_argument('--image', required=True)",
                        "p.add_argument('--invariants', required=True)",
                        "p.add_argument('--out', required=True)",
                        "a = p.parse_args()",
                        "for k in ('HF_TOKEN', 'HUGGING_FACE_HUB_TOKEN', 'COMIC_ASSET_KEY', 'AWS_SECRET_ACCESS_KEY'):",
                        "    assert k not in os.environ, f'leaked {k}'",
                        "inv = json.loads(pathlib.Path(a.invariants).read_text())",
                        "checks = {c['id']: True for c in inv['checks']}",
                        "if 'seed_42' in a.image:",
                        "    checks['no_extra_limbs'] = False",
                        "pathlib.Path(a.out).write_text(json.dumps({'checks': checks, 'notes': a.image}))",
                    ]
                ),
                encoding="utf-8",
            )

            injected_env = {
                **os.environ,
                "HF_TOKEN": "hf_secret",
                "HUGGING_FACE_HUB_TOKEN": "hf_hub_secret",
                "COMIC_ASSET_KEY": "asset_secret",
                "AWS_SECRET_ACCESS_KEY": "aws_secret",
            }
            buf_cli = io.StringIO()
            with (
                patch.dict(os.environ, injected_env, clear=True),
                patch.object(panel_tournament, "INK_PANEL_PATH", fake_ink),
                redirect_stdout(buf_cli),
            ):
                rc = panel_tournament.cli(
                    [
                        "--spec",
                        str(spec_path),
                        "--invariants",
                        str(invariants_path),
                        "--out",
                        str(out_dir),
                        "--seeds",
                        "42,101",
                        "--judge-cmd",
                        f"{sys.executable} -B {fake_judge}",
                        "--benchmark-tsv",
                        str(tsv_path),
                        "--git-sha",
                        "deadbeef",
                        "--model-tag",
                        "e5-zimage",
                    ]
                )
            self.assertEqual(rc, 0)
            # Only seed 101 was rendered; seed 42 was skipped because final_composite.png existed!
            self.assertEqual(render_log.read_text(encoding="utf-8").splitlines(), ["101"])
            # Seed 42 pre-existing bytes were untouched.
            self.assertEqual((seed42_dir / "final_composite.png").read_bytes(), pre_png)
            # Winner is seed 101.
            self.assertEqual(
                (out_dir / "winner.png").read_bytes(),
                (out_dir / "seed_101" / "final_composite.png").read_bytes(),
            )
            receipt = json.loads((out_dir / "tournament_receipt.json").read_text(encoding="utf-8"))
            self.assertFalse(receipt["pass_on_shot_1"])
            self.assertTrue(receipt["pass_within_n_seeds"])
            self.assertFalse(receipt["human_intervention_needed"])
            self.assertEqual(receipt["winning_seed"], 101)
            self.assertEqual(receipt["git_sha"], "deadbeef")

            # Re-run with skip_render=True and all-failing judgments_dir removes stale winner.png.
            judgments_dir = root / "fail_judgments"
            judgments_dir.mkdir()
            inv_data = json.loads(invariants_path.read_text(encoding="utf-8"))
            fail_checks = {c["id"]: False for c in inv_data["checks"]}
            for seed in (42, 101):
                (judgments_dir / f"seed_{seed}.json").write_text(
                    json.dumps({"checks": fail_checks}), encoding="utf-8"
                )
            res_fail = panel_tournament.run_tournament(
                spec_path,
                invariants_path,
                out_dir,
                seeds=[42, 101],
                judgments_dir=judgments_dir,
                benchmark_tsv=tsv_path,
                skip_render=True,
            )
            assert isinstance(res_fail, panel_tournament.TournamentResult)
            self.assertTrue(res_fail.human_intervention_needed)
            self.assertFalse((out_dir / "winner.png").exists())

            # --summarize-tsv --min-pass-rate pass (0.5 <= 0.5) and fail (0.8 > 0.5 -> exit 2).
            buf_pass = io.StringIO()
            with redirect_stdout(buf_pass):
                rc_pass = panel_tournament.cli(
                    ["--summarize-tsv", str(tsv_path), "--min-pass-rate", "0.5"]
                )
            self.assertEqual(rc_pass, 0)
            self.assertEqual(json.loads(buf_pass.getvalue())["total_panels"], 2)

            buf_fail = io.StringIO()
            with redirect_stdout(buf_fail):
                rc_fail = panel_tournament.cli(
                    ["--summarize-tsv", str(tsv_path), "--min-pass-rate", "0.8"]
                )
            self.assertEqual(rc_fail, 2)

    def test_stale_judgment_json_unlinked_before_judge_cmd(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            spec_path, invariants_path = _write_panel_fixture(root / "panel")
            out_dir = root / "out"
            seed42_dir = out_dir / "seed_42"
            seed42_dir.mkdir(parents=True, exist_ok=True)
            (seed42_dir / "final_composite.png").write_bytes(_make_png(64, 64))

            stale_judgment = seed42_dir / "judgment.json"
            inv_data = json.loads(invariants_path.read_text(encoding="utf-8"))
            stale_judgment.write_text(
                json.dumps({"checks": {c["id"]: True for c in inv_data["checks"]}}),
                encoding="utf-8",
            )

            noop_judge = root / "noop_judge.py"
            noop_judge.write_text(
                "\n".join(
                    [
                        "import argparse, pathlib",
                        "p = argparse.ArgumentParser()",
                        "p.add_argument('--image', required=True)",
                        "p.add_argument('--invariants', required=True)",
                        "p.add_argument('--out', required=True)",
                        "a = p.parse_args()",
                        "assert not pathlib.Path(a.out).exists(), 'stale judgment.json was not unlinked before judge_cmd'",
                    ]
                ),
                encoding="utf-8",
            )

            with self.assertRaisesRegex(ValueError, "Judge command did not produce judgment file"):
                panel_tournament.run_tournament(
                    spec_path,
                    invariants_path,
                    out_dir,
                    seeds=[42],
                    judge_argv=[sys.executable, "-B", str(noop_judge)],
                    skip_render=True,
                )
            self.assertFalse(stale_judgment.exists())


if __name__ == "__main__":
    unittest.main()
