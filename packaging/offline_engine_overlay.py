#!/usr/bin/env python3
"""Assemble and install a hash-verified offline engine overlay beside Speech Studio.

This manages model assets only. It does not create an OS installer or establish
clean-host dependency, installer-upgrade, or release acceptance.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import zipfile

ROOT = Path(__file__).resolve().parents[1]
PACKAGING = ROOT / "packaging"
sys.path.insert(0, str(PACKAGING))

import diarization_pack  # noqa: E402
import install_whisper_model_pack  # noqa: E402
import translation_model_pack  # noqa: E402
import tts_model_pack  # noqa: E402
from package import check_binary  # noqa: E402
from whisper_model_pack import (  # noqa: E402
    canonical_text_bytes,
    load_manifest as load_whisper_manifest,
)

TARGET = "x86_64-unknown-linux-gnu"
APPLICATION = "speech-studio"
OVERLAY_ID = "speech-studio-offline-engines-linux-x64-v1"
MAX_OVERLAY_BYTES = 600 * 1024 * 1024
WHISPER_ID = "whisper-tiny-en"
ENGINE_IDS = (
    WHISPER_ID,
    tts_model_pack.MANIFEST["id"],
    translation_model_pack.PACK_ID,
    diarization_pack.MANIFEST["id"],
)
MANIFEST_NAME = "OFFLINE_ENGINE_OVERLAY.json"


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def checked_tree(root: Path, files: dict[str, tuple[int, str]]) -> list[dict]:
    """Require an exact regular-file tree and verify every pinned file."""
    if root.is_symlink() or not root.is_dir():
        raise ValueError(f"engine pack is not a real directory: {root}")
    expected = set(files) | {"manifest.json"}
    actual: set[str] = set()
    for path in root.rglob("*"):
        relative = path.relative_to(root).as_posix()
        metadata = path.lstat()
        if metadata.st_mode & 0o170000 == 0o120000:
            raise ValueError(f"engine pack contains a symlink: {relative}")
        if path.is_dir():
            continue
        if not path.is_file():
            raise ValueError(f"engine pack contains a non-regular entry: {relative}")
        actual.add(relative)
    if actual != expected:
        raise ValueError(f"engine pack file set differs from its pinned manifest: {root.name}")
    results = []
    for name, (size, expected_hash) in files.items():
        path = root / name
        if path.stat().st_size != size or sha256(path) != expected_hash:
            raise ValueError(f"engine asset failed pinned size/SHA-256 validation: {root.name}/{name}")
        results.append({"name": name, "size_bytes": size, "sha256": expected_hash})
    manifest = root / "manifest.json"
    if manifest.is_symlink() or not manifest.is_file():
        raise ValueError(f"engine manifest is not a regular file: {root.name}")
    results.append({"name": "manifest.json", "size_bytes": manifest.stat().st_size, "sha256": sha256(manifest)})
    return sorted(results, key=lambda item: item["name"])


def verify_whisper(root: Path) -> list[dict]:
    manifest, manifest_path = load_whisper_manifest(WHISPER_ID)
    files = {
        manifest["file"]: (manifest["bytes"], manifest["sha256"]),
        "LICENSE-MIT": (
            (PACKAGING / "whisper-model" / "LICENSE-MIT").stat().st_size,
            sha256(PACKAGING / "whisper-model" / "LICENSE-MIT"),
        ),
    }
    result = checked_tree(root, files)
    if (root / "manifest.json").read_bytes() != canonical_text_bytes(manifest_path):
        raise ValueError("Whisper manifest differs from the repository's pinned copy")
    return result


def verify_tts(root: Path) -> list[dict]:
    tts_model_pack.verify_pack_directory(root)
    files = {
        item["name"]: (item["size_bytes"], item["sha256"])
        for item in tts_model_pack.MANIFEST["files"]
    }
    return checked_tree(root, files)


def verify_translation(root: Path) -> list[dict]:
    translation_model_pack.verify_pack_files(root)
    expected = translation_model_pack.expected_manifest()
    if json.loads((root / "manifest.json").read_text(encoding="utf-8")) != expected:
        raise ValueError("Translation manifest differs from the pinned repository manifest")
    files = {
        name: pin
        for name, pin in {
            **translation_model_pack.PACK_ASSETS,
            **translation_model_pack.PACK_NOTICES,
        }.items()
    }
    return checked_tree(root, files)


def verify_diarization(root: Path) -> list[dict]:
    expected_manifest = diarization_pack.MANIFEST
    if json.loads((root / "manifest.json").read_text(encoding="utf-8")) != expected_manifest:
        raise ValueError("Diarization manifest differs from the pinned repository manifest")
    files = {
        item["name"]: (item["size_bytes"], item["sha256"])
        for item in expected_manifest["files"]
    }
    return checked_tree(root, files)


def inventory(engines: Path) -> list[dict]:
    verifiers = {
        WHISPER_ID: verify_whisper,
        tts_model_pack.MANIFEST["id"]: verify_tts,
        translation_model_pack.PACK_ID: verify_translation,
        diarization_pack.MANIFEST["id"]: verify_diarization,
    }
    if engines.is_symlink() or not engines.is_dir():
        raise ValueError("overlay engines directory must be a real directory")
    children = list(engines.iterdir())
    # Localwright keeps its executable manifest beside the private worker,
    # under the same `engines/` root used by model packs. It is metadata, not
    # a fifth engine pack.
    actual_ids = {item.name for item in children if item.name != "manifest.json"}
    if actual_ids != set(ENGINE_IDS):
        raise ValueError("overlay must contain exactly the four pinned engine packs")
    worker_manifest = engines / "manifest.json"
    if worker_manifest.exists() or worker_manifest.is_symlink():
        verify_tts_worker_manifest(engines)
    records = []
    total = 0
    for engine_id in ENGINE_IDS:
        path = engines / engine_id
        files = verifiers[engine_id](path)
        size = sum(item["size_bytes"] for item in files)
        total += size
        records.append({"id": engine_id, "installed_bytes": size, "files": files})
    if total > MAX_OVERLAY_BYTES:
        raise ValueError(f"offline overlay exceeds {MAX_OVERLAY_BYTES} byte storage budget")
    return records


def verify_tts_worker_manifest(engines: Path) -> dict:
    """Verify the Localwright descriptor and hash for the isolated TTS worker."""
    manifest_path = engines / "manifest.json"
    if manifest_path.is_symlink() or not manifest_path.is_file() or manifest_path.stat().st_size > 2 * 1024 * 1024:
        raise ValueError("Localwright TTS worker manifest is missing, linked, or too large")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if not isinstance(manifest, dict):
        raise ValueError("Localwright TTS worker manifest has an unsupported schema")
    entries = manifest.get("engines")
    if (
        manifest.get("schema_version") != 1
        or not isinstance(entries, list)
        or len(entries) != 1
        or not isinstance(entries[0], dict)
    ):
        raise ValueError("Localwright TTS worker manifest has an unsupported schema")
    worker = entries[0]
    if (
        worker.get("id") != "speech-studio-sherpa-worker"
        or worker.get("version") != "sherpa-onnx-2.0.3-worker-v2"
        or not isinstance(worker.get("executable"), str)
    ):
        raise ValueError("Localwright TTS worker descriptor is not the pinned worker")
    from pathlib import PurePosixPath

    relative = PurePosixPath(worker["executable"])
    if relative.is_absolute() or not relative.parts or any(part in ("", ".", "..") for part in relative.parts):
        raise ValueError("Localwright TTS worker path is unsafe")
    app_root = engines.parent
    worker_path = app_root.joinpath(*relative.parts)
    try:
        worker_path.relative_to(app_root)
    except ValueError as error:
        raise ValueError("Localwright TTS worker path escapes the application") from error
    current = app_root
    for component in relative.parts:
        current = current / component
        if current.is_symlink():
            raise ValueError("Localwright TTS worker path contains a symlink")
    if not worker_path.is_file():
        raise ValueError("Localwright TTS worker executable is missing, linked, or not a file")
    if not os.name == "nt" and not worker_path.stat().st_mode & 0o111:
        raise ValueError("Localwright TTS worker executable is not executable")
    expected_hash = worker.get("sha256")
    if not isinstance(expected_hash, str) or sha256(worker_path) != expected_hash:
        raise ValueError("Localwright TTS worker executable failed SHA-256 verification")
    if worker.get("health_check_args") != ["health"]:
        raise ValueError("Localwright TTS worker health check does not match the supported protocol")
    return manifest


def _install_source_packs(
    candidate: Path,
    whisper_pack: Path,
    tts_pack: Path,
    translation_pack: Path,
    diarization_pack_dir: Path,
) -> None:
    candidate.mkdir(parents=True, exist_ok=False)
    # The Whisper installer requires an app executable to anchor application-relative paths.
    executable = candidate / APPLICATION
    executable.write_bytes(b"staging marker; replaced by the verified app at install time")
    whisper_manifest, whisper_manifest_path = load_whisper_manifest(WHISPER_ID)
    install_whisper_model_pack.install_pack(
        whisper_pack,
        candidate,
        whisper_manifest,
        canonical_text_bytes(whisper_manifest_path),
        canonical_text_bytes(PACKAGING / "whisper-model" / "LICENSE-MIT"),
    )
    tts_model_pack.verify_pack_directory(tts_pack)
    tts_destination = candidate / "engines" / tts_model_pack.MANIFEST["id"]
    if tts_destination.exists() or tts_destination.is_symlink():
        raise FileExistsError(tts_destination)
    shutil.copytree(tts_pack, tts_destination, symlinks=False)
    translation_model_pack.install_pack(translation_pack, candidate)
    diarization_destination = candidate / "engines" / diarization_pack.MANIFEST["id"]
    if diarization_destination.exists() or diarization_destination.is_symlink():
        raise FileExistsError(diarization_destination)
    verify_diarization(diarization_pack_dir)
    shutil.copytree(diarization_pack_dir, diarization_destination, symlinks=False)
    executable.unlink()


def assemble(args: argparse.Namespace) -> Path:
    output = args.output
    if output.exists() or output.is_symlink():
        raise FileExistsError(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".speech-offline-overlay-", dir=output.parent) as name:
        temporary = Path(name)
        candidate = temporary / "candidate-app"
        _install_source_packs(
            candidate,
            args.whisper_pack,
            args.tts_pack,
            args.translation_pack,
            args.diarization_pack,
        )
        records = inventory(candidate / "engines")
        stage = temporary / "overlay"
        stage.mkdir()
        shutil.move(str(candidate / "engines"), stage / "engines")
        manifest = {
            "schema_version": 1,
            "overlay_id": OVERLAY_ID,
            "target": TARGET,
            "created_by": "Speech Studio offline engine overlay workflow",
            "redistribution_note": "Internal unsigned development overlay. Preserve all included engine/model licenses and notices.",
            "engines": records,
            "installed_asset_bytes": sum(item["installed_bytes"] for item in records),
        }
        (stage / MANIFEST_NAME).write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n"
        )
        (stage / "README.txt").write_text(
            "Speech Studio offline engine overlay for native Linux x64.\n"
            "Install beside an existing native Speech Studio application with the reviewed overlay installer.\n"
            "Contains Whisper Tiny English, Kitten Nano + CMUdict, Marian English-to-French, and speaker diarization.\n"
            "This is an unsigned internal development asset pack, not an application installer or release.\n"
            "See each engines/* directory for its pinned manifest, model card and license notices.\n",
            encoding="utf-8",
            newline="\n",
        )
        inventory(stage / "engines")
        os.rename(stage, output)
    return output


def verify_overlay(overlay: Path) -> dict:
    if overlay.is_symlink() or not overlay.is_dir():
        raise ValueError("overlay must be a real directory")
    manifest_path = overlay / MANIFEST_NAME
    if manifest_path.is_symlink() or not manifest_path.is_file() or manifest_path.stat().st_size > 2 * 1024 * 1024:
        raise ValueError("overlay manifest is missing, linked, or too large")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if (
        manifest.get("schema_version") != 1
        or manifest.get("overlay_id") != OVERLAY_ID
        or manifest.get("target") != TARGET
        or [item.get("id") for item in manifest.get("engines", [])] != list(ENGINE_IDS)
    ):
        raise ValueError("overlay metadata does not match the supported native Linux x64 pack set")
    _verify_installed_manifest(manifest, overlay / "engines")
    expected_files = {MANIFEST_NAME, "README.txt"}
    actual_files = {item.name for item in overlay.iterdir()}
    if actual_files != expected_files | {"engines"}:
        raise ValueError("overlay contains unexpected top-level entries")
    return manifest


def _verify_installed_manifest(manifest: dict, engines: Path) -> dict:
    if (
        manifest.get("schema_version") != 1
        or manifest.get("overlay_id") != OVERLAY_ID
        or manifest.get("target") != TARGET
        or [item.get("id") for item in manifest.get("engines", [])] != list(ENGINE_IDS)
    ):
        raise ValueError("installed engine manifest does not match supported Linux x64 packs")
    records = inventory(engines)
    if records != manifest["engines"] or sum(item["installed_bytes"] for item in records) != manifest.get("installed_asset_bytes"):
        raise ValueError("installed engine manifest does not match verified assets")
    return manifest


def verify_installed_app(app: Path) -> dict:
    """Verify the engines after installation beside an app with other files."""
    if app.is_symlink() or not app.is_dir():
        raise ValueError("installed application must be a real directory")
    executable = app / APPLICATION
    if executable.is_symlink() or not executable.is_file():
        raise ValueError("installed application binary is missing or linked")
    check_binary(executable, TARGET)
    manifest_path = app / MANIFEST_NAME
    if manifest_path.is_symlink() or not manifest_path.is_file() or manifest_path.stat().st_size > 2 * 1024 * 1024:
        raise ValueError("installed engine manifest is missing, linked, or too large")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    installed = _verify_installed_manifest(manifest, app / "engines")
    verify_tts_worker_manifest(app / "engines")
    return installed


def install(args: argparse.Namespace) -> dict:
    app = args.app_dir
    if app.is_symlink() or not app.is_dir():
        raise ValueError("application directory must be an existing real directory")
    executable = app / APPLICATION
    if executable.is_symlink() or not executable.is_file():
        raise ValueError("application directory must contain a regular Speech Studio executable")
    check_binary(executable, TARGET)
    if (app / "engines").exists() or (app / "engines").is_symlink():
        raise FileExistsError(app / "engines")
    manifest_destination = app / MANIFEST_NAME
    if manifest_destination.exists() or manifest_destination.is_symlink():
        raise FileExistsError(manifest_destination)
    manifest = verify_overlay(args.overlay)
    app_resolved = app.resolve(strict=True)
    if args.overlay.resolve(strict=True) == app_resolved or app_resolved in args.overlay.resolve(strict=True).parents:
        raise ValueError("overlay source must be outside the target application directory")
    with tempfile.TemporaryDirectory(prefix=".speech-engine-overlay-install-", dir=app.parent) as name:
        temporary = Path(name)
        staged_engines = temporary / "engines"
        shutil.copytree(args.overlay / "engines", staged_engines, symlinks=False)
        staged_records = inventory(staged_engines)
        if staged_records != manifest["engines"]:
            raise ValueError("staged engine files changed during installation")
        # Exclusive mkdir reserves the destination without replacing a path
        # created concurrently. The target is a closed staged application, so
        # moving verified engine directories into that reserved tree is safe.
        installed_engines = app / "engines"
        installed_engines.mkdir(exist_ok=False)
        manifest_published = False
        temporary_manifest = None
        try:
            for engine_id in ENGINE_IDS:
                os.rename(staged_engines / engine_id, installed_engines / engine_id)
            with tempfile.NamedTemporaryFile(
                mode="w", encoding="utf-8", newline="\n",
                prefix=f".{MANIFEST_NAME}.", suffix=".partial", dir=app, delete=False,
            ) as output:
                temporary_manifest = Path(output.name)
                json.dump(manifest, output, ensure_ascii=False, indent=2)
                output.write("\n")
            # A hard link provides atomic no-overwrite publication on the same
            # filesystem; rename would replace a concurrently created manifest.
            os.link(temporary_manifest, manifest_destination)
            manifest_published = True
        except BaseException:
            shutil.rmtree(installed_engines, ignore_errors=True)
            if manifest_published:
                manifest_destination.unlink(missing_ok=True)
            raise
        finally:
            if temporary_manifest is not None:
                temporary_manifest.unlink(missing_ok=True)
    return {
        "schema_version": 1,
        "target": TARGET,
        "application_sha256": sha256(executable),
        "application_bytes": executable.stat().st_size,
        "overlay_id": manifest["overlay_id"],
        "engine_count": len(manifest["engines"]),
        "engine_bytes": manifest["installed_asset_bytes"],
        "installed_bytes": executable.stat().st_size + manifest["installed_asset_bytes"],
        "overwrite_policy": "passed: application engines path and overlay manifest were absent; publication is no-overwrite",
        "engines": manifest["engines"],
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="action", required=True)
    build = subparsers.add_parser("assemble", help="assemble the four pinned model/engine packs")
    build.add_argument("output", type=Path)
    build.add_argument("--whisper-pack", type=Path, required=True)
    build.add_argument("--tts-pack", type=Path, required=True)
    build.add_argument("--translation-pack", type=Path, required=True)
    build.add_argument("--diarization-pack", type=Path, required=True)
    install_parser = subparsers.add_parser("install", help="install the overlay beside a native Linux x64 app")
    install_parser.add_argument("--app-dir", type=Path, required=True)
    install_parser.add_argument("--overlay", type=Path, required=True)
    args = parser.parse_args()
    try:
        if args.action == "assemble":
            print(assemble(args))
        else:
            print(json.dumps(install(args), ensure_ascii=False, indent=2))
    except (OSError, ValueError, KeyError, json.JSONDecodeError, zipfile.BadZipFile) as error:
        parser.error(str(error))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
