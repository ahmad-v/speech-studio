#!/usr/bin/env python3
"""Run the four installed Speech Studio engines from a Linux x64 app overlay.

The caller must place this process in an isolated Linux network namespace and
trace its descendants. This script never downloads assets.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import time
import wave

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "packaging"))
sys.path.insert(0, str(ROOT / "benchmarks"))

import offline_engine_overlay as overlay  # noqa: E402
from evaluate_asr_reference import evaluate as evaluate_asr  # noqa: E402


def _children(pid: int) -> list[int]:
    try:
        value = Path(f"/proc/{pid}/task/{pid}/children").read_text(encoding="ascii")
        return [int(child) for child in value.split()]
    except (FileNotFoundError, ProcessLookupError, PermissionError, ValueError):
        return []


def _rss_kib(pid: int) -> int:
    try:
        for line in Path(f"/proc/{pid}/status").read_text(encoding="ascii").splitlines():
            if line.startswith("VmRSS:"):
                fields = line.split()
                return int(fields[1]) if len(fields) > 2 and fields[2] == "kB" else 0
    except (FileNotFoundError, ProcessLookupError, PermissionError, ValueError):
        return 0
    return 0


def _tree_rss_kib(pid: int) -> int:
    pending, seen, total = [pid], set(), 0
    while pending:
        current = pending.pop()
        if current in seen:
            continue
        seen.add(current)
        total += _rss_kib(current)
        pending.extend(_children(current))
    return total


def run(binary: Path, operation: str, args: list[str], *, timeout: int = 900) -> dict:
    started = time.monotonic()
    peak_rss = 0
    process = subprocess.Popen(
        [str(binary), "--cli", operation, *args],
        cwd=binary.parent,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        start_new_session=True,
    )
    try:
        while process.poll() is None:
            peak_rss = max(peak_rss, _tree_rss_kib(process.pid))
            if time.monotonic() - started >= timeout:
                os.killpg(process.pid, signal.SIGTERM)
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    os.killpg(process.pid, signal.SIGKILL)
                    process.wait()
                raise TimeoutError(f"{operation} exceeded the {timeout}s smoke limit")
            time.sleep(0.05)
        stdout, stderr = process.communicate()
    except BaseException:
        if process.poll() is None:
            try:
                os.killpg(process.pid, signal.SIGTERM)
                process.wait(timeout=5)
            except (ProcessLookupError, subprocess.TimeoutExpired):
                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                process.wait()
        raise
    elapsed = time.monotonic() - started
    if process.returncode:
        raise RuntimeError(f"{operation} failed ({process.returncode}): {stderr[-4000:]}")
    try:
        response = json.loads(stdout)
    except json.JSONDecodeError as error:
        raise RuntimeError(f"{operation} did not return CLI JSON: {stdout[-1000:]}") from error
    return {
        "operation": operation,
        "wall_seconds": elapsed,
        "peak_sampled_process_tree_rss_kib": peak_rss,
        "rss_sampling_interval_ms": 50,
        "preview": response.get("preview", ""),
        "warnings": response.get("warnings", []),
    }


def file_record(path: Path) -> dict:
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    return {"name": path.name, "bytes": path.stat().st_size, "sha256": digest}


def assert_no_overwrite(binary: Path, operation: str, args: list[str], output: Path) -> dict:
    before = file_record(output)
    result = subprocess.run(
        [str(binary), "--cli", operation, *args],
        cwd=binary.parent,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=180,
        check=False,
    )
    after = file_record(output)
    if result.returncode == 0 or before != after:
        raise ValueError(f"{operation} failed no-overwrite collision protection")
    return {"passed": True, "existing_file": after, "error": result.stderr.strip()[-500:]}


def execute(app: Path, audio: Path, diarization_audio: Path, output: Path) -> dict:
    # setup-python modifies LD_LIBRARY_PATH for its own wheel-conversion tools.
    # The staged Rust application must resolve only the host's declared native
    # runtime libraries, not libraries injected by the build-only Python tool.
    os.environ.pop("LD_LIBRARY_PATH", None)
    binary = app / overlay.APPLICATION
    manifest = overlay.verify_installed_app(app)
    if binary.is_symlink() or not binary.is_file():
        raise ValueError("installed app binary is missing or linked")
    # All output paths live in a fresh directory; the CLI itself also uses
    # create-new semantics for generated outputs.
    output.mkdir(parents=True, exist_ok=False)
    verify = []
    for operation in (
        "verify-tts-pack",
        "verify-translation-pack",
        "verify-diarization-pack",
    ):
        verify.append(run(binary, operation, ["", "", ""], timeout=120))

    asr_path = output / "asr-reference.json"
    asr = evaluate_asr(binary, audio, asr_path, "isolated-linux-network-namespace")
    assert len(asr["hypothesis_text"]) > 100, "ASR returned an unexpectedly short transcript"

    tts_path = output / "tts-smoke.wav"
    tts = run(
        binary,
        "synthesize-speech",
        ["", str(tts_path), json.dumps({
            "text": "Offline overlay check. The result is twenty twenty six.",
            "voice": "Jasper",
            "speed": 1.0,
        })],
        timeout=240,
    )
    with wave.open(str(tts_path), "rb") as sample:
        audio_properties = {
            "channels": sample.getnchannels(),
            "sample_width_bytes": sample.getsampwidth(),
            "sample_rate_hz": sample.getframerate(),
            "duration_seconds": sample.getnframes() / sample.getframerate(),
        }
    if (audio_properties["channels"], audio_properties["sample_width_bytes"], audio_properties["sample_rate_hz"]) != (1, 2, 24000):
        raise ValueError("TTS produced an unexpected audio format")
    if not 0 < audio_properties["duration_seconds"] <= 180:
        raise ValueError("TTS output duration is outside the supported bound")
    tts["output"] = {**file_record(tts_path), **audio_properties}
    tts["no_overwrite"] = assert_no_overwrite(
        binary,
        "synthesize-speech",
        ["", str(tts_path), json.dumps({"text": "must not replace the first result", "voice": "Jasper", "speed": 1.0})],
        tts_path,
    )

    source = output / "source.txt"
    translated = output / "translated.txt"
    source.write_text("Good morning. Thank you for your help.", encoding="utf-8", newline="\n")
    translation = run(binary, "translate-text-en-fr", [str(source), str(translated), ""], timeout=300)
    translated_text = translated.read_text(encoding="utf-8")
    if "bonjour" not in translated_text.casefold():
        raise ValueError(f"English-to-French smoke output lacks expected lexical result: {translated_text!r}")
    translation["source"] = file_record(source)
    translation["output"] = file_record(translated)
    translation["translated_text"] = translated_text
    translation["no_overwrite"] = assert_no_overwrite(
        binary, "translate-text-en-fr", [str(source), str(translated), ""], translated
    )

    diarization_output = output / "diarization.json"
    diarization = run(
        binary,
        "diarize-speakers",
        [str(diarization_audio), str(diarization_output), ""],
        timeout=240,
    )
    result = json.loads(diarization_output.read_text(encoding="utf-8"))
    if result.get("model_pack") != "speaker-diarization-pyannote3-3dspeaker-v1" or not result.get("turns"):
        raise ValueError("diarization inference did not return model-labeled turns")
    diarization["output"] = file_record(diarization_output)
    diarization["turn_count"] = len(result["turns"])
    diarization["speaker_count"] = result["speaker_count"]
    diarization["input"] = file_record(diarization_audio)
    diarization["no_overwrite"] = assert_no_overwrite(
        binary, "diarize-speakers", [str(diarization_audio), str(diarization_output), ""], diarization_output
    )

    return {
        "schema_version": 1,
        "verification": "installed-four-engine-offline-development-overlay-smoke",
        "target": overlay.TARGET,
        "network_isolation": "Linux network namespace, externally traced across this process tree",
        "application": {
            "binary": file_record(binary),
            "overlay_id": manifest["overlay_id"],
            "overlay_asset_bytes": manifest["installed_asset_bytes"],
            "application_plus_overlay_bytes": binary.stat().st_size + manifest["installed_asset_bytes"],
            "overlay_engines": [
                {"id": engine["id"], "installed_bytes": engine["installed_bytes"]}
                for engine in manifest["engines"]
            ],
        },
        "asr": {
            "evaluation": asr,
            "reference_output": file_record(asr_path),
            "verification": "Whisper Tiny English inference with pinned public-domain JFK reference; not multilingual accuracy evidence",
        },
        "pack_verification": verify,
        "tts": {"inference": tts, "quality_limit": "WAV validity is not intelligibility or naturalness evaluation"},
        "translation": {"inference": translation, "quality_limit": "lexical offline smoke is not broad translation-quality validation"},
        "diarization": {"inference": diarization, "quality_limit": "synthetic sequential-speaker smoke is not natural-speech accuracy validation"},
        "acceptance_limitations": [
            "This stages an unsigned internal app payload and model overlay; it does not test an OS installer lifecycle.",
            "All four engines ran through CLI interfaces; no physical audio device or GUI session was tested.",
            "Network-denied status depends on the caller's isolated namespace and traced network syscalls.",
            "RSS values are sampled process-tree resident memory and can miss brief peaks.",
        ],
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--app", type=Path, required=True)
    parser.add_argument("--asr-audio", type=Path, required=True)
    parser.add_argument("--diarization-audio", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    try:
        result = execute(args.app, args.asr_audio, args.diarization_audio, args.output)
    except (OSError, ValueError, RuntimeError, TimeoutError, AssertionError, json.JSONDecodeError) as error:
        print(f"Offline engine overlay smoke failed: {error}", file=sys.stderr)
        return 1
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
