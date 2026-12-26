"""Single-turn voice operations for a local client. No game or chat access."""
from importlib.util import find_spec
import json
import os
from pathlib import Path
import re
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


def read_pcm(path):
    import numpy as np

    try:
        require(path.is_file() and path.stat().st_size <= 4 * 1024 * 1024, "WAV unavailable or too large")
        with wave.open(str(path), "rb") as source:
            frames = source.getnframes()
            require((source.getnchannels(), source.getsampwidth(), source.getframerate()) == (1, 2, RATE)
                    and 0 < frames <= RATE * MAX_SECONDS, "Expected PCM16 mono 16 kHz, up to 120 seconds")
            raw = source.readframes(frames + 1)
            require(len(raw) == frames * 2, "Truncated or misaligned PCM")
    except (OSError, EOFError, wave.Error, ValueError) as exc:
        raise VoiceError("invalid_request", "Cannot read PCM WAV") from exc
    return np.frombuffer(raw, dtype="<i2").astype("float32") / 32768


def write_pcm(path, pcm):
    import numpy as np

    try:
        # No sidecars, no creation of directories, no replacement of prior takes.
        with path.open("xb") as stream, wave.open(stream, "wb") as out:
            out.setparams((1, 2, RATE, 0, "NONE", "not compressed"))
            out.writeframes((np.clip(pcm, -1, 1) * 32767).astype("<i2").tobytes())
    except (OSError, wave.Error) as exc:
        raise VoiceError("invalid_request", "A writable new WAV path is required") from exc


def transcript(key, answer, pcm, offset=0):
    """Report model estimates in the original input time base, including pre-roll."""
    import numpy as np
    from .engine.judge import CompletenessJudge
    from .engine.prosody import PitchRange, terminal_fall, track_f0

    if answer.failed:
        raise VoiceError("model_error", "Recognition failed")
    duration = offset + (len(pcm) * 1000 + RATE - 1) // RATE
    segments = []
    for fragment in answer.fragments:
        text = fragment.text.strip()
        if not text:
            continue
        start = max(offset + fragment.start_ms, segments[-1]["endMs"] if segments else offset)
        end = min(duration, offset + fragment.end_ms)
        if start >= end:
            raise VoiceError("incomplete", "Unreliable ASR timing")
        segments.append({"startMs": start, "endMs": end, "text": text,
                         "score": round(fragment.score, 4),
                         "noSpeechProb": round(fragment.no_speech_prob, 4)})
    text = " ".join(row["text"] for row in segments)
    if not any(c.isalnum() for c in text) or re.fullmatch(r"(?:\[[^\]]*\]|\([^)]*\)|\s)+", text):
        raise VoiceError("no_speech", "No reliable speech detected")
    # A decoder may invent an ending (including punctuation) for a cut WAV.
    # Require both energy right at the cut and a word aligned near that edge.
    tail = segments[-1]
    after = duration - tail["endMs"]
    if after < 200 and float(np.sqrt(np.mean(pcm[-RATE // 100:] ** 2))) * 32768 >= 120:
        raise VoiceError("incomplete", "Signal continues at the end of the utterance")
    if all(row["noSpeechProb"] >= 0.6 for row in segments):
        raise VoiceError("no_speech", "No reliable speech detected")
    span = PitchRange()
    span.add(track_f0(pcm, RATE))
    last = pcm[(tail["startMs"] - offset) * RATE // 1000:(tail["endMs"] - offset) * RATE // 1000]
    fall = terminal_fall(last, RATE, span)
    complete = CompletenessJudge().judge(answer.fragments[-1], False, after, fall)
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
            if (type(self.threshold) is not int or not 1 <= self.threshold <= 32768
                    or type(self.pause_ms) is not int or not 400 <= self.pause_ms <= 5000):
                raise ValueError()
            self.model = data.get("workerModel", "whisper-small")
            self.device = data.get("workerDevice", "cpu")
            if self.device not in ("cpu", "cuda"):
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
                            usePrompt=False, wordTimestamps=True, vadFilter=True)
            adapter = WhisperAdapter(self.model, settings, self.weights)
            try:
                if self.device == "cuda":
                    from .engine.cuda import add_cuda_dlls
                    add_cuda_dlls()
                adapter.start()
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
        return {"asr": ready, "tts": pcm is not None, "model": self.model, "device": self.device,
                "elapsedMs": int((time.monotonic() - started) * 1000)}

    def recognize(self, key, pcm, offset, deadline):
        import numpy as np

        if not len(pcm) or np.max(np.abs(pcm)) < 0.001:
            raise VoiceError("no_speech", "No signal")
        self.load_asr()
        check_time(deadline)
        answer = self.recognizer.recognize(pcm, RATE)
        return transcript(key, answer, pcm, offset)

    def perform(self, key, op, args, deadline):
        require(op in OPERATIONS and set(args) == OPERATIONS[op])
        status = self.status()
        if op == "status":
            return status
        if op == "warmup":
            if not self.configured:
                raise VoiceError("unavailable", "Local voice configuration unavailable")
            return self.warmup(status, deadline)
        if op in ("listen", "speak", "devices"):
            if not status["audio"]:
                raise VoiceError("unavailable", "Audio dependencies unavailable")
            from . import voice_io
            if op == "devices":
                return voice_io.devices()
        path = local_wav(args["wav"]) if "wav" in args else None
        if op in ("transcribe", "listen"):
            if not status["asr"]:
                raise VoiceError("unavailable", "Local recognition unavailable")
            if op == "listen":
                require(type(args["maxMs"]) is int and 500 <= args["maxMs"] <= MAX_SECONDS * 1000)
                if not self.lock:
                    raise VoiceError("unavailable", "Shared listener lock required")
                # A broken local ASR installation must fail before capture.
                self.load_asr()
                check_time(deadline)
                pcm, offset = voice_io.listen(key, self.lock, args["inputId"], args["maxMs"],
                                             deadline, self.threshold, self.pause_ms)
            else:
                pcm, offset = read_pcm(path), 0
            return self.recognize(key, pcm, offset, deadline)

        text = args["text"]
        require(isinstance(text, str) and 1 <= len(text) <= 500 and text.strip() and text.isprintable())
        if not status["tts"]:
            raise VoiceError("unavailable", "Local synthesis unavailable")
        require(args["voice"] in status["voices"], "Unknown voice")
        if op == "speak" and not self.lock:
            raise VoiceError("unavailable", "Shared listener lock required")
        pcm = self.render(text, deadline)
        check_time(deadline)
        result = {"audioMs": (len(pcm) * 1000 + RATE - 1) // RATE, "sampleRate": RATE}
        if op == "synthesize":
            write_pcm(path, pcm)
            return {**result, "wav": args["wav"]}
        voice_io.play(key, args["outputId"], pcm, self.lock, deadline)
        return {**result, "played": True, "outputId": args["outputId"]}
