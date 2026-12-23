"""Deterministic pure-Python compiler from shot + profiles + passes.json to panel_ink.json and invariants.json."""
from __future__ import annotations

import argparse
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
import json
import math
import os
from pathlib import Path
import sys
import tempfile
from typing import Any

try:
    from . import ink_panel
    from . import prompt_builder
    from .prompt_builder import HoodState, validate_prop_prompt
except ImportError:
    import ink_panel
    import prompt_builder
    from prompt_builder import HoodState, validate_prop_prompt

POP_B_CEL_GUIDE: dict[str, Any] = {
    "median_size": 3,
    "saturation": 1.35,
    "contrast": 1.30,
    "posterize_bits": 5,
    "line_thickness_filter": 3,
}
PASS1_MAX_IMAGE_STRENGTH = 0.34
MANDATORY_CRAFT_CHECKS: tuple[tuple[str, str], ...] = (
    (
        "comic_ink_finish",
        "Hand-inked Edition 5 graphic novel linework, shading, and natural cloth drapery; "
        "FAIL if the panel looks like a flat traced 3D cel render, has rigid plastic-dome cloaks, "
        "or floating rigid hula-hoop garments.",
    ),
    (
        "clean_hands_and_pose",
        "Anatomically intact hands/fingers and natural posed posture matching the beat; "
        "FAIL on melted/skeletal claw hands, fused fingers, or stiff mannequin A/T-pose arms.",
    ),
    (
        "skin_tone_and_expression",
        "Every visible hero's skin tone and facial expression match canonical identity and the shot beat; "
        "FAIL on unnatural skin tint (e.g. green forehead) or wrong expression (e.g. angry scowl instead of warm smile).",
    ),
)
_CRITICAL_IDENTITY_TRAITS = frozenset(
    {
        "face",
        "expression",
        "wardrobe",
        "costume",
        "hair",
        "eyes",
        "scars",
        "scarf",
        "collar",
        "hat",
        "horns",
        "bands",
        "earrings",
        "cog",
        "clasp",
        "shield",
        "handedness",
        "carry",
        "banner",
        "crest",
        "shell",
        "lights",
        "legs",
        "silverthorn",
        "prayer_token",
        "shield_depth",
    }
)

_VALID_HOOD_STATES = frozenset({"none", "lowered", "raised"})
_ALLOWED_SHOT_SPEC_KEYS = frozenset(
    {
        "panel_id",
        "scene_setting",
        "setting",
        "scene_lighting",
        "style_prefix",
        "style_lora",
        "scene_has_candle",
        "allow_negative_phrases",
        "allow_macro_triggers",
        "allow_high_pass1_strength",
        "pass1",
        "cel_guide",
        "actors",
        "props",
    }
)
_ALLOWED_PASS1_KEYS = frozenset({"seed", "image_strength", "steps"})
_ALLOWED_ACTOR_KEYS = frozenset(
    {
        "name",
        "angle_label",
        "pass1_angle_label",
        "expression",
        "action",
        "pass2_action",
        "position_phrase",
        "lighting",
        "hood_state",
        "camera_azimuth_deg",
        "style_scale",
        "lora_scale",
        "character_lora_scale",
        "seed",
        "image_strength",
        "steps",
        "size",
        "head_fraction",
        "pad_px",
        "guide_blend",
        "dilate_px",
        "feather_px",
        "box_margin_px",
        "allow_overlap",
        "use_3d_head_bbox",
    }
)
_ALLOWED_PROP_KEYS = frozenset(
    {
        "name",
        "prompt",
        "character_lora_owner",
        "lora_scale",
        "character_lora_scale",
        "style_scale",
        "seed",
        "image_strength",
        "steps",
        "size",
        "pad_px",
        "min_crop_px",
        "guide_blend",
        "dilate_px",
        "feather_px",
        "box_margin_px",
        "init_source",
    }
)


@dataclass(frozen=True)
class ShotActorSpec:
    name: str
    angle_label: str | None = None
    pass1_angle_label: str | None = None
    expression: str = ""
    action: str = ""
    pass2_action: str = ""
    position_phrase: str = ""
    lighting: str | None = None
    hood_state: HoodState | None = None
    camera_azimuth_deg: float | None = None
    style_scale: float = 0.50
    lora_scale: float | None = None
    seed: int = 42
    image_strength: float = 0.40
    steps: int = 10
    size: int = 512
    head_fraction: float = 0.44
    pad_px: int = 28
    guide_blend: float = 0.18
    dilate_px: int = 17
    feather_px: float = 8.0
    box_margin_px: int | None = None
    allow_overlap: bool = False
    use_3d_head_bbox: bool = True


@dataclass(frozen=True)
class ShotPropSpec:
    name: str
    prompt: str
    character_lora_owner: str | None = None
    lora_scale: float | None = None
    style_scale: float = 0.50
    seed: int = 42
    image_strength: float = 0.38
    steps: int = 9
    size: int = 512
    pad_px: int | None = None
    min_crop_px: int | None = None
    guide_blend: float = 0.25
    dilate_px: int = 9
    feather_px: float = 5.0
    box_margin_px: int | None = None
    init_source: ink_panel.PropInitSource = "composite"


@dataclass(frozen=True)
class ShotSpec:
    panel_id: str
    scene_setting: str = ""
    scene_lighting: str = prompt_builder.DEFAULT_LIGHTING
    style_prefix: str = prompt_builder.DEFAULT_E5_STYLE_PREFIX
    style_lora: dict[str, Any] | None = None
    scene_has_candle: bool = False
    allow_negative_phrases: bool = False
    allow_macro_triggers: bool = False
    allow_high_pass1_strength: bool = False
    pass1_seed: int = 42
    pass1_image_strength: float = 0.27
    pass1_steps: int = 10
    cel_guide: dict[str, Any] = field(default_factory=lambda: dict(POP_B_CEL_GUIDE))
    actors: tuple[ShotActorSpec, ...] = ()
    props: tuple[ShotPropSpec, ...] = ()


@dataclass(frozen=True)
class InvariantCheck:
    id: str
    category: str
    actor: str | None
    expected: Any
    description: str
    critical: bool

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "category": self.category,
            "actor": self.actor,
            "expected": self.expected,
            "description": self.description,
            "critical": self.critical,
        }


@dataclass(frozen=True)
class _ResolvedActorContext:
    spec: ShotActorSpec
    profile: Mapping[str, Any]
    camera_azimuth_deg: float
    angle_label: str
    pass1_angle_label: str
    hood_state: HoodState
    lighting: str


def _require_mapping(value: Any, label: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise ValueError(f"{label} must be a mapping")
    return value


def _reject_unknown_keys(
    mapping: Mapping[str, Any],
    allowed_keys: frozenset[str],
    label: str,
) -> None:
    unknown = sorted(str(key) for key in mapping.keys() if key not in allowed_keys)
    if unknown:
        raise ValueError(
            f"Unknown key(s) in {label}: {', '.join(unknown)} "
            f"(allowed: {', '.join(sorted(allowed_keys))})"
        )


def _require_non_empty_str(value: Any, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{label} must be a non-empty string")
    return value.strip()


def _optional_str(value: Any, label: str, *, default: str = "") -> str:
    if value is None:
        return default
    if not isinstance(value, str):
        raise ValueError(f"{label} must be a string")
    return value.strip()


def _require_bool(value: Any, label: str) -> bool:
    if not isinstance(value, bool):
        raise ValueError(f"{label} must be a boolean")
    return value


def _require_non_bool_int(
    value: Any,
    label: str,
    *,
    minimum: int = 0,
) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < minimum:
        raise ValueError(f"{label} must be an integer >= {minimum}")
    return value


def _require_finite_float(
    value: Any,
    label: str,
    *,
    minimum: float | None = None,
    maximum: float | None = None,
    strictly_greater: bool = False,
    strictly_less: bool = False,
) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{label} must be a finite number")
    num = float(value)
    if not math.isfinite(num):
        raise ValueError(f"{label} must be a finite number")
    if minimum is not None:
        if strictly_greater and num <= minimum:
            raise ValueError(f"{label} must be > {minimum}")
        if not strictly_greater and num < minimum:
            raise ValueError(f"{label} must be >= {minimum}")
    if maximum is not None:
        if strictly_less and num >= maximum:
            raise ValueError(f"{label} must be < {maximum}")
        if not strictly_less and num > maximum:
            raise ValueError(f"{label} must be <= {maximum}")
    return num


def _validate_hood_state(raw: Any, label: str) -> HoodState:
    if not isinstance(raw, str) or raw not in _VALID_HOOD_STATES:
        raise ValueError(
            f"{label} must be one of 'none', 'lowered', 'raised', got {raw!r}"
        )
    return raw  # type: ignore[return-value]


def _default_angle_label(camera_azimuth_deg: float) -> str:
    norm_deg = abs(((camera_azimuth_deg + 180.0) % 360.0) - 180.0)
    if norm_deg <= 15.0:
        return "front view"
    if norm_deg < 70.0:
        return "three-quarter view"
    if norm_deg <= 110.0:
        return "side profile"
    if norm_deg < 165.0:
        return "rear three-quarter view"
    return "rear view"


def _parse_style_lora(raw: Any, label: str = "style_lora") -> dict[str, Any] | None:
    if raw is None:
        return None
    obj = _require_mapping(raw, label)
    path = _require_non_empty_str(obj.get("path"), f"{label}.path")
    scale = _require_finite_float(
        obj.get("scale", 1.0),
        f"{label}.scale",
        minimum=0.0,
        strictly_greater=True,
    )
    return {"path": path, "scale": scale}


def _parse_shot_spec(raw: Mapping[str, Any]) -> ShotSpec:
    root = _require_mapping(raw, "shot_spec")
    _reject_unknown_keys(root, _ALLOWED_SHOT_SPEC_KEYS, "shot_spec")
    panel_id = _require_non_empty_str(root.get("panel_id"), "shot_spec.panel_id")
    scene_setting = _optional_str(
        root.get("scene_setting", root.get("setting")), "shot_spec.scene_setting", default=""
    )
    if "scene_lighting" in root:
        scene_lighting = _optional_str(
            root.get("scene_lighting"), "shot_spec.scene_lighting", default=""
        )
    else:
        scene_lighting = prompt_builder.DEFAULT_LIGHTING

    if root.get("style_prefix") is None:
        style_prefix = prompt_builder.DEFAULT_E5_STYLE_PREFIX
    else:
        style_prefix = _optional_str(root.get("style_prefix"), "shot_spec.style_prefix", default="")

    style_lora = _parse_style_lora(root.get("style_lora"), "shot_spec.style_lora")
    scene_has_candle = _require_bool(
        root.get("scene_has_candle", False), "shot_spec.scene_has_candle"
    )
    allow_negative_phrases = _require_bool(
        root.get("allow_negative_phrases", False), "shot_spec.allow_negative_phrases"
    )
    allow_macro_triggers = _require_bool(
        root.get("allow_macro_triggers", False), "shot_spec.allow_macro_triggers"
    )
    allow_high_pass1_strength = _require_bool(
        root.get("allow_high_pass1_strength", False), "shot_spec.allow_high_pass1_strength"
    )

    raw_pass1 = root.get("pass1")
    if raw_pass1 is None:
        pass1_map: Mapping[str, Any] = {}
    else:
        pass1_map = _require_mapping(raw_pass1, "shot_spec.pass1")
    _reject_unknown_keys(pass1_map, _ALLOWED_PASS1_KEYS, "shot_spec.pass1")
    pass1_seed = _require_non_bool_int(pass1_map.get("seed", 42), "shot_spec.pass1.seed", minimum=0)
    pass1_image_strength = _require_finite_float(
        pass1_map.get("image_strength", 0.27),
        "shot_spec.pass1.image_strength",
        minimum=0.0,
        maximum=1.0,
        strictly_greater=True,
        strictly_less=True,
    )
    if pass1_image_strength > PASS1_MAX_IMAGE_STRENGTH and not allow_high_pass1_strength:
        raise ValueError(
            f"shot_spec.pass1.image_strength={pass1_image_strength} exceeds {PASS1_MAX_IMAGE_STRENGTH}; "
            "high Pass 1 strength traces raw 3D cel silhouettes into plastic-dome cloaks and stiff mannequins. "
            "Keep pass1.image_strength in 0.25-0.28 and use Pass 2 / Pass 3 cel_inside_mask for local detail, "
            "or set allow_high_pass1_strength=true explicitly."
        )
    pass1_steps = _require_non_bool_int(
        pass1_map.get("steps", 10), "shot_spec.pass1.steps", minimum=1
    )

    raw_cel = root.get("cel_guide")
    cel_guide = dict(POP_B_CEL_GUIDE)
    if raw_cel is not None:
        cel_override = _require_mapping(raw_cel, "shot_spec.cel_guide")
        cel_guide.update(cel_override)

    raw_actors = root.get("actors")
    if raw_actors is None:
        raw_actors = []
    if isinstance(raw_actors, (str, bytes)) or not isinstance(raw_actors, Sequence):
        raise ValueError("shot_spec.actors must be a list of actor specifications")
    actors: list[ShotActorSpec] = []
    seen_actors: set[str] = set()
    for idx, entry in enumerate(raw_actors):
        label = f"shot_spec.actors[{idx}]"
        item = _require_mapping(entry, label)
        _reject_unknown_keys(item, _ALLOWED_ACTOR_KEYS, label)
        name = _require_non_empty_str(item.get("name"), f"{label}.name")
        folded = name.casefold()
        if folded in seen_actors:
            raise ValueError(f"Duplicate actor in shot_spec.actors: {name!r}")
        seen_actors.add(folded)

        raw_hood = item.get("hood_state")
        hood_state = _validate_hood_state(raw_hood, f"{label}.hood_state") if raw_hood is not None else None
        raw_az = item.get("camera_azimuth_deg")
        az = _require_finite_float(raw_az, f"{label}.camera_azimuth_deg") if raw_az is not None else None
        raw_angle = item.get("angle_label")
        angle_label = _require_non_empty_str(raw_angle, f"{label}.angle_label") if raw_angle is not None else None
        raw_pass1_angle = item.get("pass1_angle_label")
        pass1_angle_label = (
            _require_non_empty_str(raw_pass1_angle, f"{label}.pass1_angle_label")
            if raw_pass1_angle is not None
            else None
        )
        raw_lighting = item.get("lighting")
        lighting = _optional_str(raw_lighting, f"{label}.lighting") if raw_lighting is not None else None
        raw_lora_scale = item.get("lora_scale", item.get("character_lora_scale"))
        lora_scale = (
            _require_finite_float(raw_lora_scale, f"{label}.lora_scale", minimum=0.0, strictly_greater=True)
            if raw_lora_scale is not None
            else None
        )
        size = _require_non_bool_int(item.get("size", 512), f"{label}.size", minimum=16)
        if size % 16 != 0:
            raise ValueError(f"{label}.size must be a multiple of 16, got {size}")
        dilate_px = _require_non_bool_int(item.get("dilate_px", 17), f"{label}.dilate_px", minimum=1)
        if dilate_px % 2 == 0:
            raise ValueError(f"{label}.dilate_px must be an odd integer, got {dilate_px}")

        actors.append(
            ShotActorSpec(
                name=name,
                angle_label=angle_label,
                pass1_angle_label=pass1_angle_label,
                expression=_optional_str(item.get("expression"), f"{label}.expression"),
                action=_optional_str(item.get("action"), f"{label}.action"),
                pass2_action=_optional_str(item.get("pass2_action"), f"{label}.pass2_action"),
                position_phrase=_optional_str(item.get("position_phrase"), f"{label}.position_phrase"),
                lighting=lighting,
                hood_state=hood_state,
                camera_azimuth_deg=az,
                style_scale=_require_finite_float(
                    item.get("style_scale", 0.50), f"{label}.style_scale", minimum=0.0
                ),
                lora_scale=lora_scale,
                seed=_require_non_bool_int(item.get("seed", 42), f"{label}.seed", minimum=0),
                image_strength=_require_finite_float(
                    item.get("image_strength", 0.40),
                    f"{label}.image_strength",
                    minimum=0.0,
                    maximum=1.0,
                    strictly_greater=True,
                    strictly_less=True,
                ),
                steps=_require_non_bool_int(item.get("steps", 10), f"{label}.steps", minimum=1),
                size=size,
                head_fraction=_require_finite_float(
                    item.get("head_fraction", 0.44),
                    f"{label}.head_fraction",
                    minimum=0.0,
                    maximum=1.0,
                    strictly_greater=True,
                ),
                pad_px=_require_non_bool_int(item.get("pad_px", 28), f"{label}.pad_px", minimum=0),
                guide_blend=_require_finite_float(
                    item.get("guide_blend", 0.18),
                    f"{label}.guide_blend",
                    minimum=0.0,
                    maximum=1.0,
                ),
                dilate_px=dilate_px,
                feather_px=_require_finite_float(
                    item.get("feather_px", 8.0), f"{label}.feather_px", minimum=0.0
                ),
                box_margin_px=(
                    _require_non_bool_int(
                        item["box_margin_px"], f"{label}.box_margin_px", minimum=0
                    )
                    if item.get("box_margin_px") is not None
                    else None
                ),
                allow_overlap=_require_bool(
                    item.get("allow_overlap", False), f"{label}.allow_overlap"
                ),
                use_3d_head_bbox=_require_bool(
                    item.get("use_3d_head_bbox", True), f"{label}.use_3d_head_bbox"
                ),
            )
        )

    raw_props = root.get("props")
    if raw_props is None:
        raw_props = []
    if isinstance(raw_props, (str, bytes)) or not isinstance(raw_props, Sequence):
        raise ValueError("shot_spec.props must be a list of Pass 3 prop specifications")
    props: list[ShotPropSpec] = []
    seen_props: set[str] = set()
    for idx, entry in enumerate(raw_props):
        label = f"shot_spec.props[{idx}]"
        item = _require_mapping(entry, label)
        _reject_unknown_keys(item, _ALLOWED_PROP_KEYS, label)
        name = _require_non_empty_str(item.get("name"), f"{label}.name")
        folded = name.casefold()
        if folded in seen_props:
            raise ValueError(f"Duplicate prop in shot_spec.props: {name!r}")
        seen_props.add(folded)
        prompt = _require_non_empty_str(item.get("prompt"), f"{label}.prompt")
        raw_owner = item.get("character_lora_owner")
        owner = (
            _require_non_empty_str(raw_owner, f"{label}.character_lora_owner")
            if raw_owner is not None
            else None
        )
        raw_lora_scale = item.get("lora_scale", item.get("character_lora_scale"))
        lora_scale = (
            _require_finite_float(raw_lora_scale, f"{label}.lora_scale", minimum=0.0, strictly_greater=True)
            if raw_lora_scale is not None
            else None
        )
        size = _require_non_bool_int(item.get("size", 512), f"{label}.size", minimum=16)
        if size % 16 != 0:
            raise ValueError(f"{label}.size must be a multiple of 16, got {size}")
        init_source = ink_panel.validate_prop_init_source(
            item.get("init_source", "composite"),
            f"{label}.init_source",
        )
        if init_source == "cel_inside_mask":
            default_style_scale = 1.0
            default_steps = 11
            default_image_strength = 0.37
            default_guide_blend = 0.0
            default_dilate_px = 3
            default_feather_px = 1.5
        else:
            default_style_scale = 0.50
            default_steps = 9
            default_image_strength = 0.38
            default_guide_blend = 0.25
            default_dilate_px = 9
            default_feather_px = 5.0

        dilate_px = _require_non_bool_int(
            item.get("dilate_px", default_dilate_px), f"{label}.dilate_px", minimum=1
        )
        if dilate_px % 2 == 0:
            raise ValueError(f"{label}.dilate_px must be an odd integer, got {dilate_px}")

        props.append(
            ShotPropSpec(
                name=name,
                prompt=prompt,
                character_lora_owner=owner,
                lora_scale=lora_scale,
                style_scale=_require_finite_float(
                    item.get("style_scale", default_style_scale),
                    f"{label}.style_scale",
                    minimum=0.0,
                ),
                seed=_require_non_bool_int(item.get("seed", 42), f"{label}.seed", minimum=0),
                image_strength=_require_finite_float(
                    item.get("image_strength", default_image_strength),
                    f"{label}.image_strength",
                    minimum=0.0,
                    maximum=1.0,
                    strictly_greater=True,
                    strictly_less=True,
                ),
                steps=_require_non_bool_int(
                    item.get("steps", default_steps), f"{label}.steps", minimum=1
                ),
                size=size,
                pad_px=(
                    _require_non_bool_int(item["pad_px"], f"{label}.pad_px", minimum=0)
                    if item.get("pad_px") is not None
                    else None
                ),
                min_crop_px=(
                    _require_non_bool_int(item["min_crop_px"], f"{label}.min_crop_px", minimum=0)
                    if item.get("min_crop_px") is not None
                    else None
                ),
                guide_blend=_require_finite_float(
                    item.get("guide_blend", default_guide_blend),
                    f"{label}.guide_blend",
                    minimum=0.0,
                    maximum=1.0,
                ),
                dilate_px=dilate_px,
                feather_px=_require_finite_float(
                    item.get("feather_px", default_feather_px),
                    f"{label}.feather_px",
                    minimum=0.0,
                ),
                box_margin_px=(
                    _require_non_bool_int(
                        item["box_margin_px"], f"{label}.box_margin_px", minimum=0
                    )
                    if item.get("box_margin_px") is not None
                    else None
                ),
                init_source=init_source,
            )
        )

    return ShotSpec(
        panel_id=panel_id,
        scene_setting=scene_setting,
        scene_lighting=scene_lighting,
        style_prefix=style_prefix,
        style_lora=style_lora,
        scene_has_candle=scene_has_candle,
        allow_negative_phrases=allow_negative_phrases,
        allow_macro_triggers=allow_macro_triggers,
        allow_high_pass1_strength=allow_high_pass1_strength,
        pass1_seed=pass1_seed,
        pass1_image_strength=pass1_image_strength,
        pass1_steps=pass1_steps,
        cel_guide=cel_guide,
        actors=tuple(actors),
        props=tuple(props),
    )


def _lookup_catalog_section(
    catalog: Mapping[str, Any],
    wrapper_keys: tuple[str, ...],
    label: str,
) -> Mapping[str, Any]:
    root = _require_mapping(catalog, label)
    for key in wrapper_keys:
        candidate = root.get(key)
        if isinstance(candidate, Mapping):
            # Treat wrapper keys as containers when top-level has no character dict with appearance/traits.
            if not any(isinstance(v, Mapping) and ("appearance" in v or "traits" in v) for k, v in root.items() if k not in wrapper_keys):
                return candidate
    return root


def _resolve_hood_state(
    actor_name: str,
    shot_actor: ShotActorSpec,
    profile: Mapping[str, Any],
    continuity_actors: Mapping[str, Any],
) -> HoodState:
    if shot_actor.hood_state is not None:
        return shot_actor.hood_state

    cont_entry = continuity_actors.get(actor_name)
    if cont_entry is not None:
        cont_map = _require_mapping(cont_entry, f"continuity_state.actors[{actor_name!r}]")
        if cont_map.get("hood_state") is not None:
            return _validate_hood_state(
                cont_map["hood_state"],
                f"continuity_state.actors[{actor_name!r}].hood_state",
            )

    if profile.get("default_hood_state") is not None:
        return _validate_hood_state(
            profile["default_hood_state"],
            f"profiles[{actor_name!r}].default_hood_state",
        )
    return "none"


def _build_invariants(
    *,
    shot: ShotSpec,
    actor_contexts: Sequence[_ResolvedActorContext],
    prop_entries: Sequence[dict[str, Any]],
    identity_actors: Mapping[str, Any] | None,
) -> dict[str, Any]:
    rig_states: dict[str, dict[str, Any]] = {}
    checks: list[InvariantCheck] = []

    for ctx in actor_contexts:
        actor = ctx.spec.name
        rig_states[actor] = {
            "hood_up": ctx.hood_state == "raised",
            "hood_state": ctx.hood_state,
        }

        raw_props = ctx.profile.get("asymmetric_props")
        if raw_props is not None:
            if isinstance(raw_props, (str, bytes)) or not isinstance(raw_props, Sequence):
                raise ValueError(f"profiles[{actor!r}].asymmetric_props must be a sequence")
            for idx, prop in enumerate(raw_props):
                resolved = prompt_builder.resolve_asymmetric_prop(
                    prop,
                    ctx.camera_azimuth_deg,
                    label=f"profiles[{actor!r}].asymmetric_props[{idx}]",
                )
                if resolved is not None:
                    viewer_side = prompt_builder.project_anatomical_side(
                        prop["side"],
                        ctx.camera_azimuth_deg,
                    )
                    checks.append(
                        InvariantCheck(
                            id=f"prop_side:{actor}:{idx}",
                            category="prop_side",
                            actor=actor,
                            expected=viewer_side,
                            description=f"{actor}: {resolved}",
                            critical=True,
                        )
                    )

        if ctx.hood_state in ("lowered", "raised"):
            desc = (
                f"{actor} hood is lowered behind neck and bareheaded"
                if ctx.hood_state == "lowered"
                else f"{actor} hood is raised over crown framing face cleanly"
            )
            checks.append(
                InvariantCheck(
                    id=f"hood_state:{actor}",
                    category="hood_state",
                    actor=actor,
                    expected=ctx.hood_state,
                    description=desc,
                    critical=True,
                )
            )

    if not shot.scene_has_candle:
        checks.append(
            InvariantCheck(
                id="no_stray_candles",
                category="scene",
                actor=None,
                expected=True,
                description="Zero stray candles or candle flames in panel",
                critical=True,
            )
        )

    checks.append(
        InvariantCheck(
            id="no_extra_limbs",
            category="anatomy",
            actor=None,
            expected=True,
            description="Zero extra hands, arms, or duplicated carried props",
            critical=True,
        )
    )

    for craft_id, craft_desc in MANDATORY_CRAFT_CHECKS:
        checks.append(
            InvariantCheck(
                id=craft_id,
                category="craft",
                actor=None,
                expected=True,
                description=craft_desc,
                critical=True,
            )
        )

    if identity_actors is not None:
        for ctx in actor_contexts:
            actor = ctx.spec.name
            raw_record = identity_actors.get(actor)
            if raw_record is None:
                continue
            record = _require_mapping(raw_record, f"identity_catalog[{actor!r}]")
            raw_traits = record.get("traits")
            if raw_traits is None:
                continue
            traits = _require_mapping(raw_traits, f"identity_catalog[{actor!r}].traits")
            for trait_name, rule in traits.items():
                clean_trait = _require_non_empty_str(
                    trait_name, f"identity_catalog[{actor!r}].traits key"
                )
                default_critical = clean_trait.casefold() in _CRITICAL_IDENTITY_TRAITS
                if isinstance(rule, Mapping):
                    expected = rule.get("value")
                    if expected is None:
                        raise ValueError(
                            f"identity_catalog[{actor!r}].traits[{clean_trait!r}].value is required"
                        )
                    guide = _optional_str(
                        rule.get("guide"),
                        f"identity_catalog[{actor!r}].traits[{clean_trait!r}].guide",
                    )
                    critical = _require_bool(
                        rule.get("critical", default_critical),
                        f"identity_catalog[{actor!r}].traits[{clean_trait!r}].critical",
                    )
                else:
                    expected = _require_non_empty_str(
                        rule, f"identity_catalog[{actor!r}].traits[{clean_trait!r}]"
                    )
                    guide = ""
                    critical = default_critical
                description = (
                    f"{actor} {clean_trait}: {expected} ({guide})"
                    if guide
                    else f"{actor} {clean_trait}: {expected}"
                )
                checks.append(
                    InvariantCheck(
                        id=f"identity_trait:{actor}:{clean_trait}",
                        category="identity_trait",
                        actor=actor,
                        expected=expected,
                        description=description,
                        critical=critical,
                    )
                )

    for prop_spec, prop_entry in zip(shot.props, prop_entries):
        checks.append(
            InvariantCheck(
                id=f"prop_detail:{prop_spec.name}",
                category="prop_detail",
                actor=prop_spec.character_lora_owner,
                expected=prop_entry["prompt"],
                description=f"Refined Pass 3 prop {prop_spec.name}: {prop_entry['prompt']}",
                critical=True,
            )
        )

    return {
        "schema_version": 1,
        "panel_id": shot.panel_id,
        "rig_states": rig_states,
        "checks": [check.to_dict() for check in checks],
    }


def compile_panel(
    shot_spec: Mapping[str, Any],
    profiles_catalog: Mapping[str, Any],
    passes_manifest_path: Path,
    *,
    continuity_state: Mapping[str, Any] | None = None,
    identity_catalog: Mapping[str, Any] | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Compile shot + profiles + optional continuity + passes.json into (ink_spec_dict, invariants_dict)."""
    shot = _parse_shot_spec(shot_spec)
    profiles = _lookup_catalog_section(profiles_catalog, ("profiles", "actors"), "profiles_catalog")

    manifest_path = Path(passes_manifest_path).expanduser().resolve()
    try:
        passes_raw = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ValueError(f"{manifest_path}: {exc}") from exc
    passes_obj = _require_mapping(passes_raw, str(manifest_path))
    passes_masks = _require_mapping(passes_obj.get("masks"), f"{manifest_path}.masks")
    raw_passes_actors = passes_obj.get("actors")
    passes_actors: Mapping[str, Any] = (
        _require_mapping(raw_passes_actors, f"{manifest_path}.actors")
        if raw_passes_actors is not None
        else {}
    )
    raw_prop_masks = passes_obj.get("prop_masks")
    passes_prop_masks: Mapping[str, Any] = (
        _require_mapping(raw_prop_masks, f"{manifest_path}.prop_masks")
        if raw_prop_masks is not None
        else {}
    )
    raw_prop_bboxes = passes_obj.get("prop_bboxes")
    passes_prop_bboxes: Mapping[str, Any] = (
        _require_mapping(raw_prop_bboxes, f"{manifest_path}.prop_bboxes")
        if raw_prop_bboxes is not None
        else {}
    )

    if continuity_state is not None:
        cont_root = _require_mapping(continuity_state, "continuity_state")
        if "actors" in cont_root and cont_root["actors"] is not None:
            continuity_actors = _require_mapping(cont_root["actors"], "continuity_state.actors")
        else:
            continuity_actors = cont_root
    else:
        continuity_actors = {}

    identity_actors = (
        _lookup_catalog_section(identity_catalog, ("actors", "characters"), "identity_catalog")
        if identity_catalog is not None
        else None
    )

    actor_contexts: list[_ResolvedActorContext] = []
    for shot_actor in shot.actors:
        name = shot_actor.name
        if name not in passes_masks:
            raise ValueError(
                f"Actor {name!r} not found in passes.masks ({sorted(passes_masks.keys())})"
            )
        if name not in profiles:
            raise ValueError(f"Actor {name!r} not found in profiles_catalog")
        profile = _require_mapping(profiles[name], f"profiles[{name!r}]")

        passes_meta_raw = passes_actors.get(name)
        passes_az: float | None = None
        if passes_meta_raw is not None:
            passes_meta = _require_mapping(passes_meta_raw, f"passes.actors[{name!r}]")
            if passes_meta.get("camera_azimuth_deg") is not None:
                passes_az = _require_finite_float(
                    passes_meta["camera_azimuth_deg"],
                    f"passes.actors[{name!r}].camera_azimuth_deg",
                )
        if passes_az is not None:
            camera_azimuth_deg = passes_az
        elif shot_actor.camera_azimuth_deg is not None:
            camera_azimuth_deg = shot_actor.camera_azimuth_deg
        else:
            raise ValueError(
                f"Missing camera_azimuth_deg for actor {name!r} in {manifest_path} and shot_spec"
            )

        hood_state = _resolve_hood_state(name, shot_actor, profile, continuity_actors)
        angle_label = shot_actor.angle_label or _default_angle_label(camera_azimuth_deg)
        pass1_angle_label = shot_actor.pass1_angle_label or angle_label
        lighting = shot.scene_lighting if shot_actor.lighting is None else shot_actor.lighting
        actor_contexts.append(
            _ResolvedActorContext(
                spec=shot_actor,
                profile=profile,
                camera_azimuth_deg=camera_azimuth_deg,
                angle_label=angle_label,
                pass1_angle_label=pass1_angle_label,
                hood_state=hood_state,
                lighting=lighting,
            )
        )

    pass1_actor_clauses: list[str] = []
    actor_entries: list[dict[str, Any]] = []
    for ctx in actor_contexts:
        actor = ctx.spec
        p1_char = prompt_builder.compose_character_prompt(
            ctx.profile,
            angle_label=ctx.pass1_angle_label,
            camera_azimuth_deg=ctx.camera_azimuth_deg,
            expression=actor.expression,
            action=actor.action,
            lighting="",
            style_prefix="",
            hood_state=ctx.hood_state,
            scene_has_candle=shot.scene_has_candle,
            allow_negative_phrases=shot.allow_negative_phrases,
            prompt_pass="pass1",
        )
        if actor.position_phrase:
            pass1_actor_clauses.append(f"{actor.position_phrase}, {p1_char}")
        else:
            pass1_actor_clauses.append(p1_char)

        pass2_prompt = prompt_builder.compose_character_prompt(
            ctx.profile,
            angle_label=ctx.angle_label,
            camera_azimuth_deg=ctx.camera_azimuth_deg,
            expression=actor.expression,
            action=actor.pass2_action,
            lighting=ctx.lighting,
            style_prefix=shot.style_prefix,
            hood_state=ctx.hood_state,
            scene_has_candle=shot.scene_has_candle,
            allow_negative_phrases=shot.allow_negative_phrases,
            prompt_pass="pass2",
        )

        raw_lora_path = ctx.profile.get("lora_path")
        character_lora: dict[str, Any] | None = None
        if raw_lora_path is not None:
            lora_path = _require_non_empty_str(raw_lora_path, f"profiles[{actor.name!r}].lora_path")
            scale = (
                actor.lora_scale
                if actor.lora_scale is not None
                else _require_finite_float(
                    ctx.profile.get("lora_scale", 1.0),
                    f"profiles[{actor.name!r}].lora_scale",
                    minimum=0.0,
                    strictly_greater=True,
                )
            )
            character_lora = {"path": lora_path, "scale": scale}

        actor_entries.append(
            {
                "name": actor.name,
                "prompt": pass2_prompt,
                "character_lora": character_lora,
                "style_scale": actor.style_scale,
                "seed": actor.seed,
                "image_strength": actor.image_strength,
                "steps": actor.steps,
                "size": actor.size,
                "head_fraction": actor.head_fraction,
                "pad_px": actor.pad_px,
                "guide_blend": actor.guide_blend,
                "dilate_px": actor.dilate_px,
                "feather_px": actor.feather_px,
                "box_margin_px": actor.box_margin_px,
                "allow_overlap": actor.allow_overlap,
                "use_3d_head_bbox": actor.use_3d_head_bbox,
            }
        )

    pass1_parts = [
        part.strip(" ,")
        for part in (shot.style_prefix, shot.scene_setting, shot.scene_lighting, *pass1_actor_clauses)
        if part and part.strip(" ,")
    ]
    pass1_prompt = prompt_builder.validate_character_prompt(
        ", ".join(pass1_parts),
        scene_has_candle=shot.scene_has_candle,
        allow_negative_phrases=shot.allow_negative_phrases,
        label="pass1.prompt",
    )

    prop_entries: list[dict[str, Any]] = []
    for prop in shot.props:
        if prop.name not in passes_prop_masks:
            raise ValueError(
                f"Prop {prop.name!r} not found in passes.prop_masks ({sorted(passes_prop_masks.keys())})"
            )
        validated_prop_prompt = prompt_builder.validate_character_prompt(
            prop.prompt,
            scene_has_candle=shot.scene_has_candle,
            allow_negative_phrases=shot.allow_negative_phrases,
            label=f"props[{prop.name!r}].prompt",
        )
        validated_prop_prompt = validate_prop_prompt(
            validated_prop_prompt,
            allow_macro_triggers=shot.allow_macro_triggers,
            label=f"props[{prop.name!r}].prompt",
        )
        base_pad_px = prop.pad_px if prop.pad_px is not None else 28
        effective_min_crop_px = (
            prop.min_crop_px
            if prop.min_crop_px is not None
            else (220 if prop.pad_px is None else 0)
        )
        resolved_pad_px = base_pad_px
        if effective_min_crop_px > 0 and prop.name in passes_prop_bboxes:
            raw_bbox = passes_prop_bboxes[prop.name]
            if (
                isinstance(raw_bbox, Sequence)
                and not isinstance(raw_bbox, (str, bytes))
                and len(raw_bbox) == 4
                and all(
                    not isinstance(v, bool)
                    and isinstance(v, (int, float))
                    and math.isfinite(float(v))
                    for v in raw_bbox
                )
            ):
                x0, y0, x1, y1 = (float(v) for v in raw_bbox)
                if x1 > x0 and y1 > y0:
                    bbox_span = max(x1 - x0, y1 - y0)
                    needed_pad = max(0, math.ceil((effective_min_crop_px - bbox_span) / 2))
                    resolved_pad_px = max(base_pad_px, needed_pad)
        prop_lora: dict[str, Any] | None = None
        if prop.character_lora_owner is not None:
            owner = prop.character_lora_owner
            if owner not in profiles:
                raise ValueError(
                    f"Prop {prop.name!r} character_lora_owner {owner!r} not found in profiles_catalog"
                )
            owner_profile = _require_mapping(profiles[owner], f"profiles[{owner!r}]")
            raw_owner_lora = owner_profile.get("lora_path")
            if raw_owner_lora is None:
                raise ValueError(
                    f"Prop {prop.name!r} character_lora_owner {owner!r} has no lora_path in profile"
                )
            owner_lora_path = _require_non_empty_str(
                raw_owner_lora, f"profiles[{owner!r}].lora_path"
            )
            prop_lora_scale = (
                prop.lora_scale
                if prop.lora_scale is not None
                else _require_finite_float(
                    owner_profile.get("lora_scale", 1.0),
                    f"profiles[{owner!r}].lora_scale",
                    minimum=0.0,
                    strictly_greater=True,
                )
            )
            prop_lora = {"path": owner_lora_path, "scale": prop_lora_scale}

        prop_entries.append(
            {
                "name": prop.name,
                "prompt": validated_prop_prompt,
                "character_lora": prop_lora,
                "style_scale": prop.style_scale,
                "seed": prop.seed,
                "image_strength": prop.image_strength,
                "steps": prop.steps,
                "size": prop.size,
                "pad_px": resolved_pad_px,
                "guide_blend": prop.guide_blend,
                "dilate_px": prop.dilate_px,
                "feather_px": prop.feather_px,
                "box_margin_px": prop.box_margin_px,
                "init_source": prop.init_source,
            }
        )

    ink_spec_dict: dict[str, Any] = {
        "schema_version": 1,
        "passes_manifest": str(manifest_path),
        "style_lora": shot.style_lora,
        "cel_guide": dict(shot.cel_guide),
        "allow_negative_phrases": shot.allow_negative_phrases,
        "pass1": {
            "prompt": pass1_prompt,
            "seed": shot.pass1_seed,
            "image_strength": shot.pass1_image_strength,
            "steps": shot.pass1_steps,
        },
        "actors": actor_entries,
    }
    if prop_entries:
        ink_spec_dict["props"] = prop_entries

    validated = ink_panel.validate_panel_spec(ink_spec_dict, base_dir=manifest_path.parent)
    if validated.passes_manifest is not None:
        ink_spec_dict["passes_manifest"] = str(validated.passes_manifest)
    if validated.style_lora is not None and isinstance(ink_spec_dict.get("style_lora"), dict):
        ink_spec_dict["style_lora"]["path"] = str(validated.style_lora.path)
    for actor_obj, actor_dict in zip(validated.actors, ink_spec_dict["actors"]):
        if actor_obj.character_lora is not None and isinstance(
            actor_dict.get("character_lora"), dict
        ):
            actor_dict["character_lora"]["path"] = str(actor_obj.character_lora.path)
    if validated.props and isinstance(ink_spec_dict.get("props"), list):
        for prop_obj, prop_dict in zip(validated.props, ink_spec_dict["props"]):
            if prop_obj.character_lora is not None and isinstance(
                prop_dict.get("character_lora"), dict
            ):
                prop_dict["character_lora"]["path"] = str(prop_obj.character_lora.path)
    invariants_dict = _build_invariants(
        shot=shot,
        actor_contexts=actor_contexts,
        prop_entries=prop_entries,
        identity_actors=identity_actors,
    )
    return ink_spec_dict, invariants_dict


def _resolve_relative_path(raw_path: str, *, primary_dir: Path, fallback_dir: Path) -> str:
    candidate = Path(raw_path).expanduser()
    if candidate.is_absolute():
        return str(candidate.resolve())
    resolved_primary = (primary_dir / candidate).resolve()
    if resolved_primary.is_file():
        return str(resolved_primary)
    resolved_fallback = (fallback_dir / candidate).resolve()
    if resolved_fallback.is_file():
        return str(resolved_fallback)
    return raw_path


def _normalize_cli_paths(
    shot_raw: dict[str, Any],
    profiles_raw: dict[str, Any],
    *,
    shot_dir: Path,
    profiles_dir: Path,
    passes_dir: Path,
) -> tuple[dict[str, Any], dict[str, Any]]:
    shot_copy = json.loads(json.dumps(shot_raw))
    if isinstance(shot_copy.get("style_lora"), dict) and isinstance(
        shot_copy["style_lora"].get("path"), str
    ):
        shot_copy["style_lora"]["path"] = _resolve_relative_path(
            shot_copy["style_lora"]["path"], primary_dir=shot_dir, fallback_dir=passes_dir
        )

    profiles_copy = json.loads(json.dumps(profiles_raw))

    def _resolve_profile_loras(section: dict[str, Any]) -> None:
        for entry in section.values():
            if isinstance(entry, dict) and isinstance(entry.get("lora_path"), str):
                entry["lora_path"] = _resolve_relative_path(
                    entry["lora_path"], primary_dir=profiles_dir, fallback_dir=passes_dir
                )

    if isinstance(profiles_copy, dict):
        _resolve_profile_loras(profiles_copy)
        for wrapper in ("profiles", "actors"):
            if isinstance(profiles_copy.get(wrapper), dict):
                _resolve_profile_loras(profiles_copy[wrapper])
    return shot_copy, profiles_copy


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


def _load_json_object(path: Path, label: str) -> dict[str, Any]:
    resolved = path.expanduser().resolve()
    try:
        raw = json.loads(resolved.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ValueError(f"{resolved}: {exc}") from exc
    if not isinstance(raw, dict):
        raise ValueError(f"{label} ({resolved}) must be a JSON object")
    return raw


def cli(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--shot", required=True, type=Path, help="Approved shot specification JSON")
    parser.add_argument("--profiles", required=True, type=Path, help="Character profiles catalog JSON")
    parser.add_argument("--passes-manifest", required=True, type=Path, help="Rendered passes.json manifest")
    parser.add_argument("--out-spec", required=True, type=Path, help="Output panel_ink.json path")
    parser.add_argument("--out-invariants", required=True, type=Path, help="Output invariants.json path")
    parser.add_argument("--continuity", type=Path, default=None, help="Optional continuity state JSON")
    parser.add_argument("--identity", type=Path, default=None, help="Optional Identity.json catalog")
    args = parser.parse_args(argv)

    shot_path = args.shot.expanduser().resolve()
    profiles_path = args.profiles.expanduser().resolve()
    passes_path = args.passes_manifest.expanduser().resolve()

    shot_raw = _load_json_object(shot_path, "shot")
    profiles_raw = _load_json_object(profiles_path, "profiles")
    shot_norm, profiles_norm = _normalize_cli_paths(
        shot_raw,
        profiles_raw,
        shot_dir=shot_path.parent,
        profiles_dir=profiles_path.parent,
        passes_dir=passes_path.parent,
    )
    continuity_raw = (
        _load_json_object(args.continuity, "continuity")
        if args.continuity is not None
        else None
    )
    identity_raw = (
        _load_json_object(args.identity, "identity")
        if args.identity is not None
        else None
    )

    ink_spec_dict, invariants_dict = compile_panel(
        shot_norm,
        profiles_norm,
        passes_path,
        continuity_state=continuity_raw,
        identity_catalog=identity_raw,
    )

    out_spec_path = args.out_spec.expanduser().resolve()
    out_inv_path = args.out_invariants.expanduser().resolve()
    _atomic_write_text(out_spec_path, json.dumps(ink_spec_dict, indent=2) + "\n")
    _atomic_write_text(out_inv_path, json.dumps(invariants_dict, indent=2) + "\n")

    summary = {
        "schema_version": 1,
        "panel_id": invariants_dict["panel_id"],
        "out_spec": str(out_spec_path),
        "out_invariants": str(out_inv_path),
        "actors": [actor["name"] for actor in ink_spec_dict["actors"]],
        "props": [prop["name"] for prop in ink_spec_dict.get("props", [])],
        "checks_count": len(invariants_dict["checks"]),
        "critical_checks_count": sum(
            1 for check in invariants_dict["checks"] if check.get("critical")
        ),
    }
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(cli())
    except (ValueError, OSError) as exc:
        sys.exit(f"compile_panel_spec: {exc}")
