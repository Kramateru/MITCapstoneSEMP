"""
Local neural TTS with Kitten TTS 2 Pico (ONNX, about 8 MB per language, CPU only).

kittenml is installed with --no-deps (see dockerfile) so torch is never pulled in.
Its English front end normally loads a torch BART model for words missing from
CMUdict; here espeak-ng handles those words instead.
"""

from __future__ import annotations

import io
import json
import logging
import os
import re
import threading
import wave
from typing import Optional

from ..config_validation import normalize_env_value

logger = logging.getLogger(__name__)

KITTEN_TTS_MODEL = "KittenML/kitten-tts-2-pico"
KITTEN_TTS_SAMPLE_RATE = 24000
_WORD_PIECES = re.compile(r"(\d+)|([A-Za-z']+)|(.)", re.S)

_model = None
_model_error: Optional[str] = None
_lock = threading.Lock()


# English voices of Kitten TTS 2 Pico, with plain descriptions for the trainer voice picker.
KITTEN_VOICES: dict[str, str] = {
    "Eleanor": "Female, calm and steady",
    "Edith": "Female, soft and older",
    "Otis": "Male, deep and warm",
    "Frank": "Male, gravelly and older",
}
VOICE_SAMPLE_TEXT = "Hi, thank you for calling. I'd like to check the balance on my benefits, please."
_sample_cache: dict[str, bytes] = {}


def is_kitten_voice(name: Optional[str]) -> bool:
    return str(name or "").strip() in KITTEN_VOICES


def kitten_voice() -> str:
    configured = normalize_env_value(os.getenv("KITTEN_TTS_VOICE"))
    return configured if is_kitten_voice(configured) else "Eleanor"


def kitten_voice_sample(voice: str) -> bytes:
    """WAV of a fixed sentence in one voice, cached so repeated previews cost nothing."""
    if voice not in _sample_cache:
        _sample_cache[voice] = synthesize_kitten_wav(VOICE_SAMPLE_TEXT, voice)
    return _sample_cache[voice]


def _patch_english_fallback() -> None:
    # shortcut: patches kittenml 0.9.9 internals; re-check this when upgrading kittenml.
    from kittenml.kittentts2_tiny.frontend import english
    from kittenml.kittentts2_tiny.frontend.espeak import EspeakFallback

    def __init__(self, model_dir: str, cmu_lexicon: str) -> None:
        with open(cmu_lexicon, encoding="utf-8") as lexicon_file:
            self.cmu = json.load(lexicon_file)
        self._espeak = EspeakFallback(british=False)
        self._memo = {}
        self._pieces = _WORD_PIECES
        self.used, self.skipped = [], []

    def _bart(self, word: str) -> str:
        if word not in self._memo:
            token = type("Token", (), {"text": word, "tag": "NN", "whitespace": ""})()
            phonemes, _rating = self._espeak(token)
            self._memo[word] = phonemes or ""
        return self._memo[word]

    english.Fallback.__init__ = __init__
    english.Fallback._bart = _bart



def _patch_onnx_session_options() -> None:
    # kittenml builds its own SessionOptions; turn off the CPU arena and memory patterns,
    # which otherwise keep about 180 MB after the first sentence.
    import onnxruntime as ort

    if getattr(ort.SessionOptions, "_semp_low_memory", False):
        return
    base = ort.SessionOptions

    class LowMemorySessionOptions(base):
        _semp_low_memory = True

        def __init__(self) -> None:
            super().__init__()
            self.enable_cpu_mem_arena = False
            self.enable_mem_pattern = False

    ort.SessionOptions = LowMemorySessionOptions


def _load_model():
    global _model, _model_error
    if _model is not None or _model_error is not None:
        return _model
    with _lock:
        if _model is not None or _model_error is not None:
            return _model
        try:
            _patch_english_fallback()
            _patch_onnx_session_options()
            from kittenml.kittentts2_tiny import KittenTTS2Tiny

            # One ONNX thread keeps memory low on the 512 MB Render instance.
            _model = KittenTTS2Tiny(KITTEN_TTS_MODEL, threads=1)
            logger.info("Kitten TTS model loaded: %s", KITTEN_TTS_MODEL)
        except Exception as exc:  # missing package, model files or espeak data
            _model_error = str(exc)
            logger.warning("Kitten TTS is unavailable: %s", exc)
    return _model


def kitten_tts_installed() -> bool:
    try:
        import kittenml  # noqa: F401
    except Exception:
        return False
    return True


def synthesize_kitten_wav(text: str, voice: Optional[str] = None) -> bytes:
    """Return 24 kHz 16-bit mono WAV bytes. Raises RuntimeError if Kitten TTS cannot run."""
    model = _load_model()
    if model is None:
        raise RuntimeError(f"Kitten TTS is unavailable: {_model_error}")

    import numpy as np

    with _lock:  # one ONNX session; keep generation serial on the small instance
        audio = model.generate(text, voice=voice or kitten_voice())
    samples = np.clip(np.asarray(audio, dtype=np.float32).reshape(-1), -1.0, 1.0)
    pcm = (samples * 32767).astype("<i2").tobytes()

    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as wav_file:
        wav_file.setnchannels(1)
        wav_file.setsampwidth(2)
        wav_file.setframerate(KITTEN_TTS_SAMPLE_RATE)
        wav_file.writeframes(pcm)
    return buffer.getvalue()
