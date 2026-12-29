"""Scene staging, targeted proof inspection and standalone art checks."""

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

import appearance
import character_state
import geometry
import identity
import page_design
import panel_review
import photography
import proof_state
import script_review
from series import EXAMPLES, UNREVIEWED, review_rules
from check_issue import check
from continuity_review import review, review_entry
from scene_review import (
    ARCHIVE,
    ART,
    board,
    check_fields,
    create,
    direct,
    fingerprint,
    index,
    load,
    plan,
    ready,
    sha,
    stage,
)


def art(path, refs=None):
    report = path.with_name(path.name + ".review.json")
    if refs is not None:
        if not refs:
            raise ValueError("Supply at least one source or reference image")
        names = [os.path.relpath(ref, path.parent) for ref in refs]
        notes = {
            "references": names,
            "status": "pending",
            "hands": None,
            "continuity": "",
            **dict.fromkeys(ART, ""),
        }
    else:
        notes = load(report)
    if not notes["references"]:
        raise ValueError("Missing reference art")
    digest = fingerprint(
        [sha(path), [(r, sha(path.parent / r)) for r in notes["references"]]]
    )
    if refs is not None:
        notes.update(appearance.standalone_template())
        if getattr(review_rules, "standalone_template", None):
            notes.update(review_rules.standalone_template())
        create(report, dict(notes, digest=digest))
        return f"Pending visual review in {report}"
    if notes.get("digest") != digest:
        raise ValueError("Art or reference changed. Prepare another review")
    review_entry(path.name, notes)
    cast = appearance.standalone_cast(notes, check_fields)
    appearance.check(appearance.notes(notes, cast, "face_likeness"), check_fields)
    for _, item in appearance.repairs(appearance.notes(notes, cast, "face_likeness")):
        raise ValueError(f"{item['department']} needs review. {item['repair']}")
    if getattr(review_rules, "check_standalone", None):
        review_rules.check_standalone(notes, check_fields)
    return f"Reviewed {path}"


def frame(issue, key):
    rows = index(issue)
    ids = list(rows)
    if key not in rows:
        raise ValueError(f"Unknown panel {key}")
    i = ids.index(key)
    for n in range(max(0, i - 1), min(len(ids), i + 2)):
        row = rows[ids[n]]
        print(
            f"{'>' if n == i else ' '} {ids[n]}  {row['page']}.{row['panel']}  {row['elapsed']}  {row['scene_or_line']}"
        )
        print(row["continuity"])
        if row["shot_file"]:
            print((issue / row["shot_file"]).with_suffix(".png"))
        print(issue / "Pages" / f"{int(row['page']):02}.png")
    if issue.resolve() not in ARCHIVE:
        ready(issue, rows, key)
        geometry.verify(issue, rows, key, final=True)
    else:
        print("Archive. Original scene approval is not certified.")
    if issue.resolve() in UNREVIEWED and not (issue / "Review.json").exists():
        return (
            "Archived edition. Inspect the artwork directly. No hand review was recorded."
        )
    review(issue, list(rows.values()), key)
    panel_review.verify_rounds(issue, rows, key)
    entry = load(issue / "Review.json")[key]
    return json.dumps(entry, indent=2, ensure_ascii=False)


def photography_guides(issue, panel):
    plan_file = issue / "Photography/plan.json"
    if not plan_file.is_file() or (panel and panel not in load(plan_file)["shots"]):
        return None
    selection = [panel] if panel else None
    photography.verify(issue, selection, phase="guide")
    if panel:
        return photography.packet(issue, selection)[panel]["paths"]
    return None


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    commands = cli.add_subparsers(dest="mode", required=True)
    for name, description in [
        ("preview", "Prepare, check or renew a private DigitalOcean reader"),
        ("script", "Present a reading draft or record the user’s decision"),
        (
            "round",
            "Start independent checks, prepare a verdict or record a passed panel",
        ),
        ("geometry", "Plan, render, overlay or verify rigid details"),
        ("design", "Check page thumbnails and print the selected camera brief"),
        ("plan", "Create an editable scene plan from consecutive panel IDs"),
        ("direct", "Check and print the Director’s scene brief before blocking"),
        ("stage", "Render missing shots in Blender and assemble a board"),
        ("board", "Assemble shots for Director and Script Supervisor review"),
        (
            "ready",
            "Verify Director and Script Supervisor clearance for one scene or the full issue",
        ),
        ("rough", "Prepare small character proofs before final illustration"),
        ("census", "Prepare a blind cast read of the clean panel"),
        ("handoff", "Save the verified issue’s closing character state"),
        ("frame", "Inspect a finished panel, both neighbors and review"),
        ("issue", "Check the finished issue and blocking coverage"),
        ("art", "Prepare or verify a standalone illustration review"),
    ]:
        p = commands.add_parser(name, help=description)
        p.add_argument("path", type=Path, metavar="IMAGE" if name == "art" else "ISSUE")
        if name in ("plan", "direct", "stage", "board"):
            p.add_argument("scene")
        if name == "preview":
            p.add_argument(
                "action",
                nargs="?",
                default="create",
                choices=["check", "create", "list", "renew"],
            )
            p.add_argument(
                "--id", help="Snapshot to renew (default is the latest in this edition)"
            )
        if name == "script":
            p.add_argument("action", choices=["present", "revise", "approve", "check"])
            p.add_argument("--version")
            p.add_argument("--reply")
        if name == "round":
            p.add_argument("panel")
            p.add_argument("action", choices=["start", "judge", "check", "accept"])
        if name == "geometry":
            p.add_argument("action", choices=["plan", "render", "overlay", "check"])
            p.add_argument("--panel")
        if name in ("stage", "geometry"):
            p.add_argument("--python", default=sys.executable)
        if name == "design":
            p.add_argument("--inspect", action="store_true")
        if name == "plan":
            p.add_argument("panels", nargs="+")
        if name in ("ready", "rough"):
            p.add_argument("panel", nargs="?")
        if name in ("frame", "census"):
            p.add_argument("panel")
        if name == "census":
            p.add_argument("--check", action="store_true")
        if name == "art":
            p.add_argument("--prepare", nargs="+", type=Path, metavar="REFERENCE")
    a = cli.parse_args()
    path = a.path.resolve()
    if a.mode == "preview":
        try:
            import preview
        except ImportError as exc:
            raise ValueError(
                "Run ./comic setup to install the preview environment"
            ) from exc
        return preview.run(path, a.action, a.id)
    if a.mode == "script":
        if a.action == "present":
            token, file = script_review.present(path)
            return f"{file}\nVersion {token}\nSTOP. Ask the user to approve this script or give revision notes."
        if a.action == "check":
            return (
                script_review.require_script(path)
                or "Historical study or archive. No user receipt."
            )
        return script_review.decide(path, a.action, a.version, a.reply)
    if a.mode == "handoff":
        check(path)
        _, closing = character_state.timeline(path, index(path))
        closing = character_state.handoff(path, closing)
        target = path / "Characters.end.json"
        if not target.exists():
            create(target, closing)
        if load(target) != closing:
            raise ValueError(
                "Preserve the old handoff and issue a new closing snapshot"
            )
        return target
    if a.mode == "census":
        script_review.require_script(path)
        rows = index(path)
        if a.panel not in rows:
            raise ValueError(f"Unknown panel {a.panel}")
        if a.check:
            report = proof_state.census(path, a.panel)
            panels, _ = character_state.timeline(path, rows)
            visible = panels[a.panel]["visible"].keys()
            for _, repair in proof_state.discrepancies(a.panel, visible, report):
                raise ValueError(repair)
            return "Visible cast agrees with the plan. Continue with full-size review."
        return json.dumps(proof_state.census(path, a.panel, prepare=True), indent=2)
    if a.mode in ("round", "geometry"):
        script_review.require_script(path)
    if a.mode == "round":
        if path not in ARCHIVE:
            ready(path, index(path), a.panel)
        result = panel_review.run(path, a.panel, a.action)
        if isinstance(result, str):
            return result
        output = json.dumps(result, indent=2, ensure_ascii=False)
        if a.action == "check" and result["next"] != "pass":
            print(output)
            raise SystemExit(1)
        return output
    if a.mode == "geometry":
        if a.action == "plan":
            return geometry.prepare(path)
        if a.action == "render":
            return geometry.render(path, a.python, a.panel)
        if a.action == "overlay":
            records = geometry.overlay(path)
            return f"{len(records)} views in {path / 'Geometry/Review.html'}"
        return f"{geometry.verify(path, index(path), a.panel, True)} reviewed features"
    if a.mode == "design":
        script_review.require_script(path)
        return json.dumps(page_design.check(path, index(path), inspect=a.inspect), indent=2)
    if a.mode == "plan":
        return plan(path, a.scene, a.panels)
    if a.mode == "direct":
        return direct(path, a.scene)
    if a.mode == "stage":
        return stage(path, a.scene, a.python)
    if a.mode == "board":
        return board(path, a.scene)
    if a.mode in ("ready", "rough"):
        rows = index(path)
        coverage = ready(path, rows, a.panel)
        if path not in ARCHIVE:
            geometry.verify(path, rows, a.panel)
        if path not in ARCHIVE and path not in EXAMPLES:
            keys = [a.panel] if a.panel else rows
            for key, brief in proof_state.briefs(path, rows, keys):
                result = proof_state.proof(path, brief, prepare=a.mode == "rough")
                if a.panel or a.mode == "rough":
                    print(json.dumps(result, indent=2, ensure_ascii=False))
            if a.mode == "rough":
                return "Inspect the small proofs and record the Script Supervisor’s observations before running ready."
        elif a.mode == "rough":
            raise ValueError("Prepare proofs in the active edition")
        if a.mode == "ready":
            guides = photography_guides(path, a.panel)
            if guides:
                print(json.dumps(guides))
        if a.panel and path not in ARCHIVE:
            folder = path / "Scenes" / coverage[a.panel]
            signoff = load(folder / "review.json")
            print(direct(path, coverage[a.panel], a.panel))
            print(f"Take · {signoff['director']} · {signoff['takes'][a.panel]}")
            print(f"Script Supervisor · {signoff['script_supervisor']}")
            print(f"Handoff · {signoff['handoff']}")
            print(f"Environment · {signoff['environment']}")
            space = load(folder / "plan.json")["space"]
            print(
                Path(__file__).resolve().parents[1]
                / "Art/Locations"
                / (space + ".json")
            )
            print(folder / "board.jpg")
            shot = rows[a.panel]["shot_file"]
            if shot:
                print((path / shot).with_suffix(".png"))
                for field, cue in load(path / shot).get("surface_cues", {}).items():
                    print(f"Surface · {field} · {cue}")
        for key in [a.panel] if a.panel else coverage:
            profiles = identity.profiles(path, rows[key])
            identity.source(profiles)
            for actor, record in profiles.items():
                print(f"{key} · {actor} · " + " | ".join(identity.portrait_first(record)))
                for trait, target in record["traits"].items():
                    print(f"  {trait} · {target['value']} · {target['guide']}")
        label = (
            "Historical staging"
            if path in ARCHIVE
            else "Director and Script Supervisor cleared"
        )
        return label + " " + ", ".join(f"{k} ({v})" for k, v in coverage.items())
    if a.mode == "frame":
        return frame(path, a.panel)
    if a.mode == "art":
        return art(path, a.prepare)
    return check(path)


if __name__ == "__main__":
    try:
        print(main())
    except (
        ValueError,
        OSError,
        KeyError,
        TypeError,
        subprocess.CalledProcessError,
    ) as error:
        print(f"Needs review — {error}", file=sys.stderr)
        sys.exit(1)
