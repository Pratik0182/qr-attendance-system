import datetime
import logging
import secrets
from sqlalchemy.orm import Session

from app.config import settings
from app.database import Base, SessionLocal, engine, utcnow
from app.models import Attendance, AttendanceSession, Course, Enrollment, FacultyUser, Student
from app.utils.security import hash_password

logger = logging.getLogger(__name__)


def _random_dev_password() -> str:
    return secrets.token_urlsafe(12)


def bootstrap_admin(db: Session) -> FacultyUser | None:
    """Create initial admin account if BOOTSTRAP_ADMIN_EMAIL and BOOTSTRAP_ADMIN_PASSWORD are set."""
    email = settings.BOOTSTRAP_ADMIN_EMAIL
    password = settings.BOOTSTRAP_ADMIN_PASSWORD
    if not email or not password:
        return None
    existing = db.query(FacultyUser).filter(FacultyUser.email == email).first()
    if existing:
        return existing
    admin = FacultyUser(
        email=email,
        name=settings.BOOTSTRAP_ADMIN_NAME or "Department Administrator",
        department="Administration",
        role="admin",
        password_hash=hash_password(password),
    )
    db.add(admin)
    db.commit()
    db.refresh(admin)
    logger.info("Created bootstrap admin account: %s", email)
    return admin


def seed_demo_data(db: Session) -> None:
    """Populate fictional demo department data. Only invoked when SEED_DEMO=1."""
    if db.query(FacultyUser).count() > 0 or db.query(Course).count() > 0:
        logger.info("Database already contains records; skipping demo seed.")
        return

    admin_pwd = settings.DEMO_ADMIN_PASSWORD or settings.BOOTSTRAP_ADMIN_PASSWORD or "AdminDemo@2026"
    teacher_pwd = settings.DEMO_TEACHER_PASSWORD or "FacultyDemo@2026"
    student_pwd = settings.DEMO_STUDENT_PASSWORD or "StudentDemo@2026"

    if settings.IS_PRODUCTION and not (
        settings.DEMO_ADMIN_PASSWORD and settings.DEMO_TEACHER_PASSWORD and settings.DEMO_STUDENT_PASSWORD
    ):
        logger.warning(
            "SEED_DEMO=1 in production without explicit DEMO_*_PASSWORD values; using fallback demo passwords."
        )

    admin_email = settings.BOOTSTRAP_ADMIN_EMAIL or "admin@demo.edu"
    admin = FacultyUser(
        email=admin_email,
        name="Dr. Meera Kulkarni",
        department="Computer Science",
        role="admin",
        password_hash=hash_password(admin_pwd),
    )
    prof_verma = FacultyUser(
        email="r.verma@demo.edu",
        name="Prof. Rajesh Verma",
        department="Computer Science",
        role="teacher",
        password_hash=hash_password(teacher_pwd),
    )
    prof_nair = FacultyUser(
        email="a.nair@demo.edu",
        name="Dr. Ananya Nair",
        department="Electronics & Comm.",
        role="teacher",
        password_hash=hash_password(teacher_pwd),
    )
    db.add_all([admin, prof_verma, prof_nair])
    db.flush()

    courses_spec = [
        ("CSBB254", "Software Engineering", "A", "CSE", "Spring 2026", prof_verma.id),
        ("CSBB252", "Artificial Intelligence", "A", "CSE", "Spring 2026", prof_verma.id),
        ("CSBB251", "Computer Architecture", "A", "CSE", "Spring 2026", prof_nair.id),
        ("ECBB254", "Communication Systems", "B", "ECE", "Spring 2026", prof_nair.id),
    ]
    courses = []
    for code, title, section, dept, sem, tid in courses_spec:
        c = Course(
            code=code,
            title=title,
            section=section,
            department=dept,
            semester=sem,
            teacher_id=tid,
            min_attendance_pct=settings.MIN_ATTENDANCE_PCT,
        )
        db.add(c)
        courses.append(c)
    db.flush()

    fictional_students = [
        ("24CS001", "Aarav Sharma", "aarav.24cs001@demo.edu"),
        ("24CS002", "Diya Patel", "diya.24cs002@demo.edu"),
        ("24CS003", "Rohan Iyer", "rohan.24cs003@demo.edu"),
        ("24CS004", "Priya Menon", "priya.24cs004@demo.edu"),
        ("24CS005", "Kabir Joshi", "kabir.24cs005@demo.edu"),
        ("24CS006", "Sneha Rao", "sneha.24cs006@demo.edu"),
        ("24CS007", "Vikram Desai", "vikram.24cs007@demo.edu"),
        ("24CS008", "Neha Gupta", "neha.24cs008@demo.edu"),
        ("24CS009", "Arjun Bhatia", "arjun.24cs009@demo.edu"),
        ("24CS010", "Kavya Reddy", "kavya.24cs010@demo.edu"),
        ("24CS011", "Siddharth Sen", "sid.24cs011@demo.edu"),
        ("24CS012", "Ishita Bose", "ishita.24cs012@demo.edu"),
        ("24CS013", "Dev Malhotra", "dev.24cs013@demo.edu"),
        ("24CS014", "Megha Kapoor", "megha.24cs014@demo.edu"),
        ("24CS015", "Nikhil Pillai", "nikhil.24cs015@demo.edu"),
        ("24CS016", "Riya Choudhary", "riya.24cs016@demo.edu"),
    ]
    s_hash = hash_password(student_pwd)
    students = []
    for roll, name, email in fictional_students:
        st = Student(
            roll_number=roll,
            name=name,
            email=email,
            program="B.Tech CSE",
            password_hash=s_hash,
        )
        db.add(st)
        students.append(st)
    db.flush()

    for course in courses:
        for st in students:
            db.add(Enrollment(course_id=course.id, student_id=st.id))
    db.flush()

    # Create deterministic recent session history so dashboards & shortage alerts show real patterns
    today = datetime.date.today()
    now = utcnow()
    for c_idx, course in enumerate(courses):
        topics = [
            "Requirements & Scope",
            "Architecture & Design",
            "Testing Strategy",
            "Security Fundamentals",
            "Deployment Pipelines",
            "Review & Retrospective",
        ]
        for s_idx, topic in enumerate(topics):
            sess_date = today - datetime.timedelta(days=(len(topics) - s_idx) * 2 + c_idx)
            started = datetime.datetime.combine(
                sess_date, datetime.time(9 + c_idx, 0), tzinfo=datetime.timezone.utc
            )
            sess = AttendanceSession(
                course_id=course.id,
                created_by_id=course.teacher_id,
                title=f"Lecture {s_idx + 1}: {topic}",
                session_date=sess_date,
                status="ended",
                rotation_seconds=20,
                enforce_subnet=False,
                subnet_prefix=24,
                creator_ip="127.0.0.1",
                started_at=started,
                ended_at=started + datetime.timedelta(minutes=50),
            )
            db.add(sess)
            db.flush()

            for st_idx, st in enumerate(students):
                # Realistic spread: a few students below 75% in 1-2 courses, most on track
                if st_idx == 4 and c_idx == 0 and s_idx in (1, 3, 5):
                    st_status = "absent"
                elif st_idx == 11 and c_idx in (0, 2) and s_idx % 2 == 0:
                    st_status = "absent"
                elif st_idx == 7 and s_idx in (1, 4) and c_idx == 0:
                    st_status = "absent"
                elif st_idx == 2 and s_idx == 2 and c_idx == 0:
                    st_status = "excused"
                elif (st_idx + s_idx + c_idx) % 13 == 0:
                    st_status = "absent"
                else:
                    st_status = "present"

                if st_status != "absent":
                    db.add(
                        Attendance(
                            session_id=sess.id,
                            student_id=st.id,
                            status=st_status,
                            source="manual" if st_status == "excused" else "qr",
                            note="Medical leave approved" if st_status == "excused" else "",
                            marked_at=started + datetime.timedelta(minutes=2 + (st_idx % 5)),
                            updated_at=now,
                            updated_by_id=course.teacher_id if st_status == "excused" else None,
                        )
                    )

    db.commit()
    logger.info("Seeded fictional demo data (4 courses, %d students).", len(students))


def init_db() -> None:
    """Create schema tables if missing, bootstrap admin if configured, and optionally seed demo data."""
    Base.metadata.create_all(bind=engine)
    db = SessionLocal()
    try:
        bootstrap_admin(db)
        if settings.SEED_DEMO:
            seed_demo_data(db)
    finally:
        db.close()
