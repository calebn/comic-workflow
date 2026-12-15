import base64
import hashlib
import importlib.util
import io
import os
import subprocess
import unittest
from unittest.mock import Mock, patch

if not all(importlib.util.find_spec(x) for x in ("boto3", "lxml")):
    raise unittest.SkipTest("Install preview dependencies")

import preview_spaces as spaces


class PreviewSpacesTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(
            patch.dict(
                os.environ,
                {
                    "COMIC_PREVIEW_BUCKET": "example-previews",
                    "COMIC_PREVIEW_REGION": "nyc3",
                    "COMIC_PREVIEW_KEYCHAIN_SERVICE": "example.preview-spaces",
                },
                clear=True,
            )
        )
        self.destination = spaces.Destination.from_environment()

    def test_missing_or_invalid_destination_never_selects_a_default(self):
        for variable in ("COMIC_PREVIEW_BUCKET", "COMIC_PREVIEW_REGION"):
            for invalid in ("", "https://example.invalid"):
                with (
                    patch.dict(os.environ, {variable: invalid}),
                    self.assertRaisesRegex(ValueError, variable),
                ):
                    spaces.Destination.from_environment()

    def test_missing_keychain_service_never_selects_a_default(self):
        with (
            patch.dict(os.environ, {"COMIC_PREVIEW_KEYCHAIN_SERVICE": ""}),
            self.assertRaisesRegex(ValueError, "COMIC_PREVIEW_KEYCHAIN_SERVICE"),
            spaces.client(self.destination),
        ):
            self.fail("unexpected connection")

    def test_location_rejects_invalid_identifiers_and_paths(self):
        for identifier, key in (
            ("../bad", "page.html"),
            ("a" * 24, "../page.html"),
            ("a" * 24, "page.html"),
            ("a" * 24, "img/" + "a" * 24 + ".jpg"),
            ("a" * 24, "f" * 16 + "/../x.html"),
            ("a" * 24, "f" * 16 + "/img/../x.jpg"),
            ("a" * 24, "f" * 16 + "/read.html?x"),
        ):
            with (
                self.subTest(identifier=identifier, key=key),
                self.assertRaises(ValueError),
            ):
                spaces.location(self.destination, identifier, key)

    def test_location_builds_scoped_private_path(self):
        self.assertEqual(
            spaces.location(
                self.destination, "a" * 24, "f" * 16 + "/img/" + "b" * 24 + ".jpg"
            ),
            {
                "Bucket": "example-previews",
                "Key": f"private/review/{'a' * 24}/{'f' * 16}/img/{'b' * 24}.jpg",
            },
        )

    def test_put_sets_private_inline_nocache_acl(self):
        s3 = Mock()
        body = b"html"

        s3.put_object.return_value = {
            "ETag": hashlib.md5(body, usedforsecurity=False).hexdigest()
        }
        spaces.put(s3, {"Bucket": self.destination.bucket, "Key": "page.html"}, body)
        kwargs = s3.put_object.call_args.kwargs
        self.assertEqual(kwargs["ACL"], "private")
        self.assertEqual(kwargs["CacheControl"], "private, no-store, max-age=0")
        self.assertEqual(kwargs["ContentDisposition"], "inline")
        self.assertEqual(kwargs["ContentType"], "text/html; charset=utf-8")

    @patch.object(spaces.boto3, "client")
    @patch.object(spaces.subprocess, "run")
    def test_only_keychain_supplies_account_and_secret(self, lookup, client):
        lookup.return_value.stdout = base64.b64encode(b'["id", "value"]')
        with spaces.client(self.destination) as storage:
            self.assertIs(storage, client.return_value)
        storage.close.assert_called_once()
        self.assertEqual(
            lookup.call_args.args[0],
            [
                "/usr/bin/security",
                "find-generic-password",
                "-s",
                "example.preview-spaces",
                "-a",
                "example-previews",
                "-w",
            ],
        )
        args = client.call_args.kwargs
        self.assertEqual(args["aws_access_key_id"], "id")
        self.assertEqual(args["aws_secret_access_key"], "value")
        self.assertEqual(args["endpoint_url"], "https://nyc3.digitaloceanspaces.com")

    @patch.object(spaces.boto3, "client")
    @patch.object(spaces.subprocess, "run")
    def test_missing_or_malformed_key_never_uses_default_credentials(
        self, lookup, client
    ):
        lookup.side_effect = [
            FileNotFoundError(),
            subprocess.CalledProcessError(44, "security"),
            Mock(stdout=b"bad"),
            Mock(stdout=base64.b64encode(b'["id",""]')),
        ]
        for _ in range(4):
            with (
                self.assertRaisesRegex(ValueError, "Keychain"),
                spaces.client(self.destination),
            ):
                self.fail("unexpected connection")
        client.assert_not_called()

    @patch.object(spaces, "put")
    def test_duplicate_verifies_bytes_before_refreshing_image(self, put):
        s3 = Mock()
        s3.get_object.side_effect = [
            {"Body": io.BytesIO(body)} for body in (b"wrong", b"right")
        ]
        image = "/img/" + "a" * 24 + ".jpg"
        source, dest = (
            spaces.location(self.destination, "b" * 24, lease * 16 + image)
            for lease in "cd"
        )
        digest = hashlib.sha256(b"right").hexdigest()
        with self.assertRaisesRegex(ValueError, "changed"):
            spaces.duplicate(s3, source, dest, digest)
        put.assert_not_called()
        spaces.duplicate(s3, source, dest, digest)
        s3.get_object.assert_called_with(**source)
        put.assert_called_once_with(s3, dest, b"right")

    def test_expired_snapshot_has_recovery_instructions(self):
        s3 = Mock()
        s3.get_object.side_effect = spaces.ClientError(
            {"Error": {"Code": "NoSuchKey"}}, "GetObject"
        )
        with self.assertRaisesRegex(ValueError, "Create a fresh preview"):
            spaces.duplicate(s3, {}, {}, "digest")
        s3.put_object.assert_not_called()

    @patch.object(spaces, "fetch", return_value=(403, None, b""))
    def test_private_requires_origin_denial(self, fetch):
        spaces.private(self.destination, {"Key": "private/review/x/page.html"})
        fetch.assert_called_once_with(
            self.destination.origin + "private/review/x/page.html"
        )

    @patch.object(spaces, "fetch", return_value=(200, None, b"public"))
    def test_private_rejects_publicly_readable_object(self, _fetch):
        with self.assertRaisesRegex(ValueError, "not denied"):
            spaces.private(self.destination, {"Key": "private/review/x/page.html"})

    @patch.object(spaces, "private")
    @patch.object(
        spaces,
        "fetch",
        side_effect=[
            (
                200,
                Mock(
                    get_content_type=lambda: "text/html",
                    get_content_disposition=lambda: "inline",
                ),
                b"page",
            ),
            (403, None, b""),
        ],
    )
    def test_signed_html_delivery_and_tamper_rejection(self, fetch, private):
        spaces.verify_page(
            self.destination, {"Key": "private/review/x/page.html"}, "signed", b"page"
        )
        private.assert_called_once()
        self.assertEqual(fetch.call_args_list[1].args[0], "signed0")

    def test_only_get_links_are_signed_for_seven_days(self):
        s3 = Mock()
        params = spaces.location(self.destination, "a" * 24, "b" * 16 + "/read.html")
        url = self.destination.origin + params["Key"] + "?signed"
        s3.generate_presigned_url.return_value = url
        self.assertEqual(spaces.sign(self.destination, s3, params), url)
        s3.generate_presigned_url.assert_called_once_with(
            "get_object", Params=params, ExpiresIn=604800
        )

    def test_sign_requires_expected_origin(self):
        s3 = Mock()
        s3.generate_presigned_url.return_value = "https://other.invalid/key?sig=x"
        with self.assertRaisesRegex(ValueError, "origin"):
            spaces.sign(self.destination, s3, {"Key": "page.html"})


if __name__ == "__main__":
    unittest.main()
