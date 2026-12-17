import sqlite3
from pathlib import Path
from dotenv import load_dotenv

PROJECT_DIR = Path(__file__).resolve().parent
DATABASE_PATH = PROJECT_DIR / "database.db"
load_dotenv(PROJECT_DIR / ".env")

def get_db_connection():
    db = sqlite3.connect(DATABASE_PATH, timeout=10)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys = ON")
    return db

def initialize_schema():
    db = get_db_connection()
    try:
        cols = {r[1] for r in db.execute("PRAGMA table_info(candidates)")}
        if not cols:
            db.execute("CREATE TABLE candidates (id INTEGER PRIMARY KEY AUTOINCREMENT, full_name TEXT NOT NULL, email TEXT UNIQUE NOT NULL, phone TEXT NOT NULL, skills TEXT DEFAULT '', experience TEXT DEFAULT '', password TEXT, password_hash TEXT, resume_filename TEXT, created_at TEXT)")
            cols = {r[1] for r in db.execute("PRAGMA table_info(candidates)")}
        adds = {"skills":"TEXT DEFAULT ''", "experience":"TEXT DEFAULT ''", "password_hash":"TEXT", "resume_filename":"TEXT", "created_at":"TEXT", "account_type":"TEXT NOT NULL DEFAULT 'Unclassified'", "work_status":"TEXT NOT NULL DEFAULT 'Not Set'"}
        missing = {k:v for k,v in adds.items() if k not in cols}
        jobs_missing = not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='jobs'").fetchone()
        apps_missing = not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='applications'").fetchone()
        if (missing or jobs_missing or apps_missing) and DATABASE_PATH.exists():
            backup_path = DATABASE_PATH.with_name("database.db.pre_portal_features.bak")
            if not backup_path.exists():
                with sqlite3.connect(backup_path) as backup:
                    db.backup(backup)
        for name, definition in missing.items():
            db.execute(f"ALTER TABLE candidates ADD COLUMN {name} {definition}")
        if "password" in cols:
            db.execute("UPDATE candidates SET password_hash=password WHERE password_hash IS NULL AND password IS NOT NULL")
        db.executescript("""
            CREATE TABLE IF NOT EXISTS jobs (
              id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT NOT NULL,
              department TEXT DEFAULT '', location TEXT DEFAULT '',
              employment_type TEXT DEFAULT 'Full-time', description TEXT NOT NULL,
              skills TEXT DEFAULT '', status TEXT NOT NULL DEFAULT 'Open',
              created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
            CREATE TABLE IF NOT EXISTS applications (
              id INTEGER PRIMARY KEY AUTOINCREMENT, candidate_id INTEGER NOT NULL,
              job_id INTEGER NOT NULL, status TEXT NOT NULL DEFAULT 'Received',
              created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
              UNIQUE(candidate_id,job_id),
              FOREIGN KEY(candidate_id) REFERENCES candidates(id) ON DELETE CASCADE,
              FOREIGN KEY(job_id) REFERENCES jobs(id) ON DELETE CASCADE);
            CREATE TABLE IF NOT EXISTS password_reset_tokens (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              candidate_id INTEGER NOT NULL,
              token_hash TEXT NOT NULL UNIQUE,
              expires_at TEXT NOT NULL,
              used_at TEXT,
              created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
              FOREIGN KEY(candidate_id) REFERENCES candidates(id) ON DELETE CASCADE);
        """)
        app_cols = {r[1] for r in db.execute("PRAGMA table_info(applications)")}
        if "updated_at" not in app_cols:
            db.execute("ALTER TABLE applications ADD COLUMN updated_at TEXT")
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()
