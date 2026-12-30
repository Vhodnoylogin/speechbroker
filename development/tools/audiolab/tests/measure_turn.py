"""Measure a local speakListen turn in memory, without opening audio devices."""
import argparse
import json
from pathlib import Path
from statistics import median
import sys
import tempfile
import time

LAB = Path(__file__).resolve().parents[1]
REPLIES = ("Я готов.", "Я не готова.", "Не снимай.", "Снять не надо.", "Сделай скриншот.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, required=True)
    args = parser.parse_args()
    if not sys.flags.isolated or "sounddevice" in sys.modules:
        parser.error("Use python -I in a fresh process")
    sys.path[:0] = [str(LAB), str(LAB / "tests")]
    from loopback.voice_worker import MemoryAudio, Stream, RATE

    marks = {}

    class TimedStream(Stream):
        def start(self):
            if self.capture:
                marks["guardEnd"] = time.perf_counter()
            return super().start()

        def close(self, *, ignore_errors):
            super().close(ignore_errors=ignore_errors)
            marks["closed" if self.capture else "drained"] = time.perf_counter()
            if self.capture:
                marks["samples"] = self.position

    class Driver(MemoryAudio):
        def InputStream(self, **kwargs):
            return TimedStream(self, True, **kwargs)

        def OutputStream(self, **kwargs):
            return TimedStream(self, False, **kwargs)

    audio = Driver()
    sys.modules["sounddevice"] = audio
    from audiolab.voice import Voice, write_pcm
    from dialogue_examples import marker_positions
    from audiolab.calibrate import words

    class TimedVoice(Voice):
        def render(self, *args, **kwargs):
            marks["synth"] = time.perf_counter()
            pcm = super().render(*args, **kwargs)
            marks["rendered"] = time.perf_counter()
            return pcm

        def recognize(self, *args, **kwargs):
            marks["asr"] = time.perf_counter()
            return super().recognize(*args, **kwargs)

    def ms(start, end):
        return round((marks[end] - marks[start]) * 1000, 1)

    with tempfile.TemporaryDirectory() as folder:
        lock = Path(folder) / "listen.lock"
        provider = TimedVoice(args.config.resolve(), lock)
        status = provider.status()
        if not (status["asr"] and status["tts"] and provider.device == "cpu"):
            parser.error("Use a complete local CPU profile")
        ports = provider.perform("ports", "devices", {}, time.monotonic() + 10)
        request = dict(text="Сейчас проверю сцену.", voice=status["voices"][0],
                       inputId=ports["inputs"][0]["id"], outputId=ports["outputs"][0]["id"],
                       echoGuardMs=250, maxMs=6000)
        start = time.perf_counter()
        provider.load_asr()
        load_ms = round((time.perf_counter() - start) * 1000)
        warm = provider.perform("prime", "warmup", {}, time.monotonic() + 120)
        if not (warm["asr"] and warm["tts"]):
            raise RuntimeError("Warmup failed")
        rows = []
        exact = 0
        for i, text in enumerate(REPLIES):
            wav = Path(folder) / f"{i}.wav"
            write_pcm(wav, provider.render(text, time.monotonic() + 60))
            audio.set_reply(str(wav))
            marks.clear()
            result = provider.perform(str(i), "speakListen", request, time.monotonic() + 90)
            marks["final"] = time.perf_counter()
            if (not result["playback"]["played"] or not result.get("utterance", {}).get("final")
                    or lock.exists() or audio.active is not None):
                raise RuntimeError(f"Incomplete or unclosed simulated turn {i}")
            heard = result["utterance"]["text"]
            if marker_positions(heard) != marker_positions(text):
                raise RuntimeError(f"Negation changed on simulated turn {i}")
            exact += int(words(heard) == words(text))
            rows.append(dict(renderMs=ms("synth", "rendered"), guardMs=ms("drained", "guardEnd"),
                             outputAudioMs=result["playback"]["audioMs"],
                             inputAudioMs=round(marks["samples"] * 1000 / RATE),
                             closeToAsrMs=ms("closed", "asr"), asrMs=ms("asr", "final"),
                             closeToFinalMs=ms("closed", "final")))
        print(json.dumps(dict(model=warm["model"], cpuThreads=warm.get("cpuThreads", provider.cpu_threads),
                              asrLoadMs=load_ms, warmupAfterLoadMs=warm["elapsedMs"],
                              pauseMs=provider.pause_ms, turns=len(rows), exact=exact,
                              median={k: median(row[k] for row in rows) for k in rows[0]})))


if __name__ == "__main__":
    main()
