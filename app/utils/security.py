import base64
import hashlib
import hmac
import json
import logging
import secrets
from urllib.parse import urlparse

import bcrypt

from app.config import settings

logger = logging.getLogger(__name__)


def _prepare_password(password: str) -> bytes:
    """Pre-hash passwords longer than 72 bytes to stay safe with bcrypt 4.x."""
    raw = password.encode("utf-8")
    if len(raw) <= 72:
        return raw
    return base64.b64encode(hashlib.sha256(raw).digest())


def hash_password(password: str, rounds: int | None = None) -> str:
    """Hash a password with bcrypt and a random salt."""
    if not isinstance(password, str) or not password:
        raise ValueError("Password must be a non-empty string")
    cost = rounds if rounds is not None else (4 if settings.APP_ENV == "testing" else 12)
    hashed = bcrypt.hashpw(_prepare_password(password), bcrypt.gensalt(rounds=cost))
    return hashed.decode("ascii")


def verify_password(plain_password: str, hashed_password: str) -> bool:
    """Verify a password against a stored bcrypt hash using constant-time comparison."""
    if not plain_password or not hashed_password:
        return False
    try:
        return bcrypt.checkpw(
            _prepare_password(plain_password),
            hashed_password.encode("ascii"),
        )
    except (ValueError, TypeError, UnicodeEncodeError):
        return False


def create_signed_token(payload: dict) -> str:
    """Create an HMAC-SHA256 signed URL-safe token for QR codes."""
    if not isinstance(payload, dict):
        raise ValueError("Token payload must be a dict")
    payload_json = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    signature = hmac.new(
        settings.QR_SECRET_KEY.encode("utf-8"),
        payload_json.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()
    token_data = {"payload": payload, "sig": signature}
    return base64.urlsafe_b64encode(
        json.dumps(token_data, separators=(",", ":")).encode("utf-8")
    ).decode("ascii")


def verify_signed_token(token: str) -> dict:
    """Verify and decode an HMAC-SHA256 signed token. Raises ValueError on failure."""
    if not isinstance(token, str) or not token.strip():
        raise ValueError("Empty token")
    try:
        raw_token = token.strip()
        # Add missing base64 padding if stripped by a scanner
        padding = (-len(raw_token)) % 4
        decoded_bytes = base64.urlsafe_b64decode((raw_token + ("=" * padding)).encode("ascii"))
        token_data = json.loads(decoded_bytes.decode("utf-8"))
        if not isinstance(token_data, dict):
            raise ValueError("Token payload wrapper must be a JSON object")
        payload = token_data["payload"]
        sig = token_data["sig"]
        if not isinstance(payload, dict) or not isinstance(sig, str):
            raise ValueError("Token payload must be an object and signature must be a string")
        payload_json = json.dumps(payload, sort_keys=True, separators=(",", ":"))
        expected_sig = hmac.new(
            settings.QR_SECRET_KEY.encode("utf-8"),
            payload_json.encode("utf-8"),
            hashlib.sha256,
        ).hexdigest()
        if not hmac.compare_digest(sig, expected_sig):
            logger.warning("Token signature mismatch detected.")
            raise ValueError("Invalid token signature")
        return payload
    except (json.JSONDecodeError, KeyError, TypeError, UnicodeError, ValueError) as exc:
        if isinstance(exc, ValueError) and str(exc) in {
            "Invalid token signature",
            "Token payload wrapper must be a JSON object",
            "Token payload must be an object and signature must be a string",
        }:
            raise
        logger.warning("Failed to decode or verify token: %s", exc)
        raise ValueError(f"Invalid token format: {exc}") from exc


def generate_nonce(length: int = 16) -> str:
    return secrets.token_urlsafe(length)


def safe_redirect_path(target: str | None, default: str = "/") -> str:
    """Prevent open redirects by permitting only single-slash relative paths."""
    if not target:
        return default
    candidate = target.strip()
    if not candidate.startswith("/") or candidate.startswith("//") or "\\" in candidate:
        return default
    parsed = urlparse(candidate)
    if parsed.scheme or parsed.netloc:
        return default
    return candidate


def sanitize_csv_cell(value: object) -> str:
    """Neutralize spreadsheet formula injection in exported CSV cells."""
    text = "" if value is None else str(value)
    if text and text[0] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + text
    return text
