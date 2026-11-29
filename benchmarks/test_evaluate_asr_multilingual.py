"""Scorer checks kept separate from actual model inference accuracy."""
import unittest
from evaluate_asr_multilingual import score


class MultilingualScorerTests(unittest.TestCase):
    def test_exact_unicode_transcription_has_zero_error(self):
        metrics = score("À côté d'été.", "à côté d'été")
        self.assertEqual(metrics["word_errors"], 0)
        self.assertEqual(metrics["character_errors"], 0)
        self.assertEqual(metrics["wer"], 0.0)
        self.assertEqual(metrics["cer"], 0.0)

    def test_word_and_character_errors_are_independently_counted(self):
        metrics = score("un petit café", "un grand cafe")
        self.assertEqual(metrics["word_errors"], 2)
        self.assertGreater(metrics["character_errors"], 0)
        self.assertAlmostEqual(metrics["wer"], 2 / 3)


if __name__ == "__main__":
    unittest.main()
