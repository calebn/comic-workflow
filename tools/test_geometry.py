import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import geometry as g
from costume import SHIELD_MODEL
from scene_review import FIRST, create, fingerprint, sha


class DetailTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.issue = Path(tmp.name)
        self.shot = self.issue / "shot.json"
        self.page = self.issue / "Pages/01.png"
        self.page.parent.mkdir()
        self.page.write_bytes(b"page")
        self.label = "S02-001-Ru"
        self.rows = {"S02-001": {"page": "1", "panel": "1", "shot_file": "shot.json"}}
        create(
            self.shot,
            {
                "master_sha256": sha(g.MODELS / "Party.blend"),
                "camera": {"lens_mm": 38},
                "cast": {"Ru": {"yaw": 35, "bones": {}}},
            },
        )
        self.plan = self.issue / "Geometry/plan.json"
        create(self.plan, g.requirements(self.issue, self.rows))
        self.detail = g.load(self.plan)[self.label]
        _, _, _, self.folder, digest = next(g.entries(self.issue, self.rows))
        self.folder.mkdir(parents=True)
        for f in ["guide.png", "layer.png"]:
            (self.folder / f).write_bytes(b"rig")
        create(
            self.folder / "frame.json", {"pixels": [600, 400], "box": [200, 300, 100]}
        )
        self.stamp = g.receipt(self.folder, digest)
        create(self.folder / "receipt.json", self.stamp)
        g.packet(self.issue, self.rows)

    def sign(self, box, status):
        self.detail.update(
            reason="Crest follows the tilted forehead.",
            status=status,
            proof=fingerprint([self.stamp, sha(self.page), box]),
        )
        if box is not None:
            self.detail["box"] = box
        self.plan.write_text(json.dumps({self.label: self.detail}))

    def test_missing_character(self):
        self.plan.write_text("{}")
        with self.assertRaisesRegex(ValueError, "Unstaged"):
            g.verify(self.issue, self.rows)

    def test_pose_change_needs_new_projection(self):
        self.assertEqual(g.verify(self.issue, self.rows), 1)
        s = g.load(self.shot)
        s["cast"]["Ru"]["yaw"] = -20
        self.shot.write_text(json.dumps(s))
        with self.assertRaisesRegex(ValueError, "Missing"):
            g.verify(self.issue, self.rows)

    def test_shield_model_only_changes_regnor_projection(self):
        shot = g.load(self.shot)
        shot["cast"]["Regnor"] = {}
        self.shot.write_text(json.dumps(shot))
        self.plan.write_text(json.dumps(g.requirements(self.issue, self.rows)))
        original = {label: folder for label, _, _, folder, _ in g.entries(self.issue, self.rows)}
        shot["cast"]["Regnor"]["shield_model"] = SHIELD_MODEL
        self.shot.write_text(json.dumps(shot))
        updated = {label: folder for label, _, _, folder, _ in g.entries(self.issue, self.rows)}
        self.assertEqual(original[self.label], updated[self.label])
        self.assertNotEqual(original["S02-001-Regnor"], updated["S02-001-Regnor"])

        def altered(path):
            return "changed" if path.name == "shield.py" else sha(path)

        with patch.object(g, "sha", side_effect=altered):
            repainted = {
                label: folder for label, _, _, folder, _ in g.entries(self.issue, self.rows)
            }
        self.assertEqual(updated[self.label], repainted[self.label])
        self.assertNotEqual(updated["S02-001-Regnor"], repainted["S02-001-Regnor"])

    def test_no_silent_pose_override(self):
        self.detail.update(pose={"yaw": 22, "head": [5, 0, 0]})
        with self.assertRaisesRegex(ValueError, "Restage"):
            g.resolved(self.issue, self.rows["S02-001"], self.detail)

    def test_trace_cannot_stretch_or_move(self):
        path = self.folder / "trace.svg"
        self.assertIn('x="150.0" y="250.0" width="100" height="100"', path.read_text())
        path.write_text("stretched")
        with self.assertRaisesRegex(ValueError, "tracing"):
            g.verify(self.issue, self.rows)
        for box in ([0, 1, 2, 3], [1, 1, -1], [1, 2, float("nan")], [1200, 200, 12]):
            with self.assertRaises(ValueError):
                g.validate_box(box)

    def test_review_again_after_repaint(self):
        self.sign([10, 50, 100], "pass")
        self.assertEqual(g.verify(self.issue, self.rows, final=True), 1)
        self.page.write_bytes(b"new page")
        with self.assertRaisesRegex(ValueError, "current"):
            g.verify(self.issue, self.rows, final=True)

    def test_hidden_and_unresolved(self):
        self.sign(None, "hidden")
        self.assertEqual(g.verify(self.issue, self.rows, final=True), 1)
        self.sign([100, 100, 40], "uncertain")
        with self.assertRaisesRegex(ValueError, "unresolved"):
            g.verify(self.issue, self.rows, final=True)

    def test_model_approval(self):
        g.check_design()
        with patch.object(
            g, "load", return_value={"status": "approved", "bands_per_horn": 2}
        ), self.assertRaisesRegex(ValueError, "turnaround"):
            g.check_design()

    def test_archive_coverage(self):
        issue = FIRST / "Edition 2"
        rows = g.index(issue)
        self.assertEqual(g.verify(issue, rows), 97)
        data = g.load(issue / "Geometry/plan.json")
        self.assertEqual(sum(item["owner"] == "Ru" for item in data.values()), 26)
        for label, item, _, folder, digest in g.entries(issue, rows):
            page = issue / "Pages" / f"{int(rows[item['panel']]['page']):02}.png"
            self.assertEqual(
                item["proof"],
                fingerprint([g.checked(folder, digest), sha(page), item.get("box")]),
                label,
            )
