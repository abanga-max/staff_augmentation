"""Client for the AI Interview Agent (aman/jd-interview-agent).

The agent runs as its own app. This module sends it our JDs, asks it for a candidate's personal interview link,
and reads the interview results back. Nothing is stored here: the agent is the source of truth for interviews.
API contract: aman/docs/interfaces.md.
"""
import requests
from flask import current_app

TIMEOUT = 10  # seconds


class InterviewAgentError(Exception):
    pass


def enabled() -> bool:
    return bool(current_app.config.get("INTERVIEW_AGENT_URL"))


def jd_id(job) -> str:
    """Stable id the agent knows this JD by."""
    return f"staffaug-{job.id}"


def _seniority(job):
    if "intern" in (job.title or "").lower():
        return "intern"
    years = job.min_experience
    if years is None:
        return None  # the agent uses its default (intermediate); TA can change it there
    for limit, level in ((2, "junior"), (5, "intermediate"), (8, "senior"), (12, "lead")):
        if years < limit:
            return level
    return "principal"


def _employment_type(value):
    if not value:
        return None
    v = value.strip().lower().replace("-", "_").replace(" ", "_")
    return {"fulltime": "full_time", "parttime": "part_time", "contractor": "contract"}.get(v, v)


def job_payload(job) -> dict:
    from ..utils import public_url
    return {
        "jd_id": jd_id(job),
        "role_title": job.title,
        "job_description": job.description,
        "company": job.company_name,
        "location": job.location,
        "employment_type": _employment_type(job.employment_type),
        "seniority": _seniority(job),
        "source": "staff-augmentation",
        "source_url": public_url("careers.job", job_id=job.id) if job.is_public else None,
        "posted_at": job.published_at.strftime("%Y-%m-%dT%H:%M:%SZ") if job.published_at else None,
    }


def _call(method, path, **kwargs):
    base = current_app.config.get("INTERVIEW_AGENT_URL")
    if not base:
        raise InterviewAgentError("The interview agent is not set up (INTERVIEW_AGENT_URL is empty).")
    headers = {}
    if current_app.config.get("INTERVIEW_AGENT_KEY"):
        headers["X-Api-Key"] = current_app.config["INTERVIEW_AGENT_KEY"]
    try:
        r = requests.request(method, base + path, headers=headers, timeout=TIMEOUT, **kwargs)
    except requests.RequestException:
        raise InterviewAgentError(f"Can't reach the interview agent at {base}. Is it running?")
    if r.status_code == 404:
        return None
    if not r.ok:
        try:
            detail = r.json().get("detail")
        except ValueError:
            detail = None
        if isinstance(detail, list):  # validation errors
            detail = "; ".join(f"{'.'.join(map(str, d.get('loc', [])[1:]))}: {d.get('msg')}" for d in detail)
        raise InterviewAgentError(detail or f"Interview agent error {r.status_code}")
    return r.json()


def sync_job(job) -> dict:
    """Send (or re-send) this JD. Returns its interview status. Changing the JD text resets its questions."""
    return _call("POST", "/api/jobs", json=job_payload(job))


def status(job):
    """The JD's interview status, or None if the agent doesn't have it yet."""
    return _call("GET", f"/api/jobs/{jd_id(job)}")


def invite(job, candidate) -> dict:
    """The candidate's personal interview link (same link again if they already started)."""
    if not candidate.email:
        raise InterviewAgentError(f"{candidate.full_name} has no email address, which the interview needs.")
    out = _call("POST", f"/api/jobs/{jd_id(job)}/invite",
                json={"candidate_name": candidate.full_name, "candidate_email": candidate.email})
    if out is None:
        raise InterviewAgentError("The interview agent doesn't have this JD yet. Send it first.")
    return out


def results(job) -> dict:
    """Interview attempts for this JD, keyed by lower-case email (latest attempt wins)."""
    rows = _call("GET", f"/api/jobs/{jd_id(job)}/results") or []
    out = {}
    for r in sorted(rows, key=lambda r: r["interview_id"]):
        out[(r.get("candidate_email") or "").lower()] = r
    return out
