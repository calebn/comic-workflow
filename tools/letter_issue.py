"""Typeset the script over full-page art. Coordinates use the 1024 x 1536 proof grid."""

import argparse
import json
import re
from pathlib import Path

from balloon_geometry import balloon_path, check_geometry
from script_review import require_script
from series import ARCHIVE_STORIES, ROOT, STYLE

FONTS = STYLE.get("fonts", {})
LABEL_PHRASES = STYLE.get("label_phrases", {})
PALETTE = STYLE.get("palette", {})
INK = PALETTE.get("ink", "#171717")
PAPER = PALETTE.get("paper", "#ffffff")
ACCENT = PALETTE.get("accent", PAPER)
LABELS = {"Title", "Series", "Plaque", "End", *STYLE.get("labels", [])}
IN_ART = set(STYLE.get("in_art", []))


def story_path(issue):
    return ARCHIVE_STORIES.get(issue.resolve(), issue / "Story.md")


def lines_from_draft(path):
    section = path.read_text().split("## Reading draft\n", 1)[1].split("\n## ", 1)[0]
    pages = re.split(r"^### \d+ · ", section, flags=re.MULTILINE)[1:]
    result = {}
    for i, p in enumerate(pages, 1):
        result[f"{i:02}"] = [
            (a.split(",")[0], b.strip())
            for a, b in re.findall(
                r"\*\*([^*]+)\*\* — (.+?)(?= \*\*|$)", p, re.MULTILINE
            )
        ]
    return result


def nameplate_style(phrase):
    base = STYLE["introductions"]["Nameplate"]
    name = phrase.partition("|")[0]
    return base | base.get("treatments", {}).get(name, {})


def lettering_layout(item):
    from reportlab.pdfbase import pdfmetrics

    who, phrase, x, y, size, *tip = item
    intro = STYLE.get("introductions", {}).get(who)
    if intro and who == "Nameplate":
        intro = nameplate_style(phrase)
        name, separator, subtitle = phrase.partition("|")
        if not separator or not name.strip() or not subtitle.strip():
            raise ValueError("A nameplate needs a name and subtitle separated by |")
        if intro.get("caps"):
            name = name.upper()
        subtitle = subtitle.removeprefix("· ")
        subsize = intro["subtitle_size"]
        widths = [
            pdfmetrics.stringWidth(name, intro["font"], size),
            pdfmetrics.stringWidth(subtitle, "Story", subsize),
        ]
        a, b = max(widths) / 2 + 6, (size + subsize) / 2 + 7
        return "nameplate", a, b, intro["font"], [name, subtitle], widths, size
    caption = who == "Caption" and phrase not in LABEL_PHRASES
    effect = who == "FX" or LABEL_PHRASES.get(phrase) == "FX"
    label = phrase in LABEL_PHRASES or who in LABELS or intro
    font = "Impact" if effect else "Story" if caption or label else "Voice"
    if intro:
        font = intro["font"]
    words = phrase if caption or label else phrase.upper()
    lines = words.split("|")
    lead = size * (1.04 if font == "Voice" else 1.10)
    widths = [pdfmetrics.stringWidth(line, font, size) for line in lines]
    w = max(widths)
    h = lead * len(lines)
    if caption or who == "Plaque":
        kind = "box"
        a, b = w / 2 + 18, h / 2 + 10
    elif label or effect:
        kind = "text"
        a, b = w / 2, h / 2
    else:
        kind = "speech"
        a, b = w * 0.57 + 17, h * 0.60 + 14
    return kind, a, b, font, lines, widths, lead


def lettering(c, item):
    from reportlab.lib.colors import HexColor

    who, phrase, x, y, size, *tip = item
    kind, a, b, font, lines, widths, lead = lettering_layout(item)
    effect = who == "FX" or LABEL_PHRASES.get(phrase) == "FX"
    c.saveState()
    c.translate(x, 1536 - y)
    c.setLineJoin(1)
    c.setLineCap(1)
    fill = INK
    trail = STYLE.get("sound_trails", {}).get(phrase) if who == "Sound" else None
    if trail:
        for word, (dx, dy, scale, angle) in zip(phrase.split(), trail, strict=True):
            c.saveState()
            c.translate(dx, -dy)
            c.rotate(angle)
            c.setFont(font, size * scale)
            c.setStrokeColor(HexColor(PALETTE.get("outline", INK)))
            c.setLineWidth(size * scale * 0.18)
            c.drawCentredString(0, -size * scale * 0.3, word, mode=1)
            c.setFillColor(HexColor(PAPER))
            c.drawCentredString(0, -size * scale * 0.3, word)
            c.restoreState()
        c.restoreState()
        return
    if kind == "nameplate":
        intro = nameplate_style(phrase)
        subsize = intro["subtitle_size"]
        baseline = b - size * 0.83
        if x - a < 4 or x + a > 1020 or y - b < 4 or y + b > 1532:
            raise ValueError(f"Nameplate outside page: {phrase}")
        c.saveState()
        c.rotate(intro.get("rise", 0))
        c.transform(1, 0, intro.get("slant", 0), 1, 0, 0)
        c.setFont(font, size)
        c.setFillColor(HexColor(intro["echo"]))
        c.drawCentredString(4, baseline - 5, lines[0])
        c.setFillColor(HexColor(intro["fill"]))
        if "edge" in intro:
            c.setStrokeColor(HexColor(intro["edge"]))
            c.setLineWidth(size * 0.036)
            c.drawCentredString(0, baseline, lines[0], mode=1)
        c.drawCentredString(0, baseline, lines[0])
        c.restoreState()
        if "rule" in intro:
            c.setStrokeColor(HexColor(intro["rule"]))
            c.setLineWidth(2)
            c.line(-a, baseline - 7, a, baseline - 7)
        c.setFont("Story", subsize)
        c.setFillColor(HexColor(PAPER))
        c.drawCentredString(0, -b + 5, lines[1])
        c.restoreState()
        return
    if kind == "box":
        c.setFillColor(HexColor(INK))
        c.rect(-a + 3, -b - 4, 2 * a, 2 * b, stroke=0, fill=1)
        c.setLineWidth(3.5)
        c.setFillColor(
            HexColor(PALETTE.get("caption" if who == "Caption" else "plaque", PAPER))
        )
        c.setStrokeColor(HexColor(INK))
        c.rect(-a, -b, 2 * a, 2 * b, stroke=1, fill=1)
        c.setLineWidth(0.8)
        c.setStrokeColor(HexColor(PALETTE.get("border", INK)))
        c.rect(-a + 5, -b + 5, 2 * a - 10, 2 * b - 10, stroke=1)
    elif kind == "text":
        if phrase in LABEL_PHRASES:
            who = LABEL_PHRASES[phrase]
        if tip:
            c.rotate(tip[0])
        fill = {
            "Series": ACCENT,
            "End": ACCENT,
            "Title": PAPER,
            "FX": ACCENT,
        }.get(who, INK)
        if who in STYLE.get("introductions", {}):
            fill = STYLE["introductions"][who]["fill"]
    else:
        c.setFillColor(HexColor(PAPER))
        c.setStrokeColor(HexColor(INK))
        c.setLineWidth(3.5)
        p = c.beginPath()
        balloon_path(p, a, b, tip[0] - x, y - tip[1])
        c.drawPath(p, fill=1, stroke=1)
    if min(x - a, 1024 - x - a, y - b, 1536 - y - b) < 4:
        raise ValueError(f"Out of bounds {phrase} {a} {b}")
    c.setFont(font, size)
    for i, line in enumerate(lines):
        by = (len(lines) - 1 - 2 * i) * lead / 2 - size * (
            0.35 if font == "Voice" else 0.30
        )
        if who == "On the wall":
            # Searchable text beneath the painted inscription, with no visible type.
            c.drawCentredString(0, by, line, mode=3)
            continue
        if effect or who in ("Title", "Series", "End"):
            c.setStrokeColor(HexColor(PALETTE.get("outline", INK)))
            c.setLineWidth(size * (0.12 if effect else 0.085))
            t = c.beginText(-widths[i] / 2, by)
            t.setFont(font, size)
            t.setTextRenderMode(1)
            t.textOut(line)
            t.setTextRenderMode(0)
            c.drawText(t)
        c.setFillColor(HexColor(fill))
        c.drawCentredString(0, by, line)
    c.restoreState()


def validate(spec, expected, page):
    spoken = [
        (a, b.replace("|", " "))
        for a, b, *_ in spec
        if a not in ("FX", "Series", "Title")
    ]
    if spoken != expected:
        raise ValueError(
            f"Page {page} disagrees with the script: {spoken} vs {expected}"
        )
    for item in spec:
        if len(item) == 2 and item[0] in IN_ART:
            continue
        if len(item) not in (5, 6, 7) or item[4] <= 0:
            raise ValueError(f"Page {page} missing lettering coordinates: {item}")


def place_art(c, issue, jpg_dir, name, box, source_top=None):
    left, top, width, height = box
    if (
        min(left, top) < 0
        or min(width, height) <= 0
        or left + width > 1024
        or top + height > 1536
    ):
        raise ValueError(f"Panel outside page: {name}")
    path = jpg_dir / f"{name}.jpg" if jpg_dir else issue / "Art" / f"{name}.png"
    if source_top is None:
        c.drawImage(str(path), left, 1536 - top - height, width, height)
        return
    if not 0 <= source_top <= 1536 - height:
        raise ValueError(f"Crop outside source page: {name}")
    c.saveState()
    clip = c.beginPath()
    clip.rect(left, 1536 - top - height, width, height)
    c.clipPath(clip, stroke=0, fill=0)
    c.drawImage(str(path), 0, source_top - top, 1024, 1536)
    c.restoreState()


def register_fonts():
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont

    for name, fallback in {
        "Voice": "Helvetica-Bold",
        "Story": "Times-Roman",
        "Impact": "Helvetica-Bold",
    }.items():
        if name in FONTS:
            pdfmetrics.registerFont(TTFont(name, str(ROOT / FONTS[name])))
        else:
            pdfmetrics.registerFont(pdfmetrics.Font(name, fallback, "WinAnsiEncoding"))


def render(issue, pages, output, jpg_dir=None):
    from reportlab.pdfgen.canvas import Canvas
    from reportlab import rl_config

    require_script(issue)
    rl_config.useA85 = False
    register_fonts()
    story = story_path(issue)
    script = lines_from_draft(story)
    c = Canvas(str(output), pagesize=(512, 768), pageCompression=1, invariant=1)
    title = story.read_text().splitlines()[0].lstrip("# ").split(" · Reading draft")[0]
    series_title = STYLE.get("title", "")
    c.setTitle(title + (" • " + series_title if series_title else ""))
    c.setAuthor(STYLE.get("author", ""))
    c.setCreator(STYLE.get("creator", "Campaign Comic"))
    c.setSubject(issue.name)
    inserts = json.loads((issue / "inserts.json").read_text())
    geometry_path = issue / "Lettering geometry.json"
    geometry = (
        json.loads(geometry_path.read_text()) if geometry_path.is_file() else None
    )
    titles = re.findall(
        r"^### (\d+ · .+)$",
        story.read_text(),
        re.MULTILINE,
    )
    for page in pages:
        spec = json.loads((issue / "Lettering" / f"{page}.json").read_text())
        validate(spec, script[page], page)
        if geometry is not None:
            shapes = [
                lettering_layout(item)[:3] if len(item) > 2 else None for item in spec
            ]
            check_geometry(page, spec, shapes, geometry[page])
        c.bookmarkPage(page)
        c.addOutlineEntry(titles[int(page) - 1], page)
        c.saveState()
        c.scale(0.5, 0.5)
        place_art(c, issue, jpg_dir, page, [0, 0, 1024, 1536])
        for panel in inserts.get(page, []):
            place_art(c, issue, jpg_dir, **panel)
        for item in spec:
            if len(item) > 2:
                lettering(c, item)
        c.restoreState()
        c.showPage()
    c.save()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("issue", type=Path)
    parser.add_argument("pdf", type=Path)
    parser.add_argument("pages", nargs="*")
    parser.add_argument(
        "--jpg-dir", type=Path, help="Use precompressed page art for the mobile copy."
    )
    args = parser.parse_args()
    render(
        args.issue,
        args.pages or list(lines_from_draft(story_path(args.issue))),
        args.pdf,
        args.jpg_dir,
    )
