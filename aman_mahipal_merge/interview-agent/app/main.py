"""FastAPI app: TA (admin) API, candidate API, and the three HTML pages.

Run:  uvicorn app.main:app --reload --port 8000
"""
import secrets
import shutil
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Literal

from fastapi import BackgroundTasks, Depends, FastAPI, File, Form, Header, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

import json

from . import ai, candidate_details, config, db, proctoring
from .evaluation import evaluate_interview
from .stages import STAGES, is_expired, stage_info

app = FastAPI(title="SYNAPTA AI Interview Agent")
NO_CACHE = {"Cache-Control": "no-cache"}  # pages always re-check, so updates show up straight away
app.mount("/static", StaticFiles(directory=config.STATIC_DIR), name="static")


@app.on_event("startup")
def _startup():
    db.init_db()
    if config.SEED_SAMPLE_JOBS and db.count_jobs() == 0:
        # Stand-in JDs until the job board side sends real ones.
        for rec in json.loads((Path(__file__).parent / "sample_jobs.json").read_text(encoding="utf-8")):
            save_job(JobIn(**rec))


# ---------------------------------------------------------------------------
# Auth for TA pages: a shared token sent as the X-Admin-Token header
# (or ?admin_token= for audio playback, where the browser can't send headers).
# ---------------------------------------------------------------------------

def require_admin(x_admin_token: str = Header(default=""), admin_token: str = Query(default="")):
    if not config.ADMIN_TOKEN:
        return  # local testing mode
    supplied = x_admin_token or admin_token
    if not secrets.compare_digest(supplied, config.ADMIN_TOKEN):
        raise HTTPException(401, "Invalid or missing admin token")


def interview_link(token: str) -> str:
    return f"{config.PUBLIC_BASE_URL}/i/{token}"


def expiry_from_now(days: int) -> str:
    return (datetime.now(timezone.utc) + timedelta(days=days)).isoformat(timespec="seconds")


def estimated_minutes(questions: list[dict], has_details: bool) -> int:
    seconds = sum(q["think_seconds"] + q["answer_seconds"] for q in questions) + (90 if has_details else 0)
    return max(1, round(seconds / 60))


# ---------------------------------------------------------------------------
# Pages
# ---------------------------------------------------------------------------

@app.get("/", include_in_schema=False)
def root():
    return RedirectResponse("/admin")


@app.get("/admin", include_in_schema=False)
def admin_page():
    return FileResponse(config.STATIC_DIR / "admin.html", headers=NO_CACHE)


@app.get("/admin/report/{interview_id}", include_in_schema=False)
def report_page(interview_id: int):
    return FileResponse(config.STATIC_DIR / "report.html", headers=NO_CACHE)


@app.get("/j/{token}", include_in_schema=False)
def job_page(token: str):
    return FileResponse(config.STATIC_DIR / "job.html", headers=NO_CACHE)


@app.get("/i/{token}", include_in_schema=False)
def candidate_page(token: str):
    return FileResponse(config.STATIC_DIR / "interview.html", headers=NO_CACHE)


# ---------------------------------------------------------------------------
# TA / admin API
# ---------------------------------------------------------------------------

Category = Literal["technical", "experience", "scenario", "motivation"]
Seniority = Literal["intern", "junior", "intermediate", "senior", "lead", "principal"]


class QuestionIn(BaseModel):
    text: str = Field(min_length=5, max_length=1000)
    category: Category = "technical"
    key_points: list[str] = []
    red_flags: list[str] = []
    think_seconds: int = Field(default=config.DEFAULT_THINK_SECONDS, ge=0, le=300)
    answer_seconds: int = Field(default=config.DEFAULT_ANSWER_SECONDS, ge=15, le=600)


class InterviewCreate(BaseModel):
    candidate_name: str = Field(min_length=1, max_length=200)
    candidate_email: str = ""
    role_title: str = Field(min_length=2, max_length=200)
    job_description: str = Field(min_length=30, max_length=20000)
    num_questions: int = Field(default=config.DEFAULT_NUM_QUESTIONS, ge=1, le=15)
    think_seconds: int = Field(default=config.DEFAULT_THINK_SECONDS, ge=0, le=300)
    answer_seconds: int = Field(default=config.DEFAULT_ANSWER_SECONDS, ge=15, le=600)
    seniority: Seniority = ai.DEFAULT_SENIORITY


class GenerateOne(BaseModel):
    category: Category
    existing: list[str] = Field(default=[], max_length=30)   # questions currently on screen (may be unsaved)


class DraftUpdate(BaseModel):
    questions: list[QuestionIn] = Field(min_length=1, max_length=15)
    briefing: str = Field(default="", max_length=2000)
    details_fields: list[str] = []


class PublishBody(BaseModel):
    expiry_days: int = Field(default=config.DEFAULT_LINK_EXPIRY_DAYS, ge=1, le=60)


class ExtendBody(BaseModel):
    days: int = Field(default=config.DEFAULT_LINK_EXPIRY_DAYS, ge=1, le=60)


def _get_or_404(interview_id: int) -> dict:
    interview = db.get_interview(interview_id)
    if interview is None:
        raise HTTPException(404, "Interview not found")
    return interview


@app.get("/api/admin/config", dependencies=[Depends(require_admin)])
def admin_config():
    return {"ai_mock": config.AI_MOCK, "camera_required": config.REQUIRE_CAMERA,
            "proctoring": config.PROCTORING and config.REQUIRE_CAMERA,
            "llm_model": config.LLM_MODEL, "transcribe_model": f"local Whisper ({config.LOCAL_WHISPER_MODEL})" if config.TRANSCRIBER == "local" else config.TRANSCRIBE_MODEL,
            "details_fields": candidate_details.FIELDS, "stages": STAGES,
            "seniority_levels": [{"key": k, "label": v[0]} for k, v in ai.SENIORITY.items()],
            "default_seniority": ai.DEFAULT_SENIORITY,
            "defaults": {"num_questions": config.DEFAULT_NUM_QUESTIONS, "think_seconds": config.DEFAULT_THINK_SECONDS,
                         "answer_seconds": config.DEFAULT_ANSWER_SECONDS, "expiry_days": config.DEFAULT_LINK_EXPIRY_DAYS}}


@app.get("/api/admin/interviews", dependencies=[Depends(require_admin)])
def admin_list():
    rows = db.list_interviews()
    for r in rows:
        r["link"] = interview_link(r.pop("token"))
        r.update(stage_info(r["status"], r["expires_at"], r["recommendation"]))
    return rows


@app.post("/api/admin/interviews", dependencies=[Depends(require_admin)])
def admin_create(body: InterviewCreate):
    try:
        plan = ai.generate_questions(body.role_title, body.job_description, body.num_questions, body.seniority)
    except Exception as exc:
        raise HTTPException(502, f"Question generation failed: {exc}")
    interview_id = db.create_interview(body.candidate_name.strip(), body.candidate_email.strip(),
                                       body.role_title.strip(), body.job_description.strip(),
                                       plan["briefing"], candidate_details.DEFAULT_KEYS)
    db.update_interview(interview_id, seniority=body.seniority)
    for q in plan["questions"]:
        q["think_seconds"], q["answer_seconds"] = body.think_seconds, body.answer_seconds
    db.replace_questions(interview_id, plan["questions"])
    return admin_get(interview_id)


@app.get("/api/admin/interviews/{interview_id}", dependencies=[Depends(require_admin)])
def admin_get(interview_id: int):
    interview = _get_or_404(interview_id)
    interview["link"] = interview_link(interview.pop("token"))
    interview["questions"] = db.get_questions(interview_id)
    answers = {a["question_id"]: a for a in db.get_answers(interview_id)}
    for q in interview["questions"]:
        a = answers.get(q["id"])
        q["answer"] = None if a is None else {k: a[k] for k in ("id", "duration_seconds", "tab_switches", "retakes", "created_at", "transcript")}
        if a is not None:
            q["answer"]["has_video"] = bool(a.get("video_path"))
    interview["estimated_minutes"] = estimated_minutes(interview["questions"], bool(interview["details_fields"]))
    interview["details_field_defs"] = candidate_details.enabled_fields(interview["details_fields"])
    recommendation = (interview["report"] or {}).get("recommendation") if isinstance(interview["report"], dict) else None
    interview.update(stage_info(interview["status"], interview["expires_at"], recommendation))
    return interview


@app.put("/api/admin/interviews/{interview_id}", dependencies=[Depends(require_admin)])
def admin_update_draft(interview_id: int, body: DraftUpdate):
    if _get_or_404(interview_id)["status"] != "draft":
        raise HTTPException(409, "The interview can only be edited while it is a draft")
    unknown = [k for k in body.details_fields if k not in candidate_details.BY_KEY]
    if unknown:
        raise HTTPException(400, f"Unknown candidate detail fields: {unknown}")
    db.replace_questions(interview_id, [q.model_dump() for q in body.questions])
    db.update_interview(interview_id, briefing=body.briefing.strip(), details_fields=body.details_fields)
    return admin_get(interview_id)


@app.post("/api/admin/interviews/{interview_id}/questions/generate", dependencies=[Depends(require_admin)])
def admin_generate_one(interview_id: int, body: GenerateOne):
    """Draft ONE extra AI question of the chosen type. Not saved: TA reviews it, then presses Save / Approve."""
    interview = _get_or_404(interview_id)
    if interview["status"] != "draft":
        raise HTTPException(409, "Questions can only be added while the interview is a draft")
    existing = [t.strip()[:1000] for t in body.existing if t.strip()]
    if len(existing) >= 15:
        raise HTTPException(400, "An interview can have at most 15 questions")
    try:
        q = ai.generate_one_question(interview["role_title"], interview["job_description"],
                                     interview.get("seniority") or ai.DEFAULT_SENIORITY, body.category, existing)
    except Exception as exc:
        raise HTTPException(502, f"Question generation failed: {exc}")
    q["think_seconds"], q["answer_seconds"] = config.DEFAULT_THINK_SECONDS, config.DEFAULT_ANSWER_SECONDS
    return q


@app.post("/api/admin/interviews/{interview_id}/publish", dependencies=[Depends(require_admin)])
def admin_publish(interview_id: int, body: PublishBody = PublishBody()):
    if _get_or_404(interview_id)["status"] != "draft":
        raise HTTPException(409, "Only drafts can be approved")
    if not db.get_questions(interview_id):
        raise HTTPException(400, "Add at least one question first")
    db.update_interview(interview_id, status="ready", expires_at=expiry_from_now(body.expiry_days))
    return admin_get(interview_id)


@app.post("/api/admin/interviews/{interview_id}/extend", dependencies=[Depends(require_admin)])
def admin_extend(interview_id: int, body: ExtendBody = ExtendBody()):
    if _get_or_404(interview_id)["status"] not in ("ready", "in_progress"):
        raise HTTPException(409, "Only links that have not been completed can be extended")
    db.update_interview(interview_id, expires_at=expiry_from_now(body.days))
    return admin_get(interview_id)


@app.post("/api/admin/interviews/{interview_id}/evaluate", dependencies=[Depends(require_admin)])
def admin_evaluate(interview_id: int, background: BackgroundTasks):
    status = _get_or_404(interview_id)["status"]
    if status in ("draft", "ready", "evaluating"):
        raise HTTPException(409, f"Cannot evaluate an interview with status '{status}'")
    background.add_task(evaluate_interview, interview_id)
    db.update_interview(interview_id, status="evaluating")
    return {"ok": True}


@app.delete("/api/admin/interviews/{interview_id}", dependencies=[Depends(require_admin)])
def admin_delete(interview_id: int):
    _get_or_404(interview_id)
    for path in db.delete_interview(interview_id):
        if path:
            Path(path).unlink(missing_ok=True)
    # Remove the interview's whole recordings folder (audio + video), so nothing is left behind.
    folder = config.RECORDINGS_DIR / str(interview_id)
    if folder.exists():
        shutil.rmtree(folder, ignore_errors=True)
    return {"ok": True}


AUDIO_TYPES = {".webm": "audio/webm", ".ogg": "audio/ogg", ".m4a": "audio/mp4", ".wav": "audio/wav", ".mp3": "audio/mpeg"}


@app.get("/api/admin/answers/{answer_id}/audio", dependencies=[Depends(require_admin)])
def admin_audio(answer_id: int):
    answer = db.get_answer(answer_id)
    if answer is None or not Path(answer["audio_path"]).exists():
        raise HTTPException(404, "Recording not found")
    path = Path(answer["audio_path"])
    return FileResponse(path, media_type=AUDIO_TYPES.get(path.suffix, "application/octet-stream"))


@app.get("/api/admin/answers/{answer_id}/snapshot/{n}", dependencies=[Depends(require_admin)])
def admin_snapshot(answer_id: int, n: int):
    answer = db.get_answer(answer_id)
    if answer is None or not 0 <= n < proctoring.MAX_SNAPSHOTS:
        raise HTTPException(404, "Snapshot not found")
    path = proctoring.snapshot_path(Path(answer["audio_path"]), n)
    if not path.exists():
        raise HTTPException(404, "Snapshot not found")
    return FileResponse(path, media_type="image/jpeg")


@app.get("/api/admin/answers/{answer_id}/video", dependencies=[Depends(require_admin)])
def admin_video(answer_id: int):
    answer = db.get_answer(answer_id)
    if answer is None or not answer.get("video_path") or not Path(answer["video_path"]).exists():
        raise HTTPException(404, "Video not found")
    path = Path(answer["video_path"])
    return FileResponse(path, media_type="video/mp4" if path.suffix == ".mp4" else "video/webm")


# ---------------------------------------------------------------------------
# Jobs: ONE interview per JD, reused by every candidate who opens the job's link.
#   Job board side  -> /api/jobs        (add/update JDs, read status + link)
#   TA dashboard    -> /api/admin/jobs  (generate, review, approve questions)
#   Candidate       -> /j/{token}       (enter name/email -> their own attempt at /i/{attempt token})
# ---------------------------------------------------------------------------

def require_integration(x_api_key: str = Header(default="")):
    if config.INTEGRATION_KEY and not secrets.compare_digest(x_api_key, config.INTEGRATION_KEY):
        raise HTTPException(401, "Invalid or missing X-Api-Key")


class JobIn(BaseModel):
    jd_id: str = Field(min_length=1, max_length=200)
    role_title: str = Field(min_length=2, max_length=200)
    job_description: str = Field(min_length=30, max_length=20000)
    company: str | None = Field(default=None, max_length=200)
    location: str | None = Field(default=None, max_length=200)
    employment_type: str | None = Field(default=None, max_length=50)
    seniority: Seniority | None = None
    source: str | None = Field(default=None, max_length=100)
    source_url: str | None = Field(default=None, max_length=1000)
    posted_at: str | None = Field(default=None, max_length=40)


def job_link(token: str) -> str:
    return f"{config.PUBLIC_BASE_URL}/j/{token}"


def save_job(body: JobIn) -> dict:
    record = {k: v.strip() if isinstance(v, str) else v for k, v in body.model_dump().items() if v is not None}
    job_id, _ = db.upsert_job(record)
    return db.get_job(job_id)


def job_public(job: dict) -> dict:
    """What the job board side sees."""
    return {"jd_id": job["jd_id"], "role_title": job["role_title"], "interview_status": job["status"],
            "interview_ready": job["status"] == "live", "interview_link": job_link(job["token"]),
            "candidates_started": job["candidates_started"], "candidates_completed": job["candidates_completed"]}


def job_admin(job: dict) -> dict:
    questions = job.get("questions") or []
    return {**{k: v for k, v in job.items() if k != "token"}, "questions": questions, "link": job_link(job["token"]),
            "estimated_minutes": estimated_minutes(questions, False) if questions else None}


def _job_or_404(job_id: int) -> dict:
    job = db.get_job(job_id)
    if job is None:
        raise HTTPException(404, "Job not found")
    return job


# ----- job board side -----

@app.post("/api/jobs", dependencies=[Depends(require_integration)])
def jobs_upsert(body: JobIn):
    return job_public(save_job(body))


@app.post("/api/jobs/bulk", dependencies=[Depends(require_integration)])
def jobs_upsert_bulk(body: list[JobIn]):
    if len(body) > 200:
        raise HTTPException(413, "Send at most 200 jobs per call")
    return [job_public(save_job(j)) for j in body]


@app.get("/api/jobs", dependencies=[Depends(require_integration)])
def jobs_list():
    return [job_public(j) for j in db.list_jobs()]


@app.get("/api/jobs/{jd_id}", dependencies=[Depends(require_integration)])
def jobs_get(jd_id: str):
    job = db.get_job_by("jd_id", jd_id)
    if job is None:
        raise HTTPException(404, "Job not found")
    return job_public(job)


class InviteIn(BaseModel):
    candidate_name: str = Field(min_length=1, max_length=200)
    candidate_email: str = Field(min_length=3, max_length=200, pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def _job_by_jd_or_404(jd_id: str) -> dict:
    job = db.get_job_by("jd_id", jd_id)
    if job is None:
        raise HTTPException(404, "Job not found")
    return job


@app.post("/api/jobs/{jd_id}/invite", dependencies=[Depends(require_integration)])
def jobs_invite(jd_id: str, body: InviteIn):
    """The job board already knows the candidate: create their own attempt and return their personal link,
    so they never type their name or email. Calling it again for the same email returns the same attempt."""
    interview, resumed = start_attempt(_job_by_jd_or_404(jd_id), body.candidate_name, body.candidate_email)
    return {"interview_id": interview["id"], "candidate_email": interview["candidate_email"],
            "interview_link": interview_link(interview["token"]), "resumed": resumed,
            "expires_at": interview["expires_at"]}


@app.get("/api/jobs/{jd_id}/results", dependencies=[Depends(require_integration)])
def jobs_results(jd_id: str):
    """Every candidate's attempt at this job, with their score once it has been evaluated."""
    job = _job_by_jd_or_404(jd_id)
    out = []
    for r in db.list_interviews():
        if r["job_id"] != job["id"]:
            continue
        info = stage_info(r["status"], r["expires_at"], r["recommendation"])
        out.append({"interview_id": r["id"], "candidate_name": r["candidate_name"],
                    "candidate_email": r["candidate_email"], "status": r["status"], "stage": info.get("stage"),
                    "stage_label": info.get("stage_label"), "overall_score": r["overall_score"],
                    "recommendation": r["recommendation"], "submitted_at": r["submitted_at"],
                    "interview_link": interview_link(r["token"]),
                    "report_url": f"{config.PUBLIC_BASE_URL}/admin/report/{r['id']}"})
    return out


# ----- TA dashboard -----

class ManualJob(BaseModel):
    role_title: str = Field(min_length=2, max_length=200)
    job_description: str = Field(min_length=30, max_length=20000)
    location: str | None = Field(default=None, max_length=200)
    employment_type: str | None = Field(default=None, max_length=50)
    seniority: Seniority = ai.DEFAULT_SENIORITY


class JobGenerate(BaseModel):
    num_questions: int = Field(default=config.DEFAULT_NUM_QUESTIONS, ge=1, le=15)
    seniority: Seniority | None = None
    think_seconds: int = Field(default=config.DEFAULT_THINK_SECONDS, ge=0, le=300)
    answer_seconds: int = Field(default=config.DEFAULT_ANSWER_SECONDS, ge=15, le=600)


class JobUpdate(BaseModel):
    questions: list[QuestionIn] = Field(min_length=1, max_length=15)
    briefing: str = Field(default="", max_length=2000)
    seniority: Seniority | None = None


@app.get("/api/admin/jobs", dependencies=[Depends(require_admin)])
def admin_jobs():
    return [job_admin(j) for j in db.list_jobs()]


@app.post("/api/admin/jobs", dependencies=[Depends(require_admin)])
def admin_job_add(body: ManualJob):
    """Add a JD by hand (for testing, until the job board side sends them)."""
    job = save_job(JobIn(jd_id=f"manual-{secrets.token_hex(4)}", source="manual", **body.model_dump()))
    return job_admin(job)


@app.get("/api/admin/jobs/{job_id}", dependencies=[Depends(require_admin)])
def admin_job(job_id: int):
    return job_admin(_job_or_404(job_id))


@app.post("/api/admin/jobs/{job_id}/generate", dependencies=[Depends(require_admin)])
def admin_job_generate(job_id: int, body: JobGenerate = JobGenerate()):
    job = _job_or_404(job_id)
    seniority = body.seniority or job["seniority"]
    try:
        plan = ai.generate_questions(job["role_title"], job["job_description"], body.num_questions, seniority)
    except Exception as exc:
        raise HTTPException(502, f"Question generation failed: {exc}")
    for q in plan["questions"]:
        q["think_seconds"], q["answer_seconds"] = body.think_seconds, body.answer_seconds
    # New questions always go back to review before candidates see them.
    db.update_job(job_id, briefing=plan["briefing"], questions=plan["questions"], seniority=seniority, status="in_review")
    return job_admin(db.get_job(job_id))


@app.put("/api/admin/jobs/{job_id}", dependencies=[Depends(require_admin)])
def admin_job_save(job_id: int, body: JobUpdate):
    job = _job_or_404(job_id)
    fields = {"questions": [q.model_dump() for q in body.questions], "briefing": body.briefing.strip()}
    if body.seniority:
        fields["seniority"] = body.seniority
    if job["status"] == "needs_questions":
        fields["status"] = "in_review"
    db.update_job(job_id, **fields)   # a live job stays live: changes apply to candidates who start from now on
    return job_admin(db.get_job(job_id))


@app.post("/api/admin/jobs/{job_id}/questions/generate", dependencies=[Depends(require_admin)])
def admin_job_generate_one(job_id: int, body: GenerateOne):
    job = _job_or_404(job_id)
    existing = [t.strip()[:1000] for t in body.existing if t.strip()]
    if len(existing) >= 15:
        raise HTTPException(400, "An interview can have at most 15 questions")
    try:
        q = ai.generate_one_question(job["role_title"], job["job_description"], job["seniority"], body.category, existing)
    except Exception as exc:
        raise HTTPException(502, f"Question generation failed: {exc}")
    q["think_seconds"], q["answer_seconds"] = config.DEFAULT_THINK_SECONDS, config.DEFAULT_ANSWER_SECONDS
    return q


@app.post("/api/admin/jobs/{job_id}/publish", dependencies=[Depends(require_admin)])
def admin_job_publish(job_id: int):
    if not _job_or_404(job_id).get("questions"):
        raise HTTPException(400, "Generate or add questions first")
    db.update_job(job_id, status="live")
    return job_admin(db.get_job(job_id))


@app.post("/api/admin/jobs/{job_id}/close", dependencies=[Depends(require_admin)])
def admin_job_close(job_id: int):
    _job_or_404(job_id)
    db.update_job(job_id, status="closed")
    return job_admin(db.get_job(job_id))


# ----- candidate: the job's shared link -----

def _live_job(token: str) -> dict:
    job = db.get_job_by("token", token)
    if job is None:
        raise HTTPException(404, "This interview link is not valid")
    return job


@app.get("/api/job/{token}")
def job_info(token: str):
    job = _live_job(token)
    questions = job.get("questions") or []
    return {"role_title": job["role_title"], "location": job["location"], "employment_type": job["employment_type"],
            "briefing": job["briefing"] or "", "open": job["status"] == "live", "closed": job["status"] == "closed",
            "total_questions": len(questions), "estimated_minutes": estimated_minutes(questions, False) if questions else 0,
            "camera_required": config.REQUIRE_CAMERA, "invite_only": not config.OPEN_JOB_LINKS}


class JobStart(BaseModel):
    candidate_name: str = Field(min_length=1, max_length=200)
    candidate_email: str = Field(min_length=3, max_length=200, pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def start_attempt(job: dict, name: str, email: str) -> tuple[dict, bool]:
    """Create the candidate's attempt at a live job, or return their unfinished one. Returns (interview, resumed)."""
    if job["status"] != "live" or not job.get("questions"):
        raise HTTPException(409, "This interview isn't open right now.")
    email = email.strip()
    previous = db.find_attempt(job["id"], email)
    if previous is not None:
        if previous["status"] in ("submitted", "evaluating", "evaluated", "failed"):
            raise HTTPException(409, "You've already completed the interview for this job. The recruiting team will be in touch.")
        if previous["status"] in ("ready", "in_progress") and not is_expired(previous["status"], previous["expires_at"]):
            return previous, True   # same person, same attempt
    interview_id = db.create_interview(name.strip(), email, job["role_title"], job["job_description"],
                                       job["briefing"] or "", [])
    db.update_interview(interview_id, seniority=job["seniority"], job_id=job["id"], status="ready",
                        expires_at=expiry_from_now(config.ATTEMPT_DAYS))
    db.replace_questions(interview_id, job["questions"])
    return db.get_interview(interview_id), False


@app.post("/api/job/{token}/start")
def job_start(token: str, body: JobStart):
    if not config.OPEN_JOB_LINKS:
        raise HTTPException(403, "This interview is by invitation only. Please use the personal link your recruiter sent you.")
    interview, resumed = start_attempt(_live_job(token), body.candidate_name, body.candidate_email)
    return {"link": f"/i/{interview['token']}", "resumed": resumed}


# ---------------------------------------------------------------------------
# Candidate API (authorised by the secret token in the link)
# ---------------------------------------------------------------------------

def _candidate_interview(token: str) -> dict:
    interview = db.get_interview_by_token(token)
    if interview is None or interview["status"] == "draft":
        raise HTTPException(404, "This interview link is not valid")
    if is_expired(interview["status"], interview["expires_at"]):
        raise HTTPException(410, "This interview link has expired. Please contact your recruiter for a new link.")
    return interview


def _details_pending(interview: dict) -> bool:
    return bool(interview["details_fields"]) and interview["details_answers"] is None


@app.get("/api/interview/{token}")
def candidate_info(token: str):
    interview = _candidate_interview(token)
    questions = db.get_questions(interview["id"])
    return {
        "candidate_name": interview["candidate_name"],
        "role_title": interview["role_title"],
        "briefing": interview["briefing"] or "",
        "status": interview["status"],
        "total_questions": len(questions),
        "answered": len(db.get_answers(interview["id"])),
        "estimated_minutes": estimated_minutes(questions, bool(interview["details_fields"])),
        "max_retakes": config.MAX_RETAKES,
        "camera_required": config.REQUIRE_CAMERA,
        "proctoring": config.PROCTORING and config.REQUIRE_CAMERA,
        "expires_at": interview["expires_at"],
        "details_fields": candidate_details.candidate_view(interview["details_fields"]),
        "details_pending": _details_pending(interview),
    }


class StartBody(BaseModel):
    consent: bool


@app.post("/api/interview/{token}/start")
def candidate_start(token: str, body: StartBody):
    interview = _candidate_interview(token)
    if not body.consent:
        raise HTTPException(400, "Consent is required to start the interview")
    if interview["status"] == "ready":
        db.update_interview(interview["id"], status="in_progress", consent_at=db.now(), started_at=db.now())
    elif interview["status"] != "in_progress":
        raise HTTPException(409, "This interview has already been completed")
    return {"ok": True}


@app.post("/api/interview/{token}/details")
def candidate_details_submit(token: str, answers: dict[str, str | int | float | None]):
    interview = _candidate_interview(token)
    if interview["status"] != "in_progress":
        raise HTTPException(409, "The interview is not in progress")
    if not _details_pending(interview):
        raise HTTPException(409, "Your details have already been submitted")
    try:
        clean = candidate_details.validate(interview["details_fields"], answers)
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    db.update_interview(interview["id"], details_answers=clean, details_at=db.now())
    return {"ok": True}


@app.get("/api/interview/{token}/next")
def candidate_next(token: str):
    interview = _candidate_interview(token)
    if interview["status"] != "in_progress":
        raise HTTPException(409, "The interview is not in progress")
    if _details_pending(interview):
        raise HTTPException(409, "Please submit your details first")
    q = db.next_unanswered_question(interview["id"])
    total = len(db.get_questions(interview["id"]))
    if q is None:
        return {"done": True, "total": total}
    db.mark_question_served(q["id"])
    # The scoring guide is never sent to the candidate.
    return {"done": False, "total": total,
            "question": {k: q[k] for k in ("id", "position", "text", "think_seconds", "answer_seconds")}}


EXTENSIONS = {"audio/webm": ".webm", "audio/ogg": ".ogg", "audio/mp4": ".m4a", "audio/aac": ".m4a",
              "audio/x-m4a": ".m4a", "audio/wav": ".wav", "audio/mpeg": ".mp3", "video/webm": ".webm"}
VIDEO_EXTENSIONS = {"video/webm": ".webm", "video/mp4": ".mp4"}


@app.post("/api/interview/{token}/answer")
async def candidate_answer(
    token: str,
    question_id: int = Form(...),
    duration_seconds: float = Form(0),
    tab_switches: int = Form(0),
    retakes: int = Form(0),
    camera_off: int = Form(0),
    proctor_events: str = Form(""),
    audio: UploadFile = File(...),
    video: UploadFile | None = File(None),
):
    interview = _candidate_interview(token)
    if interview["status"] != "in_progress":
        raise HTTPException(409, "The interview is not in progress")
    expected = db.next_unanswered_question(interview["id"])
    if expected is None or expected["id"] != question_id:
        raise HTTPException(409, "This question has already been answered (no retakes)")

    ext = EXTENSIONS.get((audio.content_type or "").split(";")[0].strip().lower())
    if ext is None:
        raise HTTPException(415, f"Unsupported audio format: {audio.content_type}")
    data = await audio.read()
    if not data:
        raise HTTPException(400, "The recording is empty")
    if len(data) > config.MAX_UPLOAD_BYTES:
        raise HTTPException(413, "The recording is too large")

    video_data = await video.read() if video is not None else b""
    if len(video_data) > config.MAX_VIDEO_BYTES:
        raise HTTPException(413, "The video recording is too large")
    if video_data and (video.content_type or "").split(";")[0].strip().lower() not in VIDEO_EXTENSIONS:
        raise HTTPException(415, f"Unsupported video format: {video.content_type}")

    folder = config.RECORDINGS_DIR / str(interview["id"])
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"q{expected['position']}{ext}"
    path.write_bytes(data)
    video_path = None
    if video_data:
        vext = VIDEO_EXTENSIONS[(video.content_type or "").split(";")[0].strip().lower()]
        video_path = folder / f"q{expected['position']}_video{vext}"
        video_path.write_bytes(video_data)
    retakes = min(max(0, retakes), config.MAX_RETAKES)
    proctor = proctoring.parse_events(proctor_events[:1_500_000], path) if config.PROCTORING else {"status": "off", "events": []}
    db.add_answer(interview["id"], question_id, str(path), max(0.0, duration_seconds), max(0, tab_switches), retakes,
                  str(video_path) if video_path else None, max(0, camera_off), json.dumps(proctor))
    return {"ok": True}


@app.post("/api/interview/{token}/finish")
def candidate_finish(token: str, background: BackgroundTasks):
    interview = _candidate_interview(token)
    if interview["status"] != "in_progress":
        return {"ok": True}  # already submitted; make the call idempotent
    db.update_interview(interview["id"], status="submitted", submitted_at=db.now())
    background.add_task(evaluate_interview, interview["id"])
    return {"ok": True}
