"""Bind visual prop checks to the staged pose and to its independent ink read."""

import pose_review
from scene_review import check_fields, sha
from series import staging_rules

CUES = ("contact", "anatomy", "weight", "clearance")
TASK = (
    "Survey every visible hand and support, including extras. Record handling.survey "
    "and handling.items by name, including untracked objects and carried people. "
    "Trace each carrier and brace separately from shoulder through elbow to wrist. "
    "Reject incidental touching or a grip on clothing as evidence of a lift. For each visible item "
    "check contact, anatomy, weight and clearance through the cut. Explain occlusion. "
    "Inspect another angle of the pose on the rough. Recheck the actual drawing at "
    "full and phone size. Give a repair and retest for any doubtful result."
)


def views(issue, panel, shot):
    folder = issue / "Studies" / "Handling" / panel
    if not shot or not folder.exists():
        return {}
    pose = (issue / shot).with_suffix(".blend")
    current = folder / sha(pose)
    return {
        p.relative_to(issue).as_posix(): sha(p)
        for p in sorted([*current.glob("angle*.png"), *current.glob("skeleton.png")])
    }


def expected(marks):
    items = {
        key: state["holder"]
        for key, state in marks.items()
        if key.startswith("prop ") and isinstance(state, dict) and "holder" in state
    }
    custom = getattr(staging_rules, "held_items", None)
    if custom:
        items.update(custom(marks))
    return items


def template(holders):
    return {
        "survey": "",
        "items": {
            key: {"holder": actor, "status": "pending", "view": "", **dict.fromkeys(CUES, "")}
            for key, actor in holders.items()
        },
    }


def findings(panel, report, holders, *, rough):
    """A missing observation is an incomplete review, never an implicit pass."""
    if not isinstance(report, dict) or not isinstance(report.get("items"), dict):
        raise ValueError(f"{panel} record handling.survey and handling.items")
    check_fields(report, ("survey",), f"{panel} handling")
    items = report["items"]
    missing = holders.keys() - items.keys()
    if missing:
        raise ValueError(f"{panel} review support or occlusion for {sorted(missing)}")
    accounts = set()
    for name, note in items.items():
        label = f"{panel} {name}"
        if not name.strip() or not isinstance(note, dict):
            raise ValueError(f"{panel} name the prop and record its support")
        check_fields(note, ("holder",), label)
        if name in holders and holders[name] != note["holder"]:
            raise ValueError(f"{label} reconcile holder with {holders[name]} in the pose")
        status = note.get("status")
        if status == "hidden":
            check_fields(note, ("occlusion",), label)
        elif status == "natural":
            check_fields(note, CUES, label)
            account = tuple(" ".join(note[k].casefold().split()) for k in CUES)
            if account in accounts:
                raise ValueError(f"{label} trace each support separately, repeated evidence")
            accounts.add(account)
            if rough:
                check_fields(note, ("view",), label)
        elif status in ("uncertain", "mismatch"):
            check_fields(note, ("evidence", "repair", "retest"), label)
            route = "inspect" if status == "uncertain" else "generate"
            if rough or note.get("source") == "pose":
                route = "reblock" if status == "mismatch" else "inspect"
            yield route, f"{label} {note['evidence']} Fix: {note['repair']} Retest: {note['retest']}"
        else:
            raise ValueError(f"{label} record natural, hidden, uncertain or mismatch")


def clearance(brief, report):
    problems = list(findings(brief["panel"], report, brief["holders"], rough=True))
    if problems:
        raise ValueError("\n".join(f"{route}: {reason}" for route, reason in problems))
    if any(item["status"] == "natural" for item in report["items"].values()):
        if not any(path.split("/")[-1].startswith("angle") for path in brief.get("prop_views", {})):
            raise ValueError(
                f"{brief['panel']} render a second angle with tools/prop_views.py "
                "and repeat rough before approving contact"
            )
    if brief.get("trace_required"):
        if not any(path.endswith("/skeleton.png") for path in brief.get("prop_views", {})):
            raise ValueError(f"{brief['panel']} render prop_views.py --skeleton and repeat rough")
        check_fields(report, ("skeleton",), brief["panel"])
        pose_review.observations(brief, report)
    return report


def ink(record, report):
    holders = {
        name: item["holder"] for name, item in record["handling"]["items"].items()
    }
    yield from findings(record["brief"]["panel"], report, holders, rough=False)
    if record["brief"].get("trace_required"):
        check_fields(report, ("skeleton",), record["brief"]["panel"])
        pose_review.ink_observations(record, report)
        if report["skeleton"].strip() == record["handling"]["skeleton"].strip():
            raise ValueError("Trace the ink independently of the rough")


def blind_read(panel, census):
    read = census.get("support_read")
    if not isinstance(read, dict) or read.get("status") not in ("clear", "uncertain"):
        raise ValueError(f"{panel} get an independent full-body support_read from the clean ink")
    check_fields(read, ("evidence",), panel)
    if read["status"] == "uncertain":
        yield "inspect", f"{panel} unresolved load in the blind read. {read['evidence']} Check side views and redraw unclear contact."
