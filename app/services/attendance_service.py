import csv
import datetime
import io
import logging
import re
from collections import defaultdict

from sqlalchemy.orm import Session

from app.config import settings
from app.database import as_utc, utcnow
from app.models import Attendance, AttendanceSession, Course, Enrollment, FacultyUser, Student
from app.services.qr_service import generate_qr_image_b64
from app.utils.dependencies import natural_sort_key
from app.utils.network import validate_same_network
from app.utils.security import create_signed_token, generate_nonce, hash_password, sanitize_csv_cell, verify_signed_token

logger = logging.getLogger(__name__)

_COURSE_CODE_RE = re.compile(r"^[A-Z0-9][A-Z0-9_-]{1,31}$")
_ROLL_NUMBER_RE = re.compile(r"^[A-Z0-9][A-Z0-9_./-]{1,63}$")
_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def normalize_course_code(raw: str) -> str:
    return re.sub(r"\s+", "", (raw or "").strip().upper())


def validate_course_code(raw: str) -> str:
    code = normalize_course_code(raw)
    if not _COURSE_CODE_RE.match(code):
        raise ValueError("Course code must be 2-32 letters, digits, hyphens, or underscores.")
    return code


def normalize_roll_number(raw: str) -> str:
    return (raw or "").strip().upper()


def validate_roll_number(raw: str) -> str:
    roll = normalize_roll_number(raw)
    if not _ROLL_NUMBER_RE.match(roll):
        raise ValueError("Roll number must be 2-64 alphanumeric characters (.-_/ allowed).")
    return roll


def issue_rotating_qr(session_obj: AttendanceSession, db: Session, *, force: bool = False) -> dict:
    """Ensure the session has a fresh rotating nonce and return its signed token and QR image."""
    now = utcnow()
    expires_at = as_utc(session_obj.nonce_expires_at)

    needs_rotation = (
        force
        or not session_obj.current_nonce
        or expires_at is None
        or now >= expires_at
    )

    if needs_rotation and session_obj.status == "active":
        session_obj.previous_nonce = session_obj.current_nonce
        session_obj.current_nonce = generate_nonce(16)
        expires_at = now + datetime.timedelta(seconds=session_obj.rotation_seconds)
        session_obj.nonce_expires_at = expires_at
        db.commit()
        db.refresh(session_obj)

    if session_obj.status != "active" or not session_obj.current_nonce or expires_at is None:
        return {
            "active": False,
            "status": session_obj.status,
            "token": None,
            "qr_b64": None,
            "expires_in": 0,
            "rotation_seconds": session_obj.rotation_seconds,
            "expires_at": None,
        }

    payload = {
        "sid": session_obj.id,
        "c": session_obj.course.code,
        "n": session_obj.current_nonce,
        "ip": session_obj.creator_ip or "",
        "iat": int(now.timestamp()),
        "exp": int(expires_at.timestamp()),
    }
    token = create_signed_token(payload)
    remaining = max(0.0, (expires_at - now).total_seconds())
    return {
        "active": True,
        "status": session_obj.status,
        "token": token,
        "qr_b64": generate_qr_image_b64(token),
        "expires_in": round(remaining, 1),
        "rotation_seconds": session_obj.rotation_seconds,
        "expires_at": expires_at.isoformat(),
    }


def record_qr_attendance(
    *,
    student: Student,
    qr_token: str,
    client_ip: str,
    db: Session,
) -> tuple[str, str, dict]:
    """Validate a scanned rotating QR token and mark attendance.

    Returns (outcome, message, meta) where outcome is one of:
    'present', 'already_marked', 'expired', 'network_error', 'not_enrolled', 'inactive', 'invalid'.
    """
    try:
        payload = verify_signed_token(qr_token)
    except ValueError as exc:
        return "invalid", f"Invalid QR code: {exc}", {}

    sid = payload.get("sid")
    nonce = payload.get("n")
    exp = payload.get("exp")
    if not isinstance(sid, int) or not isinstance(nonce, str) or not isinstance(exp, (int, float)):
        return "invalid", "QR code is missing required session fields.", {}

    session_obj = db.query(AttendanceSession).filter(AttendanceSession.id == sid).first()
    if not session_obj:
        return "invalid", "Attendance session was not found.", {}

    course = session_obj.course
    meta = {
        "course_code": course.code,
        "course_title": course.title,
        "session_title": session_obj.title or session_obj.session_date.isoformat(),
        "session_date": session_obj.session_date.isoformat(),
    }

    if session_obj.status == "paused":
        return "inactive", "This session is currently paused by the instructor. Wait for it to resume.", meta
    if session_obj.status == "ended":
        return "expired", "This attendance session has already ended.", meta

    now = utcnow()
    now_ts = now.timestamp()
    if now_ts > exp + settings.QR_GRACE_SECONDS:
        return "expired", "QR code expired. Scan the latest code displayed on the screen.", meta

    valid_nonces = {session_obj.current_nonce}
    if session_obj.previous_nonce:
        valid_nonces.add(session_obj.previous_nonce)
    if nonce not in valid_nonces:
        return "expired", "QR code has rotated. Scan the latest code on the projector.", meta

    # Verify enrollment
    enrolled = (
        db.query(Enrollment.id)
        .filter(Enrollment.course_id == course.id, Enrollment.student_id == student.id)
        .first()
    )
    if not enrolled:
        return "not_enrolled", f"You are not enrolled in {course.code}. Contact your instructor.", meta

    # Optional per-session campus subnet check (can be disabled for NAT/mobile data sessions)
    if session_obj.enforce_subnet and not settings.SKIP_NETWORK_CHECK:
        if not validate_same_network(
            client_ip,
            session_obj.creator_ip or "",
            prefix_len=session_obj.subnet_prefix,
        ):
            return (
                "network_error",
                "Campus network check failed. Connect to the classroom Wi-Fi or ask your instructor to allow mobile data for this session.",
                meta,
            )

    existing = (
        db.query(Attendance)
        .filter(Attendance.session_id == session_obj.id, Attendance.student_id == student.id)
        .first()
    )
    if existing and existing.status == "present":
        marked = as_utc(existing.marked_at)
        meta["marked_at"] = marked.strftime("%H:%M:%S UTC") if marked else ""
        return "already_marked", f"Already marked present for {course.code}.", meta

    if existing:
        existing.status = "present"
        existing.source = "qr"
        existing.note = existing.note or ""
        existing.marked_at = now
        existing.updated_at = now
        record = existing
    else:
        record = Attendance(
            session_id=session_obj.id,
            student_id=student.id,
            status="present",
            source="qr",
            note="",
            marked_at=now,
            updated_at=now,
        )
        db.add(record)
    db.commit()

    meta["marked_at"] = now.strftime("%H:%M:%S UTC")
    return "present", f"Marked present for {course.code} ({course.title}).", meta


def compute_course_summary(course: Course, db: Session) -> dict:
    """Compute roster-level attendance summary for a course."""
    sessions = (
        db.query(AttendanceSession)
        .filter(AttendanceSession.course_id == course.id)
        .order_by(AttendanceSession.session_date.desc(), AttendanceSession.started_at.desc())
        .all()
    )
    session_ids = [s.id for s in sessions]
    total_sessions = len(session_ids)

    enrolled_students = (
        db.query(Student)
        .join(Enrollment, Enrollment.student_id == Student.id)
        .filter(Enrollment.course_id == course.id, Student.is_active == True)
        .all()
    )
    enrolled_students.sort(key=lambda s: natural_sort_key(s.roll_number))

    counts = defaultdict(lambda: {"present": 0, "excused": 0, "absent": 0})
    if session_ids:
        rows = (
            db.query(Attendance.student_id, Attendance.status)
            .filter(Attendance.session_id.in_(session_ids))
            .all()
        )
        for sid, st in rows:
            counts[sid][st] += 1

    roster = []
    shortage_count = 0
    pct_sum = 0.0
    for st in enrolled_students:
        c = counts[st.id]
        present = c["present"]
        excused = c["excused"]
        attended = present + excused
        absent = max(0, total_sessions - attended)
        pct = (attended / total_sessions * 100.0) if total_sessions > 0 else 100.0
        below_threshold = total_sessions > 0 and pct < course.min_attendance_pct
        if below_threshold:
            shortage_count += 1
        pct_sum += pct
        roster.append(
            {
                "student_id": st.id,
                "roll_number": st.roll_number,
                "name": st.name or st.roll_number,
                "email": st.email or "",
                "program": st.program or "",
                "present": present,
                "excused": excused,
                "absent": absent,
                "attended": attended,
                "total": total_sessions,
                "percentage": round(pct, 1),
                "below_threshold": below_threshold,
            }
        )

    avg_pct = round(pct_sum / len(roster), 1) if roster else 0.0
    active_session = next((s for s in sessions if s.status in ("active", "paused")), None)

    return {
        "course": course,
        "sessions": sessions,
        "active_session": active_session,
        "total_sessions": total_sessions,
        "enrolled_count": len(roster),
        "shortage_count": shortage_count,
        "avg_attendance_pct": avg_pct if total_sessions > 0 else 0.0,
        "roster": roster,
    }


def compute_session_feed(session_obj: AttendanceSession, db: Session) -> dict:
    """Return live status rows for all enrolled students in a session."""
    enrolled = (
        db.query(Student)
        .join(Enrollment, Enrollment.student_id == Student.id)
        .filter(Enrollment.course_id == session_obj.course_id, Student.is_active == True)
        .all()
    )
    enrolled.sort(key=lambda s: natural_sort_key(s.roll_number))

    att_rows = db.query(Attendance).filter(Attendance.session_id == session_obj.id).all()
    att_map = {a.student_id: a for a in att_rows}

    records = []
    present_count = 0
    excused_count = 0
    for st in enrolled:
        rec = att_map.get(st.id)
        st_status = rec.status if rec else "absent"
        if st_status == "present":
            present_count += 1
        elif st_status == "excused":
            excused_count += 1
        marked_at = as_utc(rec.marked_at) if rec else None
        records.append(
            {
                "student_id": st.id,
                "roll_number": st.roll_number,
                "name": st.name or st.roll_number,
                "status": st_status,
                "source": rec.source if rec else "",
                "note": rec.note if rec else "",
                "time": marked_at.strftime("%H:%M:%S") if (marked_at and st_status in ("present", "excused")) else "",
            }
        )

    return {
        "session_id": session_obj.id,
        "status": session_obj.status,
        "enrolled_count": len(enrolled),
        "present_count": present_count,
        "excused_count": excused_count,
        "absent_count": max(0, len(enrolled) - present_count - excused_count),
        "records": records,
    }


def compute_student_summary(student: Student, db: Session) -> dict:
    """Compute course-wise attendance percentages and recent history for a student."""
    courses = (
        db.query(Course)
        .join(Enrollment, Enrollment.course_id == Course.id)
        .filter(Enrollment.student_id == student.id)
        .order_by(Course.code)
        .all()
    )

    course_cards = []
    history = []
    total_all = 0
    attended_all = 0
    shortage_courses = 0

    for course in courses:
        sessions = (
            db.query(AttendanceSession)
            .filter(AttendanceSession.course_id == course.id)
            .order_by(AttendanceSession.session_date.desc(), AttendanceSession.started_at.desc())
            .all()
        )
        session_ids = [s.id for s in sessions]
        att_map = {}
        if session_ids:
            rows = (
                db.query(Attendance)
                .filter(
                    Attendance.student_id == student.id,
                    Attendance.session_id.in_(session_ids),
                )
                .all()
            )
            att_map = {r.session_id: r for r in rows}

        present = sum(1 for r in att_map.values() if r.status == "present")
        excused = sum(1 for r in att_map.values() if r.status == "excused")
        attended = present + excused
        total = len(sessions)
        pct = (attended / total * 100.0) if total > 0 else 100.0
        below = total > 0 and pct < course.min_attendance_pct
        if below:
            shortage_courses += 1

        classes_needed = 0
        if below:
            req = course.min_attendance_pct / 100.0
            # Smallest k >= 0 such that (attended + k) / (total + k) >= req
            while (attended + classes_needed) / (total + classes_needed) < req:
                classes_needed += 1

        total_all += total
        attended_all += attended

        course_cards.append(
            {
                "code": course.code,
                "title": course.title,
                "section": course.section,
                "min_pct": course.min_attendance_pct,
                "total": total,
                "present": present,
                "excused": excused,
                "absent": max(0, total - attended),
                "attended": attended,
                "percentage": round(pct, 1),
                "below_threshold": below,
                "classes_needed": classes_needed,
            }
        )

        for sess in sessions:
            rec = att_map.get(sess.id)
            marked_at = as_utc(rec.marked_at) if rec else None
            history.append(
                {
                    "date": sess.session_date,
                    "course_code": course.code,
                    "course_title": course.title,
                    "session_title": sess.title or "Lecture",
                    "status": rec.status if rec else "absent",
                    "source": rec.source if rec else "",
                    "time": marked_at.strftime("%H:%M") if (marked_at and rec and rec.status != "absent") else "",
                }
            )

    history.sort(key=lambda item: (item["date"], item["course_code"]), reverse=True)
    overall_pct = round(attended_all / total_all * 100.0, 1) if total_all > 0 else 100.0

    return {
        "courses": course_cards,
        "history": history[:40],
        "overall_pct": overall_pct if total_all > 0 else 0.0,
        "total_classes": total_all,
        "attended_classes": attended_all,
        "shortage_courses": shortage_courses,
    }


def import_students_csv(
    *,
    course: Course,
    csv_text: str,
    default_password: str,
    db: Session,
) -> dict:
    """Validate and bulk-import/enroll students from CSV text.

    Expected headers (case-insensitive): roll_number (required), name, email, program, password.
    Returns a summary dict with created, enrolled, skipped, and row-level errors.
    """
    report = {"created": 0, "enrolled": 0, "already_enrolled": 0, "errors": []}
    if not csv_text or not csv_text.strip():
        report["errors"].append("CSV file is empty.")
        return report

    reader = csv.DictReader(io.StringIO(csv_text.lstrip("\ufeff")))
    if not reader.fieldnames:
        report["errors"].append("Missing CSV header row.")
        return report

    norm_fields = {f.strip().lower(): f for f in reader.fieldnames if f}
    if "roll_number" not in norm_fields and "roll" not in norm_fields:
        report["errors"].append("CSV must contain a 'roll_number' column.")
        return report

    roll_key = norm_fields.get("roll_number") or norm_fields["roll"]
    name_key = norm_fields.get("name")
    email_key = norm_fields.get("email")
    program_key = norm_fields.get("program")
    password_key = norm_fields.get("password")

    cached_default_hash = hash_password(default_password) if default_password else None

    for row_idx, row in enumerate(reader, start=2):
        raw_roll = (row.get(roll_key) or "").strip()
        if not raw_roll:
            report["errors"].append(f"Row {row_idx}: missing roll_number.")
            continue
        try:
            roll = validate_roll_number(raw_roll)
        except ValueError as exc:
            report["errors"].append(f"Row {row_idx} ({raw_roll}): {exc}")
            continue

        name = (row.get(name_key) or "").strip() if name_key else ""
        email = (row.get(email_key) or "").strip().lower() if email_key else ""
        program = (row.get(program_key) or "").strip() if program_key else ""
        row_password = (row.get(password_key) or "").strip() if password_key else ""

        if email and not _EMAIL_RE.match(email):
            report["errors"].append(f"Row {row_idx} ({roll}): invalid email '{email}'.")
            continue

        student = db.query(Student).filter(Student.roll_number == roll).first()
        if not student:
            if email and db.query(Student.id).filter(Student.email == email).first():
                report["errors"].append(f"Row {row_idx} ({roll}): email '{email}' is already used by another student.")
                continue
            if row_password:
                pwd_hash = hash_password(row_password)
            elif cached_default_hash:
                pwd_hash = cached_default_hash
            else:
                report["errors"].append(f"Row {row_idx} ({roll}): password required for new student.")
                continue
            student = Student(
                roll_number=roll,
                name=name or roll,
                email=email or None,
                program=program,
                password_hash=pwd_hash,
            )
            db.add(student)
            db.flush()
            report["created"] += 1
        else:
            if name and not student.name:
                student.name = name
            if email and not student.email:
                if not db.query(Student.id).filter(Student.email == email, Student.id != student.id).first():
                    student.email = email
            if program and not student.program:
                student.program = program

        existing_enrollment = (
            db.query(Enrollment.id)
            .filter(Enrollment.course_id == course.id, Enrollment.student_id == student.id)
            .first()
        )
        if existing_enrollment:
            report["already_enrolled"] += 1
        else:
            db.add(Enrollment(course_id=course.id, student_id=student.id))
            report["enrolled"] += 1

    db.commit()
    return report


def build_course_summary_csv(course: Course, db: Session) -> str:
    summary = compute_course_summary(course, db)
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(
        [
            "Roll Number",
            "Name",
            "Program",
            "Present",
            "Excused",
            "Absent",
            "Attended",
            "Total Sessions",
            "Attendance %",
            "Status",
        ]
    )
    for row in summary["roster"]:
        status_label = "Shortage" if row["below_threshold"] else "Eligible"
        writer.writerow(
            [
                sanitize_csv_cell(row["roll_number"]),
                sanitize_csv_cell(row["name"]),
                sanitize_csv_cell(row["program"]),
                row["present"],
                row["excused"],
                row["absent"],
                row["attended"],
                row["total"],
                f"{row['percentage']:.1f}",
                status_label,
            ]
        )
    return buf.getvalue()


def build_session_csv(session_obj: AttendanceSession, db: Session) -> str:
    feed = compute_session_feed(session_obj, db)
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(
        [
            "Course Code",
            "Session Date",
            "Session Title",
            "Roll Number",
            "Name",
            "Status",
            "Source",
            "Marked At (UTC)",
            "Note",
        ]
    )
    for row in feed["records"]:
        writer.writerow(
            [
                sanitize_csv_cell(session_obj.course.code),
                session_obj.session_date.isoformat(),
                sanitize_csv_cell(session_obj.title or "Lecture"),
                sanitize_csv_cell(row["roll_number"]),
                sanitize_csv_cell(row["name"]),
                row["status"],
                row["source"],
                row["time"],
                sanitize_csv_cell(row["note"]),
            ]
        )
    return buf.getvalue()
