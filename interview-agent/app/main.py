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
            "llm_model": config.LLM_MODEL, "transcribe_model": config.TRANSCRIBE_MODEL,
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
