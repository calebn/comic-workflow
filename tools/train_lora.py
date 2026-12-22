"""Build LoRA datasets (Series Style TSV or Character JSON Spec) and run/extract mflux-train."""
from __future__ import annotations

import argparse
import csv
from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import json
import math
import os
from pathlib import Path
import re
import shutil
import stat
import struct
import subprocess
import sys
import tempfile
from typing import Any, Mapping, Sequence
import zipfile

REPO_ROOT = Path(__file__).resolve().parents[1]
PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
MIN_PANEL_EDGE = 280
MAX_PANEL_ASPECT = 3.2
IMAGE_EXTENSIONS = (".png", ".jpg", ".jpeg", ".webp")
_CREDENTIAL_PREFIXES = ("COMIC_ASSET_", "AWS_")

SAFE_DEFAULT_MODEL = "z-image-turbo"
SAFE_DEFAULT_MODEL_PATH = "mflux-community/z-image-turbo-mflux-q8"
SAFE_DEFAULT_QUANTIZE: int | None = None
SAFE_DEFAULT_MAX_RESOLUTION = 512
SAFE_DEFAULT_LOW_RAM = True
SAFE_DEFAULT_CACHE_LIMIT_GB = 6.0
SAFE_DEFAULT_GRADIENT_CHECKPOINTING = True
SAFE_DEFAULT_GUIDANCE = 0.0
SAFE_DEFAULT_STEPS = 9
SAFE_DEFAULT_EPOCHS = 20
SAFE_DEFAULT_SAVE_FREQUENCY = 50
SAFE_DEFAULT_LEARNING_RATE = 1e-4
SAFE_DEFAULT_RANK = 16
SAFE_DEFAULT_ALPHA = 16.0
SAFE_DEFAULT_SEED = 42
SAFE_DEFAULT_PREVIEW_SIZE = (512, 512)

FALLBACK_LORA_TARGETS = (
    {
        "module_path": "layers.{block}.attention.to_q",
        "blocks": {"start": 0, "end": 30},
        "rank": SAFE_DEFAULT_RANK,
        "alpha": SAFE_DEFAULT_ALPHA,
    },
    {
        "module_path": "layers.{block}.attention.to_k",
        "blocks": {"start": 0, "end": 30},
        "rank": SAFE_DEFAULT_RANK,
        "alpha": SAFE_DEFAULT_ALPHA,
    },
    {
        "module_path": "layers.{block}.attention.to_v",
        "blocks": {"start": 0, "end": 30},
        "rank": SAFE_DEFAULT_RANK,
        "alpha": SAFE_DEFAULT_ALPHA,
    },
    {
        "module_path": "layers.{block}.attention.to_out.0",
        "blocks": {"start": 0, "end": 30},
        "rank": SAFE_DEFAULT_RANK,
        "alpha": SAFE_DEFAULT_ALPHA,
    },
)


def _sanitized_child_env(env: Mapping[str, str]) -> dict[str, str]:
    return {
        k: v
        for k, v in env.items()
        if k != "HF_TOKEN" and not k.startswith(_CREDENTIAL_PREFIXES)
    }


def _import_runtime_mflux() -> Any:
    if str(REPO_ROOT) not in sys.path:
        sys.path.insert(0, str(REPO_ROOT))
    from runtime import mflux as runtime_mflux  # type: ignore[import-not-found]

    return runtime_mflux


def _require_non_empty_str(value: Any, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{label} must be a non-empty string")
    return value.strip()


def _require_non_bool_int(value: Any, label: str, *, minimum: int = 1) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < minimum:
        raise ValueError(f"{label} must be an integer >= {minimum}")
    return value


def _require_finite_float(
    value: Any, label: str, *, minimum: float = 0.0, strictly_greater: bool = False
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
    return number


def _require_safe_segment(value: str, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{label} must be a non-empty string")
    cleaned = value.strip()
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


def _require_safe_stem(name: str, label: str = "item name") -> str:
    cleaned = _require_safe_segment(name, label)
    if cleaned.lower().endswith(".png"):
        cleaned = cleaned[:-4]
        _require_safe_segment(cleaned, label)
    if cleaned.lower().startswith("preview"):
        raise ValueError(
            f"{label} cannot start with 'preview' (reserved by mflux monitoring): {name!r}"
        )
    return cleaned


def _sanitize_trigger_slug(trigger: str) -> str:
    _require_non_empty_str(trigger, "trigger")
    if "/" in trigger or "\\" in trigger or "\x00" in trigger or ".." in trigger:
        raise ValueError(f"trigger contains unsafe path characters: {trigger!r}")
    slug = re.sub(r"[^A-Za-z0-9._-]+", "_", trigger.strip()).strip("._-")
    if not slug:
        raise ValueError(f"trigger yields empty filename slug: {trigger!r}")
    return slug


def _is_within(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root)
        return True
    except ValueError:
        return False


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


def _atomic_copy_file(src: Path, target: Path) -> Path:
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp_path: Path | None = None
    try:
        with src.open("rb") as inp, tempfile.NamedTemporaryFile(
            mode="wb",
            dir=target.parent,
            prefix=f".{target.name}.",
            suffix=".tmp",
            delete=False,
        ) as out:
            tmp_path = Path(out.name)
            shutil.copyfileobj(inp, out, 1024 * 1024)
            out.flush()
            os.fsync(out.fileno())
        os.replace(tmp_path, target)
    except Exception:
        if tmp_path is not None:
            tmp_path.unlink(missing_ok=True)
        raise
    return target


def sha256_file(path: Path) -> str:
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


def _lazy_import_pil_image() -> Any:
    try:
        from PIL import Image
    except ModuleNotFoundError as exc:
        raise ValueError(
            "Pillow (PIL) is required to crop or convert non-PNG images. "
            "Run with the mflux runtime venv python or install pillow."
        ) from exc
    return Image


def _read_image_dimensions(path: Path) -> tuple[int, int]:
    if path.suffix.lower() == ".png":
        return _read_png_dimensions(path)
    image_mod = _lazy_import_pil_image()
    with image_mod.open(path) as img:
        return int(img.width), int(img.height)


def _write_dataset_image(
    source: Path,
    dest_png: Path,
    crop: tuple[float, float, float, float] | None = None,
) -> tuple[int, int]:
    dest_png.parent.mkdir(parents=True, exist_ok=True)
    if crop is None and source.suffix.lower() == ".png":
        width, height = _read_png_dimensions(source)
        if width <= 0 or height <= 0:
            raise ValueError(f"{source}: invalid PNG dimensions {width}x{height}")
        _atomic_copy_file(source, dest_png)
        return width, height

    image_mod = _lazy_import_pil_image()
    tmp_path: Path | None = None
    try:
        with image_mod.open(source) as img:
            width, height = int(img.width), int(img.height)
            if width <= 0 or height <= 0:
                raise ValueError(f"{source}: invalid image dimensions {width}x{height}")
            if crop is not None:
                x0, y0, x1, y1 = crop
                left = max(0, min(width - 1, int(round(x0 * width))))
                top = max(0, min(height - 1, int(round(y0 * height))))
                right = max(left + 1, min(width, int(round(x1 * width))))
                bottom = max(top + 1, min(height, int(round(y1 * height))))
                out_img = img.crop((left, top, right, bottom))
                out_width, out_height = int(out_img.width), int(out_img.height)
            else:
                out_img = img
                out_width, out_height = width, height

            if (
                hasattr(out_img, "mode")
                and out_img.mode != "RGB"
                and hasattr(out_img, "convert")
            ):
                out_img = out_img.convert("RGB")

            with tempfile.NamedTemporaryFile(
                mode="wb",
                dir=dest_png.parent,
                prefix=f".{dest_png.name}.",
                suffix=".tmp.png",
                delete=False,
            ) as tmp:
                tmp_path = Path(tmp.name)
            out_img.save(tmp_path, format="PNG")
            if tmp_path.is_file():
                with tmp_path.open("rb") as saved:
                    os.fsync(saved.fileno())
            os.replace(tmp_path, dest_png)
            return out_width, out_height
    except Exception:
        if tmp_path is not None:
            tmp_path.unlink(missing_ok=True)
        raise


def validate_normalized_crop(raw_crop: Any, label: str = "crop") -> tuple[float, float, float, float] | None:
    if raw_crop is None:
        return None
    if isinstance(raw_crop, (str, bytes)) or not isinstance(raw_crop, Sequence) or len(raw_crop) != 4:
        raise ValueError(f"{label} must be a 4-element [x0, y0, x1, y1] array")
    x0 = _require_finite_float(raw_crop[0], f"{label}[0]", minimum=0.0)
    y0 = _require_finite_float(raw_crop[1], f"{label}[1]", minimum=0.0)
    x1 = _require_finite_float(raw_crop[2], f"{label}[2]", minimum=0.0)
    y1 = _require_finite_float(raw_crop[3], f"{label}[3]", minimum=0.0)
    if not (0.0 <= x0 < x1 <= 1.0) or not (0.0 <= y0 < y1 <= 1.0):
        raise ValueError(
            f"{label} must satisfy 0.0 <= x0 < x1 <= 1.0 and 0.0 <= y0 < y1 <= 1.0; got {raw_crop!r}"
        )
    return (x0, y0, x1, y1)


_META_LABEL_RE = re.compile(
    r"\*\*(?:Caption|SFX|Sound|Title|Series|End|Plaque|Nameplate)\*\*\s*(?:—|--|:)\s*",
    re.IGNORECASE,
)
_SPEAKER_DASH_RE = re.compile(r"\*\*([^*\n]+?)\*\*\s*(?:—|--)\s*")
_BOLD_RE = re.compile(r"\*\*([^*\n]+?)\*\*")
_DUNDER_RE = re.compile(r"__([^_\n]+?)__")
_ITALIC_RE = re.compile(r"\*([^*\n]+?)\*")
_CODE_RE = re.compile(r"`([^`\n]+?)`")


def clean_caption_text(text: str) -> str:
    """Strip comic markdown dialogue markers and formatting into clean caption text."""
    if not text:
        return ""
    cleaned = _META_LABEL_RE.sub("", text)
    cleaned = _SPEAKER_DASH_RE.sub(r"\1: ", cleaned)
    cleaned = _BOLD_RE.sub(r"\1", cleaned)
    cleaned = _DUNDER_RE.sub(r"\1", cleaned)
    cleaned = _ITALIC_RE.sub(r"\1", cleaned)
    cleaned = _CODE_RE.sub(r"\1", cleaned)
    cleaned = cleaned.replace("*", "")
    cleaned = re.sub(r"^\s*[>#]+\s*", "", cleaned, flags=re.MULTILINE)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned


def _compose_caption(parts: Sequence[str]) -> str:
    unique: list[str] = []
    seen: set[str] = set()
    for part in parts:
        cleaned = re.sub(r"\s+", " ", part).strip(" ,")
        if not cleaned:
            continue
        key = cleaned.casefold()
        if key in seen:
            continue
        seen.add(key)
        unique.append(cleaned)
    return ", ".join(unique)


def _resolve_panel_image(panels_dir: Path, row: Mapping[str, str], panel_id: str) -> Path | None:
    panels_resolved = panels_dir.resolve()
    for col in ("image", "file", "path"):
        raw = (row.get(col) or "").strip()
        if raw:
            rel = Path(raw)
            if rel.is_absolute():
                raise ValueError(f"{panel_id}: {col} must be relative to panels_dir: {raw!r}")
            candidate = (panels_resolved / rel).resolve()
            if not _is_within(candidate, panels_resolved):
                raise ValueError(f"{panel_id}: {col} escapes panels_dir: {raw!r}")
            return candidate if candidate.is_file() else None

    candidates = [
        panels_resolved / panel_id / "clean.png",
        *(panels_resolved / f"{panel_id}{ext}" for ext in IMAGE_EXTENSIONS),
    ]
    for candidate in candidates:
        if candidate.is_file():
            resolved = candidate.resolve()
            if not _is_within(resolved, panels_resolved):
                raise ValueError(f"{panel_id}: panel image escapes panels_dir: {candidate}")
            return resolved
    return None


@dataclass(frozen=True)
class DatasetItem:
    name: str
    source: Path
    caption: str
    crop: tuple[float, float, float, float] | None = None


@dataclass(frozen=True)
class TrainConfigParams:
    trigger: str
    preview_prompt: str
    epochs: int = SAFE_DEFAULT_EPOCHS
    save_frequency: int = SAFE_DEFAULT_SAVE_FREQUENCY
    learning_rate: float = SAFE_DEFAULT_LEARNING_RATE
    rank: int = SAFE_DEFAULT_RANK
    alpha: float = SAFE_DEFAULT_ALPHA
    max_resolution: int = SAFE_DEFAULT_MAX_RESOLUTION
    seed: int = SAFE_DEFAULT_SEED
    preview_size: tuple[int, int] = SAFE_DEFAULT_PREVIEW_SIZE
    low_ram: bool = SAFE_DEFAULT_LOW_RAM
    cache_limit_gb: float = SAFE_DEFAULT_CACHE_LIMIT_GB
    gradient_checkpointing: bool = SAFE_DEFAULT_GRADIENT_CHECKPOINTING
    steps: int | None = None
    guidance: float | None = None
    timestep_low: int = 0


def _runtime_manifest_defaults(
    rank: int, alpha: float
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    try:
        runtime_mflux = _import_runtime_mflux()
    except ImportError:
        return (
            {
                "model": SAFE_DEFAULT_MODEL,
                "model_path": SAFE_DEFAULT_MODEL_PATH,
                "quantize": SAFE_DEFAULT_QUANTIZE,
                "guidance": SAFE_DEFAULT_GUIDANCE,
                "steps": SAFE_DEFAULT_STEPS,
            },
            [
                {
                    "module_path": t["module_path"],
                    "blocks": dict(t["blocks"]),
                    "rank": rank,
                    "alpha": alpha,
                }
                for t in FALLBACK_LORA_TARGETS
            ],
        )

    manifest_file = runtime_mflux.manifest_path()
    if not manifest_file.is_file():
        return (
            {
                "model": SAFE_DEFAULT_MODEL,
                "model_path": SAFE_DEFAULT_MODEL_PATH,
                "quantize": SAFE_DEFAULT_QUANTIZE,
                "guidance": SAFE_DEFAULT_GUIDANCE,
                "steps": SAFE_DEFAULT_STEPS,
            },
            [
                {
                    "module_path": t["module_path"],
                    "blocks": dict(t["blocks"]),
                    "rank": rank,
                    "alpha": alpha,
                }
                for t in FALLBACK_LORA_TARGETS
            ],
        )

    manifest = runtime_mflux.load_manifest(manifest_file)
    model_defaults = {
        "model": manifest.default_model.model,
        "model_path": manifest.default_model.repo,
        "quantize": manifest.default_model.quantize,
        "guidance": manifest.default_model.guidance,
        "steps": manifest.default_model.default_steps,
    }
    return model_defaults, manifest.lora_targets_dicts(rank=rank, alpha=alpha)


def _default_targets(rank: int, alpha: float) -> list[dict[str, Any]]:
    _, targets = _runtime_manifest_defaults(rank=rank, alpha=alpha)
    return targets


def build_train_config(out_dir: Path, params: TrainConfigParams) -> dict[str, Any]:
    _require_non_empty_str(params.trigger, "trigger")
    _require_non_empty_str(params.preview_prompt, "preview_prompt")
    epochs = _require_non_bool_int(params.epochs, "epochs", minimum=1)
    save_frequency = _require_non_bool_int(params.save_frequency, "save_frequency", minimum=1)
    learning_rate = _require_finite_float(
        params.learning_rate, "learning_rate", minimum=0.0, strictly_greater=True
    )
    rank = _require_non_bool_int(params.rank, "rank", minimum=1)
    alpha = _require_finite_float(params.alpha, "alpha", minimum=0.0, strictly_greater=True)
    max_resolution = _require_non_bool_int(params.max_resolution, "max_resolution", minimum=64)
    seed = _require_non_bool_int(params.seed, "seed", minimum=0)
    model_defaults, lora_targets = _runtime_manifest_defaults(rank=rank, alpha=alpha)
    steps = _require_non_bool_int(
        params.steps if params.steps is not None else model_defaults["steps"],
        "steps",
        minimum=1,
    )
    guidance = _require_finite_float(
        params.guidance if params.guidance is not None else model_defaults["guidance"],
        "guidance",
        minimum=0.0,
    )
    cache_limit_gb = _require_finite_float(
        params.cache_limit_gb, "cache_limit_gb", minimum=0.0, strictly_greater=True
    )
    timestep_low = _require_non_bool_int(params.timestep_low, "timestep_low", minimum=0)
    if timestep_low >= steps:
        raise ValueError(f"timestep_low ({timestep_low}) must be < steps ({steps})")

    if len(params.preview_size) != 2:
        raise ValueError("preview_size must contain [width, height]")
    preview_w = _require_non_bool_int(params.preview_size[0], "preview_size[0]", minimum=64)
    preview_h = _require_non_bool_int(params.preview_size[1], "preview_size[1]", minimum=64)

    checkpoint_dir = (out_dir.expanduser().resolve() / "training").resolve()

    return {
        "model": model_defaults["model"],
        "model_path": model_defaults["model_path"],
        "data": "dataset",
        "seed": seed,
        "steps": steps,
        "guidance": guidance,
        "quantize": model_defaults["quantize"],
        "max_resolution": max_resolution,
        "low_ram": bool(params.low_ram),
        "cache_limit_gb": cache_limit_gb,
        "gradient_checkpointing": bool(params.gradient_checkpointing),
        "training_loop": {
            "num_epochs": epochs,
            "batch_size": 1,
            "timestep_low": timestep_low,
            "timestep_high": steps,
        },
        "optimizer": {
            "name": "AdamW",
            "learning_rate": learning_rate,
        },
        "checkpoint": {
            "save_frequency": save_frequency,
            "output_path": str(checkpoint_dir),
        },
        "monitoring": {
            "preview_width": preview_w,
            "preview_height": preview_h,
            "plot_frequency": 20,
            "generate_image_frequency": save_frequency,
        },
        "lora_layers": {
            "targets": lora_targets,
        },
    }


def load_spec_file(
    spec_path: Path,
    *,
    trigger_override: str | None = None,
) -> tuple[list[DatasetItem], TrainConfigParams]:
    try:
        raw = json.loads(spec_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ValueError(f"{spec_path}: {exc}") from exc

    if not isinstance(raw, dict):
        raise ValueError(f"{spec_path}: spec root must be a JSON object")

    trigger = _require_non_empty_str(
        trigger_override if trigger_override is not None else raw.get("trigger"),
        "trigger",
    )
    items_raw = raw.get("items")
    if not isinstance(items_raw, list) or not items_raw:
        raise ValueError(f"{spec_path}: 'items' must be a non-empty list")

    spec_dir = spec_path.expanduser().resolve().parent
    seen_stems: set[str] = set()
    items: list[DatasetItem] = []

    for idx, entry in enumerate(items_raw):
        if not isinstance(entry, dict):
            raise ValueError(f"{spec_path}: items[{idx}] must be an object")
        stem = _require_safe_stem(entry.get("name", ""), f"items[{idx}].name")
        stem_key = stem.casefold()
        if stem_key in seen_stems:
            raise ValueError(f"{spec_path}: duplicate item name {stem!r}")
        seen_stems.add(stem_key)

        source_raw = _require_non_empty_str(entry.get("source"), f"items[{idx}].source")
        source_path = Path(source_raw).expanduser()
        if not source_path.is_absolute():
            source_path = spec_dir / source_path
        source_path = source_path.resolve()
        if not source_path.is_file():
            raise ValueError(f"{spec_path}: items[{idx}].source not found: {source_path}")

        crop = validate_normalized_crop(entry.get("crop"), f"items[{idx}].crop")
        raw_caption = _require_non_empty_str(entry.get("caption"), f"items[{idx}].caption")
        caption = raw_caption if trigger in raw_caption else f"{trigger}, {raw_caption}"
        items.append(DatasetItem(name=stem, source=source_path, caption=caption, crop=crop))

    preview_prompt = raw.get("preview_prompt")
    if preview_prompt is None or (isinstance(preview_prompt, str) and not preview_prompt.strip()):
        preview_prompt = f"{trigger}, character portrait, clean ink and flat color"
    else:
        preview_prompt = _require_non_empty_str(preview_prompt, "preview_prompt")

    preview_size_raw = raw.get("preview_size", list(SAFE_DEFAULT_PREVIEW_SIZE))
    if (
        isinstance(preview_size_raw, (str, bytes))
        or not isinstance(preview_size_raw, Sequence)
        or len(preview_size_raw) != 2
    ):
        raise ValueError("preview_size must be a 2-element [width, height] list")
    preview_size = (
        _require_non_bool_int(preview_size_raw[0], "preview_size[0]", minimum=64),
        _require_non_bool_int(preview_size_raw[1], "preview_size[1]", minimum=64),
    )

    params = TrainConfigParams(
        trigger=trigger,
        preview_prompt=preview_prompt,
        epochs=raw.get("epochs", SAFE_DEFAULT_EPOCHS),
        save_frequency=raw.get("save_frequency", SAFE_DEFAULT_SAVE_FREQUENCY),
        learning_rate=raw.get("learning_rate", SAFE_DEFAULT_LEARNING_RATE),
        rank=raw.get("rank", SAFE_DEFAULT_RANK),
        alpha=raw.get("alpha", SAFE_DEFAULT_ALPHA),
        max_resolution=raw.get("max_resolution", SAFE_DEFAULT_MAX_RESOLUTION),
        seed=raw.get("seed", SAFE_DEFAULT_SEED),
        preview_size=preview_size,
        low_ram=raw.get("low_ram", SAFE_DEFAULT_LOW_RAM),
        cache_limit_gb=raw.get("cache_limit_gb", SAFE_DEFAULT_CACHE_LIMIT_GB),
        gradient_checkpointing=raw.get(
            "gradient_checkpointing", SAFE_DEFAULT_GRADIENT_CHECKPOINTING
        ),
        steps=raw.get("steps"),
        guidance=raw.get("guidance"),
        timestep_low=raw.get("timestep_low", 0),
    )
    return items, params


def prepare_from_tsv(
    *,
    panels_tsv: Path,
    panels_dir: Path,
    out_dir: Path,
    trigger: str,
    style_prefix: str = "",
    params_overrides: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    clean_trigger = _require_non_empty_str(trigger, "trigger")
    clean_prefix = style_prefix.strip() if isinstance(style_prefix, str) else ""
    tsv_path = panels_tsv.expanduser().resolve()
    panels_root = panels_dir.expanduser().resolve()
    if not tsv_path.is_file():
        raise ValueError(f"panels TSV not found: {tsv_path}")
    if not panels_root.is_dir():
        raise ValueError(f"panels directory not found: {panels_root}")

    with tsv_path.open(encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle, delimiter="\t"))
    if not rows:
        raise ValueError(f"panels TSV is empty: {tsv_path}")

    items: list[DatasetItem] = []
    skipped: list[dict[str, Any]] = []
    seen_stems: set[str] = set()

    for idx, row in enumerate(rows):
        raw_id = (row.get("panel_id") or "").strip()
        if not raw_id:
            raise ValueError(f"{tsv_path}: row {idx + 1} missing panel_id")
        stem = _require_safe_stem(raw_id, f"row {idx + 1} panel_id")
        stem_key = stem.casefold()
        if stem_key in seen_stems:
            raise ValueError(f"{tsv_path}: duplicate panel_id {stem!r}")
        seen_stems.add(stem_key)

        image_path = _resolve_panel_image(panels_root, row, stem)
        if image_path is None:
            skipped.append({"panel_id": stem, "reason": "missing_image"})
            continue

        width, height = _read_image_dimensions(image_path)
        if width <= 0 or height <= 0:
            skipped.append({"panel_id": stem, "reason": "invalid_dimensions", "width": width, "height": height})
            continue
        if min(width, height) < MIN_PANEL_EDGE:
            skipped.append(
                {
                    "panel_id": stem,
                    "reason": "min_edge_below_280",
                    "width": width,
                    "height": height,
                }
            )
            continue
        aspect = max(width, height) / min(width, height)
        if aspect > MAX_PANEL_ASPECT:
            skipped.append(
                {
                    "panel_id": stem,
                    "reason": "extreme_aspect_ratio",
                    "width": width,
                    "height": height,
                    "aspect": round(aspect, 3),
                }
            )
            continue

        continuity = clean_caption_text(row.get("continuity") or "")
        scene_or_line = clean_caption_text(row.get("scene_or_line") or "")
        explicit_caption = clean_caption_text(row.get("caption") or "")
        caption_parts = [clean_trigger]
        if clean_prefix:
            caption_parts.append(clean_prefix)
        if explicit_caption:
            caption_parts.append(explicit_caption)
        else:
            if continuity:
                caption_parts.append(continuity)
            if scene_or_line:
                caption_parts.append(scene_or_line)
        caption = _compose_caption(caption_parts)
        items.append(DatasetItem(name=stem, source=image_path, caption=caption))

    if not items:
        raise ValueError(
            f"No usable panels found from {tsv_path} in {panels_root} "
            f"(skipped {len(skipped)} rows)"
        )

    overrides = dict(params_overrides or {})
    default_preview = _compose_caption(
        [clean_trigger, clean_prefix, "comic book panel, dramatic composition"]
    )
    params = TrainConfigParams(
        trigger=clean_trigger,
        preview_prompt=overrides.get("preview_prompt") or default_preview,
        epochs=overrides.get("epochs", SAFE_DEFAULT_EPOCHS),
        save_frequency=overrides.get("save_frequency", SAFE_DEFAULT_SAVE_FREQUENCY),
        learning_rate=overrides.get("learning_rate", SAFE_DEFAULT_LEARNING_RATE),
        rank=overrides.get("rank", SAFE_DEFAULT_RANK),
        alpha=overrides.get("alpha", SAFE_DEFAULT_ALPHA),
        max_resolution=overrides.get("max_resolution", SAFE_DEFAULT_MAX_RESOLUTION),
        seed=overrides.get("seed", SAFE_DEFAULT_SEED),
        preview_size=overrides.get("preview_size", SAFE_DEFAULT_PREVIEW_SIZE),
        cache_limit_gb=overrides.get("cache_limit_gb", SAFE_DEFAULT_CACHE_LIMIT_GB),
    )

    return _materialize_dataset(
        out_dir=out_dir,
        items=items,
        params=params,
        mode="panels_tsv",
        source_meta={"panels_tsv": str(tsv_path), "panels_dir": str(panels_root), "style_prefix": clean_prefix},
        skipped=skipped,
    )


def prepare_from_spec(
    *,
    spec_path: Path,
    out_dir: Path,
    trigger_override: str | None = None,
    params_overrides: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    resolved_spec = spec_path.expanduser().resolve()
    items, base_params = load_spec_file(resolved_spec, trigger_override=trigger_override)
    overrides = {k: v for k, v in (params_overrides or {}).items() if v is not None}
    params = TrainConfigParams(
        trigger=base_params.trigger,
        preview_prompt=overrides.get("preview_prompt", base_params.preview_prompt),
        epochs=overrides.get("epochs", base_params.epochs),
        save_frequency=overrides.get("save_frequency", base_params.save_frequency),
        learning_rate=overrides.get("learning_rate", base_params.learning_rate),
        rank=overrides.get("rank", base_params.rank),
        alpha=overrides.get("alpha", base_params.alpha),
        max_resolution=overrides.get("max_resolution", base_params.max_resolution),
        seed=overrides.get("seed", base_params.seed),
        preview_size=overrides.get("preview_size", base_params.preview_size),
        low_ram=base_params.low_ram,
        cache_limit_gb=overrides.get("cache_limit_gb", base_params.cache_limit_gb),
        gradient_checkpointing=base_params.gradient_checkpointing,
        steps=base_params.steps,
        guidance=base_params.guidance,
        timestep_low=base_params.timestep_low,
    )
    return _materialize_dataset(
        out_dir=out_dir,
        items=items,
        params=params,
        mode="spec",
        source_meta={"spec": str(resolved_spec)},
        skipped=[],
    )


def _materialize_dataset(
    *,
    out_dir: Path,
    items: Sequence[DatasetItem],
    params: TrainConfigParams,
    mode: str,
    source_meta: Mapping[str, Any],
    skipped: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    out_resolved = out_dir.expanduser().resolve()
    dataset_dir = (out_resolved / "dataset").resolve()
    dataset_dir.mkdir(parents=True, exist_ok=True)

    train_config = build_train_config(out_resolved, params)

    kept_records: list[dict[str, Any]] = []
    expected_files: set[str] = {"preview.txt"}
    for item in items:
        stem = _require_safe_stem(item.name)
        png_name = f"{stem}.png"
        txt_name = f"{stem}.txt"
        dest_png = (dataset_dir / png_name).resolve()
        dest_txt = (dataset_dir / txt_name).resolve()
        if not _is_within(dest_png, dataset_dir) or not _is_within(dest_txt, dataset_dir):
            raise ValueError(f"Item path escapes dataset directory: {item.name!r}")

        width, height = _write_dataset_image(item.source, dest_png, crop=item.crop)
        _atomic_write_text(dest_txt, item.caption.strip() + "\n")
        expected_files.add(png_name)
        expected_files.add(txt_name)
        kept_records.append(
            {
                "name": stem,
                "source": str(item.source),
                "image": str(dest_png),
                "caption_file": str(dest_txt),
                "caption": item.caption.strip(),
                "crop": list(item.crop) if item.crop is not None else None,
                "width": width,
                "height": height,
                "sha256": sha256_file(dest_png),
            }
        )

    preview_path = dataset_dir / "preview.txt"
    _atomic_write_text(preview_path, params.preview_prompt.strip() + "\n")

    for existing in dataset_dir.iterdir():
        if existing.name.startswith("."):
            continue
        if (existing.is_file() or existing.is_symlink()) and existing.suffix.lower() in {".png", ".txt"}:
            if existing.name not in expected_files:
                existing.unlink()

    train_json_path = out_resolved / "train.json"
    _atomic_write_text(train_json_path, json.dumps(train_config, indent=2) + "\n")

    manifest = {
        "schema_version": 1,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "mode": mode,
        "trigger": params.trigger,
        "preview_prompt": params.preview_prompt,
        "preview_file": str(preview_path),
        "dataset_dir": str(dataset_dir),
        "train_config": str(train_json_path),
        "source": dict(source_meta),
        "kept_count": len(kept_records),
        "skipped_count": len(skipped),
        "items": kept_records,
        "skipped": list(skipped),
    }
    manifest_path = out_resolved / "dataset_manifest.json"
    _atomic_write_text(manifest_path, json.dumps(manifest, indent=2) + "\n")

    return {
        "out_dir": str(out_resolved),
        "dataset_dir": str(dataset_dir),
        "dataset_manifest": str(manifest_path),
        "train_config": str(train_json_path),
        "kept_count": len(kept_records),
        "skipped_count": len(skipped),
    }


def _has_windows_drive(path_str: str) -> bool:
    return len(path_str) >= 2 and path_str[1] == ":" and path_str[0].isalpha()


def _validate_zip_member_parts(name: str) -> list[str]:
    if (
        not name
        or "\x00" in name
        or name.startswith(("/", "\\"))
        or _has_windows_drive(name)
    ):
        raise ValueError(f"Unsafe zip member path: {name!r}")
    normalized = name.replace("\\", "/")
    raw_parts = normalized.split("/")
    if ".." in raw_parts:
        raise ValueError(f"Unsafe zip member path traversal: {name!r}")
    return [part for part in raw_parts if part and part != "."]


def _validate_archive_safety(zf: zipfile.ZipFile, zip_path: Path, dest_dir: Path) -> None:
    dest_resolved = dest_dir.resolve()
    for info in zf.infolist():
        if stat.S_ISLNK(info.external_attr >> 16):
            raise ValueError(f"{zip_path}: symlink entries are not permitted: {info.filename!r}")
        rel_parts = _validate_zip_member_parts(info.filename)
        if not rel_parts:
            if not info.is_dir():
                raise ValueError(f"{zip_path}: unsafe zip member path: {info.filename!r}")
            continue
        candidate = dest_resolved.joinpath(*rel_parts)
        if candidate.is_symlink() and not _is_within(candidate.resolve(), dest_resolved):
            raise ValueError(f"{zip_path}: zip member targets symlink escaping {dest_dir}: {info.filename!r}")
        if not _is_within(candidate.resolve(), dest_resolved):
            raise ValueError(f"{zip_path}: zip member escapes {dest_dir}: {info.filename!r}")


def _select_lora_member(zf: zipfile.ZipFile, zip_path: Path) -> zipfile.ZipInfo:
    infos = [info for info in zf.infolist() if not info.is_dir()]
    by_name = {info.filename: info for info in infos}
    by_base = {Path(info.filename.replace("\\", "/")).name: info for info in infos}

    ckpt_info = by_base.get("checkpoint.json")
    if ckpt_info is not None:
        max_ckpt_bytes = 1024 * 1024
        if ckpt_info.file_size > max_ckpt_bytes:
            raise ValueError(f"{zip_path}: checkpoint.json exceeds {max_ckpt_bytes} bytes")
        with zf.open(ckpt_info, "r") as handle:
            raw_ckpt = handle.read(max_ckpt_bytes + 1)
        if len(raw_ckpt) > max_ckpt_bytes:
            raise ValueError(f"{zip_path}: checkpoint.json exceeds {max_ckpt_bytes} bytes")
        try:
            ckpt_data = json.loads(raw_ckpt.decode("utf-8"))
        except (ValueError, UnicodeDecodeError) as exc:
            raise ValueError(f"{zip_path}: invalid checkpoint.json: {exc}") from exc
        if not isinstance(ckpt_data, dict):
            raise ValueError(f"{zip_path}: checkpoint.json must be a JSON object")
        files_obj = ckpt_data.get("files")
        if files_obj is not None and not isinstance(files_obj, dict):
            raise ValueError(f"{zip_path}: checkpoint.json 'files' must be an object")
        adapter_ref = (files_obj or {}).get("lora_adapter")
        if isinstance(adapter_ref, str) and adapter_ref:
            if adapter_ref in by_name:
                return by_name[adapter_ref]
            if adapter_ref in by_base:
                return by_base[adapter_ref]
            raise ValueError(
                f"{zip_path}: checkpoint.json references missing lora_adapter {adapter_ref!r}"
            )

    safetensors = [
        info
        for info in infos
        if info.filename.lower().endswith(".safetensors")
        and "optimizer" not in Path(info.filename.replace("\\", "/")).name.lower()
    ]
    if len(safetensors) == 1:
        return safetensors[0]
    preferred = [
        info
        for info in safetensors
        if "adapter" in Path(info.filename.replace("\\", "/")).name.lower()
        or "lora" in Path(info.filename.replace("\\", "/")).name.lower()
    ]
    if len(preferred) == 1:
        return preferred[0]
    raise ValueError(
        f"{zip_path}: expected a single LoRA .safetensors entry, found {[i.filename for i in safetensors]}"
    )


def _extract_step_label(zip_path: Path, member_name: str) -> str:
    member_base = Path(member_name.replace("\\", "/")).name
    for candidate in (member_base, zip_path.stem):
        match = re.match(r"^0*(\d+)(?:_|$)", candidate)
        if match:
            return str(int(match.group(1)))
        step_match = re.search(r"step[_-]?0*(\d+)", candidate, re.IGNORECASE)
        if step_match:
            return str(int(step_match.group(1)))
    return _require_safe_segment(zip_path.stem, "checkpoint zip stem")


def _discover_checkpoint_zips(run_dir: Path) -> list[Path]:
    resolved = run_dir.expanduser().resolve()
    if not resolved.is_dir():
        raise ValueError(f"run_dir does not exist: {resolved}")
    for folder in (
        resolved / "training/checkpoints",
        resolved / "checkpoints",
        resolved,
    ):
        if folder.is_dir():
            found = sorted(p.resolve() for p in folder.glob("*.zip"))
            if found:
                return found
    loras_dir = (resolved / "loras").resolve()
    return [
        p.resolve()
        for p in sorted(resolved.rglob("*.zip"))
        if not _is_within(p.resolve(), loras_dir)
    ]


def extract_checkpoints(
    run_dir: Path,
    *,
    trigger: str | None = None,
) -> dict[str, Any]:
    resolved_run = run_dir.expanduser().resolve()
    manifest_file = resolved_run / "dataset_manifest.json"
    if trigger is None and manifest_file.is_file():
        try:
            manifest_data = json.loads(manifest_file.read_text(encoding="utf-8"))
            trigger = manifest_data.get("trigger")
        except (OSError, ValueError):
            trigger = None
    resolved_trigger = trigger if trigger is not None else "lora"
    trigger_slug = _sanitize_trigger_slug(resolved_trigger)

    zips = _discover_checkpoint_zips(resolved_run)
    if not zips:
        raise ValueError(f"No checkpoint *.zip archives found in {resolved_run}")

    loras_dir = (resolved_run / "loras").resolve()
    planned: list[tuple[Path, str, str, str, Path]] = []
    seen_out_names: dict[str, Path] = {}

    for zip_path in zips:
        try:
            zf_ctx = zipfile.ZipFile(zip_path, "r")
        except zipfile.BadZipFile as exc:
            raise ValueError(f"{zip_path}: invalid zip archive: {exc}") from exc

        with zf_ctx as zf:
            _validate_archive_safety(zf, zip_path, loras_dir)
            member = _select_lora_member(zf, zip_path)
            step_label = _extract_step_label(zip_path, member.filename)
            out_name = f"{trigger_slug}_step{step_label}.safetensors"
            _require_safe_segment(out_name, "extracted LoRA filename")
            key = out_name.casefold()
            if key in seen_out_names:
                raise ValueError(
                    f"Duplicate extracted LoRA step filename {out_name!r} "
                    f"from {seen_out_names[key]} and {zip_path}"
                )
            seen_out_names[key] = zip_path

            raw_dest = loras_dir / out_name
            if raw_dest.is_symlink():
                raise ValueError(f"Destination path is a symlink: {raw_dest}")
            dest_path = raw_dest.resolve()
            if not _is_within(dest_path, loras_dir):
                raise ValueError(f"Extracted LoRA path escapes loras/: {dest_path}")
            planned.append((zip_path, member.filename, step_label, out_name, dest_path))

    loras_dir.mkdir(parents=True, exist_ok=True)
    extracted: list[dict[str, Any]] = []
    for zip_path, member_name, step_label, out_name, dest_path in planned:
        with zipfile.ZipFile(zip_path, "r") as zf:
            tmp_path: Path | None = None
            try:
                with zf.open(member_name, "r") as src, tempfile.NamedTemporaryFile(
                    mode="wb",
                    dir=loras_dir,
                    prefix=f".{out_name}.",
                    suffix=".tmp",
                    delete=False,
                ) as dst:
                    tmp_path = Path(dst.name)
                    shutil.copyfileobj(src, dst, 1024 * 1024)
                    dst.flush()
                    os.fsync(dst.fileno())
                os.replace(tmp_path, dest_path)
            except Exception:
                if tmp_path is not None:
                    tmp_path.unlink(missing_ok=True)
                raise

        digest = sha256_file(dest_path)
        extracted.append(
            {
                "step": int(step_label) if step_label.isdigit() else step_label,
                "checkpoint_zip": str(zip_path),
                "archive_member": member_name,
                "filename": out_name,
                "path": str(dest_path),
                "size": dest_path.stat().st_size,
                "sha256": digest,
            }
        )

    receipt = {
        "schema_version": 1,
        "extracted_at": datetime.now(timezone.utc).isoformat(),
        "run_dir": str(resolved_run),
        "loras_dir": str(loras_dir),
        "trigger": resolved_trigger,
        "loras": extracted,
    }
    receipt_path = resolved_run / "lora_receipt.json"
    _atomic_write_text(receipt_path, json.dumps(receipt, indent=2) + "\n")
    receipt["receipt_path"] = str(receipt_path)
    return receipt


def run_training(
    *,
    train_config: Path,
    cache_limit_gb: float | None = None,
    mflux_bin: Path | None = None,
    mflux_root: Path | None = None,
    env: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    resolved_config = train_config.expanduser().resolve()
    if not resolved_config.is_file():
        raise ValueError(f"train.json not found: {resolved_config}")
    try:
        cfg_raw = json.loads(resolved_config.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ValueError(f"{resolved_config}: {exc}") from exc
    if not isinstance(cfg_raw, dict):
        raise ValueError(f"{resolved_config}: train config must be a JSON object")

    use_low_ram = bool(cfg_raw.get("low_ram", False))
    raw_cache = cache_limit_gb if cache_limit_gb is not None else cfg_raw.get("cache_limit_gb")
    effective_cache_gb: float | None = None
    if raw_cache is not None:
        effective_cache_gb = _require_finite_float(
            raw_cache, "cache_limit_gb", minimum=0.0, strictly_greater=True
        )

    if mflux_bin is not None:
        bin_path = mflux_bin.expanduser().resolve()
        if not bin_path.is_file() or not os.access(bin_path, os.X_OK):
            raise ValueError(f"mflux-train binary not executable: {bin_path}")
    else:
        runtime_mflux = _import_runtime_mflux()
        bin_path = runtime_mflux.resolve_mflux_bin("mflux-train", root=mflux_root, env=env)

    cmd = [
        str(bin_path),
        "--config",
        str(resolved_config),
    ]
    if use_low_ram:
        cmd.append("--low-ram")
    if effective_cache_gb is not None:
        cmd.extend(["--mlx-cache-limit-gb", str(effective_cache_gb)])
    child_env = _sanitized_child_env(os.environ if env is None else env)
    subprocess.run(cmd, cwd=resolved_config.parent, env=child_env, check=True)

    run_dir = resolved_config.parent
    result: dict[str, Any] = {
        "train_config": str(resolved_config),
        "mflux_bin": str(bin_path),
        "command": cmd,
    }
    try:
        zips = _discover_checkpoint_zips(run_dir)
    except ValueError:
        zips = []
    if zips:
        result["extraction"] = extract_checkpoints(run_dir)
    return result


def cli(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    mode_group = parser.add_mutually_exclusive_group(required=True)
    mode_group.add_argument(
        "--prepare-only",
        action="store_true",
        help="Write dataset/ and train.json, then exit 0 without running mflux-train",
    )
    mode_group.add_argument(
        "--train",
        action="store_true",
        help="Prepare dataset/ + train.json and run mflux-train",
    )
    mode_group.add_argument(
        "--extract-only",
        type=Path,
        metavar="RUN_DIR",
        help="Safely extract checkpoint *.zip archives in RUN_DIR into loras/ and write lora_receipt.json",
    )

    parser.add_argument("--out", type=Path, help="Output directory for dataset/ and train.json")
    parser.add_argument("--spec", type=Path, help="JSON spec path for character/curated LoRA dataset")
    parser.add_argument("--panels-tsv", type=Path, help="panels.tsv path for Series Style LoRA")
    parser.add_argument("--panels-dir", type=Path, help="Panels image directory for Series Style LoRA")
    parser.add_argument("--trigger", type=str, default=None, help="LoRA trigger token")
    parser.add_argument("--style-prefix", type=str, default="", help="Optional style caption prefix for TSV mode")

    parser.add_argument("--mflux-bin", type=Path, default=None, help="Explicit path to mflux-train binary")
    parser.add_argument("--mflux-root", type=Path, default=None, help="Override runtime/mflux.py install root")

    parser.add_argument("--preview-prompt", type=str, default=None)
    parser.add_argument("--epochs", type=int, default=None)
    parser.add_argument("--save-frequency", type=int, default=None)
    parser.add_argument("--learning-rate", type=float, default=None)
    parser.add_argument("--rank", type=int, default=None)
    parser.add_argument("--alpha", type=float, default=None)
    parser.add_argument("--max-resolution", type=int, default=None)
    parser.add_argument("--seed", type=int, default=None)
    parser.add_argument("--preview-size", nargs=2, type=int, metavar=("W", "H"), default=None)
    parser.add_argument("--cache-limit-gb", type=float, default=None)

    args = parser.parse_args(argv)

    if args.extract_only is not None:
        receipt = extract_checkpoints(args.extract_only, trigger=args.trigger)
        print(json.dumps(receipt, indent=2))
        return 0

    if args.out is None:
        parser.error("--out is required for --prepare-only and --train")

    overrides: dict[str, Any] = {}
    for key in (
        "preview_prompt",
        "epochs",
        "save_frequency",
        "learning_rate",
        "rank",
        "alpha",
        "max_resolution",
        "seed",
        "cache_limit_gb",
    ):
        val = getattr(args, key)
        if val is not None:
            overrides[key] = val
    if args.preview_size is not None:
        overrides["preview_size"] = tuple(args.preview_size)

    using_spec = args.spec is not None
    using_tsv = args.panels_tsv is not None or args.panels_dir is not None
    if using_spec and using_tsv:
        parser.error("Provide either --spec OR (--panels-tsv and --panels-dir), not both")
    if not using_spec and not using_tsv:
        parser.error("Provide either --spec OR (--panels-tsv and --panels-dir)")

    if using_spec:
        prep = prepare_from_spec(
            spec_path=args.spec,
            out_dir=args.out,
            trigger_override=args.trigger,
            params_overrides=overrides,
        )
    else:
        if args.panels_tsv is None or args.panels_dir is None or not args.trigger:
            parser.error("--panels-tsv, --panels-dir, and --trigger are all required in TSV mode")
        prep = prepare_from_tsv(
            panels_tsv=args.panels_tsv,
            panels_dir=args.panels_dir,
            out_dir=args.out,
            trigger=args.trigger,
            style_prefix=args.style_prefix,
            params_overrides=overrides,
        )

    if args.prepare_only:
        print(json.dumps(prep, indent=2))
        return 0

    train_res = run_training(
        train_config=Path(prep["train_config"]),
        cache_limit_gb=args.cache_limit_gb,
        mflux_bin=args.mflux_bin,
        mflux_root=args.mflux_root,
    )
    print(json.dumps({"prepare": prep, "train": train_res}, indent=2))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(cli())
    except (ValueError, OSError, KeyError, subprocess.CalledProcessError) as exc:
        sys.exit(f"train_lora: {exc}")
