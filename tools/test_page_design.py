import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image

import page_design
from scene_review import direct, index, plan, ready, stage
from script_review import require_script
from test_script_review import approved_fixture


def design_fixture(issue):
    rows = index(issue)
    pages = {}
    Image.new("RGB", (128, 50), "white").save(issue / "draft.png")
    for key, row in rows.items():
        number = f"{int(row['page']):02}"
        page = pages.setdefault(
            number,
            dict(page=number, size=[1280, 500], thumbnail="draft.png", panels=[]),
        )
        page["panels"].append(
            dict(id=key, purpose="Hold on the street.", lettering="Keep the top clear.")
        )
    for page in pages.values():
        width = 1280 // len(page["panels"])
        for i, panel in enumerate(page["panels"]):
            panel["box"] = [i * width, 0, width, 500]
    option = dict(
        pages=list(pages.values()),
        reader="Fixture reader",
        page_read="Street first.",
        phone_read="The pause holds.",
    )
    sequence = dict(
        important=False,
        intent="Expect a knock.",
        timing="Wait in silence.",
        turn="Hold before the door opens.",
        mobile="Keep the door visible.",
        options=[option],
        selected=0,
        reason="The wide view delays the knock.",
    )
    path = issue / page_design.MANIFEST
    path.write_text(json.dumps({"sequences": [sequence]}))
    (sequence["digest"],) = page_design.check(issue, rows, inspect=True)
    path.write_text(json.dumps({"sequences": [sequence]}))
    return sequence


class DesignTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.issue = Path(tmp.name)
        approved_fixture(self.issue)
        (self.issue / "panels.tsv").write_text(
            "panel_id\tpage\tpanel\tshot_file\tscene_or_line\tcontinuity\tart_state\tidentity_cast\n"
            "S01-001\t1\t1\t\tWait.\tStill.\tplanned\tnone\n"
            "S01-002\t1\t2\t\tKnock.\tOpen.\tplanned\tnone\n"
        )
        self.rows = index(self.issue)

    def save(self, sequence):
        (self.issue / page_design.MANIFEST).write_text(
            json.dumps({"sequences": [sequence]})
        )

    def test_entry_points_stop_before_blocking(self):
        for fn, args in [
            (plan, ("street", list(self.rows))),
            (direct, ("street",)),
            (stage, ("street", "unused")),
            (ready, (self.rows,)),
        ]:
            with self.subTest(fn=fn), self.assertRaisesRegex(ValueError, "Page design"):
                fn(self.issue, *args)
        design_fixture(self.issue)
        self.assertTrue(plan(self.issue, "street", list(self.rows)).is_file())
        (self.issue / "draft.png").write_bytes(b"new")
        with self.assertRaisesRegex(ValueError, "changed"):
            stage(self.issue, "street", "unused")

    def test_important_turn_and_final_geometry(self):
        seq = design_fixture(self.issue)
        seq["important"] = True
        self.save(seq)
        with self.assertRaisesRegex(ValueError, "two"):
            page_design.check(self.issue, self.rows, inspect=True)
        other = json.loads(json.dumps(seq["options"][0]))
        other["reader"] = "Second reader"
        seq["options"].append(other)
        self.save(seq)
        with self.assertRaisesRegex(ValueError, "distinct"):
            page_design.check(self.issue, self.rows, inspect=True)
        page = other["pages"][0]
        page["thumbnail"] = "alternate.png"
        Image.new("RGB", (128, 50), "gray").save(self.issue / "alternate.png")
        page["panels"][1]["box"] = [500, 100, 780, 400]
        seq["selected"] = 1
        self.save(seq)
        (seq["digest"],) = page_design.check(self.issue, self.rows, inspect=True)
        self.save(seq)
        layout = self.issue / "Layout review.json"
        layout.write_text(json.dumps({"pages": {"01": page}}))
        briefs = page_design.check(self.issue, self.rows, final=True)
        self.assertEqual(briefs["S01-002"]["box"], [500, 100, 780, 400])
        page["panels"][1]["box"][0] -= 10
        layout.write_text(json.dumps({"pages": {"01": page}}))
        with self.assertRaisesRegex(ValueError, "Final layout"):
            page_design.check(self.issue, self.rows, final=True)

    def test_coverage_and_source(self):
        seq = design_fixture(self.issue)
        row = self.rows["S01-001"]
        row["art_state"] = "layered"
        page_design.check(self.issue, self.rows)
        row["scene_or_line"] = "Rush."
        with self.assertRaisesRegex(ValueError, "changed"):
            page_design.check(self.issue, self.rows)
        seq["options"][0]["pages"][0]["panels"].reverse()
        self.save(seq)
        with self.assertRaisesRegex(ValueError, "reading order"):
            page_design.check(self.issue, self.rows, inspect=True)

    def test_order_and_thumbnail_validation(self):
        design_fixture(self.issue)
        self.rows["S01-002"]["page"] = "2"
        with self.assertRaisesRegex(ValueError, "panel order"):
            page_design.check(self.issue, self.rows, inspect=True)
        (self.issue / "draft.png").write_text("{}")
        with self.assertRaises(OSError):
            page_design.check(self.issue, index(self.issue), inspect=True)

    def test_signed_migration_cannot_authorize_new_work(self):
        proof = "b" * 64
        frozen = hashlib.sha256(
            (require_script(self.issue) + proof).encode()
        ).hexdigest()
        path = self.issue.resolve()
        with (
            patch.dict(page_design.LAYOUT_MIGRATION, {path: proof}),
            patch.dict(page_design.DESIGN_MIGRATION, {path: frozen}),
            patch("layout_review.legacy_digest", return_value=proof),
        ):
            self.assertEqual(
                page_design.check(path, self.rows, verify_existing=True), {}
            )
            with self.assertRaisesRegex(ValueError, "Missing"):
                stage(path, "street", "unused")
            approved_fixture(path)
            with self.assertRaisesRegex(ValueError, "Missing"):
                page_design.check(path, self.rows, verify_existing=True)
