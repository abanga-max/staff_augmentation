# AI Staff Augmentation

AI-powered, JD-based candidate identification.

A Flask web app where Admins and Talent Acquisition (TA) specialists keep an internal candidate database,
paste a job description, and get a ranked list of matching candidates from the internal database and from
external sources. Everything found is saved for later use.

## Quick start (Windows / PowerShell)

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
copy .env.example .env        # optional: set ADMIN_PASSWORD, SECRET_KEY
.\.venv\Scripts\python.exe run.py
```

Open http://127.0.0.1:5000. On first start an admin account is created. If `ADMIN_PASSWORD` is not set in
`.env`, a random password is printed in the console; change it after logging in.

The dashboard and sidebar include **Resume Converter**. Set `OPENAI_API_KEY` in `.env` to enable it. Users
must confirm before resume text is sent to OpenAI; uploaded files are processed temporarily and are not added
to the candidate database. It accepts text-based PDF and DOCX files up to 20 MB.

## Candidate pipeline and email

Every candidate is labelled **Internal** (green, our employees) or **External** (blue, everyone else) on the
candidate list and profile, JD match lists, Applications, the dashboard and the manager view. Candidates with an
address on a domain in `INTERNAL_EMAIL_DOMAINS` are always internal; a recruiter can also tick **Internal
employee** on any profile. The label is separate from the source (where the profile came from), which is kept.
The default internal domains are `cryptoinfoline.com` and `vcloudify.com`.

### Internal bench

Internal employees who are free to take a new role are marked **On bench** (yellow label), from their profile
or the candidate form. Each JD page shows an **Internal bench** panel listing bench employees by fit; **Assign
directly** sets the JD stage to *Assigned*, the employee's status to *Assigned* and takes them off the bench.
Internal employees are never AI-screened, never sent an interview and never sent stage emails; those actions
are only offered for external candidates. Use **Put on bench** on the profile when an assignment ends.

### Applications

**Applications** in the sidebar lists every candidate on every job: careers-page applicants first (newest
first), then candidates found by a JD search or added by TA. Tabs switch between *All candidates*, *Applied via
careers page* and *Found by search / added*; filter by job, stage, name/skill and internal/external. Each row
has the same **Quick actions** as the JD page (stage + email preview, interview, assign directly for internal
employees, Resume Converter); after an action you come back to Applications with your filters kept. The sidebar
badge counts applications still at the *Applied* stage.

When the AI interviews are on, the sidebar also has **Interview pipeline** (`/interviews/applications`): every
candidate in any job's pipeline, from the careers page or a candidate search, with their interview, score,
invitation and rounds.

### CIFL resumes on candidate profiles

From a candidate's profile (or the JD **Quick actions → Resume Converter**), a PDF or DOCX resume can be
converted to the CIFL format and saved on the profile, replacing any earlier one. It can be downloaded from
the profile and from Applications.
JD search results are saved and deduplicated in the candidate database. Bulk resume parsing continues to use
the AI-reading option configured under **Admin → AI Matching**, with the built-in parser as fallback.

On a JD's match list, **Quick actions** can open the saved resume in Resume Converter, update a selected JD
stage, or create an interview invitation (external candidates), or assign the candidate directly (internal). Stage and interview actions show an editable email preview. A
successful email send updates that match's stage; cancelling or a delivery failure leaves the stage unchanged.
Resume Converter does not email the candidate. Interview invitations require the interview service to be
configured and running.

### Candidate email templates

Each status has its own email: Screening, Shortlisted, Interview invitation, Offer, Hired, Not selected and On
hold. The defaults are text files in `app/templates/emails/status/` (first line `Subject: ...`, a blank line,
then the message). Administrators can change any of them under **Administration → Email Templates**, with a live
preview and a list of placeholders (`{{ first_name }}`, `{{ job_title }}`, `{{ company }}`,
`{{ interview_link }}` …); **Reset to default** returns to the file. The chosen template fills the email preview,
where TA can still edit that one email before sending. `MAIL_SIGNATURE` in `.env` sets the signature
(`{{ sender_name }}`). Edited templates are rendered in a sandbox, and a template that stops working falls back
to the default text so emails never fail because of it.

Set `MAIL_SERVER`, `MAIL_PORT`, `MAIL_USERNAME`, `MAIL_PASSWORD`, and `MAIL_DEFAULT_SENDER` in `.env` to
configure SMTP. Use `MAIL_USE_TLS=true` for STARTTLS, or `MAIL_USE_SSL=true` for implicit TLS (not both).
Keep mail credentials private and restart the app after changing `.env`.

Run the tests: `.\.venv\Scripts\python.exe -m unittest discover tests -v`

## Roles

| Feature | TA | Manager | Admin |
|---|---|---|---|
| Dashboard, JDs, run candidate searches, pipeline stages | ✅ | ❌ | ✅ |
| Add / edit / bulk-import internal candidates, export CSV | ✅ | ❌ | ✅ |
| Delete candidates and JDs | ❌ | ❌ | ✅ |
| Create / edit / deactivate / delete user accounts | ❌ | ❌ | ✅ |
| Configure candidate sources and API keys | ❌ | ❌ | ✅ |
| Audit log | ❌ | ❌ | ✅ |
| Candidate hiring status, selection stages, AI feedback and interview reports (read-only) | ✅ | ✅ | ✅ |

Admins can also create **Manager** accounts. Managers can only view candidate hiring statuses, per-job
selection stages, AI assessments and interview reports; they cannot view candidate profiles or contact
details, edit pipeline data, or access administration.

New modules: add a blueprint under `app/routes/` and protect admin-only routes with `@admin_required`.

## How matching works

`app/services/matching.py` gives every candidate a score from 0 to 100, with a breakdown you can see:
required skills 45 (55 when the JD lists no preferred skills), preferred skills 10, experience fit 15,
title similarity 10, location 5, and JD text similarity 15. Skills are normalised through a dictionary of
aliases (`app/services/skills.py`, e.g. *ReactJS* becomes *React*, *k8s* becomes *Kubernetes*); extend it
for your domains. Matches scoring at least `MIN_MATCH_SCORE` (default 30) are saved per JD with a pipeline
stage.

## AI matching

Set it up under **Admin → AI Matching**: pick a provider, paste its API key, click **Load models**, choose a
model, tick *Use for AI matching* and *Enable*, then **Save** and **Test connection**. Code:
`app/services/ai.py` (prompts, scoring) and `app/services/ai_providers.py` (providers).

| Provider | Cost | Notes |
|---|---|---|
| Anthropic Claude (default) | Paid | Official SDK; default model Claude Opus 5.5; auto-fallback if a request is declined |
| OpenAI (ChatGPT models) | Paid | ChatGPT Plus doesn't include API credit |
| Google Gemini | Free tier + paid | Free tier may use inputs to improve Google products |
| Groq | Free tier + paid | Fast open models |
| OpenRouter | Some free models | Free models may log prompts |
| Mistral | Free tier + paid | |
| DeepSeek | Paid (low cost) | Servers in China |
| Ollama | Free, local | Nothing leaves your PC; needs a decent machine |

- **Analyse JD:** extracts must-have and nice-to-have skills, the experience range, similar titles and
  keywords. A recruiter reviews them and clicks *Apply*.
- **AI evaluation:** after the free rule-based ranking, the AI scores the top N candidates (default 25) from
  0 to 100, with a verdict, summary, strengths, gaps and two screening questions. Results are saved and reused.
- **Privacy:** candidate names, emails, phone numbers and links are removed, including from resume text,
  before anything is sent. Other resume text and job-relevant fields are sent to the chosen provider (except
  Ollama). Resumes longer than the configured limit (12,000 characters by default) are shortened.

## Resume upload

**Candidates → Add candidate → Create from resume:** upload a resume, check the filled-in form (filled fields
are highlighted), then save. If the email or phone matches an existing candidate, you get a warning.
**Bulk Import** accepts many files or a **ZIP** of resumes; the **careers page** apply form uses the same reader.

- **Formats:** PDF, DOCX (including headers and text boxes), old DOC (best effort), ODT, RTF, TXT, HTML, and
  JPG/PNG/WEBP photos.
- **Fields read:** name, email, phone, location, current title and company, total experience (stated, or
  worked out from work-history dates), skills, highest education, notice period, current and expected CTC,
  LinkedIn, GitHub or portfolio link, and a summary.
- **Built-in reader** (`app/services/resume_parser.py`) works offline. **AI reading** (Admin → AI Matching →
  *Use AI to read uploaded resumes*) improves titles, companies and summaries on unusual layouts; emails, phone
  numbers and links are removed before sending. *Also read scanned PDFs and photos* sends page images to a
  vision-capable model. Code: `app/services/resume_intake.py`.

## Posting jobs

On a JD, click **Post job**:
1. **Careers page (free):** publish the job at `/careers/<id>`. People apply with their resume and land in the
   JD's match list as *Applied*. The page carries Google for Jobs (schema.org `JobPosting`) data. Set
   `PUBLIC_BASE_URL` in `.env` once the app is online so shared links work.
2. **Job ad text:** ready to paste into any portal, with share buttons for LinkedIn, WhatsApp, X, Facebook and email.
3. **Portals:** Naukri, LinkedIn, Indeed, foundit, Shine, apna, Instahyre, Cutshort, Hirist, Wellfound, Dice and
   Glassdoor. *Open portal*, paste, then track the status and listing link. Automatic posting needs each portal's
   enterprise or ATS-partner API access; once you have it, it can be connected in `app/services/job_portals.py`.

## Candidate sources

| Source | Status | Access |
|---|---|---|
| Internal DB, manual entry, resume upload | ✅ built in | none |
| Bulk import (CSV + many resumes, tagged by portal) | ✅ built in | exports from Naukri/LinkedIn/Indeed/Dice etc. under your licence |
| GitHub | ✅ live, on by default | free (optional token) |
| People Data Labs | ✅ live | self-serve API key |
| Apollo.io | ✅ live | paid plan with API |
| Google X-Ray via SerpApi | ✅ live | SerpApi key |
| Naukri Resdex, LinkedIn Recruiter, Indeed, Dice, foundit, Monster, Shine, Instahyre, Hirist, Wellfound | listed, not integrated | enterprise contract or ATS partnership |
| Coresignal, hireEZ, SeekOut, ContactOut, Lusha | listed, can be integrated next | paid APIs |

To add a connector, subclass `SourceConnector` in `app/services/sources/connectors.py`, implement
`search()` so it returns candidate dicts, and register it in `sources/__init__.py`.

## Project layout

```
app/
  __init__.py          app factory, first-admin bootstrap, CLI (flask --app run create-admin)
  models.py            User, Candidate, JobDescription, MatchResult, SearchRun, SourceConfig, AuditLog
  routes/              auth, main (dashboard), admin, candidates, jobs
  services/            skills, resume_parser, matching, search, sources/
  templates/, static/
instance/              SQLite DB, uploaded resumes, secret key (not for version control)
```

## Before production

- Switch to PostgreSQL (`DATABASE_URL`) and run behind a WSGI server (waitress on Windows, gunicorn on Linux) with HTTPS.
- Set a fixed `SECRET_KEY`. Encrypt the stored API keys or keep them in a secrets manager.
- Move external searches to a background queue (RQ or Celery) once you search many sources.
- Add consent and retention handling for candidate data (India DPDP Act 2023, GDPR for EU candidates).
