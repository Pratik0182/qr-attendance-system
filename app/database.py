import datetime
import logging
import os
from sqlalchemy import create_engine, event, text
from sqlalchemy.orm import sessionmaker, declarative_base
from sqlalchemy.pool import NullPool

from app.config import settings

logger = logging.getLogger(__name__)


def utcnow() -> datetime.datetime:
    """Return a timezone-aware UTC timestamp."""
    return datetime.datetime.now(datetime.timezone.utc)


def as_utc(dt: datetime.datetime | None) -> datetime.datetime | None:
    """Normalize naive datetimes (returned by SQLite) to UTC-aware datetimes."""
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=datetime.timezone.utc)
    return dt.astimezone(datetime.timezone.utc)


def _ensure_sqlite_dir(database_url: str) -> None:
    if not database_url.startswith("sqlite:///"):
        return
    path_part = database_url[len("sqlite:///"):]
    if not path_part or path_part == ":memory:":
        return
    parent = os.path.dirname(os.path.abspath(path_part))
    if parent and not os.path.exists(parent):
        try:
            os.makedirs(parent, exist_ok=True)
        except OSError as exc:
            logger.warning("Could not create SQLite directory %s: %s", parent, exc)


def build_engine(database_url: str | None = None, *, null_pool: bool | None = None):
    url = database_url or settings.DATABASE_URL
    is_sqlite = url.startswith("sqlite")
    use_null_pool = settings.DB_NULL_POOL if null_pool is None else null_pool

    engine_kwargs: dict = {}
    if is_sqlite:
        _ensure_sqlite_dir(url)
        engine_kwargs["connect_args"] = {"check_same_thread": False}
    else:
        engine_kwargs["pool_pre_ping"] = True
        if use_null_pool:
            engine_kwargs["poolclass"] = NullPool
        else:
            engine_kwargs["pool_size"] = 5
            engine_kwargs["max_overflow"] = 10
            engine_kwargs["pool_recycle"] = 300

    created = create_engine(url, **engine_kwargs)

    if is_sqlite:
        @event.listens_for(created, "connect")
        def _set_sqlite_pragma(dbapi_connection, _connection_record):
            cursor = dbapi_connection.cursor()
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.close()

    return created


engine = build_engine()
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
Base = declarative_base()


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def check_db_connectivity() -> tuple[bool, str]:
    """Run a lightweight SELECT 1 probe against the configured database."""
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        return True, "sqlite" if settings.IS_SQLITE else "postgresql"
    except Exception as exc:
        logger.error("Database connectivity check failed: %s", exc)
        return False, "unavailable"
