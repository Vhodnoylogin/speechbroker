"""Verify the offline decoder benchmark with no child or speech models."""
from collections import Counter
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).parent))
import compare_native as bench


class NativeComparison(unittest.TestCase):
    def test_trigger_history_and_final_end(self):
        import numpy as np

        # A brief click cannot open the turn. Keep a soft word and the
        # internal pause. Both terminal digital silences are trimmed.
        x = np.zeros((200, 320), dtype=np.float32)
        x[:2] = 0.2
        x[55:62] = 0.001
        x[80:90] = 0.1
        x[95:110] = 0.2
        pcm = x.reshape(-1)
        np.testing.assert_array_equal(bench.aligned(pcm), x[46:110].reshape(-1))
        np.testing.assert_array_equal(bench.aligned(pcm[:5 * 320]), pcm[:5 * 320])

    def test_nonempty_and_refused_are_distinct(self):
        stats = Counter()
        for text in ("Не уходи.", "Уходи.", "", "Нет, уходи."):
            bench.measure_words(stats, "Не уходи.", text)
        self.assertEqual((stats["finals"], stats["exact"], stats["total"]), (3, 1, 4))
        self.assertEqual((stats["negations"], stats["lost"], stats["added"]), (3, 2, 1))

    def test_marker_position_is_checked_independently_of_marker_count(self):
        stats = Counter()
        bench.measure_words(stats, "Не закрывай дверь.", "Закрывай не дверь!")
        self.assertEqual((stats["lost"], stats["added"], stats["negations"], stats["shifted"]), (0, 0, 0, 1))

    def test_validation_is_separate_and_balanced(self):
        import numpy as np
        from unittest.mock import Mock
        from audiolab.calibrate import words

        worker = Mock()
        worker.render.return_value = np.zeros(10, dtype=np.float32)
        samples = list(bench.signals(worker, validation=True))
        self.assertEqual(Counter(k for k, _, _ in samples), dict(affirmative=24, negative=24, controls=12))
        for i in range(0, 48, 2):
            positive, negative = words(samples[i][2]), words(samples[i + 1][2])
            self.assertEqual(negative.count("не"), 1)
            self.assertEqual(positive, [w for w in negative if w != "не"])

    def test_replies_identify_one_complete_request(self):
        reply = dict(utteranceId=7, serial=1, status=bench.wire.STATUS_OK, failed="", lostSamples=0,
                     fragments=[dict(text=" Не "), dict(text=" уходи. ")])
        self.assertEqual(bench.read_result(reply, 7), "Не уходи.")
        for key, value in (("utteranceId", 6), ("serial", 2), ("lostSamples", 1),
                           ("status", bench.wire.STATUS_FAILED), ("failed", "broken")):
            with self.subTest(key=key), self.assertRaises(RuntimeError):
                bench.read_result({**reply, key: value}, 7)

    def test_each_shift_has_distinct_requests_for_one_unchanged_recording(self):
        import tempfile
        import numpy as np

        calls = []

        def read(child, logs, pcm, turn_id, request_id, serial, final):
            calls.append((turn_id, request_id, serial, final, pcm.copy()))
            return "Дверьми не хлопай.", 5

        with tempfile.TemporaryDirectory() as directory:
            lab = Path(directory)
            (lab / "takes").mkdir()
            (lab / "takes/inside-word.txt").write_text("Дверьми не хлопай.", encoding="utf-8")
            signal = np.linspace(.01, .05, 16000, dtype=np.float32)
            with patch.object(bench, "LAB", lab), patch("audiolab.files.read_wav", return_value=signal), \
                    patch.object(bench, "exchange_audio", side_effect=read):
                results = list(bench.phase_readings(None, [], 320000))
        self.assertEqual(len(results), 44)
        self.assertEqual([r[0] for r in results], ["interim", "final"] * 22)
        self.assertEqual(len({row[4].tobytes() for row in calls}), 22)
        for i in range(22):
            a, b = calls[2 * i:2 * i + 2]
            self.assertEqual(a[:4], (i + 1, 2 * i + 1, 1, False))
            self.assertEqual(b[:4], (i + 1, 2 * i + 2, 2, True))
            np.testing.assert_array_equal(a[4], b[4])

    def test_phases_request_one_interim_without_optional_review(self):
        import struct
        from array import array

        pcm = array("f", (.25, -.25))
        ok = dict(utteranceId=8, serial=1, status=bench.wire.STATUS_OK,
                  fragments=[dict(text="Не уходи.")], failed="", lostSamples=0, latencyMs=5)
        original = bench.wire.request_body(8, 7, 1, True, pcm)
        self.assertEqual(original, struct.pack("<qqiiIII", 8, 7, 1, 1, 0, 0, 2) + pcm.tobytes())
        for final in (False, True):
            with patch.object(bench.wire, "exchange") as exchange, \
                    patch.object(bench.wire, "parse_reply", return_value=ok):
                result = bench.exchange_audio(None, [], pcm, 7, 8, 1, final)
            self.assertEqual(result, ("Не уходи.", 5))
            expected = struct.pack("<qqiiIII", 8, 7, 1, int(final), 0, int(not final), 2)
            self.assertEqual(exchange.call_args.args[3],
                             bench.wire.frame(bench.wire.REQUEST, expected + pcm.tobytes()))

    def test_only_the_command_benchmark_overrides_child_threads(self):
        place = dict(exe="child", weights="weights", library="lib")
        with patch.object(bench.wire.subprocess, "Popen") as start:
            bench.wire.start_child(place)
            bench.wire.start_child(place, model_id="whisper-ru-small", threads=4)
        for call, model_id, threads in zip(start.call_args_list, ("whisper-ru", "whisper-ru-small"), ("0", "4")):
            args = call.args[0]
            self.assertEqual(args[args.index("--threads") + 1], threads)
            self.assertEqual(args[args.index("--model-id") + 1], model_id)


if __name__ == "__main__":
    unittest.main()
