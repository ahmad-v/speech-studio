"""Safety and selection tests for hash-pinned FLEURS fixture preparation."""
import csv
import hashlib
import io
import struct
import tempfile
import unittest
import wave
from pathlib import Path
import tarfile
from unittest.mock import patch

from prepare_fleurs_multilingual import (
    _prepare_in_directory,
    extract_selected,
    parse_samples,
    read_manifest,
    safe_member_name,
)


LIMITS = {
    "samples_per_language": 2,
    "audio_sample_rate_hz": 16000,
    "audio_channels": 1,
    "audio_sample_width_bytes": 2,
    "maximum_sample_bytes": 1024 * 1024,
    "maximum_archive_bytes": 2 * 1024 * 1024,
}


def wav_bytes(frames=160):
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as sample:
        sample.setnchannels(1); sample.setsampwidth(2); sample.setframerate(16000)
        sample.writeframes(b"\0\0" * frames)
    return buffer.getvalue()


def float_wav_bytes(samples):
    audio = struct.pack(f"<{len(samples)}f", *samples)
    fmt = struct.pack("<HHIIHH", 3, 1, 16000, 64000, 4, 32)
    body = b"WAVEfmt " + struct.pack("<I", len(fmt)) + fmt
    body += b"data" + struct.pack("<I", len(audio)) + audio
    return b"RIFF" + struct.pack("<I", len(body)) + body


class FleursPreparationTests(unittest.TestCase):
    def test_manifest_pins_immutable_cc_by_fleurs_assets(self):
        data = read_manifest()
        legacy = read_manifest(Path(__file__).with_name("fixtures") / "fleurs-multilingual-v1.json")
        self.assertEqual(data["license"], "CC-BY-4.0")
        self.assertEqual(data["limits"]["samples_per_language"], 20)
        self.assertEqual(legacy["limits"]["samples_per_language"], 3)
        self.assertNotEqual(data["sample_selection"], legacy["sample_selection"])
        self.assertEqual(len(data["dataset_revision"]), 40)
        self.assertEqual({language["locale"] for language in data["languages"]},
                         {"de_de", "fr_fr", "it_it", "es_419"})
        for language in data["languages"]:
            self.assertEqual(len(language["audio_archive_sha256"]), 64)
            self.assertEqual(len(language["tsv_sha256"]), 64)

    def test_selects_first_records_even_when_dataset_id_repeats(self):
        rows = [
            ["s1", "a.wav", "one", "one", "o n e", "160", "FEMALE"],
            ["s1", "b.wav", "two", "two", "t w o", "160", "FEMALE"],
            ["s2", "c.wav", "three", "three", "t h r e e", "160", "MALE"],
            ["s3", "d.wav", "four", "four", "f o u r", "160", "OTHER"],
        ]
        tsv = "".join("\t".join(row) + "\n" for row in rows).encode()
        selected = parse_samples(tsv, 3)
        self.assertEqual([row["dataset_record_id"] for row in selected], ["s1", "s1", "s2"])
        self.assertEqual([row["source_audio"] for row in selected], ["a.wav", "b.wav", "c.wav"])

    def test_rejects_invalid_tsv_shape_and_audio_path(self):
        with self.assertRaisesRegex(ValueError, "seven fields"):
            parse_samples(b"one\ttwo\n", 1)
        row = ["s1", "../escape.wav", "reference", "ref", "r e f", "160", "FEMALE"]
        with self.assertRaisesRegex(ValueError, "unsafe"):
            parse_samples(("\t".join(row) + "\n").encode(), 1)
        with self.assertRaisesRegex(ValueError, "unsafe"):
            safe_member_name("../escape.wav")

    def test_extracts_only_selected_regular_pcm_wavs(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            archive = root / "audio.tar.gz"
            wav = wav_bytes()
            with tarfile.open(archive, "w:gz") as bundle:
                for name in ("audio/a.wav", "audio/b.wav", "audio/unused.wav"):
                    payload = wav if name.endswith(("a.wav", "b.wav")) else b"unused"
                    info = tarfile.TarInfo(name); info.size = len(payload)
                    bundle.addfile(info, io.BytesIO(payload))
            selected = [
                {"dataset_record_id": "s1", "source_audio": "a.wav", "reference": "first", "sample_frames": 160, "dataset_gender_label": "FEMALE"},
                {"dataset_record_id": "s2", "source_audio": "b.wav", "reference": "second", "sample_frames": 160, "dataset_gender_label": "MALE"},
            ]
            records = extract_selected(archive, selected, root / "prepared", "de_de", LIMITS)
            self.assertEqual(len(records), 2)
            self.assertEqual({record["file"] for record in records}, {"de_de-a.wav", "de_de-b.wav"})
            self.assertTrue(all(len(record["audio_sha256"]) == 64 for record in records))
            self.assertTrue(all(len(record["source_audio_sha256"]) == 64 for record in records))

    def test_normalizes_float32_fleurs_audio_to_pcm16_with_provenance(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            archive = root / "audio.tar.gz"
            source = float_wav_bytes([-1.5, -0.5, 0.0, 0.5, 1.5])
            with tarfile.open(archive, "w:gz") as bundle:
                info = tarfile.TarInfo("audio/float.wav")
                info.size = len(source)
                bundle.addfile(info, io.BytesIO(source))
            selected = [{"dataset_record_id": "1", "source_audio": "float.wav",
                         "reference": "test", "sample_frames": 5, "dataset_gender_label": "FEMALE"}]
            limits = {**LIMITS, "samples_per_language": 1}
            records = extract_selected(archive, selected, root / "prepared", "de_de", limits)
            output = root / "prepared" / records[0]["file"]
            self.assertEqual(records[0]["source_audio_bytes"], len(source))
            self.assertEqual(records[0]["source_audio_sha256"], hashlib.sha256(source).hexdigest())
            with wave.open(str(output), "rb") as audio:
                self.assertEqual((audio.getframerate(), audio.getnchannels(), audio.getsampwidth(), audio.getnframes()),
                                 (16000, 1, 2, 5))
                self.assertEqual(struct.unpack("<5h", audio.readframes(5)), (-32768, -16384, 0, 16384, 32767))

    def test_prepared_manifest_carries_the_pinned_normalization_description(self):
        manifest = read_manifest()
        manifest["languages"] = [manifest["languages"][0]]
        manifest["limits"]["samples_per_language"] = 1
        with tempfile.TemporaryDirectory() as temporary:
            output = Path(temporary) / "prepared"
            output.mkdir()

            def write_download(_url, destination, *_args):
                destination.write_bytes(b"pinned placeholder")

            sample = {
                "dataset_record_id": "record-1",
                "source_audio": "sample.wav",
                "reference": "reference",
                "sample_frames": 1,
                "dataset_gender_label": "FEMALE",
            }
            normalized = {
                **sample,
                "locale": "de_de",
                "file": "de_de-sample.wav",
                "source_archive_member": "audio/sample.wav",
                "source_audio_bytes": 1,
                "source_audio_sha256": "0" * 64,
                "audio_bytes": 46,
                "audio_sha256": "1" * 64,
                "audio_normalization": "canonical pcm16",
                "duration_seconds": 1 / 16000,
            }
            with patch("prepare_fleurs_multilingual.download_verified", side_effect=write_download), \
                    patch("prepare_fleurs_multilingual.parse_samples", return_value=[sample]), \
                    patch("prepare_fleurs_multilingual.extract_selected", return_value=[normalized]):
                result = _prepare_in_directory(output, manifest)

        self.assertEqual(result["audio_normalization"], manifest["audio_normalization"])

    def test_rejects_audio_frame_mismatch(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary); archive = root / "audio.tar.gz"
            with tarfile.open(archive, "w:gz") as bundle:
                payload = wav_bytes(80); info = tarfile.TarInfo("a.wav"); info.size = len(payload)
                bundle.addfile(info, io.BytesIO(payload))
            selected = [{"dataset_record_id": "s", "source_audio": "a.wav", "reference": "x",
                         "sample_frames": 160, "dataset_gender_label": "FEMALE"}]
            limits = {**LIMITS, "samples_per_language": 1}
            with self.assertRaisesRegex(ValueError, "frame count mismatch"):
                extract_selected(archive, selected, root / "out", "de_de", limits)


if __name__ == "__main__":
    unittest.main()
