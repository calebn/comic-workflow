"""Generate a portable visual reference gallery from the identity registry."""

import os
from html import escape
from pathlib import Path
from urllib.parse import quote

import identity
import scene_review
from series import STYLE

OUTPUT = scene_review.ROOT / "Art/Characters/Identity.html"


def _url(root, output, reference):
    """Return an encoded relative URL for a registry reference."""
    target = (root / reference).resolve()
    if not target.is_relative_to(root.resolve()) or not target.is_file():
        raise ValueError(f"Missing or out-of-project identity reference: {reference}")
    return quote(Path(os.path.relpath(target, output.parent)).as_posix(), safe="/")


def render(records, root, output):
    """Render registry records as a standalone character reference page."""
    sections = []
    for name, record in records.items():
        references = record["references"]
        if not references:
            raise ValueError(f"Identity record for {name} has no references")
        portrait = next(
            (
                ref
                for ref in references
                if ref.startswith(STYLE.get("portrait_prefix", ""))
            ),
            references[0],
        )
        hero_url = _url(root, output, portrait)
        gallery = []
        for reference in references:
            url = _url(root, output, reference)
            label = Path(reference).name
            gallery.append(
                f'<a class="reference" href="{escape(url, quote=True)}" target="_blank" '
                f'rel="noreferrer"><img src="{escape(url, quote=True)}" alt="{escape(name)} reference: '
                f'{escape(label)}" loading="lazy"><span>{escape(label)}</span></a>'
            )
        traits = []
        for key, trait in record["traits"].items():
            traits.append(
                '<div class="trait"><dt>'
                + escape(key)
                + "</dt><dd><strong>"
                + escape(trait["value"])
                + "</strong><p>"
                + escape(trait["guide"])
                + "</p></dd></div>"
            )
        sections.append(
            f'<section class="character" id="{escape(name, quote=True)}">'
            f'<header class="character-heading"><p class="eyebrow">Character reference</p>'
            f'<h2>{escape(name)}</h2><a class="top-link" href="#top">Back to index ↑</a></header>'
            f'<div class="character-layout"><figure class="portrait"><a href="{escape(hero_url, quote=True)}" '
            f'target="_blank" rel="noreferrer"><img src="{escape(hero_url, quote=True)}" '
            f'alt="{escape(name)} portrait" loading="lazy"></a><figcaption>Portrait · '
            f'<a href="{escape(hero_url, quote=True)}" target="_blank" rel="noreferrer">Open full size</a>'
            f'</figcaption></figure><div class="details"><h3>Identity traits</h3><dl class="traits">'
            + "".join(traits)
            + '</dl><h3 class="refs-title">Visual references</h3>'
            + '<div class="gallery">'
            + "".join(gallery)
            + "</div></div></div></section>"
        )
    nav = "".join(
        f'<a href="#{escape(name, quote=True)}">{escape(name)}</a>' for name in records
    )
    return _page(nav, "".join(sections))


def _page(nav, sections):
    eyebrow = escape(
        STYLE.get("title", "") + " · Art direction"
        if STYLE.get("title")
        else "Art direction"
    )
    return (
        """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="color-scheme" content="dark">
<title>Character references</title>
<style>
:root{color-scheme:dark;--ink:#f2ead9;--muted:#b9ad99;--paper:#171817;--panel:#20221f;--line:#45453d;--gold:#d8b978;--red:#a94d43}
*{box-sizing:border-box}html{scroll-behavior:smooth;scroll-padding-top:1rem}body{margin:0;background:radial-gradient(ellipse at 50% -20%,#3b3025 0,#1d1c19 42rem,var(--paper) 72rem);color:var(--ink);font:16px/1.55 Georgia,"Iowan Old Style",serif}
a{color:var(--gold);text-decoration-thickness:1px;text-underline-offset:.18em}a:hover{color:#f2d594}.wrap{width:min(76rem,100% - 3rem);margin:auto}.masthead{padding:4rem 0 2rem;border-bottom:1px solid var(--line)}.eyebrow{text-transform:uppercase;letter-spacing:.18em;font:600 .7rem/1.3 system-ui,sans-serif;color:var(--gold);margin:0 0 .6rem}.masthead h1{font-size:clamp(2.5rem,6vw,5.5rem);font-weight:500;letter-spacing:-.045em;line-height:.98;margin:0;max-width:12ch}.intro{max-width:38rem;color:var(--muted);font-size:1.05rem;margin:1.2rem 0 0}.index{display:flex;flex-wrap:wrap;gap:.55rem;margin-top:2rem}.index a{border:1px solid var(--line);border-radius:999px;padding:.45rem .8rem;text-decoration:none;font:600 .82rem system-ui,sans-serif}.index a:hover{border-color:var(--gold);background:#302a21}
.character{padding:3.5rem 0 4rem;border-bottom:1px solid var(--line);scroll-margin-top:1rem}.character-heading{display:flex;align-items:end;gap:1rem;flex-wrap:wrap;margin-bottom:1.25rem}.character-heading .eyebrow{flex-basis:100%;margin:0}.character h2{font-size:clamp(2rem,4vw,3.2rem);font-weight:500;letter-spacing:-.035em;line-height:1;margin:0}.top-link{margin-left:auto;font:500 .82rem system-ui,sans-serif}.character-layout{display:grid;grid-template-columns:minmax(17rem,.82fr) minmax(0,1.18fr);gap:clamp(1.3rem,4vw,3.5rem);align-items:start}.portrait{margin:0;position:sticky;top:1rem}.portrait>a{display:block;background:#111;border:1px solid var(--line);padding:.65rem;box-shadow:0 1.2rem 3.5rem #0008}.portrait img{display:block;width:100%;height:min(66vh,42rem);min-height:22rem;object-fit:contain;object-position:center;background:#111}.portrait figcaption{color:var(--muted);font: .76rem system-ui,sans-serif;padding:.7rem .1rem}.details h3{font:600 .76rem system-ui,sans-serif;text-transform:uppercase;letter-spacing:.15em;color:var(--gold);margin:0 0 .75rem}.traits{margin:0 0 2rem;border-top:1px solid var(--line)}.trait{display:grid;grid-template-columns:minmax(6.5rem,.32fr) 1fr;gap:1rem;padding:.9rem 0;border-bottom:1px solid var(--line)}.trait dt{font:700 .82rem system-ui,sans-serif;color:var(--gold);padding-top:.1rem}.trait dd{margin:0}.trait strong{font:700 .9rem system-ui,sans-serif;letter-spacing:.01em}.trait p{color:#d2c9b9;margin:.35rem 0 0;font-size:.94rem}.refs-title{margin-top:2rem!important}.gallery{display:grid;grid-template-columns:repeat(auto-fill,minmax(8rem,1fr));gap:.7rem}.reference{min-width:0;color:var(--ink);text-decoration:none;border:1px solid var(--line);background:#151615;overflow:hidden}.reference img{display:block;width:100%;height:8rem;object-fit:cover;object-position:center}.reference span{display:block;padding:.48rem .55rem;font: .7rem/1.35 system-ui,sans-serif;color:var(--muted);overflow-wrap:anywhere}.reference:hover{border-color:var(--gold)}.footer{padding:2rem 0 3rem;color:var(--muted);font: .75rem system-ui,sans-serif}
@media(max-width:700px){.wrap{width:min(100% - 1.5rem,42rem)}.masthead{padding:2.5rem 0 1.5rem}.character{padding:2.5rem 0}.character-layout{grid-template-columns:1fr}.portrait{position:static}.portrait img{height:min(68vh,38rem);min-height:18rem}.gallery{grid-template-columns:repeat(auto-fill,minmax(7rem,1fr))}.trait{grid-template-columns:5.5rem 1fr;gap:.65rem}}
@media(prefers-reduced-motion:reduce){html{scroll-behavior:auto}}
</style>
</head>
<body><div class="wrap" id="top"><header class="masthead"><p class="eyebrow">{eyebrow}</p><h1>Character references</h1><p class="intro">Check the visible details against the portrait and the current pose. Record what hides the rest.</p><nav class="index" aria-label="Character index">""".replace(
            "{eyebrow}", eyebrow
        )
        + nav
        + """</nav></header><main>"""
        + sections
        + """</main><footer class="footer">Generated from Art/Characters/Identity.json · Open any reference image for its full-size source.</footer></div></body>
</html>
"""
    )


def main():
    OUTPUT.write_text(
        render(identity.registry(), scene_review.ROOT, OUTPUT), encoding="utf-8"
    )


if __name__ == "__main__":
    main()
