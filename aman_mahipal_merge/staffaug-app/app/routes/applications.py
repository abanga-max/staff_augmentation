"""Applications: everyone who applied through the careers page, with the job they applied for."""
from flask import Blueprint, render_template, request
from flask_login import login_required
from sqlalchemy.orm import joinedload

from ..extensions import db
from ..models import Candidate, JobDescription, MatchResult
from ..services.sources import source_label

bp = Blueprint("applications", __name__, url_prefix="/applications")


@bp.before_request
@login_required
def _guard():
    pass


@bp.route("/")
def index():
    q = (MatchResult.query.filter(MatchResult.applied_at.isnot(None)).join(Candidate).join(JobDescription)
         .options(joinedload(MatchResult.candidate), joinedload(MatchResult.job)))
    term = request.args.get("q", "").strip()
    job_id = request.args.get("job", type=int)
    stage = request.args.get("stage", "")
    kind = request.args.get("kind", "")
    if term:
        like = f"%{term}%"
        q = q.filter(db.or_(Candidate.full_name.ilike(like), Candidate.email.ilike(like),
                            Candidate.phone.ilike(like), Candidate.skills.ilike(like)))
    if job_id:
        q = q.filter(MatchResult.job_id == job_id)
    if stage in MatchResult.STAGES:
        q = q.filter(MatchResult.stage == stage)
    if kind == "internal":
        q = q.filter(Candidate.is_internal.is_(True))
    elif kind == "external":
        q = q.filter(Candidate.is_internal.isnot(True))
    pagination = q.order_by(MatchResult.applied_at.desc()).paginate(
        page=request.args.get("page", 1, type=int), per_page=25)

    applied = MatchResult.query.filter(MatchResult.applied_at.isnot(None))
    jobs = (JobDescription.query.filter(JobDescription.id.in_(applied.with_entities(MatchResult.job_id)))
            .order_by(JobDescription.title).all())
    stage_counts = dict(applied.with_entities(MatchResult.stage, db.func.count(MatchResult.id))
                        .group_by(MatchResult.stage).all())
    return render_template("applications/list.html", pagination=pagination, args=request.args, jobs=jobs,
                           stages=MatchResult.STAGES, stage_counts=stage_counts, total=applied.count(),
                           source_label=source_label)
