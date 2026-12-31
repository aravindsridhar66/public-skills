#!/usr/bin/env python3
"""Find matching roles on public job-board APIs (Greenhouse, Ashby, Lever, Gem). Read-only.
  scan.py                     roles inside the freshness window in criteria.json
  scan.py --since 2026-11-01  also older roles, marked NOT FRESH
  scan.py --json              machine-readable output
  scan.py --again             run even though the daily limit was reached
Reads criteria.json, boards.json and applications.json from the private data folder."""
import argparse
import datetime as dt
import html
import json
import os
import re
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import base, clean, data_dir, norm, read_json

API = {
    "greenhouse": "https://boards-api.greenhouse.io/v1/boards/%s/jobs?content=true",
    "ashby": "https://api.ashbyhq.com/posting-api/job-board/%s?includeCompensation=true",
    "lever": "https://api.lever.co/v0/postings/%s?mode=json",
    "gem": "https://api.gem.com/job_board/v0/%s/job_posts/",
}
# a posting may only link to its own service; anything else could be phishing
LINKS = {"greenhouse": "greenhouse.io", "ashby": "ashbyhq.com", "lever": "lever.co", "gem": "gem.com"}
SLUG = re.compile(r"[A-Za-z0-9][A-Za-z0-9._ %+-]{0,79}")
MAX_BYTES = 60_000_000
MAX_TEXT = 60_000
SCANS_PER_DAY = 2
PER_HOST = {"greenhouse": 3, "ashby": 3, "lever": 1, "gem": 3}     # simultaneous requests per service
DELAY = {"lever": 1.0}  # seconds between requests; api.lever.co/robots.txt asks for a crawl delay of 1
NEXT = {}               # service -> earliest time of its next request
ERRORS = []
LOCKS = {k: threading.Semaphore(n) for k, n in PER_HOST.items()}
AMOUNT = r"(\d{2,3})(?:,\d{3}|\.\d+)?(?:\.\d\d)?\s?[kK]?"
MONEY = r"\$\s?" + AMOUNT
# the second figure often has no dollar sign: $210,000-240,000 or $150-230k
SECOND = r"(?:\$\s?|(?=\d{2,3},\d{3}\b|\d{2,3}\s?[kK]\b))" + AMOUNT


def pace(kind):
    """Wait until this service may be called again. Call while holding its lock."""
    if kind in DELAY:
        time.sleep(max(0, NEXT.get(kind, 0) - time.monotonic()))
        NEXT[kind] = time.monotonic() + DELAY[kind]


class SameHost(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        old, new = urllib.parse.urlsplit(req.full_url), urllib.parse.urlsplit(newurl)
        if new.scheme != "https" or new.hostname != old.hostname:
            raise urllib.error.URLError("redirect to another site refused")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


OPENER = urllib.request.build_opener(SameHost)


def safe_link(kind, url):
    """The URL if it is plain https on the service's own domain, else raise (the posting is counted as unreadable)."""
    parts = urllib.parse.urlsplit(url)
    host, domain = parts.hostname or "", LINKS[kind]
    if parts.scheme != "https" or parts.username or parts.port not in (None, 443) or clean(url, 500) != url or " " in url:
        raise ValueError("unexpected link")
    if host != domain and not host.endswith("." + domain):
        raise ValueError("link to another site")
    return url


def fetch(kind, slug):
    if not isinstance(slug, str) or not SLUG.fullmatch(slug) or ".." in slug:
        ERRORS.append(f"{kind}: board name not valid, skipped")
        return None
    url = API[kind] % urllib.parse.quote(urllib.parse.unquote(slug), safe="")
    request = urllib.request.Request(url, headers={"User-Agent": "apply-jobs-scan"})
    problem = None
    for attempt in range(3):
        wait = 2
        try:
            with LOCKS[kind]:
                pace(kind)
                try:
                    with OPENER.open(request, timeout=20) as r:
                        body = r.read(MAX_BYTES + 1)
                    if len(body) > MAX_BYTES:
                        raise ValueError("response too large")
                    return json.loads(body.decode("utf-8", "ignore"))
                finally:
                    if kind in DELAY:       # count the pause from the end of the request
                        NEXT[kind] = time.monotonic() + DELAY[kind]
        except urllib.error.HTTPError as e:
            problem = f"HTTP {e.code}"
            if e.code == 404:
                break
            if attempt == 2:
                break
            # "too many requests": back off longer each time, or as long as the service asks (capped)
            retry = e.headers.get("Retry-After") or ""
            wait = min(30, int(retry)) if retry.isdigit() else 5 * 2 ** attempt
        except Exception as e:
            problem = type(e).__name__
            if attempt == 2:
                break
        time.sleep(wait)
    ERRORS.append(f"{kind}/{slug}: {problem}")
    return None


# a regex rather than clean(), because this runs on every posting; shown fields still go through clean()
HIDDEN = re.compile("[\\x00-\\x1f\\x7f-\\x9f\\xad\\u061c\\u180e\\u200b-\\u200f\\u2028-\\u202e\\u2060-\\u206f"
                    "\\ud800-\\uf8ff\\ufeff\\ufff9-\\ufffb\\U000e0000-\\U0010ffff]")


def text_of(value):
    plain = html.unescape(html.unescape(str(value or "")[:MAX_TEXT]))
    return HIDDEN.sub("", re.sub(r"\s+", " ", re.sub(r"<[^<>]{0,2000}>", " ", plain))).strip()


def when(value):
    if value is None:
        raise ValueError("no publish date")     # counted, never assumed fresh
    if isinstance(value, (int, float)):
        return dt.datetime.fromtimestamp(value / 1000, dt.timezone.utc)
    d = dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
    return d if d.tzinfo else d.replace(tzinfo=dt.timezone.utc)


def pay_range(text, hint, first=None):
    """(low, high, note) in thousands of dollars, preferring the range near `first`, then `hint` (a state or region)."""
    found = []
    for m in re.finditer(MONEY + r"(?:\s*USD)?\s*(?:-|–|—|to|and)+\s*" + SECOND, text):
        low, high = int(m[1]), int(m[2])
        before = re.split(r"\$\s?\d{2,3}", text[max(0, m.start() - 190):m.start()])[-1]
        if 30 <= low <= high <= 900:
            found.append((low, high, before))
    if not found:
        return None
    near = (next((f for f in found if first and re.search(first, f[2], re.I)), None)
            or next((f for f in found if hint and re.search(hint, f[2])), None))
    low, high = (near[0], near[1]) if near else (min(f[0] for f in found), max(f[1] for f in found))
    notes = []
    if re.search(r"total (target )?cash|\bOTE\b|total comp", (near or found[0])[2][-120:], re.I):
        notes.append("may be total cash, not base")
    if len(found) > 1:
        notes.append("regional tier" if near else f"{len(found)} ranges merged")
    return low, high, "; ".join(notes)


def jobs(kind, slug, raw):
    """Yield postings in one common shape. remote/full_time are None when the feed does not say."""
    if kind == "ashby":
        for j in raw.get("jobs", []):
            comp = (j.get("compensation") or {}).get("compensationTierSummary") or ""
            place = (j.get("workplaceType") or "").lower()
            remote = place == "remote" if place else (True if j.get("isRemote") else None)
            one = re.match(r"\$(\d{2,3})K(?!\s*[–-])", comp)
            single = (int(one[1]), int(one[1]), "single figure") if one else None
            yield lambda j=j, comp=comp, remote=remote, single=single: dict(
                title=j["title"], location=j.get("location") or "", text=text_of(j.get("descriptionHtml")),
                posted=when(j.get("publishedAt")), pay_text=comp, pay=single, remote=remote,
                full_time=None if not j.get("employmentType") else j["employmentType"] == "FullTime", url=j["jobUrl"])
    elif kind == "greenhouse":
        for j in raw.get("jobs", []):
            def build(j=j):
                location, text = (j.get("location") or {}).get("name") or "", text_of(j.get("content"))
                said = re.search(r"fully remote|remote-first|100% remote|remote (position|role)|#LI-Remote", text, re.I)
                remote = True if re.search(r"remote", location, re.I) else "text" if said else False
                return dict(title=j["title"], location=location, text=text, posted=when(j.get("first_published")),
                            pay_text=text, pay=None, remote=remote, full_time=None,
                            url=f"https://job-boards.greenhouse.io/embed/job_app?for={urllib.parse.quote(slug, safe='')}&token={int(j['id'])}")
            yield build
    elif kind == "gem":
        for j in raw:
            def build(j=j):
                text = text_of(j.get("content"))
                return dict(title=j["title"], location=(j.get("location") or {}).get("name") or "", text=text,
                            posted=when(j.get("first_published_at")), pay_text=text, pay=None,
                            remote=None if not j.get("location_type") else j["location_type"] == "remote",
                            full_time=None if not j.get("employment_type") else j["employment_type"] == "full_time",
                            url=j["absolute_url"])
            yield build
    else:
        for j in raw:
            def build(j=j):
                cat, s = j.get("categories") or {}, j.get("salaryRange") or {}
                text = text_of(" ".join([j.get("descriptionPlain", ""), *(x.get("content", "") for x in j.get("lists", [])), j.get("additionalPlain", "")]))
                annual = s.get("min") and s.get("max") and s["min"] >= 30000
                place = j.get("workplaceType") or "unspecified"
                return dict(title=j["text"], location=cat.get("location") or "", text=text, posted=when(j.get("createdAt")),
                            pay_text=text, pay=(int(s["min"] / 1000), int(s["max"] / 1000), "") if annual else None,
                            remote=None if place == "unspecified" else place == "remote",
                            full_time=None if not cat.get("commitment") else bool(re.search("full", cat["commitment"], re.I)),
                            url=j["hostedUrl"])
            yield build


def judge(j, c, now, include_old, why=None):
    """Scored match, or None. `why`, a dict, counts the reason each role was dropped."""
    def drop(reason):
        if why is not None:
            why[reason] = why.get(reason, 0) + 1

    def hit(key, value):
        return bool(c.get(key)) and bool(re.search(c[key], value, re.I))

    hours = (now - j["posted"]).total_seconds() / 3600
    fresh = hours <= c["fresh_hours"]
    if not fresh and not include_old:
        return drop("older than fresh_hours")
    if not re.search(c["title_include"], j["title"], re.I) or hit("title_exclude", j["title"]):
        return drop("title")
    if hit("location_exclude", j["location"]) and not hit("location_ok", j["location"]):
        return drop("location")
    if c.get("location_must_match") and not hit("location_ok", j["location"]):
        return drop("location")
    hybrid = bool(re.search(r"hybrid (role|position|work)|days (a|per) week (in|at)|in-office requirement", j["text"], re.I))
    if c.get("remote_only"):
        # a footer about other teams can say "hybrid work", so it only rules out roles whose remote status came from prose
        if not j["remote"] or (hybrid and j["remote"] == "text"):
            return drop("not remote")
    if c.get("full_time_only") and j["full_time"] is False:
        return drop("not full-time")
    pay = j["pay"] or pay_range(j["pay_text"], c.get("pay_region_hint"), c.get("pay_region_first"))
    if pay is None and not c.get("allow_unknown_pay"):
        return drop("pay not stated")
    if pay and pay[1] < c["base_floor"]:
        return drop("pay below floor")
    flags = [name for name, pattern in (c.get("flags") or {}).items() if re.search(pattern, j["text"], re.I)]
    if pay is None:
        flags.append("PAY NOT STATED: check by hand")
    elif pay[0] < c["base_floor"]:
        flags.append("range starts below your floor")
    if pay and pay[2]:
        flags.append(pay[2])
    if hybrid and c.get("remote_only"):
        flags.append("text mentions hybrid/office: check whether it means this role")
    if not fresh:
        flags.append(f"NOT FRESH: {hours / 24:.0f} days old, needs a confirmed count under {c['max_applicants']}")
    if j["full_time"] is None and not re.search(r"full[- ]time", j["text"], re.I):
        flags.append("full-time not stated")
    years = [int(y) for y in re.findall(r"(\d{1,2})\+? years", j["text"]) if int(y) <= 20]
    if years and max(years) > c["years_experience"]:
        flags.append(f"mentions {max(years)} years")
    keywords = [k for k in c.get("keywords", []) if re.search(r"(?<!\w)" + re.escape(k) + r"(?!\w)", j["text"], re.I)]
    score = 2 * len(keywords) + (4 if pay and pay[0] >= c["base_floor"] else 0) + (6 if fresh else 0) - len(flags)
    return dict(score=score, title=j["title"], location=j["location"][:60], url=j["url"],
                pay=f"${pay[0]}-{pay[1]}K" if pay else "unknown", posted=j["posted"].date().isoformat(),
                hours_old=round(hours), keywords=keywords, flags=flags)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--since", type=dt.date.fromisoformat)
    ap.add_argument("--limit", type=int, default=40)
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--again", action="store_true")
    o = ap.parse_args()
    root = data_dir()
    c = read_json(root / "criteria.json", dict)
    boards = read_json(root / "boards.json", dict)
    log = read_json(root / "applications.json", list)
    for key in ("title_include", "base_floor", "years_experience", "fresh_hours", "max_applicants"):
        if c.get(key) in (None, ""):
            raise SystemExit(f"criteria.json: set {key}")

    state = root / "state.json"
    started = dt.datetime.now(dt.timezone.utc)
    recent = []
    for stamp in (read_json(state, list) if state.exists() else []):
        try:
            if started - dt.datetime.fromisoformat(stamp) < dt.timedelta(hours=24):
                recent.append(stamp)
        except (TypeError, ValueError):
            pass
    if len(recent) >= SCANS_PER_DAY and not o.again:
        raise SystemExit(f"Already scanned {len(recent)} times in 24 hours. These are other people's servers; use --again only if you need to.")
    fd = os.open(state, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump([*recent, started.isoformat()], f)

    blocked, variants, roles, urls = set(), {}, set(), {e["url"] for e in log if e.get("url")}
    for e in log:
        for name in [e["company"], *e.get("slugs", [])]:
            if e.get("scope", "company") == "company":
                blocked.add(norm(name))
                variants[base(name)] = e["company"]
            else:
                roles.add((norm(name), norm(e.get("role"))))

    # board names are case-insensitive: "Acme" and "acme" are one board, read once
    todo = list(dict.fromkeys((k, s) for k in API for s in boards.get(k, []) if isinstance(s, str) and norm(s) not in blocked
                              for s in [s.lower()]))
    why = {}
    now, out, total, unreadable, reached = dt.datetime.now(dt.timezone.utc), [], 0, 0, 0
    # one pool per service, so a slow one does not hold up the rest
    pools = {k: ThreadPoolExecutor(PER_HOST[k]) for k in API}
    runs = [(a, pools[a[0]].submit(fetch, *a)) for a in todo]
    try:
        for (kind, slug), run in runs:
            raw = run.result()
            if raw is None:
                continue
            reached += 1
            for build in jobs(kind, slug, raw):
                total += 1
                try:
                    j = build()
                    j["title"], j["location"] = clean(j["title"], 140), clean(j["location"], 120)
                    j["url"] = safe_link(kind, j["url"])
                except (KeyError, TypeError, ValueError, AttributeError):
                    unreadable += 1
                    continue
                if j["url"] in urls or (norm(slug), norm(j["title"])) in roles:
                    why["already in your log"] = why.get("already in your log", 0) + 1
                    continue
                if o.since and j["posted"].astimezone().date() < o.since:
                    why["older than --since"] = why.get("older than --since", 0) + 1
                    continue
                m = judge(j, c, now, bool(o.since), why)
                if m:
                    if base(slug) in variants:
                        m["flags"].append(f"SIMILAR NAME to {variants[base(slug)]} in your log: may be a duplicate")
                    out.append(dict(company=slug, board=kind, **m))
    finally:
        for pool in pools.values():
            pool.shutdown(wait=False, cancel_futures=True)
    out.sort(key=lambda r: -r["score"])
    shown, per, seen = [], {}, set()
    for r in out:       # each posting once, and two roles per company at most
        key = norm(r["company"])
        if r["url"] in seen or (key, norm(r["title"])) in seen or per.get(key, 0) >= 2:
            continue
        seen |= {r["url"], (key, norm(r["title"]))}
        per[key] = per.get(key, 0) + 1
        shown.append(r)
    shown = shown[:o.limit]
    if o.json:
        print(json.dumps(shown, indent=1))
    else:
        for r in shown:
            print(f"[{r['score']}] {r['company']} | {r['title']} | {r['pay']} | {r['posted']} ({r['hours_old']}h) | {r['location']} | {','.join(r['keywords'])}")
            print(f"     {r['url']}")
            if r["flags"]:
                print("     FLAGS: " + "; ".join(r["flags"]))
    print(f"{len(shown)} shown of {len(out)} matches; reached {reached}/{len(todo)} boards, {total} postings; "
          f"{unreadable} unreadable, {len(ERRORS)} errors", file=sys.stderr)
    if why:
        print("dropped: " + ", ".join(f"{n} {r}" for r, n in sorted(why.items(), key=lambda x: -x[1])), file=sys.stderr)
    if ERRORS:
        print("errors: " + "; ".join(ERRORS[:8]), file=sys.stderr)
    # kept for `track.py trend`, which explains a slow week from it
    fd = os.open(root / "last_scan.json", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(dict(time=started.isoformat(), since=o.since.isoformat() if o.since else None, boards=len(todo), reached=reached,
                       postings=total, matches=len(out), shown=len(shown), dropped=why, errors=len(ERRORS)), f)
    if todo and not reached:
        raise SystemExit("INCOMPLETE: no board could be reached. This is not the same as no matches; check network access.")


if __name__ == "__main__":
    main()
