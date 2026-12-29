import hashlib
import json
import math
import re
from pathlib import Path

from script_review import require_script
from series import DESIGN_MIGRATION, LAYOUT_MIGRATION

MANIFEST = "Page design.json"


def text(data, field, label):
    value = data.get(field)
    if not isinstance(value, str) or value.strip().lower() in {
        "",
        "pending",
        "pass",
        "n/a",
        "none",
        "todo",
        "ok",
        "?",
    }:
        raise ValueError(f"{label} needs a specific {field}")
    return value


def thumbnail(issue, name):
    if not isinstance(name, str) or not name or Path(name).is_absolute():
        raise ValueError("Use a thumbnail path relative to the issue")
    path = (issue / name).resolve()
    if not path.is_relative_to(issue) or not path.is_file():
        raise ValueError(f"Missing local thumbnail {name}")
    data = path.read_bytes()
    if not data:
        raise ValueError(f"Empty thumbnail {name}")
    return hashlib.sha256(data).hexdigest()


def extent(value, length, label):
    if (
        not isinstance(value, list)
        or len(value) != length
        or any(type(n) not in (int, float) or not math.isfinite(n) for n in value)
    ):
        raise ValueError(f"{label} needs {length} finite numbers")
    return value


def option(issue, data, label):
    if not isinstance(data, dict):
        raise ValueError(f"{label} must be an object")
    for field in ("reader", "page_read", "phone_read"):
        text(data, field, label)
    pages = data.get("pages")
    if not isinstance(pages, list) or not pages:
        raise ValueError(f"{label} needs pages")
    keys, images, shapes = [], [], []
    numbers = set()
    for page in pages:
        if not isinstance(page, dict):
            raise ValueError(f"{label} page must be an object")
        number = page.get("page")
        if (
            not isinstance(number, str)
            or not re.fullmatch(r"[0-9]{2,}", number)
            or int(number) < 1
        ):
            raise ValueError(f"{label} page needs a zero-padded number")
        if number in numbers:
            raise ValueError(f"{label} repeats page {number}")
        numbers.add(number)
        size = extent(page.get("size"), 2, f"{label} page size")
        if any(type(n) is not int or n <= 0 for n in size):
            raise ValueError(f"{label} page size needs positive integer pixels")
        images.append(thumbnail(issue, page.get("thumbnail")))
        panels = page.get("panels")
        if not isinstance(panels, list) or not panels:
            raise ValueError(f"{label} page {number} needs panels")
        for panel in panels:
            if not isinstance(panel, dict) or not isinstance(panel.get("id"), str):
                raise ValueError(f"{label} needs indexed panel IDs")
            panel_id = panel["id"]
            x, y, w, h = extent(panel.get("box"), 4, f"{panel_id} box")
            if x < 0 or y < 0 or w <= 0 or h <= 0 or x + w > size[0] or y + h > size[1]:
                raise ValueError(f"{panel_id} box falls outside page {number}")
            if "shape" in panel:
                text(panel, "shape", panel_id)
            text(panel, "purpose", panel_id)
            text(panel, "lettering", panel_id)
            keys.append((number, panel_id))
            shapes.append((number, size, panel["box"], panel.get("shape", "rectangle")))
    if len(keys) != len(set(keys)):
        raise ValueError(f"{label} repeats a panel")
    return keys, images, shapes


def check(issue, rows, *, inspect=False, final=False, verify_existing=False):
    issue = Path(issue).resolve()
    script = require_script(issue)
    if script is None:
        return [] if inspect else {}
    path = issue / MANIFEST
    if not path.is_file():
        if verify_existing and issue in DESIGN_MIGRATION and issue in LAYOUT_MIGRATION:
            from layout_review import legacy_digest

            proof = legacy_digest(issue, list(rows.values()))
            frozen = hashlib.sha256((script + proof).encode()).hexdigest()
            if proof == LAYOUT_MIGRATION[issue] and frozen == DESIGN_MIGRATION[issue]:
                return [] if inspect else {}
        raise ValueError(
            f"Missing {MANIFEST}. Design the approved pages before blocking"
        )
    data = json.loads(path.read_text(encoding="utf-8"))
    sequences = data.get("sequences") if isinstance(data, dict) else None
    if not isinstance(sequences, list) or not sequences:
        raise ValueError(f"{MANIFEST} needs sequences")
    expected = []
    previous_page, previous_panel = 0, 0
    for key, row in rows.items():
        page = int(row["page"])
        ordinal = int(row["panel"])
        if previous_page and page not in (previous_page, previous_page + 1):
            raise ValueError(f"{key} pages out of order")
        start = ordinal if not previous_page and page > 1 else 1
        if ordinal < 1 or ordinal != (
            previous_panel + 1 if page == previous_page else start
        ):
            raise ValueError(f"{key} panel order disagrees with the index")
        previous_page, previous_panel = page, ordinal
        expected.append((f"{page:02}", key))
    observed, briefs, digests, chosen_pages = [], {}, [], {}
    covered_pages = set()
    for number, seq in enumerate(sequences, 1):
        label = f"Sequence {number}"
        if not isinstance(seq, dict) or type(seq.get("important")) is not bool:
            raise ValueError(f"{label} needs an important boolean")
        for field in ("intent", "timing", "turn", "mobile", "reason"):
            text(seq, field, label)
        options = seq.get("options")
        if not isinstance(options, list) or len(options) < (
            2 if seq["important"] else 1
        ):
            minimum = (
                "two thumbnail options" if seq["important"] else "a thumbnail option"
            )
            raise ValueError(f"{label} needs {minimum}")
        parsed = [
            option(issue, item, f"{label} option {i + 1}")
            for i, item in enumerate(options)
        ]
        if inspect:
            from PIL import Image

            for item in options:
                for page in item["pages"]:
                    with Image.open(issue / page["thumbnail"]) as image:
                        image.verify()
        keys = parsed[0][0]
        if any(item[0] != keys for item in parsed[1:]):
            raise ValueError(f"{label} options must cover the same ordered panels")
        if seq["important"]:
            if len({item["reader"].strip().casefold() for item in options}) < 2:
                raise ValueError(
                    f"{label} needs different readers for the alternatives"
                )
            if (
                len({json.dumps(item[2]) for item in parsed}) < 2
                or len({tuple(item[1]) for item in parsed}) < 2
            ):
                raise ValueError(f"{label} needs distinct thumbnail layouts")
        selected = seq.get("selected")
        if type(selected) is not int or not 0 <= selected < len(options):
            raise ValueError(f"{label} needs a selected option index")
        pages = {page for page, _ in keys}
        if covered_pages & pages:
            raise ValueError("Keep each page in a single sequence")
        covered_pages.update(pages)
        observed.extend(keys)
        inputs = {
            "script": script,
            "rows": [
                {k: v for k, v in rows[key].items() if k != "art_state"}
                for _, key in keys
                if key in rows
            ],
            "sequence": {k: v for k, v in seq.items() if k != "digest"},
            "thumbnails": [item[1] for item in parsed],
        }
        digest = hashlib.sha256(
            json.dumps(inputs, sort_keys=True, ensure_ascii=False).encode()
        ).hexdigest()
        digests.append(digest)
        if not inspect and seq.get("digest") != digest:
            raise ValueError(
                f"{label} changed. Review its thumbnails and record the current digest"
            )
        for page in options[selected]["pages"]:
            page_number = page["page"]
            for panel in page["panels"]:
                briefs[panel["id"]] = {
                    "page": page_number,
                    "size": page["size"],
                    "box": panel["box"],
                    "shape": panel.get("shape", "rectangle"),
                    "purpose": panel["purpose"],
                    "lettering": panel["lettering"],
                    "intent": seq["intent"],
                    "timing": seq["timing"],
                    "turn": seq["turn"],
                    "mobile": seq["mobile"],
                    "digest": digest,
                }
                chosen_pages[panel["id"]] = (page_number, page["size"], panel["box"])
    if observed != expected:
        raise ValueError(
            "Page design must cover every indexed panel exactly once in reading order"
        )
    if final:
        layout = json.loads((issue / "Layout review.json").read_text(encoding="utf-8"))
        placements = {}
        for number, page in layout["pages"].items():
            for panel in page["panels"]:
                if panel["id"] in placements:
                    raise ValueError(f"Repeated panel {panel['id']} in final layout")
                placements[panel["id"]] = (number, page["size"], panel["box"])
        if placements != chosen_pages:
            raise ValueError(
                "Final layout differs from the selected page design. Reopen affected decisions"
            )
    return digests if inspect else briefs
