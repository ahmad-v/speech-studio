import unittest

from evaluate_asr_reference import normalize_words, scores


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


if __name__ == "__main__":
    unittest.main()
