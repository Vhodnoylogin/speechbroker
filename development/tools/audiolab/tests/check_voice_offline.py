"""Real local model and protocol checks. No network or device operations."""
import argparse
from collections import Counter
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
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


def references(root):
    """Read ground truth without assuming how the test will deliver the audio."""
    from audiolab.files import SOURCE_LIVE, SOURCE_SYNTH

    sources = {SOURCE_LIVE: "recorded", SOURCE_SYNTH: "synthetic"}
    for path in sorted(root.glob("*.wav")):
        check(path.stat().st_size > 256, "Materialize Git LFS take " + path.stem)
        reference = path.with_suffix(".txt").read_text(encoding="utf-8-sig").strip()
        source = path.with_suffix(".src").read_text(encoding="utf-8-sig").strip()
        check(source in sources, "Unknown source for " + path.stem)
        yield path, sources[source], reference


def prepare_corpus(root, folder):
    """Keep the v1 wire format strict. Convert only the test inputs that need it."""
    from audiolab.files import RATE, read_wav
    from audiolab.voice import write_pcm

    samples = {}
    for path, source, reference in references(root):
        with wave.open(str(path), "rb") as wav:
            check(wav.getsampwidth() == 2, "Expected PCM16 in " + path.stem)
            convert = wav.getframerate() != RATE or wav.getnchannels() != 1
        prepared = path
        if convert:
            prepared = folder / f"take-{len(samples)}.wav"
            write_pcm(prepared, read_wav(path))
        samples[path] = prepared, source, reference
    check(samples, "Empty corpus")
    return samples


def measure(stats, reference, text):
    """Missing finals count as deletions. Never print or store the transcript."""
    from audiolab.calibrate import wer, words

    count = len(words(reference))
    check(count > 0, "Speech reference has no words")
    errors = round(count * wer(reference, text))
    stats.update(total=1, finals=int(bool(text)), exact=int(errors == 0), words=count, errors=errors)
    return errors


def padded_takes(folder, samples, takes):
    """Add silent and near-silent tails without changing the source WAV."""
    import numpy as np
    from audiolab.voice import cut_at_end

    with wave.open(str(LAB / "takes/silence.wav"), "rb") as source:
        check(source.getparams()[:3] == (1, 2, 16000), "Expected mono PCM16 silence at 16 kHz")
        room = source.readframes(6400)
    check(len(room) == 12800 and np.abs(np.frombuffer(room, dtype="<i2").astype(int)).max() == 2,
          "Expected 400 ms of room tone peaking at two PCM16 steps")
    rng = np.random.default_rng(833)
    for index, (path, finished) in enumerate(takes.items()):
        with wave.open(str(samples[path][0]), "rb") as source:
            check(source.getparams()[:3] == (1, 2, 16000), "Expected mono PCM16 at 16 kHz")
            pcm = source.readframes(source.getnframes())
            check(len(pcm) == 2 * source.getnframes(), "Truncated fixture " + path.stem)
        # Test the acoustic boundary at each sample in one 10 ms block.
        # The full worker below supplies independent decoder timestamps.
        signal = np.frombuffer(pcm, dtype="<i2").astype("float32") / 32768
        for peak in (0, 1, 2):
            tail = np.tile(np.array([-peak, peak], dtype="float32"), 80) / 32768
            padded = np.concatenate((signal, tail))
            for count in range(1, 161):
                cut = cut_at_end(padded[:len(signal) + count], (count + 15) // 16)
                check(cut != finished, f"Wrong boundary for {path.stem}, peak {peak}, {count} samples")
        dither = rng.integers(-1, 2, 6400).astype("<i2").tobytes()
        for kind, tail in (("zero", bytes(12800)), ("pause", bytes(51200)),
                           ("dither", dither), ("room", room)):
            variant = folder / f"pad-{index}-{kind}.wav"
            with wave.open(str(variant), "wb") as target:
                target.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
                target.writeframes(pcm + tail)
            yield variant, f"{path.stem}/{kind}", finished, (len(pcm) + len(tail) + 31) // 32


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
    takes = labeled_takes() if args.takes or args.corpus or args.padded else {}
    samples = (prepare_corpus(LAB / "takes", folder) if args.corpus
               else {p: (p, None, None) for p in takes})
    check(takes.keys() <= samples.keys(), "Missing labeled takes")
    rejected = [request("transcribe", wav=str(p)) for p, (wav, _, _) in samples.items() if p != wav]
    cases = {request("transcribe", wav=str(wav)): (p, source, reference)
             for p, (wav, source, reference) in samples.items()}
    padded = {}
    if args.padded:
        for wav, name, finished, duration in padded_takes(folder, samples, takes):
            padded[request("transcribe", wav=str(wav))] = name, finished, duration
    wire = "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in jobs).encode("utf-8")
    result = subprocess.run([sys.executable, "-IB", "-X", "utf8", str(LAB / "voice_worker.py"),
                             "--config", str(args.config.resolve())], cwd=folder, input=wire,
                            stdout=subprocess.PIPE, timeout=180 + 20 * (len(samples) + len(padded)), check=True)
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
    for i in rejected:
        failure(i, "invalid_request")
    for i, (name, finished, duration) in padded.items():
        try:
            if finished:
                check(utterance(i)["audioMs"] == duration, "Lost padded duration")
            else:
                failure(i, "incomplete")
        except RuntimeError as error:
            raise RuntimeError(f"Padded {name} ({duration} ms): {error}") from error
    if padded:
        finished_count = sum(finished for _, finished, _ in padded.values())
        print(f"PASS {3 * 160 * len(takes)} acoustic boundaries and quiet tails through v1, "
              f"{finished_count} finished, {len(padded) - finished_count} cut")
    totals = {}
    silence_count = 0
    for i, (path, source, reference) in cases.items():
        try:
            complete = takes.get(path)
            if complete is False:
                failure(i, "incomplete")
                continue
            if reference == "":
                check(complete is None, "Conflicting silence and speech labels")
                failure(i, "no_speech")
                silence_count += 1
                continue
            if complete or rows[i]["ok"]:
                text = utterance(i)["text"]
            else:
                code = rows[i]["error"]["code"]
                check(code in ("incomplete", "no_speech"), f"Unexpected refusal: {code}")
                failure(i, code)
                text = ""
            if args.corpus:
                measure(totals.setdefault(source, Counter()), reference, text)
        except RuntimeError as error:
            raise RuntimeError(f"{path.stem}: {error}") from error
    if args.corpus:
        print(f"Corpus: {len(cases)} takes, {len(rejected)} converted, {silence_count} silent")
        for source, stats in sorted(totals.items()):
            print(f"{source}: {stats['exact']}/{stats['total']} exact, {stats['finals']} finals, "
                  f"WER {stats['errors']}/{stats['words']} = {stats['errors'] / stats['words']:.1%}")
    print(f"PASS {ready['model']} on {ready['device']}, warmup {ready['elapsedMs']} ms, "
          f"voice loop {answer['audioMs']} ms, silence refused, "
          f"{sum(takes.values())} finished, {len(takes) - sum(takes.values())} cut, "
          f"WAV SHA256 {hashlib.sha256(paths[0].read_bytes()).hexdigest()}")


def native_owner(executable, worker, fake, voice):
    """Hold the real native lease while the worker attempts both live operations."""
    from unittest.mock import patch
    from audiolab.voice import VoiceError

    with subprocess.Popen([executable, "--hold-lease"], stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE) as owner:
        timer = threading.Timer(15, owner.kill)
        timer.start()
        try:
            check(owner.stdout.readline().strip() == b"ready", "Native audio reservation unavailable")
            with patch.object(worker, "load_asr") as load, patch.object(worker, "render") as render:
                for op, fields in (("listen", dict(inputId="mic", maxMs=1000)),
                                     ("speak", dict(outputId="out", voice=voice, text=PHRASE)),
                                     ("speakListen", dict(outputId="out", voice=voice, text=PHRASE,
                                                          inputId="mic", maxMs=1000, echoGuardMs=250))):
                    try:
                        worker.perform("reserved-" + op, op, fields, time.monotonic() + 5)
                    except VoiceError as error:
                        check(error.code == "busy", f"Unexpected {op} failure while native audio is busy")
                    else:
                        raise RuntimeError(f"{op} accepted while native audio is busy")
                load.assert_not_called()
                render.assert_not_called()
                fake.query_devices.assert_not_called()
                fake.InputStream.assert_not_called()
                fake.OutputStream.assert_not_called()
            check(not worker.lock.exists(), "Competing worker left an audio lock")
            owner.stdin.close()
            check(owner.wait(timeout=5) == 0, "Native audio reservation failed to close")
        finally:
            if owner.poll() is None:
                owner.kill()
            timer.cancel()
            timer.join()
    print("PASS native owner rejects worker capture and playback before model or device access")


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
        from audiolab.files import read_wav
        from audiolab.playback import Player
        from audiolab.voice import Voice
        include_recording = args.takes or args.corpus or args.padded
        if include_recording:
            sys.path.insert(0, str(Path(__file__).resolve().parent))
            from check_dialogue import negation_edits

            path = LAB / "takes/inside-word.wav"
            original = read_wav(path)
            reference = path.with_suffix(".txt").read_text(encoding="utf-8-sig").strip()
        worker = Voice(args.config.resolve(), lock)
        if args.lease_probe:
            native_owner(args.lease_probe, worker, fake, args.voice)
        for rate in (11025, 16000, 44100, 48000):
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
            def capture(signal, name):
                # One short click, one second of lead-in and enough trailing
                # silence for the longest configurable closing pause.
                pcm = np.pad(signal, (rate, 6 * rate))
                pcm[:rate // 50] = 0.05
                position = 0

                def read(count):
                    nonlocal position
                    start = position
                    position += count
                    return pcm[start:position, None], False

                source.reset_mock()
                source.read.side_effect = read
                heard = worker.perform(f"listen-{name}-{rate}", "listen",
                                       dict(inputId=endpoints["inputs"][0]["id"], maxMs=10000),
                                       time.monotonic() + 90)
                source.close.assert_called_once()
                probe(False)
                check(heard["final"] and 500 < heard["startMs"] < heard["endMs"] <= heard["audioMs"]
                      and abs(1000 * position - rate * heard["audioMs"]) <= 500
                      and heard["audioMs"] == source.read.call_count * 20, "Loopback timing mismatch")
                return heard

            heard = capture(samples[:, 0], "radio")
            check(heard["text"].casefold().strip(".?! ") == PHRASE.casefold().strip(".?! "),
                  "Loopback text mismatch")
            detail = ""
            if include_recording:
                recorded = capture(Player._resample(original, rate), "recorded")
                edits = negation_edits(reference, recorded["text"])
                detail = f"recorded marker retained, word edits={edits}, "
            print(f"PASS simulated {rate} Hz, {heard['audioMs']} ms captured, {detail}"
                  f"native lease {'checked' if args.lease_probe else 'skipped'}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, default=LAB / "audio.json")
    parser.add_argument("--voice", default="ru_RU-irina-medium")
    parser.add_argument("--takes", action="store_true", help="Also check the labeled Audiolab WAVs")
    parser.add_argument("--corpus", action="store_true", help="Measure all Audiolab takes (includes --takes)")
    parser.add_argument("--padded", action="store_true", help="Repeat labeled WAVs with silence, dither and room tone")
    parser.add_argument("--loopback", action="store_true", help="Also simulate live endpoints in memory")
    parser.add_argument("--lease-probe", type=Path, help="Voice Adapter voice-capture-control.exe (implies --loopback)")
    args = parser.parse_args()
    if args.corpus or args.padded:
        sys.path.insert(0, str(LAB))
    with tempfile.TemporaryDirectory() as temp:
        exercise(args, Path(temp))
        if args.loopback or args.lease_probe:
            loopback(args, Path(temp))


if __name__ == "__main__":
    main()
