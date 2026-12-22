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
    {"blend", "cloak", "collar", "tail", "scarf", "hat", "coat_skirt", "earrings"}
)
_EARRING_SHAPES = frozenset({"coin", "teardrop"})
_BLENDER_SUFFIX_RE = re.compile(r"\.\d{3,}$")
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
    if att_type == "tail":
        return "base_body"
    if att_type == "hat":
        return "headgear"
    if att_type in {"blend", "earrings"}:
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
        }
        if clean_collection is not None:
            out["collection"] = clean_collection
        if clean_objects is not None:
            out["objects"] = clean_objects
        if rgba is not None:
            out["rgba"] = rgba
        if material_overrides is not None:
            out["material_overrides"] = material_overrides
        return out

    if att_type == "earrings":
        bone = _require_safe_segment(data.get("bone", "head"), f"{label}.bone")
        mirror = data.get("mirror", True)
        if not isinstance(mirror, bool):
            raise ValueError(f"{label}.mirror must be a boolean")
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
            offset = _validate_vec3(d_data.get("offset"), f"{d_label}.offset")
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
            "drops": drops,
        }

    if att_type == "cloak":
        hood = data.get("hood", False)
        if not isinstance(hood, bool):
            raise ValueError(f"{label}.hood must be a boolean")
        wrap_front = data.get("wrap_front", False)
        if not isinstance(wrap_front, bool):
            raise ValueError(f"{label}.wrap_front must be a boolean")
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
            "wrap_front": wrap_front,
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
        return {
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
            "rgba": _validate_rgba(data.get("rgba"), f"{label}.rgba"),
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


def _build_cloak_mesh(
    name: str,
    rig: Any,
    bone_name: str,
    spec: Mapping[str, Any],
    collection: Any,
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
    wrap_front = spec.get("wrap_front", False)

    shoulder_half_span = width * 0.5
    if clav_l is not None and clav_r is not None:
        measured = abs(clav_l.x - clav_r.x) * 0.5 + 0.045
        shoulder_half_span = max(shoulder_half_span, measured)

    n_u = 28
    n_v = 20
    bm = bmesh.new()
    grid: list[list[Any]] = []

    top_z = neck_base.z + 0.015
    neck_y = neck_base.y
    neck_x = neck_base.x

    for j in range(n_v + 1):
        v = j / n_v
        shoulder_blend = _smoothstep(0.0, 0.22, v)
        drape_blend = _smoothstep(0.18, 1.0, v)
        if wrap_front:
            # Wrap further across the upper chest & shoulders (up to ~168 deg) before opening below.
            chest_wrap = 152.0 + 16.0 * math.sin(math.pi * min(1.0, v / 0.28))
            half_arc = math.radians(chest_wrap - 62.0 * _smoothstep(0.24, 0.65, v))
            front_clear_scale = 1.0 - _smoothstep(0.24, 0.58, v)
        else:
            # Wrap further forward at the throat (v=0), then sweep behind the arms down the back.
            half_arc = math.radians(125.0 - 38.0 * _smoothstep(0.12, 0.55, v))
            front_clear_scale = 0.0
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
            front_push = -0.075 * max(0.0, -sin_t) * front_clear_scale
            y = neck_y + back_shift + (ry + pleat) * sin_t + front_push

            # Optional lowered cowl/hood bulge folded behind the nape.
            if hood and v <= 0.22 and abs(u) <= 0.48:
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
    n_major = 36
    n_minor = 16

    center = Vector((neck_pos.x, neck_pos.y - 0.004, neck_pos.z + 0.022))
    bm = bmesh.new()
    rings: list[list[Any]] = []
    for i in range(n_major):
        u = (2.0 * math.pi * i) / n_major
        dir_xy = Vector((math.cos(u) * 1.08, math.sin(u) * 0.94, 0.0))
        fold_z = 0.005 * math.sin(2.0 * u + 0.4)
        ring_center = center + dir_xy * major_r + Vector((0.0, 0.0, fold_z))
        radial = Vector((math.cos(u), math.sin(u), 0.0))
        ring: list[Any] = []
        for j in range(n_minor):
            v = (2.0 * math.pi * j) / n_minor
            local = radial * (math.cos(v) * minor_r) + Vector((0.0, 0.0, math.sin(v) * minor_r * 1.15))
            ring.append(bm.verts.new(ring_center + local))
        rings.append(ring)

    for i in range(n_major):
        i_next = (i + 1) % n_major
        for j in range(n_minor):
            j_next = (j + 1) % n_minor
            bm.faces.new(
                (rings[i][j], rings[i_next][j], rings[i_next][j_next], rings[i][j_next])
            )

    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    obj = _create_bmesh_object(name, bm, collection)
    _set_matte_material(obj, f"{name}_mat", spec["rgba"], roughness=0.85)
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


def _build_earrings_mesh(
    name: str,
    rig: Any,
    bone_name: str,
    spec: Mapping[str, Any],
    collection: Any,
) -> Any:
    import bmesh
    from mathutils import Vector

    resolved_bone = _resolve_rig_bone(rig, bone_name)
    pb = rig.pose.bones.get(resolved_bone)
    bone_local_head = Vector(pb.head) if pb is not None else Vector((0.0, 0.0, 0.0))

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
        ox, oy, oz = (float(c) for c in drop["offset"])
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

    if spec.get("rgba") is not None:
        for obj in appended:
            if obj.type == "MESH":
                _set_matte_material(
                    obj, f"{spec['name']}_{obj.name}_mat", spec["rgba"], roughness=0.82
                )

    if spec.get("material_overrides"):
        _apply_blend_material_overrides(appended, spec["material_overrides"])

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
        scene.render.resolution_x = 512
        scene.render.resolution_y = 512
        scene.render.resolution_percentage = 100
        scene.render.image_settings.file_format = "PNG"
        scene.render.image_settings.color_mode = "RGBA"
        scene.render.film_transparent = False

        # Distance for 50mm lens on 36x36 sensor: visible height = d * (36 / 50) = 0.72 * d.
        d_full = (1.25 * height_meters) / 0.72
        d_bust = (0.42 * height_meters) / 0.72
        full_target = Vector((0.0, 0.0, height_meters * 0.50))
        bust_target = Vector((0.0, 0.0, height_meters * 0.87))
        diag = math.sqrt(0.5)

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
    _attach_part("eyebrows", "Eyebrows", hero_spec["eyebrows"], suffix="eyebrows", target_col=base_col)
    if hero_spec.get("eyelashes") is not None:
        _attach_part("eyelashes", "Eyelashes", hero_spec["eyelashes"], suffix="eyelashes", target_col=base_col)
    if hero_spec.get("hair") is not None:
        _attach_part("hair", "Hair", hero_spec["hair"], suffix="hair", target_col=base_col)

    for idx, c_spec in enumerate(hero_spec["clothes"]):
        _attach_part(
            "clothes",
            "Clothes",
            c_spec,
            suffix=f"clothes_{idx}_{c_spec['asset']}",
            target_col=layer_cols[c_spec["layer"]],
            subdiv=c_spec["subdiv"],
            displace=c_spec["displace"],
        )

    rig.scale = (scale_factor, scale_factor, scale_factor)
    bpy.context.view_layer.update()

    # Ground feet/soles cleanly at z = 0.0 using visible evaluated vertices.
    rig_min_z, _ = _compute_rig_bounds(rig)
    rig.location.z -= rig_min_z
    bpy.context.view_layer.update()

    for att in hero_spec["attachments"]:
        att_type = att["type"]
        att_name = f"{clean_actor}_{att['name']}"
        target_col = layer_cols[att["layer"]]
        if att_type == "cloak":
            _build_cloak_mesh(att_name, rig, att["bone"], att, target_col)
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
            _build_earrings_mesh(att_name, rig, att["bone"], att, target_col)
        elif att_type == "blend":
            _append_blend_attachment(att, rig, att["bone"], target_col, assets_root)
        else:
            raise ValueError(f"Unsupported attachment type: {att_type!r}")

    bpy.context.view_layer.update()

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
        _render_turnaround(clean_actor, target_height, turnaround_path)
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
            _render_turnaround(clean_actor, target_height, base_turnaround_path)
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
        )
        print(json.dumps(receipt, indent=2))
        return 0
    raise ValueError(f"Unknown command: {args.command}")


if __name__ == "__main__":
    try:
        sys.exit(cli())
    except (ValueError, OSError, RuntimeError) as exc:
        sys.exit(f"hero_rigs: {exc}")
