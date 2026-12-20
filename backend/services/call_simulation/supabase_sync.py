"""Mirror call simulation scenarios, KPIs and batches into the Supabase authoring tables.

Moved out of routes/call_simulation_routes.py, which re-exports these names.
"""

from __future__ import annotations

import re
from backend.models import BatchKPIConfig, BatchScenarioMapping, Scenario
from backend.supabase_client import get_supabase_client
from datetime import datetime
from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.orm import Session
from typing import Any, Optional
from .common import (
    DEFAULT_PASSING_SCORE,
    _build_default_kpi_config,
    _coerce_nonnegative_float,
    _normalize_json_object,
    _normalize_keyword_list,
    _normalize_optional_url,
    _normalize_uuid_candidate,
)

import logging

logger = logging.getLogger(__name__)


_LEGACY_CALL_SIMULATION_RELATION_CACHE: dict[str, bool] = {}


_LEGACY_CALL_SIMULATION_SKIP_LOG_CACHE: set[tuple[str, ...]] = set()


def _require_supabase_storage(detail: str) -> Any:
    supabase = get_supabase_client()
    if not supabase.is_available:
        raise HTTPException(status_code=503, detail=detail)
    return supabase


def _is_missing_supabase_table_error(error: Exception) -> bool:
    normalized_error = str(error or "").strip().lower()
    if not normalized_error:
        return False

    return (
        "pgrst205" in normalized_error
        or "schema cache" in normalized_error
        or "could not find the table" in normalized_error
    )


def _log_legacy_supabase_mirror_skip(context: str, error: Exception) -> None:
    logger.info(
        "Skipping legacy Call Simulation Supabase mirror for %s because the optional PostgREST tables are not present in this project. Core data is already saved through the primary Supabase Postgres connection. Details: %s",
        context,
        error,
    )


def _legacy_call_simulation_relation_exists(db: Session, relation_name: str) -> bool:
    normalized_name = str(relation_name or "").strip().lower()
    if not normalized_name:
        return False

    cached_value = _LEGACY_CALL_SIMULATION_RELATION_CACHE.get(normalized_name)
    if cached_value is not None:
        return cached_value

    try:
        exists = bool(
            db.execute(
                text("select to_regclass(:qualified_name) is not null"),
                {"qualified_name": f"public.{normalized_name}"},
            ).scalar()
        )
    except Exception as exc:
        logger.warning(
            "Unable to inspect optional legacy Call Simulation relation %s. Treating it as unavailable: %s",
            normalized_name,
            exc,
        )
        exists = False

    _LEGACY_CALL_SIMULATION_RELATION_CACHE[normalized_name] = exists
    return exists


def _legacy_call_simulation_mirror_relations_ready(
    db: Session,
    relation_names: list[str] | tuple[str, ...],
    *,
    context: str,
) -> bool:
    normalized_names = tuple(
        sorted(
            {
                str(relation_name or "").strip().lower()
                for relation_name in relation_names
                if str(relation_name or "").strip()
            }
        )
    )
    if not normalized_names:
        return False

    missing_relations = [
        relation_name
        for relation_name in normalized_names
        if not _legacy_call_simulation_relation_exists(db, relation_name)
    ]
    if not missing_relations:
        return True

    missing_key = tuple(missing_relations)
    if missing_key not in _LEGACY_CALL_SIMULATION_SKIP_LOG_CACHE:
        logger.info(
            "Skipping legacy Call Simulation Supabase mirror for %s because these optional relations are not present in this project: %s. Core data is already saved through the primary Supabase Postgres connection.",
            context,
            ", ".join(missing_relations),
        )
        _LEGACY_CALL_SIMULATION_SKIP_LOG_CACHE.add(missing_key)
    return False


def _get_effective_kpi_config(db: Session, batch_id: Optional[str]) -> BatchKPIConfig:
    if not batch_id:
        return _build_default_kpi_config()

    config = db.query(BatchKPIConfig).filter(BatchKPIConfig.batch_id == batch_id).first()
    if config:
        return config
    return _build_default_kpi_config(batch_id=batch_id)


def _build_batch_target_kpis_payload(
    kpi_config: BatchKPIConfig,
    *,
    batch_id: Optional[str] = None,
) -> dict[str, Any]:
    resolved_batch_id = batch_id or getattr(kpi_config, "batch_id", None)
    target_aht_seconds = int(kpi_config.target_aht_seconds or 120)
    return {
        "speech_to_text_weight": float(kpi_config.speech_to_text_weight or 0.0),
        "aht_weight": float(kpi_config.aht_weight or 0.0),
        "rate_of_speech_weight": float(kpi_config.rate_of_speech_weight or 0.0),
        "dead_air_weight": float(kpi_config.dead_air_weight or 0.0),
        "empathy_statements_weight": float(kpi_config.empathy_statements_weight or 0.0),
        "probing_questions_weight": float(kpi_config.probing_questions_weight or 0.0),
        "grammar_weight": float(kpi_config.grammar_weight or 0.0),
        "pronunciation_weight": float(kpi_config.pronunciation_weight or 0.0),
        "pacing_weight": float(kpi_config.pacing_weight or 0.0),
        "forbidden_words_penalty": float(kpi_config.forbidden_words_penalty or 0.0),
        "passing_score": float(kpi_config.passing_score or DEFAULT_PASSING_SCORE),
        "target_aht_seconds": target_aht_seconds,
        "aht_seconds": target_aht_seconds,
        "target_ros_words_per_min": float(kpi_config.target_ros_words_per_min or 150.0),
        "target_dead_air_seconds": float(kpi_config.target_dead_air_seconds or 3.0),
        "forbidden_words": _normalize_keyword_list(kpi_config.forbidden_words),
        "empathy_keywords": _normalize_keyword_list(kpi_config.empathy_keywords),
        "probing_keywords": _normalize_keyword_list(kpi_config.probing_keywords),
        "batch_id": resolved_batch_id,
        "kpi_source": "batch_kpi_config",
    }


def _apply_batch_kpi_to_call_simulation_config(
    config: Optional[dict[str, Any]],
    *,
    kpi_config: BatchKPIConfig,
    batch_id: Optional[str] = None,
) -> dict[str, Any]:
    resolved_config = _normalize_json_object(config)
    existing_target_kpis = _normalize_json_object(resolved_config.get("target_kpis"))
    configured_passing_score = _read_call_scenario_passing_score_from_config(resolved_config)
    passing_score = configured_passing_score or float(kpi_config.passing_score or DEFAULT_PASSING_SCORE)
    return {
        **resolved_config,
        "target_kpis": {
            **existing_target_kpis,
            **_build_batch_target_kpis_payload(
                kpi_config,
                batch_id=batch_id,
            ),
            "passing_score": passing_score,
        },
        "passing_score": passing_score,
        "certification_threshold": passing_score,
    }


def _resolve_call_simulation_config_for_batch(
    db: Session,
    scenario: Optional[Scenario],
    *,
    batch_id: Optional[str] = None,
) -> dict[str, Any]:
    config = _resolve_call_simulation_config(scenario)
    if not batch_id:
        return config

    effective_kpi = _get_effective_kpi_config(db, batch_id)
    return _apply_batch_kpi_to_call_simulation_config(
        config,
        kpi_config=effective_kpi,
        batch_id=batch_id,
    )


def _sanitize_supabase_script_flow(script_flow: Any) -> list[dict[str, Any]]:
    sanitized_steps: list[dict[str, Any]] = []
    for index, step in enumerate(script_flow if isinstance(script_flow, list) else [], start=1):
        if not isinstance(step, dict):
            continue

        expected_keywords = [
            str(keyword).strip()
            for keyword in (step.get("expected_keywords") or [])
            if str(keyword).strip()
        ] if isinstance(step.get("expected_keywords"), list) else []

        sanitized_steps.append(
            {
                "step_id": str(step.get("step_id") or f"step-{index}").strip() or f"step-{index}",
                "suggested_csr_script": str(step.get("suggested_csr_script") or "").strip(),
                "member_response_text": str(step.get("member_response_text") or "").strip(),
                "point_value": _coerce_nonnegative_float(step.get("point_value"), fallback=0.0),
                "expected_keywords": expected_keywords,
                "member_audio_url": _normalize_optional_url(step.get("member_audio_url")),
            }
        )

    return sanitized_steps


def _read_supabase_scenario_group_from_step_id(step_id: Any) -> str:
    raw_step_id = str(step_id or "").strip()
    normalized = re.sub(r"^scenario[-_:]*", "", raw_step_id, flags=re.IGNORECASE).strip()
    return normalized or raw_step_id or "1"


def _build_supabase_scenario_group_summary(
    script_flow: list[dict[str, Any]],
) -> Optional[str]:
    ordered_groups: list[str] = []
    seen_groups: set[str] = set()
    for step in script_flow:
        scenario_group = _read_supabase_scenario_group_from_step_id(step.get("step_id"))
        if not scenario_group or scenario_group in seen_groups:
            continue
        seen_groups.add(scenario_group)
        ordered_groups.append(scenario_group)

    return ", ".join(ordered_groups) if ordered_groups else None


def _build_supabase_kpi_metric_rows_from_target_kpis(
    scenario_group_id: str,
    target_kpis: dict[str, Any],
) -> list[dict[str, Any]]:
    metric_candidates = [
        ("Script Accuracy", target_kpis.get("speech_to_text_weight")),
        ("AHT", target_kpis.get("aht_weight")),
        ("Rate of Speech", target_kpis.get("rate_of_speech_weight")),
        ("Dead Air", target_kpis.get("dead_air_weight")),
        ("Empathy", target_kpis.get("empathy_statements_weight")),
        ("Probing", target_kpis.get("probing_questions_weight")),
        ("Grammar", target_kpis.get("grammar_weight")),
        ("Pronunciation", target_kpis.get("pronunciation_weight")),
        ("Pacing", target_kpis.get("pacing_weight")),
    ]

    metric_rows: list[dict[str, Any]] = []
    for metric_name, raw_value in metric_candidates:
        try:
            weight_value = float(raw_value)
        except (TypeError, ValueError):
            continue

        metric_rows.append(
            {
                "scenario_group_id": scenario_group_id,
                "metric_name": metric_name,
                "weight_percentage": max(0, round(weight_value)),
            }
        )

    return metric_rows


def _build_supabase_authoring_script_rows(
    scenario_id: str,
    script_flow: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    sequence_order = 1
    rows: list[dict[str, Any]] = []

    for step in script_flow:
        scenario_group = _read_supabase_scenario_group_from_step_id(step.get("step_id"))
        expected_keywords = [
            str(keyword).strip()
            for keyword in (step.get("expected_keywords") or [])
            if str(keyword).strip()
        ] if isinstance(step.get("expected_keywords"), list) else []
        csr_script = str(step.get("suggested_csr_script") or "").strip()

        if csr_script:
            rows.append(
                {
                    "scenario_id": scenario_id,
                    "actor_type": "CSR",
                    "content": csr_script,
                    "score_weight": _coerce_nonnegative_float(step.get("point_value"), fallback=0.0),
                    "sequence_order": sequence_order,
                    "scenario_group": scenario_group,
                    "audio_url": None,
                    "metadata": {
                        "step_id": step.get("step_id"),
                        "expected_keywords": expected_keywords,
                        "role": "csr",
                    },
                }
            )
            sequence_order += 1

        member_script = str(step.get("member_response_text") or "").strip()
        member_audio_url = _normalize_optional_url(step.get("member_audio_url"))
        if member_script or member_audio_url:
            rows.append(
                {
                    "scenario_id": scenario_id,
                    "actor_type": "Member",
                    "content": member_script,
                    "score_weight": 0,
                    "sequence_order": sequence_order,
                    "scenario_group": scenario_group,
                    "audio_url": member_audio_url,
                    "metadata": {
                        "step_id": step.get("step_id"),
                        "role": "member",
                    },
                }
            )
            sequence_order += 1

    return rows


def _sync_supabase_scenario_authoring_tables(
    db: Session,
    supabase: Any,
    *,
    source_scenario_id: str,
    trainer_id: str,
    title: Optional[str],
    description: Optional[str],
    topic: str,
    target_kpis: dict[str, Any],
    script_flow: list[dict[str, Any]],
    ringer_audio_url: Optional[str],
    hold_audio_url: Optional[str],
    difficulty: Optional[str],
    estimated_duration_seconds: Any,
    is_published: bool,
    metadata: dict[str, Any],
) -> None:
    scenario_id = _normalize_uuid_candidate(source_scenario_id)
    if not scenario_id:
        raise RuntimeError(
            "Scenario sync requires a UUID-shaped scenario id before it can mirror the trainer record to Supabase."
        )

    if not _legacy_call_simulation_mirror_relations_ready(
        db,
        ("scenarios", "scenario_groups", "scripts", "scenario_scripts", "kpi_metrics"),
        context=f"scenario authoring sync for scenario {source_scenario_id}",
    ):
        return

    trainer_uuid = _normalize_uuid_candidate(trainer_id)
    resolved_topic = str(topic or "").strip() or str(title or "").strip() or "Call Scenario"
    resolved_title = str(title or "").strip() or resolved_topic
    resolved_description = str(description or "").strip() or None
    resolved_metadata = _normalize_json_object(metadata)
    scenario_group = (
        str(resolved_metadata.get("scenario_group_label") or "").strip()
        or _build_supabase_scenario_group_summary(script_flow)
    )
    expected_keywords = list(
        dict.fromkeys(
            keyword
            for step in script_flow
            for keyword in (
                [
                    str(keyword_value).strip()
                    for keyword_value in (step.get("expected_keywords") or [])
                    if str(keyword_value).strip()
                ]
                if isinstance(step.get("expected_keywords"), list)
                else []
            )
        )
    )

    try:
        resolved_duration = float(estimated_duration_seconds)
    except (TypeError, ValueError):
        resolved_duration = 0.0

    scenario_payload = {
        "id": scenario_id,
        "title": resolved_title,
        "topic": resolved_topic,
        "description": resolved_description,
        "scenario_group": scenario_group,
        "opening_prompt": resolved_description or str(script_flow[0].get("suggested_csr_script") or "").strip() or resolved_topic,
        "expected_keywords": expected_keywords,
        "estimated_duration": int(round(resolved_duration)) if resolved_duration > 0 else None,
        "difficulty": str(difficulty or "").strip() or None,
        "purpose": "practice",
        "member_profile": {},
        "cxone_metadata": {},
        "call_simulation_config": {
            **resolved_metadata,
            "scenario_group_label": scenario_group,
            "target_kpis": target_kpis,
            "script_flow": script_flow,
        },
        "ringer_audio_url": _normalize_optional_url(ringer_audio_url),
        "hold_audio_url": _normalize_optional_url(hold_audio_url),
        "created_by": trainer_uuid,
        "is_published": bool(is_published),
        "is_draft": not bool(is_published),
        "updated_at": datetime.utcnow().isoformat(),
    }
    try:
        supabase.table("scenarios").upsert(scenario_payload, on_conflict="id").execute()
        supabase.table("scenario_groups").upsert(
            {
                "id": scenario_id,
                "title": resolved_title,
                "topic": resolved_topic,
                "description": resolved_description,
                "created_by": trainer_uuid,
            },
            on_conflict="id",
        ).execute()

        supabase.table("scripts").delete().eq("scenario_id", scenario_id).execute()
        script_rows = _build_supabase_authoring_script_rows(scenario_id, script_flow)
        if script_rows:
            supabase.table("scripts").insert(script_rows).execute()

        supabase.table("scenario_scripts").delete().eq("scenario_group_id", scenario_id).execute()
        scenario_script_rows = [
            {
                "scenario_group_id": scenario_id,
                "actor_type": row["actor_type"],
                "script_text": row["content"],
                "score_value": max(0, round(float(row.get("score_weight") or 0))),
                "order_index": int(row.get("sequence_order") or 0),
                "audio_url": _normalize_optional_url(row.get("audio_url")),
            }
            for row in script_rows
        ]
        if scenario_script_rows:
            supabase.table("scenario_scripts").insert(scenario_script_rows).execute()

        supabase.table("kpi_metrics").delete().eq("scenario_group_id", scenario_id).execute()
        kpi_metric_rows = _build_supabase_kpi_metric_rows_from_target_kpis(scenario_id, target_kpis)
        if kpi_metric_rows:
            supabase.table("kpi_metrics").insert(kpi_metric_rows).execute()
    except Exception as exc:
        if _is_missing_supabase_table_error(exc):
            _log_legacy_supabase_mirror_skip(
                f"scenario authoring sync for scenario {source_scenario_id}",
                exc,
            )
            return
        raise


def _sync_call_simulation_scenario_to_supabase_from_db(
    supabase: Any,
    *,
    db: Session,
    scenario: Scenario,
    trainer_id: str,
    batch_id: Optional[str] = None,
) -> dict[str, Any]:
    scenario_config = _resolve_call_simulation_config_for_batch(
        db,
        scenario,
        batch_id=str(batch_id) if batch_id else None,
    )
    sanitized_script_flow = _sanitize_supabase_script_flow(
        scenario_config.get("script_flow")
    )
    passing_score = _resolve_call_scenario_passing_score(
        scenario,
        float(
            _get_effective_kpi_config(db, str(batch_id) if batch_id else None).passing_score
            or DEFAULT_PASSING_SCORE
        ),
    )

    scenario_sync_data = {
        "source_scenario_id": str(scenario.id),
        "trainer_id": str(trainer_id),
        "title": scenario.title,
        "topic": str(scenario_config.get("topic") or scenario.lob or scenario.title),
        "description": scenario.description,
        "target_kpis": _normalize_json_object(scenario_config.get("target_kpis")),
        "script_flow": sanitized_script_flow,
        "ringer_audio_url": scenario.ringer_audio_url,
        "hold_audio_url": scenario.hold_audio_url,
        "difficulty": scenario.difficulty or "intermediate",
        "estimated_duration_seconds": scenario.estimated_duration or 300,
        "passing_score": passing_score,
        "is_published": bool(scenario.is_published),
        "is_active": True,
        "metadata": scenario_config,
    }

    if not _legacy_call_simulation_mirror_relations_ready(
        db,
        ("call_scenarios",),
        context=f"scenario sync for {scenario.id}",
    ):
        return scenario_sync_data

    try:
        supabase.table("call_scenarios").upsert(
            scenario_sync_data,
            ignore_duplicates=False,
        ).execute()
    except Exception as supabase_error:
        if _is_missing_supabase_table_error(supabase_error):
            _log_legacy_supabase_mirror_skip(
                f"scenario sync for {scenario.id}",
                supabase_error,
            )
            _sync_supabase_scenario_authoring_tables(
                db,
                supabase,
                source_scenario_id=scenario_sync_data["source_scenario_id"],
                trainer_id=scenario_sync_data["trainer_id"],
                title=scenario_sync_data.get("title"),
                description=scenario_sync_data.get("description"),
                topic=str(scenario_sync_data.get("topic") or ""),
                target_kpis=_normalize_json_object(scenario_sync_data.get("target_kpis")),
                script_flow=_sanitize_supabase_script_flow(scenario_sync_data.get("script_flow")),
                ringer_audio_url=_normalize_optional_url(scenario_sync_data.get("ringer_audio_url")),
                hold_audio_url=_normalize_optional_url(scenario_sync_data.get("hold_audio_url")),
                difficulty=_normalize_optional_url(scenario_sync_data.get("difficulty")),
                estimated_duration_seconds=scenario_sync_data.get("estimated_duration_seconds"),
                is_published=bool(scenario_sync_data.get("is_published", True)),
                metadata=_normalize_json_object(scenario_sync_data.get("metadata")),
            )
            return scenario_sync_data
        logger.warning(
            "Call Simulation Supabase upsert failed for scenario %s. Retrying with insert/update flow: %s",
            scenario.id,
            supabase_error,
        )
        try:
            existing = supabase.table("call_scenarios").select("id").eq(
                "source_scenario_id",
                scenario_sync_data["source_scenario_id"],
            ).execute()

            if existing.data and len(existing.data) > 0:
                supabase.table("call_scenarios").update(
                    scenario_sync_data
                ).eq(
                    "source_scenario_id",
                    scenario_sync_data["source_scenario_id"],
                ).execute()
            else:
                supabase.table("call_scenarios").insert(
                    scenario_sync_data
                ).execute()
        except Exception:
            try:
                legacy_existing = supabase.table("call_scenarios").select("id").eq(
                    "scenario_id",
                    scenario_sync_data["source_scenario_id"],
                ).execute()
            except Exception as legacy_error:
                if _is_missing_supabase_table_error(legacy_error):
                    _log_legacy_supabase_mirror_skip(
                        f"scenario sync fallback for {scenario.id}",
                        legacy_error,
                    )
                    _sync_supabase_scenario_authoring_tables(
                        db,
                        supabase,
                        source_scenario_id=scenario_sync_data["source_scenario_id"],
                        trainer_id=scenario_sync_data["trainer_id"],
                        title=scenario_sync_data.get("title"),
                        description=scenario_sync_data.get("description"),
                        topic=str(scenario_sync_data.get("topic") or ""),
                        target_kpis=_normalize_json_object(scenario_sync_data.get("target_kpis")),
                        script_flow=_sanitize_supabase_script_flow(scenario_sync_data.get("script_flow")),
                        ringer_audio_url=_normalize_optional_url(scenario_sync_data.get("ringer_audio_url")),
                        hold_audio_url=_normalize_optional_url(scenario_sync_data.get("hold_audio_url")),
                        difficulty=_normalize_optional_url(scenario_sync_data.get("difficulty")),
                        estimated_duration_seconds=scenario_sync_data.get("estimated_duration_seconds"),
                        is_published=bool(scenario_sync_data.get("is_published", True)),
                        metadata=_normalize_json_object(scenario_sync_data.get("metadata")),
                    )
                    return scenario_sync_data
                raise

            if legacy_existing.data and len(legacy_existing.data) > 0:
                supabase.table("call_scenarios").update(
                    scenario_sync_data
                ).eq(
                    "scenario_id",
                    scenario_sync_data["source_scenario_id"],
                ).execute()
            else:
                raise

    _sync_supabase_scenario_authoring_tables(
        db,
        supabase,
        source_scenario_id=scenario_sync_data["source_scenario_id"],
        trainer_id=scenario_sync_data["trainer_id"],
        title=scenario_sync_data.get("title"),
        description=scenario_sync_data.get("description"),
        topic=str(scenario_sync_data.get("topic") or ""),
        target_kpis=_normalize_json_object(scenario_sync_data.get("target_kpis")),
        script_flow=_sanitize_supabase_script_flow(scenario_sync_data.get("script_flow")),
        ringer_audio_url=_normalize_optional_url(scenario_sync_data.get("ringer_audio_url")),
        hold_audio_url=_normalize_optional_url(scenario_sync_data.get("hold_audio_url")),
        difficulty=_normalize_optional_url(scenario_sync_data.get("difficulty")),
        estimated_duration_seconds=scenario_sync_data.get("estimated_duration_seconds"),
        is_published=bool(scenario_sync_data.get("is_published", True)),
        metadata=_normalize_json_object(scenario_sync_data.get("metadata")),
    )

    return scenario_sync_data


def _sync_call_simulation_batch_mirror_or_raise(
    db: Session,
    *,
    batch_id: str,
    fallback_trainer_id: str,
    detail: str,
) -> None:
    try:
        supabase = _require_supabase_storage(detail)
        mappings = (
            db.query(BatchScenarioMapping)
            .filter(
                BatchScenarioMapping.batch_id == batch_id,
                BatchScenarioMapping.is_active == True,
            )
            .order_by(BatchScenarioMapping.assigned_at.desc())
            .all()
        )

        synced_scenario_ids: set[str] = set()
        for mapping in mappings:
            if not mapping.scenario_id or mapping.scenario_id in synced_scenario_ids:
                continue
            scenario = db.query(Scenario).filter(Scenario.id == mapping.scenario_id).first()
            if not scenario or not scenario.is_published:
                continue
            _sync_call_simulation_scenario_to_supabase_from_db(
                supabase,
                db=db,
                scenario=scenario,
                trainer_id=str(scenario.created_by or fallback_trainer_id),
                batch_id=batch_id,
            )
            synced_scenario_ids.add(mapping.scenario_id)
    except HTTPException:
        raise
    except Exception as exc:
        logger.error(
            "Call Simulation Supabase batch mirror sync failed for batch %s: %s",
            batch_id,
            exc,
            exc_info=True,
        )
        raise HTTPException(
            status_code=500,
            detail=f"{detail.rstrip('.')} Details: {exc}",
        ) from exc


def _delete_supabase_scenario_mirror(
    db: Session,
    supabase: Any,
    *,
    source_scenario_id: str,
) -> None:
    if _legacy_call_simulation_mirror_relations_ready(
        db,
        ("call_scenarios",),
        context=f"scenario delete for {source_scenario_id}",
    ):
        try:
            supabase.table("call_scenarios").delete().eq("source_scenario_id", source_scenario_id).execute()
        except Exception as exc:
            if _is_missing_supabase_table_error(exc):
                _log_legacy_supabase_mirror_skip(
                    f"scenario delete for {source_scenario_id}",
                    exc,
                )
            else:
                supabase.table("call_scenarios").delete().eq("scenario_id", source_scenario_id).execute()

    normalized_scenario_id = _normalize_uuid_candidate(source_scenario_id)
    if not normalized_scenario_id:
        return

    if not _legacy_call_simulation_mirror_relations_ready(
        db,
        ("scenario_scripts", "scripts", "kpi_metrics", "scenario_groups", "scenarios"),
        context=f"scenario authoring delete for {source_scenario_id}",
    ):
        return

    try:
        supabase.table("scenario_scripts").delete().eq("scenario_group_id", normalized_scenario_id).execute()
        supabase.table("scripts").delete().eq("scenario_id", normalized_scenario_id).execute()
        supabase.table("kpi_metrics").delete().eq("scenario_group_id", normalized_scenario_id).execute()
        supabase.table("scenario_groups").delete().eq("id", normalized_scenario_id).execute()
        supabase.table("scenarios").delete().eq("id", normalized_scenario_id).execute()
    except Exception as exc:
        if _is_missing_supabase_table_error(exc):
            _log_legacy_supabase_mirror_skip(
                f"scenario authoring delete for {source_scenario_id}",
                exc,
            )
            return
        raise


def _resolve_call_simulation_config(scenario: Optional[Scenario]) -> dict[str, Any]:
    if not scenario:
        return {}
    return _normalize_json_object(getattr(scenario, "call_simulation_config", None))


def _read_call_scenario_passing_score_from_config(
    config: Optional[dict[str, Any]],
) -> Optional[float]:
    resolved_config = _normalize_json_object(config)
    legacy_target_kpis = _normalize_json_object(resolved_config.get("target_kpis"))
    for candidate in (
        resolved_config.get("passing_score"),
        resolved_config.get("certification_threshold"),
        legacy_target_kpis.get("passing_score"),
    ):
        try:
            if candidate is None:
                continue
            resolved = float(candidate)
        except (TypeError, ValueError):
            continue
        if 0.0 <= resolved <= 100.0:
            return round(resolved, 2)
    return None


def _resolve_call_scenario_passing_score(
    scenario: Optional[Scenario],
    fallback: float,
) -> float:
    configured_passing_score = _read_call_scenario_passing_score_from_config(
        _resolve_call_simulation_config(scenario)
    )
    for candidate in (configured_passing_score, fallback):
        try:
            if candidate is None:
                continue
            resolved = float(candidate)
        except (TypeError, ValueError):
            continue
        if 0.0 <= resolved <= 100.0:
            return round(resolved, 2)

    return DEFAULT_PASSING_SCORE
