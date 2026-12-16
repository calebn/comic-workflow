import unittest
from unittest.mock import patch

import prop_review as review


class PropReviewTest(unittest.TestCase):
    def setUp(self):
        self.brief = {"panel": "S1-005", "prop_views": {"angle.png": "a"}, "holders": {"prop basket": "Mara"}}
        self.note = review.template(self.brief["holders"])
        self.note["survey"] = "Only Mara carries the basket."
        self.item = self.note["items"]["prop basket"]
        self.item.update(
            status="natural", contact="Handle rests against glove",
            anatomy="Wrist follows the sleeve", weight="Loaded side dips",
            clearance="Far rim clears hip", view="Side view shows fingers behind handle",
        )
        self.record = {"brief": self.brief, "handling": self.note}

    def test_expected_and_untracked(self):
        marks = {"prop basket": {"holder": "Mara"}, "prop bench": {"space": "park"}}
        with patch.object(review, "staging_rules", None):
            self.assertEqual(review.expected(marks), self.brief["holders"])
        self.assertEqual(review.clearance(self.brief, self.note), self.note)
        self.assertEqual(list(review.ink(self.record, self.note)), [])
        self.note["items"]["parcel"] = {}
        with self.assertRaisesRegex(ValueError, "parcel"):
            review.clearance(self.brief, self.note)

    def test_missing_or_generic_evidence_blocks(self):
        for field in (*review.CUES, "view", "holder", "status"):
            with self.subTest(field=field), patch.dict(self.item, {field: "ok"}):
                with self.assertRaises(ValueError):
                    review.clearance(self.brief, self.note)
        for report in (None, {}, {"survey": "Empty", "items": {}}):
            with self.assertRaises(ValueError):
                list(review.ink(self.record, report))

    def test_visible_support_needs_another_angle(self):
        self.brief["prop_views"] = {}
        with self.assertRaisesRegex(ValueError, "second angle"):
            review.clearance(self.brief, self.note)

    def test_hidden_requires_explanation(self):
        self.item.update(status="hidden")
        with self.assertRaisesRegex(ValueError, "occlusion"):
            review.clearance(self.brief, self.note)
        self.item.update(occlusion="Close crop ends above the elbows")
        review.clearance(self.brief, self.note)

    def test_return_to_right_stage(self):
        self.item.update(status="mismatch", evidence="Floating rim", repair="Restore contact")
        with self.assertRaisesRegex(ValueError, "retest"):
            review.clearance(self.brief, self.note)
        self.item["retest"] = "Inspect gap from above"
        with self.assertRaisesRegex(ValueError, "reblock.*Restore contact"):
            review.clearance(self.brief, self.note)
        for status, source, route in (
            ("mismatch", "ink", "generate"),
            ("mismatch", "pose", "reblock"),
            ("uncertain", "ink", "inspect"),
        ):
            self.item.update(status=status, source=source)
            self.assertEqual(list(review.ink(self.record, self.note))[0][0], route)

    def test_shared_lift_needs_individual_evidence(self):
        self.brief["holders"]["other side"] = "Zee"
        with self.assertRaisesRegex(ValueError, "other side"):
            review.clearance(self.brief, self.note)
        self.note["items"]["other side"] = dict(self.item, holder="Zee")
        with self.assertRaisesRegex(ValueError, "repeated evidence"):
            review.clearance(self.brief, self.note)
        with self.assertRaisesRegex(ValueError, "repeated evidence"):
            list(review.ink(self.record, self.note))

    def test_trace_is_separate_from_angle_and_ink_observation(self):
        self.brief["trace_required"] = True
        with self.assertRaisesRegex(ValueError, "skeleton"):
            review.clearance(self.brief, self.note)
        self.brief["prop_views"] = {"maps/skeleton.png": "b"}
        with self.assertRaisesRegex(ValueError, "second angle"):
            review.clearance(self.brief, self.note)
        self.brief["prop_views"]["angle.png"] = "c"
        with self.assertRaisesRegex(ValueError, "skeleton"):
            review.clearance(self.brief, self.note)
        self.note["skeleton"] = "Hips lean toward the load"
        review.clearance(self.brief, self.note)
        with self.assertRaisesRegex(ValueError, "independently"):
            list(review.ink(self.record, self.note))
        fresh = dict(self.note, skeleton="The ink shows knees bent beneath the hip")
        self.assertEqual(list(review.ink(self.record, fresh)), [])

    def test_blind_support_must_be_clear(self):
        with self.assertRaisesRegex(ValueError, "support_read"):
            list(review.blind_read("frame", {}))
        read = {"status": "uncertain", "evidence": "Two wrists merge."}
        self.assertEqual(list(review.blind_read("frame", {"support_read": read}))[0][0], "inspect")
        read.update(status="clear", evidence="Separate cuffs bear the weight.")
        self.assertEqual(list(review.blind_read("frame", {"support_read": read})), [])

    def test_views_follow_exact_pose_and_pixels(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory

        with TemporaryDirectory() as folder:
            root = Path(folder)
            pose = root / "pose.blend"
            pose.write_bytes(b"one")
            current = root / "Studies/Handling/example" / review.sha(pose)
            current.mkdir(parents=True)
            image = current / "skeleton.png"
            image.write_bytes(b"a")
            first = review.views(root, "example", "pose.json")
            self.assertEqual(len(first), 1)
            image.write_bytes(b"b")
            self.assertNotEqual(first, review.views(root, "example", "pose.json"))
            pose.write_bytes(b"two")
            self.assertEqual(review.views(root, "example", "pose.json"), {})
