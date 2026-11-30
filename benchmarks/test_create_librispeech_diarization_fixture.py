import gzip
import hashlib
import io
import json
from pathlib import Path
import tarfile
import tempfile
import unittest
import wave
from unittest.mock import patch

from create_librispeech_diarization_fixture import create_fixture, flac_stream_info


def flac_header(samples: int = 80_000) -> bytes:
    packed = (16_000 << 44) | (15 << 36) | samples
    stream_info = b"\0" * 10 + packed.to_bytes(8, "big") + b"\0" * 16
    return b"fLaC" + b"\x80\0\0\x22" + stream_info + b"\xFF\xF8\x00"


def add_member(archive: tarfile.TarFile, name: str, payload: bytes) -> None:
    info = tarfile.TarInfo(name)
    info.size = len(payload)
    archive.addfile(info, io.BytesIO(payload))


class LibriSpeechFixtureTests(unittest.TestCase):
    def test_flac_streaminfo_parser_uses_sample_rate_channel_and_sample_count(self):
        self.assertEqual(flac_stream_info(flac_header(80_000)), (16_000, 1, 80_000))

    def test_fixture_uses_dataset_speaker_ids_and_exact_audio_boundaries(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            archive_path = root / "test-clean.tar.gz"
            with tarfile.open(archive_path, mode="w:gz") as archive:
                for speaker in ("100", "200"):
                    lines = []
                    for index in range(3):
                        utterance = f"{speaker}-1000-{index:04}"
                        add_member(
                            archive,
                            f"LibriSpeech/test-clean/{speaker}/1000/{utterance}.flac",
                            flac_header(),
                        )
                        lines.append(f"{utterance} reference phrase {index}")
                    add_member(
                        archive,
                        f"LibriSpeech/test-clean/{speaker}/1000/{speaker}-1000.trans.txt",
                        ("\n".join(lines) + "\n").encode(),
                    )
            archive_bytes = archive_path.read_bytes()
            archive_sha256 = hashlib.sha256(archive_bytes).hexdigest()
            spec = {
                "archive_size_bytes": len(archive_bytes),
                "archive_md5": hashlib.md5(archive_bytes, usedforsecurity=False).hexdigest(),
                "archive_sha256": archive_sha256,
                "minimum_utterance_ms": 4000,
                "maximum_utterance_ms": 12000,
                "utterances_per_speaker": 3,
                "sample_rate_hz": 16000,
                "silence_between_turns_ms": 600,
                "fixture_id": "test-fixture",
                "dataset": "test",
                "dataset_identifier": "test",
                "dataset_url": "https://example.invalid",
                "archive_url": "https://example.invalid/test.tar.gz",
                "archive_filename": "test.tar.gz",
                "license": "CC BY 4.0",
                "license_url": "https://example.invalid/license",
                "attribution": "test attribution",
                "recording_provenance": "test provenance",
                "selection_rule": "test selection",
                "scoring_policy": {"frame_ms": 10, "collar_ms": 250},
                "evaluation_class": "controlled_natural_speech_diarization_reference",
                "evaluation_limitations": "test limitation",
            }
            spec_path = root / "spec.json"
            spec_path.write_text(json.dumps(spec), encoding="utf-8")
            audio_path, reference_path = root / "fixture.wav", root / "reference.json"
            with patch(
                "create_librispeech_diarization_fixture.decode_pcm16_mono",
                return_value=b"\x01\x00" * 80_000,
            ), patch(
                "create_librispeech_diarization_fixture.tool_version",
                return_value="ffmpeg test build",
            ):
                result = create_fixture(archive_path, audio_path, reference_path, spec_path)
            self.assertEqual(result["selected_dataset_speaker_ids"], ["100", "200"])
            self.assertEqual(result["archive_sha256"], archive_sha256)
            self.assertEqual(len(result["reference_turns"]), 6)
            self.assertEqual(
                [turn["speaker_id"] for turn in result["reference_turns"]],
                ["speaker_1", "speaker_2"] * 3,
            )
            self.assertEqual(result["reference_turns"][1]["start_sample"], 89_600)
            self.assertTrue(all(turn["reference_transcript_sha256"] for turn in result["source_turns"]))
            with wave.open(str(audio_path), "rb") as audio:
                self.assertEqual(audio.getframerate(), 16_000)
                self.assertEqual(audio.getnframes(), result["sample_count"])


if __name__ == "__main__":
    unittest.main()
