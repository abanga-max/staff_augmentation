"""Settings, read from environment variables / the .env file in the project root."""
import os
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")

DATA_DIR = Path(os.getenv("DATA_DIR") or BASE_DIR / "data")  # override for tests
RECORDINGS_DIR = DATA_DIR / "recordings"
DB_PATH = DATA_DIR / "interviews.db"
STATIC_DIR = BASE_DIR / "static"

OPENAI_API_KEY = os.getenv("OPENAI_API_KEY", "")
LLM_MODEL = os.getenv("LLM_MODEL", "gpt-4.1")
TRANSCRIBE_MODEL = os.getenv("TRANSCRIBE_MODEL", "gpt-4o-transcribe")
# Speech-to-text: "local" (default: free open-source Whisper on this
# server, needs `pip install faster-whisper`; audio never leaves the server) or "openai" (uses TRANSCRIBE_MODEL).
# Local model: tiny/base/small/medium/large-v3.
TRANSCRIBER = os.getenv("TRANSCRIBER", "local").strip().lower()
LOCAL_WHISPER_MODEL = os.getenv("LOCAL_WHISPER_MODEL", "medium")

# AI_MOCK=1 runs the whole flow with fake AI output, so you can demo/test without an API key.
AI_MOCK = os.getenv("AI_MOCK", "0") == "1"

# Shared password for the TA pages. Leave empty only for local testing.
ADMIN_TOKEN = os.getenv("ADMIN_TOKEN", "")

# Used to build the candidate link, e.g. https://interview.synapta.example
PUBLIC_BASE_URL = os.getenv("PUBLIC_BASE_URL", "http://localhost:8000").rstrip("/")

DEFAULT_NUM_QUESTIONS = int(os.getenv("DEFAULT_NUM_QUESTIONS", "6"))
DEFAULT_THINK_SECONDS = int(os.getenv("DEFAULT_THINK_SECONDS", "30"))
DEFAULT_ANSWER_SECONDS = int(os.getenv("DEFAULT_ANSWER_SECONDS", "120"))
# 1 = candidates must turn on their camera; each answer is recorded as video for recruiter review.
# The video is NEVER analysed by AI or scored (only the audio is transcribed and scored).
REQUIRE_CAMERA = os.getenv("REQUIRE_CAMERA", "1") == "1"
MAX_VIDEO_BYTES = 120 * 1024 * 1024
# 1 = run the on-screen camera checks in the candidate's browser (eyes, head, faces, phone, voice, full screen).
# Results are flags for the recruiter only; they never change the score. Needs REQUIRE_CAMERA=1.
PROCTORING = os.getenv("PROCTORING", "1") == "1"
# How many times a candidate may re-record each answer before moving on (0 = no retakes).
MAX_RETAKES = int(os.getenv("MAX_RETAKES", "2"))
# Days a candidate link stays valid after TA approves it (TA can extend it later).
DEFAULT_LINK_EXPIRY_DAYS = int(os.getenv("DEFAULT_LINK_EXPIRY_DAYS", "5"))

# --- JD-based interviews ---
# Key the job board side sends as the X-Api-Key header on /api/jobs. Empty = no key needed (local testing only).
INTEGRATION_KEY = os.getenv("INTEGRATION_KEY", "")
# 1 = load the sample JDs (app/sample_jobs.json) on startup when there are no jobs yet, until real JDs arrive.
SEED_SAMPLE_JOBS = os.getenv("SEED_SAMPLE_JOBS", "1") == "1"

# Open job links (/j/...): anyone with the link types a name + email and gets an interview. OFF by default:
# candidates must be added by TA in the Staff Augmentation app and sent their own personal link (/i/...).
OPEN_JOB_LINKS = os.getenv("OPEN_JOB_LINKS", "0") == "1"
# Days a candidate has to finish once they start a job's interview.
ATTEMPT_DAYS = int(os.getenv("ATTEMPT_DAYS", "2"))

# OpenAI's transcription endpoint accepts files up to 25 MB.
MAX_UPLOAD_BYTES = 25 * 1024 * 1024

DATA_DIR.mkdir(exist_ok=True)
RECORDINGS_DIR.mkdir(exist_ok=True)
