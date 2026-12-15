import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from comic import art
from scene_review import (
    ART,
    ROOT,
    board,
    check_pass,
    index,
    load,
    match_camera,
    plan,
    ready,
    rough_pixels,
    transition,
    verify_shot,
)
from test_script_review import approved_fixture

DEMO = ROOT / "Examples/Gate"


class SceneTest(unittest.TestCase):
    def setUp(self):
        self.a, self.b = (load(DEMO / f"Blocking/S01-{n}.json") for n in [115, 116])
        self.beat = {"id": "S01-116"}

    def test_small_blender_proofs_preserve_framing(self):
        self.assertEqual(rough_pixels([3000, 1500]), (640, 320))
        self.assertEqual(rough_pixels([900, 1800]), (320, 640))
        self.assertEqual(rough_pixels([510, 280]), (510, 280))

    def test_board(self):
        self.assertEqual(
            ready(DEMO, index(DEMO), "S01-116"),
            dict.fromkeys(["S01-115", "S01-116"], "gate-rat"),
        )

    def test_ready_identifies_the_supervisor_handoff_and_render(self):
        output = subprocess.check_output(
            [sys.executable, ROOT / "tools/comic.py", "ready", DEMO, "S01-116"],
            text=True,
        )
        approval = load(DEMO / "Scenes/gate-rat/review.json")
        self.assertIn(approval["takes"]["S01-116"], output)
        self.assertIn("The dodge supplies", output)
        self.assertIn(approval["script_supervisor"], output)
        self.assertIn(approval["handoff"], output)
        self.assertIn(str(DEMO / "Blocking/S01-116.png"), output)
        self.assertIn("Script Supervisor cleared", output)

    def test_shift(self):
        self.b["cast"]["Krustus"]["position"][0] += 0.2
        with self.assertRaisesRegex(ValueError, "locked"):
            transition(self.a, self.b, dict(self.beat, locked=True))

    def test_camera_match_allows_walk_and_swing_but_rejects_drift(self):
        anchor = "S01-115"
        beat = dict(self.beat, camera_match=anchor, callbacks={anchor: "Same posts?"})
        self.b["cast"]["Krustus"]["position"][0] += 0.2
        self.b["door_angle"] = 1.47
        match_camera({anchor: self.a}, self.b, beat)
        with self.assertRaisesRegex(ValueError, "earlier rendered"):
            match_camera({}, self.b, beat)
        with self.assertRaisesRegex(ValueError, "visual callback"):
            match_camera({anchor: self.a}, self.b, dict(beat, callbacks={}))
        for changed in (
            dict(self.b, set="Wrong"),
            dict(self.b, camera=dict(self.b["camera"], lens_mm=99)),
        ):
            with self.assertRaisesRegex(ValueError, "restore the set and camera"):
                match_camera({anchor: self.a}, changed, beat)

    def test_swap(self):
        self.b["cast"]["Krustus"]["position"][0] = -1.4
        with self.assertRaisesRegex(ValueError, "traded sides"):
            transition(self.a, self.b, self.beat)
        transition(self.a, self.b, dict(self.beat, reversal="He steps around her."))

    def test_hat(self):
        self.b["cast"]["Krustus"]["hat"]["socket"] = "Head"
        with self.assertRaisesRegex(ValueError, "transfer"):
            transition(self.a, self.b, self.beat)

    def test_source(self):
        self.a["master_sha256"] = "old"
        with self.assertRaisesRegex(ValueError, "model changed"):
            verify_shot("S01-115", self.a)

    def test_scarf(self):
        self.a["cast"]["Ru"] = {"scarf": "worn"}
        self.a["props"].append({"name": "Scarf flying"})
        with self.assertRaisesRegex(ValueError, "scarf"):
            verify_shot("S01-115", self.a)

    def test_pending(self):
        with self.assertRaisesRegex(ValueError, "pending"):
            check_pass({"digest": "x", "status": "pending"}, "x", [], "test")

    def test_script_supervisor_clearance_requires_review_handoff_and_moves(self):
        import shutil

        with tempfile.TemporaryDirectory() as folder:
            issue = Path(folder) / "gate"
            shutil.copytree(DEMO, issue)
            approved_fixture(issue)
            scene = issue / "Scenes/gate-rat"
            plan_path = scene / "plan.json"
            plan_data = load(plan_path)
            plan_data["references"] = ["panels.tsv"]
            plan_path.write_text(json.dumps(plan_data))
            (scene / "review.json").unlink()
            (scene / "board.jpg").unlink()
            board(issue, "gate-rat")
            report = load(scene / "review.json")
            self.assertEqual(report["status"], "pending")
            self.assertEqual(report["silent"], "")
            self.assertEqual(report["script_supervisor"], "")
            self.assertEqual(report["handoff"], "")
            review = load(DEMO / "Scenes/gate-rat/review.json")
            review["digest"] = report["digest"]
            path = scene / "review.json"
            for field in (
                "silent",
                "script_supervisor",
                "handoff",
                "environment",
                "director",
            ):
                with self.subTest(field=field):
                    path.write_text(json.dumps({**review, field: "pending"}))
                    with self.assertRaisesRegex(ValueError, field):
                        ready(issue, index(issue), "S01-116")
            review["moves"] = report["moves"]
            path.write_text(json.dumps(review))
            with self.assertRaisesRegex(ValueError, "Rat.*reason"):
                ready(issue, index(issue))
            review["moves"]["S01-116 prop Rat from S01-115"]["reason"] = (
                "The rat leaves Krustus’s hand."
            )
            path.write_text(json.dumps(review))
            self.assertIn("S01-116", ready(issue, index(issue)))

    def test_cannot_skip(self):
        with self.assertRaisesRegex(ValueError, "consecutive"):
            plan(DEMO, "test", ["S01-116", "S01-115"])

    def test_standalone(self):
        with tempfile.TemporaryDirectory() as folder:
            d = Path(folder)
            image, ref = d / "pose.png", d / "study.png"
            image.write_bytes(b"ink")
            ref.write_bytes(b"source")
            art(image, [ref])
            with self.assertRaisesRegex(ValueError, "incomplete"):
                art(image)
            report = d / "pose.png.review.json"
            data = load(report)
            data.update(
                status="pass",
                continuity="side view",
                hands="none",
                **dict.fromkeys(ART, "wide crop"),
            )
            report.write_text(json.dumps(data))
            self.assertIn("Reviewed", art(image))
            ref.write_bytes(b"new")
            with self.assertRaisesRegex(ValueError, "changed"):
                art(image)

    def test_revised_board_invalidates_review(self):
        from scene_review import check_pass

        report = load(DEMO / "Scenes/gate-rat/review.json")
        with self.assertRaisesRegex(ValueError, "changed"):
            check_pass(report, "different-board", [], "gate")

    def test_edited_pose_needs_render(self):
        import shutil

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            shutil.copytree(DEMO, root / "gate")
            d = root / "gate"
            approved_fixture(d)
            scene = d / "Scenes/gate-rat/plan.json"
            data = load(scene)
            data["references"] = ["panels.tsv"]
            scene.write_text(json.dumps(data))
            shot = d / "Blocking/S01-115.json"
            pose = load(shot)
            pose["camera"]["lens_mm"] += 2
            shot.write_text(json.dumps(pose))
            with self.assertRaisesRegex(ValueError, "stale rendering"):
                ready(d, index(d))
