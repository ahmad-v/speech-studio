#!/usr/bin/env python3
"""Score diarization turns against an independently generated reference.

The scorer reports time-based DER components with an explicit collar and
reference-overlap policy. It is a controlled-fixture evaluator, not a claim of
natural-speech accuracy.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import platform
import sys
import wave


SCORER_VERSION = "1.0.0"


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for block in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _max_mapping(overlap: dict[tuple[str, int], int], ref_ids: list[str], hyp_ids: list[int]) -> dict[int, str]:
    """Find the maximum-overlap one-to-one speaker mapping (DP over ref IDs)."""
    if len(ref_ids) > 12 or len(hyp_ids) > 32:
        raise ValueError("Reference/hypothesis speaker counts exceed evaluator bounds")
    states: dict[int, tuple[int, tuple[str | None, ...]]] = {0: (0, ())}
    for hyp_id in hyp_ids:
        next_states: dict[int, tuple[int, tuple[str | None, ...]]] = {}
        for mask, (score, mapping) in states.items():
            options = [(mask, score, mapping + (None,))]
            for index, ref_id in enumerate(ref_ids):
                bit = 1 << index
                if not mask & bit:
                    options.append(
                        (
                            mask | bit,
                            score + overlap.get((ref_id, hyp_id), 0),
                            mapping + (ref_id,),
                        )
                    )
            for next_mask, next_score, next_mapping in options:
                previous = next_states.get(next_mask)
                if previous is None or next_score > previous[0]:
                    next_states[next_mask] = (next_score, next_mapping)
        states = next_states
    _, best = max(states.values(), key=lambda item: item[0])
    return {hyp_id: ref_id for hyp_id, ref_id in zip(hyp_ids, best) if ref_id is not None}


def score_turns(
    reference_turns: list[dict],
    hypothesis_turns: list[dict],
    *,
    sample_count: int,
    sample_rate_hz: int,
    collar_ms: int = 250,
    frame_ms: int = 10,
) -> dict:
    if sample_rate_hz <= 0 or sample_count <= 0 or frame_ms <= 0 or collar_ms < 0:
        raise ValueError("Audio, frame, and collar settings are invalid")
    frame_samples = sample_rate_hz * frame_ms // 1000
    if frame_samples <= 0 or frame_samples * 1000 != sample_rate_hz * frame_ms:
        raise ValueError("Frame duration must map to an integer number of samples")
    collar_samples = sample_rate_hz * collar_ms // 1000
    reference = []
    for turn in reference_turns:
        start = int(turn["start_sample"])
        end = int(turn["end_sample"])
        speaker = str(turn["speaker_id"])
        if not 0 <= start < end <= sample_count or not speaker:
            raise ValueError("Malformed reference turn")
        reference.append((start, end, speaker))
    hypothesis = []
    for turn in hypothesis_turns:
        start = int(turn["start_ms"]) * sample_rate_hz // 1000
        end = int(turn["end_ms"]) * sample_rate_hz // 1000
        speaker = int(turn["speaker_index"])
        if not 0 <= start < end <= sample_count or speaker < 0:
            raise ValueError("Malformed hypothesis turn")
        hypothesis.append((start, end, speaker))
    if any(reference[i][0] < reference[i - 1][0] for i in range(1, len(reference))):
        raise ValueError("Reference turns are not ordered by start time")

    ref_ids = sorted({speaker for _, _, speaker in reference})
    hyp_ids = sorted({speaker for _, _, speaker in hypothesis})
    if not ref_ids or not hyp_ids:
        raise ValueError("Reference and hypothesis must both contain speech turns")
    boundaries = [point for start, end, _ in reference for point in (start, end)]
    score_frames: list[tuple[int, int]] = []
    overlap: dict[tuple[str, int], int] = {}
    skipped_collar = 0
    skipped_reference_overlap = 0

    for frame_start in range(0, sample_count, frame_samples):
        frame_end = min(sample_count, frame_start + frame_samples)
        center = frame_start + (frame_end - frame_start) // 2
        if any(abs(center - boundary) < collar_samples for boundary in boundaries):
            skipped_collar += 1
            continue
        ref_active = {speaker for start, end, speaker in reference if start <= center < end}
        if len(ref_active) > 1:
            skipped_reference_overlap += 1
            continue
        if not ref_active:
            continue
        hyp_active = {speaker for start, end, speaker in hypothesis if start <= center < end}
        frame_samples_actual = frame_end - frame_start
        score_frames.append((center, frame_samples_actual))
        for ref_id in ref_active:
            for hyp_id in hyp_active:
                overlap[(ref_id, hyp_id)] = overlap.get((ref_id, hyp_id), 0) + frame_samples_actual

    mapping = _max_mapping(overlap, ref_ids, hyp_ids)
    denominator_samples = miss_samples = false_alarm_samples = confusion_samples = 0
    for center, frame_samples_actual in score_frames:
        ref_active = {speaker for start, end, speaker in reference if start <= center < end}
        hyp_active = {speaker for start, end, speaker in hypothesis if start <= center < end}
        denominator_samples += len(ref_active) * frame_samples_actual
        miss_samples += max(0, len(ref_active) - len(hyp_active)) * frame_samples_actual
        false_alarm_samples += max(0, len(hyp_active) - len(ref_active)) * frame_samples_actual
        correct = sum(1 for hyp_id in hyp_active if mapping.get(hyp_id) in ref_active)
        confusion_samples += max(0, min(len(ref_active), len(hyp_active)) - correct) * frame_samples_actual

    # False alarms during silence count, even though those frames do not add
    # reference speaker time to the denominator.
    for frame_start in range(0, sample_count, frame_samples):
        frame_end = min(sample_count, frame_start + frame_samples)
        center = frame_start + (frame_end - frame_start) // 2
        if any(abs(center - boundary) < collar_samples for boundary in boundaries):
            continue
        ref_active = {speaker for start, end, speaker in reference if start <= center < end}
        if len(ref_active) > 1:
            continue
        hyp_active = {speaker for start, end, speaker in hypothesis if start <= center < end}
        if not ref_active:
            false_alarm_samples += len(hyp_active) * (frame_end - frame_start)

    if denominator_samples == 0:
        raise ValueError("No reference speech remains after collar/overlap exclusion")
    scale = 1000.0 / sample_rate_hz
    miss_ms = miss_samples * scale
    false_alarm_ms = false_alarm_samples * scale
    confusion_ms = confusion_samples * scale
    reference_speaker_ms = denominator_samples * scale
    error_samples = miss_samples + false_alarm_samples + confusion_samples
    return {
        "der": error_samples / denominator_samples,
        "der_percent": 100.0 * error_samples / denominator_samples,
        "components_ms": {
            "missed_speech": miss_ms,
            "false_alarm_speech": false_alarm_ms,
            "speaker_confusion": confusion_ms,
            "reference_speaker_time": reference_speaker_ms,
        },
        "speaker_mapping_hypothesis_to_reference": {
            str(hyp_id): ref_id for hyp_id, ref_id in sorted(mapping.items())
        },
        "scored_reference_speaker_time_ms": reference_speaker_ms,
        "collar_frames_excluded": skipped_collar,
        "reference_overlap_frames_excluded": skipped_reference_overlap,
        "frame_ms": frame_ms,
        "collar_ms": collar_ms,
    }


def evaluate_files(
    audio_path: Path,
    reference_path: Path,
    hypothesis_path: Path,
    pack_manifest_path: Path,
    output_path: Path,
    collar_ms: int = 250,
    frame_ms: int = 10,
    offline_network_checked: bool = False,
    runtime_report_path: Path | None = None,
) -> dict:
    reference = json.loads(reference_path.read_text(encoding="utf-8"))
    hypothesis = json.loads(hypothesis_path.read_text(encoding="utf-8"))
    pack = json.loads(pack_manifest_path.read_text(encoding="utf-8"))
    if sha256(audio_path) != reference.get("audio_sha256"):
        raise ValueError("Generated audio hash does not match its independent reference manifest")
    with wave.open(str(audio_path), "rb") as audio:
        if audio.getnchannels() != 1 or audio.getsampwidth() != 2:
            raise ValueError("Diarization evaluation audio must be mono PCM16")
        rate = audio.getframerate()
        sample_count = audio.getnframes()
    if rate != int(reference["sample_rate_hz"]) or sample_count != int(reference["sample_count"]):
        raise ValueError("Audio sample rate/duration differs from the reference manifest")
    if hypothesis.get("schema_version") != 1 or hypothesis.get("model_pack") != pack.get("id"):
        raise ValueError("Hypothesis schema/model pack does not match the pinned manifest")
    if hypothesis.get("engine") != f"sherpa-onnx {pack.get('engine_version')}":
        raise ValueError("Hypothesis engine version differs from the model-pack manifest")
    speaker_count = hypothesis.get("speaker_count")
    if not isinstance(speaker_count, int) or not 1 <= speaker_count <= 100:
        raise ValueError("Hypothesis speaker count is invalid")
    if any(
        not isinstance(turn, dict)
        or not isinstance(turn.get("speaker_index"), int)
        or not 0 <= turn["speaker_index"] < speaker_count
        for turn in hypothesis.get("turns", [])
    ):
        raise ValueError("Hypothesis contains an invalid speaker index")
    metrics = score_turns(
        reference["reference_turns"], hypothesis.get("turns", []),
        sample_count=sample_count, sample_rate_hz=rate,
        collar_ms=collar_ms, frame_ms=frame_ms,
    )
    inference_runtime = None
    runtime_report_sha256 = None
    if runtime_report_path is not None:
        runtime_report = json.loads(runtime_report_path.read_text(encoding="utf-8"))
        wall_seconds = runtime_report.get("wall_seconds")
        peak_rss_kib = runtime_report.get("peak_sampled_process_tree_rss_kib")
        if (
            not isinstance(wall_seconds, (int, float))
            or not 0 < wall_seconds < 24 * 60 * 60
            or not isinstance(peak_rss_kib, int)
            or peak_rss_kib <= 0
            or runtime_report.get("rss_samples", 0) <= 0
        ):
            raise ValueError("Diarization runtime/RSS report is invalid")
        inference_runtime = {
            **runtime_report,
            "real_time_factor": wall_seconds / max(0.001, sample_count / rate),
        }
        runtime_report_sha256 = sha256(runtime_report_path)
    result = {
        "evaluation": reference.get("evaluation_class", "controlled_synthetic_diarization_reference"),
        "scorer_version": SCORER_VERSION,
        "fixture_id": reference["fixture_id"],
        "fixture_provenance": reference["audio_license_and_provenance"],
        "reference_manifest_sha256": sha256(reference_path),
        "hypothesis_sha256": sha256(hypothesis_path),
        "pack_manifest_sha256": sha256(pack_manifest_path),
        "audio_sha256": reference["audio_sha256"],
        "audio_duration_ms": reference["duration_ms"],
        "reference_speaker_count": len({turn["speaker_id"] for turn in reference["reference_turns"]}),
        "hypothesis_speaker_count": hypothesis["speaker_count"],
        "model_pack": pack["id"],
        "engine_version": pack["engine_version"],
        "model_files": [
            {"name": item["name"], "sha256": item["sha256"]}
            for item in pack["files"] if item["name"].endswith(".onnx")
        ],
        "scoring_policy": reference["scoring_policy"],
        "metrics": metrics,
        "inference_runtime": inference_runtime,
        "inference_runtime_report_sha256": runtime_report_sha256,
        "execution": {
            "platform": platform.platform(),
            "machine": platform.machine(),
            "python": sys.version.split()[0],
            "audio_file_sha256_verified": True,
            "audio_not_distributed": True,
            "network_trace_checked_no_ipv4_ipv6_calls": offline_network_checked,
            "interpretation": reference.get(
                "evaluation_limitations",
                "Single deterministic eSpeak NG synthetic sequential-turn regression only; not a natural-speech diarization accuracy estimate.",
            ),
        },
    }
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("audio", type=Path)
    parser.add_argument("reference", type=Path)
    parser.add_argument("hypothesis", type=Path)
    parser.add_argument("pack_manifest", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--collar-ms", type=int, default=250)
    parser.add_argument("--frame-ms", type=int, default=10)
    parser.add_argument(
        "--offline-network-checked", action="store_true",
        help="Record that the caller independently verified no IPv4/IPv6 calls during inference",
    )
    parser.add_argument(
        "--runtime-report",
        type=Path,
        help="JSON report from run_diarization_inference.py for wall-time/RSS evidence",
    )
    args = parser.parse_args()
    result = evaluate_files(
        args.audio, args.reference, args.hypothesis, args.pack_manifest,
        args.output, args.collar_ms, args.frame_ms, args.offline_network_checked,
        args.runtime_report,
    )
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
