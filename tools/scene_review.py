"""Stage a whole run of panels before commissioning individual illustrations."""

import csv
import hashlib
import json
import math
import re
import subprocess
from itertools import combinations

import locations
import script_review
from costume import SHIELD_SOURCES, check_cast, check_keepsakes
from positions import changes, declared_cast, require_models
from script_review import require_script

ROOT = script_review.ROOT
FIRST = script_review.FIRST
ARCHIVE = script_review.ARCHIVE
MODELS = ROOT / "Art/Models"
SUPERVISION = ("script_supervisor", "handoff", "environment")
DIRECTION = ("beat", "focus", "framing", "cut")
ACTING = ("eyeline", "expression", "pose")
BOARD = ("evidence", "axis", "action", "readability", "silent")
ART = ("evidence", "model", "anatomy", "staging", "lettering")


def load(path):
    return json.loads(path.read_text(encoding="utf-8"))


def create(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="utf-8") as file:
        json.dump(data, file, ensure_ascii=False, indent=2)
        file.write("\n")


def sha(path):
    if not path.is_file() or not path.stat().st_size:
        raise ValueError(f"Missing or empty file {path}")
    return hashlib.sha256(path.read_bytes()).hexdigest()


def fingerprint(data):
    return hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()


def index(issue):
    with (issue / "panels.tsv").open(encoding="utf-8", newline="") as f:
        rows = list(csv.DictReader(f, delimiter="\t"))
    lookup = {r["panel_id"]: r for r in rows}
    if not lookup or len(lookup) != len(rows):
        raise ValueError("Empty index or duplicate panel IDs")
    return lookup


def scene_folder(issue, name):
    if not re.fullmatch("[a-z0-9][a-z0-9-]*", name):
        raise ValueError("Use a short lowercase scene name with optional hyphens")
    return issue / "Scenes" / name


def sequence(rows, keys):
    ids = list(rows)
    if not keys or keys[0] not in rows:
        raise ValueError("Start with a panel ID from the index")
    start = ids.index(keys[0])
    if ids[start : start + len(keys)] != keys:
        raise ValueError("List each consecutive panel once in reading order")


def planned_cast(issue, row):
    path = local(issue, row["shot_file"]) if row["shot_file"] else None
    cast = load(path)["cast"] if path and path.is_file() else {}
    return declared_cast(row, cast)


def plan(issue, name, keys):
    require_script(issue)
    rows = index(issue)
    sequence(rows, keys)
    panels = []
    for key in keys:
        item = {"id": key, "change": rows[key]["continuity"], "callbacks": {}}
        names = planned_cast(issue, rows[key])
        item["direction"] = {
            **dict.fromkeys(DIRECTION, ""),
            "acting": {actor: dict.fromkeys(ACTING, "") for actor in sorted(names)},
        }
        if not rows[key]["shot_file"]:
            item.update(insert="", insert_kind="", reason="", environment={})
        panels.append(item)
    path = scene_folder(issue, name) / "plan.json"
    create(
        path,
        {
            "intent": "",
            "source": "",
            "landmarks": "",
            "space": "",
            "entry": "",
            "exit": "",
            "references": [],
            "panels": panels,
        },
    )
    return path


def check_fields(data, fields, label):
    for key in fields:
        value = data.get(key)
        if not isinstance(value, str) or value.strip().lower() in {
            "",
            "todo",
            "pending",
            "pass",
            "ok",
            "?",
        }:
            raise ValueError(f"{label} needs an observation for {key}")


def direction(scene, beat, actors):
    label = f"{beat['id']} Director"
    check_fields(scene, ("intent",), label)
    notes = beat.get("direction")
    if not isinstance(notes, dict):
        raise TypeError(f"{label} add direction to the scene plan before blocking")
    check_fields(notes, DIRECTION, label)
    cast = notes.get("acting")
    if not isinstance(cast, dict):
        raise TypeError(
            f"{label} provide acting notes, or an empty object for an insert"
        )
    mismatch = set(actors) ^ cast.keys()
    if mismatch:
        raise ValueError(
            f"{label} reconcile acting notes with the visible cast for {', '.join(sorted(mismatch))}"
        )
    for actor, cues in cast.items():
        if not isinstance(cues, dict):
            raise TypeError(f"{label} give {actor} an eyeline, expression and pose")
        check_fields(cues, ACTING, f"{label} {actor}")
    return {"intent": scene["intent"], **notes}


def callbacks(rows, beat):
    """Map earlier panels to the specific visual question each one resolves."""
    key = beat["id"]
    links = beat.get("callbacks", {})
    if not isinstance(links, dict):
        raise TypeError(f"{key} callbacks must map earlier panel IDs to questions")
    if links:
        ids = list(rows)
        if not links.keys() <= set(ids[: ids.index(key)]):
            raise ValueError(
                f"{key} callbacks must reference earlier panels in the index"
            )
        check_fields(links, links, f"{key} callback")
    return links


def callback_renders(issue, rows, links):
    plans = None
    renders = {}
    for source in links:
        shot = rows[source]["shot_file"]
        if shot:
            image = local(issue, shot).with_suffix(".png")
        else:
            if plans is None:
                plans = scene_beats(issue)
            if source not in plans or not plans[source][1].get("insert"):
                raise ValueError(f"Stage the earlier insert {source} for comparison")
            image = local(issue, plans[source][1]["insert"])
        renders[source] = sha(image)
    return renders


def direct(issue, name, only=None):
    require_script(issue)
    scene = load(scene_folder(issue, name) / "plan.json")
    rows = index(issue)
    sequence(rows, [beat["id"] for beat in scene["panels"]])
    check_fields(scene, ("intent",), f"{name} Director")
    lines = ["Director · " + scene["intent"]]
    if scene.get("space"):
        lines.append(f"Set · {scene['space']} · {scene.get('landmarks', '')}")
    if scene.get("entry"):
        lines.append("Entry · " + scene["entry"])
    for beat in scene["panels"]:
        key = beat["id"]
        if only and key != only:
            continue
        row = rows[key]
        notes = direction(scene, beat, planned_cast(issue, row))
        lines.append(f"{key} · {row['scene_or_line']}")
        lines.append("  Blocking · " + beat["change"])
        for source, question in callbacks(rows, beat).items():
            lines.append(f"  Compare {source} · {question}")
            lines.append(f"    Earlier beat · {rows[source]['scene_or_line']}")
        lines.extend(f"  {field.title()} · {notes[field]}" for field in DIRECTION)
        for actor, cues in notes["acting"].items():
            lines.append(f"  {actor} · " + " ".join(cues[field] for field in ACTING))
    if scene.get("exit"):
        lines.append("Exit · " + scene["exit"])
    return "\n".join(lines)


def check_pass(notes, digest, fields, label):
    if notes.get("digest") != digest:
        raise ValueError(f"{label} changed. Prepare a fresh review")
    if notes.get("status") != "pass":
        raise ValueError(f"{label} needs review ({notes.get('status')})")
    check_fields(notes, fields, label)


def local(issue, name):
    path = (issue / name).resolve()
    if not (path.is_relative_to(ROOT) or path.is_relative_to(issue.resolve())):
        raise ValueError(f"Keep references inside the comic or issue folder: {name}")
    return path


def rough_pixels(pixels):
    width, height = pixels
    scale = min(1, 640 / max(width, height))
    return max(1, round(width * scale)), max(1, round(height * scale))


def verify_shot(key, shot):
    inputs = {"Party.blend": shot["master_sha256"]}
    cast = shot["cast"]
    if cast.get("Regnor", {}).get("shield_model"):
        inputs.update({name: sha(MODELS / name) for name in SHIELD_SOURCES})
    check_cast(shot)
    check_keepsakes(shot)
    if not (cast or shot.get("set")) or not shot["camera"]:
        raise ValueError(f"{key} has no cast or camera")
    if "Krustus" in cast:
        hat = cast["Krustus"].get("hat", {})
        if hat.get("socket") not in {"Head", "Hand.L", "Hand.R", "off"}:
            raise ValueError(f"{key} specify Krustus’s hat socket")
        inputs["Hat of Vermin/Hat of Vermin.blend"] = hat.get("sha256")
    if "VI" in cast:
        inputs["VI.blend"] = cast["VI"].get("sha256")
    for filename, digest in inputs.items():
        if sha(MODELS / filename) != digest:
            raise ValueError(f"{key} model changed: {filename}")
    if shot.get("set") or shot.get("props"):
        if shot.get("continuity_version") != 1:
            raise ValueError(f"{key} staging disabled for set or props")
        inputs["continuity.py"] = sha(MODELS / "continuity.py")
    if shot.get("set"):
        library = (
            locations.location(shot["set"])["library"]
            if "environment" in shot
            else "Locations.blend"
        )
        inputs[library] = sha(MODELS / library)
    scarves = [
        p["name"] for p in shot.get("props", []) if p["name"].startswith("Scarf ")
    ]
    worn = cast.get("Ru", {}).get("scarf")
    if (
        len(scarves) > 1
        or ("Ru" in cast and scarves and worn is None)
        or (worn == "off" and "Scarf worn" in scarves)
        or (worn == "worn" and scarves != ["Scarf worn"])
    ):
        raise ValueError(f"{key} conflicting scarf states")
    return inputs


def screen_x(shot, name):
    x, y, z = shot["cast"][name]["position"]
    a, b, c = shot["camera"]["position"]
    u, v, w = shot["camera"]["target"]
    dx, dy, dz = u - a, v - b, w - c
    depth = (x - a) * dx + (y - b) * dy + (z - c) * dz
    if depth <= 0:
        raise ValueError(f"Check camera depth for {name}")
    # Blender uses local Y for camera up. Overhead shots use the world X axis.
    if math.hypot(dx, dy) < 1e-8:
        return (x - a) / depth
    return ((x - a) * dy - (y - b) * dx) / depth


def match_camera(earlier, shot, beat):
    """Reuse a viewpoint across cutaways while people and hinges move."""
    if "camera_match" not in beat:
        return
    anchor = beat["camera_match"]
    if not isinstance(anchor, str) or anchor not in earlier:
        raise ValueError(f"{beat['id']} name an earlier rendered shot in this scene")
    if anchor not in beat.get("callbacks", {}):
        raise ValueError(f"{beat['id']} add a visual callback to {anchor} for the ink")
    original = earlier[anchor]
    if original.get("set") != shot.get("set") or original["camera"] != shot["camera"]:
        raise ValueError(
            f"{beat['id']} restore the set and camera from {anchor} and rerender"
        )


def transition(previous, current, beat):
    key = beat["id"]
    shared = previous["cast"].keys() & current["cast"].keys()
    if beat.get("locked") and (
        previous["camera"] != current["camera"]
        or previous.get("set") != current.get("set")
        or any(
            previous["cast"][n]["position"] != current["cast"][n]["position"]
            for n in shared
        )
    ):
        raise ValueError(f"{key} locked camera, set or actor marks moved")
    if not beat.get("reversal", "").strip():
        for a, b in combinations(sorted(shared), 2):
            if (screen_x(previous, a) - screen_x(previous, b)) * (
                screen_x(current, a) - screen_x(current, b)
            ) < 0:
                raise ValueError(
                    f"{key} {a} and {b} traded sides. Stage the crossing or explain the reverse angle"
                )
    if not beat.get("transfer", "").strip():
        for name in shared:
            before = previous["cast"][name].get("hat", {}).get("socket")
            after = current["cast"][name].get("hat", {}).get("socket")
            if before != after:
                raise ValueError(f"{key} explain the hat transfer")


def pose_key(shot):
    return {
        k: v
        for k, v in shot.items()
        if k not in {"source", "composition", "continuity"}
    }


def scene_beats(issue):
    plans = {}
    for path in sorted((issue / "Scenes").glob("*/plan.json")):
        scene = load(path)
        for beat in scene["panels"]:
            if beat["id"] in plans:
                raise ValueError(f"{beat['id']} belongs to two active scenes")
            plans[beat["id"]] = (scene, beat)
    return plans


def check_shot_direction(issue, path, shot):
    panels = [
        key
        for key, row in index(issue).items()
        if row["shot_file"] and local(issue, row["shot_file"]) == path.resolve()
    ]
    plans = scene_beats(issue)
    if not panels or not set(panels) <= plans.keys():
        raise ValueError(
            "Index this shot and complete the Director’s scene plan before rendering"
        )
    for key in panels:
        scene, beat = plans[key]
        direction(scene, beat, shot["cast"])


def movement_history(issue, rows, stop=None):
    plans = scene_beats(issue)
    cards = {}
    for key, row in rows.items():
        if key in plans:
            scene, beat = plans[key]
            shot = load(local(issue, row["shot_file"])) if row["shot_file"] else {}
            require_models(row, shot)
            direction(scene, beat, shot.get("cast", {}))
            space = scene.get("space")
            if space not in cards:
                cards[space] = locations.location(space)
            state = locations.state(space, cards[space], shot, beat)
            yield space, shot or state, beat
        if key == stop:
            break


def movement_log(issue, rows, stop=None):
    if issue.resolve() in ARCHIVE:
        return {}
    return dict(changes(movement_history(issue, rows, stop)))


def gather(issue, folder, rows, moves=None):
    scene = load(folder / "plan.json")
    check_fields(scene, ("source", "landmarks", "entry", "exit"), folder.name)
    if not scene["references"]:
        raise ValueError("Attach the approved studies, location or prop references")
    refs = {name: sha(local(issue, name)) for name in scene["references"]}
    if issue.resolve() not in ARCHIVE:
        card = locations.location(scene.get("space"))
        refs["location"] = locations.digest(card)
        refs["script"] = require_script(issue)
    keys = [b["id"] for b in scene["panels"]]
    sequence(rows, keys)
    if moves is None:
        moves = movement_log(issue, rows, keys[-1])
    frames = []
    earlier = {}
    previous = None
    for beat in scene["panels"]:
        key = beat["id"]
        row = rows[key]
        check_fields(beat, ("change",), key)
        check_fields(
            row,
            (
                "source_speaker",
                "source_session",
                "elapsed",
                "scene_or_line",
                "continuity",
            ),
            key,
        )
        inputs = {
            k: v for k, v in row.items() if k not in {"art_state", "identity_cast"}
        }
        if row["shot_file"]:
            path = local(issue, row["shot_file"])
            shot = load(path)
            inputs["models"] = verify_shot(key, shot)
            inputs["shot"] = shot
            image = path.with_suffix(".png")
            receipt = path.with_suffix(".render.json")
            expected = {"shot": sha(path), "render": sha(image)}
            if shot["cast"].get("Regnor", {}).get("shield_model"):
                expected["shield_model"] = {
                    name: inputs["models"][name] for name in SHIELD_SOURCES
                }
            if issue.resolve() not in ARCHIVE:
                expected["location"] = refs["location"]
            if set(shot["cast"]) & {"Ru", "Garrik", "Wulfric"} and (
                issue.resolve() not in ARCHIVE
                or receipt.exists()
                and "fittings" in load(receipt)
            ):
                expected["fittings"] = sha(MODELS / "Rigid/Fittings.blend")
            if (issue.resolve() not in ARCHIVE or receipt.exists()) and load(
                receipt
            ) != expected:
                raise ValueError(f"{key} stale rendering. Render a new shot version")
            match_camera(earlier, shot, beat)
            earlier[key] = shot
            if previous:
                transition(previous, shot, beat)
            previous = shot
        else:
            check_fields(beat, ("insert", "reason"), key)
            image = local(issue, beat["insert"])
        if image.suffix.lower() not in {".png", ".jpg", ".jpeg"}:
            raise ValueError(f"{key} needs a visible staging image")
        inputs["render"] = sha(image)
        links = callbacks(rows, beat)
        if links:
            inputs["callbacks"] = callback_renders(issue, rows, links)
        if moves.get(key):
            inputs["moves"] = moves[key]
        if (
            frames
            and (
                frames[-1][2]["render"] == inputs["render"]
                or (
                    "shot" in inputs
                    and "shot" in frames[-1][2]
                    and pose_key(inputs["shot"]) == pose_key(frames[-1][2]["shot"])
                )
            )
            and not beat.get("hold", "").strip()
        ):
            raise ValueError(
                f"{key} repeated image or pose. Pose the action or explain the hold"
            )
        frames.append((key, image, inputs))
    return frames, fingerprint([scene, refs, [f[2] for f in frames]])


def stage(issue, name, python):
    require_script(issue)
    folder = scene_folder(issue, name)
    scene = load(folder / "plan.json")
    rows = index(issue)
    sequence(rows, [b["id"] for b in scene["panels"]])
    for beat in scene["panels"]:
        callbacks(rows, beat)
    movement_log(issue, rows, scene["panels"][-1]["id"])
    for beat in scene["panels"]:
        key = beat["id"]
        if not rows[key]["shot_file"]:
            continue
        path = local(issue, rows[key]["shot_file"])
        if path.suffix != ".json" or not path.is_relative_to(issue.resolve()):
            raise ValueError(f"{key} use a local JSON shot")
        if path.with_suffix(".png").exists():
            continue
        verify_shot(key, load(path))
        subprocess.run([python, str(MODELS / "block_panel.py"), str(path)], check=True)
    from geometry import prepare, render

    prepare(issue)
    if (issue / "Geometry/plan.json").exists():
        for beat in scene["panels"]:
            render(issue, python, beat["id"])
    return board(issue, name)


def movement_notes(frames):
    return {
        label: {**move, "reason": ""}
        for _, _, inputs in frames
        for label, move in inputs.get("moves", {}).items()
    }


def board(issue, name):
    require_script(issue)
    folder = scene_folder(issue, name)
    frames, digest = gather(issue, folder, index(issue))
    path = folder / "board.jpg"
    review = folder / "review.json"
    if review.exists() or path.exists():
        raise ValueError(f"Preserve {folder} board and review before reblocking")
    args = [
        "magick",
        "montage",
        "-font",
        str(ROOT / "Art/Lettering/Kalam-Bold.ttf"),
        "-pointsize",
        "18",
        "-fill",
        "#fffae9",
        "-background",
        "#211c1b",
    ]
    for key, image, row in frames:
        if not re.fullmatch(r"S[0-9.]+-[0-9]{3,}", key) or not re.fullmatch(
            r"(?:\d+:)?[0-5]?\d:[0-5]\d", row["elapsed"]
        ):
            raise ValueError(f"Check ID and elapsed time for {key}")
        args.extend(
            [
                "-label",
                f"{key}   {int(row['page'])}.{int(row['panel'])}   {row['elapsed']}",
                str(image),
            ]
        )
    subprocess.run(
        [
            *args,
            "-tile",
            "2x" if len(frames) > 1 else "1x",
            "-geometry",
            "520x340+8+8",
            str(path),
        ],
        check=True,
    )
    create(
        review,
        {
            "digest": fingerprint([digest, sha(path)]),
            "status": "pending",
            "director": "",
            "takes": {key: "" for key, _, _ in frames},
            "moves": movement_notes(frames),
            **dict.fromkeys((*SUPERVISION, *BOARD), ""),
        },
    )
    return path


def ready(issue, rows, only=None):
    require_script(issue)
    covered = {}
    moves = None if only else movement_log(issue, rows)
    for folder in sorted((issue / "Scenes").glob("*/plan.json")):
        folder = folder.parent
        keys = [p["id"] for p in load(folder / "plan.json")["panels"]]
        if only and only not in keys:
            continue
        frames, digest = gather(issue, folder, rows, moves)
        result = load(folder / "review.json")
        check_pass(
            result, fingerprint([digest, sha(folder / "board.jpg")]), BOARD, folder.name
        )
        if issue.resolve() not in ARCHIVE:
            check_fields(result, SUPERVISION, f"{folder.name} Script Supervisor")
            check_fields(result, ("director",), f"{folder.name} Director")
            takes = result.get("takes")
            if not isinstance(takes, dict) or takes.keys() != set(keys):
                raise ValueError(
                    f"{folder.name} Director needs a take for each panel on the board"
                )
            check_fields(takes, keys, f"{folder.name} Director take")
        expected = movement_notes(frames)
        recorded = result.get("moves", {})
        if not isinstance(recorded, dict) or recorded.keys() != expected.keys():
            raise ValueError(
                f"{folder.name} restore movement records from the staged board"
            )
        for label, move in expected.items():
            note = recorded[label]
            if not isinstance(note, dict):
                raise TypeError(f"{label} restore the movement record")
            check_fields(note, ("reason",), label)
            if {**note, "reason": ""} != move:
                raise ValueError(
                    f"{label} restore the staged marks and recheck the move"
                )
        for key, _, _ in frames:
            if key in covered:
                raise ValueError(f"{key} belongs to two active scenes")
            covered[key] = folder.name
    missing = ({only} if only else set(rows)) - covered.keys()
    if missing:
        raise ValueError("No reviewed scene for " + ", ".join(sorted(missing)))
    return covered
