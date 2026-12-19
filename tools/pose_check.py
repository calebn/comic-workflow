"""Conservative world-space screens for the studio biped. Distances scale with leg length."""

from itertools import pairwise, product
from math import acos, degrees, dist, hypot, isfinite


def diff(a, b):
    return tuple(x - y for x, y in zip(a, b, strict=True))


def dot(a, b):
    return sum(x * y for x, y in zip(a, b, strict=True))


def bend(a, b, c):
    u, v = diff(b, a), diff(c, b)
    return degrees(acos(max(-1, min(1, dot(u, v) / (hypot(*u) * hypot(*v))))))


def separation(a, b, c, d):
    """Closest point pair on two finite segments, including parallel segments."""
    u, v, w = diff(b, a), diff(d, c), diff(a, c)
    uu, vv, uv = dot(u, u), dot(v, v), dot(u, v)
    uw, vw = dot(u, w), dot(v, w)
    det = uu * vv - uv * uv

    def clamp(t):
        return min(1, max(0, t))

    pairs = [(s, clamp((vw + s * uv) / vv)) for s in (0, 1)]
    pairs.extend((clamp((t * uv - uw) / uu), t) for t in (0, 1))
    if det > 1e-10 * uu * vv:
        s, t = (uv * vw - vv * uw) / det, (uu * vw - uv * uw) / det
        if 0 <= s <= 1 and 0 <= t <= 1:
            pairs.append((s, t))
    return min(
        hypot(*(z + s * x - t * y for x, y, z in zip(u, v, w))) for s, t in pairs
    )


def scale(chains):
    leg = chains["leg.L"]
    return dist(*leg[:2]) + dist(*leg[1:3])


def validate(actor):
    chains = actor["chains"]
    for name, count in (
        ("spine", 5),
        ("arm.L", 4),
        ("arm.R", 4),
        ("leg.L", 4),
        ("leg.R", 4),
    ):
        points = chains[name]
        if len(points) != count or any(
            len(p) != 3 or not all(map(isfinite, p)) for p in points
        ):
            raise ValueError("missing joint")
        if name != "spine" and any(dist(a, b) < 1e-6 for a, b in pairwise(points)):
            raise ValueError("collapsed limb")
    if dist(chains["spine"][0], chains["spine"][2]) < 1e-6:
        raise ValueError("collapsed torso")
    if not 0 <= actor["neck"] <= 180:
        raise ValueError("invalid neck rotation")
    for side in "LR":
        probe = actor["feet"][side]
        if probe is not None and (not isfinite(probe["gap"]) or not probe["surface"]):
            raise ValueError("invalid support probe")


def screen(actor, support="either"):
    chains = actor["chains"]
    unit = scale(chains)
    flags = {}
    angles = {"neck": (actor["neck"], 95)}
    for side in "LR":
        arm, leg = chains["arm." + side], chains["leg." + side]
        angles["elbow." + side] = (bend(*arm[:3]), 165)
        angles["wrist." + side] = (bend(*arm[1:]), 100)
        angles["knee." + side] = (bend(*leg[:3]), 165)
    for joint, (angle, limit) in angles.items():
        if angle > limit:
            flags[joint] = (
                f"{angle:.1f}° exceeds {limit}°. Ease the bend and retrace adjacent joints from the side."
            )

    if dist(chains["leg.L"][2], chains["leg.R"][2]) < 0.09 * unit:
        flags["ankles"] = (
            "Ankle centers nearly coincide. Separate the legs and confirm boot clearance from behind."
        )
    for side, other in (("L", "R"), ("R", "L")):
        arm = chains["arm." + side]
        if separation(*arm[:2], chains["spine"][0], chains["spine"][2]) < 0.11 * unit:
            flags["torso." + side] = (
                "Upper arm crosses the torso core. Move the elbow clear and inspect the chest in profile."
            )
        if separation(*arm[2:], *chains["arm." + other][:2]) < 0.075 * unit:
            flags["hand." + side] = (
                "Hand overlaps opposite upper arm. Check contact and separate intersecting surfaces in the reverse view."
            )
    for limb in ("arm", "leg"):
        left, right = chains[limb + ".L"], chains[limb + ".R"]
        if any(
            separation(*left[i : i + 2], *right[j : j + 2]) < 0.065 * unit
            for i, j in product(range(2), repeat=2)
        ):
            flags[limb] = (
                "Opposing limbs nearly intersect. Separate in depth and check both side views."
            )

    if support not in ("airborne", "supported"):
        feet = actor["feet"]
        planted = {s for s in "LR" if feet[s] and abs(feet[s]["gap"]) <= 0.06 * unit}
        required = {"both": "LR", "left": "L", "right": "R", "either": ""}[support]
        if (
            not planted
            or not set(required) <= planted
            or any(f and f["gap"] < -0.06 * unit for f in feet.values())
        ):
            flags["ground"] = (
                f"Check {support} foot contact against {feet}. Align soles to the intended surface and "
                "verify in profile, or document flight or other support on the beat."
            )
    return flags


def compare(previous, current, held):
    old, new = previous["chains"], current["chains"]
    unit = scale(new)
    if held:
        for chain in ("spine", "arm.L", "arm.R", "leg.L", "leg.R"):
            delta = max(dist(a, b) for a, b in zip(old[chain], new[chain]))
            if delta > 0.08 * unit:
                yield (
                    chain,
                    f"Held {chain} moved {delta:.3f} scene units. Restore the prior joints and overlay both traces.",
                )
    else:

        def axis(chains, limb):
            return diff(chains[limb + ".L"][0], chains[limb + ".R"][0])

        for limb in ("arm", "leg"):
            a, b = axis(old, limb), axis(new, limb)
            if dist(old["spine"][3], new["spine"][3]) < 0.5 * unit and dot(
                a, b
            ) < -0.5 * hypot(*a) * hypot(*b):
                yield (
                    limb,
                    "Body sides reverse near a fixed head. Check for an unshown roll and compare both traces.",
                )
