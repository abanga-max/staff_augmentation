"""Applications: every candidate in a job's pipeline (careers-page applicants and candidates added by a search or
by TA), with the job, stage and the same Quick actions as the JD page."""
from flask import Blueprint, render_template, request
from flask_login import login_required
from sqlalchemy.orm import joinedload

from ..extensions import db
from ..models import Candidate, JobDescription, MatchResult
from ..services.sources import source_label
from .jobs import QUICK_ACTION_STAGES

bp = Blueprint("applications", __name__, url_prefix="/applications")
VIEWS = {"all": "All candidates", "applied": "Applied via careers page", "found": "Found by search / added"}


@bp.before_request
@login_required
def _guard():
    pass


@bp.route("/")
def index():
    view = request.args.get("view", "all")
    view = view if view in VIEWS else "all"
    base = MatchResult.query.join(Candidate).join(JobDescription)
    if view == "applied":
        base = base.filter(MatchResult.applied_at.isnot(None))
    elif view == "found":
        base = base.filter(MatchResult.applied_at.is_(None))

    q = base
    term = request.args.get("q", "").strip()
    job_id = request.args.get("job", type=int)
    stage = request.args.get("stage", "")
    kind = request.args.get("kind", "")
    if term:
        like = f"%{term}%"
        q = q.filter(db.or_(Candidate.full_name.ilike(like), Candidate.email.ilike(like),
                            Candidate.phone.ilike(like), Candidate.skills.ilike(like),
                            Candidate.current_title.ilike(like)))
    if job_id:
        q = q.filter(MatchResult.job_id == job_id)
    if kind == "internal":
        q = q.filter(Candidate.is_internal.is_(True))
    elif kind == "external":
        q = q.filter(Candidate.is_internal.isnot(True))
    # Stage counts follow every filter except the stage itself, so the stage tabs show what each would give.
    stage_counts = dict(q.with_entities(MatchResult.stage, db.func.count(MatchResult.id))
                        .group_by(MatchResult.stage).all())
    if stage in MatchResult.STAGES:
        q = q.filter(MatchResult.stage == stage)

    # Newest applications first, then candidates found by search, most recently updated first.
    pagination = (q.options(joinedload(MatchResult.candidate), joinedload(MatchResult.job))
                  .order_by(MatchResult.applied_at.is_(None), MatchResult.applied_at.desc(),
                            MatchResult.updated_at.desc(), MatchResult.id.desc())
                  .paginate(page=request.args.get("page", 1, type=int), per_page=25))

    jobs = (JobDescription.query.filter(JobDescription.id.in_(base.with_entities(MatchResult.job_id)))
            .order_by(JobDescription.title).all())
    view_counts = {
        "all": MatchResult.query.count(),
        "applied": MatchResult.query.filter(MatchResult.applied_at.isnot(None)).count(),
    }
    view_counts["found"] = view_counts["all"] - view_counts["applied"]
    return render_template("applications/list.html", pagination=pagination, args=request.args, jobs=jobs,
                           view=view, views=VIEWS, view_counts=view_counts, stage=stage,
                           stages=MatchResult.STAGES, stage_counts=stage_counts,
                           quick_action_stages=QUICK_ACTION_STAGES, source_label=source_label)
