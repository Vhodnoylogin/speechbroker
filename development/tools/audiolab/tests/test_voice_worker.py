"""Offline tests for Audiolab's Skyrim Autotest provider. No physical endpoints."""
import io
import json
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
import wave

import numpy as np

LAB = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(LAB))
import voice_worker as wire
from audiolab import voice, voice_io
from audiolab.devices import Device
from audiolab.engine.parts import Fragment, ModelAnswer

CONFIG = LAB / "audio.json"
VOICE = "ru_RU-irina-medium"


def request(op, key="q", **args):
    return {"version": 1, "id": key, "op": op, "args": args, "timeoutMs": 30000}


def encode(record):
    return (json.dumps(record, ensure_ascii=False) + "\n").encode()


def run(provider, *lines):
    output = io.BytesIO()
    wire.serve(io.BytesIO(b"".join(lines)), output, provider)
    return [json.loads(line) for line in output.getvalue().splitlines()]


class PromptCopy(unittest.TestCase):
    def setUp(self):
        self.rng = np.random.default_rng(251)
        self.forever = float("inf")

    def test_delayed_copy_at_every_chunk_edge_after_gain_or_inversion(self):
        # Only a suffix of the output returns. Exercise both sides of
        # the overlap as well as the very last valid starting point.
        prompt = self.rng.normal(0, .1, 65000).astype("float32")
        stride = 32768 - 6400 + 1
        for start in (0, stride - 1, stride, stride + 1, 2 * stride, len(prompt) - 6400):
            echo = prompt[start:start + 6400] * -.24 + self.rng.normal(0, .0001, 6400)
            with self.subTest(start=start):
                self.assertTrue(voice_io.playback_copy(prompt, echo, self.forever))

    def test_first_speech_after_preroll_at_different_endpoint_rates(self):
        from audiolab.capture import to_16k
        from audiolab.playback import Player

        # A band-limited signal of changing pitch survives rate conversion.
        t = np.arange(9600) / 16000
        prompt = np.pad(.1 * np.sin(2 * np.pi * (175 * t + 250 * t * t)), (2560, 6400)).astype("float32")
        for rate in (11025, 16000, 22050, 44100, 48000):
            audio = Player._resample(prompt, rate)
            capture = to_16k(np.pad(audio, (rate // 2 + 7, 2 * rate)), rate)
            with self.subTest(rate=rate):
                self.assertTrue(voice_io.playback_copy(prompt, capture, self.forever))

    def test_independent_audio_floor_and_clicks_are_not_voice_copies(self):
        prompt = self.rng.normal(0, .1, 16000)
        self.assertFalse(voice_io.playback_copy(prompt, self.rng.normal(0, .1, 16000), self.forever))
        self.assertFalse(voice_io.playback_copy(prompt, prompt[:6399], self.forever))
        self.assertFalse(voice_io.playback_copy(prompt[:6399], prompt, self.forever))
        for signal in (np.zeros(16000), np.full(16000, .3), prompt * .001,
                       np.pad(np.ones(30), (3009, 9000))):
            self.assertFalse(voice_io.playback_copy(signal, signal, self.forever))

    def test_quiet_prompt_before_a_louder_answer_is_not_player_speech(self):
        prompt = self.rng.normal(0, .1, 6400).astype("float32")
        reply = self.rng.normal(0, .2, 9600).astype("float32")
        unrelated = self.rng.normal(0, .1, 6400).astype("float32")
        for lead in (0, 4800, 12800):
            history = self.rng.normal(0, .0005, lead)
            for first, expected in ((prompt, True), (unrelated, False)):
                audio = np.concatenate((history, first * -.12, np.zeros(3200), reply))
                with self.subTest(lead=lead, expected=expected):
                    self.assertEqual(voice_io.playback_copy(prompt, audio, self.forever), expected)

    def test_first_probe_uses_the_configured_gate(self):
        prompt = self.rng.normal(0, .002, 6400).astype("float32")
        reply = self.rng.normal(0, .2, 9600).astype("float32")
        audio = np.concatenate((prompt, np.zeros(3200), reply))
        self.assertTrue(voice_io.playback_copy(prompt, audio, self.forever, threshold=40))
        self.assertFalse(voice_io.playback_copy(prompt, audio, self.forever, threshold=120))

    def test_no_search_past_the_turn_deadline(self):
        x = self.rng.normal(0, .1, 16000)
        with self.assertRaises(voice.VoiceError) as expired:
            voice_io.playback_copy(x, x, 0)
        self.assertEqual(expired.exception.code, "timeout")


class Prosody(unittest.TestCase):
    def test_exact_final_window_and_pcm16_noise_floor(self):
        from audiolab.engine.prosody import track_f0

        signal = np.where(np.arange(1601) % 80 < 40, 1., -1.)
        for length, frames in ((639, 0), (640, 1), (641, 1), (959, 1), (960, 2), (1600, 4)):
            with self.subTest(length=length):
                self.assertEqual(track_f0(signal[:length] / 8, 16000), [200.] * frames)
        self.assertEqual(track_f0(signal / 32768, 16000), [0.] * 4)
        self.assertEqual(track_f0(signal * (1.1 / 32768), 16000), [200.] * 4)

    def test_short_fragment_cannot_supply_a_terminal_fall(self):
        from audiolab.engine.prosody import PitchRange, terminal_fall

        signal = np.where(np.arange(1601) % 80 < 40, .125, -.125)
        span = PitchRange(100, 300, 8)
        self.assertIsNone(terminal_fall(signal[:1600], 16000, span))
        self.assertEqual(terminal_fall(signal, 16000, span), .5)


class Protocol(unittest.TestCase):
    def test_isolated_process_without_config(self):
        with tempfile.TemporaryDirectory() as folder:
            result = subprocess.run([sys.executable, "-I", "-B", str(LAB / "voice_worker.py"),
                                     "--config", str(Path(folder) / "missing.json")], cwd=folder,
                                    input=encode(request("status")), capture_output=True,
                                    check=True, timeout=15)
        data = json.loads(result.stdout)
        self.assertTrue(data["ok"])
        self.assertIn("config", data["result"]["issues"])
        self.assertFalse(data["result"]["tts"])
        self.assertFalse(data["result"]["asr"])
        self.assertIs(data["result"]["speakListen"], True)

    def test_bad_line_keeps_framing(self):
        provider = Mock()
        provider.perform.return_value = {"text": "Проверка связи."}
        ok = encode(request("status"))
        rows = run(provider, b"\xfe\n", b"a" * 150000 + b"\n", b"{}\n", b'{"id":"a","id":"b"}\n',
                   ok.replace(b"30000", b"NaN"), ok.replace(b"30000", b"true"),
                   ok.replace(b"30000", b"180001"), ok.replace(b'"version": 1', b'"version": true'),
                   ok, ok, ok.rstrip())
        self.assertEqual([i for i, row in enumerate(rows) if row["ok"]], [8])
        self.assertEqual(len(rows), 11)
        self.assertEqual(rows[8]["result"]["text"], "Проверка связи.")
        self.assertEqual(provider.perform.call_count, 1)
        self.assertTrue(all(x.get("error", {}).get("code") == "invalid_request"
                            for x in rows if not x["ok"]))

    def test_duplicate_cannot_replay_an_uncertain_attempt(self):
        provider = Mock()
        provider.perform.side_effect = RuntimeError("private")
        raw = encode(request("speak"))
        a, b = run(provider, raw, raw)
        self.assertNotIn("private", str(a))
        self.assertFalse(a["ok"])
        self.assertEqual(b["error"]["code"], "invalid_request")
        self.assertEqual(provider.perform.call_count, 1)

    def test_deadline_cannot_emit_late_success(self):
        provider = Mock()
        provider.perform.return_value = {"played": True}
        with patch.object(wire.time, "monotonic", side_effect=[1, 31]):
            row, = run(provider, encode(request("speak")))
        self.assertEqual(row["error"]["code"], "timeout")

    def test_bad_result_does_not_break_the_next_request(self):
        provider = Mock()
        nested = {}
        nested["child"] = nested
        invalid = (object(), float("nan"), "\udfff", "x" * wire.MAX_LINE, nested)
        provider.perform.side_effect = [{"private": item} for item in invalid] + [{"asr": True}]
        rows = run(provider, *(encode(request("status", key=str(i))) for i in range(len(invalid) + 1)))
        self.assertEqual(len(rows), len(invalid) + 1)
        for i, row in enumerate(rows[:-1]):
            self.assertEqual(row["id"], str(i))
            self.assertEqual(row["error"]["code"], "internal_error")
            self.assertNotIn("private", str(row))
            self.assertNotIn("result", row)
        self.assertTrue(rows[-1]["result"]["asr"])

    def test_only_a_bounded_receipt_survives_a_late_or_oversized_transcript(self):
        provider = Mock()
        playback = dict(played=True, outputId="out", audioMs=320, sampleRate=16000)
        bad = {"playback": playback, "utterance": {"text": "private" * wire.MAX_LINE}}
        provider.perform.side_effect = [bad, bad, {**bad, "playback": {"private": object()}}, {}]
        with patch.object(wire.time, "monotonic", side_effect=[0, 0, 1, 31, 32, 32, 33, 33]):
            rows = run(provider, *(encode(request("speakListen", str(i))) for i in range(4)))
        for row, code in zip(rows, ["internal_error", "timeout"]):
            self.assertTrue(row["ok"])
            self.assertEqual(set(row["result"]), {"playback", "listenError"})
            self.assertEqual(row["result"]["playback"], playback)
            self.assertEqual(row["result"]["listenError"]["code"], code)
        self.assertFalse(rows[2]["ok"])
        self.assertNotIn("private", str(rows))
        self.assertTrue(rows[3]["ok"])


class Audio(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.wav = self.root / "реплика.wav"
        self.lock = self.root / "listen.lock"
        self.provider = voice.Voice(CONFIG, self.lock)
        self.provider.status = Mock(return_value=dict(asr=True, tts=True, audio=True, voices=[VOICE]))
        self.provider.synth = Mock()
        self.provider.synth.say.return_value = np.r_[np.ones(14400), np.zeros(1600)].astype("float32") * .1
        self.provider.recognizer = Mock()
        self.provider.recognizer.recognize.return_value = ModelAnswer("test", 10, [
            Fragment(10, 340, "Нет.", score=0.9), Fragment(350, 870, "Повтори.", score=0.8)])
        self.synthesis = dict(text="Проверка связи.", voice=VOICE, wav=str(self.wav))
        self.turn = dict(text="Сейчас проверю сцену.", voice=VOICE, outputId="out", inputId="in",
                         maxMs=4500, echoGuardMs=250)

    def call(self, op, **args):
        row, = run(self.provider, encode(request(op, **args)))
        return row

    def expect_error(self, code, op, **args):
        row = self.call(op, **args)
        self.assertFalse(row["ok"], row)
        self.assertEqual(row["error"]["code"], code)

    def test_in_memory_warmup_with_partial_dependencies(self):
        self.provider.recognizer.settings = {"vadFilter": True}
        for asr, tts in ((True, True), (False, True), (True, False), (False, False)):
            self.provider.status.return_value = dict(asr=asr, tts=tts, audio=False)
            answer = self.call("warmup")["result"]
            self.assertEqual((answer["asr"], answer["tts"]), (asr, tts))
            if asr:
                self.assertEqual(answer["cpuThreads"], self.provider.cpu_threads)
            else:
                self.assertNotIn("cpuThreads", answer)
            self.assertTrue(self.provider.recognizer.settings["vadFilter"])
            self.assertFalse(list(self.root.iterdir()))

    def test_create_only_roundtrip(self):
        row = self.call("synthesize", **self.synthesis)
        self.assertEqual(row["result"], dict(wav=str(self.wav), sampleRate=16000, audioMs=1000))
        raw = self.wav.read_bytes()
        self.expect_error("invalid_request", "synthesize", **self.synthesis)
        self.assertEqual(self.wav.read_bytes(), raw)
        self.provider.synth.say.assert_called_once()
        reply = self.call("transcribe", wav=str(self.wav))["result"]
        self.assertEqual(reply["text"], "Нет. Повтори.")
        self.assertEqual(reply["startMs"], 10)
        self.assertEqual(reply["endMs"], 870)
        self.assertEqual(reply["audioMs"], 1000)
        self.assertEqual(len(reply["segments"]), 2)
        self.assertEqual(list(self.root.iterdir()), [self.wav])

    def test_failed_synthesis_write_leaves_no_readable_prefix(self):
        def interrupted(out, data):
            out.writeframesraw(data[:320])
            raise OSError("simulated write failure")

        with patch.object(wave.Wave_write, "writeframes", interrupted):
            self.expect_error("invalid_request", "synthesize", **self.synthesis)
        self.assertEqual(list(self.root.iterdir()), [])
        self.assertTrue(self.call("synthesize", **self.synthesis)["ok"])

    def test_short_write_or_flush_failure_cannot_publish_a_reply(self):
        def short(out, data):
            out.writeframesraw(data[:320])

        with patch.object(wave.Wave_write, "writeframes", short):
            self.expect_error("invalid_request", "synthesize", **self.synthesis)
        self.assertEqual(list(self.root.iterdir()), [])
        with patch.object(voice.os, "fsync", side_effect=OSError("flush failed")):
            self.expect_error("invalid_request", "synthesize", **self.synthesis)
        self.assertEqual(list(self.root.iterdir()), [])

    def test_output_appears_only_after_close_and_never_replaces_another_take(self):
        original = wave.Wave_write.writeframes
        visible = []

        def competitor(out, data):
            original(out, data)
            visible.append(self.wav.exists())
            with self.wav.open("xb") as target:
                target.write(b"other take")

        with patch.object(wave.Wave_write, "writeframes", competitor):
            self.expect_error("invalid_request", "synthesize", **self.synthesis)
        self.assertEqual(visible, [False])
        self.assertEqual(self.wav.read_bytes(), b"other take")
        self.assertEqual(list(self.root.iterdir()), [self.wav])

    def test_expired_synthesis_cannot_publish_a_new_output(self):
        clock = Mock(return_value=0.)
        original = wave.Wave_write.writeframes

        def delayed(out, data):
            original(out, data)
            clock.return_value = 31.

        with patch.object(wire.time, "monotonic", clock), patch.object(wave.Wave_write, "writeframes", delayed):
            self.expect_error("timeout", "synthesize", **self.synthesis)
        self.assertEqual(list(self.root.iterdir()), [])

    def test_missing_or_broken_configuration(self):
        path = self.root / "custom.json"
        for data in ({}, {"models": None}, {"workerDevice": "auto"}, {"workerPauseMs": True},
                     {"workerThreshold": -1}, {"workerModel": "\n"}, {"voice": "//server/models/a.onnx"},
                     {"workerCpuThreads": True}, {"workerCpuThreads": -1}, {"workerCpuThreads": 1.5},
                     {"workerCpuThreads": (os.cpu_count() or 1) + 1}):
            path.write_text(json.dumps(data), encoding="utf-8")
            provider = voice.Voice(path)
            status = provider.status()
            self.assertFalse(status["asr"] or status["tts"])
            if data:
                self.assertIn("config", status["issues"])
                row, = run(provider, encode(request("warmup")))
                self.assertEqual(row["error"]["code"], "unavailable")

    def test_turbo_default_reserves_cpu_capacity_and_honors_overrides(self):
        path = self.root / "threads.json"

        def selection(**settings):
            path.write_text(json.dumps({"workerModel": "whisper-turbo", **settings}), encoding="utf-8")
            worker = voice.Voice(path)
            self.assertTrue(worker.configured)
            return worker.cpu_threads

        with patch.dict(os.environ, OMP_NUM_THREADS=""), patch.object(os, "cpu_count", return_value=32):
            for available, expected in ((None, 0), (4, 0), (8, 0), (10, 5), (15, 7),
                                        (16, 8), (24, 12), (32, 12), (64, 12)):
                with self.subTest(cores=available), patch.object(
                        os, "process_cpu_count", return_value=available, create=True):
                    self.assertEqual(selection(), expected)
            self.assertEqual(selection(workerModel="whisper-small"), 0)
            self.assertEqual(selection(workerDevice="cuda"), 0)
            for value in (0, 1, 4, 16, 32):
                self.assertEqual(selection(workerCpuThreads=value), value)
            with patch.dict(os.environ, OMP_NUM_THREADS="3"):
                self.assertEqual(selection(), 0)
                self.assertEqual(selection(workerCpuThreads=6), 6)
                self.assertEqual(os.environ["OMP_NUM_THREADS"], "3")

    def test_cpu_budget_is_per_model_instance_without_global_environment_changes(self):
        from audiolab.engine.models import WhisperAdapter

        data = {"models": {"whisper-small": {"weights": "small", "language": "ru"}}}
        path = self.root / "custom.json"
        (self.root / "small").mkdir()
        (self.root / "small" / "model.bin").touch()
        backend = Mock()
        backend.WhisperModel.side_effect = lambda *args, **kw: object()
        with patch.dict(sys.modules, faster_whisper=backend), patch.object(WhisperAdapter, "_shared", {}), \
                patch.dict(os.environ, AUDIOLAB_WEIGHTS=str(self.root), OMP_NUM_THREADS="3"):
            instances = []
            for options in ({}, {"workerCpuThreads": 1}, {"workerCpuThreads": 1}, {"workerCpuThreads": 0}):
                path.write_text(json.dumps({**data, **options}))
                worker = voice.Voice(path)
                self.assertTrue(worker.configured)
                worker.load_asr()
                instances.append(worker.recognizer.model)
            self.assertIs(instances[0], instances[3])
            self.assertIs(instances[1], instances[2])
            self.assertIsNot(instances[0], instances[1])
            self.assertEqual([c.kwargs["cpu_threads"] for c in backend.WhisperModel.call_args_list], [0, 1])
            self.assertEqual(os.environ["OMP_NUM_THREADS"], "3")

    def test_invalid_requests_and_audio(self):
        for args in (dict(text=""), dict(voice="unknown"), dict(text="x"*501), dict(text="x\nx"),
                     dict(wav="a.wav"), dict(wav="//server/share/test.wav"), dict(unexpected=True),
                     dict(wav=str(self.root / "missing" / "take.wav"))):
            self.expect_error("invalid_request", "synthesize", **{**self.synthesis, **args})
        self.provider.synth.say.assert_not_called()
        self.expect_error("invalid_request", "listen", inputId="in", maxMs=True)
        self.expect_error("invalid_request", "unknown")
        self.expect_error("invalid_request", "transcribe", wav=str(self.wav))
        self.wav.write_bytes(b"RIFF")
        self.expect_error("invalid_request", "transcribe", wav=str(self.wav))
        for rate, channels in [(44100, 1), (16000, 2), (16000, 1)]:
            with wave.open(str(self.wav), "wb") as out:
                out.setparams((channels, 2, rate, 0, "NONE", "not compressed"))
                out.writeframes(bytes(32000))
            self.expect_error("no_speech" if (rate, channels) == (16000, 1) else "invalid_request",
                              "transcribe", wav=str(self.wav))
        self.wav.write_bytes(self.wav.read_bytes()[:-1])
        self.expect_error("invalid_request", "transcribe", wav=str(self.wav))
        self.provider.recognizer.recognize.assert_not_called()

    def test_wav_cannot_publish_only_the_first_part_of_an_invalid_recording(self):
        self.call("synthesize", **self.synthesis)
        base = self.wav.read_bytes()
        for offset, fmt, value in ((4, "<I", len(base) + 4), (16, "<I", 50000),
                                   (28, "<I", 1), (32, "<H", 1), (34, "<H", 12),
                                   (40, "<I", 16000)):
            with self.subTest(offset=offset):
                data = bytearray(base)
                struct.pack_into(fmt, data, offset, value)
                self.wav.write_bytes(data)
                self.expect_error("invalid_request", "transcribe", wav=str(self.wav))
        for extra in (base[36:], base[12:36], b"LIST\x10\0\0\0abc", b"JUNK"):
            body = base[8:] + extra
            self.wav.write_bytes(b"RIFF" + struct.pack("<I", len(body)) + body)
            self.expect_error("invalid_request", "transcribe", wav=str(self.wav))
        self.provider.recognizer.recognize.assert_not_called()

    def test_pcm_duration_limit_signed_samples_and_file_size_change(self):
        extrema = (-32768, -1, 0, 32767)
        payload = struct.pack("<4h", *extrema) * (voice.RATE * voice.MAX_SECONDS // 4)
        for extra in (b"", b"\0\0"):
            with wave.open(str(self.wav), "wb") as output:
                output.setparams((1, 2, voice.RATE, 0, "NONE", "not compressed"))
                output.writeframes(payload + extra)
            if extra:
                self.expect_error("invalid_request", "transcribe", wav=str(self.wav))
                continue
            samples = voice.read_pcm(self.wav)
            self.assertEqual(samples.dtype, np.float32)
            self.assertEqual(len(samples), voice.RATE * voice.MAX_SECONDS)
            np.testing.assert_array_equal(samples[-4:], np.array(extrema) / 32768)
            for change in (-2, 2):
                initial = Mock(st_size=self.wav.stat().st_size + change)
                with patch.object(voice.os, "fstat", return_value=initial):
                    self.expect_error("invalid_request", "transcribe", wav=str(self.wav))
        self.provider.recognizer.recognize.assert_not_called()

    def test_wav_accepts_metadata_and_extensible_pcm16(self):
        self.call("synthesize", **self.synthesis)
        base = self.wav.read_bytes()
        both = b"JUNK\x03\0\0\0abc\0"
        pcm = bytes.fromhex("01000000 0000 1000 8000 00aa00389b71")
        extension = struct.pack("<HHI", 22, 16, 4) + pcm
        extended = struct.pack("<4sIH", b"fmt ", 40, 0xfffe) + base[22:36] + extension
        for header in (base[12:36], extended):
            body = b"WAVE" + both + header + base[36:] + both
            self.wav.write_bytes(b"RIFF" + struct.pack("<I", len(body)) + body)
            result = self.call("transcribe", wav=str(self.wav))["result"]
            self.assertEqual(result["audioMs"], 1000)
            self.assertEqual(result["text"], "Нет. Повтори.")

    def test_empty_or_failed_inference(self):
        self.provider.synth.say.return_value = np.zeros(4000)
        self.expect_error("model_error", "synthesize", **self.synthesis)
        self.assertFalse(self.wav.exists())
        voice.write_pcm(self.wav, np.ones(16000))
        for expect, answer in [("no_speech", ModelAnswer("m", 5)),
                               ("no_speech", ModelAnswer("m", 5, [Fragment(0, 10, "[музыка]")])),
                               ("no_speech", ModelAnswer("m", 5, [Fragment(0, 50, "да", no_speech_prob=.92)])),
                               ("incomplete", ModelAnswer("m", 5, [Fragment(1300, 1500, "нет")])),
                               ("incomplete", ModelAnswer("m", 5, [Fragment(0, 930, "Да.")])),
                               ("incomplete", ModelAnswer("m", 5, [Fragment(0, 980, "Да.", no_speech_prob=.73)])),
                               ("model_error", ModelAnswer("m", 5, failed="private data"))]:
            self.provider.recognizer.recognize.return_value = answer
            self.expect_error(expect, "transcribe", wav=str(self.wav))

    def test_decoder_skips_an_energetic_second_onset(self):
        # Recognition stopped at 870 ms. A new word starts after a pause
        # and is too short to receive any timestamp from the decoder.
        for duration in (1070, 1800):
            with self.subTest(duration=duration):
                pcm = np.zeros(duration * 16, dtype="float32")
                pcm[:870 * 16] = .1
                pcm[-40 * 16:] = .04
                path = self.root / f"cut-{duration}.wav"
                voice.write_pcm(path, pcm)
                reply = self.call("transcribe", wav=str(path))
                self.assertFalse(reply["ok"])
                self.assertEqual(reply["error"]["code"], "incomplete")
                self.assertNotIn("result", reply)
                self.assertNotIn("Повтори", str(reply))

    def test_late_click_or_stationary_noise_does_not_cancel_speech(self):
        for mode in ("click", "noise", "closed"):
            with self.subTest(mode=mode):
                pcm = np.zeros(32000, dtype="float32")
                pcm[:870 * 16] = .1
                if mode == "click":
                    pcm[-20 * 16:] = .1
                elif mode == "noise":
                    pcm[870 * 16:] = .006
                else:
                    pcm[-500 * 16:-400 * 16] = .05
                path = self.root / (mode + ".wav")
                voice.write_pcm(path, pcm)
                reply = self.call("transcribe", wav=str(path))["result"]
                self.assertEqual(reply["text"], "Нет. Повтори.")
                self.assertEqual(reply["audioMs"], 2000)

    def test_digital_padding_does_not_complete_a_cut_word(self):
        tone = .04 * np.sin(2 * np.pi * np.arange(1600) / 80)
        for length, padding in ((870, 400), (1030, 1600), (1700, 400)):
            with self.subTest(length=length, padding=padding):
                pcm = np.zeros((length + padding) * 16, dtype="float32")
                pcm[16 * (length - 100):16 * length] = tone
                path = self.root / f"padded-{length}.wav"
                voice.write_pcm(path, pcm)
                self.expect_error("incomplete", "transcribe", wav=str(path))

    def test_quiet_tail_at_chunk_and_capture_boundaries(self):
        length = voice.RATE * voice.MAX_SECONDS
        pcm = np.full(length, 2 / 32768, dtype="float32")
        pcm[::2] *= -1
        self.assertEqual(voice._quiet_tail(pcm), length)
        for tail in (0, 1, voice.RATE - 1, voice.RATE, voice.RATE + 1, length - 1):
            at = length - 1 - tail
            for edge in (-3, 3):
                with self.subTest(tail=tail, edge=edge):
                    pcm[at] = edge / 32768
                    self.assertEqual(voice._quiet_tail(pcm), tail)
            pcm[at] = 0

    def test_dither_or_quiet_room_does_not_finish_interrupted_speech(self):
        tone = .04 * np.sin(2 * np.pi * np.arange(1600) / 80)
        rng = np.random.default_rng(14)
        for peak in (1, 2):
            with self.subTest(peak=peak):
                # Use exact input PCM units. Writing a quiet float through
                # the renderer would truncate a single step to zero.
                tail = rng.integers(-peak, peak + 1, size=6400) / 32768
                tail[-1] = peak / 32768
                cut = np.r_[np.zeros(770 * 16), tone, tail].astype("float32")
                answer = self.provider.recognizer.recognize.return_value
                with self.assertRaises(voice.VoiceError) as error:
                    voice.transcript("cut", answer, cut)
                self.assertEqual(error.exception.code, "incomplete")
                # A fade before the same room tone is a complete turn.
                cut[770 * 16:870 * 16] *= np.linspace(1, 0, len(tone))
                final = voice.transcript("whole", answer, cut)
                self.assertEqual((final["endMs"], final["audioMs"]), (870, 1270))

    def test_fading_speech_keeps_its_full_duration_with_zero_padding(self):
        pcm = np.zeros(40000, dtype="float32")
        signal = np.arange(14400)
        pcm[:14400] = .04 * np.sin(2 * np.pi * signal / 80) * (1 - signal / len(signal))
        voice.write_pcm(self.wav, pcm)
        reply = self.call("transcribe", wav=str(self.wav))["result"]
        self.assertEqual((reply["endMs"], reply["audioMs"]), (870, 2500))

    def test_quiet_word_cannot_be_hidden_by_less_than_one_block_of_padding(self):
        # RMS 139 in PCM16. A partial final block filled with zeros can
        # average below the 120 threshold even while speech is in progress.
        word = .006 * np.sin(2 * np.pi * np.arange(1600) / 80)
        for samples in range(1, 161):
            self.assertTrue(voice.cut_at_end(np.pad(word, (0, samples)), (samples + 15) // 16), samples)

    def test_background_after_offset_does_not_hide_a_new_onset(self):
        answer = self.provider.recognizer.recognize.return_value
        pcm = np.random.default_rng(7).normal(0, .006, 32000).astype("float32")
        pcm[:14000] += .05 * np.sin(np.arange(14000) * .08)
        for padding in (0, 1600):
            with self.subTest(padding=padding):
                sample = np.pad(pcm, (0, padding * 16))
                reply = voice.transcript("clean", answer, sample, 45000)
                self.assertEqual((reply["startMs"], reply["endMs"], reply["audioMs"]),
                                 (45010, 45870, 47000 + padding))
                sample[30400:32000] += .04 * np.sin(np.arange(1600) * .08)
                with self.assertRaises(voice.VoiceError) as error:
                    voice.transcript("cut", answer, sample, 45000)
                self.assertEqual(error.exception.code, "incomplete")

    def test_whitespace_tail_cannot_change_the_last_spoken_fragment(self):
        self.call("synthesize", **self.synthesis)
        message = Fragment(40, 650, "Нет.", score=.8, ends_sentence=True)
        blank = Fragment(690, 820, "   ")
        self.provider.recognizer.recognize.return_value = ModelAnswer("m", 5, [message, blank])
        with patch("audiolab.engine.judge.CompletenessJudge.judge", return_value=.9) as judge:
            result = self.call("transcribe", wav=str(self.wav))["result"]
        self.assertEqual((result["text"], result["endMs"]), ("Нет.", 650))
        self.assertIs(judge.call_args.args[0], message)

    def test_silent_edges_are_excluded_only_from_a_soft_short_small_decode(self):
        # The beginning includes a quiet sound above the dither floor.
        # Keep this sound, the middle pause and the complete last syllable.
        utterance = np.zeros(28672, dtype="float32")
        utterance[:300] = 3 / 32768
        utterance[-12000:] = .05
        utterance[-1] = 7 / 32768
        for left, right in ((0, 3328), (0, 3329), (12800, 25600), (12799, 25601)):
            with self.subTest(left=left, right=right):
                pcm = np.pad(utterance, (left, right), constant_values=2 / 32768)
                clip, start = voice._short_command(pcm)
                self.assertTrue(np.shares_memory(clip, pcm))
                self.assertEqual(start, left // 16)
                self.assertEqual(len(clip), len(utterance) + left % 16 + right % 16)
                pos = left % 16
                np.testing.assert_array_equal(clip[pos:pos + len(utterance)], utterance)
        strong = utterance.copy()
        strong[320:640] = .025
        long = np.concatenate((utterance, utterance))
        for sample in (utterance, np.pad(strong, 16000), np.pad(long, 12800),
                       np.zeros(48000, dtype="float32")):
            clip, start = voice._short_command(sample)
            self.assertIs(clip, sample)
            self.assertEqual(start, 0)

    def test_exact_silence_does_not_move_soft_speech_within_a_millisecond(self):
        core = np.full(28672, .05, dtype="float32")
        core[:8000] = 3 / 32768
        # Low nonzero samples at the edges must not become silent padding.
        core[:3] = -1 / 32768
        core[-2:] = 2 / 32768
        core[12000:18000] = 0
        for shift in range(16):
            for left, right in ((shift, 16 - shift), (12800 + shift, 25600 - shift)):
                with self.subTest(left=left, right=right):
                    pcm = np.pad(core, (left, right))
                    clip, start = voice._short_command(pcm)
                    self.assertTrue(np.shares_memory(clip, pcm))
                    self.assertEqual(start, (left + 8) // 16)
                    np.testing.assert_array_equal(clip, core)
        for side in (0, 1):
            pad = (side, 1 - side)
            clip, start = voice._short_command(np.pad(core, pad))
            np.testing.assert_array_equal(clip, core)
            self.assertEqual(start, 0)

    def test_fractional_padding_does_not_shift_or_duplicate_the_worker_clock(self):
        self.provider.model = "whisper-small"
        core = np.full(16000, .03, dtype="float32")
        core[:8000] = .0005
        word = Fragment(25, 840, "Не надо.", score=.9, ends_sentence=True)
        self.provider.recognizer.recognize.return_value = ModelAnswer("m", 10, [word])
        for shift in (1, 7, 8, 15):
            pcm = np.pad(core, (12800 + shift, 25600 - shift))
            with patch.object(voice, "cut_at_end", return_value=False) as cut:
                out = self.provider.recognize("test", pcm, 760, time.monotonic() + 10)
            origin = 760 + 800 + (shift + 8) // 16
            self.assertEqual((out["startMs"], out["endMs"], out["audioMs"]),
                             (origin + 25, origin + 840, 4160))
            np.testing.assert_array_equal(self.provider.recognizer.recognize.call_args.args[0], core)
            self.assertIs(cut.call_args.args[0], pcm)
            self.assertEqual(cut.call_args.args[1], 4160 - out["endMs"])

    def test_decoder_lead_is_counted_once_and_the_tail_check_sees_full_audio(self):
        core = np.zeros(24000, dtype="float32")
        core[:160] = 10 / 32768
        core[8000:] = .05
        pcm = np.pad(core, (12800, 25600))
        for model, start in (("whisper-small", 800), ("whisper-turbo", 0)):
            self.provider.model = model
            word = Fragment(125, 740, "Не надо.", score=.9, ends_sentence=True)
            self.provider.recognizer.recognize.return_value = ModelAnswer("m", 10, [word])
            with patch.object(voice, "cut_at_end", return_value=False) as cut:
                out = self.provider.recognize("test", pcm, 760, time.monotonic() + 10)
            self.assertEqual((out["startMs"], out["endMs"], out["audioMs"]),
                             (760 + start + 125, 760 + start + 740, 4660))
            self.assertEqual(out["text"], "Не надо.")
            self.assertEqual((word.start_ms, word.end_ms), (125, 740))
            actual, rate = self.provider.recognizer.recognize.call_args.args
            self.assertEqual(rate, 16000)
            np.testing.assert_array_equal(actual, core if start else pcm)
            self.assertIs(cut.call_args.args[0], pcm)
            self.assertEqual(cut.call_args.args[1], out["audioMs"] - out["endMs"])

    def test_short_small_recordings_keep_the_onset_without_changing_other_decodes(self):
        from audiolab.engine.models import WhisperAdapter

        for name, samples, enabled, expected in (
                ("whisper-small", 1792 * 16, True, {"speech_pad_ms": 800}),
                ("whisper-small", 32000, True, {"speech_pad_ms": 800}),
                ("whisper-small", 32001, True, None),
                ("whisper-small", 16000, False, None),
                ("whisper-turbo", 1792 * 16, True, None)):
            with self.subTest(name=name, samples=samples, enabled=enabled):
                self.provider.model = name
                self.provider.recognizer = None
                with patch.object(WhisperAdapter, "start", return_value=True):
                    self.provider.load_asr()
                adapter = self.provider.recognizer
                adapter.settings["vadFilter"] = enabled
                adapter.model = Mock()
                adapter.model.transcribe.return_value = [], None
                pcm = np.zeros(samples, dtype="float32")
                self.assertFalse(adapter.recognize(pcm, 16000).failed)
                args, options = adapter.model.transcribe.call_args
                self.assertIs(args[0], pcm)
                self.assertEqual(options["vad_filter"], enabled)
                self.assertEqual(options.get("vad_parameters"), expected)
                self.assertIsNone(options["initial_prompt"])

    def test_live_soft_onset_context_is_per_request_and_contains_no_polarity(self):
        from audiolab.engine.models import WhisperAdapter

        self.provider.model = "whisper-small"
        self.provider.device = "cpu"
        self.provider.recognizer = None
        with patch.object(WhisperAdapter, "start", return_value=True):
            self.provider.load_asr()
        adapter = self.provider.recognizer
        adapter.model = Mock()
        adapter.model.transcribe.return_value = [], None
        signal = np.full(16000, .04, dtype="float32")
        signal[:8000] = .0005
        soft = np.pad(signal, (8000, 25600))
        strong = soft.copy()
        strong[8000:8400] = .08

        def read(samples, live, expected):
            with patch.object(voice, "transcript"):
                self.provider.recognize("request", samples, 0, time.monotonic() + 5, live=live)
            options = adapter.model.transcribe.call_args.kwargs
            self.assertEqual(options["initial_prompt"], expected)
            self.assertFalse(options["condition_on_previous_text"])

        read(soft, True, "Скажи,")
        np.testing.assert_array_equal(adapter.model.transcribe.call_args.args[0], signal)
        read(soft, False, None)
        read(signal, True, None)
        read(np.pad(signal, (1, 15)), True, None)
        np.testing.assert_array_equal(adapter.model.transcribe.call_args.args[0], signal)
        read(np.pad(signal, (160, 159)), True, None)
        read(np.pad(signal, (160, 160)), True, "Скажи,")
        read(strong, True, None)
        read(np.concatenate((soft, soft)), True, None)
        self.provider.device = "cuda"
        read(soft, True, None)
        self.provider.device = "cpu"
        self.provider.model = "whisper-turbo"
        read(soft, True, None)

    def test_zero_word_confidence_differs_from_no_measurement(self):
        from audiolab.engine.models import WhisperAdapter

        self.call("synthesize", **self.synthesis)
        adapter = self.provider.recognizer = WhisperAdapter("test", {}, self.root)
        adapter.model = Mock()
        for probability, expected in ((None, .8), (0., .4), (.5, .6), (1., .8)):
            with self.subTest(probability=probability):
                word = SimpleNamespace(word=" Да.", start=.05, end=.6, probability=probability)
                segment = SimpleNamespace(text=" Да.", words=[word], avg_logprob=-.1)
                adapter.model.transcribe.return_value = [segment], None
                with patch("audiolab.engine.prosody.terminal_fall", return_value=None):
                    result = self.call("transcribe", wav=str(self.wav))["result"]
                self.assertEqual(result["completeness"], expected)

    def test_untimed_sentences_cover_the_entire_segment(self):
        from audiolab.engine.models import WhisperAdapter

        adapter = WhisperAdapter("test", {}, self.root)
        segment = SimpleNamespace(text=" Да.    Нет! Уходи.", words=[], start=.5, end=3.5, avg_logprob=-.1)
        parts = adapter._split(segment)
        self.assertEqual([part.text for part in parts], ["Да.", "Нет!", "Уходи."])
        self.assertEqual((parts[0].start_ms, parts[-1].end_ms), (500, 3500))
        self.assertTrue(all(a.end_ms == b.start_ms for a, b in zip(parts, parts[1:])))
        self.assertTrue(all(part.end_ms > part.start_ms and part.last_word_prob == -1 for part in parts))

    def test_inconsistent_word_timings_cannot_remove_or_insert_negation(self):
        from audiolab.engine.models import WhisperAdapter

        self.call("synthesize", **self.synthesis)
        adapter = self.provider.recognizer = WhisperAdapter("test", {}, self.root)
        adapter.model = Mock()
        head = SimpleNamespace(text="Стой.", words=[], start=.05, end=.20, avg_logprob=-.1)
        for text, timed in (("Не трогай.", "Трогай."), ("Трогай.", "Не трогай."), ("", "Трогай.")):
            with self.subTest(text=text):
                word = SimpleNamespace(word=timed, start=.25, end=.65, probability=1.)
                tail = SimpleNamespace(text=text, words=[word], avg_logprob=-.1)
                adapter.model.transcribe.return_value = [head, tail], None
                reply = self.call("transcribe", wav=str(self.wav))
                self.assertFalse(reply["ok"])
                self.assertEqual(reply["error"]["code"], "model_error")
                self.assertNotIn("result", reply)
                self.assertNotIn("Стой", str(reply))
        head.words = [SimpleNamespace(word=" Стой.", start=.05, end=.20)]
        adapter.model.transcribe.return_value = [head], None
        self.assertEqual(self.call("transcribe", wav=str(self.wav))["result"]["text"], "Стой.")

    def test_model_error_never_leaks_a_partial_command(self):
        self.call("synthesize", **self.synthesis)
        for fragment in (Fragment(350, 670, "дверь", score=float("nan")),
                         Fragment(350, 670, "дверь", last_word_prob=float("nan")),
                         Fragment(350, 670, "дверь", last_word_prob=1.1),
                         Fragment(350, 670, "дверь", last_word_prob=-.2),
                         Fragment(350, 670, "дверь", median_gap_ms=-10),
                         Fragment(350, 670, "дверь", ends_sentence="false"),
                         Fragment(350, 670, "дверь", no_speech_prob=1.1),
                         Fragment(350, 670, "дверь", score=-0.1),
                         Fragment(350.5, 670, "дверь"),
                         Fragment(350, 670, "дверь\0")):
            with self.subTest(fragment=fragment):
                parts = [Fragment(40, 310, "Закрой"), fragment]
                self.provider.recognizer.recognize.return_value = ModelAnswer("m", 5, parts)
                reply = self.call("transcribe", wav=str(self.wav))
                self.assertFalse(reply["ok"])
                self.assertEqual(reply["error"]["code"], "model_error")
                self.assertNotIn("result", reply)
                self.assertNotIn("Закрой", str(reply))

    def test_lock_excludes_legacy_listener_and_preserves_foreign_lock(self):
        with voice_io.exclusive_audio(self.lock, "first"):
            with self.assertRaises(FileExistsError):
                self.lock.open("x")
            with self.assertRaises(voice.VoiceError) as other:
                with voice_io.exclusive_audio(self.lock, "second"):
                    self.fail("duplicate")
            self.assertEqual(other.exception.code, "busy")
        self.assertFalse(self.lock.exists())
        self.lock.write_bytes(b"foreign")
        with self.assertRaises(voice.VoiceError):
            with voice_io.exclusive_audio(self.lock, "third"):
                self.fail("takeover")
        self.assertEqual(self.lock.read_bytes(), b"foreign")

    @unittest.skipUnless(os.name == "nt", "Windows delete-on-close")
    def test_forced_exit_releases_lock(self):
        program = ("import sys,os; from pathlib import Path; sys.path.insert(0,sys.argv[1]); "
                   "from audiolab.voice_io import exclusive_audio; "
                   "ctx=exclusive_audio(Path(sys.argv[2]), 'k'); ctx.__enter__(); os._exit(7)")
        result = subprocess.run([sys.executable, "-B", "-I", "-c", program, str(LAB), str(self.lock)],
                                timeout=10)
        self.assertEqual(result.returncode, 7)
        self.assertFalse(self.lock.exists())

    def test_default_and_duplicate_names_excluded(self):
        first = Device(1, "Headset", "Windows WASAPI", 2, 48000)
        second = Device(2, "Headset", "Windows WASAPI", 2, 48000)
        default = Device(None, "Default", "Windows WASAPI", 1, 44100)
        with patch("audiolab.devices.inputs", return_value=[default, first, second]), \
                patch("audiolab.devices.outputs", return_value=[first]):
            reply = self.call("devices")["result"]
            self.assertEqual(reply["inputs"], [])
            self.assertEqual(len(reply["outputs"]), 1)
            self.expect_error("device_error", "listen", inputId=reply["outputs"][0]["id"], maxMs=4000)

    def test_single_playback_and_no_retry_on_underflow(self):
        device = Device(1, "Headset", "Windows WASAPI", 2, 48000)
        args = dict(text="Проверка связи.", outputId="chosen", voice=VOICE)
        with patch.object(voice_io, "select", return_value=device), patch("sounddevice.OutputStream") as factory:
            stream = factory.return_value
            stream.write.side_effect = [True, False]
            self.expect_error("device_error", "speak", **args)
            self.assertEqual(stream.write.call_count, 1)
            stream.close.assert_called_once()
            self.assertFalse(self.lock.exists())
            row = self.call("speak", **args)
            self.assertTrue(row["result"]["played"])
            self.assertEqual(stream.write.call_args.args[0].shape, (48000, 2))
            stream.stop.assert_called_once_with(ignore_errors=False)
            self.assertEqual(factory.call_args.kwargs["device"], 1)
            self.lock.write_bytes(b"other")
            self.expect_error("busy", "speak", **args)
            self.assertEqual(factory.call_count, 2)

    def test_spoken_turn_preflight_must_not_open_devices(self):
        with patch.object(voice_io, "select") as select, patch.object(voice_io, "play_reserved") as play, \
                patch.object(voice_io, "listen_reserved") as listen, patch.object(self.provider, "load_asr") as load:
            for change in (dict(maxMs=True), dict(maxMs=499), dict(maxMs=120001), dict(voice="other"),
                           dict(echoGuardMs=True), dict(echoGuardMs=30.0), dict(echoGuardMs=-1),
                           dict(echoGuardMs=3001), dict(text=" "), dict(extra=True)):
                self.expect_error("invalid_request", "speakListen", **{**self.turn, **change})
            for missing in self.turn:
                args = dict(self.turn)
                del args[missing]
                self.expect_error("invalid_request", "speakListen", **args)
            for flag in ("audio", "asr", "tts"):
                with patch.dict(self.provider.status.return_value, {flag: False}):
                    self.expect_error("unavailable", "speakListen", **self.turn)
            with voice_io.exclusive_audio(self.lock, "other"):
                self.expect_error("busy", "speakListen", **self.turn)
            with patch.object(self.provider, "lock", None):
                self.expect_error("unavailable", "speakListen", **self.turn)
            self.lock.write_bytes(b"legacy")
            self.expect_error("busy", "speakListen", **self.turn)
            self.assertEqual(self.lock.read_bytes(), b"legacy")
            self.lock.unlink()
            req = {**request("speakListen", **self.turn), "timeoutMs": 4700}
            self.assertEqual(run(self.provider, encode(req))[0]["error"]["code"], "timeout")
            select.assert_not_called()
            select.side_effect = voice.VoiceError("device_error", "Unavailable")
            self.expect_error("device_error", "speakListen", **self.turn)
            load.assert_not_called()
            self.provider.synth.say.assert_not_called()
            play.assert_not_called()
            listen.assert_not_called()
            self.assertFalse(self.lock.exists())

    def test_prompt_loopback_preserves_receipt_without_asr_or_retry(self):
        prompt = np.random.default_rng(1228).normal(0, .1, 16000).astype("float32")
        self.provider.synth.say.return_value = prompt
        with patch.object(voice_io, "select"), patch.object(voice_io, "play_reserved") as play, \
                patch.object(voice_io, "listen_reserved", return_value=(np.pad(prompt, (123, 900)), 0)) as listen, \
                patch.object(voice.time, "sleep"):
            raw = encode(request("speakListen", "copy", **self.turn))
            reply, repeated = run(self.provider, raw, raw)
            result = reply["result"]
            self.assertEqual(set(result), {"playback", "listenError"})
            self.assertTrue(result["playback"]["played"])
            self.assertEqual(result["listenError"]["code"], "incomplete")
            self.assertEqual(repeated["error"]["code"], "invalid_request")
            play.assert_called_once()
            listen.assert_called_once()
            self.provider.recognizer.recognize.assert_not_called()
            self.assertFalse(self.lock.exists())

    def test_one_reservation_until_capture_closes_and_one_final_after_release(self):
        order = []
        device = Device(7, "Memory", "Windows WASAPI", 2, 16000)

        def step(name, result=None):
            def observe(*args, **kwargs):
                self.assertTrue(self.lock.exists())
                order.append((name, args if name == "guard" else kwargs))
                return result
            return observe

        def decode(pcm, rate):
            self.assertFalse(self.lock.exists())
            self.assertEqual(order[-1][0], "input closed")
            return ModelAnswer("m", 40, [Fragment(300, 600, "Я не"), Fragment(600, 1000, "готов.")])

        with patch.object(voice_io, "select", return_value=device), patch("sounddevice.InputStream") as source, \
                patch("sounddevice.OutputStream") as sink, patch.object(voice.time, "sleep", step("guard")):
            spk, mic = sink.return_value, source.return_value
            spk.start.side_effect = step("output")
            spk.write.side_effect = step("write", False)
            spk.stop.side_effect = step("drain")
            spk.close.side_effect = step("output closed")
            mic.start.side_effect = step("input")
            mic.stop.side_effect = step("stop")
            mic.close.side_effect = step("input closed")
            quiet = np.zeros((320, 1), dtype="float32")
            mic.read.side_effect = [(b, False) for b in [quiet]*25 + [quiet + .1]*40 + [quiet]*80]
            self.provider.recognizer.recognize.side_effect = decode
            raw = encode(request("speakListen", "test-123", **self.turn))
            ok, repeated = run(self.provider, raw, raw)
            self.assertEqual(repeated["error"]["code"], "invalid_request")
            self.assertTrue(ok["ok"], ok)
            self.assertEqual(order, [("output", {}), ("write", {}), ("drain", {"ignore_errors": False}),
                                     ("output closed", {"ignore_errors": False}), ("guard", (.25,)),
                                     ("input", {}), ("stop", {"ignore_errors": False}),
                                     ("input closed", {"ignore_errors": False})])
            result = ok["result"]
            self.assertEqual(set(result), {"playback", "utterance"})
            self.assertEqual(result["playback"], dict(played=True, outputId="out", audioMs=1000, sampleRate=16000))
            final = result["utterance"]
            self.assertEqual(final["utteranceId"], "test-123")
            self.assertEqual(final["text"], "Я не готов.")
            self.assertEqual(final["text"], " ".join(s["text"] for s in final["segments"]))
            self.assertIs(final["final"], True)
            self.assertEqual((final["startMs"], final["endMs"], final["audioMs"]), (500, 1200, 2900))
            self.assertFalse(self.lock.exists())

    def test_uncertain_playback_never_starts_input_or_retries(self):
        device = Device(7, "Memory", "Windows WASAPI", 2, 16000)
        with patch.object(voice_io, "select", return_value=device), patch("sounddevice.InputStream") as source, \
                patch.object(voice.time, "sleep") as guard:
            for failure in ("start", "write", "stop", "close", "underflow"):
                with self.subTest(failure=failure), patch("sounddevice.OutputStream") as sink:
                    stream = sink.return_value
                    stream.write.return_value = failure == "underflow"
                    if failure != "underflow":
                        getattr(stream, failure).side_effect = OSError("private")
                    row = self.call("speakListen", **self.turn)
                    self.assertEqual(row["error"]["code"], "device_error")
                    self.assertNotIn("result", row)
                    self.assertNotIn("private", str(row))
                    self.assertLessEqual(stream.write.call_count, 1)
                    self.assertFalse(self.lock.exists())
            source.assert_not_called()
            guard.assert_not_called()

    def test_confirmed_output_survives_later_failures_without_partial_input(self):
        with patch.object(voice_io, "select"), patch.object(voice_io, "play_reserved") as play, \
                patch.object(voice_io, "listen_reserved") as listen, patch.object(voice.time, "sleep") as guard:
            for i, code in enumerate(("busy", "no_speech", "incomplete", "timeout", "device_error", "internal_error")):
                listen.side_effect = RuntimeError("private") if code == "internal_error" else voice.VoiceError(code, "test")
                row = self.call("speakListen", **{**self.turn, "echoGuardMs": 0})
                self.assertTrue(row["ok"])
                self.assertEqual(set(row["result"]), {"playback", "listenError"})
                self.assertEqual(row["result"]["listenError"]["code"], code)
                self.assertIs(row["result"]["playback"]["played"], True)
                self.assertNotIn("private", str(row))
                self.assertEqual(play.call_count, i + 1)
                self.assertFalse(self.lock.exists())
            guard.assert_not_called()
            listen.side_effect = None
            listen.return_value = self.provider.synth.say.return_value, 0
            self.provider.recognizer.recognize.return_value = ModelAnswer("m", 0, [], "private")
            result = self.call("speakListen", **{**self.turn, "echoGuardMs": 3000})["result"]
            self.assertEqual(result["listenError"]["code"], "model_error")
            self.assertNotIn("utterance", result)
            guard.assert_called_once_with(3.0)
            self.assertFalse(self.lock.exists())

    def test_hold_both_paths_and_do_not_open_a_broken_backend(self):
        play = dict(text="Проверка связи.", outputId="chosen", voice=VOICE)
        listen = dict(inputId="chosen", maxMs=4000)
        with patch.object(voice_io, "select") as select, patch("sounddevice.InputStream") as input_stream, \
                patch("sounddevice.OutputStream") as output_stream:
            with voice_io.exclusive_audio(self.lock, "other"), patch.object(self.provider, "load_asr") as load:
                self.expect_error("busy", "listen", **listen)
                self.expect_error("busy", "speak", **play)
                load.assert_not_called()
                self.provider.synth.say.assert_not_called()
            # A legacy listener only owns the file. The response must stay
            # busy even if rendering a reply would outlast that reservation.
            self.lock.write_bytes(b"legacy")
            with patch.object(self.provider, "load_asr") as load:
                self.expect_error("busy", "listen", **listen)
                self.expect_error("busy", "speak", **play)
                load.assert_not_called()
                self.provider.synth.say.assert_not_called()
            self.assertEqual(self.lock.read_bytes(), b"legacy")
            self.lock.unlink()
            self.provider.lock = None
            self.expect_error("unavailable", "speak", **play)
            self.provider.lock = self.lock
            with patch.object(self.provider, "load_asr", side_effect=voice.VoiceError("model_error", "test")):
                self.expect_error("model_error", "listen", **listen)
            select.assert_not_called()
            input_stream.assert_not_called()
            output_stream.assert_not_called()

    def test_file_operations_remain_available_while_live_audio_is_busy(self):
        with voice_io.exclusive_audio(self.lock, "other"):
            rendered = self.call("synthesize", **self.synthesis)
            self.assertTrue(rendered["ok"])
            heard = self.call("transcribe", wav=str(self.wav))
            self.assertEqual(heard["result"]["text"], "Нет. Повтори.")
            self.assertTrue(self.lock.exists())
        self.assertFalse(self.lock.exists())

    def test_release_ownership_on_model_error_during_a_live_request(self):
        def broken(*_, **__):
            self.assertTrue(self.lock.exists())
            raise voice.VoiceError("model_error", "test")

        with patch.object(voice_io, "select") as select:
            with patch.object(self.provider, "render", side_effect=broken):
                self.expect_error("model_error", "speak", text="Нет.", outputId="chosen", voice=VOICE)
            self.assertFalse(self.lock.exists())
            with patch.object(self.provider, "load_asr", side_effect=broken):
                self.expect_error("model_error", "listen", inputId="mic", maxMs=4000)
            self.assertFalse(self.lock.exists())
            select.assert_not_called()

    def test_soft_first_word_before_onset_survives_with_original_sample_positions(self):
        # The opening word never reaches the onset threshold. A 400 ms
        # hesitation before the louder verb used to discard it entirely.
        quiet = np.zeros((320, 1), dtype="float32")
        soft = np.tile(np.array([100, -100], dtype="float32"), 160).reshape(-1, 1) / 32768
        loud = quiet + .06
        blocks = [quiet] * 100 + [soft] * 18 + [quiet] * 20 + [loud] * 25 + [quiet] * 80
        stream = Mock()
        stream.read.side_effect = [(block, False) for block in blocks]
        pcm, offset = voice_io.record(stream, 16000, 6000, float("inf"), 120, 1600)
        self.assertEqual(offset, 1960)
        self.assertEqual(offset + len(pcm) // 16, len(blocks) * 20)
        self.assertEqual(stream.read.call_count, len(blocks))
        np.testing.assert_array_equal(pcm[40*16:400*16], np.tile(soft[:, 0], 18))
        self.assertTrue(np.all(pcm[400*16:800*16] == 0))
        self.assertTrue(np.all(pcm[800*16:1300*16] == .06))

    def test_click_before_speech_and_internal_pause_at_44100(self):
        device = Device(7, "Mic", "Windows WASAPI", 1, 44100)
        with patch.object(voice_io, "select", return_value=device), patch("sounddevice.InputStream") as factory:
            stream = factory.return_value
            quiet = np.zeros((882, 1), dtype="float32")
            loud = quiet + .05
            # A click, 2 s wait, 400 ms speech, 600 ms inside the sentence,
            # 400 ms more speech and the actual 1.6 s closing pause.
            blocks = [loud] + [quiet]*100 + [loud]*20 + [quiet]*30 + [loud]*20 + [quiet]*80
            stream.read.side_effect = [(block, False) for block in blocks]
            heard = self.call("listen", inputId="mic", maxMs=6000)["result"]
            self.assertEqual(heard["audioMs"], len(blocks) * 20)
            self.assertEqual(heard["startMs"], 2020 - 300 + 10)
            self.assertEqual(stream.read.call_count, len(blocks))
            pcm, rate = self.provider.recognizer.recognize.call_args.args
            self.assertEqual((len(pcm), rate), (52800, 16000))
            self.assertTrue(np.all(pcm[:4600] == 0))
            self.assertFalse(self.lock.exists())

    def test_short_deadline_and_stream_failure_release_ownership(self):
        device = Device(1, "Headset", "Windows WASAPI", 1, 48000)
        args = dict(text="Проверка.", outputId="chosen", voice=VOICE)
        with patch.object(voice_io, "select", return_value=device), patch("sounddevice.OutputStream") as factory:
            req = {**request("speak", **args), "timeoutMs": 200}
            row, = run(self.provider, encode(req))
            self.assertEqual(row["error"]["code"], "timeout")
            factory.assert_not_called()
            factory.return_value.start.side_effect = OSError("private device name")
            self.expect_error("device_error", "speak", **args)
            factory.return_value.close.assert_called_once()
            self.assertFalse(self.lock.exists())

    def test_irregular_frame_counts_preserve_the_original_time_base(self):
        # 11025 Hz gives 220.5 frames per 20 ms. Rounding every read
        # independently drifts by several milliseconds per utterance.
        for rate in (11025, 44117, 48000):
            with self.subTest(rate=rate):
                sizes = []

                def read(frames):
                    loud = 951 <= len(sizes) < 1041
                    sizes.append(frames)
                    return np.full((frames, 1), .05 if loud else 0, dtype="float32"), False

                pcm, offset = voice_io.record(Mock(read=read), rate, 30000, float("inf"), 120, 1600)
                self.assertEqual(len(sizes), 1121)
                self.assertAlmostEqual(sum(sizes), len(sizes) * rate / 50, delta=0.5)
                self.assertEqual(offset, 951 * 20 - 300)
                self.assertEqual(offset + (len(pcm) + 15) // 16, len(sizes) * 20)
                self.assertTrue(np.all(pcm[:4700] == 0))
                self.assertTrue(np.all(pcm[4900:5000] > 0))

    def test_no_input_without_lock_and_release_before_analysis(self):
        device = Device(2, "Mic", "Windows WASAPI", 1, 48000)
        args = dict(inputId="chosen", maxMs=3500)
        with patch.object(voice_io, "select", return_value=device), patch("sounddevice.InputStream") as factory:
            self.provider.lock = None
            self.expect_error("unavailable", "listen", **args)
            factory.assert_not_called()
            self.provider.lock = self.lock
            stream = factory.return_value
            quiet = np.zeros((960, 1), dtype="float32")
            loud = quiet + 0.1
            stream.read.return_value = quiet, True
            self.expect_error("device_error", "listen", **args)
            stream.read.return_value = quiet, False
            self.expect_error("no_speech", "listen", **args)
            stream.read.return_value = loud, False
            self.expect_error("incomplete", "listen", **args)
            self.provider.recognizer.recognize.assert_not_called()
            stream.read.side_effect = [(b, False) for b in [quiet]*25 + [loud]*40 + [quiet]*80]
            def recognize(pcm, rate):
                self.assertFalse(self.lock.exists())
                self.assertEqual(stream.close.call_count, 4)
                self.assertEqual(rate, 16000)
                self.assertEqual(len(pcm), 43200)
                return ModelAnswer("m", 42, [Fragment(300, 1090, "Проверка.")])
            self.provider.recognizer.recognize.side_effect = recognize
            result = self.call("listen", **args)["result"]
            self.assertEqual((result["startMs"], result["endMs"], result["audioMs"]), (500, 1290, 2900))
            self.assertEqual(result["utteranceId"], "q")
            self.assertEqual(list(self.root.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
