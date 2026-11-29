#!/usr/bin/env python3
"""Fetch hash-pinned FLEURS samples and extract only the deterministic references."""
from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import math
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import struct
import tarfile
import tempfile
import urllib.parse
import urllib.request
import urllib.error
import wave

MANIFEST = Path(__file__).with_name("fixtures") / "fleurs-multilingual-v2.json"
DATASET_HOST = "huggingface.co"
USER_AGENT = "Speech-Studio-FLEURS-Benchmark/1"


def normalize_fleurs_wav(payload: bytes, expected_frames: int, limits: dict) -> bytes:
    """Validate RIFF and normalize PCM16 or IEEE float32 to canonical PCM16 WAV."""
    if len(payload) < 12 or payload[:4] != b"RIFF" or payload[8:12] != b"WAVE":
        raise ValueError("FLEURS audio member is not a little-endian RIFF/WAVE file")
    riff_size = struct.unpack_from("<I", payload, 4)[0]
    if riff_size != len(payload) - 8:
        raise ValueError("FLEURS RIFF length does not match the archive member")
    format_chunk = None
    audio_chunk = None
    offset = 12
    while offset < len(payload):
        if offset + 8 > len(payload):
            raise ValueError("FLEURS WAV has a truncated RIFF chunk header")
        name = payload[offset:offset + 4]
        size = struct.unpack_from("<I", payload, offset + 4)[0]
        start = offset + 8
        end = start + size
        if end > len(payload):
            raise ValueError("FLEURS WAV chunk extends beyond its RIFF container")
        if name == b"fmt ":
            if format_chunk is not None or size < 16:
                raise ValueError("FLEURS WAV has a duplicate or malformed format chunk")
            format_chunk = payload[start:end]
        elif name == b"data":
            if audio_chunk is not None:
                raise ValueError("FLEURS WAV has multiple data chunks")
            audio_chunk = payload[start:end]
        offset = end + (size & 1)
        if offset > len(payload):
            raise ValueError("FLEURS WAV is missing RIFF padding for an odd-sized chunk")
    if format_chunk is None or audio_chunk is None:
        raise ValueError("FLEURS WAV is missing its format or audio data chunk")

    audio_format, channels, sample_rate, byte_rate, block_align, bits_per_sample = struct.unpack_from(
        "<HHIIHH", format_chunk, 0
    )
    if channels != limits["audio_channels"] or sample_rate != limits["audio_sample_rate_hz"]:
        raise ValueError("FLEURS WAV channel count or sample rate is unsupported")
    if limits["audio_sample_width_bytes"] != 2:
        raise ValueError("Benchmark output format must be signed PCM16")
    if audio_format == 1 and bits_per_sample == 16:
        sample_width = 2
    elif audio_format == 3 and bits_per_sample == 32:
        sample_width = 4
    else:
        raise ValueError("FLEURS WAV must use PCM16 or IEEE float32 samples")
    expected_align = channels * sample_width
    if block_align != expected_align or byte_rate != sample_rate * expected_align:
        raise ValueError("FLEURS WAV rate or block alignment is inconsistent")
    if len(audio_chunk) % block_align:
        raise ValueError("FLEURS WAV audio data is not frame-aligned")
    frames = len(audio_chunk) // block_align
    if frames != expected_frames:
        raise ValueError(f"FLEURS WAV frame count mismatch: {frames} != {expected_frames}")

    if audio_format == 1:
        pcm16 = audio_chunk
    else:
        pcm16 = bytearray(frames * 2)
        for index in range(frames):
            sample = struct.unpack_from("<f", audio_chunk, index * 4)[0]
            if not math.isfinite(sample):
                raise ValueError("FLEURS float WAV contains a non-finite sample")
            quantized = max(-32768, min(32767, round(max(-1.0, min(1.0, sample)) * 32768)))
            struct.pack_into("<h", pcm16, index * 2, quantized)

    output = io.BytesIO()
    with wave.open(output, "wb") as normalized:
        normalized.setnchannels(channels)
        normalized.setsampwidth(limits["audio_sample_width_bytes"])
        normalized.setframerate(sample_rate)
        normalized.writeframes(pcm16)
    return output.getvalue()


def read_manifest(path: Path = MANIFEST) -> dict:
    data = json.loads(path.read_text(encoding="utf-8"))
    if data.get("dataset") != "google/fleurs" or data.get("license") != "CC-BY-4.0":
        raise ValueError("benchmark fixture must identify the reviewed FLEURS CC-BY-4.0 corpus")
    revision = data.get("dataset_revision", "")
    if not re.fullmatch(r"[0-9a-f]{40}", revision):
        raise ValueError("FLEURS revision must be a full immutable commit SHA")
    if not 2 <= data.get("limits", {}).get("samples_per_language", 0) <= 100:
        raise ValueError("sample count must be between 2 and 100 per locale")
    if len(data.get("languages", [])) < 2:
        raise ValueError("multilingual evaluation requires at least two pinned locales")
    return data


def pinned_url(revision: str, locale: str, asset: str) -> str:
    if not re.fullmatch(r"[a-z0-9_]{2,16}", locale) or asset not in {"dev.tsv", "dev.tar.gz"}:
        raise ValueError("invalid pinned FLEURS asset path")
    relative = f"data/{locale}/dev.tsv" if asset == "dev.tsv" else f"data/{locale}/audio/dev.tar.gz"
    return f"https://{DATASET_HOST}/datasets/google/fleurs/resolve/{revision}/{relative}?download=true"


def download_verified(url: str, destination: Path, expected_bytes: int,
                     expected_sha256: str, maximum_bytes: int) -> None:
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme != "https" or parsed.hostname != DATASET_HOST or not parsed.path.startswith("/datasets/google/fleurs/resolve/"):
        raise ValueError("only immutable HTTPS FLEURS assets may be downloaded")
    if destination.exists():
        raise FileExistsError(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    partial = None
    digest = hashlib.sha256()
    total = 0
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(request, timeout=120) as response:
            final = urllib.parse.urlsplit(response.geturl())
            host = final.hostname or ""
            allowed = final.scheme == "https" and (
                host == DATASET_HOST
                or host.endswith(".huggingface.co")
                or host.endswith(".hf.co")
            )
            if not allowed:
                raise ValueError("FLEURS asset redirected outside the reviewed HTTPS hosts")
            with tempfile.NamedTemporaryFile("wb", prefix=destination.name + ".", suffix=".part",
                                             dir=destination.parent, delete=False) as stream:
                partial = Path(stream.name)
                while chunk := response.read(1024 * 1024):
                    total += len(chunk)
                    if total > maximum_bytes:
                        raise ValueError("FLEURS asset exceeded its fixed size limit")
                    digest.update(chunk)
                    stream.write(chunk)
        if total != expected_bytes or digest.hexdigest() != expected_sha256:
            raise ValueError("downloaded FLEURS asset does not match pinned size and SHA-256")
        os.link(partial, destination)
        partial.unlink()
    except BaseException:
        if partial is not None:
            partial.unlink(missing_ok=True)
        raise


def parse_samples(tsv_bytes: bytes, sample_count: int) -> list[dict]:
    text = tsv_bytes.decode("utf-8", errors="strict")
    records = []
    seen_audio = set()
    for line_number, row in enumerate(csv.reader(io.StringIO(text), delimiter="\t"), start=1):
        if len(row) != 7:
            raise ValueError(f"FLEURS TSV row {line_number} must contain seven fields")
        dataset_id, audio_name, reference, _normalized, _phonetic, samples, gender = row
        audio_path = PurePosixPath(audio_name)
        if audio_path.name != audio_name or audio_name in {"", ".", ".."} or not audio_name.endswith(".wav"):
            raise ValueError(f"unsafe FLEURS audio path in row {line_number}")
        if audio_name in seen_audio:
            raise ValueError(f"duplicate FLEURS audio path in row {line_number}")
        try:
            sample_frames = int(samples)
        except ValueError as error:
            raise ValueError(f"invalid FLEURS sample count in row {line_number}") from error
        if not dataset_id or not reference or sample_frames <= 0:
            raise ValueError(f"incomplete FLEURS reference in row {line_number}")
        seen_audio.add(audio_name)
        records.append({"dataset_record_id": dataset_id, "source_audio": audio_name,
                        "reference": reference, "sample_frames": sample_frames,
                        "dataset_gender_label": gender})
        if len(records) == sample_count:
            break
    if len(records) != sample_count:
        raise ValueError(f"only {len(records)} valid records found; expected {sample_count}")
    return records


def safe_member_name(name: str) -> str:
    path = PurePosixPath(name)
    if path.is_absolute() or any(part in {"", ".", ".."} for part in path.parts):
        raise ValueError(f"unsafe path in FLEURS audio archive: {name!r}")
    return path.name


def extract_selected(archive: Path, selected: list[dict], out_dir: Path, locale: str,
                     limits: dict) -> list[dict]:
    wanted = {item["source_audio"]: item for item in selected}
    found = set()
    output_records = []
    out_dir.mkdir(parents=True, exist_ok=True)
    with tarfile.open(archive, mode="r:gz") as bundle:
        for member in bundle:
            basename = safe_member_name(member.name)
            if basename not in wanted:
                continue
            if basename in found:
                raise ValueError(f"ambiguous duplicate audio basename in FLEURS archive: {basename}")
            if not member.isfile() or member.size <= 0 or member.size > limits["maximum_sample_bytes"]:
                raise ValueError(f"invalid or oversized FLEURS audio member: {member.name}")
            source = bundle.extractfile(member)
            if source is None:
                raise ValueError(f"cannot read selected FLEURS audio member: {member.name}")
            destination = out_dir / f"{locale}-{basename}"
            source_digest = hashlib.sha256()
            copied = 0
            source_payload = bytearray()
            with source:
                while chunk := source.read(64 * 1024):
                    copied += len(chunk)
                    if copied > member.size or copied > limits["maximum_sample_bytes"]:
                        raise ValueError("selected FLEURS audio exceeded its declared size")
                    source_digest.update(chunk)
                    source_payload.extend(chunk)
            if copied != member.size:
                raise ValueError("selected FLEURS audio member size changed while extracting")
            normalized = normalize_fleurs_wav(
                bytes(source_payload), wanted[basename]["sample_frames"], limits
            )
            if len(normalized) > limits["maximum_sample_bytes"]:
                raise ValueError("normalized FLEURS WAV exceeds the sample size limit")
            with destination.open("xb") as target:
                target.write(normalized)
            digest = hashlib.sha256(normalized).hexdigest()
            record = {**wanted[basename], "locale": locale, "file": destination.name,
                      "source_archive_member": member.name,
                      "source_audio_bytes": copied,
                      "source_audio_sha256": source_digest.hexdigest(),
                      "audio_bytes": len(normalized), "audio_sha256": digest,
                      "audio_normalization": "Canonical PCM16 WAV; IEEE float32 inputs clamp to [-1, 1], round(sample * 32768) to nearest integer and saturate to signed 16-bit range.",
                      "duration_seconds": wanted[basename]["sample_frames"] / limits["audio_sample_rate_hz"]}
            found.add(basename)
            output_records.append(record)
            if len(found) == len(wanted):
                break
    if found != set(wanted):
        raise ValueError(f"FLEURS archive lacked selected audio members: {sorted(set(wanted)-found)}")
    return output_records


def _prepare_in_directory(out_dir: Path, manifest: dict) -> dict:
    limits = manifest["limits"]
    all_samples = []
    pinned_assets = []
    with tempfile.TemporaryDirectory(prefix="fleurs-reference-") as temporary:
        scratch = Path(temporary)
        for language in manifest["languages"]:
            locale = language["locale"]
            tsv = scratch / f"{locale}-dev.tsv"
            archive = scratch / f"{locale}-dev.tar.gz"
            download_verified(pinned_url(manifest["dataset_revision"], locale, "dev.tsv"), tsv,
                             language["tsv_bytes"], language["tsv_sha256"], 2 * 1024 * 1024)
            selected = parse_samples(tsv.read_bytes(), limits["samples_per_language"])
            download_verified(pinned_url(manifest["dataset_revision"], locale, "dev.tar.gz"), archive,
                             language["audio_archive_bytes"], language["audio_archive_sha256"],
                             limits["maximum_archive_bytes"])
            extracted = extract_selected(archive, selected, out_dir, locale, limits)
            pinned_assets.append({
                "locale": locale,
                "transcript_tsv": {"url": pinned_url(manifest["dataset_revision"], locale, "dev.tsv"),
                                   "bytes": language["tsv_bytes"], "sha256": language["tsv_sha256"]},
                "audio_archive": {"url": pinned_url(manifest["dataset_revision"], locale, "dev.tar.gz"),
                                  "bytes": language["audio_archive_bytes"],
                                  "sha256": language["audio_archive_sha256"]},
            })
            for sample in extracted:
                sample["language"] = language["language"]
                sample["dataset_revision"] = manifest["dataset_revision"]
                sample["license"] = manifest["license"]
            all_samples.extend(extracted)
            tsv.unlink(missing_ok=True)
            archive.unlink(missing_ok=True)
    result = {"schema_version": 1, "dataset": manifest["dataset"],
              "dataset_revision": manifest["dataset_revision"], "split": manifest["split"],
              "license": manifest["license"], "license_source": manifest["license_source"],
              "citation": manifest["citation"], "selection": manifest["sample_selection"],
              "audio_normalization": manifest["audio_normalization"],
              "limits": limits, "pinned_assets": pinned_assets, "samples": all_samples}
    (out_dir / "prepared-reference-manifest.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return result



def prepare(out_dir: Path, manifest_path: Path = MANIFEST) -> dict:
    manifest = read_manifest(manifest_path)
    out_dir.parent.mkdir(parents=True, exist_ok=True)
    out_dir.mkdir(exist_ok=False)
    try:
        return _prepare_in_directory(out_dir, manifest)
    except BaseException:
        shutil.rmtree(out_dir, ignore_errors=True)
        raise


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output_dir", type=Path)
    parser.add_argument("--manifest", type=Path, default=MANIFEST)
    args = parser.parse_args()
    try:
        result = prepare(args.output_dir, args.manifest)
    except (OSError, ValueError, tarfile.TarError, urllib.error.URLError) as error:
        parser.error(str(error))
    print(json.dumps({"samples": len(result["samples"]),
                      "locales": sorted({sample["locale"] for sample in result["samples"]}),
                      "audio_bytes": sum(sample["audio_bytes"] for sample in result["samples"])}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
