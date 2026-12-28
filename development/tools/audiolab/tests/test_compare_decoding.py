"""Deterministic checks for the short and continuous dialogue measurements."""
import hashlib
import io
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import compare_decoding as bench
from check_dialogue import continuous_speech
from dialogue_examples import DIALOGUE


class CompareDecoding(unittest.TestCase):
    def setUp(self):
        self.worker = Mock()
        self.worker.recognizer.settings = {"beamSize": 3}

    def test_same_inputs_rotated_order_and_separate_error_counts(self):
        spoken, second, quiet = object(), object(), object()
        samples = [("recorded", spoken, "Не бери."), ("dialogue", second, "Стой!"), ("silence", quiet, "")]
        calls = []

        def recognize(key, pcm, offset, deadline):
            width = self.worker.recognizer.settings["beamSize"]
            calls.append((pcm, width))
            if pcm is quiet:
                raise bench.VoiceError("no_speech", "silence")
            if pcm is second:
                if width == 5:
                    raise bench.VoiceError("incomplete", "cut")
                return dict(final=True, text="стой")
            return dict(final=True, text="НЕ бери" if width == 1 else "Бери.")

        self.worker.recognize.side_effect = recognize
        with patch.object(bench, "signals", return_value=samples):
            totals, timings = bench.compare(self.worker, [3, 1, 5])
        self.assertEqual(calls, [(spoken, 3), (spoken, 1), (spoken, 5),
                                 (second, 1), (second, 5), (second, 3),
                                 (quiet, 5), (quiet, 3), (quiet, 1)])
        self.assertEqual(totals[3]["recorded"]["negations"], 1)
        self.assertEqual(totals[1]["recorded"]["negations"], 0)
        self.assertEqual(totals[1]["recorded"]["better"], 1)
        self.assertEqual(totals[5]["dialogue"]["worse"], 1)
        self.assertEqual(totals[5]["dialogue"]["errors"], 1)
        self.assertEqual(totals[5]["dialogue"]["finals"], 0)
        self.assertEqual([len(times) for times in timings.values()], [2, 2, 2])
        self.assertEqual(self.worker.recognizer.settings, {"beamSize": 3})

    def test_false_final_on_cut_is_an_error_even_with_the_expected_text(self):
        self.worker.recognize.return_value = dict(final=True, text="Да.")
        with patch.object(bench, "signals", return_value=[("cut", object(), "Да.")]):
            with self.assertRaisesRegex(RuntimeError, "Unexpected cut"):
                bench.compare(self.worker, [1])
        self.assertEqual(self.worker.recognizer.settings, {"beamSize": 3})


class ContinuousSpeech(unittest.TestCase):
    def setUp(self):
        self.worker = Mock()
        self.target = Mock()
        self.target.read_bytes.return_value = b"audio"
        self.reference = " ".join(DIALOGUE)
        self.worker.render.return_value = dict(audioMs=35646, sha256=hashlib.sha256(b"audio").hexdigest())
        self.worker.transcribe.return_value = dict(text=self.reference, startMs=0, endMs=34800,
                                                  audioMs=35646, segments=[{}, {}])

    def report(self):
        with patch("sys.stdout", new_callable=io.StringIO) as output:
            continuous_speech(self.worker, "test-voice", self.target)
        return output.getvalue()

    def test_one_wav_with_independent_lexical_and_timing_checks(self):
        self.assertLessEqual(len(self.reference), 500)
        report = self.report()
        self.worker.render.assert_called_once_with(self.reference, voice="test-voice", wav=self.target)
        self.worker.transcribe.assert_called_once_with(self.target)
        self.assertIn("20/20 exact phrases in order, 0/72 word edits", report)
        phrases = list(DIALOGUE)
        phrases[1], phrases[2] = phrases[2], phrases[1]
        self.worker.transcribe.return_value["text"] = " ".join(phrases)
        report = self.report()
        self.assertIn("19/20 exact phrases in order", report)
        self.assertNotIn(" 0/72 word edits", report)
        self.assertNotIn(DIALOGUE[0], report)

    def test_reject_shortened_or_unrelated_answer(self):
        result = self.worker.transcribe.return_value
        for key, value, error in (
                ("endMs", 30000, "decoder window"), ("audioMs", 35000, "decoder window"),
                ("text", " ".join(DIALOGUE[:-1]), "first or last"),
                ("text", " ".join(DIALOGUE[1:]), "first or last"),
                ("text", self.reference.replace("Не закрывай", "Закрывай"), "negation")):
            with self.subTest(key=key, error=error), patch.dict(result, {key: value}):
                with self.assertRaisesRegex(RuntimeError, error):
                    self.report()
        self.target.read_bytes.return_value = b"changed"
        self.worker.transcribe.reset_mock()
        with self.assertRaisesRegex(RuntimeError, "receipt"):
            self.report()
        self.worker.transcribe.assert_not_called()


if __name__ == "__main__":
    unittest.main()
