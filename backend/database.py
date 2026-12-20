"""Database configuration and session management for Supabase Postgres."""

from sqlalchemy import create_engine, event
from sqlalchemy.orm import declarative_base, sessionmaker
from sqlalchemy.pool import QueuePool
from .env_loader import load_backend_environment, resolve_database_url

load_backend_environment()

# Database configuration
DATABASE_URL = resolve_database_url()

# Create Base for ORM models
Base = declarative_base()

if DATABASE_URL.startswith("sqlite"):
    # Demo mode only (DEMO_MODE=1). See demo_assessment_schema.sql for the raw-SQL tables.
    import json
    import re
    import sqlite3
    from datetime import datetime, timezone

    # Make raw-SQL rows look like psycopg rows: JSON as Python objects, real booleans, aware datetimes.
    sqlite3.register_converter("JSONTEXT", lambda raw: json.loads(raw))
    sqlite3.register_converter("BOOLINT", lambda raw: raw not in (b"0", b""))
    def _to_aware_datetime(raw: bytes) -> datetime:
        value = datetime.fromisoformat(raw.decode())
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)

    sqlite3.register_converter("TSTEXT", _to_aware_datetime)
    # sqlite3's built-in DATE/TIMESTAMP converters would fight SQLAlchemy's own Date/DateTime handling.
    sqlite3.converters.pop("DATE", None)
    sqlite3.converters.pop("TIMESTAMP", None)
    sqlite3.register_adapter(datetime, lambda value: value.isoformat(" "))

    engine = create_engine(
        DATABASE_URL,
        connect_args={"check_same_thread": False, "timeout": 30, "detect_types": sqlite3.PARSE_DECLTYPES},
        echo=False,
    )

    @event.listens_for(engine, "connect")
    def _sqlite_setup(dbapi_connection, _record):
        # WAL lets the audit middleware write while a request's own session is still open.
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.execute("PRAGMA busy_timeout=30000")
        cursor.close()
        now_utc = lambda: datetime.now(timezone.utc).isoformat(" ")  # noqa: E731
        dbapi_connection.create_function("now", 0, now_utc)
        dbapi_connection.create_function("timezone", 2, lambda _zone, value: value)

    _PG_CAST = re.compile(r"::\s*(text|int|integer|numeric|uuid|jsonb|boolean|date)\b", re.IGNORECASE)
    _JSONB_PARAM = re.compile(r"cast\(\s*\?\s+as\s+jsonb\s*\)", re.IGNORECASE)

    @event.listens_for(engine, "before_cursor_execute", retval=True)
    def _rewrite_postgres_syntax(_conn, _cursor, statement, parameters, _context, _executemany):
        if "::" in statement or "jsonb" in statement.lower():
            statement = _JSONB_PARAM.sub("?", _PG_CAST.sub("", statement))
        return statement, parameters
else:
    engine = create_engine(
        DATABASE_URL,
        poolclass=QueuePool,
        pool_size=10,
        max_overflow=20,
        pool_pre_ping=True,
        pool_recycle=3600,
        connect_args={
            "connect_timeout": 5,
            "keepalives_idle": 30,
        },
        echo=False,
    )


# Create session factory
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)


def get_db():
    """Database session dependency"""
    db = SessionLocal()
    try:
        yield db
    except Exception:
        db.rollback()  # Rollback on errors
        raise
    finally:
        db.close()
