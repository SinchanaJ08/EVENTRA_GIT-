# Eventra – Smart College Event Management System

> **Events made effortless.**

Eventra is a full-stack college event management web application built with **Python**, **Flask**, **SQLite**, **HTML5**, **CSS3**, **JavaScript**, and **Jinja2**. It is designed for real college workflows—managing organizers, students, campus events, seat-limited registrations, attendance tracking, printable participation certificates, and filtered CSV reports—starting from a completely empty database with no demo or pre-filled data.

---

## Table of Contents

- [Objectives](#objectives)
- [Features](#features)
- [Technologies Used](#technologies-used)
- [Project Structure](#project-structure)
- [Database Design](#database-design)
- [Installation & Setup](#installation--setup)
- [Initial Organizer Setup](#initial-organizer-setup)
- [How to Run the Application](#how-to-run-the-application)
- [Organizer Instructions](#organizer-instructions)
- [Student Instructions](#student-instructions)
- [Security Considerations](#security-considerations)
- [Testing](#testing)
- [Git Workflow](#git-workflow)
- [Contributors](#contributors)

---

## Objectives

- Replace manual spreadsheets and paper sign-ups with a centralized, role-based campus event portal.
- Enforce real-world registration constraints (seat limits, registration deadlines, and duplicate prevention) using atomic SQLite transactions.
- Maintain accurate attendance records and unlock verified, print-ready A4 certificates only for eligible participants.
- Preserve historical student registration and attendance records safely when accounts are deactivated.
- Provide filtered participation analytics and CSV exports backed solely by actual database records.

---

## Features

### Authentication & Role Separation
- One-time **Initial Organizer Setup** (`/setup`) that permanently locks itself (`403`) once an organizer account exists.
- Session-based login with role verification (`Organizer` vs `Student`), cryptographic password hashing, and CSRF protection on all state-changing operations.
- Strict route authorization preventing cross-role access and unauthorized URL bypassing.

### Organizer Portal
- **Dashboard:** Live database counts (Total Students, Total Events, Upcoming Events, Total Registrations) and clean empty states when no records exist.
- **Student Management:** Create student profiles with linked login accounts, search by name/roll number/department, edit details or reset passwords, and safely delete/deactivate accounts without losing registration history.
- **Event Management:** Create, edit, cancel, complete (after start time), and safely delete events (only when zero registrations exist); filter by category, status, and date; validate past dates, deadlines, seat limits, and duplicate `(title, date, venue)` combinations.
- **Registration Oversight:** View registrations per event or search across events by student name/roll number, and remove registrations that do not yet have attendance recorded.
- **Attendance Tracking:** Mark and edit `Present` / `Absent` status for registered students after an event starts, with `Mark All Present` / `Mark All Absent` toggles, atomic transaction saves, and organizer audit tracking (`marked_by`).
- **Reports & CSV Export:** Filter registrations, event attendance summaries, and student participation by event, category, department, and date range, and download filtered CSV files.

### Student Portal
- **Student Dashboard:** Displays student profile details, Total Events Registered, Events Attended, and Upcoming Registered Events computed strictly from the student's own records.
- **Browse Events & Registration:** Search and filter upcoming events, inspect remaining seats and event details, register inside atomic database transactions, and cancel own registrations prior to the deadline.
- **My Certificates:** View and print A4 participation certificates (clean sidebar-free print layout) exclusively for `Completed` events where the student was marked `Present`.

---

## Technologies Used

- **Backend:** Python 3, Flask 3.1.3, Werkzeug 3.1.9 (password hashing & WSGI utilities), Gunicorn 23.0.0
- **Database:** SQLite 3 locally & Neon PostgreSQL in serverless production (`psycopg 3.3.10`, parameterized queries, FK enforcement, atomic transactions, versioned migrations)
- **Frontend:** HTML5, Jinja2 templates, CSS3 (consistent purple-and-white design system), Vanilla JavaScript
- **Cloud Deployment:** Vercel (`vercel.json`, Neon Serverless Postgres) — live at https://eventra-college-events.vercel.app

---

## Project Structure

```text
Eventra/
│
├── app.py                     # Flask application factory, routes, auth, CSRF, and CSV export
├── database.py                # SQLite & Neon PostgreSQL adapter, FK checks, transactions, migrations
├── validators.py              # Server-side input validation helpers
├── requirements.txt           # Pinned Python dependencies
├── vercel.json                # Vercel Services Flask web entrypoint configuration
├── .vercelignore              # Excludes tests, local env/secrets, and slides from Vercel builds
├── README.md                  # Project and Git workflow documentation
├── LICENSE                    # MIT License
├── .gitignore                 # Excludes venv, bytecode, local databases, and secrets
│
├── tests/
│   └── test_eventra.py        # End-to-end unit, concurrency, security, and migration tests
│
├── templates/
│   ├── base.html              # Shared sidebar shell, flash messages, and theme layout
│   ├── error.html             # Branded 403 / 404 / 500 error page
│   ├── setup.html             # One-time initial organizer setup page
│   ├── login.html             # Role-based login page
│   ├── organizer_dashboard.html
│   ├── students.html
│   ├── add_student.html
│   ├── edit_student.html
│   ├── events.html
│   ├── event_form.html
│   ├── event_registrations.html
│   ├── attendance.html
│   ├── reports.html
│   ├── student_dashboard.html
│   ├── browse_events.html
│   ├── event_detail.html
│   ├── my_registrations.html
│   ├── my_certificates.html
│   └── certificate.html       # Print-ready A4 certificate layout (no sidebar)
│
└── static/
    ├── css/
    │   └── style.css          # Consistent purple-and-white theme & responsive/print rules
    ├── js/
    │   └── script.js          # Sidebar drawer, confirm dialogs, bulk attendance toggles
    └── images/
        ├── git_log_graph.png  # Terminal screenshot of git log --oneline --graph --all
        └── git_status.png     # Terminal screenshot of git status
```

---

## Database Design

All five tables are initialized in SQLite with primary keys, `ON DELETE RESTRICT` foreign keys, unique constraints, and lookup indexes. Foreign-key enforcement (`PRAGMA foreign_keys = ON`) is enabled on every connection.

1. **`users`**
   - `id` (PK), `username` (UNIQUE, `COLLATE NOCASE`), `password_hash`, `role` (`organizer` | `student`), `full_name`, `is_active`, `created_at`
2. **`students`**
   - `id` (PK), `user_id` (UNIQUE FK → `users.id`), `full_name`, `roll_number` (UNIQUE, `COLLATE NOCASE`), `department`, `year`, `is_active`, `created_at`
3. **`events`**
   - `id` (PK), `title`, `description`, `category` (`Technical` | `Cultural` | `Sports` | `Workshop` | `Other`), `venue`, `event_date`, `start_time`, `registration_deadline`, `max_participants` (`> 0`), `status` (`Upcoming` | `Completed` | `Cancelled`), `created_by` (FK → `users.id`), `created_at`
   - Unique slot constraint on `(title, event_date, venue)` (`COLLATE NOCASE`)
4. **`registrations`**
   - `id` (PK), `student_id` (FK → `students.id`), `event_id` (FK → `events.id`), `status` (`Registered` | `Cancelled`), `registered_at`
   - Unique combination on `(student_id, event_id)`
5. **`event_attendance`**
   - `id` (PK), `registration_id` (UNIQUE FK → `registrations.id`), `status` (`Present` | `Absent`), `marked_by` (FK → `users.id`), `marked_at`

Schema upgrades are tracked via `schema_migrations` so existing data is never dropped or overwritten on application startup.

---

## Installation & Setup

### 1. Clone the repository

```bash
git clone https://github.com/SinchanaJ08/EVENTRA_GIT-.git
cd EVENTRA_GIT-
```

### 2. Create and activate a virtual environment

**Windows (PowerShell):**
```powershell
py -m venv venv
.\venv\Scripts\Activate.ps1
```

**macOS / Linux:**
```bash
python3 -m venv venv
source venv/bin/activate
```

### 3. Install dependencies

```bash
pip install -r requirements.txt
```

### 4. Configure environment variables (Recommended for Production)

```powershell
$env:FLASK_SECRET_KEY = "replace-with-a-long-random-secret"
```
*(If `FLASK_SECRET_KEY` is omitted during local development, Eventra automatically generates and stores a random local key in `.secret_key`, which is ignored by Git.)*

---

## Initial Organizer Setup

Eventra starts with an **empty database** (zero users, zero students, zero events).

1. Start the application and open `http://127.0.0.1:5000` in your browser.
2. You will be redirected automatically to `/setup` (**First-Time Organizer Setup**).
3. Enter the organizer's Full Name, Username, and Password (minimum 8 characters) and submit.
4. Once the organizer account is created, `/setup` is permanently disabled (`403 Setup Unavailable`) and all logins route through `/login`.

---

## How to Run the Application

```bash
python app.py
```

*(On Windows with the `py` launcher inside an activated venv, `python app.py` runs on `http://127.0.0.1:5000`.)*

---

## Organizer Instructions

1. **Log in** at `/login` using the **Organizer** role.
2. **Manage Students:** Go to **Students → Add Student** to register student details and create their login credentials. Search by name, roll number, or department, edit student profiles, or safely delete accounts (students with registration history are deactivated rather than purged).
3. **Manage Events:** Go to **Events → Create Event** to schedule events with category, venue, date, start time, deadline, and seat capacity. Edit upcoming events, cancel events if needed, or click **Complete** after an event has started.
4. **Track Registrations:** Open **Registrations** from the sidebar or click **Registrations** on an event to inspect or search enrolled students.
5. **Mark Attendance:** Open **Attendance** after an event has started, select the event, click **Load Registered Students**, mark **Present** / **Absent** (or use **Mark All Present** / **Mark All Absent**), and click **Save Attendance**.
6. **Export Reports:** Go to **Reports**, filter by event, category, department, or date range, and click **Download CSV**.

---

## Student Instructions

1. **Log in** at `/login` using the **Student** role with the username and password provided by your organizer.
2. **View Dashboard:** Check your profile summary, total registrations, attended events, and upcoming events.
3. **Register for Events:** Open **Browse Events**, view event details and remaining seats, and click **Register Now** before the deadline.
4. **Manage Registrations:** Open **My Registrations** to review status or cancel a registration prior to the deadline.
5. **Print Certificates:** Once an event is marked **Completed** and your attendance is recorded as **Present**, open **My Certificates** and click **View & Print Certificate** to print or save as A4 PDF.

---

## Security Considerations

- **Cryptographic Password Hashing:** Passwords are stored exclusively via `werkzeug.security.generate_password_hash` and verified with `check_password_hash`.
- **CSRF Protection:** Every `POST` form embeds a per-session random CSRF token validated on every request via `hmac.compare_digest`.
- **Session Security:** Cookies enforce `HttpOnly`, `SameSite=Lax`, 2-hour session lifetimes, `Cache-Control: no-store` on authenticated responses, and session rotation on login/logout.
- **Authorization & Data Isolation:** Every private route enforces `@role_required(...)`, and student queries strictly scope records to the authenticated user's `student_id`.
- **SQL Injection & Concurrency Safety:** All SQL statements use `?` placeholders; seat checks and attendance upserts run inside `BEGIN IMMEDIATE` transactions.
- **CSV Safety & Secret Hygiene:** `.gitignore` excludes `venv/`, `__pycache__/`, `*.pyc`, `*.db`, `.env`, and `.secret_key`. Spreadsheet formula prefixes (`=`, `+`, `-`, `@`) are neutralized during CSV export.

---

## Testing

Run the automated test suite (covering empty DB initialization, setup lockdown, auth guards, CSRF protection, student CRUD/search/safe deletion, event rules, concurrent seat booking, attendance editing, certificate ownership, CSV filtering, and non-destructive schema migrations):

```bash
python -m unittest discover -s tests -v
```

---

## Git Workflow

### Repository Connection

- **Local & Remote Stable Branch:** `main`
- **GitHub Repository:** https://github.com/SinchanaJ08/EVENTRA_GIT-.git
  ```bash
  git remote add origin https://github.com/SinchanaJ08/EVENTRA_GIT-.git
  git push -u origin main --tags
  ```

### Branches and Purpose

All development after the initial skeleton commit (`983841a`) occurred on dedicated feature branches, merged into `main` using `git merge --no-ff`, and deleted after verification:

| Branch | Purpose |
| :--- | :--- |
| `main` | Stable production-ready branch (never committed to directly after the initial skeleton) |
| `feature/auth-setup` | SQLite schema/migrations, Eventra purple-and-white UI shell, CSRF/session security, setup, login, and organizer dashboard |
| `feature/student-management` | Shared validators, organizer student CRUD, search by name/roll/department, and safe account deletion |
| `feature/event-management` | Event creation, editing, filtering (category/status/date), cancellation, completion, and safe deletion |
| `feature/event-registration` | Student event browsing, detail view, atomic seat-checked registration, deadline cancellation, and organizer registration management |
| `feature/event-attendance` | Post-start attendance marking/editing, bulk toggles, and organizer audit tracking |
| `feature/certificates` | Student dashboard metrics, personal certificate eligibility listing, and A4 print certificate view |
| `feature/reports-csv` | Multi-filter summary/detail reports and filtered CSV download |
| `feature/testing-and-docs` | Cross-event registration search polish, comprehensive `unittest` suite, responsive sidebar close UX, and README/screenshots |
| `feature/cloud-hosting`, `feature/vercel-*`, `feature/neon-persistence`, `feature/login-and-performance`, `feature/github-sync` | Gunicorn/ProxyFix cloud config, Vercel Services setup, Neon PostgreSQL dual adapter with thread-local connection pooling, fast role-pill login UX, and GitHub synchronization |

### Important Commits & Tags

| Ref / Commit | Type | Description |
| :--- | :--- | :--- |
| `e3c8a98` | Repository Root | Initial commit (`LICENSE` and repository README) |
| `983841a` | Skeleton Commit | Initialize Eventra project skeleton, `README.md`, and `.gitignore` on `main` |
| `9e390a6` | `--no-ff` Merge | Merge `feature/auth-setup` into `main` |
| `5e05149` | `--no-ff` Merge | Merge `feature/student-management` (included `git stash` / `git stash pop` workflow) |
| `c20b331` | Commit (Reverted) | Temporarily relaxed past event date validation check in `validators.py` |
| `62a79e1` | `git revert` | Safely reverted `c20b331` without rewriting history to restore past-date validation |
| `c933b5e` | `--no-ff` Merge | Merge `feature/event-management` into `main` |
| `fa8b4ed` (`v0.1`) | `--no-ff` Merge & Tag | First core working milestone tagged **`v0.1`** (auth, students, events, registrations) |
| `b6573f0` | `--no-ff` Merge | Merge `feature/event-attendance` into `main` |
| `27f3cea` | Conflict Merge | Merge `feature/certificates` into `main` after resolving real merge conflicts in `app.py` and `static/css/style.css` |
| `ebde0c1` | `--no-ff` Merge | Merge `feature/reports-csv` into `main` |
| `e408ee6` | Test Suite | Add comprehensive `unittest` suite (`tests/test_eventra.py`) |
| `888ed1b` (`v1.0`) | Release Tag | First complete full-stack local release tagged **`v1.0`** on `main` |
| `fb288d4` (`v1.1`) | Release Tag | Production WSGI, `/health` endpoint, and Railway config tagged **`v1.1`** |
| `8c0bbe6` (`v1.2`) | Release Tag | Vercel Python runtime & deployment configuration tagged **`v1.2`** |
| `043e3c0` (`v1.3`) | Release Tag | Shared Neon PostgreSQL adapter for Vercel serverless persistence tagged **`v1.3`** |
| `89cbbb3` (`v1.4`) | Release Tag | Thread-local Neon connection pooling, single-query KPIs, and role-pill login UX tagged **`v1.4`** |
| `e384a21` (`v2.10`) | Release Tag | Dedicated Admin Login portal, top navbar actions, cover photography, and UI polish tagged **`v2.10`** |

### Merge Conflict Resolved

When `feature/certificates` and `feature/event-attendance` were both branched from `v0.1` (`fa8b4ed`), `feature/event-attendance` merged into `main` first (`b6573f0`). Merging `feature/certificates` into `main` produced genuine content conflicts in two files:
1. **`app.py`:** Both branches added new Flask routes directly before `return app` and shared identical event-status mapping logic inside loop blocks.
2. **`static/css/style.css`:** Both branches appended component-specific styles (`.attendance-summary-bar` and `.certificate-seal`) at the end of the stylesheet immediately after `@media print`.

Both conflicts were resolved manually by preserving the attendance routes and summary styles alongside the student dashboard routes, certificate eligibility routes, and certificate seal styles, followed by `py_compile` checks and automated end-to-end verification before committing merge `27f3cea`.

### Reverted Commit

- **Reverted Commit:** `c20b331` (*Temporarily relax past event date validation check*)
- **Revert Commit:** `62a79e1` (*Revert "Temporarily relax past event date validation check"*)
- **Reason:** Creating events with past dates violates Eventra's core scheduling integrity rule ("Event date must not be in the past when creating an event"). The commit was safely undone via `git revert --no-edit` to preserve linear auditability without rewriting branch history.

### Git Verification Screenshots

#### `git log --oneline --graph --all --decorate`

![Git Log Graph](static/images/git_log_graph.png)

#### `git status`

![Git Status](static/images/git_status.png)

---

## Contributors

- **SinchanaJ08** ([@SinchanaJ08](https://github.com/SinchanaJ08))
