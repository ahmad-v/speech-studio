#!/usr/bin/env python3
"""Compare TTS inference in combined ASR+TTS and TTS-only Linux binaries.

The caller must run this script inside a network-isolated namespace and trace
its descendants. It consumes an already-installed app artifact and never
downloads models or runtime assets.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import wave

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "packaging"))
import offline_engine_overlay as overlay  # noqa: E402


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for block in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def cli(binary: Path, operation: str, args: list[str], *, timeout: int = 240) -> dict:
    started = time.perf_counter()
    result = subprocess.run(
        [str(binary), "--cli", operation, *args],
        cwd=binary.parent,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=timeout,
        check=False,
    )
    return {
        "operation": operation,
        "return_code": result.returncode,
        "wall_seconds": time.perf_counter() - started,
        "stdout": result.stdout[-2000:],
        "stderr": result.stderr[-2000:],
    }


def synthesize(app: Path, name: str, output: Path) -> dict:
    binary = app / overlay.APPLICATION
    verification = cli(binary, "verify-tts-pack", ["", "", ""], timeout=120)
    request = json.dumps({
        "text": "Offline overlay check. The result is twenty twenty six.",
        "voice": "Jasper",
        "speed": 1.0,
    })
    inference = cli(binary, "synthesize-speech", ["", str(output), request])
    audio = None
    if inference["return_code"] == 0 and output.is_file():
        with wave.open(str(output), "rb") as sample:
            properties = {
                "channels": sample.getnchannels(),
                "sample_width_bytes": sample.getsampwidth(),
                "sample_rate_hz": sample.getframerate(),
                "duration_seconds": sample.getnframes() / sample.getframerate(),
            }
        properties.update({"bytes": output.stat().st_size, "sha256": sha256(output)})
        audio = properties
        if (properties["channels"], properties["sample_width_bytes"], properties["sample_rate_hz"]) != (1, 2, 24000):
            raise ValueError(f"{name} returned a malformed TTS WAV: {properties}")
    return {
        "binary_sha256": sha256(binary),
        "pack_verification": verification,
        "synthesis": inference,
        "output_wav": audio,
        "success": verification["return_code"] == 0 and inference["return_code"] == 0 and audio is not None,
    }


def run(combined_app: Path, control_app: Path, prior_asr: Path, output: Path, artifact_digest: str) -> dict:
    # Drop toolchain-specific loader paths before launching either native app.
    os.environ.pop("LD_LIBRARY_PATH", None)
    combined_manifest = overlay.verify_installed_app(combined_app)
    control_manifest = overlay.verify_installed_app(control_app)
    if combined_manifest != control_manifest:
        raise ValueError("A/B applications do not have identical installed overlay manifests")
    if output.exists():
        raise FileExistsError(output)
    output.mkdir(parents=True)

    prior = json.loads(prior_asr.read_text(encoding="utf-8"))
    combined = synthesize(combined_app, "combined-asr-tts", output / "combined.wav")
    control = synthesize(control_app, "tts-only", output / "tts-only.wav")
    both_succeeded = combined["success"] and control["success"]
    only_tts_works = not combined["success"] and control["success"]
    diagnosis = (
        "TTS-only succeeds while combined ASR+TTS fails: reproducible native feature interaction."
        if only_tts_works
        else "Both variants succeeded: initial TTS failure was not reproduced under the controlled environment."
        if both_succeeded
        else "TTS-only control did not succeed; this A/B does not isolate an ASR/TTS interaction."
    )
    report = {
        "schema_version": 1,
        "evaluation": "linux-x64-asr-tts-feature-interaction-ab",
        "target": overlay.TARGET,
        "network_isolation": "caller must provide isolated Linux network namespace; trace covers all descendants",
        "combined_source": {
            "run_id": 46363836958,
            "commit": "20e9833b6c51f1c9780239aad4a82bd3f7d64709",
            "artifact_sha256": artifact_digest,
        },
        "previous_asr_evidence": {
            "model_source_revision": prior.get("model", {}).get("source_revision"),
            "model_sha256": prior.get("model", {}).get("sha256"),
            "fixture_id": prior.get("fixture_id"),
            "scores": prior.get("scores"),
            "inference_runtime": prior.get("runtime"),
        },
        "control_source": {
            "features": "default features plus tts; no asr feature",
            "description": "Built from the same committed Speech Studio source by the hosted workflow",
        },
        "identical_overlay_asset_bytes": combined_manifest["installed_asset_bytes"],
        "tts_pack": next(item for item in combined_manifest["engines"] if item["id"] == "tts-en-us-kitten-nano-v0_8-int8"),
        "combined_asr_tts": combined,
        "tts_only_control": control,
        "diagnosis": diagnosis,
        "scope_limitations": [
            "One Linux x64 TTS request distinguishes this feature interaction only; it is not a general quality evaluation.",
            "CLI inference does not verify the native GUI or physical audio devices.",
            "This is an unsigned staged development payload, not installer lifecycle acceptance.",
            "Network isolation and syscall trace are established by the invoking workflow, not this script alone.",
        ],
    }
    with (output / "ab-results.json").open("x", encoding="utf-8", newline="\n") as destination:
        json.dump(report, destination, ensure_ascii=False, indent=2)
        destination.write("\n")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--combined-app", type=Path, required=True)
    parser.add_argument("--control-app", type=Path, required=True)
    parser.add_argument("--prior-asr", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--artifact-digest", required=True)
    args = parser.parse_args()
    try:
        report = run(args.combined_app, args.control_app, args.prior_asr, args.output, args.artifact_digest)
    except (OSError, ValueError, RuntimeError, TimeoutError, json.JSONDecodeError) as error:
        print(f"Feature A/B failed: {error}", file=sys.stderr)
        return 2
    return 1 if report["diagnosis"].startswith("TTS-only succeeds") else 0


if __name__ == "__main__":
    raise SystemExit(main())
