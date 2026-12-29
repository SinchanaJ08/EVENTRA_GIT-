"""Server-side validation helpers for Eventra forms and workflows."""

from __future__ import annotations

import re

USERNAME_RE = re.compile(r"^[A-Za-z0-9_.-]{3,50}$")
ROLL_NUMBER_RE = re.compile(r"^[A-Za-z0-9/_-]{2,30}$")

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
    """Validate username format and return an error message if invalid."""
    if not USERNAME_RE.match(username):
        return (
            "Username must be 3–50 characters and contain only letters, "
            "numbers, dots, underscores, or hyphens."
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
