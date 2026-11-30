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

MODEL_MANIFEST = Path(__file__).parents[1] / "packaging/whisper-model/manifest.json"
REFERENCE_MANIFEST = Path(__file__).with_name("fixtures") / "jfk-inaugural-first-141s.json"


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


def verify_installed_model(binary: Path, manifest: dict) -> tuple[Path, str]:
    """Verify the application-relative model before recording inference evidence."""
    model_path = binary.resolve().parent / "engines" / manifest["id"] / manifest["file"]
    if model_path.stat().st_size != manifest["bytes"]:
        raise ValueError("Installed model size does not match the pinned manifest")
    digest = hashlib.sha256(model_path.read_bytes()).hexdigest()
    if digest != manifest["sha256"]:
        raise ValueError("Installed model SHA-256 does not match the pinned manifest")
    return model_path, digest


def evaluate(binary: Path, audio: Path, output: Path, network_isolation: str) -> dict:
    if output.exists():
        raise FileExistsError(f"Refusing to overwrite benchmark output: {output}")
    manifest = json.loads(MODEL_MANIFEST.read_text(encoding="utf-8"))
    fixture = json.loads(REFERENCE_MANIFEST.read_text(encoding="utf-8"))
    model_path, model_digest = verify_installed_model(binary, manifest)
    digest = hashlib.sha256(audio.read_bytes()).hexdigest()
    if digest != fixture["audio_sha256"]:
        raise ValueError("Reference audio does not match its pinned SHA-256")
    if audio.stat().st_size != fixture["audio_bytes"]:
        raise ValueError("Reference audio does not match its pinned byte length")
    with wave.open(str(audio), "rb") as source:
        duration = source.getnframes() / source.getframerate()
        sample_rate = source.getframerate()
        channels = source.getnchannels()
    if (duration, sample_rate, channels) != (
        fixture["duration_seconds"], fixture["sample_rate_hz"], fixture["channels"]
    ):
        raise ValueError("Reference audio does not match the pinned WAV format and duration")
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
        "fixture_id": fixture["fixture_id"],
        "engine": "whisper-rs",
        "model": {
            "id": manifest["id"],
            "source_revision": manifest["source_revision"],
            "sha256": manifest["sha256"],
            "installed_file_sha256": model_digest,
            "bytes": model_path.stat().st_size,
            "license": manifest["license"],
        },
        "audio": {
            "sha256": digest,
            "bytes": audio.stat().st_size,
            "duration_seconds": duration,
            "sample_rate_hz": sample_rate,
            "channels": channels,
        },
        "reference_text": fixture["reference_text"],
        "hypothesis_text": hypothesis,
        "scores": scores(fixture["reference_text"], hypothesis),
        "runtime": {
            "wall_seconds": elapsed,
            "real_time_factor": elapsed / max(duration, 1e-9),
            "peak_child_rss_kib": peak_rss_kib,
            "runner": "GitHub-hosted ubuntu-24.04 x86_64; release; CPU; two inference threads",
        },
        "network_isolation": network_isolation,
        "not_measured": [
            "multilingual accuracy",
            "timestamp accuracy against independently aligned boundaries",
            "noise robustness",
            "silence classification",
            "physical audio devices",
        ],
        "provenance": {
            **fixture["source_recording"],
            "derived_audio_sha256": digest,
            "transcript_source": fixture["transcript_source"],
            "rights_note": fixture["source_recording"]["rights"],
            "reference_note": "The local WAV fixture is distributed solely as a public-domain reproducibility sample; scoring normalizes case and punctuation, and ignores whitespace for CER.",
            "limitations": fixture["limitations"],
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
    parser.add_argument(
        "--network-isolation",
        choices=("syscall-traced-no-ip-attempts", "isolated-linux-network-namespace"),
        default="syscall-traced-no-ip-attempts",
        help="Describe the external isolation applied by the caller; this script does not enforce it",
    )
    args = parser.parse_args()
    try:
        record = evaluate(args.binary, args.audio, args.output, args.network_isolation)
    except (OSError, ValueError, RuntimeError, subprocess.TimeoutExpired) as error:
        print(f"ASR reference evaluation failed: {error}", file=sys.stderr)
        return 1
    print(json.dumps({"output": str(args.output), "scores": record["scores"], "runtime": record["runtime"]}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
