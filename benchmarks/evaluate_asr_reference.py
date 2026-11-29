#!/usr/bin/env python3
"""Run one pinned English ASR reference and report normalized WER/CER and resources."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import resource
import subprocess
import sys
import time
import unicodedata
import wave
from pathlib import Path

REFERENCE = "And so, my fellow Americans, ask not what your country can do for you; ask what you can do for your country."
MODEL_MANIFEST = Path(__file__).parents[1] / "packaging/whisper-model/manifest.json"


def normalize_words(text: str) -> list[str]:
    normalized = unicodedata.normalize("NFC", text).casefold()
    words: list[str] = []
    current: list[str] = []
    for char in normalized:
        if char.isalnum():
            current.append(char)
        elif current:
            words.append("".join(current))
            current.clear()
    if current:
        words.append("".join(current))
    return words


def edit_distance(left: list[str], right: list[str]) -> int:
    previous = list(range(len(right) + 1))
    for index, first in enumerate(left, start=1):
        current = [index]
        for column, second in enumerate(right, start=1):
            current.append(
                min(
                    current[-1] + 1,
                    previous[column] + 1,
                    previous[column - 1] + (first != second),
                )
            )
        previous = current
    return previous[-1]


def transcript_text(srt: str) -> str:
    """Remove SRT cue indexes and timecodes before calculating text scores."""
    text = []
    timestamp = re.compile(
        r"^\s*\d{2,}:\d{2}:\d{2}[,.]\d{3}\s+-->\s+\d{2,}:\d{2}:\d{2}[,.]\d{3}\s*$"
    )
    for block in re.split(r"\r?\n\s*\r?\n", srt.strip()):
        lines = block.splitlines()
        if len(lines) >= 3 and lines[0].strip().isdigit() and timestamp.match(lines[1]):
            text.extend(line.strip() for line in lines[2:] if line.strip())
        elif block.strip():
            raise ValueError("ASR draft contains a malformed SRT cue")
    return " ".join(text)


def scores(reference: str, hypothesis: str) -> dict[str, float | int]:
    ref_words = normalize_words(reference)
    hyp_words = normalize_words(hypothesis)
    word_errors = edit_distance(ref_words, hyp_words)
    # CER removes whitespace and punctuation but keeps Unicode letters/numbers.
    ref_chars = [char for word in ref_words for char in word]
    hyp_chars = [char for word in hyp_words for char in word]
    char_errors = edit_distance(ref_chars, hyp_chars)
    return {
        "word_errors": word_errors,
        "reference_words": len(ref_words),
        "wer": word_errors / max(1, len(ref_words)),
        "character_errors": char_errors,
        "reference_characters_without_spaces": len(ref_chars),
        "cer": char_errors / max(1, len(ref_chars)),
    }


def evaluate(binary: Path, audio: Path, output: Path) -> dict:
    if output.exists():
        raise FileExistsError(f"Refusing to overwrite benchmark output: {output}")
    manifest = json.loads(MODEL_MANIFEST.read_text(encoding="utf-8"))
    digest = hashlib.sha256(audio.read_bytes()).hexdigest()
    expected_audio_digest = "59dfb9a4acb36fe2a2affc14bacbee2920ff435cb13cc314a08c13f66ba7860e"
    if digest != expected_audio_digest:
        raise ValueError("Reference audio does not match its pinned SHA-256")
    with wave.open(str(audio), "rb") as source:
        duration = source.getnframes() / source.getframerate()
        sample_rate = source.getframerate()
        channels = source.getnchannels()
    started = time.perf_counter()
    process = subprocess.run(
        [str(binary), "--cli", "transcribe", str(audio), "", ""],
        check=False,
        capture_output=True,
        text=True,
        timeout=900,
    )
    elapsed = time.perf_counter() - started
    if process.returncode:
        raise RuntimeError(
            f"ASR failed with exit {process.returncode}: {process.stderr[-4000:]}"
        )
    try:
        result = json.loads(process.stdout)
        draft = result["draft"]
        if not isinstance(draft, str):
            raise TypeError("transcription draft is not text")
        hypothesis = transcript_text(draft)
    except (json.JSONDecodeError, KeyError, TypeError) as error:
        raise RuntimeError(f"ASR returned unexpected CLI JSON: {error}") from error
    peak_rss_kib = resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss
    record = {
        "schema_version": 1,
        "evaluation": "single_reference_fixture",
        "engine": "whisper-rs",
        "model": {
            "id": manifest["id"],
            "source_revision": manifest["source_revision"],
            "sha256": manifest["sha256"],
            "license": manifest["license"],
        },
        "audio": {
            "sha256": digest,
            "bytes": audio.stat().st_size,
            "duration_seconds": duration,
            "sample_rate_hz": sample_rate,
            "channels": channels,
        },
        "reference_text": REFERENCE,
        "hypothesis_text": hypothesis,
        "scores": scores(REFERENCE, hypothesis),
        "runtime": {
            "wall_seconds": elapsed,
            "real_time_factor": elapsed / max(duration, 1e-9),
            "peak_child_rss_kib": peak_rss_kib,
            "runner": "GitHub-hosted ubuntu-24.04 x86_64; release; CPU; two inference threads",
        },
        "not_measured": [
            "multilingual accuracy",
            "timestamp accuracy against independently aligned boundaries",
            "noise robustness",
            "silence classification",
            "physical audio devices",
        ],
        "provenance": {
            "audio_source": "ggml-org/whisper.cpp samples/jfk.wav at commit 79b11911d9d38c4be2fc7dc8b4efeff3324c090f",
            "audio_sha256": expected_audio_digest,
            "rights_note": "Reference media is fetched from the pinned upstream sample for evaluation and is not bundled; the upstream repository license is not assumed to cover the audio media itself.",
            "reference_note": "Transcript is normalized only for case, punctuation, and whitespace when scoring; audio is not independently redistributed.",
        },
    }
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("x", encoding="utf-8") as destination:
        destination.write(json.dumps(record, ensure_ascii=False, indent=2) + "\n")
    return record


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument("audio", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    try:
        record = evaluate(args.binary, args.audio, args.output)
    except (OSError, ValueError, RuntimeError, subprocess.TimeoutExpired) as error:
        print(f"ASR reference evaluation failed: {error}", file=sys.stderr)
        return 1
    print(json.dumps({"output": str(args.output), "scores": record["scores"], "runtime": record["runtime"]}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
