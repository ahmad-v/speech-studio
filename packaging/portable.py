#!/usr/bin/env python3
"""Build and smoke-test an unsigned portable development bundle."""
import argparse
import hashlib
import json
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
import zipfile
import wave
from pathlib import Path

from dependency_notices import collect
from package import CFG, R, TARGETS, check_binary, payload, validate_host
from tts_model_pack import MANIFEST as TTS_MANIFEST, verify_pack_directory
from tts_worker_manifest import build as write_tts_worker_manifest
from whisper_model_pack import DEFAULT_MODEL, MANIFESTS, load_manifest, stage_model


def child_peak_rss_kib():
    """Return the maximum reaped child RSS where the host exposes it.

    Python reports Linux values in KiB and macOS values in bytes. This is a
    process high-water mark for the synthesis subprocesses, not an OS quota or
    a sampled process-tree measurement. Windows does not expose RUSAGE_CHILDREN.
    """
    try:
        import resource

        peak = resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss
    except (ImportError, AttributeError, OSError):
        return None
    if peak <= 0:
        return None
    return int(peak / 1024) if sys.platform == "darwin" else int(peak)


def verify_tts_portable_pack(command, cwd, target):
    verified = subprocess.run(
        [command, "--cli", "verify-tts-pack", "", "", ""],
        cwd=cwd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
        timeout=60,
    )
    if "Verified" not in verified.stdout:
        raise SystemExit("Packaged TTS model did not pass application SHA-256 verification")

    cases = (
        ("Jasper", 0.75, "Dr. Ada measured 3.14 volts at 10:30."),
        ("Bella", 1.0, "Café is ready! Résumé, naïve, and déjà vu."),
        ("Bruno", 1.5, "The total is 42, then 2026, and finally 0.75."),
        ("Luna", 0.75, "Please wait... then continue; carefully."),
        ("Hugo", 1.0, "A.C. testing uses 120 volts at 60 Hz."),
        ("Rosie", 1.5, "Unicode test: Grüße, mañana, and Ελληνικά."),
        ("Leo", 0.75, "One, two, three: 1, 2, 3."),
        ("Kiki", 1.0, "Punctuation?! Numbers: $19.99, 3/4, and 21st."),
    )
    results = []
    with tempfile.TemporaryDirectory(prefix="speech-tts-voices-") as directory:
        output_root = Path(directory)
        for voice, speed, text in cases:
            output = output_root / f"{voice.lower()}.wav"
            request = json.dumps({"text": text, "voice": voice, "speed": speed}, ensure_ascii=False)
            started = time.perf_counter()
            process = subprocess.run(
                [command, "--cli", "synthesize-speech", "", output, request],
                cwd=cwd,
                capture_output=True,
                text=True,
                encoding="utf-8",
                check=True,
                timeout=180,
            )
            wall_seconds = time.perf_counter() - started
            if not output.is_file() or output.stat().st_size <= 44:
                raise SystemExit(f"Packaged TTS {voice} case wrote no audio: {process.stderr}")
            maximum_wav_bytes = 44 + (180 * 24_000 * 2)
            if output.stat().st_size > maximum_wav_bytes:
                raise SystemExit(f"Packaged TTS {voice} case exceeded the 180-second WAV bound")
            with wave.open(str(output), "rb") as sample:
                if (sample.getnchannels(), sample.getsampwidth(), sample.getframerate()) != (1, 2, 24000):
                    raise SystemExit(f"Packaged TTS {voice} case returned an unexpected WAV format")
                duration_seconds = sample.getnframes() / sample.getframerate()
                if not 0 < duration_seconds <= 180:
                    raise SystemExit(f"Packaged TTS {voice} case returned an invalid duration")
            results.append({
                "voice": voice,
                "speed": speed,
                "input_utf8_bytes": len(text.encode("utf-8")),
                "wall_seconds": wall_seconds,
                "audio_duration_seconds": duration_seconds,
                "real_time_factor": wall_seconds / duration_seconds,
                "wav_bytes": output.stat().st_size,
            })
            if voice == "Jasper":
                with output.open("rb") as audio_file:
                    digest_before = hashlib.file_digest(audio_file, "sha256").hexdigest()
                duplicate = subprocess.run(
                    [command, "--cli", "synthesize-speech", "", output, request],
                    cwd=cwd,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    check=False,
                    timeout=30,
                )
                with output.open("rb") as audio_file:
                    digest_after = hashlib.file_digest(audio_file, "sha256").hexdigest()
                if duplicate.returncode == 0 or digest_after != digest_before:
                    raise SystemExit("TTS output collision did not preserve the existing WAV")
    peak_rss = child_peak_rss_kib()
    report = {
        "schema_version": 1,
        "verification": "extracted offline development pack synthesis smoke and performance",
        "target": target,
        "host_platform": sys.platform,
        "model_pack": TTS_MANIFEST["id"],
        "model_revision": TTS_MANIFEST["model_revision"],
        "model_manifest_sha256": hashlib.sha256(
            json.dumps(TTS_MANIFEST, sort_keys=True, separators=(",", ":")).encode("utf-8")
        ).hexdigest(),
        "engine_version": TTS_MANIFEST["engine_version"],
        "voices": results,
        "peak_child_rss_kib": peak_rss,
        "memory_measurement": (
            "Python RUSAGE_CHILDREN maximum RSS across reaped CLI child processes; "
            "Linux values converted from KiB where needed; not a sampled process-tree bound"
            if peak_rss is not None
            else "not available on this host"
        ),
        "existing_output_preservation": "passed",
        "audio_quality": "not evaluated; WAV validity and runtime are not intelligibility or naturalness metrics",
    }
    print(json.dumps(report, ensure_ascii=False))
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--target", choices=TARGETS, required=True)
    parser.add_argument("--binary", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument(
        "--whisper-model",
        type=Path,
        help="previously obtained local model for an ASR-enabled build",
    )
    parser.add_argument(
        "--whisper-model-id",
        choices=tuple(MANIFESTS),
        default=DEFAULT_MODEL,
        help="pinned model variant to package with --whisper-model",
    )
    parser.add_argument(
        "--tts-pack",
        type=Path,
        help="previously assembled, verified offline Kitten voice pack directory",
    )
    parser.add_argument(
        "--tts-worker",
        type=Path,
        help="separately linked private Sherpa worker for --tts-pack",
    )
    args = parser.parse_args()
    if args.whisper_model_id != DEFAULT_MODEL and not args.whisper_model:
        parser.error("--whisper-model-id requires --whisper-model")
    if bool(args.tts_pack) != bool(args.tts_worker):
        parser.error("--tts-pack and --tts-worker must be supplied together")

    validate_host(args.target)
    name = CFG["name"]
    windows = "windows" in args.target
    executable = name + (".exe" if windows else "")
    if args.binary.name != executable or not args.binary.is_file():
        parser.error(f"--binary must point to the built {executable}")
    check_binary(args.binary, args.target)

    manifest, _ = load_manifest(args.whisper_model_id)
    editions = []
    if args.whisper_model:
        editions.append(f"asr-{manifest['id']}")
    if args.tts_pack:
        try:
            verify_pack_directory(args.tts_pack)
        except (OSError, ValueError) as error:
            parser.error(str(error))
        editions.append(f"tts-{TTS_MANIFEST['id']}")
        if not args.tts_worker.is_file():
            parser.error("--tts-worker must point to a built private worker executable")
        check_binary(args.tts_worker, args.target)
    edition = f"preview-{'-'.join(editions)}" if editions else "preview"
    stem = f"{name}-{CFG['package_version']}-{args.target}-{edition}"
    with tempfile.TemporaryDirectory(prefix="studio-portable-") as directory:
        temp = Path(directory)
        bundle = temp / name
        payload(bundle, args.binary)
        if args.whisper_model:
            try:
                _, manifest = stage_model(args.whisper_model, bundle, args.whisper_model_id)
            except (OSError, ValueError) as error:
                parser.error(str(error))
        if args.tts_pack:
            worker_name = "speech-studio-tts-worker.exe" if windows else "speech-studio-tts-worker"
            worker_destination = bundle / worker_name
            shutil.copy2(args.tts_worker, worker_destination)
            if not windows:
                worker_destination.chmod(worker_destination.stat().st_mode | 0o111)
            write_tts_worker_manifest(bundle, worker_destination)
            destination = bundle / "engines" / TTS_MANIFEST["id"]
            shutil.copytree(args.tts_pack, destination)
            verify_pack_directory(destination)
        features = tuple(
            feature
            for feature, enabled in (("asr", bool(args.whisper_model)), ("tts", bool(args.tts_pack)))
            if enabled
        )
        collect(R, bundle, args.target, args.binary, features=features)
        payload_status = (
            "Unsigned portable development build. Launch the application in this directory.\n"
        )
        if args.whisper_model:
            model_name = manifest.get("model_family", "Tiny English")
            payload_status += (
                f"Includes the pinned {model_name} ASR model. "
                "Platform libraries may be required.\n"
            )
        if args.tts_pack:
            payload_status += (
                "Includes the pinned Kitten Nano English text-to-speech pack. "
                "Synthesis runs locally without network access.\n"
            )
        if not args.whisper_model and not args.tts_pack:
            payload_status += (
                "This bundle contains no private engines or speech model. "
                "Platform libraries may be required.\n"
            )
        (bundle / "PAYLOAD_STATUS.txt").write_text(payload_status, encoding="utf-8")
        extracted = temp / "extracted preview"
        if windows:
            archive = temp / f"{stem}.zip"
            with zipfile.ZipFile(archive, "x", zipfile.ZIP_DEFLATED, strict_timestamps=False) as output:
                for path in sorted(bundle.rglob("*")):
                    if path.is_file():
                        output.write(path, path.relative_to(temp).as_posix())
            with zipfile.ZipFile(archive) as output:
                output.extractall(extracted)
        else:
            archive = temp / f"{stem}.tar.gz"
            with tarfile.open(archive, "x:gz") as output:
                output.add(bundle, arcname=name)
            with tarfile.open(archive) as output:
                output.extractall(extracted, filter="data")

        command = (extracted / name / executable).resolve()
        check_binary(command, args.target)
        result = subprocess.run(
            [command, "--cli", "--help"],
            cwd=extracted,
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=True,
            timeout=30,
        )
        if "Usage: --cli OP INPUT OUTPUT PARAMETER" not in result.stdout:
            raise SystemExit("Packaged CLI help did not return the expected usage text")

        has_asr = any(line.startswith("transcribe:") for line in result.stdout.splitlines())
        if has_asr != bool(args.whisper_model):
            raise SystemExit(
                "ASR-enabled binary and private speech model must be supplied together"
            )
        help_tts = any(line.startswith("synthesize-speech:") for line in result.stdout.splitlines())
        if help_tts != bool(args.tts_pack):
            raise SystemExit("TTS-enabled binary and private speech pack must be supplied together")
        tts_report = None
        if args.tts_pack:
            tts_report = verify_tts_portable_pack(command, command.parent, args.target)
        if args.whisper_model:
            installed = extracted / name / "engines" / manifest["id"] / manifest["file"]
            with installed.open("rb") as model:
                if hashlib.file_digest(model, "sha256").hexdigest() != manifest["sha256"]:
                    raise SystemExit("Packaged model failed SHA-256 verification")

        with archive.open("rb") as source:
            digest = hashlib.file_digest(source, "sha256").hexdigest()
        args.output.mkdir(parents=True, exist_ok=False)
        shutil.copy2(archive, args.output / archive.name)
        (args.output / "SHA256SUMS").write_text(
            f"{digest}  {archive.name}\n", encoding="ascii"
        )
        if tts_report is not None:
            tts_report["archive"] = {
                "filename": archive.name,
                "sha256": digest,
                "compressed_bytes": archive.stat().st_size,
                "extracted_bytes": sum(
                    path.stat().st_size
                    for path in bundle.rglob("*")
                    if path.is_file()
                ),
            }
            (args.output / "TTS_PERFORMANCE_SMOKE.json").write_text(
                json.dumps(tts_report, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )


if __name__ == "__main__":
    main()
