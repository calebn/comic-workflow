"""Regression checks for the stair panel, costume changes and starting relics."""

import unittest

from costume import SHIELD_MODEL, STATES, check_cast, check_keepsakes
from geometry import costume_pass, verify
from scene_review import FIRST, index, load, ready


class CostumeTests(unittest.TestCase):
    def test_staircase(self):
        issue = FIRST / "Edition 2"
        rows = index(issue)
        self.assertEqual(rows["S01-166"]["shot_file"], "Blocking/12-04-v03.json")
        self.assertEqual(ready(issue, rows, "S01-166")["S01-166"], "stairs")
        paint = load(issue / "inserts.json")["12"]
        x, y, w, h = next(v["box"] for v in paint if v["name"] == "12-04-cloak")
        for px, py in [(356, 1160), (365, 1209), (349, 1199)]:
            self.assertTrue(x <= px < x + w and y <= py < y + h)
        self.assertLess(x + w, 450)
        self.assertEqual(verify(issue, rows, "S01-166"), 3)
        detail = load(issue / "Geometry/plan.json")["S01-166-Aethelgard"]
        self.assertEqual(detail["status"], "pass")

    def test_costume_side_and_count(self):
        for pose in (
            {"quivers": 2},
            {"bones": {"Quiver": [0, 180, 0]}},
            {"shield": "raised"},
        ):
            with self.assertRaises(ValueError):
                check_cast({"cast": {"Aethelgard": pose}})
        for name in ("Quiver", "Bow", "Shield"):
            with self.assertRaisesRegex(ValueError, "Duplicate"):
                check_cast({"cast": {}, "props": [{"name": name}]})

    def test_state_across_a_cutaway(self):
        last = check_cast({"cast": {"Regnor": {}}})
        self.assertEqual(last, ("carried", None))
        last = check_cast({"cast": {"Ru": {}}}, last)
        for state in STATES[1:]:
            pose = {"shield": state}
            if state == "set-aside":
                pose["shield_mark"] = [1, 2, 0.2, 0]
            shot = {"cast": {"Regnor": pose}}
            with self.assertRaisesRegex(ValueError, "change"):
                check_cast(shot, last)
            pose["shield_change"] = "Regnor moves it as he approaches the door."
            last = check_cast(shot, last)
        moved = {"shield": "set-aside", "shield_mark": [2, 2, 0.2, 0]}
        with self.assertRaisesRegex(ValueError, "relocation"):
            check_cast({"cast": {"Regnor": moved}}, last)

    def test_shield_location(self):
        for pose in (
            {"shield": "vanished"},
            {"shield": "set-aside"},
            {"shield_mark": [0, 1, 1, 2]},
            {"shield": "set-aside", "shield_mark": [1, 2, 3, float("nan")]},
        ):
            with self.assertRaises(ValueError):
                check_cast({"cast": {"Regnor": pose}})

    def test_full_shield_uses_the_existing_carry_states(self):
        pose = {"shield_model": SHIELD_MODEL, "shield": "stowed"}
        self.assertEqual(check_cast({"cast": {"Regnor": pose}}), ("stowed", None))
        with self.assertRaisesRegex(ValueError, "shield owner"):
            check_cast({"cast": {"Aethelgard": pose}})
        with self.assertRaisesRegex(ValueError, "Unknown Regnor shield model"):
            check_cast({"cast": {"Regnor": {"shield_model": "compact"}}})

    def test_assignments(self):
        for name, keepsake in (
            ("Ru", "Scarf"),
            ("Aethelgard", "Banner"),
            ("Garrik", "Amber Shard"),
            ("Krustus", "Stone crest"),
            ("Regnor", "Sunrise"),
            ("Wulfric", "Wolf's Tooth"),
        ):
            check_keepsakes({"cast": {name: {"keepsake": keepsake}}})
            with self.assertRaisesRegex(ValueError, "register"):
                check_keepsakes(
                    {
                        "cast": {
                            name: {
                                "keepsake": "Sunrise"
                                if name != "Regnor"
                                else "Wolf's Tooth"
                            }
                        }
                    }
                )

    def test_approved_bearer_is_explicit_and_never_mixes_two_pendants(self):
        shot = {"sunrise_bearer": "Wulfric", "cast": {"Wulfric": {}, "Regnor": {}}}
        self.assertFalse(costume_pass(FIRST / "Edition 3", "Wulfric", shot))
        check_keepsakes(shot)
        shot["props"] = [
            {"name": name, "owner": "Wulfric"} for name in ("Sunrise", "Beam")
        ]
        check_keepsakes(shot)
        for change in (
            {"cast": {"Regnor": {}}},
            {"sunrise_bearer": "Ru"},
            {"cast": {"Wulfric": {"keepsake": "Wolf's Tooth"}}},
            {"props": [shot["props"][0], {"name": "Beam", "owner": "Regnor"}]},
        ):
            with self.assertRaises(ValueError):
                check_keepsakes({**shot, **change})

    def test_legacy_light_stays_in_archive(self):
        self.assertFalse(costume_pass(FIRST / "Edition 2", "Wulfric"))
        self.assertTrue(costume_pass(FIRST / "Future", "Wulfric"))
        props = [{"name": name, "owner": "Regnor"} for name in ("Sunrise", "Beam")]
        check_keepsakes({"cast": {"Regnor": {}}, "props": props})
        for broken in (
            [props[1]],
            [{"name": "Sunrise", "owner": "Wulfric"}],
            [{"name": "Wolf's Tooth"}],
        ):
            with self.assertRaises(ValueError):
                check_keepsakes(
                    {"cast": {"Wulfric": {}, "Regnor": {}}, "props": broken}
                )
