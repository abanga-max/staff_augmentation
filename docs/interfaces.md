# Interfaces (data shapes)

Status: **draft — to agree as a team.** Change this file in a PR when we agree on something, so it stays the
single source of truth. Field names are `snake_case`. Dates are ISO 8601 UTC (`2026-12-02T15:00:00Z`).

## 1. Job description record

Produced by the JD database. The Interview Agent reads it to create one reusable interview per JD.

```json
{
  "jd_id": "string, unique and stable (used in interview links and reports)",
  "role_title": "Workday HCM Consultant",
  "job_description": "Full JD text (plain text, at least 30 characters)",
  "seniority": "intern | junior | intermediate | senior | lead | principal",
  "employment_type": "contract | full_time | part_time | null",
  "location": "Toronto, ON / Remote | null",
  "client": "Client name, internal only. Never shown to candidates. | null",
  "status": "open | closed",
  "source_url": "Where the JD was found | null",
  "created_at": "2026-12-02T15:00:00Z",
  "updated_at": "2026-12-02T15:00:00Z"
}
```

Open questions:
- Where does the database live (shared SQLite file, Postgres, Google Sheet, API)? How does the agent read it?
- Who sets `seniority` if the JD doesn't say? (The agent defaults to `intermediate`.)
- What happens to a live interview when a JD is edited or closed?

## 2. Interview report

Produced by the Interview Agent after a candidate finishes. Today it is shown at `/admin/report/{id}` and
returned by `GET /api/admin/interviews/{id}` (field `report`).

```json
{
  "interview_id": 15,
  "jd_id": "string (planned)",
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
    "strengths": ["..."],
    "concerns": ["..."],
    "follow_up_questions": ["..."],
    "integrity": { "level": "none | low | medium | high | unchecked", "label": "Low concern", "counts": [] },
    "questions": [
      {
        "position": 1,
        "question": "string",
        "category": "technical | experience | scenario | motivation",
        "score": 7,
        "covered": ["..."], "missed": ["..."], "red_flags": ["..."],
        "reasoning": "string",
        "transcript": "string"
      }
    ]
  }
}
```

Recommendation bands (computed from the average score, not by the AI):
`>= 7.5` strong_fit · `>= 6.0` proceed · `>= 4.5` borderline · otherwise not_recommended.

Camera / integrity flags never change the score.
