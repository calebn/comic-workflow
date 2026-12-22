"""Measure placed artwork and verify deliberate page-layout exceptions."""

import argparse
import csv
import hashlib
import json
import math
import re
import sys
from collections import defaultdict
from pathlib import Path

from PIL import Image

MANIFEST = "Layout review.json"


def asset(root, name):
    if not isinstance(name, str) or not name or Path(name).is_absolute():
        raise ValueError("Use image paths relative to the layout manifest")
    path = root / name
    with Image.open(path) as image:
        size = image.size
        image.verify()
    with path.open("rb") as source:
        return size, hashlib.file_digest(source, "sha256").hexdigest()


def extent(values, count):
    if (
        not isinstance(values, list)
        or len(values) != count
        or any(type(n) not in (int, float) or not math.isfinite(n) for n in values)
    ):
        raise ValueError(f"Expected {count} finite dimensions or coordinates")
    return values


def footprint(panel, size, source_size):
    x, y, w, h = extent(panel["box"], 4)
    if min(x, y) < 0 or min(w, h) <= 0 or x + w > size[0] or y + h > size[1]:
        raise ValueError(f"Panel outside page: {panel['source']}")
    a, b = source_size
    fit = panel["fit"]
    if fit == "contain":
        scale = min(w / a, h / b)
        aw, ah = a * scale, b * scale
        return (x + (w - aw) / 2, y + (h - ah) / 2, aw, ah)
    if fit == "exact" and not math.isclose(a * h, b * w, rel_tol=0.001):
        raise ValueError(f"Exact fit changes aspect ratio: {panel['source']}")
    if fit not in {"crop", "exact"}:
        raise ValueError(f"Unknown fit {fit!r}. Use crop, contain or exact.")
    return (x, y, w, h)


def vertical_gaps(rectangles, left, right, height):
    occupied = sorted(
        (y, y + h) for x, y, w, h in rectangles if x < right and x + w > left
    )
    bottom = 0
    gaps = []
    for start, end in occupied:
        if start > bottom:
            gaps.append((bottom, start))
        bottom = max(bottom, end)
    if bottom < height:
        gaps.append((bottom, height))
    return gaps


def measure(rectangles, size):
    width, height = size
    edges = sorted(
        {
            0,
            width,
            *(x for x, _, _, _ in rectangles),
            *(x + w for x, _, w, _ in rectangles),
        }
    )
    area = width * height
    blank = 0
    largest = (0, 0, 0, 0)
    broad = None
    for i, left in enumerate(edges[:-1]):
        for right in edges[i + 1 :]:
            for top, bottom in vertical_gaps(rectangles, left, right, height):
                w, h = right - left, bottom - top
                if right == edges[i + 1]:
                    blank += w * h
                if w * h > largest[2] * largest[3]:
                    largest = (left, top, w, h)
                horizontal, vertical = w / width, h / height
                if (
                    w * h / area >= 0.06
                    and min(horizontal, vertical) >= 0.075
                    and (
                        min(horizontal, vertical) >= 0.10
                        or max(horizontal, vertical) >= 0.75
                    )
                    and (broad is None or w * h > broad[2] * broad[3])
                ):
                    broad = (left, top, w, h)
    return 1 - blank / area, largest, broad


def inspect_page(root, record):
    if not isinstance(record, dict):
        raise TypeError("Each page must contain a layout record")
    size = extent(record["size"], 2)
    if any(type(n) is not int or n <= 0 for n in size):
        raise ValueError("Page size must be positive pixel dimensions")
    proof_size, proof_sha = asset(root, record["proof"])
    if tuple(size) != proof_size:
        raise ValueError(f"Proof is {proof_size}, declared page is {tuple(size)}")
    style = record["style"]
    if style not in {"traditional", "nontraditional"}:
        raise ValueError("Choose traditional or nontraditional page style")
    rectangles, sources, issues = [], [], []
    drawn = []
    if not isinstance(record["panels"], list) or not record["panels"]:
        raise ValueError("Record the actual placed panel art")
    for panel in record["panels"]:
        if not isinstance(panel, dict):
            raise TypeError("Each panel must contain a placement record")
        if not isinstance(panel.get("id"), str) or not re.fullmatch(
            r"S[0-9.]+-[0-9]{3,}", panel["id"]
        ):
            raise ValueError("Each placed artwork needs its indexed panel ID")
        source_size, source_sha = asset(root, panel["source"])
        bounds = footprint(panel, size, source_size)
        rectangles.append(bounds)
        sources.append([panel, source_sha])
        _, _, w, h = bounds
        _, _, frame_w, frame_h = panel["box"]
        fill = w * h / (frame_w * frame_h)
        drawn.append(
            {
                "id": panel["id"],
                "source": panel["source"],
                "bounds": bounds,
                "frame_fill": fill,
            }
        )
        if fill < 0.90:
            issues.append(
                f"{panel['source']} fills only {fill:.1%} of its frame (contain shrink)"
            )
    coverage, largest, broad = measure(rectangles, size)
    if coverage < 0.85:
        issues.append(f"Only {coverage:.1%} of page covered by placed art")
    if broad is not None:
        issues.append(f"Broad uncovered rectangle {list(broad)}")
    for i, (x, y, w, h) in enumerate(rectangles):
        if any(
            min(x + w, a + c) - max(x, a) > 0.01
            and min(y + h, b + d) - max(y, b) > 0.01
            for a, b, c, d in rectangles[:i]
        ):
            issues.append("Overlapping panel artwork")
            break
    if style == "nontraditional":
        issues.append("Nontraditional panel layout")
    digest_data = [
        size,
        record["proof"],
        proof_sha,
        style,
        record.get("reason"),
        sources,
    ]
    digest = hashlib.sha256(
        json.dumps(digest_data, sort_keys=True).encode()
    ).hexdigest()
    return {
        "size": size,
        "coverage": coverage,
        "largest_blank": largest,
        "panels": drawn,
        "issues": issues,
        "digest": digest,
    }


def unique_members(pairs):
    members = dict(pairs)
    if len(members) != len(pairs):
        raise ValueError("Repeated field or page record in layout review")
    return members


def inspect(manifest):
    if not manifest.is_file():
        raise ValueError(f"Missing required {MANIFEST}")
    pages = json.loads(manifest.read_text(), object_pairs_hook=unique_members)["pages"]
    if not isinstance(pages, dict) or not pages:
        raise ValueError("Record at least one page in the layout manifest")
    reports = {
        page: inspect_page(manifest.parent, record) for page, record in pages.items()
    }
    ids = [panel["id"] for report in reports.values() for panel in report["panels"]]
    if len(ids) != len(set(ids)):
        raise ValueError("Repeated panel ID in layout review")
    return pages, reports


def panel_index(rows):
    pages = defaultdict(set)
    ids = set()
    for row in rows:
        key = row["panel_id"]
        if key in ids:
            raise ValueError(f"Repeated panel ID in index: {key}")
        ids.add(key)
        pages[f"{int(row['page']):02}"].add(key)
    if not ids:
        raise ValueError("Layout review requires an indexed issue")
    return dict(pages)


def read_index(path):
    with path.open(encoding="utf-8", newline="") as source:
        return list(csv.DictReader(source, delimiter="\t"))


def legacy_digest(issue, rows):
    from continuity_review import proof_hash

    signed = issue / "Review.json"
    if not signed.is_file():
        raise ValueError("An unsigned edition cannot bypass layout review")
    records = json.loads(signed.read_text())
    pages = panel_index(rows)
    hashes = {page: proof_hash(issue, page) for page in sorted(pages)}
    if set(records) != set().union(*pages.values()) or any(
        records[key].get("proof") != hashes[page]
        for page, keys in pages.items()
        for key in keys
    ):
        raise ValueError(
            "Legacy layout migration requires the exact signed page proofs"
        )
    files = ("panels.tsv", "reader-layout.json", "Review.json")
    snapshot = [
        hashlib.sha256((issue / name).read_bytes()).hexdigest()
        if (issue / name).is_file()
        else None
        for name in files
    ]
    return hashlib.sha256(
        json.dumps(
            ["layout-review-migration-v1", hashes, snapshot], sort_keys=True
        ).encode()
    ).hexdigest()


def check(manifest, expected_proofs=None, expected_panels=None):
    pages, reports = inspect(manifest)
    if expected_panels is None:
        expected_panels = panel_index(read_index(manifest.parent / "panels.tsv"))
    actual_panels = {
        page: {panel["id"] for panel in record["panels"]}
        for page, record in pages.items()
    }
    if actual_panels != expected_panels:
        raise ValueError(
            "Layout review must contain each indexed panel exactly once on its correct page"
        )
    if expected_proofs is not None:
        actual = {
            page: (manifest.parent / record["proof"]).resolve()
            for page, record in pages.items()
        }
        if actual != {page: proof.resolve() for page, proof in expected_proofs.items()}:
            raise ValueError("Layout review does not name every current issue proof")
    for page, report in reports.items():
        if not report["issues"]:
            continue
        record = pages[page]
        review = record.get("review", {})
        if not isinstance(review, dict):
            raise TypeError(f"Page {page}: provide a layout proof review object")
        notes = [
            record.get("reason"),
            *(review.get(field) for field in ("reviewer", "page", "phone")),
        ]
        if any(
            not isinstance(note, str)
            or note.strip().lower() in {"", "pending", "pass", "n/a", "none"}
            for note in notes
        ):
            raise ValueError(
                f"Page {page}: {'; '.join(report['issues'])}. Record a specific storytelling reason and page and phone proof review."
            )
        if review.get("digest") != report["digest"]:
            raise ValueError(
                f"Page {page}: layout or proof changed. Review current proof and record its digest."
            )
    return reports


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    parser.add_argument(
        "--inspect", action="store_true", help="Report measurements before proof review"
    )
    parser.add_argument(
        "--index",
        type=Path,
        help="Panel index (default: panels.tsv beside the manifest)",
    )
    parser.add_argument(
        "--pages-dir",
        type=Path,
        help="Directory of current page proofs (default: Pages beside the manifest)",
    )
    args = parser.parse_args()
    if args.inspect:
        reports = inspect(args.manifest)[1]
    else:
        index = args.index or args.manifest.parent / "panels.tsv"
        proofs = args.pages_dir or args.manifest.parent / "Pages"
        expected = {page.stem: page for page in proofs.glob("*.png")}
        reports = check(args.manifest, expected, panel_index(read_index(index)))
    print(json.dumps(reports, indent=2))


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, KeyError, TypeError) as error:
        print(f"Needs layout review: {error}", file=sys.stderr)
        sys.exit(1)
