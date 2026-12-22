import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from layout_review import check, inspect
from PIL import Image


class LayoutReviewTest(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.manifest = self.root / "Layout review.json"
        self.image("proof.png", (1000, 800))
        self.image("wide.png", (900, 300))
        self.image("tall.png", (400, 600))
        self.record = {
            "size": [1000, 800],
            "proof": "proof.png",
            "style": "traditional",
            "panels": [],
        }

    def image(self, filename, size, color="navy"):
        Image.new("RGB", size, color).save(self.root / filename)

    def panel(self, box, source="wide.png", fit="crop"):
        key = f"S01-{len(self.record['panels']) + 1:03}"
        self.record["panels"].append(
            {"id": key, "source": source, "box": box, "fit": fit}
        )

    def save(self):
        self.manifest.write_text(json.dumps({"pages": {"01": self.record}}))
        (self.root / "panels.tsv").write_text(
            "panel_id\tpage\n"
            + "".join(f"{panel['id']}\t1\n" for panel in self.record["panels"])
        )

    def report(self):
        self.save()
        return inspect(self.manifest)[1]["01"]

    def approve(self):
        self.record["reason"] = (
            "The silent pause separates the sudden arrival from the escape."
        )
        self.record["review"] = {
            "reviewer": "Director",
            "page": "The two panels read in order, with the pause between.",
            "phone": "The face and escape still read without zooming.",
            "digest": self.report()["digest"],
        }
        self.save()

    def test_traditional_gutters_and_cropped_height_pass(self):
        self.panel([10, 10, 480, 380])
        self.panel([510, 10, 480, 380])
        self.panel([10, 410, 980, 380])
        self.save()
        result = check(self.manifest)["01"]
        self.assertAlmostEqual(result["coverage"], 737200 / 800000)
        self.assertEqual(result["issues"], [])

    def test_overlap_cannot_inflate_page_coverage(self):
        self.panel([0, 0, 1000, 400])
        self.panel([0, 100, 1000, 400])
        report = self.report()
        self.assertAlmostEqual(report["coverage"], 0.625)
        self.assertEqual(tuple(report["largest_blank"]), (0, 500, 1000, 300))
        self.assertIn("Overlapping panel artwork", report["issues"])
        with self.assertRaises(ValueError):
            check(self.manifest)

    def test_contain_uses_real_art_dimensions(self):
        self.panel([0, 0, 1000, 800], fit="contain")
        report = self.report()
        self.assertAlmostEqual(report["coverage"], 5 / 12)
        self.assertAlmostEqual(report["panels"][0]["bounds"][3], 1000 / 3)
        self.assertTrue(any("contain shrink" in issue for issue in report["issues"]))
        with self.assertRaises(ValueError):
            check(self.manifest)

    def test_broad_blank_flag_even_with_high_union_coverage(self):
        self.panel([0, 0, 1000, 345])
        self.panel([0, 455, 1000, 345])
        report = self.report()
        self.assertGreater(report["coverage"], 0.85)
        self.assertTrue(any("Broad uncovered" in issue for issue in report["issues"]))
        with self.assertRaises(ValueError):
            check(self.manifest)
        self.approve()
        check(self.manifest)

    def test_nontraditional_full_bleed_requires_story_and_proof_review(self):
        self.panel([0, 0, 1000, 800])
        self.record["style"] = "nontraditional"
        report = self.report()
        self.assertEqual(report["coverage"], 1)
        with self.assertRaises(ValueError):
            check(self.manifest)
        self.approve()
        check(self.manifest)
        self.record["review"]["phone"] = "pending"
        self.save()
        with self.assertRaises(ValueError):
            check(self.manifest)

    def test_full_height_blank_margin_is_flagged(self):
        self.panel([80, 0, 920, 800])
        report = self.report()
        self.assertAlmostEqual(report["coverage"], 0.92)
        self.assertTrue(any("Broad uncovered" in issue for issue in report["issues"]))
        with self.assertRaises(ValueError):
            check(self.manifest)

    def test_exception_review_invalidated_by_new_art_layout_or_proof(self):
        self.panel([0, 0, 1000, 400])
        self.approve()
        self.image("wide.png", (900, 300), "orange")
        with self.assertRaisesRegex(ValueError, "changed"):
            check(self.manifest)
        self.approve()
        self.record["panels"][0]["box"][1] = 35
        self.save()
        with self.assertRaisesRegex(ValueError, "changed"):
            check(self.manifest)
        self.approve()
        self.image("proof.png", (1000, 800), "orange")
        with self.assertRaisesRegex(ValueError, "changed"):
            check(self.manifest)
        self.approve()
        check(self.manifest)

    def test_page_dimensions_and_current_proof_are_verified(self):
        self.panel([0, 0, 1000, 800])
        self.save()
        check(self.manifest, {"01": self.root / "proof.png"})
        with self.assertRaises(ValueError):
            check(
                self.manifest,
                {"01": self.root / "proof.png", "02": self.root / "other.png"},
            )
        self.record["size"] = [1000, 1000]
        self.save()
        with self.assertRaisesRegex(ValueError, "declared page"):
            check(self.manifest)

    def test_exact_fit_cannot_stretch(self):
        self.panel([0, 0, 1000, 800], fit="exact")
        with self.assertRaisesRegex(ValueError, "aspect ratio"):
            self.report()

    def test_missing_duplicate_and_misplaced_ids_fail(self):
        self.panel([0, 0, 1000, 800])
        self.save()
        with self.assertRaisesRegex(ValueError, "each indexed panel"):
            check(self.manifest, expected_panels={"01": {"S01-001", "S01-002"}})
        with self.assertRaisesRegex(ValueError, "correct page"):
            check(self.manifest, expected_panels={"02": {"S01-001"}})
        self.panel([0, 0, 1000, 800])
        self.record["panels"][1]["id"] = "S01-001"
        self.save()
        with self.assertRaisesRegex(ValueError, "Repeated panel ID"):
            check(self.manifest)
        del self.record["panels"][1]["id"]
        self.manifest.write_text(json.dumps({"pages": {"01": self.record}}))
        with self.assertRaisesRegex(ValueError, "indexed panel ID"):
            check(self.manifest)

    def test_repeated_json_page_records_fail(self):
        self.panel([0, 0, 1000, 800])
        self.save()
        record = json.dumps(self.record)
        self.manifest.write_text('{"pages":{"01":' + record + ',"01":' + record + "}}")
        with self.assertRaisesRegex(ValueError, "Repeated field or page"):
            check(self.manifest)


if __name__ == "__main__":
    unittest.main()
