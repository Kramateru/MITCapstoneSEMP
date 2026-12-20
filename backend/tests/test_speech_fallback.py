"""Speech provider selection: configured, unavailable, failing providers and the heuristic fallback."""

import re
from pathlib import Path

import pytest

from backend.services.speech_assessment import ASRResult, HeuristicFallbackProvider, SpeechAssessmentService

AUDIO = b"\x00" * 2048  # long enough for the heuristic provider to treat it as speech


class FakeProvider:
    def __init__(self, name, *, available=True, error=None, transcript="hello there"):
        self.name, self.available, self.error, self.transcript = name, available, error, transcript
        self.calls = 0

    def is_available(self):
        return self.available

    def transcribe(self, **_kwargs):
        self.calls += 1
        if self.error:
            raise self.error
        return ASRResult(transcript=self.transcript, confidence=0.9, provider=self.name, words=[], metadata={})


def _service(*providers):
    service = SpeechAssessmentService(include_heuristic_fallback=False)
    service.providers = list(providers)
    return service


def _transcribe(service):
    return service.transcribe(audio_bytes=AUDIO, filename="a.webm", mime_type="audio/webm", gold_script="thank you for calling")


def test_first_configured_provider_is_used():
    first, second = FakeProvider("first"), FakeProvider("second")
    assert _transcribe(_service(first, second)).provider == "first"
    assert second.calls == 0


def test_unavailable_provider_is_skipped():
    missing, live = FakeProvider("missing", available=False), FakeProvider("live")
    assert _transcribe(_service(missing, live)).provider == "live"
    assert missing.calls == 0


def test_failing_provider_falls_through_to_the_next():
    broken, live = FakeProvider("broken", error=TimeoutError("provider timed out")), FakeProvider("live")
    assert _transcribe(_service(broken, live)).provider == "live"
    assert broken.calls == 1


def test_all_providers_failing_raises_a_clear_error():
    with pytest.raises(RuntimeError, match="No ASR provider"):
        _transcribe(_service(FakeProvider("a", error=ValueError("bad")), FakeProvider("b", available=False)))


def test_heuristic_fallback_marks_its_result_as_simulated():
    result = _service(FakeProvider("cloud", available=False), HeuristicFallbackProvider()).transcribe(
        audio_bytes=AUDIO, filename="a.webm", mime_type="audio/webm", gold_script="thank you for calling"
    )
    assert result.provider == "heuristic_fallback"
    assert result.transcript == "thank you for calling"
    assert "No live ASR provider" in result.metadata["warning"]


def test_heuristic_fallback_returns_empty_transcript_for_silence():
    result = HeuristicFallbackProvider().transcribe(
        audio_bytes=b"\x00" * 10, filename="a.webm", mime_type="audio/webm", language_hint="en", prompt="", fallback_text="hi"
    )
    assert result.transcript == "" and result.confidence == 0.0


def test_provider_keys_are_never_exposed_to_the_browser():
    # NEXT_PUBLIC_* values are compiled into the client bundle, so no secret may use that prefix.
    frontend = Path(__file__).resolve().parents[2] / "frontend"
    secret = re.compile(r"NEXT_PUBLIC_\w*(SERVICE_ROLE|SECRET|AZURE|GEMINI|OPENAI|GOOGLE|SPEECH|DEEPGRAM)\w*")
    offenders = []
    for path in list((frontend / "app").rglob("*.ts*")) + [frontend / "next.config.ts"]:
        offenders += [f"{path.name}: {m.group(0)}" for m in secret.finditer(path.read_text(encoding="utf-8", errors="ignore"))]
    assert not offenders, offenders


def test_whisper_provider_builds_its_client(monkeypatch):
    # transcribe() used to call an undefined `OpenAI` name, so Whisper always failed over silently.
    from types import SimpleNamespace

    from backend.services import speech_assessment

    class FakeOpenAI:
        def __init__(self, api_key):
            self.audio = SimpleNamespace(transcriptions=SimpleNamespace(
                create=lambda **kw: SimpleNamespace(text="hello there", words=[], language="en", duration=1.0)))

    monkeypatch.setattr(speech_assessment, "_ensure_openai", lambda: FakeOpenAI)
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
    result = speech_assessment.OpenAIWhisperProvider().transcribe(
        audio_bytes=AUDIO, filename="a.webm", mime_type="audio/webm", language_hint="en", prompt="")
    assert (result.provider, result.transcript) == ("openai_whisper", "hello there")
