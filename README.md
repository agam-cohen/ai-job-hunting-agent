# AI Job-Hunting Agent

A local agent that checks the career sites of 30+ Israeli tech and defense companies every morning. It keeps only **new** student, junior and new-grad openings, scores each one against your CV, and for the strong matches prepares:

- a **one-page tailored CV** (Markdown, DOCX and PDF) using Google's XYZ formula,
- a **recruiter note** ready to paste,
- **LinkedIn search links** (recruiters, team members, alumni) with a connection request and a follow-up draft.

It then emails you a single **review digest** (and an optional WhatsApp summary). **It never applies or messages anyone on your behalf.** You review and decide.

```mermaid
flowchart LR
    A[companies.yaml<br/>30+ sources] --> B[Scrapers<br/>Workday · Greenhouse · Comeet<br/>Amazon · Microsoft · Elbit · ...]
    B --> C[(SQLite<br/>dedupe + status)]
    C --> D[Prefilter<br/>title · seniority · location]
    D --> E[Matching<br/>skills · requirements · LLM]
    E -->|score ≥ 75| F[Tailoring<br/>XYZ CV + truth-guard]
    F --> G[Outreach<br/>recruiter note · LinkedIn drafts]
    G --> H[Digest<br/>Email · WhatsApp]
```

---

## What makes it different

| Feature | How it works |
|---|---|
| **Official data sources first** | Uses the same public JSON endpoints the career sites use (Workday CXS, Greenhouse Job Board API, Comeet, Amazon/Microsoft search APIs, Elbit's job feed). HTML parsing is only a fallback. |
| **Realistic matching for students** | The score is capped when a job requires 2+ years of experience, an M.Sc., more remaining semesters than you have, or a later graduation year. A "Junior" title alone isn't enough. |
| **Truthfulness guard** | The tailored CV only reorders and rephrases your `master_cv.md`. Any rewritten bullet that adds a number or tool not present in the master CV is rejected, and the original is kept. |
| **One page, readable** | The PDF is re-rendered until it fits one page by dropping the least relevant bullets. Font size is never reduced. |
| **Works offline** | Without an API key it uses a deterministic keyword and requirements scorer. With `ANTHROPIC_API_KEY`, an LLM blends in a full-text fit assessment and XYZ rewrites. |
| **Safe by design** | No auto-apply, no LinkedIn scraping or messaging (it builds search URLs and drafts only), no bypassing of bot protection, and secrets stay in `.env`. |
| **Status tracker** | `New → Prepared → Applied → Interview → Offer / Rejected`, with follow-up reminders for applications older than 7 days. |

---

## Sources (Dec 2026)

| Type | Companies |
|---|---|
| Workday API | NVIDIA, Intel, Salesforce, CrowdStrike |
| Greenhouse API | Wiz, Forter, Island, Rubrik, AppsFlyer, NICE, Riskified, Similarweb, Cato Networks, Payoneer, Fireblocks, ... |
| Comeet | Cyera, Silverfort, Coralogix, AI21 Labs, Explorium |
| Dedicated APIs | Amazon / AWS, Microsoft, Elbit Systems, monday.com |
| HTML (best effort) | Apple, Google, Palo Alto Networks, Noma Security, Qodo |

Adding a company usually takes 3 lines in `config/companies.yaml`. Run `python -m jobagent check-scrapers --company "<name>" --details` to test it.

---

## Project structure

```
config/
  profile.example.json     skills (with weights), target roles, locations, prefilter rules
  master_cv.example.md     your CV: the single source of truth for tailoring
  companies.yaml           career sources
  settings.yaml            threshold, page limits, digest options
jobagent/
  scrapers/                workday.py, ats_apis.py, aggregators.py, custom.py, html_links.py
  filters.py               title / seniority / location prefilter
  matching.py              offline scorer + requirement parsing + optional LLM scorer
  cv.py                    master-CV parser, XYZ tailoring, truth-guard, MD/DOCX/PDF rendering
  outreach.py              recruiter note, LinkedIn links and drafts
  notify/                  digest builder (HTML/text/WhatsApp), SMTP + CallMeBot/Twilio senders
  pipeline.py              the daily run
  db.py                    SQLite schema: jobs, status_history, runs
  cli.py                   command line
templates/digest.html.j2   email template
scripts/                   install.ps1, run_daily.bat, setup_task.ps1, remove_task.ps1 (Windows)
tests/test_offline.py      end-to-end test with fixture API responses (no network)
```

---

## Setup (Windows)

```powershell
git clone https://github.com/agam-cohen/ai-job-hunting-agent.git
cd ai-job-hunting-agent
powershell -ExecutionPolicy Bypass -File scripts\install.ps1   # creates .venv, installs packages, creates .env

copy config\profile.example.json config\profile.json           # your details and skills
copy config\master_cv.example.md config\master_cv.md           # your real CV, in the documented format
notepad .env                                                   # Gmail App Password, optional API keys
```

| `.env` key | Needed for |
|---|---|
| `SMTP_USER`, `SMTP_APP_PASSWORD`, `EMAIL_TO` | Email digest (Gmail requires 2-Step Verification and an [App Password](https://myaccount.google.com/apppasswords)) |
| `ANTHROPIC_API_KEY` *(optional)* | LLM scoring and XYZ rewriting |
| `WHATSAPP_PROVIDER`, `CALLMEBOT_*` or `TWILIO_*` *(optional)* | WhatsApp summary |

Then:

```powershell
.\.venv\Scripts\python.exe -m jobagent test-email
.\.venv\Scripts\python.exe -m jobagent check-scrapers
.\.venv\Scripts\python.exe -m jobagent run --no-notify        # first run, writes output\digests\*.html
powershell -ExecutionPolicy Bypass -File scripts\setup_task.ps1   # daily at 08:30 (Task Scheduler)
```

The scheduled task runs while you're signed in. If the PC was asleep at 08:30, it runs as soon as it wakes.

---

## Daily use

```powershell
$py = ".\.venv\Scripts\python.exe"
& $py -m jobagent list --status Prepared
& $py -m jobagent show <job_id>                 # why you fit, gaps, recruiter note, LinkedIn drafts
& $py -m jobagent set-status <job_id> Applied
& $py -m jobagent stats
& $py -m jobagent rescore                       # re-score after editing your profile or CV
```

---

## How scoring works

1. **Prefilter (title):** drops senior, staff, lead and manager titles, off-target fields (RTL/ASIC, finance, sales, ...) and excluded locations. A job listed in several cities is kept if any of them is allowed.
2. **Offline score (0–100):** weighted overlap between the job text and your skills, minus missing "gap" skills, plus role fit (student, intern, junior, new grad) and domain fit.
3. **Hard requirement caps:** the score is capped when the job requires
   - 2+ years of experience (only mandatory lines count, so "advantage" lines are ignored),
   - an M.Sc. or Ph.D.,
   - more studies remaining than you have (for example "2 years left" or "4 semesters remaining"; English and Hebrew are both parsed),
   - a later graduation year (for example "graduating 2028 or later").
4. **LLM (optional):** the full job description and CV are scored for realistic interview chance and blended 80/20 with the offline score.

Jobs at or above `matching.threshold` (default 75) get the full application pack.

---

## Tests

```powershell
.\.venv\Scripts\python.exe tests\test_offline.py
```

This runs the whole pipeline against fixture Workday and Greenhouse responses. It checks deduplication, filtering, scoring caps, CV rendering and the truth-guard.

---

## Tech stack

Python 3.9+, requests, BeautifulSoup/lxml, SQLite, Jinja2, python-docx, ReportLab, PyYAML. Windows Task Scheduler. Optional: Anthropic API, CallMeBot or Twilio.

## Responsible use

This tool reads publicly listed job postings at a polite rate (1 request per second). It doesn't log in anywhere, doesn't get around bot protection (sources that block automated access are simply turned off), and doesn't send applications or messages. Always review the generated material before you use it.

## Author

**Agam Cohen**, B.Sc. Data Engineering student at Ben-Gurion University of the Negev.
