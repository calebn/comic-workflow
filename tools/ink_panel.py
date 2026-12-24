"""Two-pass Apple Silicon MLX (mflux) comic panel inking pipeline."""
from __future__ import annotations

import argparse
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
import hashlib
import json
import math
import os
from pathlib import Path
import re
import struct
import subprocess
import sys
import tempfile
import time
from typing import Any, Iterable, Literal, Mapping, Sequence

REPO_ROOT = Path(__file__).resolve().parents[1]
PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
_CREDENTIAL_PREFIXES = ("COMIC_ASSET_", "AWS_")

_NEGATIVE_PHRASE_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "negative contraction",
        re.compile(
            r"\b(?:do\s+not|don['’]t|cannot|can['’]t|won['’]t|doesn['’]t|isn['’]t|aren['’]t)\b",
            re.IGNORECASE,
        ),
    ),
    ("no", re.compile(r"\bno[\s-]+\w+", re.IGNORECASE)),
    ("not", re.compile(r"\bnot\s+\w+", re.IGNORECASE)),
    ("without", re.compile(r"\bwithout\s+\w+", re.IGNORECASE)),
    ("never", re.compile(r"\bnever\s+\w+", re.IGNORECASE)),
    ("avoid", re.compile(r"\bavoid\s+\w+", re.IGNORECASE)),
)


def _sanitized_child_env(env: Mapping[str, str]) -> dict[str, str]:
    return {
        k: v
        for k, v in env.items()
        if k not in {"HF_TOKEN", "HUGGING_FACE_HUB_TOKEN"}
        and not k.startswith(_CREDENTIAL_PREFIXES)
    }


def _import_runtime_mflux() -> Any:
    if str(REPO_ROOT) not in sys.path:
        sys.path.insert(0, str(REPO_ROOT))
    from runtime import mflux as runtime_mflux  # type: ignore[import-not-found]

    return runtime_mflux


def _lazy_import_pil() -> tuple[Any, Any, Any, Any, Any]:
    try:
        from PIL import Image, ImageChops, ImageEnhance, ImageFilter, ImageOps
    except ModuleNotFoundError as exc:
        raise ValueError(
            "Pillow (PIL) is required for panel image operations. "
            "Run with the mflux runtime venv python or pass --mflux-python."
        ) from exc
    return Image, ImageChops, ImageEnhance, ImageFilter, ImageOps


def _lazy_import_numpy() -> Any:
    try:
        import numpy as np
    except ModuleNotFoundError as exc:
        raise ValueError(
            "NumPy is required for panel image operations. "
            "Run with the mflux runtime venv python or pass --mflux-python."
        ) from exc
    return np


def _require_dict(value: Any, label: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ValueError(f"{label} must be an object")
    return value


def _require_non_empty_str(value: Any, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{label} must be a non-empty string")
    return value.strip()


def _require_bool(value: Any, label: str) -> bool:
    if not isinstance(value, bool):
        raise ValueError(f"{label} must be a boolean")
    return value


def _require_non_bool_int(
    value: Any,
    label: str,
    *,
    minimum: int = 1,
    maximum: int | None = None,
) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < minimum:
        raise ValueError(f"{label} must be an integer >= {minimum}")
    if maximum is not None and value > maximum:
        raise ValueError(f"{label} must be an integer <= {maximum}")
    return value


def _require_odd_int(value: Any, label: str, *, minimum: int = 1) -> int:
    num = _require_non_bool_int(value, label, minimum=minimum)
    if num % 2 == 0:
        raise ValueError(f"{label} must be an odd integer >= {minimum}, got {num}")
    return num


def _require_finite_float(
    value: Any,
    label: str,
    *,
    minimum: float = 0.0,
    maximum: float | None = None,
    strictly_greater: bool = False,
    strictly_less: bool = False,
) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{label} must be a finite number")
    number = float(value)
    if not math.isfinite(number):
        raise ValueError(f"{label} must be a finite number")
    if strictly_greater and number <= minimum:
        raise ValueError(f"{label} must be > {minimum}")
    if not strictly_greater and number < minimum:
        raise ValueError(f"{label} must be >= {minimum}")
    if maximum is not None:
        if strictly_less and number >= maximum:
            raise ValueError(f"{label} must be < {maximum}")
        if not strictly_less and number > maximum:
            raise ValueError(f"{label} must be <= {maximum}")
    return number


def _require_safe_segment(value: Any, label: str) -> str:
    cleaned = _require_non_empty_str(value, label)
    if (
        "/" in cleaned
        or "\\" in cleaned
        or "\x00" in cleaned
        or cleaned in {".", ".."}
        or ".." in cleaned
        or cleaned.startswith(".")
    ):
        raise ValueError(f"{label} must be a safe single path segment: {value!r}")
    return cleaned


def _require_float_sequence(
    value: Any,
    label: str,
    length: int,
    *,
    minimum: float = 0.0,
    maximum: float | None = None,
    strictly_greater: bool = False,
) -> tuple[float, ...]:
    if isinstance(value, (str, bytes)) or not isinstance(value, Sequence) or len(value) != length:
        raise ValueError(f"{label} must be a {length}-element list")
    return tuple(
        _require_finite_float(
            item,
            f"{label}[{idx}]",
            minimum=minimum,
            maximum=maximum,
            strictly_greater=strictly_greater,
        )
        for idx, item in enumerate(value)
    )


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


def _atomic_save_png(img: Any, target: Path) -> Path:
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="wb",
            dir=target.parent,
            prefix=f".{target.name}.",
            suffix=".tmp.png",
            delete=False,
        ) as handle:
            tmp_path = Path(handle.name)
        img.save(tmp_path, format="PNG")
        with tmp_path.open("rb") as saved:
            os.fsync(saved.fileno())
        os.replace(tmp_path, target)
    except Exception:
        if tmp_path is not None:
            tmp_path.unlink(missing_ok=True)
        raise
    return target


def _atomic_save_generated_image(gen_img: Any, target: Path) -> Path:
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="wb",
            dir=target.parent,
            prefix=f".{target.name}.",
            suffix=".tmp.png",
            delete=False,
        ) as handle:
            tmp_path = Path(handle.name)
        gen_img.save(tmp_path, overwrite=True)
        with tmp_path.open("rb") as saved:
            os.fsync(saved.fileno())
        os.replace(tmp_path, target)
    except Exception:
        if tmp_path is not None:
            tmp_path.unlink(missing_ok=True)
        raise
    return target


def sha256_file(path: Path) -> str:
    """Compute lowercase SHA-256 hex digest of a non-empty file."""
    if not path.is_file() or path.stat().st_size == 0:
        raise ValueError(f"Missing or empty file: {path}")
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while True:
            chunk = handle.read(1024 * 1024)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def _read_png_dimensions(path: Path) -> tuple[int, int]:
    with path.open("rb") as handle:
        header = handle.read(24)
    if len(header) < 24 or header[:8] != PNG_MAGIC or header[12:16] != b"IHDR":
        raise ValueError(f"{path}: invalid PNG image")
    width, height = struct.unpack(">II", header[16:24])
    return int(width), int(height)


def _read_image_dimensions(path: Path) -> tuple[int, int]:
    if path.suffix.lower() == ".png":
        return _read_png_dimensions(path)
    image_mod, *_ = _lazy_import_pil()
    with image_mod.open(path) as img:
        return int(img.width), int(img.height)


def _resolve_existing_file(
    raw_path: Any,
    base_dir: Path,
    label: str,
    *,
    contain_within: Path | None = None,
) -> Path:
    text = _require_non_empty_str(raw_path, label)
    path = Path(text).expanduser()
    if not path.is_absolute():
        path = base_dir / path
    resolved = path.resolve()
    if contain_within is not None:
        base_resolved = contain_within.resolve()
        try:
            resolved.relative_to(base_resolved)
        except ValueError as exc:
            raise ValueError(f"{label} escapes {base_resolved}: {resolved}") from exc
    if not resolved.is_file() or resolved.stat().st_size == 0:
        raise ValueError(f"{label} not found or empty: {resolved}")
    return resolved


def _require_output_within(raw_path: Any, out_root: Path, label: str) -> Path:
    text = _require_non_empty_str(raw_path, label)
    resolved = Path(text).expanduser().resolve()
    try:
        resolved.relative_to(out_root)
    except ValueError as exc:
        raise ValueError(f"Worker output {label} escapes {out_root}: {resolved}") from exc
    if not resolved.is_file() or resolved.stat().st_size == 0:
        raise ValueError(f"Missing or empty worker output {label}: {resolved}")
    return resolved


def validate_positive_prompt(
    prompt: Any,
    *,
    allow_negative_phrases: bool = False,
    label: str = "prompt",
) -> str:
    """Validate that prompt is non-empty and free of negative phrasing traps."""
    cleaned = _require_non_empty_str(prompt, label)
    if not allow_negative_phrases:
        for _, pattern in _NEGATIVE_PHRASE_PATTERNS:
            match = pattern.search(cleaned)
            if match is not None:
                raise ValueError(
                    f"{label} contains negative phrasing trap {match.group(0)!r}; "
                    "Z-Image-Turbo (guidance=0.0) activates forbidden tokens. "
                    "Rewrite with positive-only descriptions or set allow_negative_phrases=true."
                )
    return cleaned


@dataclass(frozen=True)
class WarmLightConfig:
    center: tuple[float, float] = (0.46, 0.78)
    radius: tuple[float, float] = (0.25, 0.32)
    rgb: tuple[float, float, float] = (65.0, 38.0, 10.0)


@dataclass(frozen=True)
class CelGuideConfig:
    median_size: int = 5
    saturation: float = 1.28
    contrast: float = 1.32
    posterize_bits: int = 4
    line_thickness_filter: int = 3
    bg_tint: tuple[float, float, float] = (0.32, 0.30, 0.42)
    warm_light: WarmLightConfig | None = None


@dataclass(frozen=True)
class LoraSpec:
    path: Path
    scale: float


@dataclass(frozen=True)
class Pass1Spec:
    prompt: str
    seed: int = 42
    image_strength: float = 0.16
    steps: int = 9


@dataclass(frozen=True)
class ActorPass2Spec:
    name: str
    prompt: str
    character_lora: LoraSpec | None = None
    style_scale: float = 1.0
    seed: int = 42
    image_strength: float = 0.42
    steps: int = 9
    size: int = 512
    head_fraction: float = 0.44
    pad_px: int = 36
    pad_top_px: int | None = None
    guide_blend: float = 0.0
    dilate_px: int = 17
    feather_px: float = 8.0
    box_margin_px: int | None = None
    allow_overlap: bool = False
    use_3d_head_bbox: bool = True
    style_lora_path: Path | None = None


PropInitSource = Literal["composite", "cel_inside_mask"]
_VALID_PROP_INIT_SOURCES = frozenset({"composite", "cel_inside_mask"})

PropMode = Literal["generative", "deterministic_overlay"]
_VALID_PROP_MODES = frozenset({"generative", "deterministic_overlay"})


def validate_prop_init_source(value: Any, label: str = "init_source") -> PropInitSource:
    """Validate Pass 3 prop init_source mode ('composite' or 'cel_inside_mask')."""
    if not isinstance(value, str) or value not in _VALID_PROP_INIT_SOURCES:
        raise ValueError(
            f"{label} must be one of 'composite', 'cel_inside_mask', got {value!r}"
        )
    return value  # type: ignore[return-value]


def validate_prop_mode(value: Any, label: str = "mode") -> PropMode:
    """Validate Pass 3 prop execution mode ('generative' or 'deterministic_overlay')."""
    if not isinstance(value, str) or value not in _VALID_PROP_MODES:
        raise ValueError(
            f"{label} must be one of 'generative', 'deterministic_overlay', got {value!r}"
        )
    return value  # type: ignore[return-value]


@dataclass(frozen=True)
class PropPass3Spec:
    name: str
    prompt: str
    mode: PropMode = "generative"
    character_lora: LoraSpec | None = None
    style_scale: float = 0.50
    seed: int = 42
    image_strength: float = 0.38
    steps: int = 9
    size: int = 512
    pad_px: int = 28
    guide_blend: float = 0.25
    dilate_px: int = 9
    feather_px: float = 5.0
    box_margin_px: int | None = None
    init_source: PropInitSource = "composite"
    tint_strength: float = 0.45
    edge_blend_px: float = 1.0


def resolve_box_margin_px(
    pad_px: int,
    dilate_px: int,
    box_margin_px: int | None = None,
) -> int:
    """Resolve inner box-edge fade margin so it never bleeds into the actor core on padded edges."""
    if box_margin_px is not None:
        return _require_non_bool_int(box_margin_px, "box_margin_px", minimum=0)
    return max(0, min(20, int(pad_px) - int(dilate_px) // 2))


@dataclass(frozen=True)
class PanelInkSpec:
    schema_version: int
    lit: Path
    lineart: Path
    masks: dict[str, Path]
    width: int
    height: int
    style_lora: LoraSpec | None
    cel_guide: CelGuideConfig
    pass1: Pass1Spec
    actors: tuple[ActorPass2Spec, ...]
    allow_negative_phrases: bool = False
    passes_manifest: Path | None = None
    actor_head_bboxes: dict[str, tuple[int, int, int, int]] = field(default_factory=dict)
    prop_masks: dict[str, Path] = field(default_factory=dict)
    prop_bboxes: dict[str, tuple[int, int, int, int]] = field(default_factory=dict)
    prop_overlays: dict[str, Path] = field(default_factory=dict)
    props: tuple[PropPass3Spec, ...] = ()


def _resolve_lora_path(raw: Any, base_dir: Path, label: str) -> Path:
    path = _resolve_existing_file(raw, base_dir, label)
    if path.suffix.lower() != ".safetensors":
        raise ValueError(f"{label} must be a .safetensors file: {path}")
    return path


def _parse_lora_spec(raw: Any, base_dir: Path, label: str) -> LoraSpec | None:
    if raw is None:
        return None
    obj = _require_dict(raw, label)
    path = _resolve_lora_path(obj.get("path"), base_dir, f"{label}.path")
    scale_raw = obj.get("scale", 1.0)
    scale = _require_finite_float(scale_raw, f"{label}.scale", minimum=0.0, strictly_greater=True)
    return LoraSpec(path=path, scale=scale)


def parse_cel_guide_config(raw: Any) -> CelGuideConfig:
    if raw is None:
        return CelGuideConfig()
    obj = _require_dict(raw, "cel_guide")
    median_size = _require_odd_int(obj.get("median_size", 5), "cel_guide.median_size", minimum=1)
    saturation = _require_finite_float(
        obj.get("saturation", 1.28), "cel_guide.saturation", minimum=0.0
    )
    contrast = _require_finite_float(obj.get("contrast", 1.32), "cel_guide.contrast", minimum=0.0)
    posterize_bits = _require_non_bool_int(
        obj.get("posterize_bits", 4), "cel_guide.posterize_bits", minimum=1, maximum=8
    )
    line_thickness_filter = _require_odd_int(
        obj.get("line_thickness_filter", 3), "cel_guide.line_thickness_filter", minimum=1
    )
    bg_tint_tuple = _require_float_sequence(
        obj.get("bg_tint", [0.32, 0.30, 0.42]),
        "cel_guide.bg_tint",
        3,
        minimum=0.0,
    )
    bg_tint = (bg_tint_tuple[0], bg_tint_tuple[1], bg_tint_tuple[2])

    warm_raw = obj.get("warm_light")
    warm_light: WarmLightConfig | None = None
    if warm_raw is not None:
        wobj = _require_dict(warm_raw, "cel_guide.warm_light")
        center_t = _require_float_sequence(
            wobj.get("center", [0.46, 0.78]),
            "cel_guide.warm_light.center",
            2,
            minimum=0.0,
            maximum=1.0,
        )
        radius_t = _require_float_sequence(
            wobj.get("radius", [0.25, 0.32]),
            "cel_guide.warm_light.radius",
            2,
            minimum=0.0,
            strictly_greater=True,
        )
        rgb_t = _require_float_sequence(
            wobj.get("rgb", [65.0, 38.0, 10.0]),
            "cel_guide.warm_light.rgb",
            3,
            minimum=0.0,
        )
        warm_light = WarmLightConfig(
            center=(center_t[0], center_t[1]),
            radius=(radius_t[0], radius_t[1]),
            rgb=(rgb_t[0], rgb_t[1], rgb_t[2]),
        )

    return CelGuideConfig(
        median_size=median_size,
        saturation=saturation,
        contrast=contrast,
        posterize_bits=posterize_bits,
        line_thickness_filter=line_thickness_filter,
        bg_tint=bg_tint,
        warm_light=warm_light,
    )


def _validate_pixel_bbox(
    raw_bbox: Any,
    *,
    width: int,
    height: int,
    label: str,
) -> tuple[int, int, int, int] | None:
    if raw_bbox is None:
        return None
    if (
        isinstance(raw_bbox, (str, bytes))
        or not isinstance(raw_bbox, Sequence)
        or len(raw_bbox) != 4
    ):
        raise ValueError(f"{label} must be a 4-element [x0, y0, x1, y1] list")
    bx0 = _require_non_bool_int(raw_bbox[0], f"{label}[0]", minimum=0, maximum=width)
    by0 = _require_non_bool_int(raw_bbox[1], f"{label}[1]", minimum=0, maximum=height)
    bx1 = _require_non_bool_int(raw_bbox[2], f"{label}[2]", minimum=0, maximum=width)
    by1 = _require_non_bool_int(raw_bbox[3], f"{label}[3]", minimum=0, maximum=height)
    if bx1 <= bx0 or by1 <= by0:
        raise ValueError(f"{label} must have positive area, got {[bx0, by0, bx1, by1]}")
    return (bx0, by0, bx1, by1)


def _parse_mask_map(
    raw_masks: Any,
    *,
    base_dir: Path,
    contain_within: Path | None,
    label: str,
    allow_empty: bool,
) -> dict[str, Path]:
    if raw_masks is None:
        if allow_empty:
            return {}
        raise ValueError(f"{label} must be a non-empty object mapping name to mask path")
    masks_obj = _require_dict(raw_masks, label)
    if not masks_obj and not allow_empty:
        raise ValueError(f"{label} must be a non-empty object mapping name to mask path")

    masks: dict[str, Path] = {}
    seen_keys: set[str] = set()
    for raw_key, raw_mask_path in masks_obj.items():
        clean_key = _require_safe_segment(raw_key, f"{label} key")
        folded = clean_key.casefold()
        if folded in seen_keys:
            raise ValueError(f"Duplicate key in {label}: {clean_key!r}")
        seen_keys.add(folded)
        masks[clean_key] = _resolve_existing_file(
            raw_mask_path,
            base_dir,
            f"{label}[{clean_key!r}]",
            contain_within=contain_within,
        )
    return masks


def validate_panel_spec(raw: Mapping[str, Any], *, base_dir: Path | None = None) -> PanelInkSpec:
    """Validate and normalize a panel ink JSON specification."""
    root = _require_dict(raw, "spec")
    resolved_base = (base_dir or Path.cwd()).expanduser().resolve()

    schema_version = _require_non_bool_int(root.get("schema_version"), "schema_version", minimum=1)
    if schema_version != 1:
        raise ValueError(f"Unsupported schema_version: {schema_version}")

    allow_negative_phrases = _require_bool(
        root.get("allow_negative_phrases", False),
        "allow_negative_phrases",
    )

    has_manifest = root.get("passes_manifest") is not None
    has_explicit = any(root.get(k) is not None for k in ("lit", "lineart", "masks"))
    if has_manifest and has_explicit:
        raise ValueError(
            "Provide either 'passes_manifest' or explicit 'lit', 'lineart', and 'masks', not both"
        )
    if not has_manifest and not has_explicit:
        raise ValueError("Provide either 'passes_manifest' or explicit 'lit', 'lineart', and 'masks'")

    passes_manifest_path: Path | None = None
    contain_base: Path | None = None
    if has_manifest:
        passes_manifest_path = _resolve_existing_file(
            root.get("passes_manifest"), resolved_base, "passes_manifest"
        )
        try:
            passes_raw = json.loads(passes_manifest_path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise ValueError(f"{passes_manifest_path}: {exc}") from exc
        passes_obj = _require_dict(passes_raw, str(passes_manifest_path))
        passes_base = passes_manifest_path.parent
        contain_base = passes_base
    else:
        passes_obj = root
        passes_base = resolved_base

    lit_path = _resolve_existing_file(
        passes_obj.get("lit"), passes_base, "lit", contain_within=contain_base
    )
    lineart_path = _resolve_existing_file(
        passes_obj.get("lineart"), passes_base, "lineart", contain_within=contain_base
    )
    masks = _parse_mask_map(
        passes_obj.get("masks"),
        base_dir=passes_base,
        contain_within=contain_base,
        label="masks",
        allow_empty=False,
    )

    raw_width = passes_obj.get("width", root.get("width"))
    raw_height = passes_obj.get("height", root.get("height"))
    if raw_width is not None and raw_height is not None:
        width = _require_non_bool_int(raw_width, "width", minimum=16)
        height = _require_non_bool_int(raw_height, "height", minimum=16)
    elif raw_width is None and raw_height is None:
        width, height = _read_image_dimensions(lit_path)
    else:
        raise ValueError("Specify both 'width' and 'height' or omit both")
    if width < 16 or width % 16 != 0:
        raise ValueError(f"width must be a multiple of 16 (>= 16), got {width}")
    if height < 16 or height % 16 != 0:
        raise ValueError(f"height must be a multiple of 16 (>= 16), got {height}")

    actor_head_bboxes: dict[str, tuple[int, int, int, int]] = {}
    if has_manifest and passes_obj.get("actors") is not None:
        passes_actors = _require_dict(passes_obj.get("actors"), "passes.actors")
        seen_bbox_actors: set[str] = set()
        for raw_actor, raw_meta in passes_actors.items():
            actor_key = _require_safe_segment(raw_actor, "passes.actors key")
            folded_actor = actor_key.casefold()
            if folded_actor in seen_bbox_actors:
                raise ValueError(f"Duplicate actor in passes.actors: {actor_key!r}")
            seen_bbox_actors.add(folded_actor)
            meta = _require_dict(raw_meta, f"passes.actors[{actor_key!r}]")
            bbox = _validate_pixel_bbox(
                meta.get("head_bbox"),
                width=width,
                height=height,
                label=f"passes.actors[{actor_key!r}].head_bbox",
            )
            if bbox is not None:
                actor_head_bboxes[actor_key] = bbox

    if has_manifest and passes_obj.get("prop_masks") is not None and root.get("prop_masks") is not None:
        raise ValueError("Provide 'prop_masks' in either 'passes_manifest' or explicit spec, not both")
    if has_manifest and passes_obj.get("prop_masks") is not None:
        prop_masks_raw = passes_obj.get("prop_masks")
        prop_masks_base = passes_base
        prop_masks_contain = contain_base
    else:
        prop_masks_raw = root.get("prop_masks") if has_manifest else passes_obj.get("prop_masks")
        prop_masks_base = resolved_base
        prop_masks_contain = None if has_manifest else contain_base
    prop_masks = _parse_mask_map(
        prop_masks_raw,
        base_dir=prop_masks_base,
        contain_within=prop_masks_contain,
        label="prop_masks",
        allow_empty=True,
    )

    if has_manifest and passes_obj.get("prop_bboxes") is not None and root.get("prop_bboxes") is not None:
        raise ValueError("Provide 'prop_bboxes' in either 'passes_manifest' or explicit spec, not both")
    if has_manifest and passes_obj.get("prop_bboxes") is not None:
        prop_bboxes_raw = passes_obj.get("prop_bboxes")
    else:
        prop_bboxes_raw = root.get("prop_bboxes") if has_manifest else passes_obj.get("prop_bboxes")

    prop_bboxes: dict[str, tuple[int, int, int, int]] = {}
    if prop_bboxes_raw is not None:
        prop_bboxes_obj = _require_dict(prop_bboxes_raw, "prop_bboxes")
        seen_prop_bboxes: set[str] = set()
        for raw_prop, raw_bbox in prop_bboxes_obj.items():
            prop_key = _require_safe_segment(raw_prop, "prop_bboxes key")
            folded_prop = prop_key.casefold()
            if folded_prop in seen_prop_bboxes:
                raise ValueError(f"Duplicate key in prop_bboxes: {prop_key!r}")
            seen_prop_bboxes.add(folded_prop)
            bbox = _validate_pixel_bbox(
                raw_bbox,
                width=width,
                height=height,
                label=f"prop_bboxes[{prop_key!r}]",
            )
            if bbox is not None:
                prop_bboxes[prop_key] = bbox

    prop_overlays: dict[str, Path] = {}
    if has_manifest and passes_obj.get("prop_overlays") is not None and root.get("prop_overlays") is not None:
        raise ValueError("Provide 'prop_overlays' in either 'passes_manifest' or explicit spec, not both")
    if has_manifest and passes_obj.get("prop_overlays") is not None:
        raw_ov = _require_dict(passes_obj.get("prop_overlays"), "passes.prop_overlays")
        ov_base = passes_base
        ov_contain: Path | None = contain_base
    else:
        raw_ov_obj = root.get("prop_overlays") if has_manifest else passes_obj.get("prop_overlays")
        raw_ov = _require_dict(raw_ov_obj, "prop_overlays") if raw_ov_obj is not None else {}
        ov_base = resolved_base
        ov_contain = None if has_manifest else contain_base
    seen_ov: set[str] = set()
    for raw_key, raw_entry in raw_ov.items():
        ov_key = _require_safe_segment(raw_key, "prop_overlays key")
        folded_ov = ov_key.casefold()
        if folded_ov in seen_ov:
            raise ValueError(f"Duplicate key in prop_overlays: {ov_key!r}")
        seen_ov.add(folded_ov)
        if isinstance(raw_entry, Mapping):
            raw_ov_path = raw_entry.get("path")
        else:
            raw_ov_path = raw_entry
        prop_overlays[ov_key] = _resolve_existing_file(
            raw_ov_path,
            ov_base,
            f"prop_overlays[{ov_key!r}]",
            contain_within=ov_contain,
        )

    style_lora = _parse_lora_spec(root.get("style_lora"), resolved_base, "style_lora")
    cel_guide = parse_cel_guide_config(root.get("cel_guide"))

    pass1_raw = _require_dict(root.get("pass1"), "pass1")
    pass1 = Pass1Spec(
        prompt=validate_positive_prompt(
            pass1_raw.get("prompt"),
            allow_negative_phrases=allow_negative_phrases,
            label="pass1.prompt",
        ),
        seed=_require_non_bool_int(pass1_raw.get("seed", 42), "pass1.seed", minimum=0),
        image_strength=_require_finite_float(
            pass1_raw.get("image_strength", 0.16),
            "pass1.image_strength",
            minimum=0.0,
            maximum=1.0,
            strictly_greater=True,
            strictly_less=True,
        ),
        steps=_require_non_bool_int(pass1_raw.get("steps", 9), "pass1.steps", minimum=1),
    )

    actors = _parse_actors(
        root.get("actors"),
        masks=masks,
        resolved_base=resolved_base,
        allow_negative_phrases=allow_negative_phrases,
    )
    props = _parse_props(
        root.get("props"),
        prop_masks=prop_masks,
        prop_overlays=prop_overlays,
        resolved_base=resolved_base,
        allow_negative_phrases=allow_negative_phrases,
    )

    return PanelInkSpec(
        schema_version=schema_version,
        lit=lit_path,
        lineart=lineart_path,
        masks=masks,
        width=width,
        height=height,
        style_lora=style_lora,
        cel_guide=cel_guide,
        pass1=pass1,
        actors=actors,
        allow_negative_phrases=allow_negative_phrases,
        passes_manifest=passes_manifest_path,
        actor_head_bboxes=actor_head_bboxes,
        prop_masks=prop_masks,
        prop_bboxes=prop_bboxes,
        prop_overlays=prop_overlays,
        props=props,
    )


def _parse_crop_pass_common(
    item: Mapping[str, Any],
    label: str,
    *,
    resolved_base: Path,
    allow_negative_phrases: bool,
    default_style_scale: float,
    default_image_strength: float,
    default_pad_px: int,
    default_guide_blend: float,
    default_dilate_px: int,
    default_feather_px: float,
) -> dict[str, Any]:
    size = _require_non_bool_int(item.get("size", 512), f"{label}.size", minimum=16)
    if size % 16 != 0:
        raise ValueError(f"{label}.size must be a multiple of 16, got {size}")
    return {
        "prompt": validate_positive_prompt(
            item.get("prompt"),
            allow_negative_phrases=allow_negative_phrases,
            label=f"{label}.prompt",
        ),
        "character_lora": _parse_lora_spec(
            item.get("character_lora"),
            resolved_base,
            f"{label}.character_lora",
        ),
        "style_scale": _require_finite_float(
            item.get("style_scale", default_style_scale),
            f"{label}.style_scale",
            minimum=0.0,
        ),
        "seed": _require_non_bool_int(item.get("seed", 42), f"{label}.seed", minimum=0),
        "image_strength": _require_finite_float(
            item.get("image_strength", default_image_strength),
            f"{label}.image_strength",
            minimum=0.0,
            maximum=1.0,
            strictly_greater=True,
            strictly_less=True,
        ),
        "steps": _require_non_bool_int(item.get("steps", 9), f"{label}.steps", minimum=1),
        "size": size,
        "pad_px": _require_non_bool_int(item.get("pad_px", default_pad_px), f"{label}.pad_px", minimum=0),
        "guide_blend": _require_finite_float(
            item.get("guide_blend", default_guide_blend),
            f"{label}.guide_blend",
            minimum=0.0,
            maximum=1.0,
        ),
        "dilate_px": _require_odd_int(
            item.get("dilate_px", default_dilate_px), f"{label}.dilate_px", minimum=1
        ),
        "feather_px": _require_finite_float(
            item.get("feather_px", default_feather_px),
            f"{label}.feather_px",
            minimum=0.0,
        ),
        "box_margin_px": (
            _require_non_bool_int(
                item["box_margin_px"], f"{label}.box_margin_px", minimum=0
            )
            if item.get("box_margin_px") is not None
            else None
        ),
    }


def _parse_actors(
    actors_raw: Any,
    *,
    masks: Mapping[str, Path],
    resolved_base: Path,
    allow_negative_phrases: bool,
) -> tuple[ActorPass2Spec, ...]:
    if actors_raw is None:
        return ()
    if not isinstance(actors_raw, list):
        raise ValueError("actors must be a list")

    actors: list[ActorPass2Spec] = []
    seen_actors: set[str] = set()
    for idx, entry in enumerate(actors_raw):
        label = f"actors[{idx}]"
        item = _require_dict(entry, label)
        name = _require_safe_segment(item.get("name"), f"{label}.name")
        if name not in masks:
            raise ValueError(
                f"{label}.name {name!r} not found in passes.masks ({sorted(masks.keys())})"
            )
        folded = name.casefold()
        if folded in seen_actors:
            raise ValueError(f"Duplicate actor in actors list: {name!r}")
        seen_actors.add(folded)

        common = _parse_crop_pass_common(
            item,
            label,
            resolved_base=resolved_base,
            allow_negative_phrases=allow_negative_phrases,
            default_style_scale=1.0,
            default_image_strength=0.42,
            default_pad_px=36,
            default_guide_blend=0.0,
            default_dilate_px=17,
            default_feather_px=8.0,
        )
        actors.append(
            ActorPass2Spec(
                name=name,
                style_lora_path=(
                    _resolve_lora_path(item["style_lora_path"], resolved_base, f"{label}.style_lora_path")
                    if item.get("style_lora_path") is not None else None
                ),
                head_fraction=_require_finite_float(
                    item.get("head_fraction", 0.44),
                    f"{label}.head_fraction",
                    minimum=0.0,
                    maximum=1.0,
                    strictly_greater=True,
                ),
                pad_top_px=(
                    _require_non_bool_int(item["pad_top_px"], f"{label}.pad_top_px", minimum=0)
                    if item.get("pad_top_px") is not None
                    else None
                ),
                allow_overlap=_require_bool(
                    item.get("allow_overlap", False), f"{label}.allow_overlap"
                ),
                use_3d_head_bbox=_require_bool(
                    item.get("use_3d_head_bbox", True), f"{label}.use_3d_head_bbox"
                ),
                **common,
            )
        )
    return tuple(actors)


def _parse_props(
    props_raw: Any,
    *,
    prop_masks: Mapping[str, Path],
    prop_overlays: Mapping[str, Path] = (),  # type: ignore[assignment]
    resolved_base: Path,
    allow_negative_phrases: bool,
) -> tuple[PropPass3Spec, ...]:
    if props_raw is None:
        return ()
    if not isinstance(props_raw, list):
        raise ValueError("props must be a list")

    overlay_map = dict(prop_overlays) if prop_overlays else {}
    props: list[PropPass3Spec] = []
    seen_props: set[str] = set()
    for idx, entry in enumerate(props_raw):
        label = f"props[{idx}]"
        item = _require_dict(entry, label)
        name = _require_safe_segment(item.get("name"), f"{label}.name")
        mode = validate_prop_mode(item.get("mode", "generative"), f"{label}.mode")
        folded = name.casefold()
        if folded in seen_props:
            raise ValueError(f"Duplicate prop in props list: {name!r}")
        seen_props.add(folded)

        if mode == "deterministic_overlay":
            if name not in overlay_map:
                raise ValueError(
                    f"{label}.name {name!r} uses mode='deterministic_overlay' but is missing from prop_overlays ({sorted(overlay_map.keys())})"
                )
            raw_prompt = item.get("prompt", "")
            if raw_prompt is None:
                prompt_text = ""
            elif isinstance(raw_prompt, str):
                prompt_text = raw_prompt.strip()
            else:
                raise ValueError(f"{label}.prompt must be a string")
            seed = _require_non_bool_int(item.get("seed", 42), f"{label}.seed", minimum=0)
            tint_strength = _require_finite_float(
                item.get("tint_strength", 0.45), f"{label}.tint_strength", minimum=0.0, maximum=1.0
            )
            edge_blend_px = _require_finite_float(
                item.get("edge_blend_px", 1.0), f"{label}.edge_blend_px", minimum=0.0, maximum=4.0
            )
            pad_px = _require_non_bool_int(item.get("pad_px", 28), f"{label}.pad_px", minimum=0)
            props.append(
                PropPass3Spec(
                    name=name,
                    prompt=prompt_text,
                    mode=mode,
                    seed=seed,
                    pad_px=pad_px,
                    tint_strength=tint_strength,
                    edge_blend_px=edge_blend_px,
                )
            )
            continue

        if name not in prop_masks:
            raise ValueError(
                f"{label}.name {name!r} not found in prop_masks ({sorted(prop_masks.keys())})"
            )

        init_source = validate_prop_init_source(
            item.get("init_source", "composite"),
            f"{label}.init_source",
        )
        default_guide_blend = 0.0 if init_source == "cel_inside_mask" else 0.25
        common = _parse_crop_pass_common(
            item,
            label,
            resolved_base=resolved_base,
            allow_negative_phrases=allow_negative_phrases,
            default_style_scale=0.50,
            default_image_strength=0.38,
            default_pad_px=28,
            default_guide_blend=default_guide_blend,
            default_dilate_px=9,
            default_feather_px=5.0,
        )
        props.append(PropPass3Spec(name=name, mode=mode, init_source=init_source, **common))
    return tuple(props)


def load_spec_file(spec_path: Path) -> PanelInkSpec:
    resolved = spec_path.expanduser().resolve()
    try:
        raw = json.loads(resolved.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ValueError(f"{resolved}: {exc}") from exc
    return validate_panel_spec(raw, base_dir=resolved.parent)


def verify_mflux_manifest_no_bake(manifest_file: Path | None = None) -> Any:
    """Load runtime/mflux.json and enforce bake_lora=False."""
    runtime_mflux = _import_runtime_mflux()
    manifest = runtime_mflux.load_manifest(manifest_file)
    if manifest.default_model.bake_lora is not False:
        raise ValueError(
            "runtime/mflux.json default_model.bake_lora must be false (--no-bake-lora)"
        )
    return manifest


def build_cel_inked_guide(
    lit_path: Path | str,
    lineart_path: Path | str,
    mask_paths: Mapping[str, Path | str] | Sequence[Path | str],
    out_path: Path | str,
    cfg: CelGuideConfig | Mapping[str, Any] | None = None,
    size: tuple[int, int] | None = None,
) -> Path:
    """Flatten lit colors into cel blocks, darken background, multiply bold ink lines, and save atomically."""
    Image, ImageChops, ImageEnhance, ImageFilter, ImageOps = _lazy_import_pil()
    np = _lazy_import_numpy()

    if isinstance(cfg, CelGuideConfig):
        guide_cfg = cfg
    else:
        guide_cfg = parse_cel_guide_config(cfg)

    lit_file = Path(lit_path)
    line_file = Path(lineart_path)
    dest = Path(out_path)

    if isinstance(mask_paths, Mapping):
        mask_iter: Iterable[Path | str] = mask_paths.values()
    else:
        mask_iter = mask_paths

    with Image.open(lit_file) as lit_raw:
        lit = lit_raw.convert("RGB")
    if size is not None:
        full_w = _require_non_bool_int(size[0], "size[0]", minimum=1)
        full_h = _require_non_bool_int(size[1], "size[1]", minimum=1)
        if lit.size != (full_w, full_h):
            lit = lit.resize((full_w, full_h), Image.Resampling.LANCZOS)
    else:
        full_w, full_h = lit.size

    with Image.open(line_file) as line_raw:
        line = line_raw.convert("L")
        if line.size != (full_w, full_h):
            line = line.resize((full_w, full_h), Image.Resampling.LANCZOS)

    cel = lit.filter(ImageFilter.MedianFilter(size=guide_cfg.median_size)) if guide_cfg.median_size > 1 else lit
    cel = ImageEnhance.Color(cel).enhance(guide_cfg.saturation)
    cel = ImageEnhance.Contrast(cel).enhance(guide_cfg.contrast)
    cel = ImageOps.posterize(cel, bits=guide_cfg.posterize_bits)
    cel_arr = np.asarray(cel, dtype=np.float32)

    fg_arr = np.zeros((full_h, full_w), dtype=np.float32)
    for mask_item in mask_iter:
        with Image.open(Path(mask_item)) as m_raw:
            m_l = m_raw.convert("L")
            if m_l.size != (full_w, full_h):
                m_l = m_l.resize((full_w, full_h), Image.Resampling.BILINEAR)
            m_arr = np.asarray(m_l, dtype=np.float32) / 255.0
            fg_arr = np.maximum(fg_arr, m_arr)
    fg = np.clip(fg_arr, 0.0, 1.0)[..., None]

    bg_tint = np.array(guide_cfg.bg_tint, dtype=np.float32)
    bg_dark = cel_arr * bg_tint
    if guide_cfg.warm_light is not None:
        cx = guide_cfg.warm_light.center[0] * float(full_w)
        cy = guide_cfg.warm_light.center[1] * float(full_h)
        rx = guide_cfg.warm_light.radius[0] * float(full_w)
        ry = guide_cfg.warm_light.radius[1] * float(full_h)
        yy, xx = np.mgrid[0:full_h, 0:full_w]
        dist = np.sqrt(((xx - cx) / rx) ** 2 + ((yy - cy) / ry) ** 2)
        warm_glow = np.clip(1.0 - dist, 0.0, 1.0)[..., None]
        bg_dark = bg_dark + warm_glow * np.array(guide_cfg.warm_light.rgb, dtype=np.float32)

    mixed = fg * cel_arr + (1.0 - fg) * bg_dark
    mixed_img = Image.fromarray(np.clip(mixed, 0, 255).astype(np.uint8), mode="RGB")

    bold_line = (
        line.filter(ImageFilter.MinFilter(size=guide_cfg.line_thickness_filter))
        if guide_cfg.line_thickness_filter > 1
        else line
    ).convert("RGB")
    inked = ImageChops.multiply(mixed_img, bold_line)
    return _atomic_save_png(inked, dest)


def square_head_box_from_bbox(
    head_bbox: Sequence[int | float],
    full_w: int,
    full_h: int,
    pad_px: int = 36,
    *,
    pad_top_px: int | None = None,
) -> tuple[int, int, int, int]:
    """Convert a [x0, y0, x1, y1] head bounding box into a clamped square crop box.

    When `pad_top_px` is provided and exceeds `pad_px`, extra vertical headroom is added above
    `y0` so tall crowns, horns, or hats expanded during Pass 1 are not clipped off the top edge.
    """
    _require_non_bool_int(full_w, "full_w", minimum=1)
    _require_non_bool_int(full_h, "full_h", minimum=1)
    _require_non_bool_int(pad_px, "pad_px", minimum=0)
    if pad_top_px is not None:
        _require_non_bool_int(pad_top_px, "pad_top_px", minimum=0)
    if (
        isinstance(head_bbox, (str, bytes))
        or not isinstance(head_bbox, Sequence)
        or len(head_bbox) != 4
    ):
        raise ValueError("head_bbox must be a 4-element [x0, y0, x1, y1] sequence")
    bx0, by0, bx1, by1 = (
        _require_finite_float(head_bbox[i], f"head_bbox[{i}]", minimum=-1e9)
        for i in range(4)
    )
    if bx1 <= bx0 or by1 <= by0:
        raise ValueError(f"head_bbox must have x1 > x0 and y1 > y0, got {list(head_bbox)}")

    hx0 = max(0, min(full_w, int(math.floor(bx0))))
    hy0 = max(0, min(full_h, int(math.floor(by0))))
    hx1 = max(0, min(full_w, int(math.ceil(bx1))))
    hy1 = max(0, min(full_h, int(math.ceil(by1))))
    if hx1 <= hx0 or hy1 <= hy0:
        raise ValueError(
            f"head_bbox has no positive area inside {(full_w, full_h)}: {list(head_bbox)}"
        )

    eff_top = pad_px if pad_top_px is None else max(pad_px, pad_top_px)
    py0 = hy0 - eff_top
    py1 = hy1 + pad_px
    side = max(py1 - py0, (hx1 - hx0) + pad_px * 2)
    side = max(1, min(side, full_w, full_h))
    cx = (hx0 + hx1) // 2
    cy = (py0 + py1) // 2
    left = max(0, min(full_w - side, cx - side // 2))
    top = max(0, min(full_h - side, cy - side // 2))
    return (left, top, left + side, top + side)


def compute_head_box(
    mask_img_or_path: Any,
    full_w: int,
    full_h: int,
    head_fraction: float = 0.44,
    pad_px: int = 36,
    threshold: int = 128,
    *,
    pad_top_px: int | None = None,
) -> tuple[int, int, int, int]:
    """Compute a square head crop box using strictly thresholded mask pixels (v > threshold)."""
    Image, *_ = _lazy_import_pil()
    _require_non_bool_int(full_w, "full_w", minimum=1)
    _require_non_bool_int(full_h, "full_h", minimum=1)
    _require_finite_float(head_fraction, "head_fraction", minimum=0.0, maximum=1.0, strictly_greater=True)
    _require_non_bool_int(pad_px, "pad_px", minimum=0)
    if pad_top_px is not None:
        _require_non_bool_int(pad_top_px, "pad_top_px", minimum=0)
    _require_non_bool_int(threshold, "threshold", minimum=0, maximum=254)

    if isinstance(mask_img_or_path, (str, Path)):
        with Image.open(Path(mask_img_or_path)) as opened:
            raw = opened.convert("L")
    else:
        raw = mask_img_or_path.convert("L")

    if raw.size != (full_w, full_h):
        raw = raw.resize((full_w, full_h), Image.Resampling.BILINEAR)

    binary = raw.point(lambda v: 255 if v > threshold else 0)
    bbox = binary.getbbox()
    if not bbox:
        raise ValueError(f"Empty thresholded mask (threshold > {threshold})")

    _, y0, _, y1 = bbox
    h_span = y1 - y0
    head_y1 = min(full_h, max(y0 + 1, y0 + int(h_span * head_fraction)))
    head_band = binary.crop((0, y0, full_w, head_y1))
    hbbox = head_band.getbbox()
    if not hbbox:
        raise ValueError(f"Empty thresholded head band for mask (y0={y0}, head_y1={head_y1})")

    hx0, _, hx1, _ = hbbox
    return square_head_box_from_bbox(
        (hx0, y0, hx1, head_y1), full_w, full_h, pad_px=pad_px, pad_top_px=pad_top_px
    )


def compute_prop_box(
    prop_mask_path: Any,
    full_w: int,
    full_h: int,
    *,
    prop_bbox: Sequence[int | float] | None = None,
    pad_px: int = 28,
) -> tuple[int, int, int, int]:
    """Compute a square prop micro-crop box from a 3D prop_bbox or 2D mask fallback."""
    if prop_bbox is not None:
        return square_head_box_from_bbox(prop_bbox, full_w, full_h, pad_px=pad_px)
    return compute_head_box(
        prop_mask_path,
        full_w,
        full_h,
        head_fraction=1.0,
        pad_px=pad_px,
    )


def _boxes_overlap(box_a: tuple[int, int, int, int], box_b: tuple[int, int, int, int]) -> bool:
    ax0, ay0, ax1, ay1 = box_a
    bx0, by0, bx1, by1 = box_b
    return ax0 < bx1 and bx0 < ax1 and ay0 < by1 and by0 < ay1


def assert_non_overlapping_boxes(
    boxes: Mapping[str, tuple[int, int, int, int]],
    *,
    allow_overlap: Mapping[str, bool] | None = None,
) -> None:
    """Raise ValueError naming any overlapping actor head boxes unless explicitly allowed."""
    names = list(boxes.keys())
    allowed = allow_overlap or {}
    for idx, name_a in enumerate(names):
        box_a = boxes[name_a]
        for name_b in names[idx + 1 :]:
            box_b = boxes[name_b]
            if _boxes_overlap(box_a, box_b):
                if allowed.get(name_a, False) or allowed.get(name_b, False):
                    continue
                raise ValueError(
                    f"Head boxes overlap between {name_a!r} {box_a} and {name_b!r} {box_b}"
                )


def composite_head_opaque_interior(
    base_img: Any,
    refined_crop: Any,
    box: tuple[int, int, int, int],
    mask_path: Path | str | Any,
    dilate_px: int = 17,
    feather_px: float = 8.0,
    box_margin_px: int = 20,
    threshold: int = 128,
) -> Any:
    """Composite refined_crop into base_img keeping the dilated actor silhouette 100% opaque."""
    Image, _, _, ImageFilter, _ = _lazy_import_pil()
    np = _lazy_import_numpy()

    _require_odd_int(dilate_px, "dilate_px", minimum=1)
    _require_finite_float(feather_px, "feather_px", minimum=0.0)
    _require_non_bool_int(box_margin_px, "box_margin_px", minimum=0)
    _require_non_bool_int(threshold, "threshold", minimum=0, maximum=254)

    base_rgb = base_img.convert("RGB")
    full_w, full_h = base_rgb.size
    x0, y0, x1, y1 = box
    if not (0 <= x0 < x1 <= full_w and 0 <= y0 < y1 <= full_h):
        raise ValueError(f"Crop box {box} out of bounds for image size {(full_w, full_h)}")
    cw, ch = x1 - x0, y1 - y0

    resized_crop = refined_crop.convert("RGB").resize((cw, ch), Image.Resampling.LANCZOS)

    if isinstance(mask_path, (str, Path)):
        with Image.open(Path(mask_path)) as opened:
            raw_mask = opened.convert("L")
    else:
        raw_mask = mask_path.convert("L")

    if raw_mask.size != (full_w, full_h):
        raw_mask = raw_mask.resize((full_w, full_h), Image.Resampling.BILINEAR)

    binary_full = raw_mask.point(lambda v: 255 if v > threshold else 0)
    binary_crop = binary_full.crop((x0, y0, x1, y1))

    dilated_core = (
        binary_crop.filter(ImageFilter.MaxFilter(size=dilate_px))
        if dilate_px > 1
        else binary_crop
    )
    core_arr = np.asarray(dilated_core, dtype=np.float32)

    if feather_px > 0.0:
        halo_pad = 2 * max(1, int(math.ceil(2.5 * feather_px)))
        halo_size = dilate_px + halo_pad
        halo_src = binary_crop.filter(ImageFilter.MaxFilter(size=halo_size))
        blurred_halo = halo_src.filter(ImageFilter.GaussianBlur(radius=feather_px))
        alpha_arr = np.maximum(core_arr, np.asarray(blurred_halo, dtype=np.float32))
    else:
        alpha_arr = core_arr

    if box_margin_px > 0:
        fade_left = x0 > 0
        fade_right = x1 < full_w
        fade_top = y0 > 0
        fade_bottom = y1 < full_h
        if fade_left or fade_right or fade_top or fade_bottom:
            dist = np.full((ch, cw), float(box_margin_px), dtype=np.float32)
            if fade_left:
                dist = np.minimum(dist, np.arange(cw, dtype=np.float32)[None, :])
            if fade_right:
                dist = np.minimum(dist, np.arange(cw - 1, -1, -1, dtype=np.float32)[None, :])
            if fade_top:
                dist = np.minimum(dist, np.arange(ch, dtype=np.float32)[:, None])
            if fade_bottom:
                dist = np.minimum(dist, np.arange(ch - 1, -1, -1, dtype=np.float32)[:, None])
            t = np.clip(dist / float(box_margin_px), 0.0, 1.0)
            edge_fade = t * t * (3.0 - 2.0 * t)
            alpha_arr = alpha_arr * edge_fade

    alpha_u8 = np.clip(np.rint(alpha_arr), 0, 255).astype(np.uint8)
    alpha_mask = Image.fromarray(alpha_u8, mode="L")

    result = base_rgb.copy()
    result.paste(resized_crop, (x0, y0), alpha_mask)
    return result


def build_prop_pass3_input(
    comp_img: Any,
    cel_img: Any,
    box: tuple[int, int, int, int],
    prop_mask_path: Path | str | Any,
    size: int,
    *,
    init_source: PropInitSource = "composite",
    guide_blend: float = 0.0,
    dilate_px: int = 9,
    feather_px: float = 5.0,
    threshold: int = 128,
) -> Any:
    """Build the square Pass 3 img2img input crop using either composite or cel_inside_mask."""
    Image, _, _, ImageFilter, _ = _lazy_import_pil()

    clean_source = validate_prop_init_source(init_source, "init_source")
    clean_size = _require_non_bool_int(size, "size", minimum=1)
    clean_blend = _require_finite_float(guide_blend, "guide_blend", minimum=0.0, maximum=1.0)
    _require_odd_int(dilate_px, "dilate_px", minimum=1)
    clean_feather = _require_finite_float(feather_px, "feather_px", minimum=0.0)
    _require_non_bool_int(threshold, "threshold", minimum=0, maximum=254)

    comp_rgb = comp_img.convert("RGB")
    cel_rgb = cel_img.convert("RGB")
    full_w, full_h = comp_rgb.size
    if cel_rgb.size != (full_w, full_h):
        raise ValueError(
            f"cel_img size {cel_rgb.size} does not match comp_img size {(full_w, full_h)}"
        )

    x0, y0, x1, y1 = box
    if not (0 <= x0 < x1 <= full_w and 0 <= y0 < y1 <= full_h):
        raise ValueError(f"Crop box {box} out of bounds for image size {(full_w, full_h)}")

    comp_crop = comp_rgb.crop((x0, y0, x1, y1))
    cel_crop = cel_rgb.crop((x0, y0, x1, y1))

    if clean_source == "composite":
        crop_in = comp_crop.resize((clean_size, clean_size), Image.Resampling.LANCZOS)
        if clean_blend > 0.0:
            cel_resized = cel_crop.resize((clean_size, clean_size), Image.Resampling.LANCZOS)
            crop_in = Image.blend(crop_in, cel_resized, clean_blend)
        return crop_in

    if isinstance(prop_mask_path, (str, Path)):
        with Image.open(Path(prop_mask_path)) as opened:
            raw_mask = opened.convert("L")
    else:
        raw_mask = prop_mask_path.convert("L")

    if raw_mask.size != (full_w, full_h):
        raw_mask = raw_mask.resize((full_w, full_h), Image.Resampling.BILINEAR)

    binary_crop = raw_mask.crop((x0, y0, x1, y1)).point(lambda v: 255 if v > threshold else 0)
    alpha_mask = (
        binary_crop.filter(ImageFilter.MaxFilter(size=dilate_px))
        if dilate_px > 1
        else binary_crop
    )
    blur_radius = max(0.0, clean_feather * 0.5)
    if blur_radius > 0.0:
        alpha_mask = alpha_mask.filter(ImageFilter.GaussianBlur(radius=blur_radius))

    composited = Image.composite(cel_crop, comp_crop, alpha_mask)
    crop_in = composited.resize((clean_size, clean_size), Image.Resampling.LANCZOS)
    if clean_blend > 0.0:
        cel_resized = cel_crop.resize((clean_size, clean_size), Image.Resampling.LANCZOS)
        crop_in = Image.blend(crop_in, cel_resized, clean_blend)
    return crop_in


def composite_deterministic_overlay(
    base_img: Any,
    overlay_path_or_img: Path | str | Any,
    *,
    tint_strength: float = 0.45,
    edge_blend_px: float = 1.0,
    grain_seed: int = 17,
) -> tuple[Any, dict[str, Any]]:
    """Integrate a transparent comic-ink RGBA prop overlay into the already-inked panel.

    Samples the surrounding crop ring around the overlay's opaque alpha to match the local
    dark-ink floor and warm/cool ambient tint, adds deterministic micro-grain, and blends
    with soft 1px alpha edge integration so the prop reads as hand-inked inside the panel.
    """
    Image, _, _, ImageFilter, _ = _lazy_import_pil()
    np = _lazy_import_numpy()

    clean_tint = _require_finite_float(tint_strength, "tint_strength", minimum=0.0, maximum=1.0)
    clean_edge = _require_finite_float(edge_blend_px, "edge_blend_px", minimum=0.0, maximum=4.0)

    base_rgb = base_img.convert("RGB")
    full_w, full_h = base_rgb.size
    if isinstance(overlay_path_or_img, (str, Path)):
        with Image.open(Path(overlay_path_or_img)) as opened:
            ov_rgba = opened.convert("RGBA")
    else:
        ov_rgba = overlay_path_or_img.convert("RGBA")
    if ov_rgba.size != (full_w, full_h):
        ov_rgba = ov_rgba.resize((full_w, full_h), Image.Resampling.LANCZOS)

    base_arr = np.asarray(base_rgb, dtype=np.float32) / 255.0
    ov_arr = np.asarray(ov_rgba, dtype=np.float32) / 255.0
    ov_rgb = ov_arr[:, :, :3].copy()
    ov_a = ov_arr[:, :, 3].copy()

    opaque = ov_a > 0.25
    if not opaque.any():
        return base_rgb.copy(), {"applied": False, "opaque_px": 0}

    # Build surrounding context ring (outside overlay by 4..18px) for local ink floor & ambient tint.
    ov_mask_img = Image.fromarray((opaque.astype(np.uint8) * 255), mode="L")
    outer_ring = np.asarray(ov_mask_img.filter(ImageFilter.MaxFilter(size=35)), dtype=np.uint8) > 128
    inner_excl = np.asarray(ov_mask_img.filter(ImageFilter.MaxFilter(size=9)), dtype=np.uint8) > 128
    ring = outer_ring & (~inner_excl)
    if int(ring.sum()) < 24:
        ring = outer_ring & (~opaque)
    if int(ring.sum()) < 8:
        ring = ~opaque

    ctx_px = base_arr[ring]
    if ctx_px.shape[0] == 0:
        ctx_px = base_arr.reshape(-1, 3)
    ctx_luma = 0.2126 * ctx_px[:, 0] + 0.7152 * ctx_px[:, 1] + 0.0722 * ctx_px[:, 2]

    # Sample local dark-ink floor (5th percentile dark ink RGB so pure black lifts to match the panel).
    dark_sel = ctx_px[ctx_luma <= float(np.percentile(ctx_luma, 18))]
    if dark_sel.shape[0] >= 4:
        ink_floor = np.clip(np.percentile(dark_sel, 25, axis=0), 0.0, 0.20)
    else:
        ink_floor = np.array([0.04, 0.04, 0.05], dtype=np.float32)

    # Sample local warm/cool ambient tint from surrounding midtones (clamped gently to protect canonical hues).
    mid_sel = ctx_px[(ctx_luma >= 0.15) & (ctx_luma <= 0.85)]
    if mid_sel.shape[0] >= 8:
        mid_mean = np.mean(mid_sel, axis=0)
    else:
        mid_mean = np.mean(ctx_px, axis=0)
    mid_l = max(float(0.2126 * mid_mean[0] + 0.7152 * mid_mean[1] + 0.0722 * mid_mean[2]), 1e-3)
    raw_tint = np.clip(mid_mean / mid_l, 0.84, 1.18)
    ambient_tint = (1.0 - clean_tint) + clean_tint * raw_tint

    # Lift shadows/ink toward local ink floor and blend ambient tint into non-highlight tones.
    ov_l = 0.2126 * ov_rgb[:, :, 0] + 0.7152 * ov_rgb[:, :, 1] + 0.0722 * ov_rgb[:, :, 2]
    ink_w = np.clip(1.0 - ov_l / 0.20, 0.0, 1.0)[:, :, None]
    integrated = ov_rgb * (1.0 - ink_w) + (ov_rgb + ink_floor[None, None, :] * (1.0 - ov_rgb)) * ink_w
    tinted = np.clip(integrated * ambient_tint[None, None, :], 0.0, 1.0)
    # Preserve bright specular glints pure without muddying them.
    spec_w = np.clip((ov_l - 0.82) / 0.14, 0.0, 1.0)[:, :, None]
    integrated = tinted * (1.0 - spec_w) + ov_rgb * spec_w

    # Deterministic subtle paper/ink grain so flat cel patches match hand-inked texture.
    rng = np.random.default_rng(grain_seed)
    grain = rng.normal(0.0, 0.012, size=(full_h, full_w, 1)).astype(np.float32)
    integrated = np.clip(integrated + grain * (1.0 - 0.6 * ink_w), 0.0, 1.0)

    # Crisp soft edge integration without shrinking opaque interior.
    if clean_edge > 0.0:
        a_img = Image.fromarray(np.clip(np.rint(ov_a * 255.0), 0, 255).astype(np.uint8), mode="L")
        soft_a = np.asarray(a_img.filter(ImageFilter.GaussianBlur(radius=clean_edge * 0.5)), dtype=np.float32) / 255.0
        # Keep the interior solidly opaque and soften only the outer ~1px boundary.
        blend_a = np.where(ov_a > 0.92, ov_a, np.maximum(ov_a * 0.55, soft_a))
    else:
        blend_a = ov_a

    blend_a3 = np.clip(blend_a, 0.0, 1.0)[:, :, None]
    out_arr = integrated * blend_a3 + base_arr * (1.0 - blend_a3)
    out_img = Image.fromarray(np.clip(np.rint(out_arr * 255.0), 0, 255).astype(np.uint8), mode="RGB")
    meta = {
        "applied": True,
        "opaque_px": int(opaque.sum()),
        "ink_floor_rgb": [round(float(c), 4) for c in ink_floor],
        "ambient_tint_rgb": [round(float(c), 4) for c in ambient_tint],
    }
    return out_img, meta


def _actor_loras(spec: PanelInkSpec, actor: ActorPass2Spec | PropPass3Spec) -> tuple[list[str], list[float]]:
    paths: list[str] = []
    scales: list[float] = []
    style_path = spec.style_lora.path if spec.style_lora is not None else None
    if isinstance(actor, ActorPass2Spec) and actor.style_lora_path is not None:
        style_path = actor.style_lora_path
    if style_path is not None and actor.style_scale > 0.0:
        paths.append(str(style_path))
        scales.append(float(actor.style_scale))
    if actor.character_lora is not None:
        paths.append(str(actor.character_lora.path))
        scales.append(float(actor.character_lora.scale))
    return paths, scales


def _spec_to_job_payload(
    spec: PanelInkSpec,
    *,
    manifest: Any,
    out_dir: Path,
    prepare_only: bool,
) -> dict[str, Any]:
    if manifest.default_model.bake_lora is not False:
        raise ValueError("Refusing to create MLX job with bake_lora != False")

    def _warm_dict(w: WarmLightConfig | None) -> dict[str, Any] | None:
        if w is None:
            return None
        return {"center": list(w.center), "radius": list(w.radius), "rgb": list(w.rgb)}

    payload: dict[str, Any] = {
        "schema_version": 1,
        "prepare_only": bool(prepare_only),
        "out_dir": str(out_dir),
        "width": spec.width,
        "height": spec.height,
        "lit": str(spec.lit),
        "lineart": str(spec.lineart),
        "masks": {k: str(v) for k, v in spec.masks.items()},
        "model": {
            "id": manifest.default_model.id,
            "model": manifest.default_model.model,
            "repo": manifest.default_model.repo,
            "quantize": manifest.default_model.quantize,
            "guidance": manifest.default_model.guidance,
            "default_steps": manifest.default_model.default_steps,
            "bake_lora": False,
        },
        "bake_lora": False,
        "style_lora": (
            {"path": str(spec.style_lora.path), "scale": spec.style_lora.scale}
            if spec.style_lora is not None
            else None
        ),
        "cel_guide": {
            "median_size": spec.cel_guide.median_size,
            "saturation": spec.cel_guide.saturation,
            "contrast": spec.cel_guide.contrast,
            "posterize_bits": spec.cel_guide.posterize_bits,
            "line_thickness_filter": spec.cel_guide.line_thickness_filter,
            "bg_tint": list(spec.cel_guide.bg_tint),
            "warm_light": _warm_dict(spec.cel_guide.warm_light),
        },
        "pass1": asdict(spec.pass1),
        "actors": [
            {
                "name": actor.name,
                "prompt": actor.prompt,
                "character_lora": (
                    {"path": str(actor.character_lora.path), "scale": actor.character_lora.scale}
                    if actor.character_lora is not None
                    else None
                ),
                "style_scale": actor.style_scale,
                "seed": actor.seed,
                "image_strength": actor.image_strength,
                "steps": actor.steps,
                "size": actor.size,
                "head_fraction": actor.head_fraction,
                "pad_px": actor.pad_px,
                "pad_top_px": actor.pad_top_px,
                "guide_blend": actor.guide_blend,
                "dilate_px": actor.dilate_px,
                "feather_px": actor.feather_px,
                "box_margin_px": resolve_box_margin_px(
                    actor.pad_px, actor.dilate_px, actor.box_margin_px
                ),
                "allow_overlap": actor.allow_overlap,
                "use_3d_head_bbox": actor.use_3d_head_bbox,
                "head_bbox": (
                    list(spec.actor_head_bboxes[actor.name])
                    if actor.name in spec.actor_head_bboxes
                    else None
                ),
                "lora_paths": _actor_loras(spec, actor)[0],
                "lora_scales": _actor_loras(spec, actor)[1],
            }
            for actor in spec.actors
        ],
    }
    if spec.props:
        payload["prop_masks"] = {k: str(v) for k, v in spec.prop_masks.items()}
        if spec.prop_overlays:
            payload["prop_overlays"] = {k: str(v) for k, v in spec.prop_overlays.items()}
        payload["props"] = [
            {
                "name": prop.name,
                "mode": prop.mode,
                "prompt": prop.prompt,
                "character_lora": (
                    {"path": str(prop.character_lora.path), "scale": prop.character_lora.scale}
                    if prop.character_lora is not None
                    else None
                ),
                "style_scale": prop.style_scale,
                "seed": prop.seed,
                "image_strength": prop.image_strength,
                "steps": prop.steps,
                "size": prop.size,
                "pad_px": prop.pad_px,
                "guide_blend": prop.guide_blend,
                "dilate_px": prop.dilate_px,
                "feather_px": prop.feather_px,
                "box_margin_px": resolve_box_margin_px(
                    prop.pad_px, prop.dilate_px, prop.box_margin_px
                ),
                "init_source": prop.init_source,
                "tint_strength": prop.tint_strength,
                "edge_blend_px": prop.edge_blend_px,
                "prop_bbox": (
                    list(spec.prop_bboxes[prop.name])
                    if prop.name in spec.prop_bboxes
                    else None
                ),
                "overlay_path": (
                    str(spec.prop_overlays[prop.name])
                    if prop.name in spec.prop_overlays
                    else None
                ),
                "lora_paths": _actor_loras(spec, prop)[0],
                "lora_scales": _actor_loras(spec, prop)[1],
            }
            for prop in spec.props
        ]
    return payload


def run_mlx_worker(job_path: Path, out_result_path: Path) -> dict[str, Any]:
    """Execute cel_guide prep, head-box check, and optionally ZImage Pass 1 + Pass 2 + composite."""
    t_total_start = time.monotonic()
    raw_job = json.loads(job_path.read_text(encoding="utf-8"))
    job = _require_dict(raw_job, str(job_path))

    if job.get("bake_lora") is not False:
        raise ValueError("Worker refused job: bake_lora must be strictly false")
    model_cfg = _require_dict(job.get("model"), "job.model")
    if model_cfg.get("bake_lora") is not False:
        raise ValueError("Worker refused job: model.bake_lora must be strictly false")

    out_dir = Path(job["out_dir"]).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    full_w = _require_non_bool_int(job["width"], "width", minimum=16)
    full_h = _require_non_bool_int(job["height"], "height", minimum=16)
    if full_w % 16 != 0 or full_h % 16 != 0:
        raise ValueError(f"Panel dimensions must be multiples of 16, got {(full_w, full_h)}")
    raw_masks = _require_dict(job["masks"], "masks")
    masks: dict[str, Path] = {}
    for raw_key, raw_val in raw_masks.items():
        safe_key = _require_safe_segment(raw_key, "masks key")
        masks[safe_key] = Path(raw_val)

    t0 = time.monotonic()
    cel_guide_path = out_dir / "cel_guide.png"
    build_cel_inked_guide(
        lit_path=Path(job["lit"]),
        lineart_path=Path(job["lineart"]),
        mask_paths=masks,
        out_path=cel_guide_path,
        cfg=job.get("cel_guide"),
        size=(full_w, full_h),
    )
    cel_seconds = round(time.monotonic() - t0, 3)

    head_boxes: dict[str, tuple[int, int, int, int]] = {}
    allow_map: dict[str, bool] = {}
    actors = list(job.get("actors") or [])
    for idx, actor in enumerate(actors):
        name = _require_safe_segment(actor.get("name"), f"actors[{idx}].name")
        if name not in masks:
            raise ValueError(f"actors[{idx}].name {name!r} not found in masks")
        actor["name"] = name
        use_3d = bool(actor.get("use_3d_head_bbox", True))
        raw_3d_bbox = actor.get("head_bbox")
        raw_pad_top = actor.get("pad_top_px")
        pad_top_val = (
            _require_non_bool_int(raw_pad_top, f"actors[{idx}].pad_top_px", minimum=0)
            if raw_pad_top is not None
            else None
        )
        if use_3d and raw_3d_bbox is not None:
            head_boxes[name] = square_head_box_from_bbox(
                raw_3d_bbox,
                full_w,
                full_h,
                pad_px=int(actor["pad_px"]),
                pad_top_px=pad_top_val,
            )
        else:
            head_boxes[name] = compute_head_box(
                masks[name],
                full_w,
                full_h,
                head_fraction=float(actor["head_fraction"]),
                pad_px=int(actor["pad_px"]),
                pad_top_px=pad_top_val,
            )
        allow_map[name] = bool(actor.get("allow_overlap", False))
    assert_non_overlapping_boxes(head_boxes, allow_overlap=allow_map)

    raw_prop_masks = job.get("prop_masks") or {}
    if not isinstance(raw_prop_masks, dict):
        raise ValueError("prop_masks must be an object")
    prop_masks: dict[str, Path] = {}
    for raw_key, raw_val in raw_prop_masks.items():
        safe_key = _require_safe_segment(raw_key, "prop_masks key")
        prop_masks[safe_key] = Path(raw_val)

    raw_prop_overlays = job.get("prop_overlays") or {}
    if not isinstance(raw_prop_overlays, dict):
        raise ValueError("prop_overlays must be an object")
    prop_overlays: dict[str, Path] = {}
    for raw_key, raw_val in raw_prop_overlays.items():
        safe_key = _require_safe_segment(raw_key, "prop_overlays key")
        prop_overlays[safe_key] = Path(raw_val)

    prop_boxes: dict[str, tuple[int, int, int, int]] = {}
    props = list(job.get("props") or [])
    for idx, prop in enumerate(props):
        name = _require_safe_segment(prop.get("name"), f"props[{idx}].name")
        mode = validate_prop_mode(prop.get("mode", "generative"), f"props[{idx}].mode")
        prop["name"] = name
        prop["mode"] = mode
        if mode == "deterministic_overlay":
            ov_p = prop.get("overlay_path") or (str(prop_overlays[name]) if name in prop_overlays else None)
            if not ov_p:
                raise ValueError(f"props[{idx}].name {name!r} missing overlay_path for deterministic_overlay")
            prop_overlays[name] = Path(ov_p)
            if name in prop_masks:
                prop_boxes[name] = compute_prop_box(
                    prop_masks[name],
                    full_w,
                    full_h,
                    prop_bbox=prop.get("prop_bbox"),
                    pad_px=int(prop["pad_px"]),
                )
            else:
                prop_boxes[name] = (0, 0, full_w, full_h)
            continue
        if name not in prop_masks:
            raise ValueError(f"props[{idx}].name {name!r} not found in prop_masks")
        prop_boxes[name] = compute_prop_box(
            prop_masks[name],
            full_w,
            full_h,
            prop_bbox=prop.get("prop_bbox"),
            pad_px=int(prop["pad_px"]),
        )

    if bool(job.get("prepare_only", False)):
        result = {
            "schema_version": 1,
            "prepare_only": True,
            "bake_lora": False,
            "cel_guide": str(cel_guide_path),
            "head_boxes": {k: list(v) for k, v in head_boxes.items()},
            "timings": {
                "cel_guide_seconds": cel_seconds,
                "total_seconds": round(time.monotonic() - t_total_start, 3),
            },
        }
        if prop_boxes:
            result["prop_boxes"] = {k: list(v) for k, v in prop_boxes.items()}
        _atomic_write_text(out_result_path, json.dumps(result, indent=2) + "\n")
        return result

    Image, *_ = _lazy_import_pil()
    from mflux.models.common.config.model_config import ModelConfig
    from mflux.models.z_image.variants.z_image import ZImage

    active_key: tuple[tuple[str, ...], tuple[float, ...]] | None = None
    active_model: Any = None

    def _get_zimage(lora_paths: list[str], lora_scales: list[float]) -> Any:
        nonlocal active_key, active_model
        key = (tuple(lora_paths), tuple(lora_scales))
        if active_model is not None and active_key == key:
            return active_model
        if active_model is not None:
            active_model = None
        active_model = ZImage(
            model_config=ModelConfig.z_image_turbo(),
            quantize=model_cfg.get("quantize"),
            model_path=str(model_cfg["repo"]),
            lora_paths=lora_paths or None,
            lora_scales=lora_scales or None,
            bake_lora=False,
        )
        active_key = key
        return active_model

    style_lora = job.get("style_lora")
    p1_paths = [str(style_lora["path"])] if style_lora else []
    p1_scales = [float(style_lora["scale"])] if style_lora else []
    p1 = job["pass1"]

    t1 = time.monotonic()
    z1 = _get_zimage(p1_paths, p1_scales)
    p1_gen = z1.generate_image(
        seed=int(p1["seed"]),
        prompt=str(p1["prompt"]),
        image_path=cel_guide_path,
        image_strength=float(p1["image_strength"]),
        num_inference_steps=int(p1["steps"]),
        guidance=float(model_cfg["guidance"]),
        width=full_w,
        height=full_h,
    )
    pass1_path = out_dir / "pass1.png"
    _atomic_save_generated_image(p1_gen, pass1_path)
    pass1_seconds = round(time.monotonic() - t1, 3)

    with Image.open(pass1_path) as p1_raw:
        pass1_img = p1_raw.convert("RGB")
    if pass1_img.size != (full_w, full_h):
        raise ValueError(
            f"Pass 1 image size {pass1_img.size} does not match expected {(full_w, full_h)}"
        )
    with Image.open(cel_guide_path) as cg_raw:
        cel_img = cg_raw.convert("RGB")
    if cel_img.size != (full_w, full_h):
        raise ValueError(
            f"cel_guide.png size {cel_img.size} does not match expected {(full_w, full_h)}"
        )

    actor_outputs: dict[str, dict[str, str]] = {}
    actor_timings: dict[str, float] = {}
    comp_img = pass1_img.copy()

    # Group Pass 2 inference by (lora_paths, lora_scales) so identical LoRA stacks never reload ZImage.
    p1_key = (tuple(p1_paths), tuple(p1_scales))
    groups_order: list[tuple[tuple[str, ...], tuple[float, ...]]] = []
    grouped_actors: dict[tuple[tuple[str, ...], tuple[float, ...]], list[dict[str, Any]]] = {}
    for actor in actors:
        key = (
            tuple(str(p) for p in actor["lora_paths"]),
            tuple(float(s) for s in actor["lora_scales"]),
        )
        if key not in grouped_actors:
            grouped_actors[key] = []
            groups_order.append(key)
        grouped_actors[key].append(actor)
    if p1_key in grouped_actors:
        groups_order = [p1_key, *[k for k in groups_order if k != p1_key]]

    for key in groups_order:
        for actor in grouped_actors[key]:
            name = str(actor["name"])
            box = head_boxes[name]
            size = _require_non_bool_int(actor["size"], f"actor {name!r} size", minimum=16)
            if size % 16 != 0:
                raise ValueError(f"actor {name!r} size must be a multiple of 16, got {size}")

            crop_in = pass1_img.crop(box).resize((size, size), Image.Resampling.LANCZOS)
            guide_blend = float(actor.get("guide_blend", 0.0))
            if guide_blend > 0.0:
                cel_crop = cel_img.crop(box).resize((size, size), Image.Resampling.LANCZOS)
                crop_in = Image.blend(crop_in, cel_crop, guide_blend)

            actor_in_path = out_dir / f"actor_{name}_in.png"
            _atomic_save_png(crop_in, actor_in_path)

            t_act = time.monotonic()
            z_act = _get_zimage(list(actor["lora_paths"]), list(actor["lora_scales"]))
            act_gen = z_act.generate_image(
                seed=int(actor["seed"]),
                prompt=str(actor["prompt"]),
                image_path=actor_in_path,
                image_strength=float(actor["image_strength"]),
                num_inference_steps=int(actor["steps"]),
                guidance=float(model_cfg["guidance"]),
                width=size,
                height=size,
            )
            actor_head_path = out_dir / f"actor_{name}_head.png"
            _atomic_save_generated_image(act_gen, actor_head_path)
            actor_timings[name] = round(time.monotonic() - t_act, 3)

            actor_outputs[name] = {
                "input_crop": str(actor_in_path),
                "head": str(actor_head_path),
            }

    t_comp = time.monotonic()
    for actor in actors:
        name = str(actor["name"])
        dilate_px = _require_odd_int(actor["dilate_px"], f"actor {name!r} dilate_px", minimum=1)
        box_margin = resolve_box_margin_px(
            int(actor["pad_px"]),
            dilate_px,
            actor.get("box_margin_px"),
        )
        with Image.open(Path(actor_outputs[name]["head"])) as head_raw:
            comp_img = composite_head_opaque_interior(
                comp_img,
                head_raw,
                head_boxes[name],
                masks[name],
                dilate_px=dilate_px,
                feather_px=float(actor["feather_px"]),
                box_margin_px=box_margin,
            )
    final_path = out_dir / "final_composite.png"
    comp_seconds = round(time.monotonic() - t_comp, 3)

    prop_outputs: dict[str, dict[str, Any]] = {}
    prop_timings: dict[str, float] = {}
    for prop in props:
        name = str(prop["name"])
        mode = validate_prop_mode(prop.get("mode", "generative"), f"prop {name!r} mode")
        box = prop_boxes[name]

        if mode == "deterministic_overlay":
            t_prop = time.monotonic()
            ov_path = prop_overlays[name]
            comp_img, ov_meta = composite_deterministic_overlay(
                comp_img,
                ov_path,
                tint_strength=float(prop.get("tint_strength", 0.45)),
                edge_blend_px=float(prop.get("edge_blend_px", 1.0)),
                grain_seed=int(prop.get("seed", 17)),
            )
            prop_out_path = out_dir / f"prop_{name}_out.png"
            _atomic_save_png(comp_img.crop(box), prop_out_path)
            prop_timings[name] = round(time.monotonic() - t_prop, 3)
            prop_outputs[name] = {
                "mode": "deterministic_overlay",
                "overlay": str(ov_path),
                "refined": str(prop_out_path),
                "integration": ov_meta,
            }
            continue

        size = _require_non_bool_int(prop["size"], f"prop {name!r} size", minimum=16)
        if size % 16 != 0:
            raise ValueError(f"prop {name!r} size must be a multiple of 16, got {size}")

        init_source = validate_prop_init_source(
            prop.get("init_source", "composite"),
            f"prop {name!r} init_source",
        )
        dilate_px = _require_odd_int(prop["dilate_px"], f"prop {name!r} dilate_px", minimum=1)
        feather_px = _require_finite_float(
            prop["feather_px"], f"prop {name!r} feather_px", minimum=0.0
        )
        guide_blend = _require_finite_float(
            prop.get("guide_blend", 0.0),
            f"prop {name!r} guide_blend",
            minimum=0.0,
            maximum=1.0,
        )
        crop_in = build_prop_pass3_input(
            comp_img,
            cel_img,
            box,
            prop_masks[name],
            size,
            init_source=init_source,
            guide_blend=guide_blend,
            dilate_px=dilate_px,
            feather_px=feather_px,
        )

        prop_in_path = out_dir / f"prop_{name}_in.png"
        _atomic_save_png(crop_in, prop_in_path)

        t_prop = time.monotonic()
        z_prop = _get_zimage(list(prop["lora_paths"]), list(prop["lora_scales"]))
        prop_gen = z_prop.generate_image(
            seed=int(prop["seed"]),
            prompt=str(prop["prompt"]),
            image_path=prop_in_path,
            image_strength=float(prop["image_strength"]),
            num_inference_steps=int(prop["steps"]),
            guidance=float(model_cfg["guidance"]),
            width=size,
            height=size,
        )
        prop_out_path = out_dir / f"prop_{name}_out.png"
        _atomic_save_generated_image(prop_gen, prop_out_path)
        prop_timings[name] = round(time.monotonic() - t_prop, 3)

        prop_outputs[name] = {
            "mode": "generative",
            "input_crop": str(prop_in_path),
            "refined": str(prop_out_path),
        }

        box_margin = resolve_box_margin_px(
            int(prop["pad_px"]),
            dilate_px,
            prop.get("box_margin_px"),
        )
        with Image.open(prop_out_path) as prop_raw:
            comp_img = composite_head_opaque_interior(
                comp_img,
                prop_raw,
                box,
                prop_masks[name],
                dilate_px=dilate_px,
                feather_px=float(feather_px),
                box_margin_px=box_margin,
            )

    _atomic_save_png(comp_img, final_path)

    timings: dict[str, Any] = {
        "cel_guide_seconds": cel_seconds,
        "pass1_seconds": pass1_seconds,
        "actors": actor_timings,
        "composite_seconds": comp_seconds,
        "total_seconds": round(time.monotonic() - t_total_start, 3),
    }
    if props:
        timings["props"] = prop_timings

    result: dict[str, Any] = {
        "schema_version": 1,
        "prepare_only": False,
        "bake_lora": False,
        "cel_guide": str(cel_guide_path),
        "pass1": str(pass1_path),
        "actors": actor_outputs,
        "final_composite": str(final_path),
        "head_boxes": {k: list(v) for k, v in head_boxes.items()},
        "timings": timings,
    }
    if props:
        result["props"] = prop_outputs
        result["prop_boxes"] = {k: list(v) for k, v in prop_boxes.items()}
    _atomic_write_text(out_result_path, json.dumps(result, indent=2) + "\n")
    return result


def resolve_mflux_python(
    *,
    mflux_python: Path | None = None,
    mflux_root: Path | None = None,
    prepare_only: bool = False,
    env: Mapping[str, str] | None = None,
) -> Path:
    """Resolve the Python interpreter used to execute image/MLX worker jobs."""
    if mflux_python is not None:
        # Preserve symlink path (do not .resolve()) so venv pyvenv.cfg site-packages remain active.
        candidate = Path(os.path.abspath(str(mflux_python.expanduser())))
        if not candidate.is_file() or not os.access(candidate, os.X_OK):
            raise ValueError(f"mflux python interpreter is not executable: {candidate}")
        return candidate

    runtime_mflux = _import_runtime_mflux()
    try:
        return runtime_mflux.resolve_mflux_bin("python", root=mflux_root, env=env)
    except ValueError:
        if prepare_only:
            try:
                _lazy_import_pil()
                _lazy_import_numpy()
                return Path(sys.executable)
            except ValueError:
                pass
        raise


def _input_and_lora_hashes(spec: PanelInkSpec) -> tuple[dict[str, Any], dict[str, Any]]:
    inputs: dict[str, Any] = {
        "lit": {"path": str(spec.lit), "sha256": sha256_file(spec.lit)},
        "lineart": {"path": str(spec.lineart), "sha256": sha256_file(spec.lineart)},
        "masks": {
            name: {"path": str(path), "sha256": sha256_file(path)}
            for name, path in spec.masks.items()
        },
    }
    if spec.props:
        pm_hashes = {
            prop.name: {
                "path": str(spec.prop_masks[prop.name]),
                "sha256": sha256_file(spec.prop_masks[prop.name]),
            }
            for prop in spec.props
            if prop.name in spec.prop_masks
        }
        if pm_hashes:
            inputs["prop_masks"] = pm_hashes
        ov_hashes = {
            prop.name: {
                "path": str(spec.prop_overlays[prop.name]),
                "sha256": sha256_file(spec.prop_overlays[prop.name]),
            }
            for prop in spec.props
            if prop.name in spec.prop_overlays
        }
        if ov_hashes:
            inputs["prop_overlays"] = ov_hashes
    loras: dict[str, Any] = {
        "style_lora": (
            {
                "path": str(spec.style_lora.path),
                "scale": spec.style_lora.scale,
                "sha256": sha256_file(spec.style_lora.path),
            }
            if spec.style_lora is not None
            else None
        ),
        "character_loras": {
            actor.name: {
                "path": str(actor.character_lora.path),
                "scale": actor.character_lora.scale,
                "sha256": sha256_file(actor.character_lora.path),
            }
            for actor in spec.actors
            if actor.character_lora is not None
        },
    }
    actor_styles = {
        actor.name: {
            "path": str(actor.style_lora_path),
            "scale": actor.style_scale,
            "sha256": sha256_file(actor.style_lora_path),
        }
        for actor in spec.actors
        if actor.style_lora_path is not None and actor.style_scale > 0.0
    }
    if actor_styles:
        loras["actor_style_loras"] = actor_styles
    if spec.props:
        prop_loras = {
            prop.name: {
                "path": str(prop.character_lora.path),
                "scale": prop.character_lora.scale,
                "sha256": sha256_file(prop.character_lora.path),
            }
            for prop in spec.props
            if prop.character_lora is not None
        }
        if prop_loras:
            loras["prop_loras"] = prop_loras
    return inputs, loras


def run_panel_pipeline(
    *,
    spec_path: Path,
    out_dir: Path | None,
    prepare_only: bool = False,
    dry_run: bool = False,
    mflux_python: Path | None = None,
    mflux_root: Path | None = None,
    manifest_file: Path | None = None,
    env: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    """Validate spec, enforce bake_lora=False, and run prepare-only, dry-run, or multi-pass ink."""
    if prepare_only and dry_run:
        raise ValueError("Choose either prepare_only or dry_run, not both")
    resolved_spec = spec_path.expanduser().resolve()
    spec = load_spec_file(resolved_spec)
    manifest = verify_mflux_manifest_no_bake(manifest_file)
    inputs_meta, loras_meta = _input_and_lora_hashes(spec)

    if dry_run:
        dry_payload: dict[str, Any] = {
            "schema_version": 1,
            "dry_run": True,
            "spec_path": str(resolved_spec),
            "bake_lora": False,
            "model": {
                "id": manifest.default_model.id,
                "model": manifest.default_model.model,
                "repo": manifest.default_model.repo,
                "bake_lora": False,
            },
            "width": spec.width,
            "height": spec.height,
            "inputs": inputs_meta,
            "loras": loras_meta,
            "actors": [actor.name for actor in spec.actors],
        }
        if spec.props:
            dry_payload["props"] = [prop.name for prop in spec.props]
        return dry_payload

    if out_dir is None:
        raise ValueError("--out is required unless --dry-run is set")
    resolved_out = out_dir.expanduser().resolve()
    resolved_out.mkdir(parents=True, exist_ok=True)

    python_bin = resolve_mflux_python(
        mflux_python=mflux_python,
        mflux_root=mflux_root,
        prepare_only=prepare_only,
        env=env,
    )

    job_payload = _spec_to_job_payload(
        spec,
        manifest=manifest,
        out_dir=resolved_out,
        prepare_only=prepare_only,
    )
    child_env = _sanitized_child_env(os.environ if env is None else env)
    with tempfile.TemporaryDirectory(dir=resolved_out, prefix=".ink_ipc_") as ipc_dir_str:
        ipc_dir = Path(ipc_dir_str)
        job_path = ipc_dir / "worker_job.json"
        result_path = ipc_dir / "worker_result.json"
        _atomic_write_text(job_path, json.dumps(job_payload, indent=2) + "\n")

        subprocess.run(
            [
                str(python_bin),
                "-B",
                str(Path(__file__).resolve()),
                "--worker-job",
                str(job_path),
                "--worker-out",
                str(result_path),
            ],
            env=child_env,
            capture_output=True,
            text=True,
            check=True,
        )

        if not result_path.is_file():
            raise ValueError(f"Worker did not produce result file: {result_path}")
        worker_res = json.loads(result_path.read_text(encoding="utf-8"))

    if worker_res.get("bake_lora") is not False:
        raise ValueError("Worker result violated bake_lora=False invariant")

    cel_guide_path = _require_output_within(worker_res.get("cel_guide"), resolved_out, "cel_guide")
    head_boxes = {k: [int(v) for v in coords] for k, coords in worker_res["head_boxes"].items()}
    prop_boxes: dict[str, list[int]] | None = None
    if spec.props:
        raw_prop_boxes = _require_dict(worker_res.get("prop_boxes"), "worker_res.prop_boxes")
        prop_boxes = {
            prop.name: [int(v) for v in raw_prop_boxes[prop.name]]
            for prop in spec.props
        }

    plan_payload: dict[str, Any] = {
        "schema_version": 1,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "spec_path": str(resolved_spec),
        "out_dir": str(resolved_out),
        "bake_lora": False,
        "model": job_payload["model"],
        "width": spec.width,
        "height": spec.height,
        "cel_guide": {
            "path": str(cel_guide_path),
            "sha256": sha256_file(cel_guide_path),
            "config": job_payload["cel_guide"],
        },
        "head_boxes": head_boxes,
        "inputs": inputs_meta,
        "loras": loras_meta,
        "pass1": job_payload["pass1"],
        "actors": job_payload["actors"],
        "timings": worker_res.get("timings", {}),
    }
    if prop_boxes is not None:
        plan_payload["prop_boxes"] = prop_boxes
        plan_payload["props"] = job_payload["props"]

    plan_path = resolved_out / "plan.json"
    _atomic_write_text(plan_path, json.dumps(plan_payload, indent=2) + "\n")

    if prepare_only:
        plan_payload["plan_path"] = str(plan_path)
        return plan_payload

    pass1_path = _require_output_within(worker_res.get("pass1"), resolved_out, "pass1")
    final_path = _require_output_within(
        worker_res.get("final_composite"), resolved_out, "final_composite"
    )
    worker_actors = _require_dict(worker_res.get("actors"), "worker_res.actors")
    actor_outputs: dict[str, Any] = {}
    for actor in spec.actors:
        entry = _require_dict(worker_actors.get(actor.name), f"worker_res.actors[{actor.name!r}]")
        in_p = _require_output_within(
            entry.get("input_crop"), resolved_out, f"actors[{actor.name!r}].input_crop"
        )
        head_p = _require_output_within(
            entry.get("head"), resolved_out, f"actors[{actor.name!r}].head"
        )
        actor_outputs[actor.name] = {
            "input_crop": {"path": str(in_p), "sha256": sha256_file(in_p)},
            "head": {"path": str(head_p), "sha256": sha256_file(head_p)},
        }

    outputs_meta: dict[str, Any] = {
        "cel_guide": {"path": str(cel_guide_path), "sha256": sha256_file(cel_guide_path)},
        "pass1": {"path": str(pass1_path), "sha256": sha256_file(pass1_path)},
        "actors": actor_outputs,
        "final_composite": {"path": str(final_path), "sha256": sha256_file(final_path)},
    }
    if spec.props:
        worker_props = _require_dict(worker_res.get("props"), "worker_res.props")
        prop_outputs: dict[str, Any] = {}
        for prop in spec.props:
            entry = _require_dict(worker_props.get(prop.name), f"worker_res.props[{prop.name!r}]")
            if prop.mode == "deterministic_overlay":
                ref_p = _require_output_within(
                    entry.get("refined"), resolved_out, f"props[{prop.name!r}].refined"
                )
                expected_ov = spec.prop_overlays[prop.name].resolve()
                raw_worker_ov = entry.get("overlay")
                if raw_worker_ov is not None:
                    worker_ov = Path(str(raw_worker_ov)).resolve()
                    if worker_ov != expected_ov:
                        raise ValueError(
                            f"Worker returned unexpected overlay path for {prop.name!r}: {worker_ov} != {expected_ov}"
                        )
                ov_p = expected_ov
                prop_outputs[prop.name] = {
                    "mode": "deterministic_overlay",
                    "overlay": {"path": str(ov_p), "sha256": sha256_file(ov_p)},
                    "refined": {"path": str(ref_p), "sha256": sha256_file(ref_p)},
                    "integration": entry.get("integration", {}),
                }
            else:
                in_p = _require_output_within(
                    entry.get("input_crop"), resolved_out, f"props[{prop.name!r}].input_crop"
                )
                ref_p = _require_output_within(
                    entry.get("refined"), resolved_out, f"props[{prop.name!r}].refined"
                )
                prop_outputs[prop.name] = {
                    "mode": "generative",
                    "input_crop": {"path": str(in_p), "sha256": sha256_file(in_p)},
                    "refined": {"path": str(ref_p), "sha256": sha256_file(ref_p)},
                }
        outputs_meta["props"] = prop_outputs

    receipt: dict[str, Any] = {
        "schema_version": 1,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "spec_path": str(resolved_spec),
        "out_dir": str(resolved_out),
        "plan_path": str(plan_path),
        "mflux_python": str(python_bin),
        "bake_lora": False,
        "model": job_payload["model"],
        "width": spec.width,
        "height": spec.height,
        "inputs": inputs_meta,
        "loras": loras_meta,
        "head_boxes": head_boxes,
        "outputs": outputs_meta,
        "timings": worker_res.get("timings", {}),
    }
    if prop_boxes is not None:
        receipt["prop_boxes"] = prop_boxes
    receipt_path = resolved_out / "ink_receipt.json"
    _atomic_write_text(receipt_path, json.dumps(receipt, indent=2) + "\n")
    receipt["receipt_path"] = str(receipt_path)
    return receipt


def cli(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--spec", type=Path, help="Panel ink JSON specification path")
    parser.add_argument("--out", type=Path, default=None, help="Output directory")
    mode_group = parser.add_mutually_exclusive_group()
    mode_group.add_argument(
        "--prepare-only",
        action="store_true",
        help="Validate spec, build cel_guide.png, compute non-overlapping head boxes, and write plan.json",
    )
    mode_group.add_argument(
        "--dry-run",
        action="store_true",
        help="Validate spec, paths, prompts, and bake_lora=False without writing images or running MLX",
    )
    parser.add_argument(
        "--mflux-python",
        type=Path,
        default=None,
        help="Override mflux venv Python interpreter (defaults to runtime.mflux.resolve_mflux_bin('python'))",
    )
    parser.add_argument(
        "--mflux-root",
        type=Path,
        default=None,
        help="Override runtime/mflux.py install root",
    )
    parser.add_argument("--worker-job", type=Path, default=None, help=argparse.SUPPRESS)
    parser.add_argument("--worker-out", type=Path, default=None, help=argparse.SUPPRESS)

    args = parser.parse_args(argv)

    if args.worker_job is not None:
        if args.worker_out is None:
            parser.error("--worker-out is required with --worker-job")
        run_mlx_worker(args.worker_job, args.worker_out)
        return 0

    if args.spec is None:
        parser.error("--spec is required")
    if not args.dry_run and args.out is None:
        parser.error("--out is required unless --dry-run is set")

    result = run_panel_pipeline(
        spec_path=args.spec,
        out_dir=args.out,
        prepare_only=args.prepare_only,
        dry_run=args.dry_run,
        mflux_python=args.mflux_python,
        mflux_root=args.mflux_root,
    )
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(cli())
    except subprocess.CalledProcessError as exc:
        detail = (exc.stderr or exc.stdout or str(exc)).strip()
        sys.exit(f"ink_panel: {detail}")
    except (ValueError, OSError, KeyError, TypeError) as exc:
        sys.exit(f"ink_panel: {exc}")
