import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from run_diarization_inference import process_tree_rss_kib, run_inference


class ProcessTreeRssTests(unittest.TestCase):
    @unittest.skipUnless(Path("/proc/self/status").exists(), "Linux /proc is required")
    def test_process_tree_rss_is_bounded_nonnegative_and_includes_live_process(self):
        rss = process_tree_rss_kib(os.getpid())
        self.assertGreater(rss, 0)


class OfflineInferenceRunnerTests(unittest.TestCase):
    def test_inference_runner_records_runtime_and_sampled_process_tree(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            binary = root / "speech-studio"
            audio = root / "reference.wav"
            output = root / "hypothesis.json"
            trace = root / "network.trace"
            report = root / "runtime.json"
            binary.touch()
            audio.touch()

            class FakeProcess:
                pid = os.getpid()

                def __init__(self, command, **_kwargs):
                    Path(command[-2]).write_text("{}", encoding="utf-8")
                    self.poll_count = 0

                def poll(self):
                    self.poll_count += 1
                    return None if self.poll_count == 1 else 0

                def wait(self, timeout=None):
                    return 0

            with (
                patch("run_diarization_inference.subprocess.Popen", FakeProcess),
                patch("run_diarization_inference.process_tree_rss_kib", return_value=4096),
                patch("run_diarization_inference.time.monotonic", side_effect=[0.0, 0.0, 0.05]),
                patch("run_diarization_inference.time.sleep"),
            ):
                result = run_inference(binary, audio, output, trace, report)

            self.assertGreater(result["wall_seconds"], 0)
            self.assertEqual(result["peak_sampled_process_tree_rss_kib"], 4096)
            self.assertGreaterEqual(result["rss_samples"], 2)
            self.assertEqual(json.loads(report.read_text())["rss_sampling_interval_ms"], 50)
            self.assertTrue(output.is_file())

    def test_inference_runner_never_overwrites_existing_outputs(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            binary, audio = root / "app", root / "audio.wav"
            output, trace, report = root / "result.json", root / "trace", root / "runtime.json"
            output.write_text("keep", encoding="utf-8")
            with self.assertRaisesRegex(FileExistsError, "Refusing to overwrite"):
                run_inference(binary, audio, output, trace, report)
            self.assertEqual(output.read_text(encoding="utf-8"), "keep")


if __name__ == "__main__":
    unittest.main()
