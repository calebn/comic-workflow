import unittest

from repair_progress import evaluate


def attempt(n, status="unchanged", technique="crop", new=()):
    return {
        "attempt": str(n),
        "technique": technique,
        "targets": ["face"],
        "comparison": {"face": status},
        "new_defects": list(new),
        "evidence": "Independent comparison against the retained proof.",
    }


class ProgressTest(unittest.TestCase):
    def evaluate(self, *attempts):
        return evaluate({"defects": ["face"], "attempts": list(attempts)})

    def test_retains_improvement_and_changes_repeated_technique(self):
        result = self.evaluate(attempt(1, "improved"), attempt(2, "improved"))
        self.assertEqual(result["retained"], "2")
        self.assertEqual(result["stalled"], 0)
        self.assertEqual(result["next"], "change_technique")
        self.assertEqual(result["change_technique"], ["face"])
        self.assertEqual(
            self.evaluate(attempt(1, "improved"), attempt(2, "resolved"))["next"],
            "resolved",
        )

    def test_regression_reverts_even_if_target_improves(self):
        result = self.evaluate(
            attempt(1, "improved"), attempt(2, "resolved", new=["hat"])
        )
        self.assertTrue(result["revert"])
        self.assertEqual(result["retained"], "1")
        self.assertEqual(result["remaining"], ["face"])
        self.assertEqual(result["stalled"], 1)

    def test_investigation_and_escalation_count_actual_attempts(self):
        attempts = [attempt(n, technique=str(n)) for n in range(1, 9)]
        self.assertEqual(self.evaluate(*attempts[:3])["next"], "investigate")
        result = self.evaluate(*attempts)
        self.assertEqual(result["attempts"], 8)
        self.assertEqual(result["next"], "escalate")
        with self.assertRaises(ValueError):
            self.evaluate(attempts[0], attempts[0])

    def test_progress_resets_consecutive_stalls(self):
        result = self.evaluate(
            attempt(1), attempt(2), attempt(3, "improved", "neutral pose")
        )
        self.assertEqual(result["stalled"], 0)
        self.assertEqual(result["next"], "continue")

    def test_fresh_finding_retains_the_panel_attempt_count(self):
        history = [attempt(n, "improved", str(n)) for n in range(6)]
        history.append(attempt(6, "resolved"))
        with self.assertRaises(ValueError):
            self.evaluate(*history, attempt(7))
        final = dict(attempt(7), reopened=["face"])
        result = self.evaluate(*history, final)
        self.assertEqual(result["attempts"], 8)
        self.assertEqual(result["next"], "escalate")
        self.assertEqual(result["retained"], "6")
        with self.assertRaises(ValueError):
            self.evaluate(attempt(0), final)
