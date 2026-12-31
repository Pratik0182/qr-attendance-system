import asyncio
import datetime
import json
import os
import re
import tempfile
import unittest
from unittest import mock
from http.cookies import SimpleCookie
from urllib.parse import urlencode

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

import main
from app.database import Base, get_db, utcnow
from app.models import Attendance, AttendanceSession, Course, Enrollment, FacultyUser, Student
from app.utils.rate_limit import rate_limiter
from app.utils.security import create_signed_token, hash_password


def _call_asgi(
    method: str,
    path: str,
    *,
    form: dict | None = None,
    raw_body: bytes | None = None,
    content_type: str | None = None,
    cookies: dict | None = None,
    extra_headers: dict | None = None,
    client_ip: str = "192.168.1.50",
):
    query_string = b""
    if "?" in path:
        path, qs = path.split("?", 1)
        query_string = qs.encode()

    if raw_body is not None:
        body = raw_body
    elif form is not None:
        body = urlencode(form).encode()
    else:
        body = b""

    headers = [(b"host", b"testserver")]
    if content_type:
        headers.append((b"content-type", content_type.encode()))
    elif form is not None:
        headers.append((b"content-type", b"application/x-www-form-urlencoded"))
    if body:
        headers.append((b"content-length", str(len(body)).encode()))
    if cookies:
        cookie_str = "; ".join(f"{k}={v}" for k, v in cookies.items())
        headers.append((b"cookie", cookie_str.encode()))
    if extra_headers:
        for k, v in extra_headers.items():
            headers.append((k.lower().encode(), v.encode()))

    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": method.upper(),
        "scheme": "http",
        "path": path,
        "raw_path": path.encode(),
        "query_string": query_string,
        "headers": headers,
        "client": (client_ip, 12345),
        "server": ("testserver", 80),
    }

    sent = False
    status_code = 500
    resp_headers = []
    chunks = []

    async def receive():
        nonlocal sent
        if not sent:
            sent = True
            return {"type": "http.request", "body": body, "more_body": False}
        return {"type": "http.disconnect"}

    async def send(message):
        nonlocal status_code, resp_headers
        if message["type"] == "http.response.start":
            status_code = message["status"]
            resp_headers = message.get("headers", [])
        elif message["type"] == "http.response.body":
            chunks.append(message.get("body", b""))

    asyncio.run(main.app(scope, receive, send))

    out_cookies = dict(cookies or {})
    parsed_headers = {}
    for k, v in resp_headers:
        key = k.decode().lower()
        val = v.decode()
        parsed_headers[key] = val
        if key == "set-cookie":
            c = SimpleCookie()
            c.load(val)
            for name, morsel in c.items():
                if morsel.value == "" or morsel["max-age"] == "0":
                    out_cookies.pop(name, None)
                else:
                    out_cookies[name] = morsel.value

    return status_code, parsed_headers, b"".join(chunks).decode("utf-8"), out_cookies


def _extract_csrf(html: str) -> str:
    match = re.search(r'<meta name="csrf-token" content="([^"]+)"', html)
    if not match:
        raise AssertionError("CSRF meta token missing from rendered HTML")
    return match.group(1)


def _multipart_file(field_name: str, filename: str, content: bytes, extra_fields: dict[str, str]):
    boundary = "----TestBoundary7MA4YWxkTrZu0gW"
    parts = []
    for k, v in extra_fields.items():
        parts.append(
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="{k}"\r\n\r\n'
            f"{v}\r\n".encode("utf-8")
        )
    parts.append(
        f"--{boundary}\r\n"
        f'Content-Disposition: form-data; name="{field_name}"; filename="{filename}"\r\n'
        f"Content-Type: text/csv\r\n\r\n".encode("utf-8")
        + content
        + f"\r\n--{boundary}--\r\n".encode("utf-8")
    )
    return b"".join(parts), f"multipart/form-data; boundary={boundary}"


class RouteIntegrationTests(unittest.TestCase):
    def setUp(self):
        rate_limiter.reset()
        self.tmpdir = tempfile.TemporaryDirectory()
        db_path = os.path.join(self.tmpdir.name, "test.db")
        self.engine = create_engine(f"sqlite:///{db_path}", connect_args={"check_same_thread": False})
        self.TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=self.engine)
        Base.metadata.create_all(bind=self.engine)

        def override_get_db():
            db = self.TestingSessionLocal()
            try:
                yield db
            finally:
                db.close()

        main.app.dependency_overrides[get_db] = override_get_db

        db = self.TestingSessionLocal()
        try:
            self.admin = FacultyUser(
                email="admin@test.edu",
                name="Admin User",
                role="admin",
                password_hash=hash_password("AdminPass@123", rounds=4),
            )
            self.teacher_a = FacultyUser(
                email="ta@test.edu",
                name="Teacher A",
                role="teacher",
                password_hash=hash_password("TeacherPass@123", rounds=4),
            )
            self.teacher_b = FacultyUser(
                email="tb@test.edu",
                name="Teacher B",
                role="teacher",
                password_hash=hash_password("TeacherPass@123", rounds=4),
            )
            db.add_all([self.admin, self.teacher_a, self.teacher_b])
            db.flush()

            self.course_a = Course(code="CS101", title="Intro CS", teacher_id=self.teacher_a.id)
            self.course_b = Course(code="EC201", title="Signals", teacher_id=self.teacher_b.id)
            db.add_all([self.course_a, self.course_b])
            db.flush()

            self.student_1 = Student(
                roll_number="24CS001",
                name="Aarav Sharma",
                password_hash=hash_password("StudentPass@123", rounds=4),
            )
            self.student_2 = Student(
                roll_number="24CS002",
                name="Diya Patel",
                password_hash=hash_password("StudentPass@123", rounds=4),
            )
            db.add_all([self.student_1, self.student_2])
            db.flush()

            # Enroll only student_1 in CS101
            db.add(Enrollment(course_id=self.course_a.id, student_id=self.student_1.id))
            db.commit()
            self.course_a_id = self.course_a.id
            self.teacher_a_id = self.teacher_a.id
            self.student_1_id = self.student_1.id
        finally:
            db.close()

    def tearDown(self):
        main.app.dependency_overrides.clear()
        self.engine.dispose()
        self.tmpdir.cleanup()

    def _login_faculty(self, email: str, password: str):
        _, _, html, cookies = _call_asgi("GET", "/teacher/login")
        csrf = _extract_csrf(html)
        code, headers, body, cookies = _call_asgi(
            "POST",
            "/teacher/login",
            form={"email": email, "password": password, "csrf_token": csrf},
            cookies=cookies,
        )
        return code, headers, body, cookies, csrf

    def _login_student(self, roll: str, password: str):
        _, _, html, cookies = _call_asgi("GET", "/student/login")
        csrf = _extract_csrf(html)
        code, headers, body, cookies = _call_asgi(
            "POST",
            "/student/login",
            form={"roll_number": roll, "password": password, "csrf_token": csrf},
            cookies=cookies,
        )
        return code, headers, body, cookies, csrf

    def _fresh_csrf(self, path: str, cookies: dict) -> str:
        _, _, html, _ = _call_asgi("GET", path, cookies=cookies)
        return _extract_csrf(html)

    def test_health_endpoint_reports_ok_and_security_headers(self):
        code, headers, body, _ = _call_asgi("GET", "/health")
        self.assertEqual(code, 200)
        self.assertEqual(json.loads(body)["status"], "ok")
        self.assertEqual(headers.get("x-content-type-options"), "nosniff")
        self.assertEqual(headers.get("x-frame-options"), "DENY")

    def test_auth_requires_real_password_and_csrf(self):
        # Missing CSRF rejected
        code, _, _, _ = _call_asgi(
            "POST", "/student/login", form={"roll_number": "24CS001", "password": "StudentPass@123"}
        )
        self.assertEqual(code, 403)

        # Wrong password rejected
        code, _, body, _, _ = self._login_student("24CS001", "wrong-password")
        self.assertEqual(code, 401)
        self.assertIn("Invalid roll number or password", body)

        # Wrong faculty password rejected
        code, _, _, _, _ = self._login_faculty("ta@test.edu", "wrong")
        self.assertEqual(code, 401)

        # Valid login works
        code, headers, _, cookies, _ = self._login_student("24CS001", "StudentPass@123")
        self.assertEqual(code, 303)
        self.assertEqual(headers["location"], "/student/attendance/24CS001")

        # IDOR blocked: student_1 cannot read student_2
        code, _, _, _ = _call_asgi("GET", "/student/attendance/24CS002", cookies=cookies)
        self.assertEqual(code, 403)

    def test_teacher_rbac_prevents_cross_course_access(self):
        # Unauthenticated redirects to login
        code, headers, _, _ = _call_asgi("GET", "/teacher/dashboard/CS101")
        self.assertEqual(code, 303)
        self.assertEqual(headers["location"], "/teacher/login")

        code, _, _, ta_cookies, _ = self._login_faculty("ta@test.edu", "TeacherPass@123")
        self.assertEqual(code, 303)

        # Teacher A can open CS101, blocked on EC201
        code, _, _, _ = _call_asgi("GET", "/teacher/dashboard/CS101", cookies=ta_cookies)
        self.assertEqual(code, 200)
        code, _, _, _ = _call_asgi("GET", "/teacher/dashboard/EC201", cookies=ta_cookies)
        self.assertEqual(code, 403)
        code, _, _, _ = _call_asgi("GET", "/teacher/courses/EC201/export.csv", cookies=ta_cookies)
        self.assertEqual(code, 403)

        # Admin can open both courses
        _, _, _, admin_cookies, _ = self._login_faculty("admin@test.edu", "AdminPass@123")
        code, _, _, _ = _call_asgi("GET", "/teacher/dashboard/EC201", cookies=admin_cookies)
        self.assertEqual(code, 200)

    def test_rotating_qr_lifecycle_subnet_and_duplicate_prevention(self):
        _, _, _, ta_cookies, _ = self._login_faculty("ta@test.edu", "TeacherPass@123")
        csrf = self._fresh_csrf("/teacher/dashboard/CS101", ta_cookies)

        # Start session with subnet enforcement enabled
        code, headers, _, _ = _call_asgi(
            "POST",
            "/teacher/courses/CS101/sessions",
            form={
                "csrf_token": csrf,
                "session_date": "2026-04-10",
                "title": "Lecture 1",
                "rotation_seconds": "20",
                "enforce_subnet": "1",
                "subnet_prefix": "24",
            },
            cookies=ta_cookies,
            client_ip="192.168.10.5",
        )
        self.assertEqual(code, 303)
        session_id = int(headers["location"].split("/sessions/")[1].split("/")[0])

        # Fetch active QR JSON
        code, _, body, _ = _call_asgi("GET", f"/teacher/api/sessions/{session_id}/qr", cookies=ta_cookies)
        self.assertEqual(code, 200)
        qr_data = json.loads(body)
        token_1 = qr_data["token"]
        self.assertTrue(qr_data["active"])

        # Login students
        _, _, _, s1_cookies, _ = self._login_student("24CS001", "StudentPass@123")
        s1_csrf = self._fresh_csrf("/student/scan-qr/24CS001", s1_cookies)
        _, _, _, s2_cookies, _ = self._login_student("24CS002", "StudentPass@123")
        s2_csrf = self._fresh_csrf("/student/scan-qr/24CS002", s2_cookies)

        # Different subnet rejected
        code, _, body, _ = _call_asgi(
            "POST",
            "/student/submit-attendance/24CS001",
            form={"qr_token": token_1, "csrf_token": s1_csrf},
            cookies=s1_cookies,
            extra_headers={"Accept": "application/json"},
            client_ip="10.0.0.8",
        )
        self.assertEqual(code, 400)
        self.assertEqual(json.loads(body)["outcome"], "network_error")

        # Unenrolled student rejected
        code, _, body, _ = _call_asgi(
            "POST",
            "/student/submit-attendance/24CS002",
            form={"qr_token": token_1, "csrf_token": s2_csrf},
            cookies=s2_cookies,
            extra_headers={"Accept": "application/json"},
            client_ip="192.168.10.42",
        )
        self.assertEqual(code, 400)
        self.assertEqual(json.loads(body)["outcome"], "not_enrolled")

        # Valid student check-in succeeds
        code, _, body, _ = _call_asgi(
            "POST",
            "/student/submit-attendance/24CS001",
            form={"qr_token": token_1, "csrf_token": s1_csrf},
            cookies=s1_cookies,
            extra_headers={"Accept": "application/json"},
            client_ip="192.168.10.42",
        )
        self.assertEqual(code, 200)
        self.assertEqual(json.loads(body)["outcome"], "present")

        # Duplicate check-in returns already_marked and keeps 1 DB row
        code, _, body, _ = _call_asgi(
            "POST",
            "/student/submit-attendance/24CS001",
            form={"qr_token": token_1, "csrf_token": s1_csrf},
            cookies=s1_cookies,
            extra_headers={"Accept": "application/json"},
            client_ip="192.168.10.42",
        )
        self.assertEqual(code, 200)
        self.assertEqual(json.loads(body)["outcome"], "already_marked")

        db = self.TestingSessionLocal()
        try:
            self.assertEqual(db.query(Attendance).filter(Attendance.session_id == session_id).count(), 1)
        finally:
            db.close()

        # Pause session rejects scans
        t_csrf = self._fresh_csrf(f"/teacher/sessions/{session_id}/project", ta_cookies)
        code, _, _, _ = _call_asgi(
            "POST",
            f"/teacher/sessions/{session_id}/control",
            form={"action": "pause", "csrf_token": t_csrf},
            cookies=ta_cookies,
            extra_headers={"Accept": "application/json"},
        )
        self.assertEqual(code, 200)
        code, _, body, _ = _call_asgi(
            "POST",
            "/student/submit-attendance/24CS001",
            form={"qr_token": token_1, "csrf_token": s1_csrf},
            cookies=s1_cookies,
            extra_headers={"Accept": "application/json"},
            client_ip="192.168.10.42",
        )
        self.assertEqual(json.loads(body)["outcome"], "inactive")

        # Resume and rotate twice invalidates old token_1
        _call_asgi(
            "POST",
            f"/teacher/sessions/{session_id}/control",
            form={"action": "resume", "csrf_token": t_csrf},
            cookies=ta_cookies,
            extra_headers={"Accept": "application/json"},
        )
        _call_asgi(
            "POST",
            f"/teacher/sessions/{session_id}/control",
            form={"action": "rotate", "csrf_token": t_csrf},
            cookies=ta_cookies,
            extra_headers={"Accept": "application/json"},
        )
        code, _, body, _ = _call_asgi(
            "POST",
            "/student/submit-attendance/24CS001",
            form={"qr_token": token_1, "csrf_token": s1_csrf},
            cookies=s1_cookies,
            extra_headers={"Accept": "application/json"},
            client_ip="192.168.10.42",
        )
        self.assertEqual(json.loads(body)["outcome"], "expired")

    def test_manual_override_and_csv_import_export(self):
        _, _, _, ta_cookies, _ = self._login_faculty("ta@test.edu", "TeacherPass@123")
        csrf = self._fresh_csrf("/teacher/courses/CS101/roster", ta_cookies)

        # Import CSV with 1 valid row and 1 invalid email row
        csv_bytes = (
            "roll_number,name,email,program\n"
            "24CS010,=FormulaName,valid@demo.edu,B.Tech CSE\n"
            "24CS011,Bad Email,not-an-email,B.Tech CSE\n"
        ).encode("utf-8")
        raw_body, ctype = _multipart_file(
            "csv_file",
            "roster.csv",
            csv_bytes,
            {"csrf_token": csrf, "default_password": "TempPassword@123"},
        )
        code, _, body, _ = _call_asgi(
            "POST",
            "/teacher/courses/CS101/roster/import",
            raw_body=raw_body,
            content_type=ctype,
            cookies=ta_cookies,
        )
        self.assertEqual(code, 200)
        self.assertIn("1 new accounts created", body)
        self.assertIn("invalid email", body)

        # Create a session and mark excused via manual override
        db = self.TestingSessionLocal()
        try:
            sess = AttendanceSession(
                course_id=self.course_a_id,
                created_by_id=self.teacher_a_id,
                title="Lab 1",
                session_date=datetime.date(2026, 4, 12),
                status="ended",
                rotation_seconds=20,
                enforce_subnet=False,
                started_at=utcnow(),
            )
            db.add(sess)
            db.commit()
            sess_id = sess.id
            s1_id = self.student_1_id
            s10_id = db.query(Student).filter(Student.roll_number == "24CS010").first().id
        finally:
            db.close()

        m_csrf = self._fresh_csrf(f"/teacher/sessions/{sess_id}/manual", ta_cookies)
        code, _, _, _ = _call_asgi(
            "POST",
            f"/teacher/sessions/{sess_id}/manual",
            form={
                "csrf_token": m_csrf,
                f"status_{s1_id}": "excused",
                f"note_{s1_id}": "Medical certificate",
                f"status_{s10_id}": "present",
                f"note_{s10_id}": "",
            },
            cookies=ta_cookies,
        )
        self.assertEqual(code, 303)

        # Export CSV sanitizes formula-starting name
        code, headers, csv_out, _ = _call_asgi("GET", "/teacher/courses/CS101/export.csv", cookies=ta_cookies)
        self.assertEqual(code, 200)
        self.assertIn("text/csv", headers.get("content-type", ""))
        self.assertIn("'=FormulaName", csv_out)
        self.assertIn("24CS001", csv_out)

    def test_login_rate_limiting_triggers_429(self):
        _, _, html, cookies = _call_asgi("GET", "/student/login")
        csrf = _extract_csrf(html)
        statuses = []
        for _ in range(14):
            code, _, _, _ = _call_asgi(
                "POST",
                "/student/login",
                form={"roll_number": "24CS001", "password": "bad", "csrf_token": csrf},
                cookies=cookies,
            )
            statuses.append(code)
        self.assertIn(429, statuses)

    def test_demo_buttons_hidden_when_seed_demo_disabled(self):
        with mock.patch("app.templating.settings.SEED_DEMO", False):
            code, _, html, _ = _call_asgi("GET", "/student/login")
            self.assertEqual(code, 200)
            self.assertNotIn("fillDemoStudent", html)

            code, _, html, _ = _call_asgi("GET", "/teacher/login")
            self.assertEqual(code, 200)
            self.assertNotIn("fillDemoFaculty", html)

    def test_calendar_validation(self):
        _, _, _, s1_cookies, _ = self._login_student("24CS001", "StudentPass@123")
        code, _, _, _ = _call_asgi(
            "GET",
            "/student/attendance-data/24CS001?year=2026&month=13",
            cookies=s1_cookies,
            extra_headers={"Accept": "application/json"},
        )
        self.assertEqual(code, 400)

        code, _, body, _ = _call_asgi(
            "GET",
            "/student/attendance-data/24CS001?year=2026&month=4",
            cookies=s1_cookies,
            extra_headers={"Accept": "application/json"},
        )
        self.assertEqual(code, 200)
        self.assertEqual(json.loads(body), {"days": []})


if __name__ == "__main__":
    unittest.main()
