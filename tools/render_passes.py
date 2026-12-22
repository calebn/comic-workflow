"""Export aligned Lit, Depth, Freestyle Line Art, and Per-Actor Mask passes from a Blender shot."""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import sys
import tempfile
from typing import Any, Iterable, Mapping, Sequence


def _require_non_bool_int(value: Any, label: str, *, minimum: int = 1) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < minimum:
        raise ValueError(f"{label} must be an integer >= {minimum}")
    return value


def _require_finite_number(value: Any, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{label} must be a finite number")
    number = float(value)
    if not math.isfinite(number):
        raise ValueError(f"{label} must be a finite number")
    return number


def validate_actors(raw_actors: str | Sequence[str]) -> list[str]:
    """Validate and normalize actor names into a deduplicated ordered list."""
    if isinstance(raw_actors, str):
        items: list[Any] = raw_actors.split(",")
    elif isinstance(raw_actors, Sequence) and not isinstance(raw_actors, (bytes, bytearray)):
        items = list(raw_actors)
    else:
        raise ValueError("actors must be a comma-separated string or sequence of names")

    actors: list[str] = []
    seen: set[str] = set()
    for item in items:
        if not isinstance(item, str):
            raise ValueError(f"Actor name must be a string, got {type(item).__name__}")
        actor = item.strip()
        if not actor:
            raise ValueError("Actor names must be non-empty")
        if "/" in actor or "\\" in actor or "\x00" in actor or actor in {".", ".."} or ".." in actor:
            raise ValueError(f"Actor name must be a safe single path segment: {actor!r}")
        folded = actor.casefold()
        if folded in seen:
            raise ValueError(f"Duplicate actor name: {actor!r}")
        seen.add(folded)
        actors.append(actor)

    if not actors:
        raise ValueError("At least one actor name is required")
    return actors


def _normalize_xy(vec: Any, label: str) -> tuple[float, float]:
    if isinstance(vec, (str, bytes)) or not hasattr(vec, "__len__") or len(vec) != 2:
        raise ValueError(f"{label} must be a 2-element (x, y) sequence")
    x = _require_finite_number(vec[0], f"{label}[0]")
    y = _require_finite_number(vec[1], f"{label}[1]")
    mag = math.hypot(x, y)
    if mag <= 1e-12:
        raise ValueError(f"{label} must be non-zero")
    return (x / mag, y / mag)


def compute_camera_azimuth_deg(
    actor_forward_xy: Sequence[float],
    actor_right_xy: Sequence[float],
    actor_to_cam_xy: Sequence[float],
) -> float:
    """Compute camera azimuth in (-180, 180] degrees matching prompt_builder conventions.

    Conventions:
    - Hero facing forward (`actor_to_cam` along `actor_forward_xy`) -> 0.0 deg.
    - Camera toward hero's anatomical left (`-actor_right_xy`) -> positive degrees (+90.0 at pure left).
    - Camera toward hero's anatomical right (`+actor_right_xy`) -> negative degrees (-90.0 at pure right).
    - Camera directly behind hero (`-actor_forward_xy`) -> 180.0 deg.
    """
    fwd = _normalize_xy(actor_forward_xy, "actor_forward_xy")
    right = _normalize_xy(actor_right_xy, "actor_right_xy")
    to_cam = _normalize_xy(actor_to_cam_xy, "actor_to_cam_xy")

    det = fwd[0] * right[1] - fwd[1] * right[0]
    if abs(det) <= 1e-8:
        raise ValueError("actor_forward_xy and actor_right_xy must not be collinear")

    dot_fwd = to_cam[0] * fwd[0] + to_cam[1] * fwd[1]
    dot_left = to_cam[0] * (-right[0]) + to_cam[1] * (-right[1])
    deg = math.degrees(math.atan2(dot_left, dot_fwd))
    deg = ((deg + 180.0) % 360.0) - 180.0
    if math.isclose(deg, -180.0, abs_tol=1e-12):
        return 180.0
    if abs(deg) < 1e-12:
        return 0.0
    return deg


def validate_lineart_exclude(raw: str | Sequence[str] | None) -> tuple[str, ...]:
    """Validate optional mesh-name substrings excluded from Freestyle lineart rendering."""
    if raw is None:
        return ()
    if isinstance(raw, str):
        items: list[Any] = raw.split(",")
    elif isinstance(raw, Sequence) and not isinstance(raw, (bytes, bytearray)):
        items = list(raw)
        if not items:
            return ()
    else:
        raise ValueError("lineart_exclude must be None, a comma-separated string, or a sequence of strings")

    cleaned: list[str] = []
    seen: set[str] = set()
    for idx, item in enumerate(items):
        if not isinstance(item, str):
            raise ValueError(f"lineart_exclude[{idx}] must be a string, got {type(item).__name__}")
        sub = item.strip()
        if not sub:
            raise ValueError("lineart_exclude entries must be non-empty")
        if "/" in sub or "\\" in sub or "\x00" in sub or "\n" in sub or "\r" in sub or ".." in sub:
            raise ValueError(f"Unsafe lineart_exclude substring: {sub!r}")
        folded = sub.casefold()
        if folded not in seen:
            seen.add(folded)
            cleaned.append(sub)
    return tuple(cleaned)


def validate_depth_span(depth_span: Sequence[float]) -> tuple[float, float]:
    """Validate near/far depth span bounds in meters."""
    if isinstance(depth_span, (str, bytes)) or len(depth_span) != 2:
        raise ValueError("depth_span must contain exactly two values: (near, far)")
    near = _require_finite_number(depth_span[0], "depth_span.near")
    far = _require_finite_number(depth_span[1], "depth_span.far")
    if near < 0.0:
        raise ValueError(f"depth_span.near must be >= 0.0, got {near}")
    if far <= near:
        raise ValueError(f"depth_span.far ({far}) must be greater than near ({near})")
    return near, far


def match_actor_armature(armature_name: str | None, actors: Iterable[str]) -> str | None:
    """Resolve an armature name (<Actor> or MPFB_<Actor>) to its canonical actor."""
    if not armature_name:
        return None
    actor_set = set(actors)
    if armature_name in actor_set:
        return armature_name
    if armature_name.startswith("MPFB_"):
        candidate = armature_name[len("MPFB_") :]
        if candidate in actor_set:
            return candidate
    return None


def sha256_file(path: Path) -> str:
    """Compute the lowercase SHA-256 hex digest of a non-empty file."""
    if not path.is_file() or path.stat().st_size == 0:
        raise ValueError(f"Missing or empty rendered pass file: {path}")
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while True:
            chunk = handle.read(1024 * 1024)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def pass_receipt(
    blend_path: Path,
    out_dir: Path,
    actors: Sequence[str],
    width: int,
    height: int,
    depth_span: Sequence[float],
    actor_metadata: Mapping[str, Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    """Build and hash the passes.json receipt for a completed pass export."""
    clean_actors = validate_actors(actors)
    clean_width = _require_non_bool_int(width, "width", minimum=1)
    clean_height = _require_non_bool_int(height, "height", minimum=1)
    near, far = validate_depth_span(depth_span)

    lit_path = out_dir / "lit.png"
    depth_path = out_dir / "depth.png"
    lineart_path = out_dir / "lineart.png"
    mask_paths = {actor: out_dir / f"mask_{actor}.png" for actor in clean_actors}

    receipt: dict[str, Any] = {
        "blend": str(blend_path),
        "width": clean_width,
        "height": clean_height,
        "depth_span": [round(near, 4), round(far, 4)],
        "lit": str(lit_path),
        "depth": str(depth_path),
        "lineart": str(lineart_path),
        "masks": {actor: str(path) for actor, path in mask_paths.items()},
        "sha256": {
            "lit": sha256_file(lit_path),
            "depth": sha256_file(depth_path),
            "lineart": sha256_file(lineart_path),
            "masks": {actor: sha256_file(path) for actor, path in mask_paths.items()},
        },
    }
    if actor_metadata is not None:
        if not isinstance(actor_metadata, Mapping):
            raise ValueError("actor_metadata must be a mapping")
        receipt["actors"] = {
            str(actor): dict(meta) for actor, meta in actor_metadata.items()
        }
    return receipt


def _atomic_write_text(target: Path, text: str) -> Path:
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=target.parent,
            prefix=f".{target.name}.",
            suffix=".tmp",
            delete=False,
        ) as handle:
            tmp_path = Path(handle.name)
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, target)
    except Exception:
        if tmp_path is not None:
            tmp_path.unlink(missing_ok=True)
        raise
    return target


def _root_armature_name(obj: Any) -> str | None:
    cur = obj
    seen: set[str] = set()
    while cur is not None and cur.name not in seen:
        seen.add(cur.name)
        if cur.type == "ARMATURE":
            return str(cur.name)
        cur = cur.parent
    return None


def export_passes(
    blend_path: Path,
    out_dir: Path,
    actors: Sequence[str],
    width: int = 1024,
    height: int = 688,
    depth_span: Sequence[float] | None = None,
    lineart_exclude: str | Sequence[str] | None = None,
) -> dict[str, Any]:
    """Render Lit, Depth, Freestyle Line Art, and Per-Actor Mask passes via Blender."""
    import bpy
    from bpy_extras.object_utils import world_to_camera_view
    from mathutils import Vector

    clean_actors = validate_actors(actors)
    clean_width = _require_non_bool_int(width, "width", minimum=1)
    clean_height = _require_non_bool_int(height, "height", minimum=1)
    explicit_span = validate_depth_span(depth_span) if depth_span is not None else None
    exclude_patterns = validate_lineart_exclude(lineart_exclude)

    def emission_material(name: str, rgba: tuple[float, float, float, float]) -> Any:
        mat = bpy.data.materials.new(name)
        mat.use_nodes = True
        nodes = mat.node_tree.nodes
        links = mat.node_tree.links
        nodes.clear()
        out = nodes.new("ShaderNodeOutputMaterial")
        em = nodes.new("ShaderNodeEmission")
        em.inputs["Color"].default_value = rgba
        em.inputs["Strength"].default_value = 1.0
        links.new(em.outputs[0], out.inputs["Surface"])
        return mat

    def depth_material(near: float, far: float) -> Any:
        mat = bpy.data.materials.new("RenderPassesDepth")
        mat.use_nodes = True
        nodes = mat.node_tree.nodes
        links = mat.node_tree.links
        nodes.clear()
        out = nodes.new("ShaderNodeOutputMaterial")
        cam = nodes.new("ShaderNodeCameraData")
        rng = nodes.new("ShaderNodeMapRange")
        rng.clamp = True
        rng.inputs["From Min"].default_value = near
        rng.inputs["From Max"].default_value = far
        rng.inputs["To Min"].default_value = 1.0
        rng.inputs["To Max"].default_value = 0.0
        em = nodes.new("ShaderNodeEmission")
        links.new(cam.outputs["View Z Depth"], rng.inputs["Value"])
        links.new(rng.outputs["Result"], em.inputs["Color"])
        links.new(em.outputs[0], out.inputs["Surface"])
        return mat

    def set_world_color(name: str, rgba: tuple[float, float, float, float], strength: float) -> None:
        world = bpy.data.worlds.new(name)
        world.use_nodes = True
        world.node_tree.nodes["Background"].inputs["Color"].default_value = rgba
        world.node_tree.nodes["Background"].inputs["Strength"].default_value = strength
        bpy.context.scene.world = world

    def compute_actor_depth_span(scene: Any, actor_set: set[str]) -> tuple[float, float]:
        cam = scene.camera
        inv = cam.matrix_world.inverted()
        zs: list[float] = []
        for obj in scene.objects:
            if obj.type != "MESH" or obj.hide_render:
                continue
            if match_actor_armature(_root_armature_name(obj), actor_set) is None:
                continue
            for corner in obj.bound_box:
                pt = inv @ (obj.matrix_world @ Vector(corner))
                z = -pt.z
                if z > 0.05:
                    zs.append(z)
        if not zs:
            return (0.5, 5.0)
        return (max(0.1, min(zs) - 0.25), max(zs) + 1.2)

    out_dir = out_dir.expanduser().resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    bpy.ops.wm.open_mainfile(filepath=str(blend_path), load_ui=False, use_scripts=False)
    scene = bpy.context.scene
    if scene.camera is None:
        raise ValueError(f"{blend_path}: scene has no active camera")

    scene.render.resolution_x = clean_width
    scene.render.resolution_y = clean_height
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = "PNG"
    scene.render.image_settings.color_mode = "RGB"
    scene.render.film_transparent = False
    scene.render.use_border = False
    scene.render.use_compositing = False

    def compute_actor_metadata(scene: Any) -> dict[str, dict[str, Any]]:
        bpy.context.view_layer.update()
        depsgraph = bpy.context.evaluated_depsgraph_get()
        actor_armatures: dict[str, Any] = {}
        for obj in scene.objects:
            if obj.type != "ARMATURE":
                continue
            matched = match_actor_armature(obj.name, actor_set)
            if matched is not None and (matched not in actor_armatures or obj.name == matched):
                actor_armatures[matched] = obj

        def find_pose_bone(rig: Any, candidates: tuple[str, ...]) -> Any:
            for cand in candidates:
                pb = rig.pose.bones.get(cand)
                if pb is not None:
                    return pb
            folded_map = {pb.name.casefold(): pb for pb in rig.pose.bones}
            for cand in candidates:
                pb = folded_map.get(cand.casefold())
                if pb is not None:
                    return pb
            return None

        def head_descendant_bone_names(rig: Any) -> set[str]:
            head_bone = rig.data.bones.get("head")
            if head_bone is None:
                for bone in rig.data.bones:
                    if bone.name.casefold() == "head":
                        head_bone = bone
                        break
            if head_bone is None:
                return set()
            return {
                bone.name
                for bone in rig.data.bones
                if bone == head_bone or head_bone in bone.parent_recursive
            }

        def is_head_bone_attached(obj: Any, rig: Any, head_bones: set[str]) -> bool:
            if not head_bones:
                return False
            cur = obj
            seen: set[str] = set()
            while cur is not None and cur != rig and cur.name not in seen:
                seen.add(cur.name)
                if cur.parent == rig and cur.parent_type == "BONE" and cur.parent_bone in head_bones:
                    return True
                cur = cur.parent
            return False

        metadata: dict[str, dict[str, Any]] = {}
        for actor in clean_actors:
            armature = actor_armatures.get(actor)
            if armature is None:
                metadata[actor] = {"camera_azimuth_deg": None, "head_bbox": None}
                continue

            arm_mw = armature.matrix_world
            rot3 = arm_mw.to_3x3()
            fwd = rot3 @ Vector((0.0, -1.0, 0.0))
            right = rot3 @ Vector((-1.0, 0.0, 0.0))
            to_cam = scene.camera.matrix_world.translation - arm_mw.translation
            az_deg: float | None = None
            if (
                math.hypot(fwd.x, fwd.y) > 1e-8
                and math.hypot(right.x, right.y) > 1e-8
                and math.hypot(to_cam.x, to_cam.y) > 1e-8
            ):
                raw_az = compute_camera_azimuth_deg(
                    (float(fwd.x), float(fwd.y)),
                    (float(right.x), float(right.y)),
                    (float(to_cam.x), float(to_cam.y)),
                )
                az_deg = round(raw_az, 2)
                if abs(az_deg) < 1e-12:
                    az_deg = 0.0
                elif az_deg <= -180.0:
                    az_deg = 180.0

            neck_pb = find_pose_bone(armature, ("neck01", "neck", "neck_01"))
            if neck_pb is not None:
                neck_z: float | None = float((arm_mw @ neck_pb.head).z)
            else:
                head_pb = find_pose_bone(armature, ("head",))
                neck_z = float((arm_mw @ head_pb.head).z) if head_pb is not None else None

            head_bones = head_descendant_bone_names(armature)
            min_px = float("inf")
            min_py = float("inf")
            max_px = float("-inf")
            max_py = float("-inf")
            found_pt = False

            for obj in scene.objects:
                if obj.type != "MESH" or obj.hide_render:
                    continue
                if match_actor_armature(_root_armature_name(obj), {actor}) != actor:
                    continue
                head_attached = is_head_bone_attached(obj, armature, head_bones)
                eval_obj = obj.evaluated_get(depsgraph)
                eval_mesh = eval_obj.to_mesh()
                try:
                    obj_mw = eval_obj.matrix_world
                    for vert in eval_mesh.vertices:
                        wpt = obj_mw @ vert.co
                        if not head_attached and neck_z is not None and float(wpt.z) < neck_z:
                            continue
                        ndc = world_to_camera_view(scene, scene.camera, wpt)
                        if float(ndc.z) <= 1e-4:
                            continue
                        px = float(ndc.x) * float(clean_width)
                        py = (1.0 - float(ndc.y)) * float(clean_height)
                        if px < min_px:
                            min_px = px
                        if px > max_px:
                            max_px = px
                        if py < min_py:
                            min_py = py
                        if py > max_py:
                            max_py = py
                        found_pt = True
                finally:
                    eval_obj.to_mesh_clear()

            head_bbox: list[int] | None = None
            if found_pt:
                x0 = max(0, min(clean_width, int(math.floor(min_px))))
                y0 = max(0, min(clean_height, int(math.floor(min_py))))
                x1 = max(0, min(clean_width, int(math.ceil(max_px))))
                y1 = max(0, min(clean_height, int(math.ceil(max_py))))
                if x1 > x0 and y1 > y0:
                    head_bbox = [x0, y0, x1, y1]

            metadata[actor] = {
                "camera_azimuth_deg": az_deg,
                "head_bbox": head_bbox,
            }
        return metadata

    actor_set = set(clean_actors)
    actor_metadata = compute_actor_metadata(scene)
    near, far = (
        explicit_span
        if explicit_span is not None
        else compute_actor_depth_span(scene, actor_set)
    )

    # 1. Lit pass (preserving scene lights, materials, and color management)
    scene.render.engine = "CYCLES"
    scene.cycles.device = "CPU"
    scene.cycles.samples = 16
    scene.cycles.use_denoising = True
    scene.cycles.max_bounces = 4
    scene.render.use_freestyle = False
    scene.render.filepath = str(out_dir / "lit.png")
    bpy.ops.render.render(write_still=True)

    # 2. Depth pass (white near -> black far in Raw view transform)
    scene.view_settings.view_transform = "Raw"
    scene.view_settings.look = "None"
    scene.view_settings.exposure = 0.0
    scene.view_settings.gamma = 1.0
    scene.view_settings.use_curve_mapping = False
    scene.cycles.samples = 4
    scene.cycles.use_denoising = False
    scene.cycles.max_bounces = 0
    set_world_color("RenderPassesBlack", (0.0, 0.0, 0.0, 1.0), 0.0)
    vl = bpy.context.view_layer
    vl.material_override = depth_material(near, far)
    scene.render.filepath = str(out_dir / "depth.png")
    bpy.ops.render.render(write_still=True)

    # 3. Freestyle Line Art pass (crisp black lines on white)
    white_mat = emission_material("RenderPassesWhiteMat", (1.0, 1.0, 1.0, 1.0))
    set_world_color("RenderPassesWhite", (1.0, 1.0, 1.0, 1.0), 1.0)
    vl.material_override = white_mat
    scene.cycles.samples = 1
    scene.render.use_freestyle = True
    scene.render.line_thickness_mode = "ABSOLUTE"
    scene.render.line_thickness = 1.6
    vl.use_freestyle = True
    fs = vl.freestyle_settings
    fs.crease_angle = 2.27
    if not fs.linesets:
        fs.linesets.new("InkLines")
    ls = fs.linesets[0]
    if ls.linestyle is None:
        ls.linestyle = bpy.data.linestyles.new("InkStyle")
    ls.select_silhouette = True
    ls.select_border = True
    ls.select_contour = True
    ls.select_crease = True
    ls.select_external_contour = True
    ls.select_material_boundary = False
    ls.linestyle.color = (0.0, 0.0, 0.0)
    ls.linestyle.thickness = 1.6
    scene.render.filepath = str(out_dir / "lineart.png")
    if exclude_patterns:
        prev_select_by_collection = ls.select_by_collection
        prev_collection = ls.collection
        prev_negation = ls.collection_negation
        include_col = bpy.data.collections.new("RenderPassesFreestyleInclude")
        folded_patterns = tuple(pat.casefold() for pat in exclude_patterns)
        for obj in scene.objects:
            if obj.type != "MESH" or obj.hide_render:
                continue
            folded_name = obj.name.casefold()
            if any(pat in folded_name for pat in folded_patterns):
                continue
            include_col.objects.link(obj)
        try:
            ls.select_by_collection = True
            ls.collection_negation = "INCLUSIVE"
            ls.collection = include_col
            bpy.ops.render.render(write_still=True)
        finally:
            ls.select_by_collection = prev_select_by_collection
            ls.collection_negation = prev_negation
            ls.collection = prev_collection
            bpy.data.collections.remove(include_col)
    else:
        bpy.ops.render.render(write_still=True)

    # 4. Per-actor segmentation masks (white actor on pure black)
    scene.render.use_freestyle = False
    vl.use_freestyle = False
    vl.material_override = None
    set_world_color("RenderPassesBlackMask", (0.0, 0.0, 0.0, 1.0), 0.0)
    black_mat = emission_material("RenderPassesBlackMat", (0.0, 0.0, 0.0, 1.0))

    mesh_owners: dict[Any, str | None] = {}
    for obj in scene.objects:
        if obj.type == "MESH":
            if obj.data.users > 1:
                obj.data = obj.data.copy()
            mesh_owners[obj] = match_actor_armature(_root_armature_name(obj), actor_set)

    for actor in clean_actors:
        for obj, owner in mesh_owners.items():
            mat = white_mat if owner == actor else black_mat
            obj.data.materials.clear()
            obj.data.materials.append(mat)
        scene.render.filepath = str(out_dir / f"mask_{actor}.png")
        bpy.ops.render.render(write_still=True)

    receipt = pass_receipt(
        blend_path=blend_path,
        out_dir=out_dir,
        actors=clean_actors,
        width=clean_width,
        height=clean_height,
        depth_span=(near, far),
        actor_metadata=actor_metadata,
    )
    _atomic_write_text(
        out_dir / "passes.json",
        json.dumps(receipt, indent=2) + "\n",
    )
    return receipt


def cli(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--blend", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--actors", required=True)
    parser.add_argument("--width", type=int, default=1024)
    parser.add_argument("--height", type=int, default=688)
    parser.add_argument(
        "--depth-span",
        nargs=2,
        type=float,
        metavar=("NEAR", "FAR"),
        default=None,
    )
    parser.add_argument(
        "--lineart-exclude",
        default=None,
        help="Comma-separated mesh name substrings excluded from Freestyle lineart.png only",
    )
    args = parser.parse_args(argv)
    actors = validate_actors(args.actors)
    lineart_exclude = validate_lineart_exclude(args.lineart_exclude)
    receipt = export_passes(
        blend_path=args.blend,
        out_dir=args.out,
        actors=actors,
        width=args.width,
        height=args.height,
        depth_span=args.depth_span,
        lineart_exclude=lineart_exclude or None,
    )
    print(json.dumps(receipt, indent=2))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(cli())
    except (ValueError, OSError) as exc:
        sys.exit(f"render_passes: {exc}")
