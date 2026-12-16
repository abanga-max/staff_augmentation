"""Pages for the interview builder, shown inside the Staff Augmentation app (same login, same look)."""
import json

from flask import Blueprint, abort, current_app, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required

from . import client
from .client import AgentError

bp = Blueprint("interviews", __name__, url_prefix="/interviews", template_folder="templates")

CATEGORIES = [("technical", "Technical"), ("experience", "Experience"), ("scenario", "Scenario"),
              ("motivation", "Motivation")]
STATUS_LABELS = {"needs_questions": "Needs questions", "in_review": "Questions in review", "live": "Live",
                 "closed": "Closed"}
STATUS_BADGES = {"needs_questions": "text-bg-warning", "in_review": "text-bg-info", "live": "text-bg-success",
                 "closed": "text-bg-secondary"}


@bp.before_request
@login_required
def _guard():
    if not client.enabled():
        abort(404)


@bp.app_context_processor
def _helpers():
    return {"iv_status_label": STATUS_LABELS, "iv_status_badge": STATUS_BADGES, "iv_categories": CATEGORIES}


def _his():
    """The host app's models (imported late: this plug-in lives outside it)."""
    from app.extensions import db
    from app.models import JobDescription, MatchResult
    return db, JobDescription, MatchResult


def _audit(action, details):
    try:
        from app.utils import audit
        audit(action, details)
    except Exception:   # auditing is the host's; never block the action on it
        pass


def _job_or_404(job_id):
    db, JobDescription, _ = _his()
    return db.get_or_404(JobDescription, job_id)


def _back(job_id, anchor=""):
    return redirect(url_for("interviews.builder", job_id=job_id) + anchor)


def _int(value, default, lo, hi):
    try:
        return max(lo, min(hi, int(value)))
    except (TypeError, ValueError):
        return default


# ----- pages -----

@bp.route("/")
def index():
    """Every JD with its interview status."""
    db, JobDescription, _ = _his()
    jobs = JobDescription.query.order_by(JobDescription.created_at.desc()).all()
    error, by_jd = None, {}
    try:
        from .client import _call
        by_jd = {j["jd_id"]: j for j in _call("GET", "/api/admin/jobs") or []}
    except AgentError as exc:
        error = str(exc)
    rows = [(job, by_jd.get(client.jd_id(job))) for job in jobs]
    return render_template("interview_plugin/index.html", rows=rows, error=error)


@bp.route("/jobs/<int:job_id>")
def builder(job_id):
    job = _job_or_404(job_id)
    _, _, MatchResult = _his()
    agent_job, error, settings, attempts = None, None, {}, []
    try:
        agent_job = client.sync(job)
        settings = client.settings()
        attempts = client.results(job)
    except AgentError as exc:
        error = str(exc)
    matches = MatchResult.query.filter_by(job_id=job.id).order_by(MatchResult.score.desc()).limit(200).all()
    by_email = {}
    for a in reversed(attempts):   # latest attempt per email wins
        by_email[(a.get("candidate_email") or "").lower()] = a
    matched_emails = {(m.candidate.email or "").lower() for m in matches if m.candidate.email}
    others = [a for a in attempts if (a.get("candidate_email") or "").lower() not in matched_emails]
    return render_template("interview_plugin/builder.html", job=job, agent_job=agent_job, error=error,
                           settings=settings, matches=matches, by_email=by_email, others=others,
                           questions=(agent_job or {}).get("questions") or [])


@bp.route("/report/<int:interview_id>")
def report(interview_id):
    job_id = request.args.get("job", type=int)
    if current_user.role == "manager":
        if not job_id:
            abort(404)
        job = _job_or_404(job_id)
        _, _, MatchResult = _his()
        allowed_emails = {
            (match.candidate.email or "").strip().lower()
            for match in MatchResult.query.filter_by(job_id=job.id).all()
            if match.candidate.email
        }
        try:
            attempts = client.results(job)
        except AgentError as exc:
            flash(f"Interview agent: {exc}", "warning")
            return redirect(url_for("manager.feedback"))
        if not any(
            attempt.get("interview_id") == interview_id
            and (attempt.get("candidate_email") or "").strip().lower() in allowed_emails
            for attempt in attempts
        ):
            abort(404)
    try:
        iv = client.interview(interview_id)
    except AgentError as exc:
        flash(f"Interview agent: {exc}", "warning")
        iv = None
    if iv is None:
        abort(404)
    job = _job_or_404(job_id) if job_id else None
    rep = iv.get("report") if isinstance(iv.get("report"), dict) else None
    return render_template("interview_plugin/report.html", iv=iv, rep=rep, job=job,
                           is_manager=current_user.role == "manager",
                           agent_url=current_app.config["INTERVIEW_AGENT_URL"])


# ----- actions -----

@bp.route("/jobs/<int:job_id>/generate", methods=["POST"])
def generate(job_id):
    job = _job_or_404(job_id)
    try:
        agent_job = client.sync(job)
        client.generate(agent_job["id"], _int(request.form.get("num_questions"), 5, 1, 15),
                        request.form.get("seniority") or agent_job.get("seniority"),
                        _int(request.form.get("think_seconds"), 30, 0, 300),
                        _int(request.form.get("answer_seconds"), 120, 15, 600))
    except AgentError as exc:
        flash(f"Couldn't generate questions: {exc}", "danger")
        return _back(job_id)
    _audit("interview_generate", f"JD #{job.id}: interview questions generated")
    flash("Questions generated. Review them below, then approve to go live.", "success")
    return _back(job_id, "#questions")


def _questions_from_form(form):
    """Read the question cards back from the form, in the order TA set, without the removed ones."""
    rows = []
    for i in range(_int(form.get("count"), 0, 0, 30)):
        if form.get(f"q-{i}-remove"):
            continue
        text = (form.get(f"q-{i}-text") or "").strip()
        if not text:
            continue
        try:
            red_flags = json.loads(form.get(f"q-{i}-flags") or "[]")
        except ValueError:
            red_flags = []
        rows.append((_int(form.get(f"q-{i}-pos"), i + 1, 0, 99), i, {
            "text": text[:1000],
            "category": form.get(f"q-{i}-category") if form.get(f"q-{i}-category") in dict(CATEGORIES) else "technical",
            "key_points": [k.strip() for k in (form.get(f"q-{i}-keys") or "").splitlines() if k.strip()][:12],
            "red_flags": red_flags if isinstance(red_flags, list) else [],
            "think_seconds": _int(form.get(f"q-{i}-think"), 30, 0, 300),
            "answer_seconds": _int(form.get(f"q-{i}-answer"), 120, 15, 600),
        }))
    return [q for _, _, q in sorted(rows, key=lambda r: (r[0], r[1]))]


@bp.route("/jobs/<int:job_id>/questions", methods=["POST"])
def questions(job_id):
    """One form, three buttons: Save, Add a question by type, Approve & go live."""
    job = _job_or_404(job_id)
    action = request.form.get("action", "save")
    qs = _questions_from_form(request.form)
    try:
        agent_job = client.sync(job)
        if action == "add":
            if len(qs) >= 15:
                flash("An interview can have at most 15 questions.", "warning")
                return _back(job_id, "#questions")
            category = request.form.get("add_category", "technical")
            new = client.generate_one(agent_job["id"], category, [q["text"] for q in qs])
            qs.append(new)
        if not qs:
            flash("Keep at least one question.", "warning")
            return _back(job_id, "#questions")
        client.save(agent_job["id"], qs, (request.form.get("briefing") or "").strip()[:2000],
                    request.form.get("seniority") or None)
        if action == "publish":
            client.publish(agent_job["id"])
    except AgentError as exc:
        flash(f"Interview agent: {exc}", "danger")
        return _back(job_id, "#questions")
    if action == "add":
        flash(f"Added a {category} question at the end. Edit it if you like, then save.", "success")
        return _back(job_id, f"#q-{len(qs) - 1}")
    if action == "publish":
        _audit("interview_publish", f"JD #{job.id}: interview approved and live")
        flash("Approved. The interview is live: you can now send it to candidates.", "success")
        return _back(job_id, "#candidates")
    flash("Questions saved.", "success")
    return _back(job_id, "#questions")


@bp.route("/jobs/<int:job_id>/status", methods=["POST"])
def set_status(job_id):
    job = _job_or_404(job_id)
    try:
        agent_job = client.sync(job)
        if request.form.get("to") == "closed":
            client.close(agent_job["id"])
            flash("Interview closed. No new candidates can start it.", "success")
        else:
            client.publish(agent_job["id"])
            flash("Interview reopened and live.", "success")
    except AgentError as exc:
        flash(f"Interview agent: {exc}", "danger")
    return _back(job_id)


@bp.route("/jobs/<int:job_id>/invite/<int:match_id>", methods=["POST"])
def invite(job_id, match_id):
    """The candidate's personal link. Name and email come from the candidate record, so they type nothing."""
    db, _, MatchResult = _his()
    m = db.get_or_404(MatchResult, match_id)
    if m.job_id != job_id:
        abort(404)
    if getattr(m.candidate, "is_internal", False):
        flash(f"{m.candidate.full_name} is an internal employee and doesn't need an interview. "
              "Assign them directly from the JD page.", "info")
        return _back(job_id, "#candidates")
    if not m.candidate.email:
        flash(f"{m.candidate.full_name} has no email address. Add one to their profile first.", "warning")
        return _back(job_id, "#candidates")
    try:
        out = client.invite(m.job, m.candidate.full_name, m.candidate.email)
    except AgentError as exc:
        flash(f"Interview: {exc}", "warning")
        return _back(job_id, "#candidates")
    if m.stage in ("Applied", "Identified", "Shortlisted", "Contacted"):
        m.stage = "Interview"
        db.session.commit()
    _audit("interview_invite", f"JD #{job_id} candidate #{m.candidate_id}: interview link created")
    flash(f"Interview link for {m.candidate.full_name} — send it to {m.candidate.email}: {out['interview_link']}", "success")
    return _back(job_id, "#candidates")
