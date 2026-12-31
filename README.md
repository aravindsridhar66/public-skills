# public-skills

Agent skills in the `SKILL.md` format, written for any agent that can read files and run Python. Results depend on the agent and model.

## apply-jobs

Finds jobs that match your criteria, vets the postings, prepares applications on employer sites from answers you saved, and logs every one
so you don't apply twice. **It is designed to submit nothing until you approve that application**; there is no automatic mode.

The agent is told to stop at CAPTCHAs, emailed codes, logins, and forms that bar or screen for automated or AI-prepared applications, and
never to guess an answer. These are instructions to an AI, which can make mistakes or be misled by a page. **Read every answer before you
approve, and keep your agent's own permission prompts on.**

### Install
```sh
git clone https://github.com/aravindsridhar66/public-skills.git
cd public-skills
python3 -I skills/apply-jobs/scripts/init.py      # creates ~/.job-search
```
Read the skill before you install it, and read the changes before you update: it tells your agent what to do. Then make it visible to your agent:
```sh
mkdir -p ~/.claude/skills ~/.agents/skills
ln -s "$PWD/skills/apply-jobs" ~/.claude/skills/apply-jobs    # Claude Code
ln -s "$PWD/skills/apply-jobs" ~/.agents/skills/apply-jobs    # Codex and others that read this folder
```
For anything else (GPT, Qwen, local models), open this folder: `AGENTS.md` points to the skill.
Fill in your own role, pay, location and answers using [the setup guide](skills/apply-jobs/references/setup.md).
Then check it: `python3 -I skills/apply-jobs/scripts/doctor.py --network` lists anything to fix and changes nothing.

### Use
Ask for "new postings", "apply to jobs" or "application status", or paste an employer's job link. Without an agent:
```sh
python3 -I skills/apply-jobs/scripts/scan.py
python3 -I skills/apply-jobs/scripts/vet.py "JOB_URL"        # one posting against your criteria
python3 -I skills/apply-jobs/scripts/track.py trend            # applications per day, and why the last scan left roles out
```
Got an interview? Ask to "prepare for COMPANY". The agent researches it and writes a practice guide, kept in your private folder: a page per round,
answers in your own true stories, who you're meeting, tested code, diagrams, a checklist of every requirement in the posting, and a source or
"my guess" label on every claim. `check_prep.py` catches unsourced sections, ASCII diagrams, your pay floor and phrases you asked it to avoid. Building HTML needs [pandoc](https://pandoc.org), and PDF a Chromium browser. Follow each employer's rules on AI help.

Applying needs a browser tool; see [browser tools](skills/apply-jobs/references/browser.md).

### What it covers
Public posting feeds of Greenhouse, Ashby, Lever and Gem, for the companies in your `boards.json`. The starter list is a sample to edit.
It is not every job site. Rippling is left out because its terms restrict automated access, and Workable because its search API is undocumented.
The feeds are read slowly: at most 3 requests at a time per service, and one per second on Lever. Gem documents its feed as
readable by anyone. Ashby's needs no key, but Ashby documents it for showing your own organization's jobs, so decide whether reading other
companies' jobs suits you. To turn a service off, delete its list from `boards.json`.
Two scans a day is the limit by default. If you run one of these services and want it left out, please open an issue.
Terms change: check them, and each employer's, before you use this. You are responsible for what is sent under your name.

### LinkedIn
Not automated, on purpose. See [Using LinkedIn](skills/apply-jobs/references/linkedin.md).

### Privacy
Your answers and log stay in your private folder, not in this repo. Your agent's model provider sees what the agent reads, and employers
see what you submit. The scanner sends job services only the company names in `boards.json`. Nothing is sent to this project.
Never post `profile.md`, your log or screenshots of a filled form in an issue. Report security problems privately through the repository's
Security tab, not in an issue.

## Disclaimer
An independent project, not affiliated with, endorsed by or sponsored by any job board, applicant tracking system, AI provider or employer
named here; names belong to their owners. Nothing here is legal, career or immigration advice. Notes about a service's terms are the author's
reading when written, may be wrong or out of date, and do not give you permission to use that service. You are responsible for following the
terms that apply to you and for the accuracy of everything submitted under your name. Provided as is, without warranty.

## License
[MIT](LICENSE)

## Tests
```sh
python3 -m unittest discover -s tests
```
They also check for common kinds of personal data, but cannot catch everything.
