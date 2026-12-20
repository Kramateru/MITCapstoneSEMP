"""Shared call simulation helpers: JSON/keyword normalisation, KPI config, scoring primitives.

Moved out of routes/call_simulation_routes.py, which re-exports these names.
"""

from __future__ import annotations

import re
from backend.models import BatchKPIConfig
from datetime import datetime
from typing import Any, Optional


DEFAULT_PASSING_SCORE = 90.0


def _normalize_keyword_list(keywords: Optional[list[str]]) -> list[str]:
    return [keyword.strip() for keyword in (keywords or []) if keyword and keyword.strip()]


def _coerce_nonnegative_float(value: Any, *, fallback: float = 0.0) -> float:
    try:
        resolved = float(value)
    except (TypeError, ValueError):
        resolved = fallback
    return round(max(0.0, resolved), 2)


def _build_default_kpi_config(batch_id: Optional[str] = None) -> BatchKPIConfig:
    return BatchKPIConfig(
        id="default-call-simulation-kpi",
        batch_id=batch_id or "default-batch",
        speech_to_text_weight=25.0,
        aht_weight=20.0,
        rate_of_speech_weight=15.0,
        dead_air_weight=15.0,
        empathy_statements_weight=10.0,
        probing_questions_weight=10.0,
        grammar_weight=2.5,
        pronunciation_weight=1.0,
        pacing_weight=1.0,
        forbidden_words_penalty=5.0,
        passing_score=DEFAULT_PASSING_SCORE,
        forbidden_words=[],
        empathy_keywords=[],
        probing_keywords=[],
        target_aht_seconds=120,
        target_ros_words_per_min=150.0,
        target_dead_air_seconds=3.0,
        created_at=datetime.utcnow(),
        updated_at=datetime.utcnow(),
    )


def _normalize_json_object(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _normalize_optional_url(value: Any) -> Optional[str]:
    if value is None:
        return None
    normalized = str(value).strip()
    return normalized or None


def _normalize_uuid_candidate(value: Any) -> Optional[str]:
    normalized = str(value or "").strip()
    if not normalized:
        return None
    return (
        normalized
        if re.fullmatch(
            r"[0-9a-f]{8}-[0-9a-f]{4}-[1-5][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}",
            normalized,
            re.IGNORECASE,
        )
        else None
    )
