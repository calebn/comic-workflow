"""Resolve actor detail references from the indexed shots, never by filename order."""

import json
import math
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

from costume import DETAILS, SHIELD_SOURCES, check_cast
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

OWNERS = {
    **DETAILS,
    "Ru": "horns",
    "Wulfric": "pendant",
    "Krustus": "hat",
    "Garrik": "cog",
}
RIGID = MODELS / "Rigid"


def requirements(issue, rows):
    result = {}
    last = None
    for key, row in rows.items():
        if not row["shot_file"]:
            continue
        shot = load(local(issue, row["shot_file"]))
        last = check_cast(shot, last)
        for owner, pose in shot["cast"].items():
            if owner in OWNERS and (
                owner != "Krustus" or pose.get("hat", {}).get("socket") != "off"
            ):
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
        if "pendant" in change:
            pose["pendant"] = change["pendant"]
    if owner not in shot["cast"]:
        raise ValueError("Missing actor " + owner)
    if shot["cast"][owner].get("hat", {}).get("socket") == "off":
        raise ValueError("Hat is off")
    return shot


def assets():
    files = [
        "rigid_render.py",
        "rigid_pose.py",
        "hat_pose.py",
        "continuity.py",
        "Rigid/Fittings.blend",
        "Party.blend",
        "Hat of Vermin/Hat of Vermin.blend",
    ]
    return {f: sha(MODELS / f) for f in files}


def costume_pass(issue, owner, shot=None):
    if owner == "Wulfric" and shot and shot.get("sunrise_bearer") == owner:
        return False
    return owner in DETAILS or (owner == "Wulfric" and issue.resolve() not in ARCHIVE)


def entries(issue, rows, only=None):
    if only and only not in rows:
        raise ValueError("Unknown panel " + only)
    needed = requirements(issue, rows)
    plan = load(issue / "Geometry/plan.json")
    missing = needed.keys() - plan.keys()
    if missing:
        raise ValueError("Unstaged features: " + ", ".join(sorted(missing)))
    files = assets()
    for label, item in plan.items():
        key, owner = item["panel"], item["owner"]
        if only and key != only:
            continue
        if key not in rows or owner not in OWNERS or label != key + "-" + owner:
            raise ValueError("Invalid detail " + label)
        shot = resolved(issue, rows[key], item)
        if issue.resolve() not in ARCHIVE:
            verify_shot(key, shot)
        refs = files
        if costume_pass(issue, owner, shot):
            refs = {
                **files,
                **{
                    f: sha(MODELS / f)
                    for f in ("wardrobe.py", "costume_render.py", "keepsakes.py")
                },
            }
        if owner == "Regnor" and shot["cast"][owner].get("shield_model"):
            refs = refs | {name: sha(MODELS / name) for name in SHIELD_SOURCES}
        detail_shot = shot
        if owner != "Regnor" and "shield_model" in shot["cast"].get("Regnor", {}):
            cast = {**shot["cast"], "Regnor": dict(shot["cast"]["Regnor"])}
            cast["Regnor"].pop("shield_model")
            detail_shot = {**shot, "cast": cast}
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
                "costume": costume_pass(issue, item["owner"], shot),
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
            full_shields = [
                job
                for job in jobs
                if job["who"] == "Regnor"
                and job["shot"]["cast"]["Regnor"].get("shield_model")
            ]
            for script, batch in (
                ("costume_render.py", [job for job in jobs if job not in full_shields]),
                ("shield_model.py", full_shields),
            ):
                if batch:
                    req.write_text(json.dumps(batch))
                    subprocess.run([python, str(MODELS / script), str(req)], check=True)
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
    data = load(RIGID / "approval.json")
    if (
        data.get("status") != "approved"
        or data.get("bands_per_horn") != 3
        or data["library"] != sha(RIGID / "Fittings.blend")
        or data["sheet"] != sha(RIGID / "Turnaround.png")
    ):
        raise ValueError("Review Ru’s revised model and turnaround")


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
