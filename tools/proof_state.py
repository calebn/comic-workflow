import os
import subprocess

import character_state
import identity
import page_design
import pose_review
import prop_review
from scene_review import (
    check_fields,
    check_pass,
    create,
    fingerprint,
    load,
    local,
    scene_beats,
    sha,
)


def briefs(issue, rows, keys):
    design = page_design.check(issue, rows) if (issue / page_design.MANIFEST).is_file() else {}
    panels, _ = character_state.timeline(issue, rows)
    beats = scene_beats(issue)
    scenes = {
        b["id"]: p.parent
        for p in (issue / "Scenes").glob("*/plan.json")
        for b in load(p)["panels"]
    }
    refs = {}
    for key in keys:
        scene = scenes[key]
        board = load(scene / "review.json")
        shot = rows[key]["shot_file"]
        image = (
            local(issue, shot).with_suffix(".png")
            if shot
            else local(issue, beats[key][1]["insert"])
        )
        cast = panels[key]["visible"]
        profiles = identity.select(cast, key)
        brief = {
            "panel": key,
            **panels[key],
            "prop_views": prop_review.views(issue, key, shot),
            "holders": prop_review.expected(panels[key]["marks"]),
            "line": rows[key]["scene_or_line"],
            "reference": os.path.relpath(image, issue.resolve()),
            "render": sha(image),
            "board": fingerprint(board),
            "take": board["takes"][key],
            "handoff": board["handoff"],
            "identity": identity.source(profiles, refs),
        }
        if key in design:
            brief["page_design"] = design[key]
        check = pose_review.preflight(issue, rows, key, beats[key][1])
        if check:
            brief["pose_check"] = check
        if check or beats[key][1].get("trace_required") or len(set(brief["holders"].values())) > 1:
            brief["trace_required"] = True
        yield key, brief


def proof(issue, brief, prepare=False):
    key = brief["panel"]
    folder = issue / "Roughs" / key / fingerprint(brief)
    image = folder / "rough.jpg"
    path = folder / "review.json"
    if prepare and not path.exists():
        folder.mkdir(parents=True, exist_ok=True)
        subprocess.run(
            [
                "magick",
                str(local(issue, brief["reference"])),
                "-thumbnail",
                "640x640>",
                "-quality",
                "85",
                str(image),
            ],
            check=True,
        )
        create(
            path,
            {
                "digest": fingerprint([brief, sha(image)]),
                "status": "pending",
                "supervisor": "",
                "silent": "",
                "continuity": "",
                "handling": {
                    **prop_review.template(brief.get("holders", {})),
                    **pose_review.template(brief),
                },
                "actors": dict.fromkeys(brief["visible"], ""),
            },
        )
    if not path.exists():
        raise ValueError(
            f"{key} needs a current character proof. Run rough and review the small image before painting."
        )
    if prepare:
        return {
            "brief": brief,
            "prop_check": prop_review.TASK + (
                " Record handling.skeleton from head through both feet, including concealed joints. "
                "Complete each seeded pose and comparison. Reblock faults. For a false alarm give "
                "the exact alternate view path and specific visual evidence under exceptions."
                if brief.get("trace_required") else ""
            ),
            "profiles": identity.select(brief["visible"], key),
            "image": str(image),
            "review": str(path),
        }
    record = load(path)
    check_pass(
        record,
        fingerprint([brief, sha(image)]),
        ("supervisor", "silent", "continuity"),
        f"{key} rough",
    )
    actors = record.get("actors")
    if not isinstance(actors, dict) or actors.keys() != brief["visible"].keys():
        raise ValueError(f"{key} review each visible actor on the rough")
    check_fields(actors, brief["visible"], f"{key} rough")
    handling = prop_review.clearance(brief, record.get("handling"))
    return {"brief": brief, "clearance": fingerprint(record), "handling": handling}


def census(issue, key, prepare=False):
    clean = issue / "Panels" / key / "clean.png"
    digest = sha(clean)
    path = issue / "Census" / key / (digest + ".json")
    if prepare:
        if not path.exists():
            create(
                path,
                {
                    "clean": digest,
                    "reader": "",
                    "evidence": "",
                    "observed": {},
                    "uncertain": None,
                },
            )
        return {
            "image": str(clean),
            "report": str(path),
            "task": "Read only the clean art. List each visible character in observed with visual evidence. Include fragments and reflections. List uncertain figures in uncertain, or [] if none. Independently trace every visible body and each support from the ink. Record support_read with status clear or uncertain and visual evidence under evidence.",
        }
    if not path.exists():
        raise ValueError(
            f"{key} run census on the current clean art before starting review"
        )
    report = load(path)
    check_fields(report, ("reader", "evidence"), key)
    observed = report.get("observed")
    if (
        report.get("clean") != digest
        or not isinstance(observed, dict)
        or not isinstance(report.get("uncertain"), list)
    ):
        raise ValueError(f"{key} complete a fresh cast census on the clean art")
    check_fields(observed, observed, key)
    return report


def ink(issue, rows, key, cache):
    if "briefs" not in cache:
        keys = rows if cache.get("full_issue") else [key]
        cache["briefs"] = dict(briefs(issue, rows, keys))
    return {**proof(issue, cache["briefs"][key]), "census": census(issue, key)}


def discrepancies(key, cast, report):
    seen = report["observed"].keys()
    if cast != seen or report["uncertain"]:
        yield (
            "inspect",
            (
                f"{key} reconcile the blind census. Extra {sorted(seen - cast)}, missing {sorted(cast - seen)}, "
                f"uncertain {report['uncertain']}. Inspect the clean crop, reblock intended figures or remove unintended ones, then repeat census."
            ),
        )


def compare(record, observations):
    key = record["brief"]["panel"]
    cast = record["brief"]["visible"].keys()
    yield from discrepancies(key, cast, record["census"])
    if record["brief"].get("trace_required"):
        yield from prop_review.blind_read(key, record["census"])
    if not isinstance(observations, dict) or observations.keys() != cast:
        yield (
            "inspect",
            f"{key} compare the ink against the brief for every visible actor.",
        )
        return
    for name, note in observations.items():
        if not isinstance(note, dict):
            raise TypeError(f"{key} {name} record a status and visual evidence")
        check_fields(note, ("evidence",), f"{key} {name}")
        fields = record["brief"]["visible"][name]["fields"]
        observed = note.get("fields", {})
        if not isinstance(observed, dict) or observed.keys() != fields.keys():
            yield (
                "inspect",
                f"{key} {name} check each current field {sorted(fields)} in the ink or explain what hides it.",
            )
            continue
        check_fields(observed, fields, f"{key} {name}")
        status = note.get("status")
        if status != "match":
            if status not in ("uncertain", "mismatch"):
                raise ValueError(f"{key} {name} record match, mismatch or uncertain")
            check_fields(note, ("repair",), f"{key} {name}")
            yield (
                "inspect" if status == "uncertain" else "generate",
                f"{key} {name} {note['repair']}",
            )
