"""AI Interview plug-in for the Staff Augmentation app (mahipal/).

Adds Aman's interview builder to that app without changing its code:
  * an "Interviews" link in the sidebar and an /interviews page listing every JD's interview,
  * an "AI screening interview" panel on each JD page,
  * the full builder per JD: seniority, generate, edit / reorder / remove, add a question by type,
    approve & go live, close / reopen, share link, send to matched candidates, scores and reports.

The AI work and the candidate's camera interview stay in the AI Interview Agent (aman/jd-interview-agent).

Turn it on in the host app (one line, after the app is created):

    import interview_plugin; interview_plugin.register(app)

Settings (environment or app.config): INTERVIEW_AGENT_URL (e.g. http://localhost:8020), and if the agent uses
them, INTERVIEW_AGENT_KEY (= agent's INTEGRATION_KEY) and INTERVIEW_AGENT_ADMIN_TOKEN (= agent's ADMIN_TOKEN).
"""
import os
import re

from flask import render_template, request
from flask_login import current_user

from . import client
from .views import bp

__all__ = ["register"]

_SETTINGS = ("INTERVIEW_AGENT_URL", "INTERVIEW_AGENT_KEY", "INTERVIEW_AGENT_ADMIN_TOKEN")


def register(app, inject: bool = True):
    """Switch the plug-in on. inject=False adds only the /interviews pages (no sidebar link or JD panel)."""
    for key in _SETTINGS:
        app.config.setdefault(key, os.environ.get(key, ""))
    app.config["INTERVIEW_AGENT_URL"] = (app.config["INTERVIEW_AGENT_URL"] or "").rstrip("/")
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
    active = " active" if endpoint.startswith("interviews.") else ""
    link = (f'<li><a class="nav-link{active}" href="/interviews/"><i class="bi bi-camera-video"></i> '
            f'Interviews</a></li>')
    html, n = _NAV_AFTER.subn(lambda m: m.group(1) + "\n        " + link, html, count=1)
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
