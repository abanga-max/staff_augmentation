import json
from datetime import datetime, timezone

from flask_login import UserMixin
from werkzeug.security import check_password_hash, generate_password_hash

from .extensions import db, login_manager


def utcnow():
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _split(value):
    return [s.strip() for s in (value or "").split(",") if s.strip()]


class User(UserMixin, db.Model):
    __tablename__ = "users"
    ROLES = {"admin": "Administrator", "ta": "Talent Acquisition"}

    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(64), unique=True, nullable=False, index=True)
    email = db.Column(db.String(120), unique=True, nullable=False)
    full_name = db.Column(db.String(120), nullable=False)
    password_hash = db.Column(db.String(256), nullable=False)
    role = db.Column(db.String(20), nullable=False, default="ta")
    active = db.Column(db.Boolean, nullable=False, default=True)
    created_at = db.Column(db.DateTime, default=utcnow)
    created_by_id = db.Column(db.Integer, db.ForeignKey("users.id"))
    last_login = db.Column(db.DateTime)

    def set_password(self, password):
        self.password_hash = generate_password_hash(password)

    def check_password(self, password):
        return check_password_hash(self.password_hash, password)

    @property
    def is_admin(self):
        return self.role == "admin"

    @property
    def is_active(self):  # used by Flask-Login
        return self.active

    @property
    def role_label(self):
        return self.ROLES.get(self.role, self.role)


@login_manager.user_loader
def load_user(user_id):
    user = db.session.get(User, int(user_id))
    return user if user and user.active else None


class Candidate(db.Model):
    __tablename__ = "candidates"
    __table_args__ = (db.UniqueConstraint("source", "external_id", name="uq_source_external"),)
    STATUSES = ["New", "Screening", "Shortlisted", "Interviewing", "Offered", "Hired", "Rejected", "On Hold"]

    id = db.Column(db.Integer, primary_key=True)
    full_name = db.Column(db.String(150), nullable=False)
    email = db.Column(db.String(150), index=True)
    phone = db.Column(db.String(40))
    location = db.Column(db.String(150))
    current_title = db.Column(db.String(150))
    current_company = db.Column(db.String(150))
    total_experience = db.Column(db.Float)  # years
    skills = db.Column(db.Text)  # comma separated
    education = db.Column(db.String(250))
    notice_period = db.Column(db.String(50))
    current_ctc = db.Column(db.String(50))
    expected_ctc = db.Column(db.String(50))
    linkedin_url = db.Column(db.String(300))
    profile_url = db.Column(db.String(300))
    summary = db.Column(db.Text)
    resume_filename = db.Column(db.String(300))
    resume_text = db.Column(db.Text)
    source = db.Column(db.String(40), nullable=False, default="internal", index=True)
    external_id = db.Column(db.String(200))
    status = db.Column(db.String(30), nullable=False, default="New")
    created_by_id = db.Column(db.Integer, db.ForeignKey("users.id"))
    created_at = db.Column(db.DateTime, default=utcnow)
    updated_at = db.Column(db.DateTime, default=utcnow, onupdate=utcnow)

    created_by = db.relationship("User")
    matches = db.relationship("MatchResult", back_populates="candidate", cascade="all, delete-orphan")

    @property
    def skill_list(self):
        return _split(self.skills)


class JobDescription(db.Model):
    __tablename__ = "jobs"
    STATUSES = ["Open", "On Hold", "Closed"]

    id = db.Column(db.Integer, primary_key=True)
    title = db.Column(db.String(150), nullable=False)
    company_name = db.Column(db.String(150))
    department = db.Column(db.String(100))
    location = db.Column(db.String(150))
    employment_type = db.Column(db.String(50))
    min_experience = db.Column(db.Float)
    max_experience = db.Column(db.Float)
    required_skills = db.Column(db.Text)
    preferred_skills = db.Column(db.Text)
    description = db.Column(db.Text, nullable=False)
    status = db.Column(db.String(20), nullable=False, default="Open")
    is_public = db.Column(db.Boolean, default=False)  # shown on the public careers page
    published_at = db.Column(db.DateTime)
    ai_analysis = db.Column(db.Text)  # JSON from AI JD analysis
    ai_analyzed_at = db.Column(db.DateTime)
    created_by_id = db.Column(db.Integer, db.ForeignKey("users.id"))
    created_at = db.Column(db.DateTime, default=utcnow)
    updated_at = db.Column(db.DateTime, default=utcnow, onupdate=utcnow)

    created_by = db.relationship("User")
    matches = db.relationship("MatchResult", back_populates="job", cascade="all, delete-orphan")
    search_runs = db.relationship("SearchRun", back_populates="job", cascade="all, delete-orphan",
                                  order_by="SearchRun.created_at.desc()")
    postings = db.relationship("JobPosting", back_populates="job", cascade="all, delete-orphan")

    @property
    def required_skill_list(self):
        return _split(self.required_skills)

    @property
    def ai_analysis_dict(self):
        try:
            return json.loads(self.ai_analysis or "{}")
        except ValueError:
            return {}

    @property
    def preferred_skill_list(self):
        return _split(self.preferred_skills)


class MatchResult(db.Model):
    """A candidate identified for a JD, with its score and pipeline stage for that JD."""
    __tablename__ = "match_results"
    __table_args__ = (db.UniqueConstraint("job_id", "candidate_id", name="uq_job_candidate"),)
    STAGES = ["Applied", "Identified", "Shortlisted", "Contacted", "Interview", "Rejected"]

    id = db.Column(db.Integer, primary_key=True)
    job_id = db.Column(db.Integer, db.ForeignKey("jobs.id"), nullable=False, index=True)
    candidate_id = db.Column(db.Integer, db.ForeignKey("candidates.id"), nullable=False, index=True)
    score = db.Column(db.Float, nullable=False)  # AI score when evaluated, else rule score
    rule_score = db.Column(db.Float)
    ai_score = db.Column(db.Float)
    ai_verdict = db.Column(db.String(30))
    ai_summary = db.Column(db.Text)
    ai_strengths = db.Column(db.Text)  # JSON list
    ai_gaps = db.Column(db.Text)  # JSON list
    ai_questions = db.Column(db.Text)  # JSON list
    ai_model = db.Column(db.String(60))
    ai_evaluated_at = db.Column(db.DateTime)
    breakdown = db.Column(db.Text)  # JSON
    matched_skills = db.Column(db.Text)
    missing_skills = db.Column(db.Text)
    stage = db.Column(db.String(30), nullable=False, default="Identified")
    notes = db.Column(db.Text)
    created_at = db.Column(db.DateTime, default=utcnow)
    updated_at = db.Column(db.DateTime, default=utcnow, onupdate=utcnow)

    job = db.relationship("JobDescription", back_populates="matches")
    candidate = db.relationship("Candidate", back_populates="matches")

    @property
    def breakdown_dict(self):
        try:
            return json.loads(self.breakdown or "{}")
        except ValueError:
            return {}

    def _json_list(self, value):
        try:
            return json.loads(value or "[]")
        except ValueError:
            return []

    @property
    def ai_strength_list(self):
        return self._json_list(self.ai_strengths)

    @property
    def ai_gap_list(self):
        return self._json_list(self.ai_gaps)

    @property
    def ai_question_list(self):
        return self._json_list(self.ai_questions)

    @property
    def matched_list(self):
        return _split(self.matched_skills)

    @property
    def missing_list(self):
        return _split(self.missing_skills)


class JobPosting(db.Model):
    """Where a JD has been posted (job portals), tracked by the TA team."""
    __tablename__ = "job_postings"
    __table_args__ = (db.UniqueConstraint("job_id", "portal", name="uq_job_portal"),)
    STATUSES = ["Not posted", "Draft", "Posted", "Paused", "Closed"]

    id = db.Column(db.Integer, primary_key=True)
    job_id = db.Column(db.Integer, db.ForeignKey("jobs.id"), nullable=False, index=True)
    portal = db.Column(db.String(40), nullable=False)
    status = db.Column(db.String(20), nullable=False, default="Not posted")
    listing_url = db.Column(db.String(500))
    posted_at = db.Column(db.DateTime)
    posted_by_id = db.Column(db.Integer, db.ForeignKey("users.id"))
    updated_at = db.Column(db.DateTime, default=utcnow, onupdate=utcnow)

    job = db.relationship("JobDescription", back_populates="postings")
    posted_by = db.relationship("User")


class SearchRun(db.Model):
    __tablename__ = "search_runs"
    id = db.Column(db.Integer, primary_key=True)
    job_id = db.Column(db.Integer, db.ForeignKey("jobs.id"), nullable=False)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"))
    sources = db.Column(db.String(300))
    fetched = db.Column(db.Integer, default=0)
    new_candidates = db.Column(db.Integer, default=0)
    matched = db.Column(db.Integer, default=0)
    ai_evaluated = db.Column(db.Integer, default=0)
    ai_input_tokens = db.Column(db.Integer, default=0)
    ai_output_tokens = db.Column(db.Integer, default=0)
    errors = db.Column(db.Text)  # JSON {source: message}
    created_at = db.Column(db.DateTime, default=utcnow)

    job = db.relationship("JobDescription", back_populates="search_runs")
    user = db.relationship("User")

    @property
    def error_dict(self):
        try:
            return json.loads(self.errors or "{}")
        except ValueError:
            return {}


class SourceConfig(db.Model):
    __tablename__ = "source_configs"
    id = db.Column(db.Integer, primary_key=True)
    key = db.Column(db.String(40), unique=True, nullable=False)
    enabled = db.Column(db.Boolean, nullable=False, default=False)
    api_key = db.Column(db.String(500))
    settings = db.Column(db.Text)  # JSON
    updated_at = db.Column(db.DateTime, default=utcnow, onupdate=utcnow)

    @property
    def settings_dict(self):
        try:
            return json.loads(self.settings or "{}")
        except ValueError:
            return {}


class AuditLog(db.Model):
    __tablename__ = "audit_logs"
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"))
    action = db.Column(db.String(80), nullable=False)
    details = db.Column(db.Text)
    ip_address = db.Column(db.String(64))
    created_at = db.Column(db.DateTime, default=utcnow, index=True)

    user = db.relationship("User")


class AppSetting(db.Model):
    """Simple key/value store for app-wide settings (e.g. AI configuration)."""
    __tablename__ = "app_settings"
    key = db.Column(db.String(60), primary_key=True)
    value = db.Column(db.Text)
    updated_at = db.Column(db.DateTime, default=utcnow, onupdate=utcnow)

    @staticmethod
    def get(key, default=None):
        row = db.session.get(AppSetting, key)
        return row.value if row and row.value not in (None, "") else default

    @staticmethod
    def put(key, value):
        row = db.session.get(AppSetting, key) or AppSetting(key=key)
        row.value = None if value is None else str(value)
        db.session.add(row)
