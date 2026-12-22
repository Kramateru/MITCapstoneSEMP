"""Run every configured speech-to-text provider over a folder of recordings and compare them.

Usage (from the project root):
    backend/venv/Scripts/python backend/scripts/compare_speech_providers.py MITSAMPLES [--out report.md]

Reports per file and provider: latency, real-time factor, word count, confidence, and,
when a reference transcript `<name>.txt` sits next to the audio, word error rate (WER).
Without references, providers are compared against each other (pairwise WER).
Each file is sent to every configured provider, which uses paid API credits.
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
import time
from itertools import combinations
from pathlib import Path

AUDIO_SUFFIXES = {".mp3": "audio/mpeg", ".wav": "audio/wav", ".m4a": "audio/mp4", ".webm": "audio/webm", ".ogg": "audio/ogg"}


def _bootstrap_path() -> None:
    project_root = Path(__file__).resolve().parents[2]
    if str(project_root) not in sys.path:
        sys.path.insert(0, str(project_root))


def normalize_words(text: str) -> list[str]:
    return re.sub(r"[^a-z0-9' ]+", " ", (text or "").lower()).split()


def word_error_rate(reference: str, hypothesis: str) -> float:
    """Levenshtein distance over words divided by reference length."""
    ref, hyp = normalize_words(reference), normalize_words(hypothesis)
    if not ref:
        return 0.0 if not hyp else 1.0
    previous = list(range(len(hyp) + 1))
    for i, ref_word in enumerate(ref, 1):
        current = [i] + [0] * len(hyp)
        for j, hyp_word in enumerate(hyp, 1):
            current[j] = min(previous[j] + 1, current[j - 1] + 1, previous[j - 1] + (ref_word != hyp_word))
        previous = current
    return previous[-1] / len(ref)


def audio_duration(path: Path) -> float | None:
    try:
        output = subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)],
            capture_output=True, text=True, timeout=30, check=True,
        ).stdout.strip()
        return float(output)
    except (OSError, subprocess.SubprocessError, ValueError):
        return None


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--language", default="en-US")
    parser.add_argument("--out", type=Path, help="Write the markdown report and transcripts here")
    args = parser.parse_args()

    _bootstrap_path()
    from backend.env_loader import load_backend_environment

    load_backend_environment()
    from backend.services.audio_transcription import SpeechToTextService

    service = SpeechToTextService()
    providers = service.get_available_providers()
    if not providers:
        print("No speech provider is configured (DEEPGRAM_API_KEY, Google credentials or OPENAI_API_KEY).")
        return 1

    files = sorted(p for p in args.folder.iterdir() if p.suffix.lower() in AUDIO_SUFFIXES)
    print(f"Providers: {', '.join(providers)}; files: {len(files)}")

    rows: list[str] = []
    transcripts: list[str] = []
    for path in files:
        duration = audio_duration(path)
        reference_path = path.with_suffix(".txt")
        reference = reference_path.read_text(encoding="utf-8") if reference_path.exists() else None
        texts: dict[str, str] = {}
        for provider in providers:
            started = time.perf_counter()
            result = service.transcribe(path.read_bytes(), args.language, provider, AUDIO_SUFFIXES[path.suffix.lower()])
            elapsed = time.perf_counter() - started
            if not result:
                rows.append(f"| {path.name} | {provider} | failed | | | | |")
                continue
            texts[provider] = result.text
            rtf = f"{elapsed / duration:.2f}" if duration else ""
            wer = f"{word_error_rate(reference, result.text):.1%}" if reference is not None else ""
            rows.append(
                f"| {path.name} | {provider} | {elapsed:.1f}s | {rtf} | {len(normalize_words(result.text))} "
                f"| {result.confidence:.2f} | {wer} |"
            )
            transcripts.append(f"### {path.name} ({provider})\n\n{result.text or '(empty)'}\n")
            print(rows[-1])
        for left, right in combinations(texts, 2):
            print(f"  {path.name}: {left} vs {right} WER {word_error_rate(texts[left], texts[right]):.1%}")

    report = "\n".join([
        f"# Speech provider comparison ({args.language})\n",
        "| File | Provider | Latency | RTF | Words | Confidence | WER vs reference |",
        "|---|---|---|---|---|---|---|",
        *rows,
        "\n## Transcripts\n",
        *transcripts,
    ])
    if args.out:
        args.out.write_text(report, encoding="utf-8")
        print(f"Report written to {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
