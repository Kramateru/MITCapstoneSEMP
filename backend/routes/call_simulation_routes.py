"""
Call Simulation routes.
Handles trainer scenario management, KPI configuration, trainee sessions,
Supabase-backed audio uploads, coaching notes, and analytics.
"""

from __future__ import annotations

import asyncio
import hashlib
import io
import logging
import os
import re
import uuid
import zipfile
from base64 import b64decode, b64encode
from collections import defaultdict
from csv import reader as csv_reader
from datetime import datetime
from difflib import SequenceMatcher
from typing import Any, Optional
from urllib.parse import unquote, urlparse
from xml.etree import ElementTree as ET

# Lazy pandas loader to avoid importing heavy dependency at startup

import requests
from fastapi import APIRouter, Body, Depends, File, Form, Header, HTTPException, Query, Request, UploadFile
from fastapi.responses import Response, StreamingResponse, FileResponse
from openpyxl import Workbook
from sqlalchemy import func, text
from sqlalchemy.orm import Session

from .. import auth_utils
from ..database import get_db
from ..models import (
    Batch,
    BatchKPIConfig,
    BatchScenarioMapping,
    CertificateRecord,
    CoachingLog,
    CallSimulationEvent,
    CallSimulationAudioAsset,
    Scenario,
    ScenarioFlow,
    CallSimulationAssignment,
    SessionResponseRecord,
    ScenarioVariation,
    SimSession,
    User,
    UserRole,
)
from ..schemas import (
    BatchKPIConfigCreate,
    BatchKPIConfigResponse,
    CallSimulationScenarioAssignmentSummary,
    CallSimulationAssignmentCreate,
    CallSimulationAssignmentResponse,
    CallSimulationAssignmentTargetResponse,
    CallSimulationAudioSettingsResponse,
    CallSimulationAudioSettingsUpdate,
    CallSimulationAudioAssetResponse,
    CallSimulationAudioAssetUploadResponse,
    CallSimulationScenarioRowInput,
    CallSimulationScenarioStepResponse,
    BatchKPIConfigUpdate,
    BatchScenarioMappingCreate,
    BulkUploadResponse,
    CallSimulationScenarioCreate,
    CallSimulationScenarioResponse,
    CallSimulationScenarioUpdate,
    SimSessionCompleteRequest,
    SimSessionCoachingNoteUpdate,
    SimSessionCreate,
    SimSessionResponse,
    SimSessionStartResponse,
    SimSessionTrainerVerdictUpdate,
    SimSessionTurnResponse,
    ScenarioVariationCreate,
    ScenarioVariationResponse,
    ScenarioVariationUpdate,
    SuccessResponse,
)
from ..services.certificate_awards import (
    award_certificate,
    prune_trainee_activity_certificates,
    sync_trainee_completion_certificates,
)
from ..services.coaching import generate_coaching_id, normalize_competency_status
from ..services.gemini_evaluation import generate_evaluation_feedback
from ..services.gemini_tts import gemini_tts_engine
from ..services.live_updates import live_update_manager
from ..services.notifications import notify_call_simulation_completion
from ..services.speech_assessment import assess_audio_submission, normalize_text, tokenize_text
from ..services.supabase_auth_service import filter_to_supabase_active_users
from ..services.tts_service import get_tts_service, text_to_speech, text_to_speech_for_persistence
from ..services.kitten_tts import KITTEN_VOICES, is_kitten_voice, kitten_tts_installed, kitten_voice, kitten_voice_sample
from ..services.audit import create_audit_log
from ..supabase_client import get_supabase_client

logger = logging.getLogger(__name__)

from backend.services.call_simulation.common import (  # noqa: F401  (re-exported for the split route modules)
    DEFAULT_PASSING_SCORE,
    _build_default_kpi_config,
    _coerce_nonnegative_float,
    _normalize_json_object,
    _normalize_keyword_list,
    _normalize_optional_url,
    _normalize_uuid_candidate,
)
from backend.services.call_simulation.evaluation import (  # noqa: F401  (re-exported for the split route modules)
    CONTENT_SCORE_WEIGHT,
    KPI_SCORE_WEIGHT,
    _aggregate_turn_based_evaluation,
    _average,
    _build_ai_feedback,
    _calculate_turn_content_score,
    _calculate_weighted_score,
    _detect_forbidden_words,
    _estimate_dead_air_seconds,
    _estimate_script_duration_seconds,
    _evaluate_submission,
    _failed_kpi_counts,
    _find_keyword_matches,
    _generate_coaching_insights,
    _identify_turn_weakness,
    _score_aht,
    _score_behavioral_hits,
    _score_dead_air,
    _score_target_delta,
    _select_latest_csr_attempt,
    _selected_csr_turns_for_scoring,
    _sentiment_label,
    _session_turn_logs,
)
from backend.services.call_simulation.uploads import (  # noqa: F401  (re-exported for the split route modules)
    _build_bulk_upload_rows_from_dataframe,
    _build_bulk_upload_rows_from_document,
    _ensure_pandas,
    _is_csr_actor,
    _looks_like_bulk_upload_header,
    _normalize_actor_role,
    _normalize_bulk_upload_columns,
    _normalize_script_rows_payload,
    _normalize_uploaded_document_title,
    _parse_document_row_columns,
    _parse_uploaded_document_metadata,
    _pd,
)
from backend.services.call_simulation.supabase_sync import (  # noqa: F401  (re-exported for the split route modules)
    _LEGACY_CALL_SIMULATION_RELATION_CACHE,
    _LEGACY_CALL_SIMULATION_SKIP_LOG_CACHE,
    _apply_batch_kpi_to_call_simulation_config,
    _build_batch_target_kpis_payload,
    _build_supabase_authoring_script_rows,
    _build_supabase_kpi_metric_rows_from_target_kpis,
    _build_supabase_scenario_group_summary,
    _delete_supabase_scenario_mirror,
    _get_effective_kpi_config,
    _is_missing_supabase_table_error,
    _legacy_call_simulation_mirror_relations_ready,
    _legacy_call_simulation_relation_exists,
    _log_legacy_supabase_mirror_skip,
    _read_call_scenario_passing_score_from_config,
    _read_supabase_scenario_group_from_step_id,
    _require_supabase_storage,
    _resolve_call_scenario_passing_score,
    _resolve_call_simulation_config,
    _resolve_call_simulation_config_for_batch,
    _sanitize_supabase_script_flow,
    _sync_call_simulation_batch_mirror_or_raise,
    _sync_call_simulation_scenario_to_supabase_from_db,
    _sync_supabase_scenario_authoring_tables,
)
from backend.services.call_simulation.audio import (  # noqa: F401  (re-exported for the split route modules)
    CALL_SIMULATION_ALLOWED_AUDIO_EXTENSIONS,
    CALL_SIMULATION_AUDIO_MAX_BYTES,
    CALL_SIMULATION_AUDIO_MIME_ALIASES,
    _bool_from_metadata,
    _cleanup_removed_scenario_audio_assets,
    _coerce_audio_bytes,
    _create_call_simulation_audio_asset_record,
    _deactivate_call_simulation_audio_asset_record,
    _find_active_call_simulation_audio_asset,
    _generate_call_simulation_step_speech_asset,
    _infer_call_simulation_audio_content_type_from_name,
    _infer_call_simulation_audio_filename_from_url,
    _is_call_simulation_speech_enabled_step,
    _is_stored_call_simulation_audio_public_url,
    _is_supabase_storage_public_url,
    _normalize_call_simulation_audio_content_type,
    _prepare_call_simulation_audio_upload,
    _require_supabase_storage_public_url,
    _resolve_call_simulation_step_audio_url,
    _resolve_call_simulation_step_speech_text,
    _resolve_call_simulation_step_voice,
    _resolve_call_simulation_storage_location,
    _sanitize_call_simulation_audio_stem,
    _serialize_call_simulation_audio_asset,
    _stable_call_simulation_speech_filename,
    _sync_call_simulation_audio_assets_for_scenario,
    _synthesize_call_simulation_step_audio,
    _validate_call_simulation_launch_assets,
    _validate_call_simulation_member_audio_assets,
)
router = APIRouter(prefix="/api/call-simulation", tags=["call-simulation"])

DEFAULT_MAX_ATTEMPTS = 99
AUTO_CERTIFICATE_PASSING_SCORE = 80.0
TURN_REPEAT_PROMPT = "Repeat, I can't understand what you're saying."
MIN_SCRIPT_SIMILARITY_FOR_PROGRESS = 0.58
MIN_STT_ACCURACY_FOR_PROGRESS = 55.0
MIN_KEYWORD_COVERAGE_FOR_PROGRESS = 0.34
CALL_SIMULATION_AUDIO_SETTINGS_KEY = "call_simulation_audio"
_UNSET = object()


def _require_trainer(current_user: User) -> None:
    if current_user.role not in [UserRole.ADMIN, UserRole.TRAINER]:
        raise HTTPException(status_code=403, detail="Trainer access required")


def _require_trainee(current_user: User) -> None:
    if current_user.role != UserRole.TRAINEE:
        raise HTTPException(status_code=403, detail="Trainee access required")


async def _broadcast_call_simulation_completion(
    *,
    trainee: User,
    session: SimSession,
    scenario: Optional[Scenario],
) -> None:
    payload = {
        "type": "call_simulation_completed",
        "details": {
            "session_id": session.id,
            "scenario_id": session.scenario_id,
            "scenario_title": getattr(scenario, "title", None) or "Call Simulation",
            "trainee_id": trainee.id,
            "trainee_name": trainee.full_name,
            "batch_id": session.batch_id,
            "score": float(getattr(session, "overall_score", 0.0) or 0.0),
            "passed": bool(getattr(session, "pass_fail", False)),
            "attempt_no": int(getattr(session, "attempt_number", 1) or 1),
            "completed_at": session.updated_at.isoformat() if session.updated_at else None,
        },
    }
    await live_update_manager.broadcast_training_update(payload)
    await live_update_manager.broadcast(
        f"trainee:{trainee.id}",
        payload,
    )


def _require_server_side_tts(detail: str) -> None:
    if not get_tts_service().is_available():
        raise HTTPException(status_code=503, detail=detail)


def _log_call_simulation_audio_action(
    db: Session,
    *,
    user: User,
    action_type: str,
    scenario_id: Optional[str] = None,
    step_number: Optional[int] = None,
    file_name: Optional[str] = None,
    status_value: str = "success",
    error_detail: Optional[str] = None,
    metadata: Optional[dict[str, Any]] = None,
) -> None:
    create_audit_log(
        db,
        user=user,
        action_type=action_type,
        module_name="Call Simulation",
        entity_type="call_simulation_audio",
        entity_id=scenario_id,
        description=f"Call Simulation audio {action_type.replace('_', ' ')} {status_value}.",
        status=status_value,
        severity="warning" if status_value == "failed" else "info",
        trainer_id=user.id if user.role in [UserRole.TRAINER, UserRole.ADMIN] else None,
        trainee_id=user.id if user.role == UserRole.TRAINEE else None,
        metadata={
            "scenario_id": scenario_id,
            "step_number": step_number,
            "file_name": file_name,
            "error_detail": error_detail,
            **(metadata or {}),
        },
    )


def _build_audio_data_url(audio_bytes: bytes, content_type: str) -> str:
    encoded_audio = b64encode(audio_bytes).decode("ascii")
    normalized_content_type = (content_type or "audio/wav").strip() or "audio/wav"
    return f"data:{normalized_content_type};base64,{encoded_audio}"


def _group_script_rows(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    grouped: dict[str, dict[str, Any]] = {}
    ordered_keys: list[str] = []

    for row in rows:
        scenario_key = str(row.get("scenario") or "").strip()
        if not scenario_key:
            continue
        if scenario_key not in grouped:
            grouped[scenario_key] = {
                "scenario_key": scenario_key,
                "csr_variants": [],
                "member_rows": [],
            }
            ordered_keys.append(scenario_key)

        if _is_csr_actor(str(row.get("actor") or row.get("actor_name") or "")):
            grouped[scenario_key]["csr_variants"].append(row)
        else:
            grouped[scenario_key]["member_rows"].append(row)

    return [grouped[key] for key in ordered_keys if grouped[key]["csr_variants"]]


def _coerce_positive_int(value: Any, *, fallback: int) -> int:
    try:
        resolved = int(value)
    except (TypeError, ValueError):
        resolved = fallback
    return max(1, resolved)


def _extract_docx_paragraphs(file_bytes: bytes) -> list[str]:
    try:
        with zipfile.ZipFile(io.BytesIO(file_bytes)) as archive:
            document_xml = archive.read("word/document.xml")
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Unable to read DOCX file: {exc}") from exc

    try:
        root = ET.fromstring(document_xml)
    except ET.ParseError as exc:
        raise HTTPException(status_code=400, detail=f"DOCX content could not be parsed: {exc}") from exc

    namespace = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}
    paragraphs: list[str] = []
    for paragraph in root.findall(".//w:p", namespace):
        chunks = [node.text or "" for node in paragraph.findall(".//w:t", namespace)]
        text = "".join(chunks).strip()
        if text:
            paragraphs.append(text)
    return paragraphs


def _build_call_simulation_row_assets(
    *,
    rows: list[CallSimulationScenarioRowInput | dict[str, Any]],
    expected_keywords: Optional[list[str]] = None,
) -> dict[str, Any]:
    normalized_rows = _normalize_script_rows_payload(rows)
    grouped_rows = _group_script_rows(normalized_rows)
    if not grouped_rows:
        raise HTTPException(
            status_code=400,
            detail="Add at least one Scenario group with a scored CSR Actor/Script row.",
        )

    aggregate_keywords = _normalize_keyword_list(expected_keywords)
    script_flow: list[dict[str, Any]] = []
    steps: list[dict[str, Any]] = []
    variations: list[dict[str, Any]] = []

    for group_index, group in enumerate(grouped_rows):
        if len(group["member_rows"]) > 1:
            raise HTTPException(
                status_code=400,
                detail=(
                    f"Scenario group {group['scenario_key']} contains multiple Member rows. "
                    "Each Scenario Group can contain only one Member row."
                ),
            )
        canonical_variant = max(
            group["csr_variants"],
            key=lambda item: (
                float(item.get("score") or 0.0),
                -int(item.get("row_index") or 0),
            ),
        )
        point_value = round(
            max(float(item.get("score") or 0.0) for item in group["csr_variants"]),
            2,
        )
        member_script = " ".join(
            str(item.get("script") or "").strip()
            for item in group["member_rows"]
            if str(item.get("script") or "").strip()
        ).strip()
        member_audio_url = next(
            (
                str(item.get("audio_url") or "").strip()
                for item in group["member_rows"]
                if str(item.get("audio_url") or "").strip()
            ),
            None,
        )
        member_actor_name = (
            str(group["member_rows"][0].get("actor_name") or "").strip()
            if group["member_rows"]
            else "Member"
        )
        is_last_group = group_index == len(grouped_rows) - 1
        has_member_reply = bool(member_script or member_audio_url)

        script_flow.append(
            {
                "step_id": f"scenario-{group['scenario_key']}",
                "suggested_csr_script": canonical_variant["script"],
                "member_response_text": member_script if has_member_reply else "",
                "point_value": point_value,
                "expected_keywords": aggregate_keywords,
                "actor_name": member_actor_name,
                "next_actor_name": member_actor_name if has_member_reply else None,
                "scenario": group["scenario_key"],
                "member_audio_url": member_audio_url if has_member_reply else None,
                "accepted_variants": [
                    {
                        "actor_name": row["actor_name"],
                        "script": row["script"],
                        "score": row["score"],
                        "scenario": row["scenario"],
                    }
                    for row in group["csr_variants"]
                ],
            }
        )

        steps.append(
            {
                "step_number": len(steps) + 1,
                "actor": "csr",
                "speaker_label": "CSR",
                "script": canonical_variant["script"],
                "expected_keywords": aggregate_keywords,
                "audio_url": None,
                "response_time_limit": None,
                "is_closing": is_last_group and not has_member_reply,
                "metadata": {
                    "point_value": point_value,
                    "script_flow_step_id": f"scenario-{group['scenario_key']}",
                    "actor_name": member_actor_name,
                    "scenario": member_script or group["scenario_key"],
                    "scenario_group": group["scenario_key"],
                    "accepted_variants": [
                        {
                            "actor_name": row["actor_name"],
                            "script": row["script"],
                            "score": row["score"],
                            "scenario": row["scenario"],
                        }
                        for row in group["csr_variants"]
                    ],
                    "member_script": member_script,
                    "member_audio_url": member_audio_url,
                },
            }
        )

        if has_member_reply:
            steps.append(
                {
                    "step_number": len(steps) + 1,
                    "actor": "member",
                    "speaker_label": member_actor_name,
                    "script": member_script,
                    "expected_keywords": [],
                    "audio_url": member_audio_url,
                    "response_time_limit": None,
                    "is_closing": is_last_group,
                    "metadata": {
                        "point_value": 0.0,
                        "actor_name": member_actor_name,
                        "scenario": member_script or group["scenario_key"],
                        "scenario_group": group["scenario_key"],
                        "member_script": member_script,
                        "member_audio_url": member_audio_url,
                    },
                }
            )

        variations.extend(
            [
                {
                    "actor_name": row["actor_name"],
                    "script": row["script"],
                    "score": row["score"],
                    "branching_logic": row["scenario"],
                }
                for row in group["csr_variants"]
            ]
        )

    first_group = grouped_rows[0]
    first_member_row = first_group["member_rows"][0] if first_group["member_rows"] else None
    first_csr_row = first_group["csr_variants"][0]

    return {
        "script_rows": normalized_rows,
        "scenario_groups": grouped_rows,
        "script_flow": script_flow,
        "steps": steps,
        "variations": variations,
        "first_member_row": first_member_row,
        "first_csr_row": first_csr_row,
    }


def _read_step_point_value(step: Optional[CallSimulationScenarioStepResponse | dict[str, Any]]) -> float:
    if not step:
        return 0.0
    metadata = None
    if isinstance(step, dict):
        metadata = _normalize_json_object(step.get("metadata"))
    else:
        metadata = _normalize_json_object(getattr(step, "metadata", None))

    candidate = metadata.get("point_value")
    try:
        resolved = float(candidate)
    except (TypeError, ValueError):
        resolved = 0.0
    return round(max(0.0, resolved), 2)


def _read_step_script_variants(
    step: Optional[CallSimulationScenarioStepResponse | dict[str, Any]],
) -> list[dict[str, Any]]:
    if not step:
        return []

    metadata = step.get("metadata") if isinstance(step, dict) else getattr(step, "metadata", None)
    metadata_object = _normalize_json_object(metadata)
    variants = metadata_object.get("accepted_variants")
    if isinstance(variants, list):
        normalized_variants: list[dict[str, Any]] = []
        for variant in variants:
            if not isinstance(variant, dict):
                continue
            script = str(variant.get("script") or "").strip()
            if not script:
                continue
            normalized_variants.append(
                {
                    "script": script,
                    "score": round(max(0.0, float(variant.get("score") or 0.0)), 2),
                    "actor_name": str(variant.get("actor_name") or "").strip() or "CSR",
                }
            )
        if normalized_variants:
            return normalized_variants

    fallback_script = step.get("script") if isinstance(step, dict) else getattr(step, "script", "")
    fallback_score = _read_step_point_value(step)
    if str(fallback_script or "").strip():
        return [
            {
                "script": str(fallback_script).strip(),
                "score": fallback_score,
                "actor_name": "CSR",
            }
        ]
    return []


def _select_best_script_variant(
    step: CallSimulationScenarioStepResponse,
    transcript: str,
) -> dict[str, Any]:
    variants = _read_step_script_variants(step)
    cleaned_transcript = normalize_text(transcript or "")
    if not variants:
        fallback_script = (step.script or "").strip()
        return {
            "script": fallback_script,
            "score": _read_step_point_value(step),
            "similarity": _phrase_similarity(cleaned_transcript, normalize_text(fallback_script)) if cleaned_transcript and fallback_script else 0.0,
        }

    best_variant = max(
        variants,
        key=lambda variant: (
            _phrase_similarity(cleaned_transcript, normalize_text(str(variant.get("script") or ""))),
            float(variant.get("score") or 0.0),
        ),
    )
    best_script = str(best_variant.get("script") or "").strip()
    return {
        "script": best_script,
        "score": round(max(0.0, float(best_variant.get("score") or 0.0)), 2),
        "similarity": _phrase_similarity(cleaned_transcript, normalize_text(best_script)) if cleaned_transcript and best_script else 0.0,
    }


def _read_step_scenario_label(step: Optional[CallSimulationScenarioStepResponse | dict[str, Any]]) -> Optional[str]:
    if not step:
        return None
    metadata = None
    if isinstance(step, dict):
        metadata = _normalize_json_object(step.get("metadata"))
    else:
        metadata = _normalize_json_object(getattr(step, "metadata", None))

    for key in ("scenario", "scenario_label", "scenario_text", "member_context"):
        value = metadata.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return None


def _read_step_actor_label(step: Optional[CallSimulationScenarioStepResponse | dict[str, Any]]) -> Optional[str]:
    if not step:
        return None
    if isinstance(step, dict):
        speaker_label = step.get("speaker_label")
        if isinstance(speaker_label, str) and speaker_label.strip():
            return speaker_label.strip()
        metadata = _normalize_json_object(step.get("metadata"))
    else:
        speaker_label = getattr(step, "speaker_label", None)
        if isinstance(speaker_label, str) and speaker_label.strip():
            return speaker_label.strip()
        metadata = _normalize_json_object(getattr(step, "metadata", None))

    actor_label = metadata.get("actor_name")
    if isinstance(actor_label, str) and actor_label.strip():
        return actor_label.strip()
    return None


def _total_kpi_weight(config: BatchKPIConfigCreate | BatchKPIConfigUpdate | BatchKPIConfig) -> float:
    return round(
        float(getattr(config, "speech_to_text_weight", 0.0) or 0.0)
        + float(getattr(config, "aht_weight", 0.0) or 0.0)
        + float(getattr(config, "rate_of_speech_weight", 0.0) or 0.0)
        + float(getattr(config, "dead_air_weight", 0.0) or 0.0)
        + float(getattr(config, "empathy_statements_weight", 0.0) or 0.0)
        + float(getattr(config, "probing_questions_weight", 0.0) or 0.0)
        + float(getattr(config, "grammar_weight", 0.0) or 0.0)
        + float(getattr(config, "pronunciation_weight", 0.0) or 0.0)
        + float(getattr(config, "pacing_weight", 0.0) or 0.0),
        2,
    )


def _validate_kpi_weights(config: BatchKPIConfigCreate | BatchKPIConfigUpdate | BatchKPIConfig) -> None:
    total_weight = _total_kpi_weight(config)
    if total_weight < 95.0 or total_weight > 105.0:
        raise HTTPException(
            status_code=400,
            detail=f"KPI weights should total about 100%. Current total: {total_weight}%",
        )


def _format_asr_provider_label(provider: Optional[str]) -> str:
    labels = {
        "google_speech_to_text": "Google Speech-to-Text",
        "openai_whisper": "OpenAI Whisper",
        "heuristic_fallback": "Transcript Assist Fallback",
    }
    normalized = (provider or "").strip().lower()
    return labels.get(normalized, normalized.replace("_", " ").title() or "Unknown ASR")


def _phrase_similarity(left: str, right: str) -> float:
    normalized_left = normalize_text(left or "")
    normalized_right = normalize_text(right or "")
    if not normalized_left or not normalized_right:
        return 0.0
    return SequenceMatcher(None, normalized_left, normalized_right).ratio()


def _phrase_present(transcript: str, phrase: str) -> bool:
    normalized_transcript = normalize_text(transcript or "")
    normalized_phrase = normalize_text(phrase or "")
    if not normalized_transcript or not normalized_phrase:
        return False

    if normalized_phrase in normalized_transcript:
        return True

    phrase_tokens = [token for token in tokenize_text(normalized_phrase) if len(token) > 2]
    if not phrase_tokens:
        return False

    transcript_tokens = set(tokenize_text(normalized_transcript))
    matched_tokens = sum(1 for token in phrase_tokens if token in transcript_tokens)
    coverage = matched_tokens / len(phrase_tokens)
    return coverage >= 0.6 or _phrase_similarity(normalized_transcript, normalized_phrase) >= 0.55


def _extract_closing_spiel(steps: list[CallSimulationScenarioStepResponse]) -> str:
    closing_step = next(
        (
            step
            for step in reversed(steps)
            if step.actor == "csr" and (step.is_closing or step.script)
        ),
        None,
    )
    return (closing_step.script or "").strip() if closing_step else ""


def _determine_repeat_requirement(
    *,
    transcript: str,
    step: CallSimulationScenarioStepResponse,
    evaluation: dict[str, Any],
    assessment: dict[str, Any],
    matched_keywords: list[str],
) -> tuple[bool, Optional[str], float, dict[str, Any]]:
    cleaned_transcript = normalize_text(transcript or "")
    selected_variant = _select_best_script_variant(step, transcript)
    cleaned_script = normalize_text(str(selected_variant.get("script") or ""))
    similarity = float(selected_variant.get("similarity") or 0.0)

    if not cleaned_transcript:
        return True, "No recognizable speech was detected for this spiel.", similarity, selected_variant

    if assessment.get("status") != "completed":
        fallback_reason = str(assessment.get("error") or "").strip() or "Speech recognition could not validate the spiel."
        return True, fallback_reason, similarity, selected_variant

    speech_accuracy = float(evaluation.get("speech_to_text_accuracy") or 0.0)
    required_keywords = _normalize_keyword_list(step.expected_keywords)
    keyword_coverage = (
        len(matched_keywords) / len(required_keywords)
        if required_keywords
        else 1.0
    )

    accuracy_failed = speech_accuracy < MIN_STT_ACCURACY_FOR_PROGRESS
    similarity_failed = similarity < MIN_SCRIPT_SIMILARITY_FOR_PROGRESS
    keyword_failed = bool(required_keywords) and keyword_coverage < MIN_KEYWORD_COVERAGE_FOR_PROGRESS

    strong_script_match = similarity >= 0.82
    enough_keyword_coverage = not required_keywords or keyword_coverage >= MIN_KEYWORD_COVERAGE_FOR_PROGRESS
    should_repeat = (
        not strong_script_match
        and (
            similarity < 0.46
            or (similarity_failed and accuracy_failed)
            or (keyword_failed and similarity < 0.74)
        )
    )

    if not should_repeat and enough_keyword_coverage:
        return False, None, similarity, selected_variant

    reasons: list[str] = []
    if similarity_failed:
        reasons.append("the saved response did not follow the scripted spiel closely enough")
    if accuracy_failed:
        reasons.append("the recognized words were still too far from the target script")
    if keyword_failed:
        reasons.append("required keywords were missing")

    reason_text = "; ".join(reasons) if reasons else "the response needs to be repeated"
    return True, reason_text[0].upper() + reason_text[1:], similarity, selected_variant


def _build_keyword_compliance_summary(
    transcript: str,
    steps: list[CallSimulationScenarioStepResponse],
) -> dict[str, Any]:
    required_items = [
        {
            "id": "thank_you_for_calling",
            "label": "Thank you for calling",
            "required_phrase": "Thank you for calling",
        },
        {
            "id": "how_can_i_help",
            "label": "How can I help",
            "required_phrase": "How can I help",
        },
    ]

    closing_spiel = _extract_closing_spiel(steps)
    if closing_spiel:
        required_items.append(
            {
                "id": "closing_spiel",
                "label": "Closing spiel",
                "required_phrase": closing_spiel,
            }
        )

    matched_count = 0
    items: list[dict[str, Any]] = []
    for item in required_items:
        matched = _phrase_present(transcript, item["required_phrase"])
        matched_count += 1 if matched else 0
        items.append(
            {
                **item,
                "matched": matched,
            }
        )

    total_required = len(items)
    score = round((matched_count / total_required) * 100.0, 2) if total_required else 100.0
    missing = [item["label"] for item in items if not item["matched"]]

    return {
        "score": score,
        "matched_count": matched_count,
        "total_required": total_required,
        "missing": missing,
        "items": items,
    }


def _heuristic_sentiment_score(transcript: str) -> float:
    positive_tokens = {
        "thank",
        "glad",
        "happy",
        "help",
        "assist",
        "resolved",
        "appreciate",
        "sorry",
        "certainly",
        "absolutely",
    }
    negative_tokens = {
        "can't",
        "cannot",
        "won't",
        "problem",
        "issue",
        "delay",
        "angry",
        "upset",
        "frustrated",
        "no",
    }
    tokens = tokenize_text(transcript or "")
    if not tokens:
        return 0.0

    positive_hits = sum(1 for token in tokens if token in positive_tokens)
    negative_hits = sum(1 for token in tokens if token in negative_tokens)
    raw_score = (positive_hits - negative_hits) / max(len(tokens), 1)
    return round(max(-1.0, min(1.0, raw_score * 5.0)), 3)


def _analyze_sentiment_score(transcript: str) -> float:
    if not transcript or not transcript.strip():
        return 0.0

    api_key = (
        os.getenv("GOOGLE_NATURAL_LANGUAGE_API_KEY")
        or os.getenv("GOOGLE_CLOUD_NATURAL_LANGUAGE_API_KEY")
        or os.getenv("GOOGLE_API_KEY")
    )
    if api_key:
        try:
            response = requests.post(
                "https://language.googleapis.com/v1/documents:analyzeSentiment",
                params={"key": api_key},
                json={
                    "document": {
                        "type": "PLAIN_TEXT",
                        "language": "en",
                        "content": transcript,
                    },
                    "encodingType": "UTF8",
                },
                timeout=25,
            )
            response.raise_for_status()
            payload = response.json()
            document_sentiment = payload.get("documentSentiment") or {}
            score = document_sentiment.get("score")
            if isinstance(score, (int, float)):
                return round(max(-1.0, min(1.0, float(score))), 3)
        except Exception as exc:
            logger.warning("Google Natural Language sentiment fallback engaged: %s", exc)

    return _heuristic_sentiment_score(transcript)


def _build_scenario_assignment_summaries(
    db: Session,
    scenario_id: str,
    mappings: Optional[list[BatchScenarioMapping]] = None,
    *,
    include_empty_batches: bool = False,
) -> list[CallSimulationScenarioAssignmentSummary]:
    active_mappings = mappings
    if active_mappings is None:
        active_mappings = (
            db.query(BatchScenarioMapping)
            .filter(
                BatchScenarioMapping.scenario_id == scenario_id,
                BatchScenarioMapping.is_active == True,
            )
            .order_by(BatchScenarioMapping.assigned_at.desc())
            .all()
        )

    if not active_mappings:
        return []

    batch_ids = [mapping.batch_id for mapping in active_mappings]
    batches = {
        batch.id: batch
        for batch in db.query(Batch).filter(Batch.id.in_(batch_ids)).all()
    }
    assignments = (
        db.query(CallSimulationAssignment)
        .filter(
            CallSimulationAssignment.scenario_id == scenario_id,
            CallSimulationAssignment.batch_id.in_(batch_ids),
            CallSimulationAssignment.is_active == True,
        )
        .all()
    )
    assigned_trainees_by_batch: dict[str, set[str]] = defaultdict(set)
    for assignment in assignments:
        if assignment.batch_id and assignment.trainee_id:
            assigned_trainees_by_batch[assignment.batch_id].add(assignment.trainee_id)

    sessions = (
        db.query(SimSession)
        .filter(
            SimSession.scenario_id == scenario_id,
            SimSession.batch_id.in_(batch_ids),
            SimSession.status.in_(["completed", "failed"]),
        )
        .all()
    )
    sessions_by_batch: dict[str, list[SimSession]] = defaultdict(list)
    for session in sessions:
        if session.batch_id:
            sessions_by_batch[session.batch_id].append(session)

    summaries: list[CallSimulationScenarioAssignmentSummary] = []
    for mapping in active_mappings:
        batch = batches.get(mapping.batch_id)
        if not batch:
            continue

        trainee_count = len(assigned_trainees_by_batch.get(batch.id, set()))
        if trainee_count == 0 and not include_empty_batches:
            continue

        batch_sessions = sessions_by_batch.get(batch.id, [])
        completed_sessions = len(batch_sessions)
        passed_sessions = sum(1 for session in batch_sessions if session.pass_fail)
        latest_completed_at = max(
            (
                session.completed_at or session.created_at
                for session in batch_sessions
                if session.completed_at or session.created_at
            ),
            default=None,
        )
        summaries.append(
            CallSimulationScenarioAssignmentSummary(
                batch_id=batch.id,
                batch_name=batch.name,
                wave_number=batch.wave_number,
                assigned_at=mapping.assigned_at,
                trainee_count=trainee_count,
                completed_sessions=completed_sessions,
                passed_sessions=passed_sessions,
                average_score=round(
                    sum(float(session.weighted_score or 0.0) for session in batch_sessions) / completed_sessions,
                    1,
                )
                if completed_sessions
                else 0.0,
                pass_rate=round((passed_sessions / completed_sessions) * 100.0, 1)
                if completed_sessions
                else 0.0,
                latest_completed_at=latest_completed_at,
            )
        )

    return summaries


def _aggregate_assignment_summaries(
    summaries: list[CallSimulationScenarioAssignmentSummary],
) -> dict[str, Any]:
    completed_sessions = sum(summary.completed_sessions for summary in summaries)
    passed_sessions = sum(summary.passed_sessions for summary in summaries)
    latest_completed_at = max(
        (summary.latest_completed_at for summary in summaries if summary.latest_completed_at),
        default=None,
    )
    return {
        "member_count": sum(summary.trainee_count for summary in summaries),
        "completed_sessions": completed_sessions,
        "passed_sessions": passed_sessions,
        "average_score": round(
            sum(summary.average_score * summary.completed_sessions for summary in summaries)
            / completed_sessions,
            1,
        )
        if completed_sessions
        else 0.0,
        "pass_rate": round((passed_sessions / completed_sessions) * 100.0, 1)
        if completed_sessions
        else 0.0,
        "latest_completed_at": latest_completed_at,
    }


def _resolve_call_simulation_assignment_trainer_id(
    db: Session,
    *,
    mapping: Optional[BatchScenarioMapping] = None,
    scenario: Optional[Scenario] = None,
    batch: Optional[Batch] = None,
) -> Optional[str]:
    candidate_ids = [
        mapping.assigned_by if mapping else None,
        scenario.created_by if scenario else None,
        batch.created_by if batch else None,
    ]
    for candidate_id in candidate_ids:
        if candidate_id:
            return candidate_id

    fallback_trainer = (
        db.query(User)
        .filter(
            User.role.in_([UserRole.ADMIN, UserRole.TRAINER]),
            User.is_active == True,
        )
        .order_by(User.created_at.asc())
        .first()
    )
    return fallback_trainer.id if fallback_trainer else None


def _upsert_call_simulation_assignment(
    *,
    assignment: Optional[CallSimulationAssignment],
    scenario_id: str,
    trainee_id: str,
    trainer_id: str,
    batch_id: Optional[str],
    assigned_at: Optional[datetime],
    max_attempts: Optional[int] = None,
) -> tuple[CallSimulationAssignment, bool]:
    created = assignment is None
    resolved_max_attempts = _coerce_positive_int(
        max_attempts,
        fallback=_coerce_positive_int(DEFAULT_MAX_ATTEMPTS, fallback=3),
    )
    if assignment is None:
        assignment = CallSimulationAssignment(
            id=str(uuid.uuid4()),
            scenario_id=scenario_id,
            trainee_id=trainee_id,
            assigned_by=trainer_id,
            batch_id=batch_id,
            max_attempts=resolved_max_attempts,
            assigned_at=assigned_at or datetime.utcnow(),
            is_active=True,
        )
        return assignment, True

    changed = False
    next_assigned_at = assigned_at or assignment.assigned_at or datetime.utcnow()
    if assignment.assigned_by != trainer_id:
        assignment.assigned_by = trainer_id
        changed = True
    if assignment.batch_id != batch_id:
        assignment.batch_id = batch_id
        changed = True
    if int(assignment.max_attempts or 0) != resolved_max_attempts:
        assignment.max_attempts = resolved_max_attempts
        changed = True
    if assignment.assigned_at != next_assigned_at:
        assignment.assigned_at = next_assigned_at
        changed = True
    if not assignment.is_active:
        assignment.is_active = True
        changed = True

    return assignment, changed or created


def _get_active_call_simulation_assignment(
    db: Session,
    *,
    trainee_id: str,
    scenario_id: str,
) -> Optional[CallSimulationAssignment]:
    return (
        db.query(CallSimulationAssignment)
        .filter(
            CallSimulationAssignment.trainee_id == trainee_id,
            CallSimulationAssignment.scenario_id == scenario_id,
            CallSimulationAssignment.is_active == True,
        )
        .order_by(CallSimulationAssignment.assigned_at.desc(), CallSimulationAssignment.updated_at.desc())
        .first()
    )


def _sync_call_simulation_assignments_for_scenario(
    db: Session,
    scenario_id: str,
) -> bool:
    scenario = db.query(Scenario).filter(Scenario.id == scenario_id).first()
    if not scenario:
        return False

    existing_assignments = (
        db.query(CallSimulationAssignment)
        .filter(CallSimulationAssignment.scenario_id == scenario_id)
        .all()
    )
    assignment_lookup = {
        assignment.trainee_id: assignment for assignment in existing_assignments
    }

    mappings = (
        db.query(BatchScenarioMapping)
        .filter(
            BatchScenarioMapping.scenario_id == scenario_id,
            BatchScenarioMapping.is_active == True,
        )
        .order_by(BatchScenarioMapping.assigned_at.desc())
        .all()
    )
    batches = {
        batch.id: batch
        for batch in db.query(Batch)
        .filter(Batch.id.in_([mapping.batch_id for mapping in mappings] or ["__none__"]))
        .all()
    }
    did_change = False

    active_mapping_ids = {mapping.batch_id for mapping in mappings if mapping.batch_id}
    valid_trainee_ids_by_batch: dict[str, set[str]] = defaultdict(set)
    for batch_id, batch in batches.items():
        valid_trainee_ids_by_batch[batch_id] = {
            trainee.id
            for trainee in batch.users
            if trainee.role == UserRole.TRAINEE and trainee.is_active
        }

    for assignment in assignment_lookup.values():
        is_valid = bool(scenario.is_published)
        if assignment.batch_id:
            is_valid = (
                is_valid
                and assignment.batch_id in active_mapping_ids
                and assignment.trainee_id in valid_trainee_ids_by_batch.get(assignment.batch_id, set())
            )
        else:
            trainee = db.query(User).filter(User.id == assignment.trainee_id).first()
            is_valid = is_valid and bool(trainee and trainee.role == UserRole.TRAINEE and trainee.is_active)

        if assignment.is_active != is_valid:
            assignment.is_active = is_valid
            did_change = True

    return did_change


def _deactivate_scenario_variations(
    db: Session,
    *,
    scenario_id: str,
) -> list[ScenarioVariation]:
    """Retire active variations without breaking historical sim-session links."""
    variations = (
        db.query(ScenarioVariation)
        .filter(ScenarioVariation.scenario_id == scenario_id)
        .all()
    )
    for variation in variations:
        variation.is_active = False
    return variations


def _sync_call_simulation_assignments_for_trainee(
    db: Session,
    trainee: User,
) -> bool:
    existing_assignments = (
        db.query(CallSimulationAssignment)
        .filter(CallSimulationAssignment.trainee_id == trainee.id)
        .all()
    )
    assignment_lookup = {
        (assignment.scenario_id, assignment.batch_id): assignment
        for assignment in existing_assignments
        if assignment.scenario_id and assignment.batch_id
    }

    batch_lookup = {batch.id: batch for batch in trainee.batches if batch.id}
    mappings = (
        db.query(BatchScenarioMapping)
        .join(Scenario, Scenario.id == BatchScenarioMapping.scenario_id)
        .filter(
            BatchScenarioMapping.batch_id.in_(list(batch_lookup.keys())),
            BatchScenarioMapping.is_active == True,
            Scenario.is_published == True,
        )
        .order_by(BatchScenarioMapping.assigned_at.desc())
        .all()
    )
    scenario_lookup = {
        scenario.id: scenario
        for scenario in db.query(Scenario)
        .filter(Scenario.id.in_([mapping.scenario_id for mapping in mappings] or ["__none__"]))
        .all()
    }

    latest_mapping_by_scenario: dict[str, BatchScenarioMapping] = {}
    for mapping in mappings:
        if mapping.scenario_id not in latest_mapping_by_scenario:
            latest_mapping_by_scenario[mapping.scenario_id] = mapping

    did_change = False
    valid_mapping_pairs = {
        (mapping.scenario_id, mapping.batch_id)
        for mapping in latest_mapping_by_scenario.values()
    }

    for mapping in latest_mapping_by_scenario.values():
        scenario = scenario_lookup.get(mapping.scenario_id)
        if not scenario or not scenario.is_published:
            continue

        batch = batch_lookup.get(mapping.batch_id)
        if not batch:
            continue

        trainer_id = _resolve_call_simulation_assignment_trainer_id(
            db,
            mapping=mapping,
            scenario=scenario,
            batch=batch,
        )
        resolved_max_attempts = _resolve_call_assignment_max_attempts(
            None,
            scenario=scenario,
            fallback=DEFAULT_MAX_ATTEMPTS,
        )
        assignment = assignment_lookup.get((scenario.id, mapping.batch_id))
        assignment, changed = _upsert_call_simulation_assignment(
            assignment=assignment,
            scenario_id=scenario.id,
            trainee_id=trainee.id,
            trainer_id=trainer_id or trainee.id,
            batch_id=mapping.batch_id,
            assigned_at=mapping.assigned_at or datetime.utcnow(),
            max_attempts=resolved_max_attempts,
        )
        if assignment not in existing_assignments:
            db.add(assignment)
            did_change = True
        elif changed:
            did_change = True

    for assignment in existing_assignments:
        scenario = scenario_lookup.get(assignment.scenario_id) or db.query(Scenario).filter(Scenario.id == assignment.scenario_id).first()
        is_valid = bool(
            trainee.is_active
            and scenario
            and scenario.is_published
            and assignment.batch_id
            and assignment.batch_id in batch_lookup
            and (assignment.scenario_id, assignment.batch_id) in valid_mapping_pairs
        )
        if assignment.is_active != is_valid:
            assignment.is_active = is_valid
            did_change = True

    return did_change


def _sync_sim_floor_assignments_for_scenario(db: Session, scenario_id: str) -> bool:
    """Backward-compatible alias for older Call Simulation references."""
    return _sync_call_simulation_assignments_for_scenario(db, scenario_id)


def _sync_sim_floor_assignments_for_trainee(db: Session, trainee: User) -> bool:
    """Backward-compatible alias for older Call Simulation references."""
    return _sync_call_simulation_assignments_for_trainee(db, trainee)


def _get_latest_sim_session_coaching_logs(
    db: Session,
    session_ids: list[str],
) -> dict[str, CoachingLog]:
    if not session_ids:
        return {}

    logs = (
        db.query(CoachingLog)
        .filter(CoachingLog.sim_session_id.in_(session_ids))
        .order_by(CoachingLog.created_at.desc(), CoachingLog.updated_at.desc())
        .all()
    )
    latest_logs: dict[str, CoachingLog] = {}
    for log in logs:
        if log.sim_session_id and log.sim_session_id not in latest_logs:
            latest_logs[log.sim_session_id] = log
    return latest_logs


def normalize_trainer_verdict_status(value: Optional[str]) -> Optional[str]:
    normalized = (value or "").strip().lower().replace("_", "-")
    aliases = {
        "pending": "pending",
        "in-progress": "pending",
        "inprogress": "pending",
        "competent": "competent",
        "not-competent": "retake",
        "notcompetent": "retake",
        "not-yet-competent": "retake",
        "notyetcompetent": "retake",
        "retake-required": "retake",
        "retakerequired": "retake",
        "retake": "retake",
        "needs-retake": "retake",
        "needsretake": "retake",
    }
    return aliases.get(normalized)


def _upsert_sim_session_coaching_log(
    db: Session,
    *,
    session: SimSession,
    trainer_id: str,
    notes: Optional[str],
    verdict_status: str,
) -> Optional[CoachingLog]:
    normalized_verdict = normalize_trainer_verdict_status(verdict_status) or "pending"
    normalized_notes = (notes or "").strip()
    requested_status = "sent" if normalized_verdict in {"competent", "retake"} else "draft"
    existing_logs = (
        db.query(CoachingLog)
        .filter(CoachingLog.sim_session_id == session.id)
        .order_by(CoachingLog.updated_at.desc(), CoachingLog.created_at.desc())
        .all()
    )
    if normalized_verdict == "pending" and not normalized_notes:
        for existing_log in existing_logs:
            db.delete(existing_log)
        return None

    log = existing_logs[0] if existing_logs else None
    if not log:
        log = CoachingLog(
            coaching_id=generate_coaching_id(db),
            trainer_id=trainer_id,
            trainee_id=session.trainee_id,
            sim_session_id=session.id,
            source_type="call_simulation_session",
        )
        db.add(log)
    else:
        for duplicate_log in existing_logs[1:]:
            db.delete(duplicate_log)

    log.source_type = "call_simulation_session"
    log.trainer_id = trainer_id
    log.trainee_id = session.trainee_id
    log.sim_session_id = session.id
    log.practice_session_id = None
    log.batch_name = session.batch.name if session.batch else None
    log.lob = session.scenario.lob if session.scenario else None
    log.coaching_minutes = log.coaching_minutes or 15
    log.trainer_remarks = normalized_notes or None
    log.status = requested_status
    log.competency_status = normalize_competency_status(
        "not_competent" if normalized_verdict == "retake" else normalized_verdict
    )
    log.updated_at = datetime.utcnow()
    if requested_status != "acknowledged":
        log.acknowledged_at = None
    return log


def _summarize_sim_session_coaching(
    latest_logs: dict[str, CoachingLog],
) -> dict[str, int]:
    logs = list(latest_logs.values())
    return {
        "total_logs": len(logs),
        "pending_acknowledgement": sum(1 for log in logs if log.status == "sent"),
        "acknowledged": sum(1 for log in logs if log.status == "acknowledged"),
        "draft_logs": sum(1 for log in logs if log.status == "draft"),
        "competent": sum(
            1
            for log in logs
            if normalize_competency_status(log.competency_status) == "competent"
        ),
        "not_competent": sum(
            1
            for log in logs
            if normalize_competency_status(log.competency_status) == "not_competent"
        ),
    }


def _serialize_sim_session_response(
    db: Session,
    session: SimSession,
) -> dict[str, Any]:
    coaching_log = _get_latest_sim_session_coaching_logs(db, [session.id]).get(session.id)
    feedback_report = _get_supabase_call_simulation_feedback_reports([session.id]).get(session.id)
    payload = SimSessionResponse.model_validate(session).model_dump(mode="json")
    payload["feedback_report"] = feedback_report
    payload["coaching_id"] = coaching_log.coaching_id if coaching_log else None
    payload["coaching_status"] = coaching_log.status if coaching_log else None
    payload["coaching_acknowledged_at"] = (
        coaching_log.acknowledged_at.isoformat()
        if coaching_log and coaching_log.acknowledged_at
        else None
    )
    return payload


def _collect_session_audio_urls(
    session: SimSession,
    response_records: Optional[list[SessionResponseRecord]] = None,
) -> list[str]:
    urls: list[str] = []

    def add_url(candidate: Any) -> None:
        normalized = str(candidate or "").strip()
        if normalized and normalized not in urls:
            urls.append(normalized)

    add_url(session.audio_url)

    for entry in _session_turn_logs(session):
        if isinstance(entry, dict):
            add_url(entry.get("audio_url"))

    for entry in _session_transcript_log(session):
        if isinstance(entry, dict):
            add_url(entry.get("audio_url"))

    for record in response_records or []:
        add_url(record.audio_url)

    return urls


def _get_supabase_call_simulation_feedback_reports(
    session_ids: list[str],
) -> dict[str, dict[str, Any]]:
    normalized_session_ids = [
        session_id
        for session_id in {str(value).strip() for value in session_ids if str(value).strip()}
        if session_id
    ]
    if not normalized_session_ids:
        return {}

    supabase = get_supabase_client()
    if not supabase.is_available:
        return {}

    query_sources = (
        ("call_simulation_scores", "feedback_report"),
        ("call_simulation_ai_evaluations", "evaluation_payload"),
    )
    last_error: Optional[Exception] = None

    for relation_name, report_field in query_sources:
        try:
            result = (
                supabase.table(relation_name)
                .select(f"session_id, {report_field}")
                .in_("session_id", normalized_session_ids)
                .execute()
            )
        except Exception as exc:
            last_error = exc
            continue

        rows = result.data if isinstance(getattr(result, "data", None), list) else []
        payload: dict[str, dict[str, Any]] = {}
        for row in rows:
            if not isinstance(row, dict):
                continue
            session_id = str(row.get("session_id") or "").strip()
            feedback_report = row.get(report_field)
            if session_id and isinstance(feedback_report, dict) and feedback_report:
                payload[session_id] = feedback_report
        if payload:
            return payload

    if last_error is not None:
        logger.warning("Unable to load Call Simulation feedback reports from Supabase: %s", last_error)
    return {}


def _get_owned_scenario_for_audio_management(
    db: Session,
    current_user: User,
    scenario_id: str,
) -> Scenario:
    scenario = _get_accessible_scenario(db, current_user, scenario_id)
    if current_user.role != UserRole.ADMIN and scenario.created_by != current_user.id:
        raise HTTPException(
            status_code=403,
            detail="You can only manage audio for Call Simulation scenarios that you created.",
        )
    return scenario


def _is_local_media_public_url(public_url: Optional[str]) -> bool:
    normalized_url = _normalize_optional_url(public_url)
    if not normalized_url:
        return False
    if normalized_url.startswith("/media/"):
        return True
    return (urlparse(normalized_url).path or "").startswith("/media/")


def _validate_optional_call_simulation_storage_url(public_url: Any, *, label: str) -> Optional[str]:
    normalized_url = _normalize_optional_url(public_url)
    if not normalized_url:
        return None
    if not _is_supabase_storage_public_url(normalized_url):
        raise HTTPException(
            status_code=400,
            detail=f"{label} must be uploaded to Supabase Storage. Public, embedded, and local media URLs are not allowed.",
        )
    return normalized_url


@router.get("/tts/voices")
async def list_call_simulation_tts_voices(
    authorization: Optional[str] = Header(None),
    db: Session = Depends(get_db),
):
    current_user = await auth_utils.get_current_user(authorization, db)
    _require_trainer(current_user)
    default_voice = kitten_voice()
    return {
        "available": kitten_tts_installed(),
        "default": default_voice,
        "voices": [
            {"name": name, "description": description, "is_default": name == default_voice}
            for name, description in KITTEN_VOICES.items()
        ],
    }


@router.get("/tts/voices/{voice}/sample")
async def get_call_simulation_tts_voice_sample(
    voice: str,
    authorization: Optional[str] = Header(None),
    db: Session = Depends(get_db),
):
    current_user = await auth_utils.get_current_user(authorization, db)
    _require_trainer(current_user)
    if not is_kitten_voice(voice):
        raise HTTPException(status_code=404, detail="Unknown voice")
    try:
        audio_bytes = await asyncio.to_thread(kitten_voice_sample, voice)
    except Exception as exc:
        logger.warning("Voice sample failed for %s: %s", voice, exc)
        raise HTTPException(status_code=503, detail="Voice samples are unavailable on this server.") from exc
    return Response(content=audio_bytes, media_type="audio/wav", headers={"Cache-Control": "private, max-age=86400"})


@router.post("/scenarios/{scenario_id}/speech")
async def generate_call_simulation_scenario_speech(
    scenario_id: str,
    payload: dict[str, Any] = Body(default_factory=dict),
    authorization: Optional[str] = Header(None),
    db: Session = Depends(get_db),
):
    current_user = await auth_utils.get_current_user(authorization, db)
    _require_trainer(current_user)
    scenario = _get_owned_scenario_for_audio_management(db, current_user, scenario_id)

    require_supabase = bool(payload.get("require_supabase", True))
    regenerate_all = bool(payload.get("regenerate_all", False))
    retry_failed_only = bool(payload.get("retry_failed_only", False))
    max_attempts = max(1, min(int(payload.get("max_attempts") or 3), 5))
    requested_voice = str(payload.get("voice") or "").strip()
    voice_override = requested_voice if is_kitten_voice(requested_voice) else None
    if require_supabase:
        _require_supabase_storage(
            "Scenario speech generation requires Supabase Storage so trainees can play the generated audio."
        )

    _require_server_side_tts(
        "Server-side TTS is unavailable. Configure GOOGLE_API_KEY or GEMINI_API_KEY, OPENAI_API_KEY, or AZURE_SPEECH_KEY/AZURE_SPEECH_REGION for deployed speech generation."
    )

    ordered_steps = sorted(
        list(getattr(scenario, "flow_steps", []) or []),
        key=lambda step: (int(step.step_number or 0), step.created_at or datetime.utcnow()),
    )
    if not ordered_steps:
        raise HTTPException(
            status_code=400,
            detail="This scenario has no persisted dialogue steps. Save the scenario before generating speech.",
        )

    items: list[dict[str, Any]] = []
    for step in ordered_steps:
        metadata = _normalize_json_object(getattr(step, "step_metadata", None))
        current_status = str(metadata.get("speech_status") or "").strip().lower()
        existing_audio_url = _resolve_call_simulation_step_audio_url(step)

        if retry_failed_only and current_status != "failed" and _is_stored_call_simulation_audio_public_url(existing_audio_url):
            items.append(
                {
                    "step_number": int(step.step_number or 0),
                    "script_turn_id": step.id,
                    "actor": (step.speaker_role or "member").strip().lower(),
                    "speaker_label": step.speaker_label,
                    "text": _resolve_call_simulation_step_speech_text(step),
                    "status": "reused",
                    "audio_url": existing_audio_url,
                    "attempts": 0,
                }
            )
            continue

        try:
            item = await _generate_call_simulation_step_speech_asset(
                db,
                scenario=scenario,
                step=step,
                trainer_id=str(current_user.id),
                replace_existing=regenerate_all or retry_failed_only,
                max_attempts=max_attempts,
                voice_override=voice_override,
            )
        except Exception as exc:
            logger.warning(
                "Unable to generate Call Simulation speech for scenario=%s step=%s: %s",
                scenario.id,
                getattr(step, "step_number", None),
                exc,
            )
            metadata = _normalize_json_object(getattr(step, "step_metadata", None))
            metadata["speech_status"] = "failed"
            metadata["speech_error"] = str(exc)
            metadata["speech_failed_at"] = datetime.utcnow().isoformat()
            step.step_metadata = metadata
            db.add(step)
            db.commit()
            item = {
                "step_number": int(getattr(step, "step_number", None) or 0),
                "script_turn_id": getattr(step, "id", None),
                "actor": (getattr(step, "speaker_role", None) or "member").strip().lower(),
                "speaker_label": getattr(step, "speaker_label", None),
                "text": _resolve_call_simulation_step_speech_text(step),
                "status": "failed",
                "error": str(exc) or "Speech generation failed for this dialogue.",
                "attempts": max_attempts,
            }
        items.append(item)

    generated_count = sum(1 for item in items if item.get("status") == "generated")
    reused_count = sum(1 for item in items if item.get("status") == "reused")
    skipped_count = sum(1 for item in items if item.get("status") == "skipped")
    failed_count = sum(1 for item in items if item.get("status") == "failed")
    required_items = [item for item in items if item.get("status") != "skipped"]
    speech_ready = bool(required_items) and failed_count == 0 and all(
        _is_stored_call_simulation_audio_public_url(item.get("audio_url"))
        for item in required_items
    )

    scenario_config = _normalize_json_object(getattr(scenario, "call_simulation_config", None))
    scenario.call_simulation_config = {
        **scenario_config,
        "speech_ready": speech_ready,
        "speech_generated_at": datetime.utcnow().isoformat(),
        "speech_summary": {
            "total": len(required_items),
            "generated": generated_count,
            "reused": reused_count,
            "skipped": skipped_count,
            "failed": failed_count,
        },
    }
    scenario.updated_at = datetime.utcnow()
    db.add(scenario)

    _log_call_simulation_audio_action(
        db,
        user=current_user,
        action_type="generate_scenario_speech",
        scenario_id=scenario.id,
        status_value="failed" if failed_count else "success",
        error_detail=f"{failed_count} dialogue item(s) failed." if failed_count else None,
        metadata={
            "total": len(required_items),
            "generated": generated_count,
            "reused": reused_count,
            "skipped": skipped_count,
            "failed": failed_count,
            "speech_ready": speech_ready,
        },
    )
    db.commit()

    return {
        "scenario_id": scenario.id,
        "speech_ready": speech_ready,
        "total": len(required_items),
        "generated": generated_count,
        "reused": reused_count,
        "skipped": skipped_count,
        "failed": failed_count,
        "items": items,
    }


def _collect_scenario_audio_bindings(
    scenario: Scenario,
    *,
    use_shared_ringer_audio: bool,
    use_shared_hold_audio: bool,
) -> list[dict[str, Any]]:
    bindings: list[dict[str, Any]] = []
    if not use_shared_ringer_audio and _normalize_optional_url(scenario.ringer_audio_url):
        bindings.append(
            {
                "asset_kind": "scenario-ringer",
                "step_number": None,
                "public_url": scenario.ringer_audio_url,
            }
        )
    if not use_shared_hold_audio and _normalize_optional_url(scenario.hold_audio_url):
        bindings.append(
            {
                "asset_kind": "scenario-hold",
                "step_number": None,
                "public_url": scenario.hold_audio_url,
            }
        )

    for step in list(getattr(scenario, "flow_steps", []) or []):
        if (step.speaker_role or "").strip().lower() != "member":
            continue
        if not _normalize_optional_url(step.prompt_audio):
            continue
        bindings.append(
            {
                "asset_kind": "member-step",
                "step_number": int(step.step_number or 0) or None,
                "public_url": step.prompt_audio,
            }
        )

    return bindings


def _get_latest_active_batch_mapping_for_scenario(
    db: Session,
    scenario_id: str,
) -> Optional[BatchScenarioMapping]:
    return (
        db.query(BatchScenarioMapping)
        .filter(
            BatchScenarioMapping.scenario_id == scenario_id,
            BatchScenarioMapping.is_active == True,
        )
        .order_by(BatchScenarioMapping.assigned_at.desc())
        .first()
    )


def _sync_call_simulation_scenario_mirror_or_raise(
    db: Session,
    *,
    scenario: Scenario,
    trainer_id: str,
    batch_id: Optional[str] = None,
    detail: str,
) -> None:
    try:
        supabase = _require_supabase_storage(detail)
        resolved_batch_id = batch_id
        if not resolved_batch_id:
            latest_mapping = _get_latest_active_batch_mapping_for_scenario(db, scenario.id)
            resolved_batch_id = latest_mapping.batch_id if latest_mapping else None

        _sync_call_simulation_scenario_to_supabase_from_db(
            supabase,
            db=db,
            scenario=scenario,
            trainer_id=trainer_id,
            batch_id=resolved_batch_id,
        )
    except HTTPException:
        raise
    except Exception as exc:
        logger.error(
            "Call Simulation Supabase mirror sync failed for scenario %s: %s",
            getattr(scenario, "id", None),
            exc,
            exc_info=True,
        )
        raise HTTPException(
            status_code=500,
            detail=f"{detail.rstrip('.')} Details: {exc}",
        ) from exc


def _delete_call_simulation_scenario_mirror_or_raise(
    db: Session,
    *,
    source_scenario_id: str,
    detail: str,
) -> None:
    try:
        supabase = _require_supabase_storage(detail)
        _delete_supabase_scenario_mirror(
            db,
            supabase,
            source_scenario_id=source_scenario_id,
        )
    except HTTPException:
        raise
    except Exception as exc:
        logger.error(
            "Call Simulation Supabase mirror cleanup failed for scenario %s: %s",
            source_scenario_id,
            exc,
            exc_info=True,
        )
        raise HTTPException(
            status_code=500,
            detail=f"{detail.rstrip('.')} Details: {exc}",
        ) from exc


def _get_trainer_call_audio_settings(current_user: User) -> dict[str, Any]:
    ui_preferences = _normalize_json_object(getattr(current_user, "ui_preferences", None))
    settings = _normalize_json_object(ui_preferences.get(CALL_SIMULATION_AUDIO_SETTINGS_KEY))
    return {
        "ringer_audio_url": _normalize_optional_url(settings.get("ringer_audio_url")),
        "hold_audio_url": _normalize_optional_url(settings.get("hold_audio_url")),
        "ringer_audio_source": _normalize_optional_url(settings.get("ringer_audio_source")),
        "hold_audio_source": _normalize_optional_url(settings.get("hold_audio_source")),
        "updated_at": _normalize_optional_url(settings.get("updated_at")),
    }


def _serialize_trainer_call_audio_settings(current_user: User) -> CallSimulationAudioSettingsResponse:
    return CallSimulationAudioSettingsResponse(**_get_trainer_call_audio_settings(current_user))


def _coerce_call_simulation_bool(value: Any, *, fallback: bool = True) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        normalized = value.strip().lower()
        if normalized in {"1", "true", "yes", "on"}:
            return True
        if normalized in {"0", "false", "no", "off"}:
            return False
    return fallback


def _resolve_scenario_audio_urls(
    *,
    call_simulation_config: Optional[dict[str, Any]],
    trainer_audio_settings: dict[str, Any],
    current_ringer_audio_url: Any = None,
    current_hold_audio_url: Any = None,
    incoming_ringer_audio_url: Any = _UNSET,
    incoming_hold_audio_url: Any = _UNSET,
) -> tuple[Optional[str], Optional[str]]:
    resolved_config = _normalize_json_object(call_simulation_config)
    use_shared_ringer_audio = _coerce_call_simulation_bool(
        resolved_config.get("use_shared_ringer_audio"),
        fallback=True,
    )
    use_shared_hold_audio = _coerce_call_simulation_bool(
        resolved_config.get("use_shared_hold_audio"),
        fallback=True,
    )

    trainer_ringer_audio_url = _normalize_optional_url(trainer_audio_settings.get("ringer_audio_url"))
    trainer_hold_audio_url = _normalize_optional_url(trainer_audio_settings.get("hold_audio_url"))

    ringer_candidate = current_ringer_audio_url if incoming_ringer_audio_url is _UNSET else incoming_ringer_audio_url
    hold_candidate = current_hold_audio_url if incoming_hold_audio_url is _UNSET else incoming_hold_audio_url
    resolved_ringer_audio_url = trainer_ringer_audio_url if use_shared_ringer_audio else _normalize_optional_url(ringer_candidate)
    resolved_hold_audio_url = trainer_hold_audio_url if use_shared_hold_audio else _normalize_optional_url(hold_candidate)

    return (
        _validate_optional_call_simulation_storage_url(
            resolved_ringer_audio_url,
            label="Ringer audio",
        ),
        _validate_optional_call_simulation_storage_url(
            resolved_hold_audio_url,
            label="Hold audio",
        ),
    )


def _persist_trainer_call_audio_settings(
    db: Session,
    current_user: User,
    *,
    ringer_audio_url: Any = _UNSET,
    hold_audio_url: Any = _UNSET,
    ringer_audio_source: Any = _UNSET,
    hold_audio_source: Any = _UNSET,
) -> CallSimulationAudioSettingsResponse:
    # Copy so SQLAlchemy sees a new value; in-place edits to a plain JSON column are not saved.
    ui_preferences = dict(_normalize_json_object(getattr(current_user, "ui_preferences", None)))
    existing_settings = _normalize_json_object(ui_preferences.get(CALL_SIMULATION_AUDIO_SETTINGS_KEY))

    settings = {
        "ringer_audio_url": _normalize_optional_url(existing_settings.get("ringer_audio_url")),
        "hold_audio_url": _normalize_optional_url(existing_settings.get("hold_audio_url")),
        "ringer_audio_source": _normalize_optional_url(existing_settings.get("ringer_audio_source")),
        "hold_audio_source": _normalize_optional_url(existing_settings.get("hold_audio_source")),
        "updated_at": _normalize_optional_url(existing_settings.get("updated_at")),
    }
    previous_settings = dict(settings)
    scenario_updates: dict[str, Optional[str]] = {}
    impacted_scenarios: list[Scenario] = []

    if ringer_audio_url is not _UNSET:
        next_url = _validate_optional_call_simulation_storage_url(
            ringer_audio_url,
            label="Shared ringer audio",
        )
        settings["ringer_audio_url"] = next_url
        settings["ringer_audio_source"] = None if next_url is None else _normalize_optional_url(ringer_audio_source) or "manual"
        scenario_updates["ringer_audio_url"] = next_url

    if hold_audio_url is not _UNSET:
        next_url = _validate_optional_call_simulation_storage_url(
            hold_audio_url,
            label="Shared hold audio",
        )
        settings["hold_audio_url"] = next_url
        settings["hold_audio_source"] = None if next_url is None else _normalize_optional_url(hold_audio_source) or "manual"
        scenario_updates["hold_audio_url"] = next_url

    settings["updated_at"] = datetime.utcnow().isoformat()
    ui_preferences[CALL_SIMULATION_AUDIO_SETTINGS_KEY] = settings
    current_user.ui_preferences = ui_preferences
    db.add(current_user)

    if scenario_updates:
        trainer_scenarios = (
            db.query(Scenario)
            .filter(Scenario.created_by == current_user.id)
            .all()
        )
        for scenario in trainer_scenarios:
            scenario_config = _resolve_call_simulation_config(scenario)
            scenario_changed = False
            if (
                "ringer_audio_url" in scenario_updates
                and _coerce_call_simulation_bool(
                    scenario_config.get("use_shared_ringer_audio"),
                    fallback=True,
                )
            ):
                scenario.ringer_audio_url = settings["ringer_audio_url"]
                scenario_changed = True
            if (
                "hold_audio_url" in scenario_updates
                and _coerce_call_simulation_bool(
                    scenario_config.get("use_shared_hold_audio"),
                    fallback=True,
                )
            ):
                scenario.hold_audio_url = settings["hold_audio_url"]
                scenario_changed = True
            if scenario_changed:
                impacted_scenarios.append(scenario)

    db.flush()
    for scenario in impacted_scenarios:
        _sync_call_simulation_scenario_mirror_or_raise(
            db,
            scenario=scenario,
            trainer_id=str(scenario.created_by or current_user.id),
            detail="Supabase sync is required before saving Call Simulation audio settings.",
        )

    for asset_kind in ("ringer", "hold"):
        current_url = settings.get(f"{asset_kind}_audio_url")
        current_source = settings.get(f"{asset_kind}_audio_source")
        previous_url = previous_settings.get(f"{asset_kind}_audio_url")

        if current_url:
            existing_record = _find_active_call_simulation_audio_asset(
                db,
                trainer_id=current_user.id,
                public_url=current_url,
                asset_kinds=[asset_kind],
            )
            if existing_record is None:
                source_type = "manual_url"
                if current_source == "upload":
                    source_type = "upload"
                elif current_source == "generated_tts":
                    source_type = "generated_tts"
                _create_call_simulation_audio_asset_record(
                    db,
                    trainer_id=current_user.id,
                    scenario_id=None,
                    script_turn_id=None,
                    step_number=None,
                    asset_kind=asset_kind,
                    source_type=source_type,
                    public_url=current_url,
                    file_name=None,
                    file_type=None,
                    asset_metadata={"scope": "shared"},
                )

        if previous_url and previous_url != current_url:
            stale_records = (
                db.query(CallSimulationAudioAsset)
                .filter(
                    CallSimulationAudioAsset.trainer_id == current_user.id,
                    CallSimulationAudioAsset.public_url == previous_url,
                    CallSimulationAudioAsset.asset_kind == asset_kind,
                    CallSimulationAudioAsset.is_active == True,
                    CallSimulationAudioAsset.scenario_id.is_(None),
                )
                .all()
            )
            for stale_record in stale_records:
                _deactivate_call_simulation_audio_asset_record(
                    db,
                    asset=stale_record,
                    delete_storage=False,
                )

    db.commit()
    db.refresh(current_user)

    supabase = get_supabase_client()
    if supabase.is_available:
        for asset_kind in ("ringer", "hold"):
            previous_url = previous_settings.get(f"{asset_kind}_audio_url")
            previous_source = previous_settings.get(f"{asset_kind}_audio_source")
            current_url = settings.get(f"{asset_kind}_audio_url")
            if previous_source in {"upload", "generated_tts"} and previous_url and previous_url != current_url:
                supabase.delete_by_public_url(previous_url)

    return _serialize_trainer_call_audio_settings(current_user)


def _resolve_call_scenario_max_attempts(
    scenario: Optional[Scenario],
    fallback: int = DEFAULT_MAX_ATTEMPTS,
) -> int:
    resolved_fallback = _coerce_positive_int(fallback, fallback=DEFAULT_MAX_ATTEMPTS)
    config = _resolve_call_simulation_config(scenario)
    for candidate in (
        config.get("max_attempts"),
        config.get("attempt_limit"),
        config.get("retake_limit"),
    ):
        try:
            resolved = int(candidate)
        except (TypeError, ValueError):
            continue
        if resolved >= 1:
            return resolved
    return resolved_fallback


def _resolve_call_assignment_max_attempts(
    assignment: Optional[CallSimulationAssignment],
    *,
    scenario: Optional[Scenario],
    fallback: int = DEFAULT_MAX_ATTEMPTS,
) -> int:
    scenario_fallback = _resolve_call_scenario_max_attempts(scenario, fallback=fallback)
    return _coerce_positive_int(
        assignment.max_attempts if assignment else None,
        fallback=scenario_fallback,
    )


def _apply_call_scenario_passing_score(
    evaluation: dict[str, Any],
    *,
    scenario: Optional[Scenario],
    kpi_config: BatchKPIConfig,
) -> float:
    passing_score = _resolve_call_scenario_passing_score(
        scenario,
        float(kpi_config.passing_score or DEFAULT_PASSING_SCORE),
    )
    evaluation["passing_score"] = passing_score
    evaluation["pass_fail"] = float(evaluation.get("weighted_score") or 0.0) >= passing_score
    return passing_score


def _serialize_flow_step(step: ScenarioFlow) -> CallSimulationScenarioStepResponse:
    actor = (step.speaker_role or "").strip().lower()
    if not actor:
        actor = "csr" if step.step_type == "agent_response" else "member"

    script = (
        step.expected_response
        if actor == "csr"
        else step.prompt_text
    ) or ""

    return CallSimulationScenarioStepResponse(
        id=step.id,
        step_number=int(step.step_number or 0),
        actor=actor,
        speaker_label=step.speaker_label,
        script=script,
        expected_keywords=list(step.expected_keywords_for_step or []),
        audio_url=_resolve_call_simulation_step_audio_url(step),
        response_time_limit=step.response_time_limit,
        is_closing=bool(step.is_closing),
        metadata=_normalize_json_object(step.step_metadata),
    )


def _build_scenario_steps(
    scenario: Scenario,
    *,
    variations: Optional[list[ScenarioVariation]] = None,
) -> list[CallSimulationScenarioStepResponse]:
    ordered_flow_steps = sorted(
        list(getattr(scenario, "flow_steps", []) or []),
        key=lambda step: (step.step_number or 0, step.created_at or datetime.utcnow()),
    )
    if ordered_flow_steps:
        return [_serialize_flow_step(step) for step in ordered_flow_steps]

    active_variations = variations or [
        variation for variation in getattr(scenario, "variations", []) or []
        if variation.is_active
    ]
    fallback_steps: list[CallSimulationScenarioStepResponse] = []
    if scenario.opening_prompt:
        fallback_steps.append(
            CallSimulationScenarioStepResponse(
                step_number=1,
                actor="member",
                speaker_label="Member",
                script=scenario.opening_prompt,
                expected_keywords=[],
                audio_url=scenario.opening_prompt_audio,
                metadata={},
            )
        )
    if active_variations:
        fallback_steps.append(
            CallSimulationScenarioStepResponse(
                step_number=len(fallback_steps) + 1,
                actor="csr",
                speaker_label="CSR",
                script=active_variations[0].script,
                expected_keywords=list(scenario.expected_keywords or []),
                metadata={},
            )
        )
    elif scenario.opening_prompt:
        fallback_steps.append(
            CallSimulationScenarioStepResponse(
                step_number=len(fallback_steps) + 1,
                actor="csr",
                speaker_label="CSR",
                script=scenario.opening_prompt,
                expected_keywords=list(scenario.expected_keywords or []),
                metadata={},
            )
        )
    return fallback_steps


def _count_scenario_groups(
    steps: list[CallSimulationScenarioStepResponse],
) -> int:
    if not steps:
        return 0

    scenario_groups: set[str] = set()
    for step in steps:
        metadata = _normalize_json_object(getattr(step, "metadata", None))
        for key in ("scenario_group", "script_flow_step_id", "scenario", "scenario_label", "member_context"):
            value = metadata.get(key)
            if isinstance(value, str) and value.strip():
                scenario_groups.add(value.strip())
                break

    if scenario_groups:
        return len(scenario_groups)

    csr_turn_count = len([step for step in steps if step.actor == "csr"])
    if csr_turn_count:
        return csr_turn_count

    return max(1, len(steps))


def _resolve_initial_csr_step_number(
    steps: list[CallSimulationScenarioStepResponse],
) -> int:
    """Start fresh trainee sessions on the first CSR turn, not a member prompt row."""
    for step in steps:
        if str(step.actor or "").strip().lower() == "csr":
            return int(step.step_number or 1)
    return int(steps[0].step_number or 1) if steps else 1


def _resolve_session_current_step_for_response(
    session: SimSession,
    steps: list[CallSimulationScenarioStepResponse],
) -> int:
    """Normalize the start step for fresh or legacy sessions before the trainee UI loads."""
    current_step = int(session.current_step or 1)
    if not steps:
        return current_step

    if current_step < 1:
        return _resolve_initial_csr_step_number(steps)

    step_lookup = {int(step.step_number or 0): step for step in steps}
    current_step_entry = step_lookup.get(current_step)
    if current_step_entry is None:
        return _resolve_initial_csr_step_number(steps)

    has_saved_turns = bool(_session_turn_logs(session))
    if not has_saved_turns and str(current_step_entry.actor or "").strip().lower() != "csr":
        return _resolve_initial_csr_step_number(steps)

    return current_step


def _resolve_next_pending_csr_step_number(
    session: SimSession,
    steps: list[CallSimulationScenarioStepResponse],
) -> Optional[int]:
    """Return the next CSR step that is still waiting for an accepted submission."""
    ordered_csr_steps = [
        step
        for step in sorted(steps, key=lambda item: int(item.step_number or 0))
        if _is_csr_actor(step.actor)
    ]
    if not ordered_csr_steps:
        return None

    latest_turn_by_step: dict[int, dict[str, Any]] = {}
    for item in _session_turn_logs(session):
        if not _is_csr_actor(str(item.get("actor") or "")):
            continue
        step_number = int(item.get("step_number") or 0)
        if step_number <= 0:
            continue
        existing_entry = latest_turn_by_step.get(step_number)
        if existing_entry is None or int(item.get("turn_attempt_number") or 0) >= int(
            existing_entry.get("turn_attempt_number") or 0
        ):
            latest_turn_by_step[step_number] = item

    for step in ordered_csr_steps:
        latest_turn = latest_turn_by_step.get(int(step.step_number or 0))
        if latest_turn is None:
            return int(step.step_number or 0)
        if not bool(latest_turn.get("accepted_for_progress")):
            return int(step.step_number or 0)

    return None


def _build_session_start_response(
    db: Session,
    *,
    session: SimSession,
    scenario: Scenario,
    batch_id: Optional[str],
    variation: Optional[ScenarioVariation] = None,
    kpi_config: Optional[BatchKPIConfig] = None,
) -> SimSessionStartResponse:
    effective_batch_id = batch_id or session.batch_id
    effective_kpi = kpi_config or _get_effective_kpi_config(db, effective_batch_id)
    effective_call_simulation_config = _resolve_call_simulation_config_for_batch(
        db,
        scenario,
        batch_id=effective_batch_id,
    )
    passing_score = _resolve_call_scenario_passing_score(
        scenario,
        float(effective_kpi.passing_score or DEFAULT_PASSING_SCORE),
    )
    steps = _build_scenario_steps(scenario)

    return SimSessionStartResponse(
        session_id=session.id,
        assignment_id=session.assignment_id,
        assigned_by_id=session.assigned_by_id,
        attempt_number=int(session.attempt_number or 1),
        max_attempts=int(session.max_attempts or 1),
        scenario_title=scenario.title,
        scenario_description=scenario.description,
        concept=scenario.concept,
        opening_prompt=scenario.opening_prompt,
        current_step=_resolve_session_current_step_for_response(session, steps),
        variation=ScenarioVariationResponse.model_validate(variation) if variation else None,
        kpi_config=BatchKPIConfigResponse.model_validate(effective_kpi),
        passing_score=passing_score,
        member_profile=_normalize_json_object(scenario.member_profile),
        cxone_metadata=_normalize_json_object(scenario.cxone_metadata),
        call_simulation_config=effective_call_simulation_config,
        ringer_audio_url=scenario.ringer_audio_url,
        hold_audio_url=scenario.hold_audio_url,
        steps=steps,
    )


def _serialize_scenario(
    db: Session,
    scenario: Scenario,
    *,
    batch: Optional[Batch] = None,
    mapping: Optional[BatchScenarioMapping] = None,
    variations: Optional[list[ScenarioVariation]] = None,
    highlighted_batch_id: Optional[str] = None,
) -> CallSimulationScenarioResponse:
    active_variations = variations
    if active_variations is None:
        active_variations = [variation for variation in scenario.variations if variation.is_active]
    steps = _build_scenario_steps(scenario, variations=active_variations)

    assignment_summaries = _build_scenario_assignment_summaries(
        db,
        scenario.id,
        include_empty_batches=bool(highlighted_batch_id or batch),
    )
    aggregate_summary = _aggregate_assignment_summaries(assignment_summaries)
    highlighted_summary = None
    if highlighted_batch_id:
        highlighted_summary = next(
            (
                summary
                for summary in assignment_summaries
                if summary.batch_id == highlighted_batch_id
            ),
            None,
        )
    if highlighted_summary is None and batch:
        highlighted_summary = next(
            (
                summary
                for summary in assignment_summaries
                if summary.batch_id == batch.id
            ),
            None,
        )

    summary_source = highlighted_summary
    if summary_source is None and assignment_summaries:
        summary_source = assignment_summaries[0]

    resolved_batch_id = None
    if summary_source is not None:
        resolved_batch_id = summary_source.batch_id
    elif highlighted_batch_id:
        resolved_batch_id = highlighted_batch_id
    elif batch is not None:
        resolved_batch_id = batch.id
    elif mapping is not None:
        resolved_batch_id = mapping.batch_id

    effective_call_simulation_config = _resolve_call_simulation_config_for_batch(
        db,
        scenario,
        batch_id=resolved_batch_id,
    )

    return CallSimulationScenarioResponse(
        id=scenario.id,
        title=scenario.title,
        description=scenario.description,
        concept=scenario.concept,
        opening_prompt=scenario.opening_prompt,
        difficulty=scenario.difficulty,
        purpose=scenario.purpose,
        expected_keywords=list(scenario.expected_keywords or []),
        estimated_duration=scenario.estimated_duration,
        member_profile=_normalize_json_object(scenario.member_profile),
        cxone_metadata=_normalize_json_object(scenario.cxone_metadata),
        call_simulation_config=effective_call_simulation_config,
        ringer_audio_url=scenario.ringer_audio_url,
        hold_audio_url=scenario.hold_audio_url,
        batch_id=(summary_source.batch_id if summary_source else batch.id if batch else None),
        batch_name=(summary_source.batch_name if summary_source else batch.name if batch else None),
        assigned_at=(summary_source.assigned_at if summary_source else mapping.assigned_at if mapping else None),
        is_published=bool(scenario.is_published),
        is_draft=bool(scenario.is_draft),
        variations_count=len(active_variations),
        variations=[
            ScenarioVariationResponse.model_validate(variation)
            for variation in active_variations
        ],
        steps_count=len(steps),
        steps=steps,
        assigned_batches=assignment_summaries,
        member_count=summary_source.trainee_count if summary_source else aggregate_summary["member_count"],
        completed_sessions=summary_source.completed_sessions if summary_source else aggregate_summary["completed_sessions"],
        passed_sessions=summary_source.passed_sessions if summary_source else aggregate_summary["passed_sessions"],
        average_score=summary_source.average_score if summary_source else aggregate_summary["average_score"],
        pass_rate=summary_source.pass_rate if summary_source else aggregate_summary["pass_rate"],
        latest_completed_at=(
            summary_source.latest_completed_at if summary_source else aggregate_summary["latest_completed_at"]
        ),
        created_at=scenario.created_at,
        updated_at=scenario.updated_at,
    )


def _get_trainer_batch_ids(db: Session, current_user: User) -> list[str]:
    if current_user.role == UserRole.ADMIN:
        return [batch_id for (batch_id,) in db.query(Batch.id).all()]
    return [
        batch_id
        for (batch_id,) in db.query(Batch.id)
        .filter(Batch.created_by == current_user.id)
        .all()
    ]


def _get_accessible_batch(db: Session, current_user: User, batch_id: str) -> Batch:
    query = db.query(Batch).filter(Batch.id == batch_id)
    if current_user.role != UserRole.ADMIN:
        query = query.filter(Batch.created_by == current_user.id)
    batch = query.first()
    if not batch:
        raise HTTPException(status_code=404, detail="Batch not found")
    return batch


def _get_accessible_scenario(db: Session, current_user: User, scenario_id: str) -> Scenario:
    scenario = db.query(Scenario).filter(Scenario.id == scenario_id).first()
    if not scenario:
        raise HTTPException(status_code=404, detail="Scenario not found")

    if current_user.role == UserRole.ADMIN:
        return scenario

    trainer_batch_ids = _get_trainer_batch_ids(db, current_user)
    has_batch_mapping = (
        db.query(BatchScenarioMapping)
        .filter(
            BatchScenarioMapping.scenario_id == scenario_id,
            BatchScenarioMapping.batch_id.in_(trainer_batch_ids or ["__none__"]),
        )
        .first()
        is not None
    )
    if scenario.created_by != current_user.id and not has_batch_mapping:
        raise HTTPException(status_code=403, detail="Access denied")

    return scenario


def _get_accessible_session(db: Session, current_user: User, session_id: str) -> SimSession:
    session = db.query(SimSession).filter(SimSession.id == session_id).first()
    if not session:
        raise HTTPException(status_code=404, detail="Session not found")

    if current_user.role == UserRole.TRAINEE:
        if session.trainee_id != current_user.id:
            raise HTTPException(status_code=403, detail="Access denied")

        assignment = _get_active_call_simulation_assignment(
            db,
            trainee_id=current_user.id,
            scenario_id=session.scenario_id,
        )
        if not assignment:
            raise HTTPException(
                status_code=403,
                detail="This Call Simulation is no longer assigned to your trainee workspace.",
            )

        trainee_batch_ids = {batch.id for batch in current_user.batches if batch.id}
        if assignment.batch_id and assignment.batch_id not in trainee_batch_ids:
            raise HTTPException(
                status_code=403,
                detail="The assigned batch for this Call Simulation is no longer active for your trainee profile.",
            )
        if assignment.batch_id and session.batch_id and assignment.batch_id != session.batch_id:
            raise HTTPException(
                status_code=403,
                detail="This session no longer matches the active batch assignment for the Call Simulation.",
            )

    if current_user.role in [UserRole.TRAINER, UserRole.ADMIN]:
        if current_user.role == UserRole.ADMIN:
            return session

        trainer_batch_ids = set(_get_trainer_batch_ids(db, current_user))
        if session.batch_id not in trainer_batch_ids:
            raise HTTPException(status_code=403, detail="Access denied")

    return session


def _apply_evaluation_to_session(
    *,
    session: SimSession,
    transcript: str,
    audio_url: Optional[str],
    audio_duration_seconds: int,
    evaluation: dict[str, Any],
    ai_feedback: str,
    completed_at: Optional[datetime] = None,
) -> None:
    session.audio_url = audio_url
    session.audio_duration_seconds = audio_duration_seconds
    session.transcript = transcript
    session.transcript_confidence = evaluation.get("transcript_confidence")
    session.completed_at = completed_at or datetime.utcnow()
    session.status = "completed" if evaluation.get("pass_fail") else "failed"
    session.speech_to_text_accuracy = evaluation.get("speech_to_text_accuracy")
    session.aht_target = evaluation.get("aht_target")
    session.aht_actual = evaluation.get("aht_actual")
    session.rate_of_speech = evaluation.get("rate_of_speech")
    session.dead_air_seconds = evaluation.get("dead_air_seconds")
    session.empathy_statements_count = evaluation.get("empathy_count", 0)
    session.probing_questions_count = evaluation.get("probing_count", 0)
    session.grammar_score = evaluation.get("grammar_score")
    session.pronunciation_score = evaluation.get("pronunciation_score")
    session.pacing_score = evaluation.get("pacing_score")
    session.sentiment_score = evaluation.get("sentiment_score")
    session.keyword_compliance = _normalize_json_object(evaluation.get("keyword_compliance"))
    session.forbidden_words_count = len(evaluation.get("forbidden_matches") or [])
    session.forbidden_words_detected = evaluation.get("forbidden_matches") or []
    session.forbidden_word_penalty_applied = evaluation.get("forbidden_penalty", 0.0)
    session.weighted_score = evaluation.get("weighted_score")
    session.pass_fail = bool(evaluation.get("pass_fail"))
    session.ai_feedback = ai_feedback


def _session_outcome_label(session: SimSession) -> str:
    if bool(session.pass_fail):
        return "Passed / Completed"
    return "Failed / For Retake"


def _sync_call_simulation_certificate(
    db: Session,
    *,
    session: SimSession,
    scenario: Optional[Scenario],
    issuer_id: Optional[str] = None,
) -> None:
    passing_score = _resolve_call_scenario_passing_score(
        scenario,
        AUTO_CERTIFICATE_PASSING_SCORE,
    )
    weighted_score = float(session.weighted_score or 0.0)
    verdict_status = normalize_trainer_verdict_status(session.trainer_verdict_status) or "pending"
    should_issue = (
        verdict_status == "competent"
        or (
            weighted_score >= passing_score
            and verdict_status != "retake"
        )
    )

    existing_certificate = (
        db.query(CertificateRecord)
        .filter(
            CertificateRecord.source_type == "call_simulation_session",
            CertificateRecord.source_id == session.id,
        )
        .first()
    )

    if not should_issue:
        session.certificate_id = None
        if existing_certificate:
            db.delete(existing_certificate)
        return

    resolved_issuer_id = (
        issuer_id
        or session.trainer_evaluated_by
        or (scenario.created_by if scenario else None)
        or session.trainee_id
    )
    certificate, _ = award_certificate(
        db,
        trainee_id=session.trainee_id,
        issuer_id=resolved_issuer_id,
        source_type="call_simulation_session",
        source_id=session.id,
        achievement_title=scenario.title if scenario else "Call Simulation Scenario",
        achievement_type="completion",
        remarks=session.ai_feedback,
        score=weighted_score,
        issued_at=session.completed_at or datetime.utcnow(),
    )
    session.certificate_id = certificate.id


async def _replace_scenario_steps(
    db: Session,
    *,
    scenario: Scenario,
    steps: list[Any],
) -> list[ScenarioFlow]:
    existing_steps = (
        db.query(ScenarioFlow)
        .filter(ScenarioFlow.scenario_id == scenario.id)
        .all()
    )
    for step in existing_steps:
        db.delete(step)
    db.flush()

    # Generate multi-speaker conversation audio if available
    conversation_audio_url = None
    if gemini_tts_engine.is_available():
        try:
            # Build conversation script
            conversation_parts = []
            speaker_configs = []
            
            for step in sorted(steps, key=lambda item: item.step_number):
                actor = (step.actor or "").strip().lower()
                speaker_label = (step.speaker_label or ("CSR" if actor == "csr" else "Member")).strip()
                script = step.script.strip()
                if script:
                    conversation_parts.append(f"{speaker_label}: {script}")
                    
                    # Add speaker config if not already added
                    if not any(config['speaker'] == speaker_label for config in speaker_configs):
                        speaker_configs.append({
                            'speaker': speaker_label,
                            'voice_name': "Kore" if actor == "csr" else "Puck"
                        })
            
            if conversation_parts:
                conversation_text = "\n".join(conversation_parts)
                prompt = f"TTS the following conversation:\n{conversation_text}"
                
                audio_bytes = gemini_tts_engine.synthesize(
                    prompt,
                    multi_speaker_config=speaker_configs
                )
                if audio_bytes:
                    get_tts_service().save_audio_locally(
                        audio_bytes,
                        scenario_id=scenario.id,
                        step_number=0,
                        asset_kind="conversation-audio",
                    )
                    supabase_client = get_supabase_client()
                    conversation_audio_url = supabase_client.upload_call_simulation_asset(
                        file_data=audio_bytes,
                        trainer_id=scenario.created_by,
                        asset_kind="conversation-audio",
                        filename=f"{scenario.id}_conversation.wav",
                        scenario_id=scenario.id,
                        content_type="audio/wav"
                    )
        except Exception as exc:
            logger.warning("Failed to generate multi-speaker conversation audio: %s", exc)

    created_steps: list[ScenarioFlow] = []
    for index, step in enumerate(sorted(steps, key=lambda item: item.step_number), start=1):
        actor = (step.actor or "").strip().lower()
        speaker_label = (step.speaker_label or ("CSR" if actor == "csr" else "Member")).strip()
        keywords = _normalize_keyword_list(getattr(step, "expected_keywords", []) or [])
        metadata = _normalize_json_object(getattr(step, "metadata", None))
        
        # Use conversation audio for member steps, individual TTS as fallback
        step_audio_url = getattr(step, "audio_url", None)
        if not step_audio_url and step.script.strip():
            if actor != "csr" and conversation_audio_url:
                # For member steps, use the conversation audio
                step_audio_url = conversation_audio_url
            else:
                if get_tts_service().is_available():
                    try:
                        tts_result = await text_to_speech_for_persistence(
                            step.script.strip(),
                            voice_name="Kore" if actor == "csr" else "Puck",
                            speaking_style="professionally" if actor == "csr" else "casually",
                        )
                        upload_bytes = _coerce_audio_bytes(tts_result.get("audio_bytes"))
                        if upload_bytes is None and isinstance(tts_result.get("audio_base64"), str) and tts_result.get("audio_base64").strip():
                            try:
                                upload_bytes = b64decode(tts_result.get("audio_base64"))
                            except Exception:
                                upload_bytes = None

                        if upload_bytes:
                            get_tts_service().save_audio_locally(
                                upload_bytes,
                                scenario_id=scenario.id,
                                step_number=index,
                                asset_kind="step-prompt",
                            )
                            supabase_client = get_supabase_client()
                            step_audio_url = supabase_client.upload_call_simulation_asset(
                                file_data=upload_bytes,
                                trainer_id=scenario.created_by,
                                asset_kind="step-prompts",
                                filename=f"{scenario.id}_step_{index}.wav",
                                scenario_id=scenario.id,
                                content_type=str(tts_result.get("audio_content_type") or "audio/wav").strip() or "audio/wav",
                            )
                    except Exception as exc:
                        logger.warning("Failed to generate TTS for step %d: %s", index, exc)
                else:
                    logger.info(
                        "Skipping persisted TTS generation for step %d because no server-side TTS provider is available.",
                        index,
                    )
        
        created = ScenarioFlow(
            id=str(uuid.uuid4()),
            scenario_id=scenario.id,
            step_number=index,
            step_type="agent_response" if actor == "csr" else "customer_prompt",
            prompt_text=step.script.strip() if actor != "csr" else None,
            prompt_audio=step_audio_url,
            expected_response=step.script.strip() if actor == "csr" else None,
            expected_keywords_for_step=keywords,
            speaker_role=actor or ("csr" if step.step_number % 2 == 0 else "member"),
            speaker_label=speaker_label,
            is_closing=bool(getattr(step, "is_closing", False)),
            response_time_limit=getattr(step, "response_time_limit", None),
            step_metadata=metadata,
        )
        db.add(created)
        created_steps.append(created)
    db.flush()
    return created_steps


def _session_transcript_log(session: SimSession) -> list[dict[str, Any]]:
    return list(session.transcript_log or []) if isinstance(session.transcript_log, list) else []


def _count_turn_attempts_for_step(turn_logs: list[dict[str, Any]], step_number: int) -> int:
    target_step = int(step_number or 0)
    if target_step <= 0:
        return 0

    count = 0
    for item in turn_logs:
        if int(item.get("step_number") or 0) != target_step:
            continue
        count += 1
    return count


def _session_member_speech_log(session: SimSession) -> list[dict[str, Any]]:
    """Extract member speech logs for Phase 2 audio reconstruction."""
    return list(session.member_speech_log or []) if isinstance(session.member_speech_log, list) else []


def _extract_member_speech_from_events(db: Session, session_id: str) -> list[dict[str, Any]]:
    """Extract member speech events from call simulation events for Phase 2 audio reconstruction."""
    try:
        events = (
            db.query(CallSimulationEvent)
            .filter(
                CallSimulationEvent.session_id == session_id,
                CallSimulationEvent.event_type == "member_speech_played",
            )
            .order_by(CallSimulationEvent.created_at)
            .all()
        )
        
        member_speeches = []
        for event in events:
            metadata = event.metadata_json or {}
            member_speeches.append({
                "step_number": event.step_number or metadata.get("step_number"),
                "audio_url": metadata.get("audio_url"),
                "script_preview": metadata.get("script_preview"),
                "event_id": event.id,
                "created_at": event.created_at.isoformat() if event.created_at else None,
            })
        return member_speeches
    except Exception as e:
        logging.warning(f"Failed to extract member speech events for session {session_id}: {e}")
        return []


def _resolve_report_period(
    *,
    month: Optional[int],
    year: Optional[int],
) -> tuple[Optional[datetime], Optional[datetime], str]:
    active_year = year or datetime.utcnow().year

    if month:
        from calendar import monthrange

        _, last_day = monthrange(active_year, month)
        return (
            datetime(active_year, month, 1),
            datetime(active_year, month, last_day, 23, 59, 59),
            datetime(active_year, month, 1).strftime("%B %Y"),
        )

    if year:
        return (
            datetime(active_year, 1, 1),
            datetime(active_year, 12, 31, 23, 59, 59),
            f"All Months {active_year}",
        )

    return None, None, "All Time"


# Route groups split into their own modules; importing them registers their routes on `router`.
from . import call_simulation_scenario_routes  # noqa: E402,F401
from . import call_simulation_setup_routes  # noqa: E402,F401
from . import call_simulation_session_routes  # noqa: E402,F401
from . import call_simulation_reporting_routes  # noqa: E402,F401
