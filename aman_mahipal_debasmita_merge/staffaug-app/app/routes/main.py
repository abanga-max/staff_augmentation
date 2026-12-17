from collections import Counter

from flask import Blueprint, render_template
from flask_login import login_required

from ..extensions import db
from ..models import Candidate, JobDescription, MatchResult, SearchRun, User
from ..services.sources import source_label

bp = Blueprint("main", __name__)


@bp.route("/")
@login_required
def dashboard():
    total = Candidate.query.count()
    by_source = dict(db.session.query(Candidate.source, db.func.count(Candidate.id)).group_by(Candidate.source).all())
    by_status = dict(db.session.query(Candidate.status, db.func.count(Candidate.id)).group_by(Candidate.status).all())
    stats = {
        "candidates": total,
        "internal": Candidate.query.filter(Candidate.is_internal.is_(True)).count(),
        "bench": Candidate.query.filter(Candidate.is_internal.is_(True), Candidate.on_bench.is_(True)).count(),
        "new_applications": MatchResult.query.filter(MatchResult.applied_at.isnot(None),
                                                     MatchResult.stage == "Applied").count(),
        "open_jobs": JobDescription.query.filter_by(status="Open").count(),
        "matches": MatchResult.query.count(),
        "shortlisted": MatchResult.query.filter_by(stage="Shortlisted").count(),
        "ta_users": User.query.filter_by(role="ta", active=True).count(),
    }
    stats["external"] = total - stats["internal"]
    skill_counter = Counter()
    for (skills,) in db.session.query(Candidate.skills).filter(Candidate.skills.isnot(None)).all():
        skill_counter.update(s.strip() for s in skills.split(",") if s.strip())
    recent_jobs = JobDescription.query.order_by(JobDescription.created_at.desc()).limit(6).all()
    recent_runs = SearchRun.query.order_by(SearchRun.created_at.desc()).limit(6).all()
    recent_candidates = Candidate.query.order_by(Candidate.created_at.desc()).limit(6).all()
    return render_template(
        "dashboard.html",
        stats=stats,
        by_source=sorted(((source_label(k), v) for k, v in by_source.items()), key=lambda x: -x[1]),
        by_status=by_status,
        top_skills=skill_counter.most_common(10),
        recent_jobs=recent_jobs,
        recent_runs=recent_runs,
        recent_candidates=recent_candidates,
    )
