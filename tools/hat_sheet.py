"""Lay out the reference sheet from actual Cycles renders. Run from the comic root."""

from pathlib import Path

from reportlab.lib.colors import HexColor
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen.canvas import Canvas

FOLDER = Path("Art/Models/Hat of Vermin")
W, H = 1200, 1480
INK = "#291e1b"
RUST = "#823629"
PAPER = "#f4e8ce"
MUTED = "#775a42"
for name, font in [("Fell", "IMFeENrm28P"), ("Voice", "Kalam-Bold")]:
    pdfmetrics.registerFont(TTFont(name, str(Path("Art/Lettering") / (font + ".ttf"))))
c = Canvas(str(FOLDER / "Reference.pdf"), pagesize=(W * 0.6, H * 0.6), invariant=1)
c.setTitle("Hat of Vermin • Krustus Krandle • Costume reference")
c.setAuthor("Campaign Comic")
c.scale(0.6, 0.6)


def label(x, y, txt, size=23, font="Fell", color=INK, align="left"):
    c.setFillColor(HexColor(color))
    c.setFont(font, size)
    {"left": c.drawString, "center": c.drawCentredString, "right": c.drawRightString}[
        align
    ](x, H - y, txt)


def rule(x, y, u, v, width=1, color=MUTED):
    c.setStrokeColor(HexColor(color))
    c.setLineWidth(width)
    c.line(x, H - y, u, H - v)


def frame(x, y, w, h, width=1, color=INK, fill=None):
    c.setStrokeColor(HexColor(color))
    if fill:
        c.setFillColor(HexColor(fill))
    c.setLineWidth(width)
    c.rect(x, H - y - h, w, h, fill=int(bool(fill)))


def art(name, x, y, w, h):
    c.drawImage(
        str(FOLDER / (name + ".png")),
        x,
        H - y - h,
        w,
        h,
        preserveAspectRatio=True,
        anchor="c",
        mask="auto",
    )


def section(y, title, sub):
    rule(54, y - 31, 1146, y - 31, 2, INK)
    label(56, y, title, 23, "Voice", RUST)
    label(1144, y, sub, 20, "Fell", MUTED, "right")


frame(0, 0, W, H, 0, PAPER, PAPER)
frame(20, 20, 1160, 1440, 2.6)
frame(26, 26, 1148, 1428, 0.8)
label(55, 67, "CURSE OF STRAHD    /    COSTUME STUDIES", 19, "Voice", RUST)
label(1145, 67, "KRUSTUS KRANDLE     •     01", 19, "Voice", RUST, "right")
rule(54, 81, 1146, 81, 1.2)
label(53, 167, "Hat of Vermin", 89)
label(1144, 131, "Human monk", 31, "Fell", INK, "right")
label(
    1144, 163, "Weathered felt  /  braided hemp  /  bronze", 21, "Fell", MUTED, "right"
)
art("Three quarter", 30, 174, 716, 466)
rule(750, 203, 750, 614, 1)
art("Details", 768, 201, 380, 270)
label(787, 503, "WEARER’S RIGHT", 21, "Voice", RUST)
for j, line in enumerate(
    [
        "One barred feather, a sprig of red",
        "berries, a curved tooth and a bronze",
        "tree charm share one knot. The left",
        "side carries only the rope band.",
    ]
):
    label(787, 530 + 26 * j, line, 21)
section(
    671, "01   /   TURNAROUND", "Angles start at the front and turn toward his right."
)
names = [
    "Front",
    "Front right",
    "Right",
    "Back right",
    "Back",
    "Back left",
    "Left",
    "Front left",
]
for i, name in enumerate(names):
    x = 55 + (i % 4) * 274
    y = 677 + (i // 4) * 204
    art(f"{i * 45:03}", x - 4, y, 278, 172)
    label(x + 135, y + 175, f"{i * 45}°   ·   {name}", 21, "Fell", INK, "center")
section(
    1123,
    "02   /   FIT & HANDLING",
    "Keep the small tree charm separate from his larger stone crest.",
)
for i, name in enumerate(["Worn", "In hand", "Underside"]):
    x = 58 + i * 365
    art(name, x, 1145, 350, 245)
    label(
        x + 175,
        1423,
        [
            "Worn  ·  right temple",
            "Removed  ·  left hand",
            "Underside  ·  hollow crown",
        ][i],
        21,
        "Fell",
        INK,
        "center",
    )
c.showPage()
c.save()
