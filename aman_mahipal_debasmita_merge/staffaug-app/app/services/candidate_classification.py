"""Internal (our employees) vs external candidates.

A candidate is internal when their email is on one of INTERNAL_EMAIL_DOMAINS, or when a recruiter marked them
internal. Classification never changes `source` (where the profile came from) and never turns a manually
marked internal candidate back into an external one.
"""
from flask import current_app

from ..extensions import db
from ..models import Candidate, MatchResult


def is_internal_email(email):
    value = (email or "").strip().lower()
    if "@" not in value:
        return False
    domain = value.rsplit("@", 1)[1].rstrip(".")
    return domain in current_app.config.get("INTERNAL_EMAIL_DOMAINS", ())


def classify_candidate(candidate):
    """Mark company-email candidates internal. Returns True if the candidate changed."""
    if candidate.is_internal or not is_internal_email(candidate.email):
        return False
    candidate.is_internal = True
    return True


def reclassify_existing_candidates():
    """Start-up pass: classify existing candidates and record applications made before `applied_at` existed."""
    changed = False
    for candidate in Candidate.query.filter(Candidate.email.isnot(None), Candidate.is_internal.isnot(True)).all():
        changed = classify_candidate(candidate) or changed
    for match in MatchResult.query.filter(MatchResult.stage == "Applied", MatchResult.applied_at.is_(None)).all():
        match.applied_at = match.created_at
        changed = True
    if changed:
        db.session.commit()
