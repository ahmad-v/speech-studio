import hashlib
import json
import unittest
import wave
from pathlib import Path

from evaluate_asr_reference import REFERENCE_MANIFEST, normalize_words, scores, transcript_text


class AsrReferenceMetricTests(unittest.TestCase):
    def test_normalizes_case_punctuation_and_unicode(self):
        self.assertEqual(
            normalize_words("HÉLLO, world!"),
            ["héllo", "world"],
        )

    def test_exact_transcription_has_zero_word_and_character_error(self):
        result = scores("A quick test.", "a quick test")
        self.assertEqual(result["word_errors"], 0)
        self.assertEqual(result["character_errors"], 0)
        self.assertEqual(result["wer"], 0.0)
        self.assertEqual(result["cer"], 0.0)

    def test_word_edit_distance_counts_insertions_substitutions_and_deletions(self):
        result = scores("one two three", "one new three four")
        self.assertEqual(result["word_errors"], 2)
        self.assertAlmostEqual(result["wer"], 2 / 3)

    def test_character_error_ignores_punctuation_and_whitespace(self):
        result = scores("naïve café", "naïve, cafe")
        self.assertEqual(result["character_errors"], 1)
        self.assertEqual(result["reference_characters_without_spaces"], 9)

    def test_srt_metrics_exclude_cue_numbers_and_timecodes(self):
        srt = (
            "1\n00:00:00,000 --> 00:00:02,000\n"
            "Ask not what you can do.\n\n"
            "2\n00:00:02,100 --> 00:00:04,000\n"
            "Your country.\n\n"
        )
        self.assertEqual(
            transcript_text(srt),
            "Ask not what you can do. Your country.",
        )
        self.assertEqual(
            scores("Ask not what you can do Your country", transcript_text(srt))["wer"],
            0.0,
        )

    def test_pinned_archival_fixture_matches_its_manifest(self):
        manifest = json.loads(REFERENCE_MANIFEST.read_text(encoding="utf-8"))
        audio = REFERENCE_MANIFEST.parent / manifest["audio_file"]
        self.assertEqual(audio.stat().st_size, manifest["audio_bytes"])
        self.assertEqual(hashlib.sha256(audio.read_bytes()).hexdigest(), manifest["audio_sha256"])
        with wave.open(str(audio), "rb") as sample:
            self.assertEqual(sample.getframerate(), manifest["sample_rate_hz"])
            self.assertEqual(sample.getnchannels(), manifest["channels"])
            self.assertEqual(sample.getnframes() / sample.getframerate(), manifest["duration_seconds"])
        self.assertGreater(len(normalize_words(manifest["reference_text"])), 150)


if __name__ == "__main__":
    unittest.main()
