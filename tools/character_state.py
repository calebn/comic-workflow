import re
from pathlib import Path

import scene_review
from costume import shield
from positions import marks

PANEL_ID = re.compile(r"S[0-9.]+-[0-9]{3,}")


def object_at(value, label):
    if not isinstance(value, dict):
        raise TypeError(f"{label} must be an object")
    return value


def read_object(path):
    try:
        return object_at(scene_review.load(path), path)
    except FileNotFoundError as exc:
        raise ValueError(f"Missing character continuity input {path}") from exc


def actor_names(value, known, label):
    if (
        not isinstance(value, list)
        or any(not isinstance(name, str) or name not in known for name in value)
        or len(value) != len(set(value))
    ):
        raise ValueError(
            f"{label} must list distinct actors from Art/Characters/Identity.json"
        )
    return set(value)


def actor_fields(value, known, label):
    result = object_at(value, label)
    actor_names(list(result), known, label)
    for actor, fields in result.items():
        if not object_at(fields, f"{label} {actor}") or any(
            not field.strip() or not isinstance(text, str) or not text.strip()
            for field, text in fields.items()
        ):
            raise ValueError(f"{label} {actor} needs nonblank field names and values")
    return result


def handoff(issue, closing):
    files = ("Characters.json", "panels.tsv", "Review.json")
    inputs = {name: scene_review.sha(issue / name) for name in files}
    return {**closing, "receipt": scene_review.fingerprint([closing, inputs])}


def starting_state(issue, previous, known):
    if previous is None:
        return {}, {}
    if not isinstance(previous, str) or not previous.strip():
        raise ValueError(
            "Characters.json previous must name a repo-relative issue or be null"
        )
    root = scene_review.ROOT.resolve()
    previous_dir = (root / previous).resolve()
    path = (previous_dir / "Characters.end.json").resolve()
    if (
        Path(previous).is_absolute()
        or previous_dir in {root, issue.resolve()}
        or not previous_dir.is_relative_to(root)
        or path.parent != previous_dir
    ):
        raise ValueError(
            "Characters.json previous must name another issue inside the repository"
        )
    record = read_object(path)
    receipt = record.pop("receipt", None)
    if receipt != handoff(previous_dir, record)["receipt"]:
        raise ValueError(
            f"Stale handoff at {path}. Verify the previous issue and rebuild its closing state."
        )
    fields = actor_fields(record.get("characters"), known, path)
    return fields, {
        actor: {
            field: {"source": path.relative_to(root).as_posix()} for field in values
        }
        for actor, values in fields.items()
    }


def verify_pose(key, actor, pose, fields):
    if actor == "Regnor":
        field, actual = "shield", shield(pose)[0]
    elif actor == "Ru":
        field, actual = "scarf", pose.get("scarf", "worn")
    elif actor == "Krustus":
        field, actual = "hat", pose.get("hat", {}).get("socket")
    else:
        return
    if field in fields and fields[field] != actual:
        raise ValueError(
            f"{key} reconcile {actor} {field} with the shot. Expected {fields[field]}, staged {actual}."
        )


def timeline(issue, rows):
    """Return panel continuity in index order and an issue-end character snapshot."""
    indexed = scene_review.index(issue)
    if rows != indexed or any(not PANEL_ID.fullmatch(key) for key in indexed):
        raise ValueError(
            "Character continuity requires every stable panel ID from panels.tsv"
        )

    known = read_object(scene_review.ROOT / "Art/Characters/Identity.json")
    source = read_object(issue / "Characters.json")
    if source.keys() != {"previous", "scenes", "changes"}:
        raise ValueError("Characters.json must contain previous, scenes and changes")

    plans = scene_review.scene_beats(issue)
    if plans.keys() != indexed.keys():
        raise ValueError(
            "Scene plans must cover every panel in panels.tsv exactly once"
        )
    paths = sorted((issue / "Scenes").glob("*/plan.json"))
    rosters = object_at(source["scenes"], "Characters.json scenes")
    if rosters.keys() != {path.parent.name for path in paths}:
        raise ValueError("Characters.json needs exactly one roster per active scene")
    present = {
        beat["id"]: actor_names(rosters[path.parent.name], known, path.parent.name)
        for path in paths
        for beat in scene_review.load(path)["panels"]
    }

    changes = object_at(source["changes"], "Characters.json changes")
    if changes.keys() - indexed.keys():
        raise ValueError(
            "Characters.json changes must use stable panel IDs from panels.tsv"
        )
    for key, actors in changes.items():
        for actor, fields in actor_fields(actors, known, key).items():
            if actor not in present[key] or "source" not in fields or len(fields) < 2:
                raise ValueError(
                    f"{key} {actor} needs a scene roster entry, a change and its source"
                )

    declared = {}
    for key, row in indexed.items():
        value = (row.get("identity_cast") or "").strip()
        names = [] if value == "none" else [name.strip() for name in value.split(",")]
        declared[key] = actor_names(
            names, known, f"{key} identity_cast (use none for an empty shot)"
        )
        if declared[key] - present[key]:
            raise ValueError(
                f"{key} identity_cast contains actors missing from the scene roster"
            )

    state, evidence = starting_state(issue, source["previous"], known)
    last_visible = {}
    panels = {}
    for space, shot, beat in scene_review.movement_history(issue, indexed):
        key = beat["id"]
        visible = declared[key]
        if visible != shot.get("cast", {}).keys():
            raise ValueError(
                f"{key} identity_cast must exactly match the staged actors"
            )
        for actor, fields in changes.get(key, {}).items():
            for field, value in fields.items():
                if field != "source":
                    state.setdefault(actor, {})[field] = value
                    evidence.setdefault(actor, {})[field] = {
                        "panel": key,
                        "source": fields["source"],
                    }

        for actor, pose in shot.get("cast", {}).items():
            verify_pose(key, actor, pose, state.get(actor, {}))
        panel_marks = marks(space, shot, beat)
        actors = {
            actor: {
                "fields": state.get(actor, {}).copy(),
                "evidence": evidence.get(actor, {}).copy(),
                "previous_visible": last_visible.get(actor),
            }
            for actor in sorted(present[key])
        }
        panels[key] = {
            "visible": {actor: actors[actor] for actor in sorted(visible)},
            "off_camera": {
                actor: actors[actor] for actor in sorted(present[key] - visible)
            },
            "marks": panel_marks,
            "direction": beat["direction"],
        }
        for actor in visible:
            last_visible[actor] = {"panel": key, "mark": panel_marks[f"actor {actor}"]}
    if list(panels) != list(indexed):
        raise ValueError("Movement history must cover every panel in reading order")
    return panels, {"characters": state, "evidence": evidence}
