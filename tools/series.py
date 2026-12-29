import importlib.util
import json
import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CAMPAIGN = ROOT.parent / "Campaign"


def load_settings(name):
    path = CAMPAIGN / name
    if ROOT.name != "Studio" or not path.exists():
        return {}
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"{path} must contain an object")
    return data


def local_path(name, directory):
    if (
        not isinstance(name, str)
        or Path(name).is_absolute()
        or ".." in Path(name).parts
    ):
        raise ValueError(f"Use a relative path inside {directory}")
    path = (ROOT / name).resolve()
    if not path.is_relative_to(ROOT / directory) or path == ROOT / directory:
        raise ValueError(f"Use a path inside {directory} for {name}")
    return path


def local_paths(paths, directory):
    if not isinstance(paths, list):
        raise ValueError(f"Expected a list of paths in {directory}")
    return {local_path(name, directory) for name in paths}


def load_rules():
    path = CAMPAIGN / "rules/__init__.py"
    if not path.is_file():
        raise ValueError("Restore Campaign/rules before running this campaign.")
    spec = importlib.util.spec_from_file_location("comic_rules", path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def run_model(python, script, data):
    env = os.environ.copy()
    if campaign_rules:
        prefix = str(CAMPAIGN / "rules")
        if env.get("PYTHONPATH"):
            prefix += os.pathsep + env["PYTHONPATH"]
        env["PYTHONPATH"] = prefix
    subprocess.run([python, str(script), str(data)], env=env, check=True)


def archive_paths(archives):
    if not isinstance(archives, dict) or any(
        mode not in ("unreviewed", "proofs") for mode in archives.values()
    ):
        raise ValueError("Set each archive to unreviewed or proofs")
    return {
        mode: local_paths([k for k, v in archives.items() if v == mode], "Issues")
        for mode in ("unreviewed", "proofs")
    }


production = load_settings("production.json")
STYLE = load_settings("style.json")
if not isinstance(production.get("rules", False), bool):
    raise ValueError("Set rules to true or false in Campaign/production.json")
campaign_rules = load_rules() if production.get("rules") else None
staging_rules = getattr(campaign_rules, "staging", None)
review_rules = getattr(campaign_rules, "review", None)
details_rules = getattr(campaign_rules, "details", None)
archives = archive_paths(production.get("archives", {}))
UNREVIEWED = archives["unreviewed"]
PROOF_ARCHIVE = archives["proofs"]
ARCHIVE = UNREVIEWED | PROOF_ARCHIVE
EXAMPLES = local_paths(production.get("examples", []), "Examples")
MASTER = production.get("master", "Cast.blend")
ARCHIVE_STORIES = {
    local_path(issue, "Issues"): local_path(story, "Issues")
    for issue, story in production.get("archive_stories", {}).items()
}
if ARCHIVE_STORIES.keys() - ARCHIVE:
    raise ValueError("Only archived editions can use a different story file")


def migration_digests(name):
    values = production.get(name, {})
    if not isinstance(values, dict) or any(
        not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest)
        for digest in values.values()
    ):
        raise ValueError(f"{name} must map exact edition paths to frozen proof digests")
    return {local_path(issue, "Issues"): digest for issue, digest in values.items()}


LAYOUT_MIGRATION = migration_digests("layout_review_migration")
DESIGN_MIGRATION = migration_digests("page_design_migration")
