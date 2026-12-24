"""Durable, portable asset checkpointer and bundle verifier aligned with Project layout.md."""
from __future__ import annotations

import argparse
from collections.abc import Mapping, Sequence
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import sys
import tempfile
from typing import Any

SCHEMA_VERSION = 1

_ALLOWED_SPEC_KEYS = frozenset(
    {
        "schema_version",
        "source_git_sha",
        "base_model",
        "model_revisions",
        "environment",
        "profiles",
        "style_lora",
        "heroes",
        "loras",
    }
)
_ALLOWED_MODEL_REVISION_KEYS = frozenset({"base_model_id", "revision", "quant", "sha256"})
_ALLOWED_ENVIRONMENT_KEYS = frozenset(
    {"blender_version", "mflux_version", "python_version", "files"}
)
_ALLOWED_STYLE_LORA_KEYS = frozenset({"name", "path", "spec", "scale"})
_ALLOWED_HERO_KEYS = frozenset({"blend", "spec", "turnarounds"})
_ALLOWED_LORA_KEYS = frozenset({"path", "spec", "trigger", "scale"})

_ABS_PATH_PREFIX_RE = re.compile(r"^(?:[~/]|\\\\|[A-Za-z]:[\\/])")
_SCRATCH_SEGMENT_RE = re.compile(r"(?:^|[\\/])scratch(?:[\\/]|$)", re.IGNORECASE)
_SHA256_HEX_RE = re.compile(r"^[0-9a-f]{64}$")


def _require_mapping(value: Any, label: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise ValueError(f"{label} must be a mapping")
    return value


def _reject_unknown_keys(
    mapping: Mapping[str, Any],
    allowed: frozenset[str],
    label: str,
) -> None:
    unknown = sorted(str(k) for k in mapping.keys() if k not in allowed)
    if unknown:
        raise ValueError(
            f"Unknown key(s) in {label}: {', '.join(unknown)} "
            f"(allowed: {', '.join(sorted(allowed))})"
        )


def _require_non_empty_str(value: Any, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{label} must be a non-empty string")
    return value.strip()


def _require_safe_segment(raw: Any, label: str) -> str:
    name = _require_non_empty_str(raw, label)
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
        raise ValueError(f"{label} must be a safe single path segment, got {name!r}")
    return name


def _require_non_bool_int(value: Any, label: str, *, minimum: int = 0) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < minimum:
        raise ValueError(f"{label} must be an integer >= {minimum}")
    return value


def _require_positive_float(value: Any, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{label} must be a finite number > 0")
    num = float(value)
    if not (num > 0.0) or num != num or num == float("inf"):
        raise ValueError(f"{label} must be a finite number > 0")
    return num


def _sha256_file(path: Path) -> str:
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


def _resolve_source_file(raw_path: Any, base_dir: Path, label: str) -> Path:
    text = _require_non_empty_str(raw_path, label)
    if "\x00" in text:
        raise ValueError(f"{label} contains NUL byte")
    candidate = Path(text).expanduser()
    if not candidate.is_absolute():
        candidate = base_dir / candidate
    resolved = candidate.resolve()
    if not resolved.is_file():
        raise ValueError(f"{label} file not found: {resolved}")
    _require_safe_segment(resolved.name, f"{label} filename")
    return resolved


def _copy_regular_file(src: Path, dst: Path) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    if dst.exists() or dst.is_symlink():
        raise ValueError(f"Destination path collision inside bundle: {dst}")
    tmp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="wb",
            dir=dst.parent,
            prefix=f".{dst.name}.",
            suffix=".tmp",
            delete=False,
        ) as handle:
            tmp_path = Path(handle.name)
            with src.open("rb") as reader:
                shutil.copyfileobj(reader, handle, length=1024 * 1024)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, dst)
    except Exception:
        if tmp_path is not None:
            tmp_path.unlink(missing_ok=True)
        raise


def _check_string_for_forbidden_paths(value: str, label: str) -> None:
    if "\x00" in value:
        raise ValueError(f"{label} contains NUL byte")
    stripped = value.strip()
    if _ABS_PATH_PREFIX_RE.match(stripped):
        raise ValueError(f"{label} contains forbidden absolute/home path: {value!r}")
    if _SCRATCH_SEGMENT_RE.search(stripped):
        raise ValueError(f"{label} contains forbidden 'scratch' path segment: {value!r}")


def _scan_profiles_for_forbidden_paths(node: Any, label: str) -> None:
    if isinstance(node, str):
        _check_string_for_forbidden_paths(node, label)
    elif isinstance(node, Mapping):
        for key, val in node.items():
            _scan_profiles_for_forbidden_paths(val, f"{label}.{key}")
    elif isinstance(node, Sequence) and not isinstance(node, (bytes, bytearray)):
        for idx, val in enumerate(node):
            _scan_profiles_for_forbidden_paths(val, f"{label}[{idx}]")


def _validate_bundle_relpath(raw_rel: Any, label: str) -> PurePosixPath:
    text = _require_non_empty_str(raw_rel, label)
    if "\\" in text or "\x00" in text or text.startswith("/"):
        raise ValueError(f"{label} must be a relative POSIX path, got {text!r}")
    posix = PurePosixPath(text)
    if posix.is_absolute():
        raise ValueError(f"{label} must be relative, got {text!r}")
    for part in posix.parts:
        if part in {"", ".", ".."} or part.casefold() == "scratch":
            raise ValueError(f"{label} contains invalid segment {part!r}: {text!r}")
    return posix


def _check_no_symlink_components(bundle_root: Path, relpath: PurePosixPath) -> Path:
    cur = bundle_root
    for part in relpath.parts:
        cur = cur / part
        if cur.is_symlink():
            raise ValueError(f"Symlink not allowed in bundle: {cur}")
    resolved = cur.resolve()
    if not resolved.is_relative_to(bundle_root):
        raise ValueError(f"Path escapes bundle root {bundle_root}: {relpath}")
    return resolved


def _validate_characters_relative_asset(
    raw_ref: Any,
    *,
    bundle_root: Path,
    manifest_relpaths: set[str],
    label: str,
) -> None:
    ref = _require_non_empty_str(raw_ref, label)
    _check_string_for_forbidden_paths(ref, label)
    if "\\" in ref:
        raise ValueError(f"{label} must use POSIX '/' separators, got {ref!r}")
    posix_ref = PurePosixPath(ref)
    if posix_ref.is_absolute():
        raise ValueError(f"{label} must be relative, got {ref!r}")
    if any(part.casefold() == "scratch" for part in posix_ref.parts):
        raise ValueError(f"{label} must not reference scratch: {ref!r}")

    chars_dir = bundle_root / "Characters"
    target = chars_dir
    for part in posix_ref.parts:
        if part in {"", "."}:
            raise ValueError(f"{label} contains invalid segment {part!r}: {ref!r}")
        target = target / part
        if target.is_symlink():
            raise ValueError(f"{label} traverses symlink inside bundle: {target}")

    resolved = target.resolve()
    if not resolved.is_relative_to(bundle_root):
        raise ValueError(f"{label} escapes bundle root: {ref!r}")
    if not resolved.is_file():
        raise ValueError(f"{label} target does not exist inside bundle: {ref!r}")
    bundle_rel = resolved.relative_to(bundle_root).as_posix()
    if bundle_rel not in manifest_relpaths:
        raise ValueError(
            f"{label} target {bundle_rel!r} is not recorded in checkpoint_manifest.json"
        )


def _iter_profile_actor_dicts(profiles_obj: Mapping[str, Any]) -> list[tuple[str, dict[str, Any]]]:
    entries: list[tuple[str, dict[str, Any]]] = []
    if isinstance(profiles_obj, dict):
        for wrapper in ("profiles", "actors"):
            section = profiles_obj.get(wrapper)
            if isinstance(section, dict):
                for actor_name, entry in section.items():
                    if isinstance(entry, dict):
                        entries.append((f"{wrapper}.{actor_name}", entry))
                return entries
        for key, val in profiles_obj.items():
            if key == "style_lora":
                continue
            if isinstance(val, dict):
                entries.append((str(key), val))
    return entries


def _rewrite_profiles(
    raw_profiles: Any,
    *,
    profiles_base_dir: Path,
    lora_lookup_by_src: dict[Path, str],
    lora_lookup_by_name: dict[str, str],
    lora_lookup_by_trigger: dict[str, str | None],
    lora_lookup_by_basename: dict[str, str | None],
    lora_defaults: dict[str, dict[str, Any]],
    style_lora_rel: str | None,
    style_lora_scale: float | None,
) -> dict[str, Any]:
    if isinstance(raw_profiles, (str, Path)):
        profiles_path = _resolve_source_file(raw_profiles, profiles_base_dir, "manifest.profiles")
        try:
            loaded = json.loads(profiles_path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise ValueError(f"Failed to load profiles {profiles_path}: {exc}") from exc
        profiles_dir = profiles_path.parent
    elif isinstance(raw_profiles, Mapping):
        loaded = json.loads(json.dumps(raw_profiles))
        profiles_dir = profiles_base_dir
    else:
        raise ValueError("manifest.profiles must be a file path or inline mapping")

    if not isinstance(loaded, dict):
        raise ValueError("render_profiles.json root must be a JSON object")

    def _match_lora_rel(raw_lora_path: str, actor_label: str, profile_dict: dict[str, Any]) -> tuple[str, str | None]:
        cand = Path(raw_lora_path).expanduser()
        resolved_cand = (cand if cand.is_absolute() else (profiles_dir / cand)).resolve()
        if resolved_cand in lora_lookup_by_src:
            rel = lora_lookup_by_src[resolved_cand]
            return rel, PurePosixPath(rel).parts[-2]

        actor_short = actor_label.split(".")[-1].casefold()
        if actor_short in lora_lookup_by_name:
            rel = lora_lookup_by_name[actor_short]
            return rel, PurePosixPath(rel).parts[-2]

        trigger = profile_dict.get("trigger") or profile_dict.get("lora_trigger")
        if isinstance(trigger, str) and trigger.strip():
            trig_match = lora_lookup_by_trigger.get(trigger.strip())
            if trig_match is not None:
                return trig_match, PurePosixPath(trig_match).parts[-2]

        base_match = lora_lookup_by_basename.get(cand.name)
        if base_match is not None:
            return base_match, PurePosixPath(base_match).parts[-2]

        raise ValueError(
            f"Profile {actor_label!r} lora_path {raw_lora_path!r} could not be matched to any packaged LoRA"
        )

    def _style_path(raw: Any, label: str) -> str:
        path = Path(_require_non_empty_str(raw, label)).expanduser()
        match = lora_lookup_by_src.get((profiles_dir / path).resolve())
        if match is None:
            match = lora_lookup_by_basename.get(path.name)
        if match is None:
            raise ValueError(f"{label} {raw!r} could not be matched to any packaged LoRA")
        return match

    for actor_label, profile_dict in _iter_profile_actor_dicts(loaded):
        if profile_dict.get("style_lora_path") is not None:
            profile_dict["style_lora_path"] = _style_path(
                profile_dict["style_lora_path"], f"{actor_label}.style_lora_path"
            )
        if "lora_path" in profile_dict and profile_dict["lora_path"] is not None:
            raw_lp = _require_non_empty_str(profile_dict["lora_path"], f"{actor_label}.lora_path")
            matched_rel, matched_name = _match_lora_rel(raw_lp, actor_label, profile_dict)
            profile_dict["lora_path"] = matched_rel
            if matched_name is not None and matched_name in lora_defaults:
                defaults = lora_defaults[matched_name]
                if "lora_scale" not in profile_dict and defaults.get("scale") is not None:
                    profile_dict["lora_scale"] = defaults["scale"]
                if (
                    "trigger" not in profile_dict
                    and "lora_trigger" not in profile_dict
                    and defaults.get("trigger") is not None
                ):
                    profile_dict["trigger"] = defaults["trigger"]

    if style_lora_rel is not None:
        existing_style = loaded.get("style_lora")
        if existing_style is None:
            loaded["style_lora"] = {
                "path": style_lora_rel,
                "scale": 1.0 if style_lora_scale is None else style_lora_scale,
            }
        elif isinstance(existing_style, dict):
            existing_style["path"] = style_lora_rel
            if style_lora_scale is not None:
                existing_style["scale"] = style_lora_scale
        else:
            raise ValueError("profiles.style_lora must be a mapping when present")
    elif "style_lora" in loaded and loaded["style_lora"] is not None:
        existing_style = loaded["style_lora"]
        if not isinstance(existing_style, dict):
            raise ValueError("profiles.style_lora must be a mapping when present")
        existing_style["path"] = _style_path(existing_style.get("path"), "profiles.style_lora.path")

    _scan_profiles_for_forbidden_paths(loaded, "render_profiles")
    return loaded


def package_assets(
    manifest_spec: Mapping[str, Any],
    out_dir: Path,
    *,
    base_dir: Path | None = None,
) -> dict[str, Any]:
    """Package heroes, LoRAs, style LoRA, and rewritten render_profiles.json into a portable bundle."""
    spec = _require_mapping(manifest_spec, "manifest")
    _reject_unknown_keys(spec, _ALLOWED_SPEC_KEYS, "manifest")
    if "schema_version" in spec and spec["schema_version"] is not None:
        ver = _require_non_bool_int(spec["schema_version"], "manifest.schema_version", minimum=1)
        if ver != SCHEMA_VERSION:
            raise ValueError(f"Unsupported manifest.schema_version: {ver}")

    resolved_base = (base_dir or Path.cwd()).expanduser().resolve()
    resolved_out = Path(out_dir).expanduser().resolve()
    if resolved_out.exists() and not resolved_out.is_dir():
        raise ValueError(f"Output path exists and is not a directory: {resolved_out}")
    resolved_out.parent.mkdir(parents=True, exist_ok=True)

    source_git_sha = (
        _require_non_empty_str(spec["source_git_sha"], "manifest.source_git_sha")
        if spec.get("source_git_sha") is not None
        else None
    )
    base_model = (
        _require_non_empty_str(spec["base_model"], "manifest.base_model")
        if spec.get("base_model") is not None
        else None
    )

    model_revisions: dict[str, dict[str, Any]] | None = None
    if spec.get("model_revisions") is not None:
        raw_mr = _require_mapping(spec["model_revisions"], "manifest.model_revisions")
        model_revisions = {}
        for mr_key, mr_val in raw_mr.items():
            clean_key = _require_safe_segment(mr_key, "manifest.model_revisions key")
            mr_entry = _require_mapping(mr_val, f"manifest.model_revisions[{clean_key!r}]")
            _reject_unknown_keys(
                mr_entry, _ALLOWED_MODEL_REVISION_KEYS, f"manifest.model_revisions[{clean_key!r}]"
            )
            cleaned_mr: dict[str, Any] = {
                "base_model_id": _require_non_empty_str(
                    mr_entry.get("base_model_id"),
                    f"manifest.model_revisions[{clean_key!r}].base_model_id",
                )
            }
            for opt_k in ("revision", "quant"):
                if mr_entry.get(opt_k) is not None:
                    cleaned_mr[opt_k] = _require_non_empty_str(
                        mr_entry[opt_k],
                        f"manifest.model_revisions[{clean_key!r}].{opt_k}",
                    )
            if mr_entry.get("sha256") is not None:
                sha_str = _require_non_empty_str(
                    mr_entry["sha256"],
                    f"manifest.model_revisions[{clean_key!r}].sha256",
                ).lower()
                if not _SHA256_HEX_RE.match(sha_str):
                    raise ValueError(
                        f"manifest.model_revisions[{clean_key!r}].sha256 must be 64 lowercase hex chars"
                    )
                cleaned_mr["sha256"] = sha_str
            model_revisions[clean_key] = cleaned_mr

    env_meta: dict[str, Any] | None = None
    env_files_to_copy: list[tuple[str, Path]] = []
    if spec.get("environment") is not None:
        raw_env = _require_mapping(spec["environment"], "manifest.environment")
        _reject_unknown_keys(raw_env, _ALLOWED_ENVIRONMENT_KEYS, "manifest.environment")
        env_meta = {}
        for opt_k in ("blender_version", "mflux_version", "python_version"):
            if raw_env.get(opt_k) is not None:
                env_meta[opt_k] = _require_non_empty_str(
                    raw_env[opt_k], f"manifest.environment.{opt_k}"
                )
        raw_env_files = raw_env.get("files")
        if raw_env_files is not None:
            if (
                isinstance(raw_env_files, (str, bytes))
                or not isinstance(raw_env_files, Sequence)
            ):
                raise ValueError("manifest.environment.files must be a list of file paths")
            env_rel_list: list[str] = []
            seen_env_names: set[str] = set()
            for idx, raw_ef in enumerate(raw_env_files):
                ef_src = _resolve_source_file(
                    raw_ef, resolved_base, f"manifest.environment.files[{idx}]"
                )
                folded_name = ef_src.name.casefold()
                if folded_name in seen_env_names:
                    raise ValueError(f"Duplicate filename in manifest.environment.files: {ef_src.name!r}")
                seen_env_names.add(folded_name)
                env_files_to_copy.append((ef_src.name, ef_src))
                env_rel_list.append(f"Environment/{ef_src.name}")
            env_meta["files"] = env_rel_list

    if "profiles" not in spec or spec["profiles"] is None:
        raise ValueError("manifest.profiles is required")

    raw_heroes = spec.get("heroes") or {}
    heroes_map = _require_mapping(raw_heroes, "manifest.heroes")
    raw_loras = spec.get("loras") or {}
    loras_map = _require_mapping(raw_loras, "manifest.loras")
    raw_style_lora = spec.get("style_lora")

    with tempfile.TemporaryDirectory(
        dir=resolved_out.parent, prefix=f".{resolved_out.name}.staging."
    ) as tmp_stage:
        stage_root = Path(tmp_stage) / "bundle"
        stage_root.mkdir(parents=True, exist_ok=True)

        # 1. Package Heroes -> Models/MPFB/<HeroName>/...
        seen_heroes: set[str] = set()
        for raw_hero_name, raw_hero_entry in heroes_map.items():
            hero_name = _require_safe_segment(raw_hero_name, "manifest.heroes key")
            folded_hero = hero_name.casefold()
            if folded_hero in seen_heroes:
                raise ValueError(f"Duplicate hero name in manifest.heroes: {hero_name!r}")
            seen_heroes.add(folded_hero)

            hero_entry = _require_mapping(raw_hero_entry, f"manifest.heroes[{hero_name!r}]")
            _reject_unknown_keys(hero_entry, _ALLOWED_HERO_KEYS, f"manifest.heroes[{hero_name!r}]")
            hero_dir = stage_root / "Models" / "MPFB" / hero_name

            blend_src = _resolve_source_file(
                hero_entry.get("blend"), resolved_base, f"manifest.heroes[{hero_name!r}].blend"
            )
            _copy_regular_file(blend_src, hero_dir / blend_src.name)

            if hero_entry.get("spec") is not None:
                spec_src = _resolve_source_file(
                    hero_entry["spec"], resolved_base, f"manifest.heroes[{hero_name!r}].spec"
                )
                _copy_regular_file(spec_src, hero_dir / spec_src.name)

            if hero_entry.get("turnarounds") is not None:
                turnarounds = hero_entry["turnarounds"]
                if isinstance(turnarounds, (str, bytes)) or not isinstance(turnarounds, Sequence):
                    raise ValueError(
                        f"manifest.heroes[{hero_name!r}].turnarounds must be a sequence of paths"
                    )
                for idx, raw_turn in enumerate(turnarounds):
                    turn_src = _resolve_source_file(
                        raw_turn,
                        resolved_base,
                        f"manifest.heroes[{hero_name!r}].turnarounds[{idx}]",
                    )
                    _copy_regular_file(turn_src, hero_dir / "turnarounds" / turn_src.name)

        # 2. Package LoRAs & optional style_lora -> Models/LoRAs/<LoraName>/...
        seen_lora_names: set[str] = set()
        lora_lookup_by_src: dict[Path, str] = {}
        lora_lookup_by_name: dict[str, str] = {}
        lora_lookup_by_trigger: dict[str, str | None] = {}
        lora_lookup_by_basename: dict[str, str | None] = {}
        lora_defaults: dict[str, dict[str, Any]] = {}

        def _register_lora_lookup(src: Path, lora_name: str, rel_from_chars: str, trigger: str | None) -> None:
            lora_lookup_by_src[src] = rel_from_chars
            lora_lookup_by_name[lora_name.casefold()] = rel_from_chars
            if trigger is not None:
                if trigger in lora_lookup_by_trigger:
                    lora_lookup_by_trigger[trigger] = None
                else:
                    lora_lookup_by_trigger[trigger] = rel_from_chars
            if src.name in lora_lookup_by_basename:
                lora_lookup_by_basename[src.name] = None
            else:
                lora_lookup_by_basename[src.name] = rel_from_chars

        for raw_lora_name, raw_lora_entry in loras_map.items():
            lora_name = _require_safe_segment(raw_lora_name, "manifest.loras key")
            folded_lora = lora_name.casefold()
            if folded_lora in seen_lora_names:
                raise ValueError(f"Duplicate LoRA name in manifest.loras: {lora_name!r}")
            seen_lora_names.add(folded_lora)

            lora_entry = _require_mapping(raw_lora_entry, f"manifest.loras[{lora_name!r}]")
            _reject_unknown_keys(lora_entry, _ALLOWED_LORA_KEYS, f"manifest.loras[{lora_name!r}]")
            lora_dir = stage_root / "Models" / "LoRAs" / lora_name

            lora_src = _resolve_source_file(
                lora_entry.get("path"), resolved_base, f"manifest.loras[{lora_name!r}].path"
            )
            _copy_regular_file(lora_src, lora_dir / lora_src.name)

            if lora_entry.get("spec") is not None:
                lora_spec_src = _resolve_source_file(
                    lora_entry["spec"], resolved_base, f"manifest.loras[{lora_name!r}].spec"
                )
                _copy_regular_file(lora_spec_src, lora_dir / lora_spec_src.name)

            trigger = (
                _require_non_empty_str(
                    lora_entry["trigger"], f"manifest.loras[{lora_name!r}].trigger"
                )
                if lora_entry.get("trigger") is not None
                else None
            )
            scale = (
                _require_positive_float(
                    lora_entry["scale"], f"manifest.loras[{lora_name!r}].scale"
                )
                if lora_entry.get("scale") is not None
                else None
            )
            rel_from_chars = f"../Models/LoRAs/{lora_name}/{lora_src.name}"
            _register_lora_lookup(lora_src, lora_name, rel_from_chars, trigger)
            lora_defaults[lora_name] = {"trigger": trigger, "scale": scale}

        style_lora_rel: str | None = None
        style_lora_scale: float | None = None
        if raw_style_lora is not None:
            style_obj = _require_mapping(raw_style_lora, "manifest.style_lora")
            _reject_unknown_keys(style_obj, _ALLOWED_STYLE_LORA_KEYS, "manifest.style_lora")
            style_name = _require_safe_segment(style_obj.get("name"), "manifest.style_lora.name")
            if style_name.casefold() in seen_lora_names:
                raise ValueError(
                    f"manifest.style_lora.name {style_name!r} collides with manifest.loras"
                )
            seen_lora_names.add(style_name.casefold())
            style_dir = stage_root / "Models" / "LoRAs" / style_name
            style_src = _resolve_source_file(
                style_obj.get("path"), resolved_base, "manifest.style_lora.path"
            )
            _copy_regular_file(style_src, style_dir / style_src.name)
            if style_obj.get("spec") is not None:
                style_spec_src = _resolve_source_file(
                    style_obj["spec"], resolved_base, "manifest.style_lora.spec"
                )
                _copy_regular_file(style_spec_src, style_dir / style_spec_src.name)
            if style_obj.get("scale") is not None:
                style_lora_scale = _require_positive_float(
                    style_obj["scale"], "manifest.style_lora.scale"
                )
            style_lora_rel = f"../Models/LoRAs/{style_name}/{style_src.name}"
            _register_lora_lookup(style_src, style_name, style_lora_rel, None)

        # 3. Rewrite and write Characters/render_profiles.json
        rewritten_profiles = _rewrite_profiles(
            spec["profiles"],
            profiles_base_dir=resolved_base,
            lora_lookup_by_src=lora_lookup_by_src,
            lora_lookup_by_name=lora_lookup_by_name,
            lora_lookup_by_trigger=lora_lookup_by_trigger,
            lora_lookup_by_basename=lora_lookup_by_basename,
            lora_defaults=lora_defaults,
            style_lora_rel=style_lora_rel,
            style_lora_scale=style_lora_scale,
        )
        profiles_target = stage_root / "Characters" / "render_profiles.json"
        _atomic_write_text(profiles_target, json.dumps(rewritten_profiles, indent=2) + "\n")

        # 3b. Package optional environment lockfiles/specs -> Environment/<filename>
        for env_name, env_src in env_files_to_copy:
            _copy_regular_file(env_src, stage_root / "Environment" / env_name)

        # 4. Build checkpoint_manifest.json from every staged file
        file_entries: list[dict[str, Any]] = []
        for path in sorted(stage_root.rglob("*")):
            if not path.is_file():
                continue
            rel = path.relative_to(stage_root).as_posix()
            file_entries.append(
                {
                    "relpath": rel,
                    "sha256": _sha256_file(path),
                    "bytes": path.stat().st_size,
                }
            )
        file_entries.sort(key=lambda item: item["relpath"])

        checkpoint_manifest: dict[str, Any] = {
            "schema_version": SCHEMA_VERSION,
            "created_at": datetime.now(timezone.utc).isoformat(),
            "source_git_sha": source_git_sha,
            "base_model": base_model,
            "files": file_entries,
        }
        if model_revisions is not None:
            checkpoint_manifest["model_revisions"] = model_revisions
        if env_meta is not None:
            checkpoint_manifest["environment"] = env_meta
        _atomic_write_text(
            stage_root / "checkpoint_manifest.json",
            json.dumps(checkpoint_manifest, indent=2) + "\n",
        )

        # Verify staged bundle before swapping into out_dir
        verify_bundle(stage_root)

        # Atomically place staged bundle into resolved_out
        if resolved_out.exists():
            if any(resolved_out.iterdir()):
                backup_dir = Path(tmp_stage) / "old_bundle"
                os.replace(resolved_out, backup_dir)
            else:
                resolved_out.rmdir()
        os.replace(stage_root, resolved_out)

    return checkpoint_manifest


def verify_bundle(bundle_dir: Path) -> dict[str, Any]:
    """Verify checkpoint_manifest.json hashes/sizes and portable relative paths in render_profiles.json."""
    raw_dir = Path(bundle_dir).expanduser()
    if raw_dir.is_symlink():
        raise ValueError(f"Bundle directory must not be a symlink: {raw_dir}")
    bundle_root = raw_dir.resolve()
    if not bundle_root.is_dir():
        raise ValueError(f"Bundle directory does not exist: {bundle_root}")

    manifest_path = bundle_root / "checkpoint_manifest.json"
    if manifest_path.is_symlink() or not manifest_path.is_file():
        raise ValueError(f"Missing checkpoint_manifest.json in {bundle_root}")
    try:
        manifest_raw = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ValueError(f"{manifest_path}: {exc}") from exc

    manifest = _require_mapping(manifest_raw, str(manifest_path))
    schema_version = _require_non_bool_int(
        manifest.get("schema_version"), "checkpoint_manifest.schema_version", minimum=1
    )
    if schema_version != SCHEMA_VERSION:
        raise ValueError(f"Unsupported checkpoint_manifest.schema_version: {schema_version}")

    raw_files = manifest.get("files")
    if isinstance(raw_files, (str, bytes)) or not isinstance(raw_files, Sequence) or not raw_files:
        raise ValueError("checkpoint_manifest.files must be a non-empty list")

    verified_relpaths: set[str] = set()
    for idx, raw_entry in enumerate(raw_files):
        label = f"checkpoint_manifest.files[{idx}]"
        entry = _require_mapping(raw_entry, label)
        rel_posix = _validate_bundle_relpath(entry.get("relpath"), f"{label}.relpath")
        rel_str = rel_posix.as_posix()
        if rel_str in verified_relpaths:
            raise ValueError(f"Duplicate relpath in checkpoint_manifest.files: {rel_str!r}")
        verified_relpaths.add(rel_str)

        expected_sha = _require_non_empty_str(entry.get("sha256"), f"{label}.sha256").lower()
        if not _SHA256_HEX_RE.match(expected_sha):
            raise ValueError(f"{label}.sha256 is not a valid 64-char hex digest: {expected_sha!r}")
        expected_bytes = _require_non_bool_int(entry.get("bytes"), f"{label}.bytes", minimum=0)

        target = _check_no_symlink_components(bundle_root, rel_posix)
        if not target.is_file():
            raise ValueError(f"Missing packaged asset {rel_str!r} in {bundle_root}")
        actual_bytes = target.stat().st_size
        if actual_bytes != expected_bytes:
            raise ValueError(
                f"Byte size mismatch for {rel_str!r}: expected {expected_bytes}, got {actual_bytes}"
            )
        actual_sha = _sha256_file(target)
        if actual_sha != expected_sha:
            raise ValueError(
                f"SHA-256 mismatch for {rel_str!r}: expected {expected_sha}, got {actual_sha}"
            )

    profiles_rel = "Characters/render_profiles.json"
    if profiles_rel not in verified_relpaths:
        raise ValueError(f"checkpoint_manifest.files must include {profiles_rel!r}")

    profiles_path = bundle_root / profiles_rel
    try:
        profiles_obj = json.loads(profiles_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ValueError(f"{profiles_path}: {exc}") from exc
    if not isinstance(profiles_obj, Mapping):
        raise ValueError(f"{profiles_path} must be a JSON object")

    _scan_profiles_for_forbidden_paths(profiles_obj, profiles_rel)

    if "style_lora" in profiles_obj and profiles_obj["style_lora"] is not None:
        style_obj = _require_mapping(profiles_obj["style_lora"], f"{profiles_rel}.style_lora")
        _validate_characters_relative_asset(
            style_obj.get("path"),
            bundle_root=bundle_root,
            manifest_relpaths=verified_relpaths,
            label=f"{profiles_rel}.style_lora.path",
        )

    for actor_label, profile_dict in _iter_profile_actor_dicts(dict(profiles_obj)):
        for key in ("lora_path", "style_lora_path"):
            if profile_dict.get(key) is not None:
                _validate_characters_relative_asset(
                    profile_dict[key],
                    bundle_root=bundle_root,
                    manifest_relpaths=verified_relpaths,
                    label=f"{profiles_rel}.{actor_label}.{key}",
                )

    if "model_revisions" in manifest and manifest["model_revisions"] is not None:
        raw_mr = _require_mapping(manifest["model_revisions"], "checkpoint_manifest.model_revisions")
        for mr_key, mr_val in raw_mr.items():
            mr_entry = _require_mapping(mr_val, f"checkpoint_manifest.model_revisions[{mr_key!r}]")
            _require_non_empty_str(
                mr_entry.get("base_model_id"),
                f"checkpoint_manifest.model_revisions[{mr_key!r}].base_model_id",
            )
            if mr_entry.get("sha256") is not None:
                sha_str = _require_non_empty_str(
                    mr_entry["sha256"],
                    f"checkpoint_manifest.model_revisions[{mr_key!r}].sha256",
                ).lower()
                if not _SHA256_HEX_RE.match(sha_str):
                    raise ValueError(
                        f"checkpoint_manifest.model_revisions[{mr_key!r}].sha256 is not a valid 64-char hex digest"
                    )

    if "environment" in manifest and manifest["environment"] is not None:
        raw_env = _require_mapping(manifest["environment"], "checkpoint_manifest.environment")
        raw_env_files = raw_env.get("files")
        if raw_env_files is not None:
            if isinstance(raw_env_files, (str, bytes)) or not isinstance(raw_env_files, Sequence):
                raise ValueError("checkpoint_manifest.environment.files must be a list")
            for idx, rel in enumerate(raw_env_files):
                env_posix = _validate_bundle_relpath(rel, f"checkpoint_manifest.environment.files[{idx}]")
                env_str = env_posix.as_posix()
                if env_str not in verified_relpaths:
                    raise ValueError(
                        f"checkpoint_manifest.environment.files[{idx}] {env_str!r} is missing from checkpoint_manifest.files"
                    )

    result: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "bundle_dir": str(bundle_root),
        "verified_files": len(verified_relpaths),
        "source_git_sha": manifest.get("source_git_sha"),
        "base_model": manifest.get("base_model"),
    }
    if "model_revisions" in manifest and manifest["model_revisions"] is not None:
        result["model_revisions"] = manifest["model_revisions"]
    if "environment" in manifest and manifest["environment"] is not None:
        result["environment"] = manifest["environment"]
    return result


def cli(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, default=None, help="Input checkpoint spec JSON")
    parser.add_argument("--out", type=Path, default=None, help="Output bundle directory")
    parser.add_argument("--verify", type=Path, default=None, help="Verify an existing checkpoint bundle")
    args = parser.parse_args(argv)

    if args.verify is not None:
        if args.manifest is not None or args.out is not None:
            raise ValueError("--verify cannot be combined with --manifest or --out")
        result = verify_bundle(args.verify)
        print(json.dumps(result, indent=2))
        return 0

    if args.manifest is None or args.out is None:
        raise ValueError("Provide --manifest <spec.json> --out <bundle_dir>, or --verify <bundle_dir>")

    manifest_path = args.manifest.expanduser().resolve()
    try:
        manifest_raw = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ValueError(f"{manifest_path}: {exc}") from exc
    if not isinstance(manifest_raw, Mapping):
        raise ValueError(f"{manifest_path} must be a JSON object")

    manifest_out = package_assets(
        manifest_raw,
        args.out,
        base_dir=manifest_path.parent,
    )
    print(json.dumps(manifest_out, indent=2))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(cli())
    except (ValueError, OSError) as exc:
        sys.exit(f"checkpoint_assets: {exc}")
