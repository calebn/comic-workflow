import unittest

import locations


class SurfaceCueTests(unittest.TestCase):
    def setUp(self):
        self.card = {
            "states": {"growth": ["hidden", "rising", "folding"]},
            "hinges": {},
            "surface_cues": {"growth": {
                "hidden": "Hold behind cloth",
                "rising": "Tapered tip above sill",
                "folding": "Tip folds down outside glass",
            }},
        }
        self.shot = {"set": "Room", "continuity_version": 1,
                     "environment": {"growth": "folding"}}

    def check(self):
        locations.state("Room", self.card, self.shot, {"id": "test"})

    def test_missing_or_previous_phase_is_rejected(self):
        for cue in (None, {"growth": "Tapered tip above sill"}):
            self.shot["surface_cues"] = cue
            with self.assertRaisesRegex(ValueError, "Tip folds down"):
                self.check()

    def test_registered_cue_and_legacy_card(self):
        self.shot["surface_cues"] = {"growth": "Tip folds down outside glass"}
        self.check()
        del self.shot["surface_cues"], self.card["surface_cues"]
        self.check()

    def test_unmapped_state_is_rejected(self):
        del self.card["surface_cues"]["growth"]["hidden"]
        with self.assertRaisesRegex(ValueError, "every growth state"):
            self.check()
