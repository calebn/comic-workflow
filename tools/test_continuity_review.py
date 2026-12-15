import json
import tempfile
import unittest
from pathlib import Path

from continuity_review import prepare, review
from scene_review import ART


class ReviewTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.d = Path(tmp.name)
        (self.d / "Pages").mkdir()
        (self.d / "Pages/01.png").write_bytes(b"first proof")
        (self.d / "panels.tsv").write_text("panel_id\tpage\tidentity_cast\nS01-119\t1\tnone\n")
        self.rows = [{"panel_id": "S01-119", "page": "1", "identity_cast": "none"}]
        prepare(self.d)
        self.draft = self.d / "Review.draft.json"
        self.entry = json.loads(self.draft.read_text())["S01-119"]
        self.entry.update(
            status="pass",
            **dict.fromkeys(ART, "hand at door"),
            continuity="scarf flies right",
            hands=["Ru right back 5 thumb uppermost"],
        )

    def check(self):
        (self.d / "Review.json").write_text(json.dumps({"S01-119": self.entry}))
        review(self.d, self.rows)

    def test_five(self):
        self.check()

    def test_changed_proof(self):
        (self.d / "Pages/01.png").write_bytes(b"repaint")
        with self.assertRaisesRegex(ValueError, "again"):
            self.check()

    def test_extra_or_unexplained_missing_digits(self):
        for count in [4, 6]:
            self.entry["hands"] = [f"Ru right back {count} thumb above"]
            with self.assertRaises(ValueError):
                self.check()

    def test_occlusion(self):
        self.entry["hands"] = ["Ru right edge 3 thumb occluded by cloth"]
        self.check()

    def test_unreviewed_or_wrong_thumb(self):
        for hands in [None, [], ["Ru right back 5 reject reversed thumb"]]:
            self.entry["hands"] = hands
            with self.assertRaises(ValueError):
                self.check()

    def test_two_right_arms(self):
        self.entry["hands"] = [
            "Krustus right back 5 thumb above",
            "Krustus right edge 3 thumb visible, fingers occluded by hat",
        ]
        with self.assertRaisesRegex(ValueError, "duplicate Krustus right arm"):
            self.check()

    def test_changed_ink(self):
        (self.d / "Art").mkdir()
        (self.d / "Art/01.png").write_bytes(b"new ink")
        with self.assertRaisesRegex(ValueError, "changed"):
            self.check()


class BlockingTest(unittest.TestCase):
    def setUp(self):
        import csv

        issue = (
            Path(__file__).resolve().parents[1]
            / "Issues/001 - Five Hours Left/Edition 2"
        )
        with (issue / "panels.tsv").open() as src:
            self.shots = {
                row["panel_id"]: json.loads((issue / row["shot_file"]).read_text())
                for row in csv.DictReader(src, delimiter="\t")
                if row["shot_file"]
            }
        self.notes = json.loads((issue / "Review.json").read_text())
        self.inserts = json.loads((issue / "inserts.json").read_text())

    def test_gate(self):
        pickup, release = self.shots["S01-115"], self.shots["S01-116"]
        self.assertEqual(pickup["camera"], release["camera"])
        for who in ("Krustus", "Aethelgard"):
            a, b = (s["cast"][who] for s in (pickup, release))
            self.assertEqual(a["position"], b["position"])
            self.assertNotEqual(a["bones"], b["bones"])
        for shot in (pickup, release):
            self.assertEqual(shot["set"], "Gate")
            self.assertEqual(shot["cast"]["Krustus"]["hat"]["socket"], "Hand.R")
        self.assertTrue(
            any(
                h.startswith("Krustus left back 5 ")
                for h in self.notes["S01-116"]["hands"]
            )
        )

    def test_door_push(self):
        bones = self.shots["S01-118"]["cast"]["Wulfric"]["bones"]
        self.assertIn("Upper arm.L", bones)
        self.assertIn("Forearm.L", bones)
        hands = self.notes["S01-118"]["hands"]
        self.assertTrue(any(h.startswith("Wulfric left back 5 thumb screen-right") for h in hands))
        self.assertTrue(any(h.startswith("Wulfric right ") and "pocket" in h for h in hands))

    def test_scarf(self):
        shot = self.shots["S01-119"]
        self.assertEqual(shot["cast"]["Ru"]["scarf"], "off")
        self.assertEqual(
            [p["name"] for p in shot["props"] if p["name"].startswith("Scarf")],
            ["Scarf flying"],
        )
        self.assertTrue(
            self.notes["S01-119"]["hands"][0].startswith("Ru right back 5 ")
        )

    def test_window_repaint_covers_extra_horn(self):
        patch = next(i for i in self.inserts["09"] if i["name"] == "09-06-horns")
        x, y, width, height = patch["box"]
        # Tip and base of the stray hook in the original 1024 × 1536 painting.
        for px, py in [(604, 957), (617, 987)]:
            self.assertTrue(x <= px < x + width and y <= py < y + height)

    def test_den(self):
        shots = [self.shots[f"S01-{k}"] for k in (133, 134, 137, 139)]
        self.assertEqual({s["set"] for s in shots}, {"Den"})
        crack, shut, throw, reveal = [s["door_angle"] for s in shots]
        self.assertLess(shut, crack)
        self.assertLess(crack, throw)
        self.assertEqual(throw, reveal)
        self.assertEqual(set(self.shots["S01-136"]["cast"]), {"Wulfric", "Krustus"})

    def test_hat_continuity(self):
        for shot in self.shots.values():
            if "Krustus" in shot["cast"]:
                self.assertIn("hat", shot["cast"]["Krustus"], shot["source"])
