"""Database initialization, migrations, and transaction helpers for Eventra.

Uses local SQLite by default (and in local tests), and seamlessly supports
Neon/PostgreSQL when DATABASE_URL / POSTGRES_URL is configured in production.
"""

from __future__ import annotations

import os
import sqlite3
from contextlib import contextmanager
from datetime import date, datetime
from typing import Any, Iterator

try:
    import psycopg

    DB_INTEGRITY_ERRORS: tuple[type[BaseException], ...] = (
        sqlite3.IntegrityError,
        psycopg.IntegrityError,
    )
except ImportError:  # pragma: no cover - local SQLite-only fallback
    psycopg = None  # type: ignore[assignment]
    DB_INTEGRITY_ERRORS = (sqlite3.IntegrityError,)

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DEFAULT_DB_PATH = os.path.join(BASE_DIR, "eventra.db")


class DualRow(dict):
    """Row mapping supporting both dict-key access and positional index access."""

    def __init__(self, columns: list[str], values: tuple[Any, ...]) -> None:
        super().__init__(zip(columns, values))
        self._values = values

    def __getitem__(self, key: Any) -> Any:
        if isinstance(key, int):
            return self._values[key]
        return super().__getitem__(key)


class PostgresCursorWrapper:
    """Lightweight cursor adapter matching sqlite3.Cursor fetch methods."""

    def __init__(self, rows: list[DualRow], rowcount: int) -> None:
        self._rows = rows
        self._index = 0
        self.rowcount = rowcount

    def fetchone(self) -> DualRow | None:
        if self._index >= len(self._rows):
            return None
        row = self._rows[self._index]
        self._index += 1
        return row

    def fetchall(self) -> list[DualRow]:
        remaining = self._rows[self._index :]
        self._index = len(self._rows)
        return remaining


def _convert_qmark_to_pg(sql: str) -> str:
    """Convert SQLite '?' placeholders outside quoted literals to psycopg '%s'."""
    out: list[str] = []
    in_single = False
    i = 0
    n = len(sql)
    while i < n:
        ch = sql[i]
        if ch == "'":
            out.append(ch)
            if in_single and i + 1 < n and sql[i + 1] == "'":
                out.append("'")
                i += 2
                continue
            in_single = not in_single
        elif ch == "?" and not in_single:
            out.append("%s")
        elif ch == "%" and not in_single:
            out.append("%%")
        else:
            out.append(ch)
        i += 1
    return "".join(out)


import threading

_pg_thread_state = threading.local()


def _evict_cached_pg_conn(dsn: str) -> None:
    """Close and remove any thread-local cached psycopg connection for dsn."""
    cache = getattr(_pg_thread_state, "conns", None)
    if not cache:
        return
    cached = cache.pop(dsn, None)
    if cached is not None:
        try:
            if not cached.closed:
                cached.close()
        except Exception:
            pass


class PostgresConnectionWrapper:
    """Connection adapter giving psycopg a sqlite3-compatible API."""

    is_postgres = True

    def __init__(self, dsn: str) -> None:
        if psycopg is None:
            raise RuntimeError("psycopg is required when using PostgreSQL.")
        self._dsn = dsn
        self._conn = self._acquire_conn()
        self._in_tx = False

    def _acquire_conn(self) -> Any:
        cache = getattr(_pg_thread_state, "conns", None)
        if cache is None:
            cache = {}
            _pg_thread_state.conns = cache
        conn = cache.get(self._dsn)
        if conn is None or conn.closed or getattr(conn, "broken", False):
            if conn is not None:
                _evict_cached_pg_conn(self._dsn)
            conn = psycopg.connect(self._dsn, autocommit=True, prepare_threshold=None)
            cache[self._dsn] = conn
        return conn

    def _reconnect(self) -> None:
        _evict_cached_pg_conn(self._dsn)
        self._conn = self._acquire_conn()
        self._in_tx = False

    @property
    def in_transaction(self) -> bool:
        return self._in_tx

    def _run_pg(self, sql: str, params: Any = ()) -> PostgresCursorWrapper:
        stripped = sql.strip().upper().rstrip(";")
        if stripped in ("BEGIN", "BEGIN IMMEDIATE"):
            self._conn.execute("BEGIN;")
            self._in_tx = True
            return PostgresCursorWrapper([], 0)
        if stripped == "COMMIT":
            self._conn.execute("COMMIT;")
            self._in_tx = False
            return PostgresCursorWrapper([], 0)
        if stripped == "ROLLBACK":
            self._conn.execute("ROLLBACK;")
            self._in_tx = False
            return PostgresCursorWrapper([], 0)

        pg_sql = _convert_qmark_to_pg(sql)
        param_tuple = tuple(params) if params is not None else ()
        with self._conn.cursor() as cur:
            cur.execute(pg_sql, param_tuple)
            rowcount = cur.rowcount if cur.rowcount is not None else 0
            if cur.description is not None:
                columns = [desc.name for desc in cur.description]
                raw_rows = cur.fetchall()
                rows = [DualRow(columns, tuple(r)) for r in raw_rows]
            else:
                rows = []
        return PostgresCursorWrapper(rows, rowcount)

    def execute(self, sql: str, params: Any = ()) -> PostgresCursorWrapper:
        if self._conn.closed or getattr(self._conn, "broken", False):
            if self._in_tx:
                self._reconnect()
                raise psycopg.OperationalError(
                    "Database connection was lost mid-transaction."
                )
            self._reconnect()

        stripped = sql.strip().upper().rstrip(";")
        can_retry = (not self._in_tx) or stripped in ("BEGIN", "BEGIN IMMEDIATE")
        try:
            return self._run_pg(sql, params)
        except (psycopg.OperationalError, psycopg.InterfaceError):
            if not can_retry:
                _evict_cached_pg_conn(self._dsn)
                self._in_tx = False
                raise
            self._reconnect()
            return self._run_pg(sql, params)

    def close(self) -> None:
        """Reset any open transaction and keep the pooled connection reusable."""
        if self._conn is None:
            return
        try:
            if self._conn.closed or getattr(self._conn, "broken", False):
                _evict_cached_pg_conn(self._dsn)
            else:
                tx_status = self._conn.info.transaction_status
                if self._in_tx or tx_status != 0:
                    self._conn.execute("ROLLBACK;")
        except Exception:
            _evict_cached_pg_conn(self._dsn)
        finally:
            self._in_tx = False


def is_postgres_dsn(target: str) -> bool:
    """Return True if the resolved target string is a PostgreSQL connection URI."""
    lower = target.strip().lower()
    return lower.startswith("postgres://") or lower.startswith("postgresql://")


def local_timestamp() -> str:
    """Return local timestamp formatted consistently across SQLite and PostgreSQL."""
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def get_db_path(db_path: str | None = None) -> str:
    """Resolve the active database path (SQLite file) or PostgreSQL connection URI."""
    if db_path:
        return db_path
    env_path = os.environ.get("EVENTRA_DB_PATH")
    pg_url = (
        os.environ.get("DATABASE_URL")
        or os.environ.get("POSTGRES_URL")
        or os.environ.get("POSTGRES_URL_NON_POOLING")
    )
    if os.environ.get("VERCEL") and pg_url:
        return pg_url
    if env_path:
        return env_path
    if pg_url:
        return pg_url
    if os.environ.get("VERCEL"):
        return "/tmp/eventra.db"
    return DEFAULT_DB_PATH


def get_db_connection(db_path: str | None = None) -> Any:
    """Open a database connection with foreign-key enforcement enabled."""
    resolved_path = get_db_path(db_path)
    if is_postgres_dsn(resolved_path):
        return PostgresConnectionWrapper(resolved_path)

    parent = os.path.dirname(resolved_path)
    if parent:
        os.makedirs(parent, exist_ok=True)

    conn = sqlite3.connect(resolved_path, timeout=10.0, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    conn.execute("PRAGMA busy_timeout = 5000;")
    return conn


@contextmanager
def transaction(db_path: str | None = None) -> Iterator[Any]:
    """Execute a block inside an atomic database transaction."""
    conn = get_db_connection(db_path)
    is_pg = getattr(conn, "is_postgres", False)
    try:
        conn.execute("BEGIN;" if is_pg else "BEGIN IMMEDIATE;")
        yield conn
        conn.execute("COMMIT;")
    except Exception:
        if conn.in_transaction:
            conn.execute("ROLLBACK;")
        raise
    finally:
        conn.close()


def insert_returning_id(conn: Any, sql: str, params: tuple[Any, ...]) -> int:
    """Execute an INSERT statement and return the newly inserted integer primary key."""
    if getattr(conn, "is_postgres", False):
        clean_sql = sql.strip().rstrip(";")
        row = conn.execute(f"{clean_sql} RETURNING id;", params).fetchone()
        if row is None:
            raise RuntimeError("INSERT RETURNING id yielded no row.")
        return int(row["id"])
    cursor = conn.execute(sql, params)
    return int(cursor.lastrowid)


def lock_event_for_registration(conn: Any, event_id: int) -> Any:
    """Fetch and write-lock the event row inside an active registration transaction."""
    lock_clause = " FOR UPDATE" if getattr(conn, "is_postgres", False) else ""
    return conn.execute(
        f"""
        SELECT id, title, event_date, registration_deadline, max_participants, status
        FROM events
        WHERE id = ?{lock_clause};
        """,
        (event_id,),
    ).fetchone()


def _column_exists(conn: Any, table_name: str, column_name: str) -> bool:
    """Return True if the specified column already exists on a table."""
    if getattr(conn, "is_postgres", False):
        row = conn.execute(
            """
            SELECT 1 AS ok
            FROM information_schema.columns
            WHERE table_schema = 'public' AND table_name = ? AND column_name = ?;
            """,
            (table_name, column_name),
        ).fetchone()
        return row is not None
    rows = conn.execute(f"PRAGMA table_info({table_name});").fetchall()
    return any(row["name"] == column_name for row in rows)


def _migration_001_initial_schema_sqlite(conn: Any) -> None:
    """Create the five core Eventra tables and their constraints/indexes in SQLite."""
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


def _migration_001_initial_schema_postgres(conn: Any) -> None:
    """Create the five core Eventra tables and constraints/indexes in PostgreSQL."""
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS users (
            id SERIAL PRIMARY KEY,
            username TEXT NOT NULL UNIQUE,
            password_hash TEXT NOT NULL,
            role TEXT NOT NULL CHECK (role IN ('organizer', 'student')),
            full_name TEXT NOT NULL DEFAULT '',
            is_active INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0, 1)),
            created_at TEXT NOT NULL DEFAULT TO_CHAR(CURRENT_TIMESTAMP, 'YYYY-MM-DD HH24:MI:SS')
        );
        """
    )

    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS students (
            id SERIAL PRIMARY KEY,
            user_id INTEGER NOT NULL UNIQUE REFERENCES users(id) ON DELETE RESTRICT,
            full_name TEXT NOT NULL,
            roll_number TEXT NOT NULL UNIQUE,
            department TEXT NOT NULL,
            year TEXT NOT NULL,
            is_active INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0, 1)),
            created_at TEXT NOT NULL DEFAULT TO_CHAR(CURRENT_TIMESTAMP, 'YYYY-MM-DD HH24:MI:SS')
        );
        """
    )

    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS events (
            id SERIAL PRIMARY KEY,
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
            created_at TEXT NOT NULL DEFAULT TO_CHAR(CURRENT_TIMESTAMP, 'YYYY-MM-DD HH24:MI:SS'),
            UNIQUE (title, event_date, venue)
        );
        """
    )

    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS registrations (
            id SERIAL PRIMARY KEY,
            student_id INTEGER NOT NULL REFERENCES students(id) ON DELETE RESTRICT,
            event_id INTEGER NOT NULL REFERENCES events(id) ON DELETE RESTRICT,
            status TEXT NOT NULL CHECK (status IN ('Registered', 'Cancelled')),
            registered_at TEXT NOT NULL DEFAULT TO_CHAR(CURRENT_TIMESTAMP, 'YYYY-MM-DD HH24:MI:SS'),
            UNIQUE (student_id, event_id)
        );
        """
    )

    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS event_attendance (
            id SERIAL PRIMARY KEY,
            registration_id INTEGER NOT NULL UNIQUE REFERENCES registrations(id) ON DELETE RESTRICT,
            status TEXT NOT NULL CHECK (status IN ('Present', 'Absent')),
            marked_by INTEGER NOT NULL REFERENCES users(id) ON DELETE RESTRICT,
            marked_at TEXT NOT NULL DEFAULT TO_CHAR(CURRENT_TIMESTAMP, 'YYYY-MM-DD HH24:MI:SS')
        );
        """
    )

    conn.execute("CREATE INDEX IF NOT EXISTS idx_users_role ON users(role);")
    conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_users_username_lower ON users(LOWER(username));")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_students_department ON students(department);")
    conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_students_roll_lower ON students(LOWER(roll_number));")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_events_date_status ON events(event_date, status);")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_events_category ON events(category);")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_events_created_by ON events(created_by);")
    conn.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_events_unique_slot "
        "ON events(LOWER(title), event_date, LOWER(venue));"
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


def _migration_001_initial_schema(conn: Any) -> None:
    if getattr(conn, "is_postgres", False):
        _migration_001_initial_schema_postgres(conn)
    else:
        _migration_001_initial_schema_sqlite(conn)


def _migration_002_preserve_compatibility(conn: Any) -> None:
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


def _migration_003_event_cover_media(conn: Any) -> None:
    """Add optional custom cover image URL and binary storage columns to events."""
    is_pg = getattr(conn, "is_postgres", False)
    blob_type = "BYTEA" if is_pg else "BLOB"
    if not _column_exists(conn, "events", "cover_image_url"):
        conn.execute(
            "ALTER TABLE events ADD COLUMN cover_image_url TEXT NOT NULL DEFAULT '';"
        )
    if not _column_exists(conn, "events", "cover_image_data"):
        conn.execute(
            f"ALTER TABLE events ADD COLUMN cover_image_data {blob_type};"
        )
    if not _column_exists(conn, "events", "cover_image_mime"):
        conn.execute(
            "ALTER TABLE events ADD COLUMN cover_image_mime TEXT NOT NULL DEFAULT '';"
        )
    if not _column_exists(conn, "events", "cover_hash"):
        conn.execute(
            "ALTER TABLE events ADD COLUMN cover_hash TEXT NOT NULL DEFAULT '';"
        )


MIGRATIONS = [
    (1, "initial_schema", _migration_001_initial_schema),
    (2, "preserve_compatibility_columns", _migration_002_preserve_compatibility),
    (3, "event_cover_media", _migration_003_event_cover_media),
]


def init_db(db_path: str | None = None) -> None:
    """Initialize tables and apply pending schema migrations without wiping data."""
    with transaction(db_path) as conn:
        is_pg = getattr(conn, "is_postgres", False)
        if is_pg:
            conn.execute("SELECT pg_advisory_xact_lock(948201);")
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS schema_migrations (
                    version INTEGER PRIMARY KEY,
                    name TEXT NOT NULL,
                    applied_at TEXT NOT NULL DEFAULT TO_CHAR(CURRENT_TIMESTAMP, 'YYYY-MM-DD HH24:MI:SS')
                );
                """
            )
        else:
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


def sync_past_events_status(conn: Any) -> None:
    """Update past Upcoming events to Completed based on current local date."""
    today_str = date.today().isoformat()
    conn.execute(
        """
        UPDATE events
        SET status = 'Completed'
        WHERE status = 'Upcoming' AND event_date < ?;
        """,
        (today_str,),
    )
