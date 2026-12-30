"""Check the offline bridge on unedited Whisper readings of Russian command pairs."""
import argparse
from collections import Counter
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from check_bridge_pairs import run_host
from compare_native import DEMO, LAB, check, corpus_readings, input_readings, vocabulary_frame, wire
from audiolab.calibrate import words
from dialogue_examples import CHECK_PAIRS, NEGATION_PAIRS, marker_positions


def commands(pair):
    return tuple(text.lower().rstrip(".!?") for text in pair)


# Use the same spelling in the subscriber and in the sorted model hints.
RECORDED = next(pair for pair in NEGATION_PAIRS if pair[1] == "Дверьми не хлопай.")
PAIR = commands(RECORDED)


def verify_readings(host, readings):
    positive, negative = PAIR
    check([kind for kind, *_ in readings] == ["raw", "lead", "end", "both"],
          "Expected the four distinct input windows")
    expected = [(positive, positive), (negative, negative)]
    kept = 0
    for kind, reference, text, _ in readings:
        check(words(reference) == words(negative) and words(text), f"{kind}: missing reference or words")
        # None of the four windows contains the affirmative. Even a losing
        # positive bid is a failure. Never fix the child's words in transit.
        marker = marker_positions(text) == marker_positions(negative)
        expected.append((text, negative if marker else None))
        kept += int(marker)
    run_host(host, [positive, negative], expected)
    check(kept, "The model lost the marker on every input")
    return kept


def verify_pairs(host, pairs, readings):
    check(len(readings) == 2 * len(pairs), "Expected both sides of each pair")
    stats = Counter()
    for i, pair in enumerate(pairs):
        declared = commands(pair)
        expected = []
        for j, kind in enumerate(("affirmative", "negative")):
            label, reference, text, _ = readings[2 * i + j]
            check(label == kind and reference == pair[j], "Unexpected pair order or reference")
            check(text.strip(), "Empty transcript cannot exercise the bridge")
            intact = bool(words(text)) and marker_positions(text) == marker_positions(reference)
            expected.append((text, declared[j] if intact else None))
            stats["exact"] += int(words(text) == words(reference))
        # One vocabulary for both sides. A marker error must produce
        # no bid, including when the recognizer returns a bare period.
        run_host(host, declared, expected)
        for label, (_, match) in zip(("affirmative", "negative"), expected):
            stats[label if match else "abstained"] += 1
    check(stats["affirmative"] and stats["negative"], "Expected awards for both polarities")
    return stats


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("host", type=Path)
    parser.add_argument("--child", type=Path, required=True)
    parser.add_argument("--library", type=Path, required=True)
    parser.add_argument("--weights", type=Path, required=True)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--hints", choices=("demo", "pair"), default="demo")
    mode.add_argument("--synthesized", choices=("main", "validation"),
                      help="Use both sides of every pair as equal hints for both readings")
    parser.add_argument("--config", type=Path, default=LAB / "audio.json", help="Piper configuration")
    args = parser.parse_args()
    files = dict(exe=args.child.resolve(strict=True), library=args.library.resolve(strict=True),
                 weights=args.weights.resolve(strict=True))
    model = wire.profile_for(args.weights, default=None)
    if not model:
        parser.error("Use the whisper-ru-small or whisper-ru-turbo weight directory")
    with wire.owned(wire.start_child(files, model_id=model, threads=0)) as child:
        logs = []
        hello = wire.checked_hello(child, logs, model)
        if args.synthesized:
            from audiolab.voice import Voice

            validation = args.synthesized == "validation"
            voice = Voice(args.config.resolve())
            readings = list(corpus_readings(voice, child, logs, hello["maxSamples"], validation,
                                            pair_vocabulary=True))
        else:
            hints = DEMO if args.hints == "demo" else sorted(PAIR)
            wire.exchange(child, None, logs, vocabulary_frame(hints))
            readings = list(input_readings(child, logs, hello["maxSamples"]))
        wire.exchange(child, None, logs, wire.frame(wire.BYE))
        check(wire.ended(child, 20) == 0, "Child did not exit cleanly")
    if args.synthesized:
        pairs = CHECK_PAIRS if validation else NEGATION_PAIRS
        print(f"{model}, {len(readings)} readings, checking bids for {len(pairs)} pairs", flush=True)
        stats = verify_pairs(args.host, pairs, readings)
        print(f"PASS {model} {args.synthesized}, {stats['exact']} exact transcripts, "
              f"{stats['affirmative']} affirmative and {stats['negative']} negative awards, "
              f"{stats['abstained']} without bids, no opposite bids")
        return
    kept = verify_readings(args.host, readings)
    print(f"PASS {model}, hints={args.hints}, {kept} negative awards, "
          f"{len(readings) - kept} without bids, no opposite bids, both text controls accepted")


if __name__ == "__main__":
    main()
