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
import scan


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
        private = {"profile.md", "criteria.json", "applications.json", "state.json"}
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
