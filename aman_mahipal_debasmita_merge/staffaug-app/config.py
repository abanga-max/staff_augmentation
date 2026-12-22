import os
import secrets

from dotenv import load_dotenv

BASE_DIR = os.path.abspath(os.path.dirname(__file__))
INSTANCE_DIR = os.path.join(BASE_DIR, "instance")
os.makedirs(INSTANCE_DIR, exist_ok=True)
load_dotenv(os.path.join(BASE_DIR, ".env"))


def _secret_key() -> str:
    """Use SECRET_KEY from env, else a key persisted in instance/ so sessions survive restarts."""
    if os.environ.get("SECRET_KEY"):
        return os.environ["SECRET_KEY"]
    path = os.path.join(INSTANCE_DIR, "secret_key")
    if not os.path.exists(path):
        with open(path, "w", encoding="utf-8") as f:
            f.write(secrets.token_hex(32))
    with open(path, encoding="utf-8") as f:
        return f.read().strip()


class Config:
    APP_NAME = os.environ.get("APP_NAME", "AI Staff Augmentation")
    APP_TAGLINE = "AI-powered candidate identification for every job description"
    SECRET_KEY = _secret_key()
    SQLALCHEMY_DATABASE_URI = os.environ.get("DATABASE_URL") or (
        "sqlite:///" + os.path.join(INSTANCE_DIR, "recruitment.db").replace("\\", "/")
    )
    SQLALCHEMY_TRACK_MODIFICATIONS = False
    UPLOAD_FOLDER = os.path.join(INSTANCE_DIR, "resumes")
    MAX_CONTENT_LENGTH = 100 * 1024 * 1024  # 100 MB per request (bulk resume uploads / ZIPs)
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = "Lax"
    # Public address of this app (e.g. https://jobs.yourcompany.com). Used in careers-page links you share.
    PUBLIC_BASE_URL = os.environ.get("PUBLIC_BASE_URL", "").rstrip("/")
    RESUME_CONVERTER_API_KEY = os.environ.get("OPENAI_API_KEY", "")
    INTERNAL_EMAIL_DOMAINS = tuple(
        domain.strip().lower().lstrip("@.") for domain in
        os.environ.get("INTERNAL_EMAIL_DOMAINS", "cryptoinfoline.com,vcloudify.com").split(",")
        if domain.strip()
    )
    MAIL_SERVER = os.environ.get("MAIL_SERVER", "")
    MAIL_PORT = int(os.environ.get("MAIL_PORT", 587))
    MAIL_USERNAME = os.environ.get("MAIL_USERNAME", "")
    MAIL_PASSWORD = os.environ.get("MAIL_PASSWORD", "")
    MAIL_DEFAULT_SENDER = os.environ.get("MAIL_DEFAULT_SENDER") or MAIL_USERNAME
    MAIL_USE_TLS = os.environ.get("MAIL_USE_TLS", "true").strip().lower() in {"1", "true", "yes", "on"}
    MAIL_USE_SSL = os.environ.get("MAIL_USE_SSL", "false").strip().lower() in {"1", "true", "yes", "on"}
    MAIL_TIMEOUT = int(os.environ.get("MAIL_TIMEOUT", 20))
    # Signature at the end of candidate status emails ({{ sender_name }} in the email templates).
    MAIL_SIGNATURE = os.environ.get("MAIL_SIGNATURE", "Talent Acquisition Team")
    # Matching
    MIN_MATCH_SCORE = int(os.environ.get("MIN_MATCH_SCORE", 30))
    EXTERNAL_RESULTS_PER_SOURCE = int(os.environ.get("EXTERNAL_RESULTS_PER_SOURCE", 10))
    # First admin (created automatically when the users table is empty)
    ADMIN_USERNAME = os.environ.get("ADMIN_USERNAME", "admin")
    ADMIN_EMAIL = os.environ.get("ADMIN_EMAIL", "admin@example.com")
    ADMIN_PASSWORD = os.environ.get("ADMIN_PASSWORD")
    # AI Interview Agent (../interview-agent). Empty = interviews switched off.
    INTERVIEW_AGENT_URL = os.environ.get("INTERVIEW_AGENT_URL", "http://localhost:8020").rstrip("/")
    INTERVIEW_AGENT_KEY = os.environ.get("INTERVIEW_AGENT_KEY", "")
    INTERVIEW_AGENT_ADMIN_TOKEN = os.environ.get("INTERVIEW_AGENT_ADMIN_TOKEN", "")
