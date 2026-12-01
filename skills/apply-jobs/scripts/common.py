"""Shared paths and helpers."""
import json
import os
import re
import unicodedata
from pathlib import Path


def data_dir():
    raw = os.environ.get("JOB_SEARCH_DIR") or str(Path.home() / ".job-search")
    path = Path(raw).expanduser()
    if not path.is_absolute():
        raise SystemExit(f"JOB_SEARCH_DIR must be an absolute path: {raw}")
    real = path.resolve()
    if any((p / ".git").exists() for p in [real, *real.parents]):
        raise SystemExit(f"{path} is inside a git repository. Choose a private folder outside any repo.")
    return path


def clean(text, limit=200):
    """One printable line. Postings are written by strangers: no line breaks, terminal codes or hidden characters."""
    text = "".join(" " if ch.isspace() else ch for ch in str(text or "")[:limit * 4])
    text = "".join(ch for ch in text if unicodedata.category(ch) not in ("Cc", "Cf", "Cs", "Co", "Cn"))
    return re.sub(r" +", " ", text).strip()[:limit]


def read_json(path, kind):
    """Missing or broken data is an error: an empty log would hide past applications."""
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise SystemExit(f"Missing {path}. Run scripts/init.py first.")
    except json.JSONDecodeError as e:
        raise SystemExit(f"{path} is not valid JSON: {e}")
    if not isinstance(value, kind):
        raise SystemExit(f"{path} has the wrong format; expected a {kind.__name__}")
    return value


def norm(text):
    return re.sub(r"[^a-z0-9]", "", (text or "").lower())


def base(text):
    """norm() without board-name decorations, so "acmeinc", "acme1" and "Acme.io" look like "Acme"."""
    text = re.sub(r"\.(io|co|ai|com)$", "", (text or "").strip().lower())
    full = norm(text)
    short = re.sub(r"(inc|llc|hq|com|careers|jobs|\d)+$", "", full)
    return short if len(short) >= 3 else full
