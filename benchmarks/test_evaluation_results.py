import json
import unittest
from pathlib import Path


class RecordedAsrEvaluationTests(unittest.TestCase):
    def test_reference_workflow_uses_portable_whisper_kernels(self):
        workflow = (Path(__file__).parents[1] / ".github/workflows/asr-reference-evaluation.yml").read_text()
        toolchain = (Path(__file__).parents[1] / ".github/cmake/ggml-portable.cmake").read_text()
        configure = workflow.index("Configure portable Whisper CPU kernels")
        invalidate = workflow.index("Invalidate cached Whisper native build")
        build = workflow.index("Build CPU-only ASR CLI")
        inference = workflow.index("Measure WER, CER, wall time, memory and network-isolated inference")
        self.assertLess(configure, build)
        self.assertLess(invalidate, build)
        self.assertLess(build, inference)
        self.assertIn("sudo unshare --net", workflow)
        self.assertIn("setpriv", workflow)
        self.assertIn("--network-isolation isolated-linux-network-namespace", workflow)
        self.assertIn("installed_file_sha256", workflow)
        self.assertIn(".github/cmake/ggml-portable.cmake')", workflow)
        self.assertIn("-DCMAKE_TOOLCHAIN_FILE=${GITHUB_WORKSPACE}/.github/cmake/ggml-portable.cmake", workflow)
        self.assertIn("CMAKE_TOOLCHAIN_FILE=${GITHUB_WORKSPACE}/.github/cmake/ggml-portable.cmake", workflow)
        self.assertIn("set(GGML_NATIVE OFF CACHE BOOL", toolchain)

    def test_result_matches_the_pinned_fixture_and_model(self):
        root = Path(__file__).parent
        result = json.loads((root / "results/asr-whisper-tiny-en-jfk-141s-2026-11-29.json").read_text())
        fixture = json.loads((root / "fixtures/jfk-inaugural-first-141s.json").read_text())
        self.assertEqual(result["fixture"]["audio_sha256"], fixture["audio_sha256"])
        self.assertEqual(result["model"]["id"], "whisper-tiny-en")
        self.assertEqual(result["model"]["sha256"], "921e4cf8686fdd993dcd081a5da5b6c365bfde1162e72b08d75ac75289920b1f")
        self.assertEqual(result["workflow"]["run_id"], 46259404165)

    def test_network_namespace_reference_records_installed_hash_and_actual_inference(self):
        root = Path(__file__).parent
        result = json.loads(
            (root / "results/asr-whisper-tiny-en-jfk-141s-network-namespace-run46358188724.json").read_text()
        )
        self.assertEqual(result["workflow"]["run_id"], 46358188724)
        self.assertEqual(
            result["workflow"]["evaluated_inference_commit"],
            "b348c1a41c871e68f3c05b8f96f7482a8c7f63f6",
        )
        self.assertEqual(len(result["workflow"]["later_pull_request_commits"]), 2)
        self.assertEqual(result["network_isolation"], "isolated-linux-network-namespace")
        self.assertEqual(result["model"]["installed_file_sha256"], result["model"]["sha256"])
        self.assertEqual(result["audio"]["sha256"], "a9ac5238ded52f67ce9233db976e3a8ecaf479f9ec3352fed281eb2d66cda37c")
        self.assertEqual(result["scores"]["word_errors"], 8)
        self.assertEqual(result["scores"]["character_errors"], 18)
        self.assertGreater(len(result["hypothesis_text"]), 100)
        self.assertIn("no IPv4/IPv6 socket", result["offline_evidence"])
        self.assertIn("not representative accuracy evidence", result["limitations"][0])

    def test_repeat_run_records_same_fixture_scores_and_distinct_runtime(self):
        root = Path(__file__).parent
        result = json.loads((root / "results/asr-whisper-tiny-en-jfk-141s-2026-11-29-run46262921545.json").read_text())
        first = json.loads((root / "results/asr-whisper-tiny-en-jfk-141s-2026-11-29.json").read_text())
        self.assertEqual(result["workflow"]["run_id"], 46262921545)
        self.assertEqual(result["fixture"]["audio_sha256"], first["fixture"]["audio_sha256"])
        fixture = json.loads((root / "fixtures/jfk-inaugural-first-141s.json").read_text())
        import hashlib
        self.assertEqual(result["fixture"]["reference_sha256"], hashlib.sha256(fixture["reference_text"].encode("utf-8")).hexdigest())
        self.assertEqual(result["model"]["sha256"], first["model"]["sha256"])
        self.assertEqual(result["scores"]["wer"], first["scores"]["wer"])
        self.assertEqual(result["scores"]["cer"], first["scores"]["cer"])
        self.assertAlmostEqual(result["runtime"]["wall_seconds"], 9.440493386)
        self.assertIn("not a representative accuracy benchmark", result["limitations"][0])

    def test_portable_kernel_run_records_actual_inference_measurements(self):
        root = Path(__file__).parent
        result = json.loads(
            (root / "results/asr-whisper-tiny-en-jfk-141s-2026-11-29-run46274040056.json").read_text()
        )
        self.assertEqual(result["workflow"]["run_id"], 46274040056)
        self.assertEqual(result["workflow"]["source_commit"], "3bc6ae288f95d6c5732c79256c5c6659dbe6c5c1")
        self.assertIn("portable ggml toolchain", result["workflow"]["build_profile"])
        self.assertEqual(result["model"]["sha256"], "921e4cf8686fdd993dcd081a5da5b6c365bfde1162e72b08d75ac75289920b1f")
        self.assertEqual(result["fixture"]["audio_sha256"], "a9ac5238ded52f67ce9233db976e3a8ecaf479f9ec3352fed281eb2d66cda37c")
        self.assertEqual(result["scores"]["word_errors"], 8)
        self.assertEqual(result["scores"]["character_errors"], 18)
        self.assertAlmostEqual(result["runtime"]["wall_seconds"], 9.547938809)
        self.assertAlmostEqual(result["runtime"]["real_time_factor"], 9.547938809 / 141.0)
        self.assertEqual(result["runtime"]["peak_child_rss_kib"], 400076)
        self.assertIn("no IPv4/IPv6 network calls", result["offline_evidence"])
        self.assertIn("not a representative accuracy benchmark", result["limitations"][0])

    def test_result_does_not_overstate_single_fixture_accuracy(self):
        root = Path(__file__).parent
        result = json.loads((root / "results/asr-whisper-tiny-en-jfk-141s-2026-11-29.json").read_text())
        self.assertEqual(result["scores"]["word_errors"], 8)
        self.assertEqual(result["scores"]["reference_words"], 230)
        self.assertAlmostEqual(result["scores"]["wer"], 8 / 230)
        self.assertIn("multilingual accuracy", result["not_measured"])
        self.assertTrue(any("One English recording" in item for item in result["limitations"]))

    def test_80_record_multilingual_result_preserves_per_language_evidence(self):
        root = Path(__file__).parent
        result = json.loads(
            (root / "results/asr-whisper-tiny-multilingual-fleurs-dev-80-2026-11-29-run46289941079.json").read_text()
        )
        self.assertEqual(result["workflow"]["run_id"], 46289941079)
        self.assertEqual(result["workflow"]["artifact_zip_sha256"], "a633b3aead07cec319dd0f895c5deb3ec484423af3fde2eb18f5be7284ef2c42")
        self.assertEqual(result["model"]["sha256"], "be07e048e1e599ad46341c8d2a135645097a538221678b7acdd1b1919c6e1b21")
        self.assertEqual(result["dataset"]["sample_count"], 80)
        metrics = result["language_metrics"]
        self.assertEqual({item["samples"] for item in metrics.values()}, {20})
        self.assertEqual(metrics["de_de"]["word_errors"], 88)
        self.assertEqual(metrics["fr_fr"]["character_errors"], 389)
        for item in metrics.values():
            self.assertAlmostEqual(item["wer"], item["word_errors"] / item["reference_words"])
            self.assertAlmostEqual(
                item["cer"], item["character_errors"] / item["reference_characters_without_spaces"]
            )
        self.assertIn("language-identification accuracy", result["not_measured"])
        self.assertTrue(any("not a population-representative" in item for item in result["limitations"]))

    def test_expanded_fleurs_run_records_exact_workflow_metrics_and_limits(self):
        path = Path(__file__).parent / "results/asr-whisper-tiny-multilingual-fleurs-80-2026-11-30-run46327571348.json"
        result = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(result["workflow"]["id"], 46327571348)
        self.assertEqual(result["workflow"]["artifact_sha256"], "57b0aed3ebaa1d2b0c33fd2f3324b404dcbb4628c0ada17d09d60b0f3ae6d653")
        self.assertEqual(result["model"]["sha256"], "be07e048e1e599ad46341c8d2a135645097a538221678b7acdd1b1919c6e1b21")
        self.assertEqual(result["dataset"]["revision"], "70bb2e84b976b7e960aa89f1c648e09c59f894dd")
        self.assertEqual({metrics["samples"] for metrics in result["languages"].values()}, {20})
        self.assertEqual(result["languages"]["de_de"]["word_errors"], 88)
        self.assertAlmostEqual(result["languages"]["fr_fr"]["wer"], 207 / 475)
        for metrics in result["languages"].values():
            self.assertAlmostEqual(metrics["wer"], metrics["word_errors"] / metrics["reference_words"])
            self.assertAlmostEqual(
                metrics["cer"],
                metrics["character_errors"] / metrics["reference_characters_without_spaces"],
            )
        self.assertFalse(result["execution"]["sample_audio_or_transcripts_uploaded"])
        self.assertTrue(any(item.startswith("Language-identification accuracy") for item in result["not_measured"]))
        self.assertTrue(any("not a randomized or population-representative" in item for item in result["limitations"]))


if __name__ == "__main__":
    unittest.main()
