import base64
import fcntl
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

GROUPS = ("Art", "Examples", "Issues")
STUDIO = Path(__file__).resolve().parents[1]


def run(args, cwd, **kwargs):
    return subprocess.run(args, cwd=cwd, check=True, **kwargs)


def asset_env(storage):
    pair = [os.getenv("COMIC_ASSET_KEY"), os.getenv("COMIC_ASSET_SECRET")]
    if not any(pair) and sys.platform == "darwin":
        result = subprocess.run(
            [
                "security",
                "find-generic-password",
                "-s",
                storage["service"],
                "-a",
                storage["bucket"],
                "-w",
            ],
            capture_output=True,
            check=False,
        )
        if result.returncode == 0:
            pair = json.loads(base64.b64decode(result.stdout.strip(), validate=True))
    if (
        not isinstance(pair, list)
        or len(pair) != 2
        or not all(isinstance(x, str) and x.strip() for x in pair)
    ):
        raise ValueError(
            "Private assets need a bucket-scoped Keychain item or COMIC_ASSET_KEY and COMIC_ASSET_SECRET."
        )
    return dict(
        os.environ,
        AWS_ACCESS_KEY_ID=pair[0],
        AWS_SECRET_ACCESS_KEY=pair[1],
        AWS_EC2_METADATA_DISABLED="true",
        AWS_REQUEST_CHECKSUM_CALCULATION="when_required",
        AWS_RESPONSE_CHECKSUM_VALIDATION="when_required",
        DVC_NO_ANALYTICS="1",
    )


def configure(studio, storage):
    bucket, region = storage["bucket"], storage["region"]
    if not re.fullmatch(r"[a-z0-9-]{3,63}", bucket) or not re.fullmatch(
        "[a-z0-9]+", region
    ):
        raise ValueError("Invalid storage location")
    spec = f"""[core]
    no_scm = True
    remote = production
['remote "production"']
    url = s3://{bucket}/assets
    endpointurl = https://{region}.digitaloceanspaces.com
    region = {region}
    acl = private
"""
    folder = studio / ".dvc"
    folder.mkdir(exist_ok=True)
    path = folder / "config"
    if not path.exists():
        path.write_text(spec)
    ignore = studio / ".dvcignore"
    if not ignore.exists():
        ignore.write_text("__pycache__/\n*.pyc\n.DS_Store\n*.blend[0-9]*\n")
    if path.read_text() != spec or (folder / "config.local").exists():
        raise ValueError(
            "Unexpected DVC storage settings. Inspect Studio/.dvc before reconnecting."
        )


def dvc(studio, storage, action, targets):
    configure(studio, storage)
    args = [studio / ".assets/bin/dvc", action]
    env = dict(os.environ, DVC_NO_ANALYTICS="1")
    if action in ("push", "pull"):
        env = asset_env(storage)
        args.extend(["-j", "12"])
    with tempfile.TemporaryDirectory() as config_dir:
        env.update(
            DVC_SYSTEM_CONFIG_DIR=config_dir,
            DVC_GLOBAL_CONFIG_DIR=config_dir,
            DVC_SITE_CACHE_DIR=str(studio / ".dvc/site-cache"),
        )
        if action == "status":
            return json.loads(
                run(
                    [*args, "--json", *targets], studio, env=env, stdout=subprocess.PIPE
                ).stdout
            )
        run([*args, *targets], studio, env=env)


def manifest(studio):
    return studio.parent / "Campaign/assets.lock"


def baseline(studio):
    return studio / ".asset-versions.json"


def read_versions(path):
    pointers = json.loads(path.read_text())
    if set(pointers) != {f"{group}.dvc" for group in GROUPS}:
        raise ValueError("Unexpected asset groups")
    for name, contents in pointers.items():
        group = Path(name).stem
        pattern = (
            r"outs:\n- md5: [a-f0-9]{32}\.dir\n  size: \d+\n  nfiles: \d+\n  hash: md5\n  path: "
            + group
            + r"\n"
        )
        if not re.fullmatch(pattern, contents):
            raise ValueError(f"Invalid asset pointer for {group}")
    return pointers


def write_versions(path, versions):
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(versions, indent=2) + "\n")
    read_versions(temp)
    temp.replace(path)


def restore(studio, storage):
    incoming = read_versions(manifest(studio))
    prior = read_versions(baseline(studio)) if baseline(studio).exists() else {}
    targets = list(incoming)
    for name in targets:
        dst = studio / name
        if dst.exists() and dst.read_text() != prior.get(name, incoming[name]):
            raise ValueError(f"{name} differs. Preserve local edits before restoring.")
    if prior and dvc(studio, storage, "status", targets):
        raise ValueError("Save local edits before updating asset versions.")
    for name, contents in incoming.items():
        (studio / name).write_text(contents)
    try:
        dvc(studio, storage, "pull", targets)
    except (OSError, ValueError, subprocess.CalledProcessError):
        for name, contents in prior.items():
            (studio / name).write_text(contents)
        raise
    write_versions(baseline(studio), incoming)


def save(studio, storage):
    before = read_versions(manifest(studio))
    current = {name: (studio / name).read_text() for name in before}
    if not baseline(studio).exists() or (
        read_versions(baseline(studio)) != before and current != before
    ):
        raise ValueError(
            "The campaign changed. Run ./comic restore from a clean workspace before saving."
        )
    if any(not (studio / group).is_dir() for group in GROUPS):
        raise ValueError(
            "Incomplete workspace. Restore missing directories before saving."
        )
    dvc(studio, storage, "add", GROUPS)
    dvc(studio, storage, "push", list(before))
    if read_versions(manifest(studio)) != before:
        raise ValueError(
            "Campaign changed during upload. The new pointers were not published."
        )
    updated = {name: (studio / name).read_text() for name in before}
    write_versions(manifest(studio), updated)
    write_versions(baseline(studio), updated)
    print("Uploaded private objects. Review and commit Campaign/assets.lock.")


def check_profiles(studio):
    private = studio / "Art/Characters/Identity.json"
    public = studio.parent / "Campaign/Identity.json"
    if private.read_bytes() != public.read_bytes():
        raise ValueError(
            "Reconcile Campaign/Identity.json with Studio/Art/Characters/Identity.json before continuing."
        )


def find_uv():
    candidates = [
        shutil.which("uv"),
        Path("/usr/local/bin/uv"),
        Path("/opt/homebrew/bin/uv"),
        Path.home() / ".local/bin/uv",
    ]
    for candidate in candidates:
        if not candidate:
            continue
        path = Path(candidate)
        if path.is_file() and os.access(path, os.X_OK):
            return str(path)
    raise ValueError("uv is required. Install uv or add it to PATH.")


def install(studio, name, version):
    uv = find_uv()
    venv = studio / ("." + name)
    python = venv / "bin/python"
    if not python.exists():
        run([uv, "venv", "--python", version, venv], studio)
    run(
        [
            uv,
            "pip",
            "sync",
            "--python",
            python,
            "--require-hashes",
            f"runtime/{name}.lock",
        ],
        studio,
    )


def blender_ready(studio):
    python = studio / ".blender/bin/python"
    if not python.is_file():
        return False
    result = subprocess.run(
        [python, "-I", "-B", "-c", "import bpy; print(bpy.app.version_string)"],
        cwd=studio,
        capture_output=True,
    )
    return result.returncode == 0 and bool(result.stdout.strip())


def doctor(studio, config):
    check_profiles(studio)
    edition = studio / config["edition"]
    missing = [cmd for cmd in ("pdftoppm", "magick") if not shutil.which(cmd)]
    if missing:
        raise ValueError("Install the missing system tools: " + ", ".join(missing))
    python = studio / ".lettering/bin/python"
    run([python, "tools/comic.py", "ready", edition], studio, stdout=subprocess.DEVNULL)
    print("Director and Script Supervisor checks passed.", flush=True)
    run([python, "runtime/smoke.py", studio, edition, config["proof_page"]], studio)
    print(
        "Closing handoff:",
        "present" if (edition / "Characters.end.json").is_file() else "pending",
    )
    print(
        "Blender environment:",
        "installed"
        if blender_ready(studio)
        else "optional, run ./comic blender",
    )
    try:
        import comfy

        comfy_installed = comfy.ready(studio)
    except ImportError:
        comfy_installed = False
    print(
        "ComfyUI environment:",
        "installed"
        if comfy_installed
        else "optional, run ./comic comfy setup",
    )
    try:
        import mpfb

        mpfb_installed = mpfb.ready(studio)
    except ImportError:
        mpfb_installed = False
    print(
        "MPFB2 environment:",
        "installed"
        if mpfb_installed
        else "optional, run ./comic mpfb setup",
    )


def main(studio, args):
    os.environ["PYTHONDONTWRITEBYTECODE"] = "1"
    if not args or args[0] in ("help", "-h", "--help"):
        print(
            "Usage: ./comic files [--production] | setup | restore | doctor | save | blender | comfy | mpfb | proof | ready | preview | run <comic.py arguments>"
        )
        return
    action, *rest = args
    if action == "comfy":
        import comfy

        code = comfy.cli(studio, rest)
        if code:
            sys.exit(code)
        return
    if action == "mpfb":
        import mpfb

        code = mpfb.cli(studio, rest)
        if code:
            sys.exit(code)
        return
    config = json.loads((studio.parent / "Campaign/production.json").read_text())
    if "storage" not in config:
        raise ValueError(
            "This command requires managed storage. For local projects, use "
            "./comic files or run python3 tools/comic.py --help from Studio."
        )
    storage = config["storage"]
    if action == "setup":
        install(studio, "assets", "3.12")
        install(studio, "lettering", "3.12")
    if action in ("setup", "restore"):
        restore(studio, storage)
        doctor(studio, config)
    elif action == "save":
        check_profiles(studio)
        save(studio, storage)
    elif action == "doctor":
        doctor(studio, config)
    elif action == "blender":
        install(studio, "blender", "cpython-3.13-macos-aarch64-none")
        if not blender_ready(studio):
            raise ValueError("Blender import failed. Check the Apple Silicon runtime.")
    elif action == "proof":
        run(
            [
                studio / ".lettering/bin/python",
                "runtime/smoke.py",
                studio,
                config["edition"],
                *(rest or [config["proof_page"]]),
            ],
            studio,
        )
    elif action in ("ready", "preview", "run"):
        for name, default in config.get("preview", {}).items():
            if name in ("bucket", "region", "keychain_service"):
                os.environ.setdefault("COMIC_PREVIEW_" + name.upper(), default)
        if os.environ.get("COMIC_PREVIEW_BUCKET") == storage["bucket"]:
            raise ValueError("Preview and production must use separate buckets.")
        check_profiles(studio)
        command = rest if action == "run" else [action, config["edition"], *rest]
        if (
            command
            and command[0] in ("stage", "geometry")
            and "--python" not in command
        ):
            command.extend(["--python", ".blender/bin/python"])
        run([studio / ".lettering/bin/python", "tools/comic.py", *command], studio)
    else:
        raise ValueError("Unknown action. Run ./comic help.")


if __name__ == "__main__":
    try:
        with (STUDIO / ".workspace.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            main(STUDIO, sys.argv[1:])
    except (ValueError, OSError, KeyError, subprocess.CalledProcessError) as exc:
        sys.exit(f"Studio: {exc}")
