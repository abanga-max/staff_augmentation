# Interfaces: Job board (Intern 2) ↔ AI Interview Agent (Aman)

Status: **proposed — to agree with Mahipal.** Change this file in a pull request when we agree on something.
Field names are `snake_case`. Dates are ISO 8601 UTC (`2026-12-03T15:00:00Z`).

Built in: [`aman/jd-interview-agent/`](../jd-interview-agent/)

## How the two parts connect

```
Job board side (Intern 2)                          AI Interview Agent (Aman)
─────────────────────────                          ─────────────────────────
1. Pulls a JD from a job board
2. POST /api/jobs  { JD record }  ───────────────► Saves the JD, drafts interview questions from it
                                  ◄─────────────── { jd_id, interview_status, interview_link }
3. TA approves the questions (Aman's dashboard)  → interview_status becomes "live"
4. User clicks a JD on the dashboard  ───────────► opens interview_link → enters name/email → interview
5. GET /api/jobs/{jd_id}  (any time)  ───────────► current status + link
```

One interview per JD, reused by every candidate who clicks it. Each candidate's attempt gets its own report.

## 1. JD record (Intern 2 sends this)

```json
{
  "jd_id": "indeed-123456",
  "role_title": "Workday HCM Consultant",
  "job_description": "Full JD text, plain text, at least 30 characters",
  "company": "Hiring company (internal only, never shown to candidates) or null",
  "location": "Toronto, ON / Remote, or null",
  "employment_type": "full_time | contract | part_time | null",
  "seniority": "intern | junior | intermediate | senior | lead | principal | null",
  "source": "Job board name, e.g. indeed, or null",
  "source_url": "Link to the original posting, or null",
  "posted_at": "2026-12-01T00:00:00Z or null"
}
```

Required: `jd_id`, `role_title`, `job_description`. Everything else is optional.

- `jd_id` must be **unique and stable**: sending the same `jd_id` again updates that job instead of creating a new one.
- If the JD text changes, the interview goes back to "needs questions" so TA can regenerate them.
- If `seniority` is missing, the agent uses `intermediate`. TA can change it.

## 2. API

Base URL (local): `http://localhost:8020`. If the agent sets `INTEGRATION_KEY` in its `.env`, send it as the
`X-Api-Key` header on these calls.

| Call | What it does | Returns |
|---|---|---|
| `POST /api/jobs` | Add or update one JD (body: JD record) | Job status (below) |
| `POST /api/jobs/bulk` | Add or update many JDs (body: `[JD record, ...]`, max 200) | `[Job status, ...]` |
| `GET /api/jobs` | All jobs the agent knows | `[Job status, ...]` |
| `GET /api/jobs/{jd_id}` | One job | Job status, or 404 |

**Job status** (what the agent returns):

```json
{
  "jd_id": "indeed-123456",
  "role_title": "Workday HCM Consultant",
  "interview_status": "needs_questions | in_review | live | closed",
  "interview_ready": true,
  "interview_link": "http://localhost:8020/j/Abc123...",
  "candidates_started": 4,
  "candidates_completed": 3
}
```

- Show the "Take interview" button only when `interview_ready` is `true` (status `live`).
- `interview_link` is the same for every candidate. Opening it before the interview is live shows
  "This interview isn't open yet".

## 3. Later: logged-in users (Intern 1)

Today the candidate types their name and email on the interview link. When Intern 1's login is ready, the job
dashboard can pass the user instead (for example a signed user token), so the candidate doesn't type anything.
To agree with Intern 1.

## 4. Interview report (the agent produces this)

Returned by `GET /api/admin/interviews/{id}` (field `report`), shown at `/admin/report/{id}`.

```json
{
  "interview_id": 15,
  "jd_id": "indeed-123456",
  "candidate_name": "string",
  "candidate_email": "string",
  "role_title": "string",
  "seniority": "intermediate",
  "submitted_at": "2026-11-30T16:04:00Z",
  "stage": "recommended | borderline | not_recommended | ...",
  "report": {
    "overall_score": 6.5,
    "recommendation": "strong_fit | proceed | borderline | not_recommended",
    "recommendation_label": "Proceed - good fit with some gaps",
    "summary": "3-4 sentence overview",
    "strengths": ["..."], "concerns": ["..."], "follow_up_questions": ["..."],
    "integrity": { "level": "none | low | medium | high | unchecked", "label": "Low concern", "counts": [] },
    "questions": [
      { "position": 1, "question": "string", "category": "technical | experience | scenario | motivation",
        "score": 7, "covered": ["..."], "missed": ["..."], "red_flags": ["..."],
        "reasoning": "string", "transcript": "string" }
    ]
  }
}
```

Recommendation bands (from the average score, not the AI): `>= 7.5` strong_fit · `>= 6.0` proceed ·
`>= 4.5` borderline · otherwise not_recommended. Camera / integrity flags never change the score.
