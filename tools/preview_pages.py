import base64
import hashlib
import html
import re
import subprocess
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import unquote, urlsplit

from lxml import html as dom
from scene_review import ROOT, sha

TAGS = {
    "html",
    "head",
    "body",
    "title",
    "meta",
    "style",
    "nav",
    "main",
    "header",
    "section",
    "article",
    "footer",
    "aside",
    "h1",
    "h2",
    "h3",
    "p",
    "strong",
    "em",
    "b",
    "i",
    "br",
    "small",
    "figure",
    "figcaption",
    "div",
    "span",
    "img",
    "a",
    "select",
    "option",
    "summary",
    "details",
}
ATTRS = {"alt", "id", "class", "lang", "value", "aria-label", "href", "src"}
JUMP = "document.querySelectorAll('nav select').forEach(s=>s.onchange=()=>location.hash=s.value)"
HASH = base64.b64encode(hashlib.sha256(JUMP.encode()).digest()).decode()
POLICY = f"default-src 'none'; img-src 'self'; style-src 'unsafe-inline'; script-src 'sha256-{HASH}'; base-uri 'none'; form-action 'none'"
CSS = """
body {overflow-wrap:anywhere;-webkit-text-size-adjust:100%}
img {max-width:100%;height:auto}
nav {display:flex; flex-wrap:wrap;gap:.25em 1em}
nav a {margin-right:0}
nav select {max-width:47vw;min-width:0}
.pair,.views {grid-template-columns:repeat(2,minmax(0,1fr))}
.pair>*,.views>* {min-width:0;max-width:100%}
"""
IMAGE = re.compile(r"img/[a-f0-9]{24}\.jpg")
PAGE = re.compile(r"[a-z0-9_-]+\.html")
MARKER = re.compile(r"@@([^@]+)@@")


def reader(issue):
    path = issue / "Read.html"
    if path.exists():
        return path.read_text(encoding="utf-8")
    pages = sorted((issue / "Pages").glob("*.png"))
    if not pages:
        raise ValueError("Provide Read.html or lettered Pages/*.png")
    body = "".join(
        f'<a href="Pages/{html.escape(p.name)}"><img src="Pages/{html.escape(p.name)}" alt="Page {i}"></a>'
        for i, p in enumerate(pages, 1)
    )
    return (
        "<title>Private preview</title><style>body{background:#141113;margin:auto;max-width:1000px}img{display:block;width:100%;margin-bottom:1em}</style><main>"
        + body
        + "</main>"
    )


def allowed_image(path, issue, root):
    for base in (issue, root / "Art"):
        if path.is_relative_to(base):
            parts = path.relative_to(base).parts
            folders = (
                {"Pages", "Panels", "Blocking", "Studies", "Passes"}
                if base == issue
                else {"Sources", "Models", "Characters"}
            )
            return parts[0] in folders and not set(parts).intersection(
                {"Private", "Native", "Masks", "Transcripts", "Recordings", "Scratch"}
            )
    return False


def documents(issue, root=ROOT):
    """Follow reader links only. Each HTML page gets a stable short name."""
    issue = issue.resolve()
    start = issue / "Read.html"
    pending = {start: "read.html"}
    templates = {}
    assets = {}
    names = {}
    anchors = {}
    fragments = []
    while len(templates) < len(pending):
        source = next(p for p, n in pending.items() if n not in templates)
        if source.resolve() != source:
            raise ValueError("Use regular HTML files in the edition")
        raw = reader(issue) if source == start else source.read_text(encoding="utf-8")
        if (
            "@@" in raw
            or "/Users/" in raw
            or "file:" in raw.lower()
            or re.search(
                r"(?i)(?:api[_-]?key|secret|token|password)\s*[:=]\s*[\"\']?[^\s<\"\']+",
                raw,
            )
        ):
            raise ValueError(
                f"Remove local paths or reserved tokens from {source.name}"
            )
        tree = dom.document_fromstring(raw, parser=dom.HTMLParser(remove_comments=True))
        anchors[pending[source]] = set(tree.xpath("//@id"))
        for node in list(tree.iter()):
            if node.tag not in TAGS:
                raise ValueError(
                    f"Unsupported preview element {node.tag} in {source.name}"
                )
            if node.tag == "meta":
                node.drop_tree()
                continue
            for attr in list(node.attrib):
                if attr not in ATTRS:
                    del node.attrib[attr]
            if node.tag == "style" and re.search(
                r"url\s*\(|@import|\\|/\*", node.text or "", re.IGNORECASE
            ):
                raise ValueError("Keep stylesheet assets out of the preview")
            if node.tag not in ("a", "img"):
                continue
            attr = "src" if node.tag == "img" else "href"
            link = urlsplit(node.get(attr, ""))
            decoded = unquote(link.path)
            if (
                link.scheme
                or link.netloc
                or decoded.startswith("/")
                or "\\" in decoded
                or "\x00" in decoded
            ):
                raise ValueError(f"External or absolute link in {source.name}")
            if not link.path and link.fragment and attr == "href":
                fragments.append((pending[source], unquote(link.fragment)))
                continue
            target = source.parent / decoded
            if attr == "href" and target.suffix.lower() in (".md", ".blend", ".pdf"):
                node.drop_tree()
                continue
            target = target.resolve(strict=True)
            if not target.is_file():
                raise ValueError(f"Expected a file linked from {source.name}")
            if target.suffix.lower() in (".jpg", ".jpeg", ".png") and allowed_image(
                target, issue, root
            ):
                if target not in names:
                    names[target] = "img/" + sha(target)[:24] + ".jpg"
                    assets[names[target]] = target
                name = names[target]
                if attr == "src":
                    node.set("loading", "lazy")
            elif (
                attr == "href"
                and target.is_relative_to(issue)
                and target.suffix == ".html"
                and (
                    target == start
                    or target.relative_to(issue).parts[0] in ("Studies", "Passes")
                )
            ):
                if target not in pending:
                    slug = (
                        target.parent.name
                        if target.stem.lower() == "scale"
                        else target.stem
                    )
                    name = re.sub("[^a-z0-9_-]+", "-", slug.lower()) + ".html"
                    if name in pending.values():
                        raise ValueError(f"Duplicate preview name {name}")
                    pending[target] = name
                name = pending[target]
            else:
                raise ValueError(
                    f"Unexpected preview link in {source.name}: {target.name}"
                )
            if link.fragment and name.endswith(".html"):
                fragments.append((name, unquote(link.fragment)))
            node.set(
                attr,
                "@@" + name + "@@" + ("#" + link.fragment if link.fragment else ""),
            )
        if not tree.xpath("//img"):
            raise ValueError(f"No artwork in {source.name}")
        head = tree.find("head")
        if head is None:
            head = dom.Element("head")
            tree.insert(0, head)
        for attributes in (
            {"charset": "utf-8"},
            {"name": "referrer", "content": "no-referrer"},
            {"name": "robots", "content": "noindex,nofollow,noarchive"},
            {"name": "viewport", "content": "width=device-width,initial-scale=1"},
            {"http-equiv": "Content-Security-Policy", "content": POLICY},
        ):
            head.insert(0, dom.Element("meta", attributes))
        style = dom.Element("style")
        style.text = CSS
        head.append(style)
        if tree.xpath("//nav//select"):
            script = dom.Element("script")
            script.text = JUMP
            tree.append(script)
        templates[pending[source]] = "<!doctype html>" + dom.tostring(
            tree, encoding="unicode"
        )
    for page, fragment in fragments:
        if fragment not in anchors.get(page, set()):
            raise ValueError(f"Broken fragment in {page}: {fragment}")
    return templates, assets


def render(template, links):
    return MARKER.sub(lambda m: html.escape(links[m[1]], quote=True), template).encode()


def convert(assets, folder):
    def image(item):
        key, source = item
        target = folder / key
        target.parent.mkdir(exist_ok=True)
        data = source.read_bytes()
        if data.startswith(b"\x89PNG\r\n\x1a\n"):
            fmt = "png"
        elif data.startswith(b"\xff\xd8\xff"):
            fmt = "jpeg"
        else:
            raise ValueError(f"Unsupported image {source.name}")
        subprocess.run(
            [
                "magick",
                fmt + ":-[0]",
                "-auto-orient",
                "-strip",
                "-sampling-factor",
                "4:4:4",
                "-quality",
                "93",
                "-interlace",
                "Plane",
                str(target),
            ],
            input=data,
            check=True,
        )
        return key, sha(target)

    with ThreadPoolExecutor(4) as pool:
        return dict(pool.map(image, assets.items()))
