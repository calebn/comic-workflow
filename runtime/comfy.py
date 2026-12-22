"""Portable, idempotent ComfyUI + Flux GGUF runtime manager."""
from __future__ import annotations

import argparse
from dataclasses import dataclass
import fcntl
import hashlib
import json
import math
import os
from pathlib import Path
import re
import shutil
import signal
import socket
import struct
import subprocess
import sys
import tempfile
import time
from typing import Any, Mapping
import urllib.error
from urllib.parse import urljoin, urlsplit
import urllib.request

STUDIO = Path(__file__).resolve().parents[1]
VALID_SUBDIRS = frozenset({"unet", "clip", "vae", "controlnet", "loras"})
DEFAULT_SMOKE_PROMPT = (
    "clean ink and flat color comic book panel, dramatic lighting, crisp linework"
)
_HEX40_RE = re.compile(r"^[0-9a-f]{40}$")
_HEX64_RE = re.compile(r"^[0-9a-f]{64}$")
_PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
_CREDENTIAL_PREFIXES = ("COMIC_ASSET_", "AWS_")


def _sanitized_child_env(env: Mapping[str, str]) -> dict[str, str]:
    return {
        k: v
        for k, v in env.items()
        if k != "HF_TOKEN" and not k.startswith(_CREDENTIAL_PREFIXES)
    }


def _require_https_url(url: str, label: str) -> None:
    if not isinstance(url, str) or not url.startswith("https://"):
        raise ValueError(f"{label} must be an https:// URL")
    parsed = urlsplit(url)
    if not parsed.netloc:
        raise ValueError(f"{label} must include a host")


def _require_safe_segment(value: str, label: str, *, allow_empty: bool = False) -> None:
    if not isinstance(value, str):
        raise ValueError(f"{label} must be a string")
    if not value:
        if allow_empty:
            return
        raise ValueError(f"{label} must be non-empty")
    if "/" in value or "\\" in value or value in {".", ".."} or ".." in value:
        raise ValueError(f"{label} must be a single safe path segment: {value!r}")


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


def _require_dict(value: Any, label: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ValueError(f"{label} must be an object")
    return value


def _require_non_empty_str(value: Any, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{label} must be a non-empty string")
    return value


@dataclass(frozen=True)
class RepoPin:
    repo: str
    commit: str
    name: str = ""
    ref: str = ""

    def __post_init__(self) -> None:
        _require_https_url(self.repo, "repo")
        if not isinstance(self.commit, str) or not _HEX40_RE.fullmatch(self.commit):
            raise ValueError(f"commit must be a 40-char lowercase hex SHA: {self.commit!r}")
        _require_safe_segment(self.name, "repo name", allow_empty=True)
        if not isinstance(self.ref, str):
            raise ValueError("ref must be a string")


@dataclass(frozen=True)
class ModelSpec:
    id: str
    subdir: str
    filename: str
    url: str
    size: int
    sha256: str
    license: str

    def __post_init__(self) -> None:
        _require_non_empty_str(self.id, "model id")
        if self.subdir not in VALID_SUBDIRS:
            raise ValueError(f"{self.id}: invalid subdir {self.subdir!r}")
        _require_safe_segment(self.filename, f"{self.id} filename")
        _require_https_url(self.url, f"{self.id} url")
        _require_non_bool_int(self.size, f"{self.id} size", minimum=1)
        if not isinstance(self.sha256, str) or not _HEX64_RE.fullmatch(self.sha256):
            raise ValueError(f"{self.id}: sha256 must be 64 lowercase hex characters")
        _require_non_empty_str(self.license, f"{self.id} license")


@dataclass(frozen=True)
class SamplerDefaults:
    steps: int
    cfg: float
    guidance: float
    sampler_name: str
    scheduler: str

    def __post_init__(self) -> None:
        _require_non_bool_int(self.steps, "sampler.steps", minimum=1)
        _require_non_bool_number(self.cfg, "sampler.cfg", minimum=0.0)
        _require_non_bool_number(self.guidance, "sampler.guidance", minimum=0.0)
        _require_non_empty_str(self.sampler_name, "sampler.sampler_name")
        _require_non_empty_str(self.scheduler, "sampler.scheduler")


@dataclass(frozen=True)
class ProfileSpec:
    name: str
    license: str
    unet: str
    clip_t5: str
    clip_l: str
    vae: str
    models: tuple[str, ...]
    sampler: SamplerDefaults
    controlnet: str | None = None

    def __post_init__(self) -> None:
        _require_non_empty_str(self.name, "profile name")
        _require_non_empty_str(self.license, f"{self.name} license")
        for field_name in ("unet", "clip_t5", "clip_l", "vae"):
            _require_non_empty_str(getattr(self, field_name), f"{self.name}.{field_name}")
        if self.controlnet is not None:
            _require_non_empty_str(self.controlnet, f"{self.name}.controlnet")
        if not isinstance(self.models, tuple) or not self.models:
            raise ValueError(f"{self.name}: models must be a non-empty tuple")
        for model_id in self.models:
            _require_non_empty_str(model_id, f"{self.name}.models[]")
        if not isinstance(self.sampler, SamplerDefaults):
            raise ValueError(f"{self.name}: sampler must be SamplerDefaults")

    def referenced_model_ids(self) -> tuple[str, ...]:
        refs = [self.unet, self.clip_t5, self.clip_l, self.vae, *self.models]
        if self.controlnet is not None:
            refs.append(self.controlnet)
        return tuple(dict.fromkeys(refs))


@dataclass(frozen=True)
class ComfyManifest:
    schema_version: int
    python: str
    comfyui: RepoPin
    custom_nodes: tuple[RepoPin, ...]
    default_profile: str
    models: dict[str, ModelSpec]
    profiles: dict[str, ProfileSpec]

    def __post_init__(self) -> None:
        if _require_non_bool_int(self.schema_version, "schema_version", minimum=1) != 1:
            raise ValueError(f"Unsupported ComfyUI manifest schema_version: {self.schema_version}")
        _require_non_empty_str(self.python, "python")
        if not isinstance(self.comfyui, RepoPin):
            raise ValueError("comfyui must be a RepoPin")
        if not isinstance(self.custom_nodes, tuple):
            raise ValueError("custom_nodes must be a tuple")
        seen_nodes: set[str] = set()
        for node in self.custom_nodes:
            if not isinstance(node, RepoPin) or not node.name:
                raise ValueError("Each custom_node must be a RepoPin with a non-empty name")
            if node.name in seen_nodes:
                raise ValueError(f"Duplicate custom_node name: {node.name}")
            seen_nodes.add(node.name)
        for model_id, spec in self.models.items():
            if not isinstance(spec, ModelSpec) or spec.id != model_id:
                raise ValueError(f"Model key {model_id!r} must match ModelSpec.id")
        if not self.profiles:
            raise ValueError("profiles must be non-empty")
        role_subdirs = {
            "unet": "unet",
            "clip_t5": "clip",
            "clip_l": "clip",
            "vae": "vae",
            "controlnet": "controlnet",
        }
        for profile_name, profile in self.profiles.items():
            if not isinstance(profile, ProfileSpec) or profile.name != profile_name:
                raise ValueError(f"Profile key {profile_name!r} must match ProfileSpec.name")
            for model_id in profile.referenced_model_ids():
                if model_id not in self.models:
                    raise ValueError(
                        f"Profile {profile_name!r} references unknown model ID {model_id!r}"
                    )
            profile_models = set(profile.models)
            for role, expected_subdir in role_subdirs.items():
                model_id = getattr(profile, role)
                if model_id is None:
                    continue
                if model_id not in profile_models:
                    raise ValueError(
                        f"Profile {profile_name!r} role {role!r} ({model_id!r}) must be listed in models"
                    )
                actual_subdir = self.models[model_id].subdir
                if actual_subdir != expected_subdir:
                    raise ValueError(
                        f"Profile {profile_name!r} role {role!r} ({model_id!r}) has subdir {actual_subdir!r}, expected {expected_subdir!r}"
                    )
        if self.default_profile not in self.profiles:
            raise ValueError(f"default_profile {self.default_profile!r} not in profiles")


def load_manifest(path: Path) -> ComfyManifest:
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ValueError(f"{path}: {exc}") from exc

    data = _require_dict(raw, str(path))
    comfy_raw = _require_dict(data.get("comfyui"), "comfyui")
    comfyui = RepoPin(
        repo=comfy_raw.get("repo", ""),
        commit=comfy_raw.get("commit", ""),
        name=comfy_raw.get("name", ""),
        ref=comfy_raw.get("ref", ""),
    )

    nodes_raw = data.get("custom_nodes")
    if not isinstance(nodes_raw, list):
        raise ValueError("custom_nodes must be a list")
    custom_nodes = tuple(
        RepoPin(
            repo=_require_dict(item, f"custom_nodes[{idx}]").get("repo", ""),
            commit=item.get("commit", ""),
            name=item.get("name", ""),
            ref=item.get("ref", ""),
        )
        for idx, item in enumerate(nodes_raw)
    )

    models_raw = _require_dict(data.get("models"), "models")
    models: dict[str, ModelSpec] = {}
    for model_id, item in models_raw.items():
        entry = _require_dict(item, f"models.{model_id}")
        models[model_id] = ModelSpec(
            id=model_id,
            subdir=entry.get("subdir", ""),
            filename=entry.get("filename", ""),
            url=entry.get("url", ""),
            size=entry.get("size", 0),
            sha256=entry.get("sha256", ""),
            license=entry.get("license", ""),
        )

    profiles_raw = _require_dict(data.get("profiles"), "profiles")
    profiles: dict[str, ProfileSpec] = {}
    for profile_name, item in profiles_raw.items():
        entry = _require_dict(item, f"profiles.{profile_name}")
        sampler_raw = _require_dict(entry.get("sampler"), f"profiles.{profile_name}.sampler")
        sampler = SamplerDefaults(
            steps=sampler_raw.get("steps", 0),
            cfg=sampler_raw.get("cfg", -1),
            guidance=sampler_raw.get("guidance", -1),
            sampler_name=sampler_raw.get("sampler_name", ""),
            scheduler=sampler_raw.get("scheduler", ""),
        )
        profile_models = entry.get("models")
        if not isinstance(profile_models, list):
            raise ValueError(f"profiles.{profile_name}.models must be a list")
        profiles[profile_name] = ProfileSpec(
            name=profile_name,
            license=entry.get("license", ""),
            unet=entry.get("unet", ""),
            clip_t5=entry.get("clip_t5", ""),
            clip_l=entry.get("clip_l", ""),
            vae=entry.get("vae", ""),
            models=tuple(profile_models),
            sampler=sampler,
            controlnet=entry.get("controlnet"),
        )

    return ComfyManifest(
        schema_version=data.get("schema_version", 0),
        python=data.get("python", ""),
        comfyui=comfyui,
        custom_nodes=custom_nodes,
        default_profile=data.get("default_profile", ""),
        models=models,
        profiles=profiles,
    )


def manifest_path(studio: Path) -> Path:
    candidate = studio / "runtime/comfy.json"
    if candidate.is_file():
        return candidate
    return Path(__file__).resolve().with_name("comfy.json")


def lock_path(studio: Path) -> Path:
    candidate = studio / "runtime/comfy.lock"
    if candidate.is_file():
        return candidate
    return Path(__file__).resolve().with_name("comfy.lock")


def models_root(env: Mapping[str, str] | None = None) -> Path:
    environ = os.environ if env is None else env
    override = environ.get("COMIC_COMFY_MODELS", "").strip()
    if override:
        return Path(override).expanduser().resolve()
    return Path.home() / ".cache/comic-workflow/comfy-models"


def extra_model_paths_yaml(models_dir: Path, studio: Path) -> str:
    shared_base = json.dumps(str(models_dir))
    campaign_base = json.dumps(str(studio / "Art/Models"))
    return (
        "comic_shared:\n"
        f"  base_path: {shared_base}\n"
        "  unet: unet\n"
        "  diffusion_models: unet\n"
        "  clip: clip\n"
        "  text_encoders: clip\n"
        "  vae: vae\n"
        "  controlnet: controlnet\n"
        "  loras: loras\n"
        "\n"
        "comic_campaign:\n"
        f"  base_path: {campaign_base}\n"
        "  loras: LoRAs\n"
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


def write_extra_model_paths(comfy_dir: Path, models_dir: Path, studio: Path) -> Path:
    return _atomic_write_text(
        comfy_dir / "extra_model_paths.yaml",
        extra_model_paths_yaml(models_dir, studio),
    )


def find_uv(
    system_candidates: tuple[Path, ...] = (
        Path("/usr/local/bin/uv"),
        Path("/opt/homebrew/bin/uv"),
    ),
) -> str:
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
    raise ValueError("uv is required. Install uv or add it to PATH.")


def _run(args: list[str | Path], cwd: Path, **kwargs: Any) -> subprocess.CompletedProcess:
    return subprocess.run([str(a) for a in args], cwd=cwd, check=True, **kwargs)


def install_venv(studio: Path, manifest: ComfyManifest) -> Path:
    uv = find_uv()
    venv = studio / ".comfy"
    python = venv / "bin/python"
    if not python.exists():
        _run([uv, "venv", "--python", manifest.python, venv], studio)
    _run(
        [
            uv,
            "pip",
            "sync",
            "--python",
            python,
            "--require-hashes",
            lock_path(studio),
        ],
        studio,
    )
    return venv


def _git(args: list[str | Path], cwd: Path | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", *(str(a) for a in args)],
        cwd=cwd,
        check=True,
        capture_output=True,
        text=True,
    )


def _git_head(repo_dir: Path) -> str | None:
    if not (repo_dir / ".git").exists():
        return None
    result = subprocess.run(
        ["git", "-C", str(repo_dir), "rev-parse", "HEAD"],
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        return None
    return result.stdout.strip()


def _checkout_pinned(repo_dir: Path, commit: str) -> None:
    has_commit = subprocess.run(
        ["git", "-C", str(repo_dir), "cat-file", "-e", f"{commit}^{{commit}}"],
        capture_output=True,
    )
    if has_commit.returncode != 0:
        try:
            _git(["-C", repo_dir, "fetch", "origin", commit])
        except subprocess.CalledProcessError:
            _git(["-C", repo_dir, "fetch", "origin"])
    _git(["-C", repo_dir, "checkout", "--detach", commit])
    if _git_head(repo_dir) != commit:
        raise ValueError(f"{repo_dir}: failed to check out pinned commit {commit}")


def sync_git_repo(dest: Path, pin: RepoPin) -> None:
    if (dest / ".git").exists():
        try:
            dirty = _git(["-C", dest, "status", "--porcelain"]).stdout.strip()
        except subprocess.CalledProcessError as exc:
            raise ValueError(
                f"{dest} has a corrupt or unreadable git repository. Move it aside before syncing."
            ) from exc
        if dirty:
            raise ValueError(
                f"{dest} has local modifications. Clean or move it aside before syncing."
            )
        if _git_head(dest) == pin.commit:
            return
        try:
            _checkout_pinned(dest, pin.commit)
        except subprocess.CalledProcessError as exc:
            raise ValueError(
                f"{dest} failed to sync pinned commit {pin.commit}: {exc.stderr.strip() or exc}"
            ) from exc
        return

    if dest.exists():
        if dest.is_dir() and not any(dest.iterdir()):
            dest.rmdir()
        else:
            raise ValueError(f"{dest} exists and is not a git repository")

    dest.parent.mkdir(parents=True, exist_ok=True)
    stale_prefix = f".{dest.name}."
    for entry in dest.parent.iterdir():
        if entry.is_dir() and not entry.is_symlink() and entry.name.startswith(stale_prefix):
            shutil.rmtree(entry, ignore_errors=True)

    tmp_dir = Path(tempfile.mkdtemp(prefix=stale_prefix, dir=dest.parent))
    try:
        tmp_dir.rmdir()
        _git(["clone", pin.repo, tmp_dir])
        _checkout_pinned(tmp_dir, pin.commit)
        os.replace(tmp_dir, dest)
    except Exception:
        shutil.rmtree(tmp_dir, ignore_errors=True)
        raise


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while True:
            chunk = handle.read(1024 * 1024)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def _is_huggingface_host(url: str) -> bool:
    hostname = (urlsplit(url).hostname or "").rstrip(".").lower()
    return hostname == "huggingface.co" or hostname.endswith(".huggingface.co")


class _SafeRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(
        self,
        req: urllib.request.Request,
        fp: Any,
        code: int,
        msg: str,
        headers: Any,
        newurl: str,
    ) -> urllib.request.Request | None:
        source_scheme = urlsplit(req.full_url).scheme.lower()
        target_scheme = urlsplit(urljoin(req.full_url, newurl)).scheme.lower()
        if source_scheme == "https" and target_scheme != "https":
            raise ValueError(
                f"Refusing non-HTTPS redirect from {req.full_url} to {newurl}"
            )
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def ensure_model(spec: ModelSpec, models_dir: Path) -> Path:
    target = models_dir / spec.subdir / spec.filename
    target.parent.mkdir(parents=True, exist_ok=True)
    lock_file_path = target.parent / f".{target.name}.lock"
    with lock_file_path.open("a+", encoding="utf-8") as lock_file:
        fcntl.flock(lock_file, fcntl.LOCK_EX)
        if (
            target.is_file()
            and target.stat().st_size == spec.size
            and sha256_file(target) == spec.sha256
        ):
            return target

        stale_prefix = f".{target.name}."
        for entry in target.parent.iterdir():
            if entry.is_dir():
                continue
            if entry.name == f"{target.name}.part" or (
                entry.name.startswith(stale_prefix) and entry.name.endswith(".part")
            ):
                entry.unlink(missing_ok=True)

        req = urllib.request.Request(
            spec.url,
            headers={"User-Agent": "comic-workflow/1.0"},
        )
        hf_token = os.environ.get("HF_TOKEN", "").strip()
        if hf_token and _is_huggingface_host(spec.url):
            req.add_unredirected_header("Authorization", f"Bearer {hf_token}")

        opener = urllib.request.build_opener(_SafeRedirectHandler())
        part_path: Path | None = None
        hasher = hashlib.sha256()
        total = 0
        try:
            with opener.open(req, timeout=60) as response:
                with tempfile.NamedTemporaryFile(
                    mode="wb",
                    dir=target.parent,
                    prefix=stale_prefix,
                    suffix=".part",
                    delete=False,
                ) as out:
                    part_path = Path(out.name)
                    while True:
                        chunk = response.read(1024 * 1024)
                        if not chunk:
                            break
                        out.write(chunk)
                        hasher.update(chunk)
                        total += len(chunk)
                    out.flush()
                    os.fsync(out.fileno())

            if total != spec.size:
                raise ValueError(
                    f"{spec.id}: downloaded size {total} bytes does not match expected {spec.size}"
                )
            digest = hasher.hexdigest()
            if digest != spec.sha256:
                raise ValueError(
                    f"{spec.id}: sha256 {digest} does not match expected {spec.sha256}"
                )
            part_path.replace(target)
        except Exception:
            if part_path is not None:
                part_path.unlink(missing_ok=True)
            raise
        return target


def _resolve_profile(manifest: ComfyManifest, profile: str | None) -> ProfileSpec:
    name = manifest.default_profile if profile is None else profile
    if name not in manifest.profiles:
        available = ", ".join(sorted(manifest.profiles))
        raise ValueError(f"Unknown ComfyUI profile {name!r}. Available: {available}")
    return manifest.profiles[name]


def install(
    studio: Path,
    profile: str | None = None,
    skip_models: bool = False,
    models_dir: Path | None = None,
) -> dict[str, Any]:
    manifest = load_manifest(manifest_path(studio))
    selected = _resolve_profile(manifest, profile)
    resolved_models_dir = models_root() if models_dir is None else models_dir.expanduser().resolve()

    venv = install_venv(studio, manifest)
    comfy_dir = studio / ".comfyui"
    sync_git_repo(comfy_dir, manifest.comfyui)
    for node in manifest.custom_nodes:
        sync_git_repo(comfy_dir / "custom_nodes" / node.name, node)
    extra_paths = write_extra_model_paths(comfy_dir, resolved_models_dir, studio)

    downloaded: dict[str, str] = {}
    if not skip_models:
        for model_id in selected.models:
            downloaded[model_id] = str(
                ensure_model(manifest.models[model_id], resolved_models_dir)
            )

    return {
        "profile": selected.name,
        "venv": str(venv),
        "comfy_dir": str(comfy_dir),
        "extra_model_paths": str(extra_paths),
        "models_dir": str(resolved_models_dir),
        "comfyui_commit": manifest.comfyui.commit,
        "custom_nodes": {node.name: node.commit for node in manifest.custom_nodes},
        "models": downloaded,
        "skip_models": skip_models,
    }


def ready(studio: Path, check_mps: bool = True) -> bool:
    try:
        manifest = load_manifest(manifest_path(studio))
    except ValueError:
        return False

    python = studio / ".comfy/bin/python"
    comfy_dir = studio / ".comfyui"
    if (
        not python.is_file()
        or not (comfy_dir / "main.py").is_file()
        or not (comfy_dir / "extra_model_paths.yaml").is_file()
    ):
        return False

    if _git_head(comfy_dir) != manifest.comfyui.commit:
        return False
    for node in manifest.custom_nodes:
        if _git_head(comfy_dir / "custom_nodes" / node.name) != node.commit:
            return False

    require_mps = bool(check_mps and sys.platform == "darwin")
    probe = (
        "import torch, gguf, PIL, yaml; "
        f"assert (not {require_mps!r}) or torch.backends.mps.is_available()"
    )
    result = subprocess.run(
        [str(python), "-I", "-B", "-c", probe],
        cwd=studio,
        capture_output=True,
    )
    return result.returncode == 0


def build_flux_workflow(
    manifest: ComfyManifest,
    profile_name: str,
    prompt: str,
    width: int = 768,
    height: int = 768,
    seed: int = 42,
    steps: int | None = None,
    filename_prefix: str = "comic_smoke",
) -> dict[str, dict[str, Any]]:
    profile = _resolve_profile(manifest, profile_name)
    _require_non_empty_str(prompt, "prompt")
    _require_non_empty_str(filename_prefix, "filename_prefix")
    _require_non_bool_int(width, "width", minimum=16)
    _require_non_bool_int(height, "height", minimum=16)
    if width % 16 != 0 or height % 16 != 0:
        raise ValueError("width and height must be multiples of 16 for Flux latents")
    _require_non_bool_int(seed, "seed", minimum=0)
    actual_steps = (
        profile.sampler.steps
        if steps is None
        else _require_non_bool_int(steps, "steps", minimum=1)
    )

    unet = manifest.models[profile.unet]
    clip_t5 = manifest.models[profile.clip_t5]
    clip_l = manifest.models[profile.clip_l]
    vae = manifest.models[profile.vae]

    workflow: dict[str, dict[str, Any]] = {
        "1": {
            "class_type": "UnetLoaderGGUF",
            "inputs": {"unet_name": unet.filename},
        },
        "2": {
            "class_type": "DualCLIPLoaderGGUF",
            "inputs": {
                "clip_name1": clip_t5.filename,
                "clip_name2": clip_l.filename,
                "type": "flux",
            },
        },
        "3": {
            "class_type": "VAELoader",
            "inputs": {"vae_name": vae.filename},
        },
        "4": {
            "class_type": "CLIPTextEncode",
            "inputs": {"text": prompt, "clip": ["2", 0]},
        },
        "5": {
            "class_type": "ConditioningZeroOut",
            "inputs": {"conditioning": ["4", 0]},
        },
        "6": {
            "class_type": "EmptySD3LatentImage",
            "inputs": {"width": width, "height": height, "batch_size": 1},
        },
    }

    positive_ref: list[Any] = ["4", 0]
    if profile.sampler.guidance > 0:
        workflow["7"] = {
            "class_type": "FluxGuidance",
            "inputs": {
                "conditioning": ["4", 0],
                "guidance": profile.sampler.guidance,
            },
        }
        positive_ref = ["7", 0]

    workflow["8"] = {
        "class_type": "KSampler",
        "inputs": {
            "model": ["1", 0],
            "positive": positive_ref,
            "negative": ["5", 0],
            "latent_image": ["6", 0],
            "seed": seed,
            "steps": actual_steps,
            "cfg": profile.sampler.cfg,
            "sampler_name": profile.sampler.sampler_name,
            "scheduler": profile.sampler.scheduler,
            "denoise": 1.0,
        },
    }
    workflow["9"] = {
        "class_type": "VAEDecode",
        "inputs": {"samples": ["8", 0], "vae": ["3", 0]},
    }
    workflow["10"] = {
        "class_type": "SaveImage",
        "inputs": {"images": ["9", 0], "filename_prefix": filename_prefix},
    }
    return workflow


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


class _HttpStatusError(ValueError):
    def __init__(self, code: int, message: str) -> None:
        super().__init__(message)
        self.code = code


def _http_json(
    url: str,
    *,
    method: str = "GET",
    payload: dict[str, Any] | None = None,
    timeout: float = 10.0,
) -> Any:
    data = None if payload is None else json.dumps(payload).encode("utf-8")
    headers = {"Content-Type": "application/json"} if payload is not None else {}
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        try:
            body = exc.read(4096).decode("utf-8", errors="replace")[:1000]
        except Exception:
            body = str(exc.reason)
        finally:
            exc.close()
        raise _HttpStatusError(exc.code, f"HTTP {exc.code} from {url}: {body}") from exc


def _read_png_dimensions(path: Path) -> tuple[int, int]:
    header = path.read_bytes()[:24]
    if len(header) < 24 or header[:8] != _PNG_MAGIC or header[12:16] != b"IHDR":
        raise ValueError(f"{path}: invalid PNG image")
    width, height = struct.unpack(">II", header[16:24])
    return int(width), int(height)


def _extract_smoke_image(outputs: Mapping[str, Any], out_dir: Path) -> Path:
    resolved_out = out_dir.resolve()
    for node_output in outputs.values():
        if not isinstance(node_output, dict):
            continue
        images = node_output.get("images", [])
        if not isinstance(images, list):
            continue
        for image_info in images:
            if not isinstance(image_info, dict):
                continue
            if image_info.get("type", "output") != "output":
                continue
            filename = image_info.get("filename")
            subfolder = image_info["subfolder"] if "subfolder" in image_info else ""
            if not isinstance(subfolder, str):
                raise ValueError(
                    f"ComfyUI output subfolder must be a string, got {subfolder!r}"
                )
            if not isinstance(filename, str) or not filename:
                continue
            candidate = (resolved_out / subfolder / filename).resolve()
            try:
                candidate.relative_to(resolved_out)
            except ValueError as exc:
                raise ValueError(f"Output path escaped output directory: {candidate}") from exc
            if candidate.is_file():
                return candidate
    raise ValueError("ComfyUI completed without producing an output image")


def _tail_text(path: Path, max_lines: int = 25) -> str:
    if not path.is_file():
        return ""
    lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    return "\n".join(lines[-max_lines:])


def smoke(
    studio: Path,
    out_dir: Path,
    profile: str | None = None,
    prompt: str = DEFAULT_SMOKE_PROMPT,
    width: int = 768,
    height: int = 768,
    seed: int = 42,
    steps: int | None = None,
    timeout: int = 900,
) -> dict[str, Any]:
    _require_non_bool_int(timeout, "timeout", minimum=1)
    manifest = load_manifest(manifest_path(studio))
    selected = _resolve_profile(manifest, profile)
    python = studio / ".comfy/bin/python"
    main_py = studio / ".comfyui/main.py"
    if not python.is_file() or not main_py.is_file():
        raise ValueError("ComfyUI runtime is not installed. Run ./comic comfy setup first.")

    actual_steps = (
        selected.sampler.steps
        if steps is None
        else _require_non_bool_int(steps, "steps", minimum=1)
    )
    workflow = build_flux_workflow(
        manifest,
        selected.name,
        prompt,
        width=width,
        height=height,
        seed=seed,
        steps=actual_steps,
        filename_prefix="comic_smoke",
    )

    out_dir = out_dir.expanduser().resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    port = _free_port()
    base_url = f"http://127.0.0.1:{port}"
    log_path = out_dir / "comfyui-smoke.log"
    started = time.monotonic()
    deadline = started + timeout

    cmd = [
        str(python),
        str(main_py),
        "--listen",
        "127.0.0.1",
        "--port",
        str(port),
        "--disable-auto-launch",
        "--output-directory",
        str(out_dir),
    ]
    if sys.platform == "darwin":
        cmd.append("--fp32-vae")
    child_env = _sanitized_child_env(os.environ)

    with log_path.open("w", encoding="utf-8") as log_handle:
        proc = subprocess.Popen(
            cmd,
            cwd=studio / ".comfyui",
            env=child_env,
            stdout=log_handle,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
        try:
            while True:
                if proc.poll() is not None:
                    tail = _tail_text(log_path)
                    raise ValueError(
                        f"ComfyUI exited early with code {proc.returncode}:\n{tail}"
                    )
                if time.monotonic() >= deadline:
                    raise ValueError(
                        f"Timed out waiting for ComfyUI server on port {port}"
                    )
                try:
                    _http_json(f"{base_url}/system_stats", timeout=2.0)
                    info = _http_json(
                        f"{base_url}/object_info/UnetLoaderGGUF", timeout=2.0
                    )
                    if isinstance(info, dict) and "UnetLoaderGGUF" in info:
                        break
                    raise ValueError(
                        "ComfyUI started without UnetLoaderGGUF from ComfyUI-GGUF"
                    )
                except _HttpStatusError as exc:
                    if not (500 <= exc.code < 600):
                        raise
                    time.sleep(0.2)
                except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError):
                    time.sleep(0.2)

            queued = _http_json(
                f"{base_url}/prompt",
                method="POST",
                payload={"prompt": workflow, "client_id": "comic-smoke"},
                timeout=10.0,
            )
            if not isinstance(queued, dict):
                raise ValueError(f"ComfyUI /prompt returned unexpected payload: {queued!r}")
            prompt_id = queued.get("prompt_id")
            if not isinstance(prompt_id, str) or not prompt_id:
                raise ValueError(f"ComfyUI /prompt did not return a prompt_id: {queued!r}")

            outputs: dict[str, Any] | None = None
            while True:
                if proc.poll() is not None:
                    tail = _tail_text(log_path)
                    raise ValueError(
                        f"ComfyUI exited during execution (code {proc.returncode}):\n{tail}"
                    )
                if time.monotonic() >= deadline:
                    raise ValueError(f"Timed out waiting for prompt {prompt_id}")
                try:
                    history = _http_json(f"{base_url}/history/{prompt_id}", timeout=5.0)
                except _HttpStatusError as exc:
                    if not (500 <= exc.code < 600):
                        raise
                    time.sleep(0.25)
                    continue
                except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError):
                    time.sleep(0.25)
                    continue
                if isinstance(history, dict) and prompt_id in history:
                    entry = history[prompt_id]
                    if not isinstance(entry, dict):
                        raise ValueError(
                            f"ComfyUI /history/{prompt_id} returned unexpected entry: {entry!r}"
                        )
                    status = entry.get("status", {})
                    if not isinstance(status, dict):
                        raise ValueError(
                            f"ComfyUI /history/{prompt_id} returned unexpected status: {status!r}"
                        )
                    if status.get("status_str") == "error":
                        messages = status.get("messages", [])
                        raise ValueError(f"ComfyUI execution failed: {messages!r}")
                    if isinstance(entry.get("outputs"), dict) and entry["outputs"]:
                        if status.get("completed", True):
                            outputs = entry["outputs"]
                            break
                time.sleep(0.25)
        finally:
            if proc.poll() is None:
                try:
                    os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
                except OSError:
                    proc.terminate()
                try:
                    proc.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    try:
                        os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
                    except OSError:
                        proc.kill()
                    proc.wait()

    image_path = _extract_smoke_image(outputs, out_dir)
    img_w, img_h = _read_png_dimensions(image_path)
    if (img_w, img_h) != (width, height):
        raise ValueError(
            f"{image_path}: expected dimensions {width}x{height}, got {img_w}x{img_h}"
        )

    receipt = {
        "profile": selected.name,
        "comfyui_commit": manifest.comfyui.commit,
        "custom_nodes": {node.name: node.commit for node in manifest.custom_nodes},
        "models": {
            model_id: {
                "filename": manifest.models[model_id].filename,
                "subdir": manifest.models[model_id].subdir,
                "sha256": manifest.models[model_id].sha256,
            }
            for model_id in selected.models
        },
        "seed": seed,
        "width": width,
        "height": height,
        "steps": actual_steps,
        "elapsed_seconds": round(time.monotonic() - started, 3),
        "image": str(image_path),
        "image_sha256": sha256_file(image_path),
    }
    _atomic_write_text(
        out_dir / "smoke-receipt.json",
        json.dumps(receipt, indent=2) + "\n",
    )
    return receipt


def _status_report(studio: Path, profile: str | None) -> tuple[bool, dict[str, Any]]:
    manifest = load_manifest(manifest_path(studio))
    selected = _resolve_profile(manifest, profile)
    resolved_models_dir = models_root()
    comfy_dir = studio / ".comfyui"
    runtime_ready = ready(studio)

    models_status = {}
    for model_id in selected.models:
        spec = manifest.models[model_id]
        target = resolved_models_dir / spec.subdir / spec.filename
        models_status[model_id] = {
            "path": str(target),
            "present": target.is_file() and target.stat().st_size == spec.size,
            "license": spec.license,
        }
    models_ready = all(item["present"] for item in models_status.values())
    is_ready = runtime_ready and models_ready

    report = {
        "ready": is_ready,
        "runtime_ready": runtime_ready,
        "models_ready": models_ready,
        "profile": selected.name,
        "venv": (studio / ".comfy/bin/python").is_file(),
        "comfyui_commit": _git_head(comfy_dir),
        "expected_comfyui_commit": manifest.comfyui.commit,
        "custom_nodes": {
            node.name: {
                "commit": _git_head(comfy_dir / "custom_nodes" / node.name),
                "expected": node.commit,
            }
            for node in manifest.custom_nodes
        },
        "extra_model_paths": (comfy_dir / "extra_model_paths.yaml").is_file(),
        "models_dir": str(resolved_models_dir),
        "models": models_status,
    }
    return is_ready, report


def cli(studio: Path, argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="comic comfy")
    subparsers = parser.add_subparsers(dest="command", required=True)

    setup_p = subparsers.add_parser("setup", help="Install ComfyUI venv, nodes, and models")
    setup_p.add_argument("--profile", default=None)
    setup_p.add_argument("--skip-models", action="store_true")

    models_p = subparsers.add_parser("models", help="Download and verify profile models")
    models_p.add_argument("--profile", default=None)

    status_p = subparsers.add_parser("status", help="Inspect ComfyUI runtime readiness")
    status_p.add_argument("--profile", default=None)

    smoke_p = subparsers.add_parser("smoke", help="Run end-to-end Flux GGUF smoke test")
    smoke_p.add_argument("--out", required=True, type=Path)
    smoke_p.add_argument("--profile", default=None)
    smoke_p.add_argument("--width", type=int, default=768)
    smoke_p.add_argument("--height", type=int, default=768)
    smoke_p.add_argument("--steps", type=int, default=None)
    smoke_p.add_argument("--seed", type=int, default=42)
    smoke_p.add_argument("--prompt", default=DEFAULT_SMOKE_PROMPT)
    smoke_p.add_argument("--timeout", type=int, default=900)

    args = parser.parse_args(argv)
    if args.command == "setup":
        summary = install(studio, profile=args.profile, skip_models=args.skip_models)
        print(json.dumps(summary, indent=2))
        return 0
    if args.command == "models":
        manifest = load_manifest(manifest_path(studio))
        selected = _resolve_profile(manifest, args.profile)
        resolved = models_root()
        paths = {
            model_id: str(ensure_model(manifest.models[model_id], resolved))
            for model_id in selected.models
        }
        print(json.dumps({"profile": selected.name, "models": paths}, indent=2))
        return 0
    if args.command == "status":
        is_ready, report = _status_report(studio, args.profile)
        print(json.dumps(report, indent=2))
        return 0 if is_ready else 1
    if args.command == "smoke":
        receipt = smoke(
            studio,
            args.out,
            profile=args.profile,
            prompt=args.prompt,
            width=args.width,
            height=args.height,
            seed=args.seed,
            steps=args.steps,
            timeout=args.timeout,
        )
        print(json.dumps(receipt, indent=2))
        return 0
    raise ValueError(f"Unknown comfy command: {args.command}")


if __name__ == "__main__":
    try:
        with (STUDIO / ".workspace.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            sys.exit(cli(STUDIO, sys.argv[1:]))
    except (
        ValueError,
        OSError,
        KeyError,
        subprocess.CalledProcessError,
        subprocess.TimeoutExpired,
    ) as exc:
        sys.exit(f"Comfy: {exc}")
