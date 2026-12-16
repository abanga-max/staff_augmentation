"""AI JD matching.

Two features:
  * analyze_jd()          - reads a JD and returns structured requirements (skills, experience, title variants).
  * evaluate_candidates() - scores candidates against a JD like a recruiter would, with reasons.

The admin picks the provider: Anthropic Claude (default) or any provider in ai_providers.py (OpenAI, Gemini,
Groq, OpenRouter, Mistral, DeepSeek, local Ollama). Rule-based scoring (matching.py) still runs for every
candidate because it is free and instant; the AI then re-scores the top N, so cost stays predictable.
Candidate contact details (name, email, phone, links) are never sent: profiles are anonymised under a
reference number, which also keeps the evaluation free of name bias.
"""
import json
import re
import os
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import date

import anthropic

from ..models import AppSetting
from .ai_providers import PROVIDERS, ProviderError, chat_json, env_key, provider_info

DEFAULT_PROVIDER = "anthropic"
DEFAULT_MODEL = "claude-opus-5-5"
MODEL_CHOICES = {
    "claude-opus-5-5": "Claude Opus 5.5 (best quality, default)",
    "claude-sonnet-5-5": "Claude Sonnet 5.5 (faster, about half the cost)",
    "claude-haiku-5-5": "Claude Haiku 5.5 (cheapest, high volume)",
}
EFFORT_CHOICES = ["low", "medium", "high"]
# Claude models that accept the server-side refusal fallback parameter.
FALLBACK_MODELS = {"claude-opus-5-5", "claude-sonnet-5-5", "claude-fable-5-2", "claude-fable-5-1", "claude-opus-5"}
VERDICTS = ["Strong match", "Good match", "Partial match", "Weak match"]


class AIError(Exception):
    pass


@dataclass
class AISettings:
    enabled: bool
    provider: str
    api_key: str | None
    model: str
    base_url: str | None
    effort: str
    top_n: int
    batch_size: int
    resume_chars: int
    parse_resumes: bool = False  # use AI to read uploaded resumes into candidate fields
    parse_scanned: bool = False  # also read scanned PDFs / photos (sends the page images)

    @property
    def provider_name(self):
        return provider_info(self.provider)["name"]

    @property
    def has_credentials(self):
        if self.provider == "anthropic":
            return bool(self.api_key or env_key("anthropic") or os.environ.get("ANTHROPIC_AUTH_TOKEN"))
        if provider_info(self.provider).get("needs_key", True) is False:
            return True
        return bool(self.api_key or env_key(self.provider))

    @property
    def ready(self):
        return self.enabled and self.has_credentials and bool(self.model)


def _int(value, default, lo, hi):
    try:
        return max(lo, min(hi, int(value)))
    except (TypeError, ValueError):
        return default


def provider_key(provider):
    key = AppSetting.get(f"ai_key_{provider}")
    if not key and provider == "anthropic":
        key = AppSetting.get("ai_api_key")  # setting name used before multi-provider support
    return key


def provider_model(provider):
    model = AppSetting.get(f"ai_model_{provider}")
    if not model and provider == "anthropic":
        model = AppSetting.get("ai_model")
    return model or provider_info(provider).get("default_model", "")


def provider_base_url(provider):
    return AppSetting.get(f"ai_base_url_{provider}") or provider_info(provider).get("base_url")


def get_settings(provider=None) -> AISettings:
    active = AppSetting.get("ai_provider", DEFAULT_PROVIDER)
    provider = provider or (active if active in PROVIDERS else DEFAULT_PROVIDER)
    effort = AppSetting.get("ai_effort", "medium")
    return AISettings(
        enabled=AppSetting.get("ai_enabled", "0") == "1",
        provider=provider,
        api_key=provider_key(provider),
        model=provider_model(provider),
        base_url=provider_base_url(provider),
        effort=effort if effort in EFFORT_CHOICES else "medium",
        top_n=_int(AppSetting.get("ai_top_n"), 25, 1, 200),
        batch_size=_int(AppSetting.get("ai_batch_size"), 5, 1, 10),
        resume_chars=_int(AppSetting.get("ai_resume_chars"), 12000, 1000, 60000),
        parse_resumes=AppSetting.get("ai_parse_resumes", "0") == "1",
        parse_scanned=AppSetting.get("ai_parse_scanned", "0") == "1",
    )


def _client(s: AISettings):
    # No key saved -> the SDK falls back to ANTHROPIC_API_KEY / ANTHROPIC_AUTH_TOKEN from the environment.
    kwargs = {"max_retries": 3, "timeout": 180.0}
    if s.api_key:
        kwargs["api_key"] = s.api_key
    return anthropic.Anthropic(**kwargs)


def _call(s: AISettings, system, user_content, schema, max_tokens=16000):
    """One structured-output request to the configured provider. Returns (parsed_json, usage_dict)."""
    if s.provider != "anthropic":
        system_text = system if isinstance(system, str) else "".join(b["text"] for b in system)
        try:
            return chat_json(s.provider, s.api_key or env_key(s.provider), s.base_url, s.model,
                             system_text, user_content, schema)
        except ProviderError as e:
            raise AIError(str(e))
    return _call_anthropic(s, system, user_content, schema, max_tokens)


def _call_anthropic(s: AISettings, system, user_content, schema, max_tokens=16000):
    kwargs = dict(
        model=s.model,
        max_tokens=max_tokens,
        system=system,
        messages=[{"role": "user", "content": user_content}],
        output_config={"effort": s.effort, "format": {"type": "json_schema", "schema": schema}},
    )
    client = _client(s)
    try:
        if s.model in FALLBACK_MODELS:
            # If the model declines a request, the API retries it on a suitable fallback model.
            response = client.beta.messages.create(
                betas=["server-side-fallback-2026-07-01"], fallbacks="default", **kwargs)
        else:
            response = client.messages.create(**kwargs)
    except anthropic.AuthenticationError:
        raise AIError("Invalid Anthropic API key (Admin > AI Matching).")
    except anthropic.PermissionDeniedError:
        raise AIError("The API key doesn't have access to this model.")
    except anthropic.NotFoundError:
        raise AIError(f"Model '{s.model}' not found.")
    except anthropic.RateLimitError:
        raise AIError("Anthropic rate limit reached; try again in a minute or lower the batch size.")
    except anthropic.BadRequestError as e:
        raise AIError(f"Request rejected: {e.message}")
    except anthropic.APIStatusError as e:
        raise AIError(f"Anthropic API error {e.status_code}; try again later.")
    except anthropic.APIConnectionError:
        raise AIError("Could not reach the Anthropic API (network error).")

    if response.stop_reason == "refusal":
        raise AIError("The model declined to evaluate this content.")
    if response.stop_reason == "max_tokens":
        raise AIError("The AI response was cut off; lower the batch size.")
    text = next((b.text for b in response.content if b.type == "text"), None)
    if not text:
        raise AIError("Empty AI response.")
    try:
        data = json.loads(text)
    except ValueError:
        raise AIError("AI returned invalid JSON.")
    usage = {"input": response.usage.input_tokens or 0, "output": response.usage.output_tokens or 0}
    return data, usage


def _str_list(value, limit=8):
    if isinstance(value, str):
        value = [v.strip() for v in value.split(",")]
    return [str(v).strip() for v in (value or []) if str(v).strip()][:limit]


def _num(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def test_connection(s: AISettings):
    schema = {"type": "object", "properties": {"ok": {"type": "boolean"}}, "required": ["ok"],
              "additionalProperties": False}
    data, _ = _call(s, "Reply with ok=true.", "Connection test.", schema, max_tokens=2000)
    return bool(data.get("ok"))


# ---------------------------------------------------------------- Resume reading
RESUME_SCHEMA = {
    "type": "object",
    "properties": {
        "full_name": {"type": "string"},
        "email": {"type": "string"},
        "phone": {"type": "string"},
        "linkedin_url": {"type": "string"},
        "current_title": {"type": "string"},
        "current_company": {"type": "string"},
        "location": {"type": "string"},
        "total_experience": {"type": "number"},
        "skills": {"type": "array", "items": {"type": "string"}},
        "education": {"type": "string"},
        "summary": {"type": "string"},
        "notice_period": {"type": "string"},
        "current_ctc": {"type": "string"},
        "expected_ctc": {"type": "string"},
    },
    "required": ["full_name", "email", "phone", "linkedin_url", "current_title", "current_company", "location",
                 "total_experience", "skills", "education", "summary", "notice_period", "current_ctc", "expected_ctc"],
    "additionalProperties": False,
}

RESUME_SYSTEM = """You read resumes of any layout, language or format and convert them into our recruitment
system's candidate record. Extract only what the resume supports; never invent details.

- current_title / current_company: the most recent (or current) job. For a fresher, use "Fresher" and "".
- location: the candidate's current city (e.g. "Bengaluru"), not company or college locations.
- total_experience: total professional work experience in years (one decimal), worked out from the work
  history dates if not stated; overlapping jobs count once; exclude education. Use -1 if it can't be told, 0 for
  freshers.
- skills: up to 25 concrete skills, tools, technologies or domain skills, short canonical names
  ("Python", "Workday HCM", "B2B Sales"), most relevant first.
- education: the highest qualification in one line, e.g. "MBA (HR), Symbiosis, 2020".
- summary: 2-3 sentences in the third person about the candidate's profile, strengths and domain.
- notice_period, current_ctc, expected_ctc: only if stated, as written (e.g. "30 days", "18 LPA").
- Use "" for anything not in the resume.
- Text may contain placeholders such as [email], [phone], [link] or [candidate] where details were removed for
  privacy: leave those fields "" and never copy a placeholder into a field."""

_CONTACT_EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
_CONTACT_URL = re.compile(r"(https?://\S+|www\.\S+|\b[\w-]+\.(?:com|in|io|me|dev|net|org)/\S*)", re.IGNORECASE)
_CONTACT_PHONE = re.compile(r"\+?\d[\d\s\-().]{8,}\d")


def _redact_contacts(text, name=None):
    text = _CONTACT_EMAIL.sub("[email]", text)
    text = _CONTACT_URL.sub("[link]", text)
    text = _CONTACT_PHONE.sub(lambda m: "[phone]" if 10 <= len(re.sub(r"\D", "", m.group(0))) <= 13 else m.group(0),
                              text)
    if name:
        for part in sorted({p for p in re.split(r"[\s.,]+", name) if len(p) >= 3}, key=len, reverse=True):
            text = re.sub(rf"\b{re.escape(part)}\b", "[candidate]", text, flags=re.IGNORECASE)
    return text


def _image_parts(s, images):
    if s.provider == "anthropic":
        return [{"type": "image", "source": {"type": "base64", "media_type": mt, "data": b64}} for mt, b64 in images]
    return [{"type": "image_url", "image_url": {"url": f"data:{mt};base64,{b64}"}} for mt, b64 in images]


def parse_resume_ai(s: AISettings, text=None, images=None, known_name=None):
    """Read a resume into our candidate fields. Returns (fields, usage).

    Text resumes: emails, phone numbers and links are removed before sending (they're extracted locally), and so
    is the name when the local parser already found it. Scanned resumes are sent as page images, so the provider
    sees them as they are; that's why it has its own setting.
    """
    if images:
        content = _image_parts(s, images) + [{"type": "text", "text": "Read this scanned resume (all pages above)."}]
    else:
        body = _redact_contacts(text or "", known_name)[: max(s.resume_chars, 15000)]
        content = "Resume text:\n\n" + body
    # Today's date goes at the end of the system prompt so "Present" can be turned into years correctly.
    system = RESUME_SYSTEM + f"\n\nToday's date is {date.today().isoformat()}."
    data, usage = _call(s, system, content, RESUME_SCHEMA)
    out = {}
    for key in RESUME_SCHEMA["properties"]:
        val = data.get(key) if isinstance(data, dict) else None
        if key == "skills":
            out[key] = _str_list(val, 25)
        elif key == "total_experience":
            num = _num(val)
            out[key] = None if num is None or num < 0 or num > 50 else round(num, 1)
        else:
            val = str(val or "").strip()
            out[key] = None if not val or "[" in val and "]" in val else val
    return out, usage


# ---------------------------------------------------------------- JD analysis
JD_SCHEMA = {
    "type": "object",
    "properties": {
        "role_summary": {"type": "string"},
        "seniority": {"type": "string", "enum": ["Intern", "Junior", "Mid", "Senior", "Lead", "Manager", "Director+"]},
        "required_skills": {"type": "array", "items": {"type": "string"}},
        "preferred_skills": {"type": "array", "items": {"type": "string"}},
        "min_experience": {"type": "number"},
        "max_experience": {"type": "number"},
        "title_variants": {"type": "array", "items": {"type": "string"}},
        "search_keywords": {"type": "array", "items": {"type": "string"}},
        "key_responsibilities": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["role_summary", "seniority", "required_skills", "preferred_skills", "min_experience",
                 "max_experience", "title_variants", "search_keywords", "key_responsibilities"],
    "additionalProperties": False,
}

JD_SYSTEM = """You are a senior technical recruiter. Analyse the job description and extract what a candidate
must have to be shortlisted.

- required_skills: real must-haves only (skills, tools, certifications, domains), 3-12 items, short canonical
  names (e.g. "Python", "AWS", "Spring Boot", "B2B Sales"). Anything described as "nice to have", "plus" or
  "preferred" goes in preferred_skills instead.
- min_experience / max_experience: years. Use -1 when the JD doesn't say.
- title_variants: 3-6 job titles people doing this job commonly hold, for sourcing.
- search_keywords: 4-8 keywords or short phrases a recruiter would use in a boolean search.
- role_summary: 2 sentences in plain English. key_responsibilities: up to 5 short bullets."""


def analyze_jd(job, s: AISettings | None = None):
    s = s or get_settings()
    content = (f"Job title: {job.title}\nCompany: {job.company_name or 'not stated'}\nLocation: {job.location or 'not stated'}\n"
               f"Employment type: {job.employment_type or 'not stated'}\n\nJob description:\n{job.description}")
    data, usage = _call(s, JD_SYSTEM, content, JD_SCHEMA)
    # Normalise: non-Claude models may skip fields or use slightly different types.
    out = {"role_summary": str(data.get("role_summary") or ""), "seniority": str(data.get("seniority") or "")}
    for k in ("required_skills", "preferred_skills", "title_variants", "search_keywords", "key_responsibilities"):
        out[k] = _str_list(data.get(k), 12)
    for k in ("min_experience", "max_experience"):
        v = _num(data.get(k))
        out[k] = None if v is None or v < 0 else round(v, 1)
    return out, usage


# ---------------------------------------------------------------- Candidate evaluation
EVAL_SCHEMA = {
    "type": "object",
    "properties": {
        "evaluations": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "candidate_ref": {"type": "integer"},
                    "score": {"type": "integer"},
                    "verdict": {"type": "string", "enum": VERDICTS},
                    "summary": {"type": "string"},
                    "strengths": {"type": "array", "items": {"type": "string"}},
                    "gaps": {"type": "array", "items": {"type": "string"}},
                    "interview_questions": {"type": "array", "items": {"type": "string"}},
                },
                "required": ["candidate_ref", "score", "verdict", "summary", "strengths", "gaps",
                             "interview_questions"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["evaluations"],
    "additionalProperties": False,
}

EVAL_SYSTEM = """You are an experienced technical recruiter screening candidates for the job below. Judge each
candidate profile against the job the way a careful hiring manager would: look at evidence of the required
skills (including equivalent or closely related tools and experience, not just exact keyword matches), depth
and recency of experience, seniority fit, domain fit and location fit.

Scoring (integer 0-100):
  85-100 Strong match: meets essentially all must-haves with clear evidence.
  70-84  Good match: meets most must-haves; gaps are learnable.
  45-69  Partial match: relevant background but missing important must-haves.
  0-44   Weak match: not a fit for this role.
The verdict must agree with the score band.

Rules:
- Base the evaluation only on job-relevant evidence in the profile. Ignore and never infer gender, age,
  religion, caste, nationality, marital status, disability or any other protected characteristic.
- A short or thin profile (e.g. a public profile with only a headline) is uncertain, not bad: score on what is
  shown and say in the gaps what needs verifying.
- summary: 1-2 sentences for the recruiter. strengths and gaps: up to 4 short items each, specific to this job.
- interview_questions: 2 targeted screening questions that probe this candidate's main gaps or claims.
- Return exactly one evaluation per candidate_ref provided, and no others.

=== JOB ===
"""


def _job_text(job):
    lines = [f"Title: {job.title}", f"Company: {job.company_name or 'not stated'}",
             f"Location: {job.location or 'not stated'}"]
    if job.min_experience is not None or job.max_experience is not None:
        lines.append(f"Experience: {job.min_experience or 0} to {job.max_experience or 'any'} years")
    if job.required_skills:
        lines.append(f"Must-have skills: {job.required_skills}")
    if job.preferred_skills:
        lines.append(f"Nice-to-have skills: {job.preferred_skills}")
    lines.append(f"\nDescription:\n{job.description}")
    return "\n".join(lines)


_EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
_URL_RE = re.compile(r"(https?://\S+|www\.\S+|\b[\w-]+\.(?:com|in|io|me|dev|net|org)/\S*)", re.IGNORECASE)
_PHONE_RE = re.compile(r"\+?\d[\d\s\-().]{8,}\d")


def redact(text, c):
    """Remove the candidate's name, emails, phone numbers and links from free text before it leaves the app."""
    if not text:
        return text
    text = _EMAIL_RE.sub("[email]", text)
    text = _URL_RE.sub("[link]", text)
    text = _PHONE_RE.sub(lambda m: "[phone]" if 10 <= len(re.sub(r"\D", "", m.group(0))) <= 13 else m.group(0), text)
    parts = {p for p in re.split(r"[\s.,]+", c.full_name or "") if len(p) >= 3}
    for part in sorted(parts, key=len, reverse=True):
        text = re.sub(rf"\b{re.escape(part)}\b", "[candidate]", text, flags=re.IGNORECASE)
    return text


def candidate_payload(c, resume_chars):
    """Anonymised, job-relevant view of a candidate: no name, emails, phone numbers or links."""
    profile = {
        "candidate_ref": c.id,
        "current_title": c.current_title,
        "current_company": c.current_company,
        "location": c.location,
        "total_experience_years": c.total_experience,
        "skills": c.skills,
        "education": c.education,
        "notice_period": c.notice_period,
        "profile_summary": redact(c.summary, c),
    }
    if c.resume_text:
        text = redact(c.resume_text.strip(), c)
        if len(text) > resume_chars:
            profile["resume_text"] = text[:resume_chars]
            profile["resume_note"] = f"Resume shortened to the first {resume_chars} characters."
        else:
            profile["resume_text"] = text
    return {k: v for k, v in profile.items() if v not in (None, "")}


def _evaluate_batch(s, system, payloads):
    content = ("Evaluate these candidates for the job:\n\n"
               + json.dumps({"candidates": payloads}, ensure_ascii=False, indent=1))
    data, usage = _call(s, system, content, EVAL_SCHEMA)
    wanted = {p["candidate_ref"] for p in payloads}
    results = {}
    evaluations = data.get("evaluations") if isinstance(data, dict) else None
    for ev in evaluations if isinstance(evaluations, list) else []:
        if not isinstance(ev, dict):
            continue
        try:
            ref = int(ev.get("candidate_ref"))
            score = max(0, min(100, int(round(float(ev.get("score", 0))))))
        except (TypeError, ValueError):
            continue
        if ref not in wanted:
            continue
        verdict = ev.get("verdict")
        if verdict not in VERDICTS:  # keep the verdict consistent with the score band
            verdict = VERDICTS[0 if score >= 85 else 1 if score >= 70 else 2 if score >= 45 else 3]
        results[ref] = {"score": score, "verdict": verdict, "summary": str(ev.get("summary") or ""),
                        "strengths": _str_list(ev.get("strengths"), 6), "gaps": _str_list(ev.get("gaps"), 6),
                        "interview_questions": _str_list(ev.get("interview_questions"), 4)}
    return results, usage


def evaluate_candidates(job, candidates, s: AISettings | None = None, max_workers=4):
    """Returns (results {candidate_id: evaluation}, usage {input, output}, errors [str])."""
    s = s or get_settings()
    # The JD goes in the system prompt and is identical across batches, so it can be served from the prompt cache.
    system = [{"type": "text", "text": EVAL_SYSTEM + _job_text(job), "cache_control": {"type": "ephemeral"}}]
    payloads = [candidate_payload(c, s.resume_chars) for c in candidates]
    batches = [payloads[i:i + s.batch_size] for i in range(0, len(payloads), s.batch_size)]
    if s.provider != "anthropic":
        max_workers = min(max_workers, 2)  # free tiers allow only a few requests per minute
    results, errors = {}, []
    usage = {"input": 0, "output": 0}
    with ThreadPoolExecutor(max_workers=min(max_workers, len(batches) or 1)) as pool:
        futures = [pool.submit(_evaluate_batch, s, system, b) for b in batches]
        for fut in futures:
            try:
                res, u = fut.result()
                results.update(res)
                usage["input"] += u["input"]
                usage["output"] += u["output"]
            except AIError as e:
                if str(e) not in errors:
                    errors.append(str(e))
    missing = len(payloads) - len(results)
    if missing and not errors:
        errors.append(f"{missing} candidate(s) were not returned by the AI; re-run to retry.")
    return results, usage, errors
