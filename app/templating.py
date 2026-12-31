from fastapi import Request
from fastapi.templating import Jinja2Templates

from app.config import settings
from app.utils.csrf import get_csrf_token
from app.utils.dependencies import get_optional_session_context


def _template_globals(request: Request) -> dict:
    ctx = get_optional_session_context(request)
    ctx.update(
        {
            "csrf_token": get_csrf_token(request),
            "app_institute_name": settings.INSTITUTE_NAME,
            "app_institute_short": settings.INSTITUTE_SHORT_NAME,
            "app_support_email": settings.SUPPORT_EMAIL,
            "app_min_attendance_pct": settings.MIN_ATTENDANCE_PCT,
            "seed_demo_enabled": settings.SEED_DEMO,
        }
    )
    return ctx


templates = Jinja2Templates(directory="templates", context_processors=[_template_globals])
