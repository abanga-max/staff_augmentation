"""The "candidate details" part of the screening call: logistics TA normally asks on the phone.

These answers are shown to TA in a separate box. They are NEVER sent to the AI and never affect the score.
TA chooses which fields to include for each interview.
"""

FIELDS = [
    {"key": "interest", "label": "Are you interested in this role?", "type": "select",
     "options": ["Yes", "Maybe - I would like more details", "No"], "required": True, "default": True},
    {"key": "availability", "label": "What is your current job search status?", "type": "select",
     "options": ["Actively looking", "Open to the right opportunity", "Not looking right now"], "required": True, "default": True},
    {"key": "notice_period", "label": "Notice period", "type": "select",
     "options": ["Immediate", "15 days", "30 days", "45 days", "60 days", "90 days", "Other"], "required": True, "default": True},
    {"key": "current_location", "label": "Current location (city, country)", "type": "text", "required": True, "default": True},
    {"key": "work_mode", "label": "Preferred way of working", "type": "select",
     "options": ["Onsite", "Hybrid", "Remote", "Open to relocate", "Any"], "required": True, "default": True},
    {"key": "total_experience", "label": "Total years of work experience", "type": "number", "required": True, "default": True},
    {"key": "relevant_experience", "label": "Years of experience relevant to this role", "type": "number", "required": True, "default": True},
    {"key": "expected_pay", "label": "Expected compensation (optional)", "type": "text", "required": False, "default": False,
     "hint": "Off by default. Some Canadian and US jurisdictions restrict pay-history questions; check before enabling."},
]

BY_KEY = {f["key"]: f for f in FIELDS}
DEFAULT_KEYS: list[str] = []  # candidate details form is off: interviews go straight to the questions


def enabled_fields(keys: list[str] | None) -> list[dict]:
    keys = keys or []
    return [f for f in FIELDS if f["key"] in keys]


def candidate_view(keys: list[str] | None) -> list[dict]:
    """Field definitions sent to the candidate page (no TA-only hints)."""
    return [{k: f[k] for k in ("key", "label", "type", "required") } | ({"options": f["options"]} if "options" in f else {})
            for f in enabled_fields(keys)]


def validate(keys: list[str] | None, answers: dict) -> dict:
    """Returns cleaned answers or raises ValueError with a message the candidate can read."""
    clean = {}
    for f in enabled_fields(keys):
        raw = answers.get(f["key"])
        value = "" if raw is None else str(raw).strip()[:200]
        if not value:
            if f["required"]:
                raise ValueError(f"Please answer: {f['label']}")
            continue
        if f["type"] == "select" and value not in f["options"]:
            raise ValueError(f"Please choose an option for: {f['label']}")
        if f["type"] == "number":
            try:
                num = float(value)
            except ValueError:
                raise ValueError(f"Please enter a number for: {f['label']}")
            if not 0 <= num <= 60:
                raise ValueError(f"Please enter a number between 0 and 60 for: {f['label']}")
            value = f"{num:g}"
        clean[f["key"]] = value
    return clean
