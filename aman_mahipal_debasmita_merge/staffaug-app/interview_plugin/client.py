"""Talks to the AI Interview Agent (aman/jd-interview-agent) over HTTP. API: aman/docs/interfaces.md."""
import re

import requests
from flask import current_app

TIMEOUT = 15          # normal calls (seconds)
AI_TIMEOUT = 120      # calls where the agent asks the AI to write questions


class AgentError(Exception):
    pass


def enabled() -> bool:
    return bool(current_app.config.get("INTERVIEW_AGENT_URL"))


def jd_id(job) -> str:
    """Stable id the agent knows a Staff Augmentation JD by."""
    return f"staffaug-{job.id}"


_TITLE_LEVELS = (
    (r"\bintern(ship)?\b|\bco-?op\b|\bstudent\b", "intern"),
    (r"\bprincipal\b|\bpartner\b|\bdirector\b|\bhead of\b|\bchief\b|\bvp\b|\bvice president\b", "principal"),
    (r"\blead\b|\bstaff\b|\barchitect\b", "lead"),
    (r"\bsenior\b|\bsr\.?\b", "senior"),
    (r"\bjunior\b|\bjr\.?\b|\bentry[- ]level\b|\bgraduate\b", "junior"),
)


def guess_seniority(job):
    """First guess only (TA can change it in the builder): words in the title win, then minimum experience."""
    title = (job.title or "").lower()
    for pattern, level in _TITLE_LEVELS:
        if re.search(pattern, title):
            return level
    years = job.min_experience
    if years is None:
        return None   # agent default (intermediate)
    for limit, level in ((2, "junior"), (5, "intermediate"), (8, "senior"), (12, "lead")):
        if years < limit:
            return level
    return "principal"


def _employment_type(value):
    if not value:
        return None
    v = value.strip().lower().replace("-", "_").replace(" ", "_")
    return {"fulltime": "full_time", "parttime": "part_time", "contractor": "contract"}.get(v, v)


def _call(method, path, timeout=TIMEOUT, **kwargs):
    base = current_app.config.get("INTERVIEW_AGENT_URL")
    if not base:
        raise AgentError("The interview agent is not set up (INTERVIEW_AGENT_URL is empty).")
    headers = {}
    if current_app.config.get("INTERVIEW_AGENT_KEY"):
        headers["X-Api-Key"] = current_app.config["INTERVIEW_AGENT_KEY"]
    if current_app.config.get("INTERVIEW_AGENT_ADMIN_TOKEN"):
        headers["X-Admin-Token"] = current_app.config["INTERVIEW_AGENT_ADMIN_TOKEN"]
    try:
        r = requests.request(method, base + path, headers=headers, timeout=timeout, **kwargs)
    except requests.Timeout:
        raise AgentError("The interview agent took too long to answer. Try again.")
    except requests.RequestException:
        raise AgentError(f"Can't reach the interview agent at {base}. Is it running?")
    if r.status_code == 404:
        return None
    if not r.ok:
        try:
            detail = r.json().get("detail")
        except ValueError:
            detail = None
        if isinstance(detail, list):   # validation errors
            detail = "; ".join(f"{'.'.join(map(str, d.get('loc', [])[1:]))}: {d.get('msg')}" for d in detail)
        raise AgentError(detail or f"Interview agent error {r.status_code}")
    return r.json()


# ----- the JD -----

def all_jobs():
    """Every JD the agent knows, keyed by jd_id (admin view)."""
    return {j.get("jd_id"): j for j in _call("GET", "/api/admin/jobs") or [] if j.get("jd_id")}


def find_job(job):
    """The agent's interview template for this JD (admin view), or None."""
    want = jd_id(job)
    return next((j for j in _call("GET", "/api/admin/jobs") or [] if j.get("jd_id") == want), None)


def sync(job):
    """Make sure the agent has this JD and it's up to date. Returns the agent's job (admin view).

    Seniority is only sent the first time, so a level TA picked in the builder isn't overwritten.
    If the JD text changed, the agent clears the questions so they get regenerated."""
    agent_job = find_job(job)
    record = {"jd_id": jd_id(job), "role_title": job.title, "job_description": job.description,
              "company": job.company_name, "location": job.location,
              "employment_type": _employment_type(job.employment_type), "source": "staff-augmentation"}
    if agent_job is None:
        seniority = guess_seniority(job)
        _call("POST", "/api/jobs", json={**record, **({"seniority": seniority} if seniority else {})})
        return find_job(job)
    changed = any((agent_job.get(k) or "") != (v or "") for k, v in record.items() if k not in ("jd_id", "source"))
    if changed:
        _call("POST", "/api/jobs", json=record)
        return find_job(job)
    return agent_job


def settings():
    return _call("GET", "/api/admin/config") or {}


# ----- questions -----

def generate(agent_job_id, num_questions, seniority, think_seconds, answer_seconds):
    return _call("POST", f"/api/admin/jobs/{agent_job_id}/generate", timeout=AI_TIMEOUT,
                 json={"num_questions": num_questions, "seniority": seniority,
                       "think_seconds": think_seconds, "answer_seconds": answer_seconds})


def save(agent_job_id, questions, briefing, seniority=None):
    body = {"questions": questions, "briefing": briefing}
    if seniority:
        body["seniority"] = seniority
    return _call("PUT", f"/api/admin/jobs/{agent_job_id}", json=body)


def generate_one(agent_job_id, category, existing):
    return _call("POST", f"/api/admin/jobs/{agent_job_id}/questions/generate", timeout=AI_TIMEOUT,
                 json={"category": category, "existing": existing})


def publish(agent_job_id):
    return _call("POST", f"/api/admin/jobs/{agent_job_id}/publish")


def close(agent_job_id):
    return _call("POST", f"/api/admin/jobs/{agent_job_id}/close")


# ----- candidates -----

def invite(job, name, email):
    out = _call("POST", f"/api/jobs/{jd_id(job)}/invite", json={"candidate_name": name, "candidate_email": email})
    if out is None:
        raise AgentError("The interview agent doesn't have this JD yet.")
    return out


def results(job):
    """Every attempt at this JD, latest first."""
    rows = _call("GET", f"/api/jobs/{jd_id(job)}/results") or []
    return sorted(rows, key=lambda r: r["interview_id"], reverse=True)


def interview(interview_id):
    return _call("GET", f"/api/admin/interviews/{interview_id}")


def evaluate(interview_id):
    """Run the transcription and scoring again (the agent does it in the background)."""
    return _call("POST", f"/api/admin/interviews/{interview_id}/evaluate")


def media(answer_id, kind, n=None, range_header=None):
    """Stream an answer's video, audio or a camera-check snapshot from the agent.

    Returns the open requests.Response (or None if it isn't there). The browser only ever talks to
    this app, so the agent's address and admin token never reach it."""
    base = current_app.config.get("INTERVIEW_AGENT_URL")
    if not base:
        return None
    path = f"/api/admin/answers/{answer_id}/{kind}" + (f"/{n}" if n is not None else "")
    headers = {}
    if current_app.config.get("INTERVIEW_AGENT_ADMIN_TOKEN"):
        headers["X-Admin-Token"] = current_app.config["INTERVIEW_AGENT_ADMIN_TOKEN"]
    if range_header:
        headers["Range"] = range_header   # lets the video player jump to a moment
    try:
        r = requests.get(base + path, headers=headers, stream=True, timeout=TIMEOUT)
    except requests.RequestException:
        return None
    if r.status_code not in (200, 206):
        r.close()
        return None
    return r
