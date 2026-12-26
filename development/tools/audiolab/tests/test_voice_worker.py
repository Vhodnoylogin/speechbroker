"""Offline tests for Audiolab's Skyrim Autotest provider. No physical endpoints."""
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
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
            self.assertTrue(self.provider.recognizer.settings["vadFilter"])
            self.assertFalse(list(self.root.iterdir()))

    def test_create_only_roundtrip(self):
        row = self.call("synthesize", **self.synthesis)
        self.assertEqual(row["result"], dict(wav=str(self.wav), sampleRate=16000, audioMs=1000))
        raw = self.wav.read_bytes()
        self.expect_error("invalid_request", "synthesize", **self.synthesis)
        self.assertEqual(self.wav.read_bytes(), raw)
        reply = self.call("transcribe", wav=str(self.wav))["result"]
        self.assertEqual(reply["text"], "Нет. Повтори.")
        self.assertEqual(reply["startMs"], 10)
        self.assertEqual(reply["endMs"], 870)
        self.assertEqual(reply["audioMs"], 1000)
        self.assertEqual(len(reply["segments"]), 2)
        self.assertEqual(list(self.root.iterdir()), [self.wav])

    def test_missing_or_broken_configuration(self):
        path = self.root / "custom.json"
        for data in ({}, {"models": None}, {"workerDevice": "auto"}, {"workerPauseMs": True},
                     {"workerThreshold": -1}, {"workerModel": "\n"}, {"voice": "//server/models/a.onnx"}):
            path.write_text(json.dumps(data), encoding="utf-8")
            provider = voice.Voice(path)
            status = provider.status()
            self.assertFalse(status["asr"] or status["tts"])
            if data:
                self.assertIn("config", status["issues"])
                row, = run(provider, encode(request("warmup")))
                self.assertEqual(row["error"]["code"], "unavailable")

    def test_invalid_requests_and_audio(self):
        for args in (dict(text=""), dict(voice="unknown"), dict(text="x"*501), dict(text="x\nx"),
                     dict(wav="a.wav"), dict(wav="//server/share/test.wav"), dict(unexpected=True)):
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

    def test_hold_both_paths_and_do_not_open_a_broken_backend(self):
        play = dict(text="Проверка связи.", outputId="chosen", voice=VOICE)
        listen = dict(inputId="chosen", maxMs=4000)
        with patch.object(voice_io, "select") as select, patch("sounddevice.InputStream") as input_stream, \
                patch("sounddevice.OutputStream") as output_stream:
            with voice_io.exclusive_audio(self.lock, "other"):
                self.expect_error("busy", "listen", **listen)
                self.expect_error("busy", "speak", **play)
            self.provider.lock = None
            self.expect_error("unavailable", "speak", **play)
            self.provider.lock = self.lock
            with patch.object(self.provider, "load_asr", side_effect=voice.VoiceError("model_error", "test")):
                self.expect_error("model_error", "listen", **listen)
            select.assert_not_called()
            input_stream.assert_not_called()
            output_stream.assert_not_called()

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
