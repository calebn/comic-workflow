import json
import os
import re
import secrets
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

import preview_browser
import preview_spaces as spaces
from preview_pages import IMAGE, PAGE, convert, documents, render
from scene_review import ROOT
from script_review import require_script

STATE = ROOT / "Private/Previews"


def save(path, record):
    with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, delete=False) as f:
        json.dump(record, f, ensure_ascii=False)
    os.replace(f.name, path)


def records(destination):
    for path in STATE.glob("*.json"):
        record = json.loads(path.read_text())
        if (
            record["bucket"] != destination.bucket
            or record["region"] != destination.region
        ):
            continue
        if (
            not re.fullmatch("[a-f0-9]{24}", path.stem)
            or not all(IMAGE.fullmatch(key) for key in record["images"])
            or not all(PAGE.fullmatch(key) for key in record["pages"])
        ):
            raise ValueError("Invalid private preview inventory")
        for lease in record["links"]:
            if not re.fullmatch("[a-f0-9]{16}", lease):
                raise ValueError("Invalid viewing link record")
        yield path, record


def counts(pages):
    return {name: text.count("<img ") for name, text in pages.items()}


def inspect_local(pages, images, folder):
    links = {key: "https://preview.invalid/" + key for key in [*pages, *images]}

    def resource(key):
        if key in pages:
            return render(pages[key], links)
        return (folder / key).read_bytes()

    preview_browser.check(links, counts(pages), resource)


def expires_at(timestamp):
    return (
        datetime.fromtimestamp(timestamp, timezone.utc)
        .astimezone()
        .isoformat(timespec="seconds")
    )


def publish(destination, path, record, folder=None):
    lease = secrets.token_hex(8)
    pages = record["pages"]
    docs = {p: spaces.location(destination, path.stem, f"{lease}/{p}") for p in pages}
    media = {
        i: spaces.location(destination, path.stem, f"{lease}/{i}")
        for i in record["images"]
    }
    source = max(record["links"], key=record["links"].get) if folder is None else None
    with spaces.client(destination) as s3:

        def upload(key):
            if folder is not None:
                spaces.put(s3, media[key], (folder / key).read_bytes())
            else:
                spaces.duplicate(
                    s3,
                    spaces.location(destination, path.stem, f"{source}/{key}"),
                    media[key],
                    record["images"][key],
                )

        with ThreadPoolExecutor(8) as workers:
            list(workers.map(upload, media))
        spaces.private(destination, next(iter(media.values())))
        expires = int(time.time()) + spaces.LIFETIME
        urls = {k: spaces.sign(destination, s3, v) for k, v in (docs | media).items()}
        for name, params in docs.items():
            body = render(pages[name], urls)
            spaces.put(s3, params, body)
            spaces.verify_page(destination, params, urls[name], body)
        preview_browser.check(urls, counts(pages))
    record["links"][lease] = expires
    save(path, record)
    return {
        "id": path.stem,
        "expires": expires_at(expires),
        "pages": {k: urls[k] for k in pages},
    }


def run(issue, action, identifier=None):
    import fcntl

    if not issue.is_relative_to(ROOT / "Issues") or not issue.is_dir():
        raise ValueError("Choose a comic edition inside Issues")
    if identifier and action != "renew":
        raise ValueError("Use --id with renew")
    if action not in ("check", "create", "list", "renew"):
        raise ValueError("Unknown preview action")
    destination = spaces.Destination.from_environment() if action != "check" else None
    STATE.mkdir(mode=0o700, parents=True, exist_ok=True)
    with (STATE / ".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        edition = issue.relative_to(ROOT).as_posix()
        saved = sorted(
            [
                (p, r)
                for p, r in records(destination)
                if r["issue"] == edition and any(r["links"].values())
            ]
            if action in ("list", "renew")
            else [],
            key=lambda item: item[1]["created"],
            reverse=True,
        )
        if action == "list":
            return json.dumps(
                [
                    {
                        "id": p.stem,
                        "expires": expires_at(max(r["links"].values())),
                        "pages": list(r["pages"]),
                    }
                    for p, r in saved
                ],
                indent=2,
            )
        if action == "renew":
            matches = [
                pair for pair in saved if not identifier or pair[0].stem == identifier
            ]
            if not matches:
                raise ValueError("No matching snapshot. Create a preview first.")
            result = publish(destination, *matches[0])
        else:
            require_script(issue)
            pages, assets = documents(issue)
            with tempfile.TemporaryDirectory() as tmp:
                folder = Path(tmp)
                images = convert(assets, folder)
                inspect_local(pages, images, folder)
                if action == "check":
                    return f"WebKit and Chromium verified {len(pages)} pages and {len(images)} unique images locally."
                path = STATE / (secrets.token_hex(12) + ".json")
                record = {
                    "issue": edition,
                    "created": time.time(),
                    "bucket": destination.bucket,
                    "region": destination.region,
                    "pages": pages,
                    "images": images,
                    "links": {},
                }
                result = publish(destination, path, record, folder)
        return json.dumps(result, indent=2)
