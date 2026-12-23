"""Export aligned Lit, Depth, Freestyle Line Art, and Per-Actor Mask passes from a Blender shot."""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import re
import sys
import tempfile
from typing import Any, Iterable, Literal, Mapping, Sequence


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


_NON_SLUG_RE = re.compile(r"[^A-Za-z0-9_]+")


def _validate_safe_name(raw: Any, kind: str) -> str:
    if not isinstance(raw, str):
        raise ValueError(f"{kind} name must be a string, got {type(raw).__name__}")
    name = raw.strip()
    if not name:
        raise ValueError(f"{kind} names must be non-empty")
    if (
        "/" in name
        or "\\" in name
        or "\x00" in name
        or "\n" in name
        or "\r" in name
        or name in {".", ".."}
        or ".." in name
        or name.startswith(".")
    ):
        raise ValueError(f"{kind} name must be a safe single path segment: {name!r}")
    return name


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
        actor = _validate_safe_name(item, "Actor")
        folded = actor.casefold()
        if folded in seen:
            raise ValueError(f"Duplicate actor name: {actor!r}")
        seen.add(folded)
        actors.append(actor)

    if not actors:
        raise ValueError("At least one actor name is required")
    return actors


def prop_mask_filename(prop: str) -> str:
    """Return the safe PNG mask filename for a prop mesh substring."""
    clean = _validate_safe_name(prop, "Prop")
    slug = _NON_SLUG_RE.sub("_", clean).strip("_")
    if not slug:
        raise ValueError(
            f"Prop name must contain alphanumeric or underscore characters: {clean!r}"
        )
    return f"mask_prop_{slug}.png"


def _validate_prop_pattern(raw: Any, label: str) -> str:
    if not isinstance(raw, str):
        raise ValueError(f"{label} must be a string, got {type(raw).__name__}")
    pat = raw.strip()
    if not pat:
        raise ValueError("Prop match patterns must be non-empty")
    if "/" in pat or "\\" in pat or "\x00" in pat or "\n" in pat or "\r" in pat or ".." in pat:
        raise ValueError(f"Unsafe prop match pattern: {pat!r}")
    return pat


def parse_prop_specs(
    raw_props: str | Sequence[str] | None,
) -> tuple[tuple[str, tuple[str, ...]], ...]:
    """Parse plain or grouped (`Name=Pat1+Pat2`) prop specs into `(prop_name, patterns)` pairs."""
    if raw_props is None:
        return ()
    if isinstance(raw_props, str):
        items: list[Any] = raw_props.split(",")
    elif isinstance(raw_props, Sequence) and not isinstance(raw_props, (bytes, bytearray)):
        items = list(raw_props)
        if not items:
            return ()
    else:
        raise ValueError("props must be None, a comma-separated string, or a sequence of names")

    specs: list[tuple[str, tuple[str, ...]]] = []
    seen_names: set[str] = set()
    seen_filenames: dict[str, str] = {}
    for idx, item in enumerate(items):
        if not isinstance(item, str):
            raise ValueError(f"Prop spec[{idx}] must be a string, got {type(item).__name__}")
        if "=" in item:
            raw_name, _, raw_patterns = item.partition("=")
            prop_name = _validate_safe_name(raw_name, "Prop")
            patterns_list: list[str] = []
            seen_pats: set[str] = set()
            for pat_idx, raw_pat in enumerate(raw_patterns.split("+")):
                pat = _validate_prop_pattern(
                    raw_pat, f"Prop {prop_name!r} pattern[{pat_idx}]"
                )
                folded_pat = pat.casefold()
                if folded_pat not in seen_pats:
                    seen_pats.add(folded_pat)
                    patterns_list.append(pat)
            patterns = tuple(patterns_list)
        else:
            prop_name = _validate_safe_name(item, "Prop")
            patterns = (prop_name,)

        folded = prop_name.casefold()
        if folded in seen_names:
            raise ValueError(f"Duplicate prop name: {prop_name!r}")
        filename = prop_mask_filename(prop_name)
        file_folded = filename.casefold()
        if file_folded in seen_filenames:
            raise ValueError(
                f"Prop mask filename collision between {seen_filenames[file_folded]!r} and {prop_name!r}: {filename}"
            )
        seen_names.add(folded)
        seen_filenames[file_folded] = prop_name
        specs.append((prop_name, patterns))
    return tuple(specs)


def validate_props(raw_props: str | Sequence[str] | None) -> tuple[str, ...]:
    """Validate and normalize optional prop specs into clean prop names."""
    return tuple(prop_name for prop_name, _ in parse_prop_specs(raw_props))


ViewDirection = Literal["toward camera", "profile", "away from camera"]
_VALID_VIEW_DIRECTIONS = frozenset({"toward camera", "profile", "away from camera"})


def _normalize_vec(vec: Any, dims: int, label: str) -> tuple[float, ...]:
    if isinstance(vec, (str, bytes)) or not hasattr(vec, "__len__") or len(vec) != dims:
        raise ValueError(f"{label} must be a {dims}-element sequence")
    coords = tuple(_require_finite_number(vec[idx], f"{label}[{idx}]") for idx in range(dims))
    mag = math.sqrt(sum(c * c for c in coords))
    if mag <= 1e-12:
        raise ValueError(f"{label} must be non-zero")
    return tuple(c / mag for c in coords)


def _normalize_xy(vec: Any, label: str) -> tuple[float, float]:
    x, y = _normalize_vec(vec, 2, label)
    return (x, y)


def classify_view_direction(
    forward_xyz: Sequence[float],
    camera_ray_xyz: Sequence[float],
) -> ViewDirection:
    """Classify facing relative to the camera viewing ray (pointing from camera to target).

    Args:
        forward_xyz: World-space 3D forward vector of the bone or actor.
        camera_ray_xyz: World-space 3D viewing ray pointing FROM camera TO target
            (e.g. ``target_world - cam_pos`` for perspective, or ``cam_rot @ (0, 0, -1)``
            for orthographic).

    Returns:
        ``"toward camera"`` when ``dot < -0.7``, ``"away from camera"`` when
        ``dot > 0.7``, otherwise ``"profile"``.
    """
    fwd = _normalize_vec(forward_xyz, 3, "forward_xyz")
    ray = _normalize_vec(camera_ray_xyz, 3, "camera_ray_xyz")
    dot = fwd[0] * ray[0] + fwd[1] * ray[1] + fwd[2] * ray[2]
    if dot < -0.7:
        return "toward camera"
    if dot > 0.7:
        return "away from camera"
    return "profile"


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


def _validate_bbox(raw_bbox: Any, width: int, height: int, label: str) -> list[int] | None:
    if raw_bbox is None:
        return None
    if isinstance(raw_bbox, (str, bytes)) or not isinstance(raw_bbox, Sequence) or len(raw_bbox) != 4:
        raise ValueError(f"{label} must be None or a 4-int [x0, y0, x1, y1] sequence")
    x0 = _require_non_bool_int(raw_bbox[0], f"{label}[0]", minimum=0)
    y0 = _require_non_bool_int(raw_bbox[1], f"{label}[1]", minimum=0)
    x1 = _require_non_bool_int(raw_bbox[2], f"{label}[2]", minimum=0)
    y1 = _require_non_bool_int(raw_bbox[3], f"{label}[3]", minimum=0)
    if x0 >= x1 or x1 > width or y0 >= y1 or y1 > height:
        raise ValueError(
            f"{label} must satisfy 0 <= x0 < x1 <= {width} and 0 <= y0 < y1 <= {height}, got {[x0, y0, x1, y1]}"
        )
    return [x0, y0, x1, y1]


def pass_receipt(
    blend_path: Path,
    out_dir: Path,
    actors: Sequence[str],
    width: int,
    height: int,
    depth_span: Sequence[float],
    actor_metadata: Mapping[str, Mapping[str, Any]] | None = None,
    prop_masks: Mapping[str, Path | str] | None = None,
    prop_bboxes: Mapping[str, Sequence[int] | None] | None = None,
) -> dict[str, Any]:
    """Build and hash the passes.json receipt for a completed pass export."""
    clean_actors = validate_actors(actors)
    clean_width = _require_non_bool_int(width, "width", minimum=1)
    clean_height = _require_non_bool_int(height, "height", minimum=1)
    near, far = validate_depth_span(depth_span)
    if prop_masks is None and prop_bboxes is not None:
        raise ValueError("prop_bboxes requires prop_masks")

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
        validated_actors: dict[str, dict[str, Any]] = {}
        for raw_actor, raw_meta in actor_metadata.items():
            actor_key = str(raw_actor)
            if not isinstance(raw_meta, Mapping):
                raise ValueError(f"actor_metadata[{actor_key!r}] must be a mapping")
            meta_copy = dict(raw_meta)
            if "head_azimuth_deg" in meta_copy and meta_copy["head_azimuth_deg"] is not None:
                head_az = _require_finite_number(
                    meta_copy["head_azimuth_deg"],
                    f"actor_metadata[{actor_key!r}].head_azimuth_deg",
                )
                if head_az < -180.0 or head_az > 180.0:
                    raise ValueError(
                        f"actor_metadata[{actor_key!r}].head_azimuth_deg must be in [-180, 180], got {head_az}"
                    )
                meta_copy["head_azimuth_deg"] = head_az
            if "head_view" in meta_copy and meta_copy["head_view"] is not None:
                head_view = meta_copy["head_view"]
                if not isinstance(head_view, str) or head_view not in _VALID_VIEW_DIRECTIONS:
                    raise ValueError(
                        f"actor_metadata[{actor_key!r}].head_view must be one of "
                        f"{sorted(_VALID_VIEW_DIRECTIONS)}, got {head_view!r}"
                    )
            validated_actors[actor_key] = meta_copy
        receipt["actors"] = validated_actors
    if prop_masks is not None:
        if not isinstance(prop_masks, Mapping):
            raise ValueError("prop_masks must be a mapping")
        raw_prop_keys = list(prop_masks.keys())
        for raw_key in raw_prop_keys:
            if isinstance(raw_key, str) and "=" in raw_key:
                raise ValueError(f"prop_masks key must be a clean prop name, got {raw_key!r}")
        clean_props = validate_props(raw_prop_keys)
        if prop_bboxes is not None and not isinstance(prop_bboxes, Mapping):
            raise ValueError("prop_bboxes must be a mapping")
        resolved_prop_masks: dict[str, Path] = {}
        for prop in clean_props:
            raw_path = prop_masks[prop]
            if not isinstance(raw_path, (str, Path)) or not str(raw_path).strip():
                raise ValueError(f"prop_masks[{prop!r}] must be a non-empty path")
            resolved_prop_masks[prop] = Path(raw_path)
        receipt["prop_masks"] = {
            prop: str(path) for prop, path in resolved_prop_masks.items()
        }
        receipt["prop_bboxes"] = {
            prop: _validate_bbox(
                prop_bboxes.get(prop) if prop_bboxes is not None else None,
                clean_width,
                clean_height,
                f"prop_bboxes[{prop!r}]",
            )
            for prop in clean_props
        }
        receipt["sha256"]["prop_masks"] = {
            prop: sha256_file(path) for prop, path in resolved_prop_masks.items()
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


def _matches_object_or_ancestor(obj: Any, patterns: Sequence[str]) -> bool:
    """Return True if obj or any non-armature ancestor matches a case-insensitive substring."""
    if not patterns:
        return False
    folded_patterns = tuple(pat.casefold() for pat in patterns)
    cur = obj
    seen: set[str] = set()
    while cur is not None:
        raw_name = str(getattr(cur, "name", ""))
        if raw_name in seen:
            break
        seen.add(raw_name)
        if getattr(cur, "type", None) == "ARMATURE":
            break
        folded_name = raw_name.casefold()
        if any(pat in folded_name for pat in folded_patterns):
            return True
        cur = getattr(cur, "parent", None)
    return False


def export_passes(
    blend_path: Path,
    out_dir: Path,
    actors: Sequence[str],
    width: int = 1024,
    height: int = 688,
    depth_span: Sequence[float] | None = None,
    lineart_exclude: str | Sequence[str] | None = None,
    props: str | Sequence[str] | None = None,
) -> dict[str, Any]:
    """Render Lit, Depth, Freestyle Line Art, and Per-Actor/Per-Prop Mask passes via Blender."""
    import bpy
    from bpy_extras.object_utils import world_to_camera_view
    from mathutils import Vector

    clean_actors = validate_actors(actors)
    clean_width = _require_non_bool_int(width, "width", minimum=1)
    clean_height = _require_non_bool_int(height, "height", minimum=1)
    explicit_span = validate_depth_span(depth_span) if depth_span is not None else None
    exclude_patterns = validate_lineart_exclude(lineart_exclude)
    prop_specs = parse_prop_specs(props)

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

    def _project_eval_mesh_bounds(
        eval_obj: Any,
        eval_mesh: Any,
        bounds: list[float],
        min_z: float | None = None,
    ) -> bool:
        found = False
        obj_mw = eval_obj.matrix_world
        for vert in eval_mesh.vertices:
            wpt = obj_mw @ vert.co
            if min_z is not None and float(wpt.z) < min_z:
                continue
            ndc = world_to_camera_view(scene, scene.camera, wpt)
            if float(ndc.z) <= 1e-4:
                continue
            px = float(ndc.x) * float(clean_width)
            py = (1.0 - float(ndc.y)) * float(clean_height)
            if px < bounds[0]:
                bounds[0] = px
            if py < bounds[1]:
                bounds[1] = py
            if px > bounds[2]:
                bounds[2] = px
            if py > bounds[3]:
                bounds[3] = py
            found = True
        return found

    def _clamp_pixel_bbox(bounds: list[float], found: bool) -> list[int] | None:
        if not found:
            return None
        x0 = max(0, min(clean_width, int(math.floor(bounds[0]))))
        y0 = max(0, min(clean_height, int(math.floor(bounds[1]))))
        x1 = max(0, min(clean_width, int(math.ceil(bounds[2]))))
        y1 = max(0, min(clean_height, int(math.ceil(bounds[3]))))
        if x1 > x0 and y1 > y0:
            return [x0, y0, x1, y1]
        return None

    def compute_scene_metadata(
        scene: Any,
    ) -> tuple[dict[str, dict[str, Any]], dict[str, list[int] | None]]:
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
        cam_type = getattr(getattr(scene.camera, "data", None), "type", None)
        for actor in clean_actors:
            armature = actor_armatures.get(actor)
            if armature is None:
                metadata[actor] = {
                    "camera_azimuth_deg": None,
                    "head_azimuth_deg": None,
                    "head_view": None,
                    "head_bbox": None,
                }
                continue

            arm_mw = armature.matrix_world
            rot3 = arm_mw.to_3x3()
            fwd = rot3 @ Vector((0.0, -1.0, 0.0))
            right = rot3 @ Vector((-1.0, 0.0, 0.0))
            if cam_type == "ORTHO":
                cam_rot = scene.camera.matrix_world.to_3x3()
                body_to_cam = -(cam_rot @ Vector((0.0, 0.0, -1.0)))
            else:
                body_to_cam = scene.camera.matrix_world.translation - arm_mw.translation
            az_deg: float | None = None
            if (
                math.hypot(fwd.x, fwd.y) > 1e-8
                and math.hypot(right.x, right.y) > 1e-8
                and math.hypot(body_to_cam.x, body_to_cam.y) > 1e-8
            ):
                raw_az = compute_camera_azimuth_deg(
                    (float(fwd.x), float(fwd.y)),
                    (float(right.x), float(right.y)),
                    (float(body_to_cam.x), float(body_to_cam.y)),
                )
                az_deg = round(raw_az, 2)
                if abs(az_deg) < 1e-12:
                    az_deg = 0.0
                elif az_deg <= -180.0:
                    az_deg = 180.0

            head_pb = find_pose_bone(armature, ("head", "Head"))
            head_az_deg: float | None = None
            head_view: ViewDirection | None = None
            if head_pb is not None:
                deform = arm_mw @ head_pb.matrix @ head_pb.bone.matrix_local.inverted()
                deform_rot = deform.to_3x3()
                head_fwd = deform_rot @ Vector((0.0, -1.0, 0.0))
                head_right = deform_rot @ Vector((-1.0, 0.0, 0.0))
                head_center = arm_mw @ ((head_pb.head + head_pb.tail) / 2.0)
                if cam_type == "ORTHO":
                    cam_rot = scene.camera.matrix_world.to_3x3()
                    ray_from_cam = cam_rot @ Vector((0.0, 0.0, -1.0))
                    head_to_cam = -ray_from_cam
                else:
                    cam_pos = scene.camera.matrix_world.translation
                    head_to_cam = cam_pos - head_center
                    ray_from_cam = head_center - cam_pos

                if (
                    math.hypot(head_fwd.x, head_fwd.y) > 1e-8
                    and math.hypot(head_right.x, head_right.y) > 1e-8
                    and math.hypot(head_to_cam.x, head_to_cam.y) > 1e-8
                ):
                    try:
                        raw_head_az = compute_camera_azimuth_deg(
                            (float(head_fwd.x), float(head_fwd.y)),
                            (float(head_right.x), float(head_right.y)),
                            (float(head_to_cam.x), float(head_to_cam.y)),
                        )
                    except ValueError:
                        head_az_deg = None
                    else:
                        head_az_deg = round(raw_head_az, 2)
                        if abs(head_az_deg) < 1e-12:
                            head_az_deg = 0.0
                        elif head_az_deg <= -180.0:
                            head_az_deg = 180.0

                if head_fwd.length > 1e-8 and ray_from_cam.length > 1e-8:
                    head_view = classify_view_direction(
                        (float(head_fwd.x), float(head_fwd.y), float(head_fwd.z)),
                        (float(ray_from_cam.x), float(ray_from_cam.y), float(ray_from_cam.z)),
                    )

            neck_pb = find_pose_bone(armature, ("neck01", "neck", "neck_01"))
            if neck_pb is not None:
                neck_z: float | None = float((arm_mw @ neck_pb.head).z)
            else:
                neck_z = float((arm_mw @ head_pb.head).z) if head_pb is not None else None

            head_bones = head_descendant_bone_names(armature)
            bounds = [float("inf"), float("inf"), float("-inf"), float("-inf")]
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
                    if _project_eval_mesh_bounds(
                        eval_obj,
                        eval_mesh,
                        bounds,
                        min_z=None if head_attached else neck_z,
                    ):
                        found_pt = True
                finally:
                    eval_obj.to_mesh_clear()

            metadata[actor] = {
                "camera_azimuth_deg": az_deg,
                "head_azimuth_deg": head_az_deg,
                "head_view": head_view,
                "head_bbox": _clamp_pixel_bbox(bounds, found_pt),
            }

        prop_bboxes: dict[str, list[int] | None] = {}
        for prop_name, patterns in prop_specs:
            bounds = [float("inf"), float("inf"), float("-inf"), float("-inf")]
            found_pt = False
            for obj in scene.objects:
                if obj.type != "MESH" or obj.hide_render:
                    continue
                if not _matches_object_or_ancestor(obj, patterns):
                    continue
                eval_obj = obj.evaluated_get(depsgraph)
                eval_mesh = eval_obj.to_mesh()
                try:
                    if _project_eval_mesh_bounds(eval_obj, eval_mesh, bounds):
                        found_pt = True
                finally:
                    eval_obj.to_mesh_clear()
            prop_bboxes[prop_name] = _clamp_pixel_bbox(bounds, found_pt)

        return metadata, prop_bboxes

    actor_set = set(clean_actors)
    actor_metadata, prop_bboxes = compute_scene_metadata(scene)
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
        saved_linesets = [
            (
                lineset,
                lineset.select_by_collection,
                lineset.collection,
                lineset.collection_negation,
            )
            for lineset in fs.linesets
        ]
        include_col = bpy.data.collections.new("RenderPassesFreestyleInclude")
        for obj in scene.objects:
            if obj.type != "MESH" or obj.hide_render:
                continue
            if _matches_object_or_ancestor(obj, exclude_patterns):
                continue
            include_col.objects.link(obj)
        try:
            for lineset, _, _, _ in saved_linesets:
                lineset.select_by_collection = True
                lineset.collection_negation = "INCLUSIVE"
                lineset.collection = include_col
            bpy.ops.render.render(write_still=True)
        finally:
            for lineset, prev_select, prev_col, prev_neg in saved_linesets:
                lineset.select_by_collection = prev_select
                lineset.collection_negation = prev_neg
                lineset.collection = prev_col
            bpy.data.collections.remove(include_col)
    else:
        bpy.ops.render.render(write_still=True)

    # 4. Per-actor and per-prop segmentation masks (white subject on pure black)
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

    def _clear_lineart_under_mask(lineart_path: Path, exclude_mask_path: Path, threshold: float = 0.5) -> None:
        """Erase background Freestyle strokes behind foreground meshes excluded from lineart."""
        import numpy as np

        line_img = None
        mask_img = None
        tmp_out = lineart_path.parent / f".{lineart_path.name}.occl.tmp.png"
        try:
            line_img = bpy.data.images.load(str(lineart_path), check_existing=False)
            mask_img = bpy.data.images.load(str(exclude_mask_path), check_existing=False)
            w, h = int(line_img.size[0]), int(line_img.size[1])
            mw, mh = int(mask_img.size[0]), int(mask_img.size[1])
            if (mw, mh) != (w, h):
                raise ValueError(
                    f"Exclude mask size {(mw, mh)} does not match lineart size {(w, h)}"
                )
            line_px = np.array(line_img.pixels[:], dtype=np.float32).reshape(h, w, 4)
            mask_px = np.array(mask_img.pixels[:], dtype=np.float32).reshape(h, w, 4)
            occluded = mask_px[:, :, 0] > float(threshold)
            if occluded.any():
                line_px[occluded, 0] = 1.0
                line_px[occluded, 1] = 1.0
                line_px[occluded, 2] = 1.0
                line_px[occluded, 3] = 1.0
                line_img.pixels.foreach_set(line_px.ravel())
                line_img.filepath_raw = str(tmp_out)
                line_img.file_format = "PNG"
                line_img.save()
                os.replace(tmp_out, lineart_path)
        finally:
            tmp_out.unlink(missing_ok=True)
            if line_img is not None:
                bpy.data.images.remove(line_img)
            if mask_img is not None:
                bpy.data.images.remove(mask_img)

    prop_mask_paths: dict[str, Path] | None = None
    if prop_specs:
        prop_mask_paths = {}
        for prop_name, patterns in prop_specs:
            for obj in mesh_owners:
                matches_prop = not obj.hide_render and _matches_object_or_ancestor(obj, patterns)
                mat = white_mat if matches_prop else black_mat
                obj.data.materials.clear()
                obj.data.materials.append(mat)
            mask_path = out_dir / prop_mask_filename(prop_name)
            scene.render.filepath = str(mask_path)
            bpy.ops.render.render(write_still=True)
            prop_mask_paths[prop_name] = mask_path

    if exclude_patterns:
        for obj in mesh_owners:
            matches_excl = not obj.hide_render and _matches_object_or_ancestor(obj, exclude_patterns)
            mat = white_mat if matches_excl else black_mat
            obj.data.materials.clear()
            obj.data.materials.append(mat)
        excl_mask_path = out_dir / ".lineart_exclude_mask.tmp.png"
        try:
            scene.render.filepath = str(excl_mask_path)
            bpy.ops.render.render(write_still=True)
            _clear_lineart_under_mask(out_dir / "lineart.png", excl_mask_path)
        finally:
            excl_mask_path.unlink(missing_ok=True)

    receipt = pass_receipt(
        blend_path=blend_path,
        out_dir=out_dir,
        actors=clean_actors,
        width=clean_width,
        height=clean_height,
        depth_span=(near, far),
        actor_metadata=actor_metadata,
        prop_masks=prop_mask_paths,
        prop_bboxes=prop_bboxes if prop_mask_paths is not None else None,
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
    parser.add_argument(
        "--props",
        default=None,
        help="Comma-separated prop substrings or Name=Pat1+Pat2 grouped specs to mask and project into passes.json",
    )
    args = parser.parse_args(argv)
    actors = validate_actors(args.actors)
    lineart_exclude = validate_lineart_exclude(args.lineart_exclude)
    prop_specs = parse_prop_specs(args.props)
    receipt = export_passes(
        blend_path=args.blend,
        out_dir=args.out,
        actors=actors,
        width=args.width,
        height=args.height,
        depth_span=args.depth_span,
        lineart_exclude=lineart_exclude or None,
        props=args.props if prop_specs else None,
    )
    print(json.dumps(receipt, indent=2))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(cli())
    except (ValueError, OSError) as exc:
        sys.exit(f"render_passes: {exc}")
