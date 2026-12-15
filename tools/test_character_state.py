import csv
import json
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import scene_review
from character_state import handoff, timeline, verify_pose
from proof_state import compare


class CharacterStateTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.issue = self.root / "issue"
        shutil.copytree(scene_review.ROOT / "Examples/Gate", self.issue)
        identity = self.root / "Art/Characters/Identity.json"
        identity.parent.mkdir(parents=True)
        shutil.copyfile(scene_review.ROOT / "Art/Characters/Identity.json", identity)
        root = patch.object(scene_review, "ROOT", self.root)
        root.start()
        self.addCleanup(root.stop)
        self.rows = scene_review.index(self.issue)
        self.rows["S01-115"]["identity_cast"] = "Krustus,Aethelgard"
        self.rows["S01-116"]["identity_cast"] = "Krustus,Aethelgard"
        self.plan_path = self.issue / "Scenes/gate-rat/plan.json"
        plan = scene_review.load(self.plan_path)
        establish, resume = plan["panels"]
        shot = scene_review.load(self.issue / self.rows["S01-115"]["shot_file"])
        insert = {
            "id": "S01-117",
            "insert_kind": "detail",
            "environment": shot["environment"],
            "direction": {**establish["direction"], "acting": {}},
        }
        self.write(self.plan_path, {**plan, "panels": [establish, insert, resume]})
        self.rows = {
            "S01-115": self.rows["S01-115"],
            "S01-117": {
                **self.rows["S01-115"],
                "panel_id": "S01-117",
                "identity_cast": "none",
                "shot_file": "",
            },
            "S01-116": self.rows["S01-116"],
        }
        self.write_index()
        self.source = {
            "previous": None,
            "scenes": {"gate-rat": ["Krustus", "Aethelgard", "Ru"]},
            "changes": {
                "S01-115": {
                    "Krustus": {"hat": "Hand.R", "source": "approved script p3"}
                },
                "S01-117": {
                    "Krustus": {"hat": "Hand.R", "source": "approved script p4"}
                },
            },
        }

    def write(self, path, value):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(value), encoding="utf-8")

    def write_index(self):
        with (self.issue / "panels.tsv").open(
            "w", newline="", encoding="utf-8"
        ) as file:
            writer = csv.DictWriter(
                file, fieldnames=list(next(iter(self.rows.values()))), delimiter="\t"
            )
            writer.writeheader()
            writer.writerows(self.rows.values())

    def compute(self):
        self.write(self.issue / "Characters.json", self.source)
        return timeline(self.issue, self.rows)

    def test_silent_and_off_camera_actors_retain_state_and_last_visible_mark(self):
        panels, end = self.compute()
        first, insert, resume = panels.values()
        self.assertIn("Ru", first["off_camera"])
        self.assertEqual(first["visible"]["Krustus"]["fields"]["hat"], "Hand.R")
        self.assertEqual(insert["visible"], {})
        krustus = resume["visible"]["Krustus"]
        self.assertEqual(krustus["fields"], {"hat": "Hand.R"})
        self.assertEqual(
            krustus["evidence"]["hat"],
            {"panel": "S01-117", "source": "approved script p4"},
        )
        self.assertEqual(
            krustus["previous_visible"],
            {"panel": "S01-115", "mark": first["marks"]["actor Krustus"]},
        )
        self.assertTrue(resume["direction"]["acting"]["Krustus"])
        self.assertEqual(end["characters"]["Krustus"], {"hat": "Hand.R"})
        self.assertEqual(json.loads(json.dumps(panels)), panels)

    def test_rough_exposes_identity_guides_without_changing_brief(self):
        from proof_state import proof

        brief = {"panel": "S01-115", "visible": {"Krustus": {}}, "reference": "unused"}
        with (
            patch("proof_state.subprocess.run"),
            patch("proof_state.sha", return_value="image"),
        ):
            result = proof(self.issue, brief, prepare=True)
        self.assertIn(
            "three-pointed star",
            result["profiles"]["Krustus"]["traits"]["crest"]["guide"],
        )
        self.assertEqual(result["brief"], brief)

    def test_inherits_closing_fields_with_file_evidence(self):
        self.source["previous"] = "previous"
        previous = self.root / "previous"
        for name in ("Characters.json", "Review.json", "panels.tsv"):
            self.write(previous / name, {"fixture": name})
        self.write(
            previous / "Characters.end.json",
            handoff(previous, {"characters": {"Ru": {"scarf": "worn"}}}),
        )
        panels, end = self.compute()
        ru = panels["S01-115"]["off_camera"]["Ru"]
        self.assertEqual(ru["fields"]["scarf"], "worn")
        self.assertEqual(
            ru["evidence"]["scarf"]["source"], "previous/Characters.end.json"
        )
        self.assertEqual(end["characters"]["Ru"], {"scarf": "worn"})

        self.write(previous / "Review.json", {"changed": True})
        with self.assertRaisesRegex(ValueError, "Stale handoff"):
            self.compute()

    def test_model_defaults_and_hat_socket_cannot_hide_a_conflict(self):
        for actor, fields in (
            ("Ru", {"scarf": "off"}),
            ("Regnor", {"shield": "stowed"}),
        ):
            with self.subTest(actor=actor), self.assertRaisesRegex(ValueError, actor):
                verify_pose("S01-111", actor, {}, fields)
        self.source["changes"]["S01-115"]["Krustus"]["hat"] = "Head"
        with self.assertRaisesRegex(ValueError, "Krustus hat"):
            self.compute()

    def test_exact_cast_requires_declaration_even_with_a_valid_shot(self):
        for cast in ("", "none", "Krustus", "Krustus,Aethelgard,Ru"):
            with self.subTest(cast=cast), self.assertRaises(ValueError):
                self.rows["S01-115"]["identity_cast"] = cast
                self.write_index()
                self.compute()

    def test_supervisor_must_check_every_field_and_supply_repairs(self):
        record = {
            "brief": {
                "panel": "S01-168",
                "visible": {"Ru": {"fields": {"scarf": "off"}}},
            },
            "census": {"observed": {"Ru": "Bare throat"}, "uncertain": []},
        }
        note = {"status": "match", "evidence": "Ru reaches up."}

        def actions():
            return list(compare(record, {"Ru": note}))

        self.assertEqual(actions()[0][0], "inspect")
        note["fields"] = {"scarf": "The trailing edge is clear of her neck."}
        self.assertEqual(actions(), [])
        note["status"] = "mismatch"
        with self.assertRaisesRegex(ValueError, "repair"):
            actions()
        note["repair"] = "Remove the second scarf and inspect the neckline."
        self.assertEqual(actions()[0][0], "generate")
        note["status"] = "uncertain"
        self.assertEqual(actions()[0][0], "inspect")

    def test_revised_state_expires_the_proof_through_a_cutaway(self):
        before, _ = self.compute()
        self.source["changes"]["S01-117"]["Krustus"]["source"] = "correction p4"
        after, _ = self.compute()
        self.assertEqual(before["S01-115"], after["S01-115"])
        self.assertNotEqual(before["S01-116"], after["S01-116"])

    def test_invalid_changes_fail_closed(self):
        for key, actors in (
            ("S01-999", {"Ru": {"scarf": "worn", "source": "script"}}),
            ("S01-115", {"Unknown": {"scarf": "worn", "source": "script"}}),
            ("S01-115", {"Regnor": {"shield": "on back", "source": "script"}}),
            ("S01-115", {"Krustus": {"hat": "Hand.R", "source": "  "}}),
        ):
            with self.subTest(key=key, actors=actors), self.assertRaises(ValueError):
                self.source["changes"] = {key: actors}
                self.compute()
