#!/usr/bin/env python3
"""Check a setup before the first scan. Read-only: changes no file.
  doctor.py             check Python, the private folder and every data file
  doctor.py --network   also read one board's public feed per service
Each line is OK, WARN (works, but read it) or FIX (scans or applications will fail or misbehave). Exit code 1 if anything needs a FIX."""
import argparse
import json
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import scan
from common import clean, data_dir

NUMBERS = ("base_floor", "years_experience", "fresh_hours", "max_applicants")
PATTERNS = ("title_include", "location_ok", "location_exclude")          # read directly by the scanner
OPTIONAL_PATTERNS = ("title_exclude", "pay_region_hint", "pay_region_first")
SWITCHES = ("remote_only", "full_time_only", "allow_unknown_pay", "location_must_match", "reposts_count_as_fresh")
BLANK = re.compile(r"^\*\*(?P<label>[^*]+):\*\*\s*$")


class Report:
    def __init__(self):
        self.lines, self.fixes = [], 0

    def __call__(self, verdict, what, detail=""):
        self.fixes += verdict == "FIX"
        self.lines.append(f"{verdict:<4} {what}" + (f": {clean(detail, 300)}" if detail else ""))


def load(path, kind, say):
    """Parsed JSON of the expected type, or None after a FIX line."""
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return say("FIX", path.name, "missing: run scripts/init.py")
    except (OSError, ValueError) as e:
        return say("FIX", path.name, f"not valid JSON: {e}")
    if not isinstance(value, kind):
        return say("FIX", path.name, f"expected a JSON {kind.__name__}")
    return value


def private(path, say, want):
    """POSIX permission check: other users must not read the data."""
    if os.name == "nt" or not path.exists():
        return
    mode = path.stat().st_mode & 0o777
    if mode & 0o077:
        say("WARN", path.name, f"readable by other users (mode {mode:o}); run: chmod {want:o} \"{path}\"")


def check_criteria(c, say):
    for key in NUMBERS:
        value = c.get(key)
        if isinstance(value, bool) or not isinstance(value, (int, float)) or value < 0:
            say("FIX", f"criteria.json {key}", "must be a number" + ("" if key != "base_floor" else ", in thousands of dollars"))
    if isinstance(c.get("base_floor"), (int, float)) and c["base_floor"] > 2000:
        say("WARN", "criteria.json base_floor", f"{c['base_floor']} looks like dollars; it is in thousands (150 means $150K)")
    for key in PATTERNS + OPTIONAL_PATTERNS:
        value = c.get(key)
        if value is None and key in OPTIONAL_PATTERNS:
            continue
        if not isinstance(value, str) or (key == "title_include" and not value.strip()):
            say("FIX", f"criteria.json {key}", "must be a regular expression string" + (" that is not empty" if key == "title_include" else ""))
            continue
        try:
            re.compile(value)
        except re.error as e:
            say("FIX", f"criteria.json {key}", f"bad regular expression: {e}")
    flags = c.get("flags") or {}
    if not isinstance(flags, dict):
        say("FIX", "criteria.json flags", "must be an object of name: regular expression")
        flags = {}
    for name, pattern in flags.items():
        try:
            re.compile(pattern)
        except (re.error, TypeError) as e:
            say("FIX", f"criteria.json flag {name!r}", f"bad regular expression: {e}")
    for key in SWITCHES:
        if key in c and not isinstance(c[key], bool):
            say("FIX", f"criteria.json {key}", "must be true or false")
    if not isinstance(c.get("keywords", []), list):
        say("FIX", "criteria.json keywords", "must be a list")


def check_boards(boards, say):
    """Names per service; returns {service: up to 3 valid names} for the network check."""
    first, total = {}, 0
    for kind, names in boards.items():
        if kind not in scan.API:
            say("WARN", f"boards.json {kind}", f"unknown service, ignored; use {', '.join(scan.API)}")
            continue
        if not isinstance(names, list):
            say("FIX", f"boards.json {kind}", "must be a list of board names")
            continue
        bad = [n for n in names if not isinstance(n, str) or not scan.SLUG.fullmatch(n)]
        if bad:
            say("FIX", f"boards.json {kind}", f"{len(bad)} names are not board names, e.g. {bad[0]!r}: use the NAME in the board's URL")
        good = [n for n in names if isinstance(n, str) and scan.SLUG.fullmatch(n)]
        total += len(good)
        if good:
            first[kind] = good[:3]
    if total:
        say("OK", "boards.json", f"{total} boards: " + ", ".join(f"{len(v)} {k}" for k, v in boards.items() if k in scan.API and isinstance(v, list)))
    else:
        say("FIX", "boards.json", "no boards: add the companies to scan")
    return first


def check_profile(text, say):
    blanks = [m["label"] for m in map(BLANK.match, text.splitlines()) if m]
    if blanks:
        say("WARN", "profile.md", f"{len(blanks)} blank answers; the agent will stop and ask for: " + "; ".join(blanks[:6])
            + ("; ..." if len(blanks) > 6 else ""))
    else:
        say("OK", "profile.md", "every listed answer is filled in")
    m = re.search(r"^\*\*Resume file \(absolute path\):\*\*[ \t]*(\S.*)$", text, re.M)
    if m:
        resume = Path(m[1].strip().strip("`\"'")).expanduser()
        if not resume.is_absolute() or not resume.is_file():
            say("FIX", "profile.md resume", f"no file at {resume}; give the absolute path")
        else:
            say("OK", "profile.md resume", "file found")


def check_network(first, say):
    if not first:
        return say("WARN", "network", "no boards to try")
    for kind, names in first.items():
        gone = []
        for name in names:
            before = len(scan.ERRORS)
            if scan.fetch(kind, name) is not None:
                say("OK", f"network {kind}", f"read the public feed for {name!r}")
                break
            error = scan.ERRORS[-1] if len(scan.ERRORS) > before else "no answer"
            if "404" not in error:      # a 404 means one board name is wrong or closed, not that the network is down
                say("FIX", f"network {kind}", f"could not read {name!r}: {error}. Check network access")
                break
            gone.append(name)
        else:
            say("WARN", f"network {kind}", "no board answered; the first ones are closed or misspelled")
        if gone:
            say("WARN", f"boards.json {kind}", "not found (closed or misspelled): " + ", ".join(gone))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--network", action="store_true")
    o = ap.parse_args()
    say = Report()
    if sys.version_info < (3, 9):
        say("FIX", "python", f"{sys.version.split()[0]}; needs 3.9 or later")
    else:
        say("OK", "python", sys.version.split()[0])
    try:
        root = data_dir()        # refuses relative paths and folders inside a git repository
    except SystemExit as e:
        say("FIX", "data folder", str(e))
        root = None
    if root is not None and not root.is_dir():
        say("FIX", "data folder", f"{root} does not exist: run scripts/init.py")
        root = None
    if root is not None:
        say("OK", "data folder", f"{root} (outside any repository)")
        private(root, say, 0o700)
        for name in ("profile.md", "criteria.json", "boards.json", "applications.json"):
            private(root / name, say, 0o600)
        c = load(root / "criteria.json", dict, say)
        if c is not None:
            before = say.fixes
            check_criteria(c, say)
            if say.fixes == before:
                say("OK", "criteria.json", f"floor ${c['base_floor']}K, fresh within {c['fresh_hours']}h, titles /{clean(c['title_include'], 60)}/")
        boards = load(root / "boards.json", dict, say)
        first = check_boards(boards, say) if boards is not None else {}
        log = load(root / "applications.json", list, say)
        if log is not None:
            say("OK", "applications.json", f"{len(log)} entries")
        try:
            check_profile((root / "profile.md").read_text(encoding="utf-8"), say)
        except FileNotFoundError:
            say("FIX", "profile.md", "missing: run scripts/init.py")
        if o.network:
            check_network(first, say)
    print("\n".join(say.lines))
    print("ready to scan" if not say.fixes else f"{say.fixes} to fix before scanning")
    sys.exit(1 if say.fixes else 0)


if __name__ == "__main__":
    main()
