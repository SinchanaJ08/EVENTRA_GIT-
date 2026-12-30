"""Comprehensive unit, security, concurrency, and workflow tests for Eventra."""

from __future__ import annotations

import csv
import io
import os
import re
import shutil
import sqlite3
import tempfile
import threading
import unittest
from datetime import date, timedelta

from app import create_app
from database import get_db_connection, get_db_path, init_db


def extract_csrf(response_data: bytes) -> str:
    """Extract the hidden CSRF token from an HTML form response."""
    match = re.search(
        r'name="csrf_token"\s+value="([^"]+)"', response_data.decode("utf-8")
    )
    if not match:
        raise AssertionError("Expected hidden csrf_token field in HTML response.")
    return match.group(1)


class EventraTestCase(unittest.TestCase):
    """End-to-end verification suite covering all Eventra functional and security rules."""

    def setUp(self) -> None:
        self.tmp_dir = tempfile.mkdtemp(prefix="eventra_test_")
        self.db_path = os.path.join(self.tmp_dir, "test_eventra.db")
        self.app = create_app(
            {
                "DATABASE": self.db_path,
                "TESTING": True,
                "SECRET_KEY": "unit-test-secret-key",
            }
        )
        self.client = self.app.test_client()

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp_dir, ignore_errors=True)

    def _setup_organizer(
        self,
        full_name: str = "Dr. Ananya Menon",
        username: str = "org_admin",
        password: str = "OrganizerPass123",
    ) -> None:
        resp = self.client.get("/setup")
        self.assertEqual(resp.status_code, 200)
        csrf = extract_csrf(resp.data)
        post = self.client.post(
            "/setup",
            data={
                "csrf_token": csrf,
                "full_name": full_name,
                "username": username,
                "password": password,
                "confirm_password": password,
            },
            follow_redirects=True,
        )
        self.assertEqual(post.status_code, 200)
        self.assertIn(b"Organizer account created successfully", post.data)

    def _login(self, client, role: str, username: str, password: str):
        resp = client.get("/login")
        csrf = extract_csrf(resp.data)
        return client.post(
            "/login",
            data={
                "csrf_token": csrf,
                "role": role,
                "username": username,
                "password": password,
            },
            follow_redirects=True,
        )

    def _add_student(
        self,
        client,
        full_name: str,
        roll_number: str,
        department: str,
        year: str,
        username: str,
        password: str = "StudentPass123",
    ):
        resp = client.get("/organizer/students/add")
        csrf = extract_csrf(resp.data)
        return client.post(
            "/organizer/students/add",
            data={
                "csrf_token": csrf,
                "full_name": full_name,
                "roll_number": roll_number,
                "department": department,
                "year": year,
                "username": username,
                "password": password,
                "confirm_password": password,
            },
            follow_redirects=True,
        )

    def _create_event(
        self,
        client,
        title: str,
        category: str,
        venue: str,
        event_date: str,
        start_time: str,
        deadline: str,
        max_participants: str,
        description: str = "Official college event managed through Eventra.",
    ):
        resp = client.get("/organizer/events/create")
        csrf = extract_csrf(resp.data)
        return client.post(
            "/organizer/events/create",
            data={
                "csrf_token": csrf,
                "title": title,
                "description": description,
                "category": category,
                "venue": venue,
                "event_date": event_date,
                "start_time": start_time,
                "registration_deadline": deadline,
                "max_participants": max_participants,
            },
            follow_redirects=True,
        )

    def test_01_empty_database_and_foreign_keys_on_start(self) -> None:
        health_resp = self.client.get("/health")
        self.assertEqual(health_resp.status_code, 200)
        self.assertEqual(health_resp.get_json(), {"status": "ok"})

        prev_vercel = os.environ.get("VERCEL")
        prev_db = os.environ.get("EVENTRA_DB_PATH")
        try:
            os.environ.pop("EVENTRA_DB_PATH", None)
            os.environ["VERCEL"] = "1"
            self.assertEqual(get_db_path(), "/tmp/eventra.db")
        finally:
            if prev_vercel is None:
                os.environ.pop("VERCEL", None)
            else:
                os.environ["VERCEL"] = prev_vercel
            if prev_db is not None:
                os.environ["EVENTRA_DB_PATH"] = prev_db

        conn = get_db_connection(self.db_path)
        try:
            fk_enabled = conn.execute("PRAGMA foreign_keys;").fetchone()[0]
            self.assertEqual(fk_enabled, 1)
            tables = {
                row[0]
                for row in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table';"
                ).fetchall()
            }
            for table in (
                "users",
                "students",
                "events",
                "registrations",
                "event_attendance",
            ):
                self.assertIn(table, tables)
                count = conn.execute(f"SELECT COUNT(*) FROM {table};").fetchone()[0]
                self.assertEqual(count, 0)
        finally:
            conn.close()

    def test_02_setup_lockdown_password_hashing_and_auth_guards(self) -> None:
        # Unauthenticated private routes must redirect
        for path in (
            "/organizer/dashboard",
            "/organizer/students",
            "/organizer/events",
            "/organizer/registrations",
            "/organizer/attendance",
            "/organizer/reports",
            "/student/dashboard",
            "/student/events",
            "/student/registrations",
            "/student/certificates",
        ):
            r = self.client.get(path, follow_redirects=False)
            self.assertEqual(r.status_code, 302, f"Expected redirect for {path}")

        # Missing CSRF rejected
        r_no_csrf = self.client.post(
            "/setup",
            data={
                "full_name": "Org",
                "username": "org1",
                "password": "Password123",
                "confirm_password": "Password123",
            },
        )
        self.assertEqual(r_no_csrf.status_code, 403)

        self._setup_organizer(password="MyStrongPass99")

        # Password stored hashed, never plaintext
        conn = get_db_connection(self.db_path)
        user_row = conn.execute(
            "SELECT password_hash FROM users WHERE username = 'org_admin';"
        ).fetchone()
        conn.close()
        self.assertIsNotNone(user_row)
        self.assertNotEqual(user_row["password_hash"], "MyStrongPass99")
        self.assertTrue(
            user_row["password_hash"].startswith(("scrypt:", "pbkdf2:"))
        )

        # Setup unavailable after organizer exists
        self.assertEqual(self.client.get("/setup").status_code, 403)
        csrf_login = extract_csrf(self.client.get("/login").data)
        self.assertEqual(
            self.client.post(
                "/setup",
                data={
                    "csrf_token": csrf_login,
                    "full_name": "Second Org",
                    "username": "second_org",
                    "password": "Password123",
                    "confirm_password": "Password123",
                },
            ).status_code,
            403,
        )

        # Wrong password & wrong role rejected
        bad_pw = self._login(self.client, "organizer", "org_admin", "WrongPassword")
        self.assertIn(b"Invalid username, password, or selected role", bad_pw.data)
        bad_role = self._login(self.client, "student", "org_admin", "MyStrongPass99")
        self.assertIn(b"Invalid username, password, or selected role", bad_role.data)

        # Valid login + empty dashboard state
        dash = self._login(self.client, "organizer", "org_admin", "MyStrongPass99")
        self.assertIn(b"No events have been created yet.", dash.data)

        # Logout clears session
        logout_csrf = extract_csrf(dash.data)
        self.client.post("/logout", data={"csrf_token": logout_csrf})
        self.assertEqual(
            self.client.get("/organizer/dashboard", follow_redirects=False).status_code,
            302,
        )

    def test_03_student_crud_duplicates_search_and_safe_deletion(self) -> None:
        self._setup_organizer()
        self._login(self.client, "organizer", "org_admin", "OrganizerPass123")

        r1 = self._add_student(
            self.client,
            "Arjun Krishnan",
            "CS26-001",
            "Computer Science",
            "2nd Year",
            "arjun.cs",
        )
        self.assertIn(b"Arjun Krishnan", r1.data)

        # Reject duplicate username and roll number (case-insensitive)
        dup = self._add_student(
            self.client,
            "Duplicate Student",
            "cs26-001",
            "IT",
            "1st Year",
            "ARJUN.CS",
        )
        self.assertIn(b"already taken", dup.data)
        self.assertIn(b"already exists", dup.data)

        self._add_student(
            self.client,
            "Meera Nair",
            "EC26-012",
            "Electronics",
            "3rd Year",
            "meera.ec",
        )

        # Search by name, roll number, department
        self.assertIn(
            b"Meera Nair", self.client.get("/organizer/students?q=Electronics").data
        )
        self.assertNotIn(
            b"Arjun Krishnan",
            self.client.get("/organizer/students?q=EC26-012").data,
        )

        # Edit student
        edit_csrf = extract_csrf(self.client.get("/organizer/students/1/edit").data)
        edited = self.client.post(
            "/organizer/students/1/edit",
            data={
                "csrf_token": edit_csrf,
                "full_name": "Arjun K Menon",
                "roll_number": "CS26-001",
                "department": "Computer Science",
                "year": "3rd Year",
                "username": "arjun.cs",
                "password": "",
                "confirm_password": "",
            },
            follow_redirects=True,
        )
        self.assertIn(b"Arjun K Menon", edited.data)

        # Hard delete when no registrations exist
        del_csrf = extract_csrf(edited.data)
        deleted = self.client.post(
            "/organizer/students/2/delete",
            data={"csrf_token": del_csrf},
            follow_redirects=True,
        )
        self.assertIn(b"permanently deleted", deleted.data)

        # Student login works and organizer endpoints are 403 for students
        student_client = self.app.test_client()
        s_dash = self._login(student_client, "student", "arjun.cs", "StudentPass123")
        self.assertIn(b"Arjun K Menon", s_dash.data)
        self.assertEqual(student_client.get("/organizer/students").status_code, 403)
        self.assertEqual(student_client.get("/organizer/events").status_code, 403)

    def test_04_events_registration_concurrency_attendance_certificates_reports(self) -> None:
        self._setup_organizer(full_name="Prof. Rajesh Iyer")
        self._login(self.client, "organizer", "org_admin", "OrganizerPass123")

        self._add_student(
            self.client, "Divya Sharma", "CS101", "CSE", "3rd Year", "divya.s"
        )
        self._add_student(
            self.client, "Karthik Raj", "CS102", "CSE", "3rd Year", "karthik.r"
        )
        self._add_student(
            self.client, "Sneha Patel", "ME101", "Mechanical", "2nd Year", "sneha.p"
        )

        today = date.today().isoformat()
        yesterday = (date.today() - timedelta(days=1)).isoformat()
        next_week = (date.today() + timedelta(days=7)).isoformat()

        # Invalid event inputs rejected
        bad_event = self._create_event(
            self.client,
            "Invalid Past Event",
            "Technical",
            "Lab 1",
            yesterday,
            "10:00",
            next_week,
            "0",
        )
        self.assertIn(b"cannot be in the past", bad_event.data)
        self.assertIn(b"on or before the event date", bad_event.data)
        self.assertIn(b"positive integer", bad_event.data)

        # Event 1: Today started event with 2 seats (Divya & Karthik race for last seat after Sneha takes 1)
        self._create_event(
            self.client,
            "Systems Design Symposium",
            "Technical",
            "Main Seminar Hall",
            today,
            "00:01",
            today,
            "2",
        )
        # Duplicate slot rejected
        dup_ev = self._create_event(
            self.client,
            "systems design symposium",
            "Technical",
            "main seminar hall",
            today,
            "11:00",
            today,
            "30",
        )
        self.assertIn(b"same title, date, and venue already exists", dup_ev.data)

        # Event 2: Cancelled event
        self._create_event(
            self.client,
            "Cancelled Cultural Eve",
            "Cultural",
            "Auditorium",
            next_week,
            "16:00",
            next_week,
            "100",
        )
        c_events = extract_csrf(self.client.get("/organizer/events").data)
        self.client.post("/organizer/events/2/cancel", data={"csrf_token": c_events})

        # Event 3: Future workshop for filter tests (deletable since 0 regs)
        self._create_event(
            self.client,
            "Future Robotics Lab",
            "Workshop",
            "Robotics Bay",
            next_week,
            "10:00",
            next_week,
            "25",
        )

        # Organizer cannot call student registration route
        self.assertEqual(
            self.client.post(
                "/student/events/1/register", data={"csrf_token": c_events}
            ).status_code,
            403,
        )

        # Student clients
        c_divya = self.app.test_client()
        c_karthik = self.app.test_client()
        c_sneha = self.app.test_client()
        self._login(c_divya, "student", "divya.s", "StudentPass123")
        self._login(c_karthik, "student", "karthik.r", "StudentPass123")
        self._login(c_sneha, "student", "sneha.p", "StudentPass123")

        # Divya takes seat 1 of 2
        csrf_d = extract_csrf(c_divya.get("/student/events/1").data)
        r_divya = c_divya.post(
            "/student/events/1/register",
            data={"csrf_token": csrf_d},
            follow_redirects=True,
        )
        self.assertIn(b"Successfully registered", r_divya.data)

        # Duplicate registration blocked
        r_dup_reg = c_divya.post(
            "/student/events/1/register",
            data={"csrf_token": csrf_d},
            follow_redirects=True,
        )
        self.assertIn(b"already registered", r_dup_reg.data)

        # Concurrent race between Karthik and Sneha for the 1 remaining seat
        csrf_k = extract_csrf(c_karthik.get("/student/events").data)
        csrf_s = extract_csrf(c_sneha.get("/student/events").data)
        barrier = threading.Barrier(2)
        results: list[bytes] = []

        def attempt_register(test_client, token):
            barrier.wait()
            resp = test_client.post(
                "/student/events/1/register",
                data={"csrf_token": token},
                follow_redirects=True,
            )
            results.append(resp.data)

        t1 = threading.Thread(target=attempt_register, args=(c_karthik, csrf_k))
        t2 = threading.Thread(target=attempt_register, args=(c_sneha, csrf_s))
        t1.start()
        t2.start()
        t1.join()
        t2.join()

        successes = sum(1 for body in results if b"Successfully registered" in body)
        full_blocks = sum(1 for body in results if b"seats for this event are currently full" in body)
        self.assertEqual(successes, 1)
        self.assertEqual(full_blocks, 1)

        # Cancelled event registration blocked
        r_cancelled = c_divya.post(
            "/student/events/2/register",
            data={"csrf_token": csrf_d},
            follow_redirects=True,
        )
        self.assertIn(b"cancelled", r_cancelled.data)

        # Delete event with registrations is blocked; delete event 3 with 0 registrations succeeds
        c_ev = extract_csrf(self.client.get("/organizer/events").data)
        del_blocked = self.client.post(
            "/organizer/events/1/delete",
            data={"csrf_token": c_ev},
            follow_redirects=True,
        )
        self.assertIn(b"Cannot delete", del_blocked.data)
        del_ok = self.client.post(
            "/organizer/events/3/delete",
            data={"csrf_token": c_ev},
            follow_redirects=True,
        )
        self.assertIn(b"deleted successfully", del_ok.data)

        # Determine which student got the 2nd seat on Event 1 and test cancellation + re-seat
        conn = get_db_connection(self.db_path)
        regs = conn.execute(
            "SELECT r.id, u.username FROM registrations r JOIN students s ON s.id = r.student_id JOIN users u ON u.id = s.user_id WHERE r.event_id = 1 AND r.status = 'Registered' ORDER BY r.id;"
        ).fetchall()
        conn.close()
        self.assertEqual(len(regs), 2)
        second_reg_id = regs[1]["id"]
        second_username = regs[1]["username"]
        winner_client = c_karthik if second_username == "karthik.r" else c_sneha
        loser_client = c_sneha if second_username == "karthik.r" else c_karthik
        winner_csrf = csrf_k if winner_client is c_karthik else csrf_s
        loser_csrf = csrf_s if loser_client is c_sneha else csrf_k

        # Loser cannot cancel winner's registration (403)
        self.assertEqual(
            loser_client.post(
                f"/student/registrations/{second_reg_id}/cancel",
                data={"csrf_token": loser_csrf},
            ).status_code,
            403,
        )

        # Winner cancels before deadline -> loser takes the freed seat
        c_cancel = winner_client.post(
            f"/student/registrations/{second_reg_id}/cancel",
            data={"csrf_token": winner_csrf},
            follow_redirects=True,
        )
        self.assertIn(b"has been cancelled", c_cancel.data)

        r_loser_takes = loser_client.post(
            "/student/events/1/register",
            data={"csrf_token": loser_csrf},
            follow_redirects=True,
        )
        self.assertIn(b"Successfully registered", r_loser_takes.data)

        # Cross-event registration search on organizer hub
        hub_search = self.client.get("/organizer/registrations?q=Divya")
        self.assertIn(b"Systems Design Symposium", hub_search.data)

        # Attendance marking & editing (Divya=Present, second active student=Absent)
        conn = get_db_connection(self.db_path)
        active_regs = conn.execute(
            "SELECT r.id, u.username FROM registrations r JOIN students s ON s.id = r.student_id JOIN users u ON u.id = s.user_id WHERE r.event_id = 1 AND r.status = 'Registered';"
        ).fetchall()
        conn.close()
        self.assertEqual(len(active_regs), 2)

        divya_reg_id = next(r["id"] for r in active_regs if r["username"] == "divya.s")
        other_reg_id = next(r["id"] for r in active_regs if r["username"] != "divya.s")

        att_csrf = extract_csrf(self.client.get("/organizer/attendance?event_id=1").data)
        att_save = self.client.post(
            "/organizer/attendance",
            data={
                "csrf_token": att_csrf,
                "event_id": "1",
                f"attendance_{divya_reg_id}": "Absent",
                f"attendance_{other_reg_id}": "Present",
            },
            follow_redirects=True,
        )
        self.assertIn(b"1 Present, 1 Absent", att_save.data)

        # Edit attendance -> Divya becomes Present, other becomes Absent
        att_edit_csrf = extract_csrf(att_save.data)
        att_edit = self.client.post(
            "/organizer/attendance",
            data={
                "csrf_token": att_edit_csrf,
                "event_id": "1",
                f"attendance_{divya_reg_id}": "Present",
                f"attendance_{other_reg_id}": "Absent",
            },
            follow_redirects=True,
        )
        self.assertIn(b"1 Present, 1 Absent", att_edit.data)

        # Removing a registration with attendance recorded is blocked
        rem_csrf = extract_csrf(
            self.client.get("/organizer/events/1/registrations").data
        )
        rem_blocked = self.client.post(
            f"/organizer/registrations/{divya_reg_id}/remove",
            data={"csrf_token": rem_csrf},
            follow_redirects=True,
        )
        self.assertIn(b"attendance has already been recorded", rem_blocked.data)

        # Certificate unavailable before Completed
        self.assertEqual(
            c_divya.get(f"/student/certificates/{divya_reg_id}").status_code, 403
        )

        # Mark Event 1 Completed
        comp_csrf = extract_csrf(self.client.get("/organizer/events").data)
        self.client.post(
            "/organizer/events/1/complete", data={"csrf_token": comp_csrf}
        )

        # Present student Divya gets certificate (without sidebar), Absent student gets 403
        cert_resp = c_divya.get(f"/student/certificates/{divya_reg_id}")
        self.assertEqual(cert_resp.status_code, 200)
        self.assertIn(b"Divya Sharma", cert_resp.data)
        self.assertIn(b"CS101", cert_resp.data)
        self.assertIn(b"Systems Design Symposium", cert_resp.data)
        self.assertIn(b"Prof. Rajesh Iyer", cert_resp.data)
        self.assertNotIn(b"appSidebar", cert_resp.data)

        self.assertEqual(
            loser_client.get(f"/student/certificates/{other_reg_id}").status_code, 403
        )
        self.assertEqual(
            loser_client.get(f"/student/certificates/{divya_reg_id}").status_code, 403
        )

        # Safe deletion of student with history preserves historical records & reports
        del_st_csrf = extract_csrf(self.client.get("/organizer/students").data)
        self.client.post(
            "/organizer/students/1/delete",
            data={"csrf_token": del_st_csrf},
            follow_redirects=True,
        )
        # Divya's active session is terminated on next request
        self.assertEqual(
            c_divya.get("/student/dashboard", follow_redirects=False).status_code, 302
        )

        # Reports & CSV still retain Divya's historical attendance & registration
        csv_resp = self.client.get("/organizer/reports/export?department=CSE")
        self.assertEqual(csv_resp.status_code, 200)
        csv_rows = list(csv.DictReader(io.StringIO(csv_resp.data.decode("utf-8"))))
        divya_csv = [r for r in csv_rows if r["Roll Number"] == "CS101"]
        self.assertEqual(len(divya_csv), 1)
        self.assertEqual(divya_csv[0]["Registration Status"], "Registered")
        self.assertEqual(divya_csv[0]["Attendance Status"], "Present")

    def test_05_non_destructive_schema_migration(self) -> None:
        # Simulate an older DB containing existing data and verify init_db preserves it
        legacy_db = os.path.join(self.tmp_dir, "legacy.db")
        conn = sqlite3.connect(legacy_db)
        conn.execute(
            """
            CREATE TABLE users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                username TEXT NOT NULL UNIQUE,
                password_hash TEXT NOT NULL,
                role TEXT NOT NULL
            );
            """
        )
        conn.execute(
            """
            CREATE TABLE students (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL UNIQUE,
                full_name TEXT NOT NULL,
                roll_number TEXT NOT NULL UNIQUE,
                department TEXT NOT NULL,
                year TEXT NOT NULL
            );
            """
        )
        conn.execute(
            "INSERT INTO users (username, password_hash, role) VALUES ('legacy_org', 'hash', 'organizer');"
        )
        conn.commit()
        conn.close()

        init_db(legacy_db)

        check = get_db_connection(legacy_db)
        row = check.execute(
            "SELECT username, full_name, is_active FROM users WHERE username = 'legacy_org';"
        ).fetchone()
        check.close()
        self.assertIsNotNone(row)
        self.assertEqual(row["username"], "legacy_org")
        self.assertEqual(row["is_active"], 1)

    def test_06_landing_explore_charts_confetti_and_ticket_pass(self) -> None:
        # Empty landing page renders cinematic showcase with 0 demo data
        landing = self.client.get("/")
        self.assertEqual(landing.status_code, 200)
        self.assertIn(b"Create Moments. Manage Experiences.", landing.data)
        self.assertIn(b"Explore Events", landing.data)
        self.assertIn(b"Start Organizing", landing.data)
        self.assertIn(b"eventra-logo-badge.png", landing.data)

        # Public explore empty state before any organizer events exist
        explore_empty = self.client.get("/explore")
        self.assertEqual(explore_empty.status_code, 200)
        self.assertIn(b"No upcoming events match your criteria", explore_empty.data)

        self._setup_organizer(full_name="Prof. Mira Rao")
        self._login(self.client, "organizer", "org_admin", "OrganizerPass123")
        self._add_student(
            self.client, "Aarav Menon", "CS501", "CSE", "3rd Year", "aarav.m"
        )

        next_week = (date.today() + timedelta(days=6)).isoformat()
        self._create_event(
            self.client,
            "Neural Summit 2026",
            "Technical",
            "Grand Auditorium",
            next_week,
            "10:00",
            next_week,
            "50",
        )

        # Organizer dashboard includes Chart.js JSON datasets backed by DB
        org_dash = self.client.get("/organizer/dashboard")
        self.assertEqual(org_dash.status_code, 200)
        self.assertIn(b"orgOccupancyChart", org_dash.data)
        self.assertIn(b"orgCategoryChart", org_dash.data)

        # Public explore shows real event and supports venue/category/sort filtering
        explore_full = self.client.get("/explore?category=Technical&venue=Grand+Auditorium&sort=trending")
        self.assertEqual(explore_full.status_code, 200)
        self.assertIn(b"Neural Summit 2026", explore_full.data)
        pub_detail = self.client.get("/explore/1")
        self.assertEqual(pub_detail.status_code, 200)
        self.assertIn(b"Grand Auditorium", pub_detail.data)
        self.assertEqual(self.client.get("/explore/999").status_code, 404)

        # Organizer reports analytics includes performance charts
        org_reports = self.client.get("/organizer/reports")
        self.assertEqual(org_reports.status_code, 200)
        self.assertIn(b"reportsPerfChart", org_reports.data)
        self.assertIn(b"reportsCatChart", org_reports.data)

        # Student login -> booking emits confetti flag once + digital ticket pass present
        stu = self.app.test_client()
        self._login(stu, "student", "aarav.m", "StudentPass123")
        ev_page = stu.get("/student/events/1")
        csrf_s = extract_csrf(ev_page.data)
        booked = stu.post(
            "/student/events/1/register",
            data={"csrf_token": csrf_s, "next": "/student/events/1"},
            follow_redirects=True,
        )
        self.assertEqual(booked.status_code, 200)
        self.assertIn(b'data-celebrate-booking="Neural Summit 2026"', booked.data)

        # Subsequent reload must NOT replay confetti
        reloaded = stu.get("/student/events/1")
        self.assertNotIn(b"data-celebrate-booking=", reloaded.data)

        # Duplicate blocked registration must NOT set confetti
        dup_attempt = stu.post(
            "/student/events/1/register",
            data={"csrf_token": extract_csrf(reloaded.data), "next": "/student/events/1"},
            follow_redirects=True,
        )
        self.assertNotIn(b"data-celebrate-booking=", dup_attempt.data)

        # Student dashboard chart and My Registrations Ticket Pass QR data
        s_dash = stu.get("/student/dashboard")
        self.assertEqual(s_dash.status_code, 200)
        self.assertIn(b"studentCategoryChart", s_dash.data)

        my_regs = stu.get("/student/registrations")
        self.assertEqual(my_regs.status_code, 200)
        self.assertIn(b"EVENTRA-REG-1-CS501-EV1", my_regs.data)
        self.assertIn(b"data-open-pass", my_regs.data)

    def test_07_separate_student_and_teacher_login_portals(self) -> None:
        self._setup_organizer(full_name="Dr. Kiran Deshmukh", username="prof_kiran")
        teacher_client = self.app.test_client()

        # Role-specific unauthenticated redirects
        r_stu = teacher_client.get("/student/dashboard", follow_redirects=False)
        self.assertEqual(r_stu.status_code, 302)
        self.assertIn("/student/login", r_stu.headers["Location"])

        r_org = teacher_client.get("/organizer/dashboard", follow_redirects=False)
        self.assertEqual(r_org.status_code, 302)
        self.assertIn("/teacher/login", r_org.headers["Location"])

        # /organizer/login redirects to /teacher/login
        r_alias = teacher_client.get("/organizer/login", follow_redirects=False)
        self.assertEqual(r_alias.status_code, 302)
        self.assertIn("/teacher/login", r_alias.headers["Location"])

        # Landing page exposes top navigation actions (Explore, Create Account, Student Login, Teacher Login, Admin Login) + loader hooks
        landing = teacher_client.get("/")
        self.assertEqual(landing.status_code, 200)
        self.assertIn(b"landing-top-actions", landing.data)
        self.assertIn(b"/explore", landing.data)
        self.assertIn(b"/register", landing.data)
        self.assertIn(b"/student/login", landing.data)
        self.assertIn(b"/teacher/login", landing.data)
        self.assertIn(b"/admin/login", landing.data)
        self.assertIn(b"scrollProgressBar", landing.data)
        self.assertIn(b"appPreloader", landing.data)
        self.assertIn(b"routeLoaderBar", landing.data)
        self.assertIn(b"eventraLoaderPill", landing.data)

        # Dedicated Teacher Login blocks tampered role='student' and signs in teacher
        t_page = teacher_client.get("/teacher/login")
        self.assertEqual(t_page.status_code, 200)
        self.assertIn(b"Teacher &amp; Organizer Login", t_page.data)
        t_csrf = extract_csrf(t_page.data)

        # Authenticate teacher on /teacher/login cleanly to add a student
        t_login = teacher_client.post(
            "/teacher/login",
            data={
                "csrf_token": t_csrf,
                "role": "student",  # Ignored: portal enforces organizer
                "username": "prof_kiran",
                "password": "OrganizerPass123",
            },
            follow_redirects=True,
        )
        self.assertEqual(t_login.status_code, 200)
        self.assertIn(b"Organizer Dashboard", t_login.data)

        self._add_student(
            teacher_client,
            "Diya Kulkarni",
            "CS26-099",
            "CSE",
            "2nd Year",
            "diya.k",
            password="StudentPass123",
        )

        # Teacher cannot log in via Student Portal even with tampered role
        stu_client = self.app.test_client()
        s_page = stu_client.get("/student/login")
        self.assertEqual(s_page.status_code, 200)
        self.assertIn(b"Student Portal Login", s_page.data)
        s_csrf = extract_csrf(s_page.data)

        wrong_portal = stu_client.post(
            "/student/login",
            data={
                "csrf_token": s_csrf,
                "role": "organizer",
                "username": "prof_kiran",
                "password": "OrganizerPass123",
            },
            follow_redirects=True,
        )
        self.assertIn(b"Invalid username, password, or selected role", wrong_portal.data)

        # Student cannot log in via Teacher Portal even with tampered role
        t2_client = self.app.test_client()
        t2_csrf = extract_csrf(t2_client.get("/teacher/login").data)
        wrong_teacher = t2_client.post(
            "/teacher/login",
            data={
                "csrf_token": t2_csrf,
                "role": "student",
                "username": "diya.k",
                "password": "StudentPass123",
            },
            follow_redirects=True,
        )
        self.assertIn(b"Invalid username, password, or selected role", wrong_teacher.data)

        # Student logs in on /student/login and logs out back to /student/login
        s_ok = stu_client.post(
            "/student/login",
            data={
                "csrf_token": extract_csrf(stu_client.get("/student/login").data),
                "username": "diya.k",
                "password": "StudentPass123",
            },
            follow_redirects=True,
        )
        self.assertEqual(s_ok.status_code, 200)
        self.assertIn(b"Diya Kulkarni", s_ok.data)

        s_logout = stu_client.post(
            "/logout",
            data={"csrf_token": extract_csrf(s_ok.data)},
            follow_redirects=False,
        )
        self.assertEqual(s_logout.status_code, 302)
        self.assertIn("/student/login", s_logout.headers["Location"])

        # Teacher logs out back to /teacher/login
        t_dash = teacher_client.get("/organizer/dashboard")
        t_logout = teacher_client.post(
            "/logout",
            data={"csrf_token": extract_csrf(t_dash.data)},
            follow_redirects=False,
        )
        self.assertEqual(t_logout.status_code, 302)
        self.assertIn("/teacher/login", t_logout.headers["Location"])

    def test_08_create_account_and_email_style_admin_login(self) -> None:
        # First organizer setup with email-style Admin ID
        self._setup_organizer(
            full_name="Sinchana J",
            username="Sinchanaj@eventra.in",
            password="AdminStrongPass1!",
        )

        # Login page exposes Create Student Account option (/register)
        t_login_page = self.client.get("/teacher/login")
        self.assertEqual(t_login_page.status_code, 200)
        self.assertIn(b"/register", t_login_page.data)

        # Public Student Account creation via /register and /student/register
        self.assertEqual(self.client.get("/register").status_code, 200)
        reg_page = self.client.get("/student/register")
        self.assertEqual(reg_page.status_code, 200)
        self.assertIn(b"Create Student Account", reg_page.data)
        reg_csrf = extract_csrf(reg_page.data)

        reg_post = self.client.post(
            "/student/register",
            data={
                "csrf_token": reg_csrf,
                "full_name": "Kavya Nair",
                "roll_number": "EC26-014",
                "department": "ECE",
                "year": "2nd Year",
                "username": "kavya@eventra.in",
                "password": "StudentPass123",
                "confirm_password": "StudentPass123",
            },
            follow_redirects=True,
        )
        self.assertEqual(reg_post.status_code, 200)
        self.assertIn(b"Account created for Kavya Nair", reg_post.data)

        # Newly registered student signs in on /student/login, blocked from /organizer/coordinators
        stu = self.app.test_client()
        s_csrf = extract_csrf(stu.get("/student/login").data)
        s_login = stu.post(
            "/student/login",
            data={
                "csrf_token": s_csrf,
                "username": "kavya@eventra.in",
                "password": "StudentPass123",
            },
            follow_redirects=True,
        )
        self.assertEqual(s_login.status_code, 200)
        self.assertIn(b"Kavya Nair", s_login.data)
        self.assertEqual(stu.get("/organizer/coordinators").status_code, 403)

        # Admin portal (/admin/login) signs in organizer accounts, blocks students, and returns to /admin/login on logout
        adm_client = self.app.test_client()
        adm_page = adm_client.get("/admin/login")
        self.assertEqual(adm_page.status_code, 200)
        self.assertIn(b"Admin Portal Login", adm_page.data)
        adm_csrf = extract_csrf(adm_page.data)
        adm_bad = adm_client.post(
            "/admin/login",
            data={
                "csrf_token": adm_csrf,
                "username": "kavya@eventra.in",
                "password": "StudentPass123",
            },
            follow_redirects=True,
        )
        self.assertIn(b"Invalid Admin login ID or password", adm_bad.data)

        # Admin signs in with email-style ID via /admin/login & creates a second coordinator
        admin = self.app.test_client()
        a_csrf = extract_csrf(admin.get("/admin/login").data)
        a_login = admin.post(
            "/admin/login",
            data={
                "csrf_token": a_csrf,
                "username": "Sinchanaj@eventra.in",
                "password": "AdminStrongPass1!",
            },
            follow_redirects=True,
        )
        self.assertEqual(a_login.status_code, 200)
        self.assertIn(b"Welcome back, Sinchana J", a_login.data)

        coord_page = admin.get("/organizer/coordinators")
        self.assertEqual(coord_page.status_code, 200)
        coord_post = admin.post(
            "/organizer/coordinators",
            data={
                "csrf_token": extract_csrf(coord_page.data),
                "full_name": "Prof. Harish Rao",
                "username": "harish@eventra.in",
                "password": "FacultyPass123",
                "confirm_password": "FacultyPass123",
            },
            follow_redirects=True,
        )
        self.assertEqual(coord_post.status_code, 200)
        self.assertIn(b"harish@eventra.in", coord_post.data)

        admin_logout = admin.post(
            "/logout",
            data={"csrf_token": extract_csrf(coord_post.data)},
            follow_redirects=False,
        )
        self.assertEqual(admin_logout.status_code, 302)
        self.assertIn("/admin/login", admin_logout.headers["Location"])

    def test_09_custom_event_cover_upload_url_and_security(self) -> None:
        self._setup_organizer(full_name="Sinchana J", username="Sinchanaj@eventra.in")
        self._login(self.client, "organizer", "Sinchanaj@eventra.in", "OrganizerPass123")
        self._add_student(
            self.client, "Riya Sharma", "CS26-077", "CSE", "2nd Year", "riya@eventra.in"
        )

        # Valid 1x1 transparent PNG bytes
        valid_png = (
            b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
            b"\x08\x06\x00\x00\x00\x1f\x15c4\x00\x00\x00\nIDATx\x9cc\x00\x01\x00"
            b"\x00\x05\x00\x01\r\n-\xb4\x00\x00\x00\x00IEND\xaeB`\x82"
        )
        next_week = (date.today() + timedelta(days=5)).isoformat()

        # Reject fake SVG disguised as PNG & reject non-HTTP cover URLs
        create_page = self.client.get("/organizer/events/create")
        self.assertIn(b'enctype="multipart/form-data"', create_page.data)
        bad_upload = self.client.post(
            "/organizer/events/create",
            data={
                "csrf_token": extract_csrf(create_page.data),
                "title": "Mastering Kali Linux",
                "description": "Hands-on offensive security workshop and lab exercises.",
                "category": "Workshop",
                "venue": "4th Floor Lab Main Building",
                "event_date": next_week,
                "start_time": "10:00",
                "registration_deadline": next_week,
                "max_participants": "50",
                "cover_file": (io.BytesIO(b"<svg onload=alert(1)></svg>"), "fake.png"),
            },
            content_type="multipart/form-data",
            follow_redirects=True,
        )
        self.assertIn(b"Unsupported image format", bad_upload.data)

        bad_url = self.client.post(
            "/organizer/events/create",
            data={
                "csrf_token": extract_csrf(bad_upload.data),
                "title": "Mastering Kali Linux",
                "description": "Hands-on offensive security workshop and lab exercises.",
                "category": "Workshop",
                "venue": "4th Floor Lab Main Building",
                "event_date": next_week,
                "start_time": "10:00",
                "registration_deadline": next_week,
                "max_participants": "50",
                "cover_url": "javascript:alert(1)",
            },
            content_type="multipart/form-data",
            follow_redirects=True,
        )
        self.assertIn(b"must start with http:// or https://", bad_url.data)

        # Create event with valid uploaded PNG poster
        created = self.client.post(
            "/organizer/events/create",
            data={
                "csrf_token": extract_csrf(bad_url.data),
                "title": "Mastering Kali Linux",
                "description": "Hands-on offensive security workshop and lab exercises.",
                "category": "Workshop",
                "venue": "4th Floor Lab Main Building",
                "event_date": next_week,
                "start_time": "10:00",
                "registration_deadline": next_week,
                "max_participants": "50",
                "cover_file": (io.BytesIO(valid_png), "kali_poster.png"),
            },
            content_type="multipart/form-data",
            follow_redirects=True,
        )
        self.assertEqual(created.status_code, 200)
        self.assertIn(b"/events/1/cover?v=", created.data)

        # Cover endpoint serves raw PNG cleanly with nosniff header
        media = self.client.get("/events/1/cover")
        self.assertEqual(media.status_code, 200)
        self.assertEqual(media.mimetype, "image/png")
        self.assertEqual(media.data, valid_png)
        self.assertEqual(media.headers.get("X-Content-Type-Options"), "nosniff")

        # Website showcase, explore, detail, and student browse all render the custom image
        for path in ("/", "/explore", "/explore/1"):
            r = self.client.get(path)
            self.assertEqual(r.status_code, 200)
            self.assertIn(b"/events/1/cover?v=", r.data)

        stu = self.app.test_client()
        self._login(stu, "student", "riya@eventra.in", "StudentPass123")
        for s_path in ("/student/events", "/student/events/1"):
            r = stu.get(s_path)
            self.assertEqual(r.status_code, 200)
            self.assertIn(b"/events/1/cover?v=", r.data)

        # Editing event title without re-uploading preserves existing uploaded poster
        edit_page = self.client.get("/organizer/events/1/edit")
        self.assertIn(b"Remove custom cover", edit_page.data)
        edited = self.client.post(
            "/organizer/events/1/edit",
            data={
                "csrf_token": extract_csrf(edit_page.data),
                "title": "Mastering Kali Linux Pro",
                "description": "Hands-on offensive security workshop and lab exercises.",
                "category": "Workshop",
                "venue": "4th Floor Lab Main Building",
                "event_date": next_week,
                "start_time": "10:00",
                "registration_deadline": next_week,
                "max_participants": "50",
                "cover_url": "",
            },
            content_type="multipart/form-data",
            follow_redirects=True,
        )
        self.assertIn(b"Mastering Kali Linux Pro", edited.data)
        self.assertIn(b"/events/1/cover?v=", edited.data)

        # Switching to HTTPS URL updates cover and clearing via remove_cover reverts to default
        url_swap = self.client.post(
            "/organizer/events/1/edit",
            data={
                "csrf_token": extract_csrf(self.client.get("/organizer/events/1/edit").data),
                "title": "Mastering Kali Linux Pro",
                "description": "Hands-on offensive security workshop and lab exercises.",
                "category": "Workshop",
                "venue": "4th Floor Lab Main Building",
                "event_date": next_week,
                "start_time": "10:00",
                "registration_deadline": next_week,
                "max_participants": "50",
                "cover_url": "https://cdn.example.edu/kali-banner.jpg",
            },
            content_type="multipart/form-data",
            follow_redirects=True,
        )
        self.assertIn(b"https://cdn.example.edu/kali-banner.jpg", url_swap.data)
        redir_cover = self.client.get("/events/1/cover", follow_redirects=False)
        self.assertEqual(redir_cover.status_code, 302)
        self.assertEqual(
            redir_cover.headers["Location"], "https://cdn.example.edu/kali-banner.jpg"
        )

        reset_cover = self.client.post(
            "/organizer/events/1/edit",
            data={
                "csrf_token": extract_csrf(self.client.get("/organizer/events/1/edit").data),
                "title": "Mastering Kali Linux Pro",
                "description": "Hands-on offensive security workshop and lab exercises.",
                "category": "Workshop",
                "venue": "4th Floor Lab Main Building",
                "event_date": next_week,
                "start_time": "10:00",
                "registration_deadline": next_week,
                "max_participants": "50",
                "remove_cover": "1",
            },
            content_type="multipart/form-data",
            follow_redirects=True,
        )
        self.assertIn(b"/static/images/covers/workshop.jpg", reset_cover.data)


if __name__ == "__main__":
    unittest.main()
