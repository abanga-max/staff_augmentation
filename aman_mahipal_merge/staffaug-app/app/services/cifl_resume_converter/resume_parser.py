#!/usr/bin/env python3
"""
resume_parser.py
=================
Extracts structured data from a resume PDF and outputs clean JSON,
designed to be consumed by a downstream form-filling bot (Selenium,
Playwright, ATS auto-fill scripts, etc.)

PIPELINE
--------
1. Extract raw text from the PDF (pdfplumber)
2. Send that text to the Claude API with a strict JSON schema prompt
3. Validate + save the structured JSON output

WHY THIS APPROACH
------------------
Resumes vary enormously in layout, section naming, and formatting.
Regex-only parsing is brittle and breaks on every new resume format.
Using an LLM to do the structuring step (after a clean text extraction)
handles that variability while still guaranteeing a consistent JSON
schema on the way out.

SETUP
-----
    pip install pdfplumber requests

    export ANTHROPIC_API_KEY="your-key-here"

USAGE
-----
    python3 resume_parser.py path/to/resume.pdf
    python3 resume_parser.py path/to/resume.pdf -o output.json
"""

import argparse
import json
import os
import sys
from pathlib import Path

import requests

ANTHROPIC_API_URL = "https://api.anthropic.com/v1/messages"
MODEL = "claude-sonnet-4-6"

# ---------------------------------------------------------------------------
# 1. PDF TEXT EXTRACTION
# ---------------------------------------------------------------------------

def extract_text_from_pdf(pdf_path: str) -> str:
    """Extract raw text from every page of the PDF."""
    import pdfplumber

    text_chunks = []
    with pdfplumber.open(pdf_path) as pdf:
        for page in pdf.pages:
            page_text = page.extract_text()
            if page_text:
                text_chunks.append(page_text)
    text = "\n".join(text_chunks)
    if not text.strip():
        raise ValueError(
            "No extractable text found. This PDF may be scanned/image-based "
            "and would need OCR (pytesseract) instead of direct text extraction."
        )
    return text


# ---------------------------------------------------------------------------
# 2. JSON SCHEMA DEFINITION (this is what the bot will consume downstream)
# ---------------------------------------------------------------------------

# This schema mirrors custom_output.json's actual fields -- it grew past
# resume_parser.py's original design (built before Workday support) as
# real ATS testing (Workday's My Information/Work Experience/Education/
# Certifications pages) revealed exactly what downstream fields are
# needed and how they need to be shaped. Two things in particular are
# NOT obvious from a resume's own wording and had to be learned the
# hard way against real forms:
#   - "degree_level" needs to be a formal credential name ("Bachelor of
#     Arts") separate from "Field of Study" (the subject) -- ATS Degree
#     dropdowns want the credential, not the major, and picking a
#     subject-sounding option there was a confirmed real bug.
#   - "certifications" (real, issued credentials) must be kept SEPARATE
#     from "certificates_and_achievements" (awards, talks, publications,
#     board memberships) -- mixing them was a confirmed real bug where
#     the tool tried to create Workday Certification rows for things
#     that were never certifications at all.
JSON_SCHEMA_DESCRIPTION = """
Return ONLY valid JSON (no markdown fences, no preamble, no commentary),
matching exactly this structure:

{
  "personal_info": {
    "full_name": string,
    "headline": string or null,
    "Address": string or null,       // street address line only (e.g. "123 Queen St West") -- leave null if the resume doesn't state one; NEVER invent a street address
    "location": string or null,      // "City, Province/State abbreviation", e.g. "Toronto, ON"
    "Postal Code": string or null,
    "phone": string or null,
    "email": string or null,
    "linkedin": string or null,
    "website": string or null
  },
  "summary": string or null,
  "headline_stats": [                    // explicit resume facts for the CIFL header, if any
    {"value": string, "label": string} // copy both; do not calculate counts or infer labels
  ],
  "professional_experience": [
    {
      "position_title": string,
      "project_title": string or null, // explicit project name, if the resume names one; do not create one
      "company": string,
      "location": string or null,    // exact city/region stated for this role; leave null when missing
      "start_date": string,          // e.g. "Mar 2021"
      "end_date": string,            // e.g. "Present" or "Feb 2021"
      "Dates": string,                // convenience display string, e.g. "Mar 2021 - Present"
      "project_overview": string or null, // exact source description/context for this project or role
      "industry": string or null,          // project/role industry, only if explicitly stated
      "technologies": [string],       // tools/technologies explicitly tied to this project or role
      "responsibilities": [string],   // exact source responsibility bullets
      "outcomes": [string]            // exact source results/achievements/metrics tied to this project or role
    }
  ],
  "education": [
    {
      "degree_type": string,         // informal level as the resume phrases it, e.g. "Master's", "Bachelor's (Honours)"
      "degree_level": string,        // the FORMAL credential name (e.g. "Master of Arts", "Bachelor of Science", "Bachelor of Arts", "Master of Business Administration", "High School, GED") -- infer this from context even if the resume only writes an abbreviation like "M.A." or "B.Sc."; this is what ATS Degree dropdowns expect, NOT the subject studied
      "Field of Study": string,      // the subject/major (e.g. "Communication Studies") -- kept separate from degree_level
      "institution": string,
      "GPA": string or null,
      "year": string,                // graduation year
      "Dates": string                 // convenience display string, e.g. "2013 - 2015" (or just the year if no start date is known)
    }
  ],
  "core_skills": {
    "<category name>": [string]      // group skills under whatever categories the resume uses
  },
  "key_strengths": [string],         // explicit strengths/strength statements from the resume
  "expertise": [                     // items for CIFL TECHNOLOGY & DOMAIN EXPERTISE
    {"label": string, "value": string}
  ],
  "industries": [string],            // explicitly supported industry/domain exposure

  "certifications": [
    {
      "name": string,                // e.g. "AWS Certified Solutions Architect", "Project Management Professional (PMP)"
      "issuer": string or null,
      "certification_number": string or null,
      "issued_date": string or null,
      "expiration_date": string or null,
      "specialties": [string]        // usually empty unless the resume names sub-specialties of the credential
    }
  ],
  "certificates_and_achievements": [
    {
      "title": string,
      "issuer_or_context": string or null,
      "date": string or null,
      "description": string or null
    }
  ],
  "awards_and_recognition": [string], // exact source-listed awards, honors, or recognition; empty if none
  "volunteer_experience": [
    {
      "position_title": string,
      "organization": string,
      "start_date": string or null,
      "end_date": string or null,
      "responsibilities": [string]
    }
  ],
  "languages": [
    {
      "language": string,
      "overall_level": string,       // e.g. "Native", "Professional proficiency", "Conversational"
      "speaking": string or null,
      "reading": string or null,
      "writing": string or null
    }
  ]
}

RULES:
- If a field/section is not present in the resume, use null or an empty array/object as appropriate.
- Do not invent information that is not present in the source text -- this applies especially to
  "Address" (a resume rarely states a full street address; leave it null rather than guessing), role
  locations, and any date, number, or credential detail that isn't explicitly written.
- Preserve dates and numbers exactly as written in the resume, in addition to producing the "Dates"
  convenience string.
- Keep "summary" to no more than 200 words. Use only role-relevant statements supported by the resume and do not add claims.
- "headline_stats" should contain up to four concise, role-relevant facts for the CIFL header. Prioritize explicitly stated years in the candidate's main field or technology, total career experience, role-related expertise or team scope, and measurable business impact. Use facts and numbers clearly stated in the resume only; do not calculate counts, invent metrics, or add a label the source does not support. If fewer than three clear facts exist, return fewer rather than padding.
- For every experience record, keep the job title in "position_title" and copy an explicitly named project into "project_title"; leave it null if none is named. Never make up a project title.
- For every professional experience entry, inspect all nearby bullets and descriptive sentences in that role's section, up to the next role heading. Put explicit day-to-day duties and tasks in "responsibilities" and copy their source wording exactly. Do not leave "responsibilities" empty when the resume has role-related task bullets or sentences. Keep up to six role-relevant responsibility items per entry; retain every distinct explicit outcome in "outcomes" without duplicating it in both fields. Keep overview/context, technologies, responsibilities, and outcomes in their separate fields. Never infer duties or attach general skills to a role without source evidence.
- For CIFL output, extract explicit "key_strengths", "expertise", and "industries" separately. Include up to five concise, role-relevant strength statements that are explicitly supported by the resume; write strengths as short phrases (normally 3-7 words) by removing filler wording while keeping the source meaning. Do not turn ordinary skills into claims about strengths. Do not duplicate a skill as a strength or infer an industry from an employer name. Put competency bullets only in "core_skills". Put only distinct, explicitly stated technologies, platforms, tools, or domain details in "expertise"; never copy or paraphrase "core_skills" items there. If there is no separate expertise information after removing overlap with "core_skills", return an empty "expertise" array. These fields are required for correct heading placement even when their values are empty.
- "core_skills": if the resume groups skills under headers (e.g. "Communication", "Leadership"), use those
  exact headers as keys. If skills are just a flat list, use a single key "General".
- For languages, if the resume only gives ONE overall proficiency level (not broken down by
  speaking/reading/writing), put that value in "overall_level" and set speaking/reading/writing to null.
- CERTIFICATIONS vs ACHIEVEMENTS: put a genuine professional/technical CREDENTIAL issued by a
  recognized certifying body (e.g. "AWS Certified Solutions Architect", "PMP", "CPA", "CSCP") into
  "certifications". Put everything else resume-worthy that is NOT itself a certification -- awards,
  speaking engagements, publications, board/committee memberships, media mentions -- into
  "certificates_and_achievements" instead. Never list the same item in both.
- For "awards_and_recognition", include only explicitly stated awards, honors, or recognition.
  Copy exact source wording; leave it empty if the resume contains none. Do not treat ordinary
  work results, metrics, certifications, talks, or publications as awards.
- "degree_level" must always be a formal credential phrase an ATS dropdown would recognize (e.g.
  "Bachelor of Arts", "Bachelor of Science", "Bachelor of Business Management", "Master of Arts",
  "Master of Science", "Master of Business Administration", "Associate of Arts", "Doctor of Philosophy",
  "Juris Doctor", "High School, GED") -- expand common abbreviations ("B.A." -> "Bachelor of Arts",
  "B.Sc."/"B.S." -> "Bachelor of Science", "M.A." -> "Master of Arts", "MBA" -> "Master of Business
  Administration", etc.) rather than copying the resume's shorthand verbatim.
"""


def build_prompt(resume_text: str, cover_letter_text: str = None) -> str:
    cover_letter_block = ""
    if cover_letter_text and cover_letter_text.strip():
        cover_letter_block = f"""

The candidate's COVER LETTER is also provided below. Use it only to fill in genuine GAPS the resume
doesn't cover (e.g. an additional skill or soft-skill context explicitly stated there) -- for any
factual data both documents cover (titles, companies, dates), the resume is authoritative; do not let
the cover letter override or contradict it.

COVER LETTER TEXT:
---
{cover_letter_text}
---"""

    return f"""You are a precise resume-parsing engine. Extract structured data from the
resume text below and return it as JSON.

{JSON_SCHEMA_DESCRIPTION}

RESUME TEXT:
---
{resume_text}
---{cover_letter_block}

Return ONLY the JSON object, nothing else."""


# ---------------------------------------------------------------------------
# 3. CLAUDE API CALL
# ---------------------------------------------------------------------------

def parse_resume_with_claude(resume_text: str, api_key: str, cover_letter_text: str = None) -> dict:
    prompt = build_prompt(resume_text, cover_letter_text)

    response = requests.post(
        ANTHROPIC_API_URL,
        headers={
            "Content-Type": "application/json",
            "x-api-key": api_key,
            "anthropic-version": "2023-06-01",
        },
        json={
            "model": MODEL,
            "max_tokens": 4000,
            "messages": [{"role": "user", "content": prompt}],
        },
        timeout=60,
    )
    response.raise_for_status()
    data = response.json()

    raw_text = "".join(
        block.get("text", "") for block in data.get("content", []) if block.get("type") == "text"
    ).strip()

    # Strip accidental markdown fences, just in case
    if raw_text.startswith("```"):
        raw_text = raw_text.strip("`")
        if raw_text.startswith("json"):
            raw_text = raw_text[4:]
        raw_text = raw_text.strip()

    try:
        return json.loads(raw_text)
    except json.JSONDecodeError as e:
        raise ValueError(
            f"Claude did not return valid JSON. Error: {e}\n\nRaw response:\n{raw_text}"
        )


def parse_resume_with_ollama(
    resume_text: str,
    model: str = None,
    api_url: str = None,
    cover_letter_text: str = None,
) -> dict:
    """Structure resume text with a local Ollama server; no cloud API or OpenAI SDK."""
    model = model or os.environ.get("OLLAMA_MODEL", "llama3.2:3b")
    api_url = api_url or os.environ.get("OLLAMA_URL", "http://127.0.0.1:11434/api/generate")
    prompt = build_prompt(resume_text, cover_letter_text)
    try:
        response = requests.post(
            api_url,
            json={
                "model": model,
                "prompt": prompt,
                "stream": False,
                "format": "json",
                "options": {"temperature": 0.1},
            },
            timeout=300,
        )
    except requests.exceptions.ConnectionError as error:
        raise RuntimeError(
            "Cannot connect to Ollama at %s. Start the Ollama app/server, then retry." % api_url
        ) from error
    except requests.exceptions.Timeout as error:
        raise RuntimeError(
            "Ollama did not finish within 300 seconds. Try one resume at a time or a smaller model."
        ) from error
    response.raise_for_status()
    raw_text = response.json().get("response", "").strip()
    try:
        return json.loads(raw_text)
    except json.JSONDecodeError as error:
        raise ValueError(
            f"Ollama did not return valid JSON. Error: {error}\n\nRaw response:\n{raw_text}"
        ) from error


# ---------------------------------------------------------------------------
# 3b. OPENAI API CALL (same schema/prompt as above, different provider --
#     use this instead of parse_resume_with_claude() if the rest of your
#     pipeline (e.g. ai_agent.py) is already using OpenAI, so you only
#     need one API key/provider for the whole project.)
# ---------------------------------------------------------------------------

def parse_resume_with_openai(resume_text: str, api_key: str, cover_letter_text: str = None) -> dict:
    """Call OpenAI's Chat Completions HTTP endpoint using requests (no SDK/jiter)."""
    prompt = build_prompt(resume_text, cover_letter_text)
    model = os.environ.get("OPENAI_MODEL", "gpt-4o-mini")
    try:
        response = requests.post(
            "https://api.openai.com/v1/chat/completions",
            headers={
                "Authorization": "Bearer " + api_key,
                "Content-Type": "application/json",
            },
            json={
                "model": model,
                "response_format": {"type": "json_object"},
                "messages": [
                    {
                        "role": "system",
                        "content": "You are a precise resume-parsing engine. Return ONLY valid JSON matching exactly the schema given in the user's instructions -- no markdown fences, no commentary.",
                    },
                    {"role": "user", "content": prompt},
                ],
                "temperature": 0.1,
            },
            timeout=(15, 180),
        )
    except requests.exceptions.ConnectionError as error:
        raise RuntimeError("Could not connect to the OpenAI API. Check the network connection or company proxy.") from error
    except requests.exceptions.Timeout as error:
        raise RuntimeError("The OpenAI API request timed out. Try again or process fewer resumes at once.") from error

    if not response.ok:
        try:
            api_message = response.json().get("error", {}).get("message", "")
        except (ValueError, AttributeError):
            api_message = ""
        detail = (": " + api_message) if api_message else ""
        raise RuntimeError("OpenAI API returned HTTP %s%s" % (response.status_code, detail))

    try:
        raw_text = response.json()["choices"][0]["message"]["content"].strip()
    except (ValueError, KeyError, IndexError, TypeError, AttributeError) as error:
        raise ValueError("OpenAI API response did not contain the expected JSON message.") from error

    # Strip accidental markdown fences, just in case
    if raw_text.startswith("```"):
        raw_text = raw_text.strip("`")
        if raw_text.startswith("json"):
            raw_text = raw_text[4:]
        raw_text = raw_text.strip()

    try:
        return json.loads(raw_text)
    except json.JSONDecodeError as e:
        raise ValueError(
            f"OpenAI did not return valid JSON. Error: {e}\n\nRaw response:\n{raw_text}"
        )


def compute_counts(structured_data: dict) -> dict:
    """
    Exact entry counts per section -- playwright_agent.py's
    get_profile_count() reads these directly instead of asking the AI
    to guess how many Work Experience/Education/Certifications rows to
    create on an ATS form, which was a confirmed source of bugs (wrong
    row counts) before "counts" existed. Every section that has its own
    ATS row-management (professional_experience, education,
    certifications, languages) MUST have a counts entry, not just the
    ones the original schema happened to include.
    """
    return {
        "professional_experience": len(structured_data.get("professional_experience", [])),
        "education": len(structured_data.get("education", [])),
        "certifications": len(structured_data.get("certifications", [])),
        "certificates_and_achievements": len(structured_data.get("certificates_and_achievements", [])),
        "volunteer_experience": len(structured_data.get("volunteer_experience", [])),
        "languages": len(structured_data.get("languages", [])),
    }


def generate_candidate_profile(
    resume_path: str,
    cover_letter_path: str = None,
    output_path: str = "custom_output.json",
    provider: str = "openai",
    api_key: str = None,
) -> dict:
    """
    The single entry point the Streamlit app (and anything else) should
    call to turn a resume (+ optional cover letter) into the
    custom_output.json profile that BOTH the careers.eu/SuccessFactors
    flow and the Workday flow in playwright_agent.py already read as
    their sole source of candidate facts. Generating a new profile this
    way does not change anything about how either ATS flow fills forms
    -- they only ever read whatever ends up at `output_path`, so this
    is purely about how that file gets produced.

    `provider`: "openai" (default -- reuses the same OPENAI_API_KEY
    already configured for ai_agent.py, so the project only needs one
    API key) or "claude" (needs ANTHROPIC_API_KEY instead).
    """

    if provider not in ("openai", "claude"):
        raise ValueError(f"Unknown provider '{provider}' -- expected 'openai' or 'claude'.")

    resume_text = extract_text_from_pdf(resume_path)

    cover_letter_text = None
    if cover_letter_path and os.path.exists(cover_letter_path):
        try:
            cover_letter_text = extract_text_from_pdf(cover_letter_path)
        except ValueError:
            # A cover letter that fails extraction (e.g. scanned/image-
            # only) is optional context -- skip it rather than failing
            # the whole profile generation over a non-essential input.
            cover_letter_text = None

    if provider == "openai":
        resolved_key = api_key or os.environ.get("OPENAI_API_KEY")
        if not resolved_key:
            raise RuntimeError("OPENAI_API_KEY is not set (checked environment / .env).")
        structured_data = parse_resume_with_openai(resume_text, resolved_key, cover_letter_text)
    else:
        resolved_key = api_key or os.environ.get("ANTHROPIC_API_KEY")
        if not resolved_key:
            raise RuntimeError("ANTHROPIC_API_KEY is not set (checked environment / .env).")
        structured_data = parse_resume_with_claude(resume_text, resolved_key, cover_letter_text)

    structured_data["counts"] = compute_counts(structured_data)

    with open(output_path, "w", encoding="utf-8") as f:
        json.dump(structured_data, f, indent=2, ensure_ascii=False)

    return structured_data


# ---------------------------------------------------------------------------
# MAIN
# ---------------------------------------------------------------------------

def main():
    parser = argparse.ArgumentParser(description="Parse a resume PDF into structured JSON.")
    parser.add_argument("pdf_path", help="Path to the resume PDF")
    parser.add_argument(
        "-o", "--output", default=None, help="Output JSON path (default: <pdf_name>.json)"
    )
    parser.add_argument(
        "-c", "--cover-letter", default=None, help="Optional path to a cover letter PDF for extra context"
    )
    parser.add_argument(
    "--provider", choices=["claude", "openai"], default="openai",
    help="Which LLM provider to use (default: openai)"
)
    args = parser.parse_args()

    pdf_path = Path(args.pdf_path)
    if not pdf_path.exists():
        sys.exit(f"File not found: {pdf_path}")

    if args.provider == "claude":
        api_key = os.environ.get("ANTHROPIC_API_KEY")
        if not api_key:
            sys.exit(
                "ANTHROPIC_API_KEY environment variable is not set.\n"
                "Set it with: export ANTHROPIC_API_KEY='your-key-here'"
            )
    else:
        api_key = os.environ.get("OPENAI_API_KEY")
        if not api_key:
            sys.exit(
                "OPENAI_API_KEY environment variable is not set.\n"
                "Set it with: export OPENAI_API_KEY='your-key-here'"
            )

    output_path = Path(args.output) if args.output else pdf_path.with_suffix(".json")

    print(f"Extracting text from {pdf_path}...")

    print(f"Sending to {args.provider} for structured parsing...")
    structured_data = generate_candidate_profile(
        resume_path=str(pdf_path),
        cover_letter_path=args.cover_letter,
        output_path=str(output_path),
        provider=args.provider,
        api_key=api_key,
    )

    print(f"Done. Structured resume data saved to: {output_path}")
    print()
    print("Summary:")
    counts = structured_data["counts"]
    print(f"  Jobs (professional experience): {counts['professional_experience']}")
    print(f"  Education degrees:              {counts['education']}")
    print(f"  Certifications:                 {counts['certifications']}")
    print(f"  Certificates & achievements:    {counts['certificates_and_achievements']}")
    print(f"  Volunteer experiences:          {counts['volunteer_experience']}")
    print(f"  Languages:                      {counts['languages']}")


if __name__ == "__main__":
    main()
