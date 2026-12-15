import base64
import hashlib
import json
import os
import re
import subprocess
import time
import urllib.error
import urllib.request
from contextlib import closing, contextmanager
from dataclasses import dataclass

import boto3
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError
from preview_pages import IMAGE, PAGE

LIFETIME = 7 * 24 * 3600


@dataclass(frozen=True)
class Destination:
    bucket: str
    region: str

    @classmethod
    def from_environment(cls):
        bucket = os.environ.get("COMIC_PREVIEW_BUCKET", "")
        region = os.environ.get("COMIC_PREVIEW_REGION", "")
        if not re.fullmatch(r"[a-z0-9][a-z0-9-]{1,61}[a-z0-9]", bucket):
            raise ValueError("Set COMIC_PREVIEW_BUCKET to the dedicated preview Space")
        if not re.fullmatch(r"[a-z0-9]+", region):
            raise ValueError("Set COMIC_PREVIEW_REGION to the preview Space region")
        return cls(bucket, region)

    @property
    def endpoint(self):
        return f"https://{self.region}.digitaloceanspaces.com"

    @property
    def origin(self):
        return f"https://{self.bucket}.{self.region}.digitaloceanspaces.com/"


def credentials(destination):
    service = os.environ.get("COMIC_PREVIEW_KEYCHAIN_SERVICE", "").strip()
    if not service:
        raise ValueError(
            "Set COMIC_PREVIEW_KEYCHAIN_SERVICE to the preview Keychain service"
        )
    try:
        result = subprocess.run(
            [
                "/usr/bin/security",
                "find-generic-password",
                "-s",
                service,
                "-a",
                destination.bucket,
                "-w",
            ],
            capture_output=True,
            check=True,
        )
        pair = json.loads(base64.b64decode(result.stdout.strip(), validate=True))
        if (
            isinstance(pair, list)
            and len(pair) == 2
            and all(isinstance(x, str) and x.strip() for x in pair)
        ):
            return pair
    except (OSError, subprocess.CalledProcessError, ValueError):
        pass
    raise ValueError(
        "Missing or invalid preview key in macOS Keychain. See references/preview.md."
    )


@contextmanager
def client(destination):
    access, secret = credentials(destination)
    try:
        with closing(
            boto3.client(
                "s3",
                region_name=destination.region,
                endpoint_url=destination.endpoint,
                aws_access_key_id=access,
                aws_secret_access_key=secret,
                config=Config(
                    signature_version="s3v4",
                    s3={"addressing_style": "virtual"},
                    ignore_configured_endpoint_urls=True,
                    request_checksum_calculation="when_required",
                    response_checksum_validation="when_required",
                    connect_timeout=10,
                    read_timeout=35,
                    retries={"max_attempts": 3},
                ),
            )
        ) as s3:
            yield s3
    except (ClientError, BotoCoreError):
        raise ValueError(
            "Preview storage unavailable. Check the Keychain grant and connectivity."
        ) from None


def location(destination, identifier, key):
    lease, _, asset = key.partition("/")
    if not (
        re.fullmatch("[a-f0-9]{24}", identifier)
        and re.fullmatch("[a-f0-9]{16}", lease)
        and (IMAGE.fullmatch(asset) or PAGE.fullmatch(asset))
    ):
        raise ValueError("Invalid private preview object")
    return {"Bucket": destination.bucket, "Key": f"private/review/{identifier}/{key}"}


def duplicate(s3, source, destination, expected_sha256):
    try:
        with closing(s3.get_object(**source)["Body"]) as stream:
            body = stream.read()
    except ClientError as exc:
        if exc.response["Error"]["Code"] in ("NoSuchKey", "404"):
            raise ValueError(
                "Saved preview is no longer available. Create a fresh preview."
            ) from None
        raise
    if hashlib.sha256(body).hexdigest() != expected_sha256:
        raise ValueError("Saved preview image changed. Create a fresh preview.")
    put(s3, destination, body)


def put(s3, params, body):
    content_type = (
        "text/html; charset=utf-8" if params["Key"].endswith(".html") else "image/jpeg"
    )
    result = s3.put_object(
        **params,
        Body=body,
        ContentType=content_type,
        ContentDisposition="inline",
        CacheControl="private, no-store, max-age=0",
        ACL="private",
    )
    if (
        result["ETag"].strip('"')
        != hashlib.md5(body, usedforsecurity=False).hexdigest()
    ):
        raise ValueError("Spaces upload checksum mismatch")


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def fetch(url):
    try:
        with urllib.request.build_opener(NoRedirect).open(url, timeout=30) as response:
            return response.status, response.headers, response.read()
    except urllib.error.HTTPError as error:
        with error:
            return error.code, error.headers, b""
    except OSError:
        raise ValueError("Preview connectivity check failed") from None


def private(destination, params):
    if fetch(destination.origin + params["Key"])[0] not in (403, 404):
        raise ValueError("Unsigned preview was not denied")


def verify_page(destination, params, url, body):
    private(destination, params)
    for attempt in range(5):
        status, headers, content = fetch(url)
        if status == 200:
            break
        if attempt < 4:
            time.sleep(2)
    if (
        status != 200
        or content != body
        or headers.get_content_type() != "text/html"
        or headers.get_content_disposition() != "inline"
    ):
        raise ValueError("Signed preview failed HTML delivery")
    if fetch(url + "0")[0] not in (400, 403):
        raise ValueError("Altered preview signature was not rejected")


def sign(destination, s3, params):
    url = s3.generate_presigned_url("get_object", Params=params, ExpiresIn=LIFETIME)
    if not url.startswith(destination.origin + params["Key"] + "?"):
        raise ValueError("Unexpected preview origin")
    return url
