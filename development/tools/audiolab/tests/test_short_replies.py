"""Unit checks for synthetic voice diagnostics. No recording, models or game."""
from collections import Counter
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from check_short_replies import capture, group_replies, score


class ShortReplies(unittest.TestCase):
    def test_identical_audio_is_one_trial_even_when_spelled_differently(self):
        voice = Mock()
        # Tiny changes below PCM16 resolution do not reach the WAV consumer.
        voice.render.side_effect = [np.array([.5, 0]), np.array([.5, 1e-8]), np.array([.5, .01])]
        groups = group_replies(voice, ("Готов.", "Готовь.", "Я готов."))
        self.assertEqual(list(groups.values()), [["Готов.", "Готовь."], ["Я готов."]])

    def test_ambiguous_audio_retains_shared_negation_check_but_no_exact_credit(self):
        stats = Counter()
        score(stats, ["Не готов.", "Не готовь."], "Готов.")
        score(stats, ["Готов.", "Готовь."], "Готов.")
        score(stats, ["Снять.", "Снять!"], "снять")
        self.assertEqual(stats, Counter(signals=3, ambiguous=2, distinct=1, exact=1, lost=1))

    def test_refusal_and_conflicting_labels_do_not_count_as_lost_words(self):
        stats = Counter()
        score(stats, ["Я не готов."], "")
        score(stats, ["Готов.", "Не готов."], "Готов.")
        score(stats, ["Снимай."], "Не снимай.")
        self.assertEqual(stats, Counter(signals=3, refused=1, distinct=2, ambiguous=1, added=1))

    def test_simulated_capture_has_lead_and_closing_pause(self):
        voice = Mock(threshold=120, pause_ms=1600)
        pcm, offset = capture(np.full(16000, 4000, dtype="<i2"), voice)
        self.assertEqual(offset, 200)
        self.assertEqual(len(pcm), 2900 * 16)
        self.assertAlmostEqual(float(pcm[16000]), 4000 / 32768, places=4)
        self.assertFalse(np.any(pcm[-16000:]))


if __name__ == "__main__":
    unittest.main()
