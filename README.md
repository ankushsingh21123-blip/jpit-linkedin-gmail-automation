# C2C Recruitment & Outreach Automation

Command-line pipeline that automates cold outreach to recruiters on LinkedIn
for Corp-to-Corp (C2C) contract roles in the United States. Built for the
JP IT Staffing hiring task ("API CTC Assessment") from the 11-page spec
`C2C_project_documentation.pdf` (Recruitment and Outreach Automation
System — Technical Specifications & System Architecture Blueprint).

It scrapes last-24-hour LinkedIn recruiter posts, filters them strictly,
tailors the candidate's resume to each job description, sends personalised
outreach emails via Gmail SMTP, sends threaded follow-ups, syncs replies
via IMAP, and exports an analytics dashboard.

## ⚠️ Read this first — LinkedIn risk warning

**Automating LinkedIn logins and scraping violates LinkedIn's Terms of
Service and can get the account restricted or banned.** This code logs in
with a saved browser session and scrapes search results, which is exactly
what LinkedIn's automation detection looks for.

Ankush: **your LinkedIn account is already under identity verification
(case 261028-007490, account restricted)**. Running the LinkedIn part
against your real account risks a further restriction or a ban. Run it
only if you accept that risk. Safer options:

- Run everything except the scrape (`--demo`, dry-run sends, follow-ups,
  reply sync, analytics) — those need no LinkedIn access at all.
- Use the pipeline on manually collected posts instead: put post text +
  links into `data/sample_posts.json` format and run the filter/send flow.
- Use a separate LinkedIn account you can afford to lose (still against
  the terms, but it is not your main account).

Nothing in this repo logs in to anything by itself. The LinkedIn login
step opens a normal browser window and **you** type the password.

## What each module does

| File | Role (spec section) |
|---|---|
| `main.py` | CLI entry point: interactive menu + `--demo`, `--scrape`, `--send`, `--followups`, `--replies`, `--report` |
| `client_config.py` | Candidate profiles, search roles, exclusion lists, USA/bench/domain filters, 60+ JD keywords |
| `linkedin_login.py` | Headful manual login once; saves cookies to `session.json` (spec 7.1) |
| `linkedin_scraper.py` | Playwright scraper (last 24h, US geo, 6 scrolls, three-dots link copy) + pure filter functions + keyword match score (spec 5.1) |
| `resume_customizer.py` | Extracts resume sections, rewrites them per JD (Gemini → Groq → OpenRouter, else rule-based), style-preserving .docx rewrite, PDF conversion (spec 5.3) |
| `gmail_sender.py` | Personalised emails, JD-keyword hook, editable templates (templates/*.txt), Gmail API OAuth or SMTP, dedupe, 3s delay (spec 5.2) |
| `gmail_oauth.py` | Gmail API OAuth 2.0: consent flow (`--auth`), token refresh, API send (new 25 Nov) |
| `runlog.py` | Per-run logs: logs/<timestamp>/run.json + recruiters.csv (new 25 Nov) |
| `followup_sender.py` | Follow-ups due after 7 days, threaded with `In-Reply-To` / `References` (spec 5.4) |
| `imap_reply_detector.py` | Gmail IMAP reply sync, marks `replied = 1` (spec 5.5) |
| `analytics.py` | Stats + dark-themed `analytics_report.html` |
| `store.py` | CSV database helpers (headers are auto-created and migrated, spec 4) |

Data files: `recruiters.csv` (spec 4.1), `email_sent_history.csv`
(spec 4.2), `data/sample_posts.json`, `data/sample_inbox.json`,
`data/sample_resume.docx` (a small sample shaped like Ankush's resume).

## New in the 25 Nov pass (beyond the spec)

- **Editable email templates** — `templates/outreach.txt` and
  `templates/followup.txt`. Edit the wording without touching code; the
  pipeline falls back to the built-in text if a file is missing.
- **Keyword match score** — every accepted recruiter gets a 0–100
  `match_score` (10 points per distinct JD technology found in the
  post). Set `MIN_MATCH_SCORE` in `.env` to reject low-scoring posts
  (default 0 = off).
- **Per-run logs** — every `--demo` / `--scrape` run writes
  `logs/<YYYYMMDD-HHMMSS>/run.json` (counts, accepted/rejected with
  reasons, send results) plus a `recruiters.csv` export of just that
  run's recruiters.
- **Gmail API OAuth** — live sends can go through the Gmail API
  (`python gmail_oauth.py --auth` once, then `--transport oauth`)
  instead of SMTP. `auto` (default) uses OAuth when `token.json`
  exists, else SMTP. Follow-ups still use SMTP.
- **Demo is self-seeding** — on a fresh clone the demo seeds one sent
  row dated 7 days ago, so the due-follow-up step always shows 1.
- **No LinkedIn password anywhere** — `.env.example` no longer lists
  LINKEDIN_EMAIL / LINKEDIN_PASSWORD (nothing in the code ever used
  them); login is manual-browser only.

## How to run locally

```bash
# 1. Install dependencies (Python 3.10+)
pip install -r requirements.txt
playwright install chromium

# 2. Configure credentials (never commit .env)
cp .env.example .env
# Edit .env: GMAIL_EMAIL + GMAIL_APP_PASSWORD (an App Password, NOT your
# normal Gmail password: Google Account > Security > 2-Step Verification
# > App passwords), GEMINI_API_KEY (optional).
# For Gmail API OAuth instead of SMTP (recommended for live sends):
#   - create a Desktop-app OAuth client (Gmail API enabled) and save it
#     as client_secret.json, then run: python gmail_oauth.py --auth

# 3. Put your real resume here (the demo uses data/sample_resume.docx)
#    clients/jordan_resume.docx

# 4. Verify everything works without touching LinkedIn or Gmail:
python -m unittest discover -s tests -v
python main.py --demo

# 5. First-time LinkedIn login (opens a browser; YOU log in manually):
python linkedin_login.py

# 6. Scrape + dry-run send (nothing is sent):
python main.py --scrape
python main.py --send --dry-run

# 7. Live send (asks you to type SEND first):
python main.py --send --live
# With Gmail API OAuth (after the OAuth setup in step 2):
python main.py --send --live --transport oauth
```

Other commands: `python main.py --followups`, `python main.py --replies`,
`python main.py --report`. Run `python main.py` with no arguments for the
interactive menu.

Re-running `--demo`: the demo writes to `recruiters.csv` /
`email_sent_history.csv`, so a second run finds the same recruiters
already there (dedupe). To run it fresh, delete both CSVs first -- they
are recreated with headers automatically.

## What Ankush must supply himself

- **LinkedIn login** — typed by hand into the browser window opened
  by `linkedin_login.py`. No LinkedIn password is stored anywhere.
- **Gmail sending (pick one)** — either an App Password in `.env` as
  `GMAIL_APP_PASSWORD` (SMTP path), or a Gmail API OAuth authorisation:
  create a Desktop-app OAuth client, save `client_secret.json`, run
  `python gmail_oauth.py --auth` and complete Google's consent screen
  once (tokens go to git-ignored `token.json`).
- **His resume** — `clients/jordan_resume.docx` (the real resume v16).
  The demo ships `data/sample_resume.docx`, a small sample.
- **Gemini API key** (optional) — without it, the customizer uses the
  rule-based fallback, which weaves the JD's top technologies into the
  summary and skills without inventing any experience.

## How to submit the JP IT assignment

The hiring task is submitted as a **video of the project** (per the
Google Form), not as code. What he must do himself:

1. Record a video walking through the project: show the code, run
   `python main.py --demo`, explain each module in his own words and
   show the outputs (recruiters found, tailored resume, dry-run emails,
   follow-up, reply sync, analytics report).
2. Upload the video to Google Drive.
3. Email the Drive link with his details (name, email id, contact
   number) to **hiring.associate@jpitstaffing.com**.
4. Also join the team hiring group from the form link, and fill in the
   form itself (first question: name, contact no, email id).

Deadline: 25 November 2026 (the form also says "tomorrow at 7:00 PM" --
treat 25 Nov as the working deadline). Working hours if selected:
7:00 PM – 12:00 AM, Monday–Friday, remote, 3 months.

## Verification (done 25 Nov 2026, this machine)

- `python -m unittest discover -s tests -v` — **44/44 pass** (22 original
  + 22 new: editable templates + fallback, keyword match score +
  min-score rejection, run-log write/export, Gmail OAuth URL/token/
  refresh/send with mocked network, OAuth transport selection, demo
  history seeding). Covers the search query format, email regex,
  USA/bench/domain filters, CSV schema migration, dedupe, hook building,
  follow-up eligibility, reply matching, resume section extraction, and
  analytics counts.
- `python main.py --demo` (fresh-clone simulation: runtime CSVs deleted
  first) — full dry-run with 8 sample posts: 3 accepted, 5 rejected
  (bench post, 2× non-USA, domain mismatch, older than 24h); 3 resumes
  individually tailored (rule-based, LibreOffice PDF); 3 dry-run emails
  saved under `scratch/dryrun/`; 1 due follow-up; 1 reply matched;
  analytics printed and `analytics_report.html` exported; new per-run
  log written to `logs/<timestamp>/` (run.json + recruiters.csv with
  match_score). No LinkedIn, Gmail, or real credentials were used or
  contacted.
- `python -m py_compile` on all modules — clean. `python gmail_oauth.py
  --test` — test message builds OK (nothing sent).
- NOT tested live (needs his taps): real LinkedIn login + scrape
  (needs session.json from a manual login), real Gmail send via OAuth
  or SMTP (needs his consent / App Password), real resume file
  (clients/jordan_resume.docx is empty in the repo — drop resume v16 in).
