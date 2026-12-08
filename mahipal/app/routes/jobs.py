import csv
import io

from flask import Blueprint, Response, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required

from ..extensions import db
import json

from ..models import AppSetting, Candidate, JobDescription, JobPosting, MatchResult, utcnow
from ..services import job_portals
from ..services import ai
from ..services import interview_agent
from ..services.matching import job_skills
from ..services.search import ai_is_stale, ai_rescore, run_search
from ..services.skills import extract_skills, normalize_list
from ..services.sources import REGISTRY, ready_sources, source_label
from ..utils import admin_required, audit, clean, is_local_url, public_url, to_float

bp = Blueprint("jobs", __name__, url_prefix="/jobs")


@bp.before_request
@login_required
def _guard():
    pass


@bp.route("/")
def list_jobs():
    status = request.args.get("status", "")
    q = JobDescription.query
    if status in JobDescription.STATUSES:
        q = q.filter_by(status=status)
    jobs = q.order_by(JobDescription.created_at.desc()).all()
    counts = dict(db.session.query(MatchResult.job_id, db.func.count(MatchResult.id)).group_by(MatchResult.job_id).all())
    return render_template("jobs/list.html", jobs=jobs, counts=counts, status=status,
                           statuses=JobDescription.STATUSES)


def _apply(job, form):
    job.title = clean(form.get("title"), 150)
    job.company_name = clean(form.get("company_name"), 150) or None
    job.department = clean(form.get("department"), 100) or None
    job.location = clean(form.get("location"), 150) or None
    job.employment_type = clean(form.get("employment_type"), 50) or None
    job.min_experience = to_float(form.get("min_experience"))
    job.max_experience = to_float(form.get("max_experience"))
    job.description = clean(form.get("description"))
    req = [s for s in form.get("required_skills", "").split(",") if s.strip()]
    if not req:  # auto-extract from the JD text
        req = extract_skills(f"{job.title}\n{job.description}")
    job.required_skills = ", ".join(normalize_list(req)) or None
    pref = [s for s in form.get("preferred_skills", "").split(",") if s.strip()]
    job.preferred_skills = ", ".join(normalize_list(pref)) or None
    status = form.get("status", "Open")
    job.status = status if status in JobDescription.STATUSES else "Open"


def _sync_interview(job, quiet=False):
    """Send the JD to the AI Interview Agent so it can draft interview questions for it."""
    if not interview_agent.enabled():
        return None
    try:
        st = interview_agent.sync_job(job)
    except interview_agent.InterviewAgentError as exc:
        flash(f"Interview agent: {exc}", "warning")
        return None
    if not quiet:
        flash(f"Sent to the interview agent. Interview status: {st['interview_status'].replace('_', ' ')}.", "success")
    return st


@bp.route("/new", methods=["GET", "POST"])
def new_job():
    form = request.form
    if request.method == "POST":
        job = JobDescription(created_by_id=current_user.id)
        _apply(job, form)
        if not job.title or not job.description:
            flash("Title and job description are required.", "danger")
            return render_template("jobs/form.html", job=None, form=form, statuses=JobDescription.STATUSES)
        db.session.add(job)
        db.session.flush()
        if job.company_name:  # pre-fill the next JD with the same company
            AppSetting.put("default_company_name", job.company_name)
        audit("job_create", f"Created JD #{job.id} {job.title}")
        flash("Job description saved. Review the extracted skills, then run a candidate search.", "success")
        _sync_interview(job, quiet=True)
        return redirect(url_for("jobs.detail", job_id=job.id))
    return render_template("jobs/form.html", job=None, form=form, statuses=JobDescription.STATUSES,
                           default_company=AppSetting.get("default_company_name", ""))


@bp.route("/extract-skills", methods=["POST"])
def extract():
    """AJAX helper for the JD form: suggest skills from pasted JD text."""
    return {"skills": extract_skills(request.form.get("text", ""))}


@bp.route("/<int:job_id>/edit", methods=["GET", "POST"])
def edit(job_id):
    job = db.get_or_404(JobDescription, job_id)
    form = request.form
    if request.method == "POST":
        _apply(job, form)
        if not job.title or not job.description:
            db.session.rollback()
            flash("Title and job description are required.", "danger")
            return redirect(url_for("jobs.edit", job_id=job_id))
        audit("job_update", f"Updated JD #{job.id} {job.title}")
        flash("Job description updated. Re-run the search to refresh scores.", "success")
        _sync_interview(job, quiet=True)
        return redirect(url_for("jobs.detail", job_id=job.id))
    return render_template("jobs/form.html", job=job, form=form, statuses=JobDescription.STATUSES)


@bp.route("/<int:job_id>/delete", methods=["POST"])
@admin_required
def delete(job_id):
    job = db.get_or_404(JobDescription, job_id)
    title = job.title
    db.session.delete(job)
    audit("job_delete", f"Deleted JD #{job_id} {title}")
    flash(f"Job '{title}' deleted (candidates are kept).", "success")
    return redirect(url_for("jobs.list_jobs"))


@bp.route("/<int:job_id>")
def detail(job_id):
    job = db.get_or_404(JobDescription, job_id)
    q = MatchResult.query.filter_by(job_id=job.id).join(Candidate)
    stage = request.args.get("stage", "")
    source = request.args.get("source", "")
    min_score = to_float(request.args.get("min_score"))
    if stage in MatchResult.STAGES:
        q = q.filter(MatchResult.stage == stage)
    if source:
        q = q.filter(Candidate.source == source)
    if min_score is not None:
        q = q.filter(MatchResult.score >= min_score)
    matches = q.order_by(MatchResult.score.desc()).limit(500).all()
    req, pref = job_skills(job)
    match_sources = [s for (s,) in db.session.query(Candidate.source).join(MatchResult)
                     .filter(MatchResult.job_id == job.id).distinct().all()]
    stage_counts = dict(db.session.query(MatchResult.stage, db.func.count(MatchResult.id))
                        .filter(MatchResult.job_id == job.id).group_by(MatchResult.stage).all())
    interview = {"enabled": interview_agent.enabled(), "status": None, "results": {}, "error": None}
    if interview["enabled"]:
        try:
            interview["status"] = interview_agent.status(job)
            if interview["status"]:
                interview["results"] = interview_agent.results(job)
        except interview_agent.InterviewAgentError as exc:
            interview["error"] = str(exc)
    return render_template("jobs/detail.html", job=job, matches=matches, req=req, pref=pref, interview=interview,
                           ready=ready_sources(), all_sources=REGISTRY, source_label=source_label,
                           stages=MatchResult.STAGES, stage_counts=stage_counts, match_sources=match_sources,
                           args=request.args, ai_settings=ai.get_settings(), analysis=job.ai_analysis_dict,
                           ai_is_stale=ai_is_stale)


@bp.route("/<int:job_id>/search", methods=["POST"])
def search(job_id):
    job = db.get_or_404(JobDescription, job_id)
    keys = [k for k in request.form.getlist("sources") if k in REGISTRY]
    include_internal = bool(request.form.get("internal"))
    use_ai = bool(request.form.get("use_ai"))
    if not keys and not include_internal:
        flash("Select at least one source.", "warning")
        return redirect(url_for("jobs.detail", job_id=job.id))
    run = run_search(job, keys, current_user.id, include_internal=include_internal, use_ai=use_ai)
    audit("job_search", f"JD #{job.id}: sources={run.sources} fetched={run.fetched} new={run.new_candidates} "
                        f"matched={run.matched} ai_evaluated={run.ai_evaluated}")
    msg = (f"Search complete: {run.fetched} profiles fetched from external sources, {run.new_candidates} new "
           f"candidates saved to the database, {run.matched} candidates matched.")
    if use_ai:
        msg += f" AI evaluated {run.ai_evaluated} candidate(s)."
    flash(msg, "success")
    for name, err in run.error_dict.items():
        flash(f"{name}: {err}", "warning")
    return redirect(url_for("jobs.detail", job_id=job.id))


@bp.route("/<int:job_id>/match/<int:match_id>", methods=["POST"])
def update_match(job_id, match_id):
    m = db.get_or_404(MatchResult, match_id)
    if m.job_id != job_id:
        return redirect(url_for("jobs.detail", job_id=job_id))
    stage = request.form.get("stage")
    if stage in MatchResult.STAGES:
        m.stage = stage
    if "notes" in request.form:
        m.notes = clean(request.form.get("notes"), 2000) or None
    audit("match_update", f"JD #{job_id} candidate #{m.candidate_id} -> {m.stage}")
    return redirect(request.referrer or url_for("jobs.detail", job_id=job_id))


@bp.route("/<int:job_id>/interview/sync", methods=["POST"])
def interview_sync(job_id):
    job = db.get_or_404(JobDescription, job_id)
    if _sync_interview(job):
        audit("interview_sync", f"JD #{job.id} sent to the interview agent")
    return redirect(url_for("jobs.detail", job_id=job.id) + "#interview")


@bp.route("/<int:job_id>/match/<int:match_id>/interview", methods=["POST"])
def interview_invite(job_id, match_id):
    """Get the candidate's personal interview link. Their name and email come from here, so they type nothing."""
    m = db.get_or_404(MatchResult, match_id)
    if m.job_id != job_id:
        return redirect(url_for("jobs.detail", job_id=job_id))
    try:
        out = interview_agent.invite(m.job, m.candidate)
    except interview_agent.InterviewAgentError as exc:
        flash(f"Interview: {exc}", "warning")
        return redirect(url_for("jobs.detail", job_id=job_id) + f"#m-{m.id}")
    if m.stage in ("Applied", "Identified", "Shortlisted", "Contacted"):
        m.stage = "Interview"
    audit("interview_invite", f"JD #{job_id} candidate #{m.candidate_id} interview link created")
    flash(f"Interview link for {m.candidate.full_name} (send it to {m.candidate.email}): {out['interview_link']}", "success")
    return redirect(url_for("jobs.detail", job_id=job_id) + f"#m-{m.id}")


@bp.route("/<int:job_id>/export.csv")
def export(job_id):
    job = db.get_or_404(JobDescription, job_id)
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["job_title", "company", "score", "ai_verdict", "ai_summary", "rule_score", "stage", "name", "email", "phone", "title", "current_company", "location", "experience",
                "source", "matched_skills", "missing_skills", "profile", "notes"])
    for m in sorted(job.matches, key=lambda x: -x.score):
        c = m.candidate
        w.writerow([job.title, job.company_name or "", m.score, m.ai_verdict or "", m.ai_summary or "",
                    m.rule_score if m.rule_score is not None else "", m.stage, c.full_name, c.email or "", c.phone or "", c.current_title or "",
                    c.current_company or "", c.location or "", c.total_experience or "", source_label(c.source),
                    m.matched_skills or "", m.missing_skills or "", c.linkedin_url or c.profile_url or "",
                    m.notes or ""])
    name = "".join(ch if ch.isalnum() else "_" for ch in job.title)[:40]
    return Response(buf.getvalue(), mimetype="text/csv",
                    headers={"Content-Disposition": f"attachment; filename=matches_{name}.csv"})


# ---------------- AI ----------------
@bp.route("/<int:job_id>/ai/analyze", methods=["POST"])
def ai_analyze(job_id):
    job = db.get_or_404(JobDescription, job_id)
    settings = ai.get_settings()
    if not settings.ready:
        flash("AI matching is not configured. An admin can set it up under Admin > AI Matching.", "warning")
        return redirect(url_for("jobs.detail", job_id=job.id))
    try:
        data, usage = ai.analyze_jd(job, settings)
    except ai.AIError as e:
        flash(f"AI analysis failed: {e}", "danger")
        return redirect(url_for("jobs.detail", job_id=job.id))
    # Store without bumping updated_at, so existing AI evaluations don't go stale just from analysing.
    db.session.execute(db.update(JobDescription).where(JobDescription.id == job.id).values(
        ai_analysis=json.dumps(data), ai_analyzed_at=utcnow(), updated_at=job.updated_at))
    audit("job_ai_analyze", f"JD #{job.id} analysed ({usage['input']}+{usage['output']} tokens)")
    flash("AI analysis ready. Review it below and click Apply to update the JD's skills and experience.", "success")
    return redirect(url_for("jobs.detail", job_id=job.id))


@bp.route("/<int:job_id>/ai/apply", methods=["POST"])
def ai_apply(job_id):
    job = db.get_or_404(JobDescription, job_id)
    data = job.ai_analysis_dict
    if not data:
        flash("Run the AI analysis first.", "warning")
        return redirect(url_for("jobs.detail", job_id=job.id))
    job.required_skills = ", ".join(normalize_list(data.get("required_skills", []))) or job.required_skills
    job.preferred_skills = ", ".join(normalize_list(data.get("preferred_skills", []))) or job.preferred_skills
    if data.get("min_experience") is not None:
        job.min_experience = data["min_experience"]
    if data.get("max_experience") is not None:
        job.max_experience = data["max_experience"]
    audit("job_ai_apply", f"Applied AI analysis to JD #{job.id}")
    flash("JD updated from the AI analysis. Run the search again to refresh scores.", "success")
    return redirect(url_for("jobs.detail", job_id=job.id))


@bp.route("/<int:job_id>/ai/evaluate", methods=["POST"])
def ai_evaluate(job_id):
    """AI-evaluate selected matches (one, or 'top' = top N by rule score that are new or stale)."""
    job = db.get_or_404(JobDescription, job_id)
    settings = ai.get_settings()
    if not settings.ready:
        flash("AI matching is not configured. An admin can set it up under Admin > AI Matching.", "warning")
        return redirect(url_for("jobs.detail", job_id=job.id))
    match_id = request.form.get("match_id", type=int)
    if match_id:
        matches = MatchResult.query.filter_by(job_id=job.id, id=match_id).all()
    else:
        top = (MatchResult.query.filter_by(job_id=job.id).order_by(MatchResult.rule_score.desc())
               .limit(settings.top_n).all())
        matches = [m for m in top if ai_is_stale(m, job)]
    if not matches:
        flash("Nothing to evaluate: the top candidates already have up-to-date AI evaluations.", "info")
        return redirect(url_for("jobs.detail", job_id=job.id))
    n, usage, errors = ai_rescore(job, matches, settings)
    audit("job_ai_evaluate", f"JD #{job.id}: AI evaluated {n} ({usage['input']}+{usage['output']} tokens)")
    flash(f"AI evaluated {n} candidate(s).", "success" if n else "warning")
    for e in errors:
        flash(f"AI matching: {e}", "warning")
    return redirect(request.referrer or url_for("jobs.detail", job_id=job.id))


# ---------------- Posting to job portals ----------------
@bp.route("/<int:job_id>/post")
def post(job_id):
    job = db.get_or_404(JobDescription, job_id)
    careers_url = public_url("careers.job", job_id=job.id)
    apply_url = careers_url if job.is_public else None
    postings = {p.portal: p for p in job.postings}
    return render_template("jobs/post.html", job=job, portals=job_portals.PORTALS, postings=postings,
                           statuses=JobPosting.STATUSES, careers_url=careers_url,
                           post_text=job_portals.job_post_text(job, apply_url),
                           shares=job_portals.share_links(job, careers_url), is_local=is_local_url(careers_url),
                           auto_channels=job_portals.AUTO_CHANNELS, feed_url=public_url("careers.feed"),
                           sitemap_url=public_url("careers.sitemap"))


@bp.route("/<int:job_id>/post/portal", methods=["POST"])
def post_portal(job_id):
    job = db.get_or_404(JobDescription, job_id)
    key = request.form.get("portal")
    if key not in job_portals.PORTAL_MAP:
        flash("Unknown portal.", "danger")
        return redirect(url_for("jobs.post", job_id=job.id))
    status = request.form.get("status")
    posting = JobPosting.query.filter_by(job_id=job.id, portal=key).first() or JobPosting(job_id=job.id, portal=key)
    if status in JobPosting.STATUSES:
        if status == "Posted" and posting.status != "Posted":
            posting.posted_at = utcnow()
            posting.posted_by_id = current_user.id
        posting.status = status
    url = clean(request.form.get("listing_url"), 500)
    if url and not url.startswith(("http://", "https://")):
        flash("Listing link must start with http:// or https://", "warning")
    else:
        posting.listing_url = url or None
    db.session.add(posting)
    audit("job_posting", f"JD #{job.id} on {job_portals.PORTAL_MAP[key]['name']}: {posting.status}")
    flash(f"{job_portals.PORTAL_MAP[key]['name']}: saved as {posting.status}.", "success")
    return redirect(url_for("jobs.post", job_id=job.id) + f"#p-{key}")


@bp.route("/<int:job_id>/publish", methods=["POST"])
def publish(job_id):
    job = db.get_or_404(JobDescription, job_id)
    make_public = request.form.get("public") == "1"
    values = {"is_public": make_public, "updated_at": job.updated_at}  # keep updated_at: AI scores stay fresh
    reopened = make_public and job.status != "Open"
    if make_public:
        values["status"] = "Open"  # the careers page only lists open jobs
        if not job.published_at or not job.is_public:
            values["published_at"] = utcnow()
    db.session.execute(db.update(JobDescription).where(JobDescription.id == job.id).values(**values))
    audit("job_publish", f"JD #{job.id} careers page {'published' if make_public else 'unpublished'}"
                         f"{' (status set to Open)' if reopened else ''}")
    if make_public:
        flash("Job is now live on the careers page" + (" (status changed to Open)." if reopened else "."), "success")
    else:
        flash("Job removed from the careers page.", "success")
    return redirect(url_for("jobs.post", job_id=job.id))
