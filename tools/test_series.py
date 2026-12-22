import json
import shutil
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from PIL import Image


class SeriesTest(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.campaign = self.root / "Campaign"
        self.studio = self.root / "Studio"
        self.campaign.mkdir()
        tools = self.studio / "tools"
        tools.mkdir(parents=True)
        for path in Path(__file__).parent.glob("*.py"):
            if not path.name.startswith("test_"):
                shutil.copyfile(path, tools / path.name)

    def run_tools(self, code, error=None):
        result = subprocess.run(
            [
                sys.executable,
                "-I",
                "-c",
                "import sys; sys.path.insert(0, 'tools')\n" + code,
            ],
            cwd=self.studio,
            text=True,
            capture_output=True,
        )
        if error:
            self.assertNotEqual(result.returncode, 0)
            self.assertIn(error, result.stderr)
        else:
            self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout

    def configure(self, **settings):
        (self.campaign / "production.json").write_text(json.dumps(settings))

    def test_new_cast_and_lettering(self):
        self.configure(master="Train.blend")
        (self.campaign / "style.json").write_text(
            json.dumps(
                {
                    "title": "North & South",
                    "reader_slug": "north-south",
                    "label_phrases": {"All aboard.": "End"},
                }
            )
        )
        models = self.studio / "Art/Models"
        models.mkdir(parents=True)
        (models / "Train.blend").write_bytes(b"fixture")
        issue = self.studio / "Issues/Pilot"
        (issue / "Lettering").mkdir(parents=True)
        (issue / "Art").mkdir()
        Image.new("RGB", (1024, 1536), "navy").save(issue / "Art/01.png")
        (issue / "Story.md").write_text(
            "# Platform Seven\n## Reading draft\n### 1 · The train\n"
            "**Caption** — One train left.\n**Caption** — All aboard.\n"
        )
        (issue / "inserts.json").write_text("{}")
        (issue / "Lettering/01.json").write_text(
            json.dumps(
                [
                    ["Caption", "One train left.", 200, 60, 24],
                    ["Caption", "All aboard.", 512, 300, 26],
                ]
            )
        )
        self.run_tools("""
from pathlib import Path
from script_review import present, decide
from letter_issue import render, lettering_layout
from identity_cards import render as gallery
from scene_review import verify_shot, sha
import geometry, psychoreader

issue = Path("Issues/Pilot")
token, _ = present(issue)
decide(issue, "approve", token, "Approve this script")
render(issue, ["01"], Path("result.pdf"))
assert lettering_layout(("Caption", "One train left.", 100, 90, 18))[0] == "box"
assert lettering_layout(("Caption", "All aboard.", 100, 90, 18))[0] == "text"
assert "North &amp; South · Art direction" in gallery({}, Path.cwd(), Path("index.html"))
assert psychoreader.SERIES == "north-south"
digest = sha(Path("Art/Models/Train.blend"))
shot = {"master_sha256": digest, "camera": {"lens": 50}, "cast": {"Conductor": {}}}
assert verify_shot("S08-001", shot) == {"Train.blend": digest}
assert geometry.requirements(issue, {"S08-001": {"shot_file": "unused"}}) == {}
""")
        self.assertIn(b"North & South", (self.studio / "result.pdf").read_bytes())

    def test_configured_lettering_with_built_in_fonts(self):
        (self.campaign / "style.json").write_text(json.dumps({
            "introductions": {"Nameplate": {
                "font": "Voice", "subtitle_size": 16, "fill": "#ffcc00",
                "echo": "#331100", "treatments": {"Piper": {"caps": True}},
            }},
            "sound_trails": {"tick tock": [[0, 0, 1, 0], [60, 12, 0.8, -10]]},
            "label_phrases": {"CLANG": "FX"},
        }))
        self.run_tools("""
from reportlab.pdfgen.canvas import Canvas
from letter_issue import register_fonts, lettering_layout, lettering

register_fonts()
name = ["Nameplate", "Piper|· Engineer", 512, 120, 36]
assert lettering_layout(name)[4] == ["PIPER", "Engineer"]
assert lettering_layout(["Sound", "CLANG", 210, 300, 24])[3] == "Impact"
canvas = Canvas("sample.pdf")
lettering(canvas, name)
lettering(canvas, ["Sound", "tick tock", 120, 420, 18])
canvas.save()
""")
        self.assertTrue((self.studio / "sample.pdf").read_bytes().startswith(b"%PDF"))

    def test_native_crop_covers_both_frame_dimensions(self):
        crop = self.studio / "Issues/Pilot/Panels/P1/clean.png"
        crop.parent.mkdir(parents=True)
        check = """
from pathlib import Path
from psychoreader import check_sources, panels
check_sources(Path("Issues/Pilot"), ["P1"], panels([[300]], 500, 300))
"""
        self.run_tools(check, "P1 needs a native clean.png")
        for width, height in [(499, 300), (2048, 299), (500, 300)]:
            with self.subTest(width=width, height=height):
                Image.new("RGB", (width, height)).save(crop)
                self.run_tools(check, None if (width, height) == (500, 300) else "smaller")

    def test_default_review_requires_separate_face_likeness(self):
        self.run_tools("""
import json
from pathlib import Path
from comic import art
from scene_review import ART
image, source = Path("study.png"), Path("portrait.png")
image.write_bytes(b"study")
source.write_bytes(b"reference")
art(image, [source])
path = Path("study.png.review.json")
notes = json.loads(path.read_text())
notes.update(status="pass", hands="none", continuity="profile", **dict.fromkeys(ART, "profile"))
notes.update(art_cast=["Conductor"], reviewer="Independent reader", cast_evidence="Only one figure")
path.write_text(json.dumps(notes))
""")
        self.run_tools("from comic import art; from pathlib import Path; art(Path('study.png'))", "face_likeness")
        self.run_tools("""
import json
from pathlib import Path
from comic import art
path = Path("study.png.review.json")
notes = json.loads(path.read_text())
notes["face_likeness"]["Conductor"] = dict(status="revise", reference="portrait.png",
    evidence="Ink has a pointed jaw while the portrait has a square jaw.",
    repair="Restore square jaw.", preserve="Keep hat.", retest="Compare profile.")
path.write_text(json.dumps(notes))
""")
        self.run_tools("from comic import art; from pathlib import Path; art(Path('study.png'))", "Restore square jaw")
        self.run_tools("""
import json
from pathlib import Path
from comic import art
path = Path("study.png.review.json")
notes = json.loads(path.read_text())
notes["face_likeness"]["Conductor"].update(status="pass", evidence="The square jaw matches the profile.")
path.write_text(json.dumps(notes))
assert "Reviewed" in art(Path("study.png"))
""")

    def test_standalone_review_requires_series_evidence(self):
        self.configure(rules=True)
        rules = self.campaign / "rules"
        rules.mkdir()
        (rules / "__init__.py").write_text("from . import review\n")
        (rules / "review.py").write_text("""
def standalone_template():
    return {"costume": ""}

def check_standalone(notes, check_fields):
    check_fields(notes, ["costume"], "Series")
""")
        self.run_tools("""
import json
from pathlib import Path
from comic import art
from scene_review import ART
image, source = Path("study.png"), Path("original.png")
image.write_bytes(b"study")
source.write_bytes(b"reference")
art(image, [source])
path = Path("study.png.review.json")
notes = json.loads(path.read_text())
assert notes["costume"] == ""
notes.update(status="pass", hands="none", continuity="front", **dict.fromkeys(ART, "profile"))
notes.update(art_cast=[], reviewer="Independent reader", cast_evidence="Only costume on a hanger.")
path.write_text(json.dumps(notes))
""")
        self.run_tools("from comic import art; from pathlib import Path; art(Path('study.png'))", "costume")
        self.run_tools("""
import json
from pathlib import Path
from comic import art
path = Path("study.png.review.json")
notes = json.loads(path.read_text())
notes["costume"] = "The right sleeve covers the glove."
path.write_text(json.dumps(notes))
assert "Reviewed" in art(Path("study.png"))
""")

    def test_board_without_a_project_font(self):
        Image.new("RGB", (520, 340), "navy").save(self.studio / "frame.png")
        self.run_tools("""
from scene_review import render_board
render_board([("S08-001", "frame.png", {"page": 1, "panel": 1, "elapsed": "00:05"})], "board.jpg")
""")
        with Image.open(self.studio / "board.jpg") as board:
            self.assertGreater(board.height, 340)
            self.assertGreater(board.convert("L").getextrema()[1], 200)

    def test_only_declared_history_bypasses_new_script_approval(self):
        self.configure(
            archives={"Issues/Pilot": "proofs"}, examples=["Examples/Station"]
        )
        self.run_tools("""
from script_review import ROOT, require_script
for directory in ("Issues/Pilot", "Examples/Station"):
    assert require_script(ROOT / directory) is None
""")
        self.run_tools(
            "from script_review import ROOT, require_script; require_script(ROOT/'Issues/Pilot/New')",
            "Story.md",
        )
        self.configure(examples=["Issues/Pilot"])
        self.run_tools("import series", "inside Examples")
        self.configure(archives={"Issues/Pilot": "typo"})
        self.run_tools("import series", "unreviewed or proofs")

    def test_review_only_project_can_extend_the_staging_brief(self):
        self.configure(rules=True)
        rules = self.campaign / "rules"
        rules.mkdir()
        (rules / "__init__.py").write_text("from . import review\n")
        (rules / "review.py").write_text(
            "def staging_prompt(frame):\n    return ' Check the ticket.'\n"
        )
        output = self.run_tools("""
from panel_review import roles
from series import details_rules, staging_rules
assert details_rules is None and staging_rules is None
print(roles({"panel": "P", "frames": {"P": {}}})["staging"])
""")
        self.assertIn("Check the ticket.", output)

    def test_archive_script_cannot_replace_a_live_draft(self):
        self.configure(archive_stories={"Issues/Pilot": "Issues/old.md"})
        self.run_tools("import series", "Only archived editions")
        self.configure(
            archives={"Issues/Pilot": "proofs"},
            archive_stories={"Issues/Pilot": "Issues/old.md"},
        )
        self.run_tools("""
from letter_issue import ROOT, story_path
assert story_path(ROOT/"Issues/Pilot") == ROOT/"Issues/old.md"
assert story_path(ROOT/"Issues/Pilot/Next") == ROOT/"Issues/Pilot/Next/Story.md"
""")

    def test_configured_rules_cannot_disappear_silently(self):
        self.configure(rules=True)
        self.run_tools("import series", "Restore Campaign/rules")

    def test_raw_workflow_never_loads_a_sibling_campaign(self):
        self.configure(rules=True)
        self.studio = self.studio.rename(self.root / "workflow")
        self.run_tools("import series; assert not series.production")
