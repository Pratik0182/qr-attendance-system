import re
from fastapi import Depends, HTTPException, Request, status
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import Course, FacultyUser, Student


def natural_sort_key(value: str) -> list:
    """Sort alphanumeric roll numbers naturally without crashing on non-digits."""
    parts = re.split(r"(\d+)", str(value or ""))
    return [int(p) if p.isdigit() else p.lower() for p in parts]


def get_optional_session_context(request: Request) -> dict:
    role = request.session.get("role")
    return {
        "session_role": role if role in ("student", "teacher", "admin") else None,
        "session_type": "student" if role == "student" else ("faculty" if role in ("teacher", "admin") else None),
        "session_user_name": request.session.get("user_name", ""),
        "session_user_email": request.session.get("user_email", ""),
        "session_roll_number": request.session.get("roll_number", ""),
        "session_course_code": request.session.get("course_code", ""),
    }


def get_current_student(request: Request, db: Session = Depends(get_db)) -> Student:
    """Require an authenticated student session."""
    if request.session.get("role") != "student":
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Student sign-in required.",
        )
    student_id = request.session.get("student_id")
    roll_number = request.session.get("roll_number")
    student = None
    if student_id:
        student = db.query(Student).filter(Student.id == student_id, Student.is_active == True).first()
    elif roll_number:
        student = db.query(Student).filter(Student.roll_number == roll_number, Student.is_active == True).first()
    if not student:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Student session is invalid or expired.",
        )
    return student


def require_student_owner(roll_number: str, request: Request, db: Session) -> Student:
    """Enforce student ownership so students cannot inspect or submit for another roll number."""
    student = get_current_student(request, db)
    if student.roll_number.upper() != roll_number.strip().upper():
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access denied: cannot access another student's records.",
        )
    return student


def get_current_faculty(request: Request, db: Session = Depends(get_db)) -> FacultyUser:
    """Require an authenticated teacher or admin session."""
    role = request.session.get("role")
    user_id = request.session.get("faculty_id")
    if role not in ("teacher", "admin") or not user_id:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Faculty sign-in required.",
        )
    user = db.query(FacultyUser).filter(FacultyUser.id == user_id, FacultyUser.is_active == True).first()
    if not user:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Faculty session is invalid or expired.",
        )
    return user


def require_course_access(course_code: str, user: FacultyUser, db: Session) -> Course:
    """Verify course exists and the faculty member is its owner (or an admin)."""
    course = db.query(Course).filter(Course.code == course_code.strip().upper()).first()
    if not course:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Course not found.")
    if user.role != "admin" and course.teacher_id != user.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access denied: you do not manage this course.",
        )
    return course
