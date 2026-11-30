#!/usr/bin/env python3
"""Write the Localwright private-engine manifest for the staged TTS worker."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re


def digest(path: Path) -> str:
    value = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            value.update(chunk)
    return value.hexdigest()


def validate_diarization_pack(pack: Path) -> None:
    """Require the staged private pack to match its pinned asset manifest."""
    manifest_path = pack / "manifest.json"
    if manifest_path.is_symlink() or not manifest_path.is_file() or manifest_path.stat().st_size > 32 * 1024:
        raise ValueError("diarization pack manifest is missing, unsafe or oversized")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if (
        manifest.get("schema_version") != 1
        or manifest.get("id") != "speaker-diarization-pyannote3-3dspeaker-v1"
        or manifest.get("engine") != "sherpa-onnx"
        or manifest.get("engine_version") != "2.0.3"
    ):
        raise ValueError("diarization pack identity or engine version is invalid")
    files = manifest.get("files")
    if not isinstance(files, list):
        raise ValueError("diarization pack manifest has no asset list")
    records = {}
    for entry in files:
        if not isinstance(entry, dict):
            raise ValueError("diarization pack asset record is invalid")
        name = entry.get("name")
        if not isinstance(name, str) or Path(name).name != name or name in {"", ".", ".."}:
            raise ValueError("diarization pack contains an unsafe asset path")
        if name in records:
            raise ValueError(f"diarization pack contains a duplicate asset record: {name}")
        records[name] = entry
    required = {
        "segmentation.int8.onnx",
        "speaker-embedding.onnx",
        "LICENSE-pyannote-MIT",
        "LICENSE-3dspeaker-Apache-2.0",
        "MODEL-CARD.md",
    }
    if not required.issubset(records):
        raise ValueError("diarization pack is missing required model or license records")
    for name, record in records.items():
        expected_size = record.get("size_bytes")
        expected_hash = record.get("sha256")
        if (
            not isinstance(expected_size, int)
            or expected_size <= 0
            or not isinstance(expected_hash, str)
            or re.fullmatch(r"[0-9a-f]{64}", expected_hash) is None
        ):
            raise ValueError(f"diarization asset record is invalid: {name}")
        asset = pack / name
        if asset.is_symlink() or not asset.is_file() or asset.stat().st_size != expected_size:
            raise ValueError(f"diarization asset is missing or has an unexpected size: {name}")
        if digest(asset) != expected_hash:
            raise ValueError(f"diarization asset hash mismatch: {name}")


def build(
    app_root: Path,
    worker: Path,
    include_diarization: bool = False,
    include_tts: bool = True,
) -> Path:
    app_root = app_root.resolve(strict=True)
    worker = Path(worker)
    if worker.is_symlink():
        raise ValueError("worker executable must not be a symlink")
    worker = worker.resolve(strict=True)
    try:
        relative = worker.relative_to(app_root).as_posix()
    except ValueError as error:
        raise ValueError("worker executable must be installed inside the application root") from error
    if not worker.is_file():
        raise ValueError("worker must be a regular executable file")
    if os.name != "nt" and not worker.stat().st_mode & 0o111:
        raise ValueError("worker is not executable")
    if not include_tts and not include_diarization:
        raise ValueError("worker manifest must advertise at least one installed capability")
    capabilities = []
    if include_tts:
        capabilities.append({
            "format": "Kitten TTS request JSON / WAV",
            "direction": "text-to-audio",
            "operation": "offline English synthesis",
            "engine": "sherpa-onnx 2.0.3",
            "limitations": "One request per process; English Kitten Nano voices only",
            "fixture": "packaging/tts-model/manifest.json",
        })
    if include_diarization:
        pack = app_root / "engines" / "speaker-diarization-pyannote3-3dspeaker-v1"
        if pack.is_symlink() or not pack.is_dir():
            raise ValueError("diarization capability requires an installed model pack")
        validate_diarization_pack(pack)
        capabilities.append({
            "format": "bounded mono PCM16 WAV / JSON diarization result",
            "direction": "audio-to-recording-local-speaker-turns",
            "operation": "offline speaker diarization",
            "engine": "sherpa-onnx 2.0.3",
            "limitations": "Up to 10 minutes at 16 kHz; labels distinguish clusters within this recording and do not identify people",
            "fixture": "packaging/diarization/manifest.json",
        })
    manifest = {
        "schema_version": 1,
        "engines": [{
            "id": "speech-studio-sherpa-worker",
            "version": "sherpa-onnx-2.0.3-worker-v2",
            "executable": relative,
            "sha256": digest(worker),
            "license": "MIT OR Apache-2.0",
            "capabilities": capabilities,
            "timeout_ms": 600000,
            "max_stdin_bytes": 8704,
            "max_stdout_bytes": 16777216,
            "max_stderr_bytes": 16384,
            "environment_allowlist": [],
            "health_check_args": ["health"],
        }],
    }
    engines = app_root / "engines"
    if engines.is_symlink() or (engines.exists() and not engines.is_dir()):
        raise ValueError("application engines path must be a regular directory")
    engines.mkdir(exist_ok=True)
    output = engines / "manifest.json"
    if output.exists() or output.is_symlink():
        raise FileExistsError(output)
    with output.open("x", encoding="utf-8", newline="\n") as stream:
        stream.write(json.dumps(manifest, indent=2) + "\n")
    return output


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("app_root", type=Path)
    parser.add_argument("worker", type=Path)
    parser.add_argument("--include-diarization", action="store_true")
    parser.add_argument("--diarization-only", action="store_true")
    args = parser.parse_args()
    try:
        path = build(
            args.app_root,
            args.worker,
            include_diarization=args.include_diarization,
            include_tts=not args.diarization_only,
        )
    except (OSError, ValueError) as error:
        parser.error(str(error))
    print(path)


if __name__ == "__main__":
    main()
