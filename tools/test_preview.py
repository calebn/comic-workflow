import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

try:
    import preview
except ModuleNotFoundError as error:
    if error.name not in ("boto3", "lxml", "playwright"):
        raise
    raise unittest.SkipTest(
        "install runtime/lettering.lock for preview checks"
    ) from error


class SnapshotTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = Path(directory.name)
        self.issue = root / "Issues" / "one"
        self.issue.mkdir(parents=True)
        self.state = root / "Private" / "Previews"
        self.state.mkdir(parents=True)
        self.path = self.state / ("a" * 24 + ".json")
        self.image = "img/" + "b" * 24 + ".jpg"
        self.old = "d" * 16
        self.enterContext(
            patch.dict(
                os.environ,
                {
                    "COMIC_PREVIEW_BUCKET": "example-previews",
                    "COMIC_PREVIEW_REGION": "nyc3",
                },
                clear=True,
            )
        )
        self.record = {
            "issue": "Issues/one",
            "created": 10,
            "bucket": "example-previews",
            "region": "nyc3",
            "pages": {"read.html": '<img src="@@' + self.image + '@@">'},
            "images": {self.image: "hash"},
            "links": {self.old: 200},
        }
        preview.save(self.path, self.record)
        self.writer = MagicMock()
        for target in [
            patch.object(preview, "ROOT", root),
            patch.object(preview, "STATE", self.state),
            patch.object(preview.time, "time", return_value=150),
            patch.object(
                preview.spaces,
                "client",
                return_value=MagicMock(__enter__=lambda _: self.writer),
            ),
            patch.object(preview.spaces, "private"),
            patch.object(preview.spaces, "verify_page"),
            patch.object(
                preview.spaces,
                "sign",
                side_effect=lambda _, __, p: (
                    "https://preview.invalid/" + p["Key"] + "?signature=private"
                ),
            ),
        ]:
            self.enterContext(target)
        self.duplicate = self.enterContext(patch.object(preview.spaces, "duplicate"))
        self.check = self.enterContext(patch.object(preview.preview_browser, "check"))
        self.put = self.enterContext(patch.object(preview.spaces, "put"))

    def test_renew_reads_exactly_the_image_written_by_create(self):
        def convert(assets, folder):
            (folder / "img").mkdir()
            (folder / self.image).write_bytes(b"image")
            return self.record["images"]

        with (
            patch.object(preview, "require_script"),
            patch.object(preview, "documents", return_value=(self.record["pages"], {})),
            patch.object(preview, "convert", side_effect=convert),
        ):
            created = json.loads(preview.run(self.issue, "create"))
        image, page = self.put.call_args_list
        self.assertEqual(image.args[2], b"image")
        self.assertIn(image.args[1]["Key"].encode(), page.args[2])
        preview.run(self.issue, "renew", created["id"])
        source, dest = self.duplicate.call_args.args[1:3]
        self.assertEqual(source, image.args[1])
        self.assertNotEqual(source, dest)
        self.assertIn(dest["Key"].encode(), self.put.call_args.args[2])

    def test_renew_uses_saved_art_and_only_renders_new_html(self):
        result = json.loads(preview.run(self.issue, "renew"))
        self.assertIn("signature=private", result["pages"]["read.html"])
        self.put.assert_called_once()
        self.duplicate.assert_called_once()
        source, destination = self.duplicate.call_args.args[1:3]
        self.assertIn(self.old + "/" + self.image, source["Key"])
        self.assertNotEqual(source["Key"], destination["Key"])
        self.assertIn(self.image.encode(), self.put.call_args.args[2])
        self.assertNotIn("signature", self.path.read_text())
        self.assertNotIn("signature", preview.run(self.issue, "list"))
        self.assertEqual(len(json.loads(self.path.read_text())["links"]), 2)
        self.writer.delete_objects.assert_not_called()
        self.check.assert_called_once()

    def test_browser_failure_preserves_older_links(self):
        old = self.path.read_bytes()
        self.check.side_effect = ValueError("layout")
        with self.assertRaisesRegex(ValueError, "layout"):
            preview.run(self.issue, "renew", self.path.stem)
        self.assertEqual(self.path.read_bytes(), old)
        self.writer.delete_objects.assert_not_called()

    def test_other_bucket_cannot_be_listed_renewed_or_cleaned(self):
        self.record["bucket"] = "unrelated"
        preview.save(self.path, self.record)
        before = self.path.read_bytes()
        self.assertEqual(json.loads(preview.run(self.issue, "list")), [])
        with self.assertRaisesRegex(ValueError, "No matching"):
            preview.run(self.issue, "renew", self.path.stem)
        with self.assertRaisesRegex(ValueError, "Unknown preview action"):
            preview.run(self.issue, "cleanup")
        self.assertEqual(self.path.read_bytes(), before)
        self.assertFalse(self.writer.mock_calls)
        self.duplicate.assert_not_called()
        self.put.assert_not_called()

    def test_each_renewal_uses_latest_copy_after_previous_links_expire(self):
        self.record["links"]["e" * 16] = 300
        preview.save(self.path, self.record)
        with patch.object(preview.time, "time", return_value=400):
            preview.run(self.issue, "renew")
        source, dest = self.duplicate.call_args.args[1:3]
        self.assertIn("e" * 16 + "/" + self.image, source["Key"])
        self.assertIn(dest["Key"].encode(), self.put.call_args.args[2])
        self.assertNotIn(source["Key"].encode(), self.put.call_args.args[2])
        latest = json.loads(self.path.read_text())
        self.assertEqual(max(latest["links"].values()), 400 + 7 * 86400)

    def test_missing_snapshot_never_uploads(self):
        with self.assertRaisesRegex(ValueError, "No matching"):
            preview.run(self.issue, "renew", "missing")
        self.put.assert_not_called()

    def test_local_check_runs_without_storage_configuration(self):
        with (
            patch.dict(os.environ, {}, clear=True),
            patch.object(preview, "require_script"),
            patch.object(preview, "documents", return_value=(self.record["pages"], {})),
            patch.object(preview, "convert", return_value={}),
        ):
            self.assertIn("locally", preview.run(self.issue, "check"))
        self.check.assert_called_once()
        self.put.assert_not_called()
