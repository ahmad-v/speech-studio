from __future__ import annotations

import json
from pathlib import Path
import tempfile
import unittest

from evaluate_language_identification import summarize
from verify_language_id_network_trace import attach_trace


def record(locale: str, expected: str, predicted: str, confidence: float = 0.8) -> dict:
    return {
        "locale": locale,
        "language": locale,
        "expected_language_code": expected,
        "predicted_language_code": predicted,
        "probability": confidence,
        "duration_seconds": 2.0,
        "runtime": {
            "wall_seconds": 0.5,
            "sampled_peak_process_rss_kib": 1000,
        },
    }


class LanguageIdentificationMetricTests(unittest.TestCase):
    def test_reports_per_language_accuracy_and_off_target_confusions(self):
        samples = [
            record("de_de", "de", "de"), record("de_de", "de", "en"),
            record("es_419", "es", "es"), record("es_419", "es", "es"),
            record("fr_fr", "fr", "fr"), record("fr_fr", "fr", "de"),
            record("it_it", "it", "it"), record("it_it", "it", "it"),
        ]
        metrics = summarize(samples)
        self.assertEqual(metrics["sample_count"], 8)
        self.assertEqual(metrics["correct_count"], 6)
        self.assertEqual(metrics["accuracy"], 0.75)
        self.assertEqual(metrics["languages"]["de_de"]["accuracy"], 0.5)
        self.assertEqual(metrics["confusion_matrix"]["de"]["en"], 1)
        self.assertEqual(metrics["confusion_matrix"]["fr"]["de"], 1)

    def test_rejects_inconsistent_independent_language_labels(self):
        samples = [
            record("de_de", "es", "de"), record("de_de", "es", "es"),
            record("es_419", "es", "es"), record("es_419", "es", "es"),
            record("fr_fr", "fr", "fr"), record("fr_fr", "fr", "fr"),
            record("it_it", "it", "it"), record("it_it", "it", "it"),
        ]
        with self.assertRaisesRegex(ValueError, "does not match"):
            summarize(samples)

    def test_records_network_trace_digest_only_after_clean_trace(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            metrics = root / "metrics.json"
            trace = root / "network.trace"
            metrics.write_text(json.dumps({"evaluation": "language-id"}), encoding="utf-8")
            trace.write_bytes(b"+++ exited with 0 +++\n")
            evidence = attach_trace(metrics, trace)
            self.assertFalse(evidence["ip_network_syscalls_observed"])
            self.assertEqual(json.loads(metrics.read_text(encoding="utf-8"))["network_isolation"], evidence)

    def test_fails_if_trace_contains_ip_network_syscall(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            metrics = root / "metrics.json"
            trace = root / "network.trace"
            metrics.write_text(json.dumps({"evaluation": "language-id"}), encoding="utf-8")
            trace.write_bytes(b"socket(AF_INET, SOCK_STREAM, 0) = 3\n")
            with self.assertRaisesRegex(ValueError, "IP network syscalls"):
                attach_trace(metrics, trace)


if __name__ == "__main__":
    unittest.main()
