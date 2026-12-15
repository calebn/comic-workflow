import json
import unittest
from tempfile import TemporaryDirectory
from pathlib import Path
from unittest.mock import Mock

from balloon_geometry import balloon_path, check_geometry
from letter_issue import (
    lettering_layout,
    lines_from_draft,
    place_art,
    register_fonts,
    story_path,
    validate,
)


class LetteringTest(unittest.TestCase):
    def test_new_issue_uses_its_own_story(self):
        with TemporaryDirectory() as tmp:
            issue = Path(tmp)
            story = issue / "Story.md"
            story.write_text("# Issue 2\n## Reading draft\n### 1 · Hall\n**Ru** — Hello.")
            self.assertEqual(lines_from_draft(story_path(issue)), {"01": [("Ru", "Hello.")]})

    def test_all_pages(self):
        issue = Path(__file__).resolve().parents[1] / "Issues/001 - Five Hours Left"
        script = lines_from_draft(issue / "Story revision.md")
        self.assertEqual(len(script), 12)
        self.assertEqual([line[0] for line in script["07"]], ["Wulfric", "Krustus"])
        self.assertEqual(
            script["08"][-1],
            (
                "Regnor",
                "Do we want to go upstairs? I hate to leave a floor unexplored.",
            ),
        )
        for page, expected in script.items():
            with self.subTest(page=page):
                spec = json.loads(
                    (issue / "Edition 2/Lettering" / f"{page}.json").read_text()
                )
                validate(spec, expected, page)

    def test_edition_three_targets_match_the_approved_lettering(self):
        edition = (
            Path(__file__).resolve().parents[1]
            / "Issues/001 - Five Hours Left/Edition 3"
        )
        script = lines_from_draft(story_path(edition))
        geometry = json.loads((edition / "Lettering geometry.json").read_text())
        self.assertEqual(geometry.keys(), script.keys())
        register_fonts()
        for page, expected in script.items():
            with self.subTest(page=page):
                spec = json.loads((edition / "Lettering" / f"{page}.json").read_text())
                shapes = [
                    lettering_layout(item)[:3] if len(item) > 2 else None for item in spec
                ]
                validate(spec, expected, page)
                check_geometry(page, spec, shapes, geometry[page])

    def test_geometry_checks_the_target_and_the_drawn_outline(self):
        balloon = ["Ru", "Over here.", 300, 120, 20, 418, 120]
        shape = ("speech", 70, 30)
        geometry = {
            "mouths": {"0": [446, 120]},
            "keep_clear": {"Ru’s face": [430, 100, 462, 137]},
        }
        check_geometry("01", [balloon], [shape], geometry)
        with self.assertRaisesRegex(ValueError, "points away"):
            check_geometry("01", [balloon[:-2] + [182, 120]], [shape], geometry)
        with self.assertRaisesRegex(ValueError, "covers Ru’s face"):
            check_geometry("01", [balloon[:-2] + [437, 120]], [shape], geometry)
        with self.assertRaisesRegex(ValueError, "tail longer"):
            check_geometry(
                "01", [balloon[:-2] + [505, 120]], [shape],
                {"mouths": {"0": [530, 120]}},
            )
        with self.assertRaisesRegex(ValueError, "covers Ru’s face"):
            caption = ["Caption", "At the gate.", 430, 120, 20]
            check_geometry(
                "01", [caption], [("box", 70, 30)],
                {"keep_clear": geometry["keep_clear"]},
            )
        with self.assertRaisesRegex(ValueError, "overlaps earlier lettering"):
            spec = [["Caption", "At the gate.", 300, 120, 20], balloon]
            check_geometry(
                "01", spec, [("box", 70, 30), shape],
                {"mouths": {"1": [446, 120]}},
            )

    def test_missing_or_changed_speech(self):
        for entry in (
            ["Ru", "My scarf."],
            ["Regnor", "My scarf.", 12, 12, 1],
            ["Ru", "A scarf.", 12, 12, 1],
        ):
            with self.assertRaises(ValueError):
                validate([entry], [("Ru", "My scarf.")], "01")

    def test_breaks_and_embedded_text(self):
        validate(
            [
                ["FX", "THOOM.", 200, 220, 50],
                ["Ru", "My|scarf.", 150, 200, 22, 260, 250],
                ["Note", "A note."],
            ],
            [("Ru", "My scarf."), ("Note", "A note.")],
            "01",
        )

    def test_tail_is_part_of_one_closed_outline(self):
        for dx, dy in [(200, 60), (-160, -53), (0, 121), (0, -145)]:
            path = Mock()
            balloon_path(path, 115, 57, dx, dy)
            path.moveTo.assert_called_once()
            path.close.assert_called_once()
            first, second = path.curveTo.call_args_list
            self.assertEqual(first.args[-2:], (dx, dy))
            self.assertEqual(second.args[-2:], path.moveTo.call_args.args)
            for x, y in [path.moveTo.call_args.args, path.lineTo.call_args.args]:
                self.assertAlmostEqual(abs(x / 115) ** 2.6 + abs(y / 57) ** 2.6, 1)

    def test_interior_tail_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "inside"):
            balloon_path(Mock(), 150, 65, 96, 17)

    def test_inset_top_origin_and_bounds(self):
        canvas = Mock()
        place_art(canvas, Path("root"), None, "04-02", [516, 5, 502, 353])
        canvas.drawImage.assert_called_once_with(
            "root/Art/04-02.png", 516, 1178, 502, 353
        )
        with self.assertRaisesRegex(ValueError, "outside"):
            place_art(canvas, Path("root"), None, "04-02", [516, 5, 510, 353])

    def test_reframe_preserves_scale_and_clips_to_panel(self):
        canvas = Mock()
        place_art(canvas, Path("root"), None, "05", [0, 355, 1024, 105], source_top=451)
        canvas.beginPath.return_value.rect.assert_called_once_with(0, 1076, 1024, 105)
        canvas.drawImage.assert_called_once_with("root/Art/05.png", 0, 96, 1024, 1536)
        canvas.restoreState.assert_called_once()
        with self.assertRaisesRegex(ValueError, "source"):
            place_art(
                canvas, Path("root"), None, "05", [0, 10, 1024, 100], source_top=1500
            )

    def test_full_warning_on_one_wall(self):
        edition = (
            Path(__file__).resolve().parents[1]
            / "Issues/001 - Five Hours Left/Edition 2"
        )
        panels = json.loads((edition / "inserts.json").read_text())["05"]
        (painting,) = [panel for panel in panels if panel["name"] == "05-03"]
        self.assertTrue((edition / "Art" / (painting["name"] + ".png")).is_file())
        x, y, w, h = painting["box"]
        lines = json.loads((edition / "Lettering/05.json").read_text())
        (wall,) = [item for item in lines if item[0] == "On the wall"]
        _, text, cx, cy, size = wall
        verse = text.split("|")
        self.assertEqual(len(verse), 8)
        self.assertTrue(
            x < cx < x + w and y < cy - 4.4 * size < cy + 4.4 * size < y + h
        )
        self.assertEqual(
            verse[3:5],
            [
                "Then wakes to feed his dark design.",
                "If morsels seek to flee their doom,",
            ],
        )
        self.assertNotIn("…", text)
