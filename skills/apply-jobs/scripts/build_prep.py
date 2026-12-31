#!/usr/bin/env python3
"""Turn an interview guide into HTML, and PDF when a Chromium browser is found.
  build_prep.py GUIDE      GUIDE.md in the prep folder of the private data folder
Needs pandoc. Embeds {{path:language}} from prep/code and {{diagram:name.svg}} from prep/diagrams
(SVGs are checked against an allowlist and inlined). Runs check_prep.py first. Nothing is uploaded."""
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import xml.etree.ElementTree as ET
from common import data_dir
from check_prep import check

CSS = Path(__file__).resolve().parent.parent / "assets" / "prep.css"
BROWSERS = ["/Applications/Google Chrome.app/Contents/MacOS/Google Chrome", "/Applications/Chromium.app/Contents/MacOS/Chromium",
            "google-chrome", "chromium", "chromium-browser", "chrome"]
# the guide quotes the web, so the page may load nothing and run nothing
CSP = "<meta http-equiv=\"Content-Security-Policy\" content=\"default-src 'none'; style-src 'unsafe-inline'\">"


def expand(text, code):
    """Replace {{path:language}} with that file, which must be inside the code folder."""
    def one(m):
        path = (code / m[1]).resolve()
        if code not in path.parents or not path.is_file():
            raise SystemExit(f"not a file in the code folder: {m[1]}")
        body = path.read_text(encoding="utf-8").rstrip()
        fence = "`" * max(3, 1 + max((len(x) for x in re.findall(r"`+", body)), default=0))
        return f"{fence}{m[2]}\n{body}\n{fence}"
    return re.sub(r"\{\{([\w/.-]+):(\w+)\}\}", one, text)


SVG = "http://www.w3.org/2000/svg"
ET.register_namespace("", SVG)
# shapes and text only: nothing that loads, links, animates or runs
TAGS = {"svg", "g", "defs", "title", "desc", "rect", "circle", "ellipse", "line", "polyline", "polygon", "path", "text", "tspan",
        "marker", "linearGradient", "radialGradient", "stop", "clipPath", "pattern"}
ATTRS = {"id", "class", "x", "y", "x1", "y1", "x2", "y2", "cx", "cy", "r", "rx", "ry", "fx", "fy", "width", "height", "viewBox", "d",
         "points", "fill", "stroke", "stroke-width", "stroke-dasharray", "stroke-linecap", "stroke-linejoin", "opacity",
         "fill-opacity", "stroke-opacity", "font-family", "font-size", "font-weight", "font-style", "text-anchor",
         "dominant-baseline", "transform", "marker-start", "marker-mid", "marker-end", "markerWidth", "markerHeight", "refX", "refY",
         "orient", "markerUnits", "offset", "stop-color", "stop-opacity", "gradientUnits", "gradientTransform", "patternUnits",
         "clip-path", "clipPathUnits", "preserveAspectRatio", "role", "aria-label", "dx", "dy", "letter-spacing", "version", "style"}


def svg(path):
    """The SVG as clean markup, or SystemExit naming what is not allowed."""
    raw = path.read_text(encoding="utf-8")
    if len(raw) > 500_000 or re.search(r"<!(DOCTYPE|ENTITY)", raw, re.I):
        raise SystemExit(f"{path.name}: too large, or has a DOCTYPE or ENTITY")
    root = ET.fromstring(raw)
    for el in root.iter():
        ns, _, tag = el.tag.rpartition("}")
        if ns != "{" + SVG or tag not in TAGS:
            raise SystemExit(f"{path.name}: <{tag}> not allowed")
        for key, value in el.attrib.items():
            name = key.rpartition("}")[2]
            if "}" in key or name not in ATTRS:
                raise SystemExit(f"{path.name}: attribute {name} not allowed")
            refs = re.findall(r"url\(([^)]*)\)", value)
            if any(not re.fullmatch(r"\s*#[\w-]+\s*", r) for r in refs) or re.search(r"(?i)javascript|expression|@import|\\", value):
                raise SystemExit(f"{path.name}: value of {name} not allowed")
    if root.tag != f"{{{SVG}}}svg":
        raise SystemExit(f"{path.name}: not an SVG")
    return ET.tostring(root, encoding="unicode")


def diagrams(text, folder):
    """Swap each {{diagram:name.svg}} for a random marker paragraph; return the text and {marker: svg}."""
    found = {}

    def one(m):
        path = (folder / m[1]).resolve()
        if folder not in path.parents or not path.is_file():
            raise SystemExit(f"not a file in the diagrams folder: {m[1]}")
        mark = "DIAGRAM" + secrets.token_hex(8)
        found[mark] = svg(path)
        return f"\n\n{mark}\n\n"
    text = re.sub(r"\{\{diagram:([\w.-]+\.svg)\}\}", one, text)
    if "{{diagram:" in text:
        raise SystemExit("a {{diagram:...}} name is not a plain .svg file name in prep/diagrams")
    return text, found


def main():
    if len(sys.argv) != 2 or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,60}", sys.argv[1]):
        raise SystemExit(__doc__)
    prep, name = (data_dir() / "prep").resolve(), sys.argv[1]
    guide = prep / f"{name}.md"
    if not guide.is_file() or guide.is_symlink():
        raise SystemExit(f"Missing {guide}")
    if not shutil.which("pandoc"):
        raise SystemExit("pandoc is not installed; read the .md file instead")
    os.umask(0o077)
    root = data_dir()
    profile = (root / "profile.md").read_text(encoding="utf-8") if (root / "profile.md").exists() else ""
    criteria = json.loads((root / "criteria.json").read_text(encoding="utf-8")) if (root / "criteria.json").exists() else {}
    for level, message in check(guide.read_text(encoding="utf-8"), profile, criteria):
        print(f"check: {level} {message}")
    text, pictures = diagrams(guide.read_text(encoding="utf-8"), prep / "diagrams")
    text = expand(text, prep / "code")
    sources, reasons = (len(re.findall(rf"(?m)^::: {k}$", text)) for k in ("src", "why"))
    print(f"{sources} source blocks, {reasons} reasoning blocks" + ("" if sources else "  WARNING: no sources"))
    with tempfile.TemporaryDirectory() as t:
        head = Path(t) / "head.html"
        head.write_text(f"{CSP}<style>{CSS.read_text(encoding='utf-8')}</style>", encoding="utf-8")
        # raw HTML and images are dropped, and the sandbox stops pandoc reading other files
        subprocess.run(["pandoc", "--sandbox", "-f", "markdown-raw_html-raw_attribute-raw_tex-implicit_figures", "-t", "html", "-s", "--toc", "--toc-depth=1",
                        "--metadata", "document-css=false", "--metadata", f"pagetitle={name}", "-H", str(head), "-o", str(prep / f"{name}.html")],
                       input=re.sub(r"!\[", r"\\![", text), text=True, encoding="utf-8", check=True)
        page = prep / f"{name}.html"
        # only web, mail and in-page links; a javascript: or file: link could travel into the PDF
        html = re.sub(r'(?i)href="(?!https?://|mailto:|#)[^"]*"', 'href="#"', page.read_text(encoding="utf-8"))
        for mark, picture in pictures.items():      # after link cleaning: diagrams carry no links
            html = html.replace(f"<p>{mark}</p>", f'<figure class="diagram">{picture}</figure>')
        page.write_text(html, encoding="utf-8")
        print(f"{len(pictures)} diagrams")
        print(page)
        browser = next((b for b in map(shutil.which, BROWSERS) if b), None)
        if not browser:
            print("No Chromium browser found: open the HTML and print it.")
            return
        pdf = prep / f"{name}.pdf"
        subprocess.run([browser, "--headless=new", "--disable-gpu", f"--user-data-dir={t}/profile", "--no-pdf-header-footer",
                        f"--print-to-pdf={pdf}", page.as_uri()], check=True, capture_output=True, timeout=180)
        print(pdf)


if __name__ == "__main__":
    main()
