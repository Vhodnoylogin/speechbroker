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
from dialogue_examples import (CHECK_CONTROLS, CHECK_PAIRS, DIALOGUE, NEGATION_CONTROLS,
                               NEGATION_PAIRS, marker_positions, negations)


def contrasts(worker, pairs=NEGATION_PAIRS, controls=NEGATION_CONTROLS):
    import numpy as np

    def synth(text):
        # Exercise the same quantization as the v1 WAV handoff in memory.
        pcm = worker.render(text, time.monotonic() + 60)
        return (np.clip(pcm, -1, 1) * 32767).astype("<i2").astype(np.float32) / 32768

    for positive, negative in pairs:
        yield "affirmative", synth(positive), positive
        yield "negative", synth(negative), negative
    for text in controls:
        yield "controls", synth(text), text


def signals(worker, include_pairs=False, *, validation=False):
    if validation:
        yield from contrasts(worker, CHECK_PAIRS, CHECK_CONTROLS)
        return
    labels = labeled_takes()
    for path, source, text in references(LAB / "takes"):
        category = "cut" if labels.get(path) is False else "silence" if not text else source
        yield category, read_wav(path), text
    for text in DIALOGUE:
        yield "dialogue", worker.render(text, time.monotonic() + 60), text
    if include_pairs:
        yield from contrasts(worker)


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


# Only the two declared members of a minimal pair define an exact reversal.
# Losing a marker and also getting the verb wrong is a different failure.
OPPOSITES = {a: b for pair in NEGATION_PAIRS + CHECK_PAIRS for a, b in (pair, pair[::-1])}


def measure_words(stats, reference, text, *, kind=None):
    """Count edits on every example and marker losses only in nonempty transcripts."""
    from audiolab.calibrate import words

    # A decoder can reply with just a full stop. Keep the deletion cost,
    # but do not classify this as a spoken command with a missing marker.
    tokens = words(text)
    if text and not tokens:
        stats["wordless"] += 1
        text = ""
    errors = measure(stats, reference, text)
    before, after = marker_positions(reference), marker_positions(text)
    expected, heard = [w for _, w in before], [w for _, w in after]
    stats["negations"] += int(expected != heard)
    stats["shifted"] += int(expected == heard and before != after)
    if text:
        if kind in ("affirmative", "negative") and reference in OPPOSITES:
            stats["opposite"] += int(tokens == words(OPPOSITES[reference]))
        stats["lost"] += sum((Counter(expected) - Counter(heard)).values())
        stats["added"] += sum((Counter(heard) - Counter(expected)).values())
    return errors


def compare(worker, widths, *, include_pairs=False, validation=False):
    totals = {width: defaultdict(Counter) for width in widths}
    timings = {width: [] for width in widths}
    controls = {"cut": "incomplete", "silence": "no_speech"}
    for index, (kind, pcm, reference) in enumerate(signals(worker, include_pairs, validation=validation)):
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
            errors[width] = measure_words(stats, reference, text, kind=kind)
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
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--negation-pairs", action="store_true",
                       help="Add paired commands and similar-sounding Russian controls")
    group.add_argument("--validation", action="store_true",
                       help="Use only the separate 24 pairs and 12 controls")
    args = parser.parse_args()
    os.environ["HF_HUB_OFFLINE"] = "1"
    worker = Voice(args.config.resolve())
    ready = worker.warmup(worker.status(), time.monotonic() + 120)
    check(ready["asr"] and ready["tts"], "Both local models are required")
    baseline = worker.recognizer.settings["beamSize"]
    widths = list(dict.fromkeys([baseline, 1, 5])) if args.compare_beams else [baseline]
    totals, timings = compare(worker, widths, include_pairs=args.negation_pairs, validation=args.validation)
    print(f"{ready['model']} on {ready['device']}, default beam width {baseline}")
    for width, counts in totals.items():
        delays = sorted(timings[width])
        summary = f"Beam {width}, p50 {median(delays):.0f} ms, p90 {delays[ceil(.9 * len(delays)) - 1]:.0f} ms"
        if not args.validation:
            summary += f", rejected {counts['cut']['rejected']} cuts and {counts['silence']['rejected']} silent"
        print(summary)
        for name in ("recorded", "synthetic", "dialogue", "affirmative", "negative", "controls"):
            if name not in counts:
                continue
            row = counts[name]
            change = (f", {row['better']} better, {row['worse']} worse" if width != baseline else "")
            if row["wordless"]:
                change += f", {row['wordless']} without words"
            if name in ("affirmative", "negative"):
                change += f", {row['opposite']} exact opposite"
            print(f"  {name} {row['exact']}/{row['total']} exact, {row['finals']} finals, "
                  f"{row['errors']}/{row['words']} edits, {row['negations']} negation differences, "
                  f"{row['shifted']} with shifted positions, "
                  f"{row['lost']} missing and {row['added']} extra markers in finals{change}")


if __name__ == "__main__":
    main()
