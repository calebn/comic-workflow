"""Validate explicit appearance observations against the visible cast."""

FACE_TASK = (
    " Compare each actor's facial proportions, age, jaw, nose, eyes and complexion "
    "directly with the approved portrait. Record face_likeness keyed by every actor "
    "in face_cast or art_cast, with reference, status and specific evidence. Describe "
    "occlusion or a faceless design where applicable. For pending, uncertain or revise "
    "include repair, preserve and retest."
)


def notes(report, cast, field):
    observations = report.get(field)
    if not isinstance(observations, dict) or observations.keys() != set(cast):
        raise ValueError(f"{field} requires one review per visible cast member")
    for actor, note in observations.items():
        yield f"{field} {actor}", note, ("reference",)


def check(observations, check_fields):
    for label, note, fields in observations:
        if not isinstance(note, dict) or note.get("status") not in (
            "pass", "uncertain", "pending", "revise"
        ):
            raise ValueError(f"{label} needs a review status")
        check_fields(note, ("evidence", *fields), label)
        if note["status"] != "pass":
            check_fields(note, ("repair", "preserve", "retest"), label)


def repairs(observations):
    for label, note, _ in observations:
        if note["status"] != "pass":
            route = "generate" if note["status"] == "revise" else "inspect"
            yield route, {
                "department": label,
                "evidence": note["evidence"],
                "repair": note["repair"],
                "preserve": note["preserve"],
                "retest": note["retest"],
            }


def standalone_template():
    return {"art_cast": None, "cast_evidence": "", "reviewer": "", "face_likeness": {}}


def standalone_cast(report, check_fields):
    cast = report.get("art_cast")
    if not isinstance(cast, list) or any(
        not isinstance(name, str) or not name.strip() for name in cast
    ) or len(set(cast)) != len(cast):
        raise ValueError("List each visible character once in art_cast. Use [] for an empty scene.")
    check_fields(report, ("reviewer", "cast_evidence"), "Standalone art")
    return cast
