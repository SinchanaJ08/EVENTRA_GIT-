"""Server-side validation helpers for Eventra forms and workflows."""

from __future__ import annotations

import re
from datetime import date, datetime
from urllib.parse import urlparse

USERNAME_RE = re.compile(r"^[A-Za-z0-9_.@-]{3,80}$")
ROLL_NUMBER_RE = re.compile(r"^[A-Za-z0-9/_-]{2,30}$")
MAX_EVENT_IMAGE_BYTES = 2 * 1024 * 1024  # 2 MB stored DB limit per cover image

ALLOWED_ROLES = ("organizer", "student")
ALLOWED_YEARS = (
    "1st Year",
    "2nd Year",
    "3rd Year",
    "4th Year",
    "PG 1st Year",
    "PG 2nd Year",
)
EVENT_CATEGORIES = ("Technical", "Cultural", "Sports", "Workshop", "Other")


def validate_username(username: str) -> str | None:
    """Validate username/login ID format and return an error message if invalid."""
    if not USERNAME_RE.match(username):
        return (
            "Username or login ID must be 3–80 characters and contain only letters, "
            "numbers, dots, underscores, hyphens, or @."
        )
    return None


def validate_password(password: str, confirm_password: str | None = None) -> list[str]:
    """Validate password length and optional confirmation match."""
    errors: list[str] = []
    if len(password) < 8 or len(password) > 128:
        errors.append("Password must be between 8 and 128 characters.")
    if confirm_password is not None and password != confirm_password:
        errors.append("Passwords do not match.")
    return errors


def validate_student_fields(
    full_name: str,
    roll_number: str,
    department: str,
    year: str,
    username: str,
    password: str,
    confirm_password: str,
    require_password: bool = True,
) -> list[str]:
    """Validate organizer-submitted student profile and account fields."""
    errors: list[str] = []
    if len(full_name) < 2 or len(full_name) > 100:
        errors.append("Full name must be between 2 and 100 characters.")
    if not ROLL_NUMBER_RE.match(roll_number):
        errors.append(
            "Roll number must be 2–30 characters (letters, numbers, '/', '-', or '_')."
        )
    if len(department) < 2 or len(department) > 80:
        errors.append("Department must be between 2 and 80 characters.")
    if year not in ALLOWED_YEARS:
        errors.append("Please select a valid academic year.")

    username_err = validate_username(username)
    if username_err:
        errors.append(username_err)

    if require_password or password or confirm_password:
        errors.extend(validate_password(password, confirm_password))

    return errors


def parse_iso_date(value: str) -> date | None:
    """Parse a YYYY-MM-DD date string or return None if invalid."""
    try:
        return datetime.strptime(value, "%Y-%m-%d").date()
    except ValueError:
        return None


def parse_time_hhmm(value: str) -> bool:
    """Return True if value matches 24-hour HH:MM format."""
    try:
        datetime.strptime(value, "%H:%M")
        return True
    except ValueError:
        return False


def validate_event_fields(
    title: str,
    description: str,
    category: str,
    venue: str,
    event_date_str: str,
    start_time_str: str,
    deadline_str: str,
    max_participants_raw: str,
    is_create: bool = True,
    original_event_date: str | None = None,
    min_seats_allowed: int = 1,
) -> tuple[list[str], int | None]:
    """Validate event creation/editing fields and return (errors, parsed_seat_limit)."""
    errors: list[str] = []

    if len(title) < 3 or len(title) > 150:
        errors.append("Event title must be between 3 and 150 characters.")
    if len(description) < 10 or len(description) > 2000:
        errors.append("Event description must be between 10 and 2000 characters.")
    if category not in EVENT_CATEGORIES:
        errors.append("Please select a valid event category.")
    if len(venue) < 2 or len(venue) > 150:
        errors.append("Venue must be between 2 and 150 characters.")

    parsed_event_date = parse_iso_date(event_date_str)
    if parsed_event_date is None:
        errors.append("Please enter a valid event date (YYYY-MM-DD).")

    if not parse_time_hhmm(start_time_str):
        errors.append("Please enter a valid start time (HH:MM).")

    parsed_deadline = parse_iso_date(deadline_str)
    if parsed_deadline is None:
        errors.append("Please enter a valid registration deadline (YYYY-MM-DD).")

    today = date.today()
    if parsed_event_date is not None:
        if is_create and parsed_event_date < today:
            errors.append("Event date cannot be in the past when creating an event.")
        elif (
            not is_create
            and original_event_date != event_date_str
            and parsed_event_date < today
        ):
            errors.append("Updated event date cannot be moved to the past.")

    if parsed_event_date is not None and parsed_deadline is not None:
        if parsed_deadline > parsed_event_date:
            errors.append(
                "Registration deadline must be on or before the event date."
            )

    seat_limit: int | None = None
    try:
        seat_limit = int(max_participants_raw)
        if seat_limit <= 0:
            errors.append("Maximum participants must be a positive integer.")
            seat_limit = None
        elif seat_limit < min_seats_allowed:
            errors.append(
                f"Maximum participants cannot be less than currently registered count ({min_seats_allowed})."
            )
            seat_limit = None
    except (ValueError, TypeError):
        errors.append("Maximum participants must be a valid positive integer.")

    return errors, seat_limit


def validate_cover_image_url(url: str) -> str | None:
    """Validate an optional external HTTP/HTTPS image URL and return error message if invalid."""
    if not url:
        return None
    if len(url) > 500 or any(ch.isspace() for ch in url):
        return "Cover image URL must be 500 characters or fewer with no spaces."
    parsed = urlparse(url)
    if parsed.scheme.lower() not in ("http", "https") or not parsed.netloc:
        return "Cover image URL must start with http:// or https://."
    return None


def inspect_uploaded_image(raw_bytes: bytes) -> tuple[str | None, str | None]:
    """Validate uploaded image size and magic bytes. Returns (mime_type, error_message)."""
    if not raw_bytes:
        return None, "Uploaded image file is empty."
    if len(raw_bytes) > MAX_EVENT_IMAGE_BYTES:
        return (
            None,
            "Uploaded image is too large. Please keep cover images under 2 MB.",
        )
    if raw_bytes.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png", None
    if raw_bytes.startswith(b"\xff\xd8\xff"):
        return "image/jpeg", None
    if raw_bytes.startswith((b"GIF87a", b"GIF89a")):
        return "image/gif", None
    if len(raw_bytes) >= 12 and raw_bytes[:4] == b"RIFF" and raw_bytes[8:12] == b"WEBP":
        return "image/webp", None
    return (
        None,
        "Unsupported image format. Please upload a PNG, JPG, WebP, or GIF image.",
    )
