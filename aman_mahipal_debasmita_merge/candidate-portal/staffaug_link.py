"""Link from the candidate portal to the Staff Augmentation app (aman_mahipal_debasmita_merge/staffaug-app).

When STAFFAUG_URL and PORTAL_API_KEY are set in .env, the portal shows the app's open jobs, sends
applications to it (so TA can score them and send the AI interview), and shows each application's
real status. Without them, the portal uses its own jobs table as before.
"""
import os

import requests

TIMEOUT = 30


class LinkError(Exception):
    pass


def enabled() -> bool:
    return bool(os.getenv("STAFFAUG_URL") and os.getenv("PORTAL_API_KEY"))


def _call(method, path, **kwargs):
    url = os.getenv("STAFFAUG_URL", "").rstrip("/") + "/api/portal" + path
    try:
        r = requests.request(method, url, headers={"X-Portal-Key": os.getenv("PORTAL_API_KEY", "")},
                             timeout=TIMEOUT, **kwargs)
    except requests.RequestException as exc:
        raise LinkError("The jobs service isn't reachable right now. Please try again in a few minutes.") from exc
    try:
        data = r.json()
    except ValueError:
        data = {}
    if not r.ok:
        message = data.get("error") if isinstance(data, dict) else None
        raise LinkError(message or f"The jobs service returned an error ({r.status_code}).")
    return data


def jobs():
    return _call("GET", "/jobs")


def apply(job_id, candidate, resume_path=None):
    """candidate: the portal's candidates row (name, email, phone, skills, experience, account_type)."""
    form = {"job_id": job_id, "full_name": candidate["full_name"], "email": candidate["email"],
            "phone": candidate["phone"] or "", "skills": candidate["skills"] or "",
            "experience": candidate["experience"] or "", "account_type": candidate["account_type"] or ""}
    if resume_path and os.path.isfile(resume_path):
        with open(resume_path, "rb") as fh:
            return _call("POST", "/apply", data=form,
                         files={"resume": (os.path.basename(resume_path), fh)})
    return _call("POST", "/apply", data=form)


def applications(email):
    rows = _call("GET", "/applications", params={"email": email})
    for r in rows:   # the portal's page reads created_at
        r["created_at"] = r.get("applied_at")
    return rows


def withdraw(email, application_id):
    return _call("POST", "/withdraw", data={"email": email, "id": application_id})
