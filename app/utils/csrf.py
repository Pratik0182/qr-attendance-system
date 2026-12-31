import hmac
import secrets
from fastapi import HTTPException, Request, status

CSRF_SESSION_KEY = "csrf_token"
CSRF_FORM_FIELD = "csrf_token"
CSRF_HEADER_NAME = "x-csrf-token"


def get_csrf_token(request: Request) -> str:
    """Return the current session's CSRF token, creating one if absent."""
    token = request.session.get(CSRF_SESSION_KEY)
    if not token or not isinstance(token, str):
        token = secrets.token_urlsafe(32)
        request.session[CSRF_SESSION_KEY] = token
    return token


def verify_csrf_token(request: Request, submitted_token: str | None) -> None:
    """Validate a submitted CSRF token against the session token."""
    expected = request.session.get(CSRF_SESSION_KEY)
    if (
        not expected
        or not isinstance(expected, str)
        or not submitted_token
        or not isinstance(submitted_token, str)
        or not hmac.compare_digest(submitted_token.strip(), expected)
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Invalid or missing CSRF token. Refresh the page and try again.",
        )


async def require_csrf(request: Request) -> None:
    """FastAPI dependency checking X-CSRF-Token header or csrf_token form field."""
    header_token = request.headers.get(CSRF_HEADER_NAME)
    if header_token:
        verify_csrf_token(request, header_token)
        return
    form = await request.form()
    token = form.get(CSRF_FORM_FIELD)
    verify_csrf_token(request, str(token) if token is not None else None)
