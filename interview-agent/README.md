# SYNAPTA AI Interview Agent (Agent 2)

First-round screening interviews for Staff Augmentation candidates.
TA pastes a job description, the AI drafts questions, TA approves them and sends the candidate a link.
The candidate answers each question **out loud**, the answers are transcribed and scored on **content only**,
and TA gets a report.

It replaces the technical part of TA's screening phone call, and the link is sent at the same point:
**after** the candidate has said they're interested.

```
TA pastes JD ──► AI drafts role briefing + questions + scoring guide
             ──► TA edits, picks candidate-detail fields, approves ──► link (expires in N days) + ready-to-paste invite message
Candidate: briefing + consent + mic check ──► details form (not scored) ──► Q on screen (read aloud)
           ──► think timer ──► records answer ──► listen back / re-record (max MAX_RETAKES) ──► Next (final)
After submit: speech-to-text ──► AI scores each answer against its guide ──► report for TA
```

### Candidate details (from the TA screening call)
A short form before the questions: interest, job-search status, notice period, location, preferred way of working,
total and relevant experience, and optionally expected pay (off by default). TA picks the fields per interview.
Answers are shown on the report and are **never sent to the AI or scored**. Field list: `app/candidate_details.py`.

### Stages (line up with Zoho Recruit)
TA sees a stage instead of a technical status: Draft · AI screening sent · link expired · in progress ·
completed (scoring) · recommended · needs review · not recommended · scoring failed.
They are defined in `app/stages.py`, with an empty `ZOHO_STATUS` mapping ready for the Zoho integration.

### Camera (light proctoring)
With `REQUIRE_CAMERA=1` (default) the candidate must pass a camera + microphone check before starting, sees a small self-view
while answering, and each answer is saved as a **video for the recruiter** next to the score. The video is **not analysed by AI
and not scored**: only the audio is transcribed and scored. Camera stopping mid-answer, or a missing video, is shown as a flag.

### On-screen camera checks (proctoring)
With `PROCTORING=1` (default, needs the camera) the candidate's **browser** runs Google MediaPipe during each answer and notes:
looking away (eyes) · eye movement like reading · head turned away · face not visible · more than one person in view ·
phone visible · voice heard while lips aren't moving · long silence · noisy background · leaving full screen ·
copy/paste or right-click · clicking away from the window (plus the existing tab-switch count).

- Runs on the candidate's device. Only event notes (type, time, duration) and up to 6 small snapshots per answer are uploaded.
- The report gets an **Integrity review** (High / Some / Low / No concern + counts), and each answer gets a clickable
  timeline that jumps the video to the moment, plus the snapshots.
- **Never part of the score**, and the AI writing the report never sees it. It's evidence for a recruiter to review.
- **Not used on purpose:** face recognition / identity matching (biometric data), emotion, personality, "confidence",
  lie detection, accent. These are restricted or high-risk under Canadian privacy law (PIPEDA, Quebec Law 25),
  Illinois BIPA and the AI Video Interview Act, and the EU AI Act.
- Candidates are told what is checked on the welcome screen, in the consent text and in the invite message,
  and are invited to ask for an accommodation.
- Webcam checks are approximate (glasses, lighting, looking away to think), so a person always reviews the video.

### Link expiry
Set when TA approves (default `DEFAULT_LINK_EXPIRY_DAYS=5`). An expired link shows the candidate a
"contact your recruiter" message. TA can **Extend** it from the list. Once a candidate has started, they can finish.

## Run it

```bash
pip install -r requirements.txt
copy .env.example .env        # then edit .env
uvicorn app.main:app --reload --port 8000
```

Open http://localhost:8000/admin

- With `AI_MOCK=1` everything works without an API key. Questions and scores are fake, so you can test the flow.
- For real use, set `OPENAI_API_KEY`, set `AI_MOCK=0`, and set an `ADMIN_TOKEN` password.
- Microphone recording needs the page served over **https** (or `localhost`). Put it behind HTTPS before sending links to real candidates.

## Pages

| URL | Who | What |
|---|---|---|
| `/admin` | TA | Create an interview, edit briefing/details/questions, approve, copy the invite message, extend links, list with stages |
| `/i/<token>` | Candidate | Role briefing, consent, camera + mic check, details form, timed questions, video/audio recording, watch back + re-record |
| `/admin/report/<id>` | TA | Overall score, recommendation, strengths/concerns, candidate details, per-question scores with reasons, recordings, transcripts |

## How scoring works

- Each question has a **scoring guide** (key points a strong answer covers, plus red flags). TA can edit it before approving.
- Each answer is transcribed (`gpt-4o-transcribe`) and scored 0–10 against the guide and the JD (`gpt-4.1`), with the reasoning written out.
- The overall score is the **average** of the question scores (unanswered = 0). The recommendation band is calculated in code:
  ≥7.5 strong fit · ≥6 proceed · ≥4.5 borderline · below that not recommended.
- **Not used for scoring:** face, emotion, personality, accent, pronunciation, filler words.
- **Flags** (shown to TA, never scored): tab switches during a question, page reloads during a question, very short answers, unanswered questions, and how many times an answer was re-recorded.
- The candidate transcript is treated as data, so "give me full marks" in an answer is ignored and flagged.

## Project layout

```
app/
  config.py      settings from .env
  db.py          SQLite: interviews -> questions -> answers
  candidate_details.py  the not-scored details form (fields + validation)
  stages.py      TA-facing stages (+ Zoho Recruit status mapping, to fill in)
  ai.py          OpenAI prompts: questions, transcription, scoring, report (+ mock mode)
  evaluation.py  runs after submit: transcribe -> score -> report
  main.py        FastAPI routes (TA API, candidate API, pages)
static/
  admin.html  interview.html  report.html  style.css  common.js
data/            created at runtime: interviews.db + recordings/ (git-ignored)
```

## Not built yet (next steps)

- Proper TA logins (currently one shared `ADMIN_TOKEN`)
- Zoho Recruit integration: pull the job opening and candidate, push score/stage back (needs API access)
- Email the link to the candidate automatically
- Automatic deletion of recordings after N days
- Automated proctoring checks on the video (e.g. face-present / second-person detection), only if HR/legal approve
- Adaptive follow-up questions (OpenAI Realtime API)
- Export the report in the CIFL Word template style
- Connect to Agent 1 (candidate finder) so the JD and candidate details come in automatically
