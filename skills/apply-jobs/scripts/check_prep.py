#!/usr/bin/env python3
"""Check an interview guide, or any draft (an essay, a cover letter), before the user sees it.
  check_prep.py GUIDE          prep/GUIDE.md in the private data folder
  check_prep.py --text FILE    any text file, against profile.md only ("-" reads stdin)
Finds what review keeps catching by hand: sections without sources, ASCII diagrams, the user's pay floor, phrases
profile.md says to avoid, guessed pronouns for interviewers, and missing required sections. Exit code 3 when
something must be fixed; warnings alone exit 0. Read-only."""
import argparse
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import clean, data_dir

# headings a finished guide needs; prepare.md explains each
REQUIRED = {
    "short version": r"short version",
    "who you're meeting": r"who you(?:'|’)?re meeting|interviewers",
    "requirements checklist": r"requirements? (checklist|coverage|map)|every requirement",
}
BOX = re.compile(r"[┌┐└┘├┤┬┴┼─│═║╔╗╚╝]|\+-{3,}|-{2,}>|<-{2,}|\|\s{2,}\|")
PRONOUN = re.compile(r"\b(he|she|him|her|his|hers|himself|herself)\b", re.I)


def avoid_list(profile):
    """Phrases from the "Phrases to avoid" section of profile.md: `- "bad phrase" -> "what to say"` or `- bad phrase`."""
    m = re.search(r"(?ms)^##+ *Phrases to avoid *$(.*?)(?=^##|\Z)", profile)
    out = []
    for line in (m[1] if m else "").splitlines():
        line = line.strip()
        if not line.startswith("-"):
            continue
        q = re.findall(r'"([^"]+)"', line)
        bad = q[0] if q else re.split(r"\s*(?:->|→)\s*", line[1:].strip())[0].strip()
        if len(bad) >= 3:
            out.append((bad, q[1] if len(q) > 1 else ""))
    return out


def prose(text):
    """The text with fenced code blanked out, so code does not trip prose checks; line numbers stay the same."""
    return re.sub(r"(?ms)^(`{3,}|~{3,}).*?^\1[ \t]*$", lambda m: "\n" * m[0].count("\n"), text)


def check(text, profile="", criteria=None, guide=True):
    """[(level, message)] with level "FIX" or "WARN"."""
    criteria, out = criteria or {}, []
    plain = prose(text)
    for bad, good in avoid_list(profile):
        for m in re.finditer(re.escape(bad), plain, re.I):
            line = plain.count("\n", 0, m.start()) + 1
            out.append(("FIX", f"line {line}: profile.md says avoid \"{bad}\"" + (f"; say \"{good}\"" if good else "")))
    floor = criteria.get("base_floor")
    if floor:
        # the lowest acceptable pay must never reach an employer or a guide the user might share
        for m in re.finditer(rf"(?<![\d,.])\$?\s?{floor}(?:,\d{{3}}|\s?[kK])\b", plain):
            near = plain[max(0, m.start() - 4):m.start()] + plain[m.end():m.end() + 5]
            if re.search(r"[-–—]|\bto\b", near):      # part of a published range, not the user's number
                continue
            out.append(("FIX", f"line {plain.count(chr(10), 0, m.start()) + 1}: states your pay floor (${floor}K)"))
    if not guide:
        return out
    for block in re.finditer(r"(?ms)^(`{3,}|~{3,})(\w*)\n(.*?)^\1\s*$", text):
        if block[2] in ("", "text", "txt", "plain") and len(BOX.findall(block[3])) >= 3:
            out.append(("FIX", f"line {text.count(chr(10), 0, block.start()) + 1}: ASCII diagram; draw it as an SVG ({{{{diagram:name.svg}}}})"))
    sections = re.split(r"(?m)^# ", plain)[1:]       # plain: a "# comment" in code is not a heading
    for s in sections:
        title = clean(s.splitlines()[0], 60)
        if len(s) > 400 and not re.search(r"(?m)^::: src$", s) and not re.search(r"(?i)appendix", title):
            out.append(("FIX", f"section \"{title}\" has no ::: src block"))
    if re.search(r"(?i)\bmost likely\b", plain) and not re.search(r"(?m)^::: why$", text):
        out.append(("FIX", "says \"most likely\" with no ::: why block anywhere"))
    for name, pattern in REQUIRED.items():
        if not re.search(rf"(?im)^#+ .*({pattern})", plain):
            out.append(("WARN", f"no \"{name}\" section"))
    hits = [m for m in PRONOUN.finditer(plain)]
    if hits:
        lines = sorted({plain.count("\n", 0, m.start()) + 1 for m in hits})[:8]
        out.append(("WARN", f"gendered pronouns on lines {', '.join(map(str, lines))}: use they unless the person's pronouns are confirmed"))
    fill = len(re.findall(r"\*\*Fill in\*\*", plain))
    if fill:
        out.append(("WARN", f"{fill} **Fill in** items for the user"))
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("guide", nargs="?")
    ap.add_argument("--text")
    ap.add_argument("--json", action="store_true")
    o = ap.parse_args()
    root = data_dir()
    profile = (root / "profile.md").read_text(encoding="utf-8") if (root / "profile.md").exists() else ""
    criteria = json.loads((root / "criteria.json").read_text(encoding="utf-8")) if (root / "criteria.json").exists() else {}
    if o.text:
        text, guide = (sys.stdin.read() if o.text == "-" else Path(o.text).read_text(encoding="utf-8")), False
    elif o.guide and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,60}", o.guide):
        path = root / "prep" / f"{o.guide}.md"
        if not path.is_file():
            raise SystemExit(f"Missing {path}")
        text, guide = path.read_text(encoding="utf-8"), True
    else:
        raise SystemExit(__doc__)
    found = check(text, profile, criteria, guide)
    if o.json:
        print(json.dumps([dict(level=l, message=m) for l, m in found], indent=1))
    else:
        for level, message in found:
            print(f"{level:<4} {message}")
        print("ok" if not found else f"{sum(l == 'FIX' for l, _ in found)} to fix, {sum(l == 'WARN' for l, _ in found)} warnings")
    sys.exit(3 if any(l == "FIX" for l, _ in found) else 0)


if __name__ == "__main__":
    main()
