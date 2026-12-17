from functools import wraps

from flask import abort, current_app, request, url_for
from flask_login import current_user

from .extensions import db
from .models import AuditLog


def admin_required(view):
    @wraps(view)
    def wrapper(*args, **kwargs):
        if not current_user.is_authenticated:
            from .extensions import login_manager
            return login_manager.unauthorized()
        if not current_user.is_admin:
            abort(403)
        return view(*args, **kwargs)
    return wrapper


def audit(action, details="", commit=True):
    entry = AuditLog(
        user_id=current_user.id if current_user.is_authenticated else None,
        action=action,
        details=details[:2000] if details else "",
        ip_address=request.remote_addr if request else None,
    )
    db.session.add(entry)
    if commit:
        db.session.commit()


def to_float(value):
    try:
        return float(value) if value not in (None, "") else None
    except (TypeError, ValueError):
        return None


def clean(value, max_len=None):
    value = (value or "").strip()
    return value[:max_len] if max_len else value


def validate_password(password):
    if len(password or "") < 8:
        return "Password must be at least 8 characters."
    if password.isdigit() or password.isalpha():
        return "Password must contain both letters and numbers."
    return None


def public_url(endpoint, **values):
    """Absolute URL for links shared outside the app (uses PUBLIC_BASE_URL when set)."""
    base = current_app.config.get("PUBLIC_BASE_URL")
    if base:
        return base + url_for(endpoint, **values)
    return url_for(endpoint, _external=True, **values)


def is_local_url(url):
    return any(h in url for h in ("://localhost", "://127.0.0.1", "://[::1]", "://0.0.0.0"))
