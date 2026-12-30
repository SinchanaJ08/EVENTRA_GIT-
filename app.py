"""Eventra – Smart College Event Management System Flask application."""

from __future__ import annotations

import csv
import hashlib
import hmac
import io
import json
import os
import secrets
from datetime import date, timedelta
from functools import wraps
from typing import Any, Callable

from flask import (
    Flask,
    Response,
    abort,
    flash,
    g,
    redirect,
    render_template,
    request,
    session,
    url_for,
)
from werkzeug.middleware.proxy_fix import ProxyFix
from werkzeug.security import check_password_hash, generate_password_hash

from database import (
    BASE_DIR,
    DB_INTEGRITY_ERRORS,
    compute_effective_event_status,
    get_db_connection,
    get_db_path,
    has_event_started,
    init_db,
    insert_returning_id,
    local_timestamp,
    lock_event_for_registration,
    sync_past_events_status,
    transaction,
)
from validators import (
    ALLOWED_ROLES,
    ALLOWED_YEARS,
    EVENT_CATEGORIES,
    MAX_EVENT_IMAGE_BYTES,
    inspect_uploaded_image,
    parse_iso_date,
    validate_cover_image_url,
    validate_event_fields,
    validate_password,
    validate_student_fields,
    validate_username,
)


COVER_BY_CATEGORY = {
    "Technical": "images/covers/technical.jpg",
    "Cultural": "images/covers/cultural.jpg",
    "Sports": "images/covers/sports.jpg",
    "Workshop": "images/covers/workshop.jpg",
    "Other": "images/covers/other.jpg",
}

CATEGORY_DETAILS: dict[str, dict[str, Any]] = {
    "Technical": {
        "tagline": "Hackathons, Coding Marathons & AI Summits",
        "description": "Competitive coding contests, robotics showcases, open-source sprints, and flagship campus tech symposiums.",
        "highlights": ["Hackathons", "AI & Robotics", "Code Contests"],
        "icon": "code",
    },
    "Cultural": {
        "tagline": "Music Nights, Dance Crews & Fine Arts",
        "description": "Annual cultural fests, live stage concerts, theatre performances, photography expos, and literary evenings.",
        "highlights": ["Stage Fest", "Live Music", "Dance & Arts"],
        "icon": "sparkles",
    },
    "Sports": {
        "tagline": "Inter-College Cups, Athletics & Esports",
        "description": "Campus cricket leagues, football knockouts, badminton opens, track meets, and collegiate gaming arenas.",
        "highlights": ["Cricket & Football", "Badminton", "Esports"],
        "icon": "trophy",
    },
    "Workshop": {
        "tagline": "Hands-On Labs, Security & Bootcamps",
        "description": "Practical mentor-led studio sessions on Linux, cybersecurity, cloud engineering, and UI/UX prototyping.",
        "highlights": ["Cybersecurity", "Cloud & Dev", "Design Labs"],
        "icon": "wrench",
    },
    "Other": {
        "tagline": "Keynote Talks, Club Drives & Community",
        "description": "Guest alumni panels, club orientations, entrepreneurship firesides, and campus community initiatives.",
        "highlights": ["Guest Talks", "Campus Clubs", "Community"],
        "icon": "compass",
    },
}


def cover_for_category(category: str) -> str:
    """Return relative static image path for an event category cover."""
    return COVER_BY_CATEGORY.get(category, "images/covers/other.jpg")


def event_cover_src(event: Any) -> str:
    """Resolve the active cover URL (uploaded image, custom URL, or category fallback)."""
    if isinstance(event, str):
        return url_for("static", filename=cover_for_category(event), v="2.8")
    cover_hash = event.get("cover_hash") if hasattr(event, "get") else None
    event_id = event.get("id") if hasattr(event, "get") else None
    if cover_hash and event_id:
        return url_for("event_cover_media", event_id=event_id, v=cover_hash)
    cover_url = event.get("cover_image_url") if hasattr(event, "get") else ""
    if cover_url:
        return cover_url
    category = event.get("category", "Other") if hasattr(event, "get") else "Other"
    return url_for("static", filename=cover_for_category(category), v="2.8")


def gallery_for_event(event: Any) -> list[dict[str, str]]:
    """Return ordered cover + venue gallery slides for an event detail carousel."""
    if isinstance(event, str):
        category = event
        primary = url_for("static", filename=cover_for_category(category), v="2.8")
        has_custom = False
    else:
        category = event.get("category", "Other") if hasattr(event, "get") else "Other"
        primary = event_cover_src(event)
        has_custom = bool(
            (event.get("cover_hash") if hasattr(event, "get") else "")
            or (event.get("cover_image_url") if hasattr(event, "get") else "")
        )
    slides = [
        {
            "src": primary,
            "label": "Event Cover" if has_custom else f"{category} Highlight",
        },
        {
            "src": url_for("static", filename="images/covers/stage-wide.jpg", v="2.8"),
            "label": "Main Stage & Seating",
        },
        {
            "src": url_for("static", filename="images/covers/campus-night.jpg", v="2.8"),
            "label": "Campus Venue & Pavilion",
        },
    ]
    return slides


def _extract_event_cover_submission() -> tuple[list[str], str, bytes | None, str, str, str]:
    """Validate optional uploaded cover file, external URL, or remove flag.

    Returns (errors, cover_url, blob_bytes, blob_mime, blob_hash, blob_action)
    where blob_action is 'set', 'clear', or 'keep'.
    """
    errors: list[str] = []
    cover_url = request.form.get("cover_url", "").strip()
    remove_cover = request.form.get("remove_cover") == "1"
    cover_file = request.files.get("cover_file")

    has_file = bool(cover_file and getattr(cover_file, "filename", "").strip())
    if has_file and cover_file is not None:
        raw_bytes = cover_file.read(MAX_EVENT_IMAGE_BYTES + 1)
        if len(raw_bytes) > MAX_EVENT_IMAGE_BYTES:
            errors.append(
                "Uploaded image is too large. Please keep cover images under 2 MB."
            )
            return errors, cover_url, None, "", "", "keep"
        mime, img_err = inspect_uploaded_image(raw_bytes)
        if img_err or mime is None:
            errors.append(img_err or "Unsupported image format.")
            return errors, cover_url, None, "", "", "keep"
        digest = hashlib.sha256(raw_bytes).hexdigest()[:12]
        return errors, "", raw_bytes, mime, digest, "set"

    if remove_cover:
        return errors, "", None, "", "", "clear"

    if cover_url:
        url_err = validate_cover_image_url(cover_url)
        if url_err:
            errors.append(url_err)
            return errors, cover_url, None, "", "", "keep"
        return errors, cover_url, None, "", "", "clear"

    return errors, "", None, "", "", "keep"


def _load_notifications(conn: Any, user: dict[str, Any]) -> list[dict[str, str]]:
    """Build real, strictly database-backed notifications for the signed-in user."""
    items: list[dict[str, str]] = []
    today_str = date.today().isoformat()
    if user["role"] == "organizer":
        rows = conn.execute(
            """
            SELECT e.id, e.title, e.event_date, e.start_time, e.status,
                   COUNT(CASE WHEN r.status = 'Registered' AND ea.id IS NULL THEN 1 END) AS pending_att
            FROM events e
            LEFT JOIN registrations r ON r.event_id = e.id
            LEFT JOIN event_attendance ea ON ea.registration_id = r.id
            WHERE e.status != 'Cancelled'
            GROUP BY e.id
            ORDER BY e.event_date ASC, e.start_time ASC
            LIMIT 12;
            """
        ).fetchall()
        for row in rows:
            if row["pending_att"] > 0 and has_event_started(row["event_date"], row["start_time"]):
                items.append(
                    {
                        "title": f"Attendance pending: {row['title']}",
                        "detail": f"{row['pending_att']} registered student(s) awaiting marking",
                        "url": url_for("organizer_attendance", event_id=row["id"]),
                    }
                )
            elif row["status"] == "Upcoming" and row["event_date"] >= today_str and len(items) < 4:
                items.append(
                    {
                        "title": row["title"],
                        "detail": f"Scheduled {row['event_date']} at {row['start_time']}",
                        "url": url_for("organizer_event_registrations", event_id=row["id"]),
                    }
                )
            if len(items) >= 4:
                break
    elif user["role"] == "student":
        student = _get_student_for_user(conn, user["id"])
        if student is not None:
            certs = conn.execute(
                """
                SELECT r.id AS reg_id, e.title, e.event_date
                FROM registrations r
                JOIN events e ON e.id = r.event_id
                JOIN event_attendance ea ON ea.registration_id = r.id
                WHERE r.student_id = ? AND r.status = 'Registered'
                  AND ea.status = 'Present' AND e.status = 'Completed'
                ORDER BY e.event_date DESC
                LIMIT 2;
                """,
                (student["id"],),
            ).fetchall()
            for c in certs:
                items.append(
                    {
                        "title": f"Certificate ready: {c['title']}",
                        "detail": f"Verified attendance on {c['event_date']}",
                        "url": url_for("student_certificate_view", reg_id=c["reg_id"]),
                    }
                )
            upcoming = conn.execute(
                """
                SELECT e.id, e.title, e.event_date, e.start_time
                FROM registrations r
                JOIN events e ON e.id = r.event_id
                WHERE r.student_id = ? AND r.status = 'Registered'
                  AND e.status = 'Upcoming' AND e.event_date >= ?
                ORDER BY e.event_date ASC, e.start_time ASC
                LIMIT 3;
                """,
                (student["id"], today_str),
            ).fetchall()
            for u in upcoming:
                if len(items) >= 4:
                    break
                items.append(
                    {
                        "title": f"Upcoming: {u['title']}",
                        "detail": f"{u['event_date']} at {u['start_time']}",
                        "url": url_for("student_event_detail", event_id=u["id"]),
                    }
                )
    return items


def _resolve_secret_key() -> str:
    """Resolve Flask secret key from environment or persist a local dev key outside Git."""
    env_key = os.environ.get("FLASK_SECRET_KEY") or os.environ.get("SECRET_KEY")
    if env_key:
        return env_key

    secret_dir = "/tmp" if os.environ.get("VERCEL") else BASE_DIR
    secret_file = os.path.join(secret_dir, ".secret_key")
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


def _get_student_for_user(conn: Any, user_id: int) -> Any:
    """Fetch the active student profile linked to an authenticated user ID."""
    return conn.execute(
        """
        SELECT id, user_id, full_name, roll_number, department, year, is_active
        FROM students
        WHERE user_id = ? AND is_active = 1;
        """,
        (user_id,),
    ).fetchone()


def _sanitize_csv_cell(value: Any) -> str:
    """Neutralize spreadsheet formula prefixes while keeping normal text untouched."""
    text = "" if value is None else str(value)
    if text and text[0] in ("=", "+", "-", "@", "\t", "\r"):
        return f"'{text}"
    return text


def _extract_report_filters(args: Any) -> dict[str, str]:
    """Normalize and validate report filter query parameters."""
    raw_event_id = args.get("event_id", "").strip()
    event_id = raw_event_id if raw_event_id.isdigit() else ""
    category = args.get("category", "").strip()
    if category not in EVENT_CATEGORIES:
        category = ""
    department = args.get("department", "").strip()
    date_from = args.get("date_from", "").strip()
    if date_from and parse_iso_date(date_from) is None:
        date_from = ""
    date_to = args.get("date_to", "").strip()
    if date_to and parse_iso_date(date_to) is None:
        date_to = ""
    return {
        "event_id": event_id,
        "category": category,
        "department": department,
        "date_from": date_from,
        "date_to": date_to,
    }


def _build_report_where(filters: dict[str, str]) -> tuple[str, list[Any]]:
    """Build parameterized WHERE clauses shared by report tables and CSV export."""
    clauses: list[str] = []
    params: list[Any] = []
    if filters["event_id"]:
        clauses.append("e.id = ?")
        params.append(int(filters["event_id"]))
    if filters["category"]:
        clauses.append("e.category = ?")
        params.append(filters["category"])
    if filters["department"]:
        clauses.append("s.department = ?")
        params.append(filters["department"])
    if filters["date_from"]:
        clauses.append("e.event_date >= ?")
        params.append(filters["date_from"])
    if filters["date_to"]:
        clauses.append("e.event_date <= ?")
        params.append(filters["date_to"])
    where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    return where_sql, params


def create_app(test_config: dict[str, Any] | None = None) -> Flask:
    """Create and configure the Eventra Flask application."""
    app = Flask(__name__)
    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)  # type: ignore[method-assign]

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
        SESSION_COOKIE_SECURE=bool(
            os.environ.get("FLASK_ENV") == "production" or os.environ.get("VERCEL")
        ),
        PERMANENT_SESSION_LIFETIME=timedelta(hours=2),
        MAX_CONTENT_LENGTH=4 * 1024 * 1024,
    )

    if test_config:
        app.config.update(test_config)

    init_db(app.config["DATABASE"])

    @app.context_processor
    def inject_template_helpers() -> dict[str, Any]:
        celebrate_booking = session.pop("_celebrate_booking", None)
        return {
            "csrf_token": get_csrf_token,
            "current_user": getattr(g, "current_user", None),
            "notifications": getattr(g, "notifications", []),
            "celebrate_booking": celebrate_booking,
            "cover_for_category": cover_for_category,
            "event_cover_src": event_cover_src,
            "gallery_for_event": gallery_for_event,
            "has_endpoint": lambda name: name in app.view_functions,
        }

    @app.before_request
    def load_authenticated_user_and_verify_csrf() -> None:
        g.current_user = None
        g.notifications = []
        if request.endpoint == "static":
            return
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
                    if request.method == "GET":
                        g.notifications = _load_notifications(conn, g.current_user)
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
                    if required_role == "student":
                        return redirect(url_for("student_login"))
                    if required_role == "organizer":
                        return redirect(url_for("teacher_login"))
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

    @app.errorhandler(413)
    def handle_payload_too_large(_error: Any):
        return (
            render_template(
                "error.html",
                status_code=413,
                error_title="File Too Large",
                error_message="Uploaded file exceeds the maximum allowed size. Please upload an image under 2 MB.",
            ),
            413,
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

    @app.route("/events/<int:event_id>/cover")
    def event_cover_media(event_id: int):
        conn = get_db_connection(app.config["DATABASE"])
        try:
            row = conn.execute(
                """
                SELECT e.category,
                       COALESCE(ec.cover_image_url, '') AS cover_image_url,
                       ec.cover_image_data,
                       COALESCE(ec.cover_image_mime, '') AS cover_image_mime,
                       COALESCE(ec.cover_hash, '') AS cover_hash
                FROM events e
                LEFT JOIN event_covers ec ON ec.event_id = e.id
                WHERE e.id = ?;
                """,
                (event_id,),
            ).fetchone()
        finally:
            conn.close()

        if row is None:
            abort(404)

        raw_blob = row["cover_image_data"]
        mime = row["cover_image_mime"] or ""
        if raw_blob is not None and mime:
            resp = Response(bytes(raw_blob), mimetype=mime)
            req_ver = request.args.get("v", "")
            if req_ver and row["cover_hash"] and req_ver == row["cover_hash"]:
                resp.headers["Cache-Control"] = "public, max-age=86400, immutable"
            else:
                resp.headers["Cache-Control"] = "public, max-age=300"
            resp.headers["X-Content-Type-Options"] = "nosniff"
            return resp

        if row["cover_image_url"]:
            return redirect(row["cover_image_url"])

        return redirect(url_for("static", filename=cover_for_category(row["category"])))

    @app.route("/health")
    def health():
        conn = get_db_connection(app.config["DATABASE"])
        try:
            conn.execute("SELECT 1;").fetchone()
        finally:
            conn.close()
        return {"status": "ok"}, 200

    @app.route("/")
    def index():
        setup_required = not _organizer_exists(app.config["DATABASE"])
        today_str = date.today().isoformat()
        conn = get_db_connection(app.config["DATABASE"])
        try:
            sync_past_events_status(conn)
            counts = conn.execute(
                """
                SELECT
                    (SELECT COUNT(*) FROM students WHERE is_active = 1) AS total_students,
                    (SELECT COUNT(*) FROM events) AS total_events,
                    (SELECT COUNT(*) FROM events WHERE status = 'Upcoming') AS upcoming_events,
                    (SELECT COUNT(*) FROM events WHERE status = 'Completed') AS completed_events,
                    (SELECT COUNT(*) FROM registrations WHERE status = 'Registered') AS total_registrations;
                """
            ).fetchone()

            cat_rows = conn.execute(
                """
                SELECT category,
                       COUNT(*) AS total_count,
                       SUM(CASE WHEN status = 'Upcoming' THEN 1 ELSE 0 END) AS upcoming_count
                FROM events
                GROUP BY category;
                """
            ).fetchall()
            cat_map = {r["category"]: dict(r) for r in cat_rows}

            upcoming_rows = conn.execute(
                """
                SELECT e.id, e.title, e.description, e.category, e.venue,
                       e.event_date, e.start_time, e.registration_deadline,
                       e.max_participants, e.status,
                       COALESCE(MAX(ec.cover_image_url), '') AS cover_image_url,
                       COALESCE(MAX(ec.cover_hash), '') AS cover_hash,
                       COALESCE(NULLIF(u.full_name, ''), u.username) AS organizer_name,
                       COALESCE(SUM(CASE WHEN r.status = 'Registered' THEN 1 ELSE 0 END), 0) AS registered_count
                FROM events e
                JOIN users u ON u.id = e.created_by
                LEFT JOIN event_covers ec ON ec.event_id = e.id
                LEFT JOIN registrations r ON r.event_id = e.id
                WHERE e.status = 'Upcoming'
                GROUP BY e.id, u.id
                ORDER BY e.event_date ASC, e.start_time ASC
                LIMIT 12;
                """
            ).fetchall()
        finally:
            conn.close()

        next_by_cat: dict[str, str] = {}
        for row in upcoming_rows:
            if row["category"] not in next_by_cat:
                next_by_cat[row["category"]] = row["title"]

        categories_summary = []
        for cat in EVENT_CATEGORIES:
            meta = CATEGORY_DETAILS.get(cat, {})
            categories_summary.append(
                {
                    "name": cat,
                    "total_count": cat_map.get(cat, {}).get("total_count", 0),
                    "upcoming_count": cat_map.get(cat, {}).get("upcoming_count", 0),
                    "cover": cover_for_category(cat),
                    "tagline": meta.get("tagline", ""),
                    "description": meta.get("description", ""),
                    "highlights": meta.get("highlights", []),
                    "icon": meta.get("icon", "compass"),
                    "featured_title": next_by_cat.get(cat, ""),
                }
            )

        featured_events = []
        for row in upcoming_rows:
            item = dict(row)
            item["status"] = compute_effective_event_status(
                item["event_date"], item["status"]
            )
            item["remaining_seats"] = max(
                0, item["max_participants"] - item["registered_count"]
            )
            item["fill_pct"] = min(
                100,
                round((item["registered_count"] * 100) / max(1, item["max_participants"])),
            )
            item["deadline_passed"] = today_str > item["registration_deadline"]
            featured_events.append(item)

        trending_events = sorted(
            featured_events,
            key=lambda x: (-x["registered_count"], x["event_date"], x["start_time"]),
        )[:8]

        return render_template(
            "landing.html",
            setup_required=setup_required,
            stats={
                "total_students": counts["total_students"] if counts else 0,
                "total_events": counts["total_events"] if counts else 0,
                "upcoming_events": counts["upcoming_events"] if counts else 0,
                "completed_events": counts["completed_events"] if counts else 0,
                "total_registrations": counts["total_registrations"] if counts else 0,
            },
            categories_summary=categories_summary,
            featured_events=featured_events[:5],
            trending_events=trending_events,
        )

    @app.route("/explore")
    def public_explore():
        setup_required = not _organizer_exists(app.config["DATABASE"])
        category_filter = request.args.get("category", "").strip()
        search_query = request.args.get("q", "").strip()
        venue_filter = request.args.get("venue", "").strip()
        date_filter = request.args.get("date", "").strip()
        if date_filter and parse_iso_date(date_filter) is None:
            date_filter = ""
        price_filter = request.args.get("price", "").strip()
        if price_filter not in ("", "free"):
            price_filter = ""
        sort_mode = request.args.get("sort", "featured").strip()
        if sort_mode not in ("featured", "trending", "popular", "recent"):
            sort_mode = "featured"
        today_str = date.today().isoformat()

        conn = get_db_connection(app.config["DATABASE"])
        try:
            sync_past_events_status(conn)
            clauses = ["e.status = 'Upcoming'"]
            params: list[Any] = []
            if category_filter in EVENT_CATEGORIES:
                clauses.append("e.category = ?")
                params.append(category_filter)
            if search_query:
                like_term = f"%{search_query}%"
                clauses.append(
                    "(LOWER(e.title) LIKE LOWER(?) OR LOWER(e.venue) LIKE LOWER(?) OR LOWER(e.description) LIKE LOWER(?))"
                )
                params.extend([like_term, like_term, like_term])
            if venue_filter:
                clauses.append("LOWER(e.venue) = LOWER(?)")
                params.append(venue_filter)
            if date_filter:
                clauses.append("e.event_date = ?")
                params.append(date_filter)

            order_sql = "e.event_date ASC, e.start_time ASC"
            if sort_mode in ("trending", "popular"):
                order_sql = "registered_count DESC, e.event_date ASC, e.start_time ASC"
            elif sort_mode == "recent":
                order_sql = "e.id DESC"

            where_sql = " AND ".join(clauses)
            rows = conn.execute(
                f"""
                SELECT e.id, e.title, e.description, e.category, e.venue,
                       e.event_date, e.start_time, e.registration_deadline,
                       e.max_participants, e.status,
                       COALESCE(MAX(ec.cover_image_url), '') AS cover_image_url,
                       COALESCE(MAX(ec.cover_hash), '') AS cover_hash,
                       COALESCE(NULLIF(u.full_name, ''), u.username) AS organizer_name,
                       COALESCE(SUM(CASE WHEN r.status = 'Registered' THEN 1 ELSE 0 END), 0) AS registered_count
                FROM events e
                JOIN users u ON u.id = e.created_by
                LEFT JOIN event_covers ec ON ec.event_id = e.id
                LEFT JOIN registrations r ON r.event_id = e.id
                WHERE {where_sql}
                GROUP BY e.id, u.id
                ORDER BY {order_sql};
                """,
                params,
            ).fetchall()

            venues_rows = conn.execute(
                "SELECT DISTINCT venue FROM events WHERE status = 'Upcoming' ORDER BY venue ASC;"
            ).fetchall()
            title_rows = conn.execute(
                "SELECT title FROM events WHERE status = 'Upcoming' ORDER BY event_date ASC LIMIT 12;"
            ).fetchall()
        finally:
            conn.close()

        events_list = []
        for row in rows:
            item = dict(row)
            item["status"] = compute_effective_event_status(
                item["event_date"], item["status"]
            )
            item["remaining_seats"] = max(
                0, item["max_participants"] - item["registered_count"]
            )
            item["fill_pct"] = min(
                100,
                round((item["registered_count"] * 100) / max(1, item["max_participants"])),
            )
            item["deadline_passed"] = today_str > item["registration_deadline"]
            events_list.append(item)

        trending_rows = sorted(
            events_list,
            key=lambda x: (-x["registered_count"], x["event_date"]),
        )[:6]

        return render_template(
            "explore.html",
            setup_required=setup_required,
            events=events_list,
            trending_events=trending_rows,
            categories=EVENT_CATEGORIES,
            venues=[r["venue"] for r in venues_rows],
            suggestions=[r["title"] for r in title_rows],
            filters={
                "category": category_filter,
                "q": search_query,
                "venue": venue_filter,
                "date": date_filter,
                "price": price_filter,
                "sort": sort_mode,
            },
        )

    @app.route("/explore/<int:event_id>")
    def public_event_detail(event_id: int):
        if g.current_user and g.current_user["role"] == "student":
            return redirect(url_for("student_event_detail", event_id=event_id))

        setup_required = not _organizer_exists(app.config["DATABASE"])
        today_str = date.today().isoformat()
        conn = get_db_connection(app.config["DATABASE"])
        try:
            sync_past_events_status(conn)
            row = conn.execute(
                """
                SELECT e.id, e.title, e.description, e.category, e.venue,
                       e.event_date, e.start_time, e.registration_deadline,
                       e.max_participants, e.status, e.created_by, e.created_at,
                       COALESCE(MAX(ec.cover_image_url), '') AS cover_image_url,
                       COALESCE(MAX(ec.cover_hash), '') AS cover_hash,
                       COALESCE(NULLIF(u.full_name, ''), u.username) AS organizer_name,
                       COALESCE(SUM(CASE WHEN r.status = 'Registered' THEN 1 ELSE 0 END), 0) AS registered_count
                FROM events e
                JOIN users u ON u.id = e.created_by
                LEFT JOIN event_covers ec ON ec.event_id = e.id
                LEFT JOIN registrations r ON r.event_id = e.id
                WHERE e.id = ?
                GROUP BY e.id, u.id;
                """,
                (event_id,),
            ).fetchone()
            if row is None:
                abort(404)
            related_rows = conn.execute(
                """
                SELECT e.id, e.title, e.category, e.venue, e.event_date, e.start_time,
                       e.max_participants, e.status,
                       COALESCE(MAX(ec.cover_image_url), '') AS cover_image_url,
                       COALESCE(MAX(ec.cover_hash), '') AS cover_hash,
                       COALESCE(SUM(CASE WHEN r.status = 'Registered' THEN 1 ELSE 0 END), 0) AS registered_count
                FROM events e
                LEFT JOIN event_covers ec ON ec.event_id = e.id
                LEFT JOIN registrations r ON r.event_id = e.id
                WHERE e.status = 'Upcoming' AND e.id != ?
                GROUP BY e.id
                ORDER BY CASE WHEN e.category = ? THEN 0 ELSE 1 END, e.event_date ASC
                LIMIT 6;
                """,
                (event_id, row["category"]),
            ).fetchall()
        finally:
            conn.close()

        event_item = dict(row)
        event_item["status"] = compute_effective_event_status(
            event_item["event_date"], event_item["status"]
        )
        event_item["remaining_seats"] = max(
            0, event_item["max_participants"] - event_item["registered_count"]
        )
        event_item["fill_pct"] = min(
            100,
            round((event_item["registered_count"] * 100) / max(1, event_item["max_participants"])),
        )
        event_item["deadline_passed"] = today_str > event_item["registration_deadline"]

        related_events = []
        for r in related_rows:
            rel = dict(r)
            rel["remaining_seats"] = max(0, rel["max_participants"] - rel["registered_count"])
            related_events.append(rel)

        return render_template(
            "public_event_detail.html",
            setup_required=setup_required,
            event=event_item,
            related_events=related_events,
        )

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
            username_err = validate_username(username)
            if username_err:
                errors.append(username_err)
            errors.extend(validate_password(password, confirm_password))

            if not errors:
                password_hash = generate_password_hash(password)
                try:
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
                except DB_INTEGRITY_ERRORS:
                    abort(403)
                flash(
                    "Organizer account created successfully. Please log in to continue.",
                    "success",
                )
                return redirect(url_for("teacher_login"))

        return render_template("setup.html", errors=errors, form_data=form_data)

    def _handle_login(
        locked_role: str | None = None,
        portal_mode: str | None = None,
    ):
        if not _organizer_exists(app.config["DATABASE"]):
            return redirect(url_for("setup"))

        if g.current_user:
            if g.current_user["role"] == "organizer":
                return redirect(url_for("organizer_dashboard"))
            if "student_dashboard" in app.view_functions:
                return redirect(url_for("student_dashboard"))

        if portal_mode in ("student", "teacher", "admin"):
            login_mode = portal_mode
            default_role = "student" if portal_mode == "student" else "organizer"
        elif locked_role == "student":
            login_mode = "student"
            default_role = "student"
        elif locked_role == "organizer":
            login_mode = "teacher"
            default_role = "organizer"
        else:
            login_mode = "unified"
            default_role = request.args.get("role", "organizer").strip()
            if default_role not in ALLOWED_ROLES:
                default_role = "organizer"

        form_data = {"username": "", "role": default_role}
        errors: list[str] = []

        if request.method == "POST":
            username = request.form.get("username", "").strip()
            password = request.form.get("password", "")
            role = (
                locked_role
                if locked_role is not None
                else request.form.get("role", "").strip()
            )
            form_data = {"username": username, "role": role or default_role}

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
                        WHERE LOWER(username) = LOWER(?) AND role = ?;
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
                    if locked_role == "student":
                        errors.append(
                            "Invalid username, password, or selected role. If you are faculty or admin, use Teacher Login or Admin Login."
                        )
                    elif login_mode == "admin":
                        errors.append(
                            "Invalid Admin login ID or password. If you are a student, use Student Login."
                        )
                    elif locked_role == "organizer":
                        errors.append(
                            "Invalid username, password, or selected role. If you are a student, use Student Login."
                        )
                    else:
                        errors.append("Invalid username, password, or selected role.")
                else:
                    session.clear()
                    session["_csrf_token"] = secrets.token_hex(32)
                    session.permanent = True
                    session["user_id"] = user["id"]
                    session["username"] = user["username"]
                    session["role"] = user["role"]
                    session["full_name"] = user["full_name"]
                    session["login_portal"] = login_mode
                    flash("Logged in successfully.", "success")
                    if user["role"] == "organizer":
                        return redirect(url_for("organizer_dashboard"))
                    if "student_dashboard" in app.view_functions:
                        return redirect(url_for("student_dashboard"))
                    if "student_browse_events" in app.view_functions:
                        return redirect(url_for("student_browse_events"))
                    return redirect(url_for("index"))

        return render_template(
            "login.html",
            errors=errors,
            form_data=form_data,
            login_mode=login_mode,
        )

    def _create_student_account(
        full_name: str,
        roll_number: str,
        department: str,
        year: str,
        username: str,
        password: str,
        confirm_password: str,
    ) -> list[str]:
        """Validate inputs and create a student user + linked profile atomically."""
        errors = validate_student_fields(
            full_name=full_name,
            roll_number=roll_number,
            department=department,
            year=year,
            username=username,
            password=password,
            confirm_password=confirm_password,
            require_password=True,
        )
        if errors:
            return errors

        password_hash = generate_password_hash(password)
        try:
            with transaction(app.config["DATABASE"]) as conn:
                dup_user = conn.execute(
                    "SELECT id FROM users WHERE LOWER(username) = LOWER(?);",
                    (username,),
                ).fetchone()
                if dup_user:
                    errors.append("That username or login ID is already taken.")

                dup_roll = conn.execute(
                    "SELECT id FROM students WHERE LOWER(roll_number) = LOWER(?);",
                    (roll_number,),
                ).fetchone()
                if dup_roll:
                    errors.append("A student with that roll number already exists.")

                if not errors:
                    user_id = insert_returning_id(
                        conn,
                        """
                        INSERT INTO users (username, password_hash, role, full_name, is_active)
                        VALUES (?, ?, 'student', ?, 1);
                        """,
                        (username, password_hash, full_name),
                    )
                    conn.execute(
                        """
                        INSERT INTO students (user_id, full_name, roll_number, department, year, is_active)
                        VALUES (?, ?, ?, ?, ?, 1);
                        """,
                        (user_id, full_name, roll_number, department, year),
                    )
        except DB_INTEGRITY_ERRORS:
            errors.append(
                "Unable to create account because the username or roll number already exists."
            )
        return errors

    @app.route("/login", methods=["GET", "POST"])
    def login():
        return _handle_login(None)

    @app.route("/student/login", methods=["GET", "POST"])
    def student_login():
        return _handle_login("student")

    @app.route("/student/register", methods=["GET", "POST"])
    @app.route("/register", methods=["GET", "POST"])
    def student_register():
        if not _organizer_exists(app.config["DATABASE"]):
            return redirect(url_for("setup"))

        if g.current_user:
            if g.current_user["role"] == "organizer":
                return redirect(url_for("organizer_dashboard"))
            if "student_dashboard" in app.view_functions:
                return redirect(url_for("student_dashboard"))

        form_data = {
            "full_name": "",
            "roll_number": "",
            "department": "",
            "year": ALLOWED_YEARS[0],
            "username": "",
        }
        errors: list[str] = []

        if request.method == "POST":
            full_name = request.form.get("full_name", "").strip()
            roll_number = request.form.get("roll_number", "").strip()
            department = request.form.get("department", "").strip()
            year = request.form.get("year", "").strip()
            username = request.form.get("username", "").strip()
            password = request.form.get("password", "")
            confirm_password = request.form.get("confirm_password", "")

            form_data = {
                "full_name": full_name,
                "roll_number": roll_number,
                "department": department,
                "year": year,
                "username": username,
            }

            errors = _create_student_account(
                full_name=full_name,
                roll_number=roll_number,
                department=department,
                year=year,
                username=username,
                password=password,
                confirm_password=confirm_password,
            )
            if not errors:
                flash(
                    f"Account created for {full_name}! Please sign in to continue.",
                    "success",
                )
                return redirect(url_for("student_login"))

        return render_template(
            "register.html",
            errors=errors,
            form_data=form_data,
            allowed_years=ALLOWED_YEARS,
        )

    @app.route("/teacher/login", methods=["GET", "POST"])
    def teacher_login():
        return _handle_login("organizer", "teacher")

    @app.route("/admin/login", methods=["GET", "POST"])
    def admin_login():
        return _handle_login("organizer", "admin")

    @app.route("/organizer/login")
    def organizer_login():
        return redirect(url_for("teacher_login"))

    @app.route("/organizer/coordinators", methods=["GET", "POST"])
    @role_required("organizer")
    def organizer_coordinators():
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
            username_err = validate_username(username)
            if username_err:
                errors.append(username_err)
            errors.extend(validate_password(password, confirm_password))

            if not errors:
                password_hash = generate_password_hash(password)
                try:
                    with transaction(app.config["DATABASE"]) as conn:
                        dup = conn.execute(
                            "SELECT id FROM users WHERE LOWER(username) = LOWER(?);",
                            (username,),
                        ).fetchone()
                        if dup:
                            errors.append(
                                "That username or login ID already exists."
                            )
                        else:
                            conn.execute(
                                """
                                INSERT INTO users (username, password_hash, role, full_name, is_active)
                                VALUES (?, ?, 'organizer', ?, 1);
                                """,
                                (username, password_hash, full_name),
                            )
                except DB_INTEGRITY_ERRORS:
                    errors.append(
                        "Unable to create coordinator account because that login ID already exists."
                    )

                if not errors:
                    flash(
                        f"Teacher / Admin account '{username}' created successfully.",
                        "success",
                    )
                    return redirect(url_for("organizer_coordinators"))

        conn = get_db_connection(app.config["DATABASE"])
        try:
            coordinators = conn.execute(
                """
                SELECT id, username, full_name, is_active, created_at
                FROM users
                WHERE role = 'organizer'
                ORDER BY id ASC;
                """
            ).fetchall()
        finally:
            conn.close()

        return render_template(
            "coordinators.html",
            active_nav="coordinators",
            coordinators=[dict(c) for c in coordinators],
            errors=errors,
            form_data=form_data,
        )

    @app.route("/logout", methods=["POST"])
    def logout():
        logged_out_role = session.get("role")
        logged_out_portal = session.get("login_portal")
        session.clear()
        flash("You have been logged out securely.", "info")
        if logged_out_role == "student":
            return redirect(url_for("student_login"))
        if logged_out_portal == "admin":
            return redirect(url_for("admin_login"))
        if logged_out_role == "organizer":
            return redirect(url_for("teacher_login"))
        return redirect(url_for("login"))

    @app.route("/organizer/dashboard")
    @role_required("organizer")
    def organizer_dashboard():
        conn = get_db_connection(app.config["DATABASE"])
        try:
            sync_past_events_status(conn)
            counts = conn.execute(
                """
                SELECT
                    (SELECT COUNT(*) FROM students WHERE is_active = 1) AS total_students,
                    (SELECT COUNT(*) FROM events) AS total_events,
                    (SELECT COUNT(*) FROM events WHERE status = 'Upcoming') AS upcoming_events_count,
                    (SELECT COUNT(*) FROM events WHERE status = 'Completed') AS completed_events_count,
                    (SELECT COUNT(*) FROM registrations WHERE status = 'Registered') AS total_registrations;
                """
            ).fetchone()
            total_students = counts["total_students"]
            total_events = counts["total_events"]
            upcoming_events_count = counts["upcoming_events_count"]
            completed_events_count = counts["completed_events_count"]
            total_registrations = counts["total_registrations"]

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

            cat_chart_rows = conn.execute(
                """
                SELECT e.category,
                       COUNT(DISTINCT e.id) AS event_count,
                       COALESCE(SUM(CASE WHEN r.status = 'Registered' THEN 1 ELSE 0 END), 0) AS reg_count
                FROM events e
                LEFT JOIN registrations r ON r.event_id = e.id
                GROUP BY e.category
                ORDER BY event_count DESC;
                """
            ).fetchall()
        finally:
            conn.close()

        formatted_events = []
        for ev in recent_events:
            item = dict(ev)
            item["status"] = compute_effective_event_status(
                item["event_date"], item["status"]
            )
            item["fill_pct"] = min(
                100,
                round((item["registered_count"] * 100) / max(1, item["max_participants"])),
            )
            formatted_events.append(item)

        cat_chart_data = {
            "type": "doughnut",
            "data": {
                "labels": [r["category"] for r in cat_chart_rows],
                "datasets": [
                    {
                        "label": "Registrations",
                        "data": [r["reg_count"] for r in cat_chart_rows],
                        "backgroundColor": [
                            "#9257FF",
                            "#6935D5",
                            "#B18AFF",
                            "#38BDF8",
                            "#22C55E",
                        ],
                        "borderColor": "#19132A",
                        "borderWidth": 2,
                    }
                ],
            },
            "options": {"cutout": "66%"},
        }
        occ_chart_data = {
            "type": "bar",
            "data": {
                "labels": [ev["title"][:28] for ev in formatted_events],
                "datasets": [
                    {
                        "label": "Registered",
                        "data": [ev["registered_count"] for ev in formatted_events],
                        "backgroundColor": "#9257FF",
                        "borderRadius": 6,
                    },
                    {
                        "label": "Capacity",
                        "data": [ev["max_participants"] for ev in formatted_events],
                        "backgroundColor": "rgba(177, 138, 255, 0.2)",
                        "borderRadius": 6,
                    },
                ],
            },
            "options": {
                "scales": {
                    "y": {"beginAtZero": True, "ticks": {"precision": 0}}
                }
            },
        }

        return render_template(
            "organizer_dashboard.html",
            active_nav="dashboard",
            stats={
                "total_students": total_students,
                "total_events": total_events,
                "upcoming_events": upcoming_events_count,
                "completed_events": completed_events_count,
                "total_registrations": total_registrations,
            },
            events=formatted_events,
            cat_chart_json=json.dumps(cat_chart_data),
            occ_chart_json=json.dumps(occ_chart_data),
        )

    @app.route("/organizer/students")
    @role_required("organizer")
    def organizer_students():
        search_query = request.args.get("q", "").strip()
        conn = get_db_connection(app.config["DATABASE"])
        try:
            if search_query:
                like_term = f"%{search_query}%"
                students_rows = conn.execute(
                    """
                    SELECT s.id, s.full_name, s.roll_number, s.department, s.year,
                           u.username
                    FROM students s
                    JOIN users u ON u.id = s.user_id
                    WHERE s.is_active = 1
                      AND (
                        LOWER(s.full_name) LIKE LOWER(?)
                        OR LOWER(s.roll_number) LIKE LOWER(?)
                        OR LOWER(s.department) LIKE LOWER(?)
                      )
                    ORDER BY s.roll_number ASC, s.id ASC;
                    """,
                    (like_term, like_term, like_term),
                ).fetchall()
            else:
                students_rows = conn.execute(
                    """
                    SELECT s.id, s.full_name, s.roll_number, s.department, s.year,
                           u.username
                    FROM students s
                    JOIN users u ON u.id = s.user_id
                    WHERE s.is_active = 1
                    ORDER BY s.roll_number ASC, s.id ASC;
                    """
                ).fetchall()
        finally:
            conn.close()

        return render_template(
            "students.html",
            active_nav="students",
            students=[dict(row) for row in students_rows],
            search_query=search_query,
        )

    @app.route("/organizer/students/add", methods=["GET", "POST"])
    @role_required("organizer")
    def organizer_add_student():
        form_data = {
            "full_name": "",
            "roll_number": "",
            "department": "",
            "year": ALLOWED_YEARS[0],
            "username": "",
        }
        errors: list[str] = []

        if request.method == "POST":
            full_name = request.form.get("full_name", "").strip()
            roll_number = request.form.get("roll_number", "").strip()
            department = request.form.get("department", "").strip()
            year = request.form.get("year", "").strip()
            username = request.form.get("username", "").strip()
            password = request.form.get("password", "")
            confirm_password = request.form.get("confirm_password", "")

            form_data = {
                "full_name": full_name,
                "roll_number": roll_number,
                "department": department,
                "year": year,
                "username": username,
            }

            errors.extend(
                _create_student_account(
                    full_name=full_name,
                    roll_number=roll_number,
                    department=department,
                    year=year,
                    username=username,
                    password=password,
                    confirm_password=confirm_password,
                )
            )
            if not errors:
                flash(
                    f"Student '{full_name}' ({roll_number}) added successfully.",
                    "success",
                )
                return redirect(url_for("organizer_students"))

        return render_template(
            "add_student.html",
            active_nav="students",
            errors=errors,
            form_data=form_data,
            allowed_years=ALLOWED_YEARS,
        )

    @app.route("/organizer/students/<int:student_id>/edit", methods=["GET", "POST"])
    @role_required("organizer")
    def organizer_edit_student(student_id: int):
        conn = get_db_connection(app.config["DATABASE"])
        try:
            student = conn.execute(
                """
                SELECT s.id, s.user_id, s.full_name, s.roll_number, s.department,
                       s.year, u.username
                FROM students s
                JOIN users u ON u.id = s.user_id
                WHERE s.id = ? AND s.is_active = 1;
                """,
                (student_id,),
            ).fetchone()
        finally:
            conn.close()

        if student is None:
            abort(404)

        form_data = dict(student)
        errors: list[str] = []

        if request.method == "POST":
            full_name = request.form.get("full_name", "").strip()
            roll_number = request.form.get("roll_number", "").strip()
            department = request.form.get("department", "").strip()
            year = request.form.get("year", "").strip()
            username = request.form.get("username", "").strip()
            password = request.form.get("password", "")
            confirm_password = request.form.get("confirm_password", "")

            form_data = {
                "id": student_id,
                "user_id": student["user_id"],
                "full_name": full_name,
                "roll_number": roll_number,
                "department": department,
                "year": year,
                "username": username,
            }

            errors.extend(
                validate_student_fields(
                    full_name=full_name,
                    roll_number=roll_number,
                    department=department,
                    year=year,
                    username=username,
                    password=password,
                    confirm_password=confirm_password,
                    require_password=False,
                )
            )

            if not errors:
                try:
                    with transaction(app.config["DATABASE"]) as conn:
                        dup_user = conn.execute(
                            "SELECT id FROM users WHERE LOWER(username) = LOWER(?) AND id != ?;",
                            (username, student["user_id"]),
                        ).fetchone()
                        if dup_user:
                            errors.append("That username is already taken.")

                        dup_roll = conn.execute(
                            "SELECT id FROM students WHERE LOWER(roll_number) = LOWER(?) AND id != ?;",
                            (roll_number, student_id),
                        ).fetchone()
                        if dup_roll:
                            errors.append(
                                "Another student with that roll number already exists."
                            )

                        if not errors:
                            if password:
                                password_hash = generate_password_hash(password)
                                conn.execute(
                                    """
                                    UPDATE users
                                    SET username = ?, full_name = ?, password_hash = ?
                                    WHERE id = ?;
                                    """,
                                    (username, full_name, password_hash, student["user_id"]),
                                )
                            else:
                                conn.execute(
                                    """
                                    UPDATE users
                                    SET username = ?, full_name = ?
                                    WHERE id = ?;
                                    """,
                                    (username, full_name, student["user_id"]),
                                )

                            conn.execute(
                                """
                                UPDATE students
                                SET full_name = ?, roll_number = ?, department = ?, year = ?
                                WHERE id = ?;
                                """,
                                (full_name, roll_number, department, year, student_id),
                            )
                except DB_INTEGRITY_ERRORS:
                    errors.append(
                        "Unable to update student because the username or roll number already exists."
                    )

                if not errors:
                    flash(
                        f"Student '{full_name}' updated successfully.",
                        "success",
                    )
                    return redirect(url_for("organizer_students"))

        return render_template(
            "edit_student.html",
            active_nav="students",
            errors=errors,
            form_data=form_data,
            allowed_years=ALLOWED_YEARS,
        )

    @app.route("/organizer/students/<int:student_id>/delete", methods=["POST"])
    @role_required("organizer")
    def organizer_delete_student(student_id: int):
        with transaction(app.config["DATABASE"]) as conn:
            student = conn.execute(
                """
                SELECT id, user_id, full_name
                FROM students
                WHERE id = ? AND is_active = 1;
                """,
                (student_id,),
            ).fetchone()
            if student is None:
                abort(404)

            reg_count = conn.execute(
                "SELECT COUNT(*) AS total FROM registrations WHERE student_id = ?;",
                (student_id,),
            ).fetchone()["total"]

            if reg_count == 0:
                conn.execute("DELETE FROM students WHERE id = ?;", (student_id,))
                conn.execute("DELETE FROM users WHERE id = ?;", (student["user_id"],))
                flash(
                    f"Student '{student['full_name']}' and login account permanently deleted.",
                    "success",
                )
            else:
                conn.execute(
                    "UPDATE students SET is_active = 0 WHERE id = ?;", (student_id,)
                )
                conn.execute(
                    "UPDATE users SET is_active = 0 WHERE id = ?;",
                    (student["user_id"],),
                )
                flash(
                    f"Student '{student['full_name']}' was deactivated safely. "
                    "Existing registration and attendance history has been preserved.",
                    "info",
                )

        return redirect(url_for("organizer_students"))

    @app.route("/organizer/events")
    @role_required("organizer")
    def organizer_events():
        filter_category = request.args.get("category", "").strip()
        filter_status = request.args.get("status", "").strip()
        filter_date = request.args.get("date", "").strip()

        with transaction(app.config["DATABASE"]) as conn:
            sync_past_events_status(conn)

            clauses: list[str] = []
            params: list[Any] = []
            if filter_category in EVENT_CATEGORIES:
                clauses.append("e.category = ?")
                params.append(filter_category)
            if filter_status in ("Upcoming", "Completed", "Cancelled"):
                clauses.append("e.status = ?")
                params.append(filter_status)
            if filter_date:
                clauses.append("e.event_date = ?")
                params.append(filter_date)

            where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
            rows = conn.execute(
                f"""
                SELECT e.id, e.title, e.description, e.category, e.venue,
                       e.event_date, e.start_time, e.registration_deadline,
                       e.max_participants, e.status, e.created_by,
                       COALESCE(MAX(ec.cover_image_url), '') AS cover_image_url,
                       COALESCE(MAX(ec.cover_hash), '') AS cover_hash,
                       COALESCE(SUM(CASE WHEN r.status = 'Registered' THEN 1 ELSE 0 END), 0) AS registered_count,
                       COUNT(r.id) AS total_reg_records
                FROM events e
                LEFT JOIN event_covers ec ON ec.event_id = e.id
                LEFT JOIN registrations r ON r.event_id = e.id
                {where_sql}
                GROUP BY e.id
                ORDER BY e.event_date ASC, e.start_time ASC;
                """,
                params,
            ).fetchall()

        events_list = []
        for row in rows:
            item = dict(row)
            item["status"] = compute_effective_event_status(
                item["event_date"], item["status"]
            )
            item["has_started"] = has_event_started(
                item["event_date"], item["start_time"]
            )
            events_list.append(item)

        return render_template(
            "events.html",
            active_nav="events",
            events=events_list,
            categories=EVENT_CATEGORIES,
            filters={
                "category": filter_category,
                "status": filter_status,
                "date": filter_date,
            },
        )

    @app.route("/organizer/events/create", methods=["GET", "POST"])
    @role_required("organizer")
    def organizer_create_event():
        today_str = date.today().isoformat()
        form_data = {
            "title": "",
            "description": "",
            "category": EVENT_CATEGORIES[0],
            "venue": "",
            "event_date": today_str,
            "start_time": "10:00",
            "registration_deadline": today_str,
            "max_participants": "50",
            "cover_image_url": "",
            "cover_hash": "",
        }
        errors: list[str] = []

        if request.method == "POST":
            title = request.form.get("title", "").strip()
            description = request.form.get("description", "").strip()
            category = request.form.get("category", "").strip()
            venue = request.form.get("venue", "").strip()
            event_date_str = request.form.get("event_date", "").strip()
            start_time_str = request.form.get("start_time", "").strip()
            deadline_str = request.form.get("registration_deadline", "").strip()
            max_participants_raw = request.form.get("max_participants", "").strip()

            (
                cover_errors,
                cover_url,
                cover_blob,
                cover_mime,
                cover_hash,
                _blob_action,
            ) = _extract_event_cover_submission()

            form_data = {
                "title": title,
                "description": description,
                "category": category,
                "venue": venue,
                "event_date": event_date_str,
                "start_time": start_time_str,
                "registration_deadline": deadline_str,
                "max_participants": max_participants_raw,
                "cover_image_url": cover_url,
                "cover_hash": "",
            }

            field_errors, seat_limit = validate_event_fields(
                title=title,
                description=description,
                category=category,
                venue=venue,
                event_date_str=event_date_str,
                start_time_str=start_time_str,
                deadline_str=deadline_str,
                max_participants_raw=max_participants_raw,
                is_create=True,
            )
            errors.extend(field_errors)
            errors.extend(cover_errors)

            if not errors and seat_limit is not None:
                try:
                    with transaction(app.config["DATABASE"]) as conn:
                        dup = conn.execute(
                            """
                            SELECT id FROM events
                            WHERE LOWER(title) = LOWER(?)
                              AND event_date = ?
                              AND LOWER(venue) = LOWER(?);
                            """,
                            (title, event_date_str, venue),
                        ).fetchone()
                        if dup:
                            errors.append(
                                "An event with the same title, date, and venue already exists."
                            )
                        else:
                            new_event_id = insert_returning_id(
                                conn,
                                """
                                INSERT INTO events (
                                    title, description, category, venue,
                                    event_date, start_time, registration_deadline,
                                    max_participants, status, created_by
                                )
                                VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'Upcoming', ?)
                                """,
                                (
                                    title,
                                    description,
                                    category,
                                    venue,
                                    event_date_str,
                                    start_time_str,
                                    deadline_str,
                                    seat_limit,
                                    g.current_user["id"],
                                ),
                            )
                            if cover_blob is not None or cover_url:
                                conn.execute(
                                    """
                                    INSERT INTO event_covers (
                                        event_id, cover_image_url, cover_image_data,
                                        cover_image_mime, cover_hash, updated_at
                                    )
                                    VALUES (?, ?, ?, ?, ?, ?);
                                    """,
                                    (
                                        new_event_id,
                                        cover_url,
                                        cover_blob,
                                        cover_mime,
                                        cover_hash,
                                        local_timestamp(),
                                    ),
                                )
                except DB_INTEGRITY_ERRORS:
                    errors.append(
                        "An event with the same title, date, and venue already exists."
                    )

                if not errors:
                    flash(f"Event '{title}' created successfully.", "success")
                    return redirect(url_for("organizer_events"))

        return render_template(
            "event_form.html",
            active_nav="events",
            mode="create",
            errors=errors,
            form_data=form_data,
            categories=EVENT_CATEGORIES,
            current_cover_src=event_cover_src(form_data),
            has_custom_cover=bool(form_data.get("cover_image_url")),
        )

    @app.route("/organizer/events/<int:event_id>/edit", methods=["GET", "POST"])
    @role_required("organizer")
    def organizer_edit_event(event_id: int):
        with transaction(app.config["DATABASE"]) as conn:
            sync_past_events_status(conn)
            event_row = conn.execute(
                """
                SELECT e.id, e.title, e.description, e.category, e.venue, e.event_date,
                       e.start_time, e.registration_deadline, e.max_participants,
                       e.status, e.created_by, e.created_at,
                       COALESCE(ec.cover_image_url, '') AS cover_image_url,
                       COALESCE(ec.cover_image_mime, '') AS cover_image_mime,
                       COALESCE(ec.cover_hash, '') AS cover_hash
                FROM events e
                LEFT JOIN event_covers ec ON ec.event_id = e.id
                WHERE e.id = ?;
                """,
                (event_id,),
            ).fetchone()
            if event_row is None:
                abort(404)
            active_reg_count = conn.execute(
                """
                SELECT COUNT(*) AS total
                FROM registrations
                WHERE event_id = ? AND status = 'Registered';
                """,
                (event_id,),
            ).fetchone()["total"]

        event_dict = dict(event_row)
        event_dict["status"] = compute_effective_event_status(
            event_dict["event_date"], event_dict["status"]
        )
        form_data = dict(event_dict)
        form_data["max_participants"] = str(event_dict["max_participants"])
        errors: list[str] = []

        if request.method == "POST":
            title = request.form.get("title", "").strip()
            description = request.form.get("description", "").strip()
            category = request.form.get("category", "").strip()
            venue = request.form.get("venue", "").strip()
            event_date_str = request.form.get("event_date", "").strip()
            start_time_str = request.form.get("start_time", "").strip()
            deadline_str = request.form.get("registration_deadline", "").strip()
            max_participants_raw = request.form.get("max_participants", "").strip()

            (
                cover_errors,
                cover_url,
                cover_blob,
                cover_mime,
                cover_hash,
                blob_action,
            ) = _extract_event_cover_submission()

            form_data = {
                "id": event_id,
                "title": title,
                "description": description,
                "category": category,
                "venue": venue,
                "event_date": event_date_str,
                "start_time": start_time_str,
                "registration_deadline": deadline_str,
                "max_participants": max_participants_raw,
                "status": event_dict["status"],
                "cover_image_url": cover_url,
                "cover_hash": (
                    event_dict.get("cover_hash", "")
                    if blob_action == "keep"
                    else cover_hash
                ),
            }

            field_errors, seat_limit = validate_event_fields(
                title=title,
                description=description,
                category=category,
                venue=venue,
                event_date_str=event_date_str,
                start_time_str=start_time_str,
                deadline_str=deadline_str,
                max_participants_raw=max_participants_raw,
                is_create=False,
                original_event_date=event_dict["event_date"],
                min_seats_allowed=max(1, active_reg_count),
            )
            errors.extend(field_errors)
            errors.extend(cover_errors)

            if not errors and seat_limit is not None:
                new_status = compute_effective_event_status(
                    event_date_str, event_dict["status"]
                )
                try:
                    with transaction(app.config["DATABASE"]) as conn:
                        dup = conn.execute(
                            """
                            SELECT id FROM events
                            WHERE LOWER(title) = LOWER(?)
                              AND event_date = ?
                              AND LOWER(venue) = LOWER(?)
                              AND id != ?;
                            """,
                            (title, event_date_str, venue, event_id),
                        ).fetchone()
                        if dup:
                            errors.append(
                                "Another event with the same title, date, and venue already exists."
                            )
                        else:
                            conn.execute(
                                """
                                UPDATE events
                                SET title = ?, description = ?, category = ?, venue = ?,
                                    event_date = ?, start_time = ?, registration_deadline = ?,
                                    max_participants = ?, status = ?
                                WHERE id = ?;
                                """,
                                (
                                    title,
                                    description,
                                    category,
                                    venue,
                                    event_date_str,
                                    start_time_str,
                                    deadline_str,
                                    seat_limit,
                                    new_status,
                                    event_id,
                                ),
                            )
                            if blob_action == "set":
                                conn.execute(
                                    """
                                    INSERT INTO event_covers (
                                        event_id, cover_image_url, cover_image_data,
                                        cover_image_mime, cover_hash, updated_at
                                    )
                                    VALUES (?, ?, ?, ?, ?, ?)
                                    ON CONFLICT (event_id) DO UPDATE SET
                                        cover_image_url = EXCLUDED.cover_image_url,
                                        cover_image_data = EXCLUDED.cover_image_data,
                                        cover_image_mime = EXCLUDED.cover_image_mime,
                                        cover_hash = EXCLUDED.cover_hash,
                                        updated_at = EXCLUDED.updated_at;
                                    """,
                                    (
                                        event_id,
                                        cover_url,
                                        cover_blob,
                                        cover_mime,
                                        cover_hash,
                                        local_timestamp(),
                                    ),
                                )
                            elif blob_action == "clear":
                                if cover_url:
                                    conn.execute(
                                        """
                                        INSERT INTO event_covers (
                                            event_id, cover_image_url, cover_image_data,
                                            cover_image_mime, cover_hash, updated_at
                                        )
                                        VALUES (?, ?, NULL, '', '', ?)
                                        ON CONFLICT (event_id) DO UPDATE SET
                                            cover_image_url = EXCLUDED.cover_image_url,
                                            cover_image_data = NULL,
                                            cover_image_mime = '',
                                            cover_hash = '',
                                            updated_at = EXCLUDED.updated_at;
                                        """,
                                        (event_id, cover_url, local_timestamp()),
                                    )
                                else:
                                    conn.execute(
                                        "DELETE FROM event_covers WHERE event_id = ?;",
                                        (event_id,),
                                    )
                            elif (
                                not event_dict.get("cover_hash")
                                and event_dict.get("cover_image_url")
                            ):
                                conn.execute(
                                    "DELETE FROM event_covers WHERE event_id = ?;",
                                    (event_id,),
                                )
                except DB_INTEGRITY_ERRORS:
                    errors.append(
                        "Another event with the same title, date, and venue already exists."
                    )

                if not errors:
                    flash(f"Event '{title}' updated successfully.", "success")
                    return redirect(url_for("organizer_events"))

        return render_template(
            "event_form.html",
            active_nav="events",
            mode="edit",
            errors=errors,
            form_data=form_data,
            categories=EVENT_CATEGORIES,
            current_cover_src=event_cover_src(form_data),
            has_custom_cover=bool(
                form_data.get("cover_hash") or form_data.get("cover_image_url")
            ),
        )

    @app.route("/organizer/events/<int:event_id>/cancel", methods=["POST"])
    @role_required("organizer")
    def organizer_cancel_event(event_id: int):
        with transaction(app.config["DATABASE"]) as conn:
            sync_past_events_status(conn)
            event_row = conn.execute(
                "SELECT id, title, event_date, status FROM events WHERE id = ?;",
                (event_id,),
            ).fetchone()
            if event_row is None:
                abort(404)
            effective_status = compute_effective_event_status(
                event_row["event_date"], event_row["status"]
            )
            if effective_status == "Cancelled":
                flash("This event is already cancelled.", "info")
            elif effective_status == "Completed":
                flash("Completed events cannot be cancelled.", "warning")
            else:
                conn.execute(
                    "UPDATE events SET status = 'Cancelled' WHERE id = ?;",
                    (event_id,),
                )
                flash(f"Event '{event_row['title']}' has been cancelled.", "warning")

        return redirect(url_for("organizer_events"))

    @app.route("/organizer/events/<int:event_id>/complete", methods=["POST"])
    @role_required("organizer")
    def organizer_complete_event(event_id: int):
        with transaction(app.config["DATABASE"]) as conn:
            sync_past_events_status(conn)
            event_row = conn.execute(
                "SELECT id, title, event_date, start_time, status FROM events WHERE id = ?;",
                (event_id,),
            ).fetchone()
            if event_row is None:
                abort(404)
            effective_status = compute_effective_event_status(
                event_row["event_date"], event_row["status"]
            )
            if effective_status == "Cancelled":
                flash("Cancelled events cannot be marked completed.", "warning")
            elif effective_status == "Completed":
                flash("This event is already marked completed.", "info")
            elif not has_event_started(event_row["event_date"], event_row["start_time"]):
                flash(
                    "An event can only be marked completed after its scheduled start time.",
                    "warning",
                )
            else:
                conn.execute(
                    "UPDATE events SET status = 'Completed' WHERE id = ?;",
                    (event_id,),
                )
                flash(
                    f"Event '{event_row['title']}' marked as Completed.",
                    "success",
                )

        return redirect(url_for("organizer_events"))

    @app.route("/organizer/events/<int:event_id>/delete", methods=["POST"])
    @role_required("organizer")
    def organizer_delete_event(event_id: int):
        with transaction(app.config["DATABASE"]) as conn:
            event_row = conn.execute(
                "SELECT id, title FROM events WHERE id = ?;", (event_id,)
            ).fetchone()
            if event_row is None:
                abort(404)

            reg_count = conn.execute(
                "SELECT COUNT(*) AS total FROM registrations WHERE event_id = ?;",
                (event_id,),
            ).fetchone()["total"]

            if reg_count > 0:
                flash(
                    f"Cannot delete '{event_row['title']}' because {reg_count} registration record(s) exist. Cancel the event instead to preserve history.",
                    "danger",
                )
            else:
                conn.execute("DELETE FROM event_covers WHERE event_id = ?;", (event_id,))
                conn.execute("DELETE FROM events WHERE id = ?;", (event_id,))
                flash(
                    f"Event '{event_row['title']}' deleted successfully.",
                    "success",
                )

        return redirect(url_for("organizer_events"))

    @app.route("/student/events")
    @role_required("student")
    def student_browse_events():
        category_filter = request.args.get("category", "").strip()
        search_query = request.args.get("q", "").strip()
        venue_filter = request.args.get("venue", "").strip()
        date_filter = request.args.get("date", "").strip()
        if date_filter and parse_iso_date(date_filter) is None:
            date_filter = ""
        sort_mode = request.args.get("sort", "upcoming").strip()
        if sort_mode not in ("upcoming", "trending", "popular", "recent"):
            sort_mode = "upcoming"
        today_str = date.today().isoformat()

        with transaction(app.config["DATABASE"]) as conn:
            sync_past_events_status(conn)
            student = _get_student_for_user(conn, g.current_user["id"])
            if student is None:
                abort(403)

            clauses = ["e.status = 'Upcoming'"]
            params: list[Any] = [student["id"]]
            if category_filter in EVENT_CATEGORIES:
                clauses.append("e.category = ?")
                params.append(category_filter)
            if search_query:
                like_term = f"%{search_query}%"
                clauses.append(
                    "(LOWER(e.title) LIKE LOWER(?) OR LOWER(e.venue) LIKE LOWER(?) OR LOWER(e.description) LIKE LOWER(?))"
                )
                params.extend([like_term, like_term, like_term])
            if venue_filter:
                clauses.append("LOWER(e.venue) = LOWER(?)")
                params.append(venue_filter)
            if date_filter:
                clauses.append("e.event_date = ?")
                params.append(date_filter)

            order_sql = "e.event_date ASC, e.start_time ASC"
            if sort_mode in ("trending", "popular"):
                order_sql = "registered_count DESC, e.event_date ASC, e.start_time ASC"
            elif sort_mode == "recent":
                order_sql = "e.id DESC"

            where_sql = " AND ".join(clauses)
            rows = conn.execute(
                f"""
                SELECT e.id, e.title, e.description, e.category, e.venue,
                       e.event_date, e.start_time, e.registration_deadline,
                       e.max_participants, e.status,
                       COALESCE(MAX(ec.cover_image_url), '') AS cover_image_url,
                       COALESCE(MAX(ec.cover_hash), '') AS cover_hash,
                       COALESCE(SUM(CASE WHEN r_all.status = 'Registered' THEN 1 ELSE 0 END), 0) AS registered_count,
                       MAX(CASE WHEN r_me.status = 'Registered' THEN r_me.id ELSE NULL END) AS my_registration_id
                FROM events e
                LEFT JOIN event_covers ec ON ec.event_id = e.id
                LEFT JOIN registrations r_all ON r_all.event_id = e.id
                LEFT JOIN registrations r_me ON r_me.event_id = e.id AND r_me.student_id = ?
                WHERE {where_sql}
                GROUP BY e.id
                ORDER BY {order_sql};
                """,
                params,
            ).fetchall()

            venues_rows = conn.execute(
                "SELECT DISTINCT venue FROM events WHERE status = 'Upcoming' ORDER BY venue ASC;"
            ).fetchall()
            title_rows = conn.execute(
                "SELECT title FROM events WHERE status = 'Upcoming' ORDER BY event_date ASC LIMIT 12;"
            ).fetchall()

        events_list = []
        for row in rows:
            item = dict(row)
            item["status"] = compute_effective_event_status(
                item["event_date"], item["status"]
            )
            item["remaining_seats"] = max(
                0, item["max_participants"] - item["registered_count"]
            )
            item["fill_pct"] = min(
                100,
                round((item["registered_count"] * 100) / max(1, item["max_participants"])),
            )
            item["deadline_passed"] = today_str > item["registration_deadline"]
            events_list.append(item)

        trending_events = sorted(
            events_list,
            key=lambda x: (-x["registered_count"], x["event_date"]),
        )[:6]

        return render_template(
            "browse_events.html",
            active_nav="browse_events",
            events=events_list,
            trending_events=trending_events,
            categories=EVENT_CATEGORIES,
            venues=[r["venue"] for r in venues_rows],
            suggestions=[r["title"] for r in title_rows],
            filters={
                "category": category_filter,
                "q": search_query,
                "venue": venue_filter,
                "date": date_filter,
                "sort": sort_mode,
            },
        )

    @app.route("/student/events/<int:event_id>")
    @role_required("student")
    def student_event_detail(event_id: int):
        today_str = date.today().isoformat()
        with transaction(app.config["DATABASE"]) as conn:
            sync_past_events_status(conn)
            student = _get_student_for_user(conn, g.current_user["id"])
            if student is None:
                abort(403)

            row = conn.execute(
                """
                SELECT e.id, e.title, e.description, e.category, e.venue,
                       e.event_date, e.start_time, e.registration_deadline,
                       e.max_participants, e.status, e.created_by, e.created_at,
                       COALESCE(MAX(ec.cover_image_url), '') AS cover_image_url,
                       COALESCE(MAX(ec.cover_hash), '') AS cover_hash,
                       COALESCE(NULLIF(u.full_name, ''), u.username) AS organizer_name,
                       COALESCE(SUM(CASE WHEN r_all.status = 'Registered' THEN 1 ELSE 0 END), 0) AS registered_count,
                       MAX(CASE WHEN r_me.status = 'Registered' THEN r_me.id ELSE NULL END) AS my_registration_id,
                       MAX(CASE WHEN r_me.student_id = ? THEN r_me.status ELSE NULL END) AS my_registration_status
                FROM events e
                JOIN users u ON u.id = e.created_by
                LEFT JOIN event_covers ec ON ec.event_id = e.id
                LEFT JOIN registrations r_all ON r_all.event_id = e.id
                LEFT JOIN registrations r_me ON r_me.event_id = e.id AND r_me.student_id = ?
                WHERE e.id = ?
                GROUP BY e.id, u.id;
                """,
                (student["id"], student["id"], event_id),
            ).fetchone()
            if row is None:
                abort(404)

            related_rows = conn.execute(
                """
                SELECT e.id, e.title, e.category, e.venue, e.event_date, e.start_time,
                       e.max_participants, e.status,
                       COALESCE(MAX(ec.cover_image_url), '') AS cover_image_url,
                       COALESCE(MAX(ec.cover_hash), '') AS cover_hash,
                       COALESCE(SUM(CASE WHEN r.status = 'Registered' THEN 1 ELSE 0 END), 0) AS registered_count
                FROM events e
                LEFT JOIN event_covers ec ON ec.event_id = e.id
                LEFT JOIN registrations r ON r.event_id = e.id
                WHERE e.status = 'Upcoming' AND e.id != ?
                GROUP BY e.id
                ORDER BY CASE WHEN e.category = ? THEN 0 ELSE 1 END, e.event_date ASC
                LIMIT 6;
                """,
                (event_id, row["category"]),
            ).fetchall()

        event_item = dict(row)
        event_item["status"] = compute_effective_event_status(
            event_item["event_date"], event_item["status"]
        )
        event_item["remaining_seats"] = max(
            0, event_item["max_participants"] - event_item["registered_count"]
        )
        event_item["fill_pct"] = min(
            100,
            round((event_item["registered_count"] * 100) / max(1, event_item["max_participants"])),
        )
        event_item["deadline_passed"] = (
            today_str > event_item["registration_deadline"]
        )

        related_events = []
        for r in related_rows:
            rel = dict(r)
            rel["remaining_seats"] = max(0, rel["max_participants"] - rel["registered_count"])
            related_events.append(rel)

        return render_template(
            "event_detail.html",
            active_nav="browse_events",
            event=event_item,
            related_events=related_events,
        )

    @app.route("/student/events/<int:event_id>/register", methods=["POST"])
    @role_required("student")
    def student_register_event(event_id: int):
        today_str = date.today().isoformat()
        next_url = request.form.get("next") or url_for("student_browse_events")
        if not next_url.startswith("/"):
            next_url = url_for("student_browse_events")

        with transaction(app.config["DATABASE"]) as conn:
            sync_past_events_status(conn)
            student = _get_student_for_user(conn, g.current_user["id"])
            if student is None:
                abort(403)

            event_row = lock_event_for_registration(conn, event_id)
            if event_row is None:
                abort(404)

            effective_status = compute_effective_event_status(
                event_row["event_date"], event_row["status"]
            )
            if effective_status != "Upcoming":
                flash(
                    f"Registration is closed because this event is {effective_status.lower()}.",
                    "danger",
                )
                return redirect(next_url)

            if today_str > event_row["registration_deadline"]:
                flash(
                    "Registration failed: the registration deadline for this event has passed.",
                    "danger",
                )
                return redirect(next_url)

            existing_reg = conn.execute(
                """
                SELECT id, status
                FROM registrations
                WHERE student_id = ? AND event_id = ?;
                """,
                (student["id"], event_id),
            ).fetchone()
            if existing_reg and existing_reg["status"] == "Registered":
                flash("You are already registered for this event.", "warning")
                return redirect(next_url)

            active_seats = conn.execute(
                """
                SELECT COUNT(*) AS total
                FROM registrations
                WHERE event_id = ? AND status = 'Registered';
                """,
                (event_id,),
            ).fetchone()["total"]

            if active_seats >= event_row["max_participants"]:
                flash(
                    "Registration failed: all seats for this event are currently full.",
                    "danger",
                )
                return redirect(next_url)

            now_ts = local_timestamp()
            if existing_reg:
                conn.execute(
                    """
                    UPDATE registrations
                    SET status = 'Registered', registered_at = ?
                    WHERE id = ?;
                    """,
                    (now_ts, existing_reg["id"]),
                )
            else:
                conn.execute(
                    """
                    INSERT INTO registrations (student_id, event_id, status, registered_at)
                    VALUES (?, ?, 'Registered', ?);
                    """,
                    (student["id"], event_id, now_ts),
                )

            session["_celebrate_booking"] = event_row["title"]
            flash(
                f"Successfully registered for '{event_row['title']}'.",
                "success",
            )

        return redirect(next_url)

    @app.route("/student/registrations")
    @role_required("student")
    def student_registrations():
        today_str = date.today().isoformat()
        with transaction(app.config["DATABASE"]) as conn:
            sync_past_events_status(conn)
            student = _get_student_for_user(conn, g.current_user["id"])
            if student is None:
                abort(403)

            rows = conn.execute(
                """
                SELECT r.id AS registration_id, r.status AS registration_status,
                       r.registered_at, e.id AS event_id, e.title, e.category,
                       e.venue, e.event_date, e.start_time, e.registration_deadline,
                       e.status AS event_status,
                       ea.status AS attendance_status
                FROM registrations r
                JOIN events e ON e.id = r.event_id
                LEFT JOIN event_attendance ea ON ea.registration_id = r.id
                WHERE r.student_id = ?
                ORDER BY e.event_date DESC, r.registered_at DESC;
                """,
                (student["id"],),
            ).fetchall()

        registrations_list = []
        for row in rows:
            item = dict(row)
            item["event_status"] = compute_effective_event_status(
                item["event_date"], item["event_status"]
            )
            item["can_cancel"] = (
                item["registration_status"] == "Registered"
                and item["event_status"] == "Upcoming"
                and today_str <= item["registration_deadline"]
                and item["attendance_status"] is None
            )
            registrations_list.append(item)

        return render_template(
            "my_registrations.html",
            active_nav="my_registrations",
            student=dict(student),
            registrations=registrations_list,
        )

    @app.route("/student/registrations/<int:reg_id>/cancel", methods=["POST"])
    @role_required("student")
    def student_cancel_registration(reg_id: int):
        today_str = date.today().isoformat()
        next_url = request.form.get("next") or url_for("student_registrations")
        if not next_url.startswith("/"):
            next_url = url_for("student_registrations")

        with transaction(app.config["DATABASE"]) as conn:
            sync_past_events_status(conn)
            student = _get_student_for_user(conn, g.current_user["id"])
            if student is None:
                abort(403)

            reg = conn.execute(
                """
                SELECT r.id, r.student_id, r.status AS reg_status,
                       e.title, e.event_date, e.registration_deadline, e.status AS event_status
                FROM registrations r
                JOIN events e ON e.id = r.event_id
                WHERE r.id = ?;
                """,
                (reg_id,),
            ).fetchone()
            if reg is None:
                abort(404)
            if reg["student_id"] != student["id"]:
                abort(403)

            effective_status = compute_effective_event_status(
                reg["event_date"], reg["event_status"]
            )
            attendance_row = conn.execute(
                "SELECT id FROM event_attendance WHERE registration_id = ?;",
                (reg_id,),
            ).fetchone()

            if reg["reg_status"] == "Cancelled":
                flash("This registration is already cancelled.", "info")
            elif effective_status != "Upcoming":
                flash(
                    f"Cannot cancel registration for a {effective_status.lower()} event.",
                    "danger",
                )
            elif today_str > reg["registration_deadline"]:
                flash(
                    "Cancellation failed: the registration deadline has already passed.",
                    "danger",
                )
            elif attendance_row is not None:
                flash(
                    "Cannot cancel a registration after attendance has been recorded.",
                    "danger",
                )
            else:
                conn.execute(
                    """
                    UPDATE registrations
                    SET status = 'Cancelled'
                    WHERE id = ? AND student_id = ?;
                    """,
                    (reg_id, student["id"]),
                )
                flash(
                    f"Your registration for '{reg['title']}' has been cancelled.",
                    "info",
                )

        return redirect(next_url)

    @app.route("/organizer/registrations")
    @role_required("organizer")
    def organizer_registrations():
        selected_event_id = request.args.get("event_id", "").strip()
        search_query = request.args.get("q", "").strip()

        with transaction(app.config["DATABASE"]) as conn:
            sync_past_events_status(conn)
            events_rows = conn.execute(
                """
                SELECT e.id, e.title, e.category, e.event_date, e.start_time,
                       e.venue, e.max_participants, e.status,
                       COALESCE(SUM(CASE WHEN r.status = 'Registered' THEN 1 ELSE 0 END), 0) AS registered_count
                FROM events e
                LEFT JOIN registrations r ON r.event_id = e.id
                GROUP BY e.id
                ORDER BY e.event_date DESC, e.start_time ASC;
                """
            ).fetchall()

        if selected_event_id.isdigit():
            return redirect(
                url_for(
                    "organizer_event_registrations",
                    event_id=int(selected_event_id),
                    q=search_query,
                )
            )

        matching_regs: list[dict[str, Any]] = []
        if search_query:
            like_term = f"%{search_query}%"
            conn = get_db_connection(app.config["DATABASE"])
            try:
                rows = conn.execute(
                    """
                    SELECT r.id AS registration_id, r.status AS registration_status,
                           r.registered_at, e.id AS event_id, e.title AS event_title,
                           e.event_date, s.full_name, s.roll_number, s.department,
                           s.year, s.is_active AS student_active,
                           ea.status AS attendance_status
                    FROM registrations r
                    JOIN events e ON e.id = r.event_id
                    JOIN students s ON s.id = r.student_id
                    LEFT JOIN event_attendance ea ON ea.registration_id = r.id
                    WHERE LOWER(s.full_name) LIKE LOWER(?) OR LOWER(s.roll_number) LIKE LOWER(?)
                    ORDER BY e.event_date DESC, r.registered_at DESC;
                    """,
                    (like_term, like_term),
                ).fetchall()
                matching_regs = [dict(r) for r in rows]
            finally:
                conn.close()

        events_list = []
        for row in events_rows:
            item = dict(row)
            item["status"] = compute_effective_event_status(
                item["event_date"], item["status"]
            )
            events_list.append(item)

        return render_template(
            "event_registrations.html",
            active_nav="registrations",
            event=None,
            events=events_list,
            registrations=matching_regs,
            search_query=search_query,
        )

    @app.route("/organizer/events/<int:event_id>/registrations")
    @role_required("organizer")
    def organizer_event_registrations(event_id: int):
        search_query = request.args.get("q", "").strip()

        with transaction(app.config["DATABASE"]) as conn:
            sync_past_events_status(conn)
            event_row = conn.execute(
                "SELECT * FROM events WHERE id = ?;", (event_id,)
            ).fetchone()
            if event_row is None:
                abort(404)

            events_rows = conn.execute(
                """
                SELECT e.id, e.title, e.category, e.event_date, e.start_time,
                       e.venue, e.max_participants, e.status,
                       COALESCE(SUM(CASE WHEN r.status = 'Registered' THEN 1 ELSE 0 END), 0) AS registered_count
                FROM events e
                LEFT JOIN registrations r ON r.event_id = e.id
                GROUP BY e.id
                ORDER BY e.event_date DESC, e.start_time ASC;
                """
            ).fetchall()

            params: list[Any] = [event_id]
            search_sql = ""
            if search_query:
                like_term = f"%{search_query}%"
                search_sql = "AND (LOWER(s.full_name) LIKE LOWER(?) OR LOWER(s.roll_number) LIKE LOWER(?))"
                params.extend([like_term, like_term])

            reg_rows = conn.execute(
                f"""
                SELECT r.id AS registration_id, r.status AS registration_status,
                       r.registered_at, s.id AS student_id, s.full_name,
                       s.roll_number, s.department, s.year, s.is_active AS student_active,
                       ea.status AS attendance_status
                FROM registrations r
                JOIN students s ON s.id = r.student_id
                LEFT JOIN event_attendance ea ON ea.registration_id = r.id
                WHERE r.event_id = ?
                  {search_sql}
                ORDER BY r.registered_at DESC, s.roll_number ASC;
                """,
                params,
            ).fetchall()

        event_dict = dict(event_row)
        event_dict["status"] = compute_effective_event_status(
            event_dict["event_date"], event_dict["status"]
        )
        events_list = []
        for row in events_rows:
            item = dict(row)
            item["status"] = compute_effective_event_status(
                item["event_date"], item["status"]
            )
            events_list.append(item)

        return render_template(
            "event_registrations.html",
            active_nav="registrations",
            event=event_dict,
            events=events_list,
            registrations=[dict(r) for r in reg_rows],
            search_query=search_query,
        )

    @app.route("/organizer/registrations/<int:reg_id>/remove", methods=["POST"])
    @role_required("organizer")
    def organizer_remove_registration(reg_id: int):
        with transaction(app.config["DATABASE"]) as conn:
            reg = conn.execute(
                """
                SELECT r.id, r.event_id, s.full_name
                FROM registrations r
                JOIN students s ON s.id = r.student_id
                WHERE r.id = ?;
                """,
                (reg_id,),
            ).fetchone()
            if reg is None:
                abort(404)

            att = conn.execute(
                "SELECT id FROM event_attendance WHERE registration_id = ?;",
                (reg_id,),
            ).fetchone()
            if att is not None:
                flash(
                    f"Cannot remove {reg['full_name']}'s registration because attendance has already been recorded.",
                    "danger",
                )
            else:
                conn.execute("DELETE FROM registrations WHERE id = ?;", (reg_id,))
                flash(
                    f"Registration for '{reg['full_name']}' removed successfully.",
                    "success",
                )

        return redirect(
            url_for("organizer_event_registrations", event_id=reg["event_id"])
        )

    @app.route("/organizer/attendance", methods=["GET", "POST"])
    @role_required("organizer")
    def organizer_attendance():
        raw_event_id = (
            request.form.get("event_id")
            if request.method == "POST"
            else request.args.get("event_id", "")
        ).strip()
        selected_event_id = int(raw_event_id) if raw_event_id.isdigit() else None

        if request.method == "POST":
            if selected_event_id is None:
                flash("Please select an event before saving attendance.", "danger")
                return redirect(url_for("organizer_attendance"))

            with transaction(app.config["DATABASE"]) as conn:
                sync_past_events_status(conn)
                event_row = conn.execute(
                    "SELECT * FROM events WHERE id = ?;", (selected_event_id,)
                ).fetchone()
                if event_row is None:
                    abort(404)

                effective_status = compute_effective_event_status(
                    event_row["event_date"], event_row["status"]
                )
                if effective_status == "Cancelled":
                    flash("Attendance cannot be marked for a cancelled event.", "danger")
                    return redirect(
                        url_for("organizer_attendance", event_id=selected_event_id)
                    )
                if not has_event_started(
                    event_row["event_date"], event_row["start_time"]
                ):
                    flash(
                        "Attendance can only be marked after the event has started.",
                        "danger",
                    )
                    return redirect(
                        url_for("organizer_attendance", event_id=selected_event_id)
                    )

                registered_rows = conn.execute(
                    """
                    SELECT id FROM registrations
                    WHERE event_id = ? AND status = 'Registered';
                    """,
                    (selected_event_id,),
                ).fetchall()

                if not registered_rows:
                    flash(
                        "No registered students found for this event.",
                        "warning",
                    )
                    return redirect(
                        url_for("organizer_attendance", event_id=selected_event_id)
                    )

                updates: list[tuple[int, str]] = []
                for reg_row in registered_rows:
                    reg_id = reg_row["id"]
                    status_val = request.form.get(f"attendance_{reg_id}", "").strip()
                    if status_val not in ("Present", "Absent"):
                        flash(
                            "Please mark every registered student as either Present or Absent before saving.",
                            "danger",
                        )
                        return redirect(
                            url_for("organizer_attendance", event_id=selected_event_id)
                        )
                    updates.append((reg_id, status_val))

                now_ts = local_timestamp()
                present_count = 0
                for reg_id, status_val in updates:
                    if status_val == "Present":
                        present_count += 1
                    conn.execute(
                        """
                        INSERT INTO event_attendance (registration_id, status, marked_by, marked_at)
                        VALUES (?, ?, ?, ?)
                        ON CONFLICT(registration_id) DO UPDATE SET
                            status = excluded.status,
                            marked_by = excluded.marked_by,
                            marked_at = excluded.marked_at;
                        """,
                        (reg_id, status_val, g.current_user["id"], now_ts),
                    )

            flash(
                f"Attendance saved for '{event_row['title']}': {present_count} Present, "
                f"{len(updates) - present_count} Absent.",
                "success",
            )
            return redirect(
                url_for("organizer_attendance", event_id=selected_event_id)
            )

        with transaction(app.config["DATABASE"]) as conn:
            sync_past_events_status(conn)
            events_rows = conn.execute(
                """
                SELECT e.id, e.title, e.category, e.event_date, e.start_time, e.venue, e.status,
                       COALESCE(SUM(CASE WHEN r.status = 'Registered' THEN 1 ELSE 0 END), 0) AS registered_count
                FROM events e
                LEFT JOIN registrations r ON r.event_id = e.id
                WHERE e.status != 'Cancelled'
                GROUP BY e.id
                ORDER BY e.event_date DESC, e.start_time ASC;
                """
            ).fetchall()

            selected_event = None
            attendees: list[dict[str, Any]] = []
            if selected_event_id is not None:
                ev_row = conn.execute(
                    "SELECT * FROM events WHERE id = ?;", (selected_event_id,)
                ).fetchone()
                if ev_row is None:
                    abort(404)
                selected_event = dict(ev_row)
                selected_event["status"] = compute_effective_event_status(
                    selected_event["event_date"], selected_event["status"]
                )
                selected_event["has_started"] = has_event_started(
                    selected_event["event_date"], selected_event["start_time"]
                )

                att_rows = conn.execute(
                    """
                    SELECT r.id AS registration_id, s.id AS student_id,
                           s.full_name, s.roll_number, s.department, s.year,
                           ea.status AS attendance_status, ea.marked_at,
                           COALESCE(NULLIF(u.full_name, ''), u.username) AS marked_by_name
                    FROM registrations r
                    JOIN students s ON s.id = r.student_id
                    LEFT JOIN event_attendance ea ON ea.registration_id = r.id
                    LEFT JOIN users u ON u.id = ea.marked_by
                    WHERE r.event_id = ? AND r.status = 'Registered'
                    ORDER BY s.roll_number ASC, s.full_name ASC;
                    """,
                    (selected_event_id,),
                ).fetchall()
                attendees = [dict(row) for row in att_rows]

        events_list = []
        for row in events_rows:
            item = dict(row)
            item["status"] = compute_effective_event_status(
                item["event_date"], item["status"]
            )
            item["has_started"] = has_event_started(
                item["event_date"], item["start_time"]
            )
            events_list.append(item)

        present_total = sum(1 for a in attendees if a["attendance_status"] == "Present")
        absent_total = sum(1 for a in attendees if a["attendance_status"] == "Absent")

        return render_template(
            "attendance.html",
            active_nav="attendance",
            events=events_list,
            selected_event=selected_event,
            attendees=attendees,
            present_total=present_total,
            absent_total=absent_total,
        )

    @app.route("/student/dashboard")
    @role_required("student")
    def student_dashboard():
        with transaction(app.config["DATABASE"]) as conn:
            sync_past_events_status(conn)
            student = _get_student_for_user(conn, g.current_user["id"])
            if student is None:
                abort(403)

            total_registered = conn.execute(
                """
                SELECT COUNT(*) AS total
                FROM registrations
                WHERE student_id = ? AND status = 'Registered';
                """,
                (student["id"],),
            ).fetchone()["total"]

            events_attended = conn.execute(
                """
                SELECT COUNT(*) AS total
                FROM registrations r
                JOIN event_attendance ea ON ea.registration_id = r.id
                WHERE r.student_id = ? AND r.status = 'Registered' AND ea.status = 'Present';
                """,
                (student["id"],),
            ).fetchone()["total"]

            certificates_count = conn.execute(
                """
                SELECT COUNT(*) AS total
                FROM registrations r
                JOIN events e ON e.id = r.event_id
                JOIN event_attendance ea ON ea.registration_id = r.id
                WHERE r.student_id = ? AND r.status = 'Registered'
                  AND ea.status = 'Present' AND e.status = 'Completed';
                """,
                (student["id"],),
            ).fetchone()["total"]

            cat_rows = conn.execute(
                """
                SELECT e.category, COUNT(*) AS cnt
                FROM registrations r
                JOIN events e ON e.id = r.event_id
                WHERE r.student_id = ? AND r.status = 'Registered'
                GROUP BY e.category
                ORDER BY cnt DESC;
                """,
                (student["id"],),
            ).fetchall()

            upcoming_rows = conn.execute(
                """
                SELECT r.id AS registration_id, e.id AS event_id, e.title,
                       e.category, e.venue, e.event_date, e.start_time, e.status
                FROM registrations r
                JOIN events e ON e.id = r.event_id
                WHERE r.student_id = ? AND r.status = 'Registered' AND e.status = 'Upcoming'
                ORDER BY e.event_date ASC, e.start_time ASC;
                """,
                (student["id"],),
            ).fetchall()

        upcoming_events = []
        for row in upcoming_rows:
            item = dict(row)
            item["status"] = compute_effective_event_status(
                item["event_date"], item["status"]
            )
            if item["status"] == "Upcoming":
                upcoming_events.append(item)

        student_chart_data = {
            "type": "bar",
            "data": {
                "labels": [r["category"] for r in cat_rows],
                "datasets": [
                    {
                        "label": "Registered Events",
                        "data": [r["cnt"] for r in cat_rows],
                        "backgroundColor": "#9257FF",
                        "borderRadius": 8,
                    }
                ],
            },
            "options": {
                "scales": {
                    "y": {"beginAtZero": True, "ticks": {"precision": 0}}
                }
            },
        }

        return render_template(
            "student_dashboard.html",
            active_nav="dashboard",
            student=dict(student),
            stats={
                "total_registered": total_registered,
                "events_attended": events_attended,
                "upcoming_registered": len(upcoming_events),
                "certificates_count": certificates_count,
            },
            upcoming_events=upcoming_events,
            student_chart_json=json.dumps(student_chart_data),
        )

    @app.route("/student/certificates")
    @role_required("student")
    def student_certificates():
        with transaction(app.config["DATABASE"]) as conn:
            sync_past_events_status(conn)
            student = _get_student_for_user(conn, g.current_user["id"])
            if student is None:
                abort(403)

            rows = conn.execute(
                """
                SELECT r.id AS registration_id, e.id AS event_id, e.title,
                       e.category, e.venue, e.event_date, e.status AS event_status,
                       COALESCE(NULLIF(org.full_name, ''), org.username) AS organizer_name,
                       ea.marked_at
                FROM registrations r
                JOIN events e ON e.id = r.event_id
                JOIN users org ON org.id = e.created_by
                JOIN event_attendance ea ON ea.registration_id = r.id
                WHERE r.student_id = ?
                  AND r.status = 'Registered'
                  AND ea.status = 'Present'
                  AND e.status = 'Completed'
                ORDER BY e.event_date DESC, e.title ASC;
                """,
                (student["id"],),
            ).fetchall()

        certificates_list = []
        for row in rows:
            item = dict(row)
            if (
                compute_effective_event_status(
                    item["event_date"], item["event_status"]
                )
                == "Completed"
            ):
                certificates_list.append(item)

        return render_template(
            "my_certificates.html",
            active_nav="certificates",
            student=dict(student),
            certificates=certificates_list,
        )

    @app.route("/student/certificates/<int:reg_id>")
    @role_required("student")
    def student_certificate_view(reg_id: int):
        with transaction(app.config["DATABASE"]) as conn:
            sync_past_events_status(conn)
            student = _get_student_for_user(conn, g.current_user["id"])
            if student is None:
                abort(403)

            row = conn.execute(
                """
                SELECT r.id AS registration_id, r.student_id, r.status AS reg_status,
                       s.full_name AS student_name, s.roll_number, s.department, s.year,
                       e.title AS event_title, e.category, e.venue, e.event_date,
                       e.status AS event_status,
                       COALESCE(NULLIF(org.full_name, ''), org.username) AS organizer_name,
                       ea.status AS attendance_status
                FROM registrations r
                JOIN students s ON s.id = r.student_id
                JOIN events e ON e.id = r.event_id
                JOIN users org ON org.id = e.created_by
                LEFT JOIN event_attendance ea ON ea.registration_id = r.id
                WHERE r.id = ?;
                """,
                (reg_id,),
            ).fetchone()

        if row is None:
            abort(404)
        if row["student_id"] != student["id"]:
            abort(403)

        effective_status = compute_effective_event_status(
            row["event_date"], row["event_status"]
        )
        if (
            row["reg_status"] != "Registered"
            or effective_status != "Completed"
            or row["attendance_status"] != "Present"
        ):
            return (
                render_template(
                    "error.html",
                    status_code=403,
                    error_title="Certificate Unavailable",
                    error_message="Certificates are only issued to Present students after the event is marked Completed.",
                ),
                403,
            )

        return render_template("certificate.html", cert=dict(row))

    @app.route("/organizer/reports")
    @role_required("organizer")
    def organizer_reports():
        filters = _extract_report_filters(request.args)
        where_sql, params = _build_report_where(filters)

        with transaction(app.config["DATABASE"]) as conn:
            sync_past_events_status(conn)

            all_events = conn.execute(
                "SELECT id, title, event_date FROM events ORDER BY event_date DESC, title ASC;"
            ).fetchall()
            all_departments = conn.execute(
                "SELECT DISTINCT department FROM students ORDER BY department ASC;"
            ).fetchall()

            detail_rows = conn.execute(
                f"""
                SELECT e.title AS event_title, e.category, e.event_date,
                       s.full_name AS student_name, s.roll_number, s.department,
                       r.status AS registration_status,
                       COALESCE(ea.status, 'Not Marked') AS attendance_status
                FROM registrations r
                JOIN events e ON e.id = r.event_id
                JOIN students s ON s.id = r.student_id
                LEFT JOIN event_attendance ea ON ea.registration_id = r.id
                {where_sql}
                ORDER BY e.event_date DESC, e.title ASC, s.roll_number ASC;
                """,
                params,
            ).fetchall()

            if filters["department"]:
                event_summary_rows = conn.execute(
                    f"""
                    SELECT e.id, e.title, e.category, e.event_date, e.max_participants, e.status,
                           SUM(CASE WHEN r.status = 'Registered' THEN 1 ELSE 0 END) AS registered_count,
                           SUM(CASE WHEN r.status = 'Cancelled' THEN 1 ELSE 0 END) AS cancelled_count,
                           SUM(CASE WHEN r.status = 'Registered' AND ea.status = 'Present' THEN 1 ELSE 0 END) AS present_count,
                           SUM(CASE WHEN r.status = 'Registered' AND ea.status = 'Absent' THEN 1 ELSE 0 END) AS absent_count
                    FROM registrations r
                    JOIN events e ON e.id = r.event_id
                    JOIN students s ON s.id = r.student_id
                    LEFT JOIN event_attendance ea ON ea.registration_id = r.id
                    {where_sql}
                    GROUP BY e.id
                    ORDER BY e.event_date DESC, e.title ASC;
                    """,
                    params,
                ).fetchall()
            else:
                ev_clauses: list[str] = []
                ev_params: list[Any] = []
                if filters["event_id"]:
                    ev_clauses.append("e.id = ?")
                    ev_params.append(int(filters["event_id"]))
                if filters["category"]:
                    ev_clauses.append("e.category = ?")
                    ev_params.append(filters["category"])
                if filters["date_from"]:
                    ev_clauses.append("e.event_date >= ?")
                    ev_params.append(filters["date_from"])
                if filters["date_to"]:
                    ev_clauses.append("e.event_date <= ?")
                    ev_params.append(filters["date_to"])
                ev_where = f"WHERE {' AND '.join(ev_clauses)}" if ev_clauses else ""

                event_summary_rows = conn.execute(
                    f"""
                    SELECT e.id, e.title, e.category, e.event_date, e.max_participants, e.status,
                           COALESCE(SUM(CASE WHEN r.status = 'Registered' THEN 1 ELSE 0 END), 0) AS registered_count,
                           COALESCE(SUM(CASE WHEN r.status = 'Cancelled' THEN 1 ELSE 0 END), 0) AS cancelled_count,
                           COALESCE(SUM(CASE WHEN r.status = 'Registered' AND ea.status = 'Present' THEN 1 ELSE 0 END), 0) AS present_count,
                           COALESCE(SUM(CASE WHEN r.status = 'Registered' AND ea.status = 'Absent' THEN 1 ELSE 0 END), 0) AS absent_count
                    FROM events e
                    LEFT JOIN registrations r ON r.event_id = e.id
                    LEFT JOIN event_attendance ea ON ea.registration_id = r.id
                    {ev_where}
                    GROUP BY e.id
                    ORDER BY e.event_date DESC, e.title ASC;
                    """,
                    ev_params,
                ).fetchall()

            student_summary_rows = conn.execute(
                f"""
                SELECT s.id, s.full_name, s.roll_number, s.department, s.year, s.is_active,
                       SUM(CASE WHEN r.status = 'Registered' THEN 1 ELSE 0 END) AS registered_count,
                       SUM(CASE WHEN r.status = 'Registered' AND ea.status = 'Present' THEN 1 ELSE 0 END) AS present_count
                FROM registrations r
                JOIN events e ON e.id = r.event_id
                JOIN students s ON s.id = r.student_id
                LEFT JOIN event_attendance ea ON ea.registration_id = r.id
                {where_sql}
                GROUP BY s.id
                ORDER BY present_count DESC, registered_count DESC, s.roll_number ASC;
                """,
                params,
            ).fetchall()

        event_summaries = []
        total_reg_sum = 0
        total_present_sum = 0
        cat_reg_totals: dict[str, int] = {}
        for row in event_summary_rows:
            item = dict(row)
            item["status"] = compute_effective_event_status(
                item["event_date"], item["status"]
            )
            item["unmarked_count"] = max(
                0, item["registered_count"] - item["present_count"] - item["absent_count"]
            )
            total_reg_sum += item["registered_count"]
            total_present_sum += item["present_count"]
            cat_reg_totals[item["category"]] = (
                cat_reg_totals.get(item["category"], 0) + item["registered_count"]
            )
            event_summaries.append(item)

        attendance_rate_pct = (
            round((total_present_sum * 100) / total_reg_sum) if total_reg_sum > 0 else 0
        )
        reports_perf_chart = {
            "type": "bar",
            "data": {
                "labels": [r["title"][:28] for r in event_summaries[:10]],
                "datasets": [
                    {
                        "label": "Registered",
                        "data": [r["registered_count"] for r in event_summaries[:10]],
                        "backgroundColor": "#9257FF",
                        "borderRadius": 6,
                    },
                    {
                        "label": "Present",
                        "data": [r["present_count"] for r in event_summaries[:10]],
                        "backgroundColor": "#22C55E",
                        "borderRadius": 6,
                    },
                    {
                        "label": "Absent",
                        "data": [r["absent_count"] for r in event_summaries[:10]],
                        "backgroundColor": "#EF4444",
                        "borderRadius": 6,
                    },
                ],
            },
            "options": {
                "scales": {
                    "y": {"beginAtZero": True, "ticks": {"precision": 0}}
                }
            },
        }
        reports_cat_chart = {
            "type": "doughnut",
            "data": {
                "labels": list(cat_reg_totals.keys()),
                "datasets": [
                    {
                        "data": list(cat_reg_totals.values()),
                        "backgroundColor": [
                            "#9257FF",
                            "#6935D5",
                            "#B18AFF",
                            "#38BDF8",
                            "#22C55E",
                        ],
                        "borderColor": "#19132A",
                        "borderWidth": 2,
                    }
                ],
            },
            "options": {"cutout": "64%"},
        }

        return render_template(
            "reports.html",
            active_nav="reports",
            filters=filters,
            categories=EVENT_CATEGORIES,
            events=[dict(r) for r in all_events],
            departments=[r["department"] for r in all_departments],
            records=[dict(r) for r in detail_rows],
            event_summaries=event_summaries,
            student_summaries=[dict(r) for r in student_summary_rows],
            analytics={
                "events_count": len(event_summaries),
                "total_registered": total_reg_sum,
                "total_present": total_present_sum,
                "attendance_rate_pct": attendance_rate_pct,
                "participants_count": len(student_summary_rows),
            },
            reports_perf_chart_json=json.dumps(reports_perf_chart),
            reports_cat_chart_json=json.dumps(reports_cat_chart),
        )

    @app.route("/organizer/reports/export")
    @role_required("organizer")
    def organizer_reports_export():
        filters = _extract_report_filters(request.args)
        where_sql, params = _build_report_where(filters)

        with transaction(app.config["DATABASE"]) as conn:
            sync_past_events_status(conn)
            rows = conn.execute(
                f"""
                SELECT e.title AS event_title, e.category, e.event_date,
                       s.full_name AS student_name, s.roll_number, s.department,
                       r.status AS registration_status,
                       COALESCE(ea.status, 'Not Marked') AS attendance_status
                FROM registrations r
                JOIN events e ON e.id = r.event_id
                JOIN students s ON s.id = r.student_id
                LEFT JOIN event_attendance ea ON ea.registration_id = r.id
                {where_sql}
                ORDER BY e.event_date DESC, e.title ASC, s.roll_number ASC;
                """,
                params,
            ).fetchall()

        output = io.StringIO()
        writer = csv.writer(output)
        writer.writerow(
            [
                "Event Title",
                "Category",
                "Event Date",
                "Student Name",
                "Roll Number",
                "Department",
                "Registration Status",
                "Attendance Status",
            ]
        )
        for row in rows:
            writer.writerow(
                [
                    _sanitize_csv_cell(row["event_title"]),
                    _sanitize_csv_cell(row["category"]),
                    _sanitize_csv_cell(row["event_date"]),
                    _sanitize_csv_cell(row["student_name"]),
                    _sanitize_csv_cell(row["roll_number"]),
                    _sanitize_csv_cell(row["department"]),
                    _sanitize_csv_cell(row["registration_status"]),
                    _sanitize_csv_cell(row["attendance_status"]),
                ]
            )

        return Response(
            output.getvalue(),
            mimetype="text/csv; charset=utf-8",
            headers={
                "Content-Disposition": 'attachment; filename="eventra_report.csv"'
            },
        )

    return app


app = create_app()

if __name__ == "__main__":
    app.run(
        host=os.environ.get("FLASK_HOST", "127.0.0.1"),
        port=int(os.environ.get("PORT", "5000")),
        debug=os.environ.get("FLASK_DEBUG") == "1",
    )
