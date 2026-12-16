"""Require a current, human-readable review of the art that goes to print."""

import csv
import hashlib
import json
import re
from pathlib import Path

import identity
from scene_review import ARCHIVE, ART, check_fields, load
from series import PROOF_ARCHIVE


def proof_hash(issue, page):
    page = f"{int(page):02}"
    digest = hashlib.sha256()
    paths = [issue / "Pages" / (page + ".png")]
    base = issue / "Art" / (page + ".png")
    if base.exists():
        paths.append(base)
    for name in ("inserts.json", "Lettering/" + page + ".json"):
        path = issue / name
        if path.exists():
            data = json.loads(path.read_text())
            if name == "inserts.json":
                data = data.get(page, [])
                paths.extend(issue / "Art" / (p["name"] + ".png") for p in data)
            digest.update(json.dumps(data, sort_keys=True).encode())
    if issue.resolve() not in ARCHIVE and (issue / "Scenes").exists():
        with (issue / "panels.tsv").open(encoding="utf-8", newline="") as f:
            keys = {
                r["panel_id"]
                for r in csv.DictReader(f, delimiter="\t")
                if int(r["page"]) == int(page)
            }
        for plan in sorted((issue / "Scenes").glob("*/plan.json")):
            if any(beat["id"] in keys for beat in load(plan)["panels"]):
                paths.append(plan.with_name("review.json"))
    for path in paths:
        digest.update(hashlib.sha256(path.read_bytes()).digest())
    return digest.hexdigest()


def archived_proofs(issue):
    if issue.resolve() in PROOF_ARCHIVE:
        return load(issue / "Archived proofs.json")
    return {}


def review(issue, rows, only=None):
    notes = load(issue / "Review.json")
    if not only and set(notes) != {r["panel_id"] for r in rows}:
        raise ValueError(
            "Review every panel, including inserts and panels without hands"
        )
    baseline = archived_proofs(issue)
    hashes = {}
    identity_hashes = {}
    for row in rows:
        key = row["panel_id"]
        if only and key != only:
            continue
        page = row["page"]
        if page not in hashes:
            hashes[page] = proof_hash(issue, page)
        entry = notes.get(key, {})
        if entry.get("proof") != hashes[page]:
            raise ValueError(
                f"{key} art or lettering changed. Review page {page} again"
            )
        extended = baseline.get(page) != hashes[page]
        if extended:
            records = identity.profiles(issue, row)
            identity.check(key, hashes[page], records, entry, identity_hashes)
        review_entry(key, entry, extended)
    return len(notes)


def review_entry(key, entry, extended=True):
    if extended:
        if entry.get("status") != "pass":
            raise ValueError(f"{key} visual review incomplete")
        check_fields(entry, ART, key)
    if not entry.get("continuity", "").strip():
        raise ValueError(
            f"{key} check the action, prop orientation and screen direction"
        )
    if entry.get("hands") == "none":
        return
    hands = entry.get("hands")
    if not isinstance(hands, list) or not hands:
        raise ValueError(f"{key} record each hand or explicitly mark none")
    seen = set()
    for hand in hands:
        if not isinstance(hand, str) or not re.fullmatch(
            r"\S+ (left|right|obscured) (palm|back|edge|obscured) ([1-5]|hidden) .+",
            hand,
        ):
            raise ValueError(
                f"{key} identify owner, arm, view, digit count and thumb position"
            )
        owner, side, _view, count, why = hand.split(" ", 4)
        if (owner, side) in seen and side != "obscured":
            raise ValueError(f"{key} duplicate {owner} {side} arm")
        seen.add((owner, side))
        if count != "5" and "occluded" not in why:
            raise ValueError(f"{key} explain occluded digits or redraw")
        if "thumb" not in why or "reject" in why:
            raise ValueError(f"{key} check thumb against shoulder, wrist and palm")


def prepare(issue):
    with (issue / "panels.tsv").open() as f:
        rows = list(csv.DictReader(f, delimiter="\t"))
    output = issue / "Review.json"
    prior = json.loads(output.read_text()) if output.exists() else {}
    hashes = {p: proof_hash(issue, p) for p in {r["page"] for r in rows}}
    result = {}
    identity_hashes = {}
    baseline = archived_proofs(issue)
    for row in rows:
        key = row["panel_id"]
        proof = hashes[row["page"]]
        old = prior.get(key, {})
        if baseline.get(row["page"]) == proof and old.get("proof") == proof:
            result[key] = old
            continue
        records = identity.profiles(issue, row)
        source = identity.receipt(key, proof, records, identity_hashes)
        if old.get("proof") == proof and old.get("identity_source") == source:
            result[key] = old
            continue
        result[key] = {
            "proof": proof,
            "hands": None,
            "continuity": "",
            "status": "pending",
            **dict.fromkeys(ART, ""),
            "identity": identity.draft(records),
            "identity_source": source,
        }
    draft = issue / "Review.draft.json"
    with draft.open("x") as f:
        json.dump(result, f, indent=2, ensure_ascii=False)
        f.write("\n")


if __name__ == "__main__":
    import sys

    from script_review import require_script

    issue = Path(sys.argv[1])
    require_script(issue)
    prepare(issue)
