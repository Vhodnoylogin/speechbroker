"""Real local model and protocol checks. No network or device operations."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import wave

LAB = Path(__file__).resolve().parents[1]
PHRASE = "Проверка связи."


def check(condition, message):
    if not condition:
        raise RuntimeError(message)


def labeled_takes():
    labels = json.loads((LAB / "calibration.json").read_text(encoding="utf-8"))["completeness"]
    selected = {}
    for name in ("finished", "unfinished"):
        suffix = labels["endSuffix" if name == "finished" else "openSuffix"]
        paths = {LAB / "takes" / (key + ".wav") for key in labels[name]}
        paths.update((LAB / "takes").glob("*" + suffix + ".wav"))
        for path in sorted(paths):
            check(path not in selected, "Ambiguous labels for " + path.stem)
            check(path.is_file() and path.stat().st_size > 256, "Materialize Git LFS take " + path.stem)
            selected[path] = name == "finished"
    return selected


def exercise(args, folder):
    jobs = []

    def request(op, **fields):
        i = len(jobs)
        jobs.append(dict(version=1, id=str(i), op=op, timeoutMs=120000, args=fields))
        return i

    warm = request("warmup")
    paths = [folder / (name + ".wav") for name in ("реплика", "повтор")]
    synth = [request("synthesize", text=PHRASE, voice=args.voice, wav=str(p)) for p in paths]
    heard = request("transcribe", wav=str(paths[0]))
    silence = folder / "silence.wav"
    with wave.open(str(silence), "wb") as target:
        target.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
        target.writeframes(bytes(32000))
    quiet = request("transcribe", wav=str(silence))
    takes = labeled_takes() if args.takes else {}
    cases = {request("transcribe", wav=str(p)): (p.stem, finished) for p, finished in takes.items()}
    wire = "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in jobs).encode("utf-8")
    result = subprocess.run([sys.executable, "-IB", "-X", "utf8", str(LAB / "voice_worker.py"),
                             "--config", str(args.config.resolve())], cwd=folder, input=wire,
                            stdout=subprocess.PIPE, timeout=180 + 20 * len(takes), check=True)
    rows = [json.loads(raw) for raw in result.stdout.splitlines()]
    check(len(rows) == len(jobs), "Unexpected number of protocol lines")
    for i, row in enumerate(rows):
        check(row["version"] == 1 and row["id"] == str(i), f"Lost correlation on request {i}")

    def success(i):
        check(rows[i]["ok"] is True, f"{jobs[i]['op']} {i} failed: {rows[i].get('error')}")
        return rows[i]["result"]

    def failure(i, code):
        check(rows[i]["ok"] is False and rows[i]["error"]["code"] == code and "result" not in rows[i],
              f"Request {i} should have failed with {code}")

    def utterance(i):
        text = success(i)
        segments = text["segments"]
        check(text["final"] is True and text["utteranceId"] == str(i)
              and text["text"] == " ".join(s["text"] for s in segments)
              and text["startMs"] == segments[0]["startMs"] and text["endMs"] == segments[-1]["endMs"],
              f"Inconsistent utterance {i}")
        previous = 0
        for s in segments:
            check(previous <= s["startMs"] < s["endMs"] <= text["audioMs"], f"Invalid timing {i}")
            previous = s["endMs"]
        return text

    ready = success(warm)
    check(ready["tts"] and ready["asr"], "Model initialization failed")
    for i, path in zip(synth, paths):
        meta = success(i)
        with wave.open(str(path)) as sound:
            check(sound.getparams()[:3] == (1, 2, 16000)
                  and meta["audioMs"] == (sound.getnframes() + 15) // 16, "Unexpected audio format")
    check(paths[0].read_bytes() == paths[1].read_bytes(), "Non-repeatable synthesis")
    answer = utterance(heard)
    check(answer["text"].casefold().strip(".?! ") == PHRASE.casefold().strip(".?! ")
          and answer["audioMs"] == success(synth[0])["audioMs"], "Voice loop mismatch")
    failure(quiet, "no_speech")
    for i, (name, complete) in cases.items():
        try:
            if complete:
                utterance(i)
            else:
                failure(i, "incomplete")
        except RuntimeError as error:
            raise RuntimeError(f"{name}: {error}") from error
    print(f"PASS {ready['model']} on {ready['device']}, warmup {ready['elapsedMs']} ms, "
          f"voice loop {answer['audioMs']} ms, silence refused, "
          f"{sum(takes.values())} finished, {len(takes) - sum(takes.values())} cut, "
          f"WAV SHA256 {hashlib.sha256(paths[0].read_bytes()).hexdigest()}")


def loopback(args, folder):
    """Real synthesis and ASR through the endpoint code, entirely in memory."""
    from importlib.machinery import ModuleSpec
    from unittest.mock import Mock, patch
    import numpy as np

    # Substitute the entire PortAudio binding before loading any audio code.
    # Even device enumeration must stay synthetic.
    check("sounddevice" not in sys.modules, "Use an isolated interpreter for loopback")
    fake = Mock(__spec__=ModuleSpec("sounddevice", None))
    fake.query_hostapis.return_value = [{"name": "Windows WASAPI"}]
    lock = folder / "listen.lock"

    def probe(held):
        check(lock.exists() == held, "Listener lock lifetime mismatch")
        if args.lease_probe:
            result = subprocess.run([args.lease_probe, "--probe-lease"], timeout=5)
            check(result.returncode == (3 if held else 0), "Native audio lease mismatch")

    sys.path.insert(0, str(LAB))
    with patch.dict(sys.modules, sounddevice=fake), patch.dict(os.environ, HF_HUB_OFFLINE="1"):
        from audiolab.voice import Voice

        worker = Voice(args.config.resolve(), lock)
        for rate in (44100, 48000):
            fake.reset_mock()
            fake.query_devices.return_value = [dict(name="Memory", hostapi=0, default_samplerate=rate,
                                                    max_input_channels=1, max_output_channels=2)]
            output = fake.OutputStream.return_value
            source = fake.InputStream.return_value
            output.write.return_value = False
            output.start.side_effect = source.start.side_effect = lambda: probe(True)

            def job(op, **fields):
                return worker.perform(f"{op}-{rate}", op, fields, time.monotonic() + 90)

            probe(False)
            endpoints = job("devices")
            played = job("speak", text=PHRASE, voice=args.voice, outputId=endpoints["outputs"][0]["id"])
            output.write.assert_called_once()
            output.close.assert_called_once()
            probe(False)
            samples = output.write.call_args.args[0]
            check(played["played"] and samples.shape[1] == 2
                  and np.array_equal(samples[:, 0], samples[:, 1]), "Stereo playback mismatch")
            # One short click, one second of lead-in and enough trailing silence
            # for the longest configurable closing pause.
            pcm = np.pad(samples[:, 0], (rate, 6 * rate))
            frames = rate // 50
            pcm[:frames] = 0.05
            source.read.side_effect = ((pcm[i:i + frames, None], False) for i in range(0, len(pcm), frames))
            heard = job("listen", inputId=endpoints["inputs"][0]["id"], maxMs=10000)
            source.close.assert_called_once()
            probe(False)
            check(heard["final"] and heard["text"].casefold().strip(".?! ") == PHRASE.casefold().strip(".?! ")
                  and 500 < heard["startMs"] < heard["endMs"] <= heard["audioMs"]
                  and heard["audioMs"] == source.read.call_count * 20, "Loopback timing or text mismatch")
            print(f"PASS simulated {rate} Hz, {heard['audioMs']} ms captured, "
                  f"native lease {'checked' if args.lease_probe else 'skipped'}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, default=LAB / "audio.json")
    parser.add_argument("--voice", default="ru_RU-irina-medium")
    parser.add_argument("--takes", action="store_true", help="Also check the labeled Audiolab WAVs")
    parser.add_argument("--loopback", action="store_true", help="Also simulate live endpoints in memory")
    parser.add_argument("--lease-probe", type=Path, help="Voice Adapter voice-capture-control.exe (implies --loopback)")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as temp:
        exercise(args, Path(temp))
        if args.loopback or args.lease_probe:
            loopback(args, Path(temp))


if __name__ == "__main__":
    main()
