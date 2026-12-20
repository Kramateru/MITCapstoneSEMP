"""Environment helpers for the backend runtime."""

from __future__ import annotations

import os
from pathlib import Path
from urllib.parse import urlparse

from dotenv import load_dotenv

try:
    from .config_validation import (
        SUPABASE_PUBLISHABLE_KEY_ENV_KEYS,
        SUPABASE_SERVICE_KEY_ENV_KEYS,
        SUPABASE_URL_ENV_KEYS,
        contains_placeholder_token,
        normalize_env_value,
        resolve_first_configured_value,
    )
except ImportError:
    from config_validation import (
        SUPABASE_PUBLISHABLE_KEY_ENV_KEYS,
        SUPABASE_SERVICE_KEY_ENV_KEYS,
        SUPABASE_URL_ENV_KEYS,
        contains_placeholder_token,
        normalize_env_value,
        resolve_first_configured_value,
    )

_FALSE_VALUES = {"0", "false", "no", "off"}


def _apply_env_aliases() -> None:
    supabase_url = resolve_first_configured_value(
        [os.getenv(key) for key in SUPABASE_URL_ENV_KEYS]
    )
    if supabase_url:
        for key in SUPABASE_URL_ENV_KEYS:
            if not normalize_env_value(os.getenv(key)):
                os.environ[key] = supabase_url

    publishable_key = resolve_first_configured_value(
        [os.getenv(key) for key in SUPABASE_PUBLISHABLE_KEY_ENV_KEYS]
    )
    if publishable_key:
        for key in SUPABASE_PUBLISHABLE_KEY_ENV_KEYS:
            if not normalize_env_value(os.getenv(key)):
                os.environ[key] = publishable_key

    service_key = resolve_first_configured_value(
        [os.getenv(key) for key in SUPABASE_SERVICE_KEY_ENV_KEYS]
    )
    if service_key:
        for key in SUPABASE_SERVICE_KEY_ENV_KEYS:
            if not normalize_env_value(os.getenv(key)):
                os.environ[key] = service_key


def load_backend_environment() -> None:
    """Load the shared repo env first, then use backend-local values only as fallback."""
    backend_dir = Path(__file__).resolve().parent
    backend_env = backend_dir / ".env"
    root_env = backend_dir.parent / ".env"

    for env_path in (root_env, backend_env):
        if env_path.exists():
            load_dotenv(dotenv_path=env_path, override=False)

    if is_demo_mode():
        _apply_demo_environment(backend_dir)
        return

    _apply_env_aliases()


# Any env var whose name contains one of these points at a real external service.
_DEMO_CLEARED_MARKERS = ("SUPABASE", "AZURE_", "GEMINI", "GOOGLE_", "OPENAI_", "DEEPGRAM")


def is_demo_mode() -> bool:
    return normalize_env_value(os.getenv("DEMO_MODE")).lower() in {"1", "true", "yes", "on"}


def demo_database_path(backend_dir: Path | None = None) -> Path:
    return (backend_dir or Path(__file__).resolve().parent) / "demo" / "demo.db"


def _apply_demo_environment(backend_dir: Path) -> None:
    """Point the backend at a local SQLite file and blank every external-service credential,
    so a demo can never read or write the production Supabase project or call paid APIs."""
    for key in list(os.environ):
        if key == "DATABASE_URL" or any(marker in key for marker in _DEMO_CLEARED_MARKERS):
            os.environ[key] = ""
    db_path = demo_database_path(backend_dir)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    os.environ["DATABASE_URL"] = f"sqlite:///{db_path.as_posix()}"
    os.environ.setdefault("SECRET_KEY", "demo-only-secret-key-not-for-production")
    os.environ["SINGLE_SESSION_MODE"] = "replace"  # a new demo login takes over instead of being blocked
    os.environ["ALLOW_LOCAL_MEDIA_FALLBACK"] = "1"


def use_local_sqlite() -> bool:
    """Backward-compatible shim for the retired SQLite toggle."""
    raw_value = os.getenv("USE_LOCAL_SQLITE")
    if raw_value is not None and raw_value.strip().lower() not in _FALSE_VALUES:
        raise RuntimeError(
            "SQLite mode has been removed. Configure the backend with the Supabase "
            "Postgres DATABASE_URL and keep USE_LOCAL_SQLITE=0."
        )
    return False


def resolve_database_url() -> str:
    """Resolve the Supabase Postgres database URL for the live runtime (or the demo SQLite file)."""
    if is_demo_mode():
        return os.environ["DATABASE_URL"]
    use_local_sqlite()

    database_url = os.getenv("DATABASE_URL")
    if not database_url:
        raise RuntimeError(
            "DATABASE_URL must point to the Supabase Postgres database for the live runtime."
        )

    normalized = database_url.strip().lower()
    if contains_placeholder_token(database_url):
        raise RuntimeError(
            "DATABASE_URL still contains placeholder values like <project> or <password>. "
            "Replace it with the actual Supabase Postgres connection string for this project."
        )

    if not (
        normalized.startswith("postgresql://")
        or normalized.startswith("postgres://")
        or normalized.startswith("postgresql+psycopg://")
        or normalized.startswith("postgresql+psycopg2://")
    ):
        raise RuntimeError(
            "DATABASE_URL must be a PostgreSQL/Supabase connection string. "
            "Other database engines are no longer supported."
        )

    parsed = urlparse(database_url)
    hostname = (parsed.hostname or "").lower()
    if "supabase" not in hostname:
        raise RuntimeError(
            "DATABASE_URL must point to a Supabase-hosted Postgres or Supabase pooler endpoint. "
            "Direct non-Supabase PostgreSQL connections are no longer supported."
        )

    return database_url
