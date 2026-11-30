"""Tests for the extracted offline TTS bundle smoke-check harness."""
import contextlib
import io
import sys
import subprocess
import sys
import tempfile
import unittest
import wave
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).parent))
import portable  # noqa: E402


class TtsPortableTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.calls = []

    def tearDown(self):
        self.temp.cleanup()

    def run_command(self, command, **kwargs):
        self.calls.append(command)
        if "verify-tts-pack" in command:
            return subprocess.CompletedProcess(command, 0, stdout="Verified pinned TTS pack", stderr="")
        output = Path(command[4])
        if output.exists():
            return subprocess.CompletedProcess(command, 1, stdout="", stderr="already exists")
        with wave.open(str(output), "wb") as audio:
            audio.setnchannels(1)
            audio.setsampwidth(2)
            audio.setframerate(24_000)
            audio.writeframes(b"\x00\x00" * 24)
        return subprocess.CompletedProcess(command, 0, stdout="generated", stderr="")

    @unittest.skipIf(sys.platform == "win32", "Windows does not expose RUSAGE_CHILDREN")
    def test_child_rss_is_reported_in_kib(self):
        from types import SimpleNamespace

        with mock.patch("resource.getrusage", return_value=SimpleNamespace(ru_maxrss=12288)):
            expected = 12 if sys.platform == "darwin" else 12288
            self.assertEqual(portable.child_peak_rss_kib(), expected)

    def test_all_voices_generate_bounded_wav_and_preserve_existing_output(self):
        with mock.patch.object(portable.subprocess, "run", side_effect=self.run_command), \
             contextlib.redirect_stdout(io.StringIO()) as captured:
            result = portable.verify_tts_portable_pack(
                "speech-studio", self.root, "x86_64-unknown-linux-gnu"
            )

        self.assertEqual(len(self.calls), 10)  # verify, eight voices, collision check
        synthesis_calls = [call for call in self.calls if "synthesize-speech" in call]
        self.assertEqual(len(synthesis_calls), 9)
        self.assertEqual({__import__("json").loads(call[5])["voice"] for call in synthesis_calls},
                         {"Jasper", "Bella", "Bruno", "Luna", "Hugo", "Rosie", "Leo", "Kiki"})
        report = __import__("json").loads(captured.getvalue())
        self.assertEqual(len(report["voices"]), 8)
        self.assertEqual(report["target"], "x86_64-unknown-linux-gnu")
        self.assertEqual(report["model_revision"], portable.TTS_MANIFEST["model_revision"])
        self.assertEqual(report["existing_output_preservation"], "passed")
        self.assertEqual(result, report)
        self.assertIn("not evaluated", report["audio_quality"])
        self.assertIn(
            report["memory_measurement"],
            (
                "Python RUSAGE_CHILDREN maximum RSS across reaped CLI child processes; "
                "Linux values converted from KiB where needed; not a sampled process-tree bound",
                "not available on this host",
            ),
        )
        self.assertTrue(all(item["audio_duration_seconds"] == 0.001 for item in report["voices"]))

    def test_rejects_invalid_wav_properties(self):
        def invalid_wav(command, **kwargs):
            if "verify-tts-pack" in command:
                return subprocess.CompletedProcess(command, 0, stdout="Verified", stderr="")
            output = Path(command[4])
            with wave.open(str(output), "wb") as audio:
                audio.setnchannels(2)
                audio.setsampwidth(2)
                audio.setframerate(24_000)
                audio.writeframes(b"\x00\x00" * 48)
            return subprocess.CompletedProcess(command, 0, stdout="generated", stderr="")

        with mock.patch.object(portable.subprocess, "run", side_effect=invalid_wav):
            with self.assertRaisesRegex(SystemExit, "unexpected WAV format"):
                portable.verify_tts_portable_pack(
                    "speech-studio", self.root, "x86_64-unknown-linux-gnu"
                )

    def test_five_target_pack_evidence_preserves_verification_limits(self):
        evidence = Path(__file__).parent / "evidence" / "tts-five-target-offline-pack-run46290724177.json"
        record = __import__("json").loads(evidence.read_text(encoding="utf-8"))
        self.assertEqual(record["workflow_run_id"], 46290724177)
        self.assertEqual(record["verification"]["targets_passed"], 5)
        self.assertEqual(record["verification"]["targets_required"], 5)
        self.assertEqual(set(record["targets"]), {
            "x86_64-unknown-linux-gnu", "aarch64-unknown-linux-gnu",
            "x86_64-pc-windows-msvc", "aarch64-pc-windows-msvc",
            "aarch64-apple-darwin",
        })
        for target in record["targets"].values():
            archive = target["archive"]
            self.assertEqual(len(archive["sha256"]), 64)
            self.assertEqual(target["synthesis"]["existing_output_preservation"], "passed")
            self.assertEqual(len(target["synthesis"]["voices"]), 8)
            for voice in target["synthesis"]["voices"]:
                self.assertGreater(voice["audio_duration_seconds"], 0)
                self.assertLessEqual(voice["audio_duration_seconds"], 180)
                self.assertGreaterEqual(voice["speed"], 0.75)
                self.assertLessEqual(voice["speed"], 1.5)
        self.assertIn("not performed", record["verification"]["offline_network_isolation"])
        self.assertEqual(record["verification"]["memory"], "not measured")
        self.assertIn("not evaluated", record["verification"]["intelligibility_naturalness_pronunciation"])

    def test_five_target_tts_performance_evidence_is_pinned_and_limited(self):
        evidence = Path(__file__).parent / "evidence" / "tts-performance-smoke-run46330098152.json"
        record = __import__("json").loads(evidence.read_text(encoding="utf-8"))
        expected_targets = {
            "x86_64-unknown-linux-gnu", "aarch64-unknown-linux-gnu",
            "x86_64-pc-windows-msvc", "aarch64-pc-windows-msvc",
            "aarch64-apple-darwin",
        }
        self.assertEqual(record["workflow_run_id"], 46330098152)
        self.assertEqual(record["workflow_conclusion"], "success")
        self.assertEqual(set(record["targets"]), expected_targets)
        self.assertEqual(record["model_provenance"]["model_revision"],
                         portable.TTS_MANIFEST["model_revision"])
        self.assertEqual(record["model_provenance"]["asset_files"],
                         portable.TTS_MANIFEST["files"])
        self.assertEqual(record["model_provenance"]["lexicon_sha256"],
                         portable.TTS_MANIFEST["lexicon_sha256"])
        expected_manifest_sha = __import__("hashlib").sha256(
            __import__("json").dumps(
                portable.TTS_MANIFEST, sort_keys=True, separators=(",", ":")
            ).encode("utf-8")
        ).hexdigest()
        self.assertEqual(record["model_provenance"]["model_manifest_sha256"],
                         expected_manifest_sha)
        self.assertIn("network-denied execution", record["verification_scope"]["not_verified"])
        for target, entry in record["targets"].items():
            report = entry["evidence"]
            self.assertEqual(report["target"], target)
            self.assertEqual(report["model_manifest_sha256"], expected_manifest_sha)
            self.assertEqual(len(report["voices"]), 8)
            self.assertEqual(report["existing_output_preservation"], "passed")
            self.assertIn("not intelligibility", report["audio_quality"])
            self.assertGreater(report["archive"]["compressed_bytes"], 0)
            self.assertGreater(report["archive"]["extracted_bytes"], 0)
            self.assertEqual(len(report["archive"]["sha256"]), 64)
            for voice in report["voices"]:
                self.assertGreater(voice["wall_seconds"], 0)
                self.assertGreater(voice["audio_duration_seconds"], 0)
                self.assertGreater(voice["real_time_factor"], 0)
            if "windows" in target:
                self.assertIsNone(report["peak_child_rss_kib"])
            else:
                self.assertGreater(report["peak_child_rss_kib"], 0)


if __name__ == "__main__":
    unittest.main()
