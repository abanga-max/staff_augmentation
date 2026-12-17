"""Run a JD search: fetch from external sources, store new candidates, score everyone, save matches."""
import json

import requests
from flask import current_app

from ..extensions import db
from ..models import Candidate, MatchResult, SearchRun, utcnow
from .candidate_classification import classify_candidate
from . import ai
from .matching import job_skills, job_vector, score_candidate
from .skills import normalize_list
from .sources import REGISTRY, SearchQuery, SourceConfig

CANDIDATE_FIELDS = ["full_name", "email", "phone", "location", "current_title", "current_company", "notice_period",
                    "current_ctc", "expected_ctc",
                    "total_experience", "skills", "education", "linkedin_url", "profile_url", "summary"]


def build_query(job) -> SearchQuery:
    req, _ = job_skills(job)
    return SearchQuery(title=job.title, skills=req, location=job.location or "",
                       min_exp=job.min_experience, max_exp=job.max_experience)


def upsert_candidate(data: dict, source: str, user_id=None):
    """Insert or enrich a candidate. Existing values are never overwritten (internal data wins)."""
    ext_id = (data.get("external_id") or "")[:200] or None
    cand = None
    if ext_id:
        cand = Candidate.query.filter_by(source=source, external_id=ext_id).first()
    email = (data.get("email") or "").strip().lower() or None
    if not cand and email:
        cand = Candidate.query.filter(db.func.lower(Candidate.email) == email).first()
    created = cand is None
    if created:
        cand = Candidate(source=source, external_id=ext_id, created_by_id=user_id, status="New")
        db.session.add(cand)
    for f in CANDIDATE_FIELDS:
        val = data.get(f)
        if val in (None, ""):
            continue
        if f == "email":
            val = email
        if f == "skills" and cand.skills:
            val = ", ".join(normalize_list(cand.skill_list + [s.strip() for s in str(val).split(",")]))
            cand.skills = val
            continue
        if getattr(cand, f) in (None, ""):
            col = Candidate.__table__.columns[f]
            if hasattr(col.type, "length") and col.type.length and isinstance(val, str):
                val = val[: col.type.length]
            setattr(cand, f, val)
    if not cand.full_name:
        cand.full_name = "Unknown"
    classify_candidate(cand)
    return cand, created


def apply_ai_result(match, ev, model):
    match.ai_score = ev["score"]
    match.ai_verdict = ev["verdict"]
    match.ai_summary = ev["summary"]
    match.ai_strengths = json.dumps(ev.get("strengths", [])[:6])
    match.ai_gaps = json.dumps(ev.get("gaps", [])[:6])
    match.ai_questions = json.dumps(ev.get("interview_questions", [])[:4])
    match.ai_model = model
    match.ai_evaluated_at = utcnow()
    match.score = ev["score"]


def ai_is_stale(match, job):
    if not match.ai_evaluated_at:
        return True
    c = match.candidate
    return (job.updated_at and job.updated_at > match.ai_evaluated_at) or            (c.updated_at and c.updated_at > match.ai_evaluated_at)


def ai_rescore(job, matches, settings=None):
    """Evaluate the given MatchResults with Claude and store the results. Returns (evaluated, usage, errors)."""
    settings = settings or ai.get_settings()
    if not matches:
        return 0, {"input": 0, "output": 0}, []
    by_cand = {m.candidate_id: m for m in matches}
    results, usage, errors = ai.evaluate_candidates(job, [m.candidate for m in matches], settings)
    for cand_id, ev in results.items():
        apply_ai_result(by_cand[cand_id], ev, settings.model)
    return len(results), usage, errors


def run_search(job, source_keys, user_id, include_internal=True, use_ai=False):
    limit = current_app.config["EXTERNAL_RESULTS_PER_SOURCE"]
    min_score = current_app.config["MIN_MATCH_SCORE"]
    query = build_query(job)
    errors, fetched, new_count = {}, 0, 0
    pool = {}

    cfgs = {c.key: c for c in SourceConfig.query.filter(SourceConfig.key.in_(source_keys)).all()}
    for key in source_keys:
        conn, cfg = REGISTRY.get(key), cfgs.get(key)
        if not conn:
            continue
        if not conn.is_ready(cfg):
            errors[conn.name] = "Not configured (admin must enable it and add an API key)."
            continue
        try:
            results = conn.search(query, cfg, limit)
        except requests.HTTPError as e:
            code = e.response.status_code if e.response is not None else "?"
            hint = {401: "invalid API key", 403: "forbidden / rate limited / plan lacks API access",
                    422: "query rejected", 429: "rate limit reached"}.get(code, "")
            detail = ""
            if e.response is not None:
                from .ai_providers import _error_message
                detail = _error_message(e.response)[:200]
            errors[conn.name] = f"HTTP {code} {hint}{': ' + detail if detail else ''}".strip()
            continue
        except requests.RequestException as e:
            errors[conn.name] = f"Network error: {e.__class__.__name__}"
            continue
        except Exception as e:  # connector bug or unavailable source; don't fail the whole run
            errors[conn.name] = str(e)[:300]
            continue
        fetched += len(results)
        for data in results:
            cand, created = upsert_candidate(data, key, user_id)
            new_count += int(created)
            db.session.flush()
            pool[cand.id] = cand

    if include_internal:
        for cand in Candidate.query.all():
            pool.setdefault(cand.id, cand)

    req, pref = job_skills(job)
    jvec = job_vector(job)
    existing = {m.candidate_id: m for m in MatchResult.query.filter_by(job_id=job.id).all()}
    matched = 0
    for cand in pool.values():
        res = score_candidate(cand, job, req, pref, jvec)
        m = existing.get(cand.id)
        if res["score"] < min_score and not m:
            continue
        if not m:
            m = MatchResult(job_id=job.id, candidate_id=cand.id)
            db.session.add(m)
        m.rule_score = res["score"]
        if m.ai_score is None:
            m.score = res["score"]
        m.matched_skills = ", ".join(res["matched"])
        m.missing_skills = ", ".join(res["missing"])
        m.breakdown = json.dumps(res["breakdown"])
        matched += 1

    db.session.flush()
    ai_evaluated, usage = 0, {"input": 0, "output": 0}
    if use_ai:
        settings = ai.get_settings()
        if not settings.ready:
            errors["AI matching"] = "Not configured (admin must enable it, add an API key and choose a model)."
        else:
            # Claude re-scores the top N by rule score; fresh evaluations are reused, stale ones redone.
            # Internal employees are assigned from the bench, so they are never sent for AI screening.
            top = (MatchResult.query.filter_by(job_id=job.id).join(Candidate)
                   .filter(Candidate.is_internal.isnot(True))
                   .order_by(MatchResult.rule_score.desc()).limit(settings.top_n).all())
            todo = [m for m in top if ai_is_stale(m, job)]
            ai_evaluated, usage, ai_errors = ai_rescore(job, todo, settings)
            if ai_errors:
                errors["AI matching"] = "; ".join(ai_errors)

    run = SearchRun(job_id=job.id, user_id=user_id,
                    sources=", ".join((["internal"] if include_internal else []) + list(source_keys)
                                      + (["AI"] if use_ai else [])),
                    fetched=fetched, new_candidates=new_count, matched=matched,
                    ai_evaluated=ai_evaluated, ai_input_tokens=usage["input"], ai_output_tokens=usage["output"],
                    errors=json.dumps(errors) if errors else None)
    db.session.add(run)
    db.session.commit()
    return run
