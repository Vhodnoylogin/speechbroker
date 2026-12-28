"""Measure Russian dialogue and recorded speech with one local worker, without devices."""
import argparse
from collections import Counter, defaultdict
from math import ceil
import os
from pathlib import Path
from statistics import median
import sys
import time

TESTS = Path(__file__).resolve().parent
sys.path[:0] = [str(TESTS.parent), str(TESTS)]
from audiolab.files import read_wav
from audiolab.voice import Voice, VoiceError
from check_voice_offline import LAB, check, labeled_takes, measure, references
from dialogue_examples import DIALOGUE, negations


def signals(worker):
    labels = labeled_takes()
    for path, source, text in references(LAB / "takes"):
        category = "cut" if labels.get(path) is False else "silence" if not text else source
        yield category, read_wav(path), text
    for text in DIALOGUE:
        yield "dialogue", worker.render(text, time.monotonic() + 60), text


def decode(worker, width, key, pcm):
    settings = worker.recognizer.settings
    original = settings["beamSize"]
    try:
        settings["beamSize"] = width
        answer = worker.recognize(key, pcm, 0, time.monotonic() + 120)
        check(answer["final"] is True, "Expected one final result")
        return "final", answer["text"]
    except VoiceError as error:
        return error.code, ""
    finally:
        settings["beamSize"] = original


def compare(worker, widths):
    totals = {width: defaultdict(Counter) for width in widths}
    timings = {width: [] for width in widths}
    controls = {"cut": "incomplete", "silence": "no_speech"}
    for index, (kind, pcm, reference) in enumerate(signals(worker)):
        # Rotate the decoding order. Use the same model and samples for
        # every width. Synthesis and file reads stay outside the timer.
        first = index % len(widths)
        errors = {}
        for width in widths[first:] + widths[:first]:
            stats = totals[width][kind]
            start = time.perf_counter()
            status, text = decode(worker, width, f"sample-{index}-{width}", pcm)
            elapsed = (time.perf_counter() - start) * 1000
            if kind in controls:
                check(status == controls[kind], f"Unexpected {kind} result at width {width}")
                stats["rejected"] += 1
                continue
            check(status in ("final", "incomplete", "no_speech"), f"Recognition failed with {status}")
            timings[width].append(elapsed)
            errors[width] = measure(stats, reference, text)
            stats["negations"] += int(negations(reference) != negations(text))
        if kind in controls:
            continue
        for width in widths[1:]:
            stats = totals[width][kind]
            stats["better"] += int(errors[width] < errors[widths[0]])
            stats["worse"] += int(errors[width] > errors[widths[0]])
    return totals, timings


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, default=LAB / "audio.json")
    parser.add_argument("--compare-beams", action="store_true",
                        help="Also measure beam widths 1 and 5 against the worker default")
    args = parser.parse_args()
    os.environ["HF_HUB_OFFLINE"] = "1"
    worker = Voice(args.config.resolve())
    ready = worker.warmup(worker.status(), time.monotonic() + 120)
    check(ready["asr"] and ready["tts"], "Both local models are required")
    baseline = worker.recognizer.settings["beamSize"]
    widths = list(dict.fromkeys([baseline, 1, 5])) if args.compare_beams else [baseline]
    totals, timings = compare(worker, widths)
    print(f"{ready['model']} on {ready['device']}, default beam width {baseline}")
    for width, counts in totals.items():
        delays = sorted(timings[width])
        print(f"Beam {width}, p50 {median(delays):.0f} ms, p90 {delays[ceil(.9 * len(delays)) - 1]:.0f} ms, "
              f"rejected {counts['cut']['rejected']} cuts and {counts['silence']['rejected']} silent")
        for name in ("recorded", "synthetic", "dialogue"):
            row = counts[name]
            change = (f", {row['better']} better, {row['worse']} worse" if width != baseline else "")
            print(f"  {name} {row['exact']}/{row['total']} exact, {row['finals']} finals, "
                  f"{row['errors']}/{row['words']} edits, {row['negations']} negation differences{change}")


if __name__ == "__main__":
    main()
