"""Feed four real Whisper readings of one recorded prohibition to the offline bridge."""
import argparse
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from check_bridge_pairs import run_host
from compare_native import DEMO, check, input_readings, vocabulary_frame, wire
from audiolab.calibrate import words
from dialogue_examples import NEGATION_PAIRS, marker_positions

# Use the same spelling in the subscriber and in the sorted model hints.
RECORDED = next(pair for pair in NEGATION_PAIRS if pair[1] == "Дверьми не хлопай.")
PAIR = tuple(text.lower().rstrip(".!?") for text in RECORDED)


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


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("host", type=Path)
    parser.add_argument("--child", type=Path, required=True)
    parser.add_argument("--library", type=Path, required=True)
    parser.add_argument("--weights", type=Path, required=True)
    parser.add_argument("--hints", choices=("demo", "pair"), default="demo")
    args = parser.parse_args()
    files = dict(exe=args.child.resolve(strict=True), library=args.library.resolve(strict=True),
                 weights=args.weights.resolve(strict=True))
    model = wire.profile_for(args.weights, default=None)
    if not model:
        parser.error("Use the whisper-ru-small or whisper-ru-turbo weight directory")
    hints = DEMO if args.hints == "demo" else sorted(PAIR)
    with wire.owned(wire.start_child(files, model_id=model, threads=0)) as child:
        logs = []
        hello = wire.checked_hello(child, logs, model)
        wire.exchange(child, None, logs, vocabulary_frame(hints))
        readings = list(input_readings(child, logs, hello["maxSamples"]))
        wire.exchange(child, None, logs, wire.frame(wire.BYE))
        check(wire.ended(child, 20) == 0, "Child did not exit cleanly")
    kept = verify_readings(args.host, readings)
    print(f"PASS {model}, hints={args.hints}, {kept} negative awards, "
          f"{len(readings) - kept} without bids, no opposite bids, both text controls accepted")


if __name__ == "__main__":
    main()
