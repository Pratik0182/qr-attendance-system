import os
import secrets
import logging
from dotenv import load_dotenv

load_dotenv()

logger = logging.getLogger(__name__)

_WEAK_SECRET_VALUES = {
    "",
    "change-me-in-production",
    "change-me-qr-secret",
    "replace-with-a-long-random-secret-at-least-32-chars",
    "dev-secret",
    "secret",
}


def _parse_bool(value: str | None, default: bool = False) -> bool:
    if value is None or value == "":
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _parse_int(value: str | None, default: int, *, minimum: int | None = None, maximum: int | None = None) -> int:
    try:
        parsed = int(value) if value not in (None, "") else default
    except ValueError:
        parsed = default
    if minimum is not None:
        parsed = max(minimum, parsed)
    if maximum is not None:
        parsed = min(maximum, parsed)
    return parsed


def _normalize_database_url(raw_url: str) -> str:
    url = raw_url.strip()
    if url.startswith("postgres://"):
        return "postgresql+psycopg://" + url[len("postgres://"):]
    if url.startswith("postgresql://") and "+psycopg" not in url.split("://", 1)[0]:
        return "postgresql+psycopg://" + url[len("postgresql://"):]
    return url


def _load_secret(env_name: str, app_env: str, fallback: str | None = None) -> str:
    val = os.getenv(env_name, "").strip()
    if val and val not in _WEAK_SECRET_VALUES:
        return val
    if app_env == "production":
        if fallback:
            return fallback
        raise RuntimeError(
            f"{env_name} must be set to a strong random value (at least 32 characters) in production."
        )
    if fallback:
        return fallback
    # Development/testing ephemeral fallback if not supplied; persists within process.
    return f"dev-{env_name.lower()}-{secrets.token_urlsafe(32)}"


def _parse_cidrs(raw: str) -> list[str]:
    return [entry.strip() for entry in raw.split(",") if entry.strip()]


class Settings:
    def __init__(self) -> None:
        self.APP_ENV: str = os.getenv("APP_ENV", "development").strip().lower()
        self.IS_PRODUCTION: bool = self.APP_ENV == "production"
        self.IS_VERCEL: bool = _parse_bool(os.getenv("VERCEL"), False)
        self.DEBUG: bool = _parse_bool(os.getenv("DEBUG"), False) and not self.IS_PRODUCTION

        self.SECRET_KEY: str = _load_secret("SECRET_KEY", self.APP_ENV)
        qr_raw = os.getenv("QR_SECRET_KEY", "").strip()
        if qr_raw and qr_raw not in _WEAK_SECRET_VALUES:
            self.QR_SECRET_KEY: str = qr_raw
        else:
            self.QR_SECRET_KEY = f"{self.SECRET_KEY}:qr-signing-v1"

        default_sqlite = "sqlite:////tmp/attendance.db" if self.IS_VERCEL else "sqlite:///./data/attendance.db"
        raw_db_url = os.getenv("DATABASE_URL", "") or os.getenv("POSTGRES_URL", "") or default_sqlite
        self.DATABASE_URL: str = _normalize_database_url(raw_db_url)
        self.IS_SQLITE: bool = self.DATABASE_URL.startswith("sqlite")
        self.DB_NULL_POOL: bool = _parse_bool(os.getenv("DB_NULL_POOL"), self.IS_VERCEL and not self.IS_SQLITE)

        self.SESSION_COOKIE_NAME: str = os.getenv("SESSION_COOKIE_NAME", "qras_session")
        self.SESSION_COOKIE_SECURE: bool = _parse_bool(
            os.getenv("SESSION_COOKIE_SECURE"), self.IS_PRODUCTION
        )
        self.SESSION_MAX_AGE_SECONDS: int = _parse_int(
            os.getenv("SESSION_MAX_AGE_SECONDS"), 43200, minimum=300, maximum=604800
        )

        self.QR_TOKEN_TTL_SECONDS: int = _parse_int(
            os.getenv("QR_TOKEN_TTL_SECONDS"), 20, minimum=10, maximum=300
        )
        self.QR_GRACE_SECONDS: int = _parse_int(
            os.getenv("QR_GRACE_SECONDS"), 5, minimum=0, maximum=30
        )

        self.TRUSTED_PROXY_HOPS: int = _parse_int(
            os.getenv("TRUSTED_PROXY_HOPS"), 1 if self.IS_VERCEL else 0, minimum=0, maximum=10
        )
        self.SUBNET_PREFIX_LENGTH: int = _parse_int(
            os.getenv("SUBNET_PREFIX_LENGTH"), 24, minimum=8, maximum=32
        )
        self.CAMPUS_ALLOWED_CIDRS: list[str] = _parse_cidrs(os.getenv("CAMPUS_ALLOWED_CIDRS", ""))
        self.SKIP_NETWORK_CHECK: bool = _parse_bool(os.getenv("SKIP_NETWORK_CHECK"), False)

        # Explicit opt-in for demo data seeding (never enabled automatically in production)
        self.SEED_DEMO: bool = _parse_bool(os.getenv("SEED_DEMO"), False)
        self.DEMO_ADMIN_PASSWORD: str = os.getenv("DEMO_ADMIN_PASSWORD", "").strip()
        self.DEMO_TEACHER_PASSWORD: str = os.getenv("DEMO_TEACHER_PASSWORD", "").strip()
        self.DEMO_STUDENT_PASSWORD: str = os.getenv("DEMO_STUDENT_PASSWORD", "").strip()

        self.BOOTSTRAP_ADMIN_EMAIL: str = os.getenv("BOOTSTRAP_ADMIN_EMAIL", "").strip().lower()
        self.BOOTSTRAP_ADMIN_NAME: str = os.getenv("BOOTSTRAP_ADMIN_NAME", "Department Administrator").strip()
        self.BOOTSTRAP_ADMIN_PASSWORD: str = os.getenv("BOOTSTRAP_ADMIN_PASSWORD", "").strip()

        self.INSTITUTE_NAME: str = os.getenv("INSTITUTE_NAME", "Department of Computer Science").strip()
        self.INSTITUTE_SHORT_NAME: str = os.getenv("INSTITUTE_SHORT_NAME", "NIT Delhi").strip()
        self.SUPPORT_EMAIL: str = os.getenv("SUPPORT_EMAIL", "attendance-support@example.edu").strip()
        self.MIN_ATTENDANCE_PCT: int = _parse_int(
            os.getenv("MIN_ATTENDANCE_PCT"), 75, minimum=1, maximum=100
        )

        if self.IS_PRODUCTION and self.IS_SQLITE:
            logger.warning(
                "Running in production with SQLite. Configure DATABASE_URL for PostgreSQL to prevent data loss."
            )
        if self.IS_PRODUCTION and self.SEED_DEMO:
            logger.warning("SEED_DEMO=1 is enabled in production. Disable after preview/testing.")


settings = Settings()
