"""Compare the last visible marks of actors and story objects in reading order."""

from costume import shield

VARIANTS = {
    **dict.fromkeys(
        ("Scarf worn", "Scarf held", "Scarf flat", "Scarf flying"), "Scarf"
    ),
    **dict.fromkeys(("Banner hanging", "Banner flying"), "Banner"),
    **dict.fromkeys(("Hood up", "Hood down"), "Hood"),
}


def declared_cast(row, cast):
    extra = (row.get("identity_cast") or "").strip()
    if extra == "none":
        return set(cast)
    names = set(cast) | {n.strip() for n in extra.split(",") if n.strip()}
    if not names:
        raise ValueError(
            f"{row['panel_id']} declare identity_cast in panels.tsv. List visible actors or enter none for an empty insert."
        )
    return names


def require_models(row, shot):
    key = row["panel_id"]
    cast = shot.get("cast", {})
    missing = declared_cast(row, cast) - cast.keys()
    if missing:
        raise ValueError(
            f"{key} add {', '.join(sorted(missing))} to a 3D shot and render it before drawing"
        )


def marks(space, shot, beat):
    result = {}
    for name, pose in shot.get("cast", {}).items():
        result["actor " + name] = {
            "space": space,
            "position": pose["position"],
            "yaw": pose.get("yaw", 0),
        }
        if "hat" in pose:
            result["hat " + name] = pose["hat"]["socket"]
        if name == "Regnor":
            state, mark = shield(pose)
            result["shield"] = [state, space, mark] if mark else state
    for field, value in shot.get("environment", {}).items():
        result[f"set {space} {field}"] = value
    if "door_angle" in shot:
        result["door " + space] = shot["door_angle"]
    for prop in shot.get("props", []):
        name = prop["name"]
        track = prop.get("track", VARIANTS.get(name, name))
        if not isinstance(track, str) or not track.strip():
            raise ValueError(f"{beat['id']} give {name} a stable track name")
        label = "prop " + track.strip()
        if label in result:
            raise ValueError(
                f"{beat['id']} duplicate {label}. Remove the duplicate or give distinct objects stable track names."
            )
        state = {"model": name, "position": prop["position"], "yaw": prop.get("yaw", 0)}
        if "bone" in prop:
            state.update(holder=prop["owner"], bone=prop["bone"])
        else:
            state["space"] = space
        result[label] = state
    for name, state in beat.get("items", {}).items():
        if not name.strip() or not isinstance(state, str) or not state.strip():
            raise ValueError(
                f"{beat['id']} give the drawn item a name and visible state"
            )
        result["item " + name] = state
    return result


def changes(sequence):
    last = {}
    for space, shot, beat in sequence:
        key = beat["id"]
        moves = {}
        for label, state in marks(space, shot, beat).items():
            if label in last:
                previous, before = last[label]
                if before != state:
                    moves[f"{key} {label} from {previous}"] = {
                        "before": before,
                        "after": state,
                    }
            last[label] = key, state
        yield key, moves
