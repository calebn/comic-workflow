import json
import tempfile
import unittest
from pathlib import Path

import proof_state
from check_issue import ROOT, check
from continuity_review import proof_hash
from identity import receipt
from panel_review import run
from PIL import Image
from scene_review import ART, BOARD, create, fingerprint, gather, index, sha
from test_panel_review import verdict, write_reports
from test_script_review import approved_fixture


class IssueTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.issue = Path(tmp.name)
        approved_fixture(self.issue)
        self.index = self.issue / "panels.tsv"
        self.header = (ROOT / "Templates/panels.tsv").read_text()
        self.row = "S02-001\t1\t1\t2\t01:12\tDM\tArrival\tScarf\t\tflat\tnone\n"
        (self.issue / "Pages").mkdir()
        (self.issue / "Pages/01.png").touch()

        self.index.write_text(self.header + self.row)
        self.scene = self.issue / "Scenes/arrival"
        self.ref = self.issue / "street.png"
        Image.new("RGB", (1280, 500)).save(self.ref)
        create(
            self.scene / "plan.json",
            {
                "intent": "Let the empty street set up the knock.",
                "space": "Gate",
                "source": "DM 01:12",
                "entry": "arrive",
                "exit": "enter",
                "landmarks": "gate",
                "references": ["street.png"],
                "panels": [
                    {
                        "id": "S02-001",
                        "direction": {
                            "beat": "An empty street.",
                            "focus": "The lit gate.",
                            "framing": "A narrow strip beneath the eaves.",
                            "cut": "Hold the stillness until the knock.",
                            "acting": {},
                        },
                        "insert": "street.png",
                        "insert_kind": "handout",
                        "reason": "player street handout only",
                        "environment": {
                            "gate": "closed",
                            "weather": "rain",
                            "light": "lamps",
                        },
                        "change": "dusk",
                    }
                ],
            },
        )
        _, digest = gather(self.issue, self.scene, index(self.issue))
        board = self.scene / "board.jpg"
        board.write_bytes(b"street")
        create(
            self.scene / "review.json",
            {
                "digest": fingerprint([digest, sha(board)]),
                "status": "pass",
                "environment": "Two fixed posts on the street.",
                "director": "test director",
                "takes": {"S02-001": "A thin strip of light isolates the gate."},
                "script_supervisor": "fixture reviewer",
                "handoff": "The street stays empty through the cut to the gate.",
                **dict.fromkeys(BOARD, "visible street"),
            },
        )
        create(
            self.issue / "Characters.json",
            {"previous": None, "scenes": {"arrival": []}, "changes": {}},
        )
        self.key = "S02-001"
        self.brief = dict(
            proof_state.briefs(self.issue, index(self.issue), [self.key])
        )[self.key]
        rough = proof_state.proof(self.issue, self.brief, prepare=True)
        self.rough = Path(rough["image"])
        self.clearance = Path(rough["review"])
        self.clearance.write_text(
            json.dumps(
                {
                    **json.loads(self.clearance.read_text()),
                    "status": "pass",
                    "supervisor": "fixture supervisor",
                    "continuity": "The street is empty.",
                    "silent": "The lamp draws attention to the gate.",
                }
            )
        )
        self.clean = self.issue / "Panels" / self.key / "clean.png"
        self.clean.parent.mkdir(parents=True)
        self.clean.write_bytes(self.ref.read_bytes())
        self.read_cast()
        write_reports(self.issue, "S02-001", {})
        verdict(self.issue, "S02-001")
        entry = {
            "round_receipt": run(self.issue, "S02-001", "check")["receipt"],
            "status": "pass",
            **dict.fromkeys(ART, "empty street"),
            "proof": proof_hash(self.issue, 1),
            "identity": {},
            "identity_source": receipt("S02-001", proof_hash(self.issue, 1), {}),
            "hands": "none",
            "continuity": "Wide landscape",
        }
        (self.issue / "Review.json").write_text(json.dumps({"S02-001": entry}))

    def read_cast(self):
        report = Path(proof_state.census(self.issue, self.key, prepare=True)["report"])
        report.write_text(
            json.dumps(
                {
                    **json.loads(report.read_text()),
                    "reader": "cast reader",
                    "evidence": "Only the lamp and gate.",
                    "uncertain": [],
                }
            )
        )
        return report

    def test_rough_is_small_and_required_at_delivery(self):
        with Image.open(self.rough) as image:
            self.assertEqual(image.size, (640, 250))
        with Image.open(self.ref) as image:
            self.assertEqual(image.size, (1280, 500))
        self.rough.write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "rough changed"):
            check(self.issue)

    def test_pending_proof_stops_the_round(self):
        notes = json.loads(self.clearance.read_text())
        self.clearance.write_text(json.dumps({**notes, "status": "pending"}))
        with self.assertRaisesRegex(ValueError, "rough needs review"):
            run(self.issue, self.key, "start")

    def test_unplanned_figure_cannot_pass_even_with_a_clean_verdict(self):
        path = self.read_cast()
        data = json.loads(path.read_text())
        data["observed"] = {"Ru": "Horns at the left edge."}
        path.write_text(json.dumps(data))
        write_reports(self.issue, self.key, {})
        verdict(self.issue, self.key)
        with self.assertRaisesRegex(ValueError, "inspect.*Ru"):
            run(self.issue, self.key, "accept")

    def test_director_read_is_required_even_without_actors(self):
        packet = run(self.issue, "S02-001", "start")
        frame = packet["frames"]["S02-001"]
        self.assertEqual(frame["direction"]["focus"], "The lit gate.")
        path = Path(packet["folder"]) / "director.json"
        data = json.loads(path.read_text())
        data["first_read"] = "pending"
        path.write_text(json.dumps(data))
        self.assertEqual(
            set(run(self.issue, "S02-001", "start")["assignments"]), {"director"}
        )
        with self.assertRaisesRegex(ValueError, "first_read"):
            check(self.issue)

    def test_director_finding_goes_to_judge_before_regeneration(self):
        current = run(self.issue, "S02-001", "start")
        base = Path(current["folder"])
        (base / "director.json").unlink()
        (base / "judge.json").unlink()
        write_reports(
            self.issue,
            "S02-001",
            {},
            {
                "director": [
                    {
                        "evidence": "The eye skips the gate.",
                        "repair": "Tighten the crop and retest the silhouette.",
                    }
                ]
            },
        )
        verdict(
            self.issue,
            "S02-001",
            {"director-1": {"route": "reblock", "reason": "Correct the board first."}},
        )
        result = run(self.issue, "S02-001", "check")
        self.assertEqual(result["next"], "reblock")
        self.assertIn("retest", result["actions"][0]["repair"])

    def test_missing_take_stops_delivery(self):
        path = self.scene / "review.json"
        data = json.loads(path.read_text())
        data["takes"] = {}
        path.write_text(json.dumps(data))
        with self.assertRaisesRegex(ValueError, "Director needs a take"):
            check(self.issue)

    def test_panel_requires_ink_environment_evidence(self):
        packet = run(self.issue, "S02-001", "start")
        self.assertEqual(packet["frames"]["S02-001"]["location"]["name"], "Gate")
        path = Path(packet["folder"]) / "staging.json"
        data = json.loads(path.read_text())
        del data["environment"]
        path.write_text(json.dumps(data))
        with self.assertRaisesRegex(ValueError, "environment"):
            check(self.issue)

    def test_unsigned_board_stops_delivery(self):
        path = self.scene / "review.json"
        data = json.loads(path.read_text())
        del data["script_supervisor"]
        path.write_text(json.dumps(data))
        with self.assertRaisesRegex(ValueError, "Script Supervisor"):
            check(self.issue)

    def test_scene_missing(self):
        (self.scene / "plan.json").unlink()
        with self.assertRaisesRegex(ValueError, "No reviewed scene"):
            check(self.issue)

    def test_revised_reference(self):
        self.ref.write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "changed"):
            check(self.issue)

    def test_missing_review(self):
        self.index.write_text(self.header + self.row)
        (self.issue / "Review.json").unlink()
        with self.assertRaisesRegex(ValueError, "Missing Review"):
            check(self.issue)

    def test_flat(self):
        self.index.write_text(self.header + self.row)
        self.assertIn("1 flat", check(self.issue))

    def test_duplicate(self):
        self.index.write_text(self.header + self.row * 2)
        with self.assertRaisesRegex(ValueError, "Repeated"):
            check(self.issue)

    def test_layered(self):
        self.index.write_text(self.header + self.row.replace("flat", "layered"))
        with self.assertRaisesRegex(ValueError, "editable master"):
            check(self.issue)
        folder = self.issue / "Panels/S02-001"
        folder.mkdir(parents=True, exist_ok=True)
        for name in ("master.kra", "clean.png", "lettering.txt"):
            (folder / name).write_bytes(b"art")
        with self.assertRaisesRegex(ValueError, "run census"):
            check(self.issue)
        self.read_cast()
        with self.assertRaisesRegex(ValueError, "new review round"):
            check(self.issue)
        write_reports(self.issue, "S02-001", {})
        verdict(self.issue, "S02-001")
        path = self.issue / "Review.json"
        data = json.loads(path.read_text())
        data["S02-001"]["round_receipt"] = run(self.issue, "S02-001", "check")[
            "receipt"
        ]
        path.write_text(json.dumps(data))
        self.assertIn("1 layered", check(self.issue))

    def test_missing_page(self):
        self.index.write_text(self.header + self.row)
        (self.issue / "Pages/02.png").touch()
        with self.assertRaisesRegex(ValueError, "Page files"):
            check(self.issue)

    def test_invalid_clock(self):
        self.index.write_text(self.header + self.row.replace("01:12", "01:78"))
        with self.assertRaisesRegex(ValueError, "clock"):
            check(self.issue)


if __name__ == "__main__":
    unittest.main()
