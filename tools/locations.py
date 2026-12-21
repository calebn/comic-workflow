"""The same set card drives Blender, scene review and the final ink comparison."""

import hashlib
import json
import math
import re
from pathlib import Path

ART = Path(__file__).resolve().parents[1] / "Art"


def location(name):
    if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]*", name):
        raise ValueError("Choose a registered location in plan.space before blocking")
    path = ART / "Locations" / (name + ".json")
    if not path.is_file():
        raise ValueError(f"Build a shared Blender set and location card at {path}")
    card = json.loads(path.read_text(encoding="utf-8"))
    for field in (
        "source",
        "established",
        "design",
        "unknown",
        "origin",
        "landmarks",
        "library",
    ):
        if not isinstance(card.get(field), str) or card[field].strip().casefold() in (
            "",
            "pending",
            "todo",
            "?",
        ):
            raise ValueError(f"{name} location card needs {field}")
    choices = card.get("states")
    if (
        not isinstance(choices, dict)
        or not {"light", "weather"} <= choices.keys()
        or any(
            not isinstance(values, list)
            or not values
            or any(not isinstance(v, str) or not v.strip() for v in values)
            for values in choices.values()
        )
    ):
        raise ValueError(f"{name} list permitted light, weather and persistent states")
    variant_visibility(name, card, {})
    hinges = card.get("hinges")
    if not isinstance(hinges, dict) or any(d not in (-1, 1) for d in hinges.values()):
        raise ValueError(
            f"{name} list each hinge and its direction or use an empty object"
        )
    asset = (ART / "Models" / card["library"]).resolve()
    if not asset.is_relative_to((ART / "Models").resolve()) or asset.suffix != ".blend":
        raise ValueError(f"{name} needs a Blender library in Art/Models")
    if hashlib.sha256(asset.read_bytes()).hexdigest() != card.get("sha256"):
        raise ValueError(
            f"{name} model changed. Recheck the set, pin its hash and rerender"
        )
    return card


def surface_cues(card, environment):
    """Resolve only the current visible states, including still or hidden holds."""
    cues = {}
    for field, variants in card.get("surface_cues", {}).items():
        if field not in card["states"] or set(variants) != set(card["states"][field]):
            raise ValueError(f"Specify surface cues for every {field} state")
        cue = variants[environment[field]]
        if not isinstance(cue, str) or not cue.strip():
            raise ValueError(f"Describe the visible surface or deliberate hold for {field}")
        cues[field] = cue
    return cues


def state(name, card, shot, beat):
    key = beat["id"]
    if shot and (shot.get("set") != name or shot.get("continuity_version") != 1):
        raise ValueError(
            f"{key} use the scene’s {name} set with continuity_version 1 and rerender"
        )
    if not shot and beat.get("insert_kind") not in {"detail", "handout", "black"}:
        raise ValueError(
            f"{key} render the room in Blender or identify an isolated detail, handout or black insert"
        )
    source = shot or beat
    env = source.get("environment")
    if not isinstance(env, dict) or set(env) != set(card["states"]):
        raise ValueError(
            f"{key} specify {name} environment fields {list(card['states'])}"
        )
    for field, value in env.items():
        if value not in card["states"][field]:
            raise ValueError(
                f"{key} choose {field} from {card['states'][field]} or revise the set card"
            )
    cues = surface_cues(card, env)
    if cues and source.get("surface_cues") != cues:
        raise ValueError(f"{key} match the current material and motion before rendering: {cues}")
    if card["hinges"]:
        angle = source.get("door_angle")
        if type(angle) not in (int, float) or not 0 <= angle <= math.pi:
            raise ValueError(
                f"{key} set door_angle in radians from 0 to pi even off camera"
            )
    elif "door_angle" in source:
        raise ValueError(f"{key} model the moving door in {name} first")
    return {k: source[k] for k in ("environment", "door_angle") if k in source}


def variant_visibility(name, card, environment):
    """Resolve state-linked object names to their visibility in the shot."""
    variants = card.get("variants", {})
    if not isinstance(variants, dict):
        raise TypeError(f"{name} variants must map environment fields to objects")
    visibility = {}
    for field, states in variants.items():
        if (
            field not in card["states"]
            or not isinstance(states, dict)
            or not set(states) <= set(card["states"][field])
        ):
            raise ValueError(f"{name} variant field or state is unregistered: {field}")
        for value, objects in states.items():
            if not isinstance(objects, list) or any(
                not isinstance(obj, str) or not obj.strip() for obj in objects
            ):
                raise ValueError(f"{name} variant {field} needs Blender object names")
            for obj in objects:
                if obj in visibility:
                    raise ValueError(f"{name} variant object is repeated: {obj}")
                visibility[obj] = environment.get(field) == value
    return visibility


def digest(card):
    return hashlib.sha256(json.dumps(card, sort_keys=True).encode()).hexdigest()


def mount(spec):
    import bpy

    name = spec["set"]
    card = location(name)
    state(name, card, spec, {"id": name})
    with bpy.data.libraries.load(str(ART / "Models" / card["library"])) as (
        source,
        target,
    ):
        if name not in source.collections:
            raise ValueError(f"Missing Blender collection {name}")
        target.collections = [name]
    group = target.collections[0]
    bpy.context.scene.collection.children.link(group)
    for object_name, visible in variant_visibility(
        name, card, spec["environment"]
    ).items():
        obj = group.all_objects.get(object_name)
        if obj is None:
            raise ValueError(f"{name} has no variant object {object_name}")
        for part in (obj, *obj.children_recursive):
            part.hide_render = part.hide_viewport = not visible
    for hinge, direction in card["hinges"].items():
        group.objects[hinge].rotation_euler.z = spec["door_angle"] * direction
    if "flash" in card and spec["environment"]["light"] == "lightning":
        sky = bpy.data.materials.new("Lightning")
        sky.use_nodes = True
        nodes = sky.node_tree
        glow = nodes.nodes.new("ShaderNodeEmission")
        glow.inputs["Strength"].default_value = 3.5
        glow.inputs["Color"].default_value = (0.32, 0.63, 1, 1)
        nodes.links.new(glow.outputs[0], nodes.nodes.get("Material Output").inputs[0])
        bpy.ops.mesh.primitive_plane_add(
            size=24, location=card["flash"], rotation=(math.pi / 2, 0, 0)
        )
        backdrop = bpy.context.object
        backdrop.name = "Exterior flash"
        backdrop.data.materials.append(sky)
    return digest(card)
