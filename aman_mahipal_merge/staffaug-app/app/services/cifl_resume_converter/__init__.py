import os
import re
import tempfile
import uuid
from pathlib import Path

from flask import current_app

from ...extensions import db
from ...models import Candidate, utcnow
from .ats_json_to_cifl_docx import convert
from .cifl_docx import build_docx
from .extract_text import ExtractError, extract_text
from .resume_parser import compute_counts, parse_resume_with_openai

MAX_UPLOAD_BYTES = 20 * 1024 * 1024
SUPPORTED_EXTENSIONS = {".pdf", ".docx"}


def convert_resume_bytes(filename: str, file_bytes: bytes, api_key: str) -> bytes:
    extension = Path(filename).suffix.lower()
    if extension not in SUPPORTED_EXTENSIONS:
        raise ValueError("Upload a PDF or Word DOCX file.")
    if len(file_bytes) > MAX_UPLOAD_BYTES:
        raise ValueError("The uploaded file exceeds the 20 MB limit.")

    with tempfile.TemporaryDirectory() as temp_dir:
        resume_path = Path(temp_dir) / ("resume" + extension)
        resume_path.write_bytes(file_bytes)
        resume_text = extract_text(str(resume_path))
        parsed_data = parse_resume_with_openai(resume_text, api_key)
        parsed_data["counts"] = compute_counts(parsed_data)
        profile = convert(parsed_data)
        return build_docx(profile)


def read_candidate_resume(candidate_id: int) -> tuple[str, bytes]:
    candidate = db.get_or_404(Candidate, candidate_id)
    if not candidate.resume_filename:
        raise FileNotFoundError("This candidate has no uploaded resume to convert.")

    upload_folder = Path(current_app.config["UPLOAD_FOLDER"]).resolve()
    filename = os.path.basename(candidate.resume_filename)
    if not filename or filename != candidate.resume_filename:
        raise FileNotFoundError("The candidate's saved resume could not be found.")
    resume_path = (upload_folder / filename).resolve()
    if resume_path.parent != upload_folder or not resume_path.is_file():
        raise FileNotFoundError("The candidate's saved resume could not be found.")

    with resume_path.open("rb") as resume_file:
        file_bytes = resume_file.read(MAX_UPLOAD_BYTES + 1)
    if len(file_bytes) > MAX_UPLOAD_BYTES:
        raise ValueError("The saved resume exceeds the 20 MB conversion limit.")

    original_name = candidate.resume_filename.split("_", 1)[-1]
    return original_name, file_bytes


def save_cifl_resume(candidate: Candidate, docx_bytes: bytes) -> str:
    """Store a generated CIFL profile in the upload folder and attach it to the candidate (replacing any
    earlier one). The caller commits."""
    upload_folder = Path(current_app.config["UPLOAD_FOLDER"])
    safe = re.sub(r"[^A-Za-z0-9_-]+", "_", candidate.full_name or "").strip("_")[:80] or "candidate"
    stored = f"{uuid.uuid4().hex}_{safe}-CIFL-profile.docx"
    (upload_folder / stored).write_bytes(docx_bytes)
    old = candidate.cifl_resume_filename
    candidate.cifl_resume_filename, candidate.cifl_resume_at = stored, utcnow()
    if old and os.path.basename(old) == old:
        try:
            (upload_folder / old).unlink()
        except OSError:
            pass
    return stored
