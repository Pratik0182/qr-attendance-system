from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Column,
    Date,
    DateTime,
    ForeignKey,
    Integer,
    String,
    UniqueConstraint,
)
from sqlalchemy.orm import relationship

from app.database import Base, utcnow


class FacultyUser(Base):
    __tablename__ = "faculty_users"
    __table_args__ = (
        CheckConstraint("role IN ('admin', 'teacher')", name="ck_faculty_role"),
    )

    id = Column(Integer, primary_key=True, index=True)
    email = Column(String(255), unique=True, index=True, nullable=False)
    name = Column(String(150), nullable=False)
    department = Column(String(120), nullable=True, default="")
    role = Column(String(20), nullable=False, default="teacher")
    password_hash = Column(String(255), nullable=False)
    is_active = Column(Boolean, nullable=False, default=True)
    created_at = Column(DateTime(timezone=True), nullable=False, default=utcnow)

    courses = relationship("Course", back_populates="teacher")


class Student(Base):
    __tablename__ = "students"

    id = Column(Integer, primary_key=True, index=True)
    roll_number = Column(String(64), unique=True, index=True, nullable=False)
    name = Column(String(150), nullable=False, default="")
    email = Column(String(255), unique=True, nullable=True, index=True)
    program = Column(String(120), nullable=True, default="")
    password_hash = Column(String(255), nullable=False)
    is_active = Column(Boolean, nullable=False, default=True)
    created_at = Column(DateTime(timezone=True), nullable=False, default=utcnow)

    enrollments = relationship(
        "Enrollment", back_populates="student", cascade="all, delete-orphan"
    )
    attendances = relationship(
        "Attendance", back_populates="student", cascade="all, delete-orphan"
    )


class Course(Base):
    __tablename__ = "courses"
    __table_args__ = (
        CheckConstraint(
            "min_attendance_pct >= 1 AND min_attendance_pct <= 100",
            name="ck_course_min_pct",
        ),
    )

    id = Column(Integer, primary_key=True, index=True)
    code = Column(String(32), unique=True, index=True, nullable=False)
    title = Column(String(200), nullable=False)
    section = Column(String(32), nullable=False, default="A")
    department = Column(String(120), nullable=False, default="CSE")
    semester = Column(String(40), nullable=False, default="")
    teacher_id = Column(
        Integer,
        ForeignKey("faculty_users.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    min_attendance_pct = Column(Integer, nullable=False, default=75)
    created_at = Column(DateTime(timezone=True), nullable=False, default=utcnow)

    teacher = relationship("FacultyUser", back_populates="courses")
    enrollments = relationship(
        "Enrollment", back_populates="course", cascade="all, delete-orphan"
    )
    sessions = relationship(
        "AttendanceSession", back_populates="course", cascade="all, delete-orphan"
    )


class Enrollment(Base):
    __tablename__ = "enrollments"
    __table_args__ = (
        UniqueConstraint("course_id", "student_id", name="uq_enrollment_course_student"),
    )

    id = Column(Integer, primary_key=True, index=True)
    course_id = Column(
        Integer,
        ForeignKey("courses.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    student_id = Column(
        Integer,
        ForeignKey("students.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    enrolled_at = Column(DateTime(timezone=True), nullable=False, default=utcnow)

    course = relationship("Course", back_populates="enrollments")
    student = relationship("Student", back_populates="enrollments")


class AttendanceSession(Base):
    __tablename__ = "attendance_sessions"
    __table_args__ = (
        CheckConstraint(
            "status IN ('active', 'paused', 'ended')",
            name="ck_session_status",
        ),
        CheckConstraint(
            "rotation_seconds >= 10 AND rotation_seconds <= 300",
            name="ck_session_rotation",
        ),
    )

    id = Column(Integer, primary_key=True, index=True)
    course_id = Column(
        Integer,
        ForeignKey("courses.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    created_by_id = Column(
        Integer,
        ForeignKey("faculty_users.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    title = Column(String(160), nullable=False, default="")
    session_date = Column(Date, nullable=False, index=True)
    status = Column(String(16), nullable=False, default="active", index=True)
    rotation_seconds = Column(Integer, nullable=False, default=20)
    enforce_subnet = Column(Boolean, nullable=False, default=True)
    subnet_prefix = Column(Integer, nullable=False, default=24)
    creator_ip = Column(String(64), nullable=True)
    current_nonce = Column(String(64), nullable=True)
    previous_nonce = Column(String(64), nullable=True)
    nonce_expires_at = Column(DateTime(timezone=True), nullable=True)
    started_at = Column(DateTime(timezone=True), nullable=False, default=utcnow)
    ended_at = Column(DateTime(timezone=True), nullable=True)

    course = relationship("Course", back_populates="sessions")
    created_by = relationship("FacultyUser", foreign_keys=[created_by_id])
    attendances = relationship(
        "Attendance", back_populates="session", cascade="all, delete-orphan"
    )


class Attendance(Base):
    __tablename__ = "attendances"
    __table_args__ = (
        UniqueConstraint("session_id", "student_id", name="uq_attendance_session_student"),
        CheckConstraint(
            "status IN ('present', 'absent', 'excused')",
            name="ck_attendance_status",
        ),
        CheckConstraint(
            "source IN ('qr', 'manual')",
            name="ck_attendance_source",
        ),
    )

    id = Column(Integer, primary_key=True, index=True)
    session_id = Column(
        Integer,
        ForeignKey("attendance_sessions.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    student_id = Column(
        Integer,
        ForeignKey("students.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    status = Column(String(16), nullable=False, default="present")
    source = Column(String(16), nullable=False, default="qr")
    note = Column(String(255), nullable=True, default="")
    marked_at = Column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at = Column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_by_id = Column(
        Integer,
        ForeignKey("faculty_users.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )

    session = relationship("AttendanceSession", back_populates="attendances")
    student = relationship("Student", back_populates="attendances")
    updated_by = relationship("FacultyUser", foreign_keys=[updated_by_id])
