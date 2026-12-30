"""Single-turn voice operations for a local client. No game or chat access."""
from contextlib import nullcontext
from importlib.util import find_spec
import json
import os
from pathlib import Path
import re
import struct
import tempfile
import time
import wave

RATE = 16000
MAX_SECONDS = 120
OPERATIONS = {
    "status": set(),
    "warmup": set(),
    "devices": set(),
    "transcribe": {"wav"},
    "synthesize": {"text", "voice", "wav"},
    "speak": {"text", "voice", "outputId"},
    "listen": {"inputId", "maxMs"},
    "speakListen": {"text", "voice", "outputId", "inputId", "maxMs", "echoGuardMs"},
}


class VoiceError(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


def require(condition, message="Invalid operation arguments"):
    if not condition:
        raise VoiceError("invalid_request", message)


def check_time(deadline, reserve=0.0):
    if time.monotonic() + reserve >= deadline:
        raise VoiceError("timeout", "Operation exceeded its time budget")


def is_local(path):
    # pathlib normalizes mixed '/' and '\' in a Windows UNC prefix.
    return (path.is_absolute() and not str(path).replace("\\", "/").startswith("//")
            and not any(":" in part for part in path.parts[1:]))


def local_wav(value):
    require(isinstance(value, str) and value.isprintable() and 0 < len(value) <= 4096)
    path = Path(value)
    require(is_local(path) and path.suffix.lower() == ".wav", "Expected an absolute local WAV path")
    return path


def model_path(path):
    if not is_local(path):
        raise ValueError("Invalid local model directory")
    return path.resolve()


def default_cpu_threads(model, device):
    """Give Turbo room to encode without taking all logical CPUs from Skyrim."""
    if model != "whisper-turbo" or device != "cpu" or os.getenv("OMP_NUM_THREADS"):
        return 0
    available = getattr(os, "process_cpu_count", os.cpu_count)() or 1
    # Twelve workers gave nearly the same latency as sixteen on a 32-thread
    # host. Keep the library default on smaller machines. Zero always means
    # "let CTranslate2 choose", including when explicitly set in a profile.
    return min(12, available // 2) if available >= 10 else 0


def pcm_payload(data):
    # wave.open rounds bit depths up to whole bytes and stops at the first
    # data chunk. A partial recording must never become a final utterance.
    require(len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WAVE"
            and int.from_bytes(data[4:8], "little") == len(data) - 8, "Invalid WAV container")
    offset = 12
    formatted = False
    pcm = None
    while offset < len(data):
        require(offset + 8 <= len(data), "Truncated WAV header")
        kind, size = struct.unpack_from("<4sI", data, offset)
        start = offset + 8
        offset = start + size + (size & 1)
        require(offset <= len(data), "Truncated WAV chunk")
        if kind == b"fmt ":
            require(not formatted and size >= 16, "Invalid WAV format chunk")
            tag, *params = struct.unpack_from("<HHIIHH", data, start)
            require(params == [1, RATE, 2 * RATE, 2, 16], "Expected PCM16 mono 16 kHz")
            if tag == 0xfffe:  # WAVE_FORMAT_EXTENSIBLE with KSDATAFORMAT_SUBTYPE_PCM
                require(size >= 40 and struct.unpack_from("<HH", data, start + 16) == (22, 16)
                        and data[start + 24:start + 40] == bytes.fromhex("01000000 0000 1000 8000 00aa00389b71"),
                        "Expected extensible PCM16")
            else:
                require(tag == 1, "Expected uncompressed PCM")
            formatted = True
        elif kind == b"data":
            require(formatted and pcm is None and 0 < size <= 2 * RATE * MAX_SECONDS and size % 2 == 0,
                    "Expected one aligned PCM chunk up to 120 seconds")
            pcm = memoryview(data)[start:start + size]
    require(pcm is not None, "Missing PCM")
    return pcm


def read_pcm(path):
    import numpy as np

    try:
        limit = 4 * 1024 * 1024
        require(path.is_file(), "WAV unavailable")
        with path.open("rb") as source:
            size = os.fstat(source.fileno()).st_size
            require(0 < size <= limit, "Empty or oversized WAV")
            # A short utterance should not allocate the full input limit.
            data = source.read(size + 1)
            require(len(data) == size, "WAV changed during read")
    except OSError as exc:
        raise VoiceError("invalid_request", "Cannot read PCM WAV") from exc
    samples = np.frombuffer(pcm_payload(data), dtype="<i2").astype("float32")
    samples *= 1.0 / 32768
    return samples


def write_pcm(path, pcm, *, deadline=None):
    """Publish a closed WAV in one step without overwriting a prior take."""
    import numpy as np

    pending = None
    try:
        data = (np.clip(pcm, -1, 1) * 32767).astype("<i2").tobytes()
        with tempfile.NamedTemporaryFile("wb", dir=path.parent, prefix=".speechbroker-",
                                         suffix=".tmp", delete=False) as stream:
            pending = Path(stream.name)
            with wave.open(stream, "wb") as out:
                out.setparams((1, 2, RATE, 0, "NONE", "not compressed"))
                out.writeframes(data)
                require(out.getnframes() == len(pcm), "Incomplete WAV output")
            stream.flush()
            os.fsync(stream.fileno())
        if deadline is not None:
            check_time(deadline)
        if os.name == "nt":
            # Windows rename fails if a competing writer won the name.
            os.rename(pending, path)
            pending = None
        else:
            os.link(pending, path)
    except (OSError, wave.Error) as exc:
        raise VoiceError("invalid_request", "A writable new WAV path is required") from exc
    finally:
        if pending is not None:
            pending.unlink(missing_ok=True)


def _quiet_tail(pcm, *, floor=2 / 32768):
    """Count silence down to the selected PCM floor without copying the recording."""
    import numpy as np

    if abs(float(pcm[-1])) > floor:
        return 0
    # A reversed view and one second of scratch space suffice even at
    # the 120 s limit. argmax also returns 0 for an all-false slice.
    reverse = pcm[::-1]
    for at in range(0, len(reverse), RATE):
        active = np.abs(reverse[at:at + RATE]) > floor
        index = int(np.argmax(active))
        if active[index]:
            return at + index
    return len(pcm)


def _short_command(pcm):
    """Keep the full soft onset of a short command despite outer digital silence."""
    import numpy as np
    from .voice_io import BLOCK_MS, SILENT_LEAD_MS

    # A single prepended zero can change Small's reading of a quiet word.
    # Remove exact outer zeros at sample precision. For longer padding
    # also discount whole milliseconds of dither, measured from the edge
    # of the nonzero signal so a fractional prefix cannot move the cut.
    step = RATE // 1000
    left = _quiet_tail(pcm[::-1], floor=0)
    right = _quiet_tail(pcm, floor=0)
    if left + right >= len(pcm):
        return pcm, 0
    inner = pcm[left:len(pcm) - right]
    before = _quiet_tail(inner[::-1]) // step * step
    after = _quiet_tail(inner) // step * step
    if left + right + before + after >= BLOCK_MS * step:
        left += before
        right += after
    count = len(pcm) - left - right
    if not (left or right) or not SILENT_LEAD_MS * step <= count <= 2 * RATE:
        return pcm, 0
    signal = pcm[left:len(pcm) - right]
    # A strong early syllable already survives VAD. Keep the familiar
    # context for these recordings, especially synthesized commands.
    lead = signal[:SILENT_LEAD_MS * step].reshape(-1, BLOCK_MS * step)
    if np.max(np.mean(lead * lead, axis=1)) >= (120 / 32768) ** 2:
        return pcm, 0
    return signal, (left + step // 2) // step


def cut_at_end(pcm, after_ms):
    """Check the signal at the edge even if the decoder skipped a new word."""
    import numpy as np

    block = RATE // 100
    level = np.sqrt(np.mean(pcm[-block:] ** 2))
    # Dither and a quiet captured room can leave one or two PCM16 steps
    # in the pause. Move only this test boundary. Leave recognition,
    # timestamps and reported duration on the original signal.
    padding = _quiet_tail(pcm)
    if padding == len(pcm):
        return False
    if padding:
        pcm = pcm[:-padding]
        after_ms -= (padding * 1000 + RATE - 1) // RATE
        # A steady DC level switching to quiet is not a voiced onset.
        level = max(level, np.std(pcm[-block:]))
    if float(level) * 32768 < 120:
        return False
    if after_ms < 200:
        # A word aligned to the cut can acquire invented punctuation.
        return True
    # A very short second onset may have no ASR timestamps at all. Look
    # only after the last recognized word. Require 40 ms of sustained
    # energy above the local noise floor to ignore clicks and steady hiss.
    frames = pcm[-(after_ms // 10) * block:].reshape(-1, block)
    rms = np.sqrt(np.mean(frames * frames, axis=1)) * 32768
    floor = float(np.percentile(rms[:-4], 20))
    return float(rms[-4:].min()) >= max(120, 2 * floor)


def transcript(key, answer, pcm, offset=0, *, decoder_lead=0):
    """Report model estimates in the original input time base, including pre-roll."""
    import numpy as np
    from .engine.judge import CompletenessJudge
    from .engine.prosody import PitchRange, terminal_fall, track_f0

    if answer.failed:
        raise VoiceError("model_error", "Recognition failed")
    duration = offset + (len(pcm) * 1000 + RATE - 1) // RATE
    segments = []
    spoken = None
    origin = offset + decoder_lead
    for fragment in answer.fragments:
        if not isinstance(fragment.text, str):
            raise VoiceError("model_error", "Invalid recognition text")
        text = fragment.text.strip()
        if not text:
            continue
        if (not text.isprintable() or type(fragment.start_ms) is not int or type(fragment.end_ms) is not int
                or type(fragment.ends_sentence) is not bool
                or type(fragment.median_gap_ms) is not int or fragment.median_gap_ms < 0
                or type(fragment.last_word_prob) not in (int, float)
                or not (fragment.last_word_prob == -1 or 0 <= fragment.last_word_prob <= 1)
                or not all(type(value) in (int, float) and 0 <= value <= 1
                           for value in (fragment.score, fragment.no_speech_prob))):
            raise VoiceError("model_error", "Invalid recognition segment")
        start = max(origin + fragment.start_ms, segments[-1]["endMs"] if segments else origin)
        end = min(duration, origin + fragment.end_ms)
        if start >= end:
            raise VoiceError("incomplete", "Unreliable ASR timing")
        segments.append({"startMs": start, "endMs": end, "text": text,
                         "score": round(fragment.score, 4),
                         "noSpeechProb": round(fragment.no_speech_prob, 4)})
        spoken = fragment
    text = " ".join(row["text"] for row in segments)
    if not any(c.isalnum() for c in text) or re.fullmatch(r"(?:\[[^\]]*\]|\([^)]*\)|\s)+", text):
        raise VoiceError("no_speech", "No reliable speech detected")
    tail = segments[-1]
    after = duration - tail["endMs"]
    if cut_at_end(pcm, after):
        raise VoiceError("incomplete", "Signal continues at the end of the utterance")
    if all(row["noSpeechProb"] >= 0.6 for row in segments):
        raise VoiceError("no_speech", "No reliable speech detected")
    span = PitchRange()
    span.add(track_f0(pcm, RATE))
    last = pcm[(tail["startMs"] - offset) * RATE // 1000:(tail["endMs"] - offset) * RATE // 1000]
    fall = terminal_fall(last, RATE, span)
    complete = CompletenessJudge().judge(spoken, False, after, fall)
    return {"utteranceId": key, "text": text, "language": "ru", "final": True,
            "startMs": segments[0]["startMs"], "endMs": segments[-1]["endMs"],
            "audioMs": duration, "segments": segments, "completeness": round(complete, 4),
            "terminalFall": None if fall is None else round(fall, 4)}


class Voice:
    def __init__(self, config, listen_lock=None):
        self.lock = listen_lock
        self.synth = self.recognizer = None
        self.configured = False
        self.device = "cpu"
        self.model = self.voice = self.weights = None
        self.settings = {}
        try:
            data = json.loads(config.read_text(encoding="utf-8-sig"))
            self.threshold = data.get("workerThreshold", 120)
            self.pause_ms = data.get("workerPauseMs", 1600)
            self.model = data.get("workerModel", "whisper-small")
            self.device = data.get("workerDevice", "cpu")
            if self.device not in ("cpu", "cuda"):
                raise ValueError()
            self.cpu_threads = data.get("workerCpuThreads", default_cpu_threads(self.model, self.device))
            if (type(self.cpu_threads) is not int or not 0 <= self.cpu_threads <= (os.cpu_count() or 1)
                    or type(self.threshold) is not int or not 1 <= self.threshold <= 32768
                    or type(self.pause_ms) is not int or not 400 <= self.pause_ms <= 5000):
                raise ValueError()
            self.settings = data.get("models", {}).get(self.model, {})
            if (not isinstance(self.model, str) or not self.model or not self.model.isprintable()
                    or self.model.strip() != self.model or len(self.model) > 1024
                    or not isinstance(self.settings, dict)):
                raise ValueError()
            if data.get("voice"):
                self.voice = model_path(config.parent / data["voice"])
            root = os.getenv("AUDIOLAB_WEIGHTS") or data.get("weightsRoot")
            if root and self.settings and self.settings.get("language") == "ru":
                self.weights = model_path(config.parent / root / self.settings.get("weights", self.model))
            self.configured = True
        except (OSError, ValueError, TypeError, AttributeError):
            self.model = self.voice = self.weights = None
            self.device = "cpu"

    def status(self):
        issues = []
        if not self.configured:
            issues.append("config")
        for module in ("numpy", "faster_whisper", "piper", "sounddevice"):
            if not find_spec(module):
                issues.append(module)
        if (not self.weights or not all((self.weights / f).is_file()
                                        for f in ("model.bin", "config.json", "tokenizer.json"))
                or not any((self.weights / f).is_file() for f in ("vocabulary.txt", "vocabulary.json"))):
            issues.append("weights")
        if not self.voice or not self.voice.is_file() or not Path(str(self.voice) + ".json").is_file():
            issues.append("voice")
        return {"asr": not {"numpy", "faster_whisper", "weights"}.intersection(issues),
                "tts": not {"numpy", "piper", "voice"}.intersection(issues),
                "audio": not {"numpy", "sounddevice"}.intersection(issues),
                "speakListen": True,
                "languages": ["ru"], "voices": [] if "voice" in issues else [self.voice.stem],
                "model": self.model, "issues": issues}

    def render(self, text, deadline):
        from .synth import Synth
        import numpy as np

        if self.synth is None:
            self.synth = Synth(self.voice, stable=True)
        if not self.synth.load():
            raise VoiceError("model_error", "Cannot load local voice")
        check_time(deadline)
        try:
            # Give the first consonant some space at stream startup.
            samples = self.synth.say([text], lead_ms=160, tail_ms=400)
        except Exception as exc:
            raise VoiceError("model_error", "Synthesis failed") from exc
        if (not 0 < len(samples) <= RATE * MAX_SECONDS or not np.isfinite(samples).all()
                or np.max(np.abs(samples)) < 0.001):
            raise VoiceError("model_error", "Empty, oversized or invalid synthesis")
        return samples

    def load_asr(self):
        from .engine.models import WhisperAdapter

        if self.recognizer is None:
            # The tool must run beside Skyrim on a CPU-only machine as well.
            settings = dict(self.settings, device=self.device,
                            compute="float16" if self.device == "cuda" else "int8", beamSize=3,
                            usePrompt=False, wordTimestamps=True, vadFilter=True,
                            shortSpeechPadMs=800 if self.model == "whisper-small" else None)
            adapter = WhisperAdapter(self.model, settings, self.weights)
            try:
                if self.device == "cuda":
                    from .engine.cuda import add_cuda_dlls
                    add_cuda_dlls()
                adapter.start(cpu_threads=self.cpu_threads if self.device == "cpu" else 0)
            except Exception as exc:
                raise VoiceError("model_error", "Cannot load local speech model") from exc
            self.recognizer = adapter

    def warmup(self, status, deadline):
        """Run inference entirely in memory, even when only one model is installed."""
        started = time.monotonic()
        pcm = None
        if status["tts"]:
            try:
                pcm = self.render("Проверка связи.", deadline)
            except VoiceError as exc:
                if exc.code != "model_error":
                    raise
        check_time(deadline)
        ready = False
        if status["asr"]:
            import numpy as np
            try:
                self.load_asr()
                check_time(deadline)
                # VAD would bypass recognition on the silence probe.
                probe = pcm if pcm is not None else np.zeros(RATE, dtype="float32")
                self.recognizer.settings["vadFilter"] = pcm is not None
                try:
                    ready = not self.recognizer.recognize(probe, RATE).failed
                finally:
                    self.recognizer.settings["vadFilter"] = True
            except VoiceError as exc:
                if exc.code != "model_error":
                    raise
        result = {"asr": ready, "tts": pcm is not None, "model": self.model, "device": self.device,
                  "elapsedMs": int((time.monotonic() - started) * 1000)}
        if self.device == "cpu" and ready:
            result["cpuThreads"] = self.cpu_threads
        return result

    def recognize(self, key, pcm, offset, deadline, *, live=False):
        import numpy as np
        from .voice_io import BLOCK_MS

        if not len(pcm) or np.max(np.abs(pcm)) < 0.001:
            raise VoiceError("no_speech", "No signal")
        self.load_asr()
        check_time(deadline)
        signal, lead = _short_command(pcm) if self.model == "whisper-small" else (pcm, 0)
        # Dropping an incidental zero alone should not introduce a cue.
        if live and self.device == "cpu" and len(pcm) - len(signal) >= BLOCK_MS * (RATE // 1000):
            # Only Small changes the decoder window for a quiet short
            # onset. A continuation cue reduced lost short words after
            # capture rate conversion. It names no test phrase or negation
            # and is local to this call.
            answer = self.recognizer.recognize(signal, RATE, initial_prompt="Скажи,")
        else:
            answer = self.recognizer.recognize(signal, RATE)
        return transcript(key, answer, pcm, offset, decoder_lead=lead)

    def _speak_listen(self, key, args, deadline):
        """Keep both reservations through output, guard and one bounded capture."""
        from . import voice_io

        guard = args["echoGuardMs"] / 1000
        window = args["maxMs"] / 1000
        playback = None
        try:
            with voice_io.exclusive_audio(self.lock, key):
                # A missing input or a cold model failure should not cause a
                # prompt. Resolve the input again when opening it after output.
                check_time(deadline, guard + window)
                voice_io.select(args["inputId"], True)
                voice_io.select(args["outputId"], False)
                self.load_asr()
                check_time(deadline, guard + window)
                pcm = self.render(args["text"], deadline)
                playback = self._play(args, pcm, deadline - guard - window)
                # play_reserved has drained and closed the output. No input
                # stream exists during the guard, even on a shared headset.
                check_time(deadline, guard + window)
                if guard:
                    time.sleep(guard)
                check_time(deadline, window)
                recorded, offset = voice_io.listen_reserved(
                    args["inputId"], args["maxMs"], deadline, self.threshold, self.pause_ms)
            check_time(deadline)
            if voice_io.playback_copy(pcm, recorded, deadline, self.threshold):
                raise VoiceError("incomplete", "Input contains a copy of the spoken prompt")
            check_time(deadline)
            utterance = self.recognize(key, recorded, offset, deadline, live=True)
            check_time(deadline)
            return {"playback": playback, "utterance": utterance}
        except Exception as exc:
            if playback is None:
                raise
            # A later failure must never invite the client to speak twice.
            error = ({"code": exc.code, "message": str(exc)} if isinstance(exc, VoiceError)
                     else {"code": "internal_error", "message": "Voice input failed"})
            return {"playback": playback, "listenError": error}

    @staticmethod
    def _play(args, pcm, deadline):
        from . import voice_io

        voice_io.play_reserved(args["outputId"], pcm, deadline)
        return {"played": True, "outputId": args["outputId"], "sampleRate": RATE,
                "audioMs": (len(pcm) * 1000 + RATE - 1) // RATE}

    def perform(self, key, op, args, deadline):
        require(op in OPERATIONS and set(args) == OPERATIONS[op])
        status = self.status()
        if op == "status":
            return status
        if op == "warmup":
            if not self.configured:
                raise VoiceError("unavailable", "Local voice configuration unavailable")
            return self.warmup(status, deadline)
        if op in ("listen", "speak", "speakListen", "devices"):
            if not status["audio"]:
                raise VoiceError("unavailable", "Audio dependencies unavailable")
            from . import voice_io
            if op == "devices":
                return voice_io.devices()
            if not self.lock:
                raise VoiceError("unavailable", "Shared listener lock required")
        path = local_wav(args["wav"]) if "wav" in args else None
        if op in ("transcribe", "listen", "speakListen"):
            if not status["asr"]:
                raise VoiceError("unavailable", "Local recognition unavailable")
            if op == "transcribe":
                return self.recognize(key, read_pcm(path), 0, deadline)
            require(type(args["maxMs"]) is int and 500 <= args["maxMs"] <= MAX_SECONDS * 1000)
            if op == "listen":
                # A busy device rejects the turn before model startup. Never
                # let an old request take a slot freed during a slow load.
                with voice_io.exclusive_audio(self.lock, key):
                    self.load_asr()
                    check_time(deadline)
                    pcm, offset = voice_io.listen_reserved(args["inputId"], args["maxMs"],
                                                           deadline, self.threshold, self.pause_ms)
                return self.recognize(key, pcm, offset, deadline, live=True)

        text = args["text"]
        require(isinstance(text, str) and 1 <= len(text) <= 500 and text.strip() and text.isprintable())
        if not status["tts"]:
            raise VoiceError("unavailable", "Local synthesis unavailable")
        require(args["voice"] in status["voices"], "Unknown voice")
        if op == "speakListen":
            require(type(args["echoGuardMs"]) is int and 0 <= args["echoGuardMs"] <= 3000)
            return self._speak_listen(key, args, deadline)
        if op == "synthesize":
            # Avoid rendering an unusable reply. The final rename or link
            # still enforces exclusive creation if another writer races us.
            require(path.parent.is_dir() and not os.path.lexists(path), "Expected a new WAV path")
        reservation = voice_io.exclusive_audio(self.lock, key) if op == "speak" else nullcontext()
        with reservation:
            pcm = self.render(text, deadline)
            check_time(deadline)
            if op == "synthesize":
                write_pcm(path, pcm, deadline=deadline)
                return {"audioMs": (len(pcm) * 1000 + RATE - 1) // RATE,
                        "sampleRate": RATE, "wav": args["wav"]}
            return self._play(args, pcm, deadline)
