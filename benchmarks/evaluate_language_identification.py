#!/usr/bin/env python3
"""Evaluate Whisper native language identification on pinned FLEURS utterances."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time

MODEL_MANIFEST = Path(__file__).parents[1] / "packaging/whisper-model/manifest-multilingual.json"
EXPECTED_CODES = {"de_de": "de", "es_419": "es", "fr_fr": "fr", "it_it": "it"}
SAMPLE_COUNT_PER_LANGUAGE = 20


def resident_kib(pid: int) -> int:
    try:
        for line in Path(f"/proc/{pid}/status").read_text(encoding="ascii").splitlines():
            if line.startswith("VmRSS:"):
                return int(line.split()[1])
    except (FileNotFoundError, ProcessLookupError, PermissionError, ValueError):
        return 0
    return 0


def summarize(samples: list[dict]) -> dict:
    """Aggregate independent expected/predicted language labels without transcript text."""
    expected_codes = sorted(set(EXPECTED_CODES.values()))
    if len(samples) < len(expected_codes) * 2:
        raise ValueError("language-identification metrics require at least two samples per language")
    by_locale: dict[str, list[dict]] = {}
    for sample in samples:
        locale = sample.get("locale")
        if locale not in EXPECTED_CODES:
            raise ValueError(f"unsupported FLEURS locale: {locale!r}")
        if sample.get("expected_language_code") != EXPECTED_CODES[locale]:
            raise ValueError(f"expected language code does not match the pinned locale {locale}")
        predicted = sample.get("predicted_language_code")
        if not isinstance(predicted, str) or not re.fullmatch(r"[a-z]{2,3}", predicted):
            raise ValueError("Whisper returned an invalid ISO language code")
        probability = sample.get("probability")
        if not isinstance(probability, (int, float)) or not 0.0 <= probability <= 1.0:
            raise ValueError("Whisper returned an invalid language score")
        by_locale.setdefault(locale, []).append(sample)
    if set(by_locale) != set(EXPECTED_CODES) or any(len(rows) < 2 for rows in by_locale.values()):
        raise ValueError("all four FLEURS locales need at least two language-labeled utterances")

    predicted_codes = sorted(
        set(expected_codes) | {sample["predicted_language_code"] for sample in samples}
    )
    confusion = {
        expected: {
            predicted: sum(
                sample["expected_language_code"] == expected
                and sample["predicted_language_code"] == predicted
                for sample in samples
            )
            for predicted in predicted_codes
        }
        for expected in expected_codes
    }
    per_language = {}
    for locale, rows in sorted(by_locale.items()):
        expected = EXPECTED_CODES[locale]
        correct = sum(row["predicted_language_code"] == expected for row in rows)
        elapsed = sum(row["runtime"]["wall_seconds"] for row in rows)
        durations = sum(row["duration_seconds"] for row in rows)
        per_language[locale] = {
            "language": rows[0]["language"],
            "expected_language_code": expected,
            "sample_count": len(rows),
            "correct_count": correct,
            "accuracy": correct / len(rows),
            "mean_top_language_score": sum(row["probability"] for row in rows) / len(rows),
            "inference_wall_seconds": elapsed,
            "mean_wall_seconds_per_utterance": elapsed / len(rows),
            "real_time_factor": elapsed / max(durations, 1e-9),
            "maximum_sampled_process_rss_kib": max(
                row["runtime"]["sampled_peak_process_rss_kib"] for row in rows
            ),
            "confusion": confusion[expected],
        }
    correct_total = sum(item["correct_count"] for item in per_language.values())
    return {
        "sample_count": len(samples),
        "correct_count": correct_total,
        "accuracy": correct_total / len(samples),
        "language_codes": predicted_codes,
        "confusion_matrix": confusion,
        "languages": per_language,
    }


def detect_one(binary: Path, audio: Path, timeout: int = 600) -> tuple[dict, float, int]:
    with tempfile.TemporaryDirectory(prefix="fleurs-language-id-") as temporary:
        output_path = Path(temporary) / "language.json"
        stdout_path = Path(temporary) / "stdout.log"
        stderr_path = Path(temporary) / "stderr.log"
        with stdout_path.open("wb") as stdout, stderr_path.open("wb") as stderr:
            started = time.perf_counter()
            process = subprocess.Popen(
                [str(binary), "--cli", "detect-language", str(audio), str(output_path), "multilingual"],
                stdin=subprocess.DEVNULL,
                stdout=stdout,
                stderr=stderr,
            )
            peak_rss = 0
            deadline = time.monotonic() + timeout
            while process.poll() is None:
                peak_rss = max(peak_rss, resident_kib(process.pid))
                if time.monotonic() >= deadline:
                    process.kill()
                    process.wait()
                    raise TimeoutError(f"language identification timed out for {audio.name}")
                time.sleep(0.05)
            elapsed = time.perf_counter() - started
            peak_rss = max(peak_rss, resident_kib(process.pid))
        if process.returncode != 0:
            detail = stderr_path.read_text(encoding="utf-8", errors="replace")
            raise RuntimeError(
                f"language identification failed for {audio.name} ({process.returncode}): {detail[-3000:]}"
            )
        result = json.loads(output_path.read_text(encoding="utf-8"))
        if result.get("model") != "whisper-tiny-multilingual" or "no transcription" not in result.get("method", ""):
            raise ValueError("application did not report the pinned native language-only path")
        code = result.get("language_code")
        probability = result.get("probability")
        if not isinstance(code, str) or not re.fullmatch(r"[a-z]{2,3}", code):
            raise ValueError(f"application returned an invalid language code for {audio.name}")
        if not isinstance(probability, (int, float)) or not 0.0 <= probability <= 1.0:
            raise ValueError(f"application returned an invalid language score for {audio.name}")
        return result, elapsed, peak_rss


def evaluate(
    binary: Path,
    prepared_manifest: Path,
    output: Path,
) -> dict:
    if output.exists():
        raise FileExistsError(f"Refusing to overwrite benchmark output: {output}")
    source = json.loads((Path(__file__).with_name("fixtures") / "fleurs-multilingual-v2.json").read_text(encoding="utf-8"))
    prepared = json.loads(prepared_manifest.read_text(encoding="utf-8"))
    model = json.loads(MODEL_MANIFEST.read_text(encoding="utf-8"))
    if prepared.get("dataset") != "google/fleurs" or prepared.get("dataset_revision") != source["dataset_revision"]:
        raise ValueError("prepared references do not match the immutable FLEURS fixture revision")
    if prepared.get("license") != "CC-BY-4.0" or model.get("id") != "whisper-tiny-multilingual":
        raise ValueError("benchmark model/corpus attribution does not match the reviewed manifests")
    binary = binary.resolve(strict=True)
    if not os.access(binary, os.X_OK):
        raise ValueError("language-identification application is not executable")
    model_path = binary.parent / "engines" / model["id"] / model["file"]
    if model_path.is_symlink() or not model_path.is_file() or model_path.stat().st_size != model["bytes"]:
        raise ValueError("installed multilingual model is missing or has the wrong size")
    model_hash = hashlib.sha256(model_path.read_bytes()).hexdigest()
    if model_hash != model["sha256"]:
        raise ValueError("installed multilingual model does not match the pinned SHA-256")

    samples = prepared.get("samples")
    expected_locales = set(EXPECTED_CODES)
    if not isinstance(samples, list) or len(samples) != SAMPLE_COUNT_PER_LANGUAGE * len(expected_locales):
        raise ValueError("benchmark requires exactly 20 prepared utterances per FLEURS locale")
    if {sample.get("locale") for sample in samples} != expected_locales:
        raise ValueError("prepared reference does not contain all four expected locales")
    if any(sum(sample.get("locale") == locale for sample in samples) != SAMPLE_COUNT_PER_LANGUAGE for locale in expected_locales):
        raise ValueError("prepared reference must contain exactly 20 utterances per locale")

    results = []
    for sample in samples:
        audio = prepared_manifest.parent / sample["file"]
        if audio.is_symlink() or not audio.is_file():
            raise ValueError(f"reference audio is missing or redirected: {sample['file']}")
        digest = hashlib.sha256(audio.read_bytes()).hexdigest()
        if digest != sample["audio_sha256"] or audio.stat().st_size != sample["audio_bytes"]:
            raise ValueError(f"reference audio hash or size mismatch: {sample['file']}")
        result, elapsed, peak_rss = detect_one(binary, audio)
        results.append({
            "locale": sample["locale"],
            "language": sample["language"],
            "expected_language_code": EXPECTED_CODES[sample["locale"]],
            "predicted_language_code": result["language_code"],
            "probability": result["probability"],
            "dataset_record_id": sample["dataset_record_id"],
            "source_archive_member": sample["source_archive_member"],
            "source_audio_sha256": sample["source_audio_sha256"],
            "normalized_audio_sha256": digest,
            "audio_normalization": sample["audio_normalization"],
            "duration_seconds": float(sample["duration_seconds"]),
            "runtime": {
                "wall_seconds": elapsed,
                "real_time_factor": elapsed / max(float(sample["duration_seconds"]), 1e-9),
                "sampled_peak_process_rss_kib": peak_rss,
                "rss_sampling_interval_ms": 50,
            },
        })

    metrics = summarize(results)
    record = {
        "schema_version": 1,
        "evaluation": "whisper_native_language_identification_on_pinned_fleurs_dev",
        "engine": "whisper-rs 0.14.4 / whisper.cpp native CPU WhisperState::pcm_to_mel + lang_detect",
        "transcription_ran": False,
        "model": {key: model[key] for key in ("id", "source_revision", "sha256", "license", "language_coverage")},
        "installed_model_sha256_verified": model_hash,
        "dataset": {
            "id": prepared["dataset"],
            "revision": prepared["dataset_revision"],
            "split": prepared["split"],
            "license": prepared["license"],
            "license_source": prepared["license_source"],
            "citation": prepared["citation"],
            "selection": prepared["selection"],
            "audio_normalization": prepared["audio_normalization"],
            "pinned_assets": prepared["pinned_assets"],
        },
        "runner": "GitHub-hosted ubuntu-24.04 x86_64; release CPU; two inference threads; model and fixture downloads occur before isolated evaluation",
        **metrics,
        "samples": results,
        "limitations": [
            "This fixed sample covers only four pinned FLEURS locales and 20 deterministic development utterances per locale; the sample is controlled read speech, not a population-representative accuracy estimate.",
            "FLEURS metadata does not identify individual speakers, so utterance records cannot be claimed to represent independent speakers.",
            "The reported Whisper score is a model probability, not a calibrated confidence measure.",
            "This result does not establish performance on other languages, accents, conversational speech, silence, noise, or other CPU architectures/devices.",
            "RSS is sampled every 50 ms and can miss transient peaks; measured process timing includes startup and model loading.",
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
        record = evaluate(args.binary, args.prepared_manifest, args.output)
    except (OSError, ValueError, RuntimeError, TimeoutError, json.JSONDecodeError) as error:
        print(f"Language-identification evaluation failed: {error}", file=sys.stderr)
        return 1
    print(json.dumps({
        "output": str(args.output),
        "accuracy": record["accuracy"],
        "languages": record["languages"],
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
