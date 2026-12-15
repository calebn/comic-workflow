# Comic workflow tools

Run the commands from the root of the campaign workspace. Inspect the command list with `python3 tools/comic.py --help` and use `--help` on the command you want to run. The assembled [campaign comic skill](../Skills/campaign-comic/SKILL.md) describes the review steps and their inputs.

## Run the tests

In a standalone checkout, install the test dependencies in a Python 3.12 environment and run the modules that use temporary fixtures.

```sh
python3 -m venv .venv
.venv/bin/python -m pip install boto3==1.44.18 lxml==6.1.1 playwright==1.65.0
PYTHONPATH=tools .venv/bin/python -m unittest \
    test_identity test_photography test_preview test_preview_pages \
    test_preview_spaces test_read_story
```

The standalone preview tests mock storage and browsers. For a local preview check against an edition, install ImageMagick 7 and the Playwright Chromium and WebKit browsers. To create or renew hosted previews, follow the [preview setup guide](../Skills/campaign-comic/references/preview.md).

With the campaign workspace hydrated, run `python3 -m unittest discover -s tools` there using the workflow environment. The rest of the suite includes tests that read the campaign's `Examples`, `Art`, `Issues` and `Templates`. Full production workflows also need the campaign's models, fonts, and review records. Staging and geometry need Blender's `bpy`. Lettering and PsychoReader export use ReportLab, ImageMagick and Poppler.

## Campaign-specific rules

The workflow is reusable source code extracted from the production of *The Mists Remember*. Some rules still encode that campaign:

- `script_review.py` and the proof checks recognize specific historical editions and their approved receipts.
- `scene_review.py`, `costume.py`, `geometry.py` and `character_state.py` enforce party-specific models, marks, rigid details and prop ownership.
- `hat_sheet.py`, `identity_cards.py`, `letter_issue.py` and `psychoreader.py` retain the original costume study, title, lettering, or reader-path conventions.

For a different campaign, supply its own workspace and replace these rules and tests with the equivalent conventions for its cast, art and delivery. Use the unmodified files with the original production workspace to preserve existing proof contracts.
