"""Production direction is required both before blocking and on the proof."""

import json
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import panel_review as rounds
from scene_review import (
    ROOT,
    check_shot_direction,
    direct,
    gather,
    index,
    load,
    plan,
    ready,
    stage,
)
from test_panel_review import mock_ink
from test_script_review import approved_fixture


class DirectionTest(unittest.TestCase):
    def setUp(self):
        mock_ink(self)
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.issue = Path(work.name) / "study"
        shutil.copytree(ROOT / "Examples/Gate", self.issue)
        approved_fixture(self.issue)
        self.path = self.issue / "Scenes/gate-rat/plan.json"
        self.data = load(self.path)
        self.data["references"] = ["panels.tsv"]
        self.beat = self.data["panels"][0]
        self.save()

    def save(self):
        self.path.write_text(json.dumps(self.data))

    def test_intent_and_cast_template_before_blocking(self):
        path = plan(self.issue, "study", ["S01-115"])
        draft = load(path)
        self.assertEqual(draft["intent"], "")
        acting = draft["panels"][0]["direction"]["acting"]
        self.assertEqual(set(acting), {"Krustus", "Aethelgard"})
        self.assertEqual(set(acting["Krustus"]), {"eyeline", "expression", "pose"})
        with self.assertRaisesRegex(ValueError, "intent"):
            direct(self.issue, "study")

    def test_brief_before_renders_and_exact_performer_coverage(self):
        brief = direct(self.issue, "gate-rat")
        self.assertIn("train this rat", brief)
        self.assertIn(self.beat["direction"]["acting"]["Krustus"]["expression"], brief)
        del self.beat["direction"]["acting"]["Aethelgard"]
        self.save()
        with patch("scene_review.subprocess.run") as render:
            with self.assertRaisesRegex(ValueError, "S01-115.*Aethelgard"):
                stage(self.issue, "gate-rat", "unused")
            render.assert_not_called()

    def test_acting_and_composition_must_be_specific(self):
        for field in (
            "eyeline",
            "expression",
            "pose",
            "focus",
            "framing",
            "cut",
            "beat",
        ):
            with self.subTest(field=field):
                target = self.beat["direction"]
                if field not in target:
                    target = target["acting"]["Aethelgard"]
                old = target[field]
                target[field] = "pending"
                self.save()
                with self.assertRaisesRegex(ValueError, field):
                    ready(self.issue, index(self.issue))
                target[field] = old

    def test_direct_before_creating_shot_files(self):
        (self.issue / "panels.tsv").write_text(
            "panel_id\tscene_or_line\tcontinuity\tshot_file\tidentity_cast\n"
            "S02-001\tA knock.\tHold.\tBlocking/future.json\tKrustus,Aethelgard\n"
        )
        path = plan(self.issue, "knock", ["S02-001"])
        draft = load(path)
        self.assertEqual(
            set(draft["panels"][0]["direction"]["acting"]), {"Krustus", "Aethelgard"}
        )
        draft["intent"] = self.data["intent"]
        draft["panels"][0]["direction"] = self.beat["direction"]
        path.write_text(json.dumps(draft))
        self.assertIn("A knock.", direct(self.issue, "knock"))

    def test_standalone_render_cannot_skip_the_brief(self):
        path = self.issue / "Blocking/S01-115.json"
        spec = load(path)
        check_shot_direction(self.issue, path, spec)
        with self.assertRaisesRegex(ValueError, "Index this shot"):
            check_shot_direction(self.issue, self.issue / "unassigned.json", spec)
        self.beat["direction"]["focus"] = ""
        self.save()
        with self.assertRaisesRegex(ValueError, "focus"):
            check_shot_direction(self.issue, path, spec)

    def test_ink_review_requires_all_actors_and_current_direction(self):
        (self.issue / "Pages").mkdir()
        (self.issue / "Pages/03.png").write_bytes(b"example")
        packet = rounds.run(self.issue, "S01-115", "start")
        self.assertEqual(
            set(packet["assignments"]), {"identity", "staging", "story", "director"}
        )
        self.assertEqual(packet["assignments"]["director"]["family"], "sol")
        base = Path(packet["folder"])
        report = {
            "snapshot": packet["snapshot"],
            "role": "director",
            "reviewer": "reader",
            "evidence": "The rat clears the brim.",
            "first_read": "The lock and the hat compete.",
            "rhythm": "The hold sets up the throw.",
            "performance": {"Krustus": "He watches the rat."},
            "findings": [],
        }
        path = base / "director.json"
        path.write_text(json.dumps(report))
        with self.assertRaisesRegex(ValueError, "every directed actor"):
            rounds.read_report(base, "director", packet)
        report["performance"]["Aethelgard"] = (
            "Eyes down, shoulder set against the lock."
        )
        path.write_text(json.dumps(report))
        with self.assertRaisesRegex(ValueError, "page_read"):
            rounds.read_report(base, "director", packet)
        report["page_read"] = "At 400px the rat and the upturned brim remain distinct."
        path.write_text(json.dumps(report))
        self.assertNotIn("director", rounds.assignments(packet, base))
        self.data["panels"][1]["direction"]["cut"] = "Let the rat clear the frame."
        self.save()
        revised = rounds.run(self.issue, "S01-115", "start")
        self.assertNotEqual(revised["snapshot"], packet["snapshot"])
        self.assertIn("director", revised["assignments"])

    def test_direction_changes_invalidate_the_board(self):
        before = gather(self.issue, self.path.parent, index(self.issue))[1]
        self.beat["direction"]["cut"] = "Hold through the line."
        self.save()
        after = gather(self.issue, self.path.parent, index(self.issue))[1]
        self.assertNotEqual(before, after)
