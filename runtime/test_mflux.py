from __future__ import annotations

from contextlib import redirect_stdout
import fcntl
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

import mflux

REPO_ROOT = Path(__file__).resolve().parents[1]
REAL_MANIFEST = REPO_ROOT / "runtime/mflux.json"


def _make_fake_venv(
    venv_dir: Path,
    *,
    versions: dict[str, str | None] | None = None,
    python_version: str = "3.12.9",
    bins: tuple[str, ...] = ("mflux-train", "mflux-generate-z-image-turbo"),
    executable: bool = True,
    metal_available: bool = True,
    empty_smoke: bool = False,
) -> Path:
    bin_dir = venv_dir / "bin"
    bin_dir.mkdir(parents=True, exist_ok=True)
    py_path = bin_dir / "python"
    pkg_versions = (
        {"mflux": "0.25.0", "mlx": "0.32.5", "pillow": "13.0.0"}
        if versions is None
        else versions
    )
    py_script = (
        f"#!{sys.executable}\n"
        "import json, sys\n"
        f"VERSIONS = {pkg_versions!r}\n"
        f"PY_VER = {python_version!r}\n"
        f"METAL_OK = {metal_available!r}\n"
        f"EMPTY_SMOKE = {empty_smoke!r}\n"
        "code = sys.argv[-1] if sys.argv else ''\n"
        "if 'md.version' in code and 'mlx.core' in code:\n"
        "    if not EMPTY_SMOKE:\n"
        "        print(json.dumps({\n"
        "            'ok': True,\n"
        "            'device': 'Device(gpu, 0)',\n"
        "            'metal_available': METAL_OK,\n"
        "            'device_info': {'device_name': 'Apple M2 Pro', 'architecture': 'applegpu_g14s'},\n"
        "            'versions': VERSIONS,\n"
        "        }))\n"
        "elif 'md.version' in code:\n"
        "    print(json.dumps({'python_version': PY_VER, 'packages': VERSIONS}))\n"
        "else:\n"
        "    print(PY_VER)\n"
    )
    py_path.write_text(py_script, encoding="utf-8")
    py_path.chmod(0o755)

    for name in bins:
        b = bin_dir / name
        b.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        b.chmod(0o755 if executable else 0o644)
    return py_path


class MfluxManifestTests(unittest.TestCase):
    def test_load_real_manifest(self):
        manifest = mflux.load_manifest()
        self.assertEqual(manifest.schema_version, 1)
        self.assertEqual(manifest.python_min, "3.12")
        self.assertEqual(
            manifest.venv_packages,
            {"mflux": "0.25.0", "mlx": "0.32.5", "pillow": "13.0.0"},
        )
        self.assertEqual(
            manifest.package_specs(),
            ("mflux==0.25.0", "mlx==0.32.5", "pillow==13.0.0"),
        )
        self.assertEqual(manifest.default_model.id, "z-image-turbo-q8")
        self.assertEqual(manifest.default_model.model, "z-image-turbo")
        self.assertEqual(
            manifest.default_model.repo,
            "mflux-community/z-image-turbo-mflux-q8",
        )
        self.assertEqual(manifest.default_model.license, "Apache-2.0")
        self.assertIsNone(manifest.default_model.quantize)
        self.assertEqual(manifest.default_model.guidance, 0.0)
        self.assertEqual(manifest.default_model.default_steps, 9)
        self.assertFalse(manifest.default_model.bake_lora)
        self.assertIn("44%", manifest.default_model.bake_lora_note)

        self.assertEqual(len(manifest.default_lora_targets), 4)
        self.assertEqual(
            [t.module_path for t in manifest.default_lora_targets],
            [
                "layers.{block}.attention.to_q",
                "layers.{block}.attention.to_k",
                "layers.{block}.attention.to_v",
                "layers.{block}.attention.to_out.0",
            ],
        )
        for target in manifest.default_lora_targets:
            self.assertEqual(target.blocks.start, 0)
            self.assertEqual(target.blocks.end, 30)
            self.assertEqual(target.rank, 16)
            self.assertEqual(target.alpha, 16.0)

    def _mutated_manifest(self, tmp_dir: Path, mutator) -> Path:
        data = json.loads(REAL_MANIFEST.read_text(encoding="utf-8"))
        mutator(data)
        target = tmp_dir / "mflux.json"
        target.write_text(json.dumps(data), encoding="utf-8")
        return target

    def test_rejects_bake_lora_true_and_invalid_schema(self):
        with TemporaryDirectory() as tmp:
            path = self._mutated_manifest(
                Path(tmp),
                lambda d: d["default_model"].__setitem__("bake_lora", True),
            )
            with self.assertRaisesRegex(ValueError, "bake_lora"):
                mflux.load_manifest(path)

            path2 = self._mutated_manifest(
                Path(tmp),
                lambda d: d.__setitem__("schema_version", 2),
            )
            with self.assertRaisesRegex(ValueError, "schema_version"):
                mflux.load_manifest(path2)

            path3 = self._mutated_manifest(
                Path(tmp),
                lambda d: d["default_model"].__setitem__("repo", "../evil"),
            )
            with self.assertRaisesRegex(ValueError, "repo"):
                mflux.load_manifest(path3)

    def test_rejects_bad_packages_and_lora_targets(self):
        with TemporaryDirectory() as tmp:
            for bad_pkg in ("bad pkg", "-leading", "trailing-", ".dot"):
                path = self._mutated_manifest(
                    Path(tmp),
                    lambda d, p=bad_pkg: d.__setitem__("venv_packages", {p: "1.0"}),
                )
                with self.assertRaisesRegex(ValueError, "package"):
                    mflux.load_manifest(path)

            for bad_ver in ("-1.0", ".1.0", "+1.0"):
                path_v = self._mutated_manifest(
                    Path(tmp),
                    lambda d, v=bad_ver: d.__setitem__("venv_packages", {"mflux": v}),
                )
                with self.assertRaisesRegex(ValueError, "version"):
                    mflux.load_manifest(path_v)

            path2 = self._mutated_manifest(
                Path(tmp),
                lambda d: d["default_lora_targets"][0].__setitem__("alpha", 0),
            )
            with self.assertRaisesRegex(ValueError, "alpha"):
                mflux.load_manifest(path2)

            path3 = self._mutated_manifest(
                Path(tmp),
                lambda d: d["default_lora_targets"][0]["blocks"].__setitem__("end", 0),
            )
            with self.assertRaisesRegex(ValueError, "blocks"):
                mflux.load_manifest(path3)


class MfluxHelpersAndPlatformTests(unittest.TestCase):
    def test_mflux_root_precedence(self):
        with TemporaryDirectory() as tmp:
            custom = Path(tmp) / "custom"
            env_dir = Path(tmp) / "env-home"
            self.assertEqual(
                mflux.mflux_root(root=custom, env={"COMIC_MFLUX_HOME": str(env_dir)}),
                custom.resolve(),
            )
            self.assertEqual(
                mflux.mflux_root(env={"COMIC_MFLUX_HOME": str(env_dir)}),
                env_dir.resolve(),
            )
            self.assertEqual(
                mflux.mflux_root(env={}),
                (Path.home() / ".cache/comic-workflow/mflux").resolve(),
            )

    def test_resolve_mflux_bin_validates_name_and_executable(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            for bad in ("", ".", "..", "../evil", "a/b", "a\\b", "x\x00y"):
                with self.assertRaises(ValueError):
                    mflux.resolve_mflux_bin(bad, root=root)

            with self.assertRaisesRegex(ValueError, "not found"):
                mflux.resolve_mflux_bin("mflux-train", root=root)

            _make_fake_venv(root / "venv", bins=("mflux-train",), executable=False)
            with self.assertRaisesRegex(ValueError, "not executable"):
                mflux.resolve_mflux_bin("mflux-train", root=root)

            bin_path = root / "venv/bin/mflux-train"
            bin_path.chmod(0o755)
            self.assertEqual(
                mflux.resolve_mflux_bin("mflux-train", root=root),
                bin_path.resolve(),
            )

            # Symlink escape for non-interpreter binary is rejected; python symlink is allowed.
            outside = root / "outside-tool"
            outside.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
            outside.chmod(0o755)
            escaped_bin = root / "venv/bin/evil-bin"
            escaped_bin.symlink_to(outside)
            with self.assertRaisesRegex(ValueError, "escapes venv/bin"):
                mflux.resolve_mflux_bin("evil-bin", root=root)

            py_link = root / "venv/bin/python3.12"
            py_link.symlink_to(outside)
            self.assertEqual(
                mflux.resolve_mflux_bin("python3.12", root=root),
                root.resolve() / "venv/bin/python3.12",
            )

    def test_platform_guards_and_cross_os_status(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            with (
                patch.object(mflux.sys, "platform", "linux"),
                patch.object(mflux.platform, "system", return_value="Linux"),
                patch.object(mflux.platform, "machine", return_value="x86_64"),
            ):
                with self.assertRaisesRegex(ValueError, "Apple Silicon"):
                    mflux.require_apple_silicon()
                with self.assertRaisesRegex(ValueError, "Apple Silicon"):
                    mflux.install(root=root)
                with self.assertRaisesRegex(ValueError, "Apple Silicon"):
                    mflux.smoke(root=root)

                is_ready, report = mflux.status(
                    root=root, env={"HF_HUB_CACHE": str(root / "empty-hub")}
                )
                self.assertFalse(is_ready)
                self.assertFalse(report["ready"])
                self.assertFalse(report["platform"]["mlx_supported"])
                self.assertEqual(report["platform"]["platform"], "linux")
                self.assertFalse(report["hf_cache"]["present"])

    def test_hf_cache_detection(self):
        with TemporaryDirectory() as tmp:
            hub = Path(tmp) / "hub"
            status_missing = mflux.hf_model_cache_status(
                "mflux-community/z-image-turbo-mflux-q8",
                env={"HF_HUB_CACHE": str(hub)},
            )
            self.assertFalse(status_missing["present"])
            self.assertEqual(status_missing["snapshots"], [])

            snap = hub / "models--mflux-community--z-image-turbo-mflux-q8/snapshots/abc123"
            snap.mkdir(parents=True)
            (snap / "config.json").write_text("{}", encoding="utf-8")

            status_present = mflux.hf_model_cache_status(
                "mflux-community/z-image-turbo-mflux-q8",
                env={"HF_HUB_CACHE": str(hub)},
            )
            self.assertTrue(status_present["present"])
            self.assertEqual(status_present["snapshots"], ["abc123"])


class MfluxInstallSmokeAndCliTests(unittest.TestCase):
    def test_install_with_uv_writes_atomic_receipt_and_is_idempotent(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp) / "mflux-home"
            calls: list[tuple[list[str], dict[str, str]]] = []
            real_run = subprocess.run

            def fake_run(cmd, *args, **kwargs):
                cmd_list = [str(c) for c in cmd]
                if cmd_list[0] == "/fake/uv":
                    calls.append((cmd_list, dict(kwargs.get("env") or {})))
                    if cmd_list[1] == "venv":
                        _make_fake_venv(Path(cmd_list[-1]), bins=())
                    elif cmd_list[1] == "pip":
                        _make_fake_venv(root / "venv")
                    return subprocess.CompletedProcess(cmd_list, 0, "", "")
                return real_run(cmd, *args, **kwargs)

            env = {
                "PATH": os.environ.get("PATH", ""),
                "HF_TOKEN": "secret-hf",
                "AWS_SECRET_ACCESS_KEY": "secret-aws",
                "COMIC_ASSET_KEY": "secret-comic",
                "HF_HUB_CACHE": str(Path(tmp) / "hf-hub"),
            }
            with (
                patch.object(mflux.sys, "platform", "darwin"),
                patch.object(mflux.platform, "system", return_value="Darwin"),
                patch.object(mflux.platform, "machine", return_value="arm64"),
                patch.object(mflux, "find_uv", return_value="/fake/uv"),
                patch.object(mflux.subprocess, "run", side_effect=fake_run),
            ):
                receipt = mflux.install(root=root, env=env)
                self.assertEqual(receipt["installer"], "uv")
                self.assertEqual(
                    receipt["packages"],
                    {"mflux": "0.25.0", "mlx": "0.32.5", "pillow": "13.0.0"},
                )
                self.assertEqual(len(calls), 2)
                for _, child_env in calls:
                    self.assertNotIn("HF_TOKEN", child_env)
                    self.assertNotIn("AWS_SECRET_ACCESS_KEY", child_env)
                    self.assertNotIn("COMIC_ASSET_KEY", child_env)

                receipt_path = root / "install-receipt.json"
                self.assertTrue(receipt_path.is_file())
                self.assertEqual(
                    json.loads(receipt_path.read_text(encoding="utf-8"))["default_model"],
                    "z-image-turbo-q8",
                )

                # Idempotent second install does not invoke uv again.
                receipt2 = mflux.install(root=root, env=env)
                self.assertEqual(receipt2["installer"], "existing")
                self.assertEqual(len(calls), 2)

                # Force reinstall invokes uv again.
                receipt3 = mflux.install(root=root, force=True, env=env)
                self.assertEqual(receipt3["installer"], "uv")
                self.assertEqual(len(calls), 4)

                # Status and smoke now pass.
                is_ready, status_report = mflux.status(root=root, env=env)
                self.assertTrue(is_ready)
                self.assertTrue(status_report["bins"]["mflux-train"]["present"])
                self.assertTrue(
                    status_report["bins"]["mflux-generate-z-image-turbo"]["present"]
                )

                smoke_report = mflux.smoke(root=root, env=env)
                self.assertTrue(smoke_report["ok"])
                self.assertTrue(smoke_report["metal_available"])
                self.assertEqual(smoke_report["device"], "Device(gpu, 0)")

    def test_install_fallback_to_venv_and_pip(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp) / "mflux-home"
            calls: list[list[str]] = []
            real_run = subprocess.run

            def fake_run(cmd, *args, **kwargs):
                cmd_list = [str(c) for c in cmd]
                if len(cmd_list) >= 3 and cmd_list[1:3] == ["-m", "venv"]:
                    calls.append(cmd_list)
                    _make_fake_venv(Path(cmd_list[3]), bins=())
                    return subprocess.CompletedProcess(cmd_list, 0, "", "")
                if len(cmd_list) >= 3 and cmd_list[1:3] == ["-m", "pip"]:
                    calls.append(cmd_list)
                    _make_fake_venv(root / "venv")
                    return subprocess.CompletedProcess(cmd_list, 0, "", "")
                return real_run(cmd, *args, **kwargs)

            with (
                patch.object(mflux.sys, "platform", "darwin"),
                patch.object(mflux.platform, "system", return_value="Darwin"),
                patch.object(mflux.platform, "machine", return_value="arm64"),
                patch.object(mflux, "find_uv", return_value=None),
                patch.object(mflux, "_find_python_for_min", return_value=sys.executable),
                patch.object(mflux.subprocess, "run", side_effect=fake_run),
            ):
                receipt = mflux.install(root=root, env={})
                self.assertEqual(receipt["installer"], "venv+pip")
                self.assertEqual(len(calls), 2)
                self.assertEqual(calls[0][1:3], ["-m", "venv"])
                self.assertEqual(calls[1][1:3], ["-m", "pip"])

    def test_install_rejects_version_mismatch_after_install(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp) / "mflux-home"
            real_run = subprocess.run

            def fake_run(cmd, *args, **kwargs):
                cmd_list = [str(c) for c in cmd]
                if cmd_list[0] == "/fake/uv":
                    _make_fake_venv(
                        root / "venv",
                        versions={"mflux": "0.24.0", "mlx": "0.32.5", "pillow": "13.0.0"},
                    )
                    return subprocess.CompletedProcess(cmd_list, 0, "", "")
                return real_run(cmd, *args, **kwargs)

            with (
                patch.object(mflux.sys, "platform", "darwin"),
                patch.object(mflux.platform, "system", return_value="Darwin"),
                patch.object(mflux.platform, "machine", return_value="arm64"),
                patch.object(mflux, "find_uv", return_value="/fake/uv"),
                patch.object(mflux.subprocess, "run", side_effect=fake_run),
            ):
                with self.assertRaisesRegex(ValueError, "does not match pinned"):
                    mflux.install(root=root, env={})

    def test_install_serializes_with_lock_file(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp) / "mflux-home"
            root.mkdir(parents=True)
            _make_fake_venv(root / "venv")
            lock_path = root / ".mflux.lock"

            events: list[str] = []
            holder_ready = threading.Event()
            release_holder = threading.Event()

            def hold_lock() -> None:
                with lock_path.open("a+", encoding="utf-8") as handle:
                    fcntl.flock(handle, fcntl.LOCK_EX)
                    events.append("holder-acquired")
                    holder_ready.set()
                    release_holder.wait(timeout=2.0)
                    events.append("holder-releasing")

            thread = threading.Thread(target=hold_lock)
            thread.start()
            self.assertTrue(holder_ready.wait(timeout=2.0))

            def run_install() -> None:
                with (
                    patch.object(mflux.sys, "platform", "darwin"),
                    patch.object(mflux.platform, "system", return_value="Darwin"),
                    patch.object(mflux.platform, "machine", return_value="arm64"),
                ):
                    mflux.install(root=root, env={})
                    events.append("install-finished")

            installer_thread = threading.Thread(target=run_install)
            installer_thread.start()
            time.sleep(0.1)
            self.assertEqual(events, ["holder-acquired"])
            release_holder.set()
            thread.join(timeout=2.0)
            installer_thread.join(timeout=2.0)
            self.assertEqual(
                events,
                ["holder-acquired", "holder-releasing", "install-finished"],
            )

    def test_cli_subcommands_and_root_flag_positions(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp) / "cli-root"
            buf = io.StringIO()
            with redirect_stdout(buf):
                code = mflux.cli(["status", "--root", str(root)])
            self.assertEqual(code, 1)
            payload = json.loads(buf.getvalue())
            self.assertFalse(payload["ready"])
            self.assertEqual(payload["root"], str(root.resolve()))

            _make_fake_venv(root / "venv")
            buf2 = io.StringIO()
            with (
                patch.object(mflux.sys, "platform", "darwin"),
                patch.object(mflux.platform, "system", return_value="Darwin"),
                patch.object(mflux.platform, "machine", return_value="arm64"),
                redirect_stdout(buf2),
            ):
                code2 = mflux.cli(["--root", str(root), "status"])
            self.assertEqual(code2, 0)
            self.assertTrue(json.loads(buf2.getvalue())["ready"])

            buf3 = io.StringIO()
            with (
                patch.object(mflux.sys, "platform", "darwin"),
                patch.object(mflux.platform, "system", return_value="Darwin"),
                patch.object(mflux.platform, "machine", return_value="arm64"),
                redirect_stdout(buf3),
            ):
                code3 = mflux.cli(["smoke", "--root", str(root)])
            self.assertEqual(code3, 0)
            self.assertTrue(json.loads(buf3.getvalue())["ok"])

    def test_stale_python_min_venv_recreated_and_symlink_force_cleanup(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp) / "mflux-home"
            _make_fake_venv(root / "venv", python_version="3.11.9")

            with (
                patch.object(mflux.sys, "platform", "darwin"),
                patch.object(mflux.platform, "system", return_value="Darwin"),
                patch.object(mflux.platform, "machine", return_value="arm64"),
            ):
                is_ready, report = mflux.status(root=root, env={"HF_HUB_CACHE": str(tmp)})
                self.assertFalse(is_ready)
                self.assertFalse(report["python_ok"])
                self.assertFalse(report["ready"])

                calls: list[list[str]] = []
                real_run = subprocess.run

                def fake_run(cmd, *args, **kwargs):
                    cmd_list = [str(c) for c in cmd]
                    if cmd_list[0] == "/fake/uv":
                        calls.append(cmd_list)
                        if cmd_list[1] == "venv":
                            _make_fake_venv(Path(cmd_list[-1]), python_version="3.12.9", bins=())
                        elif cmd_list[1] == "pip":
                            _make_fake_venv(root / "venv", python_version="3.12.9")
                        return subprocess.CompletedProcess(cmd_list, 0, "", "")
                    return real_run(cmd, *args, **kwargs)

                with (
                    patch.object(mflux, "find_uv", return_value="/fake/uv"),
                    patch.object(mflux.subprocess, "run", side_effect=fake_run),
                ):
                    receipt = mflux.install(root=root, env={"HF_HUB_CACHE": str(tmp)})
                    self.assertEqual(receipt["installer"], "uv")
                    self.assertEqual(receipt["python_version"], "3.12.9")
                    self.assertEqual(len(calls), 2)

                    # Symlinked venv on force=True is unlinked cleanly instead of crashing rmtree.
                    outside_venv = Path(tmp) / "outside-venv"
                    outside_venv.mkdir()
                    shutil.rmtree(root / "venv")
                    (root / "venv").symlink_to(outside_venv)
                    receipt2 = mflux.install(root=root, force=True, env={"HF_HUB_CACHE": str(tmp)})
                    self.assertEqual(receipt2["installer"], "uv")
                    self.assertFalse((root / "venv").is_symlink())
                    self.assertTrue(outside_venv.is_dir())

    def test_smoke_rejects_missing_metal_version_drift_and_empty_stdout(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp) / "mflux-home"
            with (
                patch.object(mflux.sys, "platform", "darwin"),
                patch.object(mflux.platform, "system", return_value="Darwin"),
                patch.object(mflux.platform, "machine", return_value="arm64"),
            ):
                _make_fake_venv(root / "venv", metal_available=False)
                with self.assertRaisesRegex(ValueError, "Metal"):
                    mflux.smoke(root=root, env={})

                _make_fake_venv(
                    root / "venv",
                    metal_available=True,
                    versions={"mflux": "0.24.0", "mlx": "0.32.5", "pillow": "13.0.0"},
                )
                with self.assertRaisesRegex(ValueError, "does not match pinned"):
                    mflux.smoke(root=root, env={})

                _make_fake_venv(root / "venv", empty_smoke=True)
                with self.assertRaisesRegex(ValueError, "empty stdout"):
                    mflux.smoke(root=root, env={})


if __name__ == "__main__":
    unittest.main()
