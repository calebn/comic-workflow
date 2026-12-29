"""Check the portable files for one comic issue without loading Blender or recordings."""
import csv
import hashlib
import json
import re
import sys
from collections import Counter
from pathlib import Path

import layout_review
import page_design
from scene_review import ARCHIVE, ROOT, ready
from series import LAYOUT_MIGRATION, MASTER, UNREVIEWED


def require(test, message):
    if not test:
        raise ValueError(message)


def check(issue):
    master = ROOT / "Art/Models" / MASTER
    digest = hashlib.sha256(master.read_bytes()).hexdigest()
    with (issue / "panels.tsv").open(encoding="utf-8", newline="") as source:
        rows = list(csv.DictReader(source, delimiter="\t"))
    require(rows, "No panels")
    seen = set()
    counts = Counter()
    states = Counter()
    shots = set()
    last_page = 0
    for row in rows:
        key = row["panel_id"]
        require(re.fullmatch(r"S[0-9.]+-[0-9]{3,}", key), f"Invalid panel ID {key}")
        require(key not in seen, f"Repeated panel ID {key}")
        seen.add(key)
        page = int(row["page"])
        require(page >= 1 and page in (last_page, last_page + 1), f"{key} pages out of order")
        last_page = page
        counts[page] += 1
        require(int(row["panel"]) == counts[page], f"{key} panel order")
        require(re.fullmatch(r"(?:\d+:)?[0-5]?\d:[0-5]\d", row["elapsed"]), f"{key} clock")
        for field in ("source_session", "source_speaker", "scene_or_line", "continuity"):
            require(row[field].strip(), f"{key} missing {field}")
        shot = row["shot_file"]
        if shot:
            path = (issue / shot).resolve()
            require(path.is_relative_to(ROOT) and path.is_file(), f"{key} missing shot {shot}")
            spec = json.loads(path.read_text())
            require(spec["master_sha256"] == digest, f"{key} needs a different master")
            require((spec["cast"] or spec.get("set")) and spec["camera"], f"{key} incomplete shot")
            shots.add(path)
        state = row["art_state"]
        require(state in {"flat", "layered", "planned"}, f"{key} unknown art state")
        states[state] += 1
        if state == "layered":
            folder = issue / "Panels" / key
            require(any((folder / name).is_file() for name in ("master.kra", "master.ora")),
                    f"{key} missing editable master")
            for name in ("clean.png", "lettering.txt"):
                require((folder / name).is_file(), f"{key} missing {name}")
    actual = {p.stem for p in (issue / "Pages").glob("*.png")}
    require(actual == {f"{n:02d}" for n in counts}, "Page files do not match index")
    require(not states["planned"], "Unfinished panels in delivery")
    if issue.resolve() not in UNREVIEWED:
        from continuity_review import review
        require((issue / "Review.json").is_file(), "Missing Review.json hand and continuity review")
        if issue.resolve() not in ARCHIVE:
            from geometry import verify
            indexed = {r["panel_id"]: r for r in rows}
            ready(issue, indexed)
            verify(issue, indexed, final=True)
            if (issue / "Photography/plan.json").is_file():
                import photography
                photography.verify(issue)
        review(issue, rows)
        from panel_review import verify_rounds
        verify_rounds(issue, {r["panel_id"]: r for r in rows})
    layout = issue / layout_review.MANIFEST
    if layout.is_file():
        layout_review.check(
            layout, {page: issue / "Pages" / f"{page}.png" for page in actual},
            layout_review.panel_index(rows),
        )
    elif (
        issue.resolve() in UNREVIEWED
        or issue.resolve() not in LAYOUT_MIGRATION
        or layout_review.legacy_digest(issue, rows) != LAYOUT_MIGRATION[issue.resolve()]
    ):
        raise ValueError(f"Missing required {layout_review.MANIFEST} for current issue proofs")
    if layout.is_file() and issue.resolve() not in ARCHIVE:
        page_design.check(issue, indexed, final=True)
    return f"{len(counts)} pages, {len(rows)} panels, {states['flat']} flat, {states['layered']} layered, {len(shots)} referenced shots"


if __name__ == "__main__":
    print(check(Path(sys.argv[1])))
