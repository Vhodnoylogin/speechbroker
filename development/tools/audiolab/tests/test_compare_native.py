"""Verify the offline decoder benchmark with no child or speech models."""
from collections import Counter
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).parent))
import compare_native as bench


class NativeComparison(unittest.TestCase):
    def test_quiet_onset_is_measured_after_padding_and_dither(self):
        import numpy as np

        low, high = np.full(4800, 119 / 32768), np.full(320, 120 / 32768)
        signal = np.r_[low, high]
        self.assertTrue(bench.quiet_lead(signal))
        self.assertTrue(bench.quiet_lead(np.r_[np.full(321, -2 / 32768), signal]))
        self.assertFalse(bench.quiet_lead(np.r_[np.zeros(6000), high]))
        self.assertFalse(bench.quiet_lead(np.r_[low[320:], high, high]))
        self.assertFalse(bench.quiet_lead(np.zeros(32000)))
        self.assertFalse(bench.quiet_lead(np.pad(signal, (0, 32001 - len(signal)))))
        padded = np.pad(signal, (5120, 32000 - len(signal)))
        self.assertTrue(bench.quiet_lead(padded))
        padded[5119] = -1 / 32768
        self.assertFalse(bench.quiet_lead(padded))

    def test_quiet_recordings_are_unmodified_adapter_windows_without_synthesis(self):
        from dialogue_examples import negations

        samples = list(bench.quiet_recordings())
        self.assertGreater(len(samples), 1)
        self.assertTrue(any(negations(ref) for _, _, ref in samples))
        with patch.object(bench, "quiet_recordings", return_value=samples), \
             patch.object(bench, "aligned", side_effect=AssertionError("Already aligned")), \
             patch.object(bench, "exchange_audio", return_value=("Ответ.", 1)) as submit:
            output = list(bench.corpus_readings(None, None, [], 320000, False, quiet=True))
        self.assertEqual(len(output), len(samples))
        for (kind, pcm, _), call in zip(samples, submit.call_args_list):
            self.assertEqual(kind, "quiet")
            self.assertTrue(bench.quiet_lead(pcm))
            self.assertEqual(call.args[2].tobytes(), pcm.tobytes())

    def test_quiet_validation_uses_reproducible_background_and_keeps_polarity(self):
        import numpy as np

        short = np.full(12 * 320, 0.25, dtype=np.float32)
        corpus = [("negative", short, "Не уходи."), ("affirmative", short, "Уходи."),
                  ("controls", np.tile(short, 8), "Длиннее двух секунд.")]
        with patch.object(bench, "signals", return_value=corpus) as readings:
            first = list(bench.quiet_validation(None))
            second = list(bench.quiet_validation(None))
            readings.assert_called_with(None, validation=True)
        self.assertEqual([(kind, text) for kind, _, text in first],
                         [("negative", "Не уходи."), ("affirmative", "Уходи.")])
        for (_, pcm, _), (_, repeated, _) in zip(first, second):
            self.assertTrue(bench.quiet_lead(pcm))
            np.testing.assert_array_equal(pcm, repeated)
            np.testing.assert_array_equal(pcm[-len(short):], short)
            self.assertLessEqual(np.max(np.abs(pcm[:-len(short)])), 17 / 32768)
        self.assertFalse(np.array_equal(first[0][1], first[1][1]))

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

    def test_input_comparison_separates_edges_and_preserves_the_audio(self):
        import numpy as np
        from audiolab.files import read_wav

        self.assertEqual(bench.DEMO, ("закрой дверь", "проверка связи", "что вокруг"))
        self.assertNotEqual(bench.DEMO, bench.wire.PROBE_VOCABULARY)
        pcm = read_wav(bench.LAB / "takes/inside-word.wav")
        with patch.object(bench, "exchange_audio", return_value=("Дверьми не хлопай.", 1)) as submit:
            frames = list(bench.input_readings(None, [], 320000, clock="onset"))
        self.assertEqual([row[0] for row in frames], ["raw", "lead", "end", "both"])
        self.assertEqual([call.kwargs["origin_ms"] for call in submit.call_args_list], [0, 320, 0, 320])
        for i, call in enumerate(submit.call_args_list, 1):
            self.assertEqual(call.args[3:], (i, i, 1, True))
        raw, lead, end, both = [call.args[2] for call in submit.call_args_list]
        np.testing.assert_array_equal(raw, pcm)
        np.testing.assert_array_equal(lead, np.pad(raw, (5120, 0)))
        np.testing.assert_array_equal(end, raw[:26560])
        np.testing.assert_array_equal(both, lead[:31680])
        with patch.object(bench, "aligned", return_value=pcm):
            with self.assertRaisesRegex(RuntimeError, "no longer isolates"):
                list(bench.input_readings(None, [], 320000))

    def test_profile_and_vocabulary_select_fragment_clock(self):
        for folder, hints, clock in (
            ("whisper-ru-small", bench.DEMO, "hop"),
            ("whisper-ru-turbo", bench.DEMO, "onset"),
            ("whisper-ru-small", (), "buffer"),
            ("whisper-ru-turbo", (), "buffer"),
        ):
            model = bench.wire.profile_for(Path("local") / folder, default="whisper-ru-small")
            self.assertEqual(model, folder)
            with self.subTest(model=model, hints=hints), patch.object(bench.wire, "exchange"), \
                 patch.object(bench.wire, "checked_hello", return_value={"maxSamples": 320000}), \
                 patch.object(bench, "phase_readings", return_value=()) as readings, \
                 patch.object(bench.wire, "ended", return_value=0):
                bench.run(None, None, model, hints, phases=(10,))
                self.assertEqual(readings.call_args.kwargs["clock"], clock)

    def test_turbo_uses_the_full_digital_lead_on_interim_and_final(self):
        import numpy as np

        offsets = (10, 31, 240, 286)
        with patch.object(bench, "exchange_audio", return_value=("Дверьми не хлопай.", 1)) as submit:
            frames = list(bench.phase_readings(None, [], 320000, offsets, clock="onset"))
        self.assertEqual(len(frames), 2 * len(offsets))
        for call in submit.call_args_list:
            zeros = int(np.flatnonzero(call.args[2])[0])
            self.assertGreater(zeros, 160)
            self.assertEqual(call.kwargs["origin_ms"], (zeros + 8) // 16)

    def test_nonempty_and_refused_are_distinct(self):
        stats = Counter()
        for text in ("Не уходи.", "Уходи.", "", "Нет, уходи."):
            bench.measure_words(stats, "Не уходи.", text)
        self.assertEqual((stats["finals"], stats["exact"], stats["total"]), (3, 1, 4))
        self.assertEqual((stats["negations"], stats["lost"], stats["added"]), (3, 2, 1))

    def test_punctuation_is_neither_a_command_nor_a_reversal(self):
        stats = Counter()
        for text in (".", " … ", ""):
            self.assertEqual(bench.measure_words(stats, "Он мне не доверяет.", text, kind="negative"), 4)
        self.assertEqual((stats["wordless"], stats["total"], stats["finals"]), (2, 3, 0))
        self.assertEqual((stats["lost"], stats["opposite"], stats["errors"]), (0, 0, 12))
        self.assertEqual(stats["negations"], 3)

    def test_marker_position_is_checked_independently_of_marker_count(self):
        stats = Counter()
        bench.measure_words(stats, "Не закрывай дверь.", "Закрывай не дверь!")
        self.assertEqual((stats["lost"], stats["added"], stats["negations"], stats["shifted"]), (0, 0, 0, 1))

    def test_both_sides_use_the_same_pair_vocabulary(self):
        import numpy as np
        from unittest.mock import Mock

        worker = Mock()
        worker.render.return_value = np.full(3200, .2, dtype=np.float32)
        for validation, pairs in ((False, bench.NEGATION_PAIRS), (True, bench.CHECK_PAIRS)):
            sent = []

            def publish(_child, _kind, _logs, packet):
                sent.append(packet)

            def recognize(_child, _logs, _samples, turn, request, serial, final):
                self.assertEqual((request, serial, final), (turn, 1, True))
                self.assertEqual(len(sent), (turn + 1) // 2)
                return "ok", 1

            with patch.object(bench.wire, "exchange", side_effect=publish), \
                 patch.object(bench, "exchange_audio", side_effect=recognize):
                batch = list(bench.corpus_readings(worker, None, [], 320000, validation,
                                                   pair_vocabulary=True))
            self.assertEqual([ref for _, ref, _, _ in batch], [text for pair in pairs for text in pair])
            self.assertEqual(sent, [bench.vocabulary_frame(sorted(x.lower().rstrip(".!?") for x in pair))
                                    for pair in pairs])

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

    def test_phase_clock_uses_the_original_buffer_for_both_fragment_edges(self):
        first = dict(startMs=4, endMs=1804)
        bench.check_clock([first, dict(startMs=1804, endMs=2004)], 4)
        for part in [dict(startMs=0, endMs=1804), dict(startMs=4, endMs=1800),
                     dict(startMs=14, endMs=4), dict(startMs=0, endMs=1800)]:
            with self.subTest(part=part), self.assertRaises(RuntimeError):
                bench.check_clock([part], 4)
        with self.assertRaises(RuntimeError):
            bench.check_clock([first, dict(startMs=1794, endMs=2004)], 4)

    def test_each_shift_has_distinct_requests_for_one_unchanged_recording(self):
        import tempfile
        import numpy as np

        calls = []

        def read(child, logs, pcm, turn_id, request_id, serial, final, *, origin_ms):
            calls.append((turn_id, request_id, serial, final, pcm.copy(), origin_ms))
            return "Дверьми не хлопай.", 5

        with tempfile.TemporaryDirectory() as directory:
            lab = Path(directory)
            (lab / "takes").mkdir()
            (lab / "takes/inside-word.txt").write_text("Дверьми не хлопай.", encoding="utf-8")
            signal = np.linspace(.01, .05, 16000, dtype=np.float32)
            with patch.object(bench, "LAB", lab), patch("audiolab.files.read_wav", return_value=signal), \
                    patch.object(bench, "exchange_audio", side_effect=read):
                results = list(bench.phase_readings(None, [], 320000))
                # Reuse the mocked waveform. No model is run here.
                ids = []

                def count_read(child, logs, pcm, *identity, origin_ms):
                    ids.append((*identity, origin_ms))
                    return "Дверьми не хлопай.", 1

                with patch.object(bench, "exchange_audio", count_read):
                    count = sum(1 for _ in bench.phase_readings(None, [], 320000, range(320)))
                    self.assertEqual((count, len(ids)), (640, 640))
                    unaligned = list(bench.phase_readings(None, [], 320000, [10], clock="buffer"))
                with patch.object(bench, "exchange_audio", return_value=("Дверьми не хлопай.", 0)):
                    with self.assertRaisesRegex(RuntimeError, "reused a reading"):
                        list(bench.phase_readings(None, [], 320000, [10]))
                self.assertEqual(len(unaligned), 2)
                self.assertEqual(ids[639], (320, 640, 2, True, 10))
                self.assertEqual([ids[i * 2][-1] for i in (0, 7, 8, 10, 21, 64, 159, 160)],
                                 [0, 0, 1, 1, 1, 4, 10, 0])
                self.assertEqual([row[-1] for row in ids[-2:]], [0, 0])
        self.assertTrue({10, 11, 21, 31, 64, 286}.issubset(bench.SAMPLED_OFFSETS))
        self.assertEqual(len(results), 52)
        self.assertEqual([r[0] for r in results], ["interim", "final"] * 26)
        self.assertEqual(len({row[4].tobytes() for row in calls}), 26)
        for i in range(26):
            a, b = calls[2 * i:2 * i + 2]
            self.assertEqual(a[:4], (i + 1, 2 * i + 1, 1, False))
            self.assertEqual(b[:4], (i + 1, 2 * i + 2, 2, True))
            np.testing.assert_array_equal(a[4], b[4])
            self.assertEqual(a[5], b[5])

    def test_offset_sweep_records_failures_and_still_reaches_the_final(self):
        import io
        from contextlib import redirect_stdout

        ref = "Дверьми не хлопай."
        readings = [("interim", ref, "Дверьми хлопай.", 9),
                    ("final", ref, "Здесь не говори.", 12),
                    ("interim", ref, "Дверьми не хвапай.", 3),
                    ("final", ref, ref, 7)]
        hello = dict(modelId="small", protocol=bench.wire.VERSION, maxSamples=320000)
        output = io.StringIO()
        with patch.object(bench.wire, "exchange"), patch.object(bench.wire, "parse_hello", return_value=hello), \
                patch.object(bench, "phase_readings", return_value=iter(readings)), \
                patch.object(bench.wire, "ended", return_value=0), redirect_stdout(output):
            counts = bench.run(None, None, "small", (), phases=(14, 319))
        for kind in ("interim", "final"):
            self.assertEqual((counts[kind]["total"], counts[kind]["invalid"]), (2, 1))
        self.assertEqual(counts["interim"]["lost"], 1)
        self.assertEqual(counts["final"]["negations"], 0)
        self.assertIn("interim 14:", output.getvalue())
        self.assertIn("final 14:", output.getvalue())
        self.assertNotIn("319:", output.getvalue())
        self.assertNotIn("Дверьми", output.getvalue())

    def test_phases_request_one_interim_without_optional_review(self):
        import struct
        from array import array

        pcm = array("f", (.25, -.25))
        ok = dict(utteranceId=8, serial=1, status=bench.wire.STATUS_OK,
                  fragments=[dict(text="Не уходи.", startMs=1, endMs=501)], failed="", lostSamples=0, latencyMs=5)
        original = bench.wire.request_body(8, 7, 1, True, pcm)
        self.assertEqual(original, struct.pack("<qqiiIII", 8, 7, 1, 1, 0, 0, 2) + pcm.tobytes())
        for final in (False, True):
            with patch.object(bench.wire, "exchange") as exchange, \
                    patch.object(bench.wire, "parse_reply", return_value=ok):
                with self.assertRaisesRegex(RuntimeError, "original audio clock"):
                    bench.exchange_audio(None, [], pcm, 7, 8, 1, final, origin_ms=0)
                result = bench.exchange_audio(None, [], pcm, 7, 8, 1, final, origin_ms=1)
            self.assertEqual(result, ("Не уходи.", 5))
            expected = struct.pack("<qqiiIII", 8, 7, 1, int(final), 0, int(not final), 2)
            self.assertEqual(exchange.call_args.args[3],
                             bench.wire.frame(bench.wire.REQUEST, expected + pcm.tobytes()))

    def test_queued_final_reuse_is_specific_to_russian_small(self):
        def run(model, case, latency, final_text="Не уходи."):
            def reply(i, text, elapsed):
                return dict(utteranceId=i, serial=i, status=bench.wire.STATUS_OK,
                            fragments=[dict(text=text)], failed="", lostSamples=0, latencyMs=elapsed)

            responses = [reply(1, "Не уходи.", 80), reply(2, final_text, latency)]
            with patch.object(bench, "QUEUE_CASES", (case,)), patch.object(bench.wire, "exchange"), \
                    patch.object(bench.wire, "parse_reply", side_effect=responses):
                return list(bench.queued_readings(None, [], 320000, b"", model_id=model))

        small, turbo = "whisper-ru-small", "whisper-ru-turbo"
        self.assertEqual(run(small, "same", 0)[1][-1], 0)
        self.assertEqual(run(turbo, "same", 93)[1][-1], 93)
        for model, case, latency, text in (
            (small, "same", 48, "Не уходи."), (small, "same", 0, "Уходи."),
            (turbo, "same", 0, "Не уходи."), (small, "sample", 0, "Не уходи."),
            (turbo, "sample", 0, "Не уходи."),
        ):
            with self.subTest(model=model, case=case, latency=latency), self.assertRaises(RuntimeError):
                run(model, case, latency, text)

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
