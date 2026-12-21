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
from typing import Any, Iterable, Sequence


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

    return {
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
) -> dict[str, Any]:
    """Render Lit, Depth, Freestyle Line Art, and Per-Actor Mask passes via Blender."""
    import bpy
    from mathutils import Vector

    clean_actors = validate_actors(actors)
    clean_width = _require_non_bool_int(width, "width", minimum=1)
    clean_height = _require_non_bool_int(height, "height", minimum=1)
    explicit_span = validate_depth_span(depth_span) if depth_span is not None else None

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

    actor_set = set(clean_actors)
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
    args = parser.parse_args(argv)
    actors = validate_actors(args.actors)
    receipt = export_passes(
        blend_path=args.blend,
        out_dir=args.out,
        actors=actors,
        width=args.width,
        height=args.height,
        depth_span=args.depth_span,
    )
    print(json.dumps(receipt, indent=2))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(cli())
    except (ValueError, OSError) as exc:
        sys.exit(f"render_passes: {exc}")
