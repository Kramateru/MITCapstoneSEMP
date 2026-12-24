"""Call simulation step audio: speech synthesis, storage uploads and audio asset records.

Moved out of routes/call_simulation_routes.py, which re-exports these names.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import os
import re
import uuid
from backend.models import CallSimulationAudioAsset, Scenario, ScenarioFlow
from backend.schemas import CallSimulationAudioAssetResponse, CallSimulationScenarioStepResponse
from backend.services.kitten_tts import is_kitten_voice, kitten_voice
from backend.services.tts_service import get_tts_service, text_to_speech_for_persistence
from backend.supabase_client import get_supabase_client
import requests
from base64 import b64decode
from datetime import datetime
from fastapi import HTTPException, UploadFile
from sqlalchemy.orm import Session
from typing import Any, Optional
from urllib.parse import unquote, urlparse
from .common import _normalize_json_object, _normalize_optional_url, _normalize_uuid_candidate

logger = logging.getLogger(__name__)


CALL_SIMULATION_AUDIO_MAX_BYTES = 50 * 1024 * 1024


CALL_SIMULATION_ALLOWED_AUDIO_EXTENSIONS = {
    ".mp3": "audio/mpeg",
    ".wav": "audio/wav",
    ".ogg": "audio/ogg",
    ".m4a": "audio/mp4",
}


CALL_SIMULATION_AUDIO_MIME_ALIASES = {
    "audio/mpeg": "audio/mpeg",
    "audio/mp3": "audio/mpeg",
    "audio/wav": "audio/wav",
    "audio/x-wav": "audio/wav",
    "audio/wave": "audio/wav",
    "audio/ogg": "audio/ogg",
    "audio/vorbis": "audio/ogg",
    "audio/mp4": "audio/mp4",
    "audio/x-m4a": "audio/mp4",
    "audio/m4a": "audio/mp4",
    "audio/aac": "audio/mp4",
}


def _coerce_audio_bytes(payload: Any) -> Optional[bytes]:
    if payload is None:
        return None
    if isinstance(payload, bytes):
        return payload
    if isinstance(payload, bytearray):
        return bytes(payload)
    if isinstance(payload, memoryview):
        return payload.tobytes()
    if hasattr(payload, "tobytes"):
        try:
            return payload.tobytes()
        except Exception:
            return None
    if isinstance(payload, str) and payload.strip():
        text_payload = payload.strip()
        if text_payload.startswith("data:"):
            try:
                _, base64_part = text_payload.split(",", 1)
                return b64decode(base64_part)
            except Exception:
                pass
        try:
            return b64decode(text_payload)
        except Exception:
            return None
    return None


def _resolve_call_simulation_step_audio_url(step: Any) -> Optional[str]:
    if step is None:
        return None
    metadata = _normalize_json_object(getattr(step, "step_metadata", None) or getattr(step, "metadata", None))
    return _normalize_optional_url(
        getattr(step, "prompt_audio", None)
        or getattr(step, "audio_url", None)
        or metadata.get("member_audio_url")
        or metadata.get("audio_url")
    )


def _normalize_call_simulation_audio_content_type(content_type: Optional[str]) -> Optional[str]:
    normalized = str(content_type or "").split(";", 1)[0].strip().lower()
    if not normalized:
        return None
    return CALL_SIMULATION_AUDIO_MIME_ALIASES.get(normalized)


def _infer_call_simulation_audio_content_type_from_name(filename: Optional[str]) -> Optional[str]:
    extension = os.path.splitext(os.path.basename(filename or ""))[1].lower()
    return CALL_SIMULATION_ALLOWED_AUDIO_EXTENSIONS.get(extension)


def _sanitize_call_simulation_audio_stem(value: Optional[str], *, fallback: str) -> str:
    normalized = re.sub(r"[^a-z0-9]+", "-", str(value or "").strip().lower()).strip("-")
    return normalized[:80] or fallback


def _prepare_call_simulation_audio_upload(
    *,
    file: UploadFile,
    file_bytes: bytes,
    fallback_stem: str,
) -> dict[str, Any]:
    file_size = len(file_bytes or b"")
    if file_size <= 0:
        raise HTTPException(status_code=400, detail="Uploaded audio asset is empty")
    if file_size > CALL_SIMULATION_AUDIO_MAX_BYTES:
        raise HTTPException(
            status_code=400,
            detail="Call Simulation audio must be 50 MB or smaller.",
        )

    original_name = file.filename or fallback_stem
    original_extension = os.path.splitext(os.path.basename(original_name))[1].lower()
    canonical_content_type = _normalize_call_simulation_audio_content_type(file.content_type)
    extension_from_name = CALL_SIMULATION_ALLOWED_AUDIO_EXTENSIONS.get(original_extension)

    if extension_from_name and canonical_content_type and extension_from_name != canonical_content_type:
        raise HTTPException(
            status_code=400,
            detail="Uploaded audio file type does not match its filename extension.",
        )

    resolved_content_type = canonical_content_type or extension_from_name
    if not resolved_content_type:
        raise HTTPException(
            status_code=400,
            detail="Unsupported audio format. Upload MP3, WAV, OGG, or M4A audio.",
        )

    resolved_extension = original_extension or next(
        (
            extension
            for extension, content_type in CALL_SIMULATION_ALLOWED_AUDIO_EXTENSIONS.items()
            if content_type == resolved_content_type
        ),
        ".mp3",
    )
    sanitized_stem = _sanitize_call_simulation_audio_stem(
        os.path.splitext(os.path.basename(original_name))[0],
        fallback=fallback_stem,
    )

    return {
        "content_type": resolved_content_type,
        "extension": resolved_extension,
        "file_size": file_size,
        "sanitized_stem": sanitized_stem,
    }


def _resolve_call_simulation_storage_location(public_url: Optional[str]) -> tuple[Optional[str], Optional[str]]:
    normalized_url = _normalize_optional_url(public_url)
    if not normalized_url or normalized_url.startswith("data:audio/"):
        return None, None

    parsed = urlparse(normalized_url)
    parsed_path = parsed.path or ""
    if normalized_url.startswith("/media/") or parsed_path.startswith("/media/"):
        media_path = normalized_url if normalized_url.startswith("/media/") else parsed_path
        return None, media_path.replace("\\", "/").lstrip("/")

    supabase = get_supabase_client()
    for bucket_name in (
        supabase.bucket_name,
        supabase.profile_bucket_name,
        supabase.call_simulation_bucket_name,
        supabase.call_simulation_asset_bucket_name,
        supabase.microlearning_bucket_name,
        # Older trainer uploads (ringer, hold, member steps) live in this bucket.
        "call-simulation-audio",
    ):
        marker = f"/storage/v1/object/public/{bucket_name}/"
        if marker not in parsed_path:
            continue
        relative_path = parsed_path.split(marker, 1)[1].lstrip("/")
        return bucket_name, unquote(relative_path)

    return None, None


def _is_supabase_storage_public_url(public_url: Optional[str]) -> bool:
    bucket_name, relative_path = _resolve_call_simulation_storage_location(public_url)
    return bool(bucket_name and relative_path)


def _require_supabase_storage_public_url(public_url: Optional[str], *, label: str) -> str:
    normalized_url = _normalize_optional_url(public_url)
    if not normalized_url or not _is_supabase_storage_public_url(normalized_url):
        raise HTTPException(
            status_code=400,
            detail=f"{label} must be stored in Supabase Storage.",
        )
    return normalized_url


def _is_stored_call_simulation_audio_public_url(public_url: Optional[str]) -> bool:
    normalized_url = _normalize_optional_url(public_url)
    if not normalized_url:
        return False

    if _is_supabase_storage_public_url(normalized_url):
        return True
    return False


def _bool_from_metadata(value: Any) -> Optional[bool]:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        normalized = value.strip().lower()
        if normalized in {"1", "true", "yes", "on"}:
            return True
        if normalized in {"0", "false", "no", "off"}:
            return False
    return None


def _is_call_simulation_speech_enabled_step(step: ScenarioFlow) -> bool:
    metadata = _normalize_json_object(getattr(step, "step_metadata", None))
    explicit = (
        _bool_from_metadata(metadata.get("speech_enabled"))
        if "speech_enabled" in metadata
        else _bool_from_metadata(metadata.get("generate_speech"))
    )
    if explicit is not None:
        return explicit

    actor = (getattr(step, "speaker_role", None) or "").strip().lower()
    # In the current Call Simulation product, CSR rows are trainee scoring
    # checkpoints. Member/customer/caller rows are the speech-enabled playback.
    return actor in {"member", "customer", "caller"}


def _resolve_call_simulation_step_speech_text(step: ScenarioFlow) -> str:
    actor = (getattr(step, "speaker_role", None) or "").strip().lower()
    if actor in {"csr", "agent", "trainee"}:
        return str(getattr(step, "expected_response", None) or "").strip()
    return str(getattr(step, "prompt_text", None) or "").strip()


def _resolve_call_simulation_step_voice(step: ScenarioFlow) -> tuple[str, str]:
    metadata = _normalize_json_object(getattr(step, "step_metadata", None))
    actor = (getattr(step, "speaker_role", None) or "").strip().lower()
    configured_voice = (
        str(
            metadata.get("voice_name")
            or metadata.get("tts_voice")
            or metadata.get("voice")
            or ""
        ).strip()
    )
    if configured_voice:
        return configured_voice, str(metadata.get("speaking_style") or "professional").strip() or "professional"
    if actor in {"csr", "agent", "trainee"}:
        return "Kore", "professionally"
    return "Puck", "casually"


def _stable_call_simulation_speech_filename(
    *,
    step: ScenarioFlow,
    text_value: str,
    content_extension: str,
) -> str:
    actor = (getattr(step, "speaker_role", None) or "speaker").strip().lower()
    actor_slug = re.sub(r"[^a-z0-9]+", "-", actor).strip("-") or "speaker"
    text_hash = hashlib.sha1(text_value.encode("utf-8")).hexdigest()[:12]
    step_number = int(getattr(step, "step_number", None) or 0)
    extension = re.sub(r"[^a-z0-9]+", "", str(content_extension or "wav").lower()) or "wav"
    return f"step-{step_number:02d}_{actor_slug}_{text_hash}.{extension}"


async def _synthesize_call_simulation_step_audio(
    *,
    text_value: str,
    voice_name: str,
    speaking_style: str,
    max_attempts: int = 3,
) -> dict[str, Any]:
    last_error = "Speech generation returned no audio."
    attempts = max(1, int(max_attempts or 1))
    for attempt in range(1, attempts + 1):
        try:
            result = await text_to_speech_for_persistence(
                text_value,
                voice_name=voice_name,
                speaking_style=speaking_style,
            )
            upload_bytes = _coerce_audio_bytes(result.get("audio_bytes"))
            if upload_bytes is None and isinstance(result.get("audio_base64"), str):
                upload_bytes = _coerce_audio_bytes(result.get("audio_base64"))
            if upload_bytes is None and isinstance(result.get("audio_url"), str):
                upload_bytes = _coerce_audio_bytes(result.get("audio_url"))
            if upload_bytes:
                return {
                    "audio_bytes": upload_bytes,
                    "content_type": str(result.get("audio_content_type") or "audio/wav").strip() or "audio/wav",
                    "extension": re.sub(r"[^a-z0-9]+", "", str(result.get("audio_extension") or "wav").lower()) or "wav",
                    "duration": float(result.get("duration") or 0.0),
                    "provider": str(result.get("provider") or "tts").strip() or "tts",
                    "attempts": attempt,
                }
            last_error = str(result.get("error") or last_error).strip() or last_error
        except Exception as exc:
            last_error = str(exc) or last_error

        if attempt < attempts:
            await asyncio.sleep(min(0.4 * attempt, 1.2))

    raise RuntimeError(last_error)


def _local_tts_voice_for(voice_name: Optional[str]) -> Optional[str]:
    """The Kitten voice that will speak this request, or None when a cloud provider will."""
    service = get_tts_service()
    if service.gemini_tts.is_available() or service._azure_tts_available() or service._openai_tts_available():
        return None
    return voice_name if is_kitten_voice(voice_name) else kitten_voice()


async def _find_reusable_generated_audio(
    db: Session,
    *,
    trainer_id: str,
    text_value: str,
    voice_name: Optional[str],
) -> Optional[dict[str, Any]]:
    """Bytes of audio this trainer already generated from the same text with the same local voice.

    The caller uploads them under its own path, so deleting one row's audio never breaks another row.
    """
    local_voice = _local_tts_voice_for(voice_name)
    normalized_text = (text_value or "").strip()
    if not local_voice or not normalized_text:
        return None
    provider = f"kitten_tts:{local_voice}"
    candidates = (
        db.query(CallSimulationAudioAsset)
        .filter(
            CallSimulationAudioAsset.trainer_id == trainer_id,
            CallSimulationAudioAsset.is_active == True,  # noqa: E712
            CallSimulationAudioAsset.generated_text == normalized_text,
            CallSimulationAudioAsset.provider == provider,
        )
        .order_by(CallSimulationAudioAsset.updated_at.desc())
        .limit(3)
        .all()
    )
    for asset in candidates:
        try:
            response = await asyncio.to_thread(requests.get, asset.public_url, timeout=15)
        except Exception as exc:
            logger.info("Could not fetch reusable audio %s: %s", asset.public_url, exc)
            continue
        if response.ok and len(response.content) > 64:
            return {
                "audio_bytes": response.content,
                "content_type": "audio/wav",
                "extension": "wav",
                "duration": len(response.content) / 48000,
                "provider": provider,
                "attempts": 0,
                "reused_from": asset.public_url,
            }
    return None


async def _generate_call_simulation_step_speech_asset(
    db: Session,
    *,
    scenario: Scenario,
    step: ScenarioFlow,
    trainer_id: str,
    replace_existing: bool,
    max_attempts: int = 3,
    voice_override: Optional[str] = None,
) -> dict[str, Any]:
    step_number = int(getattr(step, "step_number", None) or 0)
    actor = (getattr(step, "speaker_role", None) or "member").strip().lower() or "member"
    speaker_label = str(getattr(step, "speaker_label", None) or actor.title()).strip()
    text_value = _resolve_call_simulation_step_speech_text(step)
    existing_audio_url = _resolve_call_simulation_step_audio_url(step)

    base_item = {
        "step_number": step_number,
        "script_turn_id": getattr(step, "id", None),
        "actor": actor,
        "speaker_label": speaker_label,
        "text": text_value,
        "audio_url": existing_audio_url,
        "attempts": 0,
    }

    if not _is_call_simulation_speech_enabled_step(step):
        return {**base_item, "status": "skipped", "reason": "Step is not speech-enabled."}
    if not text_value:
        return {**base_item, "status": "failed", "error": f"{speaker_label} step {step_number} has no dialogue text."}

    audio_asset = None
    if existing_audio_url and _is_stored_call_simulation_audio_public_url(existing_audio_url) and not replace_existing:
        audio_asset = _find_active_call_simulation_audio_asset(
            db,
            trainer_id=trainer_id,
            public_url=existing_audio_url,
            asset_kinds=["member-step", "step-prompts"],
            scenario_id=scenario.id,
            step_number=step_number,
        )
    recorded_text = str(getattr(audio_asset, "generated_text", None) or "").strip()
    # Audio made from an older version of the script is stale: generate it again.
    audio_is_stale = bool(recorded_text) and recorded_text != text_value.strip()
    # So is local audio spoken in a different voice than the one now requested.
    recorded_provider = str(getattr(audio_asset, "provider", None) or "")
    if voice_override and recorded_provider.startswith("kitten_tts:") and recorded_provider != f"kitten_tts:{voice_override}":
        audio_is_stale = True
    if existing_audio_url and _is_stored_call_simulation_audio_public_url(existing_audio_url) and not replace_existing and not audio_is_stale:
        if audio_asset is None or audio_asset.asset_kind != "member-step":
            audio_asset = _create_call_simulation_audio_asset_record(
                db,
                trainer_id=trainer_id,
                scenario_id=scenario.id,
                script_turn_id=step.id,
                step_number=step_number,
                asset_kind="member-step",
                source_type="existing_url",
                public_url=existing_audio_url,
                file_name=None,
                file_type=None,
                generated_text=text_value,
                asset_metadata={"relinked_by": "scenario_speech_generation"},
            )
            db.commit()
        return {
            **base_item,
            "status": "reused",
            "audio_url": existing_audio_url,
            "audio_asset": _serialize_call_simulation_audio_asset(audio_asset).model_dump() if audio_asset else None,
        }

    voice_name, speaking_style = _resolve_call_simulation_step_voice(step)
    voice_name = voice_override or voice_name
    synthesis = await _find_reusable_generated_audio(
        db, trainer_id=trainer_id, text_value=text_value, voice_name=voice_name
    ) or await _synthesize_call_simulation_step_audio(
        text_value=text_value,
        voice_name=voice_name,
        speaking_style=speaking_style,
        max_attempts=max_attempts,
    )
    upload_bytes = synthesis["audio_bytes"]
    get_tts_service().save_audio_locally(
        upload_bytes,
        scenario_id=scenario.id,
        step_number=step_number,
        asset_kind="member-step",
    )
    filename = _stable_call_simulation_speech_filename(
        step=step,
        text_value=text_value,
        content_extension=synthesis["extension"],
    )
    uploaded_audio_url = get_supabase_client().upload_call_simulation_asset(
        file_data=upload_bytes,
        trainer_id=trainer_id,
        scenario_id=scenario.id,
        asset_kind="member-step",
        filename=filename,
        content_type=synthesis["content_type"],
        upsert=True,
    )
    if not uploaded_audio_url or not _is_supabase_storage_public_url(uploaded_audio_url):
        raise RuntimeError("Supabase Storage did not return a stored audio URL for this dialogue.")

    stale_url = existing_audio_url if existing_audio_url and existing_audio_url != uploaded_audio_url else None
    if stale_url:
        stale_asset = _find_active_call_simulation_audio_asset(
            db,
            trainer_id=trainer_id,
            public_url=stale_url,
            asset_kinds=["member-step", "step-prompts"],
            scenario_id=scenario.id,
            step_number=step_number,
        )
        if stale_asset:
            _deactivate_call_simulation_audio_asset_record(db, asset=stale_asset, delete_storage=True)

    audio_asset = _find_active_call_simulation_audio_asset(
        db,
        trainer_id=trainer_id,
        public_url=uploaded_audio_url,
        asset_kinds=["member-step"],
        scenario_id=scenario.id,
        step_number=step_number,
    )
    if audio_asset is None:
        audio_asset = _create_call_simulation_audio_asset_record(
            db,
            trainer_id=trainer_id,
            scenario_id=scenario.id,
            script_turn_id=step.id,
            step_number=step_number,
            asset_kind="member-step",
            source_type="generated_tts",
            public_url=uploaded_audio_url,
            file_name=filename,
            file_type=synthesis["content_type"],
            file_size=len(upload_bytes),
            voice_used=voice_name,
            provider=synthesis["provider"],
            generated_text=text_value,
            asset_metadata={
                "storage_mode": "supabase",
                "voice_type": voice_name,
                "language": "en-US",
                "duration": round(max(float(synthesis["duration"]), 0.0), 2),
                "scenario_speech_generation": True,
            },
        )
    else:
        audio_asset.script_turn_id = step.id
        audio_asset.step_number = step_number
        audio_asset.file_name = filename
        audio_asset.file_type = synthesis["content_type"]
        audio_asset.file_size = len(upload_bytes)
        audio_asset.voice_used = voice_name
        audio_asset.provider = synthesis["provider"]
        audio_asset.generated_text = text_value
        audio_asset.asset_metadata = {
            **_normalize_json_object(audio_asset.asset_metadata),
            "storage_mode": "supabase",
            "voice_type": voice_name,
            "language": "en-US",
            "duration": round(max(float(synthesis["duration"]), 0.0), 2),
            "scenario_speech_generation": True,
        }
        db.add(audio_asset)

    step.prompt_audio = uploaded_audio_url
    metadata = _normalize_json_object(step.step_metadata)
    metadata["member_audio_url"] = uploaded_audio_url
    metadata["speech_generated_at"] = datetime.utcnow().isoformat()
    metadata["speech_status"] = "ready"
    metadata["speech_voice"] = voice_name
    step.step_metadata = metadata
    db.add(step)
    db.commit()

    return {
        **base_item,
        "status": "generated",
        "audio_url": uploaded_audio_url,
        "attempts": synthesis["attempts"],
        "provider": synthesis["provider"],
        "voice_used": voice_name,
        "audio_asset": _serialize_call_simulation_audio_asset(audio_asset).model_dump() if audio_asset else None,
    }


def _validate_call_simulation_member_audio_assets(
    row_assets: dict[str, Any],
) -> None:
    missing_groups: list[str] = []
    invalid_groups: list[str] = []

    for group in list(row_assets.get("scenario_groups") or []):
        scenario_key = str(group.get("scenario_key") or "").strip() or "Unknown"
        member_rows = list(group.get("member_rows") or [])
        if not member_rows:
            continue

        member_audio_url = next(
            (
                _normalize_optional_url(row.get("audio_url"))
                for row in member_rows
                if _normalize_optional_url(row.get("audio_url"))
            ),
            None,
        )
        if not member_audio_url:
            missing_groups.append(scenario_key)
            continue
        if not _is_supabase_storage_public_url(member_audio_url):
            invalid_groups.append(scenario_key)

    if missing_groups:
        raise HTTPException(
            status_code=400,
            detail=(
                "Each Member AI row must have a stored audio asset before saving this Call Simulation. "
                f"Missing audio in Scenario Group{'s' if len(missing_groups) != 1 else ''}: {', '.join(missing_groups)}."
            ),
        )
    if invalid_groups:
        raise HTTPException(
            status_code=400,
            detail=(
                "Member AI audio must be stored in Supabase Storage before saving this Call Simulation. "
                f"Replace the audio in Scenario Group{'s' if len(invalid_groups) != 1 else ''}: {', '.join(invalid_groups)}."
            ),
        )


def _validate_call_simulation_launch_assets(
    scenario: Scenario,
    scenario_steps: list[CallSimulationScenarioStepResponse],
) -> None:
    _require_supabase_storage_public_url(
        scenario.ringer_audio_url,
        label="Trainer-uploaded ringer audio",
    )
    _require_supabase_storage_public_url(
        scenario.hold_audio_url,
        label="Trainer-uploaded notification audio",
    )

    missing_member_references: list[str] = []
    for step in scenario_steps:
        if str(getattr(step, "actor", "") or "").lower() != "member":
            continue
        if not str(getattr(step, "script", "") or "").strip():
            continue
        audio_url = _resolve_call_simulation_step_audio_url(step)
        if _is_stored_call_simulation_audio_public_url(audio_url):
            continue
        missing_member_references.append(f"step {int(step.step_number or 0)}")

    scenario_config = _normalize_json_object(getattr(scenario, "call_simulation_config", None))
    configured_script_flow = scenario_config.get("script_flow")
    if isinstance(configured_script_flow, list):
        for index, row in enumerate(configured_script_flow, start=1):
            normalized_row = _normalize_json_object(row)
            member_response_text = str(normalized_row.get("member_response_text") or "").strip()
            if not member_response_text:
                continue
            member_audio_url = _normalize_optional_url(normalized_row.get("member_audio_url"))
            if _is_stored_call_simulation_audio_public_url(member_audio_url):
                continue
            scenario_label = str(normalized_row.get("scenario") or "").strip() or str(index)
            reference = f"scenario {scenario_label}"
            if reference not in missing_member_references:
                missing_member_references.append(reference)

    if missing_member_references:
        raise HTTPException(
            status_code=400,
            detail=(
                "This Call Simulation is not speech-ready. Ask the trainer to generate Member AI speech "
                f"for {', '.join(missing_member_references)} before launching the trainee simulation."
            ),
        )


def _infer_call_simulation_audio_filename_from_url(
    public_url: Optional[str],
    *,
    fallback: str,
) -> str:
    normalized_url = _normalize_optional_url(public_url)
    if not normalized_url:
        return fallback
    if normalized_url.startswith("data:audio/"):
        return fallback

    parsed = urlparse(normalized_url)
    leaf = os.path.basename(parsed.path or normalized_url).strip()
    return leaf or fallback


def _serialize_call_simulation_audio_asset(
    asset: CallSimulationAudioAsset,
) -> CallSimulationAudioAssetResponse:
    return CallSimulationAudioAssetResponse.model_validate(asset)


def _create_call_simulation_audio_asset_record(
    db: Session,
    *,
    trainer_id: str,
    scenario_id: Optional[str],
    script_turn_id: Optional[str],
    step_number: Optional[int],
    asset_kind: str,
    source_type: str,
    public_url: Optional[str],
    file_name: Optional[str],
    file_type: Optional[str],
    file_size: Optional[int] = None,
    voice_used: Optional[str] = None,
    provider: Optional[str] = None,
    generated_text: Optional[str] = None,
    asset_metadata: Optional[dict[str, Any]] = None,
) -> Optional[CallSimulationAudioAsset]:
    normalized_url = _normalize_optional_url(public_url)
    if not normalized_url or normalized_url.startswith("data:audio/"):
        return None

    resolved_file_name = str(file_name or "").strip() or _infer_call_simulation_audio_filename_from_url(
        normalized_url,
        fallback=f"{asset_kind}.mp3",
    )
    resolved_file_type = str(file_type or "").strip() or _infer_call_simulation_audio_content_type_from_name(
        resolved_file_name,
    ) or "audio/mpeg"
    bucket_name, storage_path = _resolve_call_simulation_storage_location(normalized_url)

    asset = CallSimulationAudioAsset(
        id=str(uuid.uuid4()),
        trainer_id=str(trainer_id),
        scenario_id=_normalize_uuid_candidate(scenario_id),
        script_turn_id=_normalize_uuid_candidate(script_turn_id),
        step_number=int(step_number) if isinstance(step_number, int) or str(step_number or "").isdigit() else None,
        asset_kind=str(asset_kind or "").strip().lower() or "member-step",
        source_type=str(source_type or "").strip().lower() or "upload",
        file_name=resolved_file_name,
        file_type=resolved_file_type,
        file_size=int(file_size) if isinstance(file_size, int) or str(file_size or "").isdigit() else None,
        bucket_name=bucket_name,
        storage_path=storage_path,
        public_url=normalized_url,
        voice_used=str(voice_used or "").strip() or None,
        provider=str(provider or "").strip() or None,
        generated_text=str(generated_text or "").strip() or None,
        asset_metadata=_normalize_json_object(asset_metadata),
        is_active=True,
        deleted_at=None,
    )
    db.add(asset)
    db.flush()
    return asset


def _find_active_call_simulation_audio_asset(
    db: Session,
    *,
    trainer_id: str,
    public_url: Optional[str],
    asset_kinds: list[str],
    scenario_id: Optional[str] = None,
    step_number: Optional[int] = None,
) -> Optional[CallSimulationAudioAsset]:
    normalized_url = _normalize_optional_url(public_url)
    normalized_asset_kinds = [str(kind or "").strip().lower() for kind in asset_kinds if str(kind or "").strip()]
    if not normalized_url or not normalized_asset_kinds:
        return None

    candidates = (
        db.query(CallSimulationAudioAsset)
        .filter(
            CallSimulationAudioAsset.trainer_id == str(trainer_id),
            CallSimulationAudioAsset.public_url == normalized_url,
            CallSimulationAudioAsset.asset_kind.in_(normalized_asset_kinds),
            CallSimulationAudioAsset.is_active == True,
        )
        .order_by(CallSimulationAudioAsset.updated_at.desc(), CallSimulationAudioAsset.created_at.desc())
        .all()
    )
    if not candidates:
        return None

    for candidate in candidates:
        if scenario_id and candidate.scenario_id == scenario_id and (
            step_number is None or candidate.step_number == step_number
        ):
            return candidate
    for candidate in candidates:
        if candidate.scenario_id is None:
            return candidate
    return candidates[0]


def _deactivate_call_simulation_audio_asset_record(
    db: Session,
    *,
    asset: Optional[CallSimulationAudioAsset],
    delete_storage: bool,
) -> bool:
    if not asset or not asset.is_active:
        return False

    asset.is_active = False
    asset.deleted_at = datetime.utcnow()
    db.add(asset)

    if delete_storage:
        get_supabase_client().delete_by_public_url(asset.public_url)
    return True


def _sync_call_simulation_audio_assets_for_scenario(
    db: Session,
    *,
    scenario: Scenario,
    trainer_id: str,
    use_shared_ringer_audio: bool,
    use_shared_hold_audio: bool,
) -> list[CallSimulationAudioAsset]:
    linked_assets: list[CallSimulationAudioAsset] = []
    steps_by_number = {
        int(step.step_number or 0): step
        for step in list(getattr(scenario, "flow_steps", []) or [])
        if step and step.step_number is not None
    }

    target_bindings: list[dict[str, Any]] = []
    for step_number, step in steps_by_number.items():
        if (step.speaker_role or "").strip().lower() != "member":
            continue
        if not _normalize_optional_url(step.prompt_audio):
            continue
        target_bindings.append(
            {
                "allowed_asset_kinds": ["member-step"],
                "asset_kind": "member-step",
                "public_url": step.prompt_audio,
                "step_number": step_number,
                "script_turn_id": step.id,
            }
        )

    if not use_shared_ringer_audio and _normalize_optional_url(scenario.ringer_audio_url):
        target_bindings.append(
            {
                "allowed_asset_kinds": ["scenario-ringer", "ringer"],
                "asset_kind": "scenario-ringer",
                "public_url": scenario.ringer_audio_url,
                "step_number": None,
                "script_turn_id": None,
            }
        )
    if not use_shared_hold_audio and _normalize_optional_url(scenario.hold_audio_url):
        target_bindings.append(
            {
                "allowed_asset_kinds": ["scenario-hold", "hold"],
                "asset_kind": "scenario-hold",
                "public_url": scenario.hold_audio_url,
                "step_number": None,
                "script_turn_id": None,
            }
        )

    for binding in target_bindings:
        existing = _find_active_call_simulation_audio_asset(
            db,
            trainer_id=trainer_id,
            public_url=binding["public_url"],
            asset_kinds=binding["allowed_asset_kinds"],
            scenario_id=scenario.id,
            step_number=binding["step_number"],
        )
        if existing:
            existing.scenario_id = scenario.id
            existing.script_turn_id = _normalize_uuid_candidate(binding["script_turn_id"])
            existing.step_number = binding["step_number"]
            db.add(existing)
            linked_assets.append(existing)
            continue

        created = _create_call_simulation_audio_asset_record(
            db,
            trainer_id=trainer_id,
            scenario_id=scenario.id,
            script_turn_id=binding["script_turn_id"],
            step_number=binding["step_number"],
            asset_kind=binding["asset_kind"],
            source_type="manual_url",
            public_url=binding["public_url"],
            file_name=None,
            file_type=None,
            asset_metadata={"linked_from_scenario_save": True},
        )
        if created:
            linked_assets.append(created)

    return linked_assets


def _cleanup_removed_scenario_audio_assets(
    db: Session,
    *,
    trainer_id: str,
    scenario_id: str,
    previous_bindings: list[dict[str, Any]],
    current_bindings: list[dict[str, Any]],
) -> None:
    current_keys = {
        (
            str(binding.get("asset_kind") or "").strip().lower(),
            binding.get("step_number"),
            _normalize_optional_url(binding.get("public_url")),
        )
        for binding in current_bindings
        if _normalize_optional_url(binding.get("public_url"))
    }

    for binding in previous_bindings:
        public_url = _normalize_optional_url(binding.get("public_url"))
        asset_kind = str(binding.get("asset_kind") or "").strip().lower()
        step_number = binding.get("step_number")
        binding_key = (asset_kind, step_number, public_url)
        if not public_url or binding_key in current_keys:
            continue

        stale_records_query = db.query(CallSimulationAudioAsset).filter(
            CallSimulationAudioAsset.trainer_id == str(trainer_id),
            CallSimulationAudioAsset.scenario_id == str(scenario_id),
            CallSimulationAudioAsset.asset_kind == asset_kind,
            CallSimulationAudioAsset.public_url == public_url,
            CallSimulationAudioAsset.is_active == True,
        )
        if step_number is None:
            stale_records_query = stale_records_query.filter(CallSimulationAudioAsset.step_number.is_(None))
        else:
            stale_records_query = stale_records_query.filter(CallSimulationAudioAsset.step_number == int(step_number))

        stale_records = stale_records_query.all()
        if not stale_records:
            continue

        stale_record_ids = {record.id for record in stale_records}
        is_still_referenced = (
            db.query(CallSimulationAudioAsset)
            .filter(
                CallSimulationAudioAsset.trainer_id == str(trainer_id),
                CallSimulationAudioAsset.public_url == public_url,
                CallSimulationAudioAsset.is_active == True,
                ~CallSimulationAudioAsset.id.in_(stale_record_ids),
            )
            .first()
            is not None
        )
        for stale_record in stale_records:
            _deactivate_call_simulation_audio_asset_record(
                db,
                asset=stale_record,
                delete_storage=not is_still_referenced,
            )
