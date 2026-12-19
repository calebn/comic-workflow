import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from scene_review import board, plan, ready, stage
from script_review import decide, present, require_script

STORY = "# Test\n## Reading draft\n### 1 · Loft\n1. Rain.\n## Notes\nPrivate source."


def approved_fixture(issue):
    (issue / "Story.md").write_text(STORY)
    token, _ = present(issue)
    decide(issue, "approve", token, "Approve this script")


class ScriptTest(unittest.TestCase):
    def test_ordinal_approval_matches_only_current_revision(self):
        with TemporaryDirectory() as tmp:
            issue = Path(tmp)
            (issue / "Story.md").write_text(STORY)
            token, _ = present(issue)
            reply = "I approve the second draft!"
            with self.assertRaises(ValueError):
                decide(issue, "approve", token, reply)
            decide(issue, "revise", token, "Revise the ending")
            (issue / "Story.md").write_text(STORY.replace("Rain.", "Snow."))
            token, _ = present(issue)
            for other in ("I approve the first draft", "I approve the second draft but change it"):
                with self.assertRaises(ValueError):
                    decide(issue, "approve", token, other)
            decide(issue, "approve", token, reply)
            self.assertEqual(require_script(issue), token)

    def test_imperative_approval_requires_exact_revision(self):
        with TemporaryDirectory() as tmp:
            issue = Path(tmp)
            (issue / "Story.md").write_text(STORY)
            token, path = present(issue)
            for reply in ("Approve draft 002", "Approve draft 001 if revised"):
                with self.assertRaises(ValueError):
                    decide(issue, "approve", token, reply)
            decide(issue, "approve", token, "Approve draft 001")
            self.assertIn("Approve draft 001", (path.parent / "decision.json").read_text())
            self.assertEqual(require_script(issue), token)

    def test_numbered_approval_matches_current_draft(self):
        with TemporaryDirectory() as tmp:
            issue = Path(tmp)
            (issue / "Story.md").write_text(STORY)
            token, path = present(issue)
            for reply in ("I approve Draft 002", "I approve Draft 001, but change it"):
                with self.assertRaises(ValueError):
                    decide(issue, "approve", token, reply)
            reply = "I approve Draft 001, let's move forward with production."
            decide(issue, "approve", token, reply)
            self.assertIn(reply, (path.parent / "decision.json").read_text())
            self.assertEqual(require_script(issue), token)

    def test_template_and_missing_story_stop_production(self):
        with TemporaryDirectory() as tmp:
            issue = Path(tmp)
            with self.assertRaisesRegex(ValueError, "Story.md"):
                require_script(issue)
            (issue / "Story.md").write_text(
                (Path(__file__).resolve().parents[1] / "starter/Story.md").read_text()
            )
            with self.assertRaisesRegex(ValueError, "template"):
                present(issue)

    def test_conversation(self):
        with TemporaryDirectory() as tmp:
            issue = Path(tmp)
            story = issue / "Story.md"
            story.write_text(STORY)
            token, path = present(issue)
            self.assertNotIn("Private", path.read_text())
            self.assertEqual(present(issue), (token, path))
            for reply in ("", "Looks good", "Approve this script but cut the ending"):
                with self.assertRaises(ValueError):
                    decide(issue, "approve", token, reply)
            for command in (
                lambda: require_script(issue),
                lambda: plan(issue, "loft", ["A"]),
                lambda: stage(issue, "loft", "unused"),
                lambda: board(issue, "loft"),
                lambda: ready(issue, {}),
            ):
                with self.assertRaisesRegex(ValueError, "approval"):
                    command()
            decide(issue, "revise", token, "Open with thunder")
            with self.assertRaises(FileExistsError):
                decide(issue, "approve", token, "Approve this script")
            story.write_text(STORY.replace("Rain.", "Thunder."))
            new, other = present(issue)
            self.assertNotEqual(path, other)
            with self.assertRaisesRegex(ValueError, "version"):
                decide(issue, "approve", token, "Approve this script")
            decide(issue, "approve", new, "Approve this script")
            self.assertEqual(require_script(issue), new)
            story.write_text(story.read_text() + "\nNotes only.")
            self.assertEqual(require_script(issue), new)
            story.write_text(STORY)
            with self.assertRaisesRegex(ValueError, "Present"):
                require_script(issue)
