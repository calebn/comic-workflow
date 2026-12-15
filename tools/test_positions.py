import json
import shutil
import tempfile
import unittest
from pathlib import Path

from positions import changes, require_models
from scene_review import ROOT, board, create, index, load, ready, stage
from test_script_review import approved_fixture


class PositionsTest(unittest.TestCase):
    def test_visible_cast_always_requires_models(self):
        row = {"panel_id": "B", "identity_cast": "Ru,Aethelgard"}
        with self.assertRaisesRegex(ValueError, "Aethelgard, Ru.*3D"):
            require_models(row, {})
        with self.assertRaisesRegex(ValueError, "Aethelgard.*3D"):
            require_models(row, {"cast": {"Ru": {}}})
        require_models(row, {"cast": {"Ru": {}, "Aethelgard": {}}})
        require_models(dict(row, identity_cast="none"), {})

    def test_camera_cut_does_not_move_actor_or_attached_item(self):
        shot = {
            "cast": {"Ru": {"position": [1, 0, 0]}},
            "props": [
                {
                    "name": "Scarf worn",
                    "owner": "Ru",
                    "bone": "Chest",
                    "position": [0, 0, 1],
                }
            ],
        }
        other = dict(shot, camera={"position": [-2, 0, 1]})
        moved = dict(other, cast={"Ru": {"position": [2, 0, 0]}})
        result = dict(
            changes(
                [
                    ("gate", shot, {"id": "A"}),
                    ("gate", other, {"id": "B"}),
                    ("gate", moved, {"id": "C"}),
                ]
            )
        )
        self.assertFalse(result["B"])
        self.assertEqual(list(result["C"]), ["C actor Ru from B"])

    def test_scarf_survives_a_cutaway_and_changes_hands(self):
        def scarf(actor, hand):
            return {
                "props": [
                    {
                        "name": "Scarf held",
                        "owner": actor,
                        "bone": hand,
                        "position": [0, 0, 0],
                    }
                ]
            }

        result = dict(
            changes(
                [
                    (
                        "gate",
                        scarf("Aethelgard", "Hand.L"),
                        {"id": "A", "items": {"lace": "Ru right"}},
                    ),
                    ("gate", {}, {"id": "B"}),
                    (
                        "door",
                        scarf("Ru", "Hand.R"),
                        {"id": "C", "items": {"lace": "on counter"}},
                    ),
                    (
                        "door",
                        {"props": [{"name": "Scarf flying", "position": [0, 1, 2]}]},
                        {"id": "D"},
                    ),
                ]
            )
        )
        self.assertEqual(
            set(result["C"]), {"C prop Scarf from A", "C item lace from A"}
        )
        self.assertEqual(result["C"]["C prop Scarf from A"]["after"]["holder"], "Ru")
        self.assertIn("D prop Scarf from C", result["D"])

    def test_distinct_instances(self):
        doll = {"name": "Doll", "position": [1, 0, 0]}
        with self.assertRaisesRegex(ValueError, "duplicate"):
            list(changes([("room", {"props": [doll, doll]}, {"id": "A"})]))
        other = dict(doll, track="other doll")
        self.assertEqual(
            dict(changes([("room", {"props": [doll, other]}, {"id": "A"})])), {"A": {}}
        )

    def test_handoff_across_two_scene_plans_and_changed_prior_prop(self):
        with tempfile.TemporaryDirectory() as temp:
            issue = Path(temp)
            approved_fixture(issue)
            demo = ROOT / "Examples/Gate"
            shutil.copytree(demo / "Blocking", issue / "Blocking")
            shutil.copy(demo / "panels.tsv", issue)
            original = demo / "Scenes/gate-rat"
            plan = load(original / "plan.json")
            for i, name in enumerate(("pickup", "launch")):
                beat = plan["panels"][i]
                beat["items"] = {"lace": "table" if i else "pocket"}
                create(
                    issue / "Scenes" / name / "plan.json",
                    dict(plan, references=["panels.tsv"], panels=[beat]),
                )
            board(issue, "launch")
            path = issue / "Scenes/launch/review.json"
            receipt = load(path)
            self.assertEqual(
                set(receipt["moves"]),
                {"S01-116 prop Rat from S01-115", "S01-116 item lace from S01-115"},
            )
            approved = load(original / "review.json")
            approved["takes"] = {"S01-116": approved["takes"]["S01-116"]}
            approved["digest"] = receipt["digest"]
            approved["moves"] = receipt["moves"]
            for record in approved["moves"].values():
                record["reason"] = "Recorded transfer in the gate test."
            path.write_text(json.dumps(approved))
            rows = index(issue)
            ready(issue, rows, "S01-116")
            changed = load(path)
            changed["moves"]["S01-116 prop Rat from S01-115"]["after"]["position"][
                0
            ] += 1
            path.write_text(json.dumps(changed))
            with self.assertRaisesRegex(ValueError, "restore the staged marks"):
                ready(issue, rows, "S01-116")
            changed["moves"].clear()
            path.write_text(json.dumps(changed))
            with self.assertRaisesRegex(ValueError, "restore movement records"):
                ready(issue, rows, "S01-116")
            path.write_text(json.dumps(approved))
            previous = issue / "Scenes/pickup/plan.json"
            data = load(previous)
            data["panels"][0]["items"]["lace"] = "chair"
            previous.write_text(json.dumps(data))
            with self.assertRaisesRegex(ValueError, "launch changed"):
                ready(issue, rows, "S01-116")

    def test_shotless_actor_stops_before_blender(self):
        with tempfile.TemporaryDirectory() as temp:
            issue = Path(temp)
            approved_fixture(issue)
            (issue / "panels.tsv").write_text(
                "panel_id\tshot_file\tidentity_cast\nS02-001\t\tRu\n"
            )
            create(issue / "Scenes/arrival/plan.json", {"panels": [{"id": "S02-001"}]})
            with self.assertRaisesRegex(ValueError, "Ru.*3D"):
                stage(issue, "arrival", "unused")

    def test_door_hat_and_shield_keep_state_across_cutaways(self):
        def scene(angle, socket, shield):
            return {
                "door_angle": angle,
                "cast": {
                    "Krustus": {"position": [0, 0, 0], "hat": {"socket": socket}},
                    "Regnor": {"position": [1, 0, 0], "shield": shield},
                },
            }

        result = dict(
            changes(
                [
                    ("Den", scene(0, "Head", "carried"), {"id": "A"}),
                    ("corridor", {}, {"id": "B"}),
                    ("Den", scene(0.4, "Hand.R", "stowed"), {"id": "C"}),
                ]
            )
        )
        self.assertEqual(
            set(result["C"]),
            {"C door Den from A", "C hat Krustus from A", "C shield from A"},
        )
