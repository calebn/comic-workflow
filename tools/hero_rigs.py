"""Data-driven MPFB2 hero rig builder, validator, and turnaround renderer."""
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
from typing import Any, Callable, Iterable, Mapping, Sequence
import warnings

STUDIO = Path(__file__).resolve().parents[1]
DEFAULT_MPFB_ASSETS_ROOT = Path.home() / ".cache/comic-workflow/mpfb-assets"
DEFAULT_MPFB_USER_DIR = Path.home() / ".cache/comic-workflow/mpfb-user"

_INCHES_TO_METERS = 0.0254
_ALLOWED_LAYERS = ("base_body", "underlayer", "outerwear", "headgear", "props")
_ATTACHMENT_TYPES = frozenset(
    {
        "blend",
        "cloak",
        "collar",
        "tail",
        "scarf",
        "hat",
        "coat_skirt",
        "earrings",
        "cuffs",
        "harness",
        "bodice_ornaments",
        "archery_carry",
        "billowy_sleeves",
        "hand_and_eye_clasp",
        "brow_scar",
    }
)
_EARRING_SHAPES = frozenset({"coin", "teardrop"})
_EARRING_ANCHORS = frozenset({"offset", "lobe", "tip"})
_SIDES = frozenset({"R", "L"})
_BLENDER_SUFFIX_RE = re.compile(r"\.\d{3,}$")
_ALLOWED_INK_BACKPLATE_KEYS = frozenset(
    {
        "target_mesh",
        "scale",
        "recess_m",
        "lift_m",
        "solid_disc_radius",
        "front_axis",
        "name_suffix",
    }
)
_RACE_KEYS = frozenset({"asian", "caucasian", "african"})
_ALLOWED_MACRO_KEYS = frozenset(
    {
        "gender",
        "age",
        "muscle",
        "weight",
        "proportions",
        "height",
        "cupsize",
        "firmness",
        "asian",
        "caucasian",
        "african",
    }
)


def _require_non_bool_int(
    value: Any,
    label: str,
    *,
    minimum: int | None = None,
    maximum: int | None = None,
) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{label} must be an integer")
    if minimum is not None and value < minimum:
        raise ValueError(f"{label} must be >= {minimum}, got {value}")
    if maximum is not None and value > maximum:
        raise ValueError(f"{label} must be <= {maximum}, got {value}")
    return value


def _require_finite_number(
    value: Any,
    label: str,
    *,
    minimum: float | None = None,
    maximum: float | None = None,
    exclusive_min: float | None = None,
) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{label} must be a finite number")
    number = float(value)
    if not math.isfinite(number):
        raise ValueError(f"{label} must be a finite number")
    if exclusive_min is not None and number <= exclusive_min:
        raise ValueError(f"{label} must be > {exclusive_min}, got {number}")
    if minimum is not None and number < minimum:
        raise ValueError(f"{label} must be >= {minimum}, got {number}")
    if maximum is not None and number > maximum:
        raise ValueError(f"{label} must be <= {maximum}, got {number}")
    return number


def _require_safe_segment(value: Any, label: str) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{label} must be a string, got {type(value).__name__}")
    text = value.strip()
    if not text:
        raise ValueError(f"{label} must be non-empty")
    if "/" in text or "\\" in text or "\x00" in text or text in {".", ".."} or ".." in text:
        raise ValueError(f"{label} must be a safe single path segment: {text!r}")
    return text


def _require_safe_rel_path(value: Any, label: str) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{label} must be a string, got {type(value).__name__}")
    text = value.strip()
    if not text or "\x00" in text or "\\" in text or text.startswith("/"):
        raise ValueError(f"{label} must be a safe relative path: {text!r}")
    parts = text.split("/")
    if any(part in {"", ".", ".."} for part in parts):
        raise ValueError(f"{label} must not contain empty or traversal segments: {text!r}")
    return text


def _require_dict(value: Any, label: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ValueError(f"{label} must be an object")
    return value


def _validate_rgba(value: Any, label: str) -> list[float]:
    if isinstance(value, (str, bytes)) or not isinstance(value, Sequence) or len(value) != 4:
        raise ValueError(f"{label} must be a 4-element [r, g, b, a] list")
    return [
        _require_finite_number(channel, f"{label}[{idx}]", minimum=0.0, maximum=1.0)
        for idx, channel in enumerate(value)
    ]


def _validate_color_rgba(value: Any, label: str) -> list[float]:
    """Validate a 3- or 4-element linear RGB(A) color and normalize to [r, g, b, a]."""
    if (
        isinstance(value, (str, bytes))
        or not isinstance(value, Sequence)
        or len(value) not in (3, 4)
    ):
        raise ValueError(f"{label} must be a 3- or 4-element [r, g, b(, a)] list")
    channels = [
        _require_finite_number(channel, f"{label}[{idx}]", minimum=0.0, maximum=1.0)
        for idx, channel in enumerate(value)
    ]
    if len(channels) == 3:
        channels.append(1.0)
    return channels


def _validate_vec3(value: Any, label: str) -> list[float]:
    if isinstance(value, (str, bytes)) or not isinstance(value, Sequence) or len(value) != 3:
        raise ValueError(f"{label} must be a 3-element [x, y, z] list")
    return [
        _require_finite_number(coord, f"{label}[{idx}]")
        for idx, coord in enumerate(value)
    ]


def _validate_roughness(raw_dict: Mapping[str, Any], label: str, default: float) -> float:
    val = raw_dict.get("roughness")
    if val is None:
        return default
    return _require_finite_number(val, f"{label}.roughness", minimum=0.0, maximum=1.0)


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
        actor = _require_safe_segment(item, "Actor name")
        folded = actor.casefold()
        if folded in seen:
            raise ValueError(f"Duplicate actor name: {actor!r}")
        seen.add(folded)
        actors.append(actor)

    if not actors:
        raise ValueError("At least one actor name is required")
    return actors


def _validate_material_part(
    raw: Any,
    label: str,
    *,
    default_roughness: float,
    require_asset: bool = True,
) -> dict[str, Any]:
    data = _require_dict(raw, label)
    out: dict[str, Any] = {
        "rgba": _validate_rgba(data.get("rgba"), f"{label}.rgba"),
        "roughness": _validate_roughness(data, label, default_roughness),
    }
    if require_asset:
        out["asset"] = _require_safe_segment(data.get("asset"), f"{label}.asset")
    return out


def _default_attachment_layer(att_type: str) -> str:
    if att_type in {"tail", "brow_scar"}:
        return "base_body"
    if att_type == "hat":
        return "headgear"
    if att_type == "cuffs":
        return "underlayer"
    if att_type in {"blend", "earrings", "bodice_ornaments", "archery_carry", "hand_and_eye_clasp"}:
        return "props"
    return "outerwear"


def _validate_layer(raw_val: Any, label: str, default: str) -> str:
    if raw_val is None:
        return default
    if not isinstance(raw_val, str) or raw_val not in _ALLOWED_LAYERS:
        raise ValueError(
            f"{label} must be one of {_ALLOWED_LAYERS}, got {raw_val!r}"
        )
    return raw_val


def _validate_ink_backplate_entry(raw: Any, label: str) -> dict[str, Any]:
    data = _require_dict(raw, label)
    unknown = sorted(set(data) - _ALLOWED_INK_BACKPLATE_KEYS)
    if unknown:
        raise ValueError(f"Unknown key(s) in {label}: {unknown}")

    raw_target = data.get("target_mesh")
    target_mesh: str | None = None
    if raw_target is not None:
        if not isinstance(raw_target, str) or not raw_target.strip() or "\x00" in raw_target:
            raise ValueError(f"{label}.target_mesh must be a non-empty string")
        target_mesh = raw_target.strip()

    scale = _require_finite_number(
        data.get("scale", 1.08),
        f"{label}.scale",
        exclusive_min=1.0,
        maximum=1.5,
    )
    recess_m = _require_finite_number(
        data.get("recess_m", 0.0014),
        f"{label}.recess_m",
        minimum=0.0,
        maximum=0.05,
    )
    lift_m = _require_finite_number(
        data.get("lift_m", 0.0018),
        f"{label}.lift_m",
        minimum=-0.02,
        maximum=0.05,
    )
    raw_disc_radius = data.get("solid_disc_radius")
    solid_disc_radius = (
        0.0
        if raw_disc_radius is None
        else _require_finite_number(
            raw_disc_radius,
            f"{label}.solid_disc_radius",
            minimum=0.0,
            maximum=0.25,
        )
    )
    raw_front_axis = data.get("front_axis")
    if raw_front_axis is None:
        front_axis = [0.0, -1.0, 0.0]
    else:
        vec = _validate_vec3(raw_front_axis, f"{label}.front_axis")
        norm = math.sqrt(sum(c * c for c in vec))
        if norm <= 1e-9:
            raise ValueError(f"{label}.front_axis must be a non-zero 3-element vector")
        front_axis = [c / norm for c in vec]

    raw_suffix = data.get("name_suffix")
    name_suffix = (
        "_InkBackplate"
        if raw_suffix is None
        else _require_safe_segment(raw_suffix, f"{label}.name_suffix")
    )

    out: dict[str, Any] = {
        "scale": scale,
        "recess_m": recess_m,
        "lift_m": lift_m,
        "solid_disc_radius": solid_disc_radius,
        "front_axis": front_axis,
        "name_suffix": name_suffix,
    }
    if target_mesh is not None:
        out["target_mesh"] = target_mesh
    return out


def _validate_ink_backplate_spec(raw: Any, label: str) -> list[dict[str, Any]]:
    if isinstance(raw, dict):
        return [_validate_ink_backplate_entry(raw, label)]
    if isinstance(raw, (str, bytes)) or not isinstance(raw, Sequence) or not raw:
        raise ValueError(f"{label} must be an object or non-empty list of objects")
    return [
        _validate_ink_backplate_entry(item, f"{label}[{idx}]")
        for idx, item in enumerate(raw)
    ]


def _validate_attachment(raw: Any, label: str) -> dict[str, Any]:
    data = _require_dict(raw, label)
    name = _require_safe_segment(data.get("name"), f"{label}.name")
    att_type = data.get("type")
    if not isinstance(att_type, str) or att_type not in _ATTACHMENT_TYPES:
        raise ValueError(
            f"{label}.type must be one of {sorted(_ATTACHMENT_TYPES)}, got {att_type!r}"
        )
    layer = _validate_layer(
        data.get("layer"), f"{label}.layer", _default_attachment_layer(att_type)
    )

    if att_type == "blend":
        raw_path = data.get("blend_path")
        if not isinstance(raw_path, str) or not raw_path.strip() or "\x00" in raw_path:
            raise ValueError(f"{label}.blend_path must be a non-empty path string")
        stripped_path = raw_path.strip()
        if stripped_path.startswith("~") or Path(stripped_path).is_absolute():
            raise ValueError(f"{label}.blend_path must be a relative path: {stripped_path!r}")
        clean_blend_path = _require_safe_rel_path(stripped_path, f"{label}.blend_path")
        if not clean_blend_path.lower().endswith(".blend"):
            raise ValueError(f"{label}.blend_path must have a .blend extension: {clean_blend_path!r}")
        collection = data.get("collection")
        objects = data.get("objects")
        if collection is not None and objects is not None:
            raise ValueError(f"{label}: specify either collection or objects, not both")
        clean_collection: str | None = None
        if collection is not None:
            if not isinstance(collection, str) or not collection.strip() or "\x00" in collection:
                raise ValueError(f"{label}.collection must be a non-empty string")
            clean_collection = collection.strip()
        clean_objects: list[str] | None = None
        if objects is not None:
            if (
                isinstance(objects, (str, bytes))
                or not isinstance(objects, Sequence)
                or not objects
            ):
                raise ValueError(f"{label}.objects must be a non-empty list of object names")
            clean_objects = []
            for idx, obj_name in enumerate(objects):
                if not isinstance(obj_name, str) or not obj_name.strip() or "\x00" in obj_name:
                    raise ValueError(f"{label}.objects[{idx}] must be a non-empty string")
                clean_objects.append(obj_name.strip())

        center_origin = data.get("center_origin", False)
        if not isinstance(center_origin, bool):
            raise ValueError(f"{label}.center_origin must be a boolean")
        smooth_shading = data.get("smooth_shading", False)
        if not isinstance(smooth_shading, bool):
            raise ValueError(f"{label}.smooth_shading must be a boolean")

        bone = _require_safe_segment(data.get("bone", "head"), f"{label}.bone")
        offset = _validate_vec3(data.get("offset", [0.0, 0.0, 0.0]), f"{label}.offset")
        rotation_deg = _validate_vec3(
            data.get("rotation_deg", [0.0, 0.0, 0.0]), f"{label}.rotation_deg"
        )
        raw_scale = data.get("scale", 1.0)
        if isinstance(raw_scale, (int, float)) and not isinstance(raw_scale, bool):
            s = _require_finite_number(raw_scale, f"{label}.scale", exclusive_min=0.0)
            scale = [s, s, s]
        elif (
            not isinstance(raw_scale, (str, bytes))
            and isinstance(raw_scale, Sequence)
            and len(raw_scale) == 3
        ):
            scale = [
                _require_finite_number(v, f"{label}.scale[{i}]", exclusive_min=0.0)
                for i, v in enumerate(raw_scale)
            ]
        else:
            raise ValueError(f"{label}.scale must be a positive number or 3-element vector")

        rgba = _validate_rgba(data["rgba"], f"{label}.rgba") if data.get("rgba") is not None else None
        raw_overrides = data.get("material_overrides")
        if rgba is not None and raw_overrides is not None:
            raise ValueError(
                f"{label}: specify either rgba or material_overrides, not both"
            )
        material_overrides: dict[str, dict[str, Any]] | None = None
        if raw_overrides is not None:
            ov_dict = _require_dict(raw_overrides, f"{label}.material_overrides")
            material_overrides = {}
            seen_folded: set[str] = set()
            for mat_key, mat_val in ov_dict.items():
                if not isinstance(mat_key, str) or not mat_key.strip() or "\x00" in mat_key:
                    raise ValueError(
                        f"{label}.material_overrides keys must be non-empty strings"
                    )
                clean_key = mat_key.strip()
                folded_key = clean_key.casefold()
                if folded_key in seen_folded:
                    raise ValueError(
                        f"{label}.material_overrides has duplicate key: {clean_key!r}"
                    )
                seen_folded.add(folded_key)
                ov_label = f"{label}.material_overrides[{clean_key!r}]"
                ov_entry_raw = _require_dict(mat_val, ov_label)
                ov_entry: dict[str, Any] = {
                    "rgba": _validate_color_rgba(ov_entry_raw.get("rgba"), f"{ov_label}.rgba")
                }
                if ov_entry_raw.get("metallic") is not None:
                    ov_entry["metallic"] = _require_finite_number(
                        ov_entry_raw["metallic"],
                        f"{ov_label}.metallic",
                        minimum=0.0,
                        maximum=1.0,
                    )
                if ov_entry_raw.get("roughness") is not None:
                    ov_entry["roughness"] = _require_finite_number(
                        ov_entry_raw["roughness"],
                        f"{ov_label}.roughness",
                        minimum=0.0,
                        maximum=1.0,
                    )
                material_overrides[clean_key] = ov_entry

        raw_backplate = data.get("ink_backplate")
        ink_backplate = (
            _validate_ink_backplate_spec(raw_backplate, f"{label}.ink_backplate")
            if raw_backplate is not None
            else None
        )

        rigid_cluster: dict[str, Any] | None = None
        raw_rc = data.get("rigid_cluster")
        if raw_rc is not None:
            rc_data = _require_dict(raw_rc, f"{label}.rigid_cluster")
            rc_name = _require_safe_segment(
                rc_data.get("name", f"{name}Cluster"), f"{label}.rigid_cluster.name"
            )
            rc_anchor = rc_data.get("anchor_match")
            if not isinstance(rc_anchor, str) or not rc_anchor.strip() or "\x00" in rc_anchor:
                raise ValueError(f"{label}.rigid_cluster.anchor_match must be a non-empty string")
            rc_side = rc_data.get("anchor_side")
            if rc_side is not None and (not isinstance(rc_side, str) or rc_side not in _SIDES):
                raise ValueError(f"{label}.rigid_cluster.anchor_side must be 'R', 'L', or null")
            raw_members = rc_data.get("members")
            if (
                isinstance(raw_members, (str, bytes))
                or not isinstance(raw_members, Sequence)
                or not raw_members
            ):
                raise ValueError(f"{label}.rigid_cluster.members must be a non-empty list of substrings")
            clean_members: list[str] = []
            for m_idx, m_val in enumerate(raw_members):
                if not isinstance(m_val, str) or not m_val.strip() or "\x00" in m_val:
                    raise ValueError(f"{label}.rigid_cluster.members[{m_idx}] must be a non-empty string")
                clean_members.append(m_val.strip())
            lock_transforms = rc_data.get("lock_transforms", True)
            if not isinstance(lock_transforms, bool):
                raise ValueError(f"{label}.rigid_cluster.lock_transforms must be a boolean")
            rigid_cluster = {
                "name": rc_name,
                "anchor_match": rc_anchor.strip(),
                "anchor_side": rc_side,
                "members": clean_members,
                "lock_transforms": lock_transforms,
            }

        child_tweaks: list[dict[str, Any]] | None = None
        raw_tweaks = data.get("child_tweaks")
        if raw_tweaks is not None:
            if (
                isinstance(raw_tweaks, (str, bytes))
                or not isinstance(raw_tweaks, Sequence)
                or not raw_tweaks
            ):
                raise ValueError(f"{label}.child_tweaks must be a non-empty list of objects")
            child_tweaks = []
            for t_idx, raw_tweak in enumerate(raw_tweaks):
                t_label = f"{label}.child_tweaks[{t_idx}]"
                t_data = _require_dict(raw_tweak, t_label)
                match = t_data.get("match")
                if not isinstance(match, str) or not match.strip() or "\x00" in match:
                    raise ValueError(f"{t_label}.match must be a non-empty string")
                child_tweaks.append(
                    {
                        "match": match.strip(),
                        "rotate_deg": _validate_vec3(
                            t_data.get("rotate_deg", [0.0, 0.0, 0.0]),
                            f"{t_label}.rotate_deg",
                        ),
                        "offset": _validate_vec3(
                            t_data.get("offset", [0.0, 0.0, 0.0]),
                            f"{t_label}.offset",
                        ),
                    }
                )

        out: dict[str, Any] = {
            "name": name,
            "type": "blend",
            "layer": layer,
            "blend_path": clean_blend_path,
            "bone": bone,
            "offset": offset,
            "rotation_deg": rotation_deg,
            "scale": scale,
            "center_origin": center_origin,
            "smooth_shading": smooth_shading,
        }
        if clean_collection is not None:
            out["collection"] = clean_collection
        if clean_objects is not None:
            out["objects"] = clean_objects
        if rgba is not None:
            out["rgba"] = rgba
        if material_overrides is not None:
            out["material_overrides"] = material_overrides
        if child_tweaks is not None:
            out["child_tweaks"] = child_tweaks
        if ink_backplate is not None:
            out["ink_backplate"] = ink_backplate
        if rigid_cluster is not None:
            out["rigid_cluster"] = rigid_cluster
        return out

    if att_type == "earrings":
        bone = _require_safe_segment(data.get("bone", "head"), f"{label}.bone")
        mirror = data.get("mirror", True)
        if not isinstance(mirror, bool):
            raise ValueError(f"{label}.mirror must be a boolean")
        anchor_to_ears = data.get("anchor_to_ears", False)
        if not isinstance(anchor_to_ears, bool):
            raise ValueError(f"{label}.anchor_to_ears must be a boolean")
        raw_drops = data.get("drops")
        if (
            isinstance(raw_drops, (str, bytes))
            or not isinstance(raw_drops, Sequence)
            or not raw_drops
        ):
            raise ValueError(f"{label}.drops must be a non-empty list of drop definitions")
        drops: list[dict[str, Any]] = []
        for idx, d_raw in enumerate(raw_drops):
            d_label = f"{label}.drops[{idx}]"
            d_data = _require_dict(d_raw, d_label)
            anchor = d_data.get("anchor", "offset")
            if not isinstance(anchor, str) or anchor not in _EARRING_ANCHORS:
                raise ValueError(
                    f"{d_label}.anchor must be one of {sorted(_EARRING_ANCHORS)}, got {anchor!r}"
                )
            if anchor != "offset" and not anchor_to_ears:
                raise ValueError(f"{d_label}.anchor={anchor!r} requires anchor_to_ears=True")
            raw_off = d_data.get("offset")
            if anchor_to_ears and anchor != "offset" and raw_off is None:
                offset = [0.0, 0.0, 0.0]
            else:
                offset = _validate_vec3(raw_off, f"{d_label}.offset")
            anchor_shift = _validate_vec3(
                d_data.get("anchor_shift", [0.0, 0.0, 0.0]), f"{d_label}.anchor_shift"
            )
            radius = _require_finite_number(
                d_data.get("radius"),
                f"{d_label}.radius",
                exclusive_min=0.001,
                maximum=0.05,
            )
            raw_thickness = d_data.get("thickness")
            if raw_thickness is None:
                thickness = min(0.02, max(0.0006, radius * 0.35))
            else:
                thickness = _require_finite_number(
                    raw_thickness,
                    f"{d_label}.thickness",
                    exclusive_min=0.0005,
                    maximum=0.02,
                )
            shape = d_data.get("shape")
            if not isinstance(shape, str) or shape not in _EARRING_SHAPES:
                raise ValueError(
                    f"{d_label}.shape must be one of {sorted(_EARRING_SHAPES)}, got {shape!r}"
                )
            rgba = _validate_color_rgba(d_data.get("rgba"), f"{d_label}.rgba")
            raw_metallic = d_data.get("metallic")
            metallic = (
                0.22
                if raw_metallic is None
                else _require_finite_number(
                    raw_metallic, f"{d_label}.metallic", minimum=0.0, maximum=1.0
                )
            )
            roughness = _validate_roughness(d_data, d_label, 0.32)
            raw_hook_length = d_data.get("hook_length")
            hook_length = (
                0.008
                if raw_hook_length is None
                else _require_finite_number(
                    raw_hook_length, f"{d_label}.hook_length", minimum=0.0, maximum=0.04
                )
            )
            raw_hook_rgba = d_data.get("hook_rgba")
            hook_rgba = (
                [0.92, 0.68, 0.16, 1.0]
                if raw_hook_rgba is None
                else _validate_color_rgba(raw_hook_rgba, f"{d_label}.hook_rgba")
            )
            drops.append(
                {
                    "anchor": anchor,
                    "anchor_shift": anchor_shift,
                    "offset": offset,
                    "radius": radius,
                    "thickness": thickness,
                    "shape": shape,
                    "rgba": rgba,
                    "metallic": metallic,
                    "roughness": roughness,
                    "hook_length": hook_length,
                    "hook_rgba": hook_rgba,
                }
            )
        return {
            "name": name,
            "type": "earrings",
            "layer": layer,
            "bone": bone,
            "mirror": mirror,
            "anchor_to_ears": anchor_to_ears,
            "drops": drops,
        }

    if att_type == "cloak":
        hood = data.get("hood", False)
        if not isinstance(hood, bool):
            raise ValueError(f"{label}.hood must be a boolean")
        hood_up = data.get("hood_up", False)
        if not isinstance(hood_up, bool):
            raise ValueError(f"{label}.hood_up must be a boolean")
        if hood_up and not hood:
            raise ValueError(f"{label}.hood_up requires hood=True")
        raw_hood_clearance = data.get("hood_clearance")
        raw_hood_overhang = data.get("hood_overhang")
        if not hood_up:
            if raw_hood_clearance is not None:
                raise ValueError(f"{label}.hood_clearance requires hood_up=True")
            if raw_hood_overhang is not None:
                raise ValueError(f"{label}.hood_overhang requires hood_up=True")
        hood_clearance = (
            None
            if not hood_up
            else (
                0.032
                if raw_hood_clearance is None
                else _require_finite_number(
                    raw_hood_clearance,
                    f"{label}.hood_clearance",
                    minimum=0.015,
                    maximum=0.08,
                )
            )
        )
        hood_overhang = (
            None
            if not hood_up
            else (
                0.035
                if raw_hood_overhang is None
                else _require_finite_number(
                    raw_hood_overhang,
                    f"{label}.hood_overhang",
                    minimum=0.0,
                    maximum=0.09,
                )
            )
        )
        wrap_front = data.get("wrap_front", False)
        if not isinstance(wrap_front, bool):
            raise ValueError(f"{label}.wrap_front must be a boolean")
        raw_yoke_depth = data.get("yoke_depth")
        raw_clasp_rgba = data.get("clasp_rgba")
        raw_shoulder_drop = data.get("shoulder_drop")
        raw_fold_amplitude = data.get("fold_amplitude")
        if not wrap_front:
            if raw_yoke_depth is not None:
                raise ValueError(f"{label}.yoke_depth requires wrap_front=True")
            if raw_clasp_rgba is not None:
                raise ValueError(f"{label}.clasp_rgba requires wrap_front=True")
            if raw_shoulder_drop is not None:
                raise ValueError(f"{label}.shoulder_drop requires wrap_front=True")
            if raw_fold_amplitude is not None:
                raise ValueError(f"{label}.fold_amplitude requires wrap_front=True")
        yoke_depth = (
            0.19
            if raw_yoke_depth is None
            else _require_finite_number(
                raw_yoke_depth, f"{label}.yoke_depth", minimum=0.08, maximum=0.35
            )
        )
        shoulder_drop = (
            0.095
            if raw_shoulder_drop is None
            else _require_finite_number(
                raw_shoulder_drop,
                f"{label}.shoulder_drop",
                exclusive_min=0.0,
                maximum=0.25,
            )
        )
        fold_amplitude = (
            0.016
            if raw_fold_amplitude is None
            else _require_finite_number(
                raw_fold_amplitude,
                f"{label}.fold_amplitude",
                minimum=0.0,
                maximum=0.05,
            )
        )
        clasp_rgba = (
            None
            if raw_clasp_rgba is None
            else _validate_color_rgba(raw_clasp_rgba, f"{label}.clasp_rgba")
        )
        out = {
            "name": name,
            "type": "cloak",
            "layer": layer,
            "bone": _require_safe_segment(data.get("bone", "spine01"), f"{label}.bone"),
            "length": _require_finite_number(
                data.get("length", 1.15), f"{label}.length", minimum=0.3, maximum=1.8
            ),
            "width": _require_finite_number(
                data.get("width", 0.56), f"{label}.width", minimum=0.25, maximum=1.2
            ),
            "collar_height": _require_finite_number(
                data.get("collar_height", 0.05),
                f"{label}.collar_height",
                minimum=0.0,
                maximum=0.2,
            ),
            "hood": hood,
            "hood_up": hood_up,
            "hood_clearance": hood_clearance,
            "hood_overhang": hood_overhang,
            "wrap_front": wrap_front,
            "yoke_depth": yoke_depth,
            "shoulder_drop": shoulder_drop,
            "fold_amplitude": fold_amplitude,
            "clasp_rgba": clasp_rgba,
            "rgba": _validate_rgba(data.get("rgba"), f"{label}.rgba"),
        }
        if data.get("trim_rgba") is not None:
            out["trim_rgba"] = _validate_rgba(data["trim_rgba"], f"{label}.trim_rgba")
        return out

    if att_type == "collar":
        return {
            "name": name,
            "type": "collar",
            "layer": layer,
            "bone": _require_safe_segment(data.get("bone", "neck01"), f"{label}.bone"),
            "height": _require_finite_number(
                data.get("height", 0.11), f"{label}.height", minimum=0.03, maximum=0.22
            ),
            "radius": _require_finite_number(
                data.get("radius", 0.088), f"{label}.radius", minimum=0.05, maximum=0.18
            ),
            "flare": _require_finite_number(
                data.get("flare", 1.32), f"{label}.flare", minimum=1.0, maximum=1.8
            ),
            "rgba": _validate_rgba(data.get("rgba"), f"{label}.rgba"),
        }

    if att_type == "tail":
        base_radius = _require_finite_number(
            data.get("base_radius", 0.024),
            f"{label}.base_radius",
            minimum=0.01,
            maximum=0.06,
        )
        tip_radius = _require_finite_number(
            data.get("tip_radius", 0.006),
            f"{label}.tip_radius",
            minimum=0.002,
            maximum=0.02,
        )
        if base_radius < tip_radius:
            raise ValueError(
                f"{label}: base_radius ({base_radius}) must be >= tip_radius ({tip_radius})"
            )
        return {
            "name": name,
            "type": "tail",
            "layer": layer,
            "bone": _require_safe_segment(data.get("bone", "pelvis"), f"{label}.bone"),
            "length": _require_finite_number(
                data.get("length", 0.95), f"{label}.length", minimum=0.3, maximum=1.6
            ),
            "base_radius": base_radius,
            "tip_radius": tip_radius,
            "rgba": _validate_rgba(data.get("rgba"), f"{label}.rgba"),
        }

    if att_type == "scarf":
        out = {
            "name": name,
            "type": "scarf",
            "layer": layer,
            "bone": _require_safe_segment(data.get("bone", "neck01"), f"{label}.bone"),
            "radius": _require_finite_number(
                data.get("radius", 0.098), f"{label}.radius", minimum=0.06, maximum=0.18
            ),
            "tube_radius": _require_finite_number(
                data.get("tube_radius", 0.028),
                f"{label}.tube_radius",
                minimum=0.012,
                maximum=0.06,
            ),
            "tail_length": _require_finite_number(
                data.get("tail_length", 0.0),
                f"{label}.tail_length",
                minimum=0.0,
                maximum=1.2,
            ),
            "rgba": _validate_rgba(data.get("rgba"), f"{label}.rgba"),
        }
        if data.get("trim_rgba") is not None:
            out["trim_rgba"] = _validate_color_rgba(
                data["trim_rgba"], f"{label}.trim_rgba"
            )
        return out

    if att_type == "cuffs":
        bone = _require_safe_segment(data.get("bone", "lowerarm02"), f"{label}.bone")
        if bone.endswith((".L", ".R")):
            raise ValueError(
                f"{label}.bone must be an unsuffixed base bone like 'lowerarm02' "
                f"(use 'mirror' and 'side' instead): {bone!r}"
            )
        mirror = data.get("mirror", True)
        if not isinstance(mirror, bool):
            raise ValueError(f"{label}.mirror must be a boolean")
        side = data.get("side", "R")
        if not isinstance(side, str) or side not in _SIDES:
            raise ValueError(f"{label}.side must be 'R' or 'L', got {side!r}")
        count = _require_non_bool_int(
            data.get("count", 4), f"{label}.count", minimum=1, maximum=8
        )
        start_frac = _require_finite_number(
            data.get("start_frac", 0.55),
            f"{label}.start_frac",
            minimum=0.0,
            maximum=0.95,
        )
        end_frac = _require_finite_number(
            data.get("end_frac", 0.88),
            f"{label}.end_frac",
            minimum=0.05,
            maximum=1.0,
        )
        if end_frac < start_frac:
            raise ValueError(
                f"{label}: end_frac ({end_frac}) must be >= start_frac ({start_frac})"
            )
        if count > 1 and end_frac <= start_frac:
            raise ValueError(
                f"{label}: end_frac ({end_frac}) must be > start_frac ({start_frac}) when count > 1"
            )
        return {
            "name": name,
            "type": "cuffs",
            "layer": layer,
            "bone": bone,
            "mirror": mirror,
            "side": side,
            "count": count,
            "radius": _require_finite_number(
                data.get("radius", 0.030), f"{label}.radius", minimum=0.015, maximum=0.08
            ),
            "band_width": _require_finite_number(
                data.get("band_width", 0.007),
                f"{label}.band_width",
                minimum=0.003,
                maximum=0.14,
            ),
            "start_frac": start_frac,
            "end_frac": end_frac,
            "rgba": _validate_color_rgba(data.get("rgba"), f"{label}.rgba"),
            "metallic": _require_finite_number(
                data.get("metallic", 0.0),
                f"{label}.metallic",
                minimum=0.0,
                maximum=1.0,
            ),
            "roughness": _validate_roughness(data, label, 0.75),
        }

    if att_type == "harness":
        cross_strap = data.get("cross_strap", True)
        if not isinstance(cross_strap, bool):
            raise ValueError(f"{label}.cross_strap must be a boolean")
        strap_side = data.get("strap_side", "R")
        if not isinstance(strap_side, str) or strap_side not in _SIDES:
            raise ValueError(
                f"{label}.strap_side must be 'R' or 'L', got {strap_side!r}"
            )
        waist_belt = data.get("waist_belt", True)
        if not isinstance(waist_belt, bool):
            raise ValueError(f"{label}.waist_belt must be a boolean")
        pouch_side = data.get("pouch_side", None)
        if pouch_side is not None and (
            not isinstance(pouch_side, str) or pouch_side not in _SIDES
        ):
            raise ValueError(
                f"{label}.pouch_side must be 'R', 'L', or null, got {pouch_side!r}"
            )
        if not cross_strap and not waist_belt and pouch_side is None:
            raise ValueError(
                f"{label}: harness must enable at least one of cross_strap, waist_belt, or pouch_side"
            )
        raw_buckle = data.get("buckle_rgba")
        buckle_rgba = (
            [0.72, 0.50, 0.14, 1.0]
            if raw_buckle is None
            else _validate_color_rgba(raw_buckle, f"{label}.buckle_rgba")
        )
        return {
            "name": name,
            "type": "harness",
            "layer": layer,
            "bone": _require_safe_segment(data.get("bone", "spine01"), f"{label}.bone"),
            "cross_strap": cross_strap,
            "strap_side": strap_side,
            "waist_belt": waist_belt,
            "pouch_side": pouch_side,
            "chest_radius": _require_finite_number(
                data.get("chest_radius", 0.165),
                f"{label}.chest_radius",
                minimum=0.10,
                maximum=0.30,
            ),
            "chest_depth_ratio": _require_finite_number(
                data.get("chest_depth_ratio", 0.86),
                f"{label}.chest_depth_ratio",
                exclusive_min=0.40,
                maximum=1.20,
            ),
            "waist_radius": _require_finite_number(
                data.get("waist_radius", 0.155),
                f"{label}.waist_radius",
                minimum=0.10,
                maximum=0.30,
            ),
            "strap_width": _require_finite_number(
                data.get("strap_width", 0.036),
                f"{label}.strap_width",
                minimum=0.015,
                maximum=0.08,
            ),
            "belt_width": _require_finite_number(
                data.get("belt_width", 0.048),
                f"{label}.belt_width",
                minimum=0.02,
                maximum=0.10,
            ),
            "rgba": _validate_color_rgba(data.get("rgba"), f"{label}.rgba"),
            "buckle_rgba": buckle_rgba,
        }

    if att_type == "bodice_ornaments":
        raw_rows = data.get("rows")
        if (
            isinstance(raw_rows, (str, bytes))
            or not isinstance(raw_rows, Sequence)
            or not raw_rows
        ):
            raise ValueError(f"{label}.rows must be a non-empty list of row definitions")
        rows: list[dict[str, Any]] = []
        for idx, r_raw in enumerate(raw_rows):
            r_label = f"{label}.rows[{idx}]"
            r_data = _require_dict(r_raw, r_label)
            rows.append(
                {
                    "z_offset": _require_finite_number(
                        r_data.get("z_offset"),
                        f"{r_label}.z_offset",
                        minimum=-0.60,
                        maximum=0.30,
                    ),
                    "sag": _require_finite_number(
                        r_data.get("sag", 0.02),
                        f"{r_label}.sag",
                        minimum=0.0,
                        maximum=0.15,
                    ),
                    "y_front": _require_finite_number(
                        r_data.get("y_front", -0.22),
                        f"{r_label}.y_front",
                        minimum=-0.40,
                        maximum=-0.05,
                    ),
                    "x_span": _require_finite_number(
                        r_data.get("x_span", 0.09),
                        f"{r_label}.x_span",
                        minimum=0.02,
                        maximum=0.28,
                    ),
                    "count": _require_non_bool_int(
                        r_data.get("count", 9),
                        f"{r_label}.count",
                        minimum=2,
                        maximum=24,
                    ),
                    "radius": _require_finite_number(
                        r_data.get("radius", 0.008),
                        f"{r_label}.radius",
                        minimum=0.003,
                        maximum=0.025,
                    ),
                    "accent_every": _require_non_bool_int(
                        r_data.get("accent_every", 0),
                        f"{r_label}.accent_every",
                        minimum=0,
                        maximum=12,
                    ),
                }
            )
        raw_accent = data.get("accent_rgba")
        accent_rgba = (
            [0.75, 0.04, 0.06, 1.0]
            if raw_accent is None
            else _validate_color_rgba(raw_accent, f"{label}.accent_rgba")
        )
        return {
            "name": name,
            "type": "bodice_ornaments",
            "layer": layer,
            "bone": _require_safe_segment(data.get("bone", "spine01"), f"{label}.bone"),
            "rows": rows,
            "rgba": _validate_color_rgba(data.get("rgba"), f"{label}.rgba"),
            "accent_rgba": accent_rgba,
            "metallic": _require_finite_number(
                data.get("metallic", 0.22),
                f"{label}.metallic",
                minimum=0.0,
                maximum=1.0,
            ),
            "roughness": _validate_roughness(data, label, 0.28),
        }

    if att_type == "archery_carry":
        side = data.get("side", "L")
        if not isinstance(side, str) or side not in _SIDES:
            raise ValueError(f"{label}.side must be 'R' or 'L', got {side!r}")
        raw_fletch = data.get("fletching_rgba")
        fletching_rgba = (
            [0.78, 0.74, 0.64, 1.0]
            if raw_fletch is None
            else _validate_color_rgba(raw_fletch, f"{label}.fletching_rgba")
        )
        return {
            "name": name,
            "type": "archery_carry",
            "layer": layer,
            "bone": _require_safe_segment(data.get("bone", "spine01"), f"{label}.bone"),
            "side": side,
            "quiver_rgba": _validate_color_rgba(
                data.get("quiver_rgba"), f"{label}.quiver_rgba"
            ),
            "bow_rgba": _validate_color_rgba(data.get("bow_rgba"), f"{label}.bow_rgba"),
            "fletching_rgba": fletching_rgba,
            "quiver_length": _require_finite_number(
                data.get("quiver_length", 0.50),
                f"{label}.quiver_length",
                minimum=0.30,
                maximum=0.75,
            ),
            "bow_length": _require_finite_number(
                data.get("bow_length", 1.18),
                f"{label}.bow_length",
                minimum=0.75,
                maximum=1.55,
            ),
            "cloak_clearance": _require_finite_number(
                data.get("cloak_clearance", 0.028),
                f"{label}.cloak_clearance",
                minimum=0.0,
                maximum=0.25,
            ),
            "side_shift": _require_finite_number(
                data.get("side_shift", 0.0),
                f"{label}.side_shift",
                minimum=-0.15,
                maximum=0.15,
            ),
            "back_shift": _require_finite_number(
                data.get("back_shift", 0.0),
                f"{label}.back_shift",
                minimum=-0.10,
                maximum=0.35,
            ),
        }

    if att_type == "billowy_sleeves":
        mirror = data.get("mirror", True)
        if not isinstance(mirror, bool):
            raise ValueError(f"{label}.mirror must be a boolean")
        side = data.get("side", "R")
        if not isinstance(side, str) or side not in _SIDES:
            raise ValueError(f"{label}.side must be 'R' or 'L', got {side!r}")
        raw_trim = data.get("trim_rgba")
        out = {
            "name": name,
            "type": "billowy_sleeves",
            "layer": layer,
            "bone": _require_safe_segment(data.get("bone", "upperarm01"), f"{label}.bone"),
            "mirror": mirror,
            "side": side,
            "shoulder_radius": _require_finite_number(
                data.get("shoulder_radius", 0.056),
                f"{label}.shoulder_radius",
                minimum=0.025,
                maximum=0.12,
            ),
            "bicep_radius": _require_finite_number(
                data.get("bicep_radius", 0.082),
                f"{label}.bicep_radius",
                minimum=0.035,
                maximum=0.16,
            ),
            "elbow_radius": _require_finite_number(
                data.get("elbow_radius", 0.076),
                f"{label}.elbow_radius",
                minimum=0.03,
                maximum=0.14,
            ),
            "wrist_radius": _require_finite_number(
                data.get("wrist_radius", 0.038),
                f"{label}.wrist_radius",
                minimum=0.02,
                maximum=0.09,
            ),
            "fold_amp": _require_finite_number(
                data.get("fold_amp", 0.007),
                f"{label}.fold_amp",
                minimum=0.0,
                maximum=0.025,
            ),
            "rgba": _validate_color_rgba(data.get("rgba"), f"{label}.rgba"),
            "roughness": _validate_roughness(data, label, 0.88),
        }
        if raw_trim is not None:
            out["trim_rgba"] = _validate_color_rgba(raw_trim, f"{label}.trim_rgba")
        return out

    if att_type == "hand_and_eye_clasp":
        mirror_thumb = data.get("mirror_thumb", False)
        if not isinstance(mirror_thumb, bool):
            raise ValueError(f"{label}.mirror_thumb must be a boolean")
        raw_bp = data.get("ink_backplate")
        ink_backplate = (
            _validate_ink_backplate_spec(raw_bp, f"{label}.ink_backplate")
            if raw_bp is not None
            else None
        )
        out = {
            "name": name,
            "type": "hand_and_eye_clasp",
            "layer": layer,
            "bone": _require_safe_segment(data.get("bone", "spine01"), f"{label}.bone"),
            "offset": _validate_vec3(data.get("offset", [0.0, -0.22, 0.14]), f"{label}.offset"),
            "rotation_deg": _validate_vec3(
                data.get("rotation_deg", [0.0, 0.0, 0.0]), f"{label}.rotation_deg"
            ),
            "scale": _require_finite_number(
                data.get("scale", 1.15), f"{label}.scale", exclusive_min=0.0, maximum=10.0
            ),
            "mirror_thumb": mirror_thumb,
        }
        if ink_backplate is not None:
            out["ink_backplate"] = ink_backplate
        return out

    if att_type == "brow_scar":
        side = data.get("side", "R")
        if not isinstance(side, str) or side not in _SIDES:
            raise ValueError(f"{label}.side must be 'R' or 'L', got {side!r}")
        include_cheek_cuts = data.get("include_cheek_cuts", True)
        if not isinstance(include_cheek_cuts, bool):
            raise ValueError(f"{label}.include_cheek_cuts must be a boolean")
        return {
            "name": name,
            "type": "brow_scar",
            "layer": layer,
            "bone": _require_safe_segment(data.get("bone", "head"), f"{label}.bone"),
            "side": side,
            "rgba": _validate_color_rgba(
                data.get("rgba", [0.44, 0.36, 0.32, 1.0]), f"{label}.rgba"
            ),
            "roughness": _validate_roughness(data, label, 0.88),
            "scale": _require_finite_number(
                data.get("scale", 1.0), f"{label}.scale", exclusive_min=0.2, maximum=3.0
            ),
            "include_cheek_cuts": include_cheek_cuts,
        }

    if att_type == "coat_skirt":
        return {
            "name": name,
            "type": "coat_skirt",
            "layer": layer,
            "bone": _require_safe_segment(data.get("bone", "spine05"), f"{label}.bone"),
            "length": _require_finite_number(
                data.get("length", 0.78), f"{label}.length", minimum=0.25, maximum=1.3
            ),
            "waist_radius": _require_finite_number(
                data.get("waist_radius", 0.185),
                f"{label}.waist_radius",
                minimum=0.10,
                maximum=0.35,
            ),
            "hem_flare": _require_finite_number(
                data.get("hem_flare", 1.55),
                f"{label}.hem_flare",
                minimum=1.0,
                maximum=2.2,
            ),
            "front_gap_deg": _require_finite_number(
                data.get("front_gap_deg", 36.0),
                f"{label}.front_gap_deg",
                minimum=10.0,
                maximum=120.0,
            ),
            "rgba": _validate_rgba(data.get("rgba"), f"{label}.rgba"),
        }

    # att_type == "hat"
    brim_radius = _require_finite_number(
        data.get("brim_radius", 0.22), f"{label}.brim_radius", minimum=0.12, maximum=0.35
    )
    crown_radius = _require_finite_number(
        data.get("crown_radius", 0.108),
        f"{label}.crown_radius",
        minimum=0.07,
        maximum=0.16,
    )
    if brim_radius < crown_radius:
        raise ValueError(
            f"{label}: brim_radius ({brim_radius}) must be >= crown_radius ({crown_radius})"
        )
    return {
        "name": name,
        "type": "hat",
        "layer": layer,
        "bone": _require_safe_segment(data.get("bone", "head"), f"{label}.bone"),
        "brim_radius": brim_radius,
        "crown_radius": crown_radius,
        "crown_height": _require_finite_number(
            data.get("crown_height", 0.115),
            f"{label}.crown_height",
            minimum=0.05,
            maximum=0.24,
        ),
        "offset": _validate_vec3(data.get("offset", [0.0, 0.0, 0.0]), f"{label}.offset"),
        "rgba": _validate_rgba(data.get("rgba"), f"{label}.rgba"),
    }


def _validate_hero(actor: str, raw: Any) -> dict[str, Any]:
    label = f"heroes.{actor}"
    data = _require_dict(raw, label)

    has_inches = data.get("height_inches") is not None
    has_meters = data.get("height_meters") is not None
    if has_inches and has_meters:
        raise ValueError(f"{label}: specify either height_inches or height_meters, not both")
    if not has_inches and not has_meters:
        raise ValueError(f"{label}: height_inches or height_meters is required")

    if has_inches:
        inches = _require_finite_number(
            data["height_inches"], f"{label}.height_inches", minimum=12.0, maximum=120.0
        )
        height_meters = round(inches * _INCHES_TO_METERS, 6)
    else:
        height_meters = _require_finite_number(
            data["height_meters"], f"{label}.height_meters", minimum=0.3, maximum=3.0
        )

    macro_raw = _require_dict(data.get("macro"), f"{label}.macro")
    macro: dict[str, float] = {}
    for k, v in macro_raw.items():
        if not isinstance(k, str) or not k.strip():
            raise ValueError(f"{label}.macro keys must be non-empty strings")
        clean_k = k.strip()
        if clean_k not in _ALLOWED_MACRO_KEYS:
            raise ValueError(
                f"{label}.macro key {clean_k!r} is not allowed; expected one of {sorted(_ALLOWED_MACRO_KEYS)}"
            )
        macro[clean_k] = _require_finite_number(
            v, f"{label}.macro.{clean_k}", minimum=0.0, maximum=1.0
        )

    targets: dict[str, float] = {}
    if data.get("targets") is not None:
        targets_raw = _require_dict(data["targets"], f"{label}.targets")
        for k, v in targets_raw.items():
            clean_target = _require_safe_rel_path(k, f"{label}.targets key")
            targets[clean_target] = _require_finite_number(
                v, f"{label}.targets.{clean_target}", minimum=-2.0, maximum=2.0
            )

    skin = _validate_material_part(
        data.get("skin"), f"{label}.skin", default_roughness=0.72, require_asset=False
    )
    eyes = _validate_material_part(
        data.get("eyes"), f"{label}.eyes", default_roughness=0.15
    )
    eyebrows = _validate_material_part(
        data.get("eyebrows"), f"{label}.eyebrows", default_roughness=0.85
    )
    eyelashes = (
        _validate_material_part(
            data["eyelashes"], f"{label}.eyelashes", default_roughness=0.85
        )
        if data.get("eyelashes") is not None
        else None
    )
    hair = (
        _validate_material_part(data["hair"], f"{label}.hair", default_roughness=0.82)
        if data.get("hair") is not None
        else None
    )
    if hair is not None:
        tuck_ears = data["hair"].get("tuck_ears", False)
        if not isinstance(tuck_ears, bool):
            raise ValueError(f"{label}.hair.tuck_ears must be a boolean")
        hair["tuck_ears"] = tuck_ears
        sweep_back = data["hair"].get("sweep_back", False)
        if not isinstance(sweep_back, bool):
            raise ValueError(f"{label}.hair.sweep_back must be a boolean")
        hair["sweep_back"] = sweep_back
        raw_tuck_crown = data["hair"].get("tuck_under_hat", False)
        if not isinstance(raw_tuck_crown, bool):
            raise ValueError(f"{label}.hair.tuck_under_hat must be a boolean")
        hair["tuck_under_hat"] = raw_tuck_crown

    clothes: list[dict[str, Any]] = []
    if data.get("clothes") is not None:
        raw_clothes = data["clothes"]
        if isinstance(raw_clothes, (str, bytes)) or not isinstance(raw_clothes, Sequence):
            raise ValueError(f"{label}.clothes must be a list")
        for idx, item in enumerate(raw_clothes):
            c_label = f"{label}.clothes[{idx}]"
            c_data = _require_dict(item, c_label)
            entry = _validate_material_part(
                c_data, c_label, default_roughness=0.85, require_asset=True
            )
            entry["displace"] = _require_finite_number(
                c_data.get("displace", 0.0),
                f"{c_label}.displace",
                minimum=-0.1,
                maximum=0.1,
            )
            entry["subdiv"] = _require_non_bool_int(
                c_data.get("subdiv", 1),
                f"{c_label}.subdiv",
                minimum=0,
                maximum=2,
            )
            entry["layer"] = _validate_layer(
                c_data.get("layer"), f"{c_label}.layer", "underlayer"
            )
            tint_texture = c_data.get("tint_texture", False)
            if not isinstance(tint_texture, bool):
                raise ValueError(f"{c_label}.tint_texture must be a boolean")
            entry["tint_texture"] = tint_texture
            raw_round_beard = c_data.get("round_beard")
            if raw_round_beard is not None:
                rb = _require_dict(raw_round_beard, f"{c_label}.round_beard")
                entry["round_beard"] = {
                    "lower_width_scale": _require_finite_number(
                        rb.get("lower_width_scale", 1.28),
                        f"{c_label}.round_beard.lower_width_scale",
                        minimum=1.0,
                        maximum=2.0,
                    ),
                    "chin_lift_m": _require_finite_number(
                        rb.get("chin_lift_m", 0.014),
                        f"{c_label}.round_beard.chin_lift_m",
                        minimum=0.0,
                        maximum=0.08,
                    ),
                    "lower_fraction": _require_finite_number(
                        rb.get("lower_fraction", 0.65),
                        f"{c_label}.round_beard.lower_fraction",
                        exclusive_min=0.0,
                        maximum=1.0,
                    ),
                }
            clothes.append(entry)

    attachments: list[dict[str, Any]] = []
    if data.get("attachments") is not None:
        raw_atts = data["attachments"]
        if isinstance(raw_atts, (str, bytes)) or not isinstance(raw_atts, Sequence):
            raise ValueError(f"{label}.attachments must be a list")
        seen_names: set[str] = set()
        for idx, item in enumerate(raw_atts):
            att = _validate_attachment(item, f"{label}.attachments[{idx}]")
            folded = att["name"].casefold()
            if folded in seen_names:
                raise ValueError(f"{label}.attachments has duplicate name: {att['name']!r}")
            seen_names.add(folded)
            attachments.append(att)

    return {
        "height_meters": height_meters,
        "macro": macro,
        "targets": targets,
        "skin": skin,
        "eyes": eyes,
        "eyebrows": eyebrows,
        "eyelashes": eyelashes,
        "hair": hair,
        "clothes": clothes,
        "attachments": attachments,
    }


def validate_hero_spec(raw: dict[str, Any]) -> dict[str, Any]:
    """Validate and normalize a hero rig specification dictionary."""
    data = _require_dict(raw, "spec")
    sv = _require_non_bool_int(data.get("schema_version"), "schema_version", minimum=1)
    if sv != 1:
        raise ValueError(f"Unsupported schema_version: {sv} (expected 1)")

    heroes_raw = _require_dict(data.get("heroes"), "heroes")
    if not heroes_raw:
        raise ValueError("heroes must be a non-empty mapping")

    validate_actors(list(heroes_raw.keys()))
    heroes: dict[str, dict[str, Any]] = {}
    for actor_key, hero_raw in heroes_raw.items():
        actor = _require_safe_segment(actor_key, "Actor name")
        heroes[actor] = _validate_hero(actor, hero_raw)

    return {
        "schema_version": 1,
        "heroes": heroes,
    }


def resolve_mpfb_data(
    mpfb_data: Path | None = None,
    env: Mapping[str, str] | None = None,
) -> Path:
    """Resolve the MPFB2 unpacked asset data directory."""
    if mpfb_data is not None:
        return Path(mpfb_data).expanduser().resolve()
    environ = os.environ if env is None else env
    direct = environ.get("COMIC_MPFB_ASSETS_DIR", "").strip()
    if direct:
        candidate = Path(direct).expanduser().resolve()
        if (candidate / "data").is_dir() and not (candidate / "eyes").is_dir():
            return candidate / "data"
        return candidate
    root_override = environ.get("COMIC_MPFB_ASSETS", "").strip()
    if root_override:
        return Path(root_override).expanduser().resolve() / "data"
    return (DEFAULT_MPFB_ASSETS_ROOT / "data").resolve()


def resolve_mpfb_scripts(studio: Path | None = None) -> Path:
    """Resolve the studio .mpfb/scripts directory containing the MPFB2 addon."""
    root = STUDIO if studio is None else Path(studio).expanduser().resolve()
    return root / ".mpfb/scripts"


def _ensure_within_root(path: Path, root: Path, label: str) -> Path:
    resolved = path.resolve()
    try:
        resolved.relative_to(root)
    except ValueError as exc:
        raise ValueError(f"{label} escapes {root}: {path}") from exc
    return resolved


def _strip_target_suffix(filename: str) -> str:
    lowered = filename.lower()
    if lowered.endswith(".target.gz"):
        return filename[: -len(".target.gz")]
    if lowered.endswith(".target"):
        return filename[: -len(".target")]
    return Path(filename).stem


def find_mhclo(mpfb_data: Path, category: str, stem: str) -> Path:
    """Locate `<stem>.mhclo` under `mpfb_data / category` without path traversal or symlink escape."""
    clean_category = _require_safe_segment(category, "category")
    clean_stem = _require_safe_segment(stem, "stem")
    mpfb_root = Path(mpfb_data).expanduser().resolve()
    raw_category_dir = mpfb_root / clean_category
    category_dir = _ensure_within_root(raw_category_dir, mpfb_root, f"category {clean_category!r}")
    if not category_dir.is_dir():
        raise FileNotFoundError(f"Missing MPFB2 asset category directory: {category_dir}")

    direct = category_dir / clean_stem / f"{clean_stem}.mhclo"
    if direct.is_file():
        return _ensure_within_root(direct, category_dir, f"mhclo {clean_stem!r}")

    matches = sorted(category_dir.rglob(f"{clean_stem}.mhclo"))
    for candidate in matches:
        resolved = _ensure_within_root(candidate, category_dir, f"mhclo {clean_stem!r}")
        if resolved.is_file():
            return resolved
    raise FileNotFoundError(f"Missing {clean_category}/{clean_stem}.mhclo under {mpfb_data}")


def find_target(
    mpfb_data: Path,
    target_name: str,
    builtin_lookup: Callable[[str], str | Path | None] | None = None,
) -> Path | None:
    """Locate a `.target` or `.target.gz` in `mpfb_data/targets` or via exact builtin_lookup."""
    clean_name = _require_safe_rel_path(target_name, "target_name")
    mpfb_root = Path(mpfb_data).expanduser().resolve()
    raw_targets_dir = mpfb_root / "targets"
    targets_dir = raw_targets_dir.resolve()
    if raw_targets_dir.exists() or raw_targets_dir.is_symlink():
        _ensure_within_root(raw_targets_dir, mpfb_root, "targets directory")

    is_qualified = "/" in clean_name
    expected_stem = Path(clean_name).name.casefold()

    if targets_dir.is_dir():
        for suffix in (".target", ".target.gz"):
            direct = _ensure_within_root(
                targets_dir / f"{clean_name}{suffix}",
                targets_dir,
                f"target {target_name!r}",
            )
            if direct.is_file():
                return direct

        if not is_qualified:
            for suffix in (".target", ".target.gz"):
                for match in sorted(targets_dir.rglob(f"{clean_name}{suffix}")):
                    resolved = _ensure_within_root(
                        match, targets_dir, f"target {target_name!r}"
                    )
                    if resolved.is_file():
                        return resolved

    if builtin_lookup is not None:
        lookup_names = (clean_name, Path(clean_name).name) if is_qualified else (clean_name,)
        expected_parent = Path(clean_name).parent.name.casefold() if is_qualified else None
        for candidate_name in lookup_names:
            resolved = builtin_lookup(candidate_name)
            if not resolved:
                continue
            candidate = Path(resolved)
            if not candidate.is_file():
                continue
            if _strip_target_suffix(candidate.name).casefold() != expected_stem:
                continue
            if expected_parent is not None and candidate.parent.name.casefold() != expected_parent:
                continue
            return candidate
    return None


def sha256_file(path: Path) -> str:
    """Compute the lowercase SHA-256 hex digest of a non-empty file."""
    if not path.is_file() or path.stat().st_size == 0:
        raise ValueError(f"Missing or empty artifact file: {path}")
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while True:
            chunk = handle.read(1024 * 1024)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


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


def init_mpfb_headless(
    studio: Path | None = None,
    user_cache_dir: Path | None = None,
) -> None:
    """Configure writable user cache, register .mpfb/scripts/addons, and enable mpfb."""
    import bpy

    scripts_dir = resolve_mpfb_scripts(studio)
    addons_dir = scripts_dir / "addons"
    if not (addons_dir / "mpfb" / "__init__.py").is_file():
        raise FileNotFoundError(f"MPFB2 addon not found under {addons_dir}")
    if str(addons_dir) not in sys.path:
        sys.path.insert(0, str(addons_dir))

    cache_root = (
        DEFAULT_MPFB_USER_DIR
        if user_cache_dir is None
        else Path(user_cache_dir).expanduser().resolve()
    )
    (cache_root / "mpfb").mkdir(parents=True, exist_ok=True)

    def _extension_path_user(pkg: str, path: str = "", create: bool = False) -> str:
        target = cache_root / pkg
        if path:
            target = target / path
        if create:
            target.mkdir(parents=True, exist_ok=True)
        return str(target)

    bpy.utils.extension_path_user = _extension_path_user
    if "mpfb" not in bpy.context.preferences.addons:
        bpy.ops.preferences.addon_enable(module="mpfb")


def _resolve_rig_bone(rig: Any, bone_name: str) -> str:
    bones = rig.data.bones
    if bone_name in bones:
        return bone_name
    # MPFB2's "default" rig uses "root" (head at sacrum, tail at joint-pelvis) or "spine05"
    # rather than a bone literally named "pelvis".
    if bone_name == "pelvis":
        for fallback in ("root", "spine05"):
            if fallback in bones:
                return fallback
    raise ValueError(f"Bone {bone_name!r} does not exist on armature {rig.name!r}")


def _make_pbr_material(
    name: str,
    rgba: Sequence[float],
    *,
    metallic: float = 0.0,
    roughness: float = 0.5,
    specular_ior: float | None = None,
) -> Any:
    import bpy

    mat = bpy.data.materials.new(name)
    if getattr(mat, "node_tree", None) is None and not getattr(mat, "use_nodes", False):
        mat.use_nodes = True
    rgba_4 = (
        float(rgba[0]),
        float(rgba[1]),
        float(rgba[2]),
        float(rgba[3]) if len(rgba) == 4 else 1.0,
    )
    if hasattr(mat, "diffuse_color"):
        mat.diffuse_color = rgba_4
    nt = getattr(mat, "node_tree", None)
    bsdf = nt.nodes.get("Principled BSDF") if nt is not None else None
    if bsdf is not None:
        bsdf.inputs["Base Color"].default_value = rgba_4
        if "Metallic" in bsdf.inputs:
            bsdf.inputs["Metallic"].default_value = float(metallic)
        bsdf.inputs["Roughness"].default_value = float(roughness)
        if "Alpha" in bsdf.inputs:
            bsdf.inputs["Alpha"].default_value = rgba_4[3]
        if specular_ior is not None and "Specular IOR Level" in bsdf.inputs:
            bsdf.inputs["Specular IOR Level"].default_value = float(specular_ior)
    return mat


def _make_matte_material(
    name: str,
    rgba: Sequence[float],
    roughness: float,
) -> Any:
    return _make_pbr_material(
        name,
        rgba,
        metallic=0.0,
        roughness=roughness,
        specular_ior=0.15,
    )


def _set_matte_material(
    obj: Any,
    name: str,
    rgba: Sequence[float],
    roughness: float,
) -> Any:
    mat = _make_matte_material(name, rgba, roughness)
    obj.data.materials.clear()
    obj.data.materials.append(mat)
    return mat


def _find_mix_socket(sockets: Any, name: str, socket_type: str) -> Any:
    for sock in sockets:
        if getattr(sock, "name", None) == name and getattr(sock, "type", None) == socket_type:
            return sock
    for sock in sockets:
        if getattr(sock, "name", None) == name and getattr(sock, "enabled", True):
            return sock
    return sockets[name]


def _find_upstream_tex_image(nt: Any, start_node: Any) -> Any:
    links = getattr(nt, "links", None) or []
    queue = [start_node]
    visited: set[int] = set()
    while queue:
        node = queue.pop(0)
        if node is None or id(node) in visited:
            continue
        visited.add(id(node))
        if (
            getattr(node, "type", None) == "TEX_IMAGE"
            or getattr(node, "bl_idname", None) == "ShaderNodeTexImage"
        ):
            if getattr(node, "image", None) is not None:
                return node
            continue
        for lk in links:
            if getattr(lk, "to_node", None) == node:
                queue.append(getattr(lk, "from_node", None))
    return None


def _find_principled_bsdf(nodes: Any) -> Any:
    bsdf = next(
        (
            n
            for n in nodes
            if getattr(n, "bl_idname", None) == "ShaderNodeBsdfPrincipled"
            or getattr(n, "type", None) == "BSDF_PRINCIPLED"
        ),
        None,
    )
    if bsdf is None and hasattr(nodes, "get"):
        bsdf = nodes.get("Principled BSDF")
    return bsdf


def _find_base_color_tex_link(nt: Any, links: Any, base_in: Any) -> tuple[list[Any], Any]:
    existing_links = [lk for lk in list(links) if getattr(lk, "to_socket", None) == base_in]
    for lk in existing_links:
        if _find_upstream_tex_image(nt, getattr(lk, "from_node", None)) is not None:
            return existing_links, getattr(lk, "from_socket", None)
    return existing_links, None


def _tint_existing_material_textures(
    obj: Any,
    name: str,
    rgba: Sequence[float],
    roughness: float,
) -> bool:
    """Multiply-tint existing MHMAT image textures with rgba while preserving normal/alpha links."""
    data = getattr(obj, "data", None)
    materials = list(getattr(data, "materials", None) or [])
    if not materials:
        return False

    rgba_4 = (
        float(rgba[0]),
        float(rgba[1]),
        float(rgba[2]),
        float(rgba[3]) if len(rgba) == 4 else 1.0,
    )
    tinted_any = False

    for idx, mat in enumerate(materials):
        if mat is None:
            continue
        nt = getattr(mat, "node_tree", None)
        if nt is None:
            continue
        nodes = getattr(nt, "nodes", None) or []
        links = getattr(nt, "links", None)
        if links is None:
            continue

        bsdf = _find_principled_bsdf(nodes)
        if bsdf is None:
            continue
        bsdf_inputs = getattr(bsdf, "inputs", None)
        if bsdf_inputs is None or "Base Color" not in bsdf_inputs:
            continue
        base_in = bsdf_inputs["Base Color"]
        existing_links, src_socket = _find_base_color_tex_link(nt, links, base_in)
        if src_socket is None:
            continue

        if getattr(mat, "users", 1) > 1 and hasattr(mat, "copy"):
            mat = mat.copy()
            data.materials[idx] = mat
            nt = mat.node_tree
            nodes = nt.nodes
            links = nt.links
            bsdf = _find_principled_bsdf(nodes)
            if bsdf is None:
                continue
            bsdf_inputs = getattr(bsdf, "inputs", None)
            if bsdf_inputs is None or "Base Color" not in bsdf_inputs:
                continue
            base_in = bsdf_inputs["Base Color"]
            existing_links, src_socket = _find_base_color_tex_link(nt, links, base_in)
            if src_socket is None:
                continue

        for lk in existing_links:
            links.remove(lk)

        mix = nodes.new("ShaderNodeMix")
        mix.data_type = "RGBA"
        mix.blend_type = "MULTIPLY"
        _find_mix_socket(mix.inputs, "Factor", "VALUE").default_value = 1.0
        _find_mix_socket(mix.inputs, "B", "RGBA").default_value = rgba_4
        a_sock = _find_mix_socket(mix.inputs, "A", "RGBA")
        res_sock = _find_mix_socket(mix.outputs, "Result", "RGBA")
        links.new(src_socket, a_sock)
        links.new(res_sock, base_in)

        if "Roughness" in bsdf_inputs:
            bsdf_inputs["Roughness"].default_value = float(roughness)
        if "Specular IOR Level" in bsdf_inputs:
            bsdf_inputs["Specular IOR Level"].default_value = 0.25

        mat.name = name if len(materials) == 1 else f"{name}_{idx}"
        if hasattr(mat, "diffuse_color"):
            mat.diffuse_color = rgba_4
        tinted_any = True

    return tinted_any


def _make_eye_material(
    name: str,
    iris_rgba: Sequence[float],
    roughness: float = 0.08,
    has_cornea_dome: bool = True,
) -> Any:
    """Build a UV-mapped sclera/iris/pupil/cornea shader for MPFB2 eyes."""
    import bpy

    mat = bpy.data.materials.new(name)
    if not getattr(mat, "use_nodes", False):
        mat.use_nodes = True
    nt = mat.node_tree
    nt.nodes.clear()

    out = nt.nodes.new("ShaderNodeOutputMaterial")
    tex = nt.nodes.new("ShaderNodeTexCoord")

    # Radial UV distance from left (0.2929, 0.3053) and right (0.7060, 0.7065) iris centers
    dist_l = nt.nodes.new("ShaderNodeVectorMath")
    dist_l.operation = "DISTANCE"
    dist_l.inputs[1].default_value = (0.2929, 0.3053, 0.0)
    nt.links.new(tex.outputs["UV"], dist_l.inputs[0])

    dist_r = nt.nodes.new("ShaderNodeVectorMath")
    dist_r.operation = "DISTANCE"
    dist_r.inputs[1].default_value = (0.7060, 0.7065, 0.0)
    nt.links.new(tex.outputs["UV"], dist_r.inputs[0])

    dist_min = nt.nodes.new("ShaderNodeMath")
    dist_min.operation = "MINIMUM"
    nt.links.new(dist_l.outputs["Value"], dist_min.inputs[0])
    nt.links.new(dist_r.outputs["Value"], dist_min.inputs[1])

    map_r = nt.nodes.new("ShaderNodeMapRange")
    map_r.clamp = True
    map_r.inputs["From Min"].default_value = 0.0
    map_r.inputs["From Max"].default_value = 0.15
    map_r.inputs["To Min"].default_value = 0.0
    map_r.inputs["To Max"].default_value = 1.0
    nt.links.new(dist_min.outputs["Value"], map_r.inputs["Value"])

    r, g, b = (max(0.0, min(1.0, float(iris_rgba[i]))) for i in range(3))
    rough = max(0.0, min(1.0, float(roughness)))
    pupil_col = (0.01, 0.01, 0.01, 1.0)
    iris_col = (r, g, b, 1.0)
    limbal_col = (r * 0.25, g * 0.25, b * 0.25, 1.0)
    sclera_col = (0.76, 0.75, 0.73, 1.0)

    ramp = nt.nodes.new("ShaderNodeValToRGB")
    cr = ramp.color_ramp
    cr.interpolation = "LINEAR"
    while len(cr.elements) > 2:
        cr.elements.remove(cr.elements[-1])
    cr.elements[0].position = 0.240
    cr.elements[0].color = pupil_col
    cr.elements[1].position = 0.267
    cr.elements[1].color = iris_col

    for pos, col in (
        (0.587, iris_col),
        (0.640, limbal_col),
        (0.693, limbal_col),
        (0.733, sclera_col),
    ):
        elem = cr.elements.new(pos)
        elem.color = col
    nt.links.new(map_r.outputs["Result"], ramp.inputs["Factor"])

    bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
    nt.links.new(ramp.outputs["Color"], bsdf.inputs["Base Color"])

    if not has_cornea_dome:
        # Single-shell assets (e.g. low-poly) need glossy inner surface for catchlights
        bsdf.inputs["Roughness"].default_value = max(0.01, rough)
        if "Specular IOR Level" in bsdf.inputs:
            bsdf.inputs["Specular IOR Level"].default_value = 0.5
        nt.links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])
        return mat

    # Soften inner eyeball specular so the sunken iris bowl does not mirror-clip area lights
    bsdf.inputs["Roughness"].default_value = max(0.30, rough)
    if "Specular IOR Level" in bsdf.inputs:
        bsdf.inputs["Specular IOR Level"].default_value = 0.15

    sep = nt.nodes.new("ShaderNodeSeparateXYZ")
    nt.links.new(tex.outputs["UV"], sep.inputs["Vector"])

    # Isolate high-poly outer cornea dome (UV island in u=[0.88, 0.99], v=[0.01, 0.12])
    gt_u = nt.nodes.new("ShaderNodeMath")
    gt_u.operation = "GREATER_THAN"
    gt_u.inputs[1].default_value = 0.80
    nt.links.new(sep.outputs["X"], gt_u.inputs[0])

    lt_v = nt.nodes.new("ShaderNodeMath")
    lt_v.operation = "LESS_THAN"
    lt_v.inputs[1].default_value = 0.20
    nt.links.new(sep.outputs["Y"], lt_v.inputs[0])

    is_cornea = nt.nodes.new("ShaderNodeMath")
    is_cornea.operation = "MULTIPLY"
    nt.links.new(gt_u.outputs["Value"], is_cornea.inputs[0])
    nt.links.new(lt_v.outputs["Value"], is_cornea.inputs[1])

    transp = nt.nodes.new("ShaderNodeBsdfTransparent")
    transp.inputs["Color"].default_value = (1.0, 1.0, 1.0, 1.0)
    lw = nt.nodes.new("ShaderNodeLayerWeight")
    lw.inputs["Blend"].default_value = 0.08
    glossy = nt.nodes.new("ShaderNodeBsdfGlossy")
    glossy.inputs["Color"].default_value = (1.0, 1.0, 1.0, 1.0)
    glossy.inputs["Roughness"].default_value = max(0.01, min(0.06, rough * 0.5))

    cornea_mix = nt.nodes.new("ShaderNodeMixShader")
    nt.links.new(lw.outputs["Facing"], cornea_mix.inputs["Factor"])
    nt.links.new(transp.outputs["BSDF"], cornea_mix.inputs[1])
    nt.links.new(glossy.outputs["BSDF"], cornea_mix.inputs[2])

    final_mix = nt.nodes.new("ShaderNodeMixShader")
    nt.links.new(is_cornea.outputs["Value"], final_mix.inputs["Factor"])
    nt.links.new(bsdf.outputs["BSDF"], final_mix.inputs[1])
    nt.links.new(cornea_mix.outputs["Shader"], final_mix.inputs[2])
    nt.links.new(final_mix.outputs["Shader"], out.inputs["Surface"])
    return mat


def _set_eye_material(
    obj: Any,
    name: str,
    iris_rgba: Sequence[float],
    roughness: float = 0.08,
    has_cornea_dome: bool = True,
) -> Any:
    mat = _make_eye_material(name, iris_rgba, roughness, has_cornea_dome=has_cornea_dome)
    obj.data.materials.clear()
    obj.data.materials.append(mat)
    return mat


def _move_to_collection(obj: Any, target_collection: Any) -> None:
    if target_collection not in list(obj.users_collection):
        target_collection.objects.link(obj)
    for col in list(obj.users_collection):
        if col != target_collection:
            col.objects.unlink(obj)


def _reaches_ancestor(obj: Any, ancestor: Any) -> bool:
    cur = getattr(obj, "parent", None)
    seen: set[int] = set()
    while cur is not None and id(cur) not in seen:
        if cur == ancestor:
            return True
        seen.add(id(cur))
        cur = getattr(cur, "parent", None)
    return False


def _parent_to_bone(obj: Any, rig: Any, bone_name: str) -> str:
    import bpy
    from mathutils import Matrix

    resolved = _resolve_rig_bone(rig, bone_name)
    bpy.context.view_layer.update()
    orig_world = obj.matrix_world.copy()
    obj.parent = rig
    obj.parent_type = "BONE"
    obj.parent_bone = resolved
    obj.matrix_parent_inverse = Matrix.Identity(4)
    bpy.context.view_layer.update()

    pb = rig.pose.bones[resolved]
    bone_world = rig.matrix_world @ pb.matrix @ Matrix.Translation((0.0, pb.length, 0.0))
    obj.matrix_parent_inverse = bone_world.inverted()
    obj.matrix_basis = orig_world
    bpy.context.view_layer.update()
    return resolved


def _bone_world_head(rig: Any, bone_name: str, fallback: Any = None) -> Any:
    pb = rig.pose.bones.get(bone_name)
    if pb is not None:
        return rig.matrix_world @ pb.head
    return fallback


def _bone_world_tail(rig: Any, bone_name: str, fallback: Any = None) -> Any:
    pb = rig.pose.bones.get(bone_name)
    if pb is not None:
        return rig.matrix_world @ pb.tail
    return fallback


def _smoothstep(edge0: float, edge1: float, x: float) -> float:
    if edge1 <= edge0:
        return 1.0 if x >= edge1 else 0.0
    t = max(0.0, min(1.0, (x - edge0) / (edge1 - edge0)))
    return t * t * (3.0 - 2.0 * t)


def _create_bmesh_object(name: str, bm: Any, collection: Any) -> Any:
    import bpy

    mesh = bpy.data.meshes.new(name)
    bm.to_mesh(mesh)
    bm.free()
    for poly in mesh.polygons:
        poly.use_smooth = True
    obj = bpy.data.objects.new(name, mesh)
    collection.objects.link(obj)
    return obj


def _measure_head_world_bounds(
    rig: Any,
    neck_base: Any,
    *,
    body: Any = None,
    hair_objs: Sequence[Any] = (),
) -> tuple[float, float, float, float, float, float, list[Any], list[Any]]:
    """Measure world-space head, ear, hair, and neck/shoulder vertices via depsgraph."""
    import bpy
    from mathutils import Vector

    head_origin = _bone_world_head(
        rig, "head", fallback=neck_base + Vector((0.0, -0.035, 0.11))
    )
    head_tail = _bone_world_tail(
        rig, "head", fallback=head_origin + Vector((0.0, 0.01, 0.16))
    )

    depsgraph = bpy.context.evaluated_depsgraph_get()
    head_pts: list[Any] = []
    skirt_pts: list[Any] = []
    for obj in (body, *hair_objs):
        if obj is None or getattr(obj, "type", None) != "MESH" or getattr(obj, "hide_render", False):
            continue
        eval_obj = obj.evaluated_get(depsgraph)
        eval_mesh = eval_obj.to_mesh()
        try:
            mw = eval_obj.matrix_world
            for vert in eval_mesh.vertices:
                pt = mw @ vert.co
                if pt.z >= neck_base.z:
                    head_pts.append(pt)
                elif pt.z >= neck_base.z - 0.055:
                    skirt_pts.append(pt)
        finally:
            eval_obj.to_mesh_clear()

    head_cx = float(neck_base.x)
    if head_pts:
        max_head_x = max(abs(pt.x - head_cx) for pt in head_pts)
        min_y = min(pt.y for pt in head_pts)
        max_y = max(pt.y for pt in head_pts)
        max_z = max(pt.z for pt in head_pts)
    else:
        max_head_x = 0.105
        min_y = float(head_origin.y) - 0.125
        max_y = float(head_origin.y) + 0.105
        max_z = max(float(head_tail.z) + 0.015, float(neck_base.z) + 0.27)

    skirt_max_x = max((abs(pt.x - head_cx) for pt in skirt_pts), default=0.16)
    return head_cx, max_head_x, min_y, max_y, max_z, skirt_max_x, head_pts, skirt_pts


def _build_raised_hood_mesh(
    hood_name: str,
    rig: Any,
    spec: Mapping[str, Any],
    collection: Any,
    *,
    body: Any = None,
    hair_objs: Sequence[Any] = (),
) -> Any:
    """Build a generous draped medieval ranger cowl parented to the head bone."""
    import bmesh
    from mathutils import Vector
    from mathutils.kdtree import KDTree

    head_bone = _resolve_rig_bone(rig, "head")
    neck_base = _bone_world_head(
        rig, "neck01", fallback=_bone_world_tail(rig, "spine01", _bone_world_head(rig, head_bone))
    )
    head_origin = _bone_world_head(
        rig, head_bone, fallback=neck_base + Vector((0.0, -0.035, 0.11))
    )

    (
        head_cx,
        max_head_x,
        min_y,
        max_y,
        max_z,
        skirt_max_x,
        head_pts,
        skirt_pts,
    ) = _measure_head_world_bounds(rig, neck_base, body=body, hair_objs=hair_objs)

    hood_clearance = (
        float(spec["hood_clearance"])
        if spec.get("hood_clearance") is not None
        else 0.032
    )
    hood_overhang = (
        float(spec["hood_overhang"])
        if spec.get("hood_overhang") is not None
        else 0.035
    )
    fold_amp = float(spec.get("fold_amplitude", 0.008))
    trim_rgba = spec.get("trim_rgba")
    has_trim = trim_rgba is not None

    head_cy = 0.5 * (min_y + max_y)
    z_skirt = float(neck_base.z) - 0.035
    z_crown = max_z + hood_clearance + 0.024
    z_brow = max_z + hood_clearance + 0.006
    z_back_peak = max_z + hood_clearance - 0.012
    y_brow = min_y - hood_overhang
    y_back_peak = max_y + hood_clearance + 0.072
    y_back_hem = max(max_y + hood_clearance + 0.030, float(neck_base.y) + 0.145)

    rx_skirt = max(skirt_max_x + hood_clearance + 0.025, 0.235)
    rx_head = max_head_x + hood_clearance + 0.014

    n_half = 16
    n_u = 2 * n_half
    n_v = 20

    def _rim_point(v: float, side_sign: float) -> Any:
        if v <= 0.30:
            s = _smoothstep(0.0, 0.30, v)
            x = side_sign * (0.095 + (rx_head * 0.78 - 0.095) * s)
            y = (float(neck_base.y) - 0.128) + ((min_y + 0.042) - (float(neck_base.y) - 0.128)) * s
            z = z_skirt + (float(head_origin.z) - z_skirt) * s
        else:
            t = (v - 0.30) / 0.70
            arch_x = math.cos(t * math.pi * 0.5) ** 0.72
            x = side_sign * (rx_head * 0.78) * arch_x
            s_y = _smoothstep(0.30, 1.0, v)
            y = (min_y + 0.042) + (y_brow - (min_y + 0.042)) * s_y
            s_z = math.sin(t * math.pi * 0.5) ** 0.85
            z = float(head_origin.z) + (z_brow - float(head_origin.z)) * s_z
        return Vector((head_cx + x, y, z))

    def _back_point(v: float) -> Any:
        if v <= 0.28:
            s = _smoothstep(0.0, 0.28, v)
            y = y_back_hem + (max_y + hood_clearance + 0.042 - y_back_hem) * s
            z = z_skirt + (float(head_origin.z) + 0.02 - z_skirt) * s
        else:
            t = (v - 0.28) / 0.72
            s = _smoothstep(0.28, 1.0, v)
            droop_bulge = 0.022 * (math.sin(t * math.pi) ** 0.8)
            y = (
                (max_y + hood_clearance + 0.042)
                + (y_back_peak - (max_y + hood_clearance + 0.042)) * s
                + droop_bulge
            )
            z = (float(head_origin.z) + 0.02) + (
                z_back_peak - (float(head_origin.z) + 0.02)
            ) * (math.sin(t * math.pi * 0.5) ** 0.85)
        return Vector((head_cx, y, z))

    spine_pts: list[Any] = []
    for k in range(n_half + 1):
        tau = k / n_half
        y = y_brow + (y_back_peak - y_brow) * tau
        crown_arch = math.sin(tau * math.pi)
        z = (
            z_brow * (1.0 - tau)
            + z_back_peak * tau
            + (z_crown - 0.5 * (z_brow + z_back_peak)) * (crown_arch ** 0.85)
        )
        spine_pts.append(Vector((head_cx, y, z)))

    grid_pts: list[list[Any]] = []
    for j in range(n_v):
        v = j / n_v
        if v <= 0.28:
            s = _smoothstep(0.0, 0.28, v)
            rx_v = rx_skirt + (rx_head - rx_skirt) * s
        else:
            t = (v - 0.28) / 0.72
            rx_v = rx_head * (math.cos(t * math.pi * 0.5) ** 0.62)

        p_back = _back_point(v)
        row: list[Any] = []
        for i in range(n_u + 1):
            u = -1.0 + 2.0 * (i / n_u)
            side = -1.0 if u < 0.0 else (1.0 if u > 0.0 else 0.0)
            au = abs(u)
            p_rim = _rim_point(v, side if side != 0.0 else 1.0)

            side_x = head_cx + side * rx_v * math.sin(au * math.pi * 0.66)
            blend_rim_x = au ** 3.2
            x = side_x * (1.0 - blend_rim_x) + p_rim.x * blend_rim_x

            y_blend = 0.5 * (1.0 - math.cos(au * math.pi))
            y = p_back.y * (1.0 - y_blend) + p_rim.y * y_blend
            y += -0.015 * math.sin(au * math.pi) * math.sin(v * math.pi)

            z = p_back.z * (1.0 - y_blend) + p_rim.z * y_blend
            if v > 0.28:
                t_up = (v - 0.28) / 0.72
                z += 0.018 * math.sin(t_up * math.pi) * (1.0 - au * 0.4)

            if fold_amp > 0.0:
                fold = (
                    fold_amp
                    * (0.65 + 0.35 * (1.0 - v))
                    * math.sin(v * math.pi)
                    * (0.5 + 0.5 * math.cos(4.0 * math.pi * u))
                )
                rad = Vector((x - head_cx, y - head_cy, 0.0))
                if rad.length > 1e-5:
                    rad.normalize()
                    x += rad.x * fold
                    y += rad.y * fold

            row.append(Vector((x, y, z)))
        grid_pts.append(row)

    all_body_pts = head_pts + skirt_pts
    if all_body_pts:
        kd = KDTree(len(all_body_pts))
        for idx, pt in enumerate(all_body_pts):
            kd.insert(pt, idx)
        kd.balance()
        for row_idx, pts_list in enumerate([*grid_pts, spine_pts]):
            is_hem = row_idx == 0
            for idx, pt in enumerate(pts_list):
                co, _k, dist = kd.find(pt)
                if dist < hood_clearance:
                    push_dir = pt - co
                    if is_hem and push_dir.z < 0.0:
                        push_dir.z = 0.0
                    if push_dir.length < 1e-5:
                        push_dir = Vector(
                            (pt.x - head_cx, pt.y - head_cy, max(0.0, pt.z - float(neck_base.z)))
                        )
                        if push_dir.length < 1e-5:
                            push_dir = Vector((0.0, 0.0, 1.0))
                    push_dir.normalize()
                    if is_hem:
                        horiz_dist = math.hypot(pt.x - co.x, pt.y - co.y)
                        target_r = max(hood_clearance + 0.002, horiz_dist + 0.002)
                        xy_dir = Vector((push_dir.x, push_dir.y, 0.0))
                        if xy_dir.length < 1e-5:
                            xy_dir = Vector((pt.x - head_cx, pt.y - head_cy, 0.0))
                        if xy_dir.length > 1e-5:
                            xy_dir.normalize()
                            pts_list[idx] = Vector(
                                (co.x + xy_dir.x * target_r, co.y + xy_dir.y * target_r, pt.z)
                            )
                    else:
                        pts_list[idx] = co + push_dir * (hood_clearance + 0.002)

    bm = bmesh.new()
    bm_grid = [[bm.verts.new(p) for p in row] for row in grid_pts]
    bm_spine = [bm.verts.new(p) for p in spine_pts]

    for j in range(n_v - 1):
        for i in range(n_u):
            face = bm.faces.new(
                (bm_grid[j][i], bm_grid[j + 1][i], bm_grid[j + 1][i + 1], bm_grid[j][i + 1])
            )
            if has_trim and (i == 0 or i == n_u - 1):
                face.material_index = 2

    for i in range(n_half):
        face = bm.faces.new(
            (bm_grid[n_v - 1][i], bm_spine[i], bm_spine[i + 1], bm_grid[n_v - 1][i + 1])
        )
        if has_trim and i == 0:
            face.material_index = 2

    for i in range(n_half, n_u):
        k0 = n_u - i
        k1 = n_u - (i + 1)
        face = bm.faces.new(
            (bm_grid[n_v - 1][i], bm_spine[k0], bm_spine[k1], bm_grid[n_v - 1][i + 1])
        )
        if has_trim and i == n_u - 1:
            face.material_index = 2

    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    center_ref = Vector((head_cx, head_cy, float(head_origin.z) + 0.04))
    outward_score = 0.0
    for face in bm.faces:
        face.normal_update()
        outward_score += face.normal.dot(face.calc_center_median() - center_ref)
    if outward_score < 0.0:
        bmesh.ops.reverse_faces(bm, faces=bm.faces)

    hood_obj = _create_bmesh_object(hood_name, bm, collection)

    base_rgba = spec["rgba"]
    lining_rgba = [
        float(base_rgba[0]) * 0.38,
        float(base_rgba[1]) * 0.38,
        float(base_rgba[2]) * 0.38,
        float(base_rgba[3]),
    ]
    hood_obj.data.materials.append(
        _make_matte_material(f"{hood_name}_mat", base_rgba, roughness=0.86)
    )
    hood_obj.data.materials.append(
        _make_matte_material(f"{hood_name}_lining_mat", lining_rgba, roughness=0.95)
    )
    if has_trim:
        hood_obj.data.materials.append(
            _make_matte_material(f"{hood_name}_trim_mat", trim_rgba, roughness=0.82)
        )

    solidify = hood_obj.modifiers.new("HoodThickness", "SOLIDIFY")
    solidify.thickness = 0.006
    solidify.offset = 1.0
    solidify.material_offset = 1

    _parent_to_bone(hood_obj, rig, head_bone)
    return hood_obj


def _build_cloak_mesh(
    name: str,
    rig: Any,
    bone_name: str,
    spec: Mapping[str, Any],
    collection: Any,
    *,
    body: Any = None,
    hair_objs: Sequence[Any] = (),
) -> Any:
    import bmesh
    from mathutils import Vector

    resolved_bone = _resolve_rig_bone(rig, bone_name)
    bone_origin = _bone_world_head(rig, resolved_bone)
    neck_base = _bone_world_head(rig, "neck01", fallback=_bone_world_tail(rig, "spine01", bone_origin))
    clav_l = _bone_world_tail(rig, "clavicle.L")
    clav_r = _bone_world_tail(rig, "clavicle.R")

    length = spec["length"]
    width = spec["width"]
    collar_height = spec["collar_height"]
    hood = spec["hood"]
    hood_up = bool(spec.get("hood_up", False))
    wrap_front = spec.get("wrap_front", False)
    yoke_depth = float(spec.get("yoke_depth", 0.19))
    clasp_rgba = spec.get("clasp_rgba")

    shoulder_half_span = width * 0.5
    if clav_l is not None and clav_r is not None:
        measured = abs(clav_l.x - clav_r.x) * 0.5 + 0.045
        shoulder_half_span = max(shoulder_half_span, measured)

    n_u = 28
    n_v = 20
    bm = bmesh.new()
    top_z = neck_base.z + 0.015
    neck_y = neck_base.y
    neck_x = neck_base.x

    if not wrap_front:
        grid: list[list[Any]] = []
        for j in range(n_v + 1):
            v = j / n_v
            shoulder_blend = _smoothstep(0.0, 0.22, v)
            drape_blend = _smoothstep(0.18, 1.0, v)
            # Wrap further forward at the throat (v=0), then sweep behind the arms down the back.
            half_arc = math.radians(125.0 - 38.0 * _smoothstep(0.12, 0.55, v))
            rx = 0.095 + (shoulder_half_span - 0.095) * shoulder_blend + 0.09 * width * drape_blend
            ry = 0.095 + 0.065 * shoulder_blend + 0.085 * drape_blend
            back_shift = 0.015 + 0.085 * shoulder_blend + 0.085 * drape_blend

            row: list[Any] = []
            for i in range(n_u + 1):
                u = -1.0 + 2.0 * (i / n_u)
                theta = math.pi * 0.5 + u * half_arc
                cos_t = math.cos(theta)
                sin_t = math.sin(theta)
                back_factor = max(0.0, sin_t)

                # Vertical drop: gentle slope across shoulders, then full cloak length down back.
                z = top_z - v * length
                if collar_height > 0.0 and v < 0.14:
                    collar_env = 1.0 - (v / 0.14)
                    z += collar_height * collar_env * (0.35 + 0.65 * back_factor)
                # Subtle shoulder crest contour so the mantle curves over the clavicle rather than sagging.
                z += 0.024 * math.sin(math.pi * _smoothstep(0.0, 0.26, v)) * (1.0 - 0.5 * abs(u))

                pleat = 0.014 * drape_blend * math.cos(5.0 * math.pi * u)
                x = neck_x + (rx + pleat * 0.4) * cos_t
                y = neck_y + back_shift + (ry + pleat) * sin_t

                # Optional lowered cowl/hood bulge folded behind the nape.
                if hood and not hood_up and v <= 0.22 and abs(u) <= 0.48:
                    u_env = math.cos((abs(u) / 0.48) * math.pi * 0.5) ** 1.4
                    v_env = math.sin((v / 0.22) * math.pi)
                    bulge = u_env * v_env
                    y += 0.068 * bulge
                    z += 0.045 * bulge

                row.append(bm.verts.new(Vector((x, y, z))))
            grid.append(row)

        for j in range(n_v):
            for i in range(n_u):
                bm.faces.new(
                    (grid[j][i], grid[j][i + 1], grid[j + 1][i + 1], grid[j + 1][i])
                )

        bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
        obj = _create_bmesh_object(name, bm, collection)

        _set_matte_material(obj, f"{name}_mat", spec["rgba"], roughness=0.86)
        if spec.get("trim_rgba") is not None:
            trim_mat = _make_matte_material(f"{name}_trim_mat", spec["trim_rgba"], roughness=0.82)
            obj.data.materials.append(trim_mat)
            for poly in obj.data.polygons:
                v_indices = set(poly.vertices)
                # Mark bottom row and outer front edges with trim material slot 1.
                on_bottom = all(idx >= n_v * (n_u + 1) - (n_u + 1) for idx in v_indices)
                cols = {idx % (n_u + 1) for idx in v_indices}
                on_front_edge = (0 in cols and 1 in cols) or (n_u in cols and n_u - 1 in cols)
                poly.material_index = 1 if (on_bottom or on_front_edge) else 0

        solidify = obj.modifiers.new("CloakThickness", "SOLIDIFY")
        solidify.thickness = 0.005
        solidify.offset = 1.0

        _parent_to_bone(obj, rig, resolved_bone)
        if hood_up:
            _build_raised_hood_mesh(
                f"{name}_hood",
                rig,
                spec,
                collection,
                body=body,
                hair_objs=hair_objs,
            )
        return obj

    # wrap_front=True: clean back cape + full 360-degree draped shoulder-mantle yoke + optional clasp.
    arm_l = _bone_world_head(rig, "upperarm01.L")
    arm_r = _bone_world_head(rig, "upperarm01.R")
    wrap_half_span = max(shoulder_half_span, 0.27)
    arm_span = 0.34
    h_scale = 1.0
    if arm_l is not None and arm_r is not None:
        arm_span = abs(arm_l.x - arm_r.x)
        wrap_half_span = max(wrap_half_span, arm_span * 0.5 + 0.075)
        h_scale = max(1.0, arm_span / 0.34)
    z_scale = max(1.0, neck_base.z / 1.455)

    has_trim = spec.get("trim_rgba") is not None
    cape_grid: list[list[Any]] = []
    for j in range(n_v + 1):
        v = j / n_v
        dz = v * length
        s_t = min(1.0, dz / (0.14 * h_scale))
        shoulder_blend = 1.0 - (1.0 - s_t) ** 2.2
        drape_blend = _smoothstep(0.16, 1.0, v)
        half_arc = math.radians(118.0 - 34.0 * _smoothstep(0.05, 0.35, v))
        rx = (
            0.135 * h_scale
            + (wrap_half_span + 0.045 * h_scale - 0.135 * h_scale) * shoulder_blend
            + 0.08 * width * drape_blend
        )
        ry = (0.085 + 0.055 * shoulder_blend + 0.085 * drape_blend) * h_scale
        back_shift = (0.045 + 0.080 * shoulder_blend + 0.085 * drape_blend) * h_scale

        row = []
        for i in range(n_u + 1):
            u = -1.0 + 2.0 * (i / n_u)
            theta = math.pi * 0.5 + u * half_arc
            cos_t = math.cos(theta)
            sin_t = math.sin(theta)
            back_factor = max(0.0, sin_t)

            z = top_z - dz
            if collar_height > 0.0 and v < 0.14:
                collar_env = 1.0 - (v / 0.14)
                z += collar_height * collar_env * (0.35 + 0.65 * back_factor)
            z += 0.022 * math.sin(math.pi * _smoothstep(0.0, 0.24, v)) * (1.0 - 0.5 * abs(u))

            pleat = 0.014 * drape_blend * math.cos(5.0 * math.pi * u)
            x = neck_x + (rx + pleat * 0.4) * cos_t
            y = neck_y + back_shift + (ry + pleat) * sin_t

            if hood and not hood_up and v <= 0.22 and abs(u) <= 0.48:
                u_env = math.cos((abs(u) / 0.48) * math.pi * 0.5) ** 1.4
                v_env = math.sin((v / 0.22) * math.pi)
                bulge = u_env * v_env
                y += 0.068 * bulge
                z += 0.045 * bulge

            row.append(bm.verts.new(Vector((x, y, z))))
        cape_grid.append(row)

    cloth_faces: list[Any] = []
    for j in range(n_v):
        for i in range(n_u):
            face = bm.faces.new(
                (cape_grid[j][i], cape_grid[j + 1][i], cape_grid[j + 1][i + 1], cape_grid[j][i + 1])
            )
            if has_trim and (j == n_v - 1 or i == 0 or i == n_u - 1):
                face.material_index = 1
            cloth_faces.append(face)

    shoulder_drop = float(spec.get("shoulder_drop", 0.095))
    fold_amplitude = float(spec.get("fold_amplitude", 0.016))
    neck_r = 0.104 * z_scale
    shoulder_cap = max(arm_span * 0.5 + 0.195 * z_scale, 0.382 * z_scale)
    sd_eff = min(shoulder_drop, yoke_depth)
    rem_drop = max(0.0, yoke_depth - sd_eff)
    n_yu = 44
    n_yv = 14
    yoke_grid: list[list[Any]] = []
    for j in range(n_yv + 1):
        v = j / n_yv
        r_t = 1.0 - (1.0 - v) ** 1.65
        rx = neck_r + (shoulder_cap - neck_r) * r_t
        dz_base = (
            sd_eff * (0.35 * v + 0.65 * _smoothstep(0.0, 0.72, v))
            + rem_drop * (v ** 2.1)
        )

        row = []
        for i in range(n_yu):
            theta = (2.0 * math.pi * i) / n_yu
            cos_t = math.cos(theta)
            sin_t = math.sin(theta)
            front_w = max(0.0, -sin_t)
            back_w = max(0.0, sin_t)

            front_lift = 0.18 * yoke_depth * (v ** 1.3) * (front_w ** 1.8)
            dz = max(0.0, dz_base - front_lift)

            top_dip = -0.016 * z_scale * (front_w ** 1.6) * (1.0 - v)
            # Outward-only multi-harmonic pleats create draped cloth relief without dipping into sleeves.
            fold_wave = 0.5 + 0.5 * math.sin(7.0 * theta) + 0.22 * (1.0 + math.cos(11.0 * theta + 0.6))
            pleat = fold_amplitude * (v ** 1.15) * fold_wave
            z = top_z - dz + top_dip - 0.35 * pleat * (v ** 1.2)
            if collar_height > 0.0 and v < 0.35:
                z += collar_height * 0.25 * (1.0 - v / 0.35) * back_w

            dz_drop = max(0.0, top_z - z)
            ry_front = (0.105 + 0.62 * (dz_drop / z_scale)) * z_scale
            ry_back = (0.075 + 0.36 * min(dz_drop / z_scale, 0.22)) * z_scale

            blend_fb = 0.5 * (1.0 - sin_t)
            ry_eff = ry_back * (1.0 - blend_fb) + ry_front * blend_fb

            x = neck_x + (rx + pleat * 0.55) * cos_t
            y = neck_y + (ry_eff + pleat) * sin_t
            row.append(bm.verts.new(Vector((x, y, z))))
        yoke_grid.append(row)

    for j in range(n_yv):
        for i in range(n_yu):
            i_next = (i + 1) % n_yu
            face = bm.faces.new(
                (yoke_grid[j][i], yoke_grid[j + 1][i], yoke_grid[j + 1][i_next], yoke_grid[j][i_next])
            )
            if has_trim and j == n_yv - 1:
                face.material_index = 1
            cloth_faces.append(face)

    for face in cloth_faces:
        face.normal_update()
    bmesh.ops.solidify(bm, geom=cloth_faces, thickness=-0.005)

    clasp_mat_idx = 2 if has_trim else 1
    if clasp_rgba is not None:
        clasp_z = top_z - 0.040
        front_idx = round(0.75 * n_yu) % n_yu
        front_pts = [yoke_grid[j][front_idx].co for j in range(n_yv + 1)]
        front_y = front_pts[-1].y if clasp_z < front_pts[-1].z else front_pts[0].y
        for j in range(n_yv):
            p0, p1 = front_pts[j], front_pts[j + 1]
            if p0.z >= clasp_z >= p1.z and abs(p0.z - p1.z) > 1e-6:
                t = (p0.z - clasp_z) / (p0.z - p1.z)
                front_y = p0.y + (p1.y - p0.y) * t
                break
        clasp_center = Vector((neck_x, front_y - 0.012, clasp_z))
        major_r = 0.020
        minor_r = 0.0045
        n_maj, n_min = 24, 12
        rings: list[list[Any]] = []
        for a in range(n_maj):
            ang = (2.0 * math.pi * a) / n_maj
            radial = Vector((math.cos(ang), 0.0, math.sin(ang)))
            c_pt = clasp_center + radial * major_r
            ring: list[Any] = []
            for b in range(n_min):
                phi = (2.0 * math.pi * b) / n_min
                off = radial * (math.cos(phi) * minor_r) + Vector((0.0, math.sin(phi) * minor_r, 0.0))
                ring.append(bm.verts.new(c_pt + off))
            rings.append(ring)
        for a in range(n_maj):
            an = (a + 1) % n_maj
            for b in range(n_min):
                bn = (b + 1) % n_min
                c_face = bm.faces.new(
                    (rings[a][b], rings[an][b], rings[an][bn], rings[a][bn])
                )
                c_face.material_index = clasp_mat_idx

    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    obj = _create_bmesh_object(name, bm, collection)

    obj.data.materials.append(_make_matte_material(f"{name}_mat", spec["rgba"], roughness=0.86))
    if has_trim:
        trim_mat = _make_matte_material(f"{name}_trim_mat", spec["trim_rgba"], roughness=0.82)
        obj.data.materials.append(trim_mat)
    if clasp_rgba is not None:
        clasp_mat = _make_pbr_material(
            f"{name}_clasp_mat", clasp_rgba, metallic=0.35, roughness=0.28
        )
        obj.data.materials.append(clasp_mat)

    _parent_to_bone(obj, rig, resolved_bone)
    if hood_up:
        _build_raised_hood_mesh(
            f"{name}_hood",
            rig,
            spec,
            collection,
            body=body,
            hair_objs=hair_objs,
        )
    return obj


def _build_collar_mesh(
    name: str,
    rig: Any,
    bone_name: str,
    spec: Mapping[str, Any],
    collection: Any,
) -> Any:
    import bmesh
    from mathutils import Vector

    resolved_bone = _resolve_rig_bone(rig, bone_name)
    neck_pos = _bone_world_head(rig, resolved_bone)

    height = spec["height"]
    radius = spec["radius"]
    flare = spec["flare"]

    n_u = 32
    n_v = 8
    half_arc = math.radians(125.0)  # 250 deg arc open at front throat (-Y)

    bm = bmesh.new()
    grid: list[list[Any]] = []
    for j in range(n_v + 1):
        v = j / n_v
        r = radius * (1.0 + (flare - 1.0) * (v ** 1.15))
        row: list[Any] = []
        for i in range(n_u + 1):
            u = -1.0 + 2.0 * (i / n_u)
            theta = math.pi * 0.5 + u * half_arc
            # Gentle taper down at the open front points for a clean lapel line.
            tip_taper = 1.0 - 0.30 * (abs(u) ** 3)
            z = neck_pos.z - 0.012 + v * height * tip_taper
            x = neck_pos.x + r * math.cos(theta)
            y = neck_pos.y + 0.008 + r * math.sin(theta)
            row.append(bm.verts.new(Vector((x, y, z))))
        grid.append(row)

    for j in range(n_v):
        for i in range(n_u):
            bm.faces.new((grid[j][i], grid[j][i + 1], grid[j + 1][i + 1], grid[j + 1][i]))

    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    obj = _create_bmesh_object(name, bm, collection)
    _set_matte_material(obj, f"{name}_mat", spec["rgba"], roughness=0.84)

    solidify = obj.modifiers.new("CollarThickness", "SOLIDIFY")
    solidify.thickness = 0.004
    solidify.offset = 1.0

    _parent_to_bone(obj, rig, resolved_bone)
    return obj


def _build_tail_mesh(
    name: str,
    rig: Any,
    bone_name: str,
    spec: Mapping[str, Any],
    collection: Any,
) -> Any:
    import bmesh
    from mathutils import Vector

    resolved_bone = _resolve_rig_bone(rig, bone_name)
    base_pos = _bone_world_head(rig, resolved_bone)

    length = spec["length"]
    base_r = spec["base_radius"]
    tip_r = spec["tip_radius"]

    n_seg = 32
    n_ring = 12
    points: list[Any] = []
    for i in range(n_seg + 1):
        t = i / n_seg
        # Smooth S-curve sweeping backward (+Y), dipping slightly, then curling up & right (-X).
        y_off = 0.02 + length * (0.72 * t - 0.10 * math.sin(math.pi * t))
        z_off = -length * (0.28 * math.sin(math.pi * min(1.0, t * 1.15))) + length * 0.22 * (
            t ** 2
        )
        x_off = -length * 0.24 * math.sin(math.pi * (t ** 1.2))
        z_world = max(0.08, base_pos.z + z_off)
        points.append(Vector((base_pos.x + x_off, base_pos.y + y_off, z_world)))

    bm = bmesh.new()
    rings: list[list[Any]] = []
    up = Vector((0.0, 0.0, 1.0))

    for idx, pt in enumerate(points):
        t = idx / n_seg
        if idx == 0:
            tangent = (points[1] - points[0]).normalized()
        elif idx == n_seg:
            tangent = (points[-1] - points[-2]).normalized()
        else:
            tangent = (points[idx + 1] - points[idx - 1]).normalized()

        side = tangent.cross(up)
        if side.length < 1e-5:
            side = tangent.cross(Vector((1.0, 0.0, 0.0)))
        side.normalize()
        binorm = side.cross(tangent).normalized()

        radius = base_r + (tip_r - base_r) * (t ** 0.85)
        ring: list[Any] = []
        for k in range(n_ring):
            ang = (2.0 * math.pi * k) / n_ring
            offset = side * (math.cos(ang) * radius) + binorm * (math.sin(ang) * radius)
            ring.append(bm.verts.new(pt + offset))
        rings.append(ring)

    for idx in range(n_seg):
        r0 = rings[idx]
        r1 = rings[idx + 1]
        for k in range(n_ring):
            kn = (k + 1) % n_ring
            bm.faces.new((r0[k], r0[kn], r1[kn], r1[k]))

    bm.faces.new(list(reversed(rings[0])))
    bm.faces.new(rings[-1])
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)

    obj = _create_bmesh_object(name, bm, collection)
    _set_matte_material(obj, f"{name}_mat", spec["rgba"], roughness=0.72)
    _parent_to_bone(obj, rig, resolved_bone)
    return obj


def _tuck_hair_behind_ears(hair_obj: Any, rig: Any) -> int:
    """Nudge side hair vertices around both ears backward and slightly inward."""
    head_bone = _resolve_rig_bone(rig, "head")
    head_local = rig.data.bones[head_bone].head_local
    hx, hy, hz = float(head_local[0]), float(head_local[1]), float(head_local[2])

    data = getattr(hair_obj, "data", None)
    verts = getattr(data, "vertices", None)
    if verts is None:
        return 0

    moved = 0
    for v in verts:
        rx = v.co.x - hx
        ry = v.co.y - hy
        rz = v.co.z - hz
        ax = abs(rx)
        if not (0.025 < ax < 0.165 and -0.095 < ry < 0.115 and -0.095 < rz < 0.135):
            continue
        wx = _smoothstep(0.025, 0.068, ax) * (1.0 - _smoothstep(0.115, 0.165, ax))
        wy = _smoothstep(-0.095, -0.015, ry) * (1.0 - _smoothstep(0.055, 0.115, ry))
        wz = _smoothstep(-0.095, -0.015, rz) * (1.0 - _smoothstep(0.060, 0.135, rz))
        w = wx * wy * wz
        if w <= 0.0:
            continue
        sign = 1.0 if rx > 0.0 else -1.0
        v.co.y += 0.038 * w
        v.co.x -= sign * 0.016 * w
        moved += 1

    if hasattr(data, "update"):
        data.update()
    return moved


def _tuck_hair_under_hat(hair_obj: Any, rig: Any) -> int:
    """Pull upper-temple hair vertices slightly inward so strands never pierce a fitted hatband."""
    head_bone = _resolve_rig_bone(rig, "head")
    head_local = rig.data.bones[head_bone].head_local
    hx, hy, hz = float(head_local[0]), float(head_local[1]), float(head_local[2])
    data = getattr(hair_obj, "data", None)
    verts = getattr(data, "vertices", None)
    if verts is None:
        return 0
    moved = 0
    for v in verts:
        rz = v.co.z - hz
        if rz <= 0.055:
            continue
        w = _smoothstep(0.055, 0.11, rz)
        rx = v.co.x - hx
        ry = v.co.y - hy
        shrink = 1.0 - 0.24 * w
        v.co.x = hx + rx * shrink
        v.co.y = hy + ry * shrink
        moved += 1
    if hasattr(data, "update"):
        data.update()
    return moved


def _sweep_hair_off_forehead(hair_obj: Any, rig: Any) -> int:
    """Sweep forward-hanging forehead bang vertices back and up off the brow."""
    head_bone = _resolve_rig_bone(rig, "head")
    head_local = rig.data.bones[head_bone].head_local
    hx, hy, hz = float(head_local[0]), float(head_local[1]), float(head_local[2])

    data = getattr(hair_obj, "data", None)
    verts = getattr(data, "vertices", None)
    if verts is None:
        return 0

    moved = 0
    for v in verts:
        rx = v.co.x - hx
        ry = v.co.y - hy
        rz = v.co.z - hz
        ax = abs(rx)
        if not (ax < 0.098 and -0.165 < ry < -0.022 and -0.010 < rz < 0.148):
            continue
        wx = 1.0 - _smoothstep(0.048, 0.098, ax)
        wy = _smoothstep(-0.165, -0.105, ry) * (1.0 - _smoothstep(-0.075, -0.022, ry))
        wz = _smoothstep(-0.010, 0.036, rz) * (1.0 - _smoothstep(0.112, 0.148, rz))
        w = wx * wy * wz
        if w <= 0.0:
            continue
        # Lift strongly off the brow first, then curve back along the upper forehead slope.
        back_amt = 0.008 + 0.020 * _smoothstep(0.065, 0.120, rz)
        v.co.y += back_amt * w
        v.co.z += 0.034 * w
        moved += 1

    if hasattr(data, "update"):
        data.update()
    return moved


def _add_tube_bmesh(
    bm: Any,
    points: Sequence[Any],
    radii: Sequence[float | tuple[float, float]],
    mat_index: int,
    *,
    n_ring: int = 10,
    cap_start: bool = True,
    cap_end: bool = True,
) -> None:
    """Sweep a closed or capped elliptical tube along points using parallel transport."""
    from mathutils import Vector

    count = len(points)
    if count < 2:
        return

    t0 = (points[1] - points[0]).normalized()
    ref = Vector((0.0, 0.0, 1.0)) if abs(t0.z) < 0.9 else Vector((1.0, 0.0, 0.0))
    side = t0.cross(ref).normalized()

    rings: list[list[Any]] = []
    for idx, pt in enumerate(points):
        if idx == 0:
            tangent = (points[1] - points[0]).normalized()
        elif idx == count - 1:
            tangent = (points[-1] - points[-2]).normalized()
        else:
            tangent = (points[idx + 1] - points[idx - 1]).normalized()

        proj = side - tangent * side.dot(tangent)
        if proj.length > 1e-5:
            side = proj.normalized()
        binorm = tangent.cross(side).normalized()

        r_val = radii[idx]
        rx, ry = r_val if isinstance(r_val, tuple) else (float(r_val), float(r_val))

        ring: list[Any] = []
        for k in range(n_ring):
            ang = (2.0 * math.pi * k) / n_ring
            offset = side * (math.cos(ang) * rx) + binorm * (math.sin(ang) * ry)
            ring.append(bm.verts.new(pt + offset))
        rings.append(ring)

    created: list[Any] = []
    for idx in range(count - 1):
        r0 = rings[idx]
        r1 = rings[idx + 1]
        for k in range(n_ring):
            kn = (k + 1) % n_ring
            created.append(bm.faces.new((r0[k], r0[kn], r1[kn], r1[k])))
    if cap_start:
        created.append(bm.faces.new(list(reversed(rings[0]))))
    if cap_end:
        created.append(bm.faces.new(rings[-1]))
    for face in created:
        face.material_index = mat_index


def _add_box_bmesh(
    bm: Any,
    center: Any,
    size: tuple[float, float, float],
    mat_index: int,
    *,
    bevel: float = 0.0,
) -> None:
    """Add an axis-aligned solid box (optionally chamfered) centered at center."""
    import bmesh
    from mathutils import Matrix

    hx, hy, hz = size[0] * 0.5, size[1] * 0.5, size[2] * 0.5
    if bevel <= 0.0:
        ret = bmesh.ops.create_cube(bm, size=1.0)
        verts = ret["verts"]
        xform = Matrix.Translation(center) @ Matrix.Diagonal((size[0], size[1], size[2], 1.0))
        bmesh.ops.transform(bm, matrix=xform, verts=verts)
        vert_set = set(verts)
        for face in bm.faces:
            if all(v in vert_set for v in face.verts):
                face.material_index = mat_index
        return

    b = min(bevel, hx * 0.45, hy * 0.45, hz * 0.45)
    ret = bmesh.ops.create_cube(bm, size=1.0)
    verts = ret["verts"]
    xform = Matrix.Translation(center) @ Matrix.Diagonal((size[0], size[1], size[2], 1.0))
    bmesh.ops.transform(bm, matrix=xform, verts=verts)
    vert_set = set(verts)
    box_edges = [e for e in bm.edges if e.verts[0] in vert_set and e.verts[1] in vert_set]
    bev = bmesh.ops.bevel(
        bm,
        geom=box_edges,
        offset=b,
        segments=2,
        affect="EDGES",
    )
    all_box_verts = vert_set | set(bev.get("verts", ()))
    for face in bm.faces:
        if all(v in all_box_verts for v in face.verts):
            face.material_index = mat_index


def _build_scarf_mesh(
    name: str,
    rig: Any,
    bone_name: str,
    spec: Mapping[str, Any],
    collection: Any,
) -> Any:
    import bmesh
    from mathutils import Vector

    resolved_bone = _resolve_rig_bone(rig, bone_name)
    neck_pos = _bone_world_head(rig, resolved_bone)

    major_r = spec["radius"]
    minor_r = spec["tube_radius"]
    tail_length = float(spec.get("tail_length", 0.0))
    trim_rgba = spec.get("trim_rgba")
    has_trim = trim_rgba is not None
    n_major = 36
    n_minor = 16

    center = Vector((neck_pos.x, neck_pos.y - 0.002, neck_pos.z + 0.033))
    drape_amp = 0.038
    bm = bmesh.new()
    rings: list[list[Any]] = []
    for i in range(n_major):
        u = (2.0 * math.pi * i) / n_major
        cos_u = math.cos(u)
        sin_u = math.sin(u)
        front_w = max(0.0, -sin_u)
        ripple_r = 0.0035 * math.sin(5.0 * u + 0.7) + 0.0022 * math.cos(9.0 * u)
        dir_xy = Vector((cos_u * 1.15, sin_u * 0.98, 0.0))
        fold_z = (
            drape_amp * sin_u
            + 0.022 * (cos_u * cos_u)
            + 0.004 * math.sin(4.0 * u + 0.5)
            + 0.0025 * math.cos(7.0 * u)
        )
        ring_center = (
            center
            + dir_xy * (major_r + ripple_r)
            + Vector((0.0, -0.048 * (front_w ** 1.4), fold_z))
        )
        radial = Vector((cos_u, sin_u, 0.0))
        ring: list[Any] = []
        for j in range(n_minor):
            v = (2.0 * math.pi * j) / n_minor
            r_flat = minor_r * 0.62
            z_tall = minor_r * 1.32
            cloth_pinch = 1.0 - 0.14 * (math.sin(v) ** 2)
            local = radial * (math.cos(v) * r_flat * cloth_pinch) + Vector(
                (0.0, 0.0, math.sin(v) * z_tall)
            )
            ring.append(bm.verts.new(ring_center + local))
        rings.append(ring)

    for i in range(n_major):
        i_next = (i + 1) % n_major
        for j in range(n_minor):
            j_next = (j + 1) % n_minor
            face = bm.faces.new(
                (rings[i][j], rings[i_next][j], rings[i_next][j_next], rings[i][j_next])
            )
            if has_trim and math.sin(2.0 * math.pi * (j + 0.5) / n_minor) < -0.78:
                face.material_index = 1

    if has_trim:
        # Downward-hanging woven fringe tabs along the outer front lower rim of the wrapped collar
        fringe_len = max(0.016, minor_r * 0.78)
        fringe_half_w = 0.0038
        fringe_thick = 0.0020
        for i in range(n_major):
            u = (2.0 * math.pi * i) / n_major
            cos_u = math.cos(u)
            sin_u = math.sin(u)
            # Keep collar fringe across the pushed-forward front arc so tabs clear the tunic shoulders
            if sin_u > -0.55:
                continue
            bottom_v = rings[i][(3 * n_minor) // 4].co
            tang = Vector((-sin_u, cos_u, 0.0)).normalized()
            radial = Vector((cos_u, sin_u, 0.0)).normalized()
            tab_len = fringe_len * (0.85 + 0.25 * abs(math.sin(7.0 * u)))
            # Anchor p_top strictly inside the lower-outer collar tube cross-section
            # (r_flat = 0.62 * minor_r, z_tall = 1.32 * minor_r) so tabs hang naturally straight down.
            p_top = bottom_v + radial * (minor_r * 0.16) + Vector((0.0, 0.0, minor_r * 0.45))
            p_bot = bottom_v + radial * (minor_r * 0.34) + Vector((0.0, 0.0, -tab_len))
            t_quad = [
                bm.verts.new(p_top - tang * fringe_half_w - radial * fringe_thick),
                bm.verts.new(p_top + tang * fringe_half_w - radial * fringe_thick),
                bm.verts.new(p_top + tang * fringe_half_w + radial * fringe_thick),
                bm.verts.new(p_top - tang * fringe_half_w + radial * fringe_thick),
            ]
            b_quad = [
                bm.verts.new(p_bot - tang * (fringe_half_w * 0.65) - radial * fringe_thick),
                bm.verts.new(p_bot + tang * (fringe_half_w * 0.65) - radial * fringe_thick),
                bm.verts.new(p_bot + tang * (fringe_half_w * 0.65) + radial * fringe_thick),
                bm.verts.new(p_bot - tang * (fringe_half_w * 0.65) + radial * fringe_thick),
            ]
            for k in range(4):
                kn = (k + 1) % 4
                f = bm.faces.new((t_quad[k], t_quad[kn], b_quad[kn], b_quad[k]))
                f.material_index = 1
            bm.faces.new((t_quad[0], t_quad[3], t_quad[2], t_quad[1])).material_index = 1
            bm.faces.new((b_quad[0], b_quad[1], b_quad[2], b_quad[3])).material_index = 1

    if tail_length > 0.0:
        n_u = 8
        n_v = 20
        half_w = max(0.032, minor_r * 1.25)
        thick = 0.005
        start_x = center.x + major_r * 0.45
        start_y = center.y + major_r * 0.85
        u_sash = math.atan2(0.85, 0.45)
        start_z = center.z + drape_amp * math.sin(u_sash)

        front_grid: list[list[Any]] = []
        back_grid: list[list[Any]] = []
        for j in range(n_v + 1):
            v = j / n_v
            z_j = start_z - v * tail_length
            y_j = (
                start_y
                + 0.075 * _smoothstep(0.0, 0.25, v)
                + 0.012 * math.sin(2.5 * math.pi * v)
                + 0.004 * math.sin(5.0 * math.pi * v)
            )
            x_j = start_x + 0.018 * v + 0.009 * math.sin(2.2 * math.pi * v)
            w_j = half_w * (1.0 + 0.22 * v)
            f_row: list[Any] = []
            b_row: list[Any] = []
            for i in range(n_u + 1):
                u = -1.0 + 2.0 * (i / n_u)
                x = x_j + u * w_j
                fold_ripple = 0.003 * math.sin(3.5 * math.pi * v + 1.6 * u) * v
                y_mid = y_j - 0.004 * (1.0 - u * u) + fold_ripple
                f_row.append(bm.verts.new(Vector((x, y_mid - thick * 0.5, z_j))))
                b_row.append(bm.verts.new(Vector((x, y_mid + thick * 0.5, z_j))))
            front_grid.append(f_row)
            back_grid.append(b_row)

        for j in range(n_v):
            for i in range(n_u):
                is_border = i == 0 or i == n_u - 1 or j == n_v - 1
                f_front = bm.faces.new(
                    (
                        front_grid[j][i],
                        front_grid[j + 1][i],
                        front_grid[j + 1][i + 1],
                        front_grid[j][i + 1],
                    )
                )
                f_back = bm.faces.new(
                    (
                        back_grid[j][i],
                        back_grid[j][i + 1],
                        back_grid[j + 1][i + 1],
                        back_grid[j + 1][i],
                    )
                )
                if has_trim and is_border:
                    f_front.material_index = 1
                    f_back.material_index = 1

            f_left = bm.faces.new(
                (back_grid[j][0], front_grid[j][0], front_grid[j + 1][0], back_grid[j + 1][0])
            )
            f_right = bm.faces.new(
                (
                    front_grid[j][n_u],
                    back_grid[j][n_u],
                    back_grid[j + 1][n_u],
                    front_grid[j + 1][n_u],
                )
            )
            if has_trim:
                f_left.material_index = 1
                f_right.material_index = 1

        for i in range(n_u):
            bm.faces.new(
                (front_grid[0][i], front_grid[0][i + 1], back_grid[0][i + 1], back_grid[0][i])
            )
            f_bot = bm.faces.new(
                (
                    back_grid[n_v][i],
                    back_grid[n_v][i + 1],
                    front_grid[n_v][i + 1],
                    front_grid[n_v][i],
                )
            )
            if has_trim:
                f_bot.material_index = 1
        if has_trim:
            # Hanging fringe tassels along the bottom edge of the trailing scarf end
            tail_fringe_len = max(0.032, half_w * 0.95)
            t_hw = 0.0028
            t_ht = 0.0022
            for i in range(n_u + 1):
                top_mid = (front_grid[n_v][i].co + back_grid[n_v][i].co) * 0.5
                t_len = tail_fringe_len * (0.85 + 0.28 * (i % 2))
                p_top = top_mid + Vector((0.0, 0.0, 0.002))
                p_bot = top_mid + Vector((0.003 * math.sin(1.4 * i), 0.004, -t_len))
                tq = [
                    bm.verts.new(p_top + Vector((-t_hw, -t_ht, 0.0))),
                    bm.verts.new(p_top + Vector((t_hw, -t_ht, 0.0))),
                    bm.verts.new(p_top + Vector((t_hw, t_ht, 0.0))),
                    bm.verts.new(p_top + Vector((-t_hw, t_ht, 0.0))),
                ]
                bq = [
                    bm.verts.new(p_bot + Vector((-t_hw * 0.65, -t_ht, 0.0))),
                    bm.verts.new(p_bot + Vector((t_hw * 0.65, -t_ht, 0.0))),
                    bm.verts.new(p_bot + Vector((t_hw * 0.65, t_ht, 0.0))),
                    bm.verts.new(p_bot + Vector((-t_hw * 0.65, t_ht, 0.0))),
                ]
                for k in range(4):
                    kn = (k + 1) % 4
                    f = bm.faces.new((tq[kn], tq[k], bq[k], bq[kn]))
                    f.material_index = 1
                bm.faces.new((tq[0], tq[1], tq[2], tq[3])).material_index = 1
                bm.faces.new((bq[0], bq[3], bq[2], bq[1])).material_index = 1

    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    obj = _create_bmesh_object(name, bm, collection)
    obj.data.materials.append(
        _make_matte_material(f"{name}_mat", spec["rgba"], roughness=0.85)
    )
    if has_trim:
        obj.data.materials.append(
            _make_matte_material(f"{name}_trim_mat", trim_rgba, roughness=0.82)
        )
    _parent_to_bone(obj, rig, resolved_bone)
    return obj


def _build_hat_mesh(
    name: str,
    rig: Any,
    bone_name: str,
    spec: Mapping[str, Any],
    collection: Any,
) -> Any:
    import bmesh
    from mathutils import Vector

    resolved_bone = _resolve_rig_bone(rig, bone_name)
    head_top = _bone_world_tail(rig, resolved_bone)
    offset = Vector(spec["offset"])
    brim_r = spec["brim_radius"]
    crown_r = spec["crown_radius"]
    crown_h = spec["crown_height"]

    center = head_top + Vector((0.0, 0.008, -0.032)) + offset
    n_seg = 48

    bm = bmesh.new()

    # Brim: subtle saddle curve (curls slightly down at front/back, up at sides).
    brim_bot: list[Any] = []
    brim_top: list[Any] = []
    inner_bot: list[Any] = []
    inner_top: list[Any] = []
    brim_thick = 0.007

    for i in range(n_seg):
        ang = (2.0 * math.pi * i) / n_seg
        cos_a = math.cos(ang)
        sin_a = math.sin(ang)
        curl = 0.008 * math.cos(2.0 * ang)
        brim_bot.append(
            bm.verts.new(center + Vector((brim_r * cos_a, brim_r * sin_a, curl)))
        )
        brim_top.append(
            bm.verts.new(center + Vector((brim_r * cos_a, brim_r * sin_a, curl + brim_thick)))
        )
        inner_bot.append(
            bm.verts.new(center + Vector((crown_r * cos_a, crown_r * sin_a, 0.0)))
        )
        inner_top.append(
            bm.verts.new(center + Vector((crown_r * cos_a, crown_r * sin_a, brim_thick)))
        )

    crown_mid: list[Any] = []
    crown_top: list[Any] = []
    for i in range(n_seg):
        ang = (2.0 * math.pi * i) / n_seg
        cos_a = math.cos(ang)
        sin_a = math.sin(ang)
        r_mid = crown_r * 0.94
        r_top = crown_r * 0.84
        # Slight center pinch along crown ridge.
        dip = -0.010 * (cos_a ** 2)
        crown_mid.append(
            bm.verts.new(
                center + Vector((r_mid * cos_a, r_mid * sin_a, brim_thick + crown_h * 0.55))
            )
        )
        crown_top.append(
            bm.verts.new(
                center + Vector((r_top * cos_a, r_top * sin_a, brim_thick + crown_h + dip))
            )
        )

    for i in range(n_seg):
        inext = (i + 1) % n_seg
        bm.faces.new((inner_bot[i], brim_bot[i], brim_bot[inext], inner_bot[inext]))
        bm.faces.new((brim_bot[i], brim_top[i], brim_top[inext], brim_bot[inext]))
        bm.faces.new((brim_top[i], inner_top[i], inner_top[inext], brim_top[inext]))
        bm.faces.new((inner_top[i], crown_mid[i], crown_mid[inext], inner_top[inext]))
        bm.faces.new((crown_mid[i], crown_top[i], crown_top[inext], crown_mid[inext]))

    bm.faces.new(inner_bot)
    bm.faces.new(crown_top)
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)

    obj = _create_bmesh_object(name, bm, collection)
    _set_matte_material(obj, f"{name}_mat", spec["rgba"], roughness=0.88)
    _parent_to_bone(obj, rig, resolved_bone)
    return obj


def _build_coat_skirt_mesh(
    name: str,
    rig: Any,
    bone_name: str,
    spec: Mapping[str, Any],
    collection: Any,
) -> Any:
    import bmesh
    from mathutils import Vector

    resolved_bone = _resolve_rig_bone(rig, bone_name)
    anchor = _bone_world_tail(rig, resolved_bone)
    if anchor is None:
        anchor = _bone_world_head(rig, resolved_bone)

    length = spec["length"]
    waist_r = spec["waist_radius"]
    hem_flare = spec["hem_flare"]
    front_gap_deg = spec["front_gap_deg"]

    n_u = 32
    n_v = 16
    half_arc = math.radians(180.0 - front_gap_deg * 0.5)
    effective_length = min(length, max(0.05, anchor.z - 0.02))

    bm = bmesh.new()
    grid: list[list[Any]] = []
    for j in range(n_v + 1):
        v = j / n_v
        radius = waist_r * (1.0 + (hem_flare - 1.0) * (v ** 0.85))
        rx = radius * 1.06
        ry = radius * 0.88
        z = anchor.z - v * effective_length
        row: list[Any] = []
        for i in range(n_u + 1):
            u = -1.0 + 2.0 * (i / n_u)
            theta = math.pi * 0.5 + u * half_arc
            cos_t = math.cos(theta)
            sin_t = math.sin(theta)
            pleat = 0.012 * (v ** 1.1) * math.cos(7.0 * math.pi * u)
            x = anchor.x + (rx + pleat * 0.5) * cos_t
            y = anchor.y + 0.01 + (ry + pleat) * sin_t
            row.append(bm.verts.new(Vector((x, y, z))))
        grid.append(row)

    for j in range(n_v):
        for i in range(n_u):
            bm.faces.new(
                (grid[j][i], grid[j][i + 1], grid[j + 1][i + 1], grid[j + 1][i])
            )

    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    obj = _create_bmesh_object(name, bm, collection)
    _set_matte_material(obj, f"{name}_mat", spec["rgba"], roughness=0.85)

    solidify = obj.modifiers.new("CoatSkirtThickness", "SOLIDIFY")
    solidify.thickness = 0.005
    solidify.offset = 1.0

    _parent_to_bone(obj, rig, resolved_bone)
    return obj


def _add_coin_bmesh(
    bm: Any,
    center: Any,
    radius: float,
    thickness: float,
    mat_index: int,
    *,
    n_seg: int = 28,
) -> float:
    """Add a beveled circular coin disc in the YZ profile plane; returns top Z."""
    from mathutils import Vector

    half_t = thickness * 0.5
    inner_r = radius * 0.88
    chamfer_x = half_t * 0.72
    cx, cy, cz = center.x, center.y, center.z

    left_center = bm.verts.new(Vector((cx - half_t, cy, cz)))
    right_center = bm.verts.new(Vector((cx + half_t, cy, cz)))

    left_in: list[Any] = []
    left_out: list[Any] = []
    right_out: list[Any] = []
    right_in: list[Any] = []
    for i in range(n_seg):
        ang = (2.0 * math.pi * i) / n_seg
        cos_a = math.cos(ang)
        sin_a = math.sin(ang)
        left_in.append(bm.verts.new(Vector((cx - half_t, cy + inner_r * cos_a, cz + inner_r * sin_a))))
        left_out.append(bm.verts.new(Vector((cx - chamfer_x, cy + radius * cos_a, cz + radius * sin_a))))
        right_out.append(bm.verts.new(Vector((cx + chamfer_x, cy + radius * cos_a, cz + radius * sin_a))))
        right_in.append(bm.verts.new(Vector((cx + half_t, cy + inner_r * cos_a, cz + inner_r * sin_a))))

    created: list[Any] = []
    for i in range(n_seg):
        inext = (i + 1) % n_seg
        created.append(bm.faces.new((left_center, left_in[inext], left_in[i])))
        created.append(bm.faces.new((left_in[i], left_in[inext], left_out[inext], left_out[i])))
        created.append(bm.faces.new((left_out[i], left_out[inext], right_out[inext], right_out[i])))
        created.append(bm.faces.new((right_out[i], right_out[inext], right_in[inext], right_in[i])))
        created.append(bm.faces.new((right_center, right_in[i], right_in[inext])))
    for face in created:
        face.material_index = mat_index
    return cz + radius


def _add_teardrop_bmesh(
    bm: Any,
    center: Any,
    radius: float,
    mat_index: int,
    *,
    n_lat: int = 14,
    n_lon: int = 24,
) -> float:
    """Add a vertically elongated teardrop bead centered at center; returns top Z."""
    from mathutils import Vector

    cx, cy, cz = center.x, center.y, center.z
    z_bot = cz - 1.25 * radius
    z_top = cz + 1.45 * radius

    bot_v = bm.verts.new(Vector((cx, cy, z_bot)))
    top_v = bm.verts.new(Vector((cx, cy, z_top)))

    rings: list[list[Any]] = []
    for j in range(1, n_lat):
        t = j / n_lat
        profile = (math.sin(math.pi * t) * (1.0 - 0.55 * t)) / 0.6755
        lat_r = radius * min(1.0, max(0.0, profile))
        z = z_bot + (z_top - z_bot) * t
        ring: list[Any] = []
        for k in range(n_lon):
            ang = (2.0 * math.pi * k) / n_lon
            ring.append(
                bm.verts.new(Vector((cx + lat_r * math.cos(ang), cy + lat_r * math.sin(ang), z)))
            )
        rings.append(ring)

    created: list[Any] = []
    for k in range(n_lon):
        knext = (k + 1) % n_lon
        created.append(bm.faces.new((bot_v, rings[0][knext], rings[0][k])))
    for j in range(len(rings) - 1):
        r0 = rings[j]
        r1 = rings[j + 1]
        for k in range(n_lon):
            knext = (k + 1) % n_lon
            created.append(bm.faces.new((r0[k], r0[knext], r1[knext], r1[k])))
    for k in range(n_lon):
        knext = (k + 1) % n_lon
        created.append(bm.faces.new((rings[-1][k], rings[-1][knext], top_v)))
    for face in created:
        face.material_index = mat_index
    return z_top


def _add_hook_bmesh(
    bm: Any,
    cx: float,
    cy: float,
    z_top: float,
    hook_length: float,
    drop_radius: float,
    mat_index: int,
    *,
    n_seg: int = 8,
    n_steps: int = 6,
) -> None:
    """Add a thin closed wire connector rising from z_top to z_top + hook_length."""
    from mathutils import Vector

    wire_r = max(0.0004, min(0.0012, drop_radius * 0.12))
    z_start = z_top - wire_r * 0.5
    z_end = z_top + hook_length

    rings: list[list[Any]] = []
    for j in range(n_steps + 1):
        s = j / n_steps
        z = z_start + (z_end - z_start) * s
        # Subtle forward arc along Y so the wire reads as a delicate curved hook
        y_arc = cy - math.sin(math.pi * s) * wire_r * 1.4
        ring: list[Any] = []
        for k in range(n_seg):
            ang = (2.0 * math.pi * k) / n_seg
            ring.append(
                bm.verts.new(Vector((cx + wire_r * math.cos(ang), y_arc + wire_r * math.sin(ang), z)))
            )
        rings.append(ring)

    created: list[Any] = []
    created.append(bm.faces.new(list(reversed(rings[0]))))
    for j in range(n_steps):
        r0 = rings[j]
        r1 = rings[j + 1]
        for k in range(n_seg):
            knext = (k + 1) % n_seg
            created.append(bm.faces.new((r0[k], r0[knext], r1[knext], r1[k])))
    created.append(bm.faces.new(rings[-1]))
    for face in created:
        face.material_index = mat_index


def _measure_ear_anchors(
    rig: Any,
    body_obj: Any,
) -> dict[str, dict[str, Any]] | None:
    """Measure evaluated lobe and outer ear-tip coordinates in rig-local space for L/R ears."""
    import bpy
    from mathutils import Vector

    if body_obj is None or getattr(body_obj, "type", None) != "MESH":
        return None
    vg = body_obj.vertex_groups.get("ears")
    if vg is None:
        return None
    bpy.context.view_layer.update()
    depsgraph = bpy.context.evaluated_depsgraph_get()
    eval_body = body_obj.evaluated_get(depsgraph)
    eval_mesh = eval_body.to_mesh()
    rig_inv = rig.matrix_world.inverted()
    to_rig = rig_inv @ eval_body.matrix_world
    pts_by_side: dict[str, list[Any]] = {"L": [], "R": []}
    try:
        for vert in eval_mesh.vertices:
            for grp in vert.groups:
                if grp.group == vg.index and grp.weight > 0.25:
                    pt = to_rig @ vert.co
                    pts_by_side["L" if pt.x >= 0.0 else "R"].append(pt)
                    break
    finally:
        eval_body.to_mesh_clear()
    if not pts_by_side["L"] or not pts_by_side["R"]:
        return None
    anchors: dict[str, dict[str, Any]] = {}
    for side in ("L", "R"):
        pts = pts_by_side[side]
        tip = max(pts, key=lambda p: abs(p.x))
        lobe = min(pts, key=lambda p: p.z)
        anchors[side] = {
            "tip": Vector((tip.x, tip.y, tip.z)),
            "lobe": Vector((lobe.x, lobe.y, lobe.z)),
        }
    return anchors


def _build_earrings_mesh(
    name: str,
    rig: Any,
    bone_name: str,
    spec: Mapping[str, Any],
    collection: Any,
    *,
    body_obj: Any = None,
) -> Any:
    import bmesh
    from mathutils import Vector

    resolved_bone = _resolve_rig_bone(rig, bone_name)
    pb = rig.pose.bones.get(resolved_bone)
    bone_local_head = Vector(pb.head) if pb is not None else Vector((0.0, 0.0, 0.0))
    # rig.data.bones.head_local is in armature local space (same units as rig-local points)
    arm_data_bone = rig.data.bones.get(resolved_bone)
    if arm_data_bone is not None:
        bone_local_head = Vector(arm_data_bone.head_local)

    anchor_to_ears = bool(spec.get("anchor_to_ears", False))
    ear_anchors = _measure_ear_anchors(rig, body_obj) if anchor_to_ears else None
    if anchor_to_ears and ear_anchors is None:
        raise ValueError(
            f"{name}: anchor_to_ears=True requires a body mesh with an 'ears' vertex group"
        )

    bm = bmesh.new()
    materials: list[Any] = []
    mat_slots: dict[tuple[Any, ...], int] = {}

    def _get_mat_slot(
        role: str,
        rgba: Sequence[float],
        metallic: float,
        roughness: float,
    ) -> int:
        rgba_4 = (
            float(rgba[0]),
            float(rgba[1]),
            float(rgba[2]),
            float(rgba[3]) if len(rgba) == 4 else 1.0,
        )
        key = (
            role,
            tuple(round(c, 6) for c in rgba_4),
            round(float(metallic), 6),
            round(float(roughness), 6),
        )
        if key not in mat_slots:
            idx = len(materials)
            mat = _make_pbr_material(
                f"{name}_{role}_{idx}",
                rgba_4,
                metallic=metallic,
                roughness=roughness,
            )
            materials.append(mat)
            mat_slots[key] = idx
        return mat_slots[key]

    mirror = bool(spec.get("mirror", True))
    for drop in spec["drops"]:
        anchor_kind = str(drop.get("anchor", "offset"))
        ax, ay, az = (float(c) for c in drop.get("anchor_shift", (0.0, 0.0, 0.0)))
        ox, oy, oz = (float(c) for c in drop.get("offset", (0.0, 0.0, 0.0)))
        radius = float(drop["radius"])
        raw_thickness = drop.get("thickness")
        thickness = (
            min(0.02, max(0.0006, radius * 0.35))
            if raw_thickness is None
            else float(raw_thickness)
        )
        shape = drop["shape"]
        rgba = drop["rgba"]
        metallic = float(drop.get("metallic", 0.22))
        roughness = float(drop.get("roughness", 0.32))
        hook_length = float(drop.get("hook_length", 0.008))
        hook_rgba = drop.get("hook_rgba", (0.92, 0.68, 0.16, 1.0))

        drop_mat_idx = _get_mat_slot("drop", rgba, metallic, roughness)
        hook_mat_idx = (
            _get_mat_slot("hook", hook_rgba, 0.25, 0.28)
            if hook_length > 0.0
            else None
        )

        drop_h = radius if shape == "coin" else radius * 1.45
        if anchor_kind != "offset" and ear_anchors is not None:
            sides = ("L", "R") if mirror else ("L",)
            for side in sides:
                sx = 1.0 if side == "L" else -1.0
                anchor_pt = ear_anchors[side][anchor_kind] + Vector((ax * sx, ay, az))
                # Seat hook top slightly inside the ear mesh (0.0018m) so zero gap opens in 3/4 view.
                local_center = Vector(
                    (anchor_pt.x, anchor_pt.y, anchor_pt.z - hook_length - drop_h + 0.0018)
                )
                if shape == "coin":
                    z_top = _add_coin_bmesh(bm, local_center, radius, thickness, drop_mat_idx)
                elif shape == "teardrop":
                    z_top = _add_teardrop_bmesh(bm, local_center, radius, drop_mat_idx)
                else:
                    raise ValueError(f"Unsupported earring drop shape: {shape!r}")
                if hook_mat_idx is not None and hook_length > 0.0:
                    _add_hook_bmesh(
                        bm,
                        local_center.x,
                        local_center.y,
                        z_top,
                        hook_length,
                        radius,
                        hook_mat_idx,
                    )
        else:
            x_signs = (1.0, -1.0) if (mirror and ox != 0.0) else (1.0,)
            for sx in x_signs:
                local_center = bone_local_head + Vector((ox * sx, oy, oz))
                if shape == "coin":
                    z_top = _add_coin_bmesh(bm, local_center, radius, thickness, drop_mat_idx)
                elif shape == "teardrop":
                    z_top = _add_teardrop_bmesh(bm, local_center, radius, drop_mat_idx)
                else:
                    raise ValueError(f"Unsupported earring drop shape: {shape!r}")

                if hook_mat_idx is not None and hook_length > 0.0:
                    _add_hook_bmesh(
                        bm,
                        local_center.x,
                        local_center.y,
                        z_top,
                        hook_length,
                        radius,
                        hook_mat_idx,
                    )

    if pb is not None:
        bmesh.ops.transform(bm, matrix=rig.matrix_world, verts=bm.verts)
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    obj = _create_bmesh_object(name, bm, collection)
    for mat in materials:
        obj.data.materials.append(mat)
    _parent_to_bone(obj, rig, resolved_bone)
    return obj


def _build_cuffs_mesh(
    name: str,
    rig: Any,
    spec: Mapping[str, Any],
    collection: Any,
) -> list[Any]:
    """Build hollow forearm wrist cuffs/bangles/bracers along lowerarm02.<side>."""
    import bmesh
    from mathutils import Vector

    sides = ("R", "L") if spec.get("mirror", True) else (spec.get("side", "R"),)
    base_bone = str(spec.get("bone", "lowerarm02"))

    count = int(spec["count"])
    radius = float(spec["radius"])
    band_width = float(spec["band_width"])
    start_frac = float(spec["start_frac"])
    end_frac = float(spec["end_frac"])

    if count == 1:
        fracs = [0.5 * (start_frac + end_frac)]
    else:
        fracs = [start_frac + (end_frac - start_frac) * (i / (count - 1)) for i in range(count)]

    wall = max(0.002, min(0.0045, radius * 0.12))
    r_out = radius + wall
    r_in = max(0.005, radius - wall * 0.35)
    hw = band_width * 0.5
    n_seg = 24

    mat = _make_pbr_material(
        f"{name}_mat",
        spec["rgba"],
        metallic=float(spec.get("metallic", 0.0)),
        roughness=float(spec.get("roughness", 0.75)),
    )

    created: list[Any] = []
    for side in sides:
        resolved_bone = _resolve_rig_bone(rig, f"{base_bone}.{side}")
        b_head = _bone_world_head(rig, resolved_bone)
        b_tail = _bone_world_tail(rig, resolved_bone)
        axis = b_tail - b_head
        if axis.length < 1e-6:
            raise ValueError(f"Bone {resolved_bone!r} on {rig.name!r} has zero length")
        axis_dir = axis.normalized()
        ref = Vector((0.0, 0.0, 1.0)) if abs(axis_dir.z) < 0.9 else Vector((1.0, 0.0, 0.0))
        u_dir = axis_dir.cross(ref).normalized()
        v_dir = axis_dir.cross(u_dir).normalized()

        bm = bmesh.new()
        for frac in fracs:
            center = b_head + axis * frac
            p0 = center - axis_dir * hw
            p1 = center + axis_dir * hw
            out0: list[Any] = []
            out1: list[Any] = []
            in0: list[Any] = []
            in1: list[Any] = []
            for k in range(n_seg):
                ang = (2.0 * math.pi * k) / n_seg
                radial = u_dir * math.cos(ang) + v_dir * math.sin(ang)
                out0.append(bm.verts.new(p0 + radial * r_out))
                out1.append(bm.verts.new(p1 + radial * r_out))
                in0.append(bm.verts.new(p0 + radial * r_in))
                in1.append(bm.verts.new(p1 + radial * r_in))

            for k in range(n_seg):
                kn = (k + 1) % n_seg
                bm.faces.new((out0[k], out0[kn], out1[kn], out1[k]))
                bm.faces.new((out1[k], out1[kn], in1[kn], in1[k]))
                bm.faces.new((in1[k], in1[kn], in0[kn], in0[k]))
                bm.faces.new((in0[k], in0[kn], out0[kn], out0[k]))

        bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
        obj = _create_bmesh_object(f"{name}_{side}", bm, collection)
        obj.data.materials.append(mat)
        _parent_to_bone(obj, rig, resolved_bone)
        created.append(obj)

    return created


def _build_harness_mesh(
    name: str,
    rig: Any,
    bone_name: str,
    spec: Mapping[str, Any],
    collection: Any,
) -> Any:
    """Build leather waist belt, diagonal cross-strap, and optional hip pouch."""
    import bmesh
    from mathutils import Vector

    resolved_bone = _resolve_rig_bone(rig, bone_name)
    chest_bone = "spine01" if "spine01" in rig.data.bones else resolved_bone
    chest_pos = _bone_world_head(rig, chest_bone)
    chest_top = _bone_world_tail(rig, chest_bone, fallback=chest_pos + Vector((0.0, 0.0, 0.17)))
    waist_pos = _bone_world_head(rig, "spine05", fallback=chest_pos - Vector((0.0, 0.0, 0.36)))
    waist_top = _bone_world_tail(rig, "spine05", fallback=waist_pos + Vector((0.0, 0.0, 0.08)))

    waist_z = waist_top.z + 0.025
    torso_cy = waist_pos.y - 0.028
    chest_r = float(spec["chest_radius"])
    waist_r = float(spec["waist_radius"])
    strap_width = float(spec["strap_width"])
    belt_width = float(spec["belt_width"])
    cross_strap = bool(spec.get("cross_strap", True))
    strap_side = str(spec.get("strap_side", "R"))
    waist_belt = bool(spec.get("waist_belt", True))
    pouch_side = spec.get("pouch_side")

    rx = waist_r * 1.32
    ry = waist_r * 1.08
    belt_thick = 0.009
    rx_outer = rx + belt_thick

    bm = bmesh.new()

    if waist_belt:
        half_h = belt_width * 0.5
        n_seg = 36

        out_bot: list[Any] = []
        out_top: list[Any] = []
        in_bot: list[Any] = []
        in_top: list[Any] = []
        for k in range(n_seg):
            ang = (2.0 * math.pi * k) / n_seg
            ca, sa = math.cos(ang), math.sin(ang)
            x_in = waist_pos.x + rx * ca
            y_in = torso_cy + ry * sa
            x_out = waist_pos.x + rx_outer * ca
            y_out = torso_cy + (ry + belt_thick) * sa
            in_bot.append(bm.verts.new(Vector((x_in, y_in, waist_z - half_h))))
            in_top.append(bm.verts.new(Vector((x_in, y_in, waist_z + half_h))))
            out_bot.append(bm.verts.new(Vector((x_out, y_out, waist_z - half_h))))
            out_top.append(bm.verts.new(Vector((x_out, y_out, waist_z + half_h))))

        for k in range(n_seg):
            kn = (k + 1) % n_seg
            for f in (
                bm.faces.new((out_bot[k], out_bot[kn], out_top[kn], out_top[k])),
                bm.faces.new((out_top[k], out_top[kn], in_top[kn], in_top[k])),
                bm.faces.new((in_top[k], in_top[kn], in_bot[kn], in_bot[k])),
                bm.faces.new((in_bot[k], in_bot[kn], out_bot[kn], out_bot[k])),
            ):
                f.material_index = 0

        buckle_center = Vector((waist_pos.x, torso_cy - (ry + belt_thick + 0.003), waist_z))
        _add_box_bmesh(
            bm,
            buckle_center,
            (0.044, 0.014, belt_width * 1.15),
            mat_index=1,
            bevel=0.002,
        )

    if cross_strap:
        s_sign = -1.0 if strap_side == "R" else 1.0
        clav_bone = f"clavicle.{strap_side}"
        if clav_bone in rig.data.bones:
            clav_tail = _bone_world_tail(rig, clav_bone)
            x_sh = clav_tail.x
            y_sh = clav_tail.y
            z_sh = clav_tail.z + 0.075
        else:
            x_sh = chest_pos.x + s_sign * chest_r * 0.60
            y_sh = torso_cy + 0.015
            z_sh = chest_top.z

        x_hip = waist_pos.x - s_sign * (rx_outer + 0.006)
        z_hip = waist_z
        chest_depth_ratio = float(spec.get("chest_depth_ratio", 0.86))
        chest_cy = waist_pos.y - 0.028
        ry_chest = chest_r * chest_depth_ratio * 1.07
        n_loop = 48

        loop_pts: list[Any] = []
        for k in range(n_loop):
            theta = (2.0 * math.pi * k) / n_loop
            u = 0.5 * (1.0 - math.cos(theta))
            sin_t = math.sin(theta)
            shaped_sin = math.copysign(abs(sin_t) ** 0.76, sin_t)
            y_mid = y_sh + (torso_cy - y_sh) * u
            y_center = y_mid + (chest_cy - 0.5 * (y_sh + torso_cy)) * (sin_t * sin_t)
            x = x_sh + (x_hip - x_sh) * u
            y = y_center - ry_chest * shaped_sin
            z = z_sh + (z_hip - z_sh) * u
            loop_pts.append(Vector((x, y, z)))

        torso_mid_z = 0.5 * (z_sh + z_hip) - 0.05
        hw = strap_width * 0.5
        thick = 0.008
        strap_rings: list[tuple[Any, Any, Any, Any]] = []
        for k in range(n_loop):
            pt = loop_pts[k]
            t_vec = (loop_pts[(k + 1) % n_loop] - loop_pts[(k - 1) % n_loop]).normalized()
            radial = Vector((pt.x - chest_pos.x, pt.y - torso_cy, pt.z - torso_mid_z))
            out_dir = radial - t_vec * radial.dot(t_vec)
            if out_dir.length < 1e-5:
                out_dir = Vector((0.0, -1.0, 0.0))
            else:
                out_dir.normalize()
            width_dir = t_vec.cross(out_dir).normalized()
            v_il = bm.verts.new(pt - width_dir * hw)
            v_ir = bm.verts.new(pt + width_dir * hw)
            v_or = bm.verts.new(pt + width_dir * hw + out_dir * thick)
            v_ol = bm.verts.new(pt - width_dir * hw + out_dir * thick)
            strap_rings.append((v_il, v_ir, v_or, v_ol))

        for k in range(n_loop):
            kn = (k + 1) % n_loop
            a = strap_rings[k]
            b = strap_rings[kn]
            for idx in range(4):
                inext = (idx + 1) % 4
                f = bm.faces.new((a[idx], a[inext], b[inext], b[idx]))
                f.material_index = 0

    if pouch_side in _SIDES:
        p_sign = -1.0 if pouch_side == "R" else 1.0
        p_cx = waist_pos.x + p_sign * (rx_outer + 0.015 + 0.0225)
        p_cy = torso_cy + 0.010
        p_cz = waist_z - 0.030
        _add_box_bmesh(
            bm,
            Vector((p_cx, p_cy, p_cz)),
            (0.045, 0.095, 0.110),
            mat_index=0,
            bevel=0.005,
        )
        flap_cx = p_cx + p_sign * 0.003
        flap_cz = p_cz + 0.036
        _add_box_bmesh(
            bm,
            Vector((flap_cx, p_cy, flap_cz)),
            (0.048, 0.099, 0.044),
            mat_index=0,
            bevel=0.004,
        )
        clasp_cx = p_cx + p_sign * 0.027
        _add_box_bmesh(
            bm,
            Vector((clasp_cx, p_cy, flap_cz - 0.018)),
            (0.008, 0.018, 0.014),
            mat_index=1,
            bevel=0.001,
        )

    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    obj = _create_bmesh_object(name, bm, collection)
    obj.data.materials.append(
        _make_pbr_material(f"{name}_mat", spec["rgba"], metallic=0.0, roughness=0.72)
    )
    if waist_belt or pouch_side is not None:
        obj.data.materials.append(
            _make_pbr_material(
                f"{name}_buckle_mat",
                spec["buckle_rgba"],
                metallic=0.25,
                roughness=0.30,
            )
        )

    parent_bone = (
        "spine05"
        if (bone_name == "spine01" and not cross_strap and "spine05" in rig.data.bones)
        else resolved_bone
    )
    _parent_to_bone(obj, rig, parent_bone)
    return obj


def _build_bodice_ornaments_mesh(
    name: str,
    rig: Any,
    bone_name: str,
    spec: Mapping[str, Any],
    collection: Any,
) -> Any:
    """Build curved rows of ornamental coins/discs across the front chest or waist."""
    import bmesh
    from mathutils import Vector

    resolved_bone = _resolve_rig_bone(rig, bone_name)
    anchor = _bone_world_head(rig, resolved_bone)

    bm = bmesh.new()
    used_accent = False
    n_seg = 16

    for row in spec["rows"]:
        z_off = float(row["z_offset"])
        sag = float(row["sag"])
        y_front = float(row["y_front"])
        x_span = float(row["x_span"])
        count = int(row["count"])
        radius = float(row["radius"])
        accent_every = int(row["accent_every"])

        half_t = max(0.001, radius * 0.18)
        for idx in range(count):
            u = -1.0 + 2.0 * (idx / (count - 1))
            cx = anchor.x + u * x_span
            cy = anchor.y + y_front + 0.015 * (u * u)
            cz = anchor.z + z_off - sag * (1.0 - u * u)

            yaw = u * 0.45
            normal = Vector((math.sin(yaw), -math.cos(yaw), 0.0)).normalized()
            tan_x = Vector((math.cos(yaw), math.sin(yaw), 0.0)).normalized()
            tan_z = Vector((0.0, 0.0, 1.0))

            is_accent = accent_every > 0 and idx % accent_every == (accent_every // 2)
            if is_accent:
                used_accent = True
            mat_idx = 1 if is_accent else 0
            center = Vector((cx, cy, cz))
            back_c = bm.verts.new(center - normal * half_t)
            front_c = bm.verts.new(center + normal * half_t)
            ring_b: list[Any] = []
            ring_f: list[Any] = []
            for k in range(n_seg):
                ang = (2.0 * math.pi * k) / n_seg
                radial = tan_x * (math.cos(ang) * radius) + tan_z * (math.sin(ang) * radius)
                ring_b.append(bm.verts.new(center - normal * half_t + radial))
                ring_f.append(bm.verts.new(center + normal * half_t + radial))

            created: list[Any] = []
            for k in range(n_seg):
                kn = (k + 1) % n_seg
                created.append(bm.faces.new((back_c, ring_b[kn], ring_b[k])))
                created.append(bm.faces.new((ring_b[k], ring_b[kn], ring_f[kn], ring_f[k])))
                created.append(bm.faces.new((front_c, ring_f[k], ring_f[kn])))
            for f in created:
                f.material_index = mat_idx

    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    obj = _create_bmesh_object(name, bm, collection)
    obj.data.materials.append(
        _make_pbr_material(
            f"{name}_mat",
            spec["rgba"],
            metallic=float(spec.get("metallic", 0.22)),
            roughness=float(spec.get("roughness", 0.28)),
        )
    )
    if used_accent:
        obj.data.materials.append(
            _make_pbr_material(
                f"{name}_accent_mat",
                spec["accent_rgba"],
                metallic=0.05,
                roughness=0.22,
            )
        )
    _parent_to_bone(obj, rig, resolved_bone)
    return obj


def _cloak_back_max_y(
    cloak_objs: Sequence[Any],
    center_x: float,
    z_min: float,
    z_max: float,
    x_half_span: float = 0.28,
) -> float | None:
    """Measure the rearmost (+Y) world coordinate of outerwear cloaks within a Z/X band."""
    max_y: float | None = None
    for cobj in cloak_objs:
        if getattr(cobj, "type", None) != "MESH" or getattr(cobj, "data", None) is None:
            continue
        mw = cobj.matrix_world
        for v in cobj.data.vertices:
            pt = mw @ v.co
            if z_min <= pt.z <= z_max and abs(pt.x - center_x) <= x_half_span:
                if max_y is None or pt.y > max_y:
                    max_y = float(pt.y)
    return max_y


def _build_archery_carry_mesh(
    name: str,
    rig: Any,
    bone_name: str,
    spec: Mapping[str, Any],
    collection: Any,
    *,
    cloak_objs: Sequence[Any] = (),
) -> Any:
    """Build back quiver with protruding arrows and outer recurve bow clearing any worn cloak."""
    import bmesh
    from mathutils import Vector

    resolved_bone = _resolve_rig_bone(rig, bone_name)
    spine_head = _bone_world_head(rig, resolved_bone)
    spine_tail = _bone_world_tail(rig, resolved_bone, fallback=spine_head + Vector((0.0, 0.0, 0.17)))

    side = str(spec.get("side", "L"))
    s_sign = 1.0 if side == "L" else -1.0
    quiver_len = float(spec["quiver_length"])
    bow_len = float(spec["bow_length"])
    cloak_clearance = float(spec.get("cloak_clearance", 0.028))
    side_shift = float(spec.get("side_shift", 0.0))
    back_shift = float(spec.get("back_shift", 0.0))

    bm = bmesh.new()

    q_top_z = spine_tail.z + 0.045
    q_bot_z = q_top_z - quiver_len * 0.90
    q_top_y = spine_head.y + 0.135 + back_shift
    q_bot_y = spine_head.y + 0.175 + back_shift
    z_grip = spine_head.z - 0.08
    bow_y_base = spine_head.y + 0.165 + back_shift

    if cloak_objs:
        # Measure upper and lower torso cloak surfaces so quiver and bow ride cleanly outside the drape.
        upper_back = _cloak_back_max_y(cloak_objs, spine_head.x, q_top_z - 0.18, q_top_z + 0.06, x_half_span=0.28)
        lower_back = _cloak_back_max_y(cloak_objs, spine_head.x, q_bot_z - 0.06, q_bot_z + 0.22, x_half_span=0.28)
        bow_back = _cloak_back_max_y(cloak_objs, spine_head.x, z_grip - bow_len * 0.35, z_grip + bow_len * 0.35, x_half_span=0.30)
        if upper_back is not None:
            q_top_y = max(q_top_y, upper_back + cloak_clearance + 0.043)
        if lower_back is not None:
            q_bot_y = max(q_bot_y, lower_back + cloak_clearance + 0.028)
        if bow_back is not None:
            bow_y_base = max(bow_y_base, bow_back + cloak_clearance + 0.022)

    # 1. Diagonal leather quiver behind upper back (+Y), top opening above shoulder.
    q_top = Vector((spine_head.x + s_sign * (0.145 + side_shift), q_top_y, q_top_z))
    q_bot = Vector((spine_head.x - s_sign * 0.085, q_bot_y, q_bot_z))
    q_axis = (q_top - q_bot).normalized()
    q_pts = [q_bot.lerp(q_top, i / 10) for i in range(11)]
    q_radii = [0.024 + 0.014 * (i / 10) for i in range(11)]
    _add_tube_bmesh(bm, q_pts, q_radii, mat_index=0, n_ring=14)

    # Rim collar around quiver top opening
    rim_pts = [q_top - q_axis * 0.018, q_top + q_axis * 0.004]
    _add_tube_bmesh(bm, rim_pts, [0.043, 0.043], mat_index=0, n_ring=14)

    # 2. Five arrow shafts with pale fletchings protruding ~12 cm out the quiver top.
    ref = Vector((0.0, 0.0, 1.0)) if abs(q_axis.z) < 0.9 else Vector((1.0, 0.0, 0.0))
    q_u = q_axis.cross(ref).normalized()
    q_v = q_axis.cross(q_u).normalized()
    arrow_offsets = [
        (0.0, 0.0),
        (0.016, 0.010),
        (-0.016, 0.010),
        (0.014, -0.014),
        (-0.014, -0.014),
    ]
    for idx, (ou, ov) in enumerate(arrow_offsets):
        lateral = q_u * ou + q_v * ov
        a_base = q_top - q_axis * 0.10 + lateral
        protrude = 0.115 + 0.012 * ((idx % 3) - 1)
        a_tip = q_top + q_axis * protrude + lateral * 1.15
        a_dir = (a_tip - a_base).normalized()
        _add_tube_bmesh(bm, [a_base, a_tip], [0.0032, 0.0032], mat_index=1, n_ring=6)

        fletch_start = a_tip - a_dir * 0.060
        fletch_end = a_tip - a_dir * 0.008
        _add_tube_bmesh(
            bm,
            [fletch_start, 0.5 * (fletch_start + fletch_end), fletch_end],
            [(0.0035, 0.011), (0.004, 0.013), (0.0035, 0.006)],
            mat_index=2,
            n_ring=6,
        )

    # 3. Curved wooden recurve bow slung vertically OUTSIDE the quiver and cloak.
    x_grip = spine_head.x + s_sign * (0.215 + side_shift)
    y_grip = max(bow_y_base, max(q_top_y, q_bot_y) + 0.018)
    n_bow = 28
    bow_pts: list[Any] = []
    bow_radii: list[tuple[float, float]] = []
    for k in range(n_bow + 1):
        u = -1.0 + 2.0 * (k / n_bow)
        z_b = z_grip + u * (bow_len * 0.48)
        y_b = y_grip + 0.095 * (u * u) - 0.115 * (abs(u) ** 6)
        x_b = x_grip + s_sign * (0.045 * (u * u) - 0.012 * u)
        bow_pts.append(Vector((x_b, y_b, z_b)))
        taper = 1.0 - 0.48 * (abs(u) ** 1.4)
        bow_radii.append((0.014 * taper, 0.018 * taper))
    _add_tube_bmesh(bm, bow_pts, bow_radii, mat_index=1, n_ring=8)

    # Bowstring connecting upper and lower recurve tips
    _add_tube_bmesh(
        bm,
        [bow_pts[1], bow_pts[-2]],
        [0.0022, 0.0022],
        mat_index=2,
        n_ring=6,
    )

    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    obj = _create_bmesh_object(name, bm, collection)
    obj.data.materials.append(
        _make_pbr_material(
            f"{name}_quiver_mat",
            spec["quiver_rgba"],
            metallic=0.0,
            roughness=0.78,
        )
    )
    obj.data.materials.append(
        _make_pbr_material(
            f"{name}_bow_mat",
            spec["bow_rgba"],
            metallic=0.0,
            roughness=0.58,
        )
    )
    obj.data.materials.append(
        _make_pbr_material(
            f"{name}_fletching_mat",
            spec["fletching_rgba"],
            metallic=0.0,
            roughness=0.88,
        )
    )
    _parent_to_bone(obj, rig, resolved_bone)
    return obj


def _build_billowy_sleeves_mesh(
    name: str,
    rig: Any,
    spec: Mapping[str, Any],
    collection: Any,
) -> list[Any]:
    """Build closed-manifold gathered billowy sleeves skinned to upper/lower arm bones."""
    import bmesh
    from mathutils import Vector

    sides = ("L", "R") if spec.get("mirror", True) else (str(spec.get("side", "R")),)
    sh_r = float(spec["shoulder_radius"])
    bi_r = float(spec["bicep_radius"])
    el_r = float(spec["elbow_radius"])
    wr_r = float(spec["wrist_radius"])
    fold_amp = float(spec["fold_amp"])
    roughness = float(spec["roughness"])
    trim_rgba = spec.get("trim_rgba")
    has_trim = trim_rgba is not None

    mat_main = _make_matte_material(f"{name}_mat", spec["rgba"], roughness=roughness)
    mat_trim = (
        _make_matte_material(f"{name}_trim_mat", trim_rgba, roughness=max(0.55, roughness - 0.1))
        if has_trim
        else None
    )

    created: list[Any] = []
    n_seg = 24
    for side in sides:
        sgn = 1.0 if side == "L" else -1.0
        b_upper_name = _resolve_rig_bone(rig, f"upperarm01.{side}")
        b_lower_name = _resolve_rig_bone(rig, f"lowerarm01.{side}")
        b_fore_name = _resolve_rig_bone(rig, f"lowerarm02.{side}")

        p_sh = _bone_world_head(rig, b_upper_name)
        p_el = _bone_world_head(rig, b_lower_name)
        p_wr = _bone_world_tail(rig, b_fore_name)

        # Tuck root slightly inward/upward into armhole so zero open edge appears.
        p_sh_tuck = p_sh + Vector((-0.028 * sgn, 0.0, 0.024))
        knots = [
            (0.00, p_sh_tuck, sh_r * 0.85),
            (0.07, p_sh_tuck.lerp(p_el, 0.10), sh_r * 1.12),
            (0.22, p_sh.lerp(p_el, 0.34), bi_r * 0.96),
            (0.38, p_sh.lerp(p_el, 0.68), bi_r),
            (0.52, p_el, el_r),
            (0.68, p_el.lerp(p_wr, 0.34), el_r * 0.92),
            (0.84, p_el.lerp(p_wr, 0.72), bi_r * 0.94),
            (0.94, p_el.lerp(p_wr, 0.91), wr_r * 1.28),
            (1.00, p_wr, wr_r),
        ]

        bm = bmesh.new()
        rings: list[list[Any]] = []
        ring_ts: list[float] = []
        for ri, (t, center, base_r) in enumerate(knots):
            if ri == 0:
                tangent = (knots[1][1] - center).normalized()
            elif ri == len(knots) - 1:
                tangent = (center - knots[-2][1]).normalized()
            else:
                tangent = (knots[ri + 1][1] - knots[ri - 1][1]).normalized()
            up_ref = Vector((0.0, 0.0, 1.0)) if abs(tangent.z) < 0.9 else Vector((1.0, 0.0, 0.0))
            u = tangent.cross(up_ref).normalized()
            v = tangent.cross(u).normalized()
            amp = fold_amp if 0.08 < t < 0.94 else fold_amp * 0.25
            ring: list[Any] = []
            for si in range(n_seg):
                ang = 2.0 * math.pi * si / n_seg
                ripple = amp * math.sin(6.0 * ang + t * 5.0 * sgn) + (amp * 0.45) * math.cos(
                    3.0 * ang - t * 3.0
                )
                r = base_r + ripple
                ring.append(bm.verts.new(center + (u * math.cos(ang) + v * math.sin(ang)) * r))
            rings.append(ring)
            ring_ts.append(t)

        for ri in range(len(rings) - 1):
            r0, r1 = rings[ri], rings[ri + 1]
            is_cuff = has_trim and ring_ts[ri] >= 0.92
            for si in range(n_seg):
                sn = (si + 1) % n_seg
                f = bm.faces.new((r0[si], r0[sn], r1[sn], r1[si]))
                f.material_index = 1 if is_cuff else 0
        bm.faces.new(rings[0][::-1]).material_index = 0
        bm.faces.new(rings[-1]).material_index = 1 if has_trim else 0

        bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
        obj = _create_bmesh_object(f"{name}_{side}", bm, collection)
        for poly in obj.data.polygons:
            poly.use_smooth = True
        obj.data.materials.append(mat_main)
        if mat_trim is not None:
            obj.data.materials.append(mat_trim)

        # Skin sleeve smoothly to upperarm01 / lowerarm01 / lowerarm02 so arbitrary poses never clip.
        vg_up = obj.vertex_groups.new(name=b_upper_name)
        vg_lo = obj.vertex_groups.new(name=b_lower_name)
        vg_fa = obj.vertex_groups.new(name=b_fore_name)
        for ri, t in enumerate(ring_ts):
            indices = [ri * n_seg + si for si in range(n_seg)]
            if t <= 0.40:
                w_up, w_lo, w_fa = 1.0, 0.0, 0.0
            elif t <= 0.62:
                blend = _smoothstep(0.40, 0.62, t)
                w_up, w_lo, w_fa = 1.0 - blend, blend, 0.0
            elif t <= 0.80:
                blend = _smoothstep(0.62, 0.80, t)
                w_up, w_lo, w_fa = 0.0, 1.0 - blend, blend
            else:
                w_up, w_lo, w_fa = 0.0, 0.0, 1.0
            if w_up > 0.0:
                vg_up.add(indices, w_up, "REPLACE")
            if w_lo > 0.0:
                vg_lo.add(indices, w_lo, "REPLACE")
            if w_fa > 0.0:
                vg_fa.add(indices, w_fa, "REPLACE")

        obj.parent = rig
        obj.matrix_parent_inverse = rig.matrix_world.inverted()
        arm_mod = obj.modifiers.new("SleeveArmature", "ARMATURE")
        arm_mod.object = rig
        created.append(obj)
    return created


def _build_brow_scar_mesh(
    name: str,
    rig: Any,
    bone_name: str,
    spec: Mapping[str, Any],
    collection: Any,
    *,
    body_obj: Any = None,
    eyebrow_obj: Any = None,
) -> Any:
    """Build a surface-projected crossed X-scar above one brow (with optional sub-eye/cheek cuts)."""
    import bpy
    import bmesh
    from mathutils import Vector
    from mathutils.bvhtree import BVHTree

    resolved_bone = _resolve_rig_bone(rig, bone_name)
    side = str(spec.get("side", "R"))
    sx = -1.0 if side == "R" else 1.0
    scale_val = float(spec.get("scale", 1.0))
    include_cheek_cuts = bool(spec.get("include_cheek_cuts", True))

    bpy.context.view_layer.update()
    depsgraph = bpy.context.evaluated_depsgraph_get()
    head_head = _bone_world_head(rig, resolved_bone)

    # Anchor above the anatomical brow center using eyebrow mesh if available.
    brow_center = head_head + Vector((sx * 0.028, -0.105, 0.095))
    brow_z = brow_center.z
    if eyebrow_obj is not None and getattr(eyebrow_obj, "data", None) is not None:
        side_pts = [
            eyebrow_obj.matrix_world @ v.co
            for v in eyebrow_obj.data.vertices
            if (eyebrow_obj.matrix_world @ v.co).x * sx > 0.005
        ]
        if side_pts:
            brow_center = sum(side_pts, Vector()) / len(side_pts)
            brow_z = max(p.z for p in side_pts)

    tree: Any = None
    if body_obj is not None and getattr(body_obj, "type", None) == "MESH":
        eval_body = body_obj.evaluated_get(depsgraph)
        bm_body = bmesh.new()
        try:
            bm_body.from_object(eval_body, depsgraph)
            bm_body.transform(eval_body.matrix_world)
            tree = BVHTree.FromBMesh(bm_body)
        finally:
            bm_body.free()

    def _project_skin(pt: Any) -> tuple[Any, Any]:
        if tree is not None:
            loc, norm, _, _ = tree.find_nearest(pt)
            if loc is not None and norm is not None:
                n = norm.normalized()
                if n.y > 0.0:
                    n = -n
                return loc + n * 0.0014, n
        return pt, Vector((0.0, -1.0, 0.0))

    bm = bmesh.new()

    def _add_ribbon(p0: Any, p1: Any, half_w: float, samples: int = 8) -> None:
        left_v: list[Any] = []
        right_v: list[Any] = []
        for i in range(samples + 1):
            t = i / samples
            base_pt = p0.lerp(p1, t)
            surf_pt, norm = _project_skin(base_pt)
            tangent = (p1 - p0).normalized()
            side_vec = tangent.cross(norm)
            if side_vec.length < 1e-6:
                side_vec = Vector((1.0, 0.0, 0.0))
            side_vec.normalize()
            taper = math.sin(math.pi * max(0.08, min(0.92, t))) ** 0.45
            hw = half_w * taper
            left_v.append(bm.verts.new(surf_pt - side_vec * hw))
            right_v.append(bm.verts.new(surf_pt + side_vec * hw))
        for i in range(samples):
            bm.faces.new((left_v[i], right_v[i], right_v[i + 1], left_v[i + 1]))

    cx = brow_center.x
    cy = brow_center.y - 0.015
    cz = brow_z + 0.020 * scale_val
    span_x = 0.014 * scale_val
    span_z = 0.018 * scale_val
    _add_ribbon(
        Vector((cx - span_x, cy, cz - span_z)),
        Vector((cx + span_x, cy, cz + span_z)),
        0.0018 * scale_val,
    )
    _add_ribbon(
        Vector((cx - span_x, cy, cz + span_z)),
        Vector((cx + span_x, cy, cz - span_z)),
        0.0018 * scale_val,
    )

    if include_cheek_cuts:
        # Short vertical cut beneath the lower eyelid and slanted cheek scratch (never overlapping the eye).
        _add_ribbon(
            Vector((cx - sx * 0.004 * scale_val, cy, brow_z - 0.036 * scale_val)),
            Vector((cx + sx * 0.006 * scale_val, cy, brow_z - 0.064 * scale_val)),
            0.0012 * scale_val,
            samples=5,
        )
        _add_ribbon(
            Vector((cx + sx * 0.014 * scale_val, cy + 0.010, brow_z - 0.038 * scale_val)),
            Vector((cx + sx * 0.022 * scale_val, cy + 0.016, brow_z - 0.072 * scale_val)),
            0.0012 * scale_val,
            samples=5,
        )

    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    obj = _create_bmesh_object(name, bm, collection)
    obj.data.materials.append(
        _make_matte_material(f"{name}_mat", spec["rgba"], roughness=float(spec["roughness"]))
    )
    _parent_to_bone(obj, rig, resolved_bone)
    return obj


def _assemble_rigid_cluster(
    appended: list[Any],
    cluster_cfg: Mapping[str, Any],
    collection: Any,
) -> Any:
    """Group matching member meshes (and their _InkBackplate children) under one locked pivot empty on the anchor."""
    import bpy
    from mathutils import Vector

    anchor_needle = str(cluster_cfg["anchor_match"]).casefold()
    anchor_objs = [
        obj
        for obj in appended
        if getattr(obj, "type", None) == "MESH" and anchor_needle in obj.name.casefold()
    ]
    if not anchor_objs:
        raise ValueError(
            f"rigid_cluster anchor_match {cluster_cfg['anchor_match']!r} matched no appended meshes"
        )
    anchor_obj = anchor_objs[0]

    bpy.context.view_layer.update()
    anchor_pts = [anchor_obj.matrix_world @ v.co for v in anchor_obj.data.vertices]
    if not anchor_pts:
        pivot_w = anchor_obj.matrix_world.translation.copy()
    elif cluster_cfg.get("anchor_side") == "R":
        min_x = min(p.x for p in anchor_pts)
        side_pts = [p for p in anchor_pts if p.x <= min_x + 0.018]
        pivot_w = sum(side_pts, Vector()) / len(side_pts)
    elif cluster_cfg.get("anchor_side") == "L":
        max_x = max(p.x for p in anchor_pts)
        side_pts = [p for p in anchor_pts if p.x >= max_x - 0.018]
        pivot_w = sum(side_pts, Vector()) / len(side_pts)
    else:
        pivot_w = sum(anchor_pts, Vector()) / len(anchor_pts)

    member_needles = tuple(str(m).casefold() for m in cluster_cfg["members"])
    members = [
        obj
        for obj in appended
        if getattr(obj, "type", None) == "MESH"
        and any(n in obj.name.casefold() for n in member_needles)
    ]
    if not members:
        raise ValueError(
            f"rigid_cluster members {list(cluster_cfg['members'])!r} matched no appended meshes"
        )
    member_set = set(members)
    # Include any direct child (e.g. generated _InkBackplate) attached to a matched member.
    for obj in list(members):
        for child in list(getattr(obj, "children", ())):
            if child not in member_set:
                members.append(child)
                member_set.add(child)

    assembly = bpy.data.objects.new(str(cluster_cfg["name"]), None)
    assembly.empty_display_type = "PLAIN_AXES"
    assembly.empty_display_size = 0.025
    collection.objects.link(assembly)
    assembly.matrix_world.translation = pivot_w
    bpy.context.view_layer.update()

    # Parent the rigid assembly directly to the anchor mesh (e.g. hatband rope knot) preserving world coords.
    assembly_mw = assembly.matrix_world.copy()
    assembly.parent = anchor_obj
    assembly.matrix_parent_inverse = anchor_obj.matrix_world.inverted()
    assembly.matrix_world = assembly_mw

    lock = bool(cluster_cfg.get("lock_transforms", True))
    if lock:
        assembly.lock_location = (True, True, True)
        assembly.lock_rotation = (True, True, True)
        assembly.lock_scale = (True, True, True)

    inv_assembly = assembly.matrix_world.inverted()
    for obj in members:
        # Preserve relative parent-child hierarchy when a child already belongs to another member in the set.
        if obj.parent in member_set:
            if lock:
                obj.lock_location = (True, True, True)
                obj.lock_rotation = (True, True, True)
                obj.lock_scale = (True, True, True)
            continue
        omw = obj.matrix_world.copy()
        obj.parent = assembly
        obj.matrix_parent_inverse = inv_assembly
        obj.matrix_world = omw
        if lock:
            obj.lock_location = (True, True, True)
            obj.lock_rotation = (True, True, True)
            obj.lock_scale = (True, True, True)

    bpy.context.view_layer.update()
    appended.append(assembly)
    return assembly


def _apply_child_tweaks(appended: Sequence[Any], tweaks: Sequence[Mapping[str, Any]]) -> None:
    """Rotate matching appended meshes around their evaluated centroid and translate in world space."""
    import bpy
    from mathutils import Euler, Matrix, Vector

    bpy.context.view_layer.update()
    for tweak in tweaks:
        needle = str(tweak["match"]).casefold()
        targets = [
            obj
            for obj in appended
            if getattr(obj, "type", None) == "MESH" and needle in obj.name.casefold()
        ]
        if not targets:
            warnings.warn(
                f"child_tweaks match {tweak['match']!r} matched no appended meshes",
                UserWarning,
                stacklevel=2,
            )
            continue
        all_pts: list[Any] = []
        for obj in targets:
            mw = obj.matrix_world
            all_pts.extend(mw @ v.co for v in obj.data.vertices)
        if not all_pts:
            continue
        pivot_w = sum(all_pts, Vector()) / len(all_pts)
        rx, ry, rz = (math.radians(float(a)) for a in tweak["rotate_deg"])
        ox, oy, oz = (float(c) for c in tweak["offset"])
        delta_w = (
            Matrix.Translation(pivot_w + Vector((ox, oy, oz)))
            @ Euler((rx, ry, rz), "XYZ").to_matrix().to_4x4()
            @ Matrix.Translation(-pivot_w)
        )
        for obj in targets:
            omw = obj.matrix_world.copy()
            omw_inv = omw.inverted()
            for vert in obj.data.vertices:
                vert.co = omw_inv @ (delta_w @ (omw @ vert.co))
            obj.data.update()
    bpy.context.view_layer.update()


def _strip_drivers(datablock: Any) -> None:
    anim = getattr(datablock, "animation_data", None)
    if anim is None:
        return
    drivers = getattr(anim, "drivers", None)
    if drivers:
        for fcurve in list(drivers):
            drivers.remove(fcurve)
        if hasattr(datablock, "animation_data_clear") and not getattr(anim, "action", None):
            datablock.animation_data_clear()


def _collect_collections_postorder(root_col: Any, _seen: set[int] | None = None) -> list[Any]:
    seen = _seen if _seen is not None else set()
    cid = id(root_col)
    if cid in seen:
        return []
    seen.add(cid)
    out: list[Any] = []
    for child in list(getattr(root_col, "children", [])):
        out.extend(_collect_collections_postorder(child, seen))
    out.append(root_col)
    return out


def _match_material_override(
    mat_name: str,
    overrides: Mapping[str, Mapping[str, Any]],
    folded_overrides: Mapping[str, tuple[str, Mapping[str, Any]]],
) -> tuple[str, Mapping[str, Any]] | None:
    if mat_name in overrides:
        return mat_name, overrides[mat_name]
    stripped = _BLENDER_SUFFIX_RE.sub("", mat_name)
    if stripped in overrides:
        return stripped, overrides[stripped]
    folded_name = mat_name.casefold()
    if folded_name in folded_overrides:
        return folded_overrides[folded_name]
    folded_stripped = stripped.casefold()
    if folded_stripped in folded_overrides:
        return folded_overrides[folded_stripped]
    return None


def _apply_blend_material_overrides(
    objects: Sequence[Any],
    overrides: Mapping[str, Mapping[str, Any]],
) -> int:
    """Update matching Principled BSDF materials on appended blend objects in-place."""
    if not overrides:
        return 0
    folded_overrides = {k.casefold(): (k, v) for k, v in overrides.items()}
    seen_mats: set[int] = set()
    matched_keys: set[str] = set()
    updated = 0

    for obj in objects:
        if getattr(obj, "type", None) != "MESH":
            continue
        data = getattr(obj, "data", None)
        if data is None:
            continue
        for mat in list(getattr(data, "materials", []) or []):
            if mat is None or id(mat) in seen_mats:
                continue
            seen_mats.add(id(mat))
            match = _match_material_override(mat.name, overrides, folded_overrides)
            if match is None:
                continue
            matched_key, ov = match
            matched_keys.add(matched_key)

            raw_rgba = ov["rgba"]
            rgba = (
                float(raw_rgba[0]),
                float(raw_rgba[1]),
                float(raw_rgba[2]),
                float(raw_rgba[3]) if len(raw_rgba) == 4 else 1.0,
            )
            if hasattr(mat, "diffuse_color"):
                mat.diffuse_color = rgba
            if getattr(mat, "node_tree", None) is None and not getattr(mat, "use_nodes", False):
                mat.use_nodes = True
            nt = getattr(mat, "node_tree", None)
            if nt is None:
                updated += 1
                continue

            nodes = getattr(nt, "nodes", None) or []
            links = getattr(nt, "links", None)
            bsdf_nodes = [
                n
                for n in nodes
                if getattr(n, "bl_idname", None) == "ShaderNodeBsdfPrincipled"
                or getattr(n, "type", None) == "BSDF_PRINCIPLED"
            ]
            if not bsdf_nodes and hasattr(nodes, "get"):
                fallback_bsdf = nodes.get("Principled BSDF")
                if fallback_bsdf is not None:
                    bsdf_nodes = [fallback_bsdf]

            if not bsdf_nodes:
                continue

            def _set_socket(
                bsdf_node: Any,
                socket_name: str,
                value: Any,
                *,
                unlink: bool = True,
            ) -> None:
                inputs = getattr(bsdf_node, "inputs", None)
                if inputs is None or socket_name not in inputs:
                    return
                sock = inputs[socket_name]
                if unlink and links is not None:
                    for lk in list(links):
                        if getattr(lk, "to_socket", None) == sock:
                            links.remove(lk)
                sock.default_value = value

            for bsdf in bsdf_nodes:
                _set_socket(bsdf, "Base Color", rgba)
                _set_socket(bsdf, "Alpha", rgba[3], unlink=(rgba[3] < 1.0))
                if ov.get("metallic") is not None:
                    _set_socket(bsdf, "Metallic", float(ov["metallic"]))
                if ov.get("roughness") is not None:
                    _set_socket(bsdf, "Roughness", float(ov["roughness"]))
            updated += 1

    unmatched = [k for k in overrides if k not in matched_keys]
    if unmatched:
        warnings.warn(
            f"material_overrides matched no materials for keys: {unmatched!r}",
            UserWarning,
            stacklevel=2,
        )
    return updated


def build_ink_outline_backplate(
    bpy_module: Any,
    bmesh_module: Any,
    src_obj: Any,
    *,
    scale: float = 1.08,
    recess_m: float = 0.0014,
    lift_m: float = 0.0018,
    solid_disc_radius: float = 0.0,
    front_axis: Sequence[float] = (0.0, -1.0, 0.0),
    name_suffix: str = "_InkBackplate",
) -> Any:
    """Build a jet-black matte 3D ink-outline backplate mesh behind a small prop mesh."""
    if getattr(src_obj, "type", None) != "MESH" or getattr(src_obj, "data", None) is None:
        raise ValueError(f"src_obj must be a MESH object, got {getattr(src_obj, 'name', src_obj)!r}")
    verts = getattr(src_obj.data, "vertices", None)
    if not verts:
        raise ValueError(f"src_obj {getattr(src_obj, 'name', '')!r} has no vertices")

    scale_val = _require_finite_number(scale, "scale", exclusive_min=1.0, maximum=1.5)
    recess_val = _require_finite_number(recess_m, "recess_m", minimum=0.0, maximum=0.05)
    lift_val = _require_finite_number(lift_m, "lift_m", minimum=-0.02, maximum=0.05)
    disc_radius_val = _require_finite_number(
        solid_disc_radius, "solid_disc_radius", minimum=0.0, maximum=0.25
    )
    front_vec_list = _validate_vec3(front_axis, "front_axis")
    front_norm = math.sqrt(sum(c * c for c in front_vec_list))
    if front_norm <= 1e-9:
        raise ValueError("front_axis must be a non-zero 3-element vector")
    suffix = _require_safe_segment(name_suffix, "name_suffix")

    import numpy as np
    from mathutils import Matrix, Vector

    bpy_module.context.view_layer.update()
    mw = src_obj.matrix_world
    world_pts = np.array([list(mw @ vert.co) for vert in verts], dtype=np.float64)
    centroid = world_pts.mean(axis=0)
    centered = world_pts - centroid
    front_vec = np.array([c / front_norm for c in front_vec_list], dtype=np.float64)

    if len(world_pts) >= 3:
        _, s, vh = np.linalg.svd(centered, full_matrices=False)
        if len(s) < 2 or float(s[1]) <= 1e-12:
            normal = front_vec.copy()
            u_cand = np.array([1.0, 0.0, 0.0], dtype=np.float64)
            u_cand = u_cand - float(np.dot(u_cand, normal)) * normal
        else:
            normal = vh[2].copy()
            normal = normal / float(np.linalg.norm(normal))
            if float(np.dot(normal, front_vec)) < 0.0:
                normal = -normal
            u_cand = vh[0] - float(np.dot(vh[0], normal)) * normal
    else:
        normal = front_vec.copy()
        u_cand = np.array([1.0, 0.0, 0.0], dtype=np.float64)
        u_cand = u_cand - float(np.dot(u_cand, normal)) * normal

    u_norm = float(np.linalg.norm(u_cand))
    if u_norm <= 1e-9:
        fallback = np.array([1.0, 0.0, 0.0], dtype=np.float64)
        if abs(float(np.dot(fallback, normal))) > 0.9:
            fallback = np.array([0.0, 0.0, 1.0], dtype=np.float64)
        u_cand = fallback - float(np.dot(fallback, normal)) * normal
        u_norm = float(np.linalg.norm(u_cand))
    u = u_cand / u_norm
    v = np.cross(normal, u)
    v = v / float(np.linalg.norm(v))

    if lift_val != 0.0:
        lift_vec = Vector(
            (
                float(normal[0] * lift_val),
                float(normal[1] * lift_val),
                float(normal[2] * lift_val),
            )
        )
        src_obj.matrix_world = Matrix.Translation(lift_vec) @ src_obj.matrix_world
        bpy_module.context.view_layer.update()

    lifted_mw = src_obj.matrix_world
    lifted_pts = np.array(
        [list(lifted_mw @ vert.co) for vert in src_obj.data.vertices], dtype=np.float64
    )
    lifted_centroid = lifted_pts.mean(axis=0)
    deltas = lifted_pts - lifted_centroid
    normal_proj = (deltas @ normal)[:, None] * normal[None, :]
    plane_proj = deltas - normal_proj
    bp_world_pts = (
        lifted_centroid
        + plane_proj * scale_val
        + normal_proj
        - normal[None, :] * recess_val
    )

    inv_mw = lifted_mw.inverted()
    bp_name = f"{src_obj.name}{suffix}"
    bp_mesh = bpy_module.data.meshes.new(bp_name)
    bm = bmesh_module.new()
    try:
        bm.from_mesh(src_obj.data)
        bm.verts.ensure_lookup_table()
        for bm_vert, world_co in zip(bm.verts, bp_world_pts):
            bm_vert.co = inv_mw @ Vector(
                (float(world_co[0]), float(world_co[1]), float(world_co[2]))
            )
        if disc_radius_val > 0.0:
            disc_center = lifted_centroid - normal * recess_val
            disc_world_mat = Matrix(
                (
                    (float(u[0]), float(v[0]), float(normal[0]), float(disc_center[0])),
                    (float(u[1]), float(v[1]), float(normal[1]), float(disc_center[1])),
                    (float(u[2]), float(v[2]), float(normal[2]), float(disc_center[2])),
                    (0.0, 0.0, 0.0, 1.0),
                )
            )
            bmesh_module.ops.create_circle(
                bm,
                cap_ends=True,
                cap_tris=False,
                segments=32,
                radius=disc_radius_val,
                matrix=inv_mw @ disc_world_mat,
            )
        for face in bm.faces:
            face.material_index = 0
        bm.to_mesh(bp_mesh)
    finally:
        bm.free()

    bp_mat = bpy_module.data.materials.new(f"{bp_name}_mat")
    if getattr(bp_mat, "node_tree", None) is None and not getattr(bp_mat, "use_nodes", False):
        bp_mat.use_nodes = True
    black_rgba = (0.002, 0.002, 0.002, 1.0)
    if hasattr(bp_mat, "diffuse_color"):
        bp_mat.diffuse_color = black_rgba
    nt = getattr(bp_mat, "node_tree", None)
    bsdf = _find_principled_bsdf(getattr(nt, "nodes", None) or []) if nt is not None else None
    if bsdf is not None:
        bsdf.inputs["Base Color"].default_value = black_rgba
        if "Metallic" in bsdf.inputs:
            bsdf.inputs["Metallic"].default_value = 0.0
        if "Roughness" in bsdf.inputs:
            bsdf.inputs["Roughness"].default_value = 0.99
        if "Alpha" in bsdf.inputs:
            bsdf.inputs["Alpha"].default_value = 1.0
        for spec_sock in ("Specular IOR Level", "Specular"):
            if spec_sock in bsdf.inputs:
                bsdf.inputs[spec_sock].default_value = 0.0
    bp_mesh.materials.append(bp_mat)

    bp_obj = bpy_module.data.objects.new(bp_name, bp_mesh)
    if hasattr(bp_obj, "visible_shadow"):
        bp_obj.visible_shadow = False

    linked_cols = list(getattr(src_obj, "users_collection", []) or [])
    if linked_cols:
        for col in linked_cols:
            col.objects.link(bp_obj)
    elif getattr(bpy_module.context, "scene", None) is not None:
        bpy_module.context.scene.collection.objects.link(bp_obj)

    if hasattr(src_obj, "rotation_mode"):
        bp_obj.rotation_mode = src_obj.rotation_mode
    if src_obj.parent is not None:
        bp_obj.parent = src_obj.parent
        bp_obj.parent_type = src_obj.parent_type
        if src_obj.parent_type == "BONE":
            bp_obj.parent_bone = src_obj.parent_bone
        bp_obj.matrix_parent_inverse = src_obj.matrix_parent_inverse.copy()
        bp_obj.matrix_basis = src_obj.matrix_basis.copy()
    else:
        bp_obj.matrix_world = src_obj.matrix_world.copy()
    bpy_module.context.view_layer.update()
    return bp_obj


def build_hand_and_eye_clasp(
    bpy_module: Any,
    bmesh_module: Any,
    *,
    name: str = "HandAndEyeClasp",
    parent: Any = None,
    parent_bone: str = "",
    location: Sequence[float] = (0.0, 0.0, 0.0),
    scale: float = 1.0,
    collection: Any = None,
    mirror_thumb: bool = False,
) -> Any:
    """Build a brass upright open-hand-with-eye emblem with a splayed thumb and centered eye.

    Matches canonical front-view orientation (`mirror_thumb=False`): low splayed thumb on viewer
    left (-X when actor faces -Y), four graduated upright fingers with shortest pinkie on viewer
    right (+X), wrist base cuff, and a protruding almond eye with dark iris centered on the palm.
    """
    from mathutils import Vector

    clean_name = _require_safe_segment(name, "name")
    scale_val = _require_finite_number(scale, "scale", exclusive_min=0.0, maximum=10.0)
    loc_vec = _validate_vec3(location, "location")
    sx = -1.0 if mirror_thumb else 1.0

    bm = bmesh_module.new()
    try:
        def _add_prism(pts_xz: Sequence[tuple[float, float]], y0: float, y1: float, mat_idx: int) -> None:
            front = [bm.verts.new(Vector((x * sx * scale_val, y0 * scale_val, z * scale_val))) for x, z in pts_xz]
            back = [bm.verts.new(Vector((x * sx * scale_val, y1 * scale_val, z * scale_val))) for x, z in pts_xz]
            n = len(pts_xz)
            f_face = bm.faces.new(front if sx > 0 else list(reversed(front)))
            b_face = bm.faces.new(list(reversed(back)) if sx > 0 else back)
            f_face.material_index = mat_idx
            b_face.material_index = mat_idx
            for i in range(n):
                ni = (i + 1) % n
                quad = (front[i], back[i], back[ni], front[ni]) if sx > 0 else (front[ni], back[ni], back[i], front[i])
                bm.faces.new(quad).material_index = mat_idx

        # Slot 0: brass, Slot 1: dark eyelid/pupil, Slot 2: ivory sclera, Slot 3: brown iris
        # 1. Wrist cuff (flared collar)
        _add_prism(
            [(-0.025, -0.044), (0.025, -0.044), (0.021, -0.028), (-0.021, -0.028)],
            -0.009, 0.007, 0,
        )
        # 2. Rounded palm
        _add_prism(
            [
                (-0.022, -0.028),
                (0.022, -0.028),
                (0.027, -0.012),
                (0.026, 0.012),
                (0.016, 0.017),
                (-0.016, 0.017),
                (-0.027, 0.012),
                (-0.028, -0.012),
            ],
            -0.008, 0.006, 0,
        )
        # 3. Low splayed thumb angled ~45 deg out on viewer-left (-X), offset slightly forward to avoid z-fighting
        _add_prism(
            [
                (-0.022, -0.022),
                (-0.036, -0.011),
                (-0.056, 0.007),
                (-0.057, 0.014),
                (-0.050, 0.017),
                (-0.033, 0.004),
                (-0.024, -0.005),
            ],
            -0.0082, 0.005, 0,
        )
        # 4. Four upright graduated fingers with clear gaps (index -> tallest middle -> ring -> shortest pinkie)
        finger_specs = (
            (-0.0205, 0.012, 0.053, 0.0048),  # index
            (-0.0070, 0.014, 0.064, 0.0050),  # middle (tallest)
            (0.0068, 0.013, 0.056, 0.0048),   # ring
            (0.0200, 0.010, 0.044, 0.0044),   # pinkie (shortest)
        )
        for fx, z0, z1, hw in finger_specs:
            _add_prism(
                [
                    (fx - hw, z0),
                    (fx + hw, z0),
                    (fx + hw, z1 - 0.005),
                    (fx + hw * 0.55, z1),
                    (fx - hw * 0.55, z1),
                    (fx - hw, z1 - 0.005),
                ],
                -0.0075, 0.0055, 0,
            )

        # 5. Centered protruding almond eye (dark lid rim, bright ivory sclera, brown iris, black pupil)
        eye_cz = -0.006
        def _almond(rx: float, rz: float, n: int = 16) -> list[tuple[float, float]]:
            pts = []
            for i in range(n):
                a = 2.0 * math.pi * i / n
                c, s = math.cos(a), math.sin(a)
                pts.append((rx * c, eye_cz + rz * s * (1.0 - 0.25 * c * c)))
            return pts

        _add_prism(_almond(0.0215, 0.0118), -0.0115, -0.0075, 1)
        _add_prism(_almond(0.0185, 0.0092), -0.0132, -0.0105, 2)

        def _disc(rx: float, rz: float, y0: float, y1: float, mat_idx: int, n: int = 16) -> None:
            pts = [(rx * math.cos(2.0 * math.pi * i / n), eye_cz + rz * math.sin(2.0 * math.pi * i / n)) for i in range(n)]
            _add_prism(pts, y0, y1, mat_idx)

        _disc(0.0078, 0.0078, -0.0150, -0.0125, 3)
        _disc(0.0040, 0.0040, -0.0164, -0.0145, 1)

        bmesh_module.ops.recalc_face_normals(bm, faces=bm.faces)
        target_col = collection or bpy_module.context.scene.collection
        obj = _create_bmesh_object(clean_name, bm, target_col)
    except Exception:
        bm.free()
        raise
    obj.data.materials.append(_make_pbr_material(f"{clean_name}_brass", (0.86, 0.62, 0.16, 1.0), metallic=0.55, roughness=0.34))
    obj.data.materials.append(_make_matte_material(f"{clean_name}_dark", (0.015, 0.012, 0.010, 1.0), roughness=0.92))
    obj.data.materials.append(_make_matte_material(f"{clean_name}_sclera", (0.95, 0.93, 0.87, 1.0), roughness=0.45))
    obj.data.materials.append(_make_matte_material(f"{clean_name}_iris", (0.18, 0.09, 0.03, 1.0), roughness=0.40))
    if parent is not None:
        if parent_bone:
            _parent_to_bone(obj, parent, parent_bone)
        else:
            obj.parent = parent
    mw = obj.matrix_world.copy()
    mw.translation = Vector((float(loc_vec[0]), float(loc_vec[1]), float(loc_vec[2])))
    obj.matrix_world = mw
    bpy_module.context.view_layer.update()
    return obj


def reshape_rounded_beard(
    bpy_module: Any,
    beard_obj: Any,
    rig_obj: Any,
    *,
    lower_width_scale: float = 1.28,
    chin_lift_m: float = 0.014,
    lower_fraction: float = 0.65,
) -> int:
    """Widen lower beard bands and round the center bottom apex into a blunt crescent in actor space."""
    if getattr(beard_obj, "type", None) != "MESH" or getattr(beard_obj, "data", None) is None:
        raise ValueError(f"beard_obj must be a MESH object, got {getattr(beard_obj, 'name', beard_obj)!r}")
    width_val = _require_finite_number(lower_width_scale, "lower_width_scale", minimum=1.0, maximum=2.0)
    lift_val = _require_finite_number(chin_lift_m, "chin_lift_m", minimum=0.0, maximum=0.08)
    frac_val = _require_finite_number(lower_fraction, "lower_fraction", exclusive_min=0.0, maximum=1.0)
    if rig_obj is None or not getattr(beard_obj.data, "vertices", None):
        return 0

    bpy_module.context.view_layer.update()
    rig_inv = rig_obj.matrix_world.inverted()
    beard_mw = beard_obj.matrix_world
    to_local = rig_inv @ beard_mw
    from_local = to_local.inverted()

    pts = [to_local @ v.co for v in beard_obj.data.vertices]
    z_min = min(p.z for p in pts)
    z_max = max(p.z for p in pts)
    height = z_max - z_min
    if height <= 1e-6:
        return 0

    z_split = z_min + height * frac_val
    upper_xs = [p.x for p in pts if p.z >= z_split] or [p.x for p in pts]
    x_center = 0.5 * (min(upper_xs) + max(upper_xs))
    half_w = max(0.02, 0.5 * (max(upper_xs) - min(upper_xs)))

    modified = 0
    for vert, p in zip(beard_obj.data.vertices, pts):
        if p.z >= z_split:
            continue
        t = (z_split - p.z) / max(1e-6, z_split - z_min)
        dx = p.x - x_center
        w_factor = 1.0 + (width_val - 1.0) * math.sin(t * math.pi * 0.72)
        new_x = x_center + dx * w_factor
        center_weight = max(0.0, 1.0 - abs(dx) / half_w)
        new_z = min(z_split, p.z + lift_val * (t ** 1.6) * (center_weight ** 1.4))
        new_p = p.copy()
        new_p.x = new_x
        new_p.z = new_z
        vert.co = from_local @ new_p
        modified += 1

    beard_obj.data.update()
    bpy_module.context.view_layer.update()
    return modified


def _append_blend_attachment(
    spec: Mapping[str, Any],
    rig: Any,
    bone_name: str,
    collection: Any,
    assets_root: Path | None,
) -> list[Any]:
    import bpy
    from mathutils import Euler, Matrix, Vector

    resolved_bone = _resolve_rig_bone(rig, bone_name)
    if assets_root is None:
        raise ValueError(f"assets_root is required for blend attachment {spec['name']!r}")
    root = Path(assets_root).expanduser().resolve()
    raw_rel = _require_safe_rel_path(spec["blend_path"], f"{spec['name']}.blend_path")
    blend_path = _ensure_within_root(root / raw_rel, root, f"blend_path {raw_rel!r}")
    if not blend_path.is_file():
        raise FileNotFoundError(f"Missing attachment blend file: {blend_path}")

    bpy.context.preferences.filepaths.use_scripts_auto_execute = False
    existing_texts = set(bpy.data.texts)

    appended: list[Any] = []
    with bpy.data.libraries.load(str(blend_path), link=False) as (data_from, data_to):
        if "collection" in spec:
            target_col = spec["collection"]
            if target_col not in data_from.collections:
                raise ValueError(
                    f"Collection {target_col!r} not found in {blend_path}"
                )
            data_to.collections = [target_col]
        elif "objects" in spec:
            missing = [n for n in spec["objects"] if n not in data_from.objects]
            if missing:
                raise ValueError(f"Objects {missing} not found in {blend_path}")
            data_to.objects = list(spec["objects"])
        else:
            data_to.objects = list(data_from.objects)

    for txt in list(bpy.data.texts):
        if txt not in existing_texts:
            bpy.data.texts.remove(txt)

    if "collection" in spec:
        for col in data_to.collections:
            if col is None:
                continue
            subcols = _collect_collections_postorder(col)
            for obj in list(col.all_objects):
                if obj.type in {"CAMERA", "LIGHT"}:
                    bpy.data.objects.remove(obj, do_unlink=True)
                    continue
                if obj not in appended:
                    appended.append(obj)
                _move_to_collection(obj, collection)
            for subcol in subcols:
                bpy.data.collections.remove(subcol)
    else:
        for obj in data_to.objects:
            if obj is not None:
                if "objects" not in spec and obj.type in {"CAMERA", "LIGHT"}:
                    bpy.data.objects.remove(obj, do_unlink=True)
                    continue
                appended.append(obj)
                _move_to_collection(obj, collection)

    if not appended:
        raise ValueError(f"No objects appended from {blend_path} for {spec['name']!r}")

    for obj in appended:
        _strip_drivers(obj)
        data = getattr(obj, "data", None)
        if data is not None:
            _strip_drivers(data)
            shape_keys = getattr(data, "shape_keys", None)
            if shape_keys is not None:
                _strip_drivers(shape_keys)
            for mat in list(getattr(data, "materials", []) or []):
                if mat is not None:
                    _strip_drivers(mat)
                    if getattr(mat, "node_tree", None) is not None:
                        _strip_drivers(mat.node_tree)

    bpy.context.view_layer.update()
    appended_set = set(appended)
    roots = [obj for obj in appended if obj.parent is None or obj.parent not in appended_set]
    bone_head = _bone_world_head(rig, resolved_bone)

    for root_obj in roots:
        if root_obj.parent is not None:
            root_obj.parent = None
        root_obj.matrix_parent_inverse = Matrix.Identity(4)
    bpy.context.view_layer.update()

    center_mat = Matrix.Identity(4)
    if spec.get("center_origin", False):
        mesh_pts: list[Any] = []
        for obj in appended:
            if obj.type != "MESH":
                continue
            verts = getattr(obj.data, "vertices", None)
            if not verts:
                continue
            mw = obj.matrix_world
            for v in verts:
                mesh_pts.append(mw @ v.co)
        if mesh_pts:
            cx = 0.5 * (min(p.x for p in mesh_pts) + max(p.x for p in mesh_pts))
            cy = 0.5 * (min(p.y for p in mesh_pts) + max(p.y for p in mesh_pts))
            cz = 0.5 * (min(p.z for p in mesh_pts) + max(p.z for p in mesh_pts))
            center_mat = Matrix.Translation((-cx, -cy, -cz))

    offset = Vector(spec["offset"])
    rot_rad = Euler([math.radians(a) for a in spec["rotation_deg"]], "XYZ")
    sx, sy, sz = spec["scale"]
    scale_mat = Matrix.Diagonal((sx, sy, sz, 1.0))
    transform = (
        Matrix.Translation(bone_head + offset)
        @ rot_rad.to_matrix().to_4x4()
        @ scale_mat
        @ center_mat
    )

    for root_obj in roots:
        root_obj.matrix_world = transform @ root_obj.matrix_world
        _parent_to_bone(root_obj, rig, resolved_bone)

    if spec.get("smooth_shading"):
        for obj in appended:
            if obj.type == "MESH" and getattr(obj, "data", None) is not None:
                for poly in getattr(obj.data, "polygons", []) or []:
                    poly.use_smooth = True
                if hasattr(obj.data, "update"):
                    obj.data.update()

    if spec.get("rgba") is not None:
        for obj in appended:
            if obj.type == "MESH":
                _set_matte_material(
                    obj, f"{spec['name']}_{obj.name}_mat", spec["rgba"], roughness=0.82
                )

    if spec.get("material_overrides"):
        _apply_blend_material_overrides(appended, spec["material_overrides"])

    if spec.get("child_tweaks"):
        _apply_child_tweaks(appended, spec["child_tweaks"])

    raw_backplate = spec.get("ink_backplate")
    if raw_backplate is not None:
        import bmesh

        bp_items = (
            [raw_backplate]
            if isinstance(raw_backplate, Mapping)
            else list(raw_backplate)
        )
        mesh_objects = [obj for obj in appended if getattr(obj, "type", None) == "MESH"]
        lifted_obj_names: set[str] = set()
        for bp_cfg in bp_items:
            target_substr = bp_cfg.get("target_mesh")
            if target_substr is not None:
                targets = [
                    obj
                    for obj in mesh_objects
                    if target_substr.casefold() in obj.name.casefold()
                ]
                if not targets:
                    warnings.warn(
                        f"ink_backplate target_mesh {target_substr!r} matched no meshes in {spec['name']!r}",
                        UserWarning,
                        stacklevel=2,
                    )
            else:
                targets = mesh_objects
            for src_obj in targets:
                raw_lift_m = bp_cfg.get("lift_m", 0.0018)
                effective_lift_m = 0.0 if src_obj.name in lifted_obj_names else raw_lift_m
                bp_obj = build_ink_outline_backplate(
                    bpy,
                    bmesh,
                    src_obj,
                    scale=bp_cfg.get("scale", 1.08),
                    recess_m=bp_cfg.get("recess_m", 0.0014),
                    lift_m=effective_lift_m,
                    solid_disc_radius=bp_cfg.get("solid_disc_radius", 0.0),
                    front_axis=bp_cfg.get("front_axis", (0.0, -1.0, 0.0)),
                    name_suffix=bp_cfg.get("name_suffix", "_InkBackplate"),
                )
                if effective_lift_m != 0.0:
                    lifted_obj_names.add(src_obj.name)
                appended.append(bp_obj)

    if spec.get("rigid_cluster") is not None:
        _assemble_rigid_cluster(appended, spec["rigid_cluster"], collection)

    return appended


def _compute_rig_bounds(rig: Any, *, body_only: Any = None) -> tuple[float, float]:
    import bpy

    depsgraph = bpy.context.evaluated_depsgraph_get()
    targets = [body_only] if body_only is not None else [
        obj for obj in bpy.data.objects if obj.type == "MESH" and _reaches_ancestor(obj, rig)
    ]
    zs: list[float] = []
    for obj in targets:
        if obj is None or obj.type != "MESH" or obj.hide_render:
            continue
        eval_obj = obj.evaluated_get(depsgraph)
        mesh = eval_obj.to_mesh()
        try:
            mw = eval_obj.matrix_world
            for v in mesh.vertices:
                zs.append((mw @ v.co).z)
        finally:
            eval_obj.to_mesh_clear()
    if not zs:
        raise RuntimeError(f"No visible mesh vertices found for {rig.name}")
    return min(zs), max(zs)


def _merge_macro_details(default_macro: Mapping[str, Any], overrides: Mapping[str, float]) -> dict[str, Any]:
    merged = json.loads(json.dumps(default_macro))
    race = merged.get("race")
    if not isinstance(race, dict):
        race = {}
        merged["race"] = race
    for key, val in overrides.items():
        if key in _RACE_KEYS:
            race[key] = float(val)
        else:
            merged[key] = float(val)
    return merged


def stitch_turnaround_grid(tile_paths: Sequence[Path], out_path: Path) -> Path:
    """Stitch 4 equal-sized PNGs (front, 3/4 profile, rear, bust) into a 2x2 grid PNG."""
    if len(tile_paths) != 4:
        raise ValueError(f"Expected 4 turnaround tiles, got {len(tile_paths)}")
    for p in tile_paths:
        if not Path(p).is_file():
            raise FileNotFoundError(f"Missing turnaround tile: {p}")

    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    try:
        from PIL import Image  # type: ignore

        arrays_pil: list[Any] = []
        grid: Any = None
        try:
            for idx, p in enumerate(tile_paths):
                with Image.open(p) as raw_img:
                    img = raw_img.convert("RGBA")
                    arrays_pil.append(img)
            w, h = arrays_pil[0].size
            for idx, img in enumerate(arrays_pil[1:], start=1):
                if img.size != (w, h):
                    raise ValueError(
                        f"Turnaround tile {idx} has size {img.size}, expected {(w, h)}"
                    )
            grid = Image.new("RGBA", (w * 2, h * 2))
            placements = ((0, 0), (w, 0), (0, h), (w, h))
            for img, xy in zip(arrays_pil, placements):
                grid.paste(img, xy)
            tmp_path: Path | None = None
            try:
                with tempfile.NamedTemporaryFile(
                    dir=out_path.parent,
                    prefix=f".{out_path.name}.",
                    suffix=".png",
                    delete=False,
                ) as handle:
                    tmp_path = Path(handle.name)
                grid.save(tmp_path, format="PNG")
                os.replace(tmp_path, out_path)
            except Exception:
                if tmp_path is not None:
                    tmp_path.unlink(missing_ok=True)
                raise
            return out_path
        finally:
            if grid is not None:
                grid.close()
            for img in arrays_pil:
                img.close()
    except ImportError:
        pass

    import bpy
    import numpy as np

    loaded: list[Any] = []
    out_img: Any = None
    tmp_path = None
    try:
        arrays: list[Any] = []
        for p in tile_paths:
            img = bpy.data.images.load(str(p), check_existing=False)
            loaded.append(img)
            tw, th = img.size
            arr = np.empty(tw * th * 4, dtype=np.float32)
            img.pixels.foreach_get(arr)
            arrays.append(arr.reshape((th, tw, 4)))

        th, tw, _ = arrays[0].shape
        for idx, arr in enumerate(arrays[1:], start=1):
            if arr.shape != (th, tw, 4):
                raise ValueError(
                    f"Turnaround tile {idx} has shape {arr.shape}, expected {(th, tw, 4)}"
                )

        # Blender image pixels are bottom-up: rows [th:2*th] are top half, [0:th] are bottom half.
        grid_arr = np.empty((th * 2, tw * 2, 4), dtype=np.float32)
        grid_arr[th : th * 2, 0:tw, :] = arrays[0]       # Front (top-left)
        grid_arr[th : th * 2, tw : tw * 2, :] = arrays[1]  # 3/4 Profile (top-right)
        grid_arr[0:th, 0:tw, :] = arrays[2]              # Rear (bottom-left)
        grid_arr[0:th, tw : tw * 2, :] = arrays[3]       # Close-up bust (bottom-right)

        ref_img = loaded[0]
        out_img = bpy.data.images.new(
            "HeroTurnaroundGrid",
            width=tw * 2,
            height=th * 2,
            alpha=True,
            float_buffer=bool(getattr(ref_img, "is_float", False)),
        )
        ref_cs = getattr(getattr(ref_img, "colorspace_settings", None), "name", None)
        if ref_cs and hasattr(out_img, "colorspace_settings"):
            out_img.colorspace_settings.name = ref_cs
        out_img.pixels.foreach_set(grid_arr.ravel())

        with tempfile.NamedTemporaryFile(
            dir=out_path.parent,
            prefix=f".{out_path.name}.",
            suffix=".png",
            delete=False,
        ) as handle:
            tmp_path = Path(handle.name)
        out_img.filepath_raw = str(tmp_path)
        out_img.file_format = "PNG"
        out_img.save()
        os.replace(tmp_path, out_path)
        tmp_path = None
    finally:
        if tmp_path is not None:
            tmp_path.unlink(missing_ok=True)
        for img in loaded:
            bpy.data.images.remove(img)
        if out_img is not None:
            bpy.data.images.remove(out_img)
    return out_path


def _render_turnaround(
    actor: str,
    height_meters: float,
    out_path: Path,
    *,
    view_preset: str = "default",
) -> Path:
    import bpy
    from mathutils import Vector

    scene = bpy.context.scene
    prev_world = scene.world
    prev_camera = scene.camera
    world: Any = None
    created_objs: list[Any] = []
    cam_data: Any = None

    def _add_area_light(
        name: str,
        loc: tuple[float, float, float],
        target: tuple[float, float, float],
        energy: float,
        size: float,
        color: tuple[float, float, float],
    ) -> Any:
        light_data = bpy.data.lights.new(name=name, type="AREA")
        light_data.energy = energy
        light_data.size = size
        light_data.color = color
        light_obj = bpy.data.objects.new(name, light_data)
        scene.collection.objects.link(light_obj)
        light_obj.location = Vector(loc)
        direction = (Vector(target) - Vector(loc)).normalized()
        light_obj.rotation_euler = direction.to_track_quat("-Z", "Y").to_euler()
        created_objs.append(light_obj)
        return light_obj

    try:
        world = bpy.data.worlds.new(f"{actor}_TurnaroundWorld")
        world.use_nodes = True
        bg = world.node_tree.nodes.get("Background")
        if bg is not None:
            bg.inputs["Color"].default_value = (0.22, 0.21, 0.20, 1.0)
            bg.inputs["Strength"].default_value = 0.65
        scene.world = world
        aim_z = height_meters * 0.55
        _add_area_light("TurnaroundKey", (-2.2, -2.6, 2.4), (0.0, 0.0, aim_z), 220.0, 1.6, (1.0, 0.97, 0.94))
        _add_area_light("TurnaroundFill", (2.4, -2.0, 1.4), (0.0, 0.0, aim_z), 95.0, 2.4, (0.92, 0.96, 1.0))
        _add_area_light("TurnaroundRim", (0.5, 2.5, 2.5), (0.0, 0.0, aim_z), 160.0, 1.4, (1.0, 1.0, 1.0))

        cam_data = bpy.data.cameras.new(f"{actor}_TurnaroundCam")
        cam_data.lens = 50.0
        cam_data.sensor_width = 36.0
        cam_obj = bpy.data.objects.new(f"{actor}_TurnaroundCam", cam_data)
        scene.collection.objects.link(cam_obj)
        created_objs.append(cam_obj)
        scene.camera = cam_obj

        scene.render.engine = "CYCLES"
        scene.cycles.device = "CPU"
        scene.cycles.samples = 12
        scene.cycles.use_denoising = True
        scene.cycles.max_bounces = 4
        scene.render.resolution_x = 640 if view_preset == "4angle" else 512
        scene.render.resolution_y = 640 if view_preset == "4angle" else 512
        scene.render.resolution_percentage = 100
        scene.render.image_settings.file_format = "PNG"
        scene.render.image_settings.color_mode = "RGBA"
        scene.render.film_transparent = False

        # Distance for 50mm lens on 36x36 sensor: visible height = d * (36 / 50) = 0.72 * d.
        d_full = (1.28 * height_meters) / 0.72
        d_bust = (0.42 * height_meters) / 0.72
        full_target = Vector((0.0, 0.0, height_meters * 0.50))
        bust_target = Vector((0.0, 0.0, height_meters * 0.87))
        diag = math.sqrt(0.5)

        if view_preset == "4angle":
            def _az_loc(deg: float) -> Any:
                rad = math.radians(deg)
                return Vector((d_full * math.sin(rad), -d_full * math.cos(rad), height_meters * 0.52))

            views = (
                ("front_0", _az_loc(0.0), full_target),
                ("left_34_p45", _az_loc(45.0), full_target),
                ("right_34_m45", _az_loc(-45.0), full_target),
                ("rear_34_p140", _az_loc(140.0), full_target),
            )
        else:
            views = (
                (
                    "front",
                    Vector((0.0, -d_full, height_meters * 0.52)),
                    full_target,
                ),
                (
                    "three_quarter",
                    Vector((-d_full * diag, -d_full * diag, height_meters * 0.52)),
                    full_target,
                ),
                (
                    "rear",
                    Vector((0.0, d_full, height_meters * 0.52)),
                    full_target,
                ),
                (
                    "bust",
                    Vector((d_bust * math.sin(math.radians(38.0)), -d_bust * math.cos(math.radians(38.0)), height_meters * 0.89)),
                    bust_target,
                ),
            )

        with tempfile.TemporaryDirectory(dir=out_path.parent, prefix=f".{actor}_turn_") as tmp_dir:
            tmp_root = Path(tmp_dir)
            tile_paths: list[Path] = []
            for label, loc, target in views:
                cam_obj.location = loc
                cam_obj.rotation_euler = (target - loc).normalized().to_track_quat("-Z", "Y").to_euler()
                tile_path = tmp_root / f"{label}.png"
                scene.render.filepath = str(tile_path)
                bpy.ops.render.render(write_still=True)
                tile_paths.append(tile_path)
            return stitch_turnaround_grid(tile_paths, out_path)
    finally:
        scene.world = prev_world
        scene.camera = prev_camera
        for obj in created_objs:
            data = obj.data
            bpy.data.objects.remove(obj, do_unlink=True)
            if data is not None and data.users == 0:
                if data == cam_data:
                    bpy.data.cameras.remove(data)
                else:
                    bpy.data.lights.remove(data)
        if world is not None:
            bpy.data.worlds.remove(world)


def _is_clothing_mask_modifier(mod: Any) -> bool:
    if getattr(mod, "type", None) != "MASK":
        return False
    vg = getattr(mod, "vertex_group", "")
    name = getattr(mod, "name", "")
    if vg in {"HelperGeometry", "body"} or name == "Hide helpers":
        return False
    return True


def _pack_material_images(actor_col: Any) -> None:
    """Embed file textures feeding the hero's material outputs before saving."""
    import bpy

    pending = [
        node
        for obj in actor_col.all_objects
        for slot in obj.material_slots
        if slot.material and slot.material.node_tree
        for node in slot.material.node_tree.nodes
        if node.type == "OUTPUT_MATERIAL" and node.is_active_output
    ]
    seen = set()
    while pending:
        node = pending.pop()
        if node in seen:
            continue
        seen.add(node)
        pending.extend(
            link.from_node for socket in node.inputs for link in socket.links
            if link.is_valid and not link.is_muted
        )
        if node.type == "GROUP" and node.node_tree:
            pending.extend(
                n for n in node.node_tree.nodes if n.type == "GROUP_OUTPUT" and n.is_active_output
            )
        image = getattr(node, "image", None)
        if not image or image.packed_file or image.source != "FILE":
            continue
        path = bpy.path.abspath(image.filepath, library=image.library)
        if not Path(path).is_file():
            raise FileNotFoundError(f"Missing hero texture {image.name!r} at {path!r}")
        image.pack()
        if not image.packed_file:
            raise RuntimeError(f"Could not pack hero texture {image.name!r} at {path!r}")


def build_hero_blend(
    actor: str,
    hero_spec: Mapping[str, Any],
    out_dir: Path,
    *,
    assets_root: Path | None = None,
    mpfb_data: Path | None = None,
    studio: Path | None = None,
    turnarounds: bool = False,
    base_turnarounds: bool = False,
    turnaround_views: str = "default",
) -> dict[str, Any]:
    """Build one MPFB2 hero rig .blend file (and optional turnaround PNGs)."""
    import bpy

    clean_actor = _require_safe_segment(actor, "Actor name")
    resolved_mpfb_data = resolve_mpfb_data(mpfb_data)
    out_dir = Path(out_dir).expanduser().resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    bpy.ops.wm.read_factory_settings(use_empty=True)
    init_mpfb_headless(studio=studio)

    from mpfb.services.humanservice import HumanService
    from mpfb.services.targetservice import TargetService

    scene = bpy.context.scene
    actor_col = bpy.data.collections.new(clean_actor)
    scene.collection.children.link(actor_col)

    layer_cols: dict[str, Any] = {}
    for layer_name in _ALLOWED_LAYERS:
        sub_col = bpy.data.collections.new(f"{clean_actor} • {layer_name}")
        actor_col.children.link(sub_col)
        layer_cols[layer_name] = sub_col
    base_col = layer_cols["base_body"]

    macro = _merge_macro_details(
        TargetService.get_default_macro_info_dict(),
        hero_spec["macro"],
    )
    bm = HumanService.create_human(
        mask_helpers=True,
        detailed_helpers=True,
        extra_vertex_groups=True,
        feet_on_ground=True,
        scale=0.1,
        macro_detail_dict=macro,
    )
    bm.name = f"MPFB_{clean_actor}_body"

    builtin_lookup = getattr(TargetService, "target_full_path", None)
    for target_name, weight in hero_spec["targets"].items():
        tpath = find_target(resolved_mpfb_data, target_name, builtin_lookup=builtin_lookup)
        if tpath is None:
            raise FileNotFoundError(
                f"Missing MPFB2 target {target_name!r} under {resolved_mpfb_data}"
            )
        TargetService.load_target(bm, str(tpath), weight=weight)

    _set_matte_material(
        bm,
        f"MPFB_{clean_actor}_skin",
        hero_spec["skin"]["rgba"],
        hero_spec["skin"]["roughness"],
    )

    rig = HumanService.add_builtin_rig(bm, "default")
    if rig is None:
        raise RuntimeError("MPFB2 failed to create default rig")
    rig.name = f"MPFB_{clean_actor}"
    _move_to_collection(rig, base_col)
    _move_to_collection(bm, base_col)

    # Measure bare body height BEFORE attaching clothes, because MPFB2 clothes add MASK
    # modifiers that hide covered body vertices and would shrink bm's evaluated bounding box.
    bpy.context.view_layer.update()
    body_min_z, body_max_z = _compute_rig_bounds(rig, body_only=bm)
    body_height = body_max_z - body_min_z
    if body_height <= 0.0:
        raise RuntimeError(f"Invalid evaluated body height ({body_height}) for {clean_actor}")

    target_height = float(hero_spec["height_meters"])
    scale_factor = target_height / body_height

    def _attach_part(
        category: str,
        asset_type: str,
        part_spec: Mapping[str, Any],
        *,
        suffix: str,
        target_col: Any,
        subdiv: int = 0,
        displace: float = 0.0,
    ) -> Any:
        mhclo = find_mhclo(resolved_mpfb_data, category, part_spec["asset"])
        obj = HumanService.add_mhclo_asset(
            str(mhclo),
            bm,
            asset_type=asset_type,
            subdiv_levels=subdiv,
            set_up_rigging=True,
        )
        if obj is None:
            raise RuntimeError(f"Failed to attach {category}/{part_spec['asset']}")
        if _reaches_ancestor(obj, rig):
            cur = obj.parent
            seen_ancestors: set[int] = set()
            while cur is not None and cur != rig and id(cur) not in seen_ancestors:
                seen_ancestors.add(id(cur))
                _move_to_collection(cur, target_col)
                cur = cur.parent
        else:
            obj.parent = rig
        if displace != 0.0:
            disp = obj.modifiers.new("HeroDisplace", "DISPLACE")
            disp.strength = displace
            disp.mid_level = 0.0
            if len(obj.modifiers) > 1:
                obj.modifiers.move(len(obj.modifiers) - 1, 0)
        if category == "eyes":
            _set_eye_material(
                obj,
                f"MPFB_{clean_actor}_{suffix}",
                part_spec["rgba"],
                part_spec["roughness"],
                has_cornea_dome=(str(part_spec.get("asset", "")) == "high-poly"),
            )
        elif category == "clothes" and part_spec.get("tint_texture"):
            if not _tint_existing_material_textures(
                obj,
                f"MPFB_{clean_actor}_{suffix}",
                part_spec["rgba"],
                part_spec["roughness"],
            ):
                _set_matte_material(
                    obj,
                    f"MPFB_{clean_actor}_{suffix}",
                    part_spec["rgba"],
                    part_spec["roughness"],
                )
        else:
            _set_matte_material(
                obj,
                f"MPFB_{clean_actor}_{suffix}",
                part_spec["rgba"],
                part_spec["roughness"],
            )
        _move_to_collection(obj, target_col)
        return obj

    _attach_part("eyes", "Eyes", hero_spec["eyes"], suffix="eyes", target_col=base_col)
    eyebrow_obj = _attach_part("eyebrows", "Eyebrows", hero_spec["eyebrows"], suffix="eyebrows", target_col=base_col)
    if hero_spec.get("eyelashes") is not None:
        _attach_part("eyelashes", "Eyelashes", hero_spec["eyelashes"], suffix="eyelashes", target_col=base_col)
    hair_objs: list[Any] = []
    if hero_spec.get("hair") is not None:
        hair_obj = _attach_part("hair", "Hair", hero_spec["hair"], suffix="hair", target_col=base_col)
        if hero_spec["hair"].get("tuck_ears"):
            _tuck_hair_behind_ears(hair_obj, rig)
        if hero_spec["hair"].get("sweep_back"):
            _sweep_hair_off_forehead(hair_obj, rig)
        if hero_spec["hair"].get("tuck_under_hat"):
            _tuck_hair_under_hat(hair_obj, rig)
        hair_objs.append(hair_obj)

    round_beard_jobs: list[tuple[Any, Mapping[str, Any]]] = []
    for idx, c_spec in enumerate(hero_spec["clothes"]):
        c_obj = _attach_part(
            "clothes",
            "Clothes",
            c_spec,
            suffix=f"clothes_{idx}_{c_spec['asset']}",
            target_col=layer_cols[c_spec["layer"]],
            subdiv=c_spec["subdiv"],
            displace=c_spec["displace"],
        )
        if c_spec.get("round_beard") is not None:
            round_beard_jobs.append((c_obj, c_spec["round_beard"]))

    rig.scale = (scale_factor, scale_factor, scale_factor)
    bpy.context.view_layer.update()

    # Ground feet/soles cleanly at z = 0.0 using visible evaluated vertices.
    rig_min_z, _ = _compute_rig_bounds(rig)
    rig.location.z -= rig_min_z
    bpy.context.view_layer.update()

    for beard_obj, rb_cfg in round_beard_jobs:
        reshape_rounded_beard(
            bpy,
            beard_obj,
            rig,
            lower_width_scale=rb_cfg["lower_width_scale"],
            chin_lift_m=rb_cfg["chin_lift_m"],
            lower_fraction=rb_cfg["lower_fraction"],
        )

    cloak_objs: list[Any] = []
    for att in hero_spec["attachments"]:
        att_type = att["type"]
        att_name = f"{clean_actor}_{att['name']}"
        target_col = layer_cols[att["layer"]]
        if att_type == "cloak":
            cloak_objs.append(
                _build_cloak_mesh(
                    att_name,
                    rig,
                    att["bone"],
                    att,
                    target_col,
                    body=bm,
                    hair_objs=hair_objs,
                )
            )
        elif att_type == "collar":
            _build_collar_mesh(att_name, rig, att["bone"], att, target_col)
        elif att_type == "tail":
            _build_tail_mesh(att_name, rig, att["bone"], att, target_col)
        elif att_type == "scarf":
            _build_scarf_mesh(att_name, rig, att["bone"], att, target_col)
        elif att_type == "hat":
            _build_hat_mesh(att_name, rig, att["bone"], att, target_col)
        elif att_type == "coat_skirt":
            _build_coat_skirt_mesh(att_name, rig, att["bone"], att, target_col)
        elif att_type == "earrings":
            _build_earrings_mesh(att_name, rig, att["bone"], att, target_col, body_obj=bm)
        elif att_type == "cuffs":
            _build_cuffs_mesh(att_name, rig, att, target_col)
        elif att_type == "harness":
            _build_harness_mesh(att_name, rig, att["bone"], att, target_col)
        elif att_type == "bodice_ornaments":
            _build_bodice_ornaments_mesh(att_name, rig, att["bone"], att, target_col)
        elif att_type == "archery_carry":
            _build_archery_carry_mesh(
                att_name, rig, att["bone"], att, target_col, cloak_objs=cloak_objs
            )
        elif att_type == "billowy_sleeves":
            _build_billowy_sleeves_mesh(att_name, rig, att, target_col)
        elif att_type == "hand_and_eye_clasp":
            import bmesh as _bmesh

            bone_head = _bone_world_head(rig, _resolve_rig_bone(rig, att["bone"]))
            ox, oy, oz = att["offset"]
            clasp_obj = build_hand_and_eye_clasp(
                bpy,
                _bmesh,
                name=att_name,
                parent=rig,
                parent_bone=_resolve_rig_bone(rig, att["bone"]),
                location=(bone_head.x + ox, bone_head.y + oy, bone_head.z + oz),
                scale=att["scale"],
                collection=target_col,
                mirror_thumb=att["mirror_thumb"],
            )
            rx, ry, rz = att["rotation_deg"]
            if rx or ry or rz:
                from mathutils import Euler, Matrix

                rot_m = Euler(
                    (math.radians(rx), math.radians(ry), math.radians(rz)), "XYZ"
                ).to_matrix().to_4x4()
                pos = clasp_obj.matrix_world.translation.copy()
                clasp_obj.matrix_world = Matrix.Translation(pos) @ rot_m @ Matrix.Translation(-pos) @ clasp_obj.matrix_world
                bpy.context.view_layer.update()
            raw_bp = att.get("ink_backplate")
            if raw_bp is not None:
                for bp_cfg in raw_bp:
                    build_ink_outline_backplate(
                        bpy,
                        _bmesh,
                        clasp_obj,
                        scale=bp_cfg.get("scale", 1.12),
                        recess_m=bp_cfg.get("recess_m", 0.0012),
                        lift_m=bp_cfg.get("lift_m", 0.0010),
                        solid_disc_radius=bp_cfg.get("solid_disc_radius", 0.0),
                        front_axis=bp_cfg.get("front_axis", (0.0, -1.0, 0.0)),
                        name_suffix=bp_cfg.get("name_suffix", "_InkBackplate"),
                    )
        elif att_type == "brow_scar":
            _build_brow_scar_mesh(
                att_name,
                rig,
                att["bone"],
                att,
                target_col,
                body_obj=bm,
                eyebrow_obj=eyebrow_obj,
            )
        elif att_type == "blend":
            _append_blend_attachment(att, rig, att["bone"], target_col, assets_root)
        else:
            raise ValueError(f"Unsupported attachment type: {att_type!r}")

    bpy.context.view_layer.update()

    _pack_material_images(actor_col)
    blend_path = out_dir / f"{clean_actor}.blend"
    bpy.context.preferences.filepaths.save_version = 0
    tmp_blend: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            dir=out_dir,
            prefix=f".{blend_path.name}.",
            suffix=".blend",
            delete=False,
        ) as handle:
            tmp_blend = Path(handle.name)
        bpy.ops.wm.save_as_mainfile(filepath=str(tmp_blend))
        os.replace(tmp_blend, blend_path)
        tmp_blend = None
    finally:
        if tmp_blend is not None:
            tmp_blend.unlink(missing_ok=True)

    mesh_count = sum(1 for obj in actor_col.all_objects if obj.type == "MESH")
    bones_count = len(rig.data.bones)

    entry: dict[str, Any] = {
        "blend": str(blend_path),
        "sha256": sha256_file(blend_path),
        "height_meters": round(target_height, 6),
        "bones_count": bones_count,
        "mesh_count": mesh_count,
    }

    if turnarounds:
        turnaround_path = out_dir / f"{clean_actor}_turnaround.png"
        _render_turnaround(clean_actor, target_height, turnaround_path, view_preset=turnaround_views)
        entry["turnaround"] = str(turnaround_path)
        entry["turnaround_sha256"] = sha256_file(turnaround_path)

    if base_turnarounds:
        base_turnaround_path = out_dir / f"{clean_actor}_base_turnaround.png"
        col_snapshots = [
            (col, col.hide_render)
            for layer_name, col in layer_cols.items()
            if layer_name != "base_body"
        ]
        mask_snapshots = [
            (mod, mod.show_render, mod.show_viewport)
            for mod in bm.modifiers
            if _is_clothing_mask_modifier(mod)
        ]
        try:
            for col, _ in col_snapshots:
                col.hide_render = True
            for mod, _, _ in mask_snapshots:
                mod.show_render = False
                mod.show_viewport = False
            bpy.context.view_layer.update()
            _render_turnaround(clean_actor, target_height, base_turnaround_path, view_preset=turnaround_views)
        finally:
            for col, prev_hide in col_snapshots:
                col.hide_render = prev_hide
            for mod, prev_render, prev_viewport in mask_snapshots:
                mod.show_render = prev_render
                mod.show_viewport = prev_viewport
            bpy.context.view_layer.update()
        entry["base_turnaround"] = str(base_turnaround_path)
        entry["base_turnaround_sha256"] = sha256_file(base_turnaround_path)

    return entry


def build_heroes(
    raw_spec: dict[str, Any],
    out_dir: Path,
    *,
    actors: Sequence[str] | None = None,
    assets_root: Path | None = None,
    mpfb_data: Path | None = None,
    studio: Path | None = None,
    turnarounds: bool = False,
    base_turnarounds: bool = False,
    turnaround_views: str = "default",
) -> dict[str, Any]:
    """Validate spec, build requested hero rig .blend files, and write heroes_receipt.json."""
    spec = validate_hero_spec(raw_spec)
    out_dir = Path(out_dir).expanduser().resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    selected_actors = list(spec["heroes"].keys())
    if actors is not None:
        requested = validate_actors(actors)
        canonical_by_folded = {k.casefold(): k for k in spec["heroes"]}
        unknown = [a for a in requested if a.casefold() not in canonical_by_folded]
        if unknown:
            raise ValueError(f"Unknown actors not in spec: {', '.join(unknown)}")
        selected_actors = [canonical_by_folded[a.casefold()] for a in requested]

    heroes_receipt: dict[str, dict[str, Any]] = {}
    for actor in selected_actors:
        heroes_receipt[actor] = build_hero_blend(
            actor,
            spec["heroes"][actor],
            out_dir,
            assets_root=assets_root,
            mpfb_data=mpfb_data,
            studio=studio,
            turnarounds=turnarounds,
            base_turnarounds=base_turnarounds,
            turnaround_views=turnaround_views,
        )

    receipt = {
        "schema_version": 1,
        "spec": spec,
        "heroes": heroes_receipt,
    }
    _atomic_write_text(
        out_dir / "heroes_receipt.json",
        json.dumps(receipt, indent=2) + "\n",
    )
    return receipt


def _load_json_spec(path: Path) -> dict[str, Any]:
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ValueError(f"{path}: {exc}") from exc
    return _require_dict(raw, str(path))


def cli(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="command", required=True)

    val_p = subparsers.add_parser("validate", help="Validate and normalize a hero spec JSON")
    val_p.add_argument("--spec", required=True, type=Path)

    build_p = subparsers.add_parser("build", help="Build MPFB2 hero .blend rigs from a spec JSON")
    build_p.add_argument("--spec", required=True, type=Path)
    build_p.add_argument("--out", required=True, type=Path)
    build_p.add_argument("--actors", default=None)
    build_p.add_argument("--assets-root", type=Path, default=None)
    build_p.add_argument("--mpfb-data", type=Path, default=None)
    build_p.add_argument("--turnarounds", action="store_true")
    build_p.add_argument("--base-turnarounds", action="store_true")
    build_p.add_argument(
        "--turnaround-views",
        choices=("default", "4angle"),
        default="default",
    )

    args = parser.parse_args(argv)
    if args.command == "validate":
        normalized = validate_hero_spec(_load_json_spec(args.spec))
        print(json.dumps(normalized, indent=2))
        return 0
    if args.command == "build":
        actors = validate_actors(args.actors) if args.actors is not None else None
        receipt = build_heroes(
            _load_json_spec(args.spec),
            args.out,
            actors=actors,
            assets_root=args.assets_root,
            mpfb_data=args.mpfb_data,
            turnarounds=args.turnarounds,
            base_turnarounds=args.base_turnarounds,
            turnaround_views=args.turnaround_views,
        )
        print(json.dumps(receipt, indent=2))
        return 0
    raise ValueError(f"Unknown command: {args.command}")


if __name__ == "__main__":
    try:
        sys.exit(cli())
    except (ValueError, OSError, RuntimeError) as exc:
        sys.exit(f"hero_rigs: {exc}")
