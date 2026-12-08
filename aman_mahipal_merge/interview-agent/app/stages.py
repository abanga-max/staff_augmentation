"""Pipeline stage shown to TA, named to line up with candidate statuses in Zoho Recruit.

The internal `status` tracks the technical lifecycle (draft, ready, in_progress, ...). The `stage` is what TA
sees, and what will later be written to the candidate's Zoho Recruit record.
"""
from datetime import datetime, timezone

STAGES = {
    "draft":           "Draft - questions not approved",
    "sent":            "AI screening sent",
    "expired":         "AI screening link expired",
    "in_progress":     "AI screening in progress",
    "completed":       "AI screening completed - scoring",
    "recommended":     "AI screening - recommended",
    "borderline":      "AI screening - needs review",
    "not_recommended": "AI screening - not recommended",
    "failed":          "AI screening - scoring failed",
}

# Fill in once we have Zoho Recruit access: our stage -> the exact candidate status name configured in Zoho.
ZOHO_STATUS: dict[str, str | None] = {key: None for key in STAGES}

_RECOMMENDATION_TO_STAGE = {"strong_fit": "recommended", "proceed": "recommended",
                            "borderline": "borderline", "not_recommended": "not_recommended"}


def parse_ts(value: str | None) -> datetime | None:
    return datetime.fromisoformat(value) if value else None


def is_expired(status: str, expires_at: str | None) -> bool:
    """A link expires only if the candidate has not started yet; once started they can finish."""
    exp = parse_ts(expires_at)
    return status == "ready" and exp is not None and datetime.now(timezone.utc) > exp


def stage_for(status: str, expires_at: str | None = None, recommendation: str | None = None) -> str:
    if status == "draft":
        return "draft"
    if status == "ready":
        return "expired" if is_expired(status, expires_at) else "sent"
    if status == "in_progress":
        return "in_progress"
    if status in ("submitted", "evaluating"):
        return "completed"
    if status == "evaluated":
        return _RECOMMENDATION_TO_STAGE.get(recommendation or "", "completed")
    return "failed"


def stage_info(status: str, expires_at: str | None = None, recommendation: str | None = None) -> dict:
    key = stage_for(status, expires_at, recommendation)
    return {"stage": key, "stage_label": STAGES[key]}
