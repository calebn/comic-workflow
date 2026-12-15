"""Independent panel reviews, bound to a specific shot and both neighboring frames."""

from html import escape
from math import isfinite
from urllib.parse import quote

import identity
import locations
import proof_state
from costume import shield
from scene_review import (
    ARCHIVE,
    callbacks,
    check_fields,
    create,
    direction,
    fingerprint,
    index,
    load,
    local,
    scene_beats,
    sha,
)

ROLES = {
    "identity": "Compare each trait with the portrait and pose guide. Check for omitted actors and record observations.",
    "staging": "Script Supervisor. Compare the ink with the 3D shot, scene handoff, moves and both neighbors. Check camera, poses, anatomy, hands and props. Record an environment observation against the location card. Trace openings, sightlines, fixed landmarks, weather and light through the cut. Give a repair and retest for drift.",
    "director": "Read the clean panel and neighbors silently first. Record first_read, rhythm, page_read on the 400px page and one performance observation per actor. Compare focus, framing, timing, eyelines, expressions and pose with the direction. Give a repair and retest for each missed beat.",
    "story": "Read the action silently, then compare the script, speaker, dialogue, lettering and reading order.",
}
ROUTES = ("reblock", "inspect", "generate", "letter")
JUDGE_TASK = "Verify the silent action, omissions and spoiler cutoff independently. Decide each finding."


def assignment(family, task):
    return {"family": family, "effort": "medium", "task": task}


def roles(packet):
    roles = dict(ROLES)
    if "continuity" in packet:
        roles["staging"] += (
            " Compare the clean art with continuity.brief and the blind census. "
            "For each visible actor record characters[name] with evidence and status "
            "match, mismatch or uncertain. Include fields with one visual observation "
            "or occlusion reason per current field. Give repair and retest for each non-match."
        )
    if "direction" not in packet["frames"][packet["panel"]]:
        del roles["director"]
    if "shield" in packet["frames"][packet["panel"]]:
        roles["staging"] += (
            " Compare Regnor’s shield with the projected view. Record shield.state, "
            "shield.visibility (visible, hidden or mismatch) and shield.evidence. "
            "For hidden identify the occluder or frame edge. For mismatch file a finding. "
            "For visible include shield.scale with landmarks, guide_px and ink_px. "
            "Register the guide on the body before measuring the same rim span in "
            "both. For a cropped rim use partial with the occluder and contact point. "
            "For visible record surface as front, reverse or edge and observations. "
            "Front: profile, rim, field, emblem, starburst and handedness. Compare thumb and pinkie with Regnor’s handedness guide. Record any occlusion. Describe the broad arch, worn brass rivets, navy scuffs, upright gauntlet and one eye. Restore missing rays behind the hand only. "
            "Reverse: plain back without rays. Edge: name the occlusion. "
            "For visible stowed record stowed_contact with edge, shadow, folds. Show raised thickness outside cloak, "
            "contact shadow and folds passing behind. Repair any mismatch."
        )
    if packet.get("callbacks"):
        roles["staging"] += (
            " After the silent read, compare each earlier frame in callbacks at "
            "400px and full size. Answer each question in callbacks by earlier ID."
        )
    return roles


def check_shield_review(report, expected):
    note = report.get("shield")
    if not isinstance(note, dict) or note.get("state") != expected:
        raise ValueError(f"Compare Regnor’s shield with the blocked {expected} state")
    check_fields(note, ("evidence",), "Regnor’s shield")
    if note.get("visibility") not in ("visible", "hidden", "mismatch"):
        raise ValueError("Record shield visibility as visible, hidden or mismatch")
    if note["visibility"] == "visible":
        surface = note.get("surface")
        fields = {
            "front": ("profile", "rim", "field", "emblem", "starburst", "handedness"),
            "reverse": ("back",),
            "edge": ("occlusion",),
        }
        if not isinstance(surface, str) or surface not in fields:
            raise ValueError("Name shield surface as front, reverse or edge")
        observations = note.get("observations")
        if not isinstance(observations, dict):
            raise ValueError("Record shield surface observations")
        check_fields(observations, fields[surface], "shield surface")
        if expected == "stowed":
            contact = note.get("stowed_contact")
            if not isinstance(contact, dict):
                raise ValueError(
                    "Record stowed_contact above the cloak with edge, shadow and folds"
                )
            check_fields(contact, ("edge", "shadow", "folds"), "stowed_contact")
        scale = note.get("scale")
        if not isinstance(scale, dict):
            raise ValueError("Measure shield scale against the registered body")
        if "partial" in scale:
            check_fields(scale, ("partial",), "shield occlusion")
            if "ink_px" in scale or "guide_px" in scale:
                raise ValueError("Choose a measured span or partial occlusion")
        else:
            check_fields(scale, ("landmarks",), "shield scale")
            guide, ink = scale.get("guide_px"), scale.get("ink_px")
            for span in (guide, ink):
                if type(span) not in (float, int) or not isfinite(span) or span <= 0:
                    raise ValueError(
                        "Measure positive guide_px and ink_px on the same printed scale"
                    )
            if not 0.9 <= ink / guide <= 1.1:
                raise ValueError(
                    "Shield scale differs by over 10%. Record mismatch with a repair or recheck the body registration"
                )
    if note["visibility"] == "mismatch" and not any(
        isinstance(item, dict) and item.get("prop") == "shield"
        for item in report["findings"]
    ):
        raise ValueError(
            "Describe the shield repair in a finding with prop set to shield"
        )


def read_report(base, role, packet):
    snapshot = packet["snapshot"]
    path = base / f"{role}.json"
    if not path.exists():
        raise ValueError(
            f"Missing {role} review. Assign a reviewer to {path}. {ROLES[role]}"
        )
    report = load(path)
    if (
        not isinstance(report, dict)
        or report.get("snapshot") != snapshot
        or report.get("role") != role
    ):
        raise ValueError(
            f"{role} report is for another version or role. Review the current packet again."
        )
    check_fields(report, ("reviewer", "evidence"), role)
    frame = packet["frames"][packet["panel"]]
    if role == "staging" and "location" in frame:
        check_fields(report, ("environment",), role)
    if role == "staging" and packet.get("callbacks"):
        observations = report.get("callbacks")
        links = packet["callbacks"]
        if not isinstance(observations, dict) or observations.keys() != links.keys():
            raise ValueError(f"{packet['panel']} needs a comparison for each callback")
        check_fields(observations, links, "staging callback")
    if role == "director":
        check_fields(report, ("first_read", "rhythm"), role)
        actors = frame["direction"]["acting"]
        observed = report.get("performance")
        if not isinstance(observed, dict) or observed.keys() != actors.keys():
            raise ValueError(
                f"{packet['panel']} director needs performance evidence for every directed actor"
            )
        check_fields(observed, actors, "director performance")
        check_fields(report, ("page_read",), role)
    if not isinstance(report.get("findings"), list):
        raise TypeError(
            f"{role} must list findings or record an empty list after inspection."
        )
    if role == "staging" and "shield" in frame:
        check_shield_review(report, frame["shield"]["state"])
    for n, item in enumerate(report["findings"], 1):
        if not isinstance(item, dict):
            raise TypeError(f"{role}-{n} must record evidence and a repair.")
        check_fields(item, ("evidence", "repair"), f"{role}-{n}")
    return report


def assignments(packet, base):
    cast = bool(packet["profiles"])
    families = {
        "identity": "terra" if cast else "luna",
        "staging": "sol" if cast else "terra",
        "story": "luna",
        "director": "sol" if cast else "terra",
    }
    reviewers = {}
    for role in roles(packet):
        try:
            report = read_report(base, role, packet)
        except (ValueError, TypeError):
            continue
        reviewers[role] = report["reviewer"].strip().casefold()
    names = list(reviewers.values())
    return {
        role: assignment(families[role], task)
        for role, task in roles(packet).items()
        if role not in reviewers or names.count(reviewers[role]) != 1
    }


def judge_assignment(issue, packet):
    try:
        decision(issue, packet)
    except (ValueError, TypeError, KeyError):
        return assignment("sol", JUDGE_TASK)
    return None


def snapshot(issue, key, rows, cache):
    from continuity_review import proof_hash

    if key not in rows:
        raise ValueError(f"Unknown panel {key}")
    keys = list(rows)
    i = keys.index(key)
    context = {}
    if "sets" not in cache:
        cache["sets"] = {}
        if issue.resolve() not in ARCHIVE:
            cards = {}
            for panel, (plan, beat) in scene_beats(issue).items():
                space = plan["space"]
                if space not in cards:
                    cards[space] = locations.location(space)
                cache["sets"][panel] = (plan, cards[space], beat)
    links = {}
    if key in cache["sets"]:
        links = callbacks(rows, cache["sets"][key][2])
    neighbors = keys[max(0, i - 1) : i + 2]
    for other in dict.fromkeys([*neighbors, *links]):
        row = rows[other]
        page = row["page"]
        if page not in cache:
            cache[page] = proof_hash(issue, page)
        view = {"row": row, "proof": cache[page], "page": f"Pages/{int(page):02}.png"}
        if row["shot_file"]:
            shot = local(issue, row["shot_file"])
            view["shot"] = sha(shot)
            view["render"] = sha(shot.with_suffix(".png"))
        if other in cache["sets"]:
            plan, card, beat = cache["sets"][other]
            name = plan["space"]
            spec = load(shot) if row["shot_file"] else {}
            view["direction"] = direction(plan, beat, spec.get("cast", {}))
            if "Regnor" in spec.get("cast", {}):
                carry, mark = shield(spec["cast"]["Regnor"])
                view["shield"] = {"state": carry, "mark": mark}
            state = locations.state(name, card, spec, beat)
            view["location"] = {"name": name, "card": card, "state": state}
        clean = issue / "Panels" / other / "clean.png"
        if clean.exists():
            view["clean"] = sha(clean)
        context[other] = view
    records = identity.profiles(issue, rows[key])
    data = {
        "panel": key,
        "frames": context,
        "profiles": records,
        "source": identity.receipt(key, context[key]["proof"], records, cache),
    }
    if issue.resolve() not in ARCHIVE:
        data["continuity"] = proof_state.ink(issue, rows, key, cache)
    if links:
        data["callbacks"] = links
        data["neighbors"] = neighbors
    return {**data, "snapshot": fingerprint(data)}


def folder(issue, packet):
    return issue / "ReviewRounds" / packet["panel"] / packet["snapshot"]


def preview(base, packet):
    """A local, read-only view of existing art. Reveal the references last."""

    def image(path, label):
        url = "../../../" + quote(path)
        return (
            f"<figure><figcaption>{escape(label)}</figcaption>"
            f'<a href="{url}"><img src="{url}" alt="{escape(label)}"></a></figure>'
        )

    frames = packet["frames"]
    target = packet["panel"]
    pages = {}
    adjacent = packet.get("neighbors", frames)
    clean = []
    comparisons = []
    for key, view in frames.items():
        row = view["row"]
        label = key + (" · current" if key == target else "")
        if "panel" in row:
            label += f" · {row['page']}.{row['panel']}"
        pages.setdefault(view["page"], []).append(label)
        if "clean" in view:
            item = image(f"Panels/{key}/clean.png", label)
            if key not in adjacent:
                comparisons.append(item)
            else:
                clean.append(item)
    questions = "".join(
        f"<p>{escape(key)} · {escape(question)}</p>"
        for key, question in packet.get("callbacks", {}).items()
    )
    if "shield" in frames[target]:
        prop = frames[target]["shield"]
        label = prop["state"]
        if prop["mark"] is not None:
            label += " at " + str(prop["mark"])
        questions += f"<p>Regnor’s shield · {escape(label)}</p>"
        comparisons.append(
            image(
                frames[target]["row"]["shot_file"][:-5] + ".png",
                "Check carry and occlusion",
            )
        )
    proofs = "".join(image(path, " / ".join(labels)) for path, labels in pages.items())
    path = base / "preview.html"
    path.write_text(
        '<!doctype html><html lang="en"><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        "<title>Panel review</title><style>body{margin:1rem;background:#17171a;color:#f5ecdd;"
        "font:16px/1.5 system-ui}div{display:flex;flex-wrap:wrap;gap:1rem}"
        "figure{width:400px;max-width:100%;margin:0}img{width:100%;display:block}"
        "summary{cursor:pointer;margin:1rem 0;color:#ffd28c}</style>"
        f"<h1>{escape(target)} · Silent read</h1><div>"
        + (
            "".join(clean)
            or "No separate clean panels available. Inspect the source art."
        )
        + "</div><details><summary>Show 400px pages and earlier clues</summary>"
        + f"<div>{proofs}</div>{questions}<div>{''.join(comparisons)}</div>"
        + "</details></html>",
        encoding="utf-8",
    )
    return path


def start(issue, packet):
    base = folder(issue, packet)
    path = base / "packet.json"
    if not path.exists():
        create(path, packet)
    if load(path) != packet:
        raise ValueError(
            "Packet changed. Preserve this folder and rebuild the packet from the current panel."
        )
    return base


def collect(issue, packet):
    base = folder(issue, packet)
    if not (base / "packet.json").exists() or load(base / "packet.json") != packet:
        raise ValueError(
            f"{packet['panel']} needs a new review round. Run round start for this shot and both neighbors."
        )
    reports = {role: read_report(base, role, packet) for role in roles(packet)}
    issues = {
        f"{role}-{n}": item
        for role, report in reports.items()
        for n, item in enumerate(report["findings"], 1)
    }
    if "continuity" in packet:
        reader = packet["continuity"]["census"]["reader"].strip().casefold()
        if any(r["reviewer"].strip().casefold() == reader for r in reports.values()):
            raise ValueError("Use an independent reader for the blind cast census")
    if len({r["reviewer"].strip().casefold() for r in reports.values()}) != len(
        reports
    ):
        raise ValueError(
            "Assign a different reviewer to each role and repeat overlapping checks."
        )
    return reports, issues


def ballot(issue, packet):
    reports, issues = collect(issue, packet)
    path = folder(issue, packet) / "judge.json"
    if not path.exists():
        create(
            path,
            {
                "snapshot": packet["snapshot"],
                "reports": fingerprint(reports),
                "judge": "",
                "requested_model": "",
                "effort": "",
                "reason": "",
                "decisions": {label: {"route": "", "reason": ""} for label in issues},
            },
        )
    else:
        current_ballot(path, packet, reports)
    return path


def current_ballot(path, packet, reports):
    judge = load(path)
    if not isinstance(judge, dict):
        raise TypeError("Restore the judge ballot for this snapshot.")
    if judge.get("snapshot") != packet["snapshot"] or judge.get(
        "reports"
    ) != fingerprint(reports):
        raise ValueError(
            "Reports changed. Preserve the previous verdict, then run round judge again."
        )
    return judge


def decision(issue, packet):
    reports, issues = collect(issue, packet)
    path = folder(issue, packet) / "judge.json"
    if not path.exists():
        raise ValueError(
            "Run round judge and adjudicate all findings before proceeding."
        )
    judge = current_ballot(path, packet, reports)
    check_fields(judge, ("judge", "reason"), "Independent judge")
    if judge["judge"].strip().casefold() in {
        r["reviewer"].strip().casefold() for r in reports.values()
    }:
        raise ValueError("Assign the verdict to a judge outside the panel reviewers.")
    choices = judge.get("decisions")
    if not isinstance(choices, dict) or choices.keys() != issues.keys():
        raise ValueError(
            "Judge each finding once. Include a reason even when dismissing a finding."
        )
    by_route = {route: [] for route in ROUTES}
    for label, choice in choices.items():
        if not isinstance(choice, dict):
            raise TypeError(f"Record a route and reason for {label}.")
        check_fields(choice, ("reason", "route"), label)
        route = choice["route"]
        if route == "dismiss":
            continue
        if route not in ROUTES:
            raise ValueError(
                f"{label} choose inspect, reblock, generate, letter or dismiss."
            )
        item = issues[label]
        by_route[route].append(
            {
                "finding": label,
                "evidence": item["evidence"],
                "repair": item["repair"],
                "decision": choice["reason"],
            }
        )
    if "continuity" in packet:
        record = packet["continuity"]
        if (
            judge["judge"].strip().casefold()
            == record["census"]["reader"].strip().casefold()
        ):
            raise ValueError("The blind cast reader cannot judge the same panel")
        for route, repair in proof_state.compare(
            record, reports["staging"].get("characters")
        ):
            by_route[route].append({"repair": repair})
    observations = reports["identity"].get("identity")
    corrections = []
    for stage, message in identity.findings(
        packet["panel"], packet["profiles"], observations
    ):
        if stage == "inspect":
            by_route["inspect"].append({"repair": message})
        else:
            corrections.append(message)
    if corrections:
        routes = [
            choice["route"]
            for label, choice in choices.items()
            if label.startswith("identity-")
        ]
        if len(routes) < len(corrections) or any(
            route != "generate" for route in routes
        ):
            by_route["inspect"].append(
                {
                    "repair": "Reconcile the identity report with the verdict. "
                    "Inspect each disputed trait and obtain a fresh verdict before painting."
                }
            )
    if not any(by_route.values()):
        for role, record in {**reports, "judge": judge}.items():
            try:
                check_fields(record, ("requested_model", "effort"), role)
            except ValueError as error:
                by_route["inspect"].append(
                    {
                        "repair": f"{error}. Record the requested model and effort from the launch, then refresh the verdict."
                    }
                )
    route = next((r for r in ROUTES if by_route[r]), "pass")
    return {
        "panel": packet["panel"],
        "snapshot": packet["snapshot"],
        "receipt": fingerprint([reports, judge]),
        "reason": judge["reason"],
        "next": route,
        "actions": by_route.get(route, []),
        "identity": observations,
        "guidance": corrections if route in {"inspect", "generate"} else [],
    }


def approved(issue, packet):
    result = decision(issue, packet)
    if result["next"] != "pass":
        raise ValueError(
            f"{result['panel']} return to {result['next']}. "
            + " ".join(
                [item["repair"] for item in result["actions"]] + result["guidance"]
            )
        )
    return result


def accept(issue, packet):
    import json

    result = approved(issue, packet)
    path = issue / "Review.draft.json"
    draft = load(path)
    entry = draft[packet["panel"]]
    if entry.get("identity_source") != packet["source"]:
        raise ValueError(
            "Stale draft. Prepare a new continuity review and inspect the current panel."
        )
    if entry.get("round_receipt") != result["receipt"]:
        entry.update(
            status="pending",
            identity=result["identity"],
            round_receipt=result["receipt"],
        )
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(draft, ensure_ascii=False, indent=2) + "\n")
    temp.replace(path)
    return f"Recorded {packet['panel']} in {path}. Finish the remaining visual and continuity checks."


def run(issue, key, action):
    packet = snapshot(issue, key, index(issue), {})
    if action == "start":
        base = start(issue, packet)
        plan = assignments(packet, base)
        result = {
            "folder": str(base),
            "preview": str(preview(base, packet)),
            "assignments": plan,
            **packet,
        }
        if not plan:
            result["next"] = (
                "check" if judge_assignment(issue, packet) is None else "judge"
            )
        return result
    if action == "judge":
        path = ballot(issue, packet)
        return {
            "ballot": str(path),
            "routes": [*ROUTES, "dismiss"],
            "judge_assignment": judge_assignment(issue, packet),
        }
    if action == "check":
        return decision(issue, packet)
    return accept(issue, packet)


def verify_rounds(issue, rows, only=None):
    from continuity_review import archived_proofs

    baseline = archived_proofs(issue)
    notes = load(issue / "Review.json")
    cache = {"full_issue": not only}
    for key, row in rows.items():
        if only and key != only:
            continue
        entry = notes[key]
        if baseline.get(row["page"]) == entry["proof"]:
            continue
        packet = snapshot(issue, key, rows, cache)
        result = approved(issue, packet)
        if (
            entry.get("round_receipt") != result["receipt"]
            or entry.get("identity") != result["identity"]
        ):
            raise ValueError(
                f"{key} review changed. Recheck the verdict and run round accept on a fresh draft."
            )
