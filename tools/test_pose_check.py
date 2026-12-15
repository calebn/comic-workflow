import json
import unittest
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import pose_check
import pose_review
import proof_state
import prop_review
from PIL import Image
from scene_review import fingerprint, sha


def standing():
    chains = {"spine": [[0, 0, z] for z in (1, 1.2, 1.5, 1.6, 1.8)]}
    for side, sign in (("L", 1), ("R", -1)):
        chains["leg." + side] = [[0.14 * sign, 0, z] for z in (1, 0.55, 0.1)] + [
            [0.14 * sign, 0.2, 0]
        ]
        chains["arm." + side] = [[0.23 * sign, 0, z] for z in (1.5, 1.2, 0.95, 0.82)]
    return {
        "chains": chains,
        "neck": 0,
        "feet": {s: {"surface": "deck", "gap": 0} for s in "LR"},
    }


class SkeletonTests(unittest.TestCase):
    def test_joint_limits_and_intersections(self):
        actor = standing()
        pose_check.validate(actor)
        self.assertEqual(pose_check.screen(actor), {})
        actor["neck"] = 112
        chains = actor["chains"]
        chains["arm.L"][-1][2] = 1.08
        chains["arm.R"][2][2] = 1.45
        chains["leg.R"][2][2] = 0.95
        self.assertTrue(
            {"wrist.L", "elbow.R", "neck", "knee.R"} <= pose_check.screen(actor).keys()
        )
        chains["leg.R"] = deepcopy(chains["leg.L"])
        chains["arm.L"][1] = [-0.3, 0, 1.2]
        self.assertTrue(
            {"ankles", "leg", "torso.L", "arm"} <= pose_check.screen(actor).keys()
        )

    def test_depth_and_parallel_segments(self):
        distance = pose_check.separation
        self.assertEqual(distance((0, 0, 0), (1, 0, 0), (0.5, -1, 0), (0.5, 1, 0)), 0)
        self.assertEqual(distance((0, 0, 0), (1, 0, 0), (0.5, -1, 1), (0.5, 1, 1)), 1)
        self.assertEqual(distance((0, 0, 0), (1, 0, 0), (2, 0, 0), (4, 0, 0)), 1)

    def test_foot_contact_and_supported_poses(self):
        actor = standing()
        actor["feet"]["L"]["gap"] = 0.12
        self.assertEqual(pose_check.screen(actor), {})
        for mode in ("left", "both"):
            self.assertIn("ground", pose_check.screen(actor, mode))
        actor["feet"]["R"] = None
        self.assertIn("ground", pose_check.screen(actor))
        for mode in ("airborne", "supported"):
            self.assertEqual(pose_check.screen(actor, mode), {})
        actor["feet"]["R"] = {"surface": "deck", "gap": 0}
        actor["feet"]["L"]["gap"] = -0.1
        self.assertIn("ground", pose_check.screen(actor))

    def test_turnover_vs_held_pose(self):
        old, new = standing(), standing()
        self.assertFalse(list(pose_check.compare(old, new, True)))
        chains = new["chains"]
        chains["arm.L"], chains["arm.R"] = chains["arm.R"], chains["arm.L"]
        self.assertIn("arm", dict(pose_check.compare(old, new, False)))
        self.assertIn("arm.L", dict(pose_check.compare(old, new, True)))


class PoseWorkflowTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.rows = {"A": {"shot_file": "A.json"}, "B": {"shot_file": "B.json"}}
        self.shot = {"cast": {"Player": {}}, "set": "Dock"}
        for key in self.rows:
            (self.root / (key + ".json")).write_text(json.dumps(self.shot))
            (self.root / (key + ".blend")).write_bytes(key.encode())

    def study(self, key, actor):
        blend = sha(self.root / (key + ".blend"))
        directory = self.root / "Studies/Handling" / key / blend
        directory.mkdir(parents=True, exist_ok=True)
        for name in ("skeleton.png", "skeleton.json", "angle+65.png"):
            (directory / name).write_text("study")
        file = directory / "pose.json"
        file.write_text(
            json.dumps(
                {
                    "blend": blend,
                    "version": 1,
                    "shot": fingerprint(self.shot),
                    "actors": {"Player": actor},
                }
            )
        )
        return file

    def check(self, key="A", **beat):
        return pose_review.preflight(self.root, self.rows, key, beat)

    @patch("pose_review.subprocess.run")
    def test_stage_and_preflight_include_solo_without_props(self, run):
        self.rows["C"] = {"shot_file": ""}
        pose_review.stage_views(
            self.root, self.rows, [{"id": k} for k in self.rows], "blender"
        )
        self.assertEqual(run.call_args.args[0][-3:], ["A", "B", "--skeleton"])
        self.assertIsNone(self.check("C"))
        with self.assertRaisesRegex(ValueError, "--skeleton"):
            self.check()
        broken = standing()
        broken["chains"]["arm.R"].pop()
        self.study("A", broken)
        with self.assertRaisesRegex(ValueError, "missing joint"):
            self.check()
        self.study("A", standing())
        self.assertEqual(self.check()["actors"], ["Player"])
        (self.root / "A.blend").write_bytes(b"restaged")
        with self.assertRaisesRegex(ValueError, "--skeleton"):
            self.check()

    @patch("proof_state.identity.source", return_value={})
    @patch("proof_state.identity.select", return_value={})
    @patch("proof_state.character_state.timeline")
    def test_rough_clearance_requires_complete_current_skeleton(self, timeline, *_):
        scene = self.root / "Scenes/dock"
        scene.mkdir(parents=True)
        (scene / "plan.json").write_text(json.dumps({"panels": [{"id": "A"}]}))
        (scene / "review.json").write_text(
            json.dumps({"takes": {"A": "Entry"}, "handoff": "Still"})
        )
        timeline.return_value = ({"A": {"visible": {"Player": {}}, "marks": {}}}, {})
        self.rows["A"]["scene_or_line"] = "Arrival"
        Image.new("RGB", (30, 40)).save(self.root / "A.png")

        def current():
            return dict(proof_state.briefs(self.root, self.rows, ["A"]))["A"]

        with self.assertRaisesRegex(ValueError, "--skeleton"):
            current()
        study = self.study("A", standing())
        brief = current()
        self.assertTrue(brief["trace_required"])
        path = Path(proof_state.proof(self.root, brief, prepare=True)["review"])
        report = json.loads(path.read_text())
        report.update(
            status="pass",
            supervisor="Reviewer",
            silent="Quiet",
            continuity="Still",
            actors={"Player": "On the pier."},
        )
        report["handling"].update(survey="Hands open", skeleton="Balanced over boots")
        path.write_text(json.dumps(report))
        with self.assertRaisesRegex(ValueError, "poses"):
            proof_state.proof(self.root, current())
        report["handling"]["poses"]["Player"] = (
            "Head over hips, knees straight and both feet on deck."
        )
        path.write_text(json.dumps(report))
        self.assertTrue(proof_state.proof(self.root, current())["clearance"])
        study.write_text(study.read_text() + " ")
        with self.assertRaisesRegex(ValueError, "current character proof"):
            proof_state.proof(self.root, current())

    def test_hold_and_source_fingerprint(self):
        file = self.study("A", standing())
        self.study("B", standing())
        before = self.check("B", hold_from={"Player": "A"})
        self.assertEqual(before["compare"], {"A": {"Player": "hold"}})
        file.write_text(file.read_text() + " ")
        self.assertNotEqual(self.check("B", hold_from={"Player": "A"}), before)
        moved = standing()
        moved["chains"]["arm.L"][-1][1] = 0.25
        self.study("B", moved)
        with self.assertRaisesRegex(ValueError, "reblock"):
            self.check("B", hold_from={"Player": "A"})
        with self.assertRaisesRegex(ValueError, "earlier"):
            self.check("A", hold_from={"Player": "B"})

    def test_no_silent_exception_and_no_copying_into_ink(self):
        actor = standing()
        actor["feet"] = {"L": None, "R": None}
        self.study("A", actor)
        self.study("B", actor)
        with self.assertRaisesRegex(ValueError, "reason"):
            self.check("B", support={"Player": {"mode": "airborne"}})
        mode = {"Player": {"mode": "airborne", "reason": "At the top of a jump."}}
        self.assertEqual(self.check("B", support=mode)["flags"], {})
        brief = {
            "panel": "B",
            "trace_required": True,
            "pose_check": self.check("B"),
            "prop_views": prop_review.views(self.root, "B", "B.json"),
            "holders": {},
        }
        report = {
            **pose_review.template(brief),
            "survey": "Free hands",
            "items": {},
            "skeleton": "Bent legs",
        }
        with self.assertRaisesRegex(ValueError, "poses"):
            prop_review.clearance(brief, report)
        report["poses"]["Player"] = "Left foot supported."
        with self.assertRaisesRegex(ValueError, "compare"):
            prop_review.clearance(brief, report)
        report["comparisons"]["A"]["Player"] = "The hips are still level."
        with self.assertRaisesRegex(ValueError, "ground"):
            prop_review.clearance(brief, report)
        note = report["exceptions"]["Player/ground"]
        note.update(
            view="unrelated.png", evidence="Heel is resting on the narrow rail."
        )
        with self.assertRaisesRegex(ValueError, "alternate view"):
            prop_review.clearance(brief, report)
        note["view"] = next(path for path in brief["prop_views"] if "angle" in path)
        prop_review.clearance(brief, report)
        record = {"brief": brief, "handling": report}
        ink = dict(report, skeleton="Hips over heel")
        with self.assertRaisesRegex(ValueError, "independently"):
            list(prop_review.ink(record, ink))
        ink["poses"] = {"Player": "The boot folds where it meets the rail."}
        self.assertEqual(list(prop_review.ink(record, ink)), [])
