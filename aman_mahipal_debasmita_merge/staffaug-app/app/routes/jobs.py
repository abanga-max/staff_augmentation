import csv
import io
import secrets

from flask import Blueprint, Response, abort, current_app, flash, redirect, render_template, request, session, url_for
from flask_login import current_user, login_required

from ..extensions import db
import json

from ..models import AppSetting, Candidate, JobDescription, JobPosting, MatchResult, utcnow
from ..services import job_portals
from ..services import ai
from ..services.candidate_email import EmailDeliveryError, send_candidate_email, smtp_is_configured
from ..services.matching import job_skills, score_candidate
from ..services.search import ai_is_stale, ai_rescore, run_search
from ..services.skills import extract_skills, normalize_list
from ..services.sources import REGISTRY, ready_sources, source_label
from ..utils import admin_required, audit, clean, is_local_url, public_url, to_float

bp = Blueprint("jobs", __name__, url_prefix="/jobs")
QUICK_ACTION_STAGES = ["Screening", "Shortlisted", "Offered", "Hired", "Rejected", "On Hold"]
_EMAIL_DRAFTS_KEY = "candidate_action_email_drafts"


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


@bp.route("/new", methods=["GET", "POST"])
def new_job():
    form = request.form
    if request.method == "POST":
        job = JobDescription(created_by_id=current_user.id)
        _apply(job, form)
        if not job.title or not job.description:
            flash("Title and job description are required.", "danger")
            return render_template("jobs/form.html", job=None, form=form, statuses=JobDescription.STATUSES)
        if form.get("show_to_candidates") and job.status == "Open":   # live for candidates straight away
            job.is_public, job.published_at = True, utcnow()
        db.session.add(job)
        db.session.flush()
        if job.company_name:  # pre-fill the next JD with the same company
            AppSetting.put("default_company_name", job.company_name)
        audit("job_create", f"Created JD #{job.id} {job.title}")
        flash("Job description saved. Review the extracted skills, then run a candidate search.", "success")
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
    kind = request.args.get("kind", "")
    if kind in ("internal", "external"):
        matches = [m for m in matches if bool(m.candidate.is_internal) == (kind == "internal")]
    return render_template("jobs/detail.html", job=job, matches=matches, req=req, pref=pref,
                           ready=ready_sources(), all_sources=REGISTRY, source_label=source_label,
                           stages=MatchResult.STAGES, stage_counts=stage_counts, match_sources=match_sources,
                           quick_action_stages=QUICK_ACTION_STAGES, args=request.args, ai_settings=ai.get_settings(),
                           analysis=job.ai_analysis_dict, bench=_bench_for(job, req, pref),
                           ai_is_stale=ai_is_stale)


def _bench_for(job, req, pref, limit=10):
    """Internal employees on the bench, best fit for this JD first, with any existing match for the JD."""
    bench = Candidate.query.filter(Candidate.is_internal.is_(True), Candidate.on_bench.is_(True)).all()
    if not bench:
        return []
    existing = {m.candidate_id: m for m in MatchResult.query.filter(
        MatchResult.job_id == job.id, MatchResult.candidate_id.in_([c.id for c in bench])).all()}
    rows = []
    for cand in bench:
        res = score_candidate(cand, job, req, pref)
        rows.append({"candidate": cand, "score": res["score"], "matched": res["matched"],
                     "missing": res["missing"], "match": existing.get(cand.id)})
    rows.sort(key=lambda r: -r["score"])
    return rows[:limit]


@bp.route("/<int:job_id>/assign/<int:cand_id>", methods=["POST"])
def assign_internal(job_id, cand_id):
    """Assign an internal bench employee straight to this opening: no AI screening, interview or email."""
    job = db.get_or_404(JobDescription, job_id)
    cand = db.get_or_404(Candidate, cand_id)
    if not cand.is_internal:
        flash(f"{cand.full_name} is an external candidate. External candidates go through screening and "
              "interviews before they can be hired.", "warning")
        return redirect(url_for("jobs.detail", job_id=job.id))
    if job.status != "Open":
        flash(f"This JD is {job.status.lower()}. Reopen it before assigning anyone.", "warning")
        return redirect(url_for("jobs.detail", job_id=job.id))
    match = MatchResult.query.filter_by(job_id=job.id, candidate_id=cand.id).first()
    if not match:
        res = score_candidate(cand, job)
        match = MatchResult(job_id=job.id, candidate_id=cand.id, score=res["score"], rule_score=res["score"],
                            matched_skills=", ".join(res["matched"]), missing_skills=", ".join(res["missing"]),
                            breakdown=json.dumps(res["breakdown"]))
        db.session.add(match)
    match.stage = "Assigned"
    cand.on_bench = False
    cand.status = "Assigned"
    db.session.flush()
    audit("internal_assign", f"Internal candidate #{cand.id} {cand.full_name} assigned to JD #{job.id}", commit=False)
    db.session.commit()
    flash(f"{cand.full_name} assigned to {job.title} and taken off the bench.", "success")
    return redirect(request.referrer or url_for("jobs.detail", job_id=job.id))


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
    job = db.get_or_404(JobDescription, job_id)
    m = db.get_or_404(MatchResult, match_id)
    if m.job_id != job_id:
        return redirect(url_for("jobs.detail", job_id=job_id))
    stage = request.form.get("stage")
    if "notes" in request.form:
        m.notes = clean(request.form.get("notes"), 2000) or None
    audit("match_update", f"JD #{job_id} candidate #{m.candidate_id} notes updated")
    if stage in QUICK_ACTION_STAGES:
        return _start_match_action(job, m, stage)
    if stage == "Interview":
        return _start_match_action(job, m, "interview")
    return redirect(request.referrer or url_for("jobs.detail", job_id=job_id))


def _status_email(candidate, job, stage, interview_link=None):
    subject = f"Update on your application for {job.title}"
    if interview_link:
        update = (
            f"We'd like you to complete an interview for {job.title}. "
            f"Use your personal interview link:\n{interview_link}"
        )
    else:
        updates = {
            "Screening": f"Your application for {job.title} is now in screening.",
            "Shortlisted": f"You have been shortlisted for {job.title}. Our team will be in touch about next steps.",
            "Offered": f"Your application for {job.title} has progressed to the offer stage. Our team will contact you with details.",
            "Hired": f"We're pleased to confirm your selection for {job.title}. Our team will share the next steps.",
            "Rejected": f"After reviewing your application for {job.title}, we will not be progressing further for this role.",
            "On Hold": f"Your application for {job.title} is currently on hold. We will share an update when we have one.",
        }
        update = updates.get(stage, f"Your application for {job.title} has an update: {stage}.")
    body = (
        f"Hello {candidate.full_name},\n\n"
        f"{update}\n\n"
        "If you have questions, please reply to this email.\n\n"
        "Regards,\nTalent Acquisition Team"
    )
    return subject, body


def _render_action_email_preview(job, match, stage, interview_link=None, draft_id=None, subject=None, body=None):
    drafts = session.get(_EMAIL_DRAFTS_KEY, {})
    if draft_id is None:
        draft_id = secrets.token_urlsafe(16)
        drafts[draft_id] = {"job_id": job.id, "match_id": match.id, "stage": stage}
        session[_EMAIL_DRAFTS_KEY] = dict(list(drafts.items())[-3:])
    if subject is None or body is None:
        subject, body = _status_email(match.candidate, job, stage, interview_link)
    return render_template(
        "jobs/email_preview.html",
        job=job,
        match=match,
        candidate=match.candidate,
        stage=stage,
        draft_id=draft_id,
        subject=subject,
        body=body,
        mail_configured=smtp_is_configured(),
        mail_sender=current_app.config.get("MAIL_DEFAULT_SENDER", ""),
    )


def _start_match_action(job, match, action):
    if match.candidate.is_internal:
        flash(f"{match.candidate.full_name} is an internal employee: no screening, interview or status email is "
              "needed. Use Assign directly instead.", "info")
        return redirect(url_for("jobs.detail", job_id=job.id))
    if not match.candidate.email:
        flash(f"{match.candidate.full_name} has no email address. Add one before taking this action.", "warning")
        return redirect(url_for("jobs.detail", job_id=job.id))

    interview_link = None
    if action == "interview":
        from interview_plugin import client as interview_client

        try:
            agent_job = interview_client.sync(job)
            if not agent_job:
                raise interview_client.AgentError("The interview service could not prepare this job.")
            invitation = interview_client.invite(job, match.candidate.full_name, match.candidate.email)
        except interview_client.AgentError as error:
            flash(f"Could not create an interview invitation: {error}", "danger")
            return redirect(url_for("jobs.detail", job_id=job.id))
        interview_link = invitation.get("interview_link")
        if not interview_link:
            current_app.logger.error("Interview service returned no link for JD %s / match %s", job.id, match.id)
            flash("The interview service did not return an invitation link. No stage was changed.", "danger")
            return redirect(url_for("jobs.detail", job_id=job.id))
        stage = "Interview"
    else:
        stage = action

    return _render_action_email_preview(job, match, stage, interview_link)


@bp.route("/<int:job_id>/match/<int:match_id>/quick-action", methods=["POST"])
def match_quick_action(job_id, match_id):
    job = db.get_or_404(JobDescription, job_id)
    match = db.get_or_404(MatchResult, match_id)
    if match.job_id != job.id:
        abort(404)

    action = request.form.get("action", "")
    if action == "resume_converter":
        if not match.candidate.resume_filename:
            flash(f"{match.candidate.full_name} has no saved resume to convert.", "warning")
            return redirect(url_for("jobs.detail", job_id=job.id))
        return redirect(url_for("resume_converter.index", candidate_id=match.candidate_id))
    if action not in QUICK_ACTION_STAGES and action != "interview":
        abort(400)
    return _start_match_action(job, match, action)


@bp.route("/<int:job_id>/match/<int:match_id>/email-preview", methods=["POST"])
def confirm_match_action(job_id, match_id):
    job = db.get_or_404(JobDescription, job_id)
    match = db.get_or_404(MatchResult, match_id)
    if match.job_id != job.id:
        abort(404)

    draft_id = request.form.get("draft_id", "")
    drafts = session.get(_EMAIL_DRAFTS_KEY, {})
    draft = drafts.get(draft_id)
    if not draft or draft.get("job_id") != job.id or draft.get("match_id") != match.id:
        flash("That email preview expired. Please start the action again.", "warning")
        return redirect(url_for("jobs.detail", job_id=job.id))
    stage = draft.get("stage")
    if stage not in QUICK_ACTION_STAGES and stage != "Interview":
        abort(400)
    if not match.candidate.email:
        flash("The candidate no longer has an email address. Update the profile and try again.", "warning")
        return redirect(url_for("jobs.detail", job_id=job.id))

    subject = (request.form.get("subject") or "").strip()[:200]
    body = (request.form.get("body") or "").strip()[:20000]
    if not subject or not body:
        flash("Both the email subject and message are required.", "danger")
        return _render_action_email_preview(job, match, stage, draft_id=draft_id, subject=subject, body=body)
    if not smtp_is_configured():
        flash("SMTP is not configured. No email was sent and the JD stage was not changed.", "danger")
        return _render_action_email_preview(job, match, stage, draft_id=draft_id, subject=subject, body=body)

    try:
        send_candidate_email(match.candidate.email, subject, body)
    except EmailDeliveryError as error:
        flash(str(error), "danger")
        return _render_action_email_preview(job, match, stage, draft_id=draft_id, subject=subject, body=body)

    match.stage = stage
    import portal_bridge   # the candidate also sees this email in the candidate portal
    portal_bridge.save_message(match, subject, body)
    audit("candidate_stage_email", f"JD #{job.id} match #{match.id} -> {stage}; email sent", commit=False)
    db.session.commit()
    drafts.pop(draft_id, None)
    session[_EMAIL_DRAFTS_KEY] = drafts
    flash(f"Email sent to {match.candidate.email}; JD stage updated to {stage}.", "success")
    return redirect(url_for("jobs.detail", job_id=job.id))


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
        matches = MatchResult.query.filter_by(job_id=job.id, id=match_id).join(Candidate).filter(
            Candidate.is_internal.isnot(True)).all()
    else:
        top = (MatchResult.query.filter_by(job_id=job.id).join(Candidate)
               .filter(Candidate.is_internal.isnot(True))
               .order_by(MatchResult.rule_score.desc()).limit(settings.top_n).all())
        matches = [m for m in top if ai_is_stale(m, job)]
    if not matches:
        flash("Nothing to evaluate: the top external candidates already have up-to-date AI evaluations "
              "(internal employees are not AI-screened).", "info")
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
