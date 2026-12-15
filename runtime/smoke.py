"""Render one page and compare it with the approved proof."""

import argparse
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("engine", type=Path, help="directory containing tools/")
parser.add_argument("edition", type=Path)
parser.add_argument("page", help="two-digit page number")
args = parser.parse_args()
sys.path.insert(0, str(args.engine.resolve() / "tools"))
from letter_issue import render
from psychoreader import check_proof

edition = args.edition.resolve()
with TemporaryDirectory() as directory:
    temp = Path(directory)
    pdf = temp / "page.pdf"
    render(edition, [args.page], pdf)
    check_proof(pdf, edition / "Pages" / f"{args.page}.png", temp / "proof")
print("Approved proof matches.")
