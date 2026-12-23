"""Pure-Python Edition 5 comic prompt builder and 3D anatomical side projector."""
from __future__ import annotations

import argparse
from collections.abc import Mapping, Sequence
import json
import math
from pathlib import Path
import re
import sys
from typing import Any, Literal

try:
    from .ink_panel import validate_positive_prompt
except ImportError:
    from ink_panel import validate_positive_prompt

AnatomicalSide = Literal["L", "R"]
ProjectedSide = Literal["viewer's left", "viewer's right", "far side"]
HoodState = Literal["none", "lowered", "raised"]
PromptPass = Literal["full", "pass1", "pass2"]
PassScope = Literal["both", "pass1", "pass2", "pass3"]

DEFAULT_E5_STYLE_PREFIX = (
    "tmr_e5_ink, hand-inked gothic dark fantasy graphic novel comic art, crisp bold black "
    "pen outlines and dense intricate directional scratchboard pen hatching across wood grain, "
    "skin, hair, and cloth, vibrant radiant golden-orange rim highlights contrasting sharply "
    "against deep cool slate-indigo shadows"
)
DEFAULT_LIGHTING = "warm amber rim light and deep slate-indigo shadow pools"

_VALID_ANATOMICAL_SIDES = frozenset({"L", "R"})
_VALID_PROMPT_PASSES = frozenset({"full", "pass1", "pass2"})
_VALID_PASS_SCOPES = frozenset({"both", "pass1", "pass2", "pass3"})
_HOOD_STATE_PHRASES: dict[str, str] = {
    "none": "",
    "lowered": "lowered hood folded behind the neck, bareheaded",
    "raised": (
        "wide loose draped hood pulled up over the crown with a deep shadowed "
        "front opening framing the face cleanly inside the smooth unbroken outer hood fabric"
    ),
}
_CANDLELIGHT_RE = re.compile(r"\bcandle[- ]?(?:light|lit)\b", re.IGNORECASE)
_MACRO_TRIGGER_RE = re.compile(
    r"\b(?:close[- ]?up|closeup|macro|bokeh|shallow\s+depth\s+of\s+field)\b",
    re.IGNORECASE,
)


def _require_finite_float(value: Any, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{label} must be a finite number")
    num = float(value)
    if not math.isfinite(num):
        raise ValueError(f"{label} must be a finite number")
    return num


def _require_non_empty_str(value: Any, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{label} must be a non-empty string")
    return value.strip()


def _clean_optional_text(value: Any, label: str) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, Sequence) and not isinstance(value, (bytes, bytearray)):
        parts: list[str] = []
        for idx, item in enumerate(value):
            if not isinstance(item, str):
                raise ValueError(f"{label}[{idx}] must be a string")
            cleaned = item.strip()
            if cleaned:
                parts.append(cleaned)
        return ", ".join(parts)
    raise ValueError(f"{label} must be a string or sequence of strings")


def project_anatomical_side(
    anatomical_side: AnatomicalSide,
    camera_azimuth_deg: float,
    *,
    occlusion_dot: float = 0.75,
) -> ProjectedSide:
    """Project an anatomical side ('L'/'R') into viewer space for a Blender camera azimuth.

    Conventions match MPFB2/Blender hero rig space:
    - Hero faces -Y; +X is anatomical left ('L'), -X is anatomical right ('R'), +Z is up.
    - Camera at azimuth `a` sits at `(sin(a), -cos(a), 0) * dist` looking toward the origin,
      so `0 deg` is front view, `+deg` orbits toward hero's anatomical left (+X),
      `-deg` orbits toward hero's anatomical right (-X), and `±180 deg` is rear view.
    """
    if anatomical_side not in _VALID_ANATOMICAL_SIDES:
        raise ValueError(f"anatomical_side must be 'L' or 'R', got {anatomical_side!r}")
    az_deg = _require_finite_float(camera_azimuth_deg, "camera_azimuth_deg")
    occ = _require_finite_float(occlusion_dot, "occlusion_dot")
    if occ <= 0.0 or occ > 1.0:
        raise ValueError(f"occlusion_dot must be in (0.0, 1.0], got {occ}")

    norm_deg = ((az_deg + 180.0) % 360.0) - 180.0
    rad = math.radians(norm_deg)
    sin_a = math.sin(rad)
    cos_a = math.cos(rad)

    # Camera forward vector (camera -> hero) is (-sin_a, cos_a, 0);
    # camera right vector is forward x +Z = (cos_a, sin_a, 0).
    side_x = 1.0 if anatomical_side == "L" else -1.0
    away_dot = side_x * (-sin_a)
    if away_dot > occ:
        return "far side"

    right_dot = side_x * cos_a
    if abs(right_dot) < 1e-12:
        return "viewer's right" if anatomical_side == "L" else "viewer's left"
    if right_dot > 0.0:
        return "viewer's right"
    return "viewer's left"


def _validate_pass_scope(raw_scope: Any, label: str = "pass_scope") -> PassScope:
    if not isinstance(raw_scope, str) or raw_scope not in _VALID_PASS_SCOPES:
        raise ValueError(
            f"{label} must be one of 'both', 'pass1', 'pass2', 'pass3', got {raw_scope!r}"
        )
    return raw_scope  # type: ignore[return-value]


def _validate_prompt_pass(raw_pass: Any) -> PromptPass:
    if not isinstance(raw_pass, str) or raw_pass not in _VALID_PROMPT_PASSES:
        raise ValueError(
            f"prompt_pass must be one of 'full', 'pass1', 'pass2', got {raw_pass!r}"
        )
    return raw_pass  # type: ignore[return-value]


def resolve_asymmetric_prop(
    prop: Mapping[str, Any],
    camera_azimuth_deg: float,
    *,
    occlusion_dot: float = 0.75,
    label: str = "asymmetric_prop",
) -> str | None:
    """Resolve `{side}` / `{viewer_side}` on one asymmetric prop entry to camera-relative phrasing.

    Returns None when the prop is occluded on the far side.
    """
    if not isinstance(prop, Mapping):
        raise ValueError(f"{label} must be a mapping")
    if "pass_scope" in prop:
        _validate_pass_scope(prop["pass_scope"], f"{label}.pass_scope")
    side = prop.get("side")
    if side not in _VALID_ANATOMICAL_SIDES:
        raise ValueError(f"{label}.side must be 'L' or 'R', got {side!r}")
    raw_text = _require_non_empty_str(prop.get("text"), f"{label}.text")

    viewer_side = project_anatomical_side(
        side,
        camera_azimuth_deg,
        occlusion_dot=occlusion_dot,
    )
    if viewer_side == "far side":
        return None

    has_placeholder = "{side}" in raw_text or "{viewer_side}" in raw_text
    resolved = raw_text.replace("{viewer_side}", viewer_side).replace("{side}", viewer_side)
    if not has_placeholder and viewer_side not in resolved:
        resolved = f"{resolved} ({viewer_side})"
    return resolved.strip()


def validate_character_prompt(
    prompt: str,
    *,
    scene_has_candle: bool = False,
    allow_negative_phrases: bool = False,
    label: str = "character_prompt",
) -> str:
    """Ensure a composed prompt is positive-only and free of stray candlelight when absent."""
    if not isinstance(scene_has_candle, bool):
        raise ValueError("scene_has_candle must be a boolean")
    cleaned = validate_positive_prompt(
        prompt,
        allow_negative_phrases=allow_negative_phrases,
        label=label,
    )
    if not scene_has_candle:
        match = _CANDLELIGHT_RE.search(cleaned)
        if match is not None:
            raise ValueError(
                f"{label} contains {match.group(0)!r} with scene_has_candle=False; "
                "use non-candle lighting phrasing or set scene_has_candle=True."
            )
    return cleaned


def validate_prop_prompt(
    text: str,
    *,
    allow_macro_triggers: bool = False,
    label: str = "prop.prompt",
) -> str:
    """Reject macro/depth-of-field blur trigger phrases in Pass 3 prop prompts."""
    if not isinstance(allow_macro_triggers, bool):
        raise ValueError("allow_macro_triggers must be a boolean")
    cleaned = _require_non_empty_str(text, label)
    if not allow_macro_triggers:
        match = _MACRO_TRIGGER_RE.search(cleaned)
        if match is not None:
            raise ValueError(
                f"{label} contains macro blur trigger {match.group(0)!r}; "
                "macro/depth-of-field terms trigger photoreal bokeh blur in Z-Image-Turbo. "
                "Describe the prop in flat 2D comic illustration context or set allow_macro_triggers=true."
            )
    return cleaned


def compose_character_prompt(
    profile: Mapping[str, Any],
    *,
    angle_label: str,
    camera_azimuth_deg: float,
    expression: str = "",
    action: str = "",
    lighting: str = DEFAULT_LIGHTING,
    style_prefix: str = DEFAULT_E5_STYLE_PREFIX,
    hood_state: HoodState = "none",
    scene_has_candle: bool = False,
    allow_negative_phrases: bool = False,
    occlusion_dot: float = 0.75,
    prompt_pass: PromptPass = "full",
) -> str:
    """Compose a positive-only Edition 5 prompt for Z-Image-Turbo with projected prop sides."""
    if not isinstance(profile, Mapping):
        raise ValueError("profile must be a mapping")
    if not isinstance(hood_state, str) or hood_state not in _HOOD_STATE_PHRASES:
        raise ValueError(
            f"hood_state must be one of 'none', 'lowered', 'raised', got {hood_state!r}"
        )
    clean_pass = _validate_prompt_pass(prompt_pass)
    clean_angle = _require_non_empty_str(angle_label, "angle_label")
    _require_finite_float(camera_azimuth_deg, "camera_azimuth_deg")

    raw_trigger = (
        None
        if clean_pass == "pass1"
        else (profile.get("trigger") or profile.get("lora_trigger"))
    )
    if hood_state == "raised":
        if clean_pass == "pass1":
            appearance_keys: tuple[str, ...] = (
                "pass1_raised_hood_appearance",
                "raised_hood_appearance",
                "pass1_appearance",
                "appearance",
                "identity",
                "face",
                "description",
            )
            hair_keys: tuple[str, ...] = ("raised_hood_hair", "hair")
        elif clean_pass == "pass2":
            appearance_keys = (
                "pass2_raised_hood_appearance",
                "raised_hood_appearance",
                "pass2_appearance",
                "appearance",
                "identity",
                "face",
                "description",
            )
            hair_keys = ("pass2_raised_hood_hair", "raised_hood_hair", "pass2_hair", "hair")
        else:
            appearance_keys = (
                "raised_hood_appearance",
                "appearance",
                "identity",
                "face",
                "description",
            )
            hair_keys = ("raised_hood_hair", "hair")
    else:
        if clean_pass == "pass1":
            appearance_keys = (
                "pass1_appearance",
                "appearance",
                "identity",
                "face",
                "description",
            )
            hair_keys = ("hair",)
        elif clean_pass == "pass2":
            appearance_keys = (
                "pass2_appearance",
                "appearance",
                "identity",
                "face",
                "description",
            )
            hair_keys = ("pass2_hair", "hair")
        else:
            appearance_keys = ("appearance", "identity", "face", "description")
            hair_keys = ("hair",)

    raw_appearance = next(
        (profile[key] for key in appearance_keys if profile.get(key)),
        None,
    )
    raw_hair = next(
        (profile[key] for key in hair_keys if key in profile and profile[key] is not None),
        None,
    )
    if clean_pass == "pass2" and "pass2_wardrobe" in profile and profile["pass2_wardrobe"] is not None:
        raw_wardrobe = profile["pass2_wardrobe"]
    else:
        raw_wardrobe = (
            (profile.get("pass1_wardrobe") if clean_pass == "pass1" else None)
            or profile.get("wardrobe")
            or profile.get("costume")
            or profile.get("outfit")
        )

    segments: list[str] = []
    for raw_seg, seg_label in (
        (style_prefix, "style_prefix"),
        (raw_trigger, "profile.trigger"),
        (clean_angle, "angle_label"),
        (raw_appearance, "profile.appearance"),
        (raw_hair, "profile.hair"),
        (raw_wardrobe, "profile.wardrobe"),
    ):
        text = _clean_optional_text(raw_seg, seg_label)
        if text:
            segments.append(text.strip(" ,"))

    raw_props = profile.get("asymmetric_props")
    if raw_props is not None:
        if isinstance(raw_props, (str, bytes)) or not isinstance(raw_props, Sequence):
            raise ValueError("profile.asymmetric_props must be a list of {side, text} mappings")
        for idx, prop in enumerate(raw_props):
            prop_label = f"profile.asymmetric_props[{idx}]"
            resolved_prop = resolve_asymmetric_prop(
                prop,
                camera_azimuth_deg,
                occlusion_dot=occlusion_dot,
                label=prop_label,
            )
            pass_scope = prop.get("pass_scope", "both") if "pass_scope" in prop else "both"
            if clean_pass != "full" and pass_scope not in {"both", clean_pass}:
                continue
            if resolved_prop:
                segments.append(resolved_prop.strip(" ,"))

    for raw_seg, seg_label in (
        (expression, "expression"),
        (action, "action"),
        (lighting, "lighting"),
    ):
        text = _clean_optional_text(raw_seg, seg_label)
        if text:
            segments.append(text.strip(" ,"))

    hood_phrase = _HOOD_STATE_PHRASES[hood_state]
    if hood_phrase:
        segments.append(hood_phrase)

    composed = ", ".join(part for part in segments if part)
    return validate_character_prompt(
        composed,
        scene_has_candle=scene_has_candle,
        allow_negative_phrases=allow_negative_phrases,
    )


def cli(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--profile", required=True, type=Path, help="Path to character profile JSON")
    parser.add_argument("--angle", required=True, help="Angle label (e.g. 'three-quarter bust')")
    parser.add_argument("--azimuth", required=True, type=float, help="Camera azimuth in degrees")
    parser.add_argument("--expression", default="", help="Optional facial expression")
    parser.add_argument("--action", default="", help="Optional pose/action")
    parser.add_argument("--lighting", default=DEFAULT_LIGHTING, help="Lighting description")
    parser.add_argument("--style-prefix", default=DEFAULT_E5_STYLE_PREFIX, help="Edition 5 style prefix")
    parser.add_argument(
        "--hood-state",
        choices=("none", "lowered", "raised"),
        default="none",
        help="Optional hood posture state",
    )
    parser.add_argument("--scene-has-candle", action="store_true")
    parser.add_argument(
        "--pass",
        dest="prompt_pass",
        choices=("full", "pass1", "pass2"),
        default="full",
        help="Prompt pass mode (full, pass1, pass2)",
    )
    args = parser.parse_args(argv)

    try:
        profile_data = json.loads(args.profile.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ValueError(f"{args.profile}: {exc}") from exc

    prompt = compose_character_prompt(
        profile_data,
        angle_label=args.angle,
        camera_azimuth_deg=args.azimuth,
        expression=args.expression,
        action=args.action,
        lighting=args.lighting,
        style_prefix=args.style_prefix,
        hood_state=args.hood_state,
        scene_has_candle=args.scene_has_candle,
        prompt_pass=args.prompt_pass,
    )
    print(prompt)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(cli())
    except (ValueError, OSError) as exc:
        sys.exit(f"prompt_builder: {exc}")
