"""Deterministic checks for the short and continuous dialogue measurements."""
import hashlib
import io
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import compare_decoding as bench
from check_dialogue import continuous_speech, negated_edges, negation_edits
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

    def test_missing_extra_and_refused_are_separate(self):
        samples = [("negative", "first", "Нет, не уходи!"), ("negative", "second", "Не уходи."),
                   ("affirmative", "third", "Уходи."), ("controls", "fourth", "Небо синее.")]
        self.worker.recognize.side_effect = [
            dict(final=True, text="Нет, уходи"), bench.VoiceError("incomplete", "cut"),
            dict(final=True, text="Не уходи."), dict(final=True, text="Небо, синее!")]
        with patch.object(bench, "signals", return_value=samples):
            totals, _ = bench.compare(self.worker, [3], include_pairs=True)
        negative = totals[3]["negative"]
        self.assertEqual((negative["lost"], negative["added"], negative["finals"]), (1, 0, 1))
        self.assertEqual(negative["negations"], 2)
        self.assertEqual(totals[3]["affirmative"]["added"], 1)
        self.assertEqual(totals[3]["controls"]["negations"], 0)

    def test_exact_opposite_requires_the_other_reference_and_a_complete_answer(self):
        pairs = bench.NEGATION_PAIRS + bench.CHECK_PAIRS
        self.assertEqual(len(bench.OPPOSITES), 2 * len(pairs))
        for positive, negative in pairs:
            for target, other, kind in ((negative, positive, "negative"), (positive, negative, "affirmative")):
                with self.subTest(target=target):
                    stats = bench.Counter()
                    bench.measure_words(stats, target, other.upper() + "!", kind=kind)
                    self.assertEqual(stats["opposite"], 1)
                    for text in (target, "", other + " Потом."):
                        bench.measure_words(stats, target, text, kind=kind)
                    bench.measure_words(stats, target, other, kind="dialogue")
                    self.assertEqual(stats["opposite"], 1)

    def test_contrasts_have_balanced_minimal_pairs_and_independent_waveforms(self):
        import numpy as np
        from audiolab.calibrate import words

        self.worker.render.return_value = np.array([-1.0, 0.0, 1.0], dtype=np.float32)
        batch = list(bench.contrasts(self.worker))
        self.assertEqual(len(batch), 80)
        self.assertEqual(self.worker.render.call_count, len(batch))
        for index in range(0, 64, 2):
            positive, negative = batch[index:index + 2]
            self.assertEqual((positive[0], negative[0]), ("affirmative", "negative"))
            self.assertIsNot(positive[1], negative[1])
            self.assertEqual(bench.negations(positive[2]), [])
            self.assertEqual(bench.negations(negative[2]), ["не"])
            self.assertEqual(words(positive[2]), [w for w in words(negative[2]) if w != "не"])
        self.assertTrue(all(row[0] == "controls" for row in batch[64:]))
        np.testing.assert_array_equal(batch[0][1], [-32767 / 32768, 0, 32767 / 32768])


class NegatedTurns(unittest.TestCase):
    def test_preserved_marker_and_wrong_verb_are_reported_separately(self):
        reference = "Не закрывай дверь."
        self.assertEqual(negation_edits(reference, "НЕ закрывай дверь!"), 0)
        self.assertEqual(negation_edits(reference, "Не закрывает дверь."), 1)
        self.assertEqual(negation_edits("Дверьми не хлопай", "Дверьми не хвапай."), 1)
        for text in ("Закрывай дверь.", "Закрывай не дверь.", "Мне закрывай дверь.",
                     "Нет, закрывай дверь.", "Не закрывай не дверь.", "Не.", "Не трогай рычаг."):
            with self.subTest(text=text), self.assertRaises(RuntimeError):
                negation_edits(reference, text)

    def test_silent_edges_keep_the_same_samples_and_check_every_answer(self):
        import tempfile
        import wave
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            takes = root / "takes"
            takes.mkdir()
            phrase = "Дверьми не хлопай"
            (takes / "inside-word.txt").write_text(phrase, encoding="utf-8")
            samples = b"\x10\x00" * 28672
            with wave.open(str(takes / "inside-word.wav"), "wb") as wav:
                wav.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
                wav.writeframes(samples)
            sizes, starts = [], []

            def recognize(path):
                with wave.open(str(path), "rb") as wav:
                    raw = wav.readframes(wav.getnframes())
                    count = wav.getnframes()
                self.assertEqual(raw.count(samples), 1)
                self.assertFalse(any(raw.replace(samples, b"")))
                sizes.append(count)
                starts.append(raw.index(samples) // 2)
                start = raw.index(samples) // 32
                return dict(audioMs=(count + 15) // 16, startMs=start, endMs=start + 1200, text=phrase)

            worker = Mock()
            worker.transcribe.side_effect = recognize
            with patch("check_dialogue.LAB", root), patch("sys.stdout", new_callable=io.StringIO):
                negated_edges(worker, root)
                self.assertEqual(sizes, [32000, 32001, 54272, 41472, 67072, 28688, 28688, 67072])
                self.assertEqual(starts, [0, 0, 0, 12800, 12800, 1, 13, 12811])
                starts.clear()
                sizes.clear()
                negated_edges(worker, root, sweep=True)
                self.assertEqual(len(set(zip(starts, sizes, strict=True))), 36)
                self.assertEqual([s for s, n in zip(starts, sizes, strict=True) if n == 28688],
                                 list(range(16)))
                self.assertEqual([s for s, n in zip(starts, sizes, strict=True) if n == 67072],
                                 list(range(12800, 12816)))
                self.assertFalse(list(root.glob("*.wav")))
                worker.transcribe.side_effect = None
                worker.transcribe.return_value = dict(audioMs=2000, startMs=0, endMs=1200, text="Дверьми хлопай")
                with self.assertRaisesRegex(RuntimeError, "negation"):
                    negated_edges(worker, root)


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
