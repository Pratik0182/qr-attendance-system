import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Request, status
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.middleware.sessions import SessionMiddleware

from app.config import settings
from app.database import check_db_connectivity
from app.routes import auth, student, teacher
from app.services.seed_service import init_db
from app.templating import templates

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)


class SecurityHeadersMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        response.headers.setdefault("Permissions-Policy", "camera=(self), microphone=(), geolocation=()")
        if settings.IS_PRODUCTION:
            response.headers.setdefault(
                "Strict-Transport-Security", "max-age=31536000; includeSubDomains"
            )
        return response


@asynccontextmanager
async def lifespan(_app: FastAPI):
    try:
        init_db()
    except Exception as exc:
        logger.error("Startup DB initialization warning: %s", exc)
    yield


app = FastAPI(
    title="QR Attendance System",
    description="Classroom attendance tracking with rotating signed QR codes.",
    debug=settings.DEBUG,
    lifespan=lifespan,
)

# Order matters: Security headers wrap SessionMiddleware
app.add_middleware(
    SessionMiddleware,
    secret_key=settings.SECRET_KEY,
    session_cookie=settings.SESSION_COOKIE_NAME,
    same_site="lax",
    https_only=settings.SESSION_COOKIE_SECURE,
    max_age=settings.SESSION_MAX_AGE_SECONDS,
)
app.add_middleware(SecurityHeadersMiddleware)

app.mount("/static", StaticFiles(directory="static"), name="static")

app.include_router(auth.router)
app.include_router(student.router)
app.include_router(teacher.router)


@app.exception_handler(HTTPException)
async def custom_http_exception_handler(request: Request, exc: HTTPException):
    accept = request.headers.get("accept", "").lower()
    is_api = "/api/" in request.url.path or "application/json" in accept
    if is_api:
        return JSONResponse(status_code=exc.status_code, content={"detail": exc.detail})
    if exc.status_code == status.HTTP_401_UNAUTHORIZED:
        login_url = "/student/login" if request.url.path.startswith("/student") else "/teacher/login"
        return RedirectResponse(url=login_url, status_code=status.HTTP_303_SEE_OTHER)
    return templates.TemplateResponse(
        request,
        "error.html",
        {"status_code": exc.status_code, "detail": exc.detail},
        status_code=exc.status_code,
    )


@app.get("/health")
async def health_check():
    ok, backend = check_db_connectivity()
    payload = {
        "status": "ok" if ok else "degraded",
        "database": backend,
        "environment": settings.APP_ENV,
    }
    return JSONResponse(
        status_code=status.HTTP_200_OK if ok else status.HTTP_503_SERVICE_UNAVAILABLE,
        content=payload,
    )


@app.get("/", response_class=HTMLResponse)
async def index(request: Request):
    role = request.session.get("role")
    if role == "student" and request.session.get("roll_number"):
        return RedirectResponse(
            url=f"/student/attendance/{request.session['roll_number']}",
            status_code=status.HTTP_303_SEE_OTHER,
        )
    if role in ("teacher", "admin") and request.session.get("faculty_id"):
        return RedirectResponse(url="/teacher", status_code=status.HTTP_303_SEE_OTHER)
    return templates.TemplateResponse(request, "index.html")


@app.get("/about", response_class=HTMLResponse)
async def about_page(request: Request):
    return templates.TemplateResponse(request, "about.html")


@app.get("/contact", response_class=HTMLResponse)
async def contact_page(request: Request):
    return templates.TemplateResponse(request, "contact.html")


if __name__ == "__main__":
    import uvicorn

    uvicorn.run("main:app", host="0.0.0.0", port=8000, reload=True)
