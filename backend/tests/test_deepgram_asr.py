"""Deepgram speech-to-text: request shape, response parsing, and fallback when it fails."""

import pytest
import requests

from backend.services import audio_transcription, deepgram_asr
from backend.services.speech_assessment import DeepgramProvider, SpeechAssessmentService

DEEPGRAM_RESPONSE = {
    "metadata": {"duration": 2.5},
    "results": {"channels": [{"alternatives": [{
        "transcript": "Thank you for calling,  um how can I help?",
        "confidence": 0.97,
        "words": [
            {"word": "thank", "punctuated_word": "Thank", "start": 0.1, "end": 0.3},
            {"word": "um", "punctuated_word": "um", "start": 1.0, "end": 1.2},
        ],
    }]}]},
}


class FakeResponse:
    def __init__(self, payload=None, status=200):
        self.payload, self.status_code = payload, status

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(f"{self.status_code} error")

    def json(self):
        return self.payload


@pytest.fixture
def deepgram_post(monkeypatch):
    calls = []

    def fake_post(url, **kwargs):
        calls.append((url, kwargs))
        return FakeResponse(DEEPGRAM_RESPONSE)

    monkeypatch.setenv("DEEPGRAM_API_KEY", "dg-test-key")
    monkeypatch.delenv("DEEPGRAM_MODEL", raising=False)
    monkeypatch.setattr(deepgram_asr.requests, "post", fake_post)
    return calls


def test_request_uses_token_auth_and_keeps_filler_words(deepgram_post):
    result = deepgram_asr.transcribe_with_deepgram(b"audio", mime_type="audio/webm", language="en")
    url, kwargs = deepgram_post[0]
    params = dict(kwargs["params"])
    assert url == "https://api.deepgram.com/v1/listen"
    assert kwargs["headers"] == {"Authorization": "Token dg-test-key", "Content-Type": "audio/webm"}
    assert params == {"model": "nova-3", "language": "en", "smart_format": "true", "filler_words": "true"}
    assert "keyterm" not in params  # biasing toward expected keywords would inflate keyword scores
    assert result == {
        "transcript": "Thank you for calling, um how can I help?",
        "confidence": 0.97,
        "words": [{"word": "thank", "start": 0.1, "end": 0.3}, {"word": "um", "start": 1.0, "end": 1.2}],
        "duration": 2.5,
        "model": "nova-3",
    }


def test_unconfigured_deepgram_is_skipped(monkeypatch):
    monkeypatch.delenv("DEEPGRAM_API_KEY", raising=False)
    assert not DeepgramProvider().is_available()
    with pytest.raises(RuntimeError, match="not configured"):
        deepgram_asr.transcribe_with_deepgram(b"audio", mime_type="audio/webm")


def test_call_simulation_service_tries_deepgram_first(deepgram_post):
    service = SpeechAssessmentService(include_heuristic_fallback=False)
    assert service.providers[0].name == "deepgram"
    result = service.transcribe(audio_bytes=b"audio", filename="a.webm", mime_type="audio/webm", gold_script="thank you")
    assert (result.provider, result.confidence, result.words[0].word) == ("deepgram", 0.97, "thank")


def _stt_service(monkeypatch):
    for key in ("OPENAI_API_KEY", "GOOGLE_CLOUD_SPEECH_API_KEY", "GOOGLE_SPEECH_API_KEY"):
        monkeypatch.delenv(key, raising=False)
    service = audio_transcription.SpeechToTextService()
    service.google_client = service.vosk_model = None
    return service


def test_transcription_service_uses_deepgram_when_configured(deepgram_post, monkeypatch):
    service = _stt_service(monkeypatch)
    assert service.get_available_providers() == ["deepgram"]
    result = service.transcribe(b"audio", language_code="en-US", mime_type="audio/mpeg")
    assert (result.provider, result.text, result.duration_seconds) == ("deepgram", "Thank you for calling, um how can I help?", 2.5)
    assert dict(deepgram_post[0][1]["params"])["language"] == "en-US"


def test_failing_deepgram_falls_through_to_the_next_provider(monkeypatch):
    monkeypatch.setenv("DEEPGRAM_API_KEY", "dg-test-key")
    monkeypatch.setattr(deepgram_asr.requests, "post", lambda url, **kw: FakeResponse(status=402))
    service = _stt_service(monkeypatch)
    service.openai_client = object()  # marks Whisper as configured
    whisper_result = audio_transcription.TranscriptionResult(text="hello", confidence=0.85, provider="whisper", language_code="en-US")
    monkeypatch.setattr(service, "_transcribe_whisper", lambda audio, language: whisper_result)
    assert service.get_available_providers() == ["deepgram", "whisper"]
    assert service.transcribe(b"audio", language_code="en-US").provider == "whisper"


def test_no_configured_provider_returns_none(monkeypatch):
    monkeypatch.delenv("DEEPGRAM_API_KEY", raising=False)
    service = _stt_service(monkeypatch)
    assert not service.is_available()
    assert service.transcribe(b"audio") is None
