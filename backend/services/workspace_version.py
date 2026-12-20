"""Conditional (ETag / 304) responses for the polled assessment workspace endpoints.

`supabase/assessment_module_v5_cache_version.sql` keeps a version counter that a trigger
bumps on every write to the tables the workspace reads. A poll whose If-None-Match still
matches gets 304 after one query instead of the full workspace build.

Without that table (not migrated yet, or the SQLite demo) every response is built in full.
"""

from __future__ import annotations

import hashlib
import logging
import time
from typing import Any, Callable, Optional

from fastapi import Request, Response
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)

WORKSPACE_SCOPE = "assessment_workspace"
# private: the body is per user, so no shared cache may store it. no-cache: always revalidate.
CACHE_CONTROL = "private, no-cache"
MISSING_TABLE_RECHECK_SECONDS = 600

_missing_since: Optional[float] = None


def get_workspace_version(db: Session) -> Optional[int]:
    """The current version, or None when the version table is not available."""
    global _missing_since
    if _missing_since is not None and time.monotonic() - _missing_since < MISSING_TABLE_RECHECK_SECONDS:
        return None
    try:
        row = db.execute(
            text("select version from cache_versions where scope = :scope"),
            {"scope": WORKSPACE_SCOPE},
        ).first()
    except Exception as exc:  # table missing: a failed statement aborts the Postgres transaction
        db.rollback()
        if _missing_since is None:
            logger.info("Workspace version table unavailable, sending full responses: %s", exc)
        _missing_since = time.monotonic()
        return None
    _missing_since = None
    return int(row[0]) if row else None


def workspace_etag(version: int, user: Any) -> str:
    # The user is part of the tag: browsers do not key their cache by Authorization, so a
    # second account in the same browser must never match the first account's tag.
    role = getattr(getattr(user, "role", None), "value", getattr(user, "role", ""))
    user_key = hashlib.sha256(f"{user.id}|{role}".encode()).hexdigest()[:16]
    return f'W/"ws{version}-{user_key}"'


def _matches(if_none_match: str, etag: str) -> bool:
    return any(candidate.strip() == etag for candidate in if_none_match.split(","))


def conditional_workspace_response(
    request: Request,
    db: Session,
    user: Any,
    build: Callable[[], Any],
) -> Any:
    """304 when the caller's tag is current, otherwise the built body tagged with the version.

    The version is read before the body is built, so a write during the build leaves the
    tag behind and the next poll fetches again (never a stale 304).
    """
    version = get_workspace_version(db)
    if version is None:
        return build()
    etag = workspace_etag(version, user)
    headers = {"ETag": etag, "Cache-Control": CACHE_CONTROL}
    if _matches(request.headers.get("if-none-match", ""), etag):
        return Response(status_code=304, headers=headers)
    return JSONResponse(jsonable_encoder(build()), headers=headers)
