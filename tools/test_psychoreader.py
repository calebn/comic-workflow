"""Reader coordinates and release package regressions."""

import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from psychoreader import check_proof, check_sources, export, panels, render_panel
from scene_review import FIRST, load


class ReaderTest(unittest.TestCase):
    def test_fullscreen_requires_the_clean_crop_even_for_narrow_panels(self):
        with TemporaryDirectory() as tmp:
            issue = Path(tmp)
            crop = issue / "Panels/S02-001/clean.png"
            crop.parent.mkdir(parents=True)
            for pixels in (None, "1800x320", "430x2047", "2048x200", "300x2600"):
                with self.subTest(size=pixels):
                    if pixels:
                        subprocess.run(["magick", "-size", pixels, "xc:blue", crop], check=True)
                    if pixels in ("2048x200", "300x2600"):
                        check_sources(issue, ["S02-001"])
                    else:
                        with self.assertRaisesRegex(ValueError, "S02-001.*2048"):
                            check_sources(issue, ["S02-001"])

    def test_reading_order_and_coordinates(self):
        frames = panels([[40, 30], [70]], 100, 70)
        self.assertEqual(
            [(p["center"]["x"], p["center"]["y"]) for p in frames],
            [(15, 20), (65, 20), (50, 55)],
        )
        self.assertEqual(frames[2]["dimensions"], {"w": 100, "h": 30})

    def test_rejects_bad_gutters_and_partial_pages(self):
        for rows in (
            [],
            [[50]],
            [[71]],
            [[40], [40]],
            [[70, 40, 30]],
            [[70, 100]],
            [[70, 0]],
        ):
            with self.subTest(rows=rows), self.assertRaises(ValueError):
                panels(rows, 100, 70)

    def test_panel_crop_uses_the_lettered_page_bounds(self):
        from reportlab.pdfgen.canvas import Canvas

        with TemporaryDirectory() as tmp:
            path = Path(tmp)
            pdf = path / "source.pdf"
            canvas = Canvas(str(pdf), pagesize=(512, 768))
            canvas.setFillColorRGB(1, 0, 0)
            canvas.rect(0, 0, 256, 768, stroke=0, fill=1)
            canvas.setFillColorRGB(0, 0, 1)
            canvas.rect(256, 0, 256, 768, stroke=0, fill=1)
            canvas.save()
            output = path / "panel.jpg"
            frame = {"center": {"x": 768, "y": 384}, "dimensions": {"w": 512, "h": 768}}
            render_panel(pdf, output, frame)
            sample = subprocess.check_output(
                ["magick", str(output), "-format", "%[pixel:p{680,1024}]", "info:"],
                text=True,
            )
            self.assertEqual(sample, "srgb(0,0,254)")

    def test_changed_source_fails_the_proof_check(self):
        from reportlab.pdfgen.canvas import Canvas

        with TemporaryDirectory() as tmp:
            path = Path(tmp)
            pdf = path / "source.pdf"
            canvas = Canvas(str(pdf), pagesize=(512, 768))
            canvas.rect(50, 50, 30, 30, fill=1)
            canvas.save()
            proof = path / "proof.png"
            subprocess.run(
                ["magick", "-size", "1024x1536", "xc:white", str(proof)], check=True
            )
            with self.assertRaisesRegex(ValueError, "differs from approved proof"):
                check_proof(pdf, proof, path / "fresh")

    def test_stops_before_publishing_mismatched_panel_counts(self):
        with (
            TemporaryDirectory() as tmp,
            patch("psychoreader.load", return_value=[[[1536]]] * 12),
        ):
            dest = Path(tmp) / "stage"
            with self.assertRaisesRegex(ValueError, "Panel count mismatch on page 1"):
                export(FIRST / "Edition 2", 1, dest)
            self.assertFalse(dest.exists())

    def test_release_includes_only_reader_assets(self):
        with TemporaryDirectory() as tmp:
            dest = Path(tmp) / "stage"
            edition = FIRST / "Edition 2"
            export(edition, 1, dest)
            public = dest / "public/curse-of-strahd/issue1"
            pages = load(public / "config.json")["pages"]
            self.assertEqual(
                [len(page["panels"]) for page in pages],
                [5, 7, 9, 7, 4, 5, 5, 5, 7, 5, 5, 5],
            )
            reach = pages[1]["panels"][-1]
            self.assertEqual(reach["dimensions"], {"w": 1024, "h": 211})
            street, gate = pages[2]["panels"][3:5]
            self.assertEqual(street["center"], {"x": 188, "y": 524.5})
            self.assertEqual(gate["dimensions"], {"w": 648, "h": 341})
            self.assertEqual(pages[4]["panels"][2]["dimensions"], {"w": 1024, "h": 680})
            expected = {
                public / "config.json",
                dest / "images/comics/curse-of-strahd/issue1/cover.jpg",
            }
            for i, page in enumerate(pages):
                self.assertEqual(page["imageUrl"], f"/curse-of-strahd/issue1/{i}.jpg")
                expected.add(public / f"{i}.jpg")
                for j, panel in enumerate(page["panels"]):
                    path = public / "panels" / f"{i}-{j}.jpg"
                    self.assertEqual(
                        panel["imageUrl"],
                        f"/curse-of-strahd/issue1/panels/{i}-{j}.jpg",
                    )
                    size = subprocess.check_output(
                        ["magick", "identify", "-format", "%w %h", str(path)], text=True
                    )
                    width, height = map(int, size.split())
                    self.assertEqual(max(width, height), 2048)
                    source = panel["dimensions"]
                    expected_height = source["h"] * width / source["w"]
                    self.assertLessEqual(abs(height - expected_height), 1)
                    expected.add(path)
            self.assertEqual({p for p in dest.rglob("*") if p.is_file()}, expected)
            cover = dest / "images/comics/curse-of-strahd/issue1/cover.jpg"
            expected_cover = subprocess.check_output(
                ["magick", edition / "Cover.png", "-strip", "-sampling-factor",
                 "4:4:4", "-quality", "94", "-resize", "640x>", "jpg:-"]
            )
            self.assertEqual(cover.read_bytes(), expected_cover)
            with self.assertRaisesRegex(ValueError, "new staging folder"):
                export(edition, 1, dest)


if __name__ == "__main__":
    unittest.main()
