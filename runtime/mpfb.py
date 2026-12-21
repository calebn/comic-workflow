"""Portable, idempotent MPFB2 anatomical character runtime manager."""
from __future__ import annotations

import argparse
from dataclasses import dataclass
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import tempfile
from typing import Any, Mapping
from urllib.parse import urljoin, urlsplit
import urllib.request
import zipfile

STUDIO = Path(__file__).resolve().parents[1]
ADDON_LINK_TARGET = "../../repo/src/mpfb"
_HEX40_RE = re.compile(r"^[0-9a-f]{40}$")
_HEX64_RE = re.compile(r"^[0-9a-f]{64}$")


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
    if "/" in value or "\\" in value or "\x00" in value or value in {".", ".."} or ".." in value:
        raise ValueError(f"{label} must be a single safe path segment: {value!r}")


def _require_non_bool_int(value: Any, label: str, *, minimum: int = 1) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < minimum:
        raise ValueError(f"{label} must be an integer >= {minimum}")
    return value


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
    ref: str = ""
    name: str = ""

    def __post_init__(self) -> None:
        _require_https_url(self.repo, "repo")
        if not isinstance(self.commit, str) or not _HEX40_RE.fullmatch(self.commit):
            raise ValueError(f"commit must be a 40-char lowercase hex SHA: {self.commit!r}")
        _require_safe_segment(self.name, "repo name", allow_empty=True)
        if not isinstance(self.ref, str):
            raise ValueError("ref must be a string")


@dataclass(frozen=True)
class PackSpec:
    id: str
    filename: str
    url: str
    size: int
    sha256: str
    license: str

    def __post_init__(self) -> None:
        _require_non_empty_str(self.id, "pack id")
        _require_safe_segment(self.filename, f"{self.id} filename")
        _require_https_url(self.url, f"{self.id} url")
        _require_non_bool_int(self.size, f"{self.id} size", minimum=1)
        if not isinstance(self.sha256, str) or not _HEX64_RE.fullmatch(self.sha256):
            raise ValueError(f"{self.id}: sha256 must be 64 lowercase hex characters")
        _require_non_empty_str(self.license, f"{self.id} license")


@dataclass(frozen=True)
class MpfbManifest:
    schema_version: int
    mpfb2: RepoPin
    packs: dict[str, PackSpec]

    def __post_init__(self) -> None:
        if _require_non_bool_int(self.schema_version, "schema_version", minimum=1) != 1:
            raise ValueError(f"Unsupported MPFB2 manifest schema_version: {self.schema_version}")
        if not isinstance(self.mpfb2, RepoPin):
            raise ValueError("mpfb2 must be a RepoPin")
        if not isinstance(self.packs, dict) or not self.packs:
            raise ValueError("packs must be a non-empty mapping")
        seen_filenames: set[str] = set()
        for pack_id, spec in self.packs.items():
            if not isinstance(spec, PackSpec) or spec.id != pack_id:
                raise ValueError(f"Pack key {pack_id!r} must match PackSpec.id")
            if spec.filename in seen_filenames:
                raise ValueError(f"Duplicate pack filename: {spec.filename!r}")
            seen_filenames.add(spec.filename)


def load_manifest(path: Path) -> MpfbManifest:
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ValueError(f"{path}: {exc}") from exc

    data = _require_dict(raw, str(path))
    mpfb_raw = _require_dict(data.get("mpfb2"), "mpfb2")
    mpfb2 = RepoPin(
        repo=mpfb_raw.get("repo", ""),
        commit=mpfb_raw.get("commit", ""),
        ref=mpfb_raw.get("ref", ""),
        name=mpfb_raw.get("name", ""),
    )

    packs_raw = _require_dict(data.get("packs"), "packs")
    packs: dict[str, PackSpec] = {}
    for pack_id, item in packs_raw.items():
        entry = _require_dict(item, f"packs.{pack_id}")
        packs[pack_id] = PackSpec(
            id=pack_id,
            filename=entry.get("filename", ""),
            url=entry.get("url", ""),
            size=entry.get("size", 0),
            sha256=entry.get("sha256", ""),
            license=entry.get("license", ""),
        )

    return MpfbManifest(
        schema_version=data.get("schema_version", 0),
        mpfb2=mpfb2,
        packs=packs,
    )


def manifest_path(studio: Path) -> Path:
    candidate = studio / "runtime/mpfb.json"
    if candidate.is_file():
        return candidate
    return Path(__file__).resolve().with_name("mpfb.json")


def assets_root(env: Mapping[str, str] | None = None) -> Path:
    environ = os.environ if env is None else env
    override = environ.get("COMIC_MPFB_ASSETS", "").strip()
    if override:
        return Path(override).expanduser().resolve()
    return Path.home() / ".cache/comic-workflow/mpfb-assets"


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


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while True:
            chunk = handle.read(1024 * 1024)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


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


def _is_within(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root)
        return True
    except ValueError:
        return False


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


def safe_extract_zip(zip_path: Path, dest_dir: Path) -> None:
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest_resolved = dest_dir.resolve()
    try:
        zf_ctx = zipfile.ZipFile(zip_path, "r")
    except zipfile.BadZipFile as exc:
        raise ValueError(f"{zip_path}: invalid zip archive: {exc}") from exc

    with zf_ctx as zf:
        infos = zf.infolist()
        planned: list[tuple[zipfile.ZipInfo, list[str]]] = []

        for info in infos:
            rel_parts = _validate_zip_member_parts(info.filename)
            if stat.S_ISLNK(info.external_attr >> 16):
                raise ValueError(
                    f"{zip_path}: symlink entries are not permitted: {info.filename!r}"
                )
            if not rel_parts:
                if not info.is_dir():
                    raise ValueError(f"Unsafe zip member path: {info.filename!r}")
                continue

            cur = dest_dir
            check_parts = rel_parts if info.is_dir() else rel_parts[:-1]
            for part in check_parts:
                cur = cur / part
                if cur.is_symlink() and not _is_within(cur.resolve(), dest_resolved):
                    raise ValueError(
                        f"Zip member {info.filename!r} traverses symlink escaping {dest_dir}: {cur}"
                    )

            candidate = dest_resolved.joinpath(*rel_parts)
            if candidate.is_symlink() and not _is_within(candidate.resolve(), dest_resolved):
                raise ValueError(
                    f"Zip member {info.filename!r} targets symlink escaping {dest_dir}"
                )
            if not _is_within(candidate.resolve(), dest_resolved):
                raise ValueError(f"Zip member {info.filename!r} escapes {dest_dir}")

            planned.append((info, rel_parts))

        for info, rel_parts in planned:
            target = dest_resolved.joinpath(*rel_parts)
            if info.is_dir():
                target.mkdir(parents=True, exist_ok=True)
                continue

            target.parent.mkdir(parents=True, exist_ok=True)
            tmp_path: Path | None = None
            try:
                with zf.open(info, "r") as src, tempfile.NamedTemporaryFile(
                    mode="wb",
                    dir=target.parent,
                    prefix=f".{target.name}.",
                    suffix=".tmp",
                    delete=False,
                ) as dst:
                    tmp_path = Path(dst.name)
                    shutil.copyfileobj(src, dst, 1024 * 1024)
                    dst.flush()
                    os.fsync(dst.fileno())
                os.replace(tmp_path, target)
            except Exception:
                if tmp_path is not None:
                    tmp_path.unlink(missing_ok=True)
                raise


def ensure_pack(spec: PackSpec, assets_dir: Path) -> Path:
    assets_dir.mkdir(parents=True, exist_ok=True)
    target = assets_dir / spec.filename
    lock_file_path = assets_dir / f".{spec.filename}.lock"
    with lock_file_path.open("a+", encoding="utf-8") as lock_file:
        fcntl.flock(lock_file, fcntl.LOCK_EX)
        if (
            target.is_file()
            and target.stat().st_size == spec.size
            and sha256_file(target) == spec.sha256
        ):
            return target

        stale_prefix = f".{target.name}."
        for entry in assets_dir.iterdir():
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
        opener = urllib.request.build_opener(_SafeRedirectHandler())
        part_path: Path | None = None
        hasher = hashlib.sha256()
        total = 0
        try:
            with opener.open(req, timeout=60) as response:
                with tempfile.NamedTemporaryFile(
                    mode="wb",
                    dir=assets_dir,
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


def sync_mpfb_repo(studio: Path, pin: RepoPin) -> Path:
    mpfb_dir = studio / ".mpfb"
    repo_dir = mpfb_dir / "repo"
    sync_git_repo(repo_dir, pin)

    addons_dir = mpfb_dir / "scripts/addons"
    addons_dir.mkdir(parents=True, exist_ok=True)
    addon_link = addons_dir / "mpfb"
    target = ADDON_LINK_TARGET

    if addon_link.is_symlink():
        if os.readlink(addon_link) != target:
            tmp_link = addons_dir / f".mpfb.{os.getpid()}.tmp"
            tmp_link.unlink(missing_ok=True)
            try:
                tmp_link.symlink_to(target)
                os.replace(tmp_link, addon_link)
            except Exception:
                tmp_link.unlink(missing_ok=True)
                raise
    elif addon_link.exists():
        if addon_link.is_dir() and not any(addon_link.iterdir()):
            addon_link.rmdir()
            addon_link.symlink_to(target)
        else:
            raise ValueError(f"{addon_link} exists and is not a symlink")
    else:
        addon_link.symlink_to(target)

    return repo_dir


def _extraction_marker(assets_dir: Path, spec: PackSpec) -> Path:
    return assets_dir / f".extracted.{spec.sha256}"


def _sync_assets(manifest: MpfbManifest, assets_dir: Path) -> dict[str, str]:
    assets_dir.mkdir(parents=True, exist_ok=True)
    packs_out: dict[str, str] = {}
    for pack_id, spec in manifest.packs.items():
        packs_out[pack_id] = str(ensure_pack(spec, assets_dir))

    data_dir = assets_dir / "data"
    data_lock_path = assets_dir / ".data.lock"
    with data_lock_path.open("a+", encoding="utf-8") as lock_file:
        fcntl.flock(lock_file, fcntl.LOCK_EX)
        data_present = data_dir.is_dir() and any(data_dir.iterdir())
        data_dir.mkdir(parents=True, exist_ok=True)
        for pack_id, spec in manifest.packs.items():
            marker = _extraction_marker(assets_dir, spec)
            if not data_present or not marker.is_file():
                safe_extract_zip(Path(packs_out[pack_id]), data_dir)
                _atomic_write_text(marker, f"{pack_id} {spec.sha256}\n")
    return packs_out


def install(
    studio: Path,
    skip_assets: bool = False,
    assets_dir: Path | None = None,
) -> dict[str, Any]:
    manifest = load_manifest(manifest_path(studio))
    resolved_assets_dir = (
        assets_root() if assets_dir is None else assets_dir.expanduser().resolve()
    )
    repo_dir = sync_mpfb_repo(studio, manifest.mpfb2)

    packs_out: dict[str, str] = {}
    if not skip_assets:
        packs_out = _sync_assets(manifest, resolved_assets_dir)

    return {
        "repo": str(repo_dir),
        "scripts_dir": str(studio / ".mpfb/scripts"),
        "addons_dir": str(studio / ".mpfb/scripts/addons"),
        "assets_dir": str(resolved_assets_dir),
        "data_dir": str(resolved_assets_dir / "data"),
        "mpfb2_commit": manifest.mpfb2.commit,
        "packs": packs_out,
        "skip_assets": skip_assets,
    }


def _status_report(
    studio: Path,
    assets_dir: Path | None = None,
) -> tuple[bool, dict[str, Any]]:
    manifest = load_manifest(manifest_path(studio))
    resolved_assets_dir = (
        assets_root() if assets_dir is None else assets_dir.expanduser().resolve()
    )
    repo_dir = studio / ".mpfb/repo"
    addon_link = studio / ".mpfb/scripts/addons/mpfb"
    actual_commit = _git_head(repo_dir)
    addon_linked = (
        addon_link.is_symlink()
        and os.readlink(addon_link) == ADDON_LINK_TARGET
        and (addon_link / "__init__.py").is_file()
    )
    repo_ready = actual_commit == manifest.mpfb2.commit and addon_linked

    packs_status: dict[str, dict[str, Any]] = {}
    for pack_id, spec in manifest.packs.items():
        zip_path = resolved_assets_dir / spec.filename
        marker_path = _extraction_marker(resolved_assets_dir, spec)
        present = zip_path.is_file() and zip_path.stat().st_size == spec.size
        verified = present and sha256_file(zip_path) == spec.sha256
        extracted = marker_path.is_file()
        packs_status[pack_id] = {
            "filename": spec.filename,
            "path": str(zip_path),
            "present": present,
            "verified": verified,
            "extracted": extracted,
            "license": spec.license,
        }

    data_dir = resolved_assets_dir / "data"
    assets_ready = data_dir.is_dir() and all(
        item["verified"] and item["extracted"] for item in packs_status.values()
    )
    is_ready = repo_ready and assets_ready

    report = {
        "ready": is_ready,
        "repo_ready": repo_ready,
        "assets_ready": assets_ready,
        "assets_dir": str(resolved_assets_dir),
        "data_dir": str(data_dir),
        "scripts_dir": str(studio / ".mpfb/scripts"),
        "mpfb2_commit": actual_commit,
        "expected_mpfb2_commit": manifest.mpfb2.commit,
        "addon_linked": addon_linked,
        "packs": packs_status,
    }
    return is_ready, report


def ready(studio: Path, assets_dir: Path | None = None) -> bool:
    try:
        is_ready, _ = _status_report(studio, assets_dir=assets_dir)
        return is_ready
    except ValueError:
        return False


def cli(studio: Path, argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="comic mpfb")
    subparsers = parser.add_subparsers(dest="command", required=True)

    setup_p = subparsers.add_parser("setup", help="Install MPFB2 addon and CC0 asset packs")
    setup_p.add_argument("--skip-assets", action="store_true")

    subparsers.add_parser("assets", help="Download, verify, and unpack CC0 asset packs")
    subparsers.add_parser("status", help="Inspect MPFB2 runtime readiness")

    args = parser.parse_args(argv)
    if args.command == "setup":
        summary = install(studio, skip_assets=args.skip_assets)
        print(json.dumps(summary, indent=2))
        return 0
    if args.command == "assets":
        manifest = load_manifest(manifest_path(studio))
        resolved_assets_dir = assets_root()
        packs = _sync_assets(manifest, resolved_assets_dir)
        print(
            json.dumps(
                {
                    "assets_dir": str(resolved_assets_dir),
                    "data_dir": str(resolved_assets_dir / "data"),
                    "packs": packs,
                },
                indent=2,
            )
        )
        return 0
    if args.command == "status":
        is_ready, report = _status_report(studio)
        print(json.dumps(report, indent=2))
        return 0 if is_ready else 1
    raise ValueError(f"Unknown mpfb command: {args.command}")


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
    ) as exc:
        sys.exit(f"MPFB: {exc}")
