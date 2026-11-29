#!/usr/bin/env python3
"""Measure pinned multilingual Whisper inference on hash-verified FLEURS references."""
from __future__ import annotations

import argparse
from collections import Counter
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time

from evaluate_asr_reference import edit_distance, normalize_words, transcript_text

MODEL_MANIFEST = Path(__file__).parents[1] / "packaging/whisper-model/manifest-multilingual.json"
MODEL_PARAMETER = "whisper-tiny-multilingual"


def score(reference: str, hypothesis: str) -> dict:
    reference_words = normalize_words(reference)
    hypothesis_words = normalize_words(hypothesis)
    word_errors = edit_distance(reference_words, hypothesis_words)
    reference_chars = [char for word in reference_words for char in word]
    hypothesis_chars = [char for word in hypothesis_words for char in word]
    char_errors = edit_distance(reference_chars, hypothesis_chars)
    return {
        "word_errors": word_errors,
        "reference_words": len(reference_words),
        "wer": word_errors / max(1, len(reference_words)),
        "character_errors": char_errors,
        "reference_characters_without_spaces": len(reference_chars),
        "cer": char_errors / max(1, len(reference_chars)),
    }


def resident_kib(pid: int) -> int:
    try:
        for line in Path(f"/proc/{pid}/status").read_text(encoding="ascii").splitlines():
            if line.startswith("VmRSS:"):
                return int(line.split()[1])
    except (FileNotFoundError, ProcessLookupError, PermissionError, ValueError):
        return 0
    return 0


def run_sample(binary: Path, audio: Path, timeout: int = 900) -> tuple[str, float, int]:
    with tempfile.TemporaryFile(mode="w+b") as stdout, tempfile.TemporaryFile(mode="w+b") as stderr:
        started = time.perf_counter()
        process = subprocess.Popen(
            [str(binary), "--cli", "transcribe", str(audio), "", MODEL_PARAMETER],
            stdin=subprocess.DEVNULL, stdout=stdout, stderr=stderr,
        )
        peak_rss = 0
        deadline = time.monotonic() + timeout
        while process.poll() is None:
            peak_rss = max(peak_rss, resident_kib(process.pid))
            if time.monotonic() >= deadline:
                process.kill()
                process.wait()
                raise TimeoutError(f"multilingual ASR timed out for {audio.name}")
            time.sleep(0.05)
        elapsed = time.perf_counter() - started
        peak_rss = max(peak_rss, resident_kib(process.pid))
        stdout.seek(0); stdout_text = stdout.read().decode("utf-8", errors="replace")
        stderr.seek(0); stderr_text = stderr.read().decode("utf-8", errors="replace")
        if process.returncode != 0:
            raise RuntimeError(f"ASR failed for {audio.name} ({process.returncode}): {stderr_text[-3000:]}")
    result = json.loads(stdout_text)
    transcript = result.get("draft")
    if not isinstance(transcript, str):
        raise ValueError(f"ASR returned no transcript for {audio.name}")
    return transcript_text(transcript), elapsed, peak_rss


def evaluate(binary: Path, prepared_manifest: Path, output: Path) -> dict:
    if output.exists():
        raise FileExistsError(f"Refusing to overwrite benchmark output: {output}")
    manifest = json.loads(MODEL_MANIFEST.read_text(encoding="utf-8"))
    prepared = json.loads(prepared_manifest.read_text(encoding="utf-8"))
    if prepared.get("license") != "CC-BY-4.0" or not prepared.get("dataset_revision"):
        raise ValueError("prepared reference lacks pinned FLEURS attribution and license")
    binary = binary.resolve(strict=True)
    if not os.access(binary, os.X_OK):
        raise ValueError("ASR binary is not executable")
    model_hash = hashlib.sha256((binary.parent / "engines" / manifest["id"] / manifest["file"]).read_bytes()).hexdigest()
    if model_hash != manifest["sha256"]:
        raise ValueError("installed multilingual model does not match the pinned SHA-256")
    samples = prepared.get("samples")
    if not isinstance(samples, list) or len(samples) < 8:
        raise ValueError("multilingual benchmark requires at least two samples per language")

    results = []
    by_language: dict[str, list[dict]] = {}
    for sample in samples:
        audio = prepared_manifest.parent / sample["file"]
        if audio.is_symlink() or not audio.is_file():
            raise ValueError(f"reference audio is missing or redirected: {sample['file']}")
        digest = hashlib.sha256(audio.read_bytes()).hexdigest()
        if digest != sample["audio_sha256"] or audio.stat().st_size != sample["audio_bytes"]:
            raise ValueError(f"reference audio hash or size mismatch: {sample['file']}")
        hypothesis, elapsed, peak_rss = run_sample(binary, audio)
        metrics = score(sample["reference"], hypothesis)
        duration = float(sample["duration_seconds"])
        record = {
            "locale": sample["locale"], "language": sample["language"],
            "dataset_record_id": sample["dataset_record_id"],
            "dataset_gender_label": sample.get("dataset_gender_label"),
            "source_archive_member": sample["source_archive_member"],
            "source_audio_bytes": sample["source_audio_bytes"],
            "source_audio_sha256": sample["source_audio_sha256"],
            "audio_normalization": sample["audio_normalization"],
            "audio_sha256": digest, "audio_bytes": audio.stat().st_size,
            "duration_seconds": duration, "reference": sample["reference"],
            "hypothesis": hypothesis, "scores": metrics,
            "runtime": {"wall_seconds": elapsed, "real_time_factor": elapsed / max(duration, 1e-9),
                        "sampled_peak_process_rss_kib": peak_rss,
                        "rss_sampling_interval_ms": 50},
        }
        results.append(record)
        by_language.setdefault(sample["locale"], []).append(record)

    if len(by_language) != 4 or any(len(records) < 2 for records in by_language.values()):
        raise ValueError("benchmark requires all four pinned locales and at least two samples per locale")
    per_language = {}
    for locale, records in sorted(by_language.items()):
        total_words = sum(item["scores"]["reference_words"] for item in records)
        total_word_errors = sum(item["scores"]["word_errors"] for item in records)
        total_chars = sum(item["scores"]["reference_characters_without_spaces"] for item in records)
        total_char_errors = sum(item["scores"]["character_errors"] for item in records)
        duration = sum(item["duration_seconds"] for item in records)
        elapsed = sum(item["runtime"]["wall_seconds"] for item in records)
        gender_labels = Counter(
            item["dataset_gender_label"]
            for item in records
            if item.get("dataset_gender_label") is not None
        )
        per_language[locale] = {
            "language": records[0]["language"], "sample_count": len(records),
            "word_errors": total_word_errors, "reference_words": total_words,
            "wer": total_word_errors / max(1, total_words),
            "character_errors": total_char_errors, "reference_characters_without_spaces": total_chars,
            "cer": total_char_errors / max(1, total_chars),
            "total_audio_seconds": duration, "inference_wall_seconds": elapsed,
            "real_time_factor": elapsed / max(duration, 1e-9),
            "maximum_sampled_process_rss_kib": max(item["runtime"]["sampled_peak_process_rss_kib"] for item in records),
            "dataset_gender_labels": dict(sorted(gender_labels.items())),
        }

    record = {
        "schema_version": 1,
        "evaluation": "pinned_multilingual_reference_sample",
        "engine": "whisper-rs / whisper.cpp native CPU inference",
        "model": {key: manifest[key] for key in ("id", "source_revision", "sha256", "license", "language_coverage")},
        "model_file_sha256_verified": model_hash,
        "dataset": {
            "id": prepared["dataset"], "revision": prepared["dataset_revision"],
            "split": prepared["split"], "license": prepared["license"],
            "license_source": prepared["license_source"], "citation": prepared["citation"],
            "selection": prepared["selection"],
            "audio_normalization": prepared["audio_normalization"],
            "pinned_assets": prepared["pinned_assets"],
        },
        "runner": "GitHub-hosted ubuntu-24.04 x86_64; release CPU; two inference threads; isolated model pack",
        "languages": per_language,
        "samples": results,
        "normalization": "NFC Unicode case-fold; tokens are Unicode alphanumeric runs; CER uses those characters without spaces or punctuation.",
        "not_measured": [
            "language-identification accuracy (the CLI does not expose a detected-language field)",
            "word-level timestamp accuracy (FLEURS references have no independent word alignments)",
            "noise or silence robustness (FLEURS is read speech in a comparatively controlled condition)",
            "speaker diversity (FLEURS reference metadata does not identify individual speakers)",
            "physical playback or recording devices",
        ],
        "limitations": [
            "The first three valid records in the pinned development TSV are used per language; selection is deterministic, not a random corpus sample. FLEURS metadata does not identify speaker identities, so speaker diversity is unknown.",
            "Results are per-language and must not be collapsed into a cross-language accuracy claim.",
            "Sampled RSS polls /proc every 50 ms and can miss brief memory peaks.",
            "Audio files are downloaded and hash-checked for evaluation, but are not uploaded as workflow artifacts.",
            "Reference transcript text is included in this result under the corpus CC BY 4.0 attribution above.",
        ],
    }
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(record, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return record


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument("prepared_manifest", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    try:
        result = evaluate(args.binary, args.prepared_manifest, args.output)
    except (OSError, ValueError, RuntimeError, TimeoutError, json.JSONDecodeError) as error:
        print(f"Multilingual ASR evaluation failed: {error}", file=sys.stderr)
        return 1
    print(json.dumps({"output": str(args.output), "language_metrics": result["languages"]}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
