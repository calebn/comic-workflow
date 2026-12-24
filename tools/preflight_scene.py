"""Pre-ink 3D preflight gate for prop contacts, mesh collisions, and cel-guide readability."""
from __future__ import annotations

import argparse
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass
import json
import math
import os
from pathlib import Path
import sys
import tempfile
from typing import Any, Literal

try:
    from .render_passes import (
        _matches_object_or_ancestor,
        match_actor_armature,
        validate_props,
    )
except ImportError:
    from render_passes import (
        _matches_object_or_ancestor,
        match_actor_armature,
        validate_props,
    )

Severity = Literal["error", "warning"]


@dataclass(frozen=True)
class PreflightFinding:
    code: str
    severity: Severity
    subject: str
    detail: str
    measured: float | None = None
    limit: float | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class ContactRule:
    actor: str
    bone: str
    prop: str
    max_distance_m: float = 0.025


@dataclass(frozen=True)
class CollisionPair:
    subject_a: str
    subject_b: str
    max_overlaps: int = 0


@dataclass(frozen=True)
class SurfaceContactRule:
    actor: str
    bone: str
    surface: str
    max_distance_m: float = 0.06
    min_clearance_m: float = -0.025


@dataclass(frozen=True)
class RequiredSceneElement:
    name: str
    mesh_pattern: str
    min_px: int = 120
    max_dark_fraction: float = 0.85
    dark_luma: int = 28
    description: str = ""


@dataclass(frozen=True)
class PreflightSpec:
    contacts: tuple[ContactRule, ...] = ()
    surface_contacts: tuple[SurfaceContactRule, ...] = ()
    collisions: tuple[CollisionPair, ...] = ()
    prop_readability: tuple[str, ...] = ()
    required_scene_elements: tuple[RequiredSceneElement, ...] = ()
    max_dark_fraction: float = 0.80
    dark_luma: int = 28
    min_visible_px: int = 16
    min_bbox_fill_ratio: float = 0.15


@dataclass(frozen=True)
class PreflightReport:
    passed: bool
    findings: tuple[PreflightFinding, ...]
    checks: dict[str, Any]

    def to_dict(self) -> dict[str, Any]:
        return {
            "passed": self.passed,
            "findings": [finding.to_dict() for finding in self.findings],
            "checks": dict(self.checks),
        }


def contact_key(rule: ContactRule) -> str:
    """Return canonical key used in contact distance maps and findings."""
    return f"{rule.actor}:{rule.bone}->{rule.prop}"


def surface_contact_key(rule: SurfaceContactRule) -> str:
    """Return canonical key used in hand-to-surface contact clearance maps and findings."""
    return f"{rule.actor}:{rule.bone}~>{rule.surface}"


def collision_key(pair: CollisionPair) -> str:
    """Return canonical key used in collision overlap maps and findings."""
    return f"{pair.subject_a}<->{pair.subject_b}"


def _require_non_empty_str(value: Any, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{label} must be a non-empty string")
    return value.strip()


def _require_finite_float(
    value: Any,
    label: str,
    *,
    minimum: float | None = None,
    maximum: float | None = None,
) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{label} must be a finite number")
    num = float(value)
    if not math.isfinite(num):
        raise ValueError(f"{label} must be a finite number")
    if minimum is not None and num < minimum:
        raise ValueError(f"{label} must be >= {minimum}, got {num}")
    if maximum is not None and num > maximum:
        raise ValueError(f"{label} must be <= {maximum}, got {num}")
    return num


def _require_non_bool_int(
    value: Any,
    label: str,
    *,
    minimum: int = 0,
    maximum: int | None = None,
) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < minimum:
        raise ValueError(f"{label} must be an integer >= {minimum}")
    if maximum is not None and value > maximum:
        raise ValueError(f"{label} must be an integer <= {maximum}")
    return value


def validate_preflight_spec(raw: Mapping[str, Any]) -> PreflightSpec:
    """Validate and normalize a raw preflight spec mapping into a typed PreflightSpec."""
    if not isinstance(raw, Mapping):
        raise ValueError("preflight spec must be a mapping")

    raw_contacts = raw.get("contacts")
    contacts: list[ContactRule] = []
    if raw_contacts is not None:
        if isinstance(raw_contacts, (str, bytes)) or not isinstance(raw_contacts, Sequence):
            raise ValueError("contacts must be a list of contact rule mappings")
        for idx, item in enumerate(raw_contacts):
            label = f"contacts[{idx}]"
            if not isinstance(item, Mapping):
                raise ValueError(f"{label} must be a mapping")
            actor = _require_non_empty_str(item.get("actor"), f"{label}.actor")
            bone = _require_non_empty_str(item.get("bone"), f"{label}.bone")
            prop = _require_non_empty_str(item.get("prop"), f"{label}.prop")
            raw_dist = item.get("max_distance_m", 0.025)
            max_distance_m = _require_finite_float(
                raw_dist, f"{label}.max_distance_m", minimum=0.0
            )
            contacts.append(
                ContactRule(
                    actor=actor,
                    bone=bone,
                    prop=prop,
                    max_distance_m=max_distance_m,
                )
            )

    raw_surf = raw.get("surface_contacts")
    surface_contacts: list[SurfaceContactRule] = []
    if raw_surf is not None:
        if isinstance(raw_surf, (str, bytes)) or not isinstance(raw_surf, Sequence):
            raise ValueError("surface_contacts must be a list of surface contact rule mappings")
        for idx, item in enumerate(raw_surf):
            label = f"surface_contacts[{idx}]"
            if not isinstance(item, Mapping):
                raise ValueError(f"{label} must be a mapping")
            actor = _require_non_empty_str(item.get("actor"), f"{label}.actor")
            bone = _require_non_empty_str(item.get("bone"), f"{label}.bone")
            surface = _require_non_empty_str(item.get("surface"), f"{label}.surface")
            max_distance_m = _require_finite_float(
                item.get("max_distance_m", 0.06), f"{label}.max_distance_m", minimum=0.0
            )
            min_clearance_m = _require_finite_float(
                item.get("min_clearance_m", -0.025), f"{label}.min_clearance_m", maximum=0.0
            )
            surface_contacts.append(
                SurfaceContactRule(
                    actor=actor,
                    bone=bone,
                    surface=surface,
                    max_distance_m=max_distance_m,
                    min_clearance_m=min_clearance_m,
                )
            )

    raw_collisions = raw.get("collisions")
    collisions: list[CollisionPair] = []
    if raw_collisions is not None:
        if isinstance(raw_collisions, (str, bytes)) or not isinstance(raw_collisions, Sequence):
            raise ValueError("collisions must be a list of collision pair mappings")
        for idx, item in enumerate(raw_collisions):
            label = f"collisions[{idx}]"
            if not isinstance(item, Mapping):
                raise ValueError(f"{label} must be a mapping")
            subject_a = _require_non_empty_str(item.get("subject_a"), f"{label}.subject_a")
            subject_b = _require_non_empty_str(item.get("subject_b"), f"{label}.subject_b")
            if subject_a.casefold() == subject_b.casefold():
                raise ValueError(f"{label} must compare distinct subjects, got {subject_a!r}")
            raw_max = item.get("max_overlaps", 0)
            max_overlaps = _require_non_bool_int(raw_max, f"{label}.max_overlaps", minimum=0)
            collisions.append(
                CollisionPair(
                    subject_a=subject_a,
                    subject_b=subject_b,
                    max_overlaps=max_overlaps,
                )
            )

    raw_readability = raw.get("prop_readability")
    if raw_readability is None:
        prop_readability: tuple[str, ...] = ()
    else:
        if isinstance(raw_readability, (str, bytes, bytearray)) or not isinstance(
            raw_readability, Sequence
        ):
            raise ValueError("prop_readability must be a sequence of prop names")
        prop_readability = validate_props(raw_readability)

    max_dark_fraction = _require_finite_float(
        raw.get("max_dark_fraction", 0.80),
        "max_dark_fraction",
        minimum=0.0,
        maximum=1.0,
    )
    dark_luma = _require_non_bool_int(
        raw.get("dark_luma", 28),
        "dark_luma",
        minimum=0,
        maximum=255,
    )
    min_visible_px = _require_non_bool_int(
        raw.get("min_visible_px", 16),
        "min_visible_px",
        minimum=1,
    )
    min_bbox_fill_ratio = _require_finite_float(
        raw.get("min_bbox_fill_ratio", 0.15),
        "min_bbox_fill_ratio",
        minimum=0.0,
        maximum=1.0,
    )

    raw_req_scene = raw.get("required_scene_elements")
    required_scene_elements: list[RequiredSceneElement] = []
    if raw_req_scene is not None:
        if isinstance(raw_req_scene, (str, bytes)) or not isinstance(raw_req_scene, Sequence):
            raise ValueError("required_scene_elements must be a list of strings or objects")
        for idx, item in enumerate(raw_req_scene):
            label = f"required_scene_elements[{idx}]"
            if isinstance(item, str):
                name = _require_non_empty_str(item, label)
                required_scene_elements.append(
                    RequiredSceneElement(name=name, mesh_pattern=name)
                )
            elif isinstance(item, Mapping):
                name = _require_non_empty_str(item.get("name"), f"{label}.name")
                mesh_pattern = _require_non_empty_str(
                    item.get("mesh_pattern", name), f"{label}.mesh_pattern"
                )
                min_px = _require_non_bool_int(item.get("min_px", 120), f"{label}.min_px", minimum=1)
                max_dark = _require_finite_float(
                    item.get("max_dark_fraction", 0.85),
                    f"{label}.max_dark_fraction",
                    minimum=0.0,
                    maximum=1.0,
                )
                d_luma = _require_non_bool_int(
                    item.get("dark_luma", raw.get("dark_luma", 28)),
                    f"{label}.dark_luma",
                    minimum=0,
                    maximum=255,
                )
                desc = str(item.get("description", "") or "").strip()
                required_scene_elements.append(
                    RequiredSceneElement(
                        name=name,
                        mesh_pattern=mesh_pattern,
                        min_px=min_px,
                        max_dark_fraction=max_dark,
                        dark_luma=d_luma,
                        description=desc,
                    )
                )
            else:
                raise ValueError(f"{label} must be a string or object")

    return PreflightSpec(
        contacts=tuple(contacts),
        surface_contacts=tuple(surface_contacts),
        collisions=tuple(collisions),
        prop_readability=prop_readability,
        required_scene_elements=tuple(required_scene_elements),
        max_dark_fraction=max_dark_fraction,
        dark_luma=dark_luma,
        min_visible_px=min_visible_px,
        min_bbox_fill_ratio=min_bbox_fill_ratio,
    )


def evaluate_contacts(
    measured_distances: Mapping[str, float | None],
    rules: Sequence[ContactRule],
) -> list[PreflightFinding]:
    """Evaluate measured bone-to-prop distances against contact tolerances."""
    findings: list[PreflightFinding] = []
    for rule in rules:
        key = contact_key(rule)
        dist = measured_distances.get(key)
        if dist is None:
            findings.append(
                PreflightFinding(
                    code="contact_missing",
                    severity="error",
                    subject=key,
                    detail=f"Missing actor/bone/prop geometry for contact rule {key}",
                    measured=None,
                    limit=rule.max_distance_m,
                )
            )
            continue
        if isinstance(dist, bool) or not isinstance(dist, (int, float)) or not math.isfinite(float(dist)):
            raise ValueError(f"measured distance for {key!r} must be a finite number or None")
        measured = float(dist)
        if measured > rule.max_distance_m:
            findings.append(
                PreflightFinding(
                    code="contact_gap",
                    severity="error",
                    subject=key,
                    detail=(
                        f"{rule.prop} is {measured:.4f}m from {rule.actor}:{rule.bone} "
                        f"(limit {rule.max_distance_m:.4f}m)"
                    ),
                    measured=round(measured, 6),
                    limit=rule.max_distance_m,
                )
            )
    return findings


def evaluate_surface_contacts(
    measured: Mapping[str, float | None],
    rules: Sequence[SurfaceContactRule],
    max_penetrations: Mapping[str, float | None] | None = None,
) -> list[PreflightFinding]:
    """Evaluate signed hand-to-surface clearance distances (positive = above/clear, negative = sunk).

    When ``max_penetrations`` is supplied (positive penetration depths per key), penetration is
    evaluated independently from nearest contact gap so one endpoint resting near the surface can
    never mask another endpoint penetrating deep inside it.
    """
    findings: list[PreflightFinding] = []
    for rule in rules:
        key = surface_contact_key(rule)
        val = measured.get(key)
        if val is None:
            findings.append(
                PreflightFinding(
                    code="surface_contact_missing",
                    severity="error",
                    subject=key,
                    detail=f"Missing actor/bone/surface geometry for surface contact {key}",
                    measured=None,
                    limit=rule.max_distance_m,
                )
            )
            continue
        dist = float(val)
        if max_penetrations is not None:
            pen_depth = max_penetrations.get(key)
            worst_signed = -float(pen_depth) if pen_depth is not None else dist
        else:
            worst_signed = dist
        if worst_signed < rule.min_clearance_m:
            findings.append(
                PreflightFinding(
                    code="surface_contact_penetration",
                    severity="error",
                    subject=key,
                    detail=(
                        f"{rule.actor}:{rule.bone} penetrates {abs(worst_signed):.4f}m into {rule.surface} "
                        f"(min clearance {rule.min_clearance_m:.4f}m)"
                    ),
                    measured=round(worst_signed, 6),
                    limit=rule.min_clearance_m,
                )
            )
        if dist > rule.max_distance_m:
            findings.append(
                PreflightFinding(
                    code="surface_contact_gap",
                    severity="error",
                    subject=key,
                    detail=(
                        f"{rule.actor}:{rule.bone} floats {dist:.4f}m above {rule.surface} "
                        f"(limit {rule.max_distance_m:.4f}m)"
                    ),
                    measured=round(dist, 6),
                    limit=rule.max_distance_m,
                )
            )
    return findings


def evaluate_required_scene_elements(
    stats_by_name: Mapping[str, Mapping[str, Any]],
    elements: Sequence[RequiredSceneElement],
) -> list[PreflightFinding]:
    """Evaluate required scene element frame presence, visible pixels, and cel-guide darkness."""
    findings: list[PreflightFinding] = []
    for elem in elements:
        st = stats_by_name.get(elem.name)
        if not st or not st.get("mesh_found", False):
            findings.append(
                PreflightFinding(
                    code="scene_element_missing",
                    severity="error",
                    subject=elem.name,
                    detail=f"Required scene element {elem.name!r} (pattern {elem.mesh_pattern!r}) not found in scene",
                    measured=0.0,
                    limit=float(elem.min_px),
                )
            )
            continue
        vis_px = int(st.get("visible_px", 0))
        if vis_px < elem.min_px:
            findings.append(
                PreflightFinding(
                    code="scene_element_occluded_or_offscreen",
                    severity="error",
                    subject=elem.name,
                    detail=(
                        f"Required scene element {elem.name!r} has only {vis_px} visible px "
                        f"(minimum {elem.min_px})"
                    ),
                    measured=float(vis_px),
                    limit=float(elem.min_px),
                )
            )
            continue
        dark_frac = st.get("dark_fraction")
        if dark_frac is not None and float(dark_frac) > elem.max_dark_fraction:
            findings.append(
                PreflightFinding(
                    code="scene_element_too_dark",
                    severity="error",
                    subject=elem.name,
                    detail=(
                        f"Required scene element {elem.name!r} is {float(dark_frac):.1%} crushed dark "
                        f"(luma <= {elem.dark_luma}) in cel_guide (limit {elem.max_dark_fraction:.1%})"
                    ),
                    measured=round(float(dark_frac), 4),
                    limit=elem.max_dark_fraction,
                )
            )
    return findings


def evaluate_collisions(
    overlap_counts: Mapping[str, int | None],
    pairs: Sequence[CollisionPair],
) -> list[PreflightFinding]:
    """Evaluate measured BVH polygon overlap counts against collision pair limits."""
    findings: list[PreflightFinding] = []
    for pair in pairs:
        key = collision_key(pair)
        if key not in overlap_counts:
            findings.append(
                PreflightFinding(
                    code="collision_unmeasured",
                    severity="error",
                    subject=key,
                    detail=f"Missing overlap measurement for collision pair {key}",
                    measured=None,
                    limit=float(pair.max_overlaps),
                )
            )
            continue
        raw_count = overlap_counts[key]
        if raw_count is None:
            findings.append(
                PreflightFinding(
                    code="collision_missing",
                    severity="error",
                    subject=key,
                    detail=f"Missing renderable mesh geometry for collision pair {key}",
                    measured=None,
                    limit=float(pair.max_overlaps),
                )
            )
            continue
        count = _require_non_bool_int(raw_count, f"overlap_counts[{key!r}]", minimum=0)
        if count > pair.max_overlaps:
            findings.append(
                PreflightFinding(
                    code="mesh_collision",
                    severity="error",
                    subject=key,
                    detail=(
                        f"{pair.subject_a} and {pair.subject_b} intersect with {count} "
                        f"overlapping polygon pairs (limit {pair.max_overlaps})"
                    ),
                    measured=float(count),
                    limit=float(pair.max_overlaps),
                )
            )
    return findings


def _lazy_import_pil_image() -> Any:
    try:
        from PIL import Image
    except ModuleNotFoundError as exc:
        raise ValueError("Pillow (PIL) is required for prop guide readability checks") from exc
    return Image


def _lazy_import_numpy() -> Any:
    try:
        import numpy as np
    except ModuleNotFoundError as exc:
        raise ValueError("NumPy is required for prop guide readability checks") from exc
    return np


def _load_image_pil(
    Image: Any,
    np: Any,
    cel_path: Path,
    mask_path: Path,
    prop_name: str,
) -> tuple[Any, Any]:
    with Image.open(cel_path) as raw_cel, Image.open(mask_path) as raw_mask:
        cel_img = raw_cel.convert("RGB")
        mask_img = raw_mask.convert("L")
        if cel_img.size != mask_img.size:
            raise ValueError(
                f"cel_guide {cel_img.size} and prop mask {mask_img.size} dimensions differ for {prop_name!r}"
            )
        cel_arr = np.asarray(cel_img, dtype=np.float32)
        mask_arr = np.asarray(mask_img, dtype=np.uint8) > 128
        return cel_arr, mask_arr


def _load_png_bpy(bpy: Any, np: Any, path: Path) -> tuple[tuple[int, int], Any]:
    try:
        img = bpy.data.images.load(str(path), check_existing=False)
    except RuntimeError as exc:
        raise ValueError(f"Failed to load PNG image via Blender: {path}: {exc}") from exc
    try:
        width = int(img.size[0])
        height = int(img.size[1])
        channels = int(img.channels)
        if width <= 0 or height <= 0 or channels <= 0:
            raise ValueError(f"Failed to decode PNG image via Blender: {path}")
        raw_pixels = np.asarray(img.pixels[:], dtype=np.float32)
        expected_len = width * height * channels
        if raw_pixels.size != expected_len:
            raise ValueError(
                f"Unexpected pixel buffer length for {path}: {raw_pixels.size} != {expected_len}"
            )
        arr = raw_pixels.reshape((height, width, channels))
        # Blender Image.pixels is bottom-up; flip vertically to top-down to match PIL.
        arr = np.flipud(arr)
        if channels >= 3:
            rgb = arr[:, :, :3]
        else:
            rgb = np.repeat(arr[:, :, :1], 3, axis=2)
        rgb_u8_float = np.rint(np.clip(rgb, 0.0, 1.0) * 255.0).astype(np.float32)
        return (width, height), rgb_u8_float
    finally:
        bpy.data.images.remove(img)


def _load_image_bpy(
    bpy: Any,
    np: Any,
    cel_path: Path,
    mask_path: Path,
    prop_name: str,
) -> tuple[Any, Any]:
    cel_size, cel_arr = _load_png_bpy(bpy, np, cel_path)
    mask_size, mask_rgb = _load_png_bpy(bpy, np, mask_path)
    if cel_size != mask_size:
        raise ValueError(
            f"cel_guide {cel_size} and prop mask {mask_size} dimensions differ for {prop_name!r}"
        )
    mask_luma = (
        0.299 * mask_rgb[:, :, 0]
        + 0.587 * mask_rgb[:, :, 1]
        + 0.114 * mask_rgb[:, :, 2]
    )
    mask_arr = np.rint(mask_luma).astype(np.uint8) > 128
    return cel_arr, mask_arr


def check_prop_guide_readability(
    cel_guide_path: Path,
    prop_mask_path: Path,
    *,
    prop_name: str,
    max_dark_fraction: float = 0.80,
    dark_luma: int = 28,
    min_visible_px: int = 16,
    min_bbox_fill_ratio: float = 0.15,
) -> tuple[PreflightFinding | None, dict[str, Any]]:
    """Check whether a masked prop remains readable (not occluded, sparse, or crushed black) in cel_guide.png."""
    clean_prop = _require_non_empty_str(prop_name, "prop_name")
    clean_max_dark = _require_finite_float(
        max_dark_fraction, "max_dark_fraction", minimum=0.0, maximum=1.0
    )
    clean_dark_luma = _require_non_bool_int(dark_luma, "dark_luma", minimum=0, maximum=255)
    clean_min_px = _require_non_bool_int(min_visible_px, "min_visible_px", minimum=1)
    clean_min_fill = _require_finite_float(
        min_bbox_fill_ratio, "min_bbox_fill_ratio", minimum=0.0, maximum=1.0
    )

    cel_path = Path(cel_guide_path)
    mask_path = Path(prop_mask_path)
    if not cel_path.is_file() or cel_path.stat().st_size == 0:
        raise ValueError(f"Missing or empty cel guide image: {cel_path}")
    if not mask_path.is_file() or mask_path.stat().st_size == 0:
        raise ValueError(f"Missing or empty prop mask image: {mask_path}")

    np = _lazy_import_numpy()
    try:
        Image = _lazy_import_pil_image()
    except ValueError:
        try:
            import bpy
        except ModuleNotFoundError as exc:
            raise ValueError(
                "Pillow (PIL) or Blender (bpy) is required for prop guide readability checks"
            ) from exc
        cel_arr, mask_arr = _load_image_bpy(bpy, np, cel_path, mask_path, clean_prop)
    else:
        cel_arr, mask_arr = _load_image_pil(Image, np, cel_path, mask_path, clean_prop)

    visible_px = int(mask_arr.sum())
    luma = 0.299 * cel_arr[:, :, 0] + 0.587 * cel_arr[:, :, 1] + 0.114 * cel_arr[:, :, 2]

    if visible_px == 0:
        stats = {
            "prop": clean_prop,
            "visible_px": 0,
            "bbox_fill_ratio": 0.0,
            "dark_px": 0,
            "dark_fraction": 1.0,
            "mean_luma": 0.0,
            "min_visible_px": clean_min_px,
            "min_bbox_fill_ratio": clean_min_fill,
            "dark_luma": clean_dark_luma,
            "max_dark_fraction": clean_max_dark,
        }
        finding = PreflightFinding(
            code="prop_occluded",
            severity="error",
            subject=clean_prop,
            detail=f"Prop {clean_prop!r} has 0 visible pixels in mask (minimum {clean_min_px})",
            measured=0.0,
            limit=float(clean_min_px),
        )
        return finding, stats

    ys, xs = np.nonzero(mask_arr)
    y0, y1 = int(ys.min()), int(ys.max())
    x0, x1 = int(xs.min()), int(xs.max())
    bbox_area = (x1 - x0 + 1) * (y1 - y0 + 1)
    bbox_fill_ratio = float(visible_px) / float(bbox_area)

    masked_luma = luma[mask_arr]
    dark_px = int((masked_luma <= float(clean_dark_luma)).sum())
    dark_fraction = float(dark_px) / float(visible_px)
    mean_luma = float(masked_luma.mean())
    stats = {
        "prop": clean_prop,
        "visible_px": visible_px,
        "bbox_fill_ratio": round(bbox_fill_ratio, 4),
        "dark_px": dark_px,
        "dark_fraction": round(dark_fraction, 4),
        "mean_luma": round(mean_luma, 2),
        "min_visible_px": clean_min_px,
        "min_bbox_fill_ratio": clean_min_fill,
        "dark_luma": clean_dark_luma,
        "max_dark_fraction": clean_max_dark,
    }

    if visible_px < clean_min_px:
        return (
            PreflightFinding(
                code="prop_occluded",
                severity="error",
                subject=clean_prop,
                detail=(
                    f"Prop {clean_prop!r} has only {visible_px} visible mask pixels "
                    f"(minimum {clean_min_px})"
                ),
                measured=float(visible_px),
                limit=float(clean_min_px),
            ),
            stats,
        )

    if bbox_fill_ratio < clean_min_fill:
        return (
            PreflightFinding(
                code="prop_mask_too_sparse",
                severity="error",
                subject=clean_prop,
                detail=(
                    f"Prop {clean_prop!r} mask fills only {bbox_fill_ratio:.1%} of its "
                    f"{x1 - x0 + 1}x{y1 - y0 + 1} bounding box ({visible_px}/{bbox_area} px, "
                    f"minimum {clean_min_fill:.1%})"
                ),
                measured=round(bbox_fill_ratio, 4),
                limit=clean_min_fill,
            ),
            stats,
        )

    if dark_fraction > clean_max_dark:
        return (
            PreflightFinding(
                code="prop_too_dark",
                severity="error",
                subject=clean_prop,
                detail=(
                    f"Prop {clean_prop!r} is {dark_fraction:.1%} crushed dark "
                    f"(luma <= {clean_dark_luma}) in cel_guide (limit {clean_max_dark:.1%})"
                ),
                measured=round(dark_fraction, 4),
                limit=clean_max_dark,
            ),
            stats,
        )

    return None, stats


def build_preflight_report(
    findings: Sequence[PreflightFinding],
    checks: Mapping[str, Any],
) -> PreflightReport:
    """Build a PreflightReport whose passed flag is True iff no error findings exist."""
    finding_tuple = tuple(findings)
    passed = not any(finding.severity == "error" for finding in finding_tuple)
    return PreflightReport(
        passed=passed,
        findings=finding_tuple,
        checks=dict(checks),
    )


def _find_actor_armature(scene: Any, actor: str) -> Any | None:
    candidate: Any | None = None
    for obj in scene.objects:
        if obj.type != "ARMATURE":
            continue
        if match_actor_armature(obj.name, (actor,)) == actor:
            if obj.name == actor:
                return obj
            candidate = obj
    return candidate


def _find_pose_bone(armature: Any, bone_name: str) -> Any | None:
    pb = armature.pose.bones.get(bone_name)
    if pb is not None:
        return pb
    folded = bone_name.casefold()
    for candidate in armature.pose.bones:
        if candidate.name.casefold() == folded:
            return candidate
    return None


def _point_to_segment_distance(point: Any, seg_a: Any, seg_b: Any) -> float:
    ab = seg_b - seg_a
    ab_len_sq = float(ab.length_squared)
    if ab_len_sq <= 1e-12:
        return float((point - seg_a).length)
    t = max(0.0, min(1.0, float((point - seg_a).dot(ab)) / ab_len_sq))
    closest = seg_a + (t * ab)
    return float((point - closest).length)


def run_blender_preflight(
    blend_path: Path,
    spec: PreflightSpec,
    *,
    cel_guide_path: Path | None = None,
    prop_masks: Mapping[str, Path] | None = None,
) -> PreflightReport:
    """Open a .blend scene in Blender and run 3D contact, collision, and readability checks."""
    import bpy
    import bmesh
    from mathutils.bvhtree import BVHTree

    resolved_blend = Path(blend_path).expanduser().resolve()
    if not resolved_blend.is_file() or resolved_blend.stat().st_size == 0:
        raise ValueError(f"Missing or empty blend file: {resolved_blend}")

    bpy.ops.wm.open_mainfile(filepath=str(resolved_blend), load_ui=False, use_scripts=False)
    bpy.context.view_layer.update()
    depsgraph = bpy.context.evaluated_depsgraph_get()
    scene = bpy.context.scene

    render_meshes = [
        obj for obj in scene.objects if obj.type == "MESH" and not obj.hide_render
    ]

    def matching_meshes(substring: str) -> list[Any]:
        return [obj for obj in render_meshes if _matches_object_or_ancestor(obj, (substring,))]

    # 1. Bone-to-prop contact measurements
    measured_distances: dict[str, float | None] = {}
    contact_checks: dict[str, Any] = {}
    for rule in spec.contacts:
        key = contact_key(rule)
        armature = _find_actor_armature(scene, rule.actor)
        if armature is None:
            measured_distances[key] = None
            contact_checks[key] = {
                "distance_m": None,
                "limit_m": rule.max_distance_m,
                "status": "missing_armature",
            }
            continue
        pb = _find_pose_bone(armature, rule.bone)
        if pb is None:
            measured_distances[key] = None
            contact_checks[key] = {
                "distance_m": None,
                "limit_m": rule.max_distance_m,
                "status": "missing_bone",
            }
            continue
        prop_objs = matching_meshes(rule.prop)
        if not prop_objs:
            measured_distances[key] = None
            contact_checks[key] = {
                "distance_m": None,
                "limit_m": rule.max_distance_m,
                "status": "missing_prop",
            }
            continue

        bone_head_w = armature.matrix_world @ pb.head
        bone_tail_w = armature.matrix_world @ pb.tail
        min_dist: float | None = None
        for obj in prop_objs:
            eval_obj = obj.evaluated_get(depsgraph)
            eval_mesh = eval_obj.to_mesh()
            try:
                obj_mw = eval_obj.matrix_world
                for vert in eval_mesh.vertices:
                    wpt = obj_mw @ vert.co
                    dist = _point_to_segment_distance(wpt, bone_head_w, bone_tail_w)
                    if min_dist is None or dist < min_dist:
                        min_dist = dist
            finally:
                eval_obj.to_mesh_clear()

        measured_distances[key] = min_dist
        contact_checks[key] = {
            "distance_m": round(min_dist, 6) if min_dist is not None else None,
            "limit_m": rule.max_distance_m,
            "meshes": [obj.name for obj in prop_objs],
        }

    # 2. World-space BVH polygon overlap measurements
    bvh_cache: dict[str, Any] = {}

    def world_bvh_for(obj: Any) -> Any:
        cached = bvh_cache.get(obj.name)
        if cached is not None:
            return cached
        eval_obj = obj.evaluated_get(depsgraph)
        bm = bmesh.new()
        try:
            bm.from_object(eval_obj, depsgraph)
            bm.transform(eval_obj.matrix_world)
            tree = BVHTree.FromBMesh(bm)
        finally:
            bm.free()
        bvh_cache[obj.name] = tree
        return tree

    overlap_counts: dict[str, int | None] = {}
    collision_checks: dict[str, Any] = {}
    for pair in spec.collisions:
        key = collision_key(pair)
        meshes_a = matching_meshes(pair.subject_a)
        meshes_b = matching_meshes(pair.subject_b)
        if not meshes_a or not meshes_b:
            overlap_counts[key] = None
            collision_checks[key] = {
                "overlaps": None,
                "max_overlaps": pair.max_overlaps,
                "meshes_a": [obj.name for obj in meshes_a],
                "meshes_b": [obj.name for obj in meshes_b],
                "status": "missing_subject",
            }
            continue
        overlaps = 0
        for obj_a in meshes_a:
            tree_a = world_bvh_for(obj_a)
            for obj_b in meshes_b:
                if obj_a == obj_b:
                    continue
                tree_b = world_bvh_for(obj_b)
                overlaps += len(tree_a.overlap(tree_b))
        overlap_counts[key] = overlaps
        collision_checks[key] = {
            "overlaps": overlaps,
            "max_overlaps": pair.max_overlaps,
            "meshes_a": [obj.name for obj in meshes_a],
            "meshes_b": [obj.name for obj in meshes_b],
        }

    findings: list[PreflightFinding] = []
    findings.extend(evaluate_contacts(measured_distances, spec.contacts))

    # 1b. Hand-to-surface signed clearance checks (e.g. table surface under actor hands)
    measured_surf: dict[str, float | None] = {}
    measured_pen: dict[str, float | None] = {}
    surface_checks: dict[str, Any] = {}
    for rule in spec.surface_contacts:
        key = surface_contact_key(rule)
        armature = _find_actor_armature(scene, rule.actor)
        pb = _find_pose_bone(armature, rule.bone) if armature is not None else None
        surf_objs = matching_meshes(rule.surface)
        if armature is None or pb is None or not surf_objs:
            measured_surf[key] = None
            measured_pen[key] = None
            surface_checks[key] = {
                "clearance_m": None,
                "max_penetration_m": None,
                "max_distance_m": rule.max_distance_m,
                "min_clearance_m": rule.min_clearance_m,
                "status": "missing_geometry",
            }
            continue
        pts_w = (armature.matrix_world @ pb.head, armature.matrix_world @ pb.tail)
        # Track nearest contact gap (per point, closest surface) AND deepest penetration separately
        # so an endpoint sitting 1mm above a surface never masks another endpoint sunk inside it.
        per_pt_signed: list[float] = []
        for pt in pts_w:
            pt_best_abs: float | None = None
            for obj in surf_objs:
                tree = world_bvh_for(obj)
                loc, norm, _, dist = tree.find_nearest(pt)
                if loc is None:
                    continue
                delta = pt - loc
                signed = float(dist)
                if norm is not None and float(delta.dot(norm)) < 0.0:
                    signed = -signed
                if pt_best_abs is None or abs(signed) < abs(pt_best_abs):
                    pt_best_abs = signed
            if pt_best_abs is not None:
                per_pt_signed.append(pt_best_abs)
        if per_pt_signed:
            closest_signed = min(per_pt_signed, key=abs)
            min_signed = min(per_pt_signed)
            max_penetration_m = max(0.0, -min_signed)
        else:
            closest_signed = None
            min_signed = None
            max_penetration_m = None
        measured_surf[key] = closest_signed
        measured_pen[key] = max_penetration_m
        surface_checks[key] = {
            "clearance_m": round(closest_signed, 6) if closest_signed is not None else None,
            "min_clearance_m_measured": round(min_signed, 6) if min_signed is not None else None,
            "max_penetration_m": round(max_penetration_m, 6) if max_penetration_m is not None else None,
            "max_distance_m": rule.max_distance_m,
            "min_clearance_m": rule.min_clearance_m,
            "meshes": [obj.name for obj in surf_objs],
        }
    findings.extend(evaluate_surface_contacts(measured_surf, spec.surface_contacts, max_penetrations=measured_pen))
    findings.extend(evaluate_collisions(overlap_counts, spec.collisions))

    # 3b. Required scene elements check (framing, raycast visibility / mask pixels, cel_guide darkness)
    scene_element_stats: dict[str, dict[str, Any]] = {}
    if spec.required_scene_elements:
        from bpy_extras.object_utils import world_to_camera_view
        from mathutils import Vector

        cel_rgb_arr = None
        cel_w = scene.render.resolution_x
        cel_h = scene.render.resolution_y
        if cel_guide_path is not None and Path(cel_guide_path).is_file():
            np = _lazy_import_numpy()
            try:
                Image = _lazy_import_pil_image()
                with Image.open(Path(cel_guide_path)) as raw_cel:
                    c_img = raw_cel.convert("RGB")
                    cel_w, cel_h = c_img.size
                    cel_rgb_arr = np.asarray(c_img, dtype=np.float32)
            except ValueError:
                (cel_w, cel_h), cel_rgb_arr = _load_png_bpy(bpy, np, Path(cel_guide_path))

        cam_obj = scene.camera
        for elem in spec.required_scene_elements:
            matched_objs = matching_meshes(elem.mesh_pattern)
            if not matched_objs:
                scene_element_stats[elem.name] = {"mesh_found": False, "visible_px": 0}
                continue
            matched_set = set(matched_objs)
            # Compute projected screen bbox from evaluated vertices inside camera frustum.
            xs_p: list[float] = []
            ys_p: list[float] = []
            if cam_obj is not None:
                for obj in matched_objs:
                    ev = obj.evaluated_get(depsgraph)
                    em = ev.to_mesh()
                    try:
                        mw = ev.matrix_world
                        for v in em.vertices:
                            ndc = world_to_camera_view(scene, cam_obj, mw @ v.co)
                            if ndc.z > 0.05:
                                xs_p.append(float(ndc.x) * float(cel_w))
                                ys_p.append((1.0 - float(ndc.y)) * float(cel_h))
                    finally:
                        ev.to_mesh_clear()
            if not xs_p or not ys_p or cam_obj is None:
                scene_element_stats[elem.name] = {
                    "mesh_found": True,
                    "visible_px": 0,
                    "dark_fraction": None,
                    "reason": "behind_camera",
                }
                continue
            x0 = max(0, int(math.floor(min(xs_p))))
            x1 = min(cel_w - 1, int(math.ceil(max(xs_p))))
            y0 = max(0, int(math.floor(min(ys_p))))
            y1 = min(cel_h - 1, int(math.ceil(max(ys_p))))
            if x1 <= x0 or y1 <= y0:
                scene_element_stats[elem.name] = {
                    "mesh_found": True,
                    "visible_px": 0,
                    "dark_fraction": None,
                    "reason": "out_of_frame",
                }
                continue

            # Sample a bounded grid of camera rays over the projected bbox to estimate true unoccluded pixels.
            bbox_w = x1 - x0 + 1
            bbox_h = y1 - y0 + 1
            step_x = max(1, bbox_w // 28)
            step_y = max(1, bbox_h // 28)
            frame_corners = cam_obj.data.view_frame(scene=scene)
            cam_mw = cam_obj.matrix_world
            # Blender Camera.view_frame(scene=scene) returns corners in order [TR, BR, BL, TL].
            top_right = cam_mw @ frame_corners[0]
            bot_right = cam_mw @ frame_corners[1]
            bot_left = cam_mw @ frame_corners[2]
            top_left = cam_mw @ frame_corners[3]
            is_ortho = cam_obj.data.type == "ORTHO"
            origin = cam_mw.translation
            ortho_dir = (
                (cam_mw.to_quaternion() @ Vector((0.0, 0.0, -1.0))).normalized()
                if is_ortho
                else None
            )
            total_samples = 0
            hit_samples = 0
            dark_samples = 0
            luma_sum = 0.0
            for py in range(y0, y1 + 1, step_y):
                v = (py + 0.5) / float(cel_h)
                row_l = top_left.lerp(bot_left, v)
                row_r = top_right.lerp(bot_right, v)
                for px in range(x0, x1 + 1, step_x):
                    u = (px + 0.5) / float(cel_w)
                    pt_plane = row_l.lerp(row_r, u)
                    if is_ortho:
                        assert ortho_dir is not None
                        ray_dir = ortho_dir
                        ray_origin = pt_plane - ortho_dir * float((pt_plane - origin).dot(ortho_dir))
                    else:
                        ray_origin = origin
                        ray_dir = (pt_plane - origin).normalized()
                    total_samples += 1
                    hit, _, _, _, hit_obj, _ = scene.ray_cast(depsgraph, ray_origin, ray_dir)
                    if hit and hit_obj in matched_set:
                        hit_samples += 1
                        if cel_rgb_arr is not None:
                            r, g, b = cel_rgb_arr[py, px]
                            lum = 0.299 * float(r) + 0.587 * float(g) + 0.114 * float(b)
                            luma_sum += lum
                            if lum <= float(elem.dark_luma):
                                dark_samples += 1

            est_visible_px = int(round((hit_samples / max(1, total_samples)) * bbox_w * bbox_h))
            dark_frac = (
                round(dark_samples / hit_samples, 4)
                if (cel_rgb_arr is not None and hit_samples > 0)
                else None
            )
            scene_element_stats[elem.name] = {
                "mesh_found": True,
                "meshes": [o.name for o in matched_objs],
                "bbox": [x0, y0, x1 + 1, y1 + 1],
                "samples": total_samples,
                "hit_samples": hit_samples,
                "visible_px": est_visible_px,
                "min_px": elem.min_px,
                "dark_fraction": dark_frac,
                "max_dark_fraction": elem.max_dark_fraction,
                "mean_luma": round(luma_sum / hit_samples, 2) if hit_samples > 0 else None,
            }
        findings.extend(evaluate_required_scene_elements(scene_element_stats, spec.required_scene_elements))

    # 3. Optional cel_guide prop readability check
    readability_checks: dict[str, Any] = {}
    if cel_guide_path is not None and spec.prop_readability:
        mask_map = prop_masks or {}
        folded_masks = {k.casefold(): v for k, v in mask_map.items()}
        for prop_name in spec.prop_readability:
            mask_path = mask_map.get(prop_name) or folded_masks.get(prop_name.casefold())
            if mask_path is None:
                findings.append(
                    PreflightFinding(
                        code="prop_mask_missing",
                        severity="error",
                        subject=prop_name,
                        detail=f"No prop mask path provided for readability check of {prop_name!r}",
                    )
                )
                readability_checks[prop_name] = {"missing_mask": True}
                continue
            finding, stats = check_prop_guide_readability(
                cel_guide_path,
                Path(mask_path),
                prop_name=prop_name,
                max_dark_fraction=spec.max_dark_fraction,
                dark_luma=spec.dark_luma,
                min_visible_px=spec.min_visible_px,
                min_bbox_fill_ratio=spec.min_bbox_fill_ratio,
            )
            if finding is not None:
                findings.append(finding)
            readability_checks[prop_name] = stats
    elif spec.prop_readability:
        readability_checks = {"skipped": True, "reason": "no cel_guide_path"}

    checks = {
        "blend": str(resolved_blend),
        "contacts": contact_checks,
        "surface_contacts": surface_checks,
        "collisions": collision_checks,
        "prop_readability": readability_checks,
        "required_scene_elements": scene_element_stats,
    }
    return build_preflight_report(findings, checks)


def _require_safe_manifest_key(raw: Any, manifest_path: Path) -> str:
    if not isinstance(raw, str) or not raw.strip():
        raise ValueError(f"{manifest_path}: prop_masks keys must be non-empty strings")
    cleaned = raw.strip()
    if (
        "/" in cleaned
        or "\\" in cleaned
        or "\x00" in cleaned
        or cleaned in {".", ".."}
        or ".." in cleaned
        or cleaned.startswith(".")
    ):
        raise ValueError(
            f"{manifest_path}: prop_masks key must be a safe single path segment: {raw!r}"
        )
    return cleaned


def _load_prop_masks_from_manifest(manifest_path: Path) -> dict[str, Path]:
    try:
        data = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ValueError(f"{manifest_path}: {exc}") from exc
    if not isinstance(data, Mapping):
        raise ValueError(f"{manifest_path}: passes manifest must be a JSON object")
    raw_masks = data.get("prop_masks")
    if raw_masks is None:
        return {}
    if not isinstance(raw_masks, Mapping):
        raise ValueError(f"{manifest_path}: prop_masks must be an object")
    base_dir = manifest_path.resolve().parent
    resolved: dict[str, Path] = {}
    seen_keys: set[str] = set()
    for prop, raw_path in raw_masks.items():
        clean_prop = _require_safe_manifest_key(prop, manifest_path)
        folded = clean_prop.casefold()
        if folded in seen_keys:
            raise ValueError(f"{manifest_path}: duplicate key in prop_masks: {clean_prop!r}")
        seen_keys.add(folded)
        if not isinstance(raw_path, str) or not raw_path.strip():
            raise ValueError(f"{manifest_path}: prop_masks[{clean_prop!r}] must be a non-empty path")
        path = Path(raw_path.strip()).expanduser()
        if not path.is_absolute():
            path = base_dir / path
        resolved_path = path.resolve()
        try:
            resolved_path.relative_to(base_dir)
        except ValueError as exc:
            raise ValueError(
                f"{manifest_path}: prop_masks[{clean_prop!r}] escapes {base_dir}: {resolved_path}"
            ) from exc
        resolved[clean_prop] = resolved_path
    return resolved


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


def cli(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--blend", required=True, type=Path, help="Input Blender .blend shot")
    parser.add_argument("--spec", required=True, type=Path, help="PreflightSpec JSON file")
    parser.add_argument("--cel-guide", type=Path, default=None, help="Optional cel_guide.png")
    parser.add_argument(
        "--passes-manifest",
        type=Path,
        default=None,
        help="Optional passes.json manifest to resolve prop_masks automatically",
    )
    parser.add_argument("--out", type=Path, default=None, help="Optional output JSON receipt path")
    args = parser.parse_args(argv)

    try:
        raw_spec = json.loads(args.spec.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ValueError(f"{args.spec}: {exc}") from exc

    spec = validate_preflight_spec(raw_spec)
    prop_masks = (
        _load_prop_masks_from_manifest(args.passes_manifest)
        if args.passes_manifest is not None
        else None
    )
    report = run_blender_preflight(
        args.blend,
        spec,
        cel_guide_path=args.cel_guide,
        prop_masks=prop_masks,
    )
    payload = json.dumps(report.to_dict(), indent=2)
    if args.out is not None:
        _atomic_write_text(args.out, payload + "\n")
    print(payload)
    return 0 if report.passed else 2


if __name__ == "__main__":
    try:
        sys.exit(cli())
    except (ValueError, OSError) as exc:
        sys.exit(f"preflight_scene: {exc}")
