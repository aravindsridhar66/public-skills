#!/usr/bin/env python3
"""Application log.
  track.py check COMPANY | list [--status S] | summary
  track.py add --company C --role R --status pending|submitted|needs_user|skipped
               [--slugs a,b] [--pay P] [--url U] [--note N] [--scope company|role] [--distinct] [--approved]
A company-scope entry hides the whole company from scans; role scope hides one role.
--approved is required with pending: the user approved this application, in their own words, after seeing every answer.
--distinct says a similarly named company in the log is really a different one.
Add "pending" before clicking Submit: it proves the log is writable and blocks a second attempt."""
import argparse
import datetime as dt
import json
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import base, clean, data_dir, norm, read_json

STATUSES = ["pending", "submitted", "needs_user", "skipped"]


def lock(path):
    """Held until the process exits, so two agents cannot lose each other's entries."""
    handle = open(path, "a+")
    if os.name == "nt":
        import msvcrt
        handle.seek(0)
        msvcrt.locking(handle.fileno(), msvcrt.LK_LOCK, 1)
    else:
        import fcntl
        os.chmod(path, 0o600)
        fcntl.flock(handle, fcntl.LOCK_EX)
    return handle


def names(entry):
    return {norm(x) for x in [entry["company"], *entry.get("slugs", [])]}


def matches(log, wanted):
    wanted = {norm(x) for x in wanted if x}
    return [e for e in log if names(e) & wanted]


def similar(log, wanted):
    """Entries whose name differs only by decoration (acmeinc, acme1), or starts the same; they may be the same company."""
    found = matches(log, wanted)
    out = []
    for e in log:
        if any(e is f for f in found):
            continue
        for a in {norm(w) for w in wanted if w}:
            for b in names(e):
                if base(a) == base(b) or (min(len(a), len(b)) >= 4 and (a.startswith(b) or b.startswith(a))):
                    out.append(e)
                    break
            else:
                continue
            break
    return out


def show(e):
    print(" | ".join(clean(e.get(k, ""), 400) for k in ("date", "status", "company", "role", "pay", "note")))


def save(path, log):
    fd, tmp = tempfile.mkstemp(dir=path.parent)   # created 0600
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(log, f, indent=1)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    finally:
        Path(tmp).unlink(missing_ok=True)


def add(p, o, log):
    slugs = [s.strip() for s in o.slugs.split(",") if s.strip()]
    related = matches(log, [o.company, *slugs])
    same = next((e for e in related if norm(e.get("role")) == norm(o.role)), None)
    if o.status == "pending" and not o.approved:
        p.error("pending needs --approved: show the user every answer and wait for their approval of this application")
    if o.status == "pending":
        for e in related:
            blocks = e.get("scope", "company") == "company" or e is same
            # finishing a stuck application is the one allowed follow-up
            if blocks and not (e is same and e["status"] == "needs_user"):
                show(e)
                p.error("already logged; settle that entry before submitting")
        for e in similar(log, [o.company, *slugs]):
            if not o.distinct and e.get("scope", "company") == "company" and any(
                    base(n) == base(w) for n in names(e) for w in [o.company, *slugs]):
                show(e)
                p.error("a similar name is already logged; ask the user, then use --distinct only if it is another company")
    if same and same["status"] == "submitted" and o.status != "submitted":
        p.error("already submitted; not overwriting")
    entry = {"company": o.company, "role": o.role, "status": o.status,
             "date": o.date or str(dt.date.today()), "scope": o.scope}
    if slugs:
        entry["slugs"] = slugs
    for key in ("pay", "url", "note"):
        if getattr(o, key):
            entry[key] = getattr(o, key)
    if same:
        if same["status"] == o.status and not o.date:   # a later note keeps the original date
            entry["date"] = same.get("date", entry["date"])
        same.update(entry)
        entry = same
    else:
        log.append(entry)
    return entry


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("check").add_argument("company")
    sub.add_parser("list").add_argument("--status", choices=STATUSES)
    sub.add_parser("summary")
    a = sub.add_parser("add")
    a.add_argument("--company", required=True)
    a.add_argument("--role", required=True)
    a.add_argument("--status", required=True, choices=STATUSES)
    for key in ("slugs", "pay", "url", "note", "date"):
        a.add_argument("--" + key, default="")
    a.add_argument("--distinct", action="store_true")
    a.add_argument("--approved", action="store_true")
    a.add_argument("--scope", choices=["company", "role"], default="company")
    o = p.parse_args()

    path = data_dir() / "applications.json"
    if o.cmd == "add":
        read_json(path, list)                       # fail before making a lock file
        held = lock(path.with_suffix(".lock"))      # noqa: F841
    log = read_json(path, list)
    if o.cmd == "check":
        found = matches(log, [o.company])
        for e in found:
            show(e)
        near = similar(log, [o.company])
        for e in near:
            print("SIMILAR NAME, check whether it is the same company: ", end="")
            show(e)
        print("ALREADY LOGGED" if found else "SIMILAR NAMES LOGGED" if near else "clear")
    elif o.cmd == "list":
        for e in log:
            if not o.status or e["status"] == o.status:
                show(e)
    elif o.cmd == "summary":
        print(json.dumps({s: sum(e["status"] == s for e in log) for s in STATUSES}))
    else:
        entry = add(p, o, log)
        save(path, log)
        show(entry)


if __name__ == "__main__":
    main()
