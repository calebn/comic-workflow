from __future__ import annotations

from contextlib import redirect_stdout
import fcntl
import hashlib
import http.client
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
from tempfile import TemporaryDirectory
import threading
import time
import unittest
from unittest.mock import patch
import urllib.error
import urllib.request
import zipfile

import mpfb

REPO_ROOT = Path(__file__).resolve().parents[1]
REAL_MANIFEST = REPO_ROOT / "runtime/mpfb.json"


def _git(args: list[str], cwd: Path) -> str:
    return subprocess.check_output(
        ["git", *args],
        cwd=cwd,
        text=True,
        stderr=subprocess.PIPE,
    ).strip()


def _init_local_mpfb_repo(path: Path) -> tuple[str, str]:
    path.mkdir(parents=True, exist_ok=True)
    _git(["init"], path)
    _git(["config", "user.email", "test@example.com"], path)
    _git(["config", "user.name", "Test User"], path)
    pkg = path / "src/mpfb"
    pkg.mkdir(parents=True)
    (pkg / "__init__.py").write_text("VERSION = 'v1'\n", encoding="utf-8")
    _git(["add", "src/mpfb/__init__.py"], path)
    _git(["commit", "-m", "v1"], path)
    commit1 = _git(["rev-parse", "HEAD"], path)

    (pkg / "__init__.py").write_text("VERSION = 'v2'\n", encoding="utf-8")
    _git(["add", "src/mpfb/__init__.py"], path)
    _git(["commit", "-m", "v2"], path)
    commit2 = _git(["rev-parse", "HEAD"], path)
    return commit1, commit2


def _make_zip_bytes(entries: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, data in entries.items():
            zf.writestr(name, data)
    return buf.getvalue()


class MpfbManifestTests(unittest.TestCase):
    def test_load_real_manifest(self):
        manifest = mpfb.load_manifest(REAL_MANIFEST)
        self.assertEqual(manifest.schema_version, 1)
        self.assertEqual(manifest.mpfb2.ref, "v2.0.18")
        self.assertEqual(
            manifest.mpfb2.commit,
            "d0a32e57a7f915cb2f2b95410e2117648c7bbb7e",
        )
        self.assertEqual(len(manifest.packs), 13)
        self.assertIn("makehuman_system_assets", manifest.packs)
        self.assertIn("bodyparts05", manifest.packs)
        self.assertIn("suits02", manifest.packs)
        self.assertIn("nose01", manifest.packs)
        self.assertIn("cheek01", manifest.packs)
        for pack in manifest.packs.values():
            self.assertEqual(pack.license, "CC0-1.0")
            self.assertTrue(pack.url.startswith("https://"))
            self.assertGreater(pack.size, 0)
            self.assertEqual(len(pack.sha256), 64)

    def _mutated_manifest_file(self, tmp_dir: Path, mutator) -> Path:
        data = json.loads(REAL_MANIFEST.read_text(encoding="utf-8"))
        mutator(data)
        target = tmp_dir / "mpfb.json"
        target.write_text(json.dumps(data), encoding="utf-8")
        return target

    def test_rejects_bad_commit_and_sha256(self):
        with TemporaryDirectory() as tmp:
            path = self._mutated_manifest_file(
                Path(tmp), lambda d: d["mpfb2"].__setitem__("commit", "not-a-sha")
            )
            with self.assertRaisesRegex(ValueError, "commit"):
                mpfb.load_manifest(path)

            path2 = self._mutated_manifest_file(
                Path(tmp),
                lambda d: d["packs"]["ears01"].__setitem__("sha256", "z" * 64),
            )
            with self.assertRaisesRegex(ValueError, "sha256"):
                mpfb.load_manifest(path2)

    def test_rejects_bad_urls_sizes_and_filenames(self):
        with TemporaryDirectory() as tmp:
            for bad_url in ("http://example.com/ears01.zip", "https:///missing-host.zip"):
                path = self._mutated_manifest_file(
                    Path(tmp),
                    lambda d, u=bad_url: d["packs"]["ears01"].__setitem__("url", u),
                )
                with self.assertRaisesRegex(ValueError, "https://|host"):
                    mpfb.load_manifest(path)

            for bad_name in ("../evil.zip", "sub/evil.zip", "..", "a..b.zip", "a\\b.zip"):
                path = self._mutated_manifest_file(
                    Path(tmp),
                    lambda d, n=bad_name: d["packs"]["ears01"].__setitem__("filename", n),
                )
                with self.assertRaisesRegex(ValueError, "filename"):
                    mpfb.load_manifest(path)

            for bad_size in (0, -5, True):
                path = self._mutated_manifest_file(
                    Path(tmp),
                    lambda d, s=bad_size: d["packs"]["ears01"].__setitem__("size", s),
                )
                with self.assertRaisesRegex(ValueError, "size"):
                    mpfb.load_manifest(path)

            dup_path = self._mutated_manifest_file(
                Path(tmp),
                lambda d: d["packs"]["ears01"].__setitem__("filename", "gloves01_cc0.zip"),
            )
            with self.assertRaisesRegex(ValueError, "Duplicate pack filename"):
                mpfb.load_manifest(dup_path)

            schema_path = self._mutated_manifest_file(
                Path(tmp), lambda d: d.__setitem__("schema_version", 2)
            )
            with self.assertRaisesRegex(ValueError, "schema_version"):
                mpfb.load_manifest(schema_path)


class MpfbZipAndHelperTests(unittest.TestCase):
    def test_assets_root_env_override_and_default(self):
        default = mpfb.assets_root({})
        self.assertEqual(default, Path.home() / ".cache/comic-workflow/mpfb-assets")

        with TemporaryDirectory() as tmp:
            override = mpfb.assets_root({"COMIC_MPFB_ASSETS": str(Path(tmp) / "assets")})
            self.assertEqual(override, (Path(tmp) / "assets").resolve())

    def test_safe_extract_zip_rejects_traversal_and_absolute_without_partial_writes(self):
        bad_names = (
            "../escape.txt",
            "sub/../../escape.txt",
            "/abs/path.txt",
            "C:\\windows\\evil.txt",
            "..\\backslash_escape.txt",
        )
        for bad_name in bad_names:
            with TemporaryDirectory() as tmp:
                root = Path(tmp)
                zpath = root / "bad.zip"
                dest = root / "dest"
                with zipfile.ZipFile(zpath, "w") as zf:
                    zf.writestr("safe/ok.txt", b"should not extract")
                    zf.writestr(bad_name, b"evil")

                with self.assertRaisesRegex(ValueError, "Unsafe zip member"):
                    mpfb.safe_extract_zip(zpath, dest)
                self.assertFalse((dest / "safe/ok.txt").exists())

    def test_safe_extract_zip_rejects_symlinks_without_partial_writes(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            outside = root / "outside"
            outside.mkdir()

            # Case 1: symlink entry inside zip targeting outside dest_dir.
            dest1 = root / "dest1"
            zpath1 = root / "symlink_escape.zip"
            with zipfile.ZipFile(zpath1, "w") as zf:
                zf.writestr("safe/before.txt", b"should not extract")
                info = zipfile.ZipInfo("link_out")
                info.create_system = 3  # Unix
                info.external_attr = (stat.S_IFLNK | 0o777) << 16
                zf.writestr(info, "../outside/secret.txt")
            with self.assertRaisesRegex(ValueError, "symlink entries are not permitted"):
                mpfb.safe_extract_zip(zpath1, dest1)
            self.assertFalse((dest1 / "safe/before.txt").exists())
            self.assertFalse((dest1 / "link_out").exists())

            # Case 2: archive symlink (even within dest) + nested write rejected before any write.
            dest2 = root / "dest2"
            zpath2 = root / "symlink_chain.zip"
            with zipfile.ZipFile(zpath2, "w") as zf:
                zf.writestr("safe/before.txt", b"should not extract")
                info = zipfile.ZipInfo("subdir")
                info.create_system = 3
                info.external_attr = (stat.S_IFLNK | 0o777) << 16
                zf.writestr(info, "real_sub")
                zf.writestr("subdir/payload.txt", b"via symlink")
            with self.assertRaisesRegex(ValueError, "symlink entries are not permitted"):
                mpfb.safe_extract_zip(zpath2, dest2)
            self.assertFalse((dest2 / "safe/before.txt").exists())
            self.assertFalse((dest2 / "subdir").exists())

            # Case 3: invalid UTF-8 symlink target bytes rejected with zero files written.
            dest3 = root / "dest3"
            zpath3 = root / "symlink_bad_utf8.zip"
            with zipfile.ZipFile(zpath3, "w") as zf:
                zf.writestr("safe/before.txt", b"should not extract")
                info = zipfile.ZipInfo("bad_utf8_link")
                info.create_system = 3
                info.external_attr = (stat.S_IFLNK | 0o777) << 16
                zf.writestr(info, b"\xff\xfe/bad")
            with self.assertRaisesRegex(ValueError, "symlink entries are not permitted"):
                mpfb.safe_extract_zip(zpath3, dest3)
            self.assertFalse((dest3 / "safe/before.txt").exists())
            self.assertFalse((dest3 / "bad_utf8_link").exists())

            # Case 4: pre-existing symlink on disk escaping dest_dir.
            dest4 = root / "dest4"
            dest4.mkdir()
            (dest4 / "escape_dir").symlink_to(outside)
            zpath4 = root / "disk_symlink.zip"
            zpath4.write_bytes(_make_zip_bytes({"escape_dir/pwn.txt": b"pwn"}))
            with self.assertRaisesRegex(ValueError, "symlink escaping"):
                mpfb.safe_extract_zip(zpath4, dest4)
            self.assertFalse((outside / "pwn.txt").exists())

    def test_safe_extract_zip_clean_extraction(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            zpath = root / "good.zip"
            dest = root / "data"
            zpath.write_bytes(
                _make_zip_bytes(
                    {
                        "clothes/shirt/shirt.mhclo": b"shirt",
                        "hair/bob/bob.mhclo": b"bob",
                    }
                )
            )
            mpfb.safe_extract_zip(zpath, dest)
            self.assertEqual((dest / "clothes/shirt/shirt.mhclo").read_bytes(), b"shirt")
            self.assertEqual((dest / "hair/bob/bob.mhclo").read_bytes(), b"bob")


class MpfbGitAndPackServerTests(unittest.TestCase):
    def _start_pack_server(self, routes: dict[str, bytes]):
        state: dict[str, object] = {"requests": [], "mode": "ok"}

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                reqs = state["requests"]
                assert isinstance(reqs, list)
                reqs.append((self.headers.get("Host"), self.path))
                if self.path == "/downgrade":
                    self.send_response(302)
                    self.send_header("Location", "http://insecure.invalid/pack.zip")
                    self.end_headers()
                    return
                if self.path == "/missing":
                    self.send_response(404)
                    self.end_headers()
                    return
                payload = routes.get(self.path)
                if payload is None:
                    self.send_response(404)
                    self.end_headers()
                    return

                mode = state["mode"]
                if mode == "short_corrupt":
                    body = b"short"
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

        return patch.object(mpfb.urllib.request, "build_opener", side_effect=build_local_opener)

    def test_sync_mpfb_repo_symlink_idempotent_update_and_dirty_refusal(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            upstream = root / "upstream"
            commit1, commit2 = _init_local_mpfb_repo(upstream)
            fake_https = "https://example.invalid/mpfb2.git"
            studio = root / "Studio"
            studio.mkdir()
            mpfb_dir = studio / ".mpfb"
            mpfb_dir.mkdir()
            stale_dir = mpfb_dir / ".repo.stale"
            stale_dir.mkdir()
            (stale_dir / "old.txt").write_text("stale", encoding="utf-8")

            env_override = {
                "GIT_CONFIG_COUNT": "1",
                "GIT_CONFIG_KEY_0": f"url.{upstream.as_uri()}.insteadOf",
                "GIT_CONFIG_VALUE_0": fake_https,
            }
            with patch.dict(os.environ, env_override):
                pin1 = mpfb.RepoPin(repo=fake_https, commit=commit1, ref="v1")
                repo_dir = mpfb.sync_mpfb_repo(studio, pin1)
                self.assertEqual(repo_dir, studio / ".mpfb/repo")
                self.assertFalse(stale_dir.exists())
                self.assertEqual(_git(["rev-parse", "HEAD"], repo_dir), commit1)

                addon_link = studio / ".mpfb/scripts/addons/mpfb"
                self.assertTrue(addon_link.is_symlink())
                self.assertEqual(os.readlink(addon_link), "../../repo/src/mpfb")
                self.assertEqual(
                    (addon_link / "__init__.py").read_text(encoding="utf-8"),
                    "VERSION = 'v1'\n",
                )

                # Rerun is idempotent and fixes drifted symlink.
                addon_link.unlink()
                addon_link.symlink_to("../../wrong/target")
                mpfb.sync_mpfb_repo(studio, pin1)
                self.assertEqual(os.readlink(addon_link), "../../repo/src/mpfb")

                # Advance to commit2.
                pin2 = mpfb.RepoPin(repo=fake_https, commit=commit2, ref="v2")
                mpfb.sync_mpfb_repo(studio, pin2)
                self.assertEqual(_git(["rev-parse", "HEAD"], repo_dir), commit2)
                self.assertEqual(
                    (addon_link / "__init__.py").read_text(encoding="utf-8"),
                    "VERSION = 'v2'\n",
                )

                # Dirty repo refuses sync.
                (repo_dir / "src/mpfb/__init__.py").write_text("dirty\n", encoding="utf-8")
                with self.assertRaisesRegex(ValueError, "local modifications"):
                    mpfb.sync_mpfb_repo(studio, pin1)

    def test_ensure_pack_cache_corrupt_downgrade_and_lock_contention(self):
        payload = _make_zip_bytes({"clothes/item.txt": b"mesh-data" * 50})
        digest = hashlib.sha256(payload).hexdigest()
        port, state = self._start_pack_server({"/pack.zip": payload})
        reqs = state["requests"]
        assert isinstance(reqs, list)

        spec = mpfb.PackSpec(
            id="test_pack",
            filename="test_pack_cc0.zip",
            url="https://files.invalid/pack.zip",
            size=len(payload),
            sha256=digest,
            license="CC0-1.0",
        )
        downgrade_spec = mpfb.PackSpec(
            id="downgrade_pack",
            filename="downgrade_cc0.zip",
            url="https://files.invalid/downgrade",
            size=len(payload),
            sha256=digest,
            license="CC0-1.0",
        )

        with TemporaryDirectory() as tmp:
            assets_dir = Path(tmp) / "assets"
            assets_dir.mkdir(parents=True)
            target = assets_dir / spec.filename
            stale_part = assets_dir / f".{spec.filename}.stale.part"
            stale_part.write_bytes(b"stale")
            target.write_bytes(b"X" * len(payload))

            with self._patch_https_to_local(port):
                # Corrupt same-size file triggers clean re-download and cleans stale .part.
                out = mpfb.ensure_pack(spec, assets_dir)
                self.assertEqual(out, target)
                self.assertEqual(out.read_bytes(), payload)
                self.assertFalse(stale_part.exists())
                self.assertEqual(list(assets_dir.glob("*.part")), [])
                self.assertEqual(len(reqs), 1)

                # Cache hit skips HTTP.
                out2 = mpfb.ensure_pack(spec, assets_dir)
                self.assertEqual(out2, target)
                self.assertEqual(len(reqs), 1)

                # Short corrupt download cleans .part.
                target.unlink()
                state["mode"] = "short_corrupt"
                with self.assertRaisesRegex(ValueError, "size"):
                    mpfb.ensure_pack(spec, assets_dir)
                self.assertFalse(target.exists())
                self.assertEqual(list(assets_dir.glob("*.part")), [])

                # Same-size sha256 mismatch cleans .part.
                state["mode"] = "same_size_corrupt"
                with self.assertRaisesRegex(ValueError, "sha256"):
                    mpfb.ensure_pack(spec, assets_dir)
                self.assertFalse(target.exists())
                self.assertEqual(list(assets_dir.glob("*.part")), [])

                # HTTPS -> HTTP downgrade rejected.
                state["mode"] = "ok"
                with self.assertRaisesRegex(ValueError, "non-HTTPS redirect"):
                    mpfb.ensure_pack(downgrade_spec, assets_dir)
                self.assertFalse((assets_dir / downgrade_spec.filename).exists())
                self.assertEqual(list(assets_dir.glob("*.part")), [])

                # Per-pack lock contention: waiter reuses file populated by lock holder.
                reqs.clear()
                lock_path = assets_dir / f".{spec.filename}.lock"
                errors: list[BaseException] = []
                results: list[Path] = []

                def run_worker() -> None:
                    try:
                        results.append(mpfb.ensure_pack(spec, assets_dir))
                    except BaseException as exc:
                        errors.append(exc)

                with lock_path.open("a+", encoding="utf-8") as lock_file:
                    fcntl.flock(lock_file, fcntl.LOCK_EX)
                    worker = threading.Thread(target=run_worker)
                    worker.start()
                    time.sleep(0.05)
                    self.assertTrue(worker.is_alive())
                    target.write_bytes(payload)
                    fcntl.flock(lock_file, fcntl.LOCK_UN)
                worker.join(timeout=5)
                self.assertFalse(worker.is_alive())
                self.assertEqual(errors, [])
                self.assertEqual(results, [target])
                self.assertEqual(reqs, [])

    def test_install_extraction_markers_ready_and_cli_status(self):
        pack1_bytes = _make_zip_bytes({"clothes/coat.txt": b"coat"})
        pack2_bytes = _make_zip_bytes({"hair/short.txt": b"short"})
        port, state = self._start_pack_server(
            {"/pack1.zip": pack1_bytes, "/pack2.zip": pack2_bytes}
        )
        reqs = state["requests"]
        assert isinstance(reqs, list)

        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            upstream = root / "upstream"
            commit1, _ = _init_local_mpfb_repo(upstream)
            fake_https = "https://example.invalid/mpfb2.git"
            studio = root / "Studio"
            (studio / "runtime").mkdir(parents=True)
            assets_dir = root / "mpfb-assets"

            manifest_data = {
                "schema_version": 1,
                "mpfb2": {"repo": fake_https, "ref": "v1", "commit": commit1},
                "packs": {
                    "pack1": {
                        "filename": "pack1_cc0.zip",
                        "url": "https://files.invalid/pack1.zip",
                        "size": len(pack1_bytes),
                        "sha256": hashlib.sha256(pack1_bytes).hexdigest(),
                        "license": "CC0-1.0",
                    },
                    "pack2": {
                        "filename": "pack2_cc0.zip",
                        "url": "https://files.invalid/pack2.zip",
                        "size": len(pack2_bytes),
                        "sha256": hashlib.sha256(pack2_bytes).hexdigest(),
                        "license": "CC0-1.0",
                    },
                },
            }
            (studio / "runtime/mpfb.json").write_text(
                json.dumps(manifest_data), encoding="utf-8"
            )

            env_override = {
                "GIT_CONFIG_COUNT": "1",
                "GIT_CONFIG_KEY_0": f"url.{upstream.as_uri()}.insteadOf",
                "GIT_CONFIG_VALUE_0": fake_https,
                "COMIC_MPFB_ASSETS": str(assets_dir),
            }
            with patch.dict(os.environ, env_override), self._patch_https_to_local(port):
                # Uninstalled status exits 1.
                buf = io.StringIO()
                with redirect_stdout(buf):
                    code = mpfb.cli(studio, ["status"])
                self.assertEqual(code, 1)
                report = json.loads(buf.getvalue())
                self.assertFalse(report["ready"])
                self.assertFalse(report["repo_ready"])
                self.assertFalse(report["assets_ready"])
                self.assertEqual(report["assets_dir"], str(assets_dir.resolve()))
                self.assertIn("pack1", report["packs"])

                # setup --skip-assets installs repo only; status still exits 1.
                buf_skip = io.StringIO()
                with redirect_stdout(buf_skip):
                    code_skip = mpfb.cli(studio, ["setup", "--skip-assets"])
                self.assertEqual(code_skip, 0)
                self.assertEqual(reqs, [])
                self.assertFalse(mpfb.ready(studio))

                buf_mid = io.StringIO()
                with redirect_stdout(buf_mid):
                    code_mid = mpfb.cli(studio, ["status"])
                self.assertEqual(code_mid, 1)
                mid_report = json.loads(buf_mid.getvalue())
                self.assertTrue(mid_report["repo_ready"])
                self.assertFalse(mid_report["assets_ready"])
                self.assertFalse(mid_report["ready"])

                # Full setup downloads and extracts both packs, writing markers.
                summary = mpfb.install(studio)
                self.assertEqual(len(reqs), 2)
                self.assertFalse(summary["skip_assets"])
                self.assertTrue(mpfb.ready(studio))
                self.assertEqual(
                    (assets_dir / "data/clothes/coat.txt").read_bytes(), b"coat"
                )
                self.assertEqual(
                    (assets_dir / "data/hair/short.txt").read_bytes(), b"short"
                )
                for pack_info in manifest_data["packs"].values():
                    self.assertTrue(
                        (assets_dir / f".extracted.{pack_info['sha256']}").is_file()
                    )

                # Status now exits 0.
                buf_ok = io.StringIO()
                with redirect_stdout(buf_ok):
                    code_ok = mpfb.cli(studio, ["status"])
                self.assertEqual(code_ok, 0)
                ok_report = json.loads(buf_ok.getvalue())
                self.assertTrue(ok_report["ready"])
                self.assertTrue(ok_report["repo_ready"])
                self.assertTrue(ok_report["assets_ready"])

                # Rerun skips both HTTP downloads and zip extraction.
                reqs.clear()
                with patch.object(mpfb, "safe_extract_zip") as extract_mock:
                    mpfb.install(studio)
                    extract_mock.assert_not_called()
                self.assertEqual(reqs, [])

                # Deleting data/ invalidates ready() and forces re-extraction on assets subcommand.
                shutil.rmtree(assets_dir / "data")
                self.assertFalse(mpfb.ready(studio))
                with redirect_stdout(io.StringIO()):
                    self.assertEqual(mpfb.cli(studio, ["assets"]), 0)
                self.assertTrue(mpfb.ready(studio))
                self.assertEqual(
                    (assets_dir / "data/clothes/coat.txt").read_bytes(), b"coat"
                )

                # Drifted addon symlink (even with __init__.py) fails ready() and status.
                alt_addon = studio / ".mpfb/alt_mpfb"
                alt_addon.mkdir()
                (alt_addon / "__init__.py").write_text("VERSION = 'alt'\n", encoding="utf-8")
                addon_link = studio / ".mpfb/scripts/addons/mpfb"
                addon_link.unlink()
                addon_link.symlink_to("../../alt_mpfb")
                self.assertFalse(mpfb.ready(studio))
                buf_drift = io.StringIO()
                with redirect_stdout(buf_drift):
                    code_drift = mpfb.cli(studio, ["status"])
                self.assertEqual(code_drift, 1)
                drift_report = json.loads(buf_drift.getvalue())
                self.assertFalse(drift_report["addon_linked"])
                self.assertFalse(drift_report["repo_ready"])
                self.assertFalse(drift_report["ready"])

                # Rerun setup repairs the drifted symlink.
                mpfb.install(studio)
                self.assertTrue(mpfb.ready(studio))
                self.assertEqual(os.readlink(addon_link), mpfb.ADDON_LINK_TARGET)

    def test_sync_assets_serializes_shared_data_lock(self):
        pack_bytes = _make_zip_bytes({"clothes/coat.txt": b"coat"})
        digest = hashlib.sha256(pack_bytes).hexdigest()
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            assets_dir = root / "assets"
            assets_dir.mkdir(parents=True)
            zip_path = assets_dir / "pack_cc0.zip"
            zip_path.write_bytes(pack_bytes)

            manifest = mpfb.MpfbManifest(
                schema_version=1,
                mpfb2=mpfb.RepoPin(
                    repo="https://example.invalid/mpfb2.git",
                    commit="a" * 40,
                ),
                packs={
                    "pack": mpfb.PackSpec(
                        id="pack",
                        filename="pack_cc0.zip",
                        url="https://files.invalid/pack.zip",
                        size=len(pack_bytes),
                        sha256=digest,
                        license="CC0-1.0",
                    )
                },
            )

            errors: list[BaseException] = []
            results: list[dict[str, str]] = []

            def run_sync() -> None:
                try:
                    results.append(mpfb._sync_assets(manifest, assets_dir))
                except BaseException as exc:
                    errors.append(exc)

            data_lock_path = assets_dir / ".data.lock"
            with patch.object(
                mpfb, "safe_extract_zip", wraps=mpfb.safe_extract_zip
            ) as extract_spy:
                with data_lock_path.open("a+", encoding="utf-8") as lock_file:
                    fcntl.flock(lock_file, fcntl.LOCK_EX)
                    worker = threading.Thread(target=run_sync)
                    worker.start()
                    time.sleep(0.05)
                    self.assertTrue(worker.is_alive())
                    self.assertEqual(extract_spy.call_count, 0)
                    # Simulate lock holder completing data/ extraction and marker write.
                    mpfb.safe_extract_zip(zip_path, assets_dir / "data")
                    mpfb._atomic_write_text(
                        assets_dir / f".extracted.{digest}", f"pack {digest}\n"
                    )
                    fcntl.flock(lock_file, fcntl.LOCK_UN)
                worker.join(timeout=5)
                self.assertFalse(worker.is_alive())
                self.assertEqual(errors, [])
                self.assertEqual(results, [{"pack": str(zip_path)}])
                # Only the lock holder's extraction ran; waiter saw populated data + marker.
                self.assertEqual(extract_spy.call_count, 1)

    def test_cli_main_exits_nonzero_when_workspace_lock_held(self):
        with TemporaryDirectory() as tmp:
            studio = Path(tmp) / "Studio"
            runner = studio / "runtime/mpfb.py"
            runner.parent.mkdir(parents=True)
            shutil.copy(REPO_ROOT / "runtime/mpfb.py", runner)
            with (studio / ".workspace.lock").open("a", encoding="utf-8") as lock_file:
                fcntl.flock(lock_file, fcntl.LOCK_EX | fcntl.LOCK_NB)
                try:
                    proc = subprocess.run(
                        [sys.executable, "-B", str(runner), "status"],
                        capture_output=True,
                        text=True,
                    )
                    self.assertNotEqual(proc.returncode, 0)
                    self.assertIn("MPFB:", proc.stderr)
                finally:
                    fcntl.flock(lock_file, fcntl.LOCK_UN)
