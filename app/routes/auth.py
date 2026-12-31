from urllib.parse import quote

from fastapi import APIRouter, Depends, Form, Request, status
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import FacultyUser, Student
from app.templating import templates
from app.utils.csrf import get_csrf_token, require_csrf
from app.utils.network import get_client_ip
from app.utils.rate_limit import rate_limiter
from app.utils.security import verify_password

router = APIRouter(tags=["Auth"])

_LOGIN_MAX_ATTEMPTS = 12
_LOGIN_WINDOW_SECONDS = 60


def _rate_limit_check(request: Request, scope: str, identifier: str) -> tuple[bool, int]:
    client_ip = get_client_ip(request)
    ip_ok, ip_wait = rate_limiter.allow(
        f"login:{scope}:ip:{client_ip}", _LOGIN_MAX_ATTEMPTS * 2, _LOGIN_WINDOW_SECONDS
    )
    if not ip_ok:
        return False, ip_wait
    id_ok, id_wait = rate_limiter.allow(
        f"login:{scope}:id:{identifier.lower()}", _LOGIN_MAX_ATTEMPTS, _LOGIN_WINDOW_SECONDS
    )
    return id_ok, id_wait


@router.get("/student/login", response_class=HTMLResponse)
async def student_login_page(request: Request):
    if request.session.get("role") == "student" and request.session.get("roll_number"):
        roll = quote(request.session["roll_number"], safe="")
        return RedirectResponse(url=f"/student/attendance/{roll}", status_code=status.HTTP_303_SEE_OTHER)
    return templates.TemplateResponse(request, "login_student.html", {"error": None})


@router.post("/student/login", dependencies=[Depends(require_csrf)])
async def student_login_action(
    request: Request,
    roll_number: str = Form(...),
    password: str = Form(...),
    db: Session = Depends(get_db),
):
    norm_roll = roll_number.strip().upper()
    allowed, retry_after = _rate_limit_check(request, "student", norm_roll)
    if not allowed:
        return templates.TemplateResponse(
            request,
            "login_student.html",
            {
                "error": f"Too many sign-in attempts. Wait {retry_after} seconds and try again.",
                "roll_value": norm_roll,
            },
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
        )

    student = (
        db.query(Student)
        .filter(Student.roll_number == norm_roll, Student.is_active == True)
        .first()
    )
    if not student or not verify_password(password, student.password_hash):
        return templates.TemplateResponse(
            request,
            "login_student.html",
            {
                "error": "Invalid roll number or password.",
                "roll_value": norm_roll,
            },
            status_code=status.HTTP_401_UNAUTHORIZED,
        )

    # Rotate session state on sign-in (prevents session fixation)
    request.session.clear()
    request.session["role"] = "student"
    request.session["student_id"] = student.id
    request.session["roll_number"] = student.roll_number
    request.session["user_name"] = student.name or student.roll_number
    request.session["user_email"] = student.email or ""
    get_csrf_token(request)

    return RedirectResponse(
        url=f"/student/attendance/{quote(student.roll_number, safe='')}",
        status_code=status.HTTP_303_SEE_OTHER,
    )


@router.get("/teacher/login", response_class=HTMLResponse)
async def teacher_login_page(request: Request):
    if request.session.get("role") in ("teacher", "admin") and request.session.get("faculty_id"):
        return RedirectResponse(url="/teacher", status_code=status.HTTP_303_SEE_OTHER)
    return templates.TemplateResponse(request, "login_teacher.html", {"error": None})


@router.post("/teacher/login", dependencies=[Depends(require_csrf)])
async def teacher_login_action(
    request: Request,
    email: str = Form(...),
    password: str = Form(...),
    db: Session = Depends(get_db),
):
    norm_email = email.strip().lower()
    allowed, retry_after = _rate_limit_check(request, "faculty", norm_email)
    if not allowed:
        return templates.TemplateResponse(
            request,
            "login_teacher.html",
            {
                "error": f"Too many sign-in attempts. Wait {retry_after} seconds and try again.",
                "email_value": norm_email,
            },
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
        )

    user = (
        db.query(FacultyUser)
        .filter(FacultyUser.email == norm_email, FacultyUser.is_active == True)
        .first()
    )
    if not user or not verify_password(password, user.password_hash):
        return templates.TemplateResponse(
            request,
            "login_teacher.html",
            {
                "error": "Invalid email or password.",
                "email_value": norm_email,
            },
            status_code=status.HTTP_401_UNAUTHORIZED,
        )

    request.session.clear()
    request.session["role"] = user.role
    request.session["faculty_id"] = user.id
    request.session["user_name"] = user.name
    request.session["user_email"] = user.email
    get_csrf_token(request)

    return RedirectResponse(url="/teacher", status_code=status.HTTP_303_SEE_OTHER)


@router.post("/logout", dependencies=[Depends(require_csrf)])
async def logout_action(request: Request):
    request.session.clear()
    return RedirectResponse(url="/", status_code=status.HTTP_303_SEE_OTHER)
