#!/usr/bin/env python3
"""Write the Localwright private-engine manifest for the staged TTS worker."""
import argparse
import hashlib
import json
import os
from pathlib import Path


def digest(path: Path) -> str:
    value = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            value.update(chunk)
    return value.hexdigest()


def build(app_root: Path, worker: Path, include_diarization: bool = False) -> Path:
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
    capabilities = [{
        "format": "Kitten TTS request JSON / WAV",
        "direction": "text-to-audio",
        "operation": "offline English synthesis",
        "engine": "sherpa-onnx 2.0.3",
        "limitations": "One request per process; English Kitten Nano voices only",
        "fixture": "packaging/tts-model/manifest.json",
    }]
    if include_diarization:
        pack = app_root / "engines" / "speaker-diarization-pyannote3-3dspeaker-v1"
        manifest_path = pack / "manifest.json"
        if pack.is_symlink() or manifest_path.is_symlink() or not manifest_path.is_file():
            raise ValueError("diarization capability requires an installed model pack")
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
    args = parser.parse_args()
    try:
        path = build(args.app_root, args.worker, args.include_diarization)
    except (OSError, ValueError) as error:
        parser.error(str(error))
    print(path)


if __name__ == "__main__":
    main()
