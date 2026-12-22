"""Portable, idempotent Apple Silicon MLX (mflux) runtime manager.

Note on 8-bit quantization and LoRA inference:
``bake_lora`` MUST remain ``false`` (always pass ``--no-bake-lora`` at
inference). Baking LoRA deltas directly into 8-bit quantized weights truncates
approximately 44% of the LoRA updates.
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass
from datetime import datetime, timezone
import fcntl
import json
import math
import os
from pathlib import Path
import platform
import re
import shutil
import subprocess
import sys
import tempfile
from typing import Any, Iterable, Mapping

STUDIO = Path(__file__).resolve().parents[1]
REQUIRED_BINS = ("mflux-train", "mflux-generate-z-image-turbo")
_SAFE_PKG_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9._-]*[A-Za-z0-9])?$")
_SAFE_VERSION_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._+-]*$")
_HF_REPO_RE = re.compile(r"^[A-Za-z0-9._-]+/[A-Za-z0-9._-]+$")
_CREDENTIAL_PREFIXES = ("COMIC_ASSET_", "AWS_")


def _sanitized_child_env(env: Mapping[str, str]) -> dict[str, str]:
    return {
        k: v
        for k, v in env.items()
        if k != "HF_TOKEN" and not k.startswith(_CREDENTIAL_PREFIXES)
    }


def _require_dict(value: Any, label: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ValueError(f"{label} must be an object")
    return value


def _require_non_empty_str(value: Any, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{label} must be a non-empty string")
    return value


def _require_non_bool_int(value: Any, label: str, *, minimum: int = 1) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < minimum:
        raise ValueError(f"{label} must be an integer >= {minimum}")
    return value


def _require_non_bool_number(value: Any, label: str, *, minimum: float = 0.0) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{label} must be a finite number >= {minimum}")
    number = float(value)
    if not math.isfinite(number) or number < minimum:
        raise ValueError(f"{label} must be a finite number >= {minimum}")
    return number


def _require_safe_segment(value: str, label: str) -> str:
    if not isinstance(value, str) or not value:
        raise ValueError(f"{label} must be a non-empty string")
    if "/" in value or "\\" in value or "\x00" in value or value in {".", ".."} or ".." in value:
        raise ValueError(f"{label} must be a single safe path segment: {value!r}")
    return value


def _parse_version_tuple(version_str: str, label: str = "version") -> tuple[int, ...]:
    _require_non_empty_str(version_str, label)
    parts = version_str.strip().split(".")
    if not parts or any(not p.isdigit() for p in parts):
        raise ValueError(f"{label} must be dot-separated integers: {version_str!r}")
    return tuple(int(p) for p in parts)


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


@dataclass(frozen=True)
class BlockRangeSpec:
    start: int
    end: int

    def __post_init__(self) -> None:
        _require_non_bool_int(self.start, "blocks.start", minimum=0)
        _require_non_bool_int(self.end, "blocks.end", minimum=1)
        if self.end <= self.start:
            raise ValueError(f"blocks.end ({self.end}) must be > blocks.start ({self.start})")

    def to_dict(self) -> dict[str, int]:
        return {"start": self.start, "end": self.end}


@dataclass(frozen=True)
class LoraTargetSpec:
    module_path: str
    blocks: BlockRangeSpec
    rank: int
    alpha: float

    def __post_init__(self) -> None:
        _require_non_empty_str(self.module_path, "lora_target.module_path")
        if not isinstance(self.blocks, BlockRangeSpec):
            raise ValueError("lora_target.blocks must be a BlockRangeSpec")
        _require_non_bool_int(self.rank, "lora_target.rank", minimum=1)
        alpha_val = _require_non_bool_number(self.alpha, "lora_target.alpha", minimum=0.0)
        if alpha_val <= 0.0:
            raise ValueError("lora_target.alpha must be > 0")

    def to_dict(self, *, rank: int | None = None, alpha: float | None = None) -> dict[str, Any]:
        resolved_rank = self.rank if rank is None else _require_non_bool_int(rank, "rank", minimum=1)
        resolved_alpha = (
            self.alpha if alpha is None else _require_non_bool_number(alpha, "alpha", minimum=0.0)
        )
        if resolved_alpha <= 0.0:
            raise ValueError("alpha must be > 0")
        return {
            "module_path": self.module_path,
            "blocks": self.blocks.to_dict(),
            "rank": resolved_rank,
            "alpha": resolved_alpha,
        }


@dataclass(frozen=True)
class DefaultModelSpec:
    id: str
    model: str
    repo: str
    license: str
    quantize: int | None
    guidance: float
    default_steps: int
    bake_lora: bool
    bake_lora_note: str = ""

    def __post_init__(self) -> None:
        _require_non_empty_str(self.id, "default_model.id")
        _require_non_empty_str(self.model, "default_model.model")
        if not isinstance(self.repo, str) or not _HF_REPO_RE.fullmatch(self.repo) or ".." in self.repo:
            raise ValueError(f"default_model.repo must be 'org/model': {self.repo!r}")
        _require_non_empty_str(self.license, "default_model.license")
        if self.quantize is not None:
            _require_non_bool_int(self.quantize, "default_model.quantize", minimum=1)
        _require_non_bool_number(self.guidance, "default_model.guidance", minimum=0.0)
        _require_non_bool_int(self.default_steps, "default_model.default_steps", minimum=1)
        if not isinstance(self.bake_lora, bool) or self.bake_lora:
            raise ValueError(
                "default_model.bake_lora must be false (--no-bake-lora): "
                "baking LoRAs into 8-bit quantized weights truncates ~44% of LoRA updates"
            )
        if not isinstance(self.bake_lora_note, str):
            raise ValueError("default_model.bake_lora_note must be a string")


@dataclass(frozen=True)
class MfluxManifest:
    schema_version: int
    python_min: str
    venv_packages: dict[str, str]
    default_model: DefaultModelSpec
    default_lora_targets: tuple[LoraTargetSpec, ...]

    def __post_init__(self) -> None:
        if _require_non_bool_int(self.schema_version, "schema_version", minimum=1) != 1:
            raise ValueError(f"Unsupported mflux manifest schema_version: {self.schema_version}")
        _parse_version_tuple(self.python_min, "python_min")
        if not isinstance(self.venv_packages, dict) or not self.venv_packages:
            raise ValueError("venv_packages must be a non-empty mapping")
        for pkg, version in self.venv_packages.items():
            if not isinstance(pkg, str) or not _SAFE_PKG_RE.fullmatch(pkg):
                raise ValueError(f"Invalid package name in venv_packages: {pkg!r}")
            if not isinstance(version, str) or not _SAFE_VERSION_RE.fullmatch(version):
                raise ValueError(f"Invalid pinned version for {pkg!r}: {version!r}")
        if not isinstance(self.default_model, DefaultModelSpec):
            raise ValueError("default_model must be a DefaultModelSpec")
        if not isinstance(self.default_lora_targets, tuple) or not self.default_lora_targets:
            raise ValueError("default_lora_targets must be a non-empty tuple")
        for target in self.default_lora_targets:
            if not isinstance(target, LoraTargetSpec):
                raise ValueError("default_lora_targets entries must be LoraTargetSpec")

    def package_specs(self) -> tuple[str, ...]:
        return tuple(f"{pkg}=={ver}" for pkg, ver in self.venv_packages.items())

    def lora_targets_dicts(
        self, *, rank: int | None = None, alpha: float | None = None
    ) -> list[dict[str, Any]]:
        return [target.to_dict(rank=rank, alpha=alpha) for target in self.default_lora_targets]


def manifest_path(studio: Path = STUDIO) -> Path:
    candidate = studio / "runtime/mflux.json"
    if candidate.is_file():
        return candidate
    return Path(__file__).resolve().with_name("mflux.json")


def load_manifest(path: Path | None = None) -> MfluxManifest:
    resolved = manifest_path() if path is None else Path(path)
    try:
        raw = json.loads(resolved.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ValueError(f"{resolved}: {exc}") from exc

    data = _require_dict(raw, str(resolved))
    packages_raw = _require_dict(data.get("venv_packages"), "venv_packages")
    model_raw = _require_dict(data.get("default_model"), "default_model")
    targets_raw = data.get("default_lora_targets")
    if not isinstance(targets_raw, list):
        raise ValueError("default_lora_targets must be a list")

    default_model = DefaultModelSpec(
        id=model_raw.get("id", ""),
        model=model_raw.get("model", ""),
        repo=model_raw.get("repo", ""),
        license=model_raw.get("license", ""),
        quantize=model_raw.get("quantize"),
        guidance=model_raw.get("guidance", -1),
        default_steps=model_raw.get("default_steps", 0),
        bake_lora=model_raw.get("bake_lora", True),
        bake_lora_note=model_raw.get("bake_lora_note", ""),
    )

    targets: list[LoraTargetSpec] = []
    for idx, item in enumerate(targets_raw):
        entry = _require_dict(item, f"default_lora_targets[{idx}]")
        blocks_raw = _require_dict(entry.get("blocks"), f"default_lora_targets[{idx}].blocks")
        blocks = BlockRangeSpec(
            start=blocks_raw.get("start", -1),
            end=blocks_raw.get("end", -1),
        )
        targets.append(
            LoraTargetSpec(
                module_path=entry.get("module_path", ""),
                blocks=blocks,
                rank=entry.get("rank", 0),
                alpha=entry.get("alpha", -1),
            )
        )

    return MfluxManifest(
        schema_version=data.get("schema_version", 0),
        python_min=data.get("python_min", ""),
        venv_packages=dict(packages_raw),
        default_model=default_model,
        default_lora_targets=tuple(targets),
    )


def mflux_root(
    root: Path | None = None,
    env: Mapping[str, str] | None = None,
) -> Path:
    if root is not None:
        return Path(root).expanduser().resolve()
    environ = os.environ if env is None else env
    override = environ.get("COMIC_MFLUX_HOME", "").strip()
    if override:
        return Path(override).expanduser().resolve()
    return (Path.home() / ".cache/comic-workflow/mflux").resolve()


def huggingface_hub_cache(env: Mapping[str, str] | None = None) -> Path:
    environ = os.environ if env is None else env
    hub_override = environ.get("HF_HUB_CACHE", "").strip()
    if hub_override:
        return Path(hub_override).expanduser().resolve()
    hf_home = environ.get("HF_HOME", "").strip()
    if hf_home:
        return (Path(hf_home).expanduser() / "hub").resolve()
    return (Path.home() / ".cache/huggingface/hub").resolve()


def hf_model_cache_status(
    repo: str,
    env: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    if not isinstance(repo, str) or not _HF_REPO_RE.fullmatch(repo) or ".." in repo:
        raise ValueError(f"Invalid HuggingFace repo id: {repo!r}")
    hub_dir = huggingface_hub_cache(env=env)
    model_dir = hub_dir / f"models--{repo.replace('/', '--')}"
    snapshots_dir = model_dir / "snapshots"
    snapshots: list[str] = []
    if snapshots_dir.is_dir():
        for entry in sorted(snapshots_dir.iterdir()):
            if entry.is_dir() and any(entry.iterdir()):
                snapshots.append(entry.name)
    return {
        "repo": repo,
        "cache_dir": str(model_dir),
        "present": bool(snapshots),
        "snapshots": snapshots,
    }


def platform_info() -> dict[str, Any]:
    machine = platform.machine().lower()
    system = platform.system().lower()
    return {
        "system": system,
        "platform": sys.platform,
        "machine": machine,
        "mlx_supported": sys.platform == "darwin" and machine in {"arm64", "aarch64"},
    }


def require_apple_silicon() -> dict[str, Any]:
    info = platform_info()
    if not info["mlx_supported"]:
        raise ValueError(
            "MLX GPU runtime requires macOS Apple Silicon (darwin arm64); "
            f"got {info['platform']} {info['machine']}"
        )
    return info


def find_uv(
    system_candidates: tuple[Path, ...] = (
        Path("/usr/local/bin/uv"),
        Path("/opt/homebrew/bin/uv"),
    ),
) -> str | None:
    candidates: list[str | Path | None] = [
        shutil.which("uv"),
        *system_candidates,
        Path.home() / ".local/bin/uv",
    ]
    for candidate in candidates:
        if not candidate:
            continue
        path = Path(candidate)
        if path.is_file() and os.access(path, os.X_OK):
            return str(path)
    return None


def _find_python_for_min(python_min: str) -> str:
    min_tuple = _parse_version_tuple(python_min, "python_min")
    candidates: list[str] = [sys.executable]
    for name in ("python3.13", "python3.12", "python3.14", "python3"):
        found = shutil.which(name)
        if found and found not in candidates:
            candidates.append(found)

    for candidate in candidates:
        if not candidate:
            continue
        result = subprocess.run(
            [candidate, "-I", "-B", "-c", "import sys; print('.'.join(map(str, sys.version_info[:3])))"],
            capture_output=True,
            text=True,
            check=False,
        )
        if result.returncode != 0:
            continue
        try:
            found_tuple = _parse_version_tuple(result.stdout.strip())
        except ValueError:
            continue
        if found_tuple >= min_tuple:
            return candidate
    raise ValueError(f"Python >= {python_min} is required to create the mflux runtime venv")


def _is_within(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root)
        return True
    except ValueError:
        return False


def _version_meets_min(version_str: str | None, python_min: str) -> bool:
    if not version_str:
        return False
    try:
        return _parse_version_tuple(version_str) >= _parse_version_tuple(python_min, "python_min")
    except ValueError:
        return False


def resolve_mflux_bin(
    name: str,
    root: Path | None = None,
    env: Mapping[str, str] | None = None,
) -> Path:
    safe_name = _require_safe_segment(name, "binary name")
    root_dir = mflux_root(root=root, env=env).resolve()
    bin_dir = root_dir / "venv/bin"
    if not bin_dir.is_dir():
        raise ValueError(
            f"mflux binary {safe_name!r} not found (missing {bin_dir}). "
            "Run 'python3 runtime/mflux.py install' first."
        )
    bin_dir_resolved = bin_dir.resolve()
    if not _is_within(bin_dir_resolved, root_dir):
        raise ValueError(f"mflux venv/bin escapes runtime root {root_dir}: {bin_dir_resolved}")

    bin_path = bin_dir / safe_name
    if not bin_path.is_file() or not os.access(bin_path, os.X_OK):
        raise ValueError(
            f"mflux binary {safe_name!r} not found or not executable at {bin_path}. "
            "Run 'python3 runtime/mflux.py install' first."
        )
    is_python = safe_name == "python" or safe_name.startswith("python3")
    if not is_python and not _is_within(bin_path.resolve(), bin_dir_resolved):
        raise ValueError(
            f"mflux binary {safe_name!r} escapes venv/bin via symlink: {bin_path.resolve()}"
        )
    return bin_path


def _probe_venv_packages(python_bin: Path, packages: Iterable[str]) -> dict[str, Any]:
    if not python_bin.is_file() or not os.access(python_bin, os.X_OK):
        return {"python_version": None, "packages": {pkg: None for pkg in packages}}
    pkg_list = list(packages)
    probe_code = (
        "import importlib.metadata as md, json, platform, sys; "
        f"pkgs = {pkg_list!r}; "
        "versions = {};\n"
        "for p in pkgs:\n"
        "    try:\n"
        "        versions[p] = md.version(p)\n"
        "    except md.PackageNotFoundError:\n"
        "        versions[p] = None\n"
        "print(json.dumps({'python_version': platform.python_version(), 'packages': versions}))"
    )
    result = subprocess.run(
        [str(python_bin), "-I", "-B", "-c", probe_code],
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        return {"python_version": None, "packages": {pkg: None for pkg in pkg_list}}
    try:
        parsed = json.loads(result.stdout)
        return {
            "python_version": parsed.get("python_version"),
            "packages": dict(parsed.get("packages") or {}),
        }
    except (ValueError, TypeError):
        return {"python_version": None, "packages": {pkg: None for pkg in pkg_list}}


def _bins_status(root_dir: Path) -> dict[str, dict[str, Any]]:
    result: dict[str, dict[str, Any]] = {}
    for name in REQUIRED_BINS:
        path = root_dir / "venv/bin" / name
        result[name] = {
            "path": str(path),
            "present": path.is_file() and os.access(path, os.X_OK),
        }
    return result


def install(
    root: Path | None = None,
    *,
    manifest_file: Path | None = None,
    force: bool = False,
    env: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    plat = require_apple_silicon()
    manifest = load_manifest(manifest_file)
    root_dir = mflux_root(root=root, env=env)
    root_dir.mkdir(parents=True, exist_ok=True)
    lock_file_path = root_dir / ".mflux.lock"
    venv_dir = root_dir / "venv"
    python_bin = venv_dir / "bin/python"
    receipt_path = root_dir / "install-receipt.json"
    child_env = _sanitized_child_env(os.environ if env is None else env)

    with lock_file_path.open("a+", encoding="utf-8") as lock_file:
        fcntl.flock(lock_file, fcntl.LOCK_EX)

        probed = _probe_venv_packages(python_bin, manifest.venv_packages.keys())
        bins = _bins_status(root_dir)
        py_ok = _version_meets_min(probed["python_version"], manifest.python_min)

        already_installed = (
            not force
            and py_ok
            and probed["packages"] == manifest.venv_packages
            and all(entry["present"] for entry in bins.values())
        )

        installer = "existing"
        if not already_installed:
            uv_bin = find_uv()
            should_recreate = force or (
                (venv_dir.exists() or venv_dir.is_symlink()) and not py_ok
            )
            if should_recreate:
                if venv_dir.is_symlink():
                    venv_dir.unlink()
                elif venv_dir.exists():
                    shutil.rmtree(venv_dir)
            if uv_bin is not None:
                installer = "uv"
                if not python_bin.is_file():
                    subprocess.run(
                        [uv_bin, "venv", "--python", f">={manifest.python_min}", str(venv_dir)],
                        env=child_env,
                        check=True,
                    )
                subprocess.run(
                    [uv_bin, "pip", "install", "--python", str(python_bin), *manifest.package_specs()],
                    env=child_env,
                    check=True,
                )
            else:
                installer = "venv+pip"
                py_exec = _find_python_for_min(manifest.python_min)
                if not python_bin.is_file():
                    subprocess.run([py_exec, "-m", "venv", str(venv_dir)], env=child_env, check=True)
                subprocess.run(
                    [str(python_bin), "-m", "pip", "install", "--upgrade", *manifest.package_specs()],
                    env=child_env,
                    check=True,
                )

            probed = _probe_venv_packages(python_bin, manifest.venv_packages.keys())
            bins = _bins_status(root_dir)
            py_ok = _version_meets_min(probed["python_version"], manifest.python_min)

        if not py_ok:
            raise ValueError(
                f"Installed venv Python {probed['python_version']!r} does not meet python_min {manifest.python_min!r}"
            )
        for pkg, expected in manifest.venv_packages.items():
            actual = probed["packages"].get(pkg)
            if actual != expected:
                raise ValueError(
                    f"Installed package {pkg!r} version {actual!r} does not match pinned {expected!r}"
                )
        for name, entry in bins.items():
            if not entry["present"]:
                raise ValueError(f"Expected binary {name!r} missing after install: {entry['path']}")

        receipt = {
            "schema_version": 1,
            "installed_at": datetime.now(timezone.utc).isoformat(),
            "installer": installer,
            "root": str(root_dir),
            "venv": str(venv_dir),
            "python": str(python_bin),
            "python_version": probed["python_version"],
            "platform": plat,
            "packages": dict(probed["packages"]),
            "default_model": manifest.default_model.id,
            "bins": {name: entry["path"] for name, entry in bins.items()},
        }
        _atomic_write_text(receipt_path, json.dumps(receipt, indent=2) + "\n")
        return receipt


def status(
    root: Path | None = None,
    *,
    manifest_file: Path | None = None,
    env: Mapping[str, str] | None = None,
) -> tuple[bool, dict[str, Any]]:
    manifest = load_manifest(manifest_file)
    root_dir = mflux_root(root=root, env=env)
    venv_dir = root_dir / "venv"
    python_bin = venv_dir / "bin/python"
    receipt_path = root_dir / "install-receipt.json"
    plat = platform_info()

    venv_exists = python_bin.is_file()
    probed = _probe_venv_packages(python_bin, manifest.venv_packages.keys())
    installed_versions = probed["packages"]
    py_ok = _version_meets_min(probed["python_version"], manifest.python_min)
    packages_ready = venv_exists and installed_versions == manifest.venv_packages

    bins = _bins_status(root_dir)
    bins_ready = all(entry["present"] for entry in bins.values())
    hf_cache = hf_model_cache_status(manifest.default_model.repo, env=env)
    runtime_ready = plat["mlx_supported"] and venv_exists and py_ok and packages_ready and bins_ready

    report = {
        "ready": runtime_ready,
        "runtime_ready": runtime_ready,
        "packages_ready": packages_ready,
        "bins_ready": bins_ready,
        "python_ok": py_ok,
        "platform": plat,
        "root": str(root_dir),
        "venv": str(venv_dir),
        "venv_exists": venv_exists,
        "python": str(python_bin),
        "python_version": probed["python_version"],
        "python_min": manifest.python_min,
        "expected_versions": dict(manifest.venv_packages),
        "installed_versions": installed_versions,
        "bins": bins,
        "receipt_path": str(receipt_path),
        "receipt_present": receipt_path.is_file(),
        "default_model": {
            "id": manifest.default_model.id,
            "model": manifest.default_model.model,
            "repo": manifest.default_model.repo,
            "bake_lora": manifest.default_model.bake_lora,
        },
        "hf_cache": hf_cache,
    }
    return runtime_ready, report


def smoke(
    root: Path | None = None,
    *,
    manifest_file: Path | None = None,
    env: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    plat = require_apple_silicon()
    manifest = load_manifest(manifest_file)
    root_dir = mflux_root(root=root, env=env)
    python_bin = root_dir / "venv/bin/python"
    if not python_bin.is_file() or not os.access(python_bin, os.X_OK):
        raise ValueError(
            f"mflux runtime is not installed at {root_dir}. Run 'python3 runtime/mflux.py install' first."
        )

    pkg_list = list(manifest.venv_packages.keys())
    probe = (
        "import importlib.metadata as md, json, mflux, mlx.core as mx, PIL.Image;\n"
        "metal_ok = bool(mx.metal.is_available());\n"
        "info = mx.device_info() if hasattr(mx, 'device_info') else "
        "(mx.metal.device_info() if metal_ok else {});\n"
        "versions = {};\n"
        f"for pkg in {pkg_list!r}:\n"
        "    try:\n"
        "        versions[pkg] = md.version(pkg)\n"
        "    except md.PackageNotFoundError:\n"
        "        versions[pkg] = None\n"
        "print(json.dumps({\n"
        "    'ok': True,\n"
        "    'device': str(mx.default_device()),\n"
        "    'metal_available': metal_ok,\n"
        "    'device_info': info,\n"
        "    'versions': versions,\n"
        "}))"
    )
    child_env = _sanitized_child_env(os.environ if env is None else env)
    result = subprocess.run(
        [str(python_bin), "-I", "-B", "-c", probe],
        env=child_env,
        capture_output=True,
        text=True,
        check=True,
    )
    lines = [line for line in result.stdout.splitlines() if line.strip()]
    if not lines:
        raise ValueError("mflux smoke probe produced empty stdout")
    try:
        payload = json.loads(lines[-1])
    except ValueError as exc:
        raise ValueError(f"mflux smoke probe returned invalid JSON: {exc}") from exc
    if not isinstance(payload, dict):
        raise ValueError("mflux smoke probe returned non-object payload")

    if not payload.get("metal_available"):
        raise ValueError("MLX Metal GPU is unavailable (metal_available=False)")

    actual_versions = payload.get("versions")
    if not isinstance(actual_versions, dict):
        raise ValueError("mflux smoke probe missing versions mapping")
    for pkg, expected in manifest.venv_packages.items():
        actual = actual_versions.get(pkg)
        if actual != expected:
            raise ValueError(
                f"Smoke package {pkg!r} version {actual!r} does not match pinned {expected!r}"
            )

    payload["ok"] = True
    payload["root"] = str(root_dir)
    payload["platform"] = plat
    return payload


def cli(argv: list[str] | None = None) -> int:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument(
        "--root",
        type=Path,
        default=argparse.SUPPRESS,
        help="Override mflux runtime root (default: COMIC_MFLUX_HOME or ~/.cache/comic-workflow/mflux)",
    )

    parser = argparse.ArgumentParser(prog="mflux", description=__doc__)
    parser.add_argument(
        "--root",
        type=Path,
        default=None,
        help="Override mflux runtime root (default: COMIC_MFLUX_HOME or ~/.cache/comic-workflow/mflux)",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    install_p = subparsers.add_parser("install", parents=[common], help="Install pinned mflux venv")
    install_p.add_argument("--force", action="store_true", help="Recreate the runtime venv")

    subparsers.add_parser("status", parents=[common], help="Inspect mflux runtime status")
    subparsers.add_parser("smoke", parents=[common], help="Verify mflux/mlx/PIL imports and GPU device")

    args = parser.parse_args(argv)
    if args.command == "install":
        receipt = install(root=args.root, force=args.force)
        print(json.dumps(receipt, indent=2))
        return 0
    if args.command == "status":
        is_ready, report = status(root=args.root)
        print(json.dumps(report, indent=2))
        return 0 if is_ready else 1
    if args.command == "smoke":
        report = smoke(root=args.root)
        print(json.dumps(report, indent=2))
        return 0
    raise ValueError(f"Unknown mflux command: {args.command}")


if __name__ == "__main__":
    try:
        sys.exit(cli())
    except (ValueError, OSError, KeyError, subprocess.CalledProcessError) as exc:
        sys.exit(f"Mflux: {exc}")
