"""Per-request ID shared by audit rows and diagnostic log lines. No app imports, so logging setup can use it early."""

import logging
import re
from contextvars import ContextVar
from typing import Optional
from uuid import uuid4

# Set per request by the HTTP middleware so every audit row and log line from one request shares an ID.
current_request_id: ContextVar[Optional[str]] = ContextVar("audit_request_id", default=None)
_REQUEST_ID_PATTERN = re.compile(r"[A-Za-z0-9._-]{1,64}")


def resolve_request_id(header_value: Optional[str]) -> str:
    candidate = (header_value or "").strip()
    return candidate if _REQUEST_ID_PATTERN.fullmatch(candidate) else str(uuid4())


class RequestIdLogFilter(logging.Filter):
    """Adds `request_id` to every log record ("-" outside a request)."""

    def filter(self, record: logging.LogRecord) -> bool:
        record.request_id = current_request_id.get() or "-"
        return True
