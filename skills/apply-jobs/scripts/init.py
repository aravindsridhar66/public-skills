#!/usr/bin/env python3
"""Create the private data folder from the templates. Never overwrites a file."""
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import data_dir

ASSETS = Path(__file__).resolve().parent.parent / "assets"
FILES = {"profile.example.md": "profile.md", "criteria.example.json": "criteria.json", "boards.json": "boards.json"}


def put(path, text):
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        print(f"kept    {path}")
        return
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(text)
    print(f"created {path}")


def main():
    root = data_dir()
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    for source, target in FILES.items():
        put(root / target, (ASSETS / source).read_text(encoding="utf-8"))
    put(root / "applications.json", "[]\n")


if __name__ == "__main__":
    main()
