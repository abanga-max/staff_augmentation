"""Connects Debasmita's candidate portal (aman_mahipal_debasmita_merge/candidate-portal) to this app.

The portal is a separate website for candidates (register, profile, resume, jobs, apply, my applications).
It talks to this app through a small API under /api/portal, protected by a shared key (PORTAL_API_KEY,
sent as the X-Portal-Key header):

  GET  /api/portal/jobs                 open jobs that are posted publicly (same ones as the careers page)
  POST /api/portal/apply                apply to a job: becomes a candidate + an "Applied" row on that JD,
                                        scored like a careers-page application, ready for TA and interviews
  GET  /api/portal/applications?email=  the candidate's applications with a candidate-friendly status
  POST /api/portal/withdraw             the candidate withdraws an application

Each application also carries "messages": the emails TA sent the candidate about it (status emails such as
Shortlisted / Offered / Hired, and interview invitations), so the candidate sees them in the portal too.

Status emails use the same mail account as the interview emails (INTERVIEW_MAIL_*) when the app's own
MAIL_* settings are empty, so one mail setup works for the whole app.

Without PORTAL_API_KEY the API is switched off (every call gets 404). Mahipal's code is not changed:
this reuses his resume reading, candidate matching and scoring.
"""
import hmac
import json
import os

from flask import Blueprint, abort, current_app, jsonify, request

bp = Blueprint("portal_bridge", __name__, url_prefix="/api/portal")

SOURCE = "candidate_portal"

# What the candidate sees for each pipeline stage (recruiter-only detail stays in this app).
STATUS = {"Applied": "Received", "Identified": "Received", "Screening": "Under review",
          "Shortlisted": "Under review", "Contacted": "Under review", "On Hold": "Under review",
          "Interview": "Interview", "Offered": "Offer", "Hired": "Hired", "Assigned": "Hired",
          "Rejected": "Not selected"}
WITHDRAWN = "[Withdrawn by the candidate"


def _model():
    """The bridge's own table: a copy of each status email, for the candidate's portal."""
    global CandidateMessage
    if CandidateMessage is None:
        from app.extensions import db
        from app.models import utcnow

        class _CandidateMessage(db.Model):
            __tablename__ = "candidate_messages"
            id = db.Column(db.Integer, primary_key=True)
            match_id = db.Column(db.Integer, nullable=False, index=True)   # match_results.id (candidate x JD)
            subject = db.Column(db.String(300), nullable=False)
            body = db.Column(db.Text, nullable=False)
            created_at = db.Column(db.DateTime, default=utcnow)
        CandidateMessage = _CandidateMessage
    return CandidateMessage


CandidateMessage = None


def save_message(match, subject, body):
    """Called when TA sends a status email; the caller commits."""
    from app.extensions import db
    db.session.add(_model()(match_id=match.id, subject=subject, body=body))


def _share_mail_settings(app):
    """Let Mahipal's status emails send through the interview mail account if MAIL_* isn't set."""
    from email.utils import parseaddr
    c = app.config
    if c.get("TESTING") or c.get("MAIL_SERVER") or not c.get("INTERVIEW_MAIL_SERVER"):
        return
    c["MAIL_SERVER"] = c["INTERVIEW_MAIL_SERVER"]
    c["MAIL_PORT"] = int(c.get("INTERVIEW_MAIL_PORT") or 587)
    c["MAIL_USERNAME"] = c.get("INTERVIEW_MAIL_USERNAME") or ""
    c["MAIL_PASSWORD"] = c.get("INTERVIEW_MAIL_PASSWORD") or ""
    c["MAIL_DEFAULT_SENDER"] = parseaddr(c.get("INTERVIEW_MAIL_FROM") or "")[1] or c["MAIL_USERNAME"]
    tls = str(c.get("INTERVIEW_MAIL_TLS") or "1").strip().lower() not in ("0", "false", "no", "off")
    c["MAIL_USE_TLS"], c["MAIL_USE_SSL"] = tls, False


def register(app):
    app.config.setdefault("PORTAL_API_KEY", os.environ.get("PORTAL_API_KEY", ""))
    _share_mail_settings(app)
    from app.extensions import db as _db
    with app.app_context():
        _model().__table__.create(bind=_db.engine, checkfirst=True)
    from app.services.sources import IMPORT_SOURCES
    IMPORT_SOURCES.setdefault(SOURCE, "Candidate Portal")   # so applicants show as "Candidate Portal"
    from app.extensions import csrf
    csrf.exempt(bp)   # called server-to-server with the shared key, not from a browser form
    app.register_blueprint(bp)


@bp.before_request
def _check_key():
    key = current_app.config.get("PORTAL_API_KEY") or ""
    if not key:
        abort(404)
    if not hmac.compare_digest(request.headers.get("X-Portal-Key", ""), key):
        abort(401)


def _models():
    from app.extensions import db
    from app.models import JobDescription, MatchResult
    return db, JobDescription, MatchResult


def _public_jobs():
    _, JobDescription, _ = _models()
    return JobDescription.query.filter_by(is_public=True, status="Open")


def _job_dict(j):
    skills = ", ".join(s for s in [j.required_skills, j.preferred_skills] if s)
    return {"id": j.id, "title": j.title, "company": j.company_name or "", "department": j.department or "",
            "location": j.location or "", "employment_type": j.employment_type or "",
            "min_experience": j.min_experience, "max_experience": j.max_experience,
            "required_skills": j.required_skills or "", "skills": skills, "description": j.description or "",
            "posted_at": (j.published_at or j.created_at).isoformat() if (j.published_at or j.created_at) else None}


@bp.route("/jobs")
def jobs():
    _, JobDescription, _ = _models()
    rows = _public_jobs().order_by(JobDescription.published_at.desc()).all()
    return jsonify([_job_dict(j) for j in rows])


def _years(text):
    """'5 years', '5.5', '7+ yrs' -> 5.0 / 5.5 / 7.0; anything else -> None."""
    import re
    m = re.search(r"\d+(\.\d+)?", text or "")
    return float(m.group()) if m else None


@bp.route("/apply", methods=["POST"])
def apply():
    from app.models import utcnow
    from app.routes.candidates import _save_resume
    from app.services.matching import score_candidate
    from app.services.search import upsert_candidate
    from app.utils import audit, clean

    db, _, MatchResult = _models()
    f = request.form
    job = _public_jobs().filter_by(id=f.get("job_id", type=int)).first()
    if not job:
        return jsonify(error="This job is no longer open."), 404
    name, email = clean(f.get("full_name"), 150), clean(f.get("email"), 150).lower()
    if not name or "@" not in email:
        return jsonify(error="Name and a valid email are required."), 400

    data, stored, text = {}, None, None
    resume = request.files.get("resume")
    if resume and resume.filename:
        try:
            stored, text, parsed, _notes = _save_resume(resume)
        except ValueError as e:
            return jsonify(error=str(e)), 400
        data = dict(parsed)
        data["skills"] = ", ".join(parsed.get("skills", []))
    # What the candidate typed in the portal takes priority over what was read from the resume.
    data.update(full_name=name, email=email)
    if phone := clean(f.get("phone"), 40):
        data["phone"] = phone
    if typed := clean(f.get("skills"), 2000):
        data["skills"] = ", ".join(s for s in [data.get("skills"), typed] if s)
    if (years := _years(f.get("experience"))) is not None:
        data["total_experience"] = years

    cand, created = upsert_candidate(data, SOURCE)
    if stored:
        cand.resume_filename, cand.resume_text = stored, text   # latest resume wins
    if f.get("account_type") == "Internal":
        cand.is_internal = True
    db.session.flush()

    m = MatchResult.query.filter_by(job_id=job.id, candidate_id=cand.id).first()
    res = score_candidate(cand, job)
    if not m:
        m = MatchResult(job_id=job.id, candidate_id=cand.id, stage="Applied", score=res["score"])
        db.session.add(m)
    elif m.stage == "Identified" or (m.notes or "").startswith(WITHDRAWN):
        m.stage = "Applied"   # applying again after being found by search, or after withdrawing
        if (m.notes or "").startswith(WITHDRAWN):
            m.notes = (m.notes.split("\n", 1)[1] if "\n" in m.notes else "") or None
    m.applied_at = utcnow()
    m.rule_score = res["score"]
    if m.ai_score is None:
        m.score = res["score"]
    m.matched_skills = ", ".join(res["matched"])
    m.missing_skills = ", ".join(res["missing"])
    m.breakdown = json.dumps(res["breakdown"])
    audit("portal_apply", f"{'New' if created else 'Existing'} candidate #{cand.id} applied to JD #{job.id} "
                          "through the candidate portal")
    return jsonify(ok=True, application_id=m.id, status=_status(m))


def _status(m):
    if (m.notes or "").startswith(WITHDRAWN):
        return "Withdrawn"
    return STATUS.get(m.stage, "Under review")


def _matches_for(email):
    from app.models import Candidate
    db, _, MatchResult = _models()
    email = (email or "").strip().lower()
    if "@" not in email:
        abort(400)
    ids = [c.id for c in Candidate.query.filter(db.func.lower(Candidate.email) == email)]
    if not ids:
        return []
    # Only what the candidate applied for (not JDs where TA found them by search).
    return (MatchResult.query.filter(MatchResult.candidate_id.in_(ids), MatchResult.applied_at.isnot(None))
            .order_by(MatchResult.applied_at.desc()).all())


def _messages(m):
    """Emails sent to the candidate about this application, newest first."""
    rows = [(x.created_at, x.subject, x.body) for x in _model().query.filter_by(match_id=m.id)]
    try:   # interview invitations sent from the app (interview plug-in)
        from interview_plugin.models import InterviewEmail
        rows += [(x.created_at, x.subject, x.body)
                 for x in InterviewEmail.query.filter_by(match_id=m.id, method="sent")]
    except ImportError:
        pass
    rows.sort(key=lambda r: r[0] or m.applied_at, reverse=True)
    return [{"sent_at": t.isoformat() if t else None, "subject": s, "body": b} for t, s, b in rows]


@bp.route("/applications")
def applications():
    out = []
    for m in _matches_for(request.args.get("email")):
        j = m.job
        out.append({"id": m.id, "job_id": j.id, "title": j.title, "company": j.company_name or "",
                    "department": j.department or "", "location": j.location or "",
                    "applied_at": m.applied_at.isoformat() if m.applied_at else None, "status": _status(m),
                    "messages": _messages(m)})
    return jsonify(out)


@bp.route("/withdraw", methods=["POST"])
def withdraw():
    from app.models import utcnow
    from app.utils import audit
    db, _, _ = _models()
    m = next((x for x in _matches_for(request.form.get("email")) if x.id == request.form.get("id", type=int)), None)
    if m is None:
        return jsonify(error="Application not found."), 404
    if _status(m) == "Withdrawn":
        return jsonify(ok=True, status="Withdrawn")
    if m.stage in ("Hired", "Assigned"):
        return jsonify(error="This application can't be withdrawn here. Please contact the recruiter."), 400
    m.notes = f"{WITHDRAWN} through the portal on {utcnow():%d %b %Y}; stage was {m.stage}]" + \
              (f"\n{m.notes}" if m.notes else "")
    m.stage = "Rejected"
    audit("portal_withdraw", f"Candidate #{m.candidate_id} withdrew from JD #{m.job_id} through the candidate portal")
    return jsonify(ok=True, status="Withdrawn")
