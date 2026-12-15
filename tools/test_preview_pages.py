import tempfile
import unittest
from pathlib import Path

try:
    from preview_pages import documents, render
except ModuleNotFoundError as exc:
    if exc.name != "lxml":
        raise
    documents = None


@unittest.skipIf(documents is None, "lxml is optional")
class PreviewPagesTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.issue = self.root / "issue"
        (self.issue / "Pages").mkdir(parents=True)
        (self.issue / "Pages" / "page.png").write_bytes(b"image")

    def build(self, body):
        (self.issue / "Read.html").write_text(body)
        return documents(self.issue, self.root)

    def test_fallback_and_render(self):
        templates, assets = documents(self.issue, self.root)
        self.assertEqual(len(assets), 1)
        output = render(
            templates["read.html"], {key: "/private/image" for key in assets}
        )
        self.assertIn(b"/private/image", output)

    def test_rejects_unsafe_inputs(self):
        image = '<img src="Pages/page.png">'
        for extra in (
            "<script>alert(1)</script>",
            '<a href="%2Fetc/passwd">x</a>',
            "<style>p{background:u\\72l(x)}</style>",
            "<p>api_key=secretvalue</p>",
            '<a href="#missing">x</a>',
        ):
            with self.subTest(extra=extra), self.assertRaises(ValueError):
                self.build(image + extra)

    def test_valid_fragment(self):
        templates, _ = self.build(
            '<img src="Pages/page.png"><p id="here">Hi</p><a href="#here">go</a>'
        )
        self.assertIn("#here", templates["read.html"])


if __name__ == "__main__":
    unittest.main()
