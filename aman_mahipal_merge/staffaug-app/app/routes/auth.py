from urllib.parse import urlparse

from flask import Blueprint, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required, login_user, logout_user

from ..extensions import db
from ..models import User, utcnow
from ..utils import audit, validate_password

bp = Blueprint("auth", __name__)


@bp.route("/login", methods=["GET", "POST"])
def login():
    if current_user.is_authenticated:
        if current_user.role == "manager":
            return redirect(url_for("manager.feedback"))
        return redirect(url_for("main.dashboard"))
    if request.method == "POST":
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")
        user = User.query.filter(db.func.lower(User.username) == username.lower()).first()
        if user and user.check_password(password):
            if not user.active:
                flash("Your account is deactivated. Contact the administrator.", "danger")
                return render_template("auth/login.html")
            login_user(user, remember=bool(request.form.get("remember")))
            user.last_login = utcnow()
            audit("login", f"{user.username} logged in")
            if user.role == "manager":
                return redirect(url_for("manager.feedback"))
            nxt = request.args.get("next")
            if not nxt or urlparse(nxt).netloc or not nxt.startswith("/"):
                nxt = url_for("main.dashboard")
            return redirect(nxt)
        flash("Invalid username or password.", "danger")
    return render_template("auth/login.html")


@bp.route("/logout", methods=["POST"])
@login_required
def logout():
    audit("logout", f"{current_user.username} logged out")
    logout_user()
    flash("You have been logged out.", "info")
    return redirect(url_for("auth.login"))


@bp.route("/account/password", methods=["GET", "POST"])
@login_required
def change_password():
    if request.method == "POST":
        current = request.form.get("current_password", "")
        new = request.form.get("new_password", "")
        confirm = request.form.get("confirm_password", "")
        if not current_user.check_password(current):
            flash("Current password is incorrect.", "danger")
        elif new != confirm:
            flash("New passwords do not match.", "danger")
        elif err := validate_password(new):
            flash(err, "danger")
        else:
            current_user.set_password(new)
            audit("password_change", f"{current_user.username} changed password")
            flash("Password updated.", "success")
            return redirect(url_for("main.dashboard"))
    return render_template("auth/change_password.html")
