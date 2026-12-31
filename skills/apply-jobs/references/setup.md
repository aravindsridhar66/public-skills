# Setup

1. Needs Python 3.9+ and no packages.
2. Optional: set `JOB_SEARCH_DIR` to an absolute private folder outside any repo. The default is `~/.job-search`.
3. Run `python3 -I scripts/init.py`. It creates the files and never overwrites one.
4. Fill in `profile.md`. Blank answers make the agent stop and ask. Add your true stories and any "Phrases to avoid": guides and essays are checked against them.
5. Edit `criteria.json`:
   - `title_include`, `title_exclude`, `location_ok`, `location_exclude`: regular expressions.
   - `location_must_match`: true to require `location_ok`.
   - `base_floor` is in thousands of dollars; `pay_region_hint` picks a state or region tier, such as `California`.
     `pay_region_first` is tried before it, for a narrower tier such as `non[- ]?san francisco`.
   - `remote_only`, `full_time_only`, `allow_unknown_pay`: true or false. Unknown pay is listed with a flag, not assumed to pass.
   - `years_experience`, `keywords`, `flags`: used for ranking and warnings.
   - `fresh_hours`, `max_applicants`, `reposts_count_as_fresh`: the freshness rule.
   - `max_per_run`: how many applications to prepare in one run. You approve each one; there is no automatic mode.
6. Edit `boards.json`: the name in a company's board URL, such as `jobs.lever.co/NAME`, under `greenhouse`, `ashby`, `lever` or `gem`.
7. Log companies you already applied to, so scans skip them: `python3 -I scripts/track.py prior "Acme" "Globex"`.
8. Check the setup: `python3 -I scripts/doctor.py --network`. It changes nothing; fix every FIX line, and read each WARN.
9. Test with `python3 -I scripts/scan.py`, then vet a result: `python3 -I scripts/vet.py "JOB_URL"`.

Your agent's model provider sees whatever the agent reads, including `profile.md`. Leave out anything you would not send it.
Never put passwords, date of birth, government IDs, or bank or card numbers in it.
Sandboxed agents need network access, and write access to the data folder.
