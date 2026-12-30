"""Check the offline bridge on unedited Whisper readings of Russian command pairs."""
import argparse
from collections import Counter
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from check_bridge_pairs import run_host
from compare_native import (DEMO, LAB, aligned, check, contrasts, corpus_readings, exchange_audio,
                            input_readings, vocabulary_frame, wire)
from audiolab.calibrate import words
from dialogue_examples import CHECK_PAIRS, NEGATION_PAIRS, marker_positions


def commands(pair):
    return tuple(text.lower().rstrip(".!?") for text in pair)


# Use the same spelling in the subscriber and in the sorted model hints.
RECORDED = next(pair for pair in NEGATION_PAIRS if pair[1] == "Дверьми не хлопай.")
PAIR = commands(RECORDED)
FOLLOW = next(pair for pair in NEGATION_PAIRS if pair[0] == "Пока иди за мной.")
NOISE = ((10, 0), (1, 1), (10, 2), (2, 2), (3, 4), (0, 12), (4, 30), (20, 60), (15, 100), (14, 160))


def noisy_prefix(pcm, seed, peak):
    """Replace only exact leading zeros. Leave the entire utterance and clock alone."""
    import numpy as np

    signals = np.flatnonzero(pcm)
    check(len(signals) and signals[0] > 0, "Expected digital silence before speech")
    samples = np.array(pcm, dtype="<f4", order="C", copy=True)
    count = signals[0]
    samples[:count] = np.random.default_rng(seed).integers(-peak, peak + 1, count) / 32768
    return samples


def noise_readings(voice, child, logs, limit):
    rows, pairs = [], []
    for pair in (FOLLOW, RECORDED):
        hints = sorted(commands(pair))
        wire.exchange(child, None, logs, vocabulary_frame(hints))
        takes = [(kind, aligned(pcm), reference) for kind, pcm, reference in contrasts(voice, [pair], [])]
        for seed, peak in NOISE:
            pairs.append(pair)
            for kind, pcm, ref in takes:
                wave = noisy_prefix(pcm, seed, peak)
                check(len(wave) <= limit, "Noisy prefix test exceeds the model limit")
                key = len(rows) + 1
                text, ms = exchange_audio(child, logs, wave, key, key, 1, True)
                rows.append((kind, ref, text, ms))
    return pairs, rows


def full_vocabularies():
    """Keep 40 distinct hints active, with the same competitors for each side."""
    pairs = NEGATION_PAIRS + CHECK_PAIRS
    for start in range(0, len(pairs), 20):
        group = pairs[start:start + 20]
        # Fill the final list with earlier competitors without replaying them.
        active = group + pairs[:20 - len(group)]
        hints = sorted({phrase for pair in active for phrase in commands(pair)})
        check(len(hints) == 40, "Expected the default full vocabulary")
        yield group, hints


def full_readings(voice, child, logs, limit):
    import numpy as np

    key = 0
    for pairs, hints in full_vocabularies():
        wire.exchange(child, None, logs, vocabulary_frame(hints))
        rows = []
        for kind, pcm, ref in contrasts(voice, pairs, ()):
            wave = np.ascontiguousarray(aligned(pcm), dtype="<f4")
            check(0 < len(wave) <= limit, "Full vocabulary test outside the model limit")
            key += 1
            text, ms = exchange_audio(child, logs, wave, key, key, 1, True)
            rows.append((kind, ref, text, ms))
        yield pairs, hints, rows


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


def verify_pairs(host, pairs, readings, *, require_markers=False, vocabulary=None):
    check(len(readings) == 2 * len(pairs), "Expected both sides of each pair")
    stats = Counter()
    batch = []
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
        if vocabulary is None:
            run_host(host, declared, expected)
        else:
            batch.extend(expected)
        for label, (_, match) in zip(("affirmative", "negative"), expected):
            stats[label if match else "abstained"] += 1
    if vocabulary is not None:
        run_host(host, vocabulary, batch)
    check(stats["affirmative"] and stats["negative"], "Expected awards for both polarities")
    if require_markers:
        check(not stats["abstained"], f"Marker error in {stats['abstained']} readings with prefix noise")
    return stats


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("host", type=Path)
    parser.add_argument("--child", type=Path, required=True)
    parser.add_argument("--library", type=Path, required=True)
    parser.add_argument("--weights", type=Path, required=True)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--hints", choices=("demo", "pair"), default="demo")
    mode.add_argument("--synthesized", choices=("main", "validation", "full"),
                      help="Use each pair alone or run both sets with 40 simultaneous commands (full)")
    mode.add_argument("--prefix-noise", action="store_true",
                      help="Vary only pre-speech noise on two pairs with known confusions")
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
        if args.synthesized or args.prefix_noise:
            from audiolab.voice import Voice

            voice = Voice(args.config.resolve())
            if args.synthesized == "full":
                groups = list(full_readings(voice, child, logs, hello["maxSamples"]))
            elif args.prefix_noise:
                pairs, readings = noise_readings(voice, child, logs, hello["maxSamples"])
                groups = [(pairs, None, readings)]
            else:
                validation = args.synthesized == "validation"
                pairs = CHECK_PAIRS if validation else NEGATION_PAIRS
                readings = list(corpus_readings(voice, child, logs, hello["maxSamples"], validation,
                                                pair_vocabulary=True))
                groups = [(pairs, None, readings)]
        else:
            hints = DEMO if args.hints == "demo" else sorted(PAIR)
            wire.exchange(child, None, logs, vocabulary_frame(hints))
            readings = list(input_readings(child, logs, hello["maxSamples"]))
        wire.exchange(child, None, logs, wire.frame(wire.BYE))
        check(wire.ended(child, 20) == 0, "Child did not exit cleanly")
    if args.synthesized or args.prefix_noise:
        stats = Counter()
        for pairs, hints, readings in groups:
            print(f"{model}, {len(readings)} readings, checking bids for {len(pairs)} pairs", flush=True)
            stats.update(verify_pairs(args.host, pairs, readings, require_markers=args.prefix_noise,
                                      vocabulary=hints))
        print(f"PASS {model} {args.synthesized or 'prefix noise'}, {stats['exact']} exact transcripts, "
              f"{stats['affirmative']} affirmative and {stats['negative']} negative awards, "
              f"{stats['abstained']} without bids, no opposite bids")
        return
    kept = verify_readings(args.host, readings)
    print(f"PASS {model}, hints={args.hints}, {kept} negative awards, "
          f"{len(readings) - kept} without bids, no opposite bids, both text controls accepted")


if __name__ == "__main__":
    main()
