"""Continuity rules shared by the scene renderer and proof pass."""

import math

SHIELD_MODEL = "full-70x52"
SHIELD_SOURCES = ("shield_model.py", "Regnor/shield.py")
DETAILS = {"Aethelgard": "cloak silhouette", "Regnor": "shield"}
STATES = ("carried", "raised", "stowed", "set-aside")


def shield(pose):
    if "shield_model" in pose and pose["shield_model"] != SHIELD_MODEL:
        raise ValueError("Unknown Regnor shield model")
    state = pose.get("shield", "carried")
    mark = pose.get("shield_mark")
    if state not in STATES:
        raise ValueError("Unknown shield state")
    if state == "set-aside":
        if not (
            isinstance(mark, list)
            and len(mark) == 4
            and all(type(v) in (int, float) and math.isfinite(v) for v in mark)
        ):
            raise ValueError("Set-aside shield needs [x, y, z, yaw_degrees]")
    elif "shield_mark" in pose:
        raise ValueError("Only set-aside shields have a scene mark")
    return state, mark


def check_cast(shot, last=None):
    cast = shot["cast"]
    for name, pose in cast.items():
        if name != "Regnor" and {"shield", "shield_mark", "shield_model"} & pose.keys():
            raise ValueError("Check Regnor’s shield owner")
        if name == "Aethelgard" and (
            pose.get("quivers", 1) != 1 or "Quiver" in pose.get("bones", {})
        ):
            raise ValueError("Keep one fixed Aethelgard silhouette")
    for prop in shot.get("props", []):
        if prop["name"].casefold() in {"quiver", "bow", "shield"}:
            raise ValueError("Duplicate costume prop")
    if "Regnor" not in cast:
        return last
    pose = cast["Regnor"]
    current = shield(pose)
    if (
        last is not None
        and last != current
        and not (
            isinstance(pose.get("shield_change"), str) and pose["shield_change"].strip()
        )
    ):
        raise ValueError("Describe the visible shield change or relocation")
    return current


def check_keepsakes(shot):
    """Only apply current assignments on production shots. Historic proofs retain their original evidence."""
    cast = shot["cast"]
    bearer = shot.get("sunrise_bearer", "Regnor")
    if "sunrise_bearer" in shot and (
        bearer not in ("Regnor", "Wulfric") or bearer not in cast
    ):
        raise ValueError("Specify the visible Sunrise bearer from the approved script")
    if bearer == "Wulfric" and any(
        actor.get("keepsake") in ("Sunrise", "Wolf's Tooth") for actor in cast.values()
    ):
        raise ValueError(
            "Keep the approved Sunrise exception separate from starting keepsakes"
        )
    owners = {
        "Sunrise": "Regnor",
        "Wolf's Tooth": "Wulfric",
        "Amber Shard": "Garrik",
        "Stone crest": "Krustus",
        "Banner": "Aethelgard",
        "Scarf": "Ru",
    }
    for name, pose in cast.items():
        if "keepsake" in pose and owners.get(pose["keepsake"]) != name:
            raise ValueError(f"Check {name} against the keepsake register")
    for prop in shot.get("props", []):
        label = prop["name"]
        owner = prop.get("owner")
        if label in ("Sunrise", "Beam") and (bearer not in cast or owner != bearer):
            raise ValueError(
                f"Review the Sunrise Medallion with {bearer} before staging light"
            )
        if label == "Beam" and not any(p["name"] == "Sunrise" for p in shot["props"]):
            raise ValueError("The light needs a visible Sunrise Medallion")
        if label == "Wolf's Tooth":
            raise ValueError("Use Wulfric’s fitted keepsake only")
