#!/usr/bin/env python3
"""Convert resume_parser.py ATS JSON into the CIFL consultant profile DOCX."""

import argparse
import json
import re
import sys
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parent

if __package__:
    from .cifl_docx import build_docx
    from .cifl_profile import normalize_profile
else:
    from cifl_docx import build_docx
    from cifl_profile import normalize_profile


EMAIL_RE = re.compile(r"\b[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}\b")
LINK_RE = re.compile(r"https?://\S*(?:linkedin\.com|linktr\.ee)/\S*", re.I)
PHONE_RE = re.compile(r"(?<!\w)\+?\d[\d ()-]{8,}\d(?!\w)")
YEARS_RE = re.compile(r"\b(?:(?:over|more than|approximately|about)\s+)?(\d{1,2}\+?)\s+years?\b", re.I)


def source_phrases(source):
    """Collect parsed resume facts for conservative, reusable header summaries."""
    values = []

    def visit(value):
        if isinstance(value, str):
            values.append(value)
        elif isinstance(value, dict):
            for nested in value.values():
                visit(nested)
        elif isinstance(value, list):
            for nested in value:
                visit(nested)

    visit(source)
    return " ".join(values)


def make_headline_stats(source):
    """Select up to five role-relevant, source-supported highlights for the header."""
    person = source.get("personal_info") or {}
    tenure_text = " ".join(as_text(value) for value in (person.get("headline"), source.get("summary")))
    highlights = []
    for years_match in YEARS_RE.finditer(tenure_text):
        value = years_match.group(0)
        if any(item["value"].casefold() == value.casefold() for item in highlights):
            continue
        context = re.split(r"[.;\n]", tenure_text[years_match.end():], maxsplit=1)[0]
        context = re.sub(r"^\s*(?:of|in|with)\s+", "", context, flags=re.I)
        context = re.split(r"\s+and\s+\d", context, maxsplit=1, flags=re.I)[0]
        if "total" in context.casefold():
            label = "Total experience"
        else:
            domain = re.search(
                r"\b([A-Za-z][\w.+#-]*(?:\s+[A-Za-z][\w.+#-]*)?)\s+(?:experience|delivery)\b",
                context,
                re.I,
            )
            label = domain.group(0) if domain else "Years of experience"
        highlights.append({"value": value, "label": label})
        if len(highlights) == 2:
            break

    fact_text = [as_text(source.get("summary")), as_text(person.get("headline"))]
    for item in source.get("certificates_and_achievements", []) or []:
        if isinstance(item, dict):
            fact_text.extend(as_text(item.get(key)) for key in ("title", "description"))
    for job in source.get("professional_experience", []) or []:
        if isinstance(job, dict):
            fact_text.extend(as_text(value) for value in job.get("responsibilities", []) or [])

    money = re.compile(r"(?P<value>[$₹€£]\s?\d[\d,]*(?:\.\d+)?\s?[KMB]?\+?)\s*(?:in\s+)?(?P<label>[A-Za-z][A-Za-z /&-]{2,38})", re.I)
    for sentence in fact_text:
        match = money.search(sentence)
        if not match:
            continue
        label = re.split(r"\b(?:through|by|from|for|with)\b|[.;,:]", match.group("label"), maxsplit=1, flags=re.I)[0]
        label = label.strip(" .,:;-|")
        if label:
            money_stat = {"value": match.group("value").strip(), "label": label}
            break
    else:
        money_stat = None

    count = re.compile(
        r"(?P<value>\b\d[\d,]*(?:\.\d+)?\+?)\s+(?P<label>users?|clients?|customers?|employees?|fields?|orders?|projects?|systems?|applications?|records?|integrations?)\b",
        re.I,
    )
    count_stat = None
    for sentence in fact_text:
        match = count.search(sentence)
        if not match:
            continue
        count_stat = {"value": match.group("value"), "label": match.group("label")}
        break

    # Find skill categories already grouped by the parser. Their labels and
    # items come from the resume, so the same logic works across job types.
    role_categories = []
    seen_categories = set()

    def add_category(label, values):
        label = as_text(label)
        values = [as_text(item) for item in values if as_text(item)]
        if not label or not values or label.casefold() in seen_categories:
            return
        key = label.casefold()
        seen_categories.add(key)
        if re.search(r"cloud", label, re.I) and len(values) >= 2:
            role_categories.append({"value": "%d Clouds" % len(values), "label": ", ".join(values[:5])})
        elif re.search(r"integration|\bapis?\b", label, re.I):
            role_categories.append({"value": "Integrations", "label": " & ".join(values[:3])})
        elif re.search(r"application|software|development|team|leadership", label, re.I):
            role_categories.append({"value": label, "label": ", ".join(values[:2])})

    skills = source.get("core_skills") or {}
    if isinstance(skills, dict):
        for group, items in skills.items():
            if isinstance(items, list):
                add_category(group, items)
    for item in source.get("expertise", []) or []:
        if isinstance(item, dict):
            value = as_text(item.get("value"))
            if value:
                add_category(item.get("label"), re.split(r"\s*[;,]\s*", value))

    role_text = " ".join([
        as_text(person.get("headline")),
        *[as_text(item) for item in source.get("key_strengths", []) or []],
        *[as_text(job.get("position_title")) for job in source.get("professional_experience", []) or [] if isinstance(job, dict)],
    ])
    leadership = re.search(r"\bteam lead\b|\bteam leader\b", role_text, re.I)
    if leadership:
        application_index = next(
            (index for index, item in enumerate(role_categories)
             if re.search(r"application|software|development", item["value"], re.I)),
            None,
        )
        if application_index is not None:
            application = role_categories.pop(application_index)
            role_categories.append({"value": leadership.group(0), "label": application["value"]})
        else:
            role_categories.append({"value": leadership.group(0), "label": "Leadership"})

    certifications = [
        item for item in source.get("certifications", [])
        if isinstance(item, dict) and as_text(item.get("name"))
    ]

    # Look for explicit team sizes; never invent a team count from a job title.
    team_stat = None
    for sentence in fact_text:
        match = re.search(
            r"\b(?P<value>\d[\d,]*\+?|one|two|three|four|five|six|seven|eight|nine|ten)(?:[- ]person)?\s+"
            r"(?P<label>(?:(?:[A-Za-z][\w/&-]*)\s+){0,2}team(?:s)?)\b",
            sentence,
            re.I,
        )
        if not match:
            match = re.search(
                r"\bteam of (?P<value>\d[\d,]*\+?|one|two|three|four|five|six|seven|eight|nine|ten)\s+"
                r"(?P<label>developers?|engineers?|members?|people|consultants?|analysts?)\b",
                sentence,
                re.I,
            )
        if not match:
            continue
        context = match.group("label")
        team_stat = {
            "value": match.group("value"),
            "label": "Development team" if re.search(r"develop|engineer|software", context, re.I) else "Team size",
        }
        break

    highlights.extend(role_categories)
    if team_stat:
        highlights.append(team_stat)
    if certifications:
        highlights.append({"value": str(len(certifications)), "label": "Certifications"})
    if money_stat:
        highlights.append(money_stat)
    if count_stat:
        highlights.append(count_stat)

    # Prefer exact role skills for any remaining cards so the header highlights
    # what the candidate knows, instead of filling the row with numbers alone.
    if len(highlights) < 4:
        existing_values = {
            as_text(item.get("value")).casefold()
            for item in highlights if isinstance(item, dict)
        }
        skill_values = []
        if isinstance(skills, dict):
            for group, values in skills.items():
                if not isinstance(values, list):
                    continue
                label = as_text(group)
                label = "Core expertise" if label.casefold() in {"general", "skills"} else label
                for value in values:
                    phrase = as_text(value)
                    if phrase:
                        skill_values.append((phrase, label or "Core expertise"))
        for item in source.get("expertise", []) or []:
            if isinstance(item, dict):
                label = as_text(item.get("label")) or "Core expertise"
                skill_values.extend(
                    (phrase, label)
                    for phrase in re.split(r"\s*[;,]\s*", as_text(item.get("value")))
                    if as_text(phrase)
                )
        for phrase, label in skill_values:
            key = phrase.casefold()
            if key in existing_values or len(phrase) > 44:
                continue
            highlights.append({"value": phrase, "label": label})
            existing_values.add(key)
            if len(highlights) == 4:
                break

        # If the source has too few named skills, use factual list counts to
        # complete the row when it has enough information to be meaningful.
        roles = [
            job for job in source.get("professional_experience", []) or []
            if isinstance(job, dict) and (as_text(job.get("position_title")) or job.get("responsibilities"))
        ]
        if len(highlights) < 4 and len(roles) >= 2:
            highlights.append({"value": str(len(roles)), "label": "Experience roles"})

        industries = source.get("industries") or []
        if isinstance(industries, str):
            industries = [industries]
        unique_industries = {as_text(value).casefold() for value in industries if as_text(value)}
        if len(highlights) < 4 and len(unique_industries) >= 2:
            highlights.append({"value": str(len(unique_industries)), "label": "Industry sectors"})

    return highlights[:4]


def make_discipline_tags(source):
    """Pick resume-backed role tags plus a few exact skills to use the header space."""
    text = source_phrases(source)
    candidates = (
        (r"\bWorkday\s+Financials?\b", "Workday Financials"),
        (r"\bR2R\b|Record to Report", "R2R"),
        (r"\bP2P\b|Procure to Pay", "P2P"),
        (r"\bC2C\b|Contract to Cash", "C2C"),
    )
    matches = [label for pattern, label in candidates if re.search(pattern, text, re.I)]
    candidates_to_add = []
    skills = source.get("core_skills") or {}
    if isinstance(skills, dict):
        # Category names are useful for headings; individual skills are copied
        # verbatim from the resume and fill the next header row when available.
        candidates_to_add.extend(
            as_text(label) for label, items in skills.items()
            if as_text(label) and as_text(label).casefold() not in {"general", "skills"}
            and isinstance(items, list) and items
        )
        candidates_to_add.extend(
            as_text(item) for items in skills.values() if isinstance(items, list)
            for item in items
        )

    expertise = source.get("expertise") or []
    candidates_to_add.extend(
        as_text(item.get("label")) for item in expertise
        if isinstance(item, dict) and as_text(item.get("label"))
    )

    if not matches:
        matches.extend(
            as_text(item) for item in source.get("industries", [])
            if as_text(item)
        )

    tags = []
    seen = set()
    for item in matches + candidates_to_add:
        item = as_text(item)
        key = item.casefold()
        if not item or len(item) > 38 or key in seen:
            continue
        seen.add(key)
        tags.append(item)
        if len(tags) == 8:
            break
    return tags


def split_display_role(title):
    """Keep the hero title short; retain the secondary title as a qualifier."""
    parts = re.split(r"\s*/\s*", title, maxsplit=1)
    if len(parts) == 2 and len(title) > 40 and len(parts[0].strip()) >= 12:
        return parts[0].strip(), parts[1].strip()
    return title, ""


def as_text(value):
    text = str(value).strip() if value is not None else ""
    text = EMAIL_RE.sub("", text)
    text = LINK_RE.sub("", text)
    return PHONE_RE.sub(lambda m: "" if 10 <= len(re.sub(r"\D", "", m.group())) <= 15 else m.group(), text).strip(" ,;|•")


def as_text_list(value):
    """Accept responsibility arrays and single multiline strings from parser JSON."""
    if isinstance(value, dict):
        value = value.get("items") or value.get("values") or value.get("text") or []
    if isinstance(value, str):
        values = re.split(r"\r?\n|(?=[•▪◦])", value)
    elif isinstance(value, list):
        values = value
    else:
        values = []
    return [text for item in values if (text := as_text(item))]


def expertise_without_competency_duplicates(expertise, competencies):
    """Keep only separately listed technology/domain facts, not repeated skills."""
    def key(value):
        return re.sub(r"\W+", " ", as_text(value).casefold()).strip()

    competency_keys = {
        key(item)
        for group in competencies
        for item in group.get("items", [])
        if key(item)
    }
    if not isinstance(expertise, list):
        return []

    grouped = {}
    seen = set()
    for item in expertise:
        if not isinstance(item, dict):
            continue
        label = as_text(item.get("label"))
        value = as_text(item.get("value"))
        if not label or not value:
            continue

        # Split list-like values and remove repeated competency phrases while
        # preserving other tools and domain details from the same entry.
        parts = re.split(r"\s*(?:;|,|\||\r?\n|\u2022)\s*", value)
        for part in parts:
            part = part.strip(" \t\r\n,;|\u2022")
            part_key = key(part)
            part_tokens = set(part_key.split())
            duplicate_of_competency = any(
                part_key == competency_key
                or (
                    len(part_tokens) >= 2
                    and (
                        part_tokens.issubset(set(competency_key.split()))
                        or (
                            len(competency_key.split()) >= 2
                            and set(competency_key.split()).issubset(part_tokens)
                        )
                    )
                )
                for competency_key in competency_keys
            )
            if not part_key or duplicate_of_competency or part_key in seen:
                continue
            seen.add(part_key)
            label_key = re.sub(r"\s+", " ", label.casefold()).strip()
            if label_key not in grouped:
                grouped[label_key] = {"label": label, "values": []}
            grouped[label_key]["values"].append(part)
    # One table row per heading, with distinct source facts joined in its value.
    return [
        {"label": entry["label"], "value": "; ".join(entry["values"])}
        for entry in grouped.values()
    ]


def make_awards_recognition(source):
    """Keep only source-listed awards and recognition; omit other achievements."""
    candidates = []
    for field in ("awards_and_recognition", "certificates_and_achievements"):
        values = source.get(field) or []
        if isinstance(values, str):
            values = [values]
        if isinstance(values, list):
            candidates.extend((item, field == "certificates_and_achievements") for item in values)

    results = []
    seen = set()
    for item, filter_legacy_value in candidates:
        if isinstance(item, dict):
            title = as_text(item.get("title") or item.get("name") or item.get("achievement") or item.get("milestone"))
            detail_value = item.get("description") or item.get("details") or item.get("result")
            detail = " ".join(as_text(part) for part in detail_value) if isinstance(detail_value, list) else as_text(detail_value)
            date = as_text(item.get("date") or item.get("year"))
            description = " ".join(part for part in (title, detail, date) if part)
            is_award = re.search(r"\b(award|recognition|recognized|recognised|honou?r|accolade)\b", description, re.I)
            if filter_legacy_value and not is_award:
                continue
            value = " — ".join(part for part in (title, detail, date) if part)
        else:
            value = as_text(item)
            if filter_legacy_value and not re.search(r"\b(award|recognition|recognized|recognised|honou?r|accolade)\b", value, re.I):
                continue
        key = value.casefold()
        if value and key not in seen:
            seen.add(key)
            results.append(value)
    return results


def convert(source):
    person = source.get("personal_info") or {}
    skills = source.get("core_skills") or {}
    competencies = [
        {"group": as_text(group), "items": [as_text(item) for item in items if as_text(item)]}
        for group, items in skills.items()
        if isinstance(items, list) and items
    ]

    projects = []
    for job in source.get("professional_experience") or []:
        if not isinstance(job, dict):
            continue
        title = as_text(job.get("position_title"))
        company = as_text(job.get("company"))

        def without_company(value):
            value = as_text(value)
            if company:
                value = re.sub(re.escape(company), "", value, flags=re.I)
                value = re.sub(r"\s+", " ", value)
                value = re.sub(r"\s+([,.;:])", r"\1", value)
                value = re.sub(r"([—–-])\s*([—–-])", r"\1", value)
                value = value.strip(" \t\r\n,;|—–-")
            return value

        raw_responsibilities = (
            job.get("responsibilities")
            or job.get("key_responsibilities")
            or job.get("responsibility")
            or job.get("highlights")
            or job.get("duties")
        )
        highlights = [without_company(item) for item in as_text_list(raw_responsibilities)]
        highlights = [item for item in highlights if item]
        raw_outcomes = job.get("outcomes") or job.get("key_outcomes") or job.get("achievements")
        outcomes = [without_company(item) for item in as_text_list(raw_outcomes)]
        outcomes = [item for item in outcomes if item]
        technologies = [without_company(item) for item in as_text_list(job.get("technologies"))]
        technologies = [item for item in technologies if item]
        dates = as_text(job.get("Dates")) or " - ".join(
            part for part in (as_text(job.get("start_date")), as_text(job.get("end_date"))) if part
        )
        projects.append({
            "dates": dates,
            "title": without_company(job.get("project_title")) or without_company(title),
            "client": "",
            "role": without_company(title),
            "location": without_company(job.get("location")),
            "technologies": technologies,
            "description": without_company(job.get("project_overview")),
            "highlights": highlights,
            "outcomes": outcomes,
            "industry": without_company(job.get("industry")),
        })

    education = []
    for item in source.get("education") or []:
        if not isinstance(item, dict):
            continue
        qualification = as_text(item.get("degree_level") or item.get("degree_type"))
        subject = as_text(item.get("Field of Study"))
        if subject:
            qualification = (qualification + " — " + subject).strip(" —")
        education.append({
            "qualification": qualification,
            "institution": as_text(item.get("institution")),
            "year": as_text(item.get("year") or item.get("Dates")),
        })

    headline = as_text(person.get("headline"))
    headline_is_summary = len(headline) > 60 or bool(re.search(r"[.!?]", headline))
    latest_position_title = next(
        (
            as_text(job.get("position_title"))
            for job in (source.get("professional_experience") or [])
            if isinstance(job, dict) and as_text(job.get("position_title"))
        ),
        "",
    )
    source_role_title = latest_position_title if headline_is_summary or not headline else headline
    role_title, role_qualifier = split_display_role(source_role_title)
    summary_text = as_text(source.get("summary"))
    summary_parts = []
    if headline_is_summary:
        summary_parts.append(headline)
    if summary_text and summary_text not in summary_parts:
        summary_parts.append(summary_text)

    name = as_text(person.get("full_name"))
    # Work experience technologies are valid expertise facts too. Add only
    # explicitly listed tools/platforms, then remove anything already shown
    # under CORE COMPETENCIES and any duplicate across experience records.
    raw_expertise = (
        source.get("expertise")
        or source.get("technology_domain_expertise")
        or source.get("technology_and_domain_expertise")
        or source.get("domain_expertise")
        or []
    )
    if isinstance(raw_expertise, dict):
        if "value" in raw_expertise:
            expertise_candidates = [raw_expertise]
        else:
            expertise_candidates = [
                {"label": as_text(label), "value": "; ".join(as_text_list(value))}
                for label, value in raw_expertise.items()
                if as_text_list(value)
            ]
    elif isinstance(raw_expertise, str):
        expertise_candidates = [{"label": "Technology & Platforms", "value": value}
                                for value in as_text_list(raw_expertise)]
    elif isinstance(raw_expertise, list):
        expertise_candidates = list(raw_expertise)
    else:
        expertise_candidates = []
    for job in source.get("professional_experience") or []:
        if not isinstance(job, dict):
            continue
        technologies = as_text_list(job.get("technologies"))
        expertise_candidates.extend(
            {"label": "Technology & Platforms", "value": technology}
            for technology in technologies
        )
    expertise_candidates.extend(
        {"label": "Domain", "value": industry}
        for industry in as_text_list(source.get("industries"))
    )

    profile = normalize_profile({
        "full_name": name,
        "role_title": role_title,
        "role_qualifier": role_qualifier,
        "practice": "",
        "total_years": "",
        "discipline_tags": make_discipline_tags(source),
        # Only show header metrics explicitly supplied by the resume parser.
        # Do not compute counts from lists or manufacture display labels.
        "headline_stats": [
            {"value": as_text(item.get("value")), "label": as_text(item.get("label"))}
            for item in source.get("headline_stats", [])
            if isinstance(item, dict) and as_text(item.get("value")) and as_text(item.get("label"))
        ][:5],
        # Contact data is intentionally omitted from every generated CIFL profile.
        "contact": {},
        "summary": summary_parts,
        "key_strengths": source.get("key_strengths") or [],
        "competencies": competencies,
        # Keep distinct parser expertise and exact technologies from experience;
        # never repeat facts already listed as core competencies.
        "expertise": expertise_without_competency_duplicates(expertise_candidates, competencies),
        "industries": source.get("industries") or [],
        "certifications": [
            as_text(item.get("name")) for item in source.get("certifications", [])
            if isinstance(item, dict) and as_text(item.get("name"))
        ],
        "awards_recognition": make_awards_recognition(source),
        "projects": projects,
        "education": education,
    })
    return profile


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input_json", help="JSON created by resume_parser.py")
    parser.add_argument("-o", "--output", help="destination DOCX path")
    args = parser.parse_args()

    input_path = Path(args.input_json)
    if not input_path.is_file():
        parser.error("JSON file not found: " + str(input_path))
    try:
        source = json.loads(input_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        parser.error("Could not read valid JSON: " + str(exc))

    output_path = Path(args.output) if args.output else input_path.with_name(input_path.stem + "-CIFL-profile.docx")
    output_path.parent.mkdir(parents=True, exist_ok=True)
    profile = convert(source)
    output_path.write_bytes(build_docx(profile))
    print("Created CIFL Word profile: " + str(output_path))
    print("Mapped experience records: %d" % len(profile["projects"]))
    print("Mapped education records: %d" % len(profile["education"]))
    print("Note: the parser JSON does not contain the full verbatim resume text, so the source-text appendix is unavailable.")


if __name__ == "__main__":
    main()
