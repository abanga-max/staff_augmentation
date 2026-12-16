"""The plug-in's own table: a log of interview invitation emails (the host's tables are left alone)."""
from app.extensions import db
from app.models import utcnow


class InterviewEmail(db.Model):
    __tablename__ = "interview_emails"

    METHODS = {"sent": "Sent from the app", "email_app": "Opened in email app", "copied": "Copied"}

    id = db.Column(db.Integer, primary_key=True)
    match_id = db.Column(db.Integer, index=True)            # host's match_results.id (candidate x JD)
    job_id = db.Column(db.Integer, index=True)
    candidate_id = db.Column(db.Integer, index=True)
    interview_id = db.Column(db.Integer)                     # the agent's interview (attempt) id
    to_email = db.Column(db.String(150), nullable=False)
    subject = db.Column(db.String(300), nullable=False)
    body = db.Column(db.Text, nullable=False)
    method = db.Column(db.String(20), nullable=False)       # sent / email_app / copied
    sent_by_id = db.Column(db.Integer)
    sent_by_name = db.Column(db.String(120))
    created_at = db.Column(db.DateTime, default=utcnow)

    @property
    def method_label(self):
        return self.METHODS.get(self.method, self.method)


class InterviewRound(db.Model):
    """One interview round for a candidate on a JD. Round 1 is the AI screening (filled in from the agent);
    later rounds are added and scheduled by the recruiter."""
    __tablename__ = "interview_rounds"

    KINDS = {"ai": "AI screening", "live": "Live interview", "phone": "Phone screen",
             "technical": "Technical interview", "final": "Final interview"}
    RESULTS = {"scheduled": "Scheduled", "passed": "Passed", "failed": "Not progressing",
               "no_show": "No-show", "cancelled": "Cancelled", "pending": "Waiting for decision"}

    id = db.Column(db.Integer, primary_key=True)
    match_id = db.Column(db.Integer, nullable=False, index=True)
    job_id = db.Column(db.Integer, index=True)
    candidate_id = db.Column(db.Integer, index=True)
    number = db.Column(db.Integer, nullable=False)
    kind = db.Column(db.String(20), nullable=False, default="live")
    interview_id = db.Column(db.Integer)                 # the agent's attempt, for the AI screening round
    scheduled_at = db.Column(db.DateTime)
    duration_minutes = db.Column(db.Integer, default=45)
    interviewer = db.Column(db.String(150))
    meeting_link = db.Column(db.String(500))
    status = db.Column(db.String(20), nullable=False, default="scheduled")
    notes = db.Column(db.Text)
    created_by_name = db.Column(db.String(120))
    created_at = db.Column(db.DateTime, default=utcnow)
    updated_at = db.Column(db.DateTime, default=utcnow, onupdate=utcnow)

    @property
    def kind_label(self):
        return self.KINDS.get(self.kind, self.kind)

    @property
    def status_label(self):
        if self.kind == "ai" and self.status == "scheduled":
            return "Sent to candidate"
        return self.RESULTS.get(self.status, self.status)


def create_table(app):
    with app.app_context():
        InterviewEmail.__table__.create(bind=db.engine, checkfirst=True)
        InterviewRound.__table__.create(bind=db.engine, checkfirst=True)
