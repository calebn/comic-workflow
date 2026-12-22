import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import identity
from continuity_review import prepare, review
from scene_review import ART


class IdentityTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        (self.root / "Art/Characters").mkdir(parents=True)
        self.image = self.root / "Art/Characters/morgan.png"
        self.image.write_bytes(b"reference")
        self.registry = self.root / "Art/Characters/Identity.json"
        self.registry.write_text(
            json.dumps(
                {
                    "Morgan": {
                        "references": ["Art/Characters/morgan.png"],
                        "traits": {"eyes": {"value": "red", "guide": "iris"}},
                    }
                }
            )
        )
        patcher = patch.object(identity, "ROOT", self.root)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.issue = self.root / "issue"
        (self.issue / "Pages").mkdir(parents=True)
        (self.issue / "Pages/01.png").write_bytes(b"page")
        (self.issue / "shot.json").write_text(json.dumps({"cast": {"Morgan": {}}}))
        (self.issue / "panels.tsv").write_text(
            "panel_id\tpage\tshot_file\tidentity_cast\nP1\t1\tshot.json\t\n"
        )
        self.row = {"panel_id": "P1", "page": "1", "shot_file": "shot.json"}
        self.records = identity.profiles(self.issue, self.row)

    def test_portrait_precedes_off_model_pose(self):
        record = {"references": ["Art/Models/pose.png", "Art/Sources/Morgan.png", "Art/Characters/study.png"]}
        with patch.object(identity, "STYLE", {"portrait_prefix": "Art/Sources/"}):
            self.assertEqual(identity.portrait_first(record), ["Art/Sources/Morgan.png", "Art/Models/pose.png", "Art/Characters/study.png"])
        self.assertEqual(record["references"][0], "Art/Models/pose.png")

    def test_draft_and_visible_or_hidden(self):
        self.assertEqual(
            identity.draft(self.records),
            {"Morgan": {"eyes": {"observed": "", "evidence": ""}}},
        )
        for value, evidence in [
            ("red", "red iris visible"),
            ("hidden", "eyes behind hood"),
        ]:
            identity.verify(
                "P1",
                self.records,
                {"Morgan": {"eyes": {"observed": value, "evidence": evidence}}},
            )
        for value, evidence in [("gold", "gold iris"), ("hidden", ""), ("", "visible")]:
            with self.assertRaisesRegex(ValueError, "P1 Morgan eyes"):
                identity.verify(
                    "P1",
                    self.records,
                    {"Morgan": {"eyes": {"observed": value, "evidence": evidence}}},
                )

    def test_missing_and_unexpected(self):
        for observations in [
            {},
            {"Morgan": {}},
            {"Morgan": {"ears": {}}},
            {"Other": {}},
        ]:
            with self.assertRaises(ValueError):
                identity.verify("P1", self.records, observations)
        with self.assertRaisesRegex(ValueError, "unknown"):
            identity.profiles(
                self.issue, {"panel_id": "P1", "identity_cast": "Unknown"}
            )
        identity.verify("P1", {}, {})
        with self.assertRaisesRegex(ValueError, "declare identity_cast"):
            identity.profiles(self.issue, {"panel_id": "P1", "shot_file": ""})
        self.assertEqual(
            identity.profiles(
                self.issue, {"panel_id": "P1", "shot_file": "", "identity_cast": "none"}
            ),
            {},
        )
        self.assertEqual(
            identity.profiles(
                self.issue,
                {"panel_id": "P1", "shot_file": "", "identity_cast": "Morgan"},
            ),
            self.records,
        )

    def test_receipt_tracks_only_selected_profiles_and_panel(self):
        initial = identity.receipt("P1", "proof", self.records)
        self.assertNotEqual(initial, identity.receipt("P2", "proof", self.records))
        self.assertNotEqual(initial, identity.receipt("P1", "new proof", self.records))
        registry = json.loads(self.registry.read_text())
        registry["Other"] = {"references": [], "traits": {}}
        self.registry.write_text(json.dumps(registry))
        self.assertEqual(
            initial,
            identity.receipt("P1", "proof", identity.profiles(self.issue, self.row)),
        )
        registry["Morgan"]["traits"]["eyes"]["value"] = "blue"
        self.registry.write_text(json.dumps(registry))
        self.assertNotEqual(
            initial,
            identity.receipt("P1", "proof", identity.profiles(self.issue, self.row)),
        )

    def test_review_rejects_changed_reference(self):
        prepare(self.issue)
        draft = self.issue / "Review.draft.json"
        entry = json.loads(draft.read_text())["P1"]
        entry.update(
            status="pass",
            continuity="still",
            hands="none",
            **dict.fromkeys(ART, "visible"),
        )
        entry["identity"]["Morgan"]["eyes"] = {
            "observed": "red",
            "evidence": "red iris",
        }
        (self.issue / "Review.json").write_text(json.dumps({"P1": entry}))
        review(self.issue, [self.row])
        self.image.write_bytes(b"changed reference")
        with self.assertRaisesRegex(ValueError, "identity references changed"):
            review(self.issue, [self.row])
        draft.unlink()
        prepare(self.issue)
        self.assertEqual(
            json.loads(draft.read_text())["P1"]["identity"]["Morgan"]["eyes"][
                "observed"
            ],
            "",
        )
