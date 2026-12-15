"""Resolve actor detail references from the indexed shots, never by filename order."""

import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory

from series import details_rules, run_model
from scene_review import (
    ARCHIVE,
    MODELS,
    check_fields,
    create,
    fingerprint,
    index,
    load,
    local,
    sha,
    verify_shot,
)


def requirements(issue, rows):
    if not details_rules:
        return {}
    result = {}
    last = None
    for key, row in rows.items():
        if not row["shot_file"]:
            continue
        shot = load(local(issue, row["shot_file"]))
        last = details_rules.check_cast(shot, last)
        for owner, pose in shot["cast"].items():
            if details_rules.needs_guide(owner, pose):
                result[key + "-" + owner] = {
                    "panel": key,
                    "owner": owner,
                    "status": "pending",
                }
    return result


def resolved(issue, row, item):
    owner = item["owner"]
    shot = load(local(issue, row["shot_file"]))
    if "extra" in item:
        if owner in shot["cast"] or issue.resolve() not in ARCHIVE:
            raise ValueError("Add the actor to the scene blocking")
        shot["cast"][owner] = item["extra"]
    if "pose" in item:
        if issue.resolve() not in ARCHIVE:
            raise ValueError("Restage the indexed shot when a pose changes")
        change = item["pose"]
        pose = shot["cast"][owner]
        pose["yaw"] = change["yaw"]
        pose["bones"]["Head"] = change["head"]
        if "camera" in change:
            shot["camera"].update(change["camera"])
        details_rules.archive_pose(pose, change)
    if owner not in shot["cast"]:
        raise ValueError("Missing actor " + owner)
    if not details_rules.needs_guide(owner, shot["cast"][owner]):
        raise ValueError("Inactive detail for " + owner)
    return shot


def entries(issue, rows, only=None):
    if only and only not in rows:
        raise ValueError("Unknown panel " + only)
    needed = requirements(issue, rows)
    plan = load(issue / "Geometry/plan.json")
    missing = needed.keys() - plan.keys()
    if missing:
        raise ValueError("Unstaged features: " + ", ".join(sorted(missing)))
    if not details_rules:
        raise ValueError("Configure campaign rules before projecting details")
    files = details_rules.assets(MODELS, sha)
    for label, item in plan.items():
        key, owner = item["panel"], item["owner"]
        if only and key != only:
            continue
        if (
            key not in rows
            or owner not in details_rules.OWNERS
            or label != key + "-" + owner
        ):
            raise ValueError("Invalid detail " + label)
        shot = resolved(issue, rows[key], item)
        if issue.resolve() not in ARCHIVE:
            verify_shot(key, shot)
        detail_shot, refs = details_rules.projection(
            issue.resolve() in ARCHIVE, owner, shot, files, MODELS, sha
        )
        identity = fingerprint([detail_shot, owner, refs])
        folder = issue / "Geometry" / label / identity[:12]
        yield label, item, shot, folder, identity


def receipt(folder, digest):
    return {
        "inputs": digest,
        "guide": sha(folder / "guide.png"),
        "layer": sha(folder / "layer.png"),
        "frame": sha(folder / "frame.json"),
    }


def render(issue, python, only=None):
    check_design()
    jobs = []
    outputs = []
    for label, item, shot, folder, digest in entries(issue, index(issue), only):
        if (folder / "receipt.json").exists():
            if load(folder / "receipt.json") != receipt(folder, digest):
                raise ValueError("Changed guide " + label)
            continue
        jobs.append(
            {
                "who": item["owner"],
                "shot": shot,
                "costume": details_rules.costume_pass(
                    issue.resolve() in ARCHIVE, item["owner"], shot
                ),
            }
        )
        outputs.append((folder, digest))
    if jobs:
        with TemporaryDirectory(dir=issue / "Geometry") as tmp:
            for i, job in enumerate(jobs):
                staging = Path(tmp) / str(i)
                staging.mkdir()
                job["out"] = str(staging)
            req = Path(tmp) / "batch.json"
            batches = {}
            for job in jobs:
                batches.setdefault(details_rules.renderer(job), []).append(job)
            for script, batch in batches.items():
                req.write_text(json.dumps(batch))
                run_model(python, MODELS / script, req)
            for job, (folder, digest) in zip(jobs, outputs, strict=True):
                staging = Path(job["out"])
                create(staging / "receipt.json", receipt(staging, digest))
                folder.parent.mkdir(parents=True, exist_ok=True)
                staging.rename(folder)
    guides = packet(issue, index(issue), only)
    return "\n".join(
        [
            f"Rendered {len(jobs)} new detail pairs. {len(guides)} active tracing layers.",
            *guides,
        ]
    )


def validate_box(box):
    if (
        not isinstance(box, list)
        or len(box) != 3
        or any(type(v) not in (float, int) or not math.isfinite(v) for v in box)
    ):
        raise ValueError("Supply [centre x, centre y, uniform width] in page pixels")
    x, y, w = box
    if not (0 <= x <= 1024 and 0 <= y <= 1536 and 0 < w <= 3072):
        raise ValueError("Placement outside page")


def checked(folder, digest):
    stamp = receipt(folder, digest)
    if stamp != load(folder / "receipt.json"):
        raise ValueError("Stale projection " + str(folder))
    return stamp


def overlay(issue):
    rows = index(issue)
    records = []
    for label, item, shot, folder, digest in entries(issue, rows):
        stamp = checked(folder, digest)
        row = rows[item["panel"]]
        page = f"{int(row['page']):02}.png"
        box = item.get("box")
        if box is not None:
            validate_box(box)
        proof = fingerprint([stamp, sha(issue / "Pages" / page), box])
        state = item["status"] if proof == item.get("proof") else "pending"
        records.append(
            {
                "id": label,
                "owner": item["owner"],
                "title": f"{row['page']}.{row['panel']}  ·  {item['owner']}",
                "path": folder.relative_to(issue / "Geometry").as_posix(),
                "page": "../Pages/" + page,
                "box": box,
                "state": state.capitalize()
                + " · "
                + ("Restaged" if "pose" in item or "extra" in item else "Shot pose"),
                "note": item.get(
                    "reason", "Inspect the fit before marking this detail."
                ),
                "proof": proof,
            }
        )
    if not records:
        raise ValueError("No rigid features in this issue")
    template = Path(__file__).with_suffix(".html").read_text()
    html = template.replace("__DATA__", json.dumps(records).replace("<", r"\u003c"))
    path = issue / "Geometry/Review.html"
    path.write_text(html)
    draft = {r["id"]: r["proof"] for r in records}
    (issue / "Geometry/proofs.json").write_text(json.dumps(draft, indent=2) + "\n")
    return records


def check_design():
    if not details_rules:
        raise ValueError("Configure campaign rules before projecting details")
    details_rules.check_design(MODELS, load, sha)


def verify(issue, rows, only=None, final=False):
    needed = requirements(issue, rows)
    if only and only not in rows:
        raise ValueError("Unknown panel " + only)
    if not needed and not (issue / "Geometry/plan.json").exists():
        return 0
    check_design()
    count = 0
    for label, item, shot, folder, digest in entries(issue, rows, only):
        stamp = checked(folder, digest)
        if final:
            row = rows[item["panel"]]
            page = issue / "Pages" / f"{int(row['page']):02}.png"
            check_review(item, stamp, page, label)
        if (folder / "trace.svg").read_text() != trace(folder):
            raise ValueError(label + " stale tracing layer")
        count += 1
    return count


def prepare(issue):
    path = issue / "Geometry/plan.json"
    plan = load(path) if path.exists() else {}
    required = requirements(issue, index(issue))
    for label, item in required.items():
        plan.setdefault(label, item)
    if required or plan:
        path.parent.mkdir(exist_ok=True)
        path.write_text(json.dumps(plan, indent=2, ensure_ascii=False) + "\n")
    return path


def trace(folder):
    import base64

    frame = load(folder / "frame.json")
    width, height = frame["pixels"]
    x, y, size = frame["box"]
    data = base64.b64encode((folder / "layer.png").read_bytes()).decode("ascii")
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" width="{width}" height="{height}" viewBox="0 0 {width} {height}">\n'
        f'<image x="{x - size / 2}" y="{y - size / 2}" width="{size}" height="{size}" xlink:href="data:image/png;base64,{data}"/>\n</svg>\n'
    )


def packet(issue, rows, only=None):
    guides = []
    for label, item, shot, folder, digest in entries(issue, rows, only):
        checked(folder, digest)
        svg = folder / "trace.svg"
        if not svg.exists():
            svg.write_text(trace(folder))
        if svg.read_text() != trace(folder):
            raise ValueError("Projection changed " + label)
        guides.append(str(svg.relative_to(issue)))
    return guides


def check_review(item, stamp, page, label):
    proof = fingerprint([stamp, sha(page), item.get("box")])
    if item.get("proof") != proof:
        raise ValueError(label + " needs a current overlay review")
    check_fields(item, ["reason"], label)
    if item["status"] == "pass":
        validate_box(item.get("box"))
    elif item["status"] != "hidden" or "box" in item:
        raise ValueError(label + " unresolved projection")
