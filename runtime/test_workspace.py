import json
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import workspace as ws


class WorkspaceTest(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.studio = self.root / "Studio"
        self.studio.mkdir()
        self.campaign = self.root / "Campaign"
        self.campaign.mkdir()
        self.initial = {
            f"{group}.dvc": f"outs:\n- md5: {'a' * 32}.dir\n  size: 40\n  nfiles: 2\n  hash: md5\n  path: {group}\n"
            for group in ws.GROUPS
        }
        self.original = self.initial["Art.dvc"]
        self.new = self.original.replace("a" * 32, "b" * 32)
        self.next = {**self.initial, "Art.dvc": self.new}
        ws.write_versions(ws.manifest(self.studio), self.initial)
        self.storage = {
            "bucket": "test-asset-store",
            "region": "sfo3",
            "service": "test",
        }

    def test_blender_requires_native_python_and_a_working_import(self):
        (self.campaign / "production.json").write_text(json.dumps({"storage": self.storage}))
        with patch.object(ws, "install") as install:
            with self.assertRaisesRegex(ValueError, "Blender import failed"):
                ws.main(self.studio, ["blender"])
            install.assert_called_once_with(
                self.studio, "blender", "cpython-3.13-macos-aarch64-none"
            )

    def test_empty_blender_environment_is_not_ready(self):
        python = self.studio / ".blender/bin/python"
        python.parent.mkdir(parents=True)
        python.touch()
        with patch.object(ws.subprocess, "run") as probe:
            probe.return_value.returncode = 1
            self.assertFalse(ws.blender_ready(self.studio))
            probe.return_value.returncode = 0
            probe.return_value.stdout = b"5.1.2"
            self.assertTrue(ws.blender_ready(self.studio))

    def test_changed_pointer_cannot_be_lost_on_restore(self):
        with patch.object(ws, "dvc"):
            ws.restore(self.studio, self.storage)
            self.studio.joinpath("Art.dvc").write_text("local edits")
            with self.assertRaisesRegex(ValueError, "local edits"):
                ws.restore(self.studio, self.storage)
            self.assertEqual(self.studio.joinpath("Art.dvc").read_text(), "local edits")

    def test_failed_upload_keeps_published_versions(self):
        with patch.object(ws, "dvc") as dvc:
            ws.restore(self.studio, self.storage)
            for group in ws.GROUPS:
                (self.studio / group).mkdir()
            dvc.side_effect = [None, ValueError("unavailable")]
            with self.assertRaisesRegex(ValueError, "unavailable"):
                ws.save(self.studio, self.storage)
            self.assertEqual(
                ws.read_versions(ws.manifest(self.studio))["Art.dvc"], self.original
            )

    def test_credentials_only_passed_to_storage(self):
        with patch.dict(
            ws.os.environ,
            {"COMIC_ASSET_KEY": "test-id", "COMIC_ASSET_SECRET": "secret"},
        ):
            env = ws.asset_env(self.storage)
            self.assertEqual(env["AWS_ACCESS_KEY_ID"], "test-id")
            self.assertNotIn("AWS_ACCESS_KEY_ID", ws.os.environ)
            self.assertEqual(env["AWS_SECRET_ACCESS_KEY"], "secret")

    def test_modified_storage_endpoint_rejected(self):
        path = self.studio / ".dvc"
        path.mkdir()
        (path / "config").write_text("[core]\n    no_scm = True\n    remote = test\n")
        with self.assertRaisesRegex(ValueError, "storage"):
            ws.configure(self.studio, self.storage)

    def test_identity_drift(self):
        (self.campaign / "Identity.json").write_text(json.dumps({"Morgan": "green"}))
        path = self.studio / "Art/Characters"
        path.mkdir(parents=True)
        (path / "Identity.json").write_text(json.dumps({"Morgan": "blue"}))
        with self.assertRaisesRegex(ValueError, "Identity.json"):
            ws.check_profiles(self.studio)

    def test_macos_keychain_has_a_line_ending(self):
        import base64
        from types import SimpleNamespace

        out = base64.b64encode(b'["id","key"]') + b"\n"
        with (
            patch.dict(ws.os.environ, {}, clear=True),
            patch.object(ws.sys, "platform", "darwin"),
            patch.object(
                ws.subprocess,
                "run",
                return_value=SimpleNamespace(returncode=0, stdout=out),
            ),
        ):
            self.assertEqual(ws.asset_env(self.storage)["AWS_SECRET_ACCESS_KEY"], "key")

    def test_incoming_versions_update_a_clean_workspace(self):
        with patch.object(ws, "dvc") as dvc:
            ws.restore(self.studio, self.storage)
            ws.write_versions(ws.manifest(self.studio), self.next)
            dvc.return_value = {}
            ws.restore(self.studio, self.storage)
            self.assertEqual((self.studio / "Art.dvc").read_text(), self.new)

    def test_git_update_does_not_replace_unsaved_work(self):
        with patch.object(ws, "dvc") as dvc:
            ws.restore(self.studio, self.storage)
            ws.write_versions(ws.manifest(self.studio), self.next)
            dvc.return_value = {"Art.dvc": ["modified"]}
            with self.assertRaisesRegex(ValueError, "local edits"):
                ws.restore(self.studio, self.storage)
            self.assertEqual((self.studio / "Art.dvc").read_text(), self.original)
            with self.assertRaisesRegex(ValueError, "restore"):
                ws.save(self.studio, self.storage)

    def test_restore_same_version_refuses_to_overwrite_edits(self):
        with patch.object(ws, "dvc") as dvc:
            ws.restore(self.studio, self.storage)
            dvc.return_value = {"Issues.dvc": ["modified"]}
            with self.assertRaisesRegex(ValueError, "local edits"):
                ws.restore(self.studio, self.storage)

    def test_interrupted_pull_preserves_old_version(self):
        with patch.object(ws, "dvc") as dvc:
            ws.restore(self.studio, self.storage)
            ws.write_versions(ws.manifest(self.studio), self.next)
            dvc.side_effect = [{}, OSError("offline")]
            with self.assertRaises(OSError):
                ws.restore(self.studio, self.storage)
            self.assertEqual((self.studio / "Art.dvc").read_text(), self.original)

    def test_metadata_after_success(self):
        with patch.object(ws, "dvc") as dvc:
            ws.restore(self.studio, self.storage)
            for group in ws.GROUPS:
                (self.studio / group).mkdir()

            def upload(studio, config, operation, targets):
                if operation == "add":
                    (studio / "Art.dvc").write_text(self.new)
                self.assertEqual(
                    ws.read_versions(ws.manifest(self.studio))["Art.dvc"], self.original
                )

            dvc.side_effect = upload
            ws.save(self.studio, self.storage)
            self.assertEqual(
                ws.read_versions(ws.manifest(self.studio))["Art.dvc"], self.new
            )

    def test_public_lock_rejects_extra_material(self):
        with self.assertRaises(ValueError):
            ws.write_versions(
                ws.manifest(self.studio), {**self.next, "private": "data"}
            )
        self.assertEqual(ws.read_versions(ws.manifest(self.studio)), self.initial)

    def test_user_storage_configuration_cannot_change_private_acl(self):
        with (
            patch.object(ws, "run") as run,
            patch.object(ws, "asset_env", return_value={}),
        ):
            ws.dvc(self.studio, self.storage, "push", ["Art.dvc"])
            env = run.call_args.kwargs["env"]
            self.assertEqual(env["DVC_GLOBAL_CONFIG_DIR"], env["DVC_SYSTEM_CONFIG_DIR"])
            self.assertIn("acl = private", (self.studio / ".dvc/config").read_text())

    def test_comfy_dispatch_works_without_managed_storage(self):
        import comfy

        (self.campaign / "production.json").write_text(json.dumps({"edition": "Issues/001"}))
        with patch.object(comfy, "cli", return_value=0) as cli_mock:
            ws.main(self.studio, ["comfy", "status", "--profile", "flux-schnell-gguf"])
            cli_mock.assert_called_once_with(
                self.studio, ["status", "--profile", "flux-schnell-gguf"]
            )

        with patch.object(comfy, "cli", return_value=1):
            with self.assertRaises(SystemExit) as exc_ctx:
                ws.main(self.studio, ["comfy", "status"])
            self.assertEqual(exc_ctx.exception.code, 1)

    def test_doctor_reports_comfy_status(self):
        import io
        from contextlib import redirect_stdout
        import comfy

        config = {"edition": "Issues/001", "proof_page": "01"}
        with (
            patch.object(ws, "check_profiles"),
            patch.object(ws.shutil, "which", return_value="/usr/bin/true"),
            patch.object(ws, "run"),
            patch.object(ws, "blender_ready", return_value=False),
            patch.object(comfy, "ready", side_effect=[False, True]),
        ):
            buf1 = io.StringIO()
            with redirect_stdout(buf1):
                ws.doctor(self.studio, config)
            self.assertIn(
                "ComfyUI environment: optional, run ./comic comfy setup",
                buf1.getvalue(),
            )

            buf2 = io.StringIO()
            with redirect_stdout(buf2):
                ws.doctor(self.studio, config)
            self.assertIn("ComfyUI environment: installed", buf2.getvalue())

    def test_doctor_and_install_work_without_comfy_module(self):
        import io
        from contextlib import redirect_stdout

        config = {"edition": "Issues/001", "proof_page": "01"}
        with (
            patch.dict(sys.modules, {"comfy": None}),
            patch.object(ws, "check_profiles"),
            patch.object(ws.shutil, "which", return_value="/usr/bin/true"),
            patch.object(ws, "run") as run_mock,
            patch.object(ws, "blender_ready", return_value=False),
            patch.object(ws, "find_uv", return_value="/usr/bin/uv"),
        ):
            ws.install(self.studio, "lettering", "3.12")
            self.assertEqual(run_mock.call_count, 2)

            buf = io.StringIO()
            with redirect_stdout(buf):
                ws.doctor(self.studio, config)
            self.assertIn(
                "ComfyUI environment: optional, run ./comic comfy setup",
                buf.getvalue(),
            )

    def test_mpfb_dispatch_works_without_managed_storage(self):
        import mpfb

        (self.campaign / "production.json").write_text(json.dumps({"edition": "Issues/001"}))
        with patch.object(mpfb, "cli", return_value=0) as cli_mock:
            ws.main(self.studio, ["mpfb", "setup", "--skip-assets"])
            cli_mock.assert_called_once_with(
                self.studio, ["setup", "--skip-assets"]
            )

        with patch.object(mpfb, "cli", return_value=1):
            with self.assertRaises(SystemExit) as exc_ctx:
                ws.main(self.studio, ["mpfb", "status"])
            self.assertEqual(exc_ctx.exception.code, 1)

    def test_doctor_reports_mpfb_status_and_handles_missing_module(self):
        import io
        from contextlib import redirect_stdout
        import mpfb

        config = {"edition": "Issues/001", "proof_page": "01"}
        with (
            patch.object(ws, "check_profiles"),
            patch.object(ws.shutil, "which", return_value="/usr/bin/true"),
            patch.object(ws, "run"),
            patch.object(ws, "blender_ready", return_value=False),
            patch.dict(sys.modules, {"comfy": None}),
            patch.object(mpfb, "ready", side_effect=[False, True]),
        ):
            buf1 = io.StringIO()
            with redirect_stdout(buf1):
                ws.doctor(self.studio, config)
            self.assertIn(
                "MPFB2 environment: optional, run ./comic mpfb setup",
                buf1.getvalue(),
            )

            buf2 = io.StringIO()
            with redirect_stdout(buf2):
                ws.doctor(self.studio, config)
            self.assertIn("MPFB2 environment: installed", buf2.getvalue())

        with (
            patch.dict(sys.modules, {"comfy": None, "mpfb": None}),
            patch.object(ws, "check_profiles"),
            patch.object(ws.shutil, "which", return_value="/usr/bin/true"),
            patch.object(ws, "run"),
            patch.object(ws, "blender_ready", return_value=False),
        ):
            buf3 = io.StringIO()
            with redirect_stdout(buf3):
                ws.doctor(self.studio, config)
            self.assertIn(
                "MPFB2 environment: optional, run ./comic mpfb setup",
                buf3.getvalue(),
            )
