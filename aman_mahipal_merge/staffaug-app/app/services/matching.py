"""JD <-> candidate scoring (0-100). Transparent, explainable weights."""
import math
import re
from collections import Counter

from .skills import extract_skills, normalize_list

STOPWORDS = set("""a an the and or of for to in on with at by from as is are be will we you our your this that
it its into who what have has must should can able good strong excellent experience years year work working
team role job candidate looking required preferred skills knowledge using use plus etc senior junior""".split())

WEIGHTS = {"required_skills": 45, "preferred_skills": 10, "experience": 15, "title": 10, "location": 5, "text": 15}


def _tokens(text):
    return [t for t in re.findall(r"[a-z0-9+#.]{2,}", (text or "").lower()) if t not in STOPWORDS]


def _cosine(a: Counter, b: Counter) -> float:
    common = set(a) & set(b)
    num = sum(a[t] * b[t] for t in common)
    den = math.sqrt(sum(v * v for v in a.values())) * math.sqrt(sum(v * v for v in b.values()))
    return num / den if den else 0.0


def job_skills(job):
    req = normalize_list(job.required_skill_list) or extract_skills(job.description)
    pref = [s for s in normalize_list(job.preferred_skill_list) if s.lower() not in {r.lower() for r in req}]
    return req, pref


def candidate_skill_set(c):
    text_skills = extract_skills(" ".join(filter(None, [c.current_title, c.summary, c.resume_text])))
    return {s.lower() for s in normalize_list(c.skill_list + text_skills)}


def _experience_score(exp, lo, hi):
    if exp is None:
        return 0.5
    if lo is None and hi is None:
        return 1.0
    if lo is not None and exp < lo:
        return max(0.0, 1 - (lo - exp) / max(lo, 1))
    if hi is not None and exp > hi:
        return max(0.6, 1 - (exp - hi) / 10)
    return 1.0


def _location_score(cand_loc, job_loc):
    if not job_loc or any(w in job_loc.lower() for w in ("remote", "anywhere", "any location")):
        return 1.0
    if not cand_loc:
        return 0.5
    jl = {t for t in re.split(r"[\s,/|-]+", job_loc.lower()) if len(t) > 2}
    cl = {t for t in re.split(r"[\s,/|-]+", cand_loc.lower()) if len(t) > 2}
    return 1.0 if jl & cl else 0.2


def score_candidate(candidate, job, req=None, pref=None, job_vec=None):
    if req is None or pref is None:
        req, pref = job_skills(job)
    cand_skills = candidate_skill_set(candidate)
    matched = [s for s in req if s.lower() in cand_skills]
    missing = [s for s in req if s.lower() not in cand_skills]
    pref_matched = [s for s in pref if s.lower() in cand_skills]

    weights = dict(WEIGHTS)
    if not pref:
        weights["required_skills"] += weights.pop("preferred_skills")

    parts = {
        "required_skills": len(matched) / len(req) if req else 0.5,
        "preferred_skills": (len(pref_matched) / len(pref)) if pref else None,
        "experience": _experience_score(candidate.total_experience, job.min_experience, job.max_experience),
        "location": _location_score(candidate.location, job.location),
    }
    jt, ct = set(_tokens(job.title)), set(_tokens(candidate.current_title))
    parts["title"] = len(jt & ct) / len(jt) if jt and ct else 0.0

    if job_vec is None:
        job_vec = Counter(_tokens(f"{job.title} {job.description} {job.required_skills or ''}"))
    cand_vec = Counter(_tokens(" ".join(filter(None, [
        candidate.current_title, candidate.skills, candidate.summary, candidate.resume_text]))))
    # Short profiles (external sources) have little text; scale cosine up so they aren't over-penalised.
    parts["text"] = min(1.0, _cosine(job_vec, cand_vec) * 2.5)

    total = sum(weights[k] * (parts[k] or 0) for k in weights)
    breakdown = {k: round((parts[k] or 0) * weights[k], 1) for k in weights}
    breakdown["max"] = weights
    return {
        "score": round(total, 1),
        "matched": matched + [f"{s} (pref)" for s in pref_matched],
        "missing": missing,
        "breakdown": breakdown,
    }


def job_vector(job):
    return Counter(_tokens(f"{job.title} {job.description} {job.required_skills or ''}"))
