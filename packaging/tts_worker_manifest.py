#!/usr/bin/env python3
"""Write the Localwright private-engine manifest for the staged TTS worker."""
import argparse
import hashlib
import json
import os
from pathlib import Path

PINNED_DIARIZATION_MANIFEST = json.loads(
    (Path(__file__).resolve().parent / "diarization" / "manifest.json").read_text(encoding="utf-8")
)
MAX_DIARIZATION_MANIFEST_BYTES = 32 * 1024


def digest(path: Path) -> str:
    value = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            value.update(chunk)
    return value.hexdigest()


def validate_diarization_pack(pack: Path, expected_manifest=None) -> None:
    """Verify the staged assets against the reviewed repository manifest."""
    if expected_manifest is None:
        expected_manifest = PINNED_DIARIZATION_MANIFEST
    manifest_path = pack / "manifest.json"
    if (
        pack.is_symlink()
        or not pack.is_dir()
        or manifest_path.is_symlink()
        or not manifest_path.is_file()
        or manifest_path.stat().st_size > MAX_DIARIZATION_MANIFEST_BYTES
    ):
        raise ValueError("diarization pack manifest is missing, unsafe or oversized")
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (UnicodeError, json.JSONDecodeError) as error:
        raise ValueError("diarization pack manifest is invalid JSON") from error
    if manifest != expected_manifest:
        raise ValueError("diarization pack manifest does not match the reviewed manifest")
    if (
        expected_manifest.get("schema_version") != 1
        or expected_manifest.get("id") != pack.name
        or expected_manifest.get("engine") != "sherpa-onnx"
        or expected_manifest.get("engine_version") != "2.0.3"
    ):
        raise ValueError("diarization pack identity or engine version is invalid")
    files = expected_manifest.get("files")
    if not isinstance(files, list):
        raise ValueError("diarization pack manifest has no asset list")
    records = {}
    for entry in files:
        if not isinstance(entry, dict):
            raise ValueError("diarization pack asset record is invalid")
        name = entry.get("name")
        if (
            not isinstance(name, str)
            or Path(name).name != name
            or "\\" in name
            or name in {"", ".", ".."}
        ):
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
    if set(records) != required:
        raise ValueError("diarization pack has missing or unexpected model/license records")
    expected_entries = {"manifest.json", *records}
    seen = set()
    for name, record in records.items():
        expected_size = record.get("size_bytes")
        expected_hash = record.get("sha256")
        if (
            type(expected_size) is not int
            or expected_size <= 0
            or not isinstance(expected_hash, str)
            or len(expected_hash) != 64
            or any(character not in "0123456789abcdef" for character in expected_hash)
        ):
            raise ValueError(f"diarization asset record is invalid: {name}")
    try:
        for entry in pack.iterdir():
            if entry.name not in expected_entries:
                raise ValueError("diarization pack has missing or unexpected entries")
            if entry.is_symlink() or not entry.is_file():
                raise ValueError(f"diarization asset is not a regular file: {entry.name}")
            seen.add(entry.name)
            if entry.name == "manifest.json":
                continue
            record = records[entry.name]
            if entry.stat().st_size != record["size_bytes"]:
                raise ValueError(f"diarization asset has an unexpected size: {entry.name}")
            if digest(entry) != record["sha256"]:
                raise ValueError(f"diarization asset hash mismatch: {entry.name}")
    except OSError as error:
        raise ValueError("could not inspect installed diarization assets") from error
    if seen != expected_entries:
        raise ValueError("diarization pack has missing or unexpected entries")


def build(
    app_root: Path,
    worker: Path,
    include_diarization: bool = False,
    include_tts: bool = True,
    *,
    _expected_diarization_manifest=None,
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
        validate_diarization_pack(pack, _expected_diarization_manifest)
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
