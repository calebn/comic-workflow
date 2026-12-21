import json
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest


ROOT = Path(__file__).resolve().parents[1]


class FileCheckTests(unittest.TestCase):
    def setUp(self):
        work = TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        self.write(
            "Campaign/production.json",
            {"master": "Crew.blend", "edition": "Issues/Test", "proof_page": "01"},
        )
        self.write(
            "Campaign/Identity.json",
            {"Pilot": {"references": ["Art/Sources/Pilot.png"]}},
        )
        self.write(
            "Campaign/style.json", {"fonts": {"Voice": "Art/Lettering/Voice.ttf"}}
        )

        self.write("Issues/042/reader-layout.json", [[[1536]]])
        for name in ("Cover.png", "README.md", "Lettering/01.json", "Pages/01.png"):
            self.write("Issues/042/" + name)
        shutil.copy(ROOT / "starter/comic", self.root / "comic")
        runtime = self.root / "Studio/runtime"
        runtime.mkdir(parents=True)
        for name in ("files.py", "workspace.py"):
            shutil.copy(ROOT / "runtime" / name, runtime)

    def write(self, name, value="data"):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(value if isinstance(value, str) else json.dumps(value))
        return path

    def check(self, *args):
        return subprocess.run(
            [self.root / "comic", "files", *args],
            cwd=self.root,
            text=True,
            capture_output=True,
        )

    def test_public_checkout_without_private_assets(self):
        self.assertEqual(self.check().returncode, 0)
        (self.root / "Issues/042/Pages/01.png").unlink()
        result = self.check()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Issues/042/Pages/01.png", result.stderr)
        self.assertNotIn("Studio", result.stderr)

    def test_declared_skills_in_both_checkout_modes(self):
        self.write(
            "Campaign/production.json", {"agent_skills": ["campaign-comic", "wardrobe"]}
        )
        self.write("Studio/Art/Characters/Identity.json", {})
        self.write("Studio/Art/Sources/Pilot.png")
        self.write("Studio/Art/Lettering/Voice.ttf")
        agents = self.write("AGENTS.md", "[Studio](Studio/AGENTS.md) [Rules](Campaign/)")
        instructions = self.write("Studio/AGENTS.md")
        comic = self.write(
            "Studio/Skills/campaign-comic/SKILL.md", "[Guide](references/start.md)"
        )
        self.write(
            "Studio/Skills/campaign-comic/references/start.md",
            "[Layout](../../../Project%20layout.md#intro) [Here](#here) [Web](https://example.org)",
        )
        layout = self.write("Studio/Project layout.md")
        wardrobe = self.write("Campaign/skills/wardrobe/SKILL.md", "[Fit](fit.md)")
        fit = self.write("Campaign/skills/wardrobe/fit.md")
        discovery = self.root / ".agents/skills"
        discovery.mkdir(parents=True)
        (discovery / "campaign-comic").symlink_to(comic.parent)
        alias = discovery / "wardrobe"
        alias.symlink_to(wardrobe.parent)
        for args in ((), ("--production",)):
            result = self.check(*args)
            self.assertEqual(result.returncode, 0, result.stderr)
        instructions.unlink()
        self.assertIn("Studio/AGENTS.md", self.check().stderr)
        alias.unlink()
        alias.symlink_to(comic.parent)
        result = self.check()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(".agents/skills/wardrobe/SKILL.md", result.stderr)
        alias.unlink()
        for path in (agents, layout, fit, comic):
            path.unlink()
        for args in ((), ("--production",)):
            result = self.check(*args)
            self.assertNotEqual(result.returncode, 0)
            for path in (agents, layout, fit, comic, alias / "SKILL.md"):
                self.assertIn(str(path.relative_to(self.root)), result.stderr)

    def test_invalid_skill_declarations(self):
        for names in (
            None,
            [],
            "campaign-comic",
            ["wardrobe"],
            ["campaign-comic"] * 2,
            ["campaign-comic", "../escape"],
            ["campaign-comic", {}],
        ):
            with self.subTest(names=names):
                self.write("Campaign/production.json", {"agent_skills": names})
                result = self.check()
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("agent_skills", result.stderr)

    def test_first_script_needs_no_storage_models_or_fonts(self):
        (self.root / "Campaign/Identity.json").unlink()
        self.write("Campaign/style.json", {"title": "Test"})
        self.write("Campaign/production.json", {"edition": "Issues/Pilot"})
        issue = self.root / "Studio/Issues/Pilot"
        issue.mkdir(parents=True)
        for name in ("Story.md", "panels.tsv"):
            shutil.copy(ROOT / "starter" / name, issue)
        check = self.check("--production")
        self.assertEqual(check.returncode, 0, check.stderr)
        (issue / "Story.md").unlink()
        self.assertIn("Issues/Pilot/Story.md", self.check("--production").stderr)

    def test_managed_series_requires_inventory_before_restore(self):
        self.write("Campaign/production.json", {"storage": {"bucket": "example"}})
        result = self.check()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Campaign/assets.lock", result.stderr)

    def test_production_reports_inventory_and_new_references(self):
        studio = self.root / "Studio"
        subprocess.run(["git", "init", "-q"], cwd=studio, check=True)
        skill = self.write("Studio/Skills/example.md")
        subprocess.run(["git", "add", "Skills/example.md"], cwd=studio, check=True)
        skill.unlink()
        pointers = {}
        for i, group in enumerate(("Art", "Issues", "Examples")):
            digest = str(i) * 32 + ".dir"
            pointer = f"outs:\n- md5: {digest}\n  size: 4\n  nfiles: 1\n  hash: md5\n  path: {group}\n"
            pointers[group + ".dvc"] = pointer
            self.write(f"Studio/{group}.dvc", pointer)
            self.write(
                f"Studio/.dvc/cache/files/md5/{digest[:2]}/{digest[2:]}",
                [{"relpath": "saved"}],
            )
            self.write(f"Studio/{group}/saved")
        self.write("Campaign/assets.lock", pointers)
        self.write("Studio/Issues/Test/panels.tsv", "shot_file\nBlocking/look.json\n")
        self.write("Studio/Art/Characters/Identity.json", {})
        for name in (
            "Art/Models/Crew.blend",
            "Art/Lettering/Voice.ttf",
            "Issues/Test/Pages/01.png",
            "Issues/Test/Story.md",
            "Issues/Test/Blocking/look.json",
        ):
            self.write("Studio/" + name)
        (self.root / "Studio/Examples/saved").unlink()
        result = self.check("--production")
        self.assertNotEqual(result.returncode, 0)
        for name in (
            "Skills/example.md",
            "Examples/saved",
            "Art/Sources/Pilot.png",
            "Issues/Test/Blocking/look.png",
        ):
            self.assertIn(name, result.stderr)
            self.write("Studio/" + name)
        fixed = self.check("--production")
        self.assertEqual(fixed.returncode, 0, fixed.stderr)
