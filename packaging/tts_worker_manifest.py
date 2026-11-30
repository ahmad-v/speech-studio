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


def build(app_root: Path, worker: Path) -> Path:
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
    manifest = {
        "schema_version": 1,
        "engines": [{
            "id": "speech-studio-tts-worker",
            "version": "sherpa-onnx-2.0.3-worker-v1",
            "executable": relative,
            "sha256": digest(worker),
            "license": "MIT OR Apache-2.0",
            "capabilities": [{
                "format": "Kitten TTS request JSON / WAV",
                "direction": "text-to-audio",
                "operation": "offline English synthesis",
                "engine": "sherpa-onnx 2.0.3",
                "limitations": "One request per process; English Kitten Nano voices only",
                "fixture": "packaging/tts-model/manifest.json",
            }],
            "timeout_ms": 300000,
            "max_stdin_bytes": 8704,
            "max_stdout_bytes": 4096,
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
    args = parser.parse_args()
    try:
        path = build(args.app_root, args.worker)
    except (OSError, ValueError) as error:
        parser.error(str(error))
    print(path)


if __name__ == "__main__":
    main()
