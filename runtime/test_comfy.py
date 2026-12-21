from __future__ import annotations

import fcntl
import hashlib
import http.client
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys
from tempfile import TemporaryDirectory
import threading
import time
import unittest
from unittest.mock import patch
import urllib.error
import urllib.request
import zlib

import comfy

REPO_ROOT = Path(__file__).resolve().parents[1]
REAL_MANIFEST = REPO_ROOT / "runtime/comfy.json"


def _make_png(width: int, height: int) -> bytes:
    def chunk(tag: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(tag + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", crc)

    raw_rows = b"".join(b"\x00" + b"\x11\x22\x33" * width for _ in range(height))
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", ihdr)
        + chunk(b"IDAT", zlib.compress(raw_rows))
        + chunk(b"IEND", b"")
    )


def _git(args: list[str], cwd: Path) -> str:
    return subprocess.check_output(
        ["git", *args],
        cwd=cwd,
        text=True,
        stderr=subprocess.PIPE,
    ).strip()


def _init_local_repo(path: Path) -> tuple[str, str]:
    path.mkdir(parents=True, exist_ok=True)
    _git(["init"], path)
    _git(["config", "user.email", "test@example.com"], path)
    _git(["config", "user.name", "Test User"], path)
    (path / "main.py").write_text("print('v1')\n", encoding="utf-8")
    _git(["add", "main.py"], path)
    _git(["commit", "-m", "v1"], path)
    commit1 = _git(["rev-parse", "HEAD"], path)
    (path / "main.py").write_text("print('v2')\n", encoding="utf-8")
    _git(["add", "main.py"], path)
    _git(["commit", "-m", "v2"], path)
    commit2 = _git(["rev-parse", "HEAD"], path)
    return commit1, commit2


class ComfyManifestTests(unittest.TestCase):
    def test_load_real_manifest(self):
        manifest = comfy.load_manifest(REAL_MANIFEST)
        self.assertEqual(manifest.schema_version, 1)
        self.assertEqual(manifest.default_profile, "flux-schnell-gguf")
        self.assertEqual(len(manifest.comfyui.commit), 40)
        self.assertEqual(manifest.custom_nodes[0].name, "ComfyUI-GGUF")
        self.assertIn("flux-schnell-gguf", manifest.profiles)
        self.assertIn("flux-dev-gguf", manifest.profiles)
        self.assertEqual(manifest.profiles["flux-schnell-gguf"].sampler.guidance, 0.0)
        self.assertEqual(manifest.profiles["flux-dev-gguf"].sampler.guidance, 3.5)
        for model_id in manifest.profiles["flux-schnell-gguf"].models:
            self.assertIn(model_id, manifest.models)

    def _mutated_manifest_file(self, tmp_dir: Path, mutator) -> Path:
        data = json.loads(REAL_MANIFEST.read_text(encoding="utf-8"))
        mutator(data)
        target = tmp_dir / "comfy.json"
        target.write_text(json.dumps(data), encoding="utf-8")
        return target

    def test_rejects_bad_commit_sha(self):
        with TemporaryDirectory() as tmp:
            path = self._mutated_manifest_file(
                Path(tmp), lambda d: d["comfyui"].__setitem__("commit", "not-a-sha")
            )
            with self.assertRaisesRegex(ValueError, "commit"):
                comfy.load_manifest(path)

    def test_rejects_bad_sha256(self):
        with TemporaryDirectory() as tmp:
            path = self._mutated_manifest_file(
                Path(tmp),
                lambda d: d["models"]["flux-ae"].__setitem__("sha256", "*" * 64),
            )
            with self.assertRaisesRegex(ValueError, "sha256"):
                comfy.load_manifest(path)

    def test_rejects_path_traversal_filename(self):
        for bad_name in ("../evil.gguf", "sub/evil.gguf", "..", "a..b.gguf"):
            with TemporaryDirectory() as tmp:
                path = self._mutated_manifest_file(
                    Path(tmp),
                    lambda d, n=bad_name: d["models"]["flux-ae"].__setitem__(
                        "filename", n
                    ),
                )
                with self.assertRaisesRegex(ValueError, "filename"):
                    comfy.load_manifest(path)

    def test_rejects_invalid_subdir_and_non_https_url(self):
        with TemporaryDirectory() as tmp:
            path = self._mutated_manifest_file(
                Path(tmp),
                lambda d: d["models"]["flux-ae"].__setitem__("subdir", "checkpoints"),
            )
            with self.assertRaisesRegex(ValueError, "subdir"):
                comfy.load_manifest(path)

            path2 = self._mutated_manifest_file(
                Path(tmp),
                lambda d: d["models"]["flux-ae"].__setitem__(
                    "url", "http://example.com/ae.safetensors"
                ),
            )
            with self.assertRaisesRegex(ValueError, "https://"):
                comfy.load_manifest(path2)

    def test_rejects_unknown_profile_model_id(self):
        with TemporaryDirectory() as tmp:
            path = self._mutated_manifest_file(
                Path(tmp),
                lambda d: d["profiles"]["flux-schnell-gguf"]["models"].append(
                    "missing-model"
                ),
            )
            with self.assertRaisesRegex(ValueError, "unknown model ID"):
                comfy.load_manifest(path)

    def test_rejects_non_finite_sampler_numbers(self):
        for bad in (float("nan"), float("inf"), float("-inf")):
            with self.assertRaisesRegex(ValueError, "finite"):
                comfy.SamplerDefaults(
                    steps=4,
                    cfg=bad,
                    guidance=0.0,
                    sampler_name="euler",
                    scheduler="simple",
                )
        with TemporaryDirectory() as tmp:
            for token in ("NaN", "Infinity"):
                raw = REAL_MANIFEST.read_text(encoding="utf-8").replace(
                    '"guidance": 0.0', f'"guidance": {token}', 1
                )
                path = Path(tmp) / f"comfy-{token}.json"
                path.write_text(raw, encoding="utf-8")
                with self.assertRaisesRegex(ValueError, "finite"):
                    comfy.load_manifest(path)

    def test_rejects_missing_role_in_profile_models(self):
        with TemporaryDirectory() as tmp:
            path = self._mutated_manifest_file(
                Path(tmp),
                lambda d: d["profiles"]["flux-schnell-gguf"]["models"].remove(
                    "flux1-schnell-q4"
                ),
            )
            with self.assertRaisesRegex(ValueError, "must be listed in models"):
                comfy.load_manifest(path)

            path2 = self._mutated_manifest_file(
                Path(tmp),
                lambda d: d["profiles"]["flux-dev-gguf"]["models"].remove(
                    "flux-controlnet-union-pro-2"
                ),
            )
            with self.assertRaisesRegex(ValueError, "must be listed in models"):
                comfy.load_manifest(path2)

    def test_rejects_role_subdir_mismatch(self):
        with TemporaryDirectory() as tmp:
            path = self._mutated_manifest_file(
                Path(tmp),
                lambda d: d["models"]["flux1-schnell-q4"].__setitem__("subdir", "vae"),
            )
            with self.assertRaisesRegex(ValueError, "subdir"):
                comfy.load_manifest(path)


class ComfyHelpersTests(unittest.TestCase):
    def test_models_root_env_override_and_default(self):
        default = comfy.models_root({})
        self.assertEqual(default, Path.home() / ".cache/comic-workflow/comfy-models")

        with TemporaryDirectory() as tmp:
            override = comfy.models_root({"COMIC_COMFY_MODELS": str(Path(tmp) / "m")})
            self.assertEqual(override, (Path(tmp) / "m").resolve())

    def test_extra_model_paths_yaml_and_atomic_write(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            comfy_dir = root / ".comfyui"
            models_dir = root / "models"
            studio = root / "Studio"

            written = comfy.write_extra_model_paths(comfy_dir, models_dir, studio)
            self.assertEqual(written, comfy_dir / "extra_model_paths.yaml")
            text = written.read_text(encoding="utf-8")
            self.assertIn("comic_shared:", text)
            self.assertIn(f"base_path: {json.dumps(str(models_dir))}", text)
            self.assertIn("diffusion_models: unet", text)
            self.assertIn("text_encoders: clip", text)
            self.assertIn("loras: loras", text)
            self.assertIn("comic_campaign:", text)
            self.assertIn(f"base_path: {json.dumps(str(studio / 'Art/Models'))}", text)
            self.assertIn("loras: LoRAs", text)
            self.assertEqual(
                [p.name for p in comfy_dir.iterdir()], ["extra_model_paths.yaml"]
            )

    def test_find_uv_falls_back_or_raises(self):
        with TemporaryDirectory() as tmp:
            home = Path(tmp)
            local_uv = home / ".local/bin/uv"
            local_uv.parent.mkdir(parents=True)
            local_uv.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
            local_uv.chmod(0o755)
            with (
                patch.object(comfy.shutil, "which", return_value=None),
                patch.object(comfy.Path, "home", return_value=home),
            ):
                resolved = comfy.find_uv(system_candidates=())
                self.assertEqual(resolved, str(local_uv))

                local_uv.unlink()
                with self.assertRaisesRegex(ValueError, "uv is required"):
                    comfy.find_uv(system_candidates=())


class ComfyGitAndModelTests(unittest.TestCase):
    def test_sync_git_repo_clone_idempotent_update_and_dirty_refusal(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            upstream = root / "upstream"
            commit1, commit2 = _init_local_repo(upstream)

            fake_https = "https://example.invalid/comfy-test.git"
            dest = root / ".comfyui"
            env_override = {
                "GIT_CONFIG_COUNT": "1",
                "GIT_CONFIG_KEY_0": f"url.{upstream.as_uri()}.insteadOf",
                "GIT_CONFIG_VALUE_0": fake_https,
            }
            with patch.dict(os.environ, env_override):
                pin1 = comfy.RepoPin(repo=fake_https, commit=commit1, name="ComfyUI")
                comfy.sync_git_repo(dest, pin1)
                self.assertEqual(_git(["rev-parse", "HEAD"], dest), commit1)
                self.assertEqual((dest / "main.py").read_text(encoding="utf-8"), "print('v1')\n")

                # Idempotent rerun at the same commit.
                comfy.sync_git_repo(dest, pin1)
                self.assertEqual(_git(["rev-parse", "HEAD"], dest), commit1)

                # Advance to commit2.
                pin2 = comfy.RepoPin(repo=fake_https, commit=commit2, name="ComfyUI")
                comfy.sync_git_repo(dest, pin2)
                self.assertEqual(_git(["rev-parse", "HEAD"], dest), commit2)
                self.assertEqual((dest / "main.py").read_text(encoding="utf-8"), "print('v2')\n")

                # Dirty working tree must refuse.
                (dest / "main.py").write_text("local edit\n", encoding="utf-8")
                with self.assertRaisesRegex(ValueError, "local modifications"):
                    comfy.sync_git_repo(dest, pin1)
                self.assertEqual(
                    (dest / "main.py").read_text(encoding="utf-8"), "local edit\n"
                )

    def test_sync_git_repo_cleans_stale_tmp_and_rejects_corrupt_git(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            upstream = root / "upstream"
            commit1, commit2 = _init_local_repo(upstream)
            fake_https = "https://example.invalid/comfy-test.git"
            dest = root / ".comfyui"
            stale_dir = root / "..comfyui.stale-tmp"
            stale_dir.mkdir()
            (stale_dir / "leftover.txt").write_text("stale", encoding="utf-8")
            keep_dir = root / ".comfy"
            keep_dir.mkdir()
            keep_file = root / "..comfyui.keep"
            keep_file.write_text("keep", encoding="utf-8")

            env_override = {
                "GIT_CONFIG_COUNT": "1",
                "GIT_CONFIG_KEY_0": f"url.{upstream.as_uri()}.insteadOf",
                "GIT_CONFIG_VALUE_0": fake_https,
            }
            with patch.dict(os.environ, env_override):
                pin1 = comfy.RepoPin(repo=fake_https, commit=commit1, name="ComfyUI")
                comfy.sync_git_repo(dest, pin1)
                self.assertFalse(stale_dir.exists())
                self.assertTrue(keep_dir.is_dir())
                self.assertTrue(keep_file.is_file())

                # _checkout_pinned falls back to `git fetch origin` when direct SHA fetch fails.
                (upstream / "main.py").write_text("print('v3')\n", encoding="utf-8")
                _git(["add", "main.py"], upstream)
                _git(["commit", "-m", "v3"], upstream)
                commit3 = _git(["rev-parse", "HEAD"], upstream)

                real_git = comfy._git
                seen_git_args: list[list[str]] = []

                def fake_git(args, cwd=None):
                    str_args = [str(a) for a in args]
                    seen_git_args.append(str_args)
                    if "fetch" in str_args and commit3 in str_args:
                        raise subprocess.CalledProcessError(1, ["git", *str_args])
                    return real_git(args, cwd=cwd)

                with patch.object(comfy, "_git", side_effect=fake_git):
                    comfy.sync_git_repo(dest, comfy.RepoPin(repo=fake_https, commit=commit3, name="ComfyUI"))
                self.assertEqual(_git(["rev-parse", "HEAD"], dest), commit3)
                self.assertTrue(
                    any(a[-2:] == ["fetch", "origin"] for a in seen_git_args)
                )

                # Corrupt .git raises ValueError instead of raw CalledProcessError.
                shutil.rmtree(dest / ".git")
                (dest / ".git").write_text("corrupt\n", encoding="utf-8")
                with self.assertRaisesRegex(ValueError, "corrupt"):
                    comfy.sync_git_repo(dest, pin1)

    def _start_model_server(self, payload: bytes):
        state: dict[str, object] = {
            "requests": [],
            "mode": "ok",
        }

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                requests_list = state["requests"]
                assert isinstance(requests_list, list)
                requests_list.append(
                    (
                        self.headers.get("Host"),
                        self.path,
                        self.headers.get("Authorization"),
                    )
                )
                if self.path == "/hf-redirect":
                    self.send_response(302)
                    self.send_header("Location", "https://cas-bridge.xethub.hf.co/blob")
                    self.end_headers()
                    return
                if self.path == "/downgrade":
                    self.send_response(302)
                    self.send_header("Location", "http://insecure.invalid/blob")
                    self.end_headers()
                    return
                if self.path == "/local-redirect":
                    self.send_response(302)
                    self.send_header("Location", f"http://127.0.0.1:{port}/blob")
                    self.end_headers()
                    return
                if self.path == "/missing":
                    self.send_response(404)
                    self.end_headers()
                    return

                mode = state["mode"]
                if mode == "short_corrupt":
                    body = b"corrupted"
                elif mode == "same_size_corrupt":
                    body = b"X" * len(payload)
                else:
                    body = payload
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, format, *args):
                return

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        port = server.server_address[1]
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.shutdown)
        self.addCleanup(server.server_close)
        return port, state

    def _patch_https_to_local(self, port: int):
        real_build_opener = urllib.request.build_opener

        class LocalHttpsHandler(urllib.request.HTTPSHandler):
            def https_open(self, req):
                return self.do_open(
                    lambda host, **kw: http.client.HTTPConnection("127.0.0.1", port, **kw),
                    req,
                )

        def build_local_opener(*handlers):
            return real_build_opener(*handlers, LocalHttpsHandler())

        return patch.object(comfy.urllib.request, "build_opener", side_effect=build_local_opener)

    def test_ensure_model_hf_token_scoping_redirects_and_downgrade(self):
        payload = b"gguf-test-weights-" * 2048
        digest = hashlib.sha256(payload).hexdigest()
        port, state = self._start_model_server(payload)
        requests_log = state["requests"]
        assert isinstance(requests_log, list)

        non_hf_spec = comfy.ModelSpec(
            id="non-hf",
            subdir="unet",
            filename="non-hf.gguf",
            url="https://models.invalid/blob",
            size=len(payload),
            sha256=digest,
            license="Apache-2.0",
        )
        hf_redirect_spec = comfy.ModelSpec(
            id="hf-redirect",
            subdir="unet",
            filename="hf.gguf",
            url="https://huggingface.co/hf-redirect",
            size=len(payload),
            sha256=digest,
            license="Apache-2.0",
        )
        downgrade_spec = comfy.ModelSpec(
            id="hf-downgrade",
            subdir="unet",
            filename="downgrade.gguf",
            url="https://huggingface.co/downgrade",
            size=len(payload),
            sha256=digest,
            license="Apache-2.0",
        )

        with TemporaryDirectory() as tmp:
            models_dir = Path(tmp) / "models"
            with self._patch_https_to_local(port), patch.dict(
                os.environ, {"HF_TOKEN": "hf_secret_123"}
            ):
                # 1. Non-HF host never receives HF_TOKEN.
                out_non_hf = comfy.ensure_model(non_hf_spec, models_dir)
                self.assertEqual(out_non_hf.read_bytes(), payload)
                self.assertEqual(requests_log[-1], ("models.invalid", "/blob", None))

                # 2. HF host receives HF_TOKEN initially, but redirect strips it.
                requests_log.clear()
                out_hf = comfy.ensure_model(hf_redirect_spec, models_dir)
                self.assertEqual(out_hf.read_bytes(), payload)
                self.assertEqual(len(requests_log), 2)
                self.assertEqual(
                    requests_log[0],
                    ("huggingface.co", "/hf-redirect", "Bearer hf_secret_123"),
                )
                self.assertEqual(
                    requests_log[1],
                    ("cas-bridge.xethub.hf.co", "/blob", None),
                )

                # 3. HTTPS -> HTTP redirect downgrade is rejected.
                with self.assertRaisesRegex(ValueError, "non-HTTPS redirect"):
                    comfy.ensure_model(downgrade_spec, models_dir)
                down_dir = models_dir / "unet"
                self.assertFalse((down_dir / "downgrade.gguf").exists())
                self.assertEqual(list(down_dir.glob("*.part")), [])

            # 4. Local http://127.0.0.1 -> http://127.0.0.1 redirect still works.
            local_opener = urllib.request.build_opener(comfy._SafeRedirectHandler())
            with local_opener.open(f"http://127.0.0.1:{port}/local-redirect", timeout=5) as resp:
                self.assertEqual(resp.read(), payload)

    def test_ensure_model_integrity_cache_redownload_and_stale_part_cleanup(self):
        payload = b"gguf-test-weights-" * 2048
        digest = hashlib.sha256(payload).hexdigest()
        port, state = self._start_model_server(payload)
        requests_log = state["requests"]
        assert isinstance(requests_log, list)

        spec = comfy.ModelSpec(
            id="test-unet",
            subdir="unet",
            filename="test.gguf",
            url="https://huggingface.co/test.gguf",
            size=len(payload),
            sha256=digest,
            license="Apache-2.0",
        )
        missing_spec = comfy.ModelSpec(
            id="missing-unet",
            subdir="unet",
            filename="missing.gguf",
            url="https://huggingface.co/missing",
            size=len(payload),
            sha256=digest,
            license="Apache-2.0",
        )

        with TemporaryDirectory() as tmp:
            models_dir = Path(tmp) / "models"
            target = models_dir / "unet/test.gguf"
            target.parent.mkdir(parents=True)
            stale_legacy = target.parent / "test.gguf.part"
            stale_unique = target.parent / ".test.gguf.old123.part"
            stale_legacy.write_bytes(b"stale1")
            stale_unique.write_bytes(b"stale2")
            # Pre-seed corrupt same-size cached file to verify re-download.
            target.write_bytes(b"X" * len(payload))

            with self._patch_https_to_local(port):
                out = comfy.ensure_model(spec, models_dir)
                self.assertEqual(out, target)
                self.assertEqual(out.read_bytes(), payload)
                self.assertFalse(stale_legacy.exists())
                self.assertFalse(stale_unique.exists())
                self.assertEqual(list(target.parent.glob("*.part")), [])
                self.assertEqual(len(requests_log), 1)

                # Cached valid file skips HTTP request.
                out2 = comfy.ensure_model(spec, models_dir)
                self.assertEqual(out2, target)
                self.assertEqual(len(requests_log), 1)

                # Short corrupt download cleans up .part.
                target.unlink()
                state["mode"] = "short_corrupt"
                with self.assertRaisesRegex(ValueError, "size"):
                    comfy.ensure_model(spec, models_dir)
                self.assertFalse(target.exists())
                self.assertEqual(list(target.parent.glob("*.part")), [])

                # Same-size SHA-256 mismatch cleans up .part.
                state["mode"] = "same_size_corrupt"
                with self.assertRaisesRegex(ValueError, "sha256"):
                    comfy.ensure_model(spec, models_dir)
                self.assertFalse(target.exists())
                self.assertEqual(list(target.parent.glob("*.part")), [])

                # HTTP 404 raises HTTPError and leaves no target/.part.
                with self.assertRaises(urllib.error.HTTPError):
                    comfy.ensure_model(missing_spec, models_dir)
                self.assertFalse((target.parent / "missing.gguf").exists())
                self.assertEqual(list(target.parent.glob("*.part")), [])

    def test_ensure_model_waits_for_lock_and_reuses_cached_file(self):
        payload = b"gguf-locked-weights-" * 1024
        digest = hashlib.sha256(payload).hexdigest()
        port, state = self._start_model_server(payload)
        requests_log = state["requests"]
        assert isinstance(requests_log, list)

        spec = comfy.ModelSpec(
            id="locked-unet",
            subdir="unet",
            filename="locked.gguf",
            url="https://huggingface.co/locked.gguf",
            size=len(payload),
            sha256=digest,
            license="Apache-2.0",
        )

        with TemporaryDirectory() as tmp:
            models_dir = Path(tmp) / "models"
            target = models_dir / "unet/locked.gguf"
            target.parent.mkdir(parents=True)
            lock_path = target.parent / f".{target.name}.lock"

            result: list[Path] = []
            errors: list[BaseException] = []

            def worker() -> None:
                try:
                    result.append(comfy.ensure_model(spec, models_dir))
                except BaseException as exc:  # pragma: no cover - surfaced below
                    errors.append(exc)

            with self._patch_https_to_local(port):
                with lock_path.open("a+", encoding="utf-8") as lock_file:
                    fcntl.flock(lock_file, fcntl.LOCK_EX)
                    unlocked = False
                    try:
                        thread = threading.Thread(target=worker)
                        thread.start()
                        time.sleep(0.15)
                        self.assertTrue(thread.is_alive())
                        self.assertEqual(requests_log, [])

                        target.write_bytes(payload)
                    finally:
                        fcntl.flock(lock_file, fcntl.LOCK_UN)
                        unlocked = True
                    self.assertTrue(unlocked)

                thread.join(timeout=5)
                self.assertFalse(thread.is_alive())

            self.assertEqual(errors, [])
            self.assertEqual(result, [target])
            self.assertEqual(target.read_bytes(), payload)
            self.assertEqual(requests_log, [])


class ComfyWorkflowAndSmokeTests(unittest.TestCase):
    def test_build_flux_workflow_schnell_and_dev(self):
        manifest = comfy.load_manifest(REAL_MANIFEST)
        schnell = comfy.build_flux_workflow(
            manifest, "flux-schnell-gguf", "comic ink panel", width=512, height=512
        )
        self.assertEqual(schnell["1"]["class_type"], "UnetLoaderGGUF")
        self.assertEqual(
            schnell["1"]["inputs"]["unet_name"], "flux1-schnell-Q4_K_S.gguf"
        )
        self.assertEqual(schnell["2"]["class_type"], "DualCLIPLoaderGGUF")
        self.assertEqual(schnell["2"]["inputs"]["type"], "flux")
        self.assertEqual(
            schnell["2"]["inputs"]["clip_name1"], "t5-v1_1-xxl-encoder-Q4_K_M.gguf"
        )
        self.assertEqual(schnell["2"]["inputs"]["clip_name2"], "clip_l.safetensors")
        self.assertEqual(schnell["8"]["class_type"], "KSampler")
        self.assertEqual(schnell["8"]["inputs"]["steps"], 4)
        self.assertEqual(schnell["8"]["inputs"]["positive"], ["4", 0])
        self.assertNotIn("7", schnell)
        self.assertFalse(
            any(node["class_type"] == "FluxGuidance" for node in schnell.values())
        )
        self.assertEqual(schnell["10"]["class_type"], "SaveImage")

        dev = comfy.build_flux_workflow(
            manifest, "flux-dev-gguf", "hero study", width=640, height=512, steps=12
        )
        self.assertEqual(dev["1"]["inputs"]["unet_name"], "flux1-dev-Q4_K_S.gguf")
        self.assertEqual(dev["7"]["class_type"], "FluxGuidance")
        self.assertEqual(dev["7"]["inputs"]["guidance"], 3.5)
        self.assertEqual(dev["8"]["inputs"]["positive"], ["7", 0])
        self.assertEqual(dev["8"]["inputs"]["steps"], 12)
        self.assertEqual(dev["6"]["inputs"]["width"], 640)

        with self.assertRaisesRegex(ValueError, "multiples of 16"):
            comfy.build_flux_workflow(manifest, "flux-schnell-gguf", "bad", width=500)
        with self.assertRaisesRegex(ValueError, "Unknown ComfyUI profile"):
            comfy.build_flux_workflow(manifest, "unknown-profile", "bad")

    def test_ready_and_install_skip_models(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            studio = root / "Studio"
            studio.mkdir()
            up_comfy = root / "up-comfy"
            up_node = root / "up-node"
            comfy_c1, _ = _init_local_repo(up_comfy)
            node_c1, _ = _init_local_repo(up_node)

            manifest_data = json.loads(REAL_MANIFEST.read_text(encoding="utf-8"))
            manifest_data["comfyui"]["repo"] = "https://example.invalid/ComfyUI.git"
            manifest_data["comfyui"]["commit"] = comfy_c1
            manifest_data["custom_nodes"][0]["repo"] = "https://example.invalid/GGUF.git"
            manifest_data["custom_nodes"][0]["commit"] = node_c1
            (studio / "runtime").mkdir()
            (studio / "runtime/comfy.json").write_text(
                json.dumps(manifest_data), encoding="utf-8"
            )
            (studio / "runtime/comfy.lock").write_text("", encoding="utf-8")

            self.assertFalse(comfy.ready(studio, check_mps=False))

            fake_py = studio / ".comfy/bin/python"
            fake_py.parent.mkdir(parents=True)
            fake_py.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
            fake_py.chmod(0o755)

            env_override = {
                "GIT_CONFIG_COUNT": "2",
                "GIT_CONFIG_KEY_0": f"url.{up_comfy.as_uri()}.insteadOf",
                "GIT_CONFIG_VALUE_0": "https://example.invalid/ComfyUI.git",
                "GIT_CONFIG_KEY_1": f"url.{up_node.as_uri()}.insteadOf",
                "GIT_CONFIG_VALUE_1": "https://example.invalid/GGUF.git",
            }
            with (
                patch.dict(os.environ, env_override),
                patch.object(comfy, "install_venv", return_value=studio / ".comfy"),
            ):
                summary = comfy.install(
                    studio, skip_models=True, models_dir=root / "shared-models"
                )
                self.assertTrue(summary["skip_models"])
                self.assertEqual(summary["comfyui_commit"], comfy_c1)
                self.assertTrue((studio / ".comfyui/extra_model_paths.yaml").is_file())

                self.assertTrue(comfy.ready(studio, check_mps=False))
                fake_py.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
                self.assertFalse(comfy.ready(studio, check_mps=False))

                # Commit mismatch on ComfyUI or custom node marks runtime unready.
                fake_py.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
                self.assertTrue(comfy.ready(studio, check_mps=False))
                manifest_data["comfyui"]["commit"] = "0" * 40
                (studio / "runtime/comfy.json").write_text(
                    json.dumps(manifest_data), encoding="utf-8"
                )
                self.assertFalse(comfy.ready(studio, check_mps=False))

                manifest_data["comfyui"]["commit"] = comfy_c1
                manifest_data["custom_nodes"][0]["commit"] = "f" * 40
                (studio / "runtime/comfy.json").write_text(
                    json.dumps(manifest_data), encoding="utf-8"
                )
                self.assertFalse(comfy.ready(studio, check_mps=False))

    def _setup_mock_comfy_server_studio(
        self,
        root: Path,
        *,
        error_mode: bool = False,
        missing_gguf: bool = False,
        prompt_status: int = 200,
        transient_history_failures: int = 0,
        startup_statuses: tuple[int, ...] = (),
        history_statuses: tuple[int, ...] = (),
    ) -> Path:
        studio = root / "Studio"
        (studio / "runtime").mkdir(parents=True)
        shutil.copy(REAL_MANIFEST, studio / "runtime/comfy.json")
        (studio / ".comfy/bin").mkdir(parents=True)
        py_link = studio / ".comfy/bin/python"
        py_link.symlink_to(sys.executable)

        comfy_dir = studio / ".comfyui"
        comfy_dir.mkdir(parents=True)
        png_hex = _make_png(64, 64).hex()
        script = f"""
import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import sys

parser = argparse.ArgumentParser()
parser.add_argument("--listen", default="127.0.0.1")
parser.add_argument("--port", type=int, required=True)
parser.add_argument("--disable-auto-launch", action="store_true")
parser.add_argument("--output-directory", type=Path, required=True)
parser.add_argument("--fp32-vae", action="store_true")
args = parser.parse_args()
args.output_directory.mkdir(parents=True, exist_ok=True)
(args.output_directory / "server-meta.json").write_text(
    json.dumps({{
        "argv": sys.argv[1:],
        "fp32_vae": args.fp32_vae,
        "env_keys": sorted(os.environ.keys()),
    }}),
    encoding="utf-8",
)
PNG_BYTES = bytes.fromhex({png_hex!r})
ERROR_MODE = {error_mode!r}
MISSING_GGUF = {missing_gguf!r}
PROMPT_STATUS = {prompt_status!r}
TRANSIENT_FAILURES = {transient_history_failures!r}
STARTUP_STATUSES = {list(startup_statuses)!r}
HISTORY_STATUSES = {list(history_statuses)!r}
startup_calls = 0
history_calls = 0

class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        global startup_calls, history_calls
        if self.path == "/system_stats":
            startup_calls += 1
            if startup_calls <= len(STARTUP_STATUSES):
                code = STARTUP_STATUSES[startup_calls - 1]
                err = json.dumps({{"error": f"startup {{code}}"}}).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(err)))
                self.end_headers()
                self.wfile.write(err)
                return
            body = json.dumps({{"system": {{"os": "darwin"}}}}).encode()
        elif self.path == "/object_info/UnetLoaderGGUF":
            data = {{}} if MISSING_GGUF else {{"UnetLoaderGGUF": {{"name": "UnetLoaderGGUF"}}}}
            body = json.dumps(data).encode()
        elif self.path.startswith("/history/"):
            history_calls += 1
            if history_calls <= len(HISTORY_STATUSES):
                code = HISTORY_STATUSES[history_calls - 1]
                err = json.dumps({{"error": f"history {{code}}"}}).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(err)))
                self.end_headers()
                self.wfile.write(err)
                return
            if history_calls <= TRANSIENT_FAILURES:
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", "5")
                self.end_headers()
                self.wfile.write(b"{{bad!")
                return
            pid = self.path.split("/")[-1]
            if ERROR_MODE:
                payload = {{pid: {{"status": {{"status_str": "error", "messages": [["execution_error", {{"exception_message": "boom"}}]]}}}}}}
            else:
                out_file = args.output_directory / "comic_smoke_00001_.png"
                out_file.write_bytes(PNG_BYTES)
                payload = {{pid: {{"status": {{"status_str": "success", "completed": True}}, "outputs": {{"10": {{"images": [{{"filename": out_file.name, "subfolder": "", "type": "output"}}]}}}}}}}}
            body = json.dumps(payload).encode()
        else:
            self.send_response(404)
            self.end_headers()
            return
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        length = int(self.headers.get("Content-Length", "0"))
        _ = self.rfile.read(length)
        if PROMPT_STATUS != 200:
            body = json.dumps({{"error": "bad prompt input"}}).encode()
            self.send_response(PROMPT_STATUS)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        body = json.dumps({{"prompt_id": "smoke-123"}}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format, *args):
        return

ThreadingHTTPServer((args.listen, args.port), Handler).serve_forever()
"""
        (comfy_dir / "main.py").write_text(script, encoding="utf-8")
        return studio

    def test_smoke_runs_server_verifies_png_strips_env_and_writes_receipt(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            studio = self._setup_mock_comfy_server_studio(root, error_mode=False)
            out_dir = root / "out"
            secrets = {
                "HF_TOKEN": "hf_secret",
                "COMIC_ASSET_KEY": "asset_key",
                "COMIC_ASSET_SECRET": "asset_secret",
                "COMIC_ASSET_EXTRA": "asset_extra",
                "AWS_ACCESS_KEY_ID": "aws_key",
                "AWS_SECRET_ACCESS_KEY": "aws_secret",
                "AWS_SESSION_TOKEN": "aws_session",
            }
            with patch.dict(os.environ, {**secrets, "COMIC_KEEP_TEST_VAR": "keep"}):
                receipt = comfy.smoke(
                    studio, out_dir, width=64, height=64, steps=2, timeout=30
                )
            receipt_file = out_dir / "smoke-receipt.json"
            self.assertTrue(receipt_file.is_file())
            loaded = json.loads(receipt_file.read_text(encoding="utf-8"))
            self.assertEqual(loaded, receipt)
            self.assertEqual(receipt["profile"], "flux-schnell-gguf")
            self.assertEqual(receipt["width"], 64)
            self.assertEqual(receipt["height"], 64)
            self.assertEqual(receipt["steps"], 2)
            image_path = Path(receipt["image"])
            self.assertTrue(image_path.is_file())
            self.assertEqual(receipt["image_sha256"], comfy.sha256_file(image_path))

            meta = json.loads((out_dir / "server-meta.json").read_text(encoding="utf-8"))
            for key in secrets:
                self.assertNotIn(key, meta["env_keys"])
            self.assertIn("COMIC_KEEP_TEST_VAR", meta["env_keys"])
            if sys.platform == "darwin":
                self.assertTrue(meta["fp32_vae"])

    def test_smoke_surfaces_comfyui_execution_error(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            studio = self._setup_mock_comfy_server_studio(root, error_mode=True)
            with self.assertRaisesRegex(ValueError, "boom"):
                comfy.smoke(studio, root / "out", width=64, height=64, timeout=30)

    def test_smoke_missing_unet_loader_gguf(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            studio = self._setup_mock_comfy_server_studio(root, missing_gguf=True)
            with self.assertRaisesRegex(ValueError, "UnetLoaderGGUF"):
                comfy.smoke(studio, root / "out", width=64, height=64, timeout=30)

    def test_smoke_prompt_http_400_surfaces_body(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            studio = self._setup_mock_comfy_server_studio(root, prompt_status=400)
            with self.assertRaisesRegex(ValueError, "HTTP 400.*bad prompt input"):
                comfy.smoke(studio, root / "out", width=64, height=64, timeout=30)

    def test_smoke_retries_transient_history_errors(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            studio = self._setup_mock_comfy_server_studio(
                root, transient_history_failures=2
            )
            receipt = comfy.smoke(
                studio, root / "out", width=64, height=64, steps=2, timeout=30
            )
            self.assertTrue(Path(receipt["image"]).is_file())

    def test_smoke_history_retries_503_and_fails_fast_on_400(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            retry_studio = self._setup_mock_comfy_server_studio(
                root / "retry",
                startup_statuses=(503,),
                history_statuses=(503, 503),
            )
            receipt = comfy.smoke(
                retry_studio, root / "out-retry", width=64, height=64, steps=2, timeout=30
            )
            self.assertTrue(Path(receipt["image"]).is_file())

            fail_studio = self._setup_mock_comfy_server_studio(
                root / "fail",
                history_statuses=(400,),
            )
            started = time.monotonic()
            with self.assertRaisesRegex(ValueError, "HTTP 400.*history 400"):
                comfy.smoke(
                    fail_studio, root / "out-fail", width=64, height=64, steps=2, timeout=30
                )
            self.assertLess(time.monotonic() - started, 10.0)

            startup_fail_studio = self._setup_mock_comfy_server_studio(
                root / "startup-fail",
                startup_statuses=(400,),
            )
            started2 = time.monotonic()
            with self.assertRaisesRegex(ValueError, "HTTP 400.*startup 400"):
                comfy.smoke(
                    startup_fail_studio,
                    root / "out-startup-fail",
                    width=64,
                    height=64,
                    steps=2,
                    timeout=30,
                )
            self.assertLess(time.monotonic() - started2, 10.0)

    def test_extract_smoke_image_edge_cases(self):
        with TemporaryDirectory() as tmp:
            out_dir = Path(tmp) / "out"
            out_dir.mkdir()
            temp_png = out_dir / "temp.png"
            temp_png.write_bytes(_make_png(16, 16))
            real_png = out_dir / "real.png"
            real_png.write_bytes(_make_png(16, 16))

            # Non-output types are ignored; valid output is returned.
            found = comfy._extract_smoke_image(
                {
                    "10": {
                        "images": [
                            {"filename": "temp.png", "subfolder": "", "type": "temp"},
                            {"filename": "real.png", "subfolder": "", "type": "output"},
                        ]
                    }
                },
                out_dir,
            )
            self.assertEqual(found, real_png.resolve())

            # Only temp output fails cleanly.
            with self.assertRaisesRegex(ValueError, "without producing an output image"):
                comfy._extract_smoke_image(
                    {"10": {"images": [{"filename": "temp.png", "type": "temp"}]}},
                    out_dir,
                )

            # subfolder=None raises ValueError instead of TypeError.
            with self.assertRaisesRegex(ValueError, "subfolder"):
                comfy._extract_smoke_image(
                    {"10": {"images": [{"filename": "real.png", "subfolder": None}]}},
                    out_dir,
                )

            # Path escape raises ValueError.
            with self.assertRaisesRegex(ValueError, "escaped"):
                comfy._extract_smoke_image(
                    {
                        "10": {
                            "images": [
                                {"filename": "../../etc/passwd", "subfolder": ""}
                            ]
                        }
                    },
                    out_dir,
                )

    def test_cli_status_returns_nonzero_when_uninstalled_or_models_missing(self):
        import io
        from contextlib import redirect_stdout

        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            studio = root / "Studio"
            studio.mkdir()
            (studio / "runtime").mkdir()
            shutil.copy(REAL_MANIFEST, studio / "runtime/comfy.json")
            models_dir = root / "models"

            with patch.dict(os.environ, {"COMIC_COMFY_MODELS": str(models_dir)}):
                buf = io.StringIO()
                with redirect_stdout(buf):
                    rc = comfy.cli(studio, ["status"])
                self.assertEqual(rc, 1)
                report = json.loads(buf.getvalue())
                self.assertFalse(report["ready"])
                self.assertFalse(report["runtime_ready"])
                self.assertFalse(report["models_ready"])
                self.assertEqual(report["profile"], "flux-schnell-gguf")

                # Runtime ready but profile models missing must still exit 1.
                with patch.object(comfy, "ready", return_value=True):
                    buf2 = io.StringIO()
                    with redirect_stdout(buf2):
                        rc2 = comfy.cli(studio, ["status"])
                    self.assertEqual(rc2, 1)
                    report2 = json.loads(buf2.getvalue())
                    self.assertTrue(report2["runtime_ready"])
                    self.assertFalse(report2["models_ready"])
                    self.assertFalse(report2["ready"])

                    # When profile models exist with exact size, status exits 0.
                    manifest = comfy.load_manifest(studio / "runtime/comfy.json")
                    profile = manifest.profiles["flux-schnell-gguf"]
                    for model_id in profile.models:
                        spec = manifest.models[model_id]
                        p = models_dir / spec.subdir / spec.filename
                        p.parent.mkdir(parents=True, exist_ok=True)
                        with p.open("wb") as handle:
                            handle.truncate(spec.size)

                    buf3 = io.StringIO()
                    with redirect_stdout(buf3):
                        rc3 = comfy.cli(studio, ["status"])
                    self.assertEqual(rc3, 0)
                    report3 = json.loads(buf3.getvalue())
                    self.assertTrue(report3["runtime_ready"])
                    self.assertTrue(report3["models_ready"])
                    self.assertTrue(report3["ready"])

    def test_cli_smoke_forwards_timeout_and_768_defaults(self):
        import io
        from contextlib import redirect_stdout

        with TemporaryDirectory() as tmp:
            studio = Path(tmp) / "Studio"
            out_dir = Path(tmp) / "out"
            with patch.object(comfy, "smoke", return_value={"ok": True}) as smoke_mock:
                buf = io.StringIO()
                with redirect_stdout(buf):
                    rc = comfy.cli(
                        studio,
                        ["smoke", "--out", str(out_dir), "--timeout", "12"],
                    )
                self.assertEqual(rc, 0)
                self.assertEqual(smoke_mock.call_args.kwargs["timeout"], 12)
                self.assertEqual(smoke_mock.call_args.kwargs["width"], 768)
                self.assertEqual(smoke_mock.call_args.kwargs["height"], 768)

    def test_cli_main_exits_nonzero_when_workspace_lock_held(self):
        lock_path = REPO_ROOT / ".workspace.lock"
        with lock_path.open("a", encoding="utf-8") as lock_file:
            fcntl.flock(lock_file, fcntl.LOCK_EX)
            try:
                proc = subprocess.run(
                    [sys.executable, "-B", str(REPO_ROOT / "runtime/comfy.py"), "status"],
                    cwd=REPO_ROOT,
                    capture_output=True,
                    text=True,
                    timeout=10,
                )
            finally:
                fcntl.flock(lock_file, fcntl.LOCK_UN)
        self.assertNotEqual(proc.returncode, 0)
        self.assertEqual(proc.stdout, "")
        self.assertIn("Comfy:", proc.stderr)


if __name__ == "__main__":
    unittest.main()
