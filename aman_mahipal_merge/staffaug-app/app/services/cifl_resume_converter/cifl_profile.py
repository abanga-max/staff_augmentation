"""The CIFL consultant profile schema, editorial prompt and normalizer.

This mirrors src/lib/profile-schema.js and the PROMPT in src/lib/resume-fns.js,
so profiles generated here match what the web app produces.
"""

import random

PROFILE_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": [
        "full_name",
        "role_title",
        "role_qualifier",
        "practice",
        "total_years",
        "discipline_tags",
        "contact",
        "headline_stats",
        "summary",
        "key_strengths",
        "competencies",
        "expertise",
        "industries",
        "projects",
        "education",
        "certifications",
        "awards_recognition",
    ],
    "properties": {
        "full_name": {"type": "string"},
        "role_title": {"type": "string"},
        "role_qualifier": {"type": "string"},
        "practice": {"type": "string"},
        "total_years": {"type": "string"},
        "discipline_tags": {"type": "array", "items": {"type": "string"}},
        "contact": {
            "type": "object",
            "additionalProperties": False,
            "required": ["email", "phone", "location", "linkedin"],
            "properties": {
                "email": {"type": "string"},
                "phone": {"type": "string"},
                "location": {"type": "string"},
                "linkedin": {"type": "string"},
            },
        },
        "headline_stats": {
            "type": "array",
            "maxItems": 5,
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["value", "label"],
                "properties": {"value": {"type": "string"}, "label": {"type": "string"}},
            },
        },
        "summary": {"type": "array", "items": {"type": "string"}},
        "key_strengths": {"type": "array", "items": {"type": "string"}},
        "competencies": {
            "type": "array",
            "maxItems": 4,
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["group", "items"],
                "properties": {
                    "group": {"type": "string"},
                    "items": {"type": "array", "items": {"type": "string"}},
                },
            },
        },
        "expertise": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["label", "value"],
                "properties": {"label": {"type": "string"}, "value": {"type": "string"}},
            },
        },
        "industries": {"type": "array", "items": {"type": "string"}},
        "projects": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": [
                    "dates", "title", "client", "role", "location", "technologies",
                    "description", "highlights", "outcomes", "industry",
                ],
                "properties": {
                    "dates": {"type": "string"},
                    "title": {"type": "string"},
                    "client": {"type": "string"},
                    "role": {"type": "string"},
                    "location": {"type": "string"},
                    "technologies": {"type": "array", "items": {"type": "string"}},
                    "description": {"type": "string"},
                    "highlights": {"type": "array", "items": {"type": "string"}},
                    "outcomes": {"type": "array", "items": {"type": "string"}},
                    "industry": {"type": "string"},
                },
            },
        },
        "certifications": {"type": "array", "items": {"type": "string"}},
        "awards_recognition": {"type": "array", "items": {"type": "string"}},
        "education": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["qualification", "institution", "year"],
                "properties": {
                    "qualification": {"type": "string"},
                    "institution": {"type": "string"},
                    "year": {"type": "string"},
                },
            },
        },
    },
}

PROMPT = """Organize the resume into the CIFL profile fields. This is extraction and placement, not resume rewriting.

Accuracy rules:
- Do not invent, infer, correct, combine, summarize, or rephrase candidate facts.
- Every factual value must be copied as an exact continuous phrase or sentence from the resume. Keep dates, numbers, titles, names, and wording unchanged.
- If the resume does not clearly state a value, return an empty string or empty list. Never estimate years, create metrics, or turn a job into a project.
- Include all supported roles, projects, education items, skills, strengths, and industries; do not select only the most impressive or recent ones.
- In the CIFL experience section, include all source-listed projects and employment roles as separate records. For a role-only entry, keep the exact job title; never invent a project title or describe it as a project.
- For descriptions, role, location, technologies, responsibilities, and outcomes, copy only information explicitly stated in the resume. Keep the exact wording; do not rewrite or infer.
- Put explicitly named project title in title. Keep the job title in role. If no project title is stated, leave title empty; the renderer will display the role title instead.
- Put project overview/context in description, technologies/tools in technologies, responsibility bullets in highlights, and explicit results/metrics in outcomes. Do not duplicate the same bullet across these fields.
- Keep project-specific outcomes empty when the resume does not state them; never invent impact or metrics.
- Competency group names and expertise labels are organizational headings only. Use headings found in the resume when possible; otherwise use a short neutral category label. The items and values under those headings must be exact source text.
- Return one JSON object matching the supplied schema. Keep source details that do not fit its fields in the separate verbatim source-text appendix."""


def new_consultant_id():
    return "CIFL-CONS-%d" % random.randint(1000, 9999)


def _as_text(value):
    return "" if value is None else str(value).strip()


def _as_list(value):
    if not isinstance(value, list):
        return []
    return [item for item in (_as_text(entry) for entry in value) if item]


def _as_object(value):
    return value if isinstance(value, dict) else {}


def _pick_all(items, mapper):
    if not isinstance(items, list):
        return []
    return [mapper(_as_object(item)) for item in items]


def normalize_profile(raw):
    """Coerces whatever the model returned into a complete, safe profile."""
    source = _as_object(raw)
    contact = _as_object(source.get("contact"))

    competencies = [
        {"group": _as_text(item.get("group")), "items": _as_list(item.get("items"))}
        for item in _pick_all(source.get("competencies"), lambda item: item)
    ]
    projects = [
        {
            "dates": _as_text(item.get("dates")),
            "title": _as_text(item.get("title")),
            "client": _as_text(item.get("client")),
            "role": _as_text(item.get("role")),
            "location": _as_text(item.get("location")),
            "technologies": _as_list(item.get("technologies")),
            "description": _as_text(item.get("description")),
            "highlights": _as_list(item.get("highlights")),
            "outcomes": _as_list(item.get("outcomes")),
            "industry": _as_text(item.get("industry")),
        }
        for item in _pick_all(source.get("projects"), lambda item: item)
    ]
    education = [
        {
            "qualification": _as_text(item.get("qualification")),
            "institution": _as_text(item.get("institution")),
            "year": _as_text(item.get("year")),
        }
        for item in _pick_all(source.get("education"), lambda item: item)
    ]
    return {
        "consultant_id": _as_text(source.get("consultant_id")) or new_consultant_id(),
        "full_name": _as_text(source.get("full_name")),
        "role_title": _as_text(source.get("role_title")),
        "role_qualifier": _as_text(source.get("role_qualifier")),
        "practice": _as_text(source.get("practice")),
        "total_years": _as_text(source.get("total_years")),
        "discipline_tags": _as_list(source.get("discipline_tags")),
        "contact": {
            "email": _as_text(contact.get("email")),
            "phone": _as_text(contact.get("phone")),
            "location": _as_text(contact.get("location")),
            "linkedin": _as_text(contact.get("linkedin")),
        },
        "headline_stats": [
            {"value": _as_text(item.get("value")), "label": _as_text(item.get("label"))}
            for item in _pick_all(source.get("headline_stats"), lambda item: item)
            if _as_text(item.get("value")) and _as_text(item.get("label"))
        ][:5],
        "summary": _as_list(source.get("summary")),
        "key_strengths": _as_list(source.get("key_strengths")),
        "competencies": [item for item in competencies if item["group"] or item["items"]],
        "expertise": [
            {"label": _as_text(item.get("label")), "value": _as_text(item.get("value"))}
            for item in _pick_all(source.get("expertise"), lambda item: item)
            if _as_text(item.get("label")) and _as_text(item.get("value"))
        ],
        "industries": _as_list(source.get("industries")),
        "projects": [item for item in projects if item["title"] or item["description"]],
        "education": [item for item in education if item["qualification"]],
        "certifications": _as_list(source.get("certifications")),
        "awards_recognition": _as_list(source.get("awards_recognition")),
    }


def slug_name(name):
    cleaned = "".join(character if character.isalnum() else "-" for character in (name or "").lower())
    parts = [part for part in cleaned.split("-") if part]
    return "-".join(parts) or "consultant"
