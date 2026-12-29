"""Eventra – Smart College Event Management System Flask application."""

from __future__ import annotations

import hmac
import os
import re
import secrets
from datetime import timedelta
from functools import wraps
from typing import Any, Callable

from flask import (
    Flask,
    abort,
    flash,
    g,
    redirect,
    render_template,
    request,
    session,
    url_for,
)
from werkzeug.security import check_password_hash, generate_password_hash

from database import (
    BASE_DIR,
    compute_effective_event_status,
    get_db_connection,
    get_db_path,
    init_db,
    sync_past_events_status,
    transaction,
)

USERNAME_RE = re.compile(r"^[A-Za-z0-9_.-]{3,50}$")
ALLOWED_ROLES = ("organizer", "student")


def _resolve_secret_key() -> str:
    """Resolve Flask secret key from environment or persist a local dev key outside Git."""
    env_key = os.environ.get("FLASK_SECRET_KEY") or os.environ.get("SECRET_KEY")
    if env_key:
        return env_key

    secret_file = os.path.join(BASE_DIR, ".secret_key")
    if os.path.exists(secret_file):
        with open(secret_file, "r", encoding="utf-8") as handle:
            existing = handle.read().strip()
            if existing:
                return existing

    generated = secrets.token_hex(32)
    with open(secret_file, "w", encoding="utf-8") as handle:
        handle.write(generated)
    return generated


def get_csrf_token() -> str:
    """Return the active session CSRF token, creating one if absent."""
    token = session.get("_csrf_token")
    if not token:
        token = secrets.token_hex(32)
        session["_csrf_token"] = token
    return token


def _organizer_exists(db_path: str) -> bool:
    """Return True if at least one organizer account has been configured."""
    conn = get_db_connection(db_path)
    try:
        row = conn.execute(
            "SELECT COUNT(*) AS total FROM users WHERE role = 'organizer';"
        ).fetchone()
        return bool(row and row["total"] > 0)
    finally:
        conn.close()


def create_app(test_config: dict[str, Any] | None = None) -> Flask:
    """Create and configure the Eventra Flask application."""
    app = Flask(__name__)

    db_path = (
        test_config.get("DATABASE")
        if test_config and "DATABASE" in test_config
        else get_db_path()
    )
    app.config.update(
        DATABASE=db_path,
        SECRET_KEY=(
            test_config["SECRET_KEY"]
            if test_config and "SECRET_KEY" in test_config
            else _resolve_secret_key()
        ),
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        SESSION_COOKIE_SECURE=os.environ.get("FLASK_ENV") == "production",
        PERMANENT_SESSION_LIFETIME=timedelta(hours=2),
    )

    if test_config:
        app.config.update(test_config)

    init_db(app.config["DATABASE"])

    @app.context_processor
    def inject_template_helpers() -> dict[str, Any]:
        return {
            "csrf_token": get_csrf_token,
            "current_user": getattr(g, "current_user", None),
            "has_endpoint": lambda name: name in app.view_functions,
        }

    @app.before_request
    def load_authenticated_user_and_verify_csrf() -> None:
        g.current_user = None
        user_id = session.get("user_id")
        session_role = session.get("role")
        if user_id and session_role in ALLOWED_ROLES:
            conn = get_db_connection(app.config["DATABASE"])
            try:
                user = conn.execute(
                    """
                    SELECT id, username, role, full_name, is_active
                    FROM users
                    WHERE id = ? AND role = ? AND is_active = 1;
                    """,
                    (user_id, session_role),
                ).fetchone()
                if user:
                    g.current_user = dict(user)
                else:
                    session.clear()
            finally:
                conn.close()

        if request.method in ("POST", "PUT", "PATCH", "DELETE"):
            expected_token = session.get("_csrf_token", "")
            submitted_token = (
                request.form.get("csrf_token")
                or request.headers.get("X-CSRF-Token")
                or ""
            )
            if not expected_token or not hmac.compare_digest(
                expected_token, submitted_token
            ):
                abort(403)

    @app.after_request
    def apply_security_headers(response):
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
        response.headers.setdefault(
            "Referrer-Policy", "strict-origin-when-cross-origin"
        )
        if getattr(g, "current_user", None) is not None:
            response.headers["Cache-Control"] = (
                "no-store, no-cache, must-revalidate, private"
            )
            response.headers["Pragma"] = "no-cache"
        return response

    def login_required(view: Callable[..., Any]) -> Callable[..., Any]:
        @wraps(view)
        def wrapped(*args: Any, **kwargs: Any) -> Any:
            if g.current_user is None:
                flash("Please log in to access that page.", "warning")
                return redirect(url_for("login"))
            return view(*args, **kwargs)

        return wrapped

    def role_required(required_role: str) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
        def decorator(view: Callable[..., Any]) -> Callable[..., Any]:
            @wraps(view)
            def wrapped(*args: Any, **kwargs: Any) -> Any:
                if g.current_user is None:
                    flash("Please log in to access that page.", "warning")
                    return redirect(url_for("login"))
                if g.current_user["role"] != required_role:
                    abort(403)
                return view(*args, **kwargs)

            return wrapped

        return decorator

    @app.errorhandler(403)
    def handle_forbidden(_error: Any):
        return (
            render_template(
                "error.html",
                status_code=403,
                error_title="Access Denied",
                error_message="You do not have permission to perform this action or view this page.",
            ),
            403,
        )

    @app.errorhandler(404)
    def handle_not_found(_error: Any):
        return (
            render_template(
                "error.html",
                status_code=404,
                error_title="Page Not Found",
                error_message="The page or record you requested could not be found.",
            ),
            404,
        )

    @app.errorhandler(500)
    def handle_server_error(_error: Any):
        return (
            render_template(
                "error.html",
                status_code=500,
                error_title="Something Went Wrong",
                error_message="An unexpected error occurred. Please try again.",
            ),
            500,
        )

    @app.route("/")
    def index():
        if not _organizer_exists(app.config["DATABASE"]):
            return redirect(url_for("setup"))
        if g.current_user:
            if g.current_user["role"] == "organizer":
                return redirect(url_for("organizer_dashboard"))
            if "student_dashboard" in app.view_functions:
                return redirect(url_for("student_dashboard"))
        return redirect(url_for("login"))

    @app.route("/setup", methods=["GET", "POST"])
    def setup():
        if _organizer_exists(app.config["DATABASE"]):
            return (
                render_template(
                    "error.html",
                    status_code=403,
                    error_title="Setup Unavailable",
                    error_message="An organizer account already exists. Initial setup has been permanently disabled.",
                ),
                403,
            )

        form_data = {"full_name": "", "username": ""}
        errors: list[str] = []

        if request.method == "POST":
            full_name = request.form.get("full_name", "").strip()
            username = request.form.get("username", "").strip()
            password = request.form.get("password", "")
            confirm_password = request.form.get("confirm_password", "")
            form_data = {"full_name": full_name, "username": username}

            if len(full_name) < 2 or len(full_name) > 100:
                errors.append("Full name must be between 2 and 100 characters.")
            if not USERNAME_RE.match(username):
                errors.append(
                    "Username must be 3–50 characters and contain only letters, numbers, dots, underscores, or hyphens."
                )
            if len(password) < 8 or len(password) > 128:
                errors.append("Password must be between 8 and 128 characters.")
            if password != confirm_password:
                errors.append("Passwords do not match.")

            if not errors:
                password_hash = generate_password_hash(password)
                with transaction(app.config["DATABASE"]) as conn:
                    existing = conn.execute(
                        "SELECT COUNT(*) AS total FROM users WHERE role = 'organizer';"
                    ).fetchone()
                    if existing and existing["total"] > 0:
                        abort(403)
                    conn.execute(
                        """
                        INSERT INTO users (username, password_hash, role, full_name, is_active)
                        VALUES (?, ?, 'organizer', ?, 1);
                        """,
                        (username, password_hash, full_name),
                    )
                flash(
                    "Organizer account created successfully. Please log in to continue.",
                    "success",
                )
                return redirect(url_for("login"))

        return render_template("setup.html", errors=errors, form_data=form_data)

    @app.route("/login", methods=["GET", "POST"])
    def login():
        if not _organizer_exists(app.config["DATABASE"]):
            return redirect(url_for("setup"))

        if g.current_user:
            if g.current_user["role"] == "organizer":
                return redirect(url_for("organizer_dashboard"))
            if "student_dashboard" in app.view_functions:
                return redirect(url_for("student_dashboard"))

        form_data = {"username": "", "role": "organizer"}
        errors: list[str] = []

        if request.method == "POST":
            username = request.form.get("username", "").strip()
            password = request.form.get("password", "")
            role = request.form.get("role", "").strip()
            form_data = {"username": username, "role": role or "organizer"}

            if not username:
                errors.append("Username is required.")
            if not password:
                errors.append("Password is required.")
            if role not in ALLOWED_ROLES:
                errors.append("Please select a valid role (Organizer or Student).")

            if not errors:
                conn = get_db_connection(app.config["DATABASE"])
                try:
                    user = conn.execute(
                        """
                        SELECT id, username, password_hash, role, full_name, is_active
                        FROM users
                        WHERE username = ? AND role = ?;
                        """,
                        (username, role),
                    ).fetchone()
                finally:
                    conn.close()

                if (
                    user is None
                    or user["is_active"] != 1
                    or not check_password_hash(user["password_hash"], password)
                ):
                    errors.append("Invalid username, password, or selected role.")
                else:
                    session.clear()
                    session["_csrf_token"] = secrets.token_hex(32)
                    session.permanent = True
                    session["user_id"] = user["id"]
                    session["username"] = user["username"]
                    session["role"] = user["role"]
                    session["full_name"] = user["full_name"]
                    flash("Logged in successfully.", "success")
                    if user["role"] == "organizer":
                        return redirect(url_for("organizer_dashboard"))
                    if "student_dashboard" in app.view_functions:
                        return redirect(url_for("student_dashboard"))
                    return redirect(url_for("index"))

        return render_template("login.html", errors=errors, form_data=form_data)

    @app.route("/logout", methods=["POST"])
    def logout():
        session.clear()
        flash("You have been logged out securely.", "info")
        return redirect(url_for("login"))

    @app.route("/organizer/dashboard")
    @role_required("organizer")
    def organizer_dashboard():
        with transaction(app.config["DATABASE"]) as conn:
            sync_past_events_status(conn)
            total_students = conn.execute(
                "SELECT COUNT(*) AS total FROM students WHERE is_active = 1;"
            ).fetchone()["total"]
            total_events = conn.execute(
                "SELECT COUNT(*) AS total FROM events;"
            ).fetchone()["total"]
            upcoming_events_count = conn.execute(
                "SELECT COUNT(*) AS total FROM events WHERE status = 'Upcoming';"
            ).fetchone()["total"]
            total_registrations = conn.execute(
                "SELECT COUNT(*) AS total FROM registrations WHERE status = 'Registered';"
            ).fetchone()["total"]

            recent_events = conn.execute(
                """
                SELECT e.id, e.title, e.category, e.venue, e.event_date, e.start_time,
                       e.max_participants, e.status,
                       COALESCE(SUM(CASE WHEN r.status = 'Registered' THEN 1 ELSE 0 END), 0) AS registered_count
                FROM events e
                LEFT JOIN registrations r ON r.event_id = e.id
                GROUP BY e.id
                ORDER BY e.event_date ASC, e.start_time ASC
                LIMIT 6;
                """
            ).fetchall()

        formatted_events = []
        for ev in recent_events:
            item = dict(ev)
            item["status"] = compute_effective_event_status(
                item["event_date"], item["status"]
            )
            formatted_events.append(item)

        return render_template(
            "organizer_dashboard.html",
            active_nav="dashboard",
            stats={
                "total_students": total_students,
                "total_events": total_events,
                "upcoming_events": upcoming_events_count,
                "total_registrations": total_registrations,
            },
            events=formatted_events,
        )

    return app


app = create_app()

if __name__ == "__main__":
    app.run(debug=os.environ.get("FLASK_DEBUG") == "1")
