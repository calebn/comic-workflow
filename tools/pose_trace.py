"""Project pose chains directly through the saved Blender camera for visual review."""

import json
import math
import subprocess
from html import escape

from series import staging_rules


def body(rig):
    def point(name, tail=False):
        bone = rig.pose.bones[name]
        return rig.matrix_world @ (bone.tail if tail else bone.head)

    def limb(names, side):
        bones = [name + "." + side for name in names]
        return [point(name) for name in bones] + [point(bones[-1], True)]

    chains = {}
    for side in ("L", "R"):
        chains["arm." + side] = limb(("Upper arm", "Forearm", "Hand"), side)
        chains["leg." + side] = limb(("Thigh", "Shin", "Foot"), side)
    chains["shoulders"] = [chains["arm.L"][0], chains["arm.R"][0]]
    chains["hips"] = [chains["leg.L"][0], chains["leg.R"][0]]
    for key in ("hips", "shoulders"):
        left, right = chains[key]
        chains[key].insert(1, (left + right) / 2)
    chains["spine"] = [chains["hips"][1], point("Chest"), chains["shoulders"][1], point("Head"), point("Head", True)]
    return chains


def diagram(projected, width, height):
    palette = ("#64dfff", "#ffb04c", "#a5f4ad", "#ee89ea", "#fef291", "#ffa4ad")
    lines = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}">',
             '<rect width="100%" height="100%" fill="#101924"/>']
    for i, (actor, chains) in enumerate(projected.items()):
        paint = palette[i % len(palette)]
        lines.append(f'<g stroke="{paint}" fill="{paint}"><title>{escape(actor)}</title>')
        for name, chain in chains.items():
            coords = " ".join(f"{x:.2f},{y:.2f}" for x, y, _ in chain)
            lines.append(f'<polyline stroke-width="6" fill="none" points="{coords}"/>')
            for x, y, _ in chain:
                lines.append(f'<circle cx="{x}" cy="{y}" r="7" stroke-width="3" fill="#101924"/>')
            if name.startswith("arm."):
                x, y, _ = chain[-1]
                lines.append(f'<circle cx="{x}" cy="{y}" r="10"/>')
        lines.append('</g>')
    return "".join(lines) + "</svg>"


def soles(scene, rig, chains):
    """Probe each deformed boot separately. A missing mesh or surface needs review."""
    import bpy
    from mathutils import Vector

    graph = bpy.context.evaluated_depsgraph_get()
    feet = {"L": None, "R": None}
    for obj in scene.objects:
        if obj.type != "MESH" or obj.hide_render or obj.find_armature() != rig:
            continue
        mesh = obj.evaluated_get(graph)
        groups = {g.index: g.name[-1] for g in mesh.vertex_groups if g.name in ("Foot.L", "Foot.R")}
        if not groups:
            continue
        for vertex in mesh.data.vertices:
            for group in vertex.groups:
                if group.group not in groups or group.weight < .5:
                    continue
                side = groups[group.group]
                point = mesh.matrix_world @ vertex.co
                if feet[side] is None or point.z < feet[side].z:
                    feet[side] = point

    # Start above each sole to catch sunk feet as well as floating ones.
    result = {}
    for side, point in feet.items():
        result[side] = None
        if point is None:
            continue
        leg = chains["leg." + side]
        origin = point + Vector((0, 0, .45 * (leg[2] - leg[1]).length))
        for obj in scene.objects:
            if obj.type != "MESH" or obj.hide_render or obj.find_armature():
                continue
            mesh = obj.evaluated_get(graph)
            inverse = mesh.matrix_world.inverted_safe()
            hit, where, _, _ = mesh.ray_cast(inverse @ origin, inverse.to_3x3() @ Vector((0, 0, -1)))
            if hit:
                gap = point.z - (mesh.matrix_world @ where).z
                if result[side] is None or gap < result[side]["gap"]:
                    result[side] = {"surface": obj.name, "gap": round(gap, 6)}
    return result


def project(scene, spec, dest):
    from bpy_extras.object_utils import world_to_camera_view
    from pose_review import bipeds
    from scene_review import fingerprint

    width, height = spec["camera"]["pixels"]

    def pixel(point):
        x, y, depth = world_to_camera_view(scene, scene.camera, point)
        return [round(x * width, 2), round((1-y) * height, 2), round(depth, 4)]

    actors = {}
    measurements = {}
    cast = bipeds(spec)
    for name in spec["cast"]:
        if name not in cast:
            continue
        obj = scene.objects.get(name)
        if obj and obj.type == "ARMATURE" and "Upper arm.L" in obj.pose.bones:
            chains = actors[name] = body(obj)
            rotation = obj.pose.bones["Head"].matrix_basis.to_quaternion()
            measurements[name] = {
                "chains": {k: list(map(list, v)) for k, v in chains.items()},
                "neck": math.degrees(min(rotation.angle, math.tau - rotation.angle)),
                "feet": soles(scene, obj, chains),
            }
    extras = getattr(staging_rules, "extra_chains", None)
    if extras:
        actors.update(extras(scene, spec))
    if not actors:
        raise ValueError("Supply a humanoid rig or use the campaign extra_chains hook")
    data = {actor: {k: list(map(pixel, v)) for k, v in chains.items()}
            for actor, chains in actors.items()}

    record = {"version": 1, "blend": dest.name, "shot": fingerprint(spec), "actors": measurements}
    (dest / "pose.json").write_text(json.dumps(record, indent=2, allow_nan=False) + "\n")
    (dest / "skeleton.json").write_text(json.dumps(data, indent=2) + "\n")
    svg = dest / "skeleton.svg"
    svg.write_text(diagram(data, width, height))
    subprocess.run(["magick", str(svg), str(dest / "skeleton.png")], check=True)
