import asyncio
import datetime
import json
import os
import tempfile
import unittest
from http.cookies import SimpleCookie
from urllib.parse import urlencode

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

import main
from app.database import Base, get_db
from app.models import Attendance, Course, Student
from app.utils.security import create_signed_token, hash_password


def _call_asgi(method: str, path: str, *, form: dict | None = None, cookies: dict | None = None, client_ip: str = "192.168.1.50"):
    query_string = b""
    if "?" in path:
        path, qs = path.split("?", 1)
        query_string = qs.encode()

    body = urlencode(form).encode() if form is not None else b""
    headers = [(b"host", b"testserver")]
    if form is not None:
        headers.append((b"content-type", b"application/x-www-form-urlencoded"))
        headers.append((b"content-length", str(len(body)).encode()))
    if cookies:
        cookie_str = "; ".join(f"{k}={v}" for k, v in cookies.items())
        headers.append((b"cookie", cookie_str.encode()))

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


class RouteIntegrationTests(unittest.TestCase):
    def setUp(self):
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
            db.add(Course(code="CS101", teacher_password_hash=hash_password("tpass")))
            db.add(Student(roll_number="231210001", password_hash=hash_password("spass")))
            db.add(Student(roll_number="231210002", password_hash=hash_password("spass")))
            db.commit()
        finally:
            db.close()

    def tearDown(self):
        main.app.dependency_overrides.clear()
        self.engine.dispose()
        self.tmpdir.cleanup()

    def test_teacher_date_and_validity_validation(self):
        code, _, _, _ = _call_asgi("GET", "/teacher/qr-attendance/CS101?attendance_date=not-a-date")
        self.assertEqual(code, 400)

        code, _, _, _ = _call_asgi(
            "POST",
            "/teacher/generate-qr/CS101",
            form={"attendance_date": "2026-03-10", "validity_seconds": "0"},
        )
        self.assertEqual(code, 400)

        code, _, _, _ = _call_asgi(
            "POST",
            "/teacher/mark-attendance/CS101",
            form={"attendance_date": "2026-99-99"},
        )
        self.assertEqual(code, 400)

    def test_student_ownership_and_calendar_validation(self):
        code, _, _, cookies = _call_asgi("POST", "/student/login", form={"roll_number": "231210001"})
        self.assertEqual(code, 303)

        # Cross-student access must fail with 403
        code, _, _, _ = _call_asgi("GET", "/student/attendance/231210002", cookies=cookies)
        self.assertEqual(code, 403)

        # Invalid calendar month returns 400 instead of 500
        code, _, _, _ = _call_asgi("GET", "/student/attendance-data/231210001?year=2026&month=13", cookies=cookies)
        self.assertEqual(code, 400)

        code, _, body, _ = _call_asgi("GET", "/student/attendance-data/231210001?year=2026&month=3", cookies=cookies)
        self.assertEqual(code, 200)
        self.assertEqual(json.loads(body), {"days": []})

    def test_qr_generation_and_attendance_submission_flow(self):
        code, headers, _, _ = _call_asgi(
            "POST",
            "/teacher/generate-qr/CS101",
            form={"attendance_date": "2026-04-01", "validity_seconds": "120"},
            client_ip="192.168.1.10",
        )
        self.assertEqual(code, 303)
        self.assertIn("attendance_date=2026-04-01", headers["location"])

        db = self.TestingSessionLocal()
        try:
            qr_token = db.query(Course).filter(Course.code == "CS101").first().current_qr
        finally:
            db.close()
        self.assertIsNotNone(qr_token)

        _, _, _, cookies = _call_asgi("POST", "/student/login", form={"roll_number": "231210001"})

        # Different subnet rejected cleanly
        code, _, body, _ = _call_asgi(
            "POST",
            "/student/submit-attendance/231210001",
            form={"qr_token": qr_token},
            cookies=cookies,
            client_ip="10.0.0.5",
        )
        self.assertEqual(code, 200)
        self.assertIn("Not on the same network subnet", body)

        # Valid signed token missing payload keys renders error instead of HTTP 500
        incomplete_token = create_signed_token({"c": "CS101"})
        code, _, body, _ = _call_asgi(
            "POST",
            "/student/submit-attendance/231210001",
            form={"qr_token": incomplete_token},
            cookies=cookies,
            client_ip="192.168.1.50",
        )
        self.assertEqual(code, 200)
        self.assertIn("Invalid QR", body)

        # Matching subnet records attendance
        code, _, body, _ = _call_asgi(
            "POST",
            "/student/submit-attendance/231210001",
            form={"qr_token": qr_token},
            cookies=cookies,
            client_ip="192.168.1.50",
        )
        self.assertEqual(code, 200)
        self.assertIn("Attendance successfully marked!", body)

        db = self.TestingSessionLocal()
        try:
            rows = db.query(Attendance).filter(Attendance.date == datetime.datetime(2026, 4, 1)).all()
            self.assertEqual(len(rows), 1)
            self.assertTrue(rows[0].present)
        finally:
            db.close()


if __name__ == "__main__":
    unittest.main()
