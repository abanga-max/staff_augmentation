"""AI Interview plug-in for the Staff Augmentation app (mahipal/).

Adds Aman's interview builder to that app without changing its code:
  * an "Interviews" menu in the sidebar (All Interviews, Interview Pipeline) and an /interviews page listing every JD's interview,
  * an "AI screening interview" panel on each JD page,
  * the full builder per JD: seniority, generate, edit / reorder / remove, add a question by type,
    approve & go live, close / reopen, share link, send to matched candidates, scores and reports,
  * the invitation email after "Send interview" (send it from the app if INTERVIEW_MAIL_* is set, or copy it
    into your own email), with a log of what was sent (its own table, interview_emails),
  * an "Interview Pipeline" page (URL /interviews/applications): every candidate x JD in the pipeline with their interview, score and invitation.

The AI work and the candidate's camera interview stay in the AI Interview Agent (aman/jd-interview-agent).

Switched on at the end of create_app() in app/__init__.py.

Settings (config.py / .env): INTERVIEW_AGENT_URL (e.g. http://localhost:8020), and if the agent uses
them, INTERVIEW_AGENT_KEY (= agent's INTEGRATION_KEY) and INTERVIEW_AGENT_ADMIN_TOKEN (= agent's ADMIN_TOKEN).
"""
import os
import re

from flask import render_template, request
from flask_login import current_user

from . import client
from .views import bp

__all__ = ["register"]

_SETTINGS = ("INTERVIEW_AGENT_URL", "INTERVIEW_AGENT_KEY", "INTERVIEW_AGENT_ADMIN_TOKEN",
             # Optional: send invitation emails from the app. Empty = recruiters copy the message.
             "INTERVIEW_MAIL_SERVER", "INTERVIEW_MAIL_PORT", "INTERVIEW_MAIL_USERNAME", "INTERVIEW_MAIL_PASSWORD",
             "INTERVIEW_MAIL_FROM", "INTERVIEW_MAIL_TLS",
             # Time zone that round times are entered in (for calendar files). Default America/Toronto.
             "INTERVIEW_TIMEZONE")


def register(app, inject: bool = True):
    """Switch the plug-in on. inject=False adds only the /interviews pages (no sidebar links or JD panel)."""
    for key in _SETTINGS:
        app.config.setdefault(key, os.environ.get(key, ""))
    app.config["INTERVIEW_AGENT_URL"] = (app.config["INTERVIEW_AGENT_URL"] or "").rstrip("/")
    from .models import create_table
    create_table(app)
    app.register_blueprint(bp)
    if inject:
        app.after_request(_inject)
    return app


# The host's pages are left as they are; the plug-in adds its bits to the finished HTML.
_NAV_AFTER = re.compile(r'(<li><a class="nav-link[^"]*" href="/candidates/">.*?</li>)', re.S)
_MATCHES_CARD = re.compile(r'<div class="card p-3">\s*<div[^>]*>\s*<div[^>]*>\s*<h6 class="fw-bold mb-0">Matched candidates')


def _inject(response):
    if (response.status_code != 200 or response.direct_passthrough or response.mimetype != "text/html"
            or not current_user.is_authenticated or not client.enabled()):
        return response
    endpoint = request.endpoint or ""
    if endpoint.startswith("careers.") or endpoint.startswith("auth."):
        return response
    html = response.get_data(as_text=True)
    on_apps = endpoint == "interviews.applications"
    on_iv = endpoint.startswith("interviews.")
    apps_active = " active" if on_apps else ""
    iv_active = " active" if on_iv and not on_apps else ""
    sub = ' style="padding-left:2.4rem;font-size:.92rem"'
    # "Interviews" opens a small menu: All Interviews and the Interview Pipeline (open while on those pages).
    links = (f'<li><a class="nav-link{" collapsed" if not on_iv else ""}" data-bs-toggle="collapse" href="#ivMenu" '
             f'role="button" aria-expanded="{"true" if on_iv else "false"}" aria-controls="ivMenu">'
             f'<i class="bi bi-camera-video"></i> Interviews <i class="bi bi-chevron-down ms-auto small"></i></a>\n'
             f'          <ul class="nav flex-column gap-1 mt-1 collapse{" show" if on_iv else ""}" id="ivMenu">\n'
             f'            <li><a class="nav-link{iv_active}"{sub} href="/interviews/"><i class="bi bi-list-ul"></i> '
             f'All Interviews</a></li>\n'
             f'            <li><a class="nav-link{apps_active}"{sub} href="/interviews/applications"><i class="bi bi-diagram-3"></i> '
             f'Interview Pipeline</a></li>\n'
             f'          </ul></li>')
    html, n = _NAV_AFTER.subn(lambda m: m.group(1) + "\n        " + links, html, count=1)
    if endpoint == "jobs.detail" and request.view_args and "job_id" in request.view_args:
        panel = _panel(request.view_args["job_id"])
        m = _MATCHES_CARD.search(html)
        if m:
            html = html[:m.start()] + panel + "\n\n" + html[m.start():]
        elif "</main>" in html:
            html = html.replace("</main>", panel + "\n</main>", 1)
    response.set_data(html)
    return response


def _panel(job_id):
    from app.extensions import db
    from app.models import JobDescription
    job = db.session.get(JobDescription, job_id)
    if job is None:
        return ""
    agent_job, error, attempts = None, None, []
    try:
        agent_job = client.sync(job)
        attempts = client.results(job)
    except client.AgentError as exc:
        error = str(exc)
    return render_template("interview_plugin/panel.html", job=job, agent_job=agent_job, error=error,
                           attempts=attempts)
