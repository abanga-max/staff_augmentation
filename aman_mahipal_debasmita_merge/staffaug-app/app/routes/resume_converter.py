import io
import logging
import re
from pathlib import Path

from flask import Blueprint, current_app, flash, redirect, render_template, request, send_file, url_for
from flask_login import login_required
from werkzeug.utils import secure_filename

from ..extensions import db
from ..models import Candidate
from ..utils import audit
from ..services.cifl_resume_converter import (
    MAX_UPLOAD_BYTES,
    SUPPORTED_EXTENSIONS,
    ExtractError,
    convert_resume_bytes,
    read_candidate_resume,
    save_cifl_resume,
)

bp = Blueprint("resume_converter", __name__, url_prefix="/resume-converter")
logger = logging.getLogger(__name__)
DOCX_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"


@bp.route("/", methods=["GET", "POST"])
@login_required
def index():
    candidate_id = request.args.get("candidate_id", type=int) if request.method == "GET" else request.form.get(
        "candidate_id", type=int
    )
    converter_url = url_for("resume_converter.index", candidate_id=candidate_id) if candidate_id else \
        url_for("resume_converter.index")
    candidate = None
    if request.method == "GET":
        if candidate_id:
            candidate = db.get_or_404(Candidate, candidate_id)
        resume_name = candidate.resume_filename.split("_", 1)[-1] if candidate and candidate.resume_filename else None
        return render_template(
            "resume_converter.html",
            max_upload_mb=MAX_UPLOAD_BYTES // (1024 * 1024),
            candidate=candidate,
            resume_name=resume_name,
        )

    if request.form.get("confirm_external_processing") != "yes":
        flash("Confirm that the resume text may be sent to OpenAI before converting.", "warning")
        return redirect(converter_url)

    upload = request.files.get("resume")
    filename = upload.filename if upload else ""
    if candidate_id:
        try:
            filename, file_bytes = read_candidate_resume(candidate_id)
        except (FileNotFoundError, ValueError) as error:
            flash(str(error), "danger")
            return redirect(url_for("resume_converter.index", candidate_id=candidate_id))
    elif not upload or not upload.filename:
        flash("Choose a PDF or DOCX resume to convert.", "warning")
        return redirect(converter_url)
    else:
        file_bytes = upload.stream.read(MAX_UPLOAD_BYTES + 1)

    extension = Path(filename).suffix.lower()
    if extension not in SUPPORTED_EXTENSIONS:
        flash("Only PDF and DOCX resumes are supported.", "danger")
        return redirect(converter_url)

    if len(file_bytes) > MAX_UPLOAD_BYTES:
        flash(f"The uploaded file exceeds the {MAX_UPLOAD_BYTES // (1024 * 1024)} MB limit.", "danger")
        return redirect(converter_url)

    api_key = current_app.config.get("RESUME_CONVERTER_API_KEY")
    if not api_key:
        flash("Resume Converter is not configured. Set OPENAI_API_KEY in the app's .env file.", "danger")
        return redirect(converter_url)

    try:
        docx_bytes = convert_resume_bytes(filename, file_bytes, api_key)
    except (ExtractError, ValueError) as error:
        flash(str(error), "danger")
        return redirect(converter_url)
    except Exception:
        logger.exception("CIFL resume conversion failed")
        flash("Conversion failed. Check the application logs and try again.", "danger")
        return redirect(converter_url)

    if candidate_id and request.form.get("save_to_profile"):
        candidate = db.get_or_404(Candidate, candidate_id)
        save_cifl_resume(candidate, docx_bytes)
        audit("cifl_resume_saved", f"CIFL resume saved to candidate #{candidate.id} {candidate.full_name}",
              commit=False)
        db.session.commit()
        flash(f"CIFL resume created and saved to {candidate.full_name}'s profile.", "success")
        return redirect(url_for("candidates.detail", cand_id=candidate.id) + "#cifl-resume")

    stem = secure_filename(Path(filename).stem) or "resume"
    output_name = re.sub(r"[^A-Za-z0-9_-]+", "_", stem).strip("_") or "resume"
    return send_file(
        io.BytesIO(docx_bytes),
        mimetype=DOCX_MIME,
        as_attachment=True,
        download_name=f"{output_name}-CIFL-profile.docx",
    )
