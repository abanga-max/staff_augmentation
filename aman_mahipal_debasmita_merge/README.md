# Staff Augmentation: the full system

The work of three interns joined into one system:

- **Mahipal**: the Staff Augmentation app (job descriptions, candidates, matching, applications, careers page).
- **Aman**: the AI Interview Agent and the interview tools inside Mahipal's app.
- **Debasmita**: the candidate portal (candidate accounts, profiles, jobs, applying, application status).

It runs as three small websites that talk to each other:

| Folder | Who uses it | What it does | Port |
|---|---|---|---|
| [staffaug-app/](staffaug-app/) | Admins, Talent Acquisition (TA), managers | Jobs, candidates, matching, applications, AI interviews, interview rounds, emails | 5000 |
| [candidate-portal/](candidate-portal/) | Candidates | Register, profile and resume, see open jobs, apply, track applications, read messages | 5001 |
| [interview-agent/](interview-agent/) | Candidates, from an email link | Writes the interview questions, runs the camera interview, scores it | 8020 |

Candidates never sign in to the admin app, and TA never uses the portal. The two share jobs and applications behind the scenes.

```
 Admin app (5000) ──── jobs ────────────► Candidate portal (5001)
        ▲        ◄──── applications ─────        │
        │        ──── status + emails ──►        │
        │                                        │
        └──── questions, scores, reports ──── Interview agent (8020) ◄── candidate's interview link
```

## How it works, step by step

1. **TA adds a job** in the admin app. With **Show to candidates** ticked (the default) and the status Open, the job shows straight away on the candidate portal and on the careers page.
2. **A candidate registers on the portal**, fills in a profile, uploads a resume and applies. They appear in the admin app under **Applications** and on the job's page, already scored against the job.
3. **TA screens them.** The quick actions (Screening, Shortlisted, Offered, Hired, Rejected, On Hold) show the email first and then send it. Each email also appears on the portal under **My Applications → Messages from the recruitment team**.
4. **AI screening interview.** On the job page, TA creates the questions (choose the seniority, generate, edit, approve) and clicks **Send interview**. The candidate gets an email with a personal link, opens it, and answers on camera. The score and report come back into the admin app.
5. **Further rounds** (phone, technical, final) are scheduled from **Interviews → Interview Pipeline**. The invitation email includes an **Add to calendar** file.
6. **The candidate follows along on the portal.** Their status (Received, Under review, Interview, Offer, Hired, Not selected) updates on its own. They can withdraw an application that is still in progress.

## What's in each app

**staffaug-app/** (Mahipal's app, with additions)
- Mahipal's features: job descriptions, candidate search and AI matching, bulk import, Resume Converter, applications, careers page, bench of internal candidates, manager feedback, users, audit log.
- `interview_plugin/` (Aman): the **Interviews** menu (All Interviews, Interview Pipeline), an interview panel on each job, the question builder, reports, interview rounds, calendar files, and the email log.
- `portal_bridge/` (Aman): the link to the candidate portal. It is a small API under `/api/portal` (jobs, apply, applications with messages, withdraw), protected by a shared key.

**candidate-portal/** (Debasmita's portal)
- A copy of `debasmita/` with `staffaug_link.py` added, so jobs and applications come from the admin app.
- Without `STAFFAUG_URL` and `PORTAL_API_KEY` it runs on its own, using its own jobs table as before.

**interview-agent/** (Aman's AI Interview Agent)
- FastAPI and OpenAI: writes the questions, runs the camera interview, transcribes the answers, scores them and writes the report.
- It does no face, emotion, personality or accent analysis.

## Run it (Windows / PowerShell)

You need Python 3.11 or newer. Open three terminals.

**1. Interview agent**
```powershell
cd aman_mahipal_debasmita_merge\interview-agent
pip install -r requirements.txt
copy .env.example .env      # add OPENAI_API_KEY (or set AI_MOCK=1 to try it without a key)
python -m uvicorn app.main:app --port 8020
```

**2. Admin app**
```powershell
cd aman_mahipal_debasmita_merge\staffaug-app
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
copy .env.example .env      # set ADMIN_PASSWORD and PORTAL_API_KEY; mail settings are optional
.\.venv\Scripts\python.exe run.py
```

**3. Candidate portal** (it can use the same `.venv`)
```powershell
cd aman_mahipal_debasmita_merge\candidate-portal
..\staffaug-app\.venv\Scripts\python.exe -m pip install -r requirements.txt
copy .env.example .env      # PORTAL_API_KEY must be the same value as in staffaug-app\.env
..\staffaug-app\.venv\Scripts\python.exe app.py
```

Open:
- http://localhost:5000 for the admin app (sign in as `admin`)
- http://localhost:5001 for the candidate portal (register as a candidate)

## Settings

All settings go in each folder's `.env` file. Start from `.env.example`; `.env` files are never committed.

| Setting | Where | What it does |
|---|---|---|
| `ADMIN_PASSWORD` | staffaug-app | Password for the first `admin` account |
| `PORTAL_API_KEY` | staffaug-app **and** candidate-portal | Shared key linking the two. Same value in both. Any long random text. |
| `STAFFAUG_URL` | candidate-portal | Where the admin app runs, e.g. `http://127.0.0.1:5000` |
| `INTERVIEW_AGENT_URL` | staffaug-app | Where the interview agent runs, e.g. `http://localhost:8020` |
| `OPENAI_API_KEY` | interview-agent | For writing questions, transcribing and scoring |
| `INTERVIEW_MAIL_SERVER`, `_PORT`, `_USERNAME`, `_PASSWORD`, `_FROM` | staffaug-app | Sends emails from the app: interview invitations, round invitations and status emails. Leave it empty and TA copies each message into their own email instead. |
| `INTERVIEW_TIMEZONE` | staffaug-app | Time zone that round times are entered in. Default `America/Toronto`. |

**Email for testing:** a free [Resend](https://resend.com) account works with server `smtp.resend.com`, port `587`, username `resend`, and your API key as the password. Without your own domain, it only delivers to the email you signed up with.

## Tests

```powershell
cd aman_mahipal_debasmita_merge\staffaug-app
.\.venv\Scripts\python.exe -m unittest discover -s tests
```

This covers the admin app, the interview plugin and the portal link. The portal tests run the candidate portal and the admin app together.

```powershell
cd aman_mahipal_debasmita_merge\interview-agent
python -m pytest -q
```

## Notes

- `mahipal/`, `debasmita/` and `aman/` at the top of the repo are each person's own original work. This folder is the joined-up copy; changes to the originals don't flow in automatically.
- Never commit `.env` files, databases (`*.db`, `instance/`, `data/`), resumes (`private_uploads/`) or interview recordings. The `.gitignore` files already exclude them.
