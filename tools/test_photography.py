import json
import struct
import sys
import tempfile
import unittest
import zlib
from pathlib import Path
from unittest.mock import patch

import photography
from comic import photography_guides
from scene_review import create, sha


def png(level):
    def chunk(name, data):
        return (
            struct.pack(">I", len(data))
            + name
            + data
            + struct.pack(">I", zlib.crc32(name + data))
        )

    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", 2, 1, 8, 0, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(bytes((0, level, 255))))
        + chunk(b"IEND", b"")
    )


class PhotographyTest(unittest.TestCase):
    def test_ready_checks_the_planned_frames_and_returns_their_guides(self):
        with patch("photography.verify") as verify, patch("photography.packet") as packet:
            packet.return_value = {"slam": {"paths": {"lit": "lit.png"}}}
            self.assertIsNone(photography_guides(self.issue, "unplanned"))
            verify.assert_not_called()
            self.assertEqual(photography_guides(self.issue, "slam"), {"lit": "lit.png"})
            verify.assert_called_once_with(self.issue, ["slam"], phase="guide")
            verify.side_effect = ValueError("needs revision")
            with self.assertRaisesRegex(ValueError, "needs revision"):
                photography_guides(self.issue, None)
            verify.assert_called_with(self.issue, None, phase="guide")

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.issue = Path(temporary.name)
        self.paper = self.issue / "Photography" / "plan.json"
        self.review = self.issue / "review.json"
        self.issue.joinpath("panels.tsv").write_text(
            "panel_id\tpage\tshot_file\n"
            "before\t1\tBlocking/before.json\n"
            "slam\t1\tBlocking/slam.json\n"
            "after\t2\tBlocking/after.json\n"
        )
        for panel, state in (
            ("before", {"light": "candles", "candles": "burning"}),
            ("slam", {"light": "blackout", "candles": "out"}),
            ("after", {"light": "rim", "candles": "out"}),
        ):
            pose = self.issue / "Blocking" / f"{panel}.json"
            create(
                pose,
                {"set": "Hall", "environment": state, "camera": {"pixels": [2, 1]}},
            )
            pose.with_suffix(".blend").write_bytes(panel.encode())
            base = pose.with_suffix(".png")
            base.write_bytes(png(0))
            create(
                pose.with_suffix(".render.json"),
                {"shot": sha(pose), "render": sha(base)},
            )
            clean = self.issue / "Panels" / panel / "clean.png"
            clean.parent.mkdir(parents=True)
            clean.write_bytes(png(30))
        create(
            self.paper,
            {
                "version": 1,
                "author": " lighting-author ",
                "shots": {
                    "before": "Keep the warm side.",
                    "slam": "Cut to black.",
                    "after": "Return in cool rim.",
                },
                "locations": {
                    "Hall": {
                        "direction": "Read the sconce against the stair.",
                        "depth": [0.2, 8],
                        "exposure": {"candles": 0, "blackout": 0, "rim": 0},
                        "sources": {
                            "sconce": {
                                "type": "POINT",
                                "at": [0, 1, 2],
                                "energy": 100,
                                "color": [1, 0.5, 0.2],
                                "evidence": "At the visible wick.",
                                "when": {"candles": ["burning"]},
                            },
                            "rim": {
                                "type": "POINT",
                                "at": [1, 0, 2],
                                "energy": 30,
                                "color": [0.2, 0.5, 1],
                                "evidence": "Cool upper wall.",
                                "when": {"light": ["rim"]},
                            },
                        },
                    },
                },
            },
        )
        renderer = self.issue / "stub.py"
        renderer.write_text(
            "import json, sys\nfrom pathlib import Path\n"
            "job = json.loads(Path(sys.argv[1]).read_text())\n"
            "out = Path(job['out'])\n"
            + "\n".join(
                f"(out / {name + '.png'!r}).write_bytes({png(i)!r})"
                for i, name in enumerate(photography.GUIDES)
            )
            + "\n"
        )
        patcher = patch.object(photography, "RENDERER", renderer)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_blackout_is_bounded_by_warm_and_cold_states(self):
        photography.render(self.issue, None, sys.executable)
        result = photography.packet(self.issue)
        self.assertEqual(list(result), ["before", "slam", "after"])
        self.assertEqual(list(result["before"]["lighting"]["active"]), ["sconce"])
        self.assertEqual(result["slam"]["lighting"]["active"], {})
        self.assertEqual(list(result["after"]["lighting"]["active"]), ["rim"])
        self.assertEqual(result["slam"]["neighbors"]["before"]["candles"], "burning")
        self.assertEqual(result["slam"]["neighbors"]["after"]["candles"], "out")
        self.assertEqual(
            result["slam"]["ink"]["art"]["after"]["path"], "Panels/after/clean.png"
        )

    def test_pose_change_and_altered_pixels_reject_guides(self):
        photography.render(self.issue, ["before", "after"], sys.executable)
        before = photography.packet(self.issue, ["before"])["before"]
        (self.issue / before["paths"]["lit"]).write_bytes(png(40))
        with self.assertRaisesRegex(ValueError, "stale or replaced"):
            photography.packet(self.issue, ["before"])
        self.issue.joinpath("Blocking/after.blend").write_bytes(b"new pose")
        with self.assertRaisesRegex(ValueError, "missing current guides"):
            photography.packet(self.issue, ["after"])

    def review_record(self, packet, phase, reviewer="second-reader"):
        return {
            "panel": "slam",
            "phase": phase,
            "snapshot": packet["slam"][phase]["snapshot"],
            "reviewer": reviewer,
            "status": "pass",
            "direction": "Both candles end at the slam.",
            "shadow": "No light remains to cast a shadow.",
            "value": "The lit frame is black.",
            "depth": "The shoulders clear the door in neutral and depth.",
            "continuity": "Warm preceding foyer and cold stair after.",
        }

    def test_review_requires_independence_and_current_ink(self):
        photography.render(self.issue, ["slam"], sys.executable)
        packet = photography.packet(self.issue, ["slam"])
        self.review.write_text(
            json.dumps(self.review_record(packet, "guide", "Lighting-Author"))
        )
        with self.assertRaisesRegex(ValueError, "independent"):
            photography.save_review(self.issue, self.review)
        self.review.write_text(json.dumps(self.review_record(packet, "guide")))
        photography.save_review(self.issue, self.review)
        photography.verify(self.issue, ["slam"], "guide")
        with self.assertRaisesRegex(ValueError, "independent ink review"):
            photography.verify(self.issue, ["slam"])
        self.review.write_text(json.dumps(self.review_record(packet, "ink")))
        photography.save_review(self.issue, self.review)
        photography.verify(self.issue, ["slam"])
        self.issue.joinpath("Panels/after/clean.png").write_bytes(png(52))
        photography.verify(self.issue, ["slam"], "guide")
        with self.assertRaisesRegex(ValueError, "independent ink review"):
            photography.verify(self.issue, ["slam"])


if __name__ == "__main__":
    unittest.main()
