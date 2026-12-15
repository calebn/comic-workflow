"""Render and verify Director of Photography guides for indexed Blender shots."""

import argparse
import math
import re
import struct
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory

from scene_review import (
    MODELS,
    create,
    fingerprint,
    index,
    load,
    local,
    rough_pixels,
    sha,
)

RENDERER = MODELS / "photography.py"
GUIDES = ("neutral", "lit", "depth")
REVIEW_FIELDS = ("direction", "shadow", "value", "depth", "continuity")
SOURCE_TYPES = {"POINT", "AREA", "SUN"}


@dataclass(frozen=True)
class Shot:
    panel: str
    spec: dict
    blend: Path
    directory: Path
    digest: str
    lights: dict
    author: str
    pixels: tuple[int, int]
    neighbors: dict

    def receipt(self, directory):
        images = {}
        for name in GUIDES:
            path = directory / f"{name}.png"
            with path.open("rb") as stream:
                header = stream.read(24)
                stream.seek(-12, 2)
                trailer = stream.read()
            if (
                len(header) != 24
                or header[:16] != b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR"
                or struct.unpack(">II", header[16:24]) != self.pixels
                or trailer != b"\x00\x00\x00\x00IEND\xaeB`\x82"
            ):
                raise ValueError(f"{self.panel}: invalid {name} guide or framing")
            images[name] = sha(path)
        if len(set(images.values())) != len(GUIDES):
            raise ValueError(f"{self.panel}: guides must have distinct contents")
        return {"inputs": self.digest, "images": images}

    def checked(self):
        if not (self.directory / "receipt.json").is_file():
            raise ValueError(
                f"{self.panel}: missing current guides. Run photography render"
            )
        current = self.receipt(self.directory)
        if current != load(self.directory / "receipt.json"):
            raise ValueError(f"{self.panel}: stale or replaced lighting guides")
        return current


def present(value):
    return isinstance(value, str) and value.strip().casefold() not in {
        "",
        "pending",
        "todo",
        "pass",
        "unknown",
        "n/a",
        "?",
    }


def lights_for(plan, panel, spec):
    place = spec["set"]
    environment = spec["environment"]
    location = plan["locations"][place]
    sources = location["sources"]
    near, far = plan.get("depth_overrides", {}).get(panel, location["depth"])
    direction = plan["shots"].get(panel, location["direction"])
    if not (0 <= near < far < math.inf) or not present(direction):
        raise ValueError(f"{place}: invalid depth span or missing direction")
    for name, light in sources.items():
        if (
            light["type"] not in SOURCE_TYPES
            or not present(light.get("evidence"))
            or not 0 < light["energy"] < math.inf
            or len(light["color"]) != 3
            or any(not 0 <= channel <= 1 for channel in light["color"])
            or not vector(light["at"])
            or (light["type"] != "POINT" and not vector(light.get("aim", ())))
            or any(
                field not in environment or not values
                for field, values in light.get("when", {}).items()
            )
        ):
            raise ValueError(f"{place}: invalid shared light {name}")
    if environment["light"] not in location["exposure"]:
        raise ValueError(f"{place}: unplanned light state {environment['light']}")
    exposure = location["exposure"][environment["light"]]
    if not math.isfinite(exposure):
        raise ValueError(f"{place}: invalid exposure")
    selected = {
        name: light
        for name, light in sources.items()
        if all(
            environment.get(field) in values
            for field, values in light.get("when", {}).items()
        )
    }
    if not selected and environment["light"] != "blackout":
        raise ValueError(f"{place}: no active light source")
    return {
        "active": selected,
        "exposure": exposure,
        "direction": direction,
        "depth": [near, far],
    }


def vector(values):
    return len(values) == 3 and all(math.isfinite(value) for value in values)


def neighbors_for(panel, specs):
    keys = list(specs)
    i = keys.index(panel)
    return {
        key: specs[key]["environment"]
        for key in keys[max(0, i - 1) : i + 2]
        if key != panel and specs[key]["set"] == specs[panel]["set"]
    }


def shots(issue, panels=None):
    plan = load(issue / "Photography/plan.json")
    if plan.get("version") != 1 or not present(plan.get("author")):
        raise ValueError("Use a version 1 Photography plan and name the author")
    rows = index(issue)
    if panels is None:
        unknown = plan["shots"].keys() - rows.keys()
        if unknown:
            raise ValueError(f"Unknown planned panels: {', '.join(sorted(unknown))}")
        panels = [panel for panel in rows if panel in plan["shots"]]
    if not panels or len(set(panels)) != len(panels):
        raise ValueError("Choose one or more unique panel IDs")
    renderer = {path.name: sha(path) for path in (Path(__file__), RENDERER)}
    paths = {
        key: local(issue, row["shot_file"])
        for key, row in rows.items()
        if row["shot_file"]
    }
    specs = {key: load(path) for key, path in paths.items()}
    for panel in panels:
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]*", panel):
            raise ValueError(f"Invalid panel ID {panel}")
        if panel not in rows or not rows[panel]["shot_file"]:
            raise ValueError(f"{panel}: no indexed posed shot")
        path = paths[panel]
        spec = specs[panel]
        blend = path.with_suffix(".blend")
        stamp = load(path.with_suffix(".render.json"))
        if stamp["shot"] != sha(path) or stamp["render"] != sha(
            path.with_suffix(".png")
        ):
            raise ValueError(f"{panel}: stale blocking receipt")
        lighting = lights_for(plan, panel, spec)
        digest = fingerprint(
            {
                "panel": panel,
                "posed": sha(blend),
                "shot": stamp["shot"],
                "lighting": lighting,
                "code": renderer,
                "author": plan["author"],
            }
        )
        yield Shot(
            panel,
            spec,
            blend,
            issue / "Photography" / panel / digest,
            digest,
            lighting,
            plan["author"],
            tuple(rough_pixels(spec["camera"]["pixels"])),
            neighbors_for(panel, specs),
        )


def render(issue, panels, python):
    for shot in shots(issue, panels):
        if shot.directory.exists():
            shot.checked()
            continue
        shot.directory.parent.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(dir=shot.directory.parent) as folder:
            staging = Path(folder)
            request = staging / "request.json"
            create(
                request,
                {
                    "shot": shot.spec,
                    "blend": str(shot.blend),
                    "lighting": shot.lights,
                    "pixels": shot.pixels,
                    "out": folder,
                },
            )
            subprocess.run([python, str(RENDERER), str(request)], check=True)
            request.unlink()
            create(staging / "receipt.json", shot.receipt(staging))
            staging.rename(shot.directory)


def review_input(issue, shot, phase):
    receipt = shot.checked()
    data = {
        "guides": receipt,
        "panel": shot.panel,
        "phase": phase,
        "neighbors": shot.neighbors,
    }
    if phase == "ink":
        rows = index(issue)
        order = list(rows)
        i = order.index(shot.panel)
        frames = {}
        for panel in order[max(0, i - 1) : i + 2]:
            clean = issue / "Panels" / panel / "clean.png"
            page = issue / "Pages" / f"{int(rows[panel]['page']):02}.png"
            picture = clean if clean.is_file() else page
            frames[panel] = {
                "path": str(picture.relative_to(issue)),
                "sha256": sha(picture),
            }
        data["art"] = frames
    return data


def packet(issue, panels=None):
    result = {}
    for shot in shots(issue, panels):
        guide = review_input(issue, shot, "guide")
        result[shot.panel] = {
            "paths": {
                name: str((shot.directory / f"{name}.png").relative_to(issue))
                for name in GUIDES
            },
            "lighting": shot.lights,
            "environment": shot.spec["environment"],
            "author": shot.author,
            "neighbors": shot.neighbors,
            "guide": {"snapshot": fingerprint(guide)},
        }
        try:
            ink = review_input(issue, shot, "ink")
        except ValueError:
            continue
        result[shot.panel]["ink"] = {"snapshot": fingerprint(ink), "art": ink["art"]}
    return result


def check_review(issue, shot, phase, record):
    reviewer = record.get("reviewer")
    if (
        record.get("panel") != shot.panel
        or record.get("phase") != phase
        or record.get("snapshot") != fingerprint(review_input(issue, shot, phase))
    ):
        raise ValueError(f"{shot.panel}: stale or mismatched {phase} review")
    if (
        not present(reviewer)
        or reviewer.strip().casefold() == shot.author.strip().casefold()
    ):
        raise ValueError(f"{shot.panel}: use an independent photography reviewer")
    if record.get("status") not in {"pass", "revise", "uncertain"} or any(
        not present(record.get(field)) for field in REVIEW_FIELDS
    ):
        raise ValueError(
            f"{shot.panel}: record visible evidence for {', '.join(REVIEW_FIELDS)}"
        )
    if record["status"] != "pass" and not present(record.get("repair")):
        raise ValueError(f"{shot.panel}: record a repair or retest")


def save_review(issue, path):
    record = load(path)
    if record.get("phase") not in {"guide", "ink"}:
        raise ValueError("Choose guide or ink review")
    (shot,) = shots(issue, [record["panel"]])
    check_review(issue, shot, record["phase"], record)
    create(review_path(shot, record["phase"], record["snapshot"]), record)


def review_path(shot, phase, snapshot):
    return shot.directory / f"{phase}-{snapshot}.review.json"


def verify(issue, panels=None, phase=None):
    for shot in shots(issue, panels):
        for kind in (phase,) if phase else ("guide", "ink"):
            snapshot = fingerprint(review_input(issue, shot, kind))
            path = review_path(shot, kind, snapshot)
            if not path.is_file():
                raise ValueError(
                    f"{shot.panel}: missing current independent {kind} review"
                )
            record = load(path)
            check_review(issue, shot, kind, record)
            if record["status"] != "pass":
                raise ValueError(f"{shot.panel}: {kind} needs revision or retest")


def main():
    import json

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("render", "packet", "verify", "review"))
    parser.add_argument("issue", type=Path)
    parser.add_argument("--panel", action="append")
    parser.add_argument("--blender-python", default=sys.executable)
    parser.add_argument("--review", type=Path)
    parser.add_argument("--phase", choices=("guide", "ink"))
    args = parser.parse_args()
    issue = args.issue.resolve()
    try:
        if args.command == "render":
            render(issue, args.panel, args.blender_python)
        elif args.command == "packet":
            print(json.dumps(packet(issue, args.panel), ensure_ascii=False, indent=2))
        elif args.command == "verify":
            verify(issue, args.panel, args.phase)
        elif args.review:
            save_review(issue, args.review)
        else:
            parser.error("review requires --review")
    except (
        ValueError,
        TypeError,
        KeyError,
        OSError,
        subprocess.CalledProcessError,
    ) as error:
        parser.exit(1, f"{error}\n")


if __name__ == "__main__":
    main()
