"""The hayloft keeps its gable across the cut and only changes with a cue."""

import json
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import locations
from positions import changes
from scene_review import ROOT, board, index, load, ready, sha
from script_review import decide, present
from test_script_review import STORY, approved_fixture

LOFT = ROOT / "Examples/Hayloft"


class LocationTests(unittest.TestCase):
    def test_real_set_views(self):
        card = locations.location("Hayloft")
        self.assertEqual(card["hinges"], {"West hinge": 1, "East hinge": -1})
        for name in ["Open", "Closed", "Reverse"]:
            path = LOFT / (name + ".json")
            shot = load(path)
            locations.state("Hayloft", card, shot, {"id": name})
            self.assertEqual(
                load(path.with_suffix(".render.json")),
                {
                    "shot": sha(path),
                    "render": sha(path.with_suffix(".png")),
                    "location": locations.digest(card),
                },
            )
        self.assertEqual(
            load(LOFT / "Open.json")["camera"], load(LOFT / "Closed.json")["camera"]
        )

    def test_state_survives_cutaway(self):
        before, after = (load(LOFT / (name + ".json")) for name in ["Closed", "Open"])
        result = dict(
            changes(
                [
                    ("Hayloft", before, {"id": "A"}),
                    ("Gate", {}, {"id": "B"}),
                    ("Hayloft", after, {"id": "C"}),
                ]
            )
        )
        self.assertEqual(
            set(result["C"]), {"C door Hayloft from A", "C set Hayloft light from A"}
        )

    def test_require_card_hinges_and_states(self):
        shot = load(LOFT / "Open.json")
        card = locations.location("Hayloft")
        for key, value in [
            ("set", "Den"),
            ("door_angle", None),
            ("door_angle", 90),
            ("environment", {}),
            ("environment", dict(shot["environment"], weather="clear")),
        ]:
            with self.subTest(key=key), self.assertRaisesRegex(ValueError, "A "):
                locations.state(
                    "Hayloft", card, dict(shot, **{key: value}), {"id": "A"}
                )
        with self.assertRaisesRegex(ValueError, "render the room"):
            locations.state(
                "Hayloft", card, {}, {"id": "wide", "insert_kind": "landscape"}
            )
        with self.assertRaisesRegex(ValueError, "door_angle"):
            locations.state(
                "Hayloft",
                card,
                {},
                {
                    "id": "insert",
                    "insert_kind": "detail",
                    "environment": shot["environment"],
                },
            )
        with self.assertRaisesRegex(ValueError, "shared Blender"):
            locations.location("Invented")

    def test_variant_visibility_keeps_other_states_hidden(self):
        card = locations.location("Hayloft")
        card["variants"] = {
            "light": {"lantern": ["Lantern glow"], "lightning": ["Flash"]}
        }
        self.assertEqual(
            locations.variant_visibility("Hayloft", card, {"light": "lightning"}),
            {"Lantern glow": False, "Flash": True},
        )
        self.assertEqual(
            locations.variant_visibility("Hayloft", card, {"light": "golden beam"}),
            {"Lantern glow": False, "Flash": False},
        )
        card["variants"]["light"]["golden beam"] = ["Flash"]
        with self.assertRaisesRegex(ValueError, "repeated"):
            locations.variant_visibility("Hayloft", card, {})

    def test_variants_require_registered_states_and_object_names(self):
        card = locations.location("Hayloft")
        for variants in (
            {"unknown": {"lantern": ["Glow"]}},
            {"light": {"unknown": ["Glow"]}},
            {"light": {"lantern": "Glow"}},
            {"light": {"lantern": [""]}},
        ):
            with self.subTest(variants=variants), self.assertRaises(ValueError):
                locations.variant_visibility(
                    "Hayloft", dict(card, variants=variants), {}
                )

    def test_revised_library_needs_inspection(self):
        with tempfile.TemporaryDirectory() as tmp:
            art = Path(tmp)
            (art / "Models").mkdir()
            (art / "Models/Hayloft.blend").write_bytes(b"changed")
            shutil.copytree(ROOT / "Art/Locations", art / "Locations")
            with (
                patch.object(locations, "ART", art),
                self.assertRaisesRegex(ValueError, "model changed"),
            ):
                locations.location("Hayloft")

    def test_reapproval_and_set_receipts(self):
        with tempfile.TemporaryDirectory() as tmp:
            issue = Path(tmp) / "issue"
            shutil.copytree(ROOT / "Examples/Gate", issue)
            approved_fixture(issue)
            folder = issue / "Scenes/gate-rat"
            plan = load(folder / "plan.json")
            plan["references"] = ["panels.tsv"]
            (folder / "plan.json").write_text(json.dumps(plan))
            review = load(folder / "review.json")
            (folder / "review.json").unlink()
            (folder / "board.jpg").unlink()
            board(issue, "gate-rat")
            review["digest"] = load(folder / "review.json")["digest"]
            (folder / "review.json").write_text(json.dumps(review))
            rows = index(issue)
            ready(issue, rows)
            (issue / "Story.md").write_text(STORY.replace("Rain.", "Silence."))
            with self.assertRaisesRegex(ValueError, "approval"):
                ready(issue, rows)
            decide(issue, "approve", present(issue)[0], "Approve this script")
            with self.assertRaisesRegex(ValueError, "changed"):
                ready(issue, rows)
            receipt = issue / "Blocking/S01-115.render.json"
            receipt.write_text(json.dumps(dict(load(receipt), location="old")))
            with self.assertRaisesRegex(ValueError, "stale rendering"):
                ready(issue, rows)
            plan["space"] = "Den"
            (folder / "plan.json").write_text(json.dumps(plan))
            with self.assertRaisesRegex(ValueError, "use the scene"):
                ready(issue, rows)
