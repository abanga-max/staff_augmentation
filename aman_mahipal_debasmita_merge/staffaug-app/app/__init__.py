import os
import secrets

import click
from flask import Flask, abort, render_template, request
from flask_login import current_user

from config import Config

from .extensions import csrf, db, login_manager


def create_app(config_class=Config):
    app = Flask(__name__, instance_path=os.path.join(os.path.dirname(os.path.dirname(__file__)), "instance"))
    app.config.from_object(config_class)
    os.makedirs(app.config["UPLOAD_FOLDER"], exist_ok=True)

    db.init_app(app)
    login_manager.init_app(app)
    csrf.init_app(app)

    from .routes.admin import bp as admin_bp
    from .routes.applications import bp as applications_bp
    from .routes.auth import bp as auth_bp
    from .routes.candidates import bp as candidates_bp
    from .routes.careers import bp as careers_bp
    from .routes.jobs import bp as jobs_bp
    from .routes.manager import bp as manager_bp
    from .routes.main import bp as main_bp
    from .routes.resume_converter import bp as resume_converter_bp

    for bp in (auth_bp, main_bp, admin_bp, candidates_bp, jobs_bp, careers_bp, manager_bp, resume_converter_bp,
               applications_bp):
        app.register_blueprint(bp)

    @app.before_request
    def restrict_manager_access():
        if not current_user.is_authenticated or current_user.role != "manager":
            return
        allowed = {"static", "auth.change_password", "auth.logout", "manager.feedback"}
        if request.endpoint in allowed:
            return
        if request.endpoint == "interviews.report" and request.method == "GET":
            return
        abort(403)

    with app.app_context():
        from . import models  # noqa: F401  (register tables)
        from .services.sources import sync_source_configs

        db.create_all()
        _add_missing_columns()
        sync_source_configs()
        from .services.candidate_classification import reclassify_existing_candidates

        reclassify_existing_candidates()
        _ensure_first_admin(app)

    @app.context_processor
    def inject_brand():
        return {"app_name": app.config["APP_NAME"], "app_tagline": app.config["APP_TAGLINE"],
                "new_applications": _new_applications}

    @app.errorhandler(403)
    def forbidden(_e):
        return render_template("errors/error.html", code=403, message="You don't have access to this page."), 403

    @app.errorhandler(404)
    def not_found(_e):
        return render_template("errors/error.html", code=404, message="Page not found."), 404

    @app.errorhandler(413)
    def too_large(_e):
        return render_template("errors/error.html", code=413, message="Upload too large (max 100 MB per upload)."), 413

    @app.cli.command("create-admin")
    @click.option("--username", prompt=True)
    @click.option("--email", prompt=True)
    @click.option("--full-name", prompt=True)
    @click.password_option()
    def create_admin(username, email, full_name, password):
        """Create an additional administrator account."""
        from .models import User

        user = User(username=username, email=email, full_name=full_name, role="admin")
        user.set_password(password)
        db.session.add(user)
        db.session.commit()
        click.echo(f"Admin '{username}' created.")

    # AI screening interviews (Aman): sidebar link, JD panel, builder, reports.
    import interview_plugin
    interview_plugin.register(app)

    # Candidate portal (Debasmita): jobs, applying and application status for candidate-portal/.
    import portal_bridge
    portal_bridge.register(app)

    return app


def _add_missing_columns():
    """Lightweight auto-migration: add new nullable columns to existing tables (no data loss).
    For bigger schema changes adopt Flask-Migrate (Alembic)."""
    from sqlalchemy import inspect, text

    insp = inspect(db.engine)
    for table in db.metadata.sorted_tables:
        if not insp.has_table(table.name):
            continue
        existing = {c["name"] for c in insp.get_columns(table.name)}
        for col in table.columns:
            if col.name not in existing and col.nullable and not col.primary_key:
                ddl = col.type.compile(dialect=db.engine.dialect)
                with db.engine.begin() as conn:
                    conn.execute(text(f'ALTER TABLE "{table.name}" ADD COLUMN "{col.name}" {ddl}'))


def _new_applications():
    """Applications still waiting for review (sidebar badge). Called from the template only when shown."""
    from .models import MatchResult

    return MatchResult.query.filter(MatchResult.applied_at.isnot(None), MatchResult.stage == "Applied").count()


def _ensure_first_admin(app):
    from .models import User

    if User.query.first():
        return
    password = app.config.get("ADMIN_PASSWORD") or secrets.token_urlsafe(10)
    admin = User(
        username=app.config["ADMIN_USERNAME"],
        email=app.config["ADMIN_EMAIL"],
        full_name="System Administrator",
        role="admin",
    )
    admin.set_password(password)
    db.session.add(admin)
    db.session.commit()
    msg = f"Initial admin created -> username: {admin.username}"
    if not app.config.get("ADMIN_PASSWORD"):
        msg += f"  password: {password}  (change it after first login)"
    print("=" * 70 + "\n" + msg + "\n" + "=" * 70, flush=True)
