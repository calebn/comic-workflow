# Export an issue for a panel reader

Use this exporter if the campaign publishes to a compatible panel reader. Export from the finished lettered pages. Keep PDFs as private proofs and use [private staging](preview.md) for work-in-progress reviews. Get explicit approval before publishing.

## Prepare the pages

1. Complete [proof and delivery](proof.md) through the issue check. Confirm the title, spoiler cutoff and next unused issue number in the site's catalog. Use the finished lettered PNGs in `Pages/01.png` onward. Check for identifying details in the art before public release.
2. Measure each gutter on the 1024 × 1536 lettered proof. Keep each clean panel at its original resolution in the editable composition, with enough pixels after cropping to cover its proof frame at actual size. Store one array per page in `reader-layout.json`, using the reader layout format. Each row gives its bottom Y, then the X position of every split from left to right. Measure from the top left in pixels. For example, `[[400, 512], [1536]]` places two panels above a full-width panel. End on the page height. Match the reading order in `panels.tsv`. If a layout cannot be expressed in rows, extend the format and its tests before exporting.
3. Run the exporter from Studio in the Python 3.12 lettering environment with ReportLab, Poppler (pdftoppm) and ImageMagick 7. Replace the example edition, number and staging path for each new release. Use a fresh directory for every attempt.

```sh
ed="Issues/001 - Example/Edition 1"
python3 tools/psychoreader.py "$ed" 1 Scratch/reader-issue-1
```

For each new issue, save the final unlettered crop in `Panels/<panel_id>/clean.png`, including flat inserts. The exporter checks the native crop against the width and height of its proof frame. Reserve the 2,048-pixel long edge for the exported panel. Never enlarge a clean source to pass the check. Compare linework at native size and fullscreen before release. A file’s dimensions cannot prove it was drawn at that resolution. Place that same full-resolution art in the composition using `Art/` and `inserts.json`. Use the template’s `### 1 · Title` headings in `Story.md` and keep editable type in `Lettering/01.json` onward.

The exporter checks the issue, page count, gutters and panel counts. It retypesets each page and compares the pixels with the approved proof. If they differ, inspect the render, fonts and source versions before reviewing the page again. It writes stripped JPEGs and a config using zero-based pages and panels.

Each page retains its browsing image and coordinates. Every panel gets its own `imageUrl` at `panels/<page>-<panel>.jpg`. The exporter renders the exact panel rectangle from the original layers and vector lettering at 2,048 pixels on the longer side. The temporary PDF stays private. Check the artwork at actual size. For archived pages with only low-resolution ink, record that limitation and recover any available originals before considering a redraw.

Use a reviewed `Cover.png` in the edition folder for the catalog and series. Check it at thumbnail size. If absent, the exporter uses page one. Keep the cover outside `Pages` to preserve reader links. Compare the new frames with the lettered pages. Check for cropped dialogue, missing effects and reveals that appear too soon.

## Release on the site

1. Copy the approved public JPEGs and panel data into the site's release workflow. Keep production notes, models, source art, transcripts, recordings and PDFs in the private workspace.
2. Keep existing issue URLs stable. If you use a CDN, upload changed JPEGs under new versioned keys. Compare the served bytes with the local export. Use the verified URL for each changed `imageUrl`.
3. Check the reader at phone and desktop widths. Test swiping, fullscreen, first and last panels, page turns, direct panel links and the return link. Confirm that the panel detail loads only when selected and that the page stays readable if detail fails.
4. After the authorized release, repeat the checks on the live catalog and issue. Share the verified public links.
