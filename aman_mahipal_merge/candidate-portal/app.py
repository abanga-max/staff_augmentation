import hashlib, os, re, secrets, smtplib, ssl, uuid
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from functools import wraps
from pathlib import Path
from dotenv import load_dotenv
from flask import Flask, abort, flash, redirect, render_template, request, send_file, session, url_for
from werkzeug.security import check_password_hash, generate_password_hash
from werkzeug.utils import secure_filename
from database import get_db_connection, initialize_schema
import staffaug_link

ROOT = Path(__file__).resolve().parent
load_dotenv(ROOT / ".env")
UPLOAD_DIR = ROOT / "private_uploads" / "resumes"
ALLOWED = {".pdf", ".doc", ".docx"}
app = Flask(__name__, template_folder="templates", static_folder="static")
app.secret_key = os.getenv("SECRET_KEY")
if not app.secret_key:
    raise RuntimeError("SECRET_KEY is missing. Add it to your .env file.")
app.config["MAX_CONTENT_LENGTH"] = 8 * 1024 * 1024
app.config["SESSION_COOKIE_HTTPONLY"] = True
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
initialize_schema()

def login_required(fn):
    @wraps(fn)
    def wrapped(*args, **kwargs):
        if "candidate_id" not in session:
            flash("Please log in to continue.")
            return redirect(url_for("login"))
        return fn(*args, **kwargs)
    return wrapped

def store_resume(upload):
    ext = Path(secure_filename(upload.filename)).suffix.lower()
    if ext not in ALLOWED:
        raise ValueError("Resume must be a PDF, DOC, or DOCX file.")
    UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    name = uuid.uuid4().hex + ext
    upload.save(UPLOAD_DIR / name)
    return name

def split_skills(value):
    return [x.strip() for x in re.split(r"[,;|\n]+", value or "") if x.strip()]


DEFAULT_PERSONAL_EMAIL_DOMAINS = {
    "gmail.com", "googlemail.com", "yahoo.com", "yahoo.co.in",
    "outlook.com", "hotmail.com", "live.com", "icloud.com", "me.com",
    "proton.me", "protonmail.com", "pm.me", "aol.com", "rediffmail.com",
    "mail.com", "gmx.com", "yandex.com",
}


def configured_internal_email_domains():
    return {
        item.strip().casefold().lstrip("@").rstrip(".")
        for item in os.getenv("INTERNAL_EMAIL_DOMAINS", "cryptoinfoline.com,vcloudify.com").split(",")
        if item.strip()
    }


def configured_personal_email_domains():
    return DEFAULT_PERSONAL_EMAIL_DOMAINS | {
        item.strip().casefold().lstrip("@").rstrip(".")
        for item in os.getenv("PERSONAL_EMAIL_DOMAINS", "").split(",")
        if item.strip()
    }


def validate_account_email(email, account_type):
    if email.count("@") != 1:
        return False, "Enter a valid email address."
    domain = email.rsplit("@", 1)[1].strip().casefold().rstrip(".")
    if "." not in domain:
        return False, "Enter a valid email address."

    internal_domains = configured_internal_email_domains()
    is_internal_email = any(
        domain == allowed or domain.endswith("." + allowed)
        for allowed in internal_domains
    )
    if account_type == "Internal":
        if not internal_domains:
            return False, "Internal login is not configured yet. The administrator must add CIFL's official email domain to INTERNAL_EMAIL_DOMAINS in .env."
        if not is_internal_email:
            return False, "This address is not on CIFL's official domain. Choose External for a personal email address."
        return True, ""

    if is_internal_email:
        return False, "This is a CIFL official address. Choose Internal login."
    personal_domains = configured_personal_email_domains()
    if domain not in personal_domains:
        return False, "External login requires a personal email provider address. Ask the portal administrator to allow your provider if needed."
    return True, ""

@app.route("/")
def home():
    if session.get("candidate_id"):
        return redirect(url_for("dashboard"))
    return render_template("home.html", active_page="home")

@app.route("/register", methods=["GET", "POST"])
def register():
    if session.get("candidate_id"):
        return redirect(url_for("dashboard"))
    if request.method == "POST":
        name=request.form.get("full_name", "").strip(); email=request.form.get("email", "").strip().lower()
        phone=request.form.get("phone", "").strip(); password=request.form.get("password", "")
        account_type=request.form.get("account_type", "").strip().title()
        resume=request.files.get("resume"); saved=None; db=get_db_connection()
        try:
            if not all([name,email,phone,password]) or "@" not in email:
                flash("Enter your name, a valid email, phone, and password."); return redirect(url_for("register"))
            if account_type not in {"Internal", "External"}:
                flash("Choose Internal or External account type."); return redirect(url_for("register"))
            email_ok, email_error = validate_account_email(email, account_type)
            if not email_ok:
                flash(email_error); return redirect(url_for("register"))
            if len(password)<8 or password != request.form.get("confirm_password", ""):
                flash("Passwords must match and contain at least 8 characters."); return redirect(url_for("register"))
            if not resume or not resume.filename:
                flash("Please upload a resume to register."); return redirect(url_for("register"))
            if db.execute("SELECT id FROM candidates WHERE lower(trim(email))=?",(email,)).fetchone():
                flash("This email is already registered. Please log in."); return redirect(url_for("login"))
            saved=store_resume(resume); hashed=generate_password_hash(password)
            cur=db.execute("INSERT INTO candidates(full_name,email,phone,password,password_hash,resume_filename,account_type,work_status) VALUES(?,?,?,?,?,?,?,?)",(name,email,phone,hashed,hashed,saved,account_type,"Not Set"))
            db.commit(); session.clear(); session["candidate_id"]=cur.lastrowid; session["candidate_name"]=name
            flash("Account created. Add your skills and experience to complete your profile.")
            return redirect(url_for("profile"))
        except ValueError as e:
            if saved: (UPLOAD_DIR/saved).unlink(missing_ok=True)
            flash(str(e)); return redirect(url_for("register"))
        except Exception:
            db.rollback()
            if saved: (UPLOAD_DIR/saved).unlink(missing_ok=True)
            app.logger.exception("Registration failed")
            flash("Registration failed. Please contact the portal administrator.")
            return redirect(url_for("register"))
        finally: db.close()
    return render_template("register.html", active_page="register")

@app.route("/login", methods=["GET", "POST"])
def login():
    if session.get("candidate_id"): return redirect(url_for("dashboard"))
    if request.method == "POST":
        email=request.form.get("email", "").strip().lower(); password=request.form.get("password", "")
        account_type=request.form.get("account_type", "").strip().title()
        if account_type not in {"Internal", "External"}:
            flash("Choose Internal or External login."); return redirect(url_for("login"))
        email_ok, email_error = validate_account_email(email, account_type)
        if not email_ok:
            flash(email_error); return redirect(url_for("login"))
        db=get_db_connection()
        try:
            row=db.execute("SELECT id,full_name,password_hash,password,account_type FROM candidates WHERE lower(trim(email))=?",(email,)).fetchone()
            hashed=(row["password_hash"] or row["password"]) if row else None
            if row and hashed and check_password_hash(hashed,password):
                stored_type=row["account_type"]
                if stored_type in {"Internal", "External"} and stored_type != account_type:
                    flash(f"This account is registered for {stored_type} login. Select {stored_type} and try again."); return redirect(url_for("login"))
                if stored_type not in {"Internal", "External"}:
                    db.execute("UPDATE candidates SET account_type=? WHERE id=?",(account_type,row["id"]))
                    db.commit()
                session.clear(); session["candidate_id"]=row["id"]; session["candidate_name"]=row["full_name"]
                return redirect(url_for("dashboard"))
            flash("Invalid email or password."); return redirect(url_for("login"))
        except Exception:
            app.logger.exception("Login failed"); flash("Login failed. Check the application database.")
            return redirect(url_for("login"))
        finally: db.close()
    return render_template(
        "login.html",
        active_page="login",
        internal_email_domains=sorted(configured_internal_email_domains()),
        personal_email_domains=sorted(configured_personal_email_domains()),
    )

def send_reset_email(recipient, reset_url):
    host = os.getenv("SMTP_HOST")
    port = int(os.getenv("SMTP_PORT", "587"))
    user = os.getenv("SMTP_USER")
    password = os.getenv("SMTP_PASSWORD")
    sender = os.getenv("MAIL_FROM") or user
    if not host or not sender or not user or not password:
        raise RuntimeError("SMTP settings are incomplete; configure SMTP_HOST, SMTP_USER, SMTP_PASSWORD, and MAIL_FROM.")
    message = EmailMessage()
    message["Subject"] = "Reset your CIFL CareerPilot password"
    message["From"] = sender
    message["To"] = recipient
    message.set_content(
        "We received a request to reset your CIFL CareerPilot password.\n\n"
        f"Use this one-time link within 30 minutes: {reset_url}\n\n"
        "If you did not request this, you can ignore this email."
    )
    use_tls = os.getenv("SMTP_USE_TLS", "true").strip().lower() not in {"0", "false", "no"}
    with smtplib.SMTP(host, port, timeout=15) as smtp:
        if use_tls:
            smtp.starttls(context=ssl.create_default_context())
        smtp.login(user, password)
        smtp.send_message(message)


@app.route("/forgot-password", methods=["GET", "POST"])
def forgot_password():
    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        db = get_db_connection()
        token_hash = None
        try:
            candidate = db.execute(
                "SELECT id,email FROM candidates WHERE lower(trim(email))=?", (email,)
            ).fetchone()
            if candidate:
                token = secrets.token_urlsafe(32)
                token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
                expires = (datetime.now(timezone.utc) + timedelta(minutes=30)).isoformat(timespec="seconds")
                db.execute("DELETE FROM password_reset_tokens WHERE candidate_id=?", (candidate["id"],))
                db.execute(
                    "INSERT INTO password_reset_tokens(candidate_id,token_hash,expires_at) VALUES(?,?,?)",
                    (candidate["id"], token_hash, expires),
                )
                db.commit()
                base_url = os.getenv("PUBLIC_BASE_URL", request.url_root).rstrip("/")
                reset_url = f"{base_url}{url_for('reset_password', token=token)}"
                try:
                    send_reset_email(candidate["email"], reset_url)
                except Exception:
                    app.logger.exception("Password reset email could not be sent")
                    db.execute("DELETE FROM password_reset_tokens WHERE token_hash=?", (token_hash,))
                    db.commit()
            flash("If an account uses that email and email delivery is configured, a reset link will arrive shortly.")
            return redirect(url_for("forgot_password"))
        except Exception:
            db.rollback()
            app.logger.exception("Password reset request failed")
            flash("We could not process the request. Please try again later.")
            return redirect(url_for("forgot_password"))
        finally:
            db.close()
    return render_template("forgot_password.html", active_page="login")


@app.route("/reset-password/<token>", methods=["GET", "POST"])
def reset_password(token):
    token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    db = get_db_connection()
    try:
        reset = db.execute(
            "SELECT id,candidate_id FROM password_reset_tokens WHERE token_hash=? AND used_at IS NULL AND expires_at>?",
            (token_hash, now),
        ).fetchone()
        if not reset:
            return render_template("reset_password.html", token="", valid=False), 400
        if request.method == "POST":
            password = request.form.get("password", "")
            confirmation = request.form.get("confirm_password", "")
            if len(password) < 8:
                flash("Password must contain at least 8 characters.")
                return render_template("reset_password.html", token=token, valid=True)
            if password != confirmation:
                flash("The passwords do not match.")
                return render_template("reset_password.html", token=token, valid=True)
            hashed = generate_password_hash(password)
            columns = {row[1] for row in db.execute("PRAGMA table_info(candidates)")}
            if "password" in columns:
                db.execute("UPDATE candidates SET password_hash=?,password=? WHERE id=?", (hashed, hashed, reset["candidate_id"]))
            else:
                db.execute("UPDATE candidates SET password_hash=? WHERE id=?", (hashed, reset["candidate_id"]))
            db.execute("UPDATE password_reset_tokens SET used_at=? WHERE id=?", (now, reset["id"]))
            db.execute("DELETE FROM password_reset_tokens WHERE candidate_id=? AND id<>?", (reset["candidate_id"], reset["id"]))
            db.commit()
            flash("Your password was reset. Please sign in with your new password.")
            return redirect(url_for("login"))
        return render_template("reset_password.html", token=token, valid=True)
    finally:
        db.close()


@app.route("/dashboard")
@login_required
def dashboard(): return render_template("dashboard.html", active_page="dashboard")

@app.route("/profile", methods=["GET", "POST"])
@login_required
def profile():
    db=get_db_connection(); cid=session["candidate_id"]
    try:
        if request.method == "POST":
            name=request.form.get("full_name", "").strip(); phone=request.form.get("phone", "").strip()
            if not name or not phone:
                flash("Name and phone are required."); return redirect(url_for("profile"))
            row=db.execute("SELECT resume_filename FROM candidates WHERE id=?",(cid,)).fetchone()
            if not row: session.clear(); return redirect(url_for("login"))
            saved=row["resume_filename"]; upload=request.files.get("resume")
            if upload and upload.filename:
                new=store_resume(upload)
                if saved: (UPLOAD_DIR/saved).unlink(missing_ok=True)
                saved=new
            db.execute("UPDATE candidates SET full_name=?,phone=?,skills=?,experience=?,resume_filename=? WHERE id=?",(name,phone,request.form.get("skills", "").strip(),request.form.get("experience", "").strip(),saved,cid))
            db.commit(); session["candidate_name"]=name; flash("Profile updated."); return redirect(url_for("profile"))
        row=db.execute("SELECT id,full_name,email,phone,skills,experience,resume_filename,account_type,work_status FROM candidates WHERE id=?",(cid,)).fetchone()
        if not row: session.clear(); return redirect(url_for("login"))
        return render_template("profile.html",candidate=row,active_page="profile")
    except ValueError as e:
        flash(str(e)); return redirect(url_for("profile"))
    except Exception:
        db.rollback(); app.logger.exception("Profile update failed"); flash("Profile could not be saved."); return redirect(url_for("profile"))
    finally: db.close()

@app.route("/resume")
@login_required
def resume_download():
    db=get_db_connection()
    try:
        row=db.execute("SELECT resume_filename FROM candidates WHERE id=?",(session["candidate_id"],)).fetchone()
        if not row or not row["resume_filename"] or not (UPLOAD_DIR/row["resume_filename"]).is_file():
            flash("No resume found. Please upload one in your profile."); return redirect(url_for("profile"))
        path=UPLOAD_DIR/row["resume_filename"]
        return send_file(path,as_attachment=True,download_name="my-resume"+path.suffix)
    finally: db.close()

@app.route("/opportunities")
@login_required
def opportunities():
    db=get_db_connection()
    try:
        if staffaug_link.enabled():
            email=_my_email(db)
            try:
                jobs=staffaug_link.jobs()
                applied={a["job_id"] for a in staffaug_link.applications(email) if a["status"]!="Withdrawn"}
            except staffaug_link.LinkError as e:
                flash(str(e)); jobs, applied = [], set()
            return render_template("opportunities.html",jobs=jobs,applied=applied,active_page="opportunities")
        jobs=db.execute("SELECT * FROM jobs WHERE status='Open' ORDER BY created_at DESC,id DESC").fetchall()
        applied={r[0] for r in db.execute("SELECT job_id FROM applications WHERE candidate_id=?",(session["candidate_id"],))}
        return render_template("opportunities.html",jobs=jobs,applied=applied,active_page="opportunities")
    finally: db.close()

@app.route("/apply/<int:job_id>",methods=["POST"])
@login_required
def apply_for_job(job_id):
    db=get_db_connection()
    try:
        if staffaug_link.enabled():
            me=db.execute("SELECT full_name,email,phone,skills,experience,resume_filename,account_type FROM candidates WHERE id=?",(session["candidate_id"],)).fetchone()
            if not me: session.clear(); return redirect(url_for("login"))
            resume=(UPLOAD_DIR/me["resume_filename"]) if me["resume_filename"] else None
            try:
                staffaug_link.apply(job_id,me,str(resume) if resume else None)
            except staffaug_link.LinkError as e:
                flash(str(e)); return redirect(url_for("opportunities"))
            flash("Your application has been sent to the recruitment team."); return redirect(url_for("applications"))
        if not db.execute("SELECT id FROM jobs WHERE id=? AND status='Open'",(job_id,)).fetchone(): abort(404)
        db.execute("INSERT OR IGNORE INTO applications(candidate_id,job_id) VALUES(?,?)",(session["candidate_id"],job_id))
        db.commit(); flash("Your application has been recorded."); return redirect(url_for("applications"))
    finally: db.close()

@app.route("/matching")
@login_required
def matching():
    db=get_db_connection()
    try:
        row=db.execute("SELECT skills FROM candidates WHERE id=?",(session["candidate_id"],)).fetchone()
        mine={s.casefold() for s in split_skills(row["skills"] if row else "")}
        if staffaug_link.enabled():
            try: jobs=staffaug_link.jobs()
            except staffaug_link.LinkError as e: flash(str(e)); jobs=[]
        else:
            jobs=db.execute("SELECT * FROM jobs WHERE status='Open'").fetchall()
        results=[]
        for job in jobs:
            req=split_skills(job["skills"]); matched=[s for s in req if s.casefold() in mine]
            results.append({"job":job,"requirements":req,"matched":matched,"score":round(100*len(matched)/len(req)) if req else 0})
        results.sort(key=lambda r:r["score"],reverse=True)
        return render_template("matching.html",results=results,has_skills=bool(mine),active_page="matching")
    finally: db.close()

@app.route("/applications")
@login_required
def applications():
    db=get_db_connection()
    try:
        if staffaug_link.enabled():
            try: rows=staffaug_link.applications(_my_email(db))
            except staffaug_link.LinkError as e: flash(str(e)); rows=[]
            return render_template("applications.html",applications=rows,active_page="applications")
        rows=db.execute("SELECT a.id,a.status,a.created_at,j.title,j.department,j.location FROM applications a JOIN jobs j ON j.id=a.job_id WHERE a.candidate_id=? ORDER BY a.created_at DESC,a.id DESC",(session["candidate_id"],)).fetchall()
        return render_template("applications.html",applications=rows,active_page="applications")
    finally: db.close()

@app.route("/applications/<int:application_id>/withdraw", methods=["POST"])
@login_required
def withdraw_application(application_id):
    db=get_db_connection()
    try:
        if staffaug_link.enabled():
            try:
                staffaug_link.withdraw(_my_email(db),application_id); flash("Your application was withdrawn.")
            except staffaug_link.LinkError as e:
                flash(str(e))
            return redirect(url_for("applications"))
        application=db.execute(
            "SELECT status FROM applications WHERE id=? AND candidate_id=?",
            (application_id,session["candidate_id"]),
        ).fetchone()
        if not application:
            flash("Application not found.")
        elif application["status"] == "Withdrawn":
            flash("This application has already been withdrawn.")
        else:
            db.execute(
                "UPDATE applications SET status='Withdrawn',updated_at=CURRENT_TIMESTAMP WHERE id=? AND candidate_id=?",
                (application_id,session["candidate_id"]),
            )
            db.commit()
            flash("Your application was withdrawn.")
        return redirect(url_for("applications"))
    finally:
        db.close()

def _my_email(db):
    row=db.execute("SELECT email FROM candidates WHERE id=?",(session["candidate_id"],)).fetchone()
    if not row: abort(401)
    return row["email"]

@app.route("/logout")
def logout():
    session.clear(); flash("You have logged out."); return redirect(url_for("login"))

@app.errorhandler(413)
def too_large(_error):
    flash("Resume files must be 8 MB or smaller."); return redirect(request.referrer or url_for("register"))

if __name__ == "__main__": app.run(debug=True,host="127.0.0.1",port=int(os.getenv("PORT","5001")))
