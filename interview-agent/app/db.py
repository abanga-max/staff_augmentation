"""SQLite storage. Three tables: interviews -> questions -> answers (one recording per question)."""
import json
import secrets
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone

from .config import DB_PATH

# Interview status lifecycle:
#   draft -> ready -> in_progress -> submitted -> evaluating -> evaluated
#                                                           \-> failed
SCHEMA = """
CREATE TABLE IF NOT EXISTS interviews (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    token            TEXT UNIQUE NOT NULL,
    candidate_name   TEXT NOT NULL,
    candidate_email  TEXT,
    role_title       TEXT NOT NULL,
    job_description  TEXT NOT NULL,
    status           TEXT NOT NULL DEFAULT 'draft',
    created_at       TEXT NOT NULL,
    consent_at       TEXT,
    started_at       TEXT,
    submitted_at     TEXT,
    evaluated_at     TEXT,
    report           TEXT,
    error            TEXT,
    briefing         TEXT,                   -- short role summary shown to the candidate
    details_fields   TEXT,                   -- JSON list of candidate-detail keys TA enabled
    details_answers  TEXT,                   -- JSON {key: answer}; never scored
    details_at       TEXT,
    expires_at       TEXT                    -- link expiry (set when TA approves)
);
CREATE TABLE IF NOT EXISTS questions (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    interview_id    INTEGER NOT NULL REFERENCES interviews(id) ON DELETE CASCADE,
    position        INTEGER NOT NULL,
    text            TEXT NOT NULL,
    category        TEXT NOT NULL DEFAULT 'technical',
    guide           TEXT NOT NULL,           -- JSON: {"key_points": [...], "red_flags": [...]}
    think_seconds   INTEGER NOT NULL,
    answer_seconds  INTEGER NOT NULL,
    served_at       TEXT,
    serve_count     INTEGER NOT NULL DEFAULT 0,
    UNIQUE (interview_id, position)
);
CREATE TABLE IF NOT EXISTS answers (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    interview_id      INTEGER NOT NULL REFERENCES interviews(id) ON DELETE CASCADE,
    question_id       INTEGER NOT NULL UNIQUE REFERENCES questions(id) ON DELETE CASCADE,
    audio_path        TEXT NOT NULL,
    duration_seconds  REAL,
    tab_switches      INTEGER NOT NULL DEFAULT 0,
    retakes           INTEGER NOT NULL DEFAULT 0,
    video_path        TEXT,
    camera_off        INTEGER NOT NULL DEFAULT 0,
    proctor           TEXT,                  -- JSON: on-screen check events (not scored)
    created_at        TEXT NOT NULL,
    transcript        TEXT,
    evaluation        TEXT                   -- JSON from ai.score_answer
);
"""


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@contextmanager
def connect():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


# Columns added after the first version; added to existing databases on startup.
_ADDED_INTERVIEW_COLUMNS = ["briefing", "details_fields", "details_answers", "details_at", "expires_at", "seniority"]
_JSON_FIELDS = ("guide", "evaluation", "report", "details_fields", "details_answers")


def init_db() -> None:
    with connect() as conn:
        conn.executescript(SCHEMA)
        existing = {r[1] for r in conn.execute("PRAGMA table_info(interviews)")}
        for col in _ADDED_INTERVIEW_COLUMNS:
            if col not in existing:
                conn.execute(f"ALTER TABLE interviews ADD COLUMN {col} TEXT")
        answer_cols = {r[1] for r in conn.execute("PRAGMA table_info(answers)")}
        if "retakes" not in answer_cols:
            conn.execute("ALTER TABLE answers ADD COLUMN retakes INTEGER NOT NULL DEFAULT 0")
        if "video_path" not in answer_cols:
            conn.execute("ALTER TABLE answers ADD COLUMN video_path TEXT")
        if "camera_off" not in answer_cols:
            conn.execute("ALTER TABLE answers ADD COLUMN camera_off INTEGER NOT NULL DEFAULT 0")
        if "proctor" not in answer_cols:
            conn.execute("ALTER TABLE answers ADD COLUMN proctor TEXT")


def _row(row):
    if row is None:
        return None
    d = dict(row)
    for key in _JSON_FIELDS:
        if key in d and isinstance(d[key], str):
            try:
                d[key] = json.loads(d[key])
            except json.JSONDecodeError:
                pass
    return d


# ---------- interviews ----------

def create_interview(candidate_name, candidate_email, role_title, job_description, briefing, details_fields) -> int:
    with connect() as conn:
        cur = conn.execute(
            "INSERT INTO interviews (token, candidate_name, candidate_email, role_title, job_description,"
            " briefing, details_fields, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (secrets.token_urlsafe(24), candidate_name, candidate_email, role_title, job_description,
             briefing, json.dumps(details_fields), now()),
        )
        return cur.lastrowid


def get_interview(interview_id: int):
    with connect() as conn:
        return _row(conn.execute("SELECT * FROM interviews WHERE id = ?", (interview_id,)).fetchone())


def get_interview_by_token(token: str):
    with connect() as conn:
        return _row(conn.execute("SELECT * FROM interviews WHERE token = ?", (token,)).fetchone())


def list_interviews():
    with connect() as conn:
        rows = conn.execute(
            "SELECT i.id, i.candidate_name, i.role_title, i.status, i.created_at, i.submitted_at, i.token, i.expires_at,"
            " json_extract(i.report, '$.overall_score') AS overall_score,"
            " json_extract(i.report, '$.recommendation') AS recommendation"
            " FROM interviews i ORDER BY i.id DESC"
        ).fetchall()
        return [dict(r) for r in rows]


def update_interview(interview_id: int, **fields) -> None:
    if not fields:
        return
    for key in ("report", "details_fields", "details_answers"):
        if key in fields and not isinstance(fields[key], (str, type(None))):
            fields[key] = json.dumps(fields[key])
    cols = ", ".join(f"{k} = ?" for k in fields)
    with connect() as conn:
        conn.execute(f"UPDATE interviews SET {cols} WHERE id = ?", (*fields.values(), interview_id))


def delete_interview(interview_id: int) -> list[str]:
    """Deletes the interview and returns its audio and video file paths so the caller can remove them."""
    with connect() as conn:
        paths = [p for r in conn.execute("SELECT audio_path, video_path FROM answers WHERE interview_id = ?", (interview_id,))
                 for p in r if p]
        conn.execute("DELETE FROM interviews WHERE id = ?", (interview_id,))
        return paths


# ---------- questions ----------

def replace_questions(interview_id: int, questions: list[dict]) -> None:
    with connect() as conn:
        conn.execute("DELETE FROM questions WHERE interview_id = ?", (interview_id,))
        for pos, q in enumerate(questions, start=1):
            conn.execute(
                "INSERT INTO questions (interview_id, position, text, category, guide, think_seconds, answer_seconds)"
                " VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    interview_id, pos, q["text"].strip(), q.get("category", "technical"),
                    json.dumps({"key_points": q.get("key_points", []), "red_flags": q.get("red_flags", [])}),
                    int(q["think_seconds"]), int(q["answer_seconds"]),
                ),
            )


def get_questions(interview_id: int):
    with connect() as conn:
        rows = conn.execute("SELECT * FROM questions WHERE interview_id = ? ORDER BY position", (interview_id,))
        return [_row(r) for r in rows]


def next_unanswered_question(interview_id: int):
    with connect() as conn:
        return _row(conn.execute(
            "SELECT q.* FROM questions q LEFT JOIN answers a ON a.question_id = q.id"
            " WHERE q.interview_id = ? AND a.id IS NULL ORDER BY q.position LIMIT 1",
            (interview_id,),
        ).fetchone())


def mark_question_served(question_id: int) -> None:
    with connect() as conn:
        conn.execute(
            "UPDATE questions SET serve_count = serve_count + 1, served_at = COALESCE(served_at, ?) WHERE id = ?",
            (now(), question_id),
        )


# ---------- answers ----------

def add_answer(interview_id, question_id, audio_path, duration_seconds, tab_switches, retakes=0,
               video_path=None, camera_off=0, proctor=None) -> int:
    with connect() as conn:
        cur = conn.execute(
            "INSERT INTO answers (interview_id, question_id, audio_path, duration_seconds, tab_switches, retakes,"
            " video_path, camera_off, proctor, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (interview_id, question_id, audio_path, duration_seconds, tab_switches, retakes, video_path, camera_off,
             proctor, now()),
        )
        return cur.lastrowid


def get_answers(interview_id: int):
    with connect() as conn:
        rows = conn.execute("SELECT * FROM answers WHERE interview_id = ?", (interview_id,))
        return [_row(r) for r in rows]


def get_answer(answer_id: int):
    with connect() as conn:
        return _row(conn.execute("SELECT * FROM answers WHERE id = ?", (answer_id,)).fetchone())


def update_answer(answer_id: int, **fields) -> None:
    if "evaluation" in fields and not isinstance(fields["evaluation"], (str, type(None))):
        fields["evaluation"] = json.dumps(fields["evaluation"])
    cols = ", ".join(f"{k} = ?" for k in fields)
    with connect() as conn:
        conn.execute(f"UPDATE answers SET {cols} WHERE id = ?", (*fields.values(), answer_id))
