import datetime
from urllib.parse import quote

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Request, UploadFile, status
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from sqlalchemy.orm import Session

from app.config import settings
from app.database import as_utc, get_db, utcnow
from app.models import Attendance, AttendanceSession, Course, Enrollment, FacultyUser, Student
from app.services.attendance_service import (
    build_course_summary_csv,
    build_session_csv,
    compute_course_summary,
    compute_session_feed,
    import_students_csv,
    issue_rotating_qr,
    validate_course_code,
    validate_roll_number,
)
from app.templating import templates
from app.utils.csrf import require_csrf
from app.utils.dependencies import get_current_faculty, natural_sort_key, require_course_access
from app.utils.network import get_client_ip
from app.utils.security import hash_password

router = APIRouter(prefix="/teacher", tags=["Teacher"])


def _parse_date(raw: str) -> datetime.date:
    try:
        return datetime.date.fromisoformat(raw.strip())
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid date format. Expected YYYY-MM-DD.",
        ) from exc


def _require_session_access(session_id: int, user: FacultyUser, db: Session) -> AttendanceSession:
    session_obj = db.query(AttendanceSession).filter(AttendanceSession.id == session_id).first()
    if not session_obj:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Session not found.")
    require_course_access(session_obj.course.code, user, db)
    return session_obj


@router.get("", response_class=HTMLResponse)
async def faculty_hub(
    request: Request,
    user: FacultyUser = Depends(get_current_faculty),
    db: Session = Depends(get_db),
):
    if user.role == "admin":
        courses = db.query(Course).order_by(Course.code).all()
        faculty_list = db.query(FacultyUser).order_by(FacultyUser.name).all()
    else:
        courses = db.query(Course).filter(Course.teacher_id == user.id).order_by(Course.code).all()
        faculty_list = [user]

    course_cards = []
    total_enrolled = 0
    total_shortage = 0
    active_sessions_count = 0

    for course in courses:
        summary = compute_course_summary(course, db)
        course_cards.append(summary)
        total_enrolled += summary["enrolled_count"]
        total_shortage += summary["shortage_count"]
        if summary["active_session"]:
            active_sessions_count += 1

    return templates.TemplateResponse(
        request,
        "faculty_hub.html",
        {
            "faculty": user,
            "course_cards": course_cards,
            "faculty_list": faculty_list,
            "total_courses": len(course_cards),
            "total_enrolled": total_enrolled,
            "total_shortage": total_shortage,
            "active_sessions_count": active_sessions_count,
            "error": request.query_params.get("error"),
            "notice": request.query_params.get("notice"),
        },
    )


@router.post("/courses", dependencies=[Depends(require_csrf)])
async def create_course(
    request: Request,
    code: str = Form(...),
    title: str = Form(...),
    section: str = Form("A"),
    department: str = Form("CSE"),
    semester: str = Form(""),
    min_attendance_pct: int = Form(75),
    teacher_id: int | None = Form(None),
    user: FacultyUser = Depends(get_current_faculty),
    db: Session = Depends(get_db),
):
    try:
        clean_code = validate_course_code(code)
    except ValueError as exc:
        return RedirectResponse(
            url=f"/teacher?error={quote(str(exc), safe='')}",
            status_code=status.HTTP_303_SEE_OTHER,
        )

    if db.query(Course.id).filter(Course.code == clean_code).first():
        return RedirectResponse(
            url=f"/teacher?error={quote(f'Course {clean_code} already exists.', safe='')}",
            status_code=status.HTTP_303_SEE_OTHER,
        )

    assigned_teacher_id = user.id
    if user.role == "admin" and teacher_id is not None:
        target_teacher = db.query(FacultyUser).filter(FacultyUser.id == teacher_id).first()
        if target_teacher:
            assigned_teacher_id = target_teacher.id

    pct = max(1, min(100, int(min_attendance_pct)))
    course = Course(
        code=clean_code,
        title=title.strip()[:200] or clean_code,
        section=(section.strip() or "A")[:32],
        department=(department.strip() or "CSE")[:120],
        semester=semester.strip()[:40],
        min_attendance_pct=pct,
        teacher_id=assigned_teacher_id,
    )
    db.add(course)
    db.commit()
    return RedirectResponse(
        url=f"/teacher/dashboard/{quote(clean_code, safe='')}?notice=Course+created",
        status_code=status.HTTP_303_SEE_OTHER,
    )


@router.post("/admin/faculty", dependencies=[Depends(require_csrf)])
async def create_faculty_account(
    name: str = Form(...),
    email: str = Form(...),
    department: str = Form(""),
    role: str = Form("teacher"),
    password: str = Form(...),
    user: FacultyUser = Depends(get_current_faculty),
    db: Session = Depends(get_db),
):
    if user.role != "admin":
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Admin access required.")
    norm_email = email.strip().lower()
    if not norm_email or "@" not in norm_email:
        return RedirectResponse(
            url="/teacher?error=Valid+email+is+required.",
            status_code=status.HTTP_303_SEE_OTHER,
        )
    if len(password) < 8:
        return RedirectResponse(
            url="/teacher?error=Password+must+be+at+least+8+characters.",
            status_code=status.HTTP_303_SEE_OTHER,
        )
    if db.query(FacultyUser.id).filter(FacultyUser.email == norm_email).first():
        return RedirectResponse(
            url="/teacher?error=A+faculty+account+with+that+email+already+exists.",
            status_code=status.HTTP_303_SEE_OTHER,
        )
    clean_role = "admin" if role == "admin" else "teacher"
    db.add(
        FacultyUser(
            email=norm_email,
            name=name.strip()[:150] or norm_email,
            department=department.strip()[:120],
            role=clean_role,
            password_hash=hash_password(password),
        )
    )
    db.commit()
    return RedirectResponse(
        url=f"/teacher?notice={quote(f'Created faculty account for {norm_email}.', safe='')}",
        status_code=status.HTTP_303_SEE_OTHER,
    )


@router.get("/dashboard/{course_code}", response_class=HTMLResponse)
async def teacher_dashboard(
    request: Request,
    course_code: str,
    user: FacultyUser = Depends(get_current_faculty),
    db: Session = Depends(get_db),
):
    course = require_course_access(course_code, user, db)
    summary = compute_course_summary(course, db)
    request.session["course_code"] = course.code
    return templates.TemplateResponse(
        request,
        "teacher_dashboard.html",
        {
            "faculty": user,
            "course": course,
            "course_code": course.code,
            "summary": summary,
            "today_date": datetime.date.today().isoformat(),
            "default_rotation": settings.QR_TOKEN_TTL_SECONDS,
            "default_prefix": settings.SUBNET_PREFIX_LENGTH,
            "notice": request.query_params.get("notice"),
            "error": request.query_params.get("error"),
        },
    )


@router.post("/courses/{course_code}/sessions", dependencies=[Depends(require_csrf)])
async def start_qr_session(
    request: Request,
    course_code: str,
    session_date: str = Form(...),
    title: str = Form(""),
    rotation_seconds: int = Form(20),
    enforce_subnet: str | None = Form(None),
    subnet_prefix: int = Form(24),
    user: FacultyUser = Depends(get_current_faculty),
    db: Session = Depends(get_db),
):
    course = require_course_access(course_code, user, db)
    sess_date = _parse_date(session_date)
    rot = max(15, min(300, int(rotation_seconds)))
    prefix = max(8, min(32, int(subnet_prefix)))
    should_enforce = enforce_subnet in ("on", "true", "1", "yes")
    client_ip = get_client_ip(request)

    sess = AttendanceSession(
        course_id=course.id,
        created_by_id=user.id,
        title=title.strip()[:160] or f"Lecture ({sess_date.strftime('%d %b')})",
        session_date=sess_date,
        status="active",
        rotation_seconds=rot,
        enforce_subnet=should_enforce,
        subnet_prefix=prefix,
        creator_ip=client_ip,
        started_at=utcnow(),
    )
    db.add(sess)
    db.commit()
    db.refresh(sess)
    issue_rotating_qr(sess, db, force=True)

    return RedirectResponse(
        url=f"/teacher/sessions/{sess.id}/project",
        status_code=status.HTTP_303_SEE_OTHER,
    )


@router.get("/sessions/{session_id}/project", response_class=HTMLResponse)
async def project_qr_session(
    request: Request,
    session_id: int,
    user: FacultyUser = Depends(get_current_faculty),
    db: Session = Depends(get_db),
):
    sess = _require_session_access(session_id, user, db)
    qr_state = issue_rotating_qr(sess, db)
    feed = compute_session_feed(sess, db)
    return templates.TemplateResponse(
        request,
        "qr_projector.html",
        {
            "faculty": user,
            "course": sess.course,
            "session": sess,
            "started_at_iso": as_utc(sess.started_at).isoformat(),
            "qr_state": qr_state,
            "feed": feed,
            "global_skip_network": settings.SKIP_NETWORK_CHECK,
            "campus_cidrs_configured": bool(settings.CAMPUS_ALLOWED_CIDRS),
        },
    )


@router.get("/api/sessions/{session_id}/qr")
async def session_qr_api(
    session_id: int,
    force: bool = Query(False),
    user: FacultyUser = Depends(get_current_faculty),
    db: Session = Depends(get_db),
):
    sess = _require_session_access(session_id, user, db)
    data = issue_rotating_qr(sess, db, force=force and sess.status == "active")
    data["enforce_subnet"] = sess.enforce_subnet
    return JSONResponse(content=data)


@router.get("/api/sessions/{session_id}/feed")
async def session_feed_api(
    session_id: int,
    user: FacultyUser = Depends(get_current_faculty),
    db: Session = Depends(get_db),
):
    sess = _require_session_access(session_id, user, db)
    return JSONResponse(content=compute_session_feed(sess, db))


@router.post("/sessions/{session_id}/control", dependencies=[Depends(require_csrf)])
async def control_session(
    request: Request,
    session_id: int,
    action: str = Form(...),
    user: FacultyUser = Depends(get_current_faculty),
    db: Session = Depends(get_db),
):
    sess = _require_session_access(session_id, user, db)
    act = action.strip().lower()
    if act == "pause" and sess.status == "active":
        sess.status = "paused"
        db.commit()
    elif act == "resume" and sess.status == "paused":
        sess.status = "active"
        db.commit()
        issue_rotating_qr(sess, db, force=True)
    elif act == "rotate" and sess.status == "active":
        issue_rotating_qr(sess, db, force=True)
    elif act == "end" and sess.status != "ended":
        sess.status = "ended"
        sess.ended_at = utcnow()
        sess.current_nonce = None
        sess.previous_nonce = None
        sess.nonce_expires_at = None
        db.commit()
    elif act == "toggle_subnet":
        sess.enforce_subnet = not sess.enforce_subnet
        db.commit()
    else:
        raise HTTPException(status_code=400, detail="Unsupported session action.")

    wants_json = "application/json" in request.headers.get("accept", "").lower()
    if wants_json:
        qr_state = issue_rotating_qr(sess, db)
        qr_state["enforce_subnet"] = sess.enforce_subnet
        return JSONResponse(content=qr_state)

    if act == "end":
        return RedirectResponse(
            url=f"/teacher/dashboard/{quote(sess.course.code, safe='')}?notice=Session+ended",
            status_code=status.HTTP_303_SEE_OTHER,
        )
    return RedirectResponse(
        url=f"/teacher/sessions/{sess.id}/project",
        status_code=status.HTTP_303_SEE_OTHER,
    )


@router.get("/sessions/{session_id}/manual", response_class=HTMLResponse)
async def manual_session_page(
    request: Request,
    session_id: int,
    user: FacultyUser = Depends(get_current_faculty),
    db: Session = Depends(get_db),
):
    sess = _require_session_access(session_id, user, db)
    feed = compute_session_feed(sess, db)
    return templates.TemplateResponse(
        request,
        "manual_attendance.html",
        {
            "faculty": user,
            "course": sess.course,
            "session": sess,
            "feed": feed,
            "saved": request.query_params.get("saved") == "1",
        },
    )


@router.post("/sessions/{session_id}/manual", dependencies=[Depends(require_csrf)])
async def save_manual_session(
    request: Request,
    session_id: int,
    user: FacultyUser = Depends(get_current_faculty),
    db: Session = Depends(get_db),
):
    sess = _require_session_access(session_id, user, db)
    form_data = await request.form()
    enrolled = (
        db.query(Student)
        .join(Enrollment, Enrollment.student_id == Student.id)
        .filter(Enrollment.course_id == sess.course_id, Student.is_active == True)
        .all()
    )
    existing_map = {
        a.student_id: a
        for a in db.query(Attendance).filter(Attendance.session_id == sess.id).all()
    }
    now = utcnow()
    allowed_statuses = {"present", "absent", "excused"}

    for st in enrolled:
        raw_status = str(form_data.get(f"status_{st.id}", "absent")).strip().lower()
        new_status = raw_status if raw_status in allowed_statuses else "absent"
        new_note = str(form_data.get(f"note_{st.id}", "")).strip()[:255]
        existing = existing_map.get(st.id)

        if existing:
            changed = existing.status != new_status or (existing.note or "") != new_note
            if changed:
                existing.status = new_status
                existing.note = new_note
                existing.source = "manual"
                existing.updated_at = now
                existing.updated_by_id = user.id
                if new_status in ("present", "excused") and not existing.marked_at:
                    existing.marked_at = now
        elif new_status != "absent" or new_note:
            db.add(
                Attendance(
                    session_id=sess.id,
                    student_id=st.id,
                    status=new_status,
                    source="manual",
                    note=new_note,
                    marked_at=now,
                    updated_at=now,
                    updated_by_id=user.id,
                )
            )

    db.commit()
    return RedirectResponse(
        url=f"/teacher/sessions/{sess.id}/manual?saved=1",
        status_code=status.HTTP_303_SEE_OTHER,
    )


@router.get("/manual-attendance/{course_code}", response_class=HTMLResponse)
async def manual_attendance_shortcut(
    course_code: str,
    user: FacultyUser = Depends(get_current_faculty),
    db: Session = Depends(get_db),
):
    course = require_course_access(course_code, user, db)
    latest = (
        db.query(AttendanceSession)
        .filter(AttendanceSession.course_id == course.id)
        .order_by(AttendanceSession.session_date.desc(), AttendanceSession.started_at.desc())
        .first()
    )
    if latest:
        return RedirectResponse(
            url=f"/teacher/sessions/{latest.id}/manual",
            status_code=status.HTTP_303_SEE_OTHER,
        )
    return RedirectResponse(
        url=f"/teacher/dashboard/{quote(course.code, safe='')}?notice=Start+a+session+first+to+mark+attendance",
        status_code=status.HTTP_303_SEE_OTHER,
    )


@router.get("/courses/{course_code}/roster", response_class=HTMLResponse)
async def roster_page(
    request: Request,
    course_code: str,
    user: FacultyUser = Depends(get_current_faculty),
    db: Session = Depends(get_db),
):
    course = require_course_access(course_code, user, db)
    enrolled = (
        db.query(Student)
        .join(Enrollment, Enrollment.student_id == Student.id)
        .filter(Enrollment.course_id == course.id)
        .all()
    )
    enrolled.sort(key=lambda s: natural_sort_key(s.roll_number))
    return templates.TemplateResponse(
        request,
        "roster.html",
        {
            "faculty": user,
            "course": course,
            "students": enrolled,
            "notice": request.query_params.get("notice"),
            "error": request.query_params.get("error"),
            "import_report": None,
        },
    )


@router.post("/courses/{course_code}/roster/add", dependencies=[Depends(require_csrf)])
async def roster_add_student(
    course_code: str,
    roll_number: str = Form(...),
    name: str = Form(""),
    email: str = Form(""),
    program: str = Form(""),
    password: str = Form(""),
    user: FacultyUser = Depends(get_current_faculty),
    db: Session = Depends(get_db),
):
    course = require_course_access(course_code, user, db)
    code_q = quote(course.code, safe="")
    try:
        clean_roll = validate_roll_number(roll_number)
    except ValueError as exc:
        return RedirectResponse(
            url=f"/teacher/courses/{code_q}/roster?error={quote(str(exc), safe='')}",
            status_code=status.HTTP_303_SEE_OTHER,
        )

    clean_email = email.strip().lower() or None
    student = db.query(Student).filter(Student.roll_number == clean_roll).first()
    if not student:
        if len(password.strip()) < 6:
            return RedirectResponse(
                url=f"/teacher/courses/{code_q}/roster?error=New+student+password+must+be+at+least+6+characters.",
                status_code=status.HTTP_303_SEE_OTHER,
            )
        if clean_email and db.query(Student.id).filter(Student.email == clean_email).first():
            return RedirectResponse(
                url=f"/teacher/courses/{code_q}/roster?error=Email+already+belongs+to+another+student.",
                status_code=status.HTTP_303_SEE_OTHER,
            )
        student = Student(
            roll_number=clean_roll,
            name=name.strip()[:150] or clean_roll,
            email=clean_email,
            program=program.strip()[:120],
            password_hash=hash_password(password.strip()),
        )
        db.add(student)
        db.flush()

    if not db.query(Enrollment.id).filter(Enrollment.course_id == course.id, Enrollment.student_id == student.id).first():
        db.add(Enrollment(course_id=course.id, student_id=student.id))
    db.commit()
    return RedirectResponse(
        url=f"/teacher/courses/{code_q}/roster?notice={quote(f'Enrolled {clean_roll}.', safe='')}",
        status_code=status.HTTP_303_SEE_OTHER,
    )


@router.post("/courses/{course_code}/roster/import", dependencies=[Depends(require_csrf)])
async def roster_import_csv(
    request: Request,
    course_code: str,
    csv_file: UploadFile = File(...),
    default_password: str = Form(""),
    user: FacultyUser = Depends(get_current_faculty),
    db: Session = Depends(get_db),
):
    course = require_course_access(course_code, user, db)
    raw = await csv_file.read(2 * 1024 * 1024)  # 2 MB cap
    try:
        csv_text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        csv_text = ""

    report = (
        import_students_csv(
            course=course,
            csv_text=csv_text,
            default_password=default_password.strip(),
            db=db,
        )
        if csv_text
        else {"created": 0, "enrolled": 0, "already_enrolled": 0, "errors": ["File must be valid UTF-8 CSV."]}
    )

    enrolled = (
        db.query(Student)
        .join(Enrollment, Enrollment.student_id == Student.id)
        .filter(Enrollment.course_id == course.id)
        .all()
    )
    enrolled.sort(key=lambda s: natural_sort_key(s.roll_number))
    return templates.TemplateResponse(
        request,
        "roster.html",
        {
            "faculty": user,
            "course": course,
            "students": enrolled,
            "notice": None,
            "error": None,
            "import_report": report,
        },
    )


@router.post("/courses/{course_code}/roster/{student_id}/remove", dependencies=[Depends(require_csrf)])
async def roster_remove_student(
    course_code: str,
    student_id: int,
    user: FacultyUser = Depends(get_current_faculty),
    db: Session = Depends(get_db),
):
    course = require_course_access(course_code, user, db)
    enrollment = (
        db.query(Enrollment)
        .filter(Enrollment.course_id == course.id, Enrollment.student_id == student_id)
        .first()
    )
    if enrollment:
        db.delete(enrollment)
        db.commit()
    return RedirectResponse(
        url=f"/teacher/courses/{quote(course.code, safe='')}/roster?notice=Student+removed+from+course",
        status_code=status.HTTP_303_SEE_OTHER,
    )


@router.get("/courses/{course_code}/export.csv")
async def export_course_csv(
    course_code: str,
    user: FacultyUser = Depends(get_current_faculty),
    db: Session = Depends(get_db),
):
    course = require_course_access(course_code, user, db)
    csv_body = build_course_summary_csv(course, db)
    filename = f"{course.code}_attendance_summary.csv"
    return Response(
        content=csv_body,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get("/sessions/{session_id}/export.csv")
async def export_session_csv(
    session_id: int,
    user: FacultyUser = Depends(get_current_faculty),
    db: Session = Depends(get_db),
):
    sess = _require_session_access(session_id, user, db)
    csv_body = build_session_csv(sess, db)
    filename = f"{sess.course.code}_{sess.session_date.isoformat()}_session_{sess.id}.csv"
    return Response(
        content=csv_body,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )
