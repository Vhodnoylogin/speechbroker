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


if __name__ == "__main__":
    unittest.main()
