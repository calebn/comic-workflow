"""Bind the world-space checks, the page projection and the supervisor's observations."""

import subprocess
from pathlib import Path

import pose_check
from scene_review import check_fields, fingerprint, load, local, sha
from series import staging_rules


def bipeds(shot):
    return shot["cast"].keys() - set(getattr(staging_rules, "NON_BIPEDS", ()))


def stage_views(issue, rows, beats, python):
    panels = []
    for beat in beats:
        key = beat["id"]
        path = rows[key]["shot_file"]
        if path and (beat.get("trace_required") or bipeds(load(local(issue, path)))):
            panels.append(key)
    if panels:
        script = Path(__file__).with_name("prop_views.py")
        subprocess.run(
            [python, str(script), str(issue), *panels, "--skeleton"], check=True
        )


def evidence(issue, key, path, spec):
    blend = sha(path.with_suffix(".blend"))
    folder = issue / "Studies" / "Handling" / key / blend
    repair = f"{key} rerun tools/prop_views.py for this panel with --skeleton, then repeat rough"
    try:
        data = load(folder / "pose.json")
        if (
            data["version"] != 1
            or data["blend"] != blend
            or data["shot"] != fingerprint(spec)
            or data["actors"].keys() != bipeds(spec)
        ):
            raise ValueError("stale geometry or incomplete cast")
        for actor in data["actors"].values():
            pose_check.validate(actor)
        hashes = {
            str(p.relative_to(issue)): sha(p)
            for p in (
                folder / "pose.json",
                folder / "skeleton.png",
                folder / "skeleton.json",
            )
        }
    except (AttributeError, KeyError, OSError, TypeError, ValueError) as exc:
        raise ValueError(f"{repair} ({exc})") from exc
    return data["actors"], hashes


def preflight(issue, rows, key, beat):
    """Compare adjacent cuts by default and declared holds even across cutaways."""
    path = rows[key]["shot_file"]
    spec = load(local(issue, path)) if path else {"cast": {}}
    cast = bipeds(spec)
    holds = beat.get("hold_from", {})
    support = beat.get("support", {})
    for name, entries in (("hold_from", holds), ("support", support)):
        if not isinstance(entries, dict) or entries.keys() - cast:
            raise ValueError(f"{key} map {name} to current biped names")
    if not cast:
        return None
    actors, hashes = evidence(issue, key, local(issue, path), spec)
    prior = list(rows)[: list(rows).index(key)]
    adjacent = prior[-1] if prior else None
    flags, comparisons, sources = {}, {}, {}
    for name in sorted(cast):
        declaration = support.get(name, {"mode": "either"})
        if not isinstance(declaration, dict) or declaration.get("mode") not in (
            "either",
            "both",
            "left",
            "right",
            "airborne",
            "supported",
        ):
            raise ValueError(
                f"{key} {name} declare the supporting foot, flight or other support"
            )
        if declaration["mode"] in ("airborne", "supported"):
            check_fields(declaration, ("reason",), f"{key} {name} support")
        for code, tip in pose_check.screen(actors[name], declaration["mode"]).items():
            flags[f"{name}/{code}"] = tip
        source = holds.get(name, adjacent)
        held = name in holds or bool(beat.get("hold"))
        if name in holds and source not in prior:
            raise ValueError(f"{key} {name} hold_from needs an earlier panel")
        if not source:
            continue
        if source not in sources:
            old_path = rows[source]["shot_file"]
            old = load(local(issue, old_path)) if old_path else {"cast": {}}
            sources[source] = (old_path, old)
        old_path, old = sources[source]
        if name not in bipeds(old) or old.get("set") != spec.get("set"):
            if held:
                raise ValueError(f"{key} {name} must hold from the same set and actor")
            continue
        if source not in comparisons:
            previous, files = evidence(issue, source, local(issue, old_path), old)
            hashes.update(files)
            comparisons[source] = {"actors": {}, "poses": previous}
        comparison = comparisons[source]
        comparison["actors"][name] = "hold" if held else "cut"
        for code, tip in pose_check.compare(
            comparison["poses"][name], actors[name], held
        ):
            if held:
                raise ValueError(f"{key} {name} from {source} reblock. {tip}")
            flags[f"{name}/cut.{code}"] = f"From {source}. {tip}"
    return {
        "evidence": hashes,
        "actors": sorted(cast),
        "support": support,
        "compare": {key: item["actors"] for key, item in comparisons.items()},
        "flags": flags,
    }


def template(brief):
    if not brief.get("trace_required"):
        return {}
    result = {"skeleton": ""}
    if check := brief.get("pose_check"):
        result["poses"] = dict.fromkeys(check["actors"], "")
        result["comparisons"] = {
            source: dict.fromkeys(actors, "")
            for source, actors in check["compare"].items()
        }
        result["exceptions"] = {
            flag: {"view": "", "evidence": ""} for flag in check["flags"]
        }
    return result


def observations(brief, report):
    check = brief.get("pose_check")
    if not check:
        return
    key = brief["panel"]
    views = {
        path for path in brief["prop_views"] if Path(path).name.startswith("angle")
    }
    if not views:
        raise ValueError(
            f"{key} obtain a second angle with tools/prop_views.py --skeleton"
        )
    for field in ("poses", "comparisons", "exceptions"):
        if not isinstance(report.get(field, {}), dict):
            raise TypeError(f"{key} fill the named entries in handling.{field}")
    check_fields(
        report.get("poses") or {},
        check["actors"],
        f"{key} trace each body in handling.poses",
    )
    for source, actors in check["compare"].items():
        notes = report.get("comparisons", {}).get(source, {})
        if not isinstance(notes, dict):
            raise TypeError(f"{key} give a comparison by actor for {source}")
        check_fields(
            notes or {},
            actors,
            f"{key} compare against {source} in handling.comparisons",
        )
    seen = set()
    for code, tip in check["flags"].items():
        note = report.get("exceptions", {}).get(code)
        if not isinstance(note, dict) or note.get("view") not in views:
            raise ValueError(
                f"{key} {code} reblock or document the exact alternate view. {tip}"
            )
        check_fields(note, ("evidence",), f"{key} {code} {tip}")
        text = " ".join(note["evidence"].casefold().split())
        if text in seen:
            raise ValueError(
                f"{key} {code} repeated evidence. Check each exception separately."
            )
        seen.add(text)


def ink_observations(record, report):
    check = record["brief"].get("pose_check")
    if not check:
        return
    label = record["brief"]["panel"] + " ink handling.poses"
    notes = report.get("poses")
    if not isinstance(notes, dict):
        raise TypeError(f"{label} trace every body in the ink")
    check_fields(notes, check["actors"], label)
    prior = record["handling"]["poses"]
    for actor in check["actors"]:
        if notes[actor].strip() == prior[actor].strip():
            raise ValueError(f"{label} independently retrace {actor} on the ink")
