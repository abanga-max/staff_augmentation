import csv
import io
import os
import re
import uuid
import zipfile
from concurrent.futures import ThreadPoolExecutor

from flask import (Blueprint, Response, abort, current_app, flash, redirect, render_template, request,
                   send_from_directory, url_for)
from flask_login import current_user, login_required
from werkzeug.utils import secure_filename

from ..extensions import db
from ..models import Candidate, MatchResult
from ..services.candidate_classification import classify_candidate, is_internal_email
from ..services import ai
from ..services.resume_intake import read_resume
from ..services.resume_parser import SUPPORTED_EXT, extract_text
from ..services.search import upsert_candidate
from ..services.skills import normalize_list
from ..services.sources import IMPORT_SOURCES, REGISTRY, source_label
from ..utils import admin_required, audit, clean, to_float

bp = Blueprint("candidates", __name__, url_prefix="/candidates")

FORM_FIELDS = {  # field -> max length (None = text)
    "full_name": 150, "email": 150, "phone": 40, "location": 150, "current_title": 150, "current_company": 150,
    "education": 250, "notice_period": 50, "current_ctc": 50, "expected_ctc": 50, "linkedin_url": 300,
    "profile_url": 300, "summary": None,
}
CSV_COLUMNS = ["full_name", "email", "phone", "location", "current_title", "current_company",
               "total_experience", "skills", "education", "notice_period", "current_ctc", "expected_ctc",
               "linkedin_url", "summary"]


@bp.before_request
@login_required
def _guard():
    pass


ACCEPT = ",".join("." + e for e in sorted(SUPPORTED_EXT))  # for <input accept="...">
FORMATS_LABEL = "PDF, Word (DOCX/DOC), ODT, RTF, TXT, HTML or an image (JPG/PNG)"
_TOKEN_RE = re.compile(r"[0-9a-f]{32}_[\w.\-]{1,200}")
ZIP_MAX_FILES, ZIP_MAX_FILE_BYTES, ZIP_MAX_TOTAL_BYTES = 300, 15 * 1024 * 1024, 300 * 1024 * 1024


def _allowed(filename):
    return "." in filename and filename.rsplit(".", 1)[1].lower() in SUPPORTED_EXT


def _store_bytes(filename, data):
    stored = f"{uuid.uuid4().hex}_{secure_filename(filename) or 'resume'}"
    with open(os.path.join(current_app.config["UPLOAD_FOLDER"], stored), "wb") as f:
        f.write(data)
    return stored


def _store_upload(file):
    """Save an uploaded resume file; returns the stored filename (or None if no file)."""
    if not file or not file.filename:
        return None
    if not _allowed(file.filename):
        raise ValueError(f"'{file.filename}' isn't a supported resume type. Use {FORMATS_LABEL}.")
    stored = f"{uuid.uuid4().hex}_{secure_filename(file.filename) or 'resume'}"
    file.save(os.path.join(current_app.config["UPLOAD_FOLDER"], stored))
    return stored


def _stored_path(stored):
    return os.path.join(current_app.config["UPLOAD_FOLDER"], stored)


def _save_resume(file):
    """Save + read a resume. Returns (stored_filename, text, fields, notes) or (None, None, {}, [])."""
    stored = _store_upload(file)
    if not stored:
        return None, None, {}, []
    text, fields, notes = read_resume(_stored_path(stored))
    return stored, text, fields, notes


def _find_duplicate(fields, exclude_id=None):
    q = Candidate.query
    if exclude_id:
        q = q.filter(Candidate.id != exclude_id)
    email = (fields.get("email") or "").strip().lower()
    if email:
        dup = q.filter(db.func.lower(Candidate.email) == email).first()
        if dup:
            return dup
    digits = re.sub(r"\D", "", fields.get("phone") or "")[-10:]
    if len(digits) == 10:
        for cand in q.filter(Candidate.phone.isnot(None)).all():
            if re.sub(r"\D", "", cand.phone)[-10:] == digits:
                return cand
    return None


def _source_choices():
    return IMPORT_SOURCES


@bp.route("/")
def list_candidates():
    q = Candidate.query
    term = request.args.get("q", "").strip()
    source = request.args.get("source", "")
    status = request.args.get("status", "")
    kind = request.args.get("kind", "")
    skill = request.args.get("skill", "").strip()
    min_exp = to_float(request.args.get("min_exp"))
    if term:
        like = f"%{term}%"
        q = q.filter(db.or_(Candidate.full_name.ilike(like), Candidate.email.ilike(like),
                            Candidate.current_title.ilike(like), Candidate.current_company.ilike(like),
                            Candidate.location.ilike(like), Candidate.skills.ilike(like)))
    if skill:
        for s in [x.strip() for x in skill.split(",") if x.strip()]:
            q = q.filter(Candidate.skills.ilike(f"%{s}%"))
    if source:
        q = q.filter_by(source=source)
    if status:
        q = q.filter_by(status=status)
    if kind == "internal":
        q = q.filter(Candidate.is_internal.is_(True))
    elif kind == "bench":
        q = q.filter(Candidate.is_internal.is_(True), Candidate.on_bench.is_(True))
    elif kind == "external":
        q = q.filter(Candidate.is_internal.isnot(True))
    if min_exp is not None:
        q = q.filter(Candidate.total_experience >= min_exp)
    page = request.args.get("page", 1, type=int)
    pagination = q.order_by(Candidate.created_at.desc()).paginate(page=page, per_page=25)
    sources = [s for (s,) in db.session.query(Candidate.source).distinct().all()]
    return render_template("candidates/list.html", pagination=pagination, args=request.args,
                           sources=sources, source_label=source_label, statuses=Candidate.STATUSES)


def _apply_form(cand, form):
    for f, length in FORM_FIELDS.items():
        setattr(cand, f, clean(form.get(f), length) or None)
    if cand.email:
        cand.email = cand.email.lower()
    cand.total_experience = to_float(form.get("total_experience"))
    cand.skills = ", ".join(normalize_list([s for s in form.get("skills", "").split(",") if s.strip()])) or None
    status = form.get("status", "New")
    cand.status = status if status in Candidate.STATUSES else "New"
    cand.is_internal = bool(form.get("is_internal"))
    classify_candidate(cand)  # company email domains are always internal
    cand.on_bench = bool(cand.is_internal and form.get("on_bench"))


def _merge_parsed(cand, parsed):
    """Fill the candidate's empty fields from resume data (never overwrites what a recruiter typed)."""
    for f, length in list(FORM_FIELDS.items()) + [("total_experience", None)]:
        val = parsed.get(f)
        if val in (None, "") or getattr(cand, f) not in (None, ""):
            continue
        if isinstance(val, str) and length:
            val = val[:length]
        setattr(cand, f, val)
    if cand.email:
        cand.email = cand.email.lower()
    if parsed.get("skills"):
        cand.skills = ", ".join(normalize_list(cand.skill_list + list(parsed["skills"])))


def _form_values(fields):
    """Resume fields -> values for the candidate form."""
    vals = {k: v for k, v in fields.items() if v not in (None, "", [])}
    if isinstance(vals.get("skills"), list):
        vals["skills"] = ", ".join(vals["skills"])
    if vals.get("total_experience") is not None:
        vals["total_experience"] = f"{vals['total_experience']:g}"
    return vals


def _render_form(cand, form, **extra):
    domains = current_app.config.get("INTERNAL_EMAIL_DOMAINS", ())
    return render_template("candidates/form.html", cand=cand, form=form, sources=_source_choices(),
                           statuses=Candidate.STATUSES, accept=ACCEPT, formats=FORMATS_LABEL,
                           ai_resume=_ai_resume_status(), internal_domains=domains,
                           email_is_internal=is_internal_email(cand.email) if cand else False, **extra)


def _ai_resume_status():
    s = ai.get_settings()
    return {"on": s.ready and s.parse_resumes, "scanned": s.ready and s.parse_resumes and s.parse_scanned,
            "provider": s.provider_name}


@bp.route("/from-resume", methods=["POST"])
def from_resume():
    """Step 1 of 'Create from resume': read the file and show the form filled in for review."""
    try:
        stored, text, fields, notes = _save_resume(request.files.get("resume"))
    except ValueError as e:
        flash(str(e), "danger")
        return redirect(url_for("candidates.new_candidate"))
    if not stored:
        flash("Choose a resume file first.", "warning")
        return redirect(url_for("candidates.new_candidate"))
    form = _form_values(fields)
    form["source"] = request.form.get("source", "internal")
    if not fields.get("full_name"):
        name = os.path.splitext(stored.split("_", 1)[1])[0].replace("_", " ").replace("-", " ").strip()
        form["full_name"] = re.sub(r"\b(resume|cv|updated|final|latest|new)\b", "", name, flags=re.I).strip().title()
        notes.append("Name not found in the resume, so the file name was used. Please check it.")
    found = sum(1 for k in list(FORM_FIELDS) + ["total_experience", "skills"] if form.get(k))
    return _render_form(None, form, resume_token=stored, resume_name=stored.split("_", 1)[1], notes=notes,
                        duplicate=_find_duplicate(fields), found=found)


@bp.route("/new", methods=["GET", "POST"])
def new_candidate():
    form = request.form
    if request.method == "POST":
        cand = Candidate(created_by_id=current_user.id)
        source = form.get("source", "internal")
        cand.source = source if source in IMPORT_SOURCES else "internal"
        _apply_form(cand, form)
        token = form.get("resume_token", "")
        stored = None
        if token:  # resume already uploaded and read in step 1 (from_resume)
            if _TOKEN_RE.fullmatch(token) and os.path.isfile(_stored_path(token)):
                stored = token
                cand.resume_filename, cand.resume_text = token, extract_text(_stored_path(token))
            else:
                flash("The uploaded resume couldn't be found; please upload it again.", "warning")
        if request.files.get("resume") and request.files["resume"].filename:
            try:
                stored, text, fields, notes = _save_resume(request.files.get("resume"))
            except ValueError as e:
                flash(str(e), "danger")
                return _render_form(None, form)
            cand.resume_filename, cand.resume_text = stored, text
            _merge_parsed(cand, fields)
            classify_candidate(cand)
            for n in notes:
                flash(n, "info")
        if not cand.full_name:
            flash("Full name is required (or upload a resume we can read the name from).", "danger")
            return _render_form(None, form, resume_token=token if stored == token else None,
                                resume_name=token.split("_", 1)[1] if stored == token else None)
        if cand.email and Candidate.query.filter(db.func.lower(Candidate.email) == cand.email).first():
            dup = Candidate.query.filter(db.func.lower(Candidate.email) == cand.email).first()
            flash(f"A candidate with this email already exists: {dup.full_name}.", "warning")
            return redirect(url_for("candidates.detail", cand_id=dup.id))
        db.session.add(cand)
        db.session.flush()
        audit("candidate_create", f"Added candidate #{cand.id} {cand.full_name}")
        flash("Candidate added." + (" The resume is attached." if stored else ""), "success")
        return redirect(url_for("candidates.detail", cand_id=cand.id))
    return _render_form(None, form)


@bp.route("/<int:cand_id>")
def detail(cand_id):
    cand = db.get_or_404(Candidate, cand_id)
    matches = MatchResult.query.filter_by(candidate_id=cand.id).order_by(MatchResult.score.desc()).all()
    from ..services.cifl_resume_converter import SUPPORTED_EXTENSIONS
    convertible = bool(cand.resume_filename and os.path.splitext(cand.resume_filename)[1].lower()
                       in SUPPORTED_EXTENSIONS)
    return render_template("candidates/detail.html", cand=cand, matches=matches, source_label=source_label,
                           statuses=Candidate.STATUSES, convertible=convertible,
                           converter_ready=bool(current_app.config.get("RESUME_CONVERTER_API_KEY")),
                           email_is_internal=is_internal_email(cand.email))


@bp.route("/<int:cand_id>/edit", methods=["GET", "POST"])
def edit(cand_id):
    cand = db.get_or_404(Candidate, cand_id)
    form = request.form
    if request.method == "POST":
        _apply_form(cand, form)
        if not cand.full_name:
            flash("Full name is required.", "danger")
            db.session.rollback()
            return redirect(url_for("candidates.edit", cand_id=cand_id))
        if cand.email and Candidate.query.filter(db.func.lower(Candidate.email) == cand.email,
                                                 Candidate.id != cand.id).first():
            db.session.rollback()
            flash("Another candidate already uses this email.", "danger")
            return redirect(url_for("candidates.edit", cand_id=cand_id))
        try:
            stored, text, fields, notes = _save_resume(request.files.get("resume"))
        except ValueError as e:
            db.session.rollback()
            flash(str(e), "danger")
            return redirect(url_for("candidates.edit", cand_id=cand_id))
        if stored:
            cand.resume_filename, cand.resume_text = stored, text
            _merge_parsed(cand, fields)
            classify_candidate(cand)
            flash("New resume attached; empty fields were filled from it.", "info")
            for n in notes:
                flash(n, "info")
        audit("candidate_update", f"Updated candidate #{cand.id} {cand.full_name}")
        flash("Candidate updated.", "success")
        return redirect(url_for("candidates.detail", cand_id=cand.id))
    return _render_form(cand, form)


@bp.route("/<int:cand_id>/status", methods=["POST"])
def set_status(cand_id):
    cand = db.get_or_404(Candidate, cand_id)
    status = request.form.get("status")
    if status in Candidate.STATUSES:
        cand.status = status
        audit("candidate_status", f"#{cand.id} {cand.full_name} -> {status}")
        flash("Status updated.", "success")
    return redirect(request.referrer or url_for("candidates.detail", cand_id=cand.id))


@bp.route("/<int:cand_id>/bench", methods=["POST"])
def set_bench(cand_id):
    """Put an internal employee on the bench (available to assign) or take them off it."""
    cand = db.get_or_404(Candidate, cand_id)
    if not cand.is_internal:
        flash("Only internal employees can be put on the bench.", "warning")
        return redirect(url_for("candidates.detail", cand_id=cand.id))
    cand.on_bench = request.form.get("on_bench") == "1"
    if cand.on_bench and cand.status == "Assigned":
        cand.status = "New"  # released from their assignment
    audit("candidate_bench", f"#{cand.id} {cand.full_name} {'on' if cand.on_bench else 'off'} bench")
    flash(f"{cand.full_name} is {'now on the bench and can be assigned to openings' if cand.on_bench else 'no longer on the bench'}.",
          "success")
    return redirect(request.referrer or url_for("candidates.detail", cand_id=cand.id))


@bp.route("/<int:cand_id>/delete", methods=["POST"])
@admin_required
def delete(cand_id):
    cand = db.get_or_404(Candidate, cand_id)
    for stored in (cand.resume_filename, cand.cifl_resume_filename):
        if not stored:
            continue
        try:
            os.remove(os.path.join(current_app.config["UPLOAD_FOLDER"], stored))
        except OSError:
            pass
    name = cand.full_name
    db.session.delete(cand)
    audit("candidate_delete", f"Deleted candidate #{cand_id} {name}")
    flash(f"Candidate '{name}' deleted.", "success")
    return redirect(url_for("candidates.list_candidates"))


@bp.route("/<int:cand_id>/resume")
def resume(cand_id):
    cand = db.get_or_404(Candidate, cand_id)
    if not cand.resume_filename:
        abort(404)
    download_name = cand.resume_filename.split("_", 1)[-1]
    return send_from_directory(current_app.config["UPLOAD_FOLDER"], cand.resume_filename,
                               as_attachment=True, download_name=download_name)


@bp.route("/<int:cand_id>/cifl-resume")
def cifl_resume(cand_id):
    """Download the CIFL-format profile saved for this candidate by Resume Converter."""
    cand = db.get_or_404(Candidate, cand_id)
    if not cand.cifl_resume_filename:
        abort(404)
    safe = re.sub(r"[^A-Za-z0-9_-]+", "_", cand.full_name).strip("_") or "candidate"
    return send_from_directory(current_app.config["UPLOAD_FOLDER"], cand.cifl_resume_filename,
                               as_attachment=True, download_name=f"{safe}-CIFL-profile.docx")


@bp.route("/bulk", methods=["GET", "POST"])
def bulk():
    if request.method == "POST":
        source = request.form.get("source", "internal")
        source = source if source in IMPORT_SOURCES else "internal"
        created = updated = skipped = 0
        problems = []

        csv_file = request.files.get("csv_file")
        if csv_file and csv_file.filename:
            try:
                content = csv_file.read().decode("utf-8-sig")
            except UnicodeDecodeError:
                content = None
                problems.append("CSV must be UTF-8 encoded (Excel: Save As > CSV UTF-8).")
            if content:
                reader = csv.DictReader(io.StringIO(content))
                for i, row in enumerate(reader, start=2):
                    row = {(k or "").strip().lower().replace(" ", "_"): (v or "").strip() for k, v in row.items()}
                    if not row.get("full_name"):
                        skipped += 1
                        problems.append(f"Row {i}: missing full_name, skipped.")
                        continue
                    data = {k: row.get(k) for k in CSV_COLUMNS}
                    data["total_experience"] = to_float(row.get("total_experience"))
                    data["skills"] = ", ".join(normalize_list(
                        [s for s in (row.get("skills") or "").replace(";", ",").split(",") if s.strip()]))
                    cand, is_new = upsert_candidate(data, source, current_user.id)
                    for extra in ("notice_period", "current_ctc", "expected_ctc"):
                        if row.get(extra) and not getattr(cand, extra):
                            setattr(cand, extra, row[extra][:50])
                    created += int(is_new)
                    updated += int(not is_new)

        # Resumes: single files and/or ZIP archives of resumes.
        uploads = []  # (original_name, stored_filename)
        for f in request.files.getlist("resumes"):
            if not f or not f.filename:
                continue
            if f.filename.lower().endswith(".zip"):
                got, errs = _unzip_resumes(f)
                uploads += got
                problems += errs
                continue
            try:
                uploads.append((f.filename, _store_upload(f)))
            except ValueError as e:
                problems.append(str(e))
                skipped += 1

        # Read resumes in parallel (AI reading is the slow part); database writes stay on this thread.
        settings = ai.get_settings()
        with ThreadPoolExecutor(max_workers=3) as pool:
            paths = [_stored_path(stored) for _, stored in uploads]  # resolved here: threads have no app context
            results = list(pool.map(lambda path: read_resume(path, settings), paths))
        for (original, stored), (text, fields, notes) in zip(uploads, results):
            data = dict(fields)
            data["skills"] = ", ".join(fields.get("skills", []))
            if not data.get("full_name"):
                data["full_name"] = os.path.splitext(os.path.basename(original))[0].replace("_", " ").replace("-", " ").title()
                problems.append(f"'{original}': name not found in the resume, used the file name.")
            for n in notes:
                if "AI (" not in n:  # skip the routine "read with AI" note in bulk
                    problems.append(f"'{original}': {n}")
            cand, is_new = upsert_candidate(data, source, current_user.id)
            if not cand.resume_filename or not is_new:
                cand.resume_filename, cand.resume_text = stored, text  # latest resume wins
            created += int(is_new)
            updated += int(not is_new)

        if created or updated:
            audit("candidate_bulk_import", f"source={source} created={created} updated={updated} skipped={skipped}",
                  commit=False)
        db.session.commit()
        flash(f"Import finished: {created} added, {updated} matched existing (filled missing fields), "
              f"{skipped} skipped.", "success" if (created or updated) else "warning")
        for p in problems[:15]:
            flash(p, "warning")
        if len(problems) > 15:
            flash(f"...and {len(problems) - 15} more notes.", "warning")
        return redirect(url_for("candidates.list_candidates", source=source))
    return render_template("candidates/bulk.html", sources=_source_choices(), columns=CSV_COLUMNS, accept=ACCEPT,
                           formats=FORMATS_LABEL, ai_resume=_ai_resume_status())


def _unzip_resumes(file):
    """Extract supported resume files from an uploaded ZIP safely (no paths, size and count limits)."""
    stored, errors, total = [], [], 0
    try:
        z = zipfile.ZipFile(file.stream)
    except zipfile.BadZipFile:
        return [], [f"'{file.filename}' is not a valid ZIP file."]
    with z:
        for info in z.infolist():
            name = os.path.basename(info.filename)
            if info.is_dir() or not name or name.startswith((".", "~$")) or "__MACOSX" in info.filename:
                continue
            if not _allowed(name):
                errors.append(f"'{name}' in {file.filename}: not a supported resume type, skipped.")
                continue
            if len(stored) >= ZIP_MAX_FILES:
                errors.append(f"{file.filename}: only the first {ZIP_MAX_FILES} resumes were imported.")
                break
            if info.file_size > ZIP_MAX_FILE_BYTES or total + info.file_size > ZIP_MAX_TOTAL_BYTES:
                errors.append(f"'{name}' in {file.filename}: too large, skipped.")
                continue
            data = z.read(info)[: ZIP_MAX_FILE_BYTES + 1]
            if len(data) > ZIP_MAX_FILE_BYTES:
                errors.append(f"'{name}' in {file.filename}: too large, skipped.")
                continue
            total += len(data)
            stored.append((name, _store_bytes(name, data)))
    return stored, errors


@bp.route("/template.csv")
def csv_template():
    sample = ["Priya Sharma", "priya@example.com", "+91 98765 43210", "Bengaluru", "Senior Python Developer",
              "Acme Tech", "6", "Python; Django; AWS; PostgreSQL", "B.Tech CSE", "30 days", "18 LPA", "24 LPA",
              "https://www.linkedin.com/in/example", "Backend developer with fintech experience"]
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(CSV_COLUMNS)
    w.writerow(sample)
    return Response(buf.getvalue(), mimetype="text/csv",
                    headers={"Content-Disposition": "attachment; filename=candidate_import_template.csv"})


@bp.route("/export.csv")
def export_csv():
    buf = io.StringIO()
    w = csv.writer(buf)
    cols = ["id", "source", "is_internal", "on_bench", "status"] + CSV_COLUMNS + ["profile_url", "created_at"]
    w.writerow(cols)
    for c in Candidate.query.order_by(Candidate.id).all():
        w.writerow([getattr(c, col) if getattr(c, col) is not None else "" for col in cols])
    audit("candidate_export", "Exported all candidates to CSV")
    return Response(buf.getvalue(), mimetype="text/csv",
                    headers={"Content-Disposition": "attachment; filename=candidates.csv"})


__all__ = ["bp", "REGISTRY"]
