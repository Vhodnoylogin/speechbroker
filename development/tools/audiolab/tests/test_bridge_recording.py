"""Check recording and bid accounting without weights or game processes."""
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import check_bridge_recording as recording
from check_bridge_pairs import verify


class BridgeRecording(unittest.TestCase):
    def setUp(self):
        self.yes, self.no = recording.PAIR
        self.rows = [(kind, self.no, text, 10) for kind, text in (
            ("raw", "дверьмени хвапой"), ("lead", "Две ремени хвапой."),
            ("end", "дверьмени хвапы"), ("both", "дверьми не хвапать"))]

    def test_preserves_all_four_transcripts_and_both_controls(self):
        with patch.object(recording, "run_host") as host:
            self.assertEqual(recording.verify_readings("host", self.rows), 1)
        host.assert_called_once_with("host", [self.yes, self.no],
                                     [(self.yes, self.yes), (self.no, self.no),
                                      ("дверьмени хвапой", None), ("Две ремени хвапой.", None),
                                      ("дверьмени хвапы", None), ("дверьми не хвапать", self.no)])

    def test_incomplete_or_wordless_measurement_is_not_a_pass(self):
        with patch.object(recording, "run_host"):
            for rows in (self.rows[:3], self.rows[::-1], self.rows[:3] + [("both", self.no, ".", 10)],
                         self.rows[:3] + [("both", self.no, "дверьми хлопай", 10)]):
                with self.subTest(rows=rows), self.assertRaises(RuntimeError):
                    recording.verify_readings("host", rows)

    def test_wrong_bid_fails_even_when_nobody_wins(self):
        header = "utterance 1: 'Две ремени хвапой.'\n"
        expected = [("Две ремени хвапой.", None)]
        verify(header + "    bids      : 0\n    won       : nobody\n", expected)
        bid = f"    bids      : 1\n        test.pairs  0.50  cheap  phrase '{self.yes}'\n"
        for result in ("nobody", "test.pairs"):
            with self.subTest(result=result), self.assertRaises(RuntimeError):
                verify(header + bid + f"    won       : {result}\n", expected)

    def test_paired_context_is_identical_for_both_readings(self):
        pairs = [("Рискуй.", "Не рискуй."), ("Закрывай дверь.", "Не закрывай дверь."),
                 ("Он мне доверяет.", "Он мне не доверяет.")]
        readings = [
            ("affirmative", pairs[0][0], "Рискуй!", 10), ("negative", pairs[0][1], "Мирискуй.", 10),
            ("affirmative", pairs[1][0], "Закрывай дверь", 10),
            ("negative", pairs[1][1], "Не закрывай дверь!", 10),
            ("affirmative", pairs[2][0], "Он мне доверяет.", 10), ("negative", pairs[2][1], ".", 10),
        ]
        with patch.object(recording, "run_host") as host:
            result = recording.verify_pairs("host", pairs, readings)
        self.assertEqual(result, {"exact": 4, "affirmative": 3, "negative": 1, "abstained": 2})
        self.assertEqual(len(host.call_args_list), len(pairs))
        self.assertEqual(host.call_args_list[0].args,
                         ("host", ("рискуй", "не рискуй"), [("Рискуй!", "рискуй"), ("Мирискуй.", None)]))
        self.assertEqual(host.call_args_list[-1].args[2][-1], (".", None))

    def test_paired_check_requires_distinct_ordered_inputs(self):
        readings = [("affirmative", self.yes, self.yes, 10), ("negative", self.no, self.no, 10)]
        with patch.object(recording, "run_host"):
            for rows in (readings[:1], readings[::-1], readings[:1] + [("negative", self.yes, self.no, 10)],
                         readings[:1] + [("negative", self.no, "", 10)]):
                with self.subTest(rows=rows), self.assertRaises(RuntimeError):
                    recording.verify_pairs("host", [recording.PAIR], rows)

    def test_exact_reversal_never_counts_as_a_correct_command(self):
        # Two identical transcripts are indistinguishable to the subscriber.
        # The test still has the original references and must flag the second bid.
        pair = ("Рискуй.", "Не рискуй.")
        readings = [("affirmative", pair[0], pair[0], 10), ("negative", pair[1], pair[0], 10)]
        report = "".join(
            f"utterance {i}: 'Рискуй.'\n    bids      : 1\n"
            "        test.pairs  1.00  cheap  phrase 'рискуй'\n    won       : test.pairs\n"
            for i in (1, 2))

        def replay(host, declared, expected):
            verify(report, expected)

        with patch.object(recording, "run_host", replay), self.assertRaisesRegex(
                RuntimeError, "1 unexpected decisions"):
            recording.verify_pairs("host", [pair], readings)


if __name__ == "__main__":
    unittest.main()
