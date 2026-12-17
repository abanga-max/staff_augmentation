from flask import Blueprint, render_template, request
from flask_login import login_required
from sqlalchemy.orm import selectinload

from interview_plugin import client
from interview_plugin.client import AgentError
from ..models import Candidate, MatchResult

bp = Blueprint("manager", __name__, url_prefix="/manager")


@bp.route("/feedback")
@login_required
def feedback():
    q = Candidate.query.options(
        selectinload(Candidate.matches).joinedload(MatchResult.job)
    )
    term = request.args.get("q", "").strip()
    status = request.args.get("status", "")
    if term:
        q = q.filter(Candidate.full_name.ilike(f"%{term}%"))
    if status in Candidate.STATUSES:
        q = q.filter(Candidate.status == status)
    candidates = q.order_by(Candidate.updated_at.desc()).paginate(
        page=request.args.get("page", 1, type=int), per_page=25
    )

    matches = [match for candidate in candidates.items for match in candidate.matches]
    jobs = {match.job_id: match.job for match in matches if match.job}
    attempts_by_job_email = {}
    errors = []
    if client.enabled():
        for job in jobs.values():
            try:
                attempts = client.results(job)
            except AgentError as exc:
                errors.append(f"{job.title}: {exc}")
                continue
            for attempt in attempts:
                email = (attempt.get("candidate_email") or "").strip().lower()
                if email:
                    attempts_by_job_email.setdefault((job.id, email), attempt)

    return render_template(
        "manager/feedback.html",
        candidates=candidates,
        statuses=Candidate.STATUSES,
        attempts_by_job_email=attempts_by_job_email,
        interview_enabled=client.enabled(),
        interview_errors=errors,
    )
