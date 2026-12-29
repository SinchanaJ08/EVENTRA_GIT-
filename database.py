"""SQLite database initialization, migrations, and transaction helpers for Eventra."""

from __future__ import annotations

import os
import sqlite3
from contextlib import contextmanager
from datetime import date, datetime
from typing import Iterator

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DEFAULT_DB_PATH = os.path.join(BASE_DIR, "eventra.db")


def get_db_path(db_path: str | None = None) -> str:
    """Resolve the active SQLite database file path."""
    if db_path:
        return db_path
    env_path = os.environ.get("EVENTRA_DB_PATH")
    if env_path:
        return env_path
    if os.environ.get("VERCEL"):
        return "/tmp/eventra.db"
    return DEFAULT_DB_PATH


def get_db_connection(db_path: str | None = None) -> sqlite3.Connection:
    """Open a SQLite connection with foreign keys enabled on every connection."""
    resolved_path = get_db_path(db_path)
    parent = os.path.dirname(resolved_path)
    if parent:
        os.makedirs(parent, exist_ok=True)

    conn = sqlite3.connect(resolved_path, timeout=10.0, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    conn.execute("PRAGMA busy_timeout = 5000;")
    return conn


@contextmanager
def transaction(db_path: str | None = None) -> Iterator[sqlite3.Connection]:
    """Execute a block inside an atomic SQLite IMMEDIATE transaction."""
    conn = get_db_connection(db_path)
    try:
        conn.execute("BEGIN IMMEDIATE;")
        yield conn
        conn.execute("COMMIT;")
    except Exception:
        if conn.in_transaction:
            conn.execute("ROLLBACK;")
        raise
    finally:
        conn.close()


def _column_exists(conn: sqlite3.Connection, table_name: str, column_name: str) -> bool:
    """Return True if the specified column already exists on a table."""
    rows = conn.execute(f"PRAGMA table_info({table_name});").fetchall()
    return any(row["name"] == column_name for row in rows)


def _migration_001_initial_schema(conn: sqlite3.Connection) -> None:
    """Create the five core Eventra tables and their constraints/indexes."""
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT NOT NULL UNIQUE COLLATE NOCASE,
            password_hash TEXT NOT NULL,
            role TEXT NOT NULL CHECK (role IN ('organizer', 'student')),
            full_name TEXT NOT NULL DEFAULT '',
            is_active INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0, 1)),
            created_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
        );
        """
    )

    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS students (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL UNIQUE REFERENCES users(id) ON DELETE RESTRICT,
            full_name TEXT NOT NULL,
            roll_number TEXT NOT NULL UNIQUE COLLATE NOCASE,
            department TEXT NOT NULL,
            year TEXT NOT NULL,
            is_active INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0, 1)),
            created_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
        );
        """
    )

    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            title TEXT NOT NULL,
            description TEXT NOT NULL,
            category TEXT NOT NULL CHECK (
                category IN ('Technical', 'Cultural', 'Sports', 'Workshop', 'Other')
            ),
            venue TEXT NOT NULL,
            event_date TEXT NOT NULL,
            start_time TEXT NOT NULL,
            registration_deadline TEXT NOT NULL,
            max_participants INTEGER NOT NULL CHECK (max_participants > 0),
            status TEXT NOT NULL CHECK (status IN ('Upcoming', 'Completed', 'Cancelled')),
            created_by INTEGER NOT NULL REFERENCES users(id) ON DELETE RESTRICT,
            created_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
            UNIQUE (title, event_date, venue)
        );
        """
    )

    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS registrations (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            student_id INTEGER NOT NULL REFERENCES students(id) ON DELETE RESTRICT,
            event_id INTEGER NOT NULL REFERENCES events(id) ON DELETE RESTRICT,
            status TEXT NOT NULL CHECK (status IN ('Registered', 'Cancelled')),
            registered_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
            UNIQUE (student_id, event_id)
        );
        """
    )

    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS event_attendance (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            registration_id INTEGER NOT NULL UNIQUE REFERENCES registrations(id) ON DELETE RESTRICT,
            status TEXT NOT NULL CHECK (status IN ('Present', 'Absent')),
            marked_by INTEGER NOT NULL REFERENCES users(id) ON DELETE RESTRICT,
            marked_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
        );
        """
    )

    conn.execute("CREATE INDEX IF NOT EXISTS idx_users_role ON users(role);")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_students_department ON students(department);")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_events_date_status ON events(event_date, status);")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_events_category ON events(category);")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_events_created_by ON events(created_by);")
    conn.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_events_unique_slot "
        "ON events(title COLLATE NOCASE, event_date, venue COLLATE NOCASE);"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_registrations_event_status "
        "ON registrations(event_id, status);"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_registrations_student_status "
        "ON registrations(student_id, status);"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_attendance_marked_by ON event_attendance(marked_by);"
    )


def _migration_002_preserve_compatibility(conn: sqlite3.Connection) -> None:
    """Safely add non-destructive columns if upgrading an older existing database."""
    if not _column_exists(conn, "users", "full_name"):
        conn.execute("ALTER TABLE users ADD COLUMN full_name TEXT NOT NULL DEFAULT '';")
    if not _column_exists(conn, "users", "is_active"):
        conn.execute(
            "ALTER TABLE users ADD COLUMN is_active INTEGER NOT NULL DEFAULT 1 "
            "CHECK (is_active IN (0, 1));"
        )
    if not _column_exists(conn, "users", "created_at"):
        conn.execute(
            "ALTER TABLE users ADD COLUMN created_at TEXT NOT NULL DEFAULT '';"
        )
    if not _column_exists(conn, "students", "is_active"):
        conn.execute(
            "ALTER TABLE students ADD COLUMN is_active INTEGER NOT NULL DEFAULT 1 "
            "CHECK (is_active IN (0, 1));"
        )
    if not _column_exists(conn, "students", "created_at"):
        conn.execute(
            "ALTER TABLE students ADD COLUMN created_at TEXT NOT NULL DEFAULT '';"
        )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_students_active ON students(is_active);")


MIGRATIONS = [
    (1, "initial_schema", _migration_001_initial_schema),
    (2, "preserve_compatibility_columns", _migration_002_preserve_compatibility),
]


def init_db(db_path: str | None = None) -> None:
    """Initialize tables and apply pending schema migrations without wiping data."""
    with transaction(db_path) as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS schema_migrations (
                version INTEGER PRIMARY KEY,
                name TEXT NOT NULL,
                applied_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
            );
            """
        )
        applied_versions = {
            row["version"]
            for row in conn.execute("SELECT version FROM schema_migrations;").fetchall()
        }

        for version, name, migration_fn in MIGRATIONS:
            if version not in applied_versions:
                migration_fn(conn)
                conn.execute(
                    "INSERT INTO schema_migrations (version, name) VALUES (?, ?);",
                    (version, name),
                )


def compute_effective_event_status(event_date_str: str, stored_status: str) -> str:
    """Derive Upcoming/Completed from the event date unless Cancelled or already Completed."""
    if stored_status == "Cancelled":
        return "Cancelled"
    today_str = date.today().isoformat()
    if event_date_str < today_str:
        return "Completed"
    if stored_status == "Completed":
        return "Completed"
    return "Upcoming"


def has_event_started(event_date_str: str, start_time_str: str) -> bool:
    """Return True once the event's scheduled date and start time have passed."""
    now = datetime.now()
    today_str = now.date().isoformat()
    if event_date_str < today_str:
        return True
    if event_date_str > today_str:
        return False
    return start_time_str <= now.strftime("%H:%M")


def sync_past_events_status(conn: sqlite3.Connection) -> None:
    """Update past Upcoming events to Completed in SQLite based on current local date."""
    today_str = date.today().isoformat()
    conn.execute(
        """
        UPDATE events
        SET status = 'Completed'
        WHERE status = 'Upcoming' AND event_date < ?;
        """,
        (today_str,),
    )
