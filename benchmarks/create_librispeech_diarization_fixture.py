#!/usr/bin/env python3
"""Build an ephemeral, independently labeled natural-speech DER fixture.

The licensed LibriSpeech test-clean archive is verified before reading. Only a
small, deterministic set of utterances is copied to a temporary directory; no
audio or transcripts are written to the repository or evaluation artifact.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path, PurePosixPath
import re
import subprocess
import tempfile
import tarfile
import wave


SPEC = Path(__file__).parent / "fixtures" / "librispeech-diarization-test-clean-v1.json"
FLAC_MEMBER_RE = re.compile(
    r"^LibriSpeech/test-clean/(?P<speaker>[0-9]+)/(?P<chapter>[0-9]+)/(?P<utt>[0-9]+-[0-9]+-[0-9]+)\.flac$"
)
TRANSCRIPT_MEMBER_RE = re.compile(
    r"^LibriSpeech/test-clean/(?P<speaker>[0-9]+)/(?P<chapter>[0-9]+)/(?P=speaker)-(?P=chapter)\.trans\.txt$"
)
MAX_ARCHIVE_UNPACKED_BYTES = 8 * 1024**3
MAX_MEMBER_BYTES = 20 * 1024**2
MAX_TOTAL_TRANSCRIPT_BYTES = 64 * 1024**2


def digest_file(path: Path) -> tuple[str, str]:
    sha256 = hashlib.sha256()
    md5 = hashlib.md5(usedforsecurity=False)
    with path.open("rb") as source:
        for block in iter(lambda: source.read(1024 * 1024), b""):
            sha256.update(block)
            md5.update(block)
    return md5.hexdigest(), sha256.hexdigest()


def flac_stream_info(header: bytes) -> tuple[int, int, int]:
    """Read STREAMINFO rate, channels, sample count from a FLAC prefix."""
    if len(header) < 42 or header[:4] != b"fLaC":
        raise ValueError("Invalid or truncated FLAC header")
    metadata = header[4:8]
    if metadata[0] & 0x7F != 0 or int.from_bytes(metadata[1:4], "big") != 34:
        raise ValueError("FLAC STREAMINFO block is missing or malformed")
    packed = int.from_bytes(header[18:26], "big")
    sample_rate = packed >> 44
    channels = ((packed >> 41) & 0x7) + 1
    sample_count = packed & ((1 << 36) - 1)
    if sample_rate <= 0 or channels <= 0 or sample_count <= 0:
        raise ValueError("FLAC STREAMINFO has invalid audio properties")
    return sample_rate, channels, sample_count


def _read_member_limited(source, expected_size: int, limit: int) -> bytes:
    if expected_size < 0 or expected_size > limit:
        raise ValueError("Dataset member exceeds the configured extraction limit")
    result = source.read(expected_size + 1)
    if len(result) != expected_size:
        raise ValueError("Dataset member size does not match its archive header")
    return result


def _hash_and_save_member(source, expected_size: int, destination: Path) -> str:
    if expected_size < 0 or expected_size > MAX_MEMBER_BYTES:
        raise ValueError("Selected FLAC member exceeds the configured size limit")
    digest = hashlib.sha256()
    remaining = expected_size
    with destination.open("wb") as output:
        while remaining:
            block = source.read(min(1024 * 1024, remaining))
            if not block:
                raise ValueError("Truncated selected FLAC member")
            output.write(block)
            digest.update(block)
            remaining -= len(block)
        if source.read(1):
            raise ValueError("FLAC member is larger than its archive header")
    return digest.hexdigest()


def tool_version(command: list[str]) -> str:
    result = subprocess.run(command, capture_output=True, text=True, check=True)
    output = (result.stdout or result.stderr).strip()
    return output.splitlines()[0] if output else "version unavailable"


def decode_pcm16_mono(source: Path) -> bytes:
    result = subprocess.run(
        [
            "ffmpeg", "-nostdin", "-v", "error", "-i", str(source),
            "-f", "s16le", "-acodec", "pcm_s16le", "-ar", "16000", "-ac", "1", "pipe:1",
        ],
        capture_output=True,
        check=True,
        timeout=30,
    )
    if not result.stdout or len(result.stdout) % 2:
        raise ValueError("FLAC decode did not produce valid PCM16 samples")
    return result.stdout


def create_fixture(archive_path: Path, audio_path: Path, reference_path: Path, spec_path: Path = SPEC) -> dict:
    spec = json.loads(spec_path.read_text(encoding="utf-8"))
    actual_size = archive_path.stat().st_size
    if actual_size != int(spec["archive_size_bytes"]):
        raise ValueError(f"LibriSpeech archive size differs from the pinned source: {actual_size}")
    actual_md5, archive_sha256 = digest_file(archive_path)
    if actual_md5 != spec["archive_md5"]:
        raise ValueError("LibriSpeech archive MD5 differs from OpenSLR SLR12's published checksum")
    if archive_sha256 != spec["archive_sha256"]:
        raise ValueError("LibriSpeech archive SHA-256 differs from the pinned fixture specification")

    lower_samples = 16_000 * int(spec["minimum_utterance_ms"]) // 1000
    upper_samples = 16_000 * int(spec["maximum_utterance_ms"]) // 1000
    per_speaker = int(spec["utterances_per_speaker"])
    candidates: dict[str, list[dict]] = {}
    transcript_hashes: dict[str, str] = {}
    total_unpacked = 0
    total_transcript = 0

    with tempfile.TemporaryDirectory(prefix="librispeech-der-") as temporary:
        work = Path(temporary)
        with tarfile.open(archive_path, mode="r|gz") as archive:
            for member in archive:
                total_unpacked += member.size
                if total_unpacked > MAX_ARCHIVE_UNPACKED_BYTES:
                    raise ValueError("LibriSpeech archive exceeds the unpacked size safety bound")
                if not member.isfile():
                    continue
                path = PurePosixPath(member.name)
                if path.is_absolute() or ".." in path.parts:
                    raise ValueError("Archive contains an unsafe member path")
                transcript_match = TRANSCRIPT_MEMBER_RE.fullmatch(member.name)
                flac_match = FLAC_MEMBER_RE.fullmatch(member.name)
                if transcript_match is None and flac_match is None:
                    continue
                extracted = archive.extractfile(member)
                if extracted is None:
                    raise ValueError("Could not read an archive member")
                with extracted:
                    if transcript_match is not None:
                        total_transcript += member.size
                        if total_transcript > MAX_TOTAL_TRANSCRIPT_BYTES:
                            raise ValueError("Transcript material exceeds the processing limit")
                        text = _read_member_limited(extracted, member.size, MAX_TOTAL_TRANSCRIPT_BYTES)
                        for line in text.decode("utf-8").splitlines():
                            utterance_id, separator, reference_text = line.partition(" ")
                            if separator and utterance_id and reference_text:
                                transcript_hashes[utterance_id] = hashlib.sha256(
                                    line.encode("utf-8")
                                ).hexdigest()
                        continue

                    if member.size > MAX_MEMBER_BYTES or member.size < 42:
                        raise ValueError("FLAC member size is outside the configured safety bound")
                    header = extracted.read(42)
                    rate, channels, sample_count = flac_stream_info(header)
                    if rate != 16_000 or channels != 1:
                        continue
                    if not lower_samples <= sample_count <= upper_samples:
                        continue
                    speaker = flac_match["speaker"]
                    speaker_candidates = candidates.setdefault(speaker, [])
                    if len(speaker_candidates) >= per_speaker:
                        continue
                    stored_path = work / f"selected-{len(candidates):03}-{len(speaker_candidates):02}.flac"
                    extracted_prefix = _PrefixReader(header, extracted)
                    file_hash = _hash_and_save_member(extracted_prefix, member.size, stored_path)
                    speaker_candidates.append(
                        {
                            "speaker_id": speaker,
                            "utterance_id": flac_match["utt"],
                            "source_member": member.name,
                            "source_sha256": file_hash,
                            "path": stored_path,
                            "sample_count_source": sample_count,
                        }
                    )

        speakers = sorted(
            (speaker for speaker, items in candidates.items() if len(items) == per_speaker),
            key=int,
        )[:2]
        if len(speakers) != 2:
            raise ValueError("Pinned LibriSpeech split did not yield two speakers with enough eligible utterances")
        if any(item["utterance_id"] not in transcript_hashes for speaker in speakers for item in candidates[speaker]):
            raise ValueError("A selected audio member has no corresponding LibriSpeech reference transcript")

        ordered = []
        for index in range(per_speaker):
            for speaker in speakers:
                ordered.append(candidates[speaker][index])

        rate = int(spec["sample_rate_hz"])
        silence_samples = rate * int(spec["silence_between_turns_ms"]) // 1000
        silence = b"\0\0" * silence_samples
        pieces: list[bytes] = []
        reference_turns: list[dict] = []
        source_turns: list[dict] = []
        cursor = 0
        canonical = {speaker: f"speaker_{index + 1}" for index, speaker in enumerate(speakers)}
        for index, item in enumerate(ordered):
            pcm = decode_pcm16_mono(item["path"])
            samples = len(pcm) // 2
            if samples != item["sample_count_source"]:
                raise ValueError("Decoded sample count differs from the source FLAC annotation")
            start = cursor
            end = cursor + samples
            pieces.append(pcm)
            reference_turns.append(
                {"start_sample": start, "end_sample": end, "speaker_id": canonical[item["speaker_id"]]}
            )
            source_turns.append(
                {
                    "start_sample": start,
                    "end_sample": end,
                    "speaker_label": canonical[item["speaker_id"]],
                    "dataset_speaker_id": item["speaker_id"],
                    "utterance_id": item["utterance_id"],
                    "source_member": item["source_member"],
                    "source_audio_sha256": item["source_sha256"],
                    "reference_transcript_sha256": transcript_hashes[item["utterance_id"]],
                    "source_duration_samples": item["sample_count_source"],
                    "normalized_duration_samples": samples,
                }
            )
            cursor = end
            if index + 1 < len(ordered):
                pieces.append(silence)
                cursor += silence_samples

        audio_path.parent.mkdir(parents=True, exist_ok=True)
        with wave.open(str(audio_path), "wb") as audio:
            audio.setnchannels(1)
            audio.setsampwidth(2)
            audio.setframerate(rate)
            for piece in pieces:
                audio.writeframes(piece)

    source = {
        **spec,
        "audio_file": audio_path.name,
        "audio_sha256": hashlib.sha256(audio_path.read_bytes()).hexdigest(),
        "duration_ms": cursor * 1000 // rate,
        "audio_license_and_provenance": {
            "dataset": spec["dataset"],
            "identifier": spec["dataset_identifier"],
            "license": spec["license"],
            "license_url": spec["license_url"],
            "attribution": spec["attribution"],
            "source_url": spec["dataset_url"],
            "archive_url": spec["archive_url"],
            "recording_provenance": spec["recording_provenance"],
        },
        "sample_count": cursor,
        "archive_sha256": archive_sha256,
        "actual_archive_md5": actual_md5,
        "selected_dataset_speaker_ids": speakers,
        "reference_turns": reference_turns,
        "source_turns": source_turns,
        "generator": {
            "ffmpeg_version": tool_version(["ffmpeg", "-version"]),
            "normalization": "ffmpeg decode/resample to mono PCM16 at 16 kHz; exact normalized source sample counts define turn boundaries",
        },
    }
    reference_path.parent.mkdir(parents=True, exist_ok=True)
    reference_path.write_text(json.dumps(source, indent=2) + "\n", encoding="utf-8")
    return source


class _PrefixReader:
    """A file-like reader that prepends an already-consumed FLAC header."""

    def __init__(self, prefix: bytes, source):
        self.prefix = prefix
        self.source = source

    def read(self, size: int = -1) -> bytes:
        if size < 0:
            prefix, self.prefix = self.prefix, b""
            return prefix + self.source.read()
        if self.prefix:
            head = self.prefix[:size]
            self.prefix = self.prefix[len(head):]
            if len(head) == size:
                return head
            return head + self.source.read(size - len(head))
        return self.source.read(size)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("audio", type=Path)
    parser.add_argument("reference", type=Path)
    args = parser.parse_args()
    result = create_fixture(args.archive, args.audio, args.reference)
    print(
        json.dumps(
            {
                "fixture_id": result["fixture_id"],
                "archive_sha256": result["archive_sha256"],
                "audio_sha256": result["audio_sha256"],
                "selected_dataset_speaker_ids": result["selected_dataset_speaker_ids"],
                "turn_count": len(result["reference_turns"]),
                "duration_ms": result["duration_ms"],
                "audio_not_distributed": True,
            },
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
