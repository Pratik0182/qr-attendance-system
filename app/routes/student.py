import datetime
from urllib.parse import quote

from fastapi import APIRouter, Depends, Form, HTTPException, Request, status
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import Attendance, AttendanceSession, Enrollment, Student
from app.services.attendance_service import compute_student_summary, record_qr_attendance
from app.templating import templates
from app.utils.csrf import require_csrf
from app.utils.dependencies import get_current_student, require_student_owner
from app.utils.network import get_client_ip
from app.utils.rate_limit import rate_limiter

router = APIRouter(prefix="/student", tags=["Student"])

_SCAN_MAX_ATTEMPTS = 25
_SCAN_WINDOW_SECONDS = 60


@router.get("")
async def student_root(student: Student = Depends(get_current_student)):
    return RedirectResponse(
        url=f"/student/attendance/{quote(student.roll_number, safe='')}",
        status_code=status.HTTP_303_SEE_OTHER,
    )


@router.get("/attendance/{roll_number}", response_class=HTMLResponse)
async def student_home(
    request: Request,
    roll_number: str,
    db: Session = Depends(get_db),
):
    student = require_student_owner(roll_number, request, db)
    summary = compute_student_summary(student, db)
    return templates.TemplateResponse(
        request,
        "student_attendance.html",
        {
            "student": student,
            "roll_number": student.roll_number,
            "summary": summary,
        },
    )


@router.get("/attendance-data/{roll_number}")
async def get_attendance_json(
    request: Request,
    roll_number: str,
    year: int,
    month: int,
    db: Session = Depends(get_db),
):
    """JSON feed for the monthly attendance calendar."""
    student = require_student_owner(roll_number, request, db)
    try:
        start = datetime.date(year, month, 1)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Invalid year or month.") from exc
    if month == 12:
        end = datetime.date(year + 1, 1, 1)
    else:
        end = datetime.date(year, month + 1, 1)

    enrolled_course_ids = [
        row[0]
        for row in db.query(Enrollment.course_id)
        .filter(Enrollment.student_id == student.id)
        .all()
    ]
    if not enrolled_course_ids:
        return {"days": []}

    sessions = (
        db.query(AttendanceSession)
        .filter(
            AttendanceSession.course_id.in_(enrolled_course_ids),
            AttendanceSession.session_date >= start,
            AttendanceSession.session_date < end,
        )
        .all()
    )
    session_ids = [s.id for s in sessions]
    att_map = {}
    if session_ids:
        rows = (
            db.query(Attendance)
            .filter(Attendance.student_id == student.id, Attendance.session_id.in_(session_ids))
            .all()
        )
        att_map = {r.session_id: r.status for r in rows}

    # Aggregate best status per day (present > excused > absent) for calendar color coding
    priority = {"absent": 0, "excused": 1, "present": 2}
    day_status: dict[int, str] = {}
    for sess in sessions:
        st_val = att_map.get(sess.id, "absent")
        d = sess.session_date.day
        if d not in day_status or priority[st_val] > priority[day_status[d]]:
            day_status[d] = st_val

    days = [{"day": day, "status": day_status[day]} for day in sorted(day_status)]
    return {"days": days}


@router.get("/scan", response_class=HTMLResponse)
async def scan_qr_shortcut(request: Request, student: Student = Depends(get_current_student)):
    return RedirectResponse(
        url=f"/student/scan-qr/{quote(student.roll_number, safe='')}",
        status_code=status.HTTP_303_SEE_OTHER,
    )


@router.get("/scan-qr/{roll_number}", response_class=HTMLResponse)
async def scan_qr_page(
    request: Request,
    roll_number: str,
    db: Session = Depends(get_db),
):
    student = require_student_owner(roll_number, request, db)
    return templates.TemplateResponse(
        request,
        "scan_qr.html",
        {
            "student": student,
            "roll_number": student.roll_number,
            "feedback": None,
        },
    )


@router.post("/submit-attendance/{roll_number}", dependencies=[Depends(require_csrf)])
async def submit_attendance(
    request: Request,
    roll_number: str,
    qr_token: str = Form(...),
    db: Session = Depends(get_db),
):
    student = require_student_owner(roll_number, request, db)
    wants_json = "application/json" in request.headers.get("accept", "").lower()

    client_ip = get_client_ip(request)
    allowed, retry_after = rate_limiter.allow(
        f"scan:{student.id}:{client_ip}", _SCAN_MAX_ATTEMPTS, _SCAN_WINDOW_SECONDS
    )
    if not allowed:
        msg = f"Too many scan attempts. Please wait {retry_after} seconds."
        if wants_json:
            return JSONResponse(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                content={"outcome": "rate_limited", "message": msg},
            )
        return templates.TemplateResponse(
            request,
            "scan_qr.html",
            {
                "student": student,
                "roll_number": student.roll_number,
                "feedback": {"outcome": "rate_limited", "message": msg, "meta": {}},
            },
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
        )

    outcome, message, meta = record_qr_attendance(
        student=student,
        qr_token=qr_token,
        client_ip=client_ip,
        db=db,
    )

    if wants_json:
        http_status = 200 if outcome in ("present", "already_marked") else 400
        return JSONResponse(
            status_code=http_status,
            content={"outcome": outcome, "message": message, "meta": meta},
        )

    return templates.TemplateResponse(
        request,
        "scan_qr.html",
        {
            "student": student,
            "roll_number": student.roll_number,
            "feedback": {"outcome": outcome, "message": message, "meta": meta},
        },
        status_code=200 if outcome in ("present", "already_marked") else 400,
    )
