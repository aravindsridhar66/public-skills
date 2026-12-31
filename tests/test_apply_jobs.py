import contextlib
import datetime as dt
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
SKILL = ROOT / "skills/apply-jobs"
sys.dont_write_bytecode = True
sys.path.insert(0, str(SKILL / "scripts"))
import build_prep
import check_prep
import doctor
import scan
import vet


def run(script, *args, data):
    env = {**os.environ, "JOB_SEARCH_DIR": str(data), "PYTHONDONTWRITEBYTECODE": "1"}
    return subprocess.run([sys.executable, "-I", str(SKILL / "scripts" / script), *args], env=env, capture_output=True, text=True)


class Data(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name).resolve() / "data"

    def add(self, role, status, *extra, company="Acme"):
        if status == "pending":
            extra = ("--approved", *extra)
        return run("track.py", "add", "--company", company, "--role", role, "--status", status, *extra, data=self.dir)

    def test_init_is_private_and_never_overwrites(self):
        self.assertEqual(run("init.py", data=self.dir).returncode, 0)
        (self.dir / "profile.md").write_text("mine")
        run("init.py", data=self.dir)
        self.assertEqual((self.dir / "profile.md").read_text(), "mine")
        if os.name != "nt":
            self.assertEqual((self.dir / "applications.json").stat().st_mode & 0o777, 0o600)

    def test_init_refuses_a_repo(self):
        (self.dir / ".git").mkdir(parents=True)
        self.assertNotEqual(run("init.py", data=self.dir).returncode, 0)

    def test_missing_or_broken_log_is_an_error(self):
        self.assertNotEqual(run("track.py", "check", "Acme", data=self.dir).returncode, 0)
        self.assertNotEqual(run("track.py", "check", "Acme", data="relative").returncode, 0)
        self.dir.mkdir(parents=True)
        (self.dir / "applications.json").write_text("{")
        self.assertNotEqual(run("track.py", "check", "Acme", data=self.dir).returncode, 0)

    def test_log_rules(self):
        run("init.py", data=self.dir)
        self.assertEqual(self.add("Dev", "pending", "--slugs", "acme-inc").returncode, 0)
        self.assertNotEqual(self.add("Dev", "pending").returncode, 0)
        self.assertNotEqual(self.add("Other", "pending", company="acme-inc").returncode, 0)
        self.assertEqual(self.add("Dev", "submitted").returncode, 0)
        self.assertNotEqual(self.add("Dev", "skipped").returncode, 0)
        self.assertIn("ALREADY LOGGED", run("track.py", "check", "ACME Inc", data=self.dir).stdout)
        self.assertIn("clear", run("track.py", "check", "Zeta", data=self.dir).stdout)
        self.assertEqual(json.loads(run("track.py", "summary", data=self.dir).stdout)["submitted"], 1)

    def test_stuck_and_role_scope_entries_can_be_followed_up(self):
        run("init.py", data=self.dir)
        self.add("Dev", "needs_user", company="Beta")
        self.assertEqual(self.add("Dev", "pending", company="Beta").returncode, 0)
        self.add("QA", "skipped", "--scope", "role", company="Gamma")
        self.assertEqual(self.add("Dev", "pending", company="Gamma").returncode, 0)

    def test_an_approved_role_can_reopen_its_own_skip(self):
        run("init.py", data=self.dir)
        self.add("Dev", "skipped", "--note", "pay not stated", company="Delta")
        self.assertEqual(self.add("Dev", "pending", company="Delta").returncode, 0)
        (entry,) = json.loads((self.dir / "applications.json").read_text())
        self.assertEqual(entry["status"], "pending")
        self.assertIn("reopened after skip: pay not stated", entry["note"])
        # only that role: a company-wide skip still blocks the company's other roles
        self.add("Ops", "skipped", company="Echo")
        self.assertNotEqual(self.add("Dev", "pending", company="Echo").returncode, 0)

    def test_similar_names(self):
        run("init.py", data=self.dir)
        self.add("Dev", "submitted")
        for name in ("acmeinc", "Acme1", "Acme.io", "acmehq"):
            self.assertIn("SIMILAR", run("track.py", "check", name, data=self.dir).stdout, name)
            self.assertNotEqual(self.add("Dev", "pending", company=name).returncode, 0, name)
        self.assertEqual(self.add("Dev", "pending", "--distinct", company="acmeinc").returncode, 0)
        self.assertEqual(run("track.py", "check", "Zeta", data=self.dir).stdout.strip(), "clear")

    def test_pending_needs_approval(self):
        run("init.py", data=self.dir)
        r = run("track.py", "add", "--company", "Acme", "--role", "Dev", "--status", "pending", data=self.dir)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("--approved", r.stderr)

    def test_every_script_refuses_a_repo_even_through_a_link(self):
        repo = Path(self.tmp.name).resolve() / "repo"
        (repo / ".git").mkdir(parents=True)
        (repo / "data").mkdir()
        link = Path(self.tmp.name).resolve() / "link"
        try:
            link.symlink_to(repo / "data")
        except OSError:
            self.skipTest("no symlinks here")
        for script, args in (("init.py", []), ("track.py", ["summary"]), ("scan.py", [])):
            r = run(script, *args, data=link)
            self.assertIn("git repository", r.stderr, script)

    def test_daily_scan_limit(self):
        run("init.py", data=self.dir)
        (self.dir / "boards.json").write_text("{}")
        self.assertEqual([run("scan.py", data=self.dir).returncode for _ in range(2)], [0, 0])
        r = run("scan.py", data=self.dir)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("Already scanned", r.stderr)
        self.assertEqual(run("scan.py", "--again", data=self.dir).returncode, 0)

    def test_log_output_is_one_clean_line(self):
        run("init.py", data=self.dir)
        out = self.add("Dev\nFAKE | submitted", "skipped", "--note", "a\x1b[2Jb").stdout
        self.assertEqual(out.count("\n"), 1)
        self.assertNotIn("\x1b", out)

    def test_a_later_note_keeps_the_original_date(self):
        run("init.py", data=self.dir)
        self.add("Dev", "submitted", "--date", "2026-01-02")
        self.assertIn("2026-01-02", self.add("Dev", "submitted", "--note", "interview booked").stdout)

    def test_concurrent_adds_keep_every_entry(self):
        run("init.py", data=self.dir)
        env = {**os.environ, "JOB_SEARCH_DIR": str(self.dir)}
        cmd = lambda n: [sys.executable, "-I", str(SKILL / "scripts/track.py"), "add", "--company", f"C{n}", "--role", "R", "--status", "skipped"]
        procs = [subprocess.Popen(cmd(n), env=env, stdout=subprocess.DEVNULL) for n in range(12)]
        self.assertTrue(all(p.wait() == 0 for p in procs))
        self.assertEqual(len(json.loads((self.dir / "applications.json").read_text())), 12)


    def test_prior_applications_are_skipped_once(self):
        run("init.py", data=self.dir)
        out = run("track.py", "prior", "Acme", "Beta Inc", data=self.dir).stdout
        self.assertEqual(out.count("applied before this log"), 4)
        self.assertIn("already logged", run("track.py", "prior", "acme", data=self.dir).stdout)
        self.assertEqual(len(json.loads((self.dir / "applications.json").read_text())), 2)
        self.assertNotEqual(self.add("Dev", "pending", company="Beta Inc").returncode, 0)

    def test_trend_counts_days_and_explains_the_last_scan(self):
        run("init.py", data=self.dir)
        self.add("Dev", "submitted")
        self.add("QA", "skipped", company="Beta")
        (self.dir / "last_scan.json").write_text(json.dumps({"time": "2026-01-01T10:00:00+00:00", "postings": 900, "reached": 9, "boards": 10,
                                                             "matches": 2, "errors": 1, "dropped": {"title": 800, "pay below floor": 40}}))
        out = run("track.py", "trend", "--days", "3", data=self.dir).stdout
        self.assertNotIn("last scan ?", out)
        self.assertIn("last 3 days: 1 submitted, 1 skipped", out)
        self.assertIn("800 title, 40 pay below floor", out)


class Scan(unittest.TestCase):
    def setUp(self):
        self.c = json.loads((SKILL / "assets/criteria.example.json").read_text())
        self.now = dt.datetime(2026, 1, 10, tzinfo=dt.timezone.utc)

    def job(self, **kw):
        base = dict(title="Software Engineer", location="United States", text="Full-time. Python.", posted=self.now - dt.timedelta(hours=5),
                    pay_text="$120,000 - $150,000", pay=None, remote=True, full_time=True, url="u")
        return {**base, **kw}

    def judge(self, old=False, **kw):
        return scan.judge(self.job(**kw), self.c, self.now, old)

    def test_match_and_filters(self):
        self.assertEqual(self.judge()["pay"], "$120-150K")
        for bad in (dict(title="Engineering Manager"), dict(location="Canada"), dict(remote=False), dict(remote=None), dict(full_time=False),
                    dict(pay_text="$60,000 - $80,000"), dict(text="hybrid role", remote="text")):
            self.assertIsNone(self.judge(**bad), bad)

    def test_labor_certification_ads_are_flagged(self):
        m = self.judge(text="Full-time. Any interested applicant may click on the APPLY NOW button. Req 1.")
        self.assertTrue(any(f.startswith("labor-certification") for f in m["flags"]))
        self.assertFalse(any(f.startswith("labor-certification") for f in self.judge()["flags"]))

    def test_old_roles_are_hidden_or_flagged(self):
        old = self.now - dt.timedelta(days=9)
        self.assertIsNone(self.judge(posted=old))
        self.assertIn("NOT FRESH", " ".join(self.judge(old=True, posted=old)["flags"]))

    def test_regional_pay(self):
        text = "New York: $150,000 - $200,000. California: $110K - $140K"
        self.assertEqual(scan.pay_range(text, "California")[:2], (110, 140))

    def test_narrow_region_wins(self):
        text = "Zone 1: San Francisco CA $208,500—$250,000 USD Zone 2: CA (Non San Francisco) $187,700—$225,000 USD Zone 3: Utah $177,200—$212,500"
        self.assertEqual(scan.pay_range(text, r"\bCA\b", "non[- ]?san francisco")[:2], (187, 225))
        self.assertEqual(scan.pay_range(text, r"\bCA\b")[:2], (208, 250))

    def test_pay_formats(self):
        for text, want in {"$210,000-240,000": (210, 240), "$150-230k": (150, 230), "$199K–$249K": (199, 249), "$136,000 to 252,000": (136, 252),
                           "$153,000 USD and $214,000 USD": (153, 214)}.items():
            self.assertEqual(scan.pay_range(text, "")[:2], want, text)
        for text in ("raised $175 and 300 people", "$100 and 200 users", "$50M"):
            self.assertIsNone(scan.pay_range(text, ""), text)

    def test_single_salary(self):
        def pay(summary):
            raw = {"jobs": [{"title": "T", "publishedAt": "2026-01-01T00:00:00Z", "jobUrl": "u", "compensation": {"compensationTierSummary": summary}}]}
            return next(scan.jobs("ashby", "acme", raw))()["pay"]
        self.assertEqual(pay("$162K • Offers Equity")[:2], (162, 162))
        self.assertIsNone(pay("$140K – $210K"))

    def test_unknown_pay_is_flagged_or_hidden(self):
        self.assertIn("PAY NOT STATED", " ".join(self.judge(pay_text="")["flags"]))
        self.c["allow_unknown_pay"] = False
        self.assertIsNone(self.judge(pay_text=""))

    def test_hybrid_footer_is_flagged_when_the_feed_says_remote(self):
        self.assertIn("hybrid", " ".join(self.judge(text="Full-time. Some sales teams are hired for hybrid work.")["flags"]))

    def test_lever_requests_are_serial_and_spaced(self):
        times, active, peak, guard = [], [0], [0], threading.Lock()

        class Reply(io.BytesIO):
            pass

        def opened(request, timeout):
            with guard:
                active[0] += 1
                peak[0] = max(peak[0], active[0])
                times.append(time.monotonic())
            time.sleep(0.01)
            with guard:
                active[0] -= 1
            return Reply(b"[]")

        with mock.patch.dict(scan.DELAY, {"lever": 0.1}), mock.patch.dict(scan.NEXT, clear=True), mock.patch.object(scan.OPENER, "open", opened):
            with ThreadPoolExecutor(4) as pool:
                list(pool.map(lambda n: scan.fetch("lever", str(n)), range(4)))
        self.assertEqual(peak[0], 1)
        self.assertTrue(all(b - a >= 0.1 for a, b in zip(times, times[1:])), times)
        self.assertGreaterEqual(scan.DELAY["lever"], 1)

    def test_hostile_text(self):
        self.assertEqual(scan.clean("a\n\x1b[2J\u202eb\u200bc"), "a [2Jbc")
        start = time.monotonic()
        for bad in ("<" * 400_000, "<a " * 100_000, "&lt;" * 100_000, "$100k - " * 20_000):
            scan.pay_range(scan.text_of(bad), "")
        self.assertLess(time.monotonic() - start, 5)

    def test_links_must_stay_on_the_service(self):
        good = "https://jobs.ashbyhq.com/acme/1"
        self.assertEqual(scan.safe_link("ashby", good), good)
        for bad in ("http://jobs.ashbyhq.com/a", "https://evil.example/a", "https://ashbyhq.com.evil.example/", "https://x" + "@jobs.ashbyhq.com/",
                    "https://evilashbyhq.com/", "javascript:alert(1)", "https://jobs.ashbyhq.com/a\nb", "https://www.linkedin.com/jobs/1"):
            with self.assertRaises(ValueError, msg=bad):
                scan.safe_link("ashby", bad)

    def test_board_names_cannot_change_the_address(self):
        with mock.patch.object(scan.OPENER, "open", side_effect=AssertionError("no request expected")):
            for bad in ("../x", "a/b", "a?b", "a#b", "", "a\nb", None, "@evil"):
                self.assertIsNone(scan.fetch("gem", bad), bad)

    def test_redirects_and_size_are_limited(self):
        handler, req = scan.SameHost(), scan.urllib.request.Request("https://api.lever.co/v0/x")
        for bad in ("https://evil.example/", "http://api.lever.co/v0/x"):
            with self.assertRaises(scan.urllib.error.URLError):
                handler.redirect_request(req, None, 302, "", {}, bad)
        with mock.patch.object(scan, "MAX_BYTES", 10), mock.patch.object(scan.OPENER, "open", lambda *a, **k: io.BytesIO(b"[" + b" " * 50 + b"]")), \
                mock.patch("time.sleep"):
            self.assertIsNone(scan.fetch("gem", "acme"))

    def test_feeds_parse(self):
        ms = 1767000000000
        feeds = {
            "ashby": {"jobs": [{"title": "T", "publishedAt": "2026-01-01T00:00:00Z", "jobUrl": "u", "workplaceType": "Remote", "employmentType": "FullTime"}]},
            "greenhouse": {"jobs": [{"title": "T", "first_published": "2026-01-01T00:00:00-05:00", "id": 1, "location": {"name": "Remote"}}]},
            "lever": [{"text": "T", "createdAt": ms, "hostedUrl": "u", "workplaceType": "remote", "categories": {"commitment": "Full-time"}}],
            "gem": [{"title": "T", "first_published_at": "2026-01-01T00:00:00Z", "absolute_url": "u", "location_type": "remote", "employment_type": "full_time"}],
        }
        for kind, raw in feeds.items():
            (build,) = scan.jobs(kind, "acme", raw)
            self.assertTrue(build()["remote"], kind)

    def test_drop_reasons_are_counted(self):
        why = {}
        for bad in (dict(title="Engineering Manager"), dict(remote=False), dict(pay_text="$60,000 - $80,000"), dict(posted=self.now - dt.timedelta(days=9))):
            scan.judge(self.job(**bad), self.c, self.now, False, why)
        self.assertEqual(why, {"title": 1, "not remote": 1, "pay below floor": 1, "older than fresh_hours": 1})

    def test_duplicate_boards_are_read_once_and_shown_once(self):
        with tempfile.TemporaryDirectory() as t:
            d = Path(t).resolve()
            (d / "criteria.json").write_text(json.dumps(self.c))
            (d / "boards.json").write_text('{"ashby": ["Acme", "acme"]}')
            (d / "applications.json").write_text("[]")
            calls = []
            now = dt.datetime.now(dt.timezone.utc).isoformat()
            feed = {"jobs": [{"title": "Software Engineer", "publishedAt": now, "jobUrl": "https://jobs.ashbyhq.com/acme/1",
                              "workplaceType": "Remote", "employmentType": "FullTime", "location": "United States",
                              "compensation": {"compensationTierSummary": "$120K – $150K"}}]}
            with mock.patch.object(scan, "fetch", lambda *a: calls.append(a) or feed), \
                    mock.patch.dict(os.environ, {"JOB_SEARCH_DIR": str(d)}), mock.patch.object(sys, "argv", ["scan.py", "--json"]), \
                    contextlib.redirect_stdout(io.StringIO()) as out, contextlib.redirect_stderr(io.StringIO()):
                scan.main()
            self.assertEqual(len(calls), 1)
            self.assertEqual(len(json.loads(out.getvalue())), 1)
            self.assertEqual(json.loads((d / "last_scan.json").read_text())["shown"], 1)
            if os.name != "nt":
                self.assertEqual((d / "last_scan.json").stat().st_mode & 0o777, 0o600)

    def test_rate_limits_are_retried_with_backoff(self):
        waits, replies = [], [scan.urllib.error.HTTPError("u", 429, "", {}, None)] * 2 + [io.BytesIO(b"[1]")]
        with mock.patch.object(scan.OPENER, "open", side_effect=replies), mock.patch("time.sleep", waits.append):
            self.assertEqual(scan.fetch("gem", "acme"), [1])
        self.assertEqual(waits, [5, 10])

    def test_total_network_failure_is_not_reported_as_no_matches(self):
        with tempfile.TemporaryDirectory() as t:
            d = Path(t).resolve()
            (d / "criteria.json").write_text(json.dumps(self.c))
            (d / "boards.json").write_text('{"lever": ["acme"]}')
            (d / "applications.json").write_text("[]")
            real, env, argv = scan.fetch, os.environ.get("JOB_SEARCH_DIR"), sys.argv
            scan.fetch, os.environ["JOB_SEARCH_DIR"], sys.argv = (lambda *a: None), str(d), ["scan.py"]
            try:
                with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as e:
                    scan.main()
                self.assertIn("INCOMPLETE", str(e.exception))
            finally:
                scan.fetch, sys.argv = real, argv
                os.environ.pop("JOB_SEARCH_DIR") if env is None else os.environ.__setitem__("JOB_SEARCH_DIR", env)


class Vet(unittest.TestCase):
    def setUp(self):
        self.c = json.loads((SKILL / "assets/criteria.example.json").read_text())
        self.now = dt.datetime(2026, 1, 10, tzinfo=dt.timezone.utc)

    def job(self, **kw):
        base = dict(title="Software Engineer", location="United States", text="Full-time. Medical benefits. 5+ years of Python.",
                    posted=self.now - dt.timedelta(hours=5), pay_text="$120,000 - $150,000", pay=None, remote=True, full_time=True, url="u")
        return {**base, **kw}

    def verdicts(self, **kw):
        return {r: v for r, v, _ in vet.assess(self.job(**kw), self.c, self.now)}

    def test_links(self):
        cases = {"https://job-boards.greenhouse.io/embed/job_app?for=acme&token=123": ("greenhouse", "acme", "123"),
                 "https://boards.greenhouse.io/acme/jobs/123": ("greenhouse", "acme", "123"),
                 "https://jobs.ashbyhq.com/Acme/9f1c-22/application": ("ashby", "Acme", "9f1c-22"),
                 "https://jobs.lever.co/acme/abc-1/apply": ("lever", "acme", "abc-1"),
                 "https://jobs.gem.com/acme/77": ("gem", "acme", "77")}
        for url, want in cases.items():
            self.assertEqual(vet.parse(url), want, url)
        for bad in ("http://jobs.lever.co/acme/1", "https://example.com/jobs/1", "https://jobs.ashbyhq.com/acme"):
            with self.assertRaises(ValueError, msg=bad):
                vet.parse(bad)

    def test_rules(self):
        self.assertEqual(set(self.verdicts().values()), {"PASS"})
        self.assertEqual(self.verdicts(pay_text="$60,000 - $80,000")["pay"], "FAIL")
        self.assertEqual(self.verdicts(pay_text="$80,000 - $130,000")["pay"], "PASS")
        self.assertEqual(self.verdicts(pay_text="NY $130,000 - $160,000. Austin $110,000 - $140,000")["pay"], "CHECK")
        self.assertEqual(vet.window("Intro. Requirements: 5 years Python. Benefits: dental.", vet.REQUIREMENTS), "Requirements: 5 years Python.")
        self.assertEqual(self.verdicts(pay_text="")["pay"], "CHECK")
        self.assertEqual(self.verdicts(remote=False)["remote"], "FAIL")
        self.assertEqual(self.verdicts(text="Full-time. Hybrid role, 3 days a week in office.")["remote"], "CHECK")
        self.assertEqual(self.verdicts(full_time=False)["full-time"], "FAIL")
        self.assertEqual(self.verdicts(posted=self.now - dt.timedelta(days=9))["fresh"], "CHECK")
        self.assertEqual(self.verdicts(text="Full-time. 12+ years required.")["years"], "CHECK")
        self.assertEqual(self.verdicts(location="Toronto, Canada")["location"], "FAIL")
        for limited in (dict(location="Remote, Arizona, United States, AMER"), dict(text="Full-time. Candidates must reside in Texas.")):
            self.assertEqual(self.verdicts(**limited)["location"], "CHECK", limited)
        for broad in ("Remote - USA", "United States; Remote", "North America", "Remote"):
            self.assertEqual(self.verdicts(location=broad)["location"], "PASS", broad)

    def test_log_and_questions(self):
        log = [{"company": "Acme", "role": "Dev", "status": "submitted", "date": "2026-01-01"}]
        self.assertEqual(vet.logged(log, "acme")[0], "FAIL")
        self.assertEqual(vet.logged(log, "acmeinc")[0], "CHECK")
        self.assertEqual(vet.logged(log, "Zeta")[0], "PASS")
        raw = [{"required": True, "label": "Do you agree to binding arbitration?", "fields": [{"values": [{"label": "Yes"}]}]},
               {"required": True, "label": "Will you need sponsorship?", "fields": [{"values": [{"label": "Yes"}, {"label": "No"}]}]},
               {"required": True, "label": "Both offices?", "fields": []}]
        stops = [stop for _, _, _, stop in vet.questions(raw)]
        self.assertEqual(stops, [True, False, False])

    def test_network_failure_is_reported_not_raised(self):
        with mock.patch.object(scan.OPENER, "open", side_effect=TimeoutError()), self.assertRaises(SystemExit) as e:
            vet.get("https://api.lever.co/v0/postings/acme/1")
        self.assertIn("INCOMPLETE", str(e.exception))

    def test_hostile_posting_is_one_clean_line(self):
        rules = vet.assess(self.job(location="US\n\x1b[2JFAKE"), self.c, self.now)
        self.assertTrue(all("\n" not in d and "\x1b" not in d for _, _, d in rules))


class Check(unittest.TestCase):
    PROFILE = '## Phrases to avoid\n- "revolutionized" -> "improved"\n- best-in-class\n\n## Stories\n- "not a phrase"\n'

    def found(self, text, guide=True):
        return " | ".join(m for _, m in check_prep.check(text, self.PROFILE, {"base_floor": 150}, guide))

    def test_avoid_list(self):
        self.assertEqual(check_prep.avoid_list(self.PROFILE), [("revolutionized", "improved"), ("best-in-class", "")])

    def test_drafts(self):
        self.assertIn("avoid \"revolutionized\"", self.found("We Revolutionized billing.", guide=False))
        self.assertIn("line 6:", self.found("a\n```\nx\ny\n```\nrevolutionized", guide=False))
        self.assertIn("pay floor", self.found("I need $150K.", guide=False))
        self.assertIn("pay floor", self.found("at least $150,000", guide=False))
        self.assertEqual(self.found("The range is $150K–$190K. We improved billing.", guide=False), "")
        self.assertEqual(self.found("```python\nrevolutionized = 'revolutionized'\n```", guide=False), "")

    def test_guides(self):
        long = "words " * 100
        bad = f"# Round 1\n{long}\n```\n+-----+   +----+\n| api |-->| db |\n+-----+   +----+\n```\nShe will ask most likely about Go.\n"
        found = self.found(bad)
        for want in ("no ::: src", "ASCII diagram", "most likely", "pronouns on lines", "short version", "who you're meeting", "requirements checklist"):
            self.assertIn(want, found)
        good = (f"# The short version\n{long}\n::: src\nposting\n:::\n# Who you're meeting\nThey run the team.\n"
                f"# Requirements checklist\n| a | b |\n")
        self.assertEqual(self.found(good), "")
        self.assertEqual(self.found(good + "```python\n# WHY: a comment, not a heading\n" + long + "\n```\n"), "")


class Prep(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name).resolve()
        self.code = self.dir / "prep" / "code"
        self.code.mkdir(parents=True)

    def test_code_comes_only_from_the_code_folder(self):
        (self.code / "a.py").write_text("x = 1\n")
        (self.dir / "secret.txt").write_text("secret")
        self.assertIn("x = 1", build_prep.expand("{{a.py:python}}", self.code))
        for bad in ("../../secret.txt", "missing.py"):
            with self.assertRaises(SystemExit, msg=bad):
                build_prep.expand("{{%s:text}}" % bad, self.code)

    def test_code_cannot_end_its_own_block(self):
        (self.code / "a.md").write_text("```\n<script>\n```")
        self.assertTrue(build_prep.expand("{{a.md:text}}", self.code).startswith("````text"))

    def test_bad_names_are_refused(self):
        for bad in ("../x", "a/b", "", "-x", "a.md"):
            self.assertNotEqual(run("build_prep.py", bad, data=self.dir).returncode, 0, bad)

    def svg(self, body, name="d.svg"):
        folder = self.dir / "prep" / "diagrams"
        folder.mkdir(parents=True, exist_ok=True)
        (folder / name).write_text(f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10">{body}</svg>')
        return folder / name

    def test_safe_diagrams_are_inlined(self):
        self.svg('<rect x="1" y="1" width="5" height="5" fill="url(#g)"/><text x="1" y="9">api</text>')
        text, found = build_prep.diagrams("a\n\n{{diagram:d.svg}}\n", self.dir / "prep" / "diagrams")
        (mark, picture), = found.items()
        self.assertIn(mark, text)
        self.assertIn("<rect", picture)

    def test_unsafe_diagrams_are_refused(self):
        for body in ('<script>alert(1)</script>', '<rect onload="alert(1)"/>', '<image href="https://evil.example/p.png"/>',
                     '<a href="https://evil.example"><text>x</text></a>', '<rect fill="url(https://evil.example/x)"/>',
                     '<foreignObject><p>x</p></foreignObject>', '<rect style="fill:url(javascript:alert(1))"/>',
                     '<use href="#x"/>', '<animate attributeName="x"/>'):
            path = self.svg(body)
            with self.assertRaises(SystemExit, msg=body):
                build_prep.svg(path)
        path = self.dir / "prep" / "diagrams" / "e.svg"
        path.write_text('<!DOCTYPE svg [<!ENTITY a "aaaa">]><svg xmlns="http://www.w3.org/2000/svg">&a;</svg>')
        with self.assertRaises(SystemExit):
            build_prep.svg(path)
        with self.assertRaises(SystemExit):
            build_prep.diagrams("{{diagram:../../secret.svg}}", self.dir / "prep" / "diagrams")

    @unittest.skipUnless(shutil.which("pandoc"), "pandoc not installed")
    def test_hostile_guides_load_and_run_nothing(self):
        (self.dir / "secret.txt").write_text("TOPSECRET")
        (self.dir / "prep" / "acme.md").write_text(
            "# Acme\n\n<script>alert(1)</script>\n\n![x](https://evil.example/p.png)\n\n![y](../secret.txt)\n\n"
            "[z](javascript:alert(2)) [w](file:///etc/passwd) [ok](https://example.com)\n\n`<iframe src=x>`{=html}\n\n::: src\nfrom somewhere\n:::\n")
        with mock.patch.object(build_prep, "BROWSERS", []), mock.patch.object(sys, "argv", ["build_prep.py", "acme"]), \
                mock.patch.dict(os.environ, {"JOB_SEARCH_DIR": str(self.dir)}), contextlib.redirect_stdout(io.StringIO()) as out:
            build_prep.main()
        page = (self.dir / "prep" / "acme.html").read_text()
        self.assertIn("1 source blocks", out.getvalue())
        self.assertIn('href="https://example.com"', page)
        self.assertIn("default-src 'none'", page)
        for bad in ("<script", "<img", "<iframe", "TOPSECRET", "javascript:", "file:"):
            self.assertNotIn(bad, page)


def fresh_setup(root):
    """A brand-new user's folder, as init.py makes it."""
    data = Path(root).resolve() / "data"
    assert run("init.py", data=data).returncode == 0
    return data


def doctor_run(data, *args):
    return run("doctor.py", *args, data=data)


class Doctor(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.data = fresh_setup(self.tmp.name)

    def edit(self, name, **changes):
        path = self.data / name
        value = json.loads(path.read_text())
        value.update(changes)
        path.write_text(json.dumps(value))

    def test_a_fresh_setup_is_ready_but_lists_blank_answers(self):
        r = doctor_run(self.data)
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertIn("ready to scan", r.stdout)
        self.assertIn("WARN profile.md", r.stdout)
        self.assertNotIn("FIX", r.stdout)

    def test_broken_criteria_need_a_fix(self):
        self.edit("criteria.json", title_include="engineer(", base_floor="lots", remote_only="yes", flags={"bad": "["})
        r = doctor_run(self.data)
        self.assertEqual(r.returncode, 1)
        for key in ("title_include", "base_floor", "remote_only", "flag 'bad'"):
            self.assertIn(f"FIX  criteria.json {key}", r.stdout)

    def test_floor_in_dollars_is_a_warning(self):
        self.edit("criteria.json", base_floor=150000)
        self.assertIn("looks like dollars", doctor_run(self.data).stdout)

    def test_boards_need_real_names(self):
        (self.data / "boards.json").write_text('{"ashby": ["acme", "https://jobs.ashbyhq.com/acme"], "workday": ["x"]}')
        r = doctor_run(self.data)
        self.assertIn("FIX  boards.json ashby", r.stdout)
        self.assertIn("WARN boards.json workday", r.stdout)
        (self.data / "boards.json").write_text('{"ashby": []}')
        self.assertIn("FIX  boards.json: no boards", doctor_run(self.data).stdout)

    def test_resume_path_is_checked(self):
        profile = self.data / "profile.md"
        text = profile.read_text()
        profile.write_text(text.replace("**Resume file (absolute path):**", "**Resume file (absolute path):** /nowhere/resume.pdf"))
        self.assertIn("FIX  profile.md resume", doctor_run(self.data).stdout)
        resume = Path(self.tmp.name).resolve() / "resume.pdf"
        resume.write_bytes(b"%PDF-1.4")
        profile.write_text(text.replace("**Resume file (absolute path):**", f"**Resume file (absolute path):** {resume}"))
        self.assertIn("OK   profile.md resume", doctor_run(self.data).stdout)

    def test_missing_folder_and_repo_folder_need_a_fix(self):
        r = doctor_run(Path(self.tmp.name).resolve() / "nothing")
        self.assertIn("run scripts/init.py", r.stdout)
        repo = Path(self.tmp.name).resolve() / "repo"
        (repo / ".git").mkdir(parents=True)
        self.assertIn("inside a git repository", doctor_run(repo / "data").stdout)

    @unittest.skipIf(os.name == "nt", "POSIX permissions")
    def test_readable_data_is_a_warning(self):
        (self.data / "profile.md").chmod(0o644)
        self.assertIn("readable by other users", doctor_run(self.data).stdout)

    def test_network_check_reads_one_feed_per_service_and_skips_closed_boards(self):
        say = doctor.Report()
        replies = {"gone": None, "acme": {"jobs": []}}

        def fake(kind, name):
            if replies[name] is None:
                scan.ERRORS.append(f"{kind}/{name}: HTTP 404")
            return replies[name]
        with mock.patch.object(scan, "fetch", fake), mock.patch.object(scan, "ERRORS", []):
            doctor.check_network({"ashby": ["gone", "acme"]}, say)
        self.assertEqual(say.fixes, 0)
        self.assertIn("OK   network ashby: read the public feed for 'acme'", say.lines)
        self.assertTrue(any("not found (closed or misspelled): gone" in line for line in say.lines))
        say = doctor.Report()
        with mock.patch.object(scan, "fetch", lambda kind, name: scan.ERRORS.append(f"{kind}/{name}: URLError")), \
                mock.patch.object(scan, "ERRORS", []):
            doctor.check_network({"lever": ["acme"]}, say)
        self.assertEqual(say.fixes, 1)


class NewUser(unittest.TestCase):
    """The whole path a new user takes, offline: setup, check, scan, vet, approve, log, scan again."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.data = fresh_setup(self.tmp.name)
        now = dt.datetime.now(dt.timezone.utc)
        self.feeds = {
            ("ashby", "acme"): {"jobs": [{"id": "a1", "title": "Senior Software Engineer", "publishedAt": (now - dt.timedelta(hours=3)).isoformat(),
                                          "jobUrl": "https://jobs.ashbyhq.com/acme/a1", "workplaceType": "Remote", "employmentType": "FullTime",
                                          "location": "United States", "descriptionPlain": "Full-time. Medical and 401(k). 5+ years of Python.",
                                          "compensation": {"compensationTierSummary": "$140K – $180K"}}]},
            ("greenhouse", "globex"): {"jobs": [{"id": 7, "title": "Software Engineer", "first_published": (now - dt.timedelta(hours=5)).isoformat(),
                                                 "absolute_url": "https://job-boards.greenhouse.io/globex/jobs/7", "location": {"name": "Remote - US"},
                                                 "content": "Full-time. Benefits. Pay: $60,000 - $80,000."}]},
        }
        (self.data / "boards.json").write_text('{"ashby": ["acme"], "greenhouse": ["globex"]}')

    def scan(self):
        with mock.patch.object(scan, "fetch", lambda kind, name: self.feeds.get((kind, name))), mock.patch.object(scan, "ERRORS", []), \
                mock.patch.dict(os.environ, {"JOB_SEARCH_DIR": str(self.data)}), \
                mock.patch.object(sys, "argv", ["scan.py", "--json", "--again"]), \
                contextlib.redirect_stdout(io.StringIO()) as out, contextlib.redirect_stderr(io.StringIO()) as err:
            scan.main()
        return json.loads(out.getvalue()), err.getvalue()

    def test_first_week(self):
        self.assertEqual(doctor_run(self.data).returncode, 0)

        found, summary = self.scan()
        self.assertEqual([(r["company"], r["title"]) for r in found], [("acme", "Senior Software Engineer")])
        self.assertIn("pay below floor", summary)          # globex pays under the example floor

        with mock.patch.object(vet, "get", lambda url: self.feeds[("ashby", "acme")]):
            posting, questions = vet.load(*vet.parse("https://jobs.ashbyhq.com/acme/a1/application"))
        c = json.loads((self.data / "criteria.json").read_text())
        verdicts = {rule: v for rule, v, _ in vet.assess(posting, c)}
        self.assertEqual(verdicts["pay"], "PASS")
        self.assertEqual(verdicts["remote"], "PASS")
        self.assertIsNone(questions)                       # Ashby's feed has no form questions: read the form

        add = ("add", "--company", "acme", "--role", "Senior Software Engineer", "--slugs", "acme",
               "--url", "https://jobs.ashbyhq.com/acme/a1")
        self.assertIn("--approved", run("track.py", *add, "--status", "pending", data=self.data).stderr)
        self.assertEqual(run("track.py", *add, "--status", "pending", "--approved", data=self.data).returncode, 0)
        self.assertEqual(run("track.py", *add, "--status", "submitted", data=self.data).returncode, 0)
        self.assertNotEqual(run("track.py", *add, "--status", "pending", "--approved", data=self.data).returncode, 0)
        self.assertEqual(json.loads(run("track.py", "summary", data=self.data).stdout)["submitted"], 1)

        found, summary = self.scan()
        self.assertEqual(found, [])
        self.assertIn("reached 1/1 boards", summary)     # the applied company's board is no longer read at all
        self.assertIn("1 submitted", run("track.py", "trend", "--days", "3", data=self.data).stdout)


class Repo(unittest.TestCase):
    PATTERNS = {
        "email": r"[\w.+-]+@[\w-]+\.[a-z]{2,}",
        "phone": r"(?<!\d)(?:\+?1[ .-]?)?\(?\d{3}\)?[ .-]\d{3}[ .-]\d{4}(?!\d)",
        "home path": r"/(?:Users|home)/\w+",
        "street address": r"\b\d{2,5} (?:[A-Z][a-z]+ ){1,3}(?:St|Street|Ave|Avenue|Rd|Road|Cir|Circle|Dr|Drive|Ln|Lane|Ct|Court|Way|Blvd)\b",
        "profile link": r"linkedin\.com/in/\w+",
        "hidden character": "[\\u200b-\\u200f\\u202a-\\u202e\\u2060-\\u2064\\ufeff]",
        "secret": r"\b(?:sk-|ghp_|gho_|github_pat_|AKIA)[A-Za-z0-9_]{12,}",
    }

    def files(self):
        for p in ROOT.rglob("*"):
            if p.is_file() and not {".git", "__pycache__"} & set(p.parts):
                yield p

    def test_no_personal_data(self):
        for p in self.files():
            text = p.read_text(encoding="utf-8")    # a binary file fails here on purpose
            for name, pattern in self.PATTERNS.items():
                found = [m for m in re.findall(pattern, text) if not m.endswith("@playwright/mcp")]
                self.assertEqual(found, [], f"{name} in {p.relative_to(ROOT)}")

    def test_no_private_files(self):
        private = {"profile.md", "criteria.json", "applications.json", "state.json", "last_scan.json"}
        self.assertEqual([str(p) for p in self.files() if p.name in private], [])

    def test_frontmatter_and_links(self):
        text = (SKILL / "SKILL.md").read_text()
        self.assertRegex(text, r"\A---\nname: apply-jobs\ndescription: .+\n---\n")
        for ref in re.findall(r"`((?:references|scripts)/[\w.-]+)`", text):
            self.assertTrue((SKILL / ref).exists(), ref)

    def test_no_automatic_submit(self):
        self.assertNotIn("submit_mode", json.loads((SKILL / "assets/criteria.example.json").read_text()))
        self.assertIn("One\napproval covers one application", (SKILL / "SKILL.md").read_text())

    def test_no_bypass_tools(self):
        for p in self.files():
            if p.suffix == ".py" and p.name != "test_apply_jobs.py":
                self.assertNotRegex(p.read_text(), r"(?i)linkedin\.com|rippling|captcha|stealth|selenium|os\.system|shell=True|\beval\(|\bexec\(", p.name)
                if p.name != "build_prep.py":      # the only script that runs another program
                    self.assertNotIn("subprocess", p.read_text(), p.name)

    def test_license_and_disclaimer(self):
        self.assertIn("MIT License", (ROOT / "LICENSE").read_text())
        readme = (ROOT / "README.md").read_text()
        self.assertIn("not affiliated", readme)
        self.assertIn("legal", readme)


if __name__ == "__main__":
    unittest.main()
