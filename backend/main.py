import asyncio
import contextvars
import logging
import os
import sys
from time import perf_counter
from contextlib import asynccontextmanager
from functools import partial
from pathlib import Path
from urllib.parse import urlparse

from backend.request_context import RequestIdLogFilter

logging.basicConfig(
    level=logging.INFO,
    format='%(levelname)s:%(name)s:[%(request_id)s] %(message)s',
    stream=sys.stdout,
)
for _handler in logging.getLogger().handlers:
    _handler.addFilter(RequestIdLogFilter())
logger = logging.getLogger(__name__)


from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import text
from sqlalchemy.exc import OperationalError

try:
    from .env_loader import load_backend_environment
except ImportError:
    from env_loader import load_backend_environment

try:
    from .config_validation import (
        extract_supabase_project_ref_from_key,
        extract_supabase_project_ref_from_url,
        is_placeholder_value,
        is_usable_supabase_publishable_key,
        is_usable_supabase_service_key,
        is_usable_supabase_url,
        normalize_env_value,
        resolve_gemini_api_key,
        resolve_supabase_publishable_key,
        resolve_supabase_service_key,
        resolve_supabase_url,
        supabase_key_matches_url,
    )
except ImportError:
    from config_validation import (
        extract_supabase_project_ref_from_key,
        extract_supabase_project_ref_from_url,
        is_placeholder_value,
        is_usable_supabase_publishable_key,
        is_usable_supabase_service_key,
        is_usable_supabase_url,
        normalize_env_value,
        resolve_gemini_api_key,
        resolve_supabase_publishable_key,
        resolve_supabase_service_key,
        resolve_supabase_url,
        supabase_key_matches_url,
    )

# Load environment variables using the shared backend resolution order.
load_backend_environment()
MEDIA_ROOT = Path(__file__).resolve().parent.parent / "media"
MEDIA_ROOT.mkdir(parents=True, exist_ok=True)


def validate_environment():
    """Validate all required environment variables exist and are properly configured."""
    if is_demo_mode():
        logger.info("Demo mode: local SQLite database, Supabase and speech providers disabled.")
        return
    required = {
        'SECRET_KEY': 'JWT signing key (must be >= 32 characters, not default)',
        'BACKEND_URL': 'Backend public URL for CORS',
        'DATABASE_URL': 'PostgreSQL/Supabase database URL',
    }

    missing = []
    placeholder_vars = []
    for var, description in required.items():
        value = os.getenv(var)
        if not normalize_env_value(value):
            missing.append(f"{var}: {description}")
        elif is_placeholder_value(value):
            placeholder_vars.append(var)

    supabase_url = resolve_supabase_url(os.getenv)
    if not is_usable_supabase_url(supabase_url):
        missing.append("SUPABASE_URL: Supabase project URL")
    elif is_placeholder_value(supabase_url):
        placeholder_vars.append("SUPABASE_URL")

    if placeholder_vars:
        missing.append(
            "PLACEHOLDER_ENV: "
            + ", ".join(placeholder_vars)
            + " still contains template placeholder values such as <project>, <password>, or <publishable-key>. "
            + "Replace them with the real Supabase project credentials before starting the app."
        )

    if missing:
        error_msg = "Missing required environment variables:\n" + "\n".join(missing)
        logger.error(error_msg)
        raise RuntimeError(error_msg)

    # Validate SECRET_KEY strength
    secret_key = normalize_env_value(os.getenv('SECRET_KEY'))
    if secret_key == 'your-secret-key-change-in-production':
        raise RuntimeError("SECRET_KEY must be changed from default in production!")
    if len(secret_key) < 32:
        raise RuntimeError("SECRET_KEY must be at least 32 characters for security")

    # Validate URLs
    from urllib.parse import urlparse

    backend_url = normalize_env_value(os.getenv('BACKEND_URL'))
    try:
        urlparse(backend_url)
    except Exception as e:
        raise RuntimeError(f"Invalid BACKEND_URL format: {e}")

    try:
        urlparse(supabase_url)
    except Exception as e:
        raise RuntimeError(f"Invalid SUPABASE_URL format: {e}")

    publishable_key = resolve_supabase_publishable_key(os.getenv)
    if is_placeholder_value(publishable_key):
        logger.warning(
            "SUPABASE_PUBLISHABLE_KEY still contains a placeholder value. Supabase Auth REST session issuance will stay unavailable until the real publishable key is configured."
        )
    elif not is_usable_supabase_publishable_key(publishable_key):
        logger.warning(
            "SUPABASE_PUBLISHABLE_KEY is missing or invalid. The backend will still start, "
            "but Supabase Auth REST session issuance and realtime client tokens will be unavailable until a valid "
            "publishable/anon key is configured."
        )
    elif not supabase_key_matches_url(supabase_url, publishable_key):
        url_ref = extract_supabase_project_ref_from_url(supabase_url) or "unknown"
        key_ref = extract_supabase_project_ref_from_key(publishable_key) or "unknown"
        logger.warning(
            "SUPABASE_PUBLISHABLE_KEY does not match SUPABASE_URL. "
            "The backend will still start, but Supabase Auth REST session issuance will fail until both values target "
            "the same project. URL project=%s key project=%s",
            url_ref,
            key_ref,
        )

    service_key = resolve_supabase_service_key(os.getenv)
    if not service_key:
        logger.error(
            'Supabase service role key is not configured. Server-side Supabase admin features will stay disabled until SUPABASE_SERVICE_KEY or SUPABASE_SERVICE_ROLE_KEY is set.'
        )
    elif is_placeholder_value(service_key):
        logger.error(
            'Supabase service role key still contains a placeholder value. Replace it with the actual service-role secret from the same Supabase project before enabling server-side admin features.'
        )
    elif not is_usable_supabase_service_key(service_key):
        logger.error(
            'Supabase service role key is configured but invalid. Server-side Supabase admin features will stay disabled until SUPABASE_SERVICE_ROLE_KEY or SUPABASE_SERVICE_KEY contains a valid service-role JWT or sb_secret key.'
        )
    elif not supabase_key_matches_url(supabase_url, service_key):
        url_ref = extract_supabase_project_ref_from_url(supabase_url) or "unknown"
        key_ref = extract_supabase_project_ref_from_key(service_key) or "unknown"
        logger.error(
            "Supabase service role key does not match SUPABASE_URL. "
            "Server-side Supabase admin features will stay disabled until both values target the same project. "
            "URL project=%s key project=%s",
            url_ref,
            key_ref,
        )
    else:
        logger.info("Supabase admin storage configuration detected.")

    logger.info("Environment validation passed")


# NOTE: Validate environment during application startup (lifespan) instead of
# at import time. Running validation at import time may raise and cause the
# process to exit before the server binds to the port (Render port-scan
# failures). We'll perform validation inside the lifespan below and log any
# validation errors so the service can still bind and surface errors in logs.

# Configure Gemini-related availability messaging.
GEMINI_API_KEY = resolve_gemini_api_key(os.getenv)
if GEMINI_API_KEY:
    logger.info("Gemini API key detected for Gemini-enabled features")
else:
    logger.warning("Gemini API key not found; Gemini-enabled features disabled")

# Support running from `backend/` as `uvicorn main:app`.
if __package__ in (None, ""):
    sys.path.append(str(Path(__file__).resolve().parent.parent))

# Import route modules
from backend.routes import (
    auth_routes,
    user_routes,
    scenario_routes,
    assessment_routes,
    assessment_management_routes,
    assessment_redesign_routes,
    microlearning_routes,
    analytics_routes,
    admin_routes,
    trainer_routes,
    trainee_routes,
    settings_routes,
    workspace_routes,
    export_routes,
    certification_routes,
    notification_routes,
    call_simulation_routes,
    call_simulation_recordings,
    audit_routes,
    speech_ws_routes,
)
try:
    from backend.routes import reading_assessment_routes
except Exception as exc:
    reading_assessment_routes = None
    logger.exception("Reading assessment routes are disabled because they failed to import: %s", exc)
from backend.database import Base, engine, SessionLocal
from backend.schema_maintenance import ensure_profiles_table_exists
from backend.env_loader import is_demo_mode
from backend.services.audit import (
    current_request_id,
    resolve_request_id,
    should_audit_request,
    write_request_audit_log,
)

@asynccontextmanager
async def lifespan(app: FastAPI):
    # Validate environment early during startup so the process has already
    # bound its port when validation errors occur (avoids Render port-scan timeouts).
    try:
        validate_environment()
        app.state.validation_error = None
    except Exception as exc:
        msg = _summarize_startup_exception(exc)
        logger.error(
            "Environment validation failed during startup: %s. Continuing startup so the process can bind its port.",
            msg,
        )
        app.state.validation_error = msg
        # If strict mode is requested, re-raise to make startup fail fast.
        strict_mode = str(os.getenv("STRICT_ENV_VALIDATION", "0")).strip().lower() in {"1", "true", "yes", "on"}
        if strict_mode:
            logger.error("STRICT_ENV_VALIDATION is enabled; aborting startup due to validation error.")
            raise

    if is_demo_mode():
        initialize_demo_database()

    if STARTUP_DATABASE_REACHABLE:
        ensure_admin_user()
        # Ensure the `public.profiles` table exists in case Supabase schema is not present
        # This allows the startup user-sync to insert rows without failing when the
        # hosting Postgres instance lacks Supabase-specific tables.
        try:
            ensure_profiles_table_exists()
        except Exception:
            logger.exception("Failed to ensure public.profiles table exists; continuing startup")

        # Keep startup intentionally lightweight: the Supabase user sync and full
        # schema backfill work can stall the app before it binds to the port on
        # remote Postgres deployments. These checks are retained as helper functions
        # but are deferred away from the critical startup path.
        logger.info("Skipping runtime Supabase user sync during startup to keep the app responsive.")
    else:
        logger.warning(
            "Skipping startup admin/bootstrap synchronization because the primary database is unreachable."
        )
    yield
    engine.dispose()
    logger.info("Database connection pool cleaned up")

app = FastAPI(
    title="Speech-Enabled BPO Platform",
    description="Comprehensive BPO training platform with speech assessment",
    version="2.0.0",
    lifespan=lifespan,
)

# Expose a simple health endpoint that reports validation and DB reachability.
app.state.validation_error = None


def _collect_validation_diagnostics() -> dict:
    """Gather lightweight environment diagnostics for the /health endpoint."""
    diagnostics = {}

    secret = normalize_env_value(os.getenv("SECRET_KEY"))
    diagnostics["SECRET_KEY"] = {
        "present": bool(secret),
        "length": len(secret) if secret else 0,
        "uses_default": secret == "your-secret-key-change-in-production",
        "ok": bool(secret) and len(secret) >= 32 and secret != "your-secret-key-change-in-production",
    }

    backend_url = normalize_env_value(os.getenv("BACKEND_URL"))
    try:
        parsed = urlparse(backend_url) if backend_url else None
        backend_url_valid = bool(parsed and parsed.scheme and parsed.netloc)
    except Exception:
        backend_url_valid = False
    diagnostics["BACKEND_URL"] = {"present": bool(backend_url), "valid": backend_url_valid}

    supabase_url = resolve_supabase_url(os.getenv)
    publishable = resolve_supabase_publishable_key(os.getenv)
    service = resolve_supabase_service_key(os.getenv)

    diagnostics["SUPABASE_URL"] = {"present": bool(supabase_url), "usable": is_usable_supabase_url(supabase_url)}
    diagnostics["SUPABASE_PUBLISHABLE_KEY"] = {
        "present": bool(publishable),
        "usable": is_usable_supabase_publishable_key(publishable),
        "matches_url": bool(supabase_url and publishable and supabase_key_matches_url(supabase_url, publishable)),
    }
    diagnostics["SUPABASE_SERVICE_KEY"] = {
        "present": bool(service),
        "usable": is_usable_supabase_service_key(service) if service else False,
        "matches_url": bool(supabase_url and service and supabase_key_matches_url(supabase_url, service)),
    }

    return diagnostics


@app.get("/health")
async def health():
    """Basic health endpoint used by platforms (non-fatal).

    Returns `status: ok` when environment validation passed and the
    runtime database probe succeeds, otherwise `degraded` with details.
    Includes diagnostics about keys and URLs to help debug validation failures.
    """
    validation_error = getattr(app.state, "validation_error", None)
    diagnostics = _collect_validation_diagnostics()
    strict_mode = str(os.getenv("STRICT_ENV_VALIDATION", "0")).strip() in {"1", "true", "yes", "on"}

    database_error = None
    database_reachable = False
    try:
        with engine.connect() as connection:
            connection.execute(text("SELECT 1"))
        database_reachable = True
    except Exception as exc:
        database_error = _summarize_startup_exception(exc)

    is_healthy = validation_error is None and database_reachable
    return JSONResponse(
        status_code=200 if is_healthy else 503,
        content={
            "status": "ok" if is_healthy else "degraded",
            "strict_mode": strict_mode,
            "validation_error": validation_error,
            "database_reachable": database_reachable,
            "database_error": database_error,
            "diagnostics": diagnostics,
        },
    )

@app.exception_handler(OperationalError)
async def handle_database_operational_error(request: Request, exc: OperationalError):
    logger.warning(
        "Database connection error while serving %s %s: %s",
        request.method,
        request.url.path,
        exc,
    )
    return JSONResponse(
        status_code=503,
        content={
            "detail": "The primary database is temporarily unavailable. Please try again in a moment.",
        },
    )


@app.middleware("http")
async def audit_request_middleware(request: Request, call_next):
    request_id = resolve_request_id(request.headers.get("x-request-id"))
    context_token = current_request_id.set(request_id)
    try:
        if not should_audit_request(request):
            response = await call_next(request)
            response.headers["X-Request-ID"] = request_id
            return response

        content_type = (request.headers.get("content-type") or "").lower()
        content_length = 0
        try:
            content_length = int(request.headers.get("content-length") or 0)
        except ValueError:
            content_length = 0

        request_body: bytes | None = None
        if "multipart/form-data" not in content_type and content_length <= 10000:
            request_body = await request.body()

        started_at = perf_counter()
        http_status = 500
        try:
            response = await call_next(request)
            http_status = response.status_code
            response.headers["X-Request-ID"] = request_id
            return response
        finally:
            duration_ms = (perf_counter() - started_at) * 1000
            audit_kwargs = dict(
                request=request,
                http_status=http_status,
                duration_ms=duration_ms,
                request_body=request_body,
            )
            if engine.dialect.name == "sqlite":
                # Demo SQLite has one writer: let the request's own session close first.
                loop = asyncio.get_running_loop()
                loop.run_in_executor(None, contextvars.copy_context().run, partial(write_request_audit_log, **audit_kwargs))
            else:
                write_request_audit_log(**audit_kwargs)
    finally:
        current_request_id.reset(context_token)


def _summarize_startup_exception(exc: Exception) -> str:
    for line in str(exc).splitlines():
        normalized = line.strip()
        if normalized:
            return normalized
    return exc.__class__.__name__


def probe_startup_database_connectivity() -> bool:
    try:
        with engine.connect() as connection:
            connection.execute(text("SELECT 1"))
        logger.info("Primary database connection verified for startup maintenance.")
        return True
    except Exception as exc:
        logger.warning(
            "Primary database is unreachable during startup. "
            "Skipping database maintenance and bootstrap tasks until a later restart. Detail: %s",
            _summarize_startup_exception(exc),
        )
        return False


STARTUP_DATABASE_REACHABLE = probe_startup_database_connectivity()


def _normalize_origin(value: str | None) -> str:
    candidate = normalize_env_value(value or "")
    if not candidate:
        return ""

    try:
        parsed = urlparse(candidate)
    except Exception:
        return ""

    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        return ""

    return f"{parsed.scheme}://{parsed.netloc}".rstrip("/")


def build_allowed_cors_origins() -> list[str]:
    configured_values = [
        os.getenv("FRONTEND_URL"),
        os.getenv("BACKEND_URL"),
        os.getenv("RENDER_EXTERNAL_URL"),
    ]
    configured_values.extend(
        segment.strip()
        for segment in (os.getenv("APP_ALLOWED_ORIGINS") or "").split(",")
        if segment.strip()
    )

    defaults = [
        "http://localhost:3000",
        "http://127.0.0.1:3000",
        "http://localhost:3001",
        "http://127.0.0.1:3001",
    ]

    normalized_origins: list[str] = []
    seen: set[str] = set()
    for raw_value in [*configured_values, *defaults]:
        normalized = _normalize_origin(raw_value)
        if normalized and normalized not in seen:
            seen.add(normalized)
            normalized_origins.append(normalized)

    return normalized_origins


# Add CORS middleware to allow requests from React frontend
app.add_middleware(
    CORSMiddleware,
    allow_origins=build_allowed_cors_origins(),
    allow_origin_regex=r"^https://([a-z0-9-]+\.)*onrender\.com$",
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
app.mount("/media", StaticFiles(directory=str(MEDIA_ROOT)), name="media")

# Ensure admin user exists
def initialize_demo_database() -> None:
    """Demo mode: create the SQLite schema and seed fictional sample data on first start."""
    from backend.models import User
    from backend.seed_supabase import seed

    Base.metadata.create_all(bind=engine)
    schema_sql = (Path(__file__).resolve().parent / "demo_assessment_schema.sql").read_text(encoding="utf-8")
    raw_connection = engine.raw_connection()
    try:
        raw_connection.executescript(schema_sql)  # raw-SQL assessment tables + views
    finally:
        raw_connection.close()
    db = SessionLocal()
    try:
        has_users = db.query(User.id).first() is not None
    finally:
        db.close()
    if has_users:
        logger.info("Demo database already seeded: %s", engine.url.database)
        return
    seed()
    from backend.seed_microlearning_demo_data import seed_demo_mode_content

    db = SessionLocal()
    try:
        content = seed_demo_mode_content(db)
        db.commit()
    except Exception:
        db.rollback()
        content = {}
        logger.exception("Demo sample content could not be seeded; continuing without it")
    finally:
        db.close()
    logger.info("Demo database created and seeded: %s (%s)", engine.url.database, content)


def ensure_admin_user():
    from backend.database import SessionLocal
    from backend.models import User, UserRole
    from backend import auth_utils
    from backend.default_credentials import ADMIN_EMAIL, ADMIN_PASSWORD

    db = SessionLocal()
    try:
        existing = db.query(User).filter(User.email == ADMIN_EMAIL).first()
        if not existing:
            admin = User(
                email=ADMIN_EMAIL,
                full_name="Admin User",
                password_hash=auth_utils.hash_password(ADMIN_PASSWORD),
                role=UserRole.ADMIN,
                is_active=True,
                lob="Administration",
                department="Management"
            )
            db.add(admin)
            db.commit()
            logger.info("Admin user created: %s", ADMIN_EMAIL)
        else:
            logger.info("Admin user already exists")
    except Exception as e:
        logger.exception("Failed to ensure admin user: %s", e)
    finally:
        db.close()


# Include route blueprints
app.include_router(auth_routes.router)
app.include_router(user_routes.router)
app.include_router(scenario_routes.router)
app.include_router(assessment_routes.router)
app.include_router(assessment_management_routes.router)
app.include_router(microlearning_routes.router)
app.include_router(analytics_routes.router)
app.include_router(admin_routes.router)
app.include_router(trainer_routes.router)
app.include_router(trainee_routes.router)
app.include_router(settings_routes.router)
app.include_router(workspace_routes.router)
app.include_router(export_routes.router)
app.include_router(certification_routes.router)
app.include_router(notification_routes.router)
app.include_router(call_simulation_routes.router)
app.include_router(call_simulation_recordings.router)
app.include_router(assessment_redesign_routes.router)
app.include_router(audit_routes.router)
if reading_assessment_routes is not None:
    app.include_router(reading_assessment_routes.router)


app.include_router(speech_ws_routes.router)


from fastapi.responses import RedirectResponse


@app.get("/")
async def root():
    # when the backend is browsed directly, redirect to the frontend
    # development server if available; otherwise return basic JSON.
    frontend_url = _normalize_origin(os.getenv("FRONTEND_URL"))
    if frontend_url:
        return RedirectResponse(url=frontend_url)
    return {
        "message": "Speech-Enabled BPO Platform Backend",
        "version": "2.0.0",
        "features": [
            "speech-recognition",
            "pronunciation-assessment",
            "word-level-scoring",
        ],
        "endpoints": {
            "webSocket": "/ws/speech",
            "docs": "/docs",
        },
    }
