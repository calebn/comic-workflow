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
    def test_template_and_missing_story_stop_production(self):
        with TemporaryDirectory() as tmp:
            issue = Path(tmp)
            with self.assertRaisesRegex(ValueError, "Story.md"):
                require_script(issue)
            (issue / "Story.md").write_text(
                (Path(__file__).resolve().parents[1] / "Templates/Story.md").read_text()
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
