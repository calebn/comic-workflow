"""Render small witness views from a saved pose without altering the scene file."""

import argparse
import csv
import hashlib
import json
import math
from pathlib import Path


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def render(issue, panel, shot, focus, skeleton):
    import bpy
    from mathutils import Matrix, Vector

    scene_file = shot.with_suffix(".blend")
    spec = json.loads(shot.read_text())
    bpy.ops.wm.open_mainfile(filepath=str(scene_file), load_ui=False, use_scripts=False)
    scene = bpy.context.scene
    if json.loads(scene.get("shot_notes", "null")) != spec:
        raise ValueError(f"{panel} restage the changed pose")
    dest = issue / "Studies" / "Handling" / panel / digest(scene_file)
    dest.mkdir(parents=True, exist_ok=True)
    if skeleton:
        from pose_trace import project

        project(scene, spec, dest)
    scene.render.engine = "BLENDER_WORKBENCH"
    scene.display.shading.light = "STUDIO"
    scene.display.shading.color_type = "MATERIAL"
    scene.display.shading.show_cavity = True
    scene.render.resolution_percentage = 100
    scene.render.resolution_x, scene.render.resolution_y = 540, 420
    scene.render.image_settings.file_format = "PNG"
    cam = scene.camera
    center = Vector(spec["camera"]["target"])
    delta = Vector(spec["camera"]["position"]) - center
    if focus:
        if focus not in spec["cast"] or Path(focus).name != focus:
            raise ValueError(f"{panel} choose a visible cast member")
        center = Vector(spec["cast"][focus]["position"]) + Vector((0, 0, 1))
        delta = delta.normalized() * 2.75
    cam.data.type = "ORTHO"
    cam.data.ortho_scale = max(2.65, min(5.5, delta.length * 36 / cam.data.lens))
    for angle in (-65, 65):
        path = dest / f"angle{angle:+}{focus or ''}.png"
        if not path.exists():
            offset = Matrix.Rotation(math.radians(angle), 3, "Z") @ delta
            offset.z = max(.35, offset.z)
            cam.location = center + offset.normalized() * max(delta.length, 2.5)
            cam.rotation_euler = (-offset).to_track_quat("-Z", "Y").to_euler()
            scene.render.filepath = str(path)
            bpy.ops.render.render(write_still=True)
        print(path.relative_to(issue))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("issue", type=Path)
    parser.add_argument("panels", nargs="+")
    parser.add_argument("--focus", help="Center on this actor for distant shots")
    parser.add_argument("--skeleton", action="store_true", help="Trace all body chains through the page camera")
    args = parser.parse_args()
    issue = args.issue.resolve()
    with (issue / "panels.tsv").open() as source:
        rows = {r["panel_id"]: r["shot_file"] for r in csv.DictReader(source, delimiter="\t")}
    for panel in args.panels:
        path = (issue / rows[panel]).resolve()
        if not path.is_relative_to(issue) or not path.is_file():
            raise ValueError(f"{panel} needs a staged shot in this issue")
        render(issue, panel, path, args.focus, args.skeleton)
