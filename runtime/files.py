"""Report missing comic files without downloading or changing the workspace."""
import argparse
import csv
import json
import os
from pathlib import Path
import re
import subprocess
import sys


def read(path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except ValueError as exc:
        raise ValueError(f"{path}: {exc}") from exc


def missing_tracked(repo):
    if (repo / ".git").exists():
        deleted = subprocess.check_output(
            ["git", "ls-files", "--deleted", "-z"], cwd=repo
        )
        for name in deleted.decode().split("\0"):
            if name and repo / name != Path("Studio"):
                yield repo / name


def published(config):
    yield from missing_tracked(Path("."))
    yield Path("Campaign/style.json")
    if config.get("storage"):
        yield Path("Campaign/assets.lock")
        yield Path("Campaign/Identity.json")
    for issue in sorted(Path("Issues").glob("[0-9][0-9][0-9]")):
        yield issue / "README.md"
        yield issue / "Cover.png"
        layout = issue / "reader-layout.json"
        yield layout
        if layout.is_file():
            for page in range(1, len(read(layout)) + 1):
                yield issue / "Pages" / f"{page:02}.png"
                yield issue / "Lettering" / f"{page:02}.json"


def production(studio, config):
    yield from missing_tracked(studio)
    if "master" in config or config.get("storage"):
        yield studio / "Art/Models" / config.get("master", "Cast.blend")
    identities = studio / "Art/Characters/Identity.json"
    if config.get("storage") or Path("Campaign/Identity.json").exists():
        yield identities
    for registry in (Path("Campaign/Identity.json"), identities):
        if registry.is_file():
            for actor in read(registry).values():
                for ref in actor["references"]:
                    yield studio / ref
    for font in read(Path("Campaign/style.json")).get("fonts", {}).values():
        yield studio / font
    if "edition" not in config:
        if config.get("storage") or "proof_page" in config:
            raise ValueError("Set edition in Campaign/production.json")
        return
    edition = studio / config["edition"]
    yield edition / "Story.md"
    if "proof_page" in config:
        yield edition / "Pages" / (str(config["proof_page"]).zfill(2) + ".png")
    panels = edition / "panels.tsv"
    yield panels
    if panels.is_file():
        with panels.open(encoding="utf-8") as source:
            for row in csv.DictReader(source, delimiter="\t"):
                if row["shot_file"]:
                    shot = edition / row["shot_file"]
                    yield shot
                    yield shot.with_suffix(".png")


def projections(studio, config):
    sys.path.insert(0, str((studio / "tools").resolve()))
    import geometry

    for folder in (
        config.get("edition"),
        *config.get("archives", {}),
        *config.get("examples", []),
    ):
        if not folder:
            continue
        issue = studio / folder
        if not (issue / "Geometry/plan.json").is_file():
            continue
        for _, _, _, path, _ in geometry.entries(issue, geometry.index(issue)):
            for name in (
                "frame.json",
                "guide.png",
                "layer.png",
                "receipt.json",
                "trace.svg",
            ):
                yield path / name


def saved_assets(studio):
    from workspace import read_versions

    for name, pointer in read_versions(Path("Campaign/assets.lock")).items():
        if (studio / name).read_text() != pointer:
            raise ValueError(f"{studio / name} differs from Campaign/assets.lock")
        digest = re.search(r"md5: (\S+)", pointer)[1]
        manifest = studio / ".dvc/cache/files/md5" / digest[:2] / digest[2:]
        if not manifest.is_file():
            raise ValueError(f"Missing local inventory for {name}: {manifest}")
        entries = read(manifest)
        if len(entries) != int(re.search(r"nfiles: (\d+)", pointer)[1]):
            raise ValueError(f"Incomplete inventory for {name}: {manifest}")
        for entry in entries:
            yield studio / Path(name).stem / entry["relpath"]


def main():
    parser = argparse.ArgumentParser(prog="./comic files", description=__doc__)
    parser.add_argument(
        "--production",
        action="store_true",
        help="also check the active edition and saved DVC inventory",
    )
    args = parser.parse_args()
    studio = Path(__file__).resolve().parents[1]
    if studio.name != "Studio":
        raise ValueError("Install the workflow as Studio inside the series checkout.")
    os.chdir(studio.parent)
    studio = Path("Studio")
    settings = Path("Campaign/production.json")
    config = read(settings) if settings.is_file() else {}
    required = set(published(config))
    if args.production:
        required.update(production(studio, config))
        if Path("Campaign/assets.lock").is_file():
            required.update(saved_assets(studio))
    missing = sorted(p for p in required if not p.is_file())
    if args.production and not missing and config.get("rules"):
        missing = sorted(p for p in projections(studio, config) if not p.is_file())
    for path in missing:
        print(f"Missing {path}", file=sys.stderr)
    scope = "Public and production" if args.production else "Public"
    print(f"{scope} files checked. {len(missing)} missing.")
    return int(bool(missing))


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (
        OSError,
        ValueError,
        KeyError,
        TypeError,
        ImportError,
        subprocess.CalledProcessError,
    ) as error:
        sys.exit(f"Cannot check files. {error}")
