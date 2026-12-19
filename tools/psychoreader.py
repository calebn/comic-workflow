"""Package reviewed pages for the Psychopomp Comics reader in a fresh directory."""

import argparse
import json
import math
import re
import subprocess
from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory

from check_issue import check
from letter_issue import render
from scene_review import ARCHIVE, index, load
from series import STYLE

SERIES = STYLE.get("reader_slug", "series")
EXPORT_LONG_EDGE = 2048


def panels(rows, width, height):
    result = []
    top = 0
    for bottom, *cuts in rows:
        if type(bottom) is not int or not top < bottom <= height:
            raise ValueError("Check horizontal gutters")
        left = 0
        for right in [*cuts, width]:
            if type(right) is not int or not left < right <= width:
                raise ValueError("Check vertical gutters")
            result.append(
                {
                    "center": {"x": (left + right) / 2, "y": (top + bottom) / 2},
                    "dimensions": {"w": right - left, "h": bottom - top},
                }
            )
            left = right
        top = bottom
    if top != height:
        raise ValueError("Layout must reach the bottom of the page")
    return result


def image_size(image):
    size = subprocess.check_output(
        ["magick", "identify", "-format", "%w %h", image], text=True
    )
    width, height = map(int, size.split())
    return width, height


def check_sources(issue, panel_ids, frames):
    """Check the final clean crop, before any PDF or JPEG resampling."""
    for key, frame in zip(panel_ids, frames, strict=True):
        clean = issue / "Panels" / key / "clean.png"
        if not clean.is_file():
            raise ValueError(f"{key} needs a native clean.png crop")
        width, height = image_size(clean)
        size = frame["dimensions"]
        if width < size["w"] or height < size["h"]:
            raise ValueError(
                f"{key} clean.png is {width}x{height}, smaller than the "
                f"{size['w']}x{size['h']} proof frame. Recover the original or redraw."
            )


def render_panel(pdf, output, frame):
    """Rasterize this rectangle from the lettered source, then size it for display."""
    width, height = frame["dimensions"]["w"], frame["dimensions"]["h"]
    left = int(frame["center"]["x"] - width / 2)
    top = int(frame["center"]["y"] - height / 2)
    scale = math.ceil(EXPORT_LONG_EDGE / max(width, height))
    # The PDF uses a half-size, 72-point page for the 1024 x 1536 proof grid.
    subprocess.run(
        [
            "pdftoppm", "-singlefile", "-png", "-r", str(144 * scale),
            "-x", str(left * scale), "-y", str(top * scale),
            "-W", str(width * scale), "-H", str(height * scale),
            str(pdf), str(output.with_suffix("")),
        ],
        check=True,
    )
    raster = output.with_suffix(".png")
    subprocess.run(
        [
            "magick", str(raster), "-strip", "-resize",
            f"{EXPORT_LONG_EDGE}x{EXPORT_LONG_EDGE}", "-sampling-factor",
            "4:4:4", "-quality", "90", str(output),
        ],
        check=True,
    )
    raster.unlink()


def check_proof(pdf, proof, tmp):
    """Reject a source that no longer renders as the approved lettered page."""
    subprocess.run(
        ["pdftoppm", "-singlefile", "-png", "-scale-to", "1536", str(pdf), str(tmp)],
        check=True,
    )
    result = subprocess.run(
        ["magick", "compare", "-metric", "AE", str(tmp) + ".png", str(proof), "null:"],
        text=True,
        capture_output=True,
        check=False,
    )
    if result.returncode not in (0, 1):
        raise ValueError(f"Cannot compare lettered source with {proof}")
    if result.returncode:
        raise ValueError(f"Lettered source differs from approved proof {proof}")


def export(issue, number, destination):
    if number < 1 or destination.exists():
        raise ValueError("Use a positive issue number and a new staging folder")
    check(issue)
    records = index(issue)
    counts = Counter(int(row["page"]) for row in records.values())
    layouts = load(issue / "reader-layout.json")
    if len(layouts) != len(counts):
        raise ValueError("One reader layout required per page")
    if not isinstance(SERIES, str) or not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", SERIES):
        raise ValueError("Set a lowercase, hyphenated reader_slug in Campaign/style.json")
    route = Path(SERIES) / f"issue{number}"
    destination.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=destination.parent) as tmp:
        bundle = Path(tmp) / "site"
        public = bundle / "public" / route
        covers = bundle / "images/comics" / route
        for folder in (public, covers):
            folder.mkdir(parents=True)
        panel_dir = public / "panels"
        panel_dir.mkdir()
        pages = []
        cover = issue / "Cover.png"
        for i, rows in enumerate(layouts):
            image = issue / "Pages" / f"{i + 1:02}.png"
            width, height = image_size(image)
            frames = panels(rows, width, height)
            if len(frames) != counts[i + 1]:
                raise ValueError(f"Panel count mismatch on page {i + 1}")
            if (width, height) != (1024, 1536):
                raise ValueError(f"Page {i + 1} must use the 1024 x 1536 proof grid")
            if issue.resolve() not in ARCHIVE:
                panel_ids = sorted(
                    (key for key, row in records.items() if int(row["page"]) == i + 1),
                    key=lambda key: int(records[key]["panel"]),
                )
                check_sources(issue, panel_ids, frames)
            pdf = Path(tmp) / "source.pdf"
            render(issue, [f"{i + 1:02}"], pdf)
            check_proof(pdf, image, Path(tmp) / "proof")
            for j, frame in enumerate(frames):
                name = f"{i}-{j}.jpg"
                render_panel(pdf, panel_dir / name, frame)
                frame["imageUrl"] = f"/{route}/panels/{name}"
            filename = f"{i}.jpg"
            options = [
                "-strip",
                "-sampling-factor",
                "4:4:4",
                "-quality",
                "94",
            ]
            subprocess.run(["magick", image, *options, public / filename], check=True)
            if i == 0:
                source = cover if cover.is_file() else image
                subprocess.run(
                    ["magick", source, *options, "-resize", "640x>", covers / "cover.jpg"],
                    check=True,
                )
            pages.append(
                {
                    "imageUrl": f"/{route}/{filename}",
                    "panels": frames,
                    "pageDimensions": {"w": width, "h": height},
                }
            )
        (public / "config.json").write_text(
            json.dumps({"pages": pages}, indent="\t") + "\n"
        )
        bundle.rename(destination)
    return f"{len(pages)} pages, {sum(counts.values())} panels in {destination}"


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("edition", type=Path)
    cli.add_argument("number", type=int)
    cli.add_argument("destination", type=Path)
    args = cli.parse_args()
    print(export(args.edition.resolve(), args.number, args.destination.resolve()))
