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
    from .models import InterviewEmail
    emails = {}
    for e in InterviewEmail.query.filter_by(job_id=job.id).order_by(InterviewEmail.created_at.desc()):
        emails.setdefault(e.match_id, e)
    return render_template("interview_plugin/builder.html", job=job, agent_job=agent_job, error=error,
                           settings=settings, matches=matches, by_email=by_email, others=others, emails=emails,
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
                           agent_url=current_app.config["INTERVIEW_AGENT_URL"],
                           answered=sum(1 for q in iv.get("questions") or [] if q.get("answer")),
                           serious=SERIOUS_FLAGS)


SERIOUS_FLAGS = {"multiple_faces", "phone", "voice_no_lips"}
MEDIA_KINDS = {"video", "audio", "snapshot"}


@bp.route("/media/<int:answer_id>/<kind>")
@bp.route("/media/<int:answer_id>/<kind>/<int:n>")
def media(answer_id, kind, n=None):
    """Recordings and snapshots, passed through from the interview agent (logged-in users only)."""
    if kind not in MEDIA_KINDS or (kind == "snapshot") != (n is not None):
        abort(404)
    r = client.media(answer_id, kind, n, request.headers.get("Range"))
    if r is None:
        abort(404)
    keep = ("Content-Type", "Content-Length", "Content-Range", "Accept-Ranges", "Last-Modified", "ETag")
    headers = {k: r.headers[k] for k in keep if k in r.headers}
    headers["Cache-Control"] = "private, no-store"

    def body():
        try:
            yield from r.iter_content(64 * 1024)
        finally:
            r.close()
    return current_app.response_class(body(), status=r.status_code, headers=headers, direct_passthrough=True)


@bp.route("/report/<int:interview_id>/evaluate", methods=["POST"])
def re_evaluate(interview_id):
    try:
        client.evaluate(interview_id)
        flash("Scoring again. This page refreshes when it's done.", "info")
    except AgentError as exc:
        flash(f"Interview agent: {exc}", "warning")
    job_id = request.form.get("job", type=int)
    return redirect(url_for("interviews.report", interview_id=interview_id, job=job_id))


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
        return redirect(_safe_next() or url_for("interviews.builder", job_id=job_id) + "#candidates")
    try:
        out = client.invite(m.job, m.candidate.full_name, m.candidate.email)
    except AgentError as exc:
        flash(f"Interview: {exc}", "warning")
        return redirect(_safe_next() or url_for("interviews.builder", job_id=job_id) + "#candidates")
    if m.stage in ("Applied", "Identified", "Shortlisted", "Contacted"):
        m.stage = "Interview"
        db.session.commit()
    _audit("interview_invite", f"JD #{job_id} candidate #{m.candidate_id}: interview link created")
    if out.get("resumed"):
        flash(f"{m.candidate.full_name} already has an interview for this job, so they keep the same link. "
              "Nothing new was created.", "info")
    return redirect(url_for("interviews.email", job_id=job_id, match_id=m.id, next=_safe_next()))


# ----- invitation email -----

def _safe_next():
    nxt = request.values.get("next") or ""
    return nxt if nxt.startswith("/") and not nxt.startswith("//") else ""


def _attempt_for(job, email):
    """The candidate's latest interview attempt for this JD (by email), or None."""
    email = (email or "").lower()
    return next((r for r in client.results(job) if (r.get("candidate_email") or "").lower() == email), None)


@bp.route("/jobs/<int:job_id>/email/<int:match_id>", methods=["GET", "POST"])
def email(job_id, match_id):
    """Write and send (or copy) the candidate's invitation, and see what was sent before.
    Without ?round= it's the AI interview invitation; with ?round=<id> it's the invitation to that round."""
    from flask_login import current_user
    from . import mailer
    from .models import InterviewEmail, InterviewRound
    db, _, MatchResult = _his()
    m = db.get_or_404(MatchResult, match_id)
    if m.job_id != job_id:
        abort(404)
    back = _safe_next() or url_for("interviews.builder", job_id=job_id) + "#candidates"
    c = m.candidate
    rnd = None
    if request.values.get("round"):
        rnd = db.session.get(InterviewRound, request.values.get("round", type=int))
        if rnd is None or rnd.match_id != m.id:
            abort(404)
        if not c.email:
            flash(f"{c.full_name} has no email address. Add one to their profile first.", "warning")
            return redirect(back)
        attempt = None
    else:
        try:
            attempt = _attempt_for(m.job, c.email)
        except AgentError as exc:
            flash(f"Interview agent: {exc}", "warning")
            return redirect(back)
        if attempt is None:
            flash(f"{c.full_name} hasn't been sent an interview yet. Press Send interview first.", "warning")
            return redirect(back)

    if request.method == "POST":
        method = request.form.get("method", "sent")
        subject = (request.form.get("subject") or "").strip()[:300]
        body = (request.form.get("body") or "").strip()
        if method not in InterviewEmail.METHODS or not subject or not body:
            abort(400)
        if method == "sent":
            if not mailer.configured():
                flash("Sending from the app isn't set up yet. Use Copy message and paste it into your own email.", "warning")
                return redirect(request.full_path)
            try:
                files = []
                if rnd and rnd.scheduled_at:   # the "Add to calendar" file goes with every round invitation
                    files.append((f"interview-round-{rnd.number}.ics",
                                  mailer.round_ics(rnd, m.job.title, c.full_name), "text", "calendar"))
                mailer.send(c.email, subject, body, reply_to=getattr(current_user, "email", None), attachments=files)
            except Exception as exc:   # SMTP problems: show them, don't log it as sent
                flash(f"The email couldn't be sent: {exc}", "danger")
                return redirect(request.full_path)
        db.session.add(InterviewEmail(match_id=m.id, job_id=job_id, candidate_id=c.id,
                                      interview_id=attempt["interview_id"] if attempt else None,
                                      to_email=c.email, subject=subject, body=body, method=method,
                                      sent_by_id=current_user.id, sent_by_name=current_user.full_name))
        db.session.commit()
        what = f"round {rnd.number} invitation" if rnd else "invitation"
        _audit("interview_email", f"JD #{job_id} candidate #{c.id}: {what} {method}")
        if method != "sent":
            return ("", 204)   # copying happens in the browser; this only records it
        flash(f"{what.capitalize()} emailed to {c.full_name} ({c.email}).", "success")
        return redirect(back)

    iv = {}
    if rnd:
        subject, body = mailer.round_message(c.full_name, m.job.title, rnd, current_user.full_name)
    else:
        try:
            iv = client.interview(attempt["interview_id"]) or {}
            cfg = client.settings()
        except AgentError as exc:
            flash(f"Interview agent: {exc}", "warning")
            return redirect(back)
        subject, body = mailer.default_message(c.full_name, m.job.title, attempt["interview_link"],
                                               len(iv.get("questions") or []), iv.get("estimated_minutes") or "15",
                                               iv.get("expires_at"), cfg.get("camera_required", True),
                                               cfg.get("proctoring", True), current_user.full_name)
    history = (InterviewEmail.query.filter_by(match_id=m.id)
               .order_by(InterviewEmail.created_at.desc()).all())
    return render_template("interview_plugin/email.html", m=m, c=c, job=m.job, attempt=attempt, iv=iv, rnd=rnd,
                           subject=subject, body=body, history=history, back=back,
                           can_send=mailer.configured(), next=_safe_next())


# ----- rounds -----

def _match_or_404(match_id):
    db, _, MatchResult = _his()
    return db, db.get_or_404(MatchResult, match_id)


def _sync_ai_round(db, m, attempt):
    """Round for the AI screening, kept in step with the agent: added when the interview is sent,
    and waiting for the recruiter's decision once it's scored."""
    from .models import InterviewRound
    if attempt is None:
        return
    r = InterviewRound.query.filter_by(match_id=m.id, kind="ai", interview_id=attempt["interview_id"]).first()
    if r is None:
        last = db.session.query(db.func.max(InterviewRound.number)).filter_by(match_id=m.id).scalar() or 0
        r = InterviewRound(match_id=m.id, job_id=m.job_id, candidate_id=m.candidate_id, number=last + 1,
                           kind="ai", interview_id=attempt["interview_id"], status="scheduled")
        db.session.add(r)
    if r.status == "scheduled" and attempt.get("overall_score") is not None:
        r.status = "pending"
    db.session.commit()


@bp.route("/rounds/<int:match_id>")
def rounds(match_id):
    """A candidate's interview rounds for one JD: the AI screening, then rounds the recruiter schedules."""
    from .models import InterviewRound
    db, m = _match_or_404(match_id)
    attempt, error = None, None
    if m.candidate.email:
        try:
            attempt = _attempt_for(m.job, m.candidate.email)
        except AgentError as exc:
            error = str(exc)
    _sync_ai_round(db, m, attempt)
    items = InterviewRound.query.filter_by(match_id=m.id).order_by(InterviewRound.number).all()
    next_number = (items[-1].number + 1) if items else 1
    return render_template("interview_plugin/rounds.html", m=m, c=m.candidate, job=m.job, rounds=items,
                           attempt=attempt, error=error, next_number=next_number, kinds=InterviewRound.KINDS,
                           results=InterviewRound.RESULTS, back=_safe_next())


@bp.route("/rounds/<int:match_id>/add", methods=["POST"])
def add_round(match_id):
    from datetime import datetime
    from flask_login import current_user
    from .models import InterviewRound
    db, m = _match_or_404(match_id)
    kind = request.form.get("kind", "live")
    if kind not in InterviewRound.KINDS or kind == "ai":
        abort(400)
    try:
        when = datetime.strptime(request.form.get("scheduled_at", ""), "%Y-%m-%dT%H:%M")
    except ValueError:
        flash("Pick a date and time for the round.", "warning")
        return redirect(url_for("interviews.rounds", match_id=m.id))
    link = (request.form.get("meeting_link") or "").strip()[:500]
    if link and not link.startswith(("https://", "http://")):
        flash("The meeting link should start with https://", "warning")
        return redirect(url_for("interviews.rounds", match_id=m.id))
    last = db.session.query(db.func.max(InterviewRound.number)).filter_by(match_id=m.id).scalar() or 0
    r = InterviewRound(match_id=m.id, job_id=m.job_id, candidate_id=m.candidate_id, number=last + 1, kind=kind,
                       scheduled_at=when, duration_minutes=_int(request.form.get("duration"), 45, 5, 480),
                       interviewer=(request.form.get("interviewer") or "").strip()[:150] or None,
                       meeting_link=link or None, notes=(request.form.get("notes") or "").strip() or None,
                       created_by_name=current_user.full_name)
    db.session.add(r)
    if m.stage in ("Applied", "Identified", "Shortlisted", "Contacted"):
        m.stage = "Interview"
    db.session.commit()
    _audit("interview_round", f"JD #{m.job_id} candidate #{m.candidate_id}: round {r.number} scheduled")
    if request.form.get("action") == "email":
        return redirect(url_for("interviews.email", job_id=m.job_id, match_id=m.id, round=r.id,
                                next=url_for("interviews.rounds", match_id=m.id)))
    flash(f"Round {r.number} scheduled for {r.scheduled_at.strftime('%a %d %b, %H:%M')}.", "success")
    return redirect(url_for("interviews.rounds", match_id=m.id))


@bp.route("/rounds/round/<int:round_id>/calendar.ics")
def round_calendar(round_id):
    """Download the round's "Add to calendar" file (for the interviewer, or to attach by hand)."""
    from . import mailer
    from .models import InterviewRound
    db, _, MatchResult = _his()
    r = db.get_or_404(InterviewRound, round_id)
    if r.kind == "ai" or not r.scheduled_at:
        abort(404)
    m = db.get_or_404(MatchResult, r.match_id)
    ics = mailer.round_ics(r, m.job.title, m.candidate.full_name)
    resp = current_app.response_class(ics, mimetype="text/calendar")
    resp.headers["Content-Disposition"] = f'attachment; filename="interview-round-{r.number}.ics"'
    resp.headers["Cache-Control"] = "private, no-store"
    return resp


@bp.route("/rounds/round/<int:round_id>", methods=["POST"])
def update_round(round_id):
    from .models import InterviewRound
    db, _, _ = _his()
    r = db.get_or_404(InterviewRound, round_id)
    status = request.form.get("status")
    if request.form.get("action") == "delete" and r.kind != "ai":
        db.session.delete(r)
        db.session.commit()
        flash(f"Round {r.number} removed.", "info")
        return redirect(url_for("interviews.rounds", match_id=r.match_id))
    if status not in InterviewRound.RESULTS:
        abort(400)
    r.status = status
    if "notes" in request.form:
        r.notes = (request.form.get("notes") or "").strip() or None
    db.session.commit()
    _audit("interview_round", f"JD #{r.job_id} candidate #{r.candidate_id}: round {r.number} -> {status}")
    flash(f"Round {r.number}: {r.status_label}.", "success")
    return redirect(url_for("interviews.rounds", match_id=r.match_id))


# ----- applications -----

@bp.route("/applications")
def applications():
    """Every candidate x JD in the pipeline (applied through the careers page or found by search),
    with their interview, its score, and the invitation emails."""
    from app.models import Candidate, JobDescription
    from .models import InterviewEmail
    db, _, MatchResult = _his()
    stage = request.args.get("stage", "")
    job_filter = request.args.get("job", type=int)
    q = (request.args.get("q") or "").strip()

    query = MatchResult.query.join(Candidate).join(JobDescription)
    if stage in MatchResult.STAGES:
        query = query.filter(MatchResult.stage == stage)
    if job_filter:
        query = query.filter(MatchResult.job_id == job_filter)
    if q:
        like = f"%{q}%"
        query = query.filter(db.or_(Candidate.full_name.ilike(like), Candidate.email.ilike(like),
                                    Candidate.current_title.ilike(like)))
    rows = query.order_by(MatchResult.updated_at.desc()).limit(500).all()

    error, agent_jobs, attempts = None, {}, {}
    try:
        agent_jobs = client.all_jobs()
        for job in {r.job for r in rows}:
            if client.jd_id(job) in agent_jobs:
                for a in client.results(job):   # latest first: keep the newest attempt per email
                    attempts.setdefault((job.id, (a.get("candidate_email") or "").lower()), a)
    except AgentError as exc:
        error = str(exc)
    from .models import InterviewRound
    for m in rows:   # the AI screening counts as a round once it's been sent
        _sync_ai_round(db, m, attempts.get((m.job_id, (m.candidate.email or "").lower())))
    rounds = {}
    if rows:
        for r in (InterviewRound.query.filter(InterviewRound.match_id.in_([m.id for m in rows]))
                  .order_by(InterviewRound.number)):
            rounds.setdefault(r.match_id, []).append(r)
    emails = {}
    if rows:
        for e in (InterviewEmail.query.filter(InterviewEmail.match_id.in_([r.id for r in rows]))
                  .order_by(InterviewEmail.created_at.desc())):
            emails.setdefault(e.match_id, e)
    stage_counts = dict(db.session.query(MatchResult.stage, db.func.count(MatchResult.id))
                        .group_by(MatchResult.stage).all())
    return render_template("interview_plugin/applications.html", rows=rows, stage=stage, job_filter=job_filter,
                           q=q, stages=MatchResult.STAGES, stage_counts=stage_counts,
                           jobs=JobDescription.query.order_by(JobDescription.title).all(),
                           agent_jobs=agent_jobs, attempts=attempts, emails=emails, rounds=rounds, error=error,
                           jd_id=client.jd_id)
