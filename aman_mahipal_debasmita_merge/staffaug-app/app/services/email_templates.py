"""Candidate status emails: one template per JD stage.

Defaults live in app/templates/emails/status/<slug>.txt. An administrator can override any of them from
Administration > Email Templates; overrides are stored in AppSetting ("email_template:<slug>") and "Reset to
default" deletes the override. A template is plain text: a "Subject: ..." first line, a blank line, then the
message, with Jinja placeholders such as {{ first_name }}.

Admin-edited text is rendered in Jinja's sandbox, so a template can only use the placeholders below.
"""
from jinja2 import TemplateError
from jinja2.sandbox import SandboxedEnvironment

from flask import current_app

from ..extensions import db
from ..models import AppSetting

# JD stage -> (file name, label shown in the admin page)
STATUS_TEMPLATES = {
    "Screening": ("screening", "Screening"),
    "Shortlisted": ("shortlisted", "Shortlisted"),
    "Interview": ("interview", "Interview invitation"),
    "Offered": ("offered", "Offer"),
    "Hired": ("hired", "Hired / selected"),
    "Rejected": ("rejected", "Not selected"),
    "On Hold": ("on_hold", "On hold"),
}

PLACEHOLDERS = {
    "first_name": "Candidate's first name",
    "candidate_name": "Candidate's full name",
    "job_title": "Job title",
    "company": "Company on the JD (or the default company)",
    "location": "Job location",
    "stage": "The new stage, e.g. Shortlisted",
    "interview_link": "Personal interview link (interview email only)",
    "sender_name": "Signature, e.g. Talent Acquisition Team",
}

SAMPLE_CONTEXT = {
    "first_name": "Priya", "candidate_name": "Priya Sharma", "job_title": "Senior Python Developer",
    "company": "Crypto Info Line", "location": "Hyderabad", "stage": "Shortlisted",
    "interview_link": "https://interviews.example.com/i/abc123", "sender_name": "Talent Acquisition Team",
}

_env = SandboxedEnvironment(autoescape=False, keep_trailing_newline=False)
_SETTING = "email_template:{}"


def slug_for(stage):
    entry = STATUS_TEMPLATES.get(stage)
    return entry[0] if entry else None


def default_source(stage):
    slug = slug_for(stage)
    if not slug:
        return ""
    source, _, _ = current_app.jinja_loader.get_source(current_app.jinja_env, f"emails/status/{slug}.txt")
    return source.replace("\r\n", "\n").strip() + "\n"


def get_source(stage):
    """The template in use: the admin's version if there is one, else the default file."""
    slug = slug_for(stage)
    override = AppSetting.get(_SETTING.format(slug)) if slug else None
    return override if override else default_source(stage)


def is_customised(stage):
    slug = slug_for(stage)
    return bool(slug and AppSetting.get(_SETTING.format(slug)))


def split(text):
    """'Subject: ...' first line, blank line, body -> (subject, body)."""
    text = (text or "").replace("\r\n", "\n").strip("\n")
    first, _, rest = text.partition("\n")
    if not first.lower().startswith("subject:"):
        return "", text.strip()
    return first.split(":", 1)[1].strip(), rest.strip("\n").strip()


def render_source(source, context):
    """Render one template source. Raises TemplateError / ValueError on a bad template."""
    rendered = _env.from_string(source).render(**context)
    subject, body = split(rendered)
    subject = " ".join(subject.split())[:200]  # one line, no header injection
    if not subject:
        raise ValueError("The template must start with a line like 'Subject: ...'.")
    if not body.strip():
        raise ValueError("The message is empty.")
    return subject, body


def validate(source):
    """None if the template is usable, else a message saying what's wrong."""
    try:
        render_source(source, SAMPLE_CONTEXT)
    except TemplateError as error:
        return f"Template error: {error}"
    except ValueError as error:
        return str(error)
    return None


def save(stage, source):
    slug = slug_for(stage)
    AppSetting.put(_SETTING.format(slug), source.replace("\r\n", "\n").strip() + "\n")


def reset(stage):
    row = db.session.get(AppSetting, _SETTING.format(slug_for(stage)))
    if row:
        db.session.delete(row)


def context_for(candidate, job, stage, interview_link=None):
    company = job.company_name or AppSetting.get("default_company_name", "") or ""
    name = (candidate.full_name or "").strip()
    return {
        "first_name": name.split()[0] if name else "there",
        "candidate_name": name or "Candidate",
        "job_title": job.title,
        "company": company,
        "location": job.location or "",
        "stage": stage,
        "interview_link": interview_link or "",
        "sender_name": current_app.config.get("MAIL_SIGNATURE") or "Talent Acquisition Team",
    }


def status_email(candidate, job, stage, interview_link=None):
    """(subject, body) for a candidate's stage change. Falls back to the default file if an admin's version
    no longer renders, so a broken edit never blocks the TA team."""
    context = context_for(candidate, job, stage, interview_link)
    if slug_for(stage):
        try:
            return render_source(get_source(stage), context)
        except (TemplateError, ValueError):
            current_app.logger.exception("Custom email template for %s failed; using the default", stage)
            return render_source(default_source(stage), context)
    return (f"Update on your application for {job.title}",
            f"Hello {context['first_name']},\n\nYour application for {job.title} has an update: {stage}.\n\n"
            f"Regards,\n{context['sender_name']}")
