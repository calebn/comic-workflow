"""Unattended multi-seed comic panel tournament runner, invariant scorer, and benchmark tracker."""
from __future__ import annotations

import argparse
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
import json
import math
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
from typing import Any

try:
    from . import ink_panel
except ImportError:
    import ink_panel

DEFAULT_SEEDS: tuple[int, ...] = (42, 101, 202)
BENCHMARK_COLUMNS: tuple[str, ...] = (
    "ts",
    "panel_id",
    "git_sha",
    "model_tag",
    "seeds_run",
    "winning_seed",
    "pass_on_shot_1",
    "pass_within_n_seeds",
    "human_intervention_needed",
    "best_score",
    "failed_invariants",
)
INK_PANEL_PATH = Path(__file__).resolve().with_name("ink_panel.py")
_SENSITIVE_ENV_VARS = frozenset({"HF_TOKEN", "HUGGING_FACE_HUB_TOKEN"})
_CREDENTIAL_PREFIXES = ("COMIC_ASSET_", "AWS_")
_INT_TOKEN_RE = re.compile(r"^[+-]?\d+$")
_TSV_UNSAFE_RE = re.compile(r"[\t\r\n\x00]+")


@dataclass(frozen=True)
class InvariantCheck:
    id: str
    category: str
    description: str
    expected: Any
    critical: bool = True
    actor: str | None = None


@dataclass(frozen=True)
class CandidateJudgment:
    seed: int
    image_path: Path
    passed_critical: bool
    score: float
    critical_passed: int
    critical_total: int
    checks: dict[str, bool]
    failed_critical: tuple[str, ...]
    failed_non_critical: tuple[str, ...]
    notes: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "seed": self.seed,
            "image_path": str(self.image_path),
            "passed_critical": self.passed_critical,
            "score": self.score,
            "critical_passed": self.critical_passed,
            "critical_total": self.critical_total,
            "checks": dict(self.checks),
            "failed_critical": list(self.failed_critical),
            "failed_non_critical": list(self.failed_non_critical),
            "notes": self.notes,
        }


@dataclass(frozen=True)
class TournamentResult:
    panel_id: str
    seeds_run: tuple[int, ...]
    winning_seed: int | None
    winner_path: Path | None
    pass_on_shot_1: bool
    pass_within_n_seeds: bool
    human_intervention_needed: bool
    best_score: float
    failed_invariants: tuple[str, ...]
    candidates: tuple[CandidateJudgment, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "panel_id": self.panel_id,
            "seeds_run": list(self.seeds_run),
            "winning_seed": self.winning_seed,
            "winner_path": str(self.winner_path) if self.winner_path is not None else None,
            "pass_on_shot_1": self.pass_on_shot_1,
            "pass_within_n_seeds": self.pass_within_n_seeds,
            "human_intervention_needed": self.human_intervention_needed,
            "best_score": self.best_score,
            "failed_invariants": list(self.failed_invariants),
            "candidates": [candidate.to_dict() for candidate in self.candidates],
        }


def _sanitized_child_env(env: Mapping[str, str]) -> dict[str, str]:
    return {
        key: value
        for key, value in env.items()
        if key not in _SENSITIVE_ENV_VARS and not key.startswith(_CREDENTIAL_PREFIXES)
    }


def _require_non_empty_str(value: Any, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{label} must be a non-empty string")
    return value.strip()


def _require_non_bool_int(value: Any, label: str, *, minimum: int = 0) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < minimum:
        raise ValueError(f"{label} must be an integer >= {minimum}")
    return value


def _require_finite_float(
    value: Any,
    label: str,
    *,
    minimum: float | None = None,
    maximum: float | None = None,
) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{label} must be a finite number")
    number = float(value)
    if not math.isfinite(number):
        raise ValueError(f"{label} must be a finite number")
    if minimum is not None and number < minimum:
        raise ValueError(f"{label} must be >= {minimum}")
    if maximum is not None and number > maximum:
        raise ValueError(f"{label} must be <= {maximum}")
    return number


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
    if not src.is_file():
        raise ValueError(f"Source file does not exist: {src}")
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp_path: Path | None = None
    try:
        with src.open("rb") as src_handle, tempfile.NamedTemporaryFile(
            mode="wb",
            dir=target.parent,
            prefix=f".{target.name}.",
            suffix=".tmp",
            delete=False,
        ) as dst_handle:
            tmp_path = Path(dst_handle.name)
            shutil.copyfileobj(src_handle, dst_handle)
            dst_handle.flush()
            os.fsync(dst_handle.fileno())
        os.replace(tmp_path, target)
    except Exception:
        if tmp_path is not None:
            tmp_path.unlink(missing_ok=True)
        raise
    return target


def _load_json_mapping(path: Path, label: str) -> dict[str, Any]:
    resolved = path.expanduser().resolve()
    try:
        raw = json.loads(resolved.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ValueError(f"{resolved}: {exc}") from exc
    if not isinstance(raw, dict):
        raise ValueError(f"{label} ({resolved}) must be a JSON object")
    return raw


def _clone_json_like(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {key: _clone_json_like(val) for key, val in value.items()}
    if isinstance(value, list):
        return [_clone_json_like(item) for item in value]
    if isinstance(value, tuple):
        return [_clone_json_like(item) for item in value]
    return value


def parse_seeds(raw: str | Sequence[int] = DEFAULT_SEEDS) -> tuple[int, ...]:
    """Parse and validate a non-empty, distinct sequence of non-negative integer seeds."""
    parsed: list[int] = []
    seen: set[int] = set()
    if isinstance(raw, str):
        tokens = raw.split(",")
        if not raw.strip():
            raise ValueError("seeds must not be empty")
        for idx, token in enumerate(tokens):
            cleaned = token.strip()
            if not cleaned or not _INT_TOKEN_RE.fullmatch(cleaned):
                raise ValueError(f"seeds[{idx}] must be a non-negative integer, got {token!r}")
            seed = int(cleaned, 10)
            if seed < 0:
                raise ValueError(f"seeds[{idx}] must be >= 0, got {seed}")
            if seed in seen:
                raise ValueError(f"Duplicate seed: {seed}")
            seen.add(seed)
            parsed.append(seed)
    elif isinstance(raw, (bytes, bytearray)) or not isinstance(raw, Sequence):
        raise ValueError("seeds must be a comma-separated string or sequence of integers")
    else:
        for idx, item in enumerate(raw):
            seed = _require_non_bool_int(item, f"seeds[{idx}]", minimum=0)
            if seed in seen:
                raise ValueError(f"Duplicate seed: {seed}")
            seen.add(seed)
            parsed.append(seed)

    if not parsed:
        raise ValueError("seeds must not be empty")
    return tuple(parsed)


def load_invariants(raw: Mapping[str, Any]) -> tuple[str, tuple[InvariantCheck, ...]]:
    """Validate and parse an invariants.json mapping emitted by compile_panel_spec.py."""
    if not isinstance(raw, Mapping):
        raise ValueError("invariants must be a mapping")
    schema_version = raw.get("schema_version")
    if isinstance(schema_version, bool) or schema_version != 1:
        raise ValueError(f"invariants.schema_version must be 1, got {schema_version!r}")
    panel_id = _require_non_empty_str(raw.get("panel_id"), "invariants.panel_id")

    raw_checks = raw.get("checks")
    if isinstance(raw_checks, (str, bytes, bytearray)) or not isinstance(raw_checks, Sequence):
        raise ValueError("invariants.checks must be a non-empty sequence")
    if len(raw_checks) == 0:
        raise ValueError("invariants.checks must not be empty")

    checks: list[InvariantCheck] = []
    seen_ids: set[str] = set()
    for idx, entry in enumerate(raw_checks):
        label = f"invariants.checks[{idx}]"
        if not isinstance(entry, Mapping):
            raise ValueError(f"{label} must be a mapping")
        check_id = _require_non_empty_str(entry.get("id"), f"{label}.id")
        if check_id in seen_ids:
            raise ValueError(f"Duplicate invariant check id: {check_id!r}")
        seen_ids.add(check_id)
        category = _require_non_empty_str(entry.get("category"), f"{label}.category")
        description = _require_non_empty_str(entry.get("description"), f"{label}.description")
        if "expected" not in entry or entry["expected"] is None:
            raise ValueError(f"{label}.expected is required")
        raw_critical = entry.get("critical", True)
        if not isinstance(raw_critical, bool):
            raise ValueError(f"{label}.critical must be a boolean")
        raw_actor = entry.get("actor")
        actor = _require_non_empty_str(raw_actor, f"{label}.actor") if raw_actor is not None else None
        checks.append(
            InvariantCheck(
                id=check_id,
                category=category,
                description=description,
                expected=entry["expected"],
                critical=raw_critical,
                actor=actor,
            )
        )
    return panel_id, tuple(checks)


def build_seed_specs(
    base_spec: Mapping[str, Any],
    seeds: Sequence[int],
) -> list[tuple[int, dict[str, Any]]]:
    """Deep-copy base_spec per seed with deterministic pass1, actor, and prop seeds."""
    if not isinstance(base_spec, Mapping):
        raise ValueError("base_spec must be a mapping")
    if not isinstance(base_spec.get("pass1"), Mapping):
        raise ValueError("base_spec.pass1 must be a mapping")
    raw_actors = base_spec.get("actors")
    if raw_actors is not None:
        if isinstance(raw_actors, (str, bytes, bytearray)) or not isinstance(raw_actors, Sequence):
            raise ValueError("base_spec.actors must be a sequence")
        for idx, actor in enumerate(raw_actors):
            if not isinstance(actor, Mapping):
                raise ValueError(f"base_spec.actors[{idx}] must be a mapping")
    raw_props = base_spec.get("props")
    if raw_props is not None:
        if isinstance(raw_props, (str, bytes, bytearray)) or not isinstance(raw_props, Sequence):
            raise ValueError("base_spec.props must be a sequence")
        for idx, prop in enumerate(raw_props):
            if not isinstance(prop, Mapping):
                raise ValueError(f"base_spec.props[{idx}] must be a mapping")

    validated_seeds = parse_seeds(seeds)
    results: list[tuple[int, dict[str, Any]]] = []
    for seed in validated_seeds:
        spec_copy: dict[str, Any] = _clone_json_like(base_spec)
        spec_copy["pass1"]["seed"] = seed
        actors_list = spec_copy.get("actors")
        if isinstance(actors_list, list):
            for idx, actor_entry in enumerate(actors_list):
                actor_entry["seed"] = seed + idx
        props_list = spec_copy.get("props")
        if isinstance(props_list, list):
            for idx, prop_entry in enumerate(props_list):
                prop_entry["seed"] = seed + 100 + idx
        results.append((seed, spec_copy))
    return results


def score_candidate(
    seed: int,
    image_path: Path,
    invariants: Sequence[InvariantCheck],
    observations: Mapping[str, Any],
) -> CandidateJudgment:
    """Score one candidate image against invariant checks from structured boolean observations."""
    clean_seed = _require_non_bool_int(seed, "seed", minimum=0)
    if isinstance(invariants, (str, bytes, bytearray)) or not isinstance(invariants, Sequence):
        raise ValueError("invariants must be a sequence of InvariantCheck")
    if len(invariants) == 0:
        raise ValueError("invariants must not be empty")
    for idx, inv in enumerate(invariants):
        if not isinstance(inv, InvariantCheck):
            raise ValueError(f"invariants[{idx}] must be an InvariantCheck")
    if not isinstance(observations, Mapping):
        raise ValueError("observations must be a mapping")
    raw_checks = observations.get("checks")
    if not isinstance(raw_checks, Mapping):
        raise ValueError("observations.checks must be a mapping")

    raw_notes = observations.get("notes", "")
    if raw_notes is None:
        notes = ""
    elif isinstance(raw_notes, str):
        notes = raw_notes.strip()
    else:
        raise ValueError("observations.notes must be a string")

    checks: dict[str, bool] = {}
    failed_critical: list[str] = []
    failed_non_critical: list[str] = []
    critical_total = 0
    critical_passed = 0

    for inv in invariants:
        raw_val = raw_checks.get(inv.id)
        passed = isinstance(raw_val, bool) and raw_val
        checks[inv.id] = passed
        if inv.critical:
            critical_total += 1
            if passed:
                critical_passed += 1
            else:
                failed_critical.append(inv.id)
        elif not passed:
            failed_non_critical.append(inv.id)

    passed_count = sum(1 for value in checks.values() if value)
    score = round(passed_count / len(invariants), 4)
    return CandidateJudgment(
        seed=clean_seed,
        image_path=Path(image_path),
        passed_critical=len(failed_critical) == 0,
        score=score,
        critical_passed=critical_passed,
        critical_total=critical_total,
        checks=checks,
        failed_critical=tuple(failed_critical),
        failed_non_critical=tuple(failed_non_critical),
        notes=notes,
    )


def select_winner(
    panel_id: str,
    candidates: Sequence[CandidateJudgment],
    *,
    primary_seed: int | None = None,
) -> TournamentResult:
    """Select deterministic tournament winner from scored seed candidates."""
    clean_panel_id = _require_non_empty_str(panel_id, "panel_id")
    if isinstance(candidates, (str, bytes, bytearray)) or not isinstance(candidates, Sequence):
        raise ValueError("candidates must be a non-empty sequence of CandidateJudgment")
    if len(candidates) == 0:
        raise ValueError("candidates must not be empty")

    seen_seeds: set[int] = set()
    by_seed: dict[int, CandidateJudgment] = {}
    for idx, candidate in enumerate(candidates):
        if not isinstance(candidate, CandidateJudgment):
            raise ValueError(f"candidates[{idx}] must be a CandidateJudgment")
        if candidate.seed in seen_seeds:
            raise ValueError(f"Duplicate candidate seed: {candidate.seed}")
        seen_seeds.add(candidate.seed)
        by_seed[candidate.seed] = candidate

    if primary_seed is not None:
        clean_primary = _require_non_bool_int(primary_seed, "primary_seed", minimum=0)
        if clean_primary not in by_seed:
            raise ValueError(f"primary_seed {clean_primary} not found in candidates")
        shot_1 = by_seed[clean_primary]
    else:
        shot_1 = candidates[0]

    pass_on_shot_1 = shot_1.passed_critical
    seeds_run = tuple(candidate.seed for candidate in candidates)
    passing = [candidate for candidate in candidates if candidate.passed_critical]

    if passing:
        winner = max(
            enumerate(passing),
            key=lambda item: (item[1].score, -item[0]),
        )[1]
        return TournamentResult(
            panel_id=clean_panel_id,
            seeds_run=seeds_run,
            winning_seed=winner.seed,
            winner_path=winner.image_path,
            pass_on_shot_1=pass_on_shot_1,
            pass_within_n_seeds=True,
            human_intervention_needed=False,
            best_score=winner.score,
            failed_invariants=winner.failed_non_critical,
            candidates=tuple(candidates),
        )

    top_candidate = max(
        enumerate(candidates),
        key=lambda item: (item[1].score, -item[0]),
    )[1]
    return TournamentResult(
        panel_id=clean_panel_id,
        seeds_run=seeds_run,
        winning_seed=None,
        winner_path=None,
        pass_on_shot_1=pass_on_shot_1,
        pass_within_n_seeds=False,
        human_intervention_needed=True,
        best_score=top_candidate.score,
        failed_invariants=top_candidate.failed_critical,
        candidates=tuple(candidates),
    )


def _sanitize_tsv_field(value: str) -> str:
    return _TSV_UNSAFE_RE.sub(" ", value).strip()


def _parse_tsv_bool(raw: str, column: str, row_num: int) -> bool:
    cleaned = raw.strip().casefold()
    if cleaned == "true":
        return True
    if cleaned == "false":
        return False
    raise ValueError(f"Row {row_num} column {column!r} must be 'true' or 'false', got {raw!r}")


def append_benchmark_tsv(
    tsv_path: Path,
    result: TournamentResult,
    *,
    git_sha: str = "unknown",
    model_tag: str = "default",
    ts: str | None = None,
) -> Path:
    """Append one tournament result row to the Golden Benchmark TSV atomically."""
    if not isinstance(result, TournamentResult):
        raise ValueError("result must be a TournamentResult")
    clean_panel = _sanitize_tsv_field(_require_non_empty_str(result.panel_id, "result.panel_id"))
    clean_sha = _sanitize_tsv_field(_require_non_empty_str(git_sha, "git_sha"))
    clean_tag = _sanitize_tsv_field(_require_non_empty_str(model_tag, "model_tag"))
    if not clean_panel or not clean_sha or not clean_tag:
        raise ValueError("panel_id, git_sha, and model_tag must remain non-empty after sanitization")
    if ts is not None:
        clean_ts = _sanitize_tsv_field(_require_non_empty_str(ts, "ts"))
    else:
        clean_ts = datetime.now(timezone.utc).isoformat()
    best_score = _require_finite_float(result.best_score, "result.best_score", minimum=0.0, maximum=1.0)

    target = Path(tsv_path)
    expected_header = "\t".join(BENCHMARK_COLUMNS)
    if target.exists():
        existing = target.read_text(encoding="utf-8")
        lines = existing.splitlines()
        if not lines or lines[0] != expected_header:
            raise ValueError(
                f"Benchmark TSV header mismatch in {target}: expected {list(BENCHMARK_COLUMNS)}"
            )
        prefix = existing if existing.endswith("\n") else existing + "\n"
    else:
        prefix = expected_header + "\n"

    row_values = (
        clean_ts,
        clean_panel,
        clean_sha,
        clean_tag,
        ",".join(str(seed) for seed in result.seeds_run),
        str(result.winning_seed) if result.winning_seed is not None else "",
        "true" if result.pass_on_shot_1 else "false",
        "true" if result.pass_within_n_seeds else "false",
        "true" if result.human_intervention_needed else "false",
        f"{best_score:.4f}",
        ",".join(_sanitize_tsv_field(item) for item in result.failed_invariants if _sanitize_tsv_field(item)),
    )
    row_line = "\t".join(row_values) + "\n"
    return _atomic_write_text(target, prefix + row_line)


def summarize_benchmark_tsv(tsv_path: Path) -> dict[str, Any]:
    """Compute pass rates, mean score, and invariant failure counts from a Golden Benchmark TSV."""
    target = Path(tsv_path)
    if not target.is_file():
        raise ValueError(f"Benchmark TSV file does not exist: {target}")
    raw_lines = target.read_text(encoding="utf-8").splitlines()
    if not raw_lines:
        raise ValueError(f"Benchmark TSV file is empty: {target}")
    header = raw_lines[0].split("\t")
    if tuple(header) != BENCHMARK_COLUMNS:
        raise ValueError(
            f"Benchmark TSV header mismatch in {target}: expected {list(BENCHMARK_COLUMNS)}, got {header}"
        )

    col_idx = {name: idx for idx, name in enumerate(BENCHMARK_COLUMNS)}
    total_panels = 0
    pass_on_shot_1_count = 0
    pass_within_n_seeds_count = 0
    human_intervention_count = 0
    score_sum = 0.0
    failure_counts: dict[str, int] = {}

    for row_offset, line in enumerate(raw_lines[1:], start=2):
        fields = line.split("\t")
        if len(fields) != len(BENCHMARK_COLUMNS):
            raise ValueError(
                f"Row {row_offset} in {target} has {len(fields)} columns, expected {len(BENCHMARK_COLUMNS)}"
            )
        total_panels += 1
        if _parse_tsv_bool(fields[col_idx["pass_on_shot_1"]], "pass_on_shot_1", row_offset):
            pass_on_shot_1_count += 1
        if _parse_tsv_bool(fields[col_idx["pass_within_n_seeds"]], "pass_within_n_seeds", row_offset):
            pass_within_n_seeds_count += 1
        if _parse_tsv_bool(
            fields[col_idx["human_intervention_needed"]], "human_intervention_needed", row_offset
        ):
            human_intervention_count += 1
        raw_score = fields[col_idx["best_score"]].strip()
        try:
            parsed_score = float(raw_score)
        except ValueError as exc:
            raise ValueError(
                f"Row {row_offset} column 'best_score' must be numeric, got {raw_score!r}"
            ) from exc
        score_sum += _require_finite_float(
            parsed_score, f"row {row_offset} best_score", minimum=0.0, maximum=1.0
        )
        raw_failures = fields[col_idx["failed_invariants"]].strip()
        if raw_failures:
            for item in raw_failures.split(","):
                inv_id = item.strip()
                if inv_id:
                    failure_counts[inv_id] = failure_counts.get(inv_id, 0) + 1

    if total_panels == 0:
        return {
            "total_panels": 0,
            "pass_on_shot_1_count": 0,
            "pass_on_shot_1_rate": 0.0,
            "pass_within_n_seeds_count": 0,
            "pass_within_n_seeds_rate": 0.0,
            "human_intervention_count": 0,
            "human_intervention_rate": 0.0,
            "mean_best_score": 0.0,
            "invariant_failure_counts": {},
        }

    sorted_failures = dict(
        sorted(failure_counts.items(), key=lambda pair: (-pair[1], pair[0]))
    )
    return {
        "total_panels": total_panels,
        "pass_on_shot_1_count": pass_on_shot_1_count,
        "pass_on_shot_1_rate": round(pass_on_shot_1_count / total_panels, 4),
        "pass_within_n_seeds_count": pass_within_n_seeds_count,
        "pass_within_n_seeds_rate": round(pass_within_n_seeds_count / total_panels, 4),
        "human_intervention_count": human_intervention_count,
        "human_intervention_rate": round(human_intervention_count / total_panels, 4),
        "mean_best_score": round(score_sum / total_panels, 4),
        "invariant_failure_counts": sorted_failures,
    }


def _normalize_spec_paths_for_seed_copy(
    raw_spec: Mapping[str, Any],
    parsed_spec: ink_panel.PanelInkSpec,
) -> dict[str, Any]:
    normalized: dict[str, Any] = _clone_json_like(raw_spec)
    if parsed_spec.passes_manifest is not None:
        normalized["passes_manifest"] = str(parsed_spec.passes_manifest)
    else:
        normalized["lit"] = str(parsed_spec.lit)
        normalized["lineart"] = str(parsed_spec.lineart)
        normalized["masks"] = {name: str(path) for name, path in parsed_spec.masks.items()}
    if parsed_spec.prop_masks and normalized.get("prop_masks") is not None:
        normalized["prop_masks"] = {
            name: str(path) for name, path in parsed_spec.prop_masks.items()
        }
    if parsed_spec.style_lora is not None and isinstance(normalized.get("style_lora"), dict):
        normalized["style_lora"]["path"] = str(parsed_spec.style_lora.path)
    raw_actors = normalized.get("actors")
    if isinstance(raw_actors, list):
        for actor_obj, actor_dict in zip(parsed_spec.actors, raw_actors):
            if actor_obj.style_lora_path is not None:
                actor_dict["style_lora_path"] = str(actor_obj.style_lora_path)
            if actor_obj.character_lora is not None and isinstance(
                actor_dict.get("character_lora"), dict
            ):
                actor_dict["character_lora"]["path"] = str(actor_obj.character_lora.path)
    raw_props = normalized.get("props")
    if isinstance(raw_props, list):
        for prop_obj, prop_dict in zip(parsed_spec.props, raw_props):
            if prop_obj.character_lora is not None and isinstance(
                prop_dict.get("character_lora"), dict
            ):
                prop_dict["character_lora"]["path"] = str(prop_obj.character_lora.path)
    return normalized


def _validate_judge_argv(judge_argv: Sequence[str]) -> list[str]:
    if isinstance(judge_argv, (str, bytes, bytearray)) or not isinstance(judge_argv, Sequence):
        raise ValueError("judge_argv must be a non-empty sequence of command arguments")
    cleaned = [_require_non_empty_str(arg, f"judge_argv[{idx}]") for idx, arg in enumerate(judge_argv)]
    if not cleaned:
        raise ValueError("judge_argv must not be empty")
    return cleaned


def run_tournament(
    spec_path: Path,
    invariants_path: Path,
    out_dir: Path,
    *,
    seeds: Sequence[int] | str = DEFAULT_SEEDS,
    mflux_python: Path | None = None,
    judge_argv: Sequence[str] | None = None,
    judgments_dir: Path | None = None,
    benchmark_tsv: Path | None = None,
    git_sha: str = "unknown",
    model_tag: str = "default",
    dry_run: bool = False,
    skip_render: bool = False,
) -> TournamentResult | dict[str, Any]:
    """Run multi-seed panel rendering, structured invariant scoring, winner selection, and TSV logging."""
    resolved_spec = Path(spec_path).expanduser().resolve()
    resolved_invariants = Path(invariants_path).expanduser().resolve()
    resolved_out = Path(out_dir).expanduser().resolve()

    parsed_spec = ink_panel.load_spec_file(resolved_spec)
    raw_spec = _load_json_mapping(resolved_spec, "spec")
    raw_invariants = _load_json_mapping(resolved_invariants, "invariants")
    panel_id, invariants = load_invariants(raw_invariants)
    parsed_seeds = parse_seeds(seeds)

    normalized_base = _normalize_spec_paths_for_seed_copy(raw_spec, parsed_spec)
    seed_specs = build_seed_specs(normalized_base, parsed_seeds)

    if not dry_run:
        if judgments_dir is not None and judge_argv is not None:
            raise ValueError("Provide either judgments_dir or judge_argv, not both")
        if judgments_dir is None and judge_argv is None:
            raise ValueError("Provide either judgments_dir or judge_argv when dry_run is False")

    clean_judge_argv = _validate_judge_argv(judge_argv) if judge_argv is not None else None
    resolved_judgments_dir = (
        Path(judgments_dir).expanduser().resolve() if judgments_dir is not None else None
    )
    resolved_mflux_python = (
        Path(os.path.abspath(str(Path(mflux_python).expanduser())))
        if mflux_python is not None
        else None
    )

    resolved_out.mkdir(parents=True, exist_ok=True)
    seed_spec_paths: dict[int, Path] = {}
    for seed, spec_dict in seed_specs:
        seed_dir = resolved_out / f"seed_{seed}"
        seed_dir.mkdir(parents=True, exist_ok=True)
        seed_spec_path = seed_dir / "spec.json"
        _atomic_write_text(seed_spec_path, json.dumps(spec_dict, indent=2) + "\n")
        seed_spec_paths[seed] = seed_spec_path

    if dry_run:
        return {
            "schema_version": 1,
            "dry_run": True,
            "panel_id": panel_id,
            "spec_path": str(resolved_spec),
            "invariants_path": str(resolved_invariants),
            "out_dir": str(resolved_out),
            "seeds": list(parsed_seeds),
            "seed_specs": {str(seed): str(path) for seed, path in seed_spec_paths.items()},
            "checks_count": len(invariants),
            "critical_checks_count": sum(1 for check in invariants if check.critical),
        }

    child_env = _sanitized_child_env(os.environ)
    candidates: list[CandidateJudgment] = []

    for seed in parsed_seeds:
        seed_dir = resolved_out / f"seed_{seed}"
        img_path = seed_dir / "final_composite.png"
        if not skip_render and not img_path.is_file():
            cmd = [
                sys.executable,
                "-B",
                str(INK_PANEL_PATH),
                "--spec",
                str(seed_spec_paths[seed]),
                "--out",
                str(seed_dir),
            ]
            if resolved_mflux_python is not None:
                cmd.extend(["--mflux-python", str(resolved_mflux_python)])
            subprocess.run(
                cmd,
                env=child_env,
                capture_output=True,
                text=True,
                check=True,
            )
        if not img_path.is_file():
            raise ValueError(f"Missing rendered composite for seed {seed}: {img_path}")

        if resolved_judgments_dir is not None:
            judgment_path = resolved_judgments_dir / f"seed_{seed}.json"
        else:
            assert clean_judge_argv is not None
            judgment_path = seed_dir / "judgment.json"
            judgment_path.unlink(missing_ok=True)
            judge_cmd = [
                *clean_judge_argv,
                "--image",
                str(img_path),
                "--invariants",
                str(resolved_invariants),
                "--out",
                str(judgment_path),
            ]
            subprocess.run(
                judge_cmd,
                env=child_env,
                capture_output=True,
                text=True,
                check=True,
            )
            if not judgment_path.is_file():
                raise ValueError(f"Judge command did not produce judgment file: {judgment_path}")

        observations = _load_json_mapping(judgment_path, f"seed_{seed} judgment")
        candidates.append(score_candidate(seed, img_path, invariants, observations))

    result = select_winner(panel_id, candidates, primary_seed=parsed_seeds[0])

    winner_file = resolved_out / "winner.png"
    if result.winner_path is not None:
        _atomic_copy_file(result.winner_path, winner_file)
    else:
        winner_file.unlink(missing_ok=True)

    receipt_payload: dict[str, Any] = {
        "schema_version": 1,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "spec_path": str(resolved_spec),
        "invariants_path": str(resolved_invariants),
        "out_dir": str(resolved_out),
        "git_sha": git_sha,
        "model_tag": model_tag,
        **result.to_dict(),
    }
    _atomic_write_text(
        resolved_out / "tournament_receipt.json",
        json.dumps(receipt_payload, indent=2) + "\n",
    )

    if benchmark_tsv is not None:
        append_benchmark_tsv(
            benchmark_tsv,
            result,
            git_sha=git_sha,
            model_tag=model_tag,
        )

    return result


def cli(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--spec", type=Path, default=None, help="Compiled panel_ink.json path")
    parser.add_argument("--invariants", type=Path, default=None, help="Compiled invariants.json path")
    parser.add_argument("--out", type=Path, default=None, help="Tournament output directory")
    parser.add_argument(
        "--seeds",
        default="42,101,202",
        help="Comma-separated distinct non-negative integer seeds (default: 42,101,202)",
    )
    parser.add_argument("--mflux-python", type=Path, default=None, help="Optional mflux Python interpreter")
    parser.add_argument("--judgments-dir", type=Path, default=None, help="Directory with seed_<N>.json judgments")
    parser.add_argument("--judge-cmd", default=None, help="Pluggable judge executable + args (parsed with shlex.split)")
    parser.add_argument("--benchmark-tsv", type=Path, default=None, help="Append result to Golden Benchmark TSV")
    parser.add_argument("--git-sha", default="unknown", help="Git SHA recorded in tournament receipt and TSV")
    parser.add_argument("--model-tag", default="default", help="Model/LoRA tag recorded in tournament receipt and TSV")
    parser.add_argument("--dry-run", action="store_true", help="Write per-seed specs and return plan without rendering")
    parser.add_argument("--skip-render", action="store_true", help="Skip ink_panel.py and score existing seed composites")
    parser.add_argument("--summarize-tsv", type=Path, default=None, help="Summarize a Golden Benchmark TSV and exit")
    parser.add_argument(
        "--min-pass-rate",
        type=float,
        default=None,
        help="Optional minimum pass_within_n_seeds_rate threshold with --summarize-tsv (exits 2 if below)",
    )
    args = parser.parse_args(argv)

    if args.summarize_tsv is not None:
        summary = summarize_benchmark_tsv(args.summarize_tsv)
        if args.min_pass_rate is not None:
            threshold = _require_finite_float(
                args.min_pass_rate, "--min-pass-rate", minimum=0.0, maximum=1.0
            )
            print(json.dumps(summary, indent=2))
            if summary["pass_within_n_seeds_rate"] < threshold:
                return 2
            return 0
        print(json.dumps(summary, indent=2))
        return 0

    if args.min_pass_rate is not None:
        parser.error("--min-pass-rate requires --summarize-tsv")
    if args.spec is None or args.invariants is None or args.out is None:
        parser.error("--spec, --invariants, and --out are required unless --summarize-tsv is set")

    judge_argv: list[str] | None = None
    if args.judge_cmd is not None:
        judge_argv = shlex.split(args.judge_cmd)
        if not judge_argv:
            raise ValueError("--judge-cmd must not be empty")

    outcome = run_tournament(
        spec_path=args.spec,
        invariants_path=args.invariants,
        out_dir=args.out,
        seeds=args.seeds,
        mflux_python=args.mflux_python,
        judge_argv=judge_argv,
        judgments_dir=args.judgments_dir,
        benchmark_tsv=args.benchmark_tsv,
        git_sha=args.git_sha,
        model_tag=args.model_tag,
        dry_run=args.dry_run,
        skip_render=args.skip_render,
    )
    payload = outcome if isinstance(outcome, dict) else outcome.to_dict()
    print(json.dumps(payload, indent=2))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(cli())
    except subprocess.CalledProcessError as exc:
        detail = (exc.stderr or exc.stdout or str(exc)).strip()
        sys.exit(f"panel_tournament: {detail}")
    except (ValueError, OSError, KeyError, TypeError) as exc:
        sys.exit(f"panel_tournament: {exc}")
