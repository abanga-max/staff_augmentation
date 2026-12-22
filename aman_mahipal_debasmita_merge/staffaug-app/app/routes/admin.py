import json

from flask import Blueprint, current_app, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required

from ..extensions import db
from ..models import AppSetting, AuditLog, SourceConfig, User
from ..services import ai
from ..services.ai_providers import PROVIDERS, ProviderError, env_key, list_models, recommended_models
from ..services.sources import REGISTRY
from ..utils import admin_required, audit, clean, validate_password

bp = Blueprint("admin", __name__, url_prefix="/admin")


@bp.before_request
@login_required
@admin_required
def _guard():
    """Every /admin route is admin-only."""


# ---------------- Users ----------------
@bp.route("/users")
def users():
    role = request.args.get("role", "")
    q = User.query
    if role in User.ROLES:
        q = q.filter_by(role=role)
    return render_template("admin/users.html", users=q.order_by(User.created_at.desc()).all(), role=role)


@bp.route("/users/new", methods=["GET", "POST"])
def user_new():
    form = request.form
    if request.method == "POST":
        username = clean(form.get("username"), 64)
        email = clean(form.get("email"), 120).lower()
        full_name = clean(form.get("full_name"), 120)
        role = form.get("role", "ta")
        password = form.get("password", "")
        error = None
        if not (username and email and full_name):
            error = "Username, email and full name are required."
        elif role not in User.ROLES:
            error = "Invalid role."
        elif User.query.filter(db.func.lower(User.username) == username.lower()).first():
            error = "Username already exists."
        elif User.query.filter(db.func.lower(User.email) == email).first():
            error = "Email already exists."
        else:
            error = validate_password(password)
        if error:
            flash(error, "danger")
        else:
            user = User(username=username, email=email, full_name=full_name, role=role,
                        created_by_id=current_user.id)
            user.set_password(password)
            db.session.add(user)
            audit("user_create", f"Created {role} account '{username}'")
            flash(f"{User.ROLES[role]} account '{username}' created.", "success")
            return redirect(url_for("admin.users"))
    return render_template("admin/user_form.html", user=None, form=form)


@bp.route("/users/<int:user_id>/edit", methods=["GET", "POST"])
def user_edit(user_id):
    user = db.get_or_404(User, user_id)
    form = request.form
    if request.method == "POST":
        email = clean(form.get("email"), 120).lower()
        full_name = clean(form.get("full_name"), 120)
        role = form.get("role", user.role)
        active = bool(form.get("active"))
        password = form.get("password", "")
        error = None
        if not (email and full_name):
            error = "Email and full name are required."
        elif role not in User.ROLES:
            error = "Invalid role."
        elif User.query.filter(db.func.lower(User.email) == email, User.id != user.id).first():
            error = "Email already used by another account."
        elif user.id == current_user.id and (role != "admin" or not active):
            error = "You cannot remove your own admin role or deactivate yourself."
        elif password:
            error = validate_password(password)
        if error:
            flash(error, "danger")
        else:
            user.email, user.full_name, user.role, user.active = email, full_name, role, active
            changes = f"Updated '{user.username}' (role={role}, active={active})"
            if password:
                user.set_password(password)
                changes += ", password reset"
            audit("user_update", changes)
            flash("Account updated.", "success")
            return redirect(url_for("admin.users"))
    return render_template("admin/user_form.html", user=user, form=form)


@bp.route("/users/<int:user_id>/toggle", methods=["POST"])
def user_toggle(user_id):
    user = db.get_or_404(User, user_id)
    if user.id == current_user.id:
        flash("You cannot deactivate yourself.", "danger")
    else:
        user.active = not user.active
        audit("user_toggle", f"{'Activated' if user.active else 'Deactivated'} '{user.username}'")
        flash(f"'{user.username}' {'activated' if user.active else 'deactivated'}.", "success")
    return redirect(url_for("admin.users"))


@bp.route("/users/<int:user_id>/delete", methods=["POST"])
def user_delete(user_id):
    user = db.get_or_404(User, user_id)
    if user.id == current_user.id:
        flash("You cannot delete your own account.", "danger")
        return redirect(url_for("admin.users"))
    if user.is_admin and User.query.filter_by(role="admin", active=True).count() <= 1:
        flash("Cannot delete the last active admin.", "danger")
        return redirect(url_for("admin.users"))
    # Keep records they created; just detach the user.
    for model in ("Candidate", "JobDescription"):
        from .. import models
        getattr(models, model).query.filter_by(created_by_id=user.id).update({"created_by_id": None})
    User.query.filter_by(created_by_id=user.id).update({"created_by_id": None})
    AuditLog.query.filter_by(user_id=user.id).update({"user_id": None})
    from ..models import SearchRun
    SearchRun.query.filter_by(user_id=user.id).update({"user_id": None})
    username = user.username
    db.session.delete(user)
    audit("user_delete", f"Deleted account '{username}'")
    flash(f"Account '{username}' deleted.", "success")
    return redirect(url_for("admin.users"))


# ---------------- Candidate sources ----------------
@bp.route("/sources", methods=["GET", "POST"])
def sources():
    configs = {c.key: c for c in SourceConfig.query.all()}
    if request.method == "POST":
        key = request.form.get("key")
        cfg = configs.get(key)
        connector = REGISTRY.get(key)
        if not cfg or not connector:
            flash("Unknown source.", "danger")
            return redirect(url_for("admin.sources"))
        cfg.enabled = bool(request.form.get("enabled"))
        new_key = request.form.get("api_key", "").strip()
        if request.form.get("clear_key"):
            cfg.api_key = None
        elif new_key:
            cfg.api_key = new_key
        settings_raw = request.form.get("settings", "").strip()
        if settings_raw:
            try:
                cfg.settings = json.dumps(json.loads(settings_raw))
            except ValueError:
                flash("Settings must be valid JSON.", "danger")
                return redirect(url_for("admin.sources"))
        else:
            cfg.settings = None
        if cfg.enabled and connector.requires_api_key and not cfg.api_key:
            flash(f"{connector.name} is enabled but has no API key; it will be skipped until one is added.", "warning")
        audit("source_update", f"{connector.name}: enabled={cfg.enabled}, key_set={bool(cfg.api_key)}")
        flash(f"{connector.name} settings saved.", "success")
        return redirect(url_for("admin.sources") + f"#src-{key}")
    groups = {}
    for c in REGISTRY.values():
        groups.setdefault(c.category, []).append(c)
    return render_template("admin/sources.html", groups=groups, configs=configs)


# ---------------- AI matching ----------------
def _model_options(provider, current):
    """Models for the picker: the list loaded from the provider's API, else suggestions."""
    try:
        cached = json.loads(AppSetting.get(f"ai_models_{provider}", "[]"))
    except ValueError:
        cached = []
    if provider == "anthropic" and not cached:
        cached = [[k, v] for k, v in ai.MODEL_CHOICES.items()]
    if not cached:
        cached = [[m, m] for m in PROVIDERS[provider].get("suggested", [])]
    if current and current not in [m[0] for m in cached]:
        cached.insert(0, [current, current])
    return cached


def _save_provider_fields(provider, f):
    if f.get("clear_key"):
        AppSetting.put(f"ai_key_{provider}", None)
        if provider == "anthropic":
            AppSetting.put("ai_api_key", None)
    elif f.get("api_key", "").strip():
        AppSetting.put(f"ai_key_{provider}", f["api_key"].strip())
    if "base_url" in f:
        url = f.get("base_url", "").strip().rstrip("/")
        AppSetting.put(f"ai_base_url_{provider}", url if url.startswith(("http://", "https://")) else None)


@bp.route("/ai", methods=["GET", "POST"])
def ai_settings():
    active = ai.get_settings()
    provider = request.values.get("provider") or active.provider
    if provider not in PROVIDERS:
        provider = active.provider
    back = url_for("admin.ai_settings", provider=provider)

    if request.method == "POST":
        f = request.form
        action = f.get("action", "save")
        _save_provider_fields(provider, f)

        if action == "load_models":
            sp = ai.get_settings(provider)
            try:
                models = list_models(provider, sp.api_key or env_key(provider), sp.base_url)
            except ProviderError as e:
                flash(f"Could not load models: {e}", "danger")
                return redirect(back)
            AppSetting.put(f"ai_models_{provider}", json.dumps(models))
            audit("ai_models_loaded", f"{PROVIDERS[provider]['name']}: {len(models)} models")
            flash(f"Loaded {len(models)} models from {PROVIDERS[provider]['name']}. Pick one and click Save."
                  if models else "The key works, but no chat models were returned for it.",
                  "success" if models else "warning")
            return redirect(back)

        if action == "auto_pick":
            sp = ai.get_settings(provider)
            if not sp.has_credentials:
                flash("Add an API key first.", "danger")
                return redirect(back)
            try:
                models = list_models(provider, sp.api_key or env_key(provider), sp.base_url)
            except ProviderError as e:
                flash(f"Could not load models: {e}", "danger")
                return redirect(back)
            AppSetting.put(f"ai_models_{provider}", json.dumps(models))
            tried = []
            for model in recommended_models(provider, models):
                sp.model = model
                try:
                    ai.test_connection(sp)
                except ai.AIError as e:
                    tried.append(f"{model}: {str(e)[:120]}")
                    continue
                AppSetting.put(f"ai_model_{provider}", model)
                audit("ai_model_autopick", f"{PROVIDERS[provider]['name']}: {model}")
                flash(f"{model} works with your key and is now selected. Click Save to use it.", "success")
                return redirect(back)
            flash("None of the recommended models worked with this key. " + " | ".join(tried[:3]), "danger")
            return redirect(back)

        if action == "test":
            sp = ai.get_settings(provider)
            if not sp.has_credentials:
                flash("Add an API key first.", "danger")
            elif not sp.model:
                flash("Choose a model first (click Load models).", "danger")
            else:
                try:
                    ai.test_connection(sp)
                    flash(f"Connected to {sp.provider_name} using {sp.model}.", "success")
                except ai.AIError as e:
                    flash(f"Connection failed: {e}", "danger")
            return redirect(back)

        # Save
        model = f.get("model_custom", "").strip() or f.get("model", "").strip()
        if model:
            AppSetting.put(f"ai_model_{provider}", model[:120])
        if f.get("make_active"):
            AppSetting.put("ai_provider", provider)
        AppSetting.put("ai_enabled", "1" if f.get("enabled") else "0")
        AppSetting.put("ai_parse_resumes", "1" if f.get("parse_resumes") else "0")
        AppSetting.put("ai_parse_scanned", "1" if f.get("parse_resumes") and f.get("parse_scanned") else "0")
        if f.get("effort") in ai.EFFORT_CHOICES:
            AppSetting.put("ai_effort", f["effort"])
        for key in ("top_n", "batch_size", "resume_chars"):
            if f.get(key, "").strip().isdigit():
                AppSetting.put(f"ai_{key}", f[key].strip())
        s = ai.get_settings()
        audit("ai_settings_update", f"enabled={s.enabled} provider={s.provider} model={s.model} "
                                    f"top_n={s.top_n} key_saved={bool(s.api_key)}")
        sp = ai.get_settings(provider)
        if sp.has_credentials and sp.model and not current_app.testing:
            # Check the chosen model really works now, instead of failing later on the JD page.
            try:
                ai.test_connection(sp)
                flash(f"AI settings saved. {sp.provider_name} with {sp.model} is working.", "success")
            except ai.AIError as e:
                flash(f"Settings saved, but {sp.model} didn't work: {e} "
                      f"Click 'Auto-pick a working model' or choose another model.", "danger")
        else:
            flash("AI settings saved.", "success")
        if s.enabled and not s.has_credentials:
            flash(f"AI is enabled but {s.provider_name} has no API key yet.", "warning")
        elif s.enabled and not s.model:
            flash("AI is enabled but no model is selected yet.", "warning")
        return redirect(back)

    sp = ai.get_settings(provider)
    status = {}
    for key in PROVIDERS:
        ps = ai.get_settings(key)
        status[key] = {"key": ps.has_credentials, "model": ps.model}
    return render_template("admin/ai.html", s=active, sp=sp, provider=provider, info=PROVIDERS[provider],
                           providers=PROVIDERS, status=status, models=_model_options(provider, sp.model),
                           efforts=ai.EFFORT_CHOICES)


# ---------------- Candidate email templates ----------------
@bp.route("/email-templates")
def email_templates():
    from ..services import email_templates as et
    stages = [{"stage": stage, "slug": slug, "label": label, "source": et.get_source(stage),
               "customised": et.is_customised(stage)} for stage, (slug, label) in et.STATUS_TEMPLATES.items()]
    selected = request.args.get("t") or stages[0]["slug"]
    current = next((s for s in stages if s["slug"] == selected), stages[0])
    preview, error = None, None
    try:
        preview = et.render_source(current["source"], et.SAMPLE_CONTEXT)
    except Exception as exc:  # a stored template that no longer renders
        error = str(exc)
    return render_template("admin/email_templates.html", stages=stages, current=current, preview=preview,
                           error=error, placeholders=et.PLACEHOLDERS, sample=et.SAMPLE_CONTEXT)


@bp.route("/email-templates/<slug>", methods=["POST"])
def email_template_save(slug):
    from ..services import email_templates as et
    stage = next((s for s, (sl, _) in et.STATUS_TEMPLATES.items() if sl == slug), None)
    if not stage:
        return redirect(url_for("admin.email_templates"))
    if request.form.get("action") == "reset":
        et.reset(stage)
        audit("email_template_reset", f"{stage} email reset to default")
        flash(f"The {stage} email is back to the default text.", "success")
        return redirect(url_for("admin.email_templates", t=slug))
    source = (request.form.get("source") or "")[:20000]
    problem = et.validate(source)
    if problem:
        flash(f"Not saved. {problem}", "danger")
        stages = [{"stage": s, "slug": sl, "label": lb, "source": source if sl == slug else et.get_source(s),
                   "customised": et.is_customised(s)} for s, (sl, lb) in et.STATUS_TEMPLATES.items()]
        current = next(s for s in stages if s["slug"] == slug)
        return render_template("admin/email_templates.html", stages=stages, current=current, preview=None,
                               error=problem, placeholders=et.PLACEHOLDERS, sample=et.SAMPLE_CONTEXT), 400
    et.save(stage, source)
    audit("email_template_save", f"{stage} email template updated")
    flash(f"{stage} email saved. It's used the next time a candidate is moved to {stage}.", "success")
    return redirect(url_for("admin.email_templates", t=slug))


# ---------------- Audit log ----------------
@bp.route("/audit")
def audit_log():
    page = request.args.get("page", 1, type=int)
    logs = AuditLog.query.order_by(AuditLog.created_at.desc()).paginate(page=page, per_page=50)
    return render_template("admin/audit.html", logs=logs)
