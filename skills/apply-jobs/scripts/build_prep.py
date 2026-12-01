#!/usr/bin/env python3
"""Turn an interview guide into HTML, and PDF when a Chromium browser is found.
  build_prep.py GUIDE      GUIDE.md in the prep folder of the private data folder
Needs pandoc. Embeds {{path:language}} from prep/code. Nothing is uploaded."""
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import data_dir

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
    text = expand(guide.read_text(encoding="utf-8"), prep / "code")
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
        page.write_text(re.sub(r'(?i)href="(?!https?://|mailto:|#)[^"]*"', 'href="#"', page.read_text(encoding="utf-8")), encoding="utf-8")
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
