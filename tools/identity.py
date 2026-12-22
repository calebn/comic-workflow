"""Resolve panel-specific references and check the artist's observations."""

from positions import declared_cast
from scene_review import ROOT, fingerprint, load, local, sha
from series import STYLE


def registry():
    return load(ROOT / "Art/Characters/Identity.json")


def select(names, label):
    catalog = registry()
    unknown = set(names) - catalog.keys()
    if unknown:
        raise ValueError(
            f"{label} unknown identity cast {', '.join(sorted(unknown))}. "
            "Correct the name or add the character's references and traits to Identity.json."
        )
    return {name: catalog[name] for name in sorted(names)}


def profiles(issue, row):
    cast = load(local(issue, row["shot_file"]))["cast"] if row.get("shot_file") else {}
    names = declared_cast(row, cast)
    return select(names, row["panel_id"]) if names else {}


def draft(records):
    return {
        name: {trait: {"observed": "", "evidence": ""} for trait in record["traits"]}
        for name, record in records.items()
    }


def portrait_first(record):
    references = record["references"]
    if not references:
        raise ValueError("Identity record has no references")
    prefix = STYLE.get("portrait_prefix", "")
    portrait = next((ref for ref in references if ref.startswith(prefix)), references[0])
    return [portrait, *(ref for ref in references if ref != portrait)]


def source(records, hashes=None):
    if hashes is None:
        hashes = {}
    references = {}
    for actor, record in records.items():
        if not record["references"] or not record["traits"]:
            raise ValueError(
                f"Restore the references and traits for {actor} in Identity.json."
            )
        for name in record["references"]:
            path = local(ROOT, name)
            if path not in hashes:
                hashes[path] = sha(path)
            references[name] = hashes[path]
    return fingerprint({"profiles": records, "references": references})


def receipt(key, proof, records, hashes=None):
    return fingerprint([key, proof, source(records, hashes)])


def findings(key, records, observations):
    """List every repair in the frame so one redraw can address them together."""
    if not isinstance(observations, dict):
        yield (
            "inspect",
            f"{key} missing identity review. Prepare a fresh draft and inspect the visible cast.",
        )
        observations = {}
    for name in observations.keys() - records.keys():
        yield (
            "inspect",
            f"{key} {name} is absent from the cast. Check blocking and identity_cast, then regenerate the draft.",
        )
    for name, record in records.items():
        notes = observations.get(name)
        if not isinstance(notes, dict):
            yield (
                "inspect",
                f"{key} {name} missing observations. Inspect the portrait and record the visible traits.",
            )
            notes = {}
        for trait in notes.keys() - record["traits"].keys():
            yield (
                "inspect",
                f"{key} {name} unexpected trait {trait}. Check Identity.json and regenerate the draft.",
            )
        for trait, rule in record["traits"].items():
            label = f"{key} {name} {trait}"
            note = notes.get(trait)
            if not isinstance(note, dict):
                note = {}
            observed = note.get("observed")
            evidence = note.get("evidence")
            if (
                not isinstance(observed, str)
                or not observed.strip()
                or observed in {"pending", "uncertain"}
            ):
                yield (
                    "inspect",
                    (
                        f"{label} needs inspection. {rule['guide']} "
                        f"Record {rule['value']!r} only if it matches, or hidden with the cause."
                    ),
                )
            elif not isinstance(evidence, str) or evidence.strip().lower() in {
                "",
                "todo",
                "pending",
                "pass",
                "ok",
                "?",
                "hidden",
                "none",
                "n/a",
                observed.lower(),
            }:
                action = (
                    "Explain what hides it in this view"
                    if observed == "hidden"
                    else "Identify the visible detail and its location"
                )
                yield (
                    "inspect",
                    f"{label} needs evidence. {action}. Check against the reference. {rule['guide']}",
                )
            elif observed not in (rule["value"], "hidden"):
                yield (
                    "generate",
                    (
                        f"{label} observed {observed!r}, expected {rule['value']!r}. "
                        f"{rule['guide']} Rebuild the proof and inspect the corrected crop again."
                    ),
                )


def verify(key, records, observations):
    errors = [message for _, message in findings(key, records, observations)]
    if errors:
        raise ValueError("\n".join(errors))


def check(key, proof, records, entry, hashes=None):
    if entry.get("identity_source") != receipt(key, proof, records, hashes):
        raise ValueError(
            f"{key} missing receipt or identity references changed. "
            "Prepare a fresh review with tools/continuity_review.py and inspect the current proof."
        )
    verify(key, records, entry.get("identity"))
