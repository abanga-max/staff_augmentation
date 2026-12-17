# AI Interview Agent — JD-based version

One AI interview per job description. The job board side (Intern 2) sends JDs, TA approves the questions once,
and every candidate who clicks that job takes the same interview. Each attempt gets its own scored report.

The earlier per-candidate version is saved in [`../interview-agent/`](../interview-agent/) (git tag `v1-candidate-interviews`).

## Run

```bash
pip install -r requirements.txt
copy .env.example .env      # AI_MOCK=1 works without an API key
python -m uvicorn app.main:app --port 8020
```

- TA dashboard: http://localhost:8020/admin
- Sample JDs load on first start (`SEED_SAMPLE_JOBS=1`) until real ones arrive.

## Flow

1. **Job board** sends a JD: `POST /api/jobs` (see [`../docs/interfaces.md`](../docs/interfaces.md)).
2. **TA** (dashboard → Jobs): *Generate questions* → review/edit (seniority, add AI questions) → *Approve & make live*.
3. **Candidate** opens the job's link `/j/{token}` → enters name + email → their own interview at `/i/{token}`.
   Same email again resumes the same attempt; a finished attempt can't be retaken.
4. **TA** reviews reports under Candidates (filter by job).

If a JD's text changes, the job goes back to *Needs questions*. *Close* stops new candidates; people mid-interview can finish.

## Tests

```bash
pip install -r requirements-dev.txt
python -m pytest -q
```
