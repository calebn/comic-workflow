import unittest

from read_story import reading_view


class ReadStoryTest(unittest.TestCase):
    def test_separates_narration_from_lettering_and_notes(self):
        story = """# Example
## Reading draft
### 1 · The door
1. Black. **THOOM.**

   **Caption** — Even the rain was gone.
   **Caption** — One train left.

2. **Morgan** — Hello? **On the wall** — Midnight.
### 2 · The note
1. **Note** — For the light of my life.
## Editorial notes
**Caption** — Ignore me.
"""
        self.assertEqual(
            reading_view(story, "captions"),
            "### 1 · The door\nEven the rain was gone.\nOne train left.",
        )
        self.assertEqual(
            reading_view(story, "without-captions"),
            "### 1 · The door\n1. Black. **THOOM.**\n"
            "2. **Morgan** — Hello? **On the wall** — Midnight.\n"
            "### 2 · The note\n1. **Note** — For the light of my life.",
        )

    def test_silent_story(self):
        self.assertEqual(reading_view("## Reading draft\n1. Rain.", "captions"), "")

    def test_missing_or_empty_draft(self):
        for source in ("# Intro", "## Reading draft\n\n## Notes"):
            with self.assertRaisesRegex(ValueError, "Reading draft"):
                reading_view(source, "captions")

    def test_ambiguous_lettering_is_flagged(self):
        for line in ("1. Black. **Caption** — Silence.", "**Caption** — ",
                     "**Second caption** — Wait.", "**Caption** — One. **Morgan** — Hi."):
            with self.assertRaisesRegex(ValueError, "line 2"):
                reading_view("## Reading draft\n" + line, "without-captions")
