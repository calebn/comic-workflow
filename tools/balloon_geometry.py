"""Speech outlines and lettering checks for the top-origin proof grid."""

import math


def boundary(a, b, angle):
    """Point on a rounded balloon in normalized polar coordinates."""
    u, v = math.cos(angle), math.sin(angle)
    scale = (abs(u) ** 2.6 + abs(v) ** 2.6) ** (-1 / 2.6)
    return a * u * scale, b * v * scale


def balloon_path(p, a, b, dx, dy):
    """Trace one closed outline, replacing a short arc with a tapered, curved tail."""
    angle = math.atan2(dy / b, dx / a)
    x, y = boundary(a, b, angle)
    gap = math.hypot(dx, dy) - math.hypot(x, y)
    if gap < 5:
        raise ValueError("Tail inside balloon")
    speed = math.dist(boundary(a, b, angle - 0.01), boundary(a, b, angle + 0.01)) / 0.02
    half_angle = min(0.30, min(12, gap * 0.32) / speed)
    first = angle + half_angle
    arc = math.tau - 2 * half_angle
    start = boundary(a, b, first)
    p.moveTo(*start)
    for i in range(1, 161):
        end = boundary(a, b, first + arc * i / 160)
        p.lineTo(*end)
    bend = min(15, gap * 0.11)
    nx, ny = -math.sin(math.atan2(dy, dx)) * bend, math.cos(math.atan2(dy, dx)) * bend

    def control(edge, t):
        return (edge[0] * (1 - t) + dx * t + nx, edge[1] * (1 - t) + dy * t + ny)

    p.curveTo(*control(end, 0.29), *control(end, 0.74), dx, dy)
    p.curveTo(*control(start, 0.74), *control(start, 0.29), *start)
    p.close()
    return gap


class Outline:
    def __init__(self, x, y):
        self.x = x
        self.y = y
        self.points = []

    def moveTo(self, x, y):
        self.lineTo(x, y)

    def lineTo(self, x, y):
        self.points.append((self.x + x, self.y - y))

    def curveTo(self, x1, y1, x2, y2, x3, y3):
        start_x, start_y = self.points[-1]
        local_x, local_y = start_x - self.x, self.y - start_y
        for step in range(1, 25):
            t = step / 24
            u = 1 - t
            self.lineTo(
                u**3 * local_x + 3 * u**2 * t * x1 + 3 * u * t**2 * x2 + t**3 * x3,
                u**3 * local_y + 3 * u**2 * t * y1 + 3 * u * t**2 * y2 + t**3 * y3,
            )

    def close(self):
        self.points.append(self.points[0])


def check_geometry(page, spec, shapes, geometry):
    from PIL import Image, ImageChops, ImageDraw

    speech = {str(i) for i, s in enumerate(shapes) if s and s[0] == "speech"}
    targets = geometry.get("mouths", {})
    off_panel = geometry.get("off_panel", {})
    if speech != targets.keys() | off_panel.keys() or targets.keys() & off_panel.keys():
        raise ValueError(f"Page {page} lettering geometry needs a target for each speech balloon")

    protected = Image.new("1", (1024, 1536))
    clear_regions = geometry.get("keep_clear", {})
    for box in clear_regions.values():
        ImageDraw.Draw(protected).rectangle(tuple(box), fill=1)
    occupied = Image.new("1", protected.size)

    for i, shape in enumerate(shapes):
        if shape is None or shape[0] == "text":
            continue
        kind, a, b = shape
        who, phrase, x, y, _, *tip = spec[i]
        label = f"Page {page} item {i} ({who}: {phrase.replace('|', ' ')})"
        mask = Image.new("1", protected.size)
        draw = ImageDraw.Draw(mask)
        if kind == "box":
            draw.rectangle((x - a - 2, y - b - 2, x + a + 3, y + b + 4), fill=1)
        else:
            tx, ty = tip
            if not (4 <= tx <= 1020 and 4 <= ty <= 1532):
                raise ValueError(f"{label} has a tail outside the page")
            dx, dy = tx - x, ty - y
            outline = Outline(x, y)
            if balloon_path(outline, a, b, dx, -dy) > 115:
                raise ValueError(f"{label} has a tail longer than 115 grid pixels")
            draw.polygon(outline.points, fill=1)
            draw.line(outline.points, fill=1, width=4)
            key = str(i)
            mx, my = off_panel[key]["point"] if key in off_panel else targets[key]
            length = math.hypot(dx, dy)
            mx, my = mx - tx, my - ty
            distance = math.hypot(mx, my)
            across = abs(dx * my - dy * mx) / length
            forward = (dx * mx + dy * my) / length
            if distance > 90 or across > 55 or forward < -12:
                raise ValueError(f"{label} points away from its speaker target")
        if ImageChops.logical_and(mask, protected).getbbox():
            names = [
                name for name, box in clear_regions.items()
                if mask.crop((box[0], box[1], box[2] + 1, box[3] + 1)).getbbox()
            ]
            raise ValueError(f"{label} covers {', '.join(names)}")
        if ImageChops.logical_and(mask, occupied).getbbox():
            raise ValueError(f"{label} overlaps earlier lettering")
        occupied = ImageChops.logical_or(occupied, mask)
