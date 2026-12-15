"""Project pose chains directly through the saved Blender camera for visual review."""

import json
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


def project(scene, spec, dest):
    from bpy_extras.object_utils import world_to_camera_view

    width, height = spec["camera"]["pixels"]

    def pixel(point):
        x, y, depth = world_to_camera_view(scene, scene.camera, point)
        return [round(x * width, 2), round((1-y) * height, 2), round(depth, 4)]

    actors = {}
    for name in spec["cast"]:
        obj = scene.objects.get(name)
        if obj and obj.type == "ARMATURE" and "Upper arm.L" in obj.pose.bones:
            actors[name] = body(obj)
    extras = getattr(staging_rules, "extra_chains", None)
    if extras:
        actors.update(extras(scene, spec))
    if not actors:
        raise ValueError("Supply a humanoid rig or use the campaign extra_chains hook")
    data = {actor: {k: list(map(pixel, v)) for k, v in chains.items()}
            for actor, chains in actors.items()}
    (dest / "skeleton.json").write_text(json.dumps(data, indent=2) + "\n")
    svg = dest / "skeleton.svg"
    svg.write_text(diagram(data, width, height))
    subprocess.run(["magick", str(svg), str(dest / "skeleton.png")], check=True)
