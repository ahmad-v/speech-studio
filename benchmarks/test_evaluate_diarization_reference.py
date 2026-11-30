import unittest
import hashlib
import json
from pathlib import Path
import tempfile
import wave
from unittest.mock import patch

from create_diarization_reference_fixture import create_fixture
from evaluate_diarization_reference import evaluate_files, score_turns


class DiarizationReferenceScorerTests(unittest.TestCase):
    def test_fixture_generator_uses_exact_normalized_sample_boundaries(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            pcm = iter([b"\x01\x00" * 160] * 4)
            with (
                patch("create_diarization_reference_fixture.synthesize_pcm", side_effect=lambda *_: next(pcm)),
                patch("create_diarization_reference_fixture.tool_version", return_value="test version"),
            ):
                reference = create_fixture(root / "fixture.wav", root / "reference.json")
            self.assertEqual(reference["sample_count"], 39_040)
            self.assertEqual(reference["reference_turns"][0]["start_sample"], 0)
            self.assertEqual(reference["reference_turns"][0]["end_sample"], 160)
            self.assertEqual(reference["reference_turns"][1]["start_sample"], 12_960)
            with wave.open(str(root / "fixture.wav"), "rb") as audio:
                self.assertEqual(audio.getnframes(), reference["sample_count"])

    def test_permutation_mapping_scores_correct_turns_as_zero_der(self):
        reference = [
            {"start_sample": 0, "end_sample": 1000, "speaker_id": "a"},
            {"start_sample": 1000, "end_sample": 2000, "speaker_id": "b"},
        ]
        # Model-local IDs are reversed relative to the reference labels.
        hypothesis = [
            {"start_ms": 0, "end_ms": 1000, "speaker_index": 4},
            {"start_ms": 1000, "end_ms": 2000, "speaker_index": 9},
        ]
        result = score_turns(
            reference, hypothesis, sample_count=2000, sample_rate_hz=1000,
            collar_ms=0, frame_ms=100,
        )
        self.assertEqual(result["der"], 0.0)
        self.assertEqual(result["speaker_mapping_hypothesis_to_reference"], {"4": "a", "9": "b"})

    def test_reports_miss_false_alarm_and_confusion_components(self):
        reference = [
            {"start_sample": 0, "end_sample": 1000, "speaker_id": "a"},
            {"start_sample": 1000, "end_sample": 2000, "speaker_id": "b"},
        ]
        hypothesis = [
            {"start_ms": 0, "end_ms": 800, "speaker_index": 0},
            {"start_ms": 1000, "end_ms": 2000, "speaker_index": 0},
            {"start_ms": 2100, "end_ms": 2200, "speaker_index": 0},
        ]
        result = score_turns(
            reference, hypothesis, sample_count=2200, sample_rate_hz=1000,
            collar_ms=0, frame_ms=100,
        )
        self.assertAlmostEqual(result["der"], 0.55)
        self.assertEqual(
            result["components_ms"],
            {
                "missed_speech": 200.0,
                "false_alarm_speech": 100.0,
                "speaker_confusion": 800.0,
                "reference_speaker_time": 2000.0,
            },
        )

    def test_collar_and_reference_overlap_are_excluded_and_reported(self):
        reference = [
            {"start_sample": 0, "end_sample": 1000, "speaker_id": "a"},
            {"start_sample": 800, "end_sample": 1800, "speaker_id": "b"},
        ]
        hypothesis = [
            {"start_ms": 0, "end_ms": 800, "speaker_index": 0},
            {"start_ms": 1000, "end_ms": 1800, "speaker_index": 1},
        ]
        result = score_turns(
            reference, hypothesis, sample_count=2000, sample_rate_hz=1000,
            collar_ms=0, frame_ms=100,
        )
        self.assertEqual(result["reference_overlap_frames_excluded"], 2)
        self.assertEqual(result["scored_reference_speaker_time_ms"], 1600.0)

    def test_collar_removes_frames_around_reference_boundaries(self):
        reference = [
            {"start_sample": 0, "end_sample": 1000, "speaker_id": "a"},
            {"start_sample": 1000, "end_sample": 2000, "speaker_id": "b"},
        ]
        hypothesis = [
            {"start_ms": 0, "end_ms": 1000, "speaker_index": 0},
            {"start_ms": 1000, "end_ms": 2000, "speaker_index": 1},
        ]
        result = score_turns(
            reference, hypothesis, sample_count=2000, sample_rate_hz=1000,
            collar_ms=200, frame_ms=100,
        )
        # Start/end boundaries at the audio edge clip to the available samples;
        # the internal transition excludes four 100 ms centers.
        self.assertEqual(result["collar_frames_excluded"], 8)
        self.assertEqual(result["der"], 0.0)

    def test_file_evaluation_pins_audio_model_and_writes_results(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            audio_path = root / "fixture.wav"
            with wave.open(str(audio_path), "wb") as audio:
                audio.setnchannels(1)
                audio.setsampwidth(2)
                audio.setframerate(1000)
                audio.writeframes(b"\0\0" * 2000)
            reference_path = root / "reference.json"
            reference_path.write_text(
                json.dumps(
                    {
                        "fixture_id": "unit-fixture",
                        "audio_sha256": hashlib.sha256(audio_path.read_bytes()).hexdigest(),
                        "duration_ms": 2000,
                        "sample_count": 2000,
                        "sample_rate_hz": 1000,
                        "audio_license_and_provenance": "unit test only",
                        "reference_turns": [
                            {"start_sample": 0, "end_sample": 1000, "speaker_id": "a"},
                            {"start_sample": 1000, "end_sample": 2000, "speaker_id": "b"},
                        ],
                        "scoring_policy": {"frame_ms": 100, "collar_ms": 0},
                    }
                ),
                encoding="utf-8",
            )
            hypothesis_path = root / "hypothesis.json"
            hypothesis_path.write_text(
                json.dumps(
                    {
                        "schema_version": 1,
                        "engine": "sherpa-onnx 2.0.3",
                        "model_pack": "fixture-pack",
                        "speaker_count": 2,
                        "turns": [
                            {"start_ms": 0, "end_ms": 1000, "speaker_index": 1},
                            {"start_ms": 1000, "end_ms": 2000, "speaker_index": 0},
                        ],
                    }
                ),
                encoding="utf-8",
            )
            pack_path = root / "pack.json"
            pack_path.write_text(
                json.dumps(
                    {
                        "id": "fixture-pack",
                        "engine_version": "2.0.3",
                        "files": [{"name": "model.onnx", "sha256": "a" * 64}],
                    }
                ),
                encoding="utf-8",
            )
            output_path = root / "metrics.json"
            runtime_path = root / "runtime.json"
            runtime_path.write_text(
                json.dumps({
                    "wall_seconds": 3.0,
                    "peak_sampled_process_tree_rss_kib": 2048,
                    "rss_sampling_interval_ms": 50,
                    "rss_samples": 60,
                    "measurement": "unit fixture",
                }),
                encoding="utf-8",
            )
            metrics = evaluate_files(
                audio_path, reference_path, hypothesis_path, pack_path,
                output_path, collar_ms=0, frame_ms=100, runtime_report_path=runtime_path,
            )
            self.assertEqual(metrics["metrics"]["der"], 0.0)
            self.assertEqual(metrics["inference_runtime"]["real_time_factor"], 1.5)
            self.assertEqual(metrics["inference_runtime"]["peak_sampled_process_tree_rss_kib"], 2048)
            self.assertEqual(
                metrics["inference_runtime_report_sha256"],
                hashlib.sha256(runtime_path.read_bytes()).hexdigest(),
            )
            self.assertFalse(metrics["execution"]["network_trace_checked_no_ipv4_ipv6_calls"])
            self.assertEqual(metrics["hypothesis_sha256"], hashlib.sha256(hypothesis_path.read_bytes()).hexdigest())
            self.assertEqual(json.loads(output_path.read_text())["model_files"][0]["sha256"], "a" * 64)
            reference = json.loads(reference_path.read_text())
            reference["audio_sha256"] = "0" * 64
            reference_path.write_text(json.dumps(reference), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "audio hash"):
                evaluate_files(
                    audio_path, reference_path, hypothesis_path, pack_path,
                    output_path, collar_ms=0, frame_ms=100,
                )

            reference["audio_sha256"] = hashlib.sha256(audio_path.read_bytes()).hexdigest()
            reference_path.write_text(json.dumps(reference), encoding="utf-8")
            hypothesis = json.loads(hypothesis_path.read_text(encoding="utf-8"))
            hypothesis["turns"][0]["speaker_index"] = hypothesis["speaker_count"]
            hypothesis_path.write_text(json.dumps(hypothesis), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "speaker index"):
                evaluate_files(
                    audio_path, reference_path, hypothesis_path, pack_path,
                    output_path, collar_ms=0, frame_ms=100,
                )


if __name__ == "__main__":
    unittest.main()
