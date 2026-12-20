"""Deepgram pre-recorded speech-to-text, shared by both transcription services.

Used only when DEEPGRAM_API_KEY is set. Plain HTTPS via `requests`, no SDK.
"""

from __future__ import annotations

import os
from typing import Any

import requests

from ..config_validation import normalize_env_value

DEEPGRAM_LISTEN_URL = "https://api.deepgram.com/v1/listen"
DEFAULT_DEEPGRAM_MODEL = "nova-3"
DEEPGRAM_TIMEOUT_SECONDS = 60


def deepgram_api_key() -> str:
    return normalize_env_value(os.getenv("DEEPGRAM_API_KEY"))


def is_deepgram_configured() -> bool:
    return bool(deepgram_api_key())


def transcribe_with_deepgram(
    audio_bytes: bytes,
    *,
    mime_type: str,
    language: str = "en",
) -> dict[str, Any]:
    """No keyterm prompting: biasing toward expected keywords would inflate keyword scores.

    Return {"transcript", "confidence", "words": [{"word", "start", "end"}], "duration", "model"}.

    Raises RuntimeError when unconfigured, requests.HTTPError on an API error.
    """
    api_key = deepgram_api_key()
    if not api_key:
        raise RuntimeError("Deepgram transcription is not configured")
    model = normalize_env_value(os.getenv("DEEPGRAM_MODEL")) or DEFAULT_DEEPGRAM_MODEL
    params: list[tuple[str, str]] = [
        ("model", model),
        ("language", language or "en"),
        ("smart_format", "true"),
        ("filler_words", "true"),  # keep "um"/"uh": the scorers count disfluencies
    ]

    response = requests.post(
        DEEPGRAM_LISTEN_URL,
        params=params,
        headers={"Authorization": f"Token {api_key}", "Content-Type": mime_type or "application/octet-stream"},
        data=audio_bytes,
        timeout=DEEPGRAM_TIMEOUT_SECONDS,
    )
    response.raise_for_status()
    payload = response.json()

    channels = (payload.get("results") or {}).get("channels") or [{}]
    alternative = (channels[0].get("alternatives") or [{}])[0]
    words = [
        {"word": word.get("word") or "", "start": word.get("start"), "end": word.get("end")}  # bare word, like Whisper
        for word in alternative.get("words") or []
    ]
    return {
        "transcript": " ".join((alternative.get("transcript") or "").split()),
        "confidence": float(alternative.get("confidence") or 0.0),
        "words": words,
        "duration": (payload.get("metadata") or {}).get("duration"),
        "model": model,
    }
