"""Public careers page: no login. Shows published, open jobs and lets people apply with a resume."""
import json
import time
from collections import defaultdict, deque

from flask import Blueprint, Response, abort, flash, redirect, render_template, request, url_for

from ..extensions import db
from ..models import JobDescription, MatchResult, utcnow
from ..services.job_portals import experience_text, job_posting_jsonld, share_links
from ..services.matching import score_candidate
from ..services.search import upsert_candidate
from ..utils import audit, clean, public_url
from .candidates import _save_resume

bp = Blueprint("careers", __name__, url_prefix="/careers")

_recent = defaultdict(deque)  # ip -> timestamps of recent applications (simple spam brake)
MAX_PER_HOUR = 10


def _public_jobs():
    return JobDescription.query.filter_by(is_public=True, status="Open")


def _get_public_job(job_id):
    job = _public_jobs().filter_by(id=job_id).first()
    if not job:
        abort(404)
    return job


def _brand():
    """Company shown in the careers header: the saved default, else the company on the latest open job."""
    from ..models import AppSetting
    brand = AppSetting.get("default_company_name", "")
    if not brand:
        job = (_public_jobs().filter(JobDescription.company_name.isnot(None))
               .order_by(JobDescription.published_at.desc()).first())
        brand = job.company_name if job else ""
    return brand


def _posted_label(job):
    when = job.published_at or job.created_at
    days = (utcnow() - when).days
    return "Posted today" if days <= 0 else "Posted yesterday" if days == 1 else f"Posted {days} days ago"


def _is_new(job):
    return (utcnow() - (job.published_at or job.created_at)).days < 7


def _template_helpers():
    return {"experience_text": experience_text, "posted_label": _posted_label, "is_new": _is_new, "brand": _brand()}


@bp.route("/")
def index():
    q = clean(request.args.get("q"), 100)
    location = clean(request.args.get("location"), 100)
    emp_type = clean(request.args.get("type"), 50)
    exp = request.args.get("exp", type=float)
    all_jobs = _public_jobs().order_by(JobDescription.published_at.desc()).all()
    jobs = all_jobs
    if q:
        ql = q.lower()
        jobs = [j for j in jobs if ql in " ".join(filter(None, [j.title, j.company_name, j.location, j.department,
                                                                 j.required_skills, j.description])).lower()]
    if location:
        jobs = [j for j in jobs if (j.location or "").lower() == location.lower()]
    if emp_type:
        jobs = [j for j in jobs if j.employment_type == emp_type]
    if exp is not None:  # jobs a person with `exp` years can apply for
        jobs = [j for j in jobs if (j.min_experience or 0) <= exp and (j.max_experience is None or exp <= j.max_experience + 1)]
    locations = sorted({j.location for j in all_jobs if j.location})
    types = sorted({j.employment_type for j in all_jobs if j.employment_type})
    return render_template("careers/index.html", jobs=jobs, total=len(all_jobs), q=q, location=location,
                           emp_type=emp_type, exp=exp, locations=locations, types=types, **_template_helpers())


@bp.route("/<int:job_id>")
def job(job_id):
    job = _get_public_job(job_id)
    url = public_url("careers.job", job_id=job.id)
    others = [j for j in _public_jobs().order_by(JobDescription.published_at.desc()).limit(6).all() if j.id != job.id][:3]
    return render_template("careers/job.html", job=job, others=others, url=url, shares=share_links(job, url),
                           # "</" is escaped so JD text can never close the <script> tag early.
                           jsonld=json.dumps(job_posting_jsonld(job, url)).replace("</", "<\\/"),
                           **_template_helpers())


@bp.route("/feed.xml")
def feed():
    """XML job feed (the common Indeed-style format). Job aggregators that accept feeds pick up new jobs
    automatically after you register this URL with them once."""
    jobs = _public_jobs().order_by(JobDescription.published_at.desc()).all()
    xml = render_template("careers/feed.xml", jobs=jobs, public_url=public_url, now=utcnow(),
                          experience_text=experience_text, brand=_brand())
    return Response(xml, mimetype="application/xml")


@bp.route("/sitemap.xml")
def sitemap():
    jobs = _public_jobs().all()
    xml = render_template("careers/sitemap.xml", jobs=jobs, public_url=public_url)
    return Response(xml, mimetype="application/xml")


@bp.route("/<int:job_id>/apply", methods=["POST"])
def apply(job_id):
    job = _get_public_job(job_id)
    f = request.form
    if f.get("website"):  # hidden honeypot field: bots fill it, people don't
        return redirect(url_for("careers.thanks", job_id=job.id))

    ip = request.remote_addr or "?"
    now, hits = time.time(), _recent[ip]
    while hits and now - hits[0] > 3600:
        hits.popleft()
    if len(hits) >= MAX_PER_HOUR:
        flash("Too many applications from your network. Please try again later.", "danger")
        return redirect(url_for("careers.job", job_id=job.id))

    name, email = clean(f.get("full_name"), 150), clean(f.get("email"), 150).lower()
    phone = clean(f.get("phone"), 40)
    resume = request.files.get("resume")
    error = None
    if not name or not email or "@" not in email:
        error = "Please enter your name and a valid email."
    elif not resume or not resume.filename:
        error = "Please attach your resume (PDF, DOCX or TXT)."
    elif not f.get("consent"):
        error = "Please agree to the processing of your data to apply."
    if not error:
        try:
            stored, text, parsed, _notes = _save_resume(resume)
        except ValueError as e:
            error = str(e)
    if error:
        flash(error, "danger")
        return redirect(url_for("careers.job", job_id=job.id) + "#apply")

    # Everything read from the resume, with what the applicant typed taking priority.
    data = dict(parsed)
    data["skills"] = ", ".join(parsed.get("skills", []))
    data.update(full_name=name, email=email)
    for key, length in (("phone", 40), ("location", 150), ("current_title", 150), ("notice_period", 50)):
        if typed := clean(f.get(key), length):
            data[key] = typed
    cand, created = upsert_candidate(data, "career_site")
    cand.resume_filename, cand.resume_text = stored, text  # latest resume wins
    db.session.flush()

    m = MatchResult.query.filter_by(job_id=job.id, candidate_id=cand.id).first()
    res = score_candidate(cand, job)
    if not m:
        m = MatchResult(job_id=job.id, candidate_id=cand.id, stage="Applied", score=res["score"])
        db.session.add(m)
    elif m.stage == "Identified":
        m.stage = "Applied"
    m.applied_at = utcnow()  # latest application date (re-applying moves it to the top of Applications)
    m.rule_score = res["score"]
    if m.ai_score is None:
        m.score = res["score"]
    m.matched_skills = ", ".join(res["matched"])
    m.missing_skills = ", ".join(res["missing"])
    m.breakdown = json.dumps(res["breakdown"])
    hits.append(now)
    audit("careers_apply", f"{'New' if created else 'Existing'} candidate #{cand.id} applied to JD #{job.id}")
    return redirect(url_for("careers.thanks", job_id=job.id))


@bp.route("/<int:job_id>/thanks")
def thanks(job_id):
    job = db.get_or_404(JobDescription, job_id)
    return render_template("careers/thanks.html", job=job, **_template_helpers())
