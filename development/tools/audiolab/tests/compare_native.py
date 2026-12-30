"""Measure the CPU Whisper child on Russian commands, without devices or game access."""
import argparse
from collections import Counter, defaultdict
from importlib.util import module_from_spec, spec_from_file_location
import os
from pathlib import Path
import struct
import sys

TESTS = Path(__file__).resolve().parent
LAB = TESTS.parent
sys.path[:0] = [str(LAB), str(TESTS)]
from audiolab.voice import Voice
from check_voice_offline import check, labeled_takes, references
from compare_decoding import contrasts, measure_words, signals
from dialogue_examples import CHECK_PAIRS, NEGATION_PAIRS

PROBE = LAB.parents[1] / "model-whisper-ru/tests/protocol-check.py"
spec = spec_from_file_location("whisper_probe", PROBE)
wire = module_from_spec(spec)
spec.loader.exec_module(wire)

# SubscriptionRegistry::MergedVocabulary sorts and deduplicates the list.
DEMO = tuple(sorted(set(wire.PROBE_VOCABULARY)))


def aligned(pcm):
    """Approximate the default adapter buffer for a single isolated take at 16 kHz."""
    import numpy as np

    # Add surrounding quiet time. The 800 ms history includes the 120 ms
    # used to confirm speech. The final pass excludes the trailing pause.
    block = 320
    frames = np.pad(pcm, (16000, 32000 + (-len(pcm)) % block)).reshape(-1, block)
    loud = np.sqrt((frames * frames).mean(axis=1)) * 32768 >= 120
    starts = np.flatnonzero(np.convolve(loud.astype(int), np.ones(6), mode="valid") == 6)
    if not len(starts):
        # Keep measuring quiet recordings. This is a decoder comparison,
        # not evidence that the live detector would open on this audio.
        return pcm
    return frames[starts[0] + 6 - 40:np.flatnonzero(loud)[-1] + 1].reshape(-1)


def quiet_lead(pcm):
    """Select short Turbo inputs with a soft onset, independent of the transcript."""
    import numpy as np

    # Count all nonzero samples, including dither, against the duration
    # limit. The energy measurement alone ignores up to two PCM16 units.
    if len(pcm) < 5120 or (len(pcm) > 32000 and np.any(pcm[:-32000])):
        return False
    audible = np.flatnonzero(np.abs(pcm) > 2 / 32768)
    if not len(audible):
        return False
    signal = pcm[audible[0]:]
    frames = signal[:len(signal) // 320 * 320].reshape(-1, 320).astype(np.float64)
    onsets = np.flatnonzero((frames * frames).mean(axis=1) >= (120 / 32768) ** 2)
    return bool(len(onsets) and onsets[0] >= 15)


def quiet_recordings():
    from audiolab.files import read_wav

    labels = labeled_takes()
    for path, kind, reference in references(LAB / "takes"):
        if kind == "recorded" and reference and labels.get(path) is not False:
            pcm = aligned(read_wav(path))
            if quiet_lead(pcm):
                yield "quiet", pcm, reference


def quiet_validation(worker):
    """Give held-out pairs and controls the same low-level background before speech."""
    import numpy as np

    random = np.random.default_rng(728)
    for kind, pcm, reference in signals(worker, validation=True):
        # 320 ms below the 120 RMS gate. Retain the natural onset and
        # endpoint of the adapter window, including its two second limit
        # for prompt selection. Never use the words to select the samples.
        lead = random.integers(-17, 18, 5120).astype(np.float32) / 32768
        samples = aligned(np.concatenate((lead, pcm)))
        if quiet_lead(samples):
            yield kind, samples, reference


def read_result(reply, request_id, serial=1):
    check(reply["utteranceId"] == request_id and reply["serial"] == serial, "Unexpected reply identity")
    check(reply["status"] == wire.STATUS_OK and not reply["failed"] and not reply["lostSamples"],
          "Native recognition did not complete")
    return " ".join(part["text"].strip() for part in reply["fragments"]).strip()


def check_clock(fragments, origin_ms):
    # Raw whisper.cpp times are in centiseconds. The child adds the
    # skipped padding to both ends. Clamping happens later in the adapter.
    previous = origin_ms
    for part in fragments:
        start, end = part["startMs"], part["endMs"]
        check(previous <= start <= end, "Overlapping or reversed native fragments")
        check((start - origin_ms) % 10 == (end - origin_ms) % 10 == 0,
              "Native fragment not mapped back to the original audio clock")
        previous = end


def exchange_audio(child, logs, samples, turn_id, request_id, serial, final, *, origin_ms=None):
    # An interim in the offset sweep must preserve the marker on the
    # first read. One millisecond disables optional review in the child.
    # This test has no adapter enforcing a wall-clock deadline.
    body = wire.request_body(request_id, turn_id, serial, final, samples, deadline_ms=0 if final else 1)
    request = wire.frame(wire.REQUEST, body)
    reply = wire.parse_reply(wire.exchange(child, wire.REPLY, logs, request))
    text = read_result(reply, request_id, serial)
    if origin_ms is not None:
        check_clock(reply["fragments"], origin_ms)
    return text, reply["latencyMs"]


# The 64-sample shift follows the 1984 ms door command. A sweep in
# whole milliseconds alone missed all the regressions at 10, 11,
# 20–27 and 31 samples in the first two milliseconds.
SAMPLED_OFFSETS = (*range(0, 320, 16), 10, 11, 21, 30, 31, 286)


def phase_readings(child, logs, limit, offsets=SAMPLED_OFFSETS, *, clock="hop"):
    """Move the same human utterance across one adapter block, then repeat it as a final."""
    import numpy as np
    from audiolab.files import read_wav

    source = LAB / "takes/inside-word.wav"
    reference = source.with_suffix(".txt").read_text(encoding="utf-8-sig").strip()
    pcm = read_wav(source)
    check(len(pcm) > 0 and pcm[0] != 0, "Expected the recording to start at its first nonzero sample")
    for turn_id, shift in enumerate(offsets, 1):
        samples = np.ascontiguousarray(aligned(np.pad(pcm, (shift, 0))), dtype="<f4")
        check(0 < len(samples) <= limit, "Recording outside model limits")
        # The gate moves by whole 320-sample frames, so the input
        # shift determines the position inside the 160-sample hop.
        skipped = {"hop": shift % 160, "onset": int(np.flatnonzero(samples)[0]), "buffer": 0}[clock]
        origin = (skipped + 8) // 16
        for serial, name in ((1, "interim"), (2, "final")):
            request_id = (turn_id - 1) * 2 + serial
            result, ms = exchange_audio(child, logs, samples, turn_id, request_id, serial, serial == 2,
                                        origin_ms=origin)
            check(ms > 0, f"{name} at sample {shift} reused a reading in an independent sweep")
            yield name, reference, result, ms


def input_readings(child, logs, limit, *, clock="buffer"):
    """Separate front padding, the end of the adapter window and their interaction."""
    import numpy as np
    from audiolab.files import read_wav

    source = LAB / "takes/inside-word.wav"
    reference = source.with_suffix(".txt").read_text(encoding="utf-8-sig").strip()
    pcm = read_wav(source)
    window = aligned(pcm)
    nonzero = np.flatnonzero(window)
    check(len(nonzero) and pcm[0] != 0, "Expected an audible start")
    lead = int(nonzero[0])
    end = len(window) - lead
    check(0 < lead and 0 < end < len(pcm) and np.array_equal(window[lead:], pcm[:end]),
          "The recording no longer isolates padding and the adapter endpoint")
    inputs = (("raw", pcm), ("lead", np.pad(pcm, (lead, 0))), ("end", pcm[:end]), ("both", window))
    for index, (kind, wave) in enumerate(inputs, 1):
        samples = np.ascontiguousarray(wave, dtype="<f4")
        check(len(samples) <= limit, "Recording outside model limits")
        origin = (lead + 8) // 16 if clock == "onset" and kind in ("lead", "both") else 0
        text, ms = exchange_audio(child, logs, samples, index, index, 1, True, origin_ms=origin)
        yield kind, reference, text, ms


def vocabulary_frame(hints):
    body = struct.pack("<i", len(hints)) + b"".join(wire.put_string(word) for word in hints)
    return wire.frame(wire.VOCABULARY, body)


def corpus_readings(worker, child, logs, limit, validation, *, pair_vocabulary=False, quiet=False):
    import numpy as np

    if quiet:
        batch = quiet_validation(worker) if validation else quiet_recordings()
    elif pair_vocabulary:
        pairs = CHECK_PAIRS if validation else NEGATION_PAIRS
        batch = contrasts(worker, pairs, ())
    else:
        batch = signals(worker, include_pairs=not validation, validation=validation)
    for index, (kind, pcm, reference) in enumerate(batch, 1):
        if pair_vocabulary and kind == "affirmative":
            # Both recordings get exactly the same sorted pair. The prompt
            # offers both choices and never identifies the answer.
            pair = pairs[(index - 1) // 2]
            hints = sorted(text.lower().rstrip(".!?") for text in pair)
            wire.exchange(child, None, logs, vocabulary_frame(hints))
        if kind in ("cut", "silence"):
            continue  # These are refusal checks on the worker or adapter, not on a decoder.
        if kind == "dialogue":
            # Other freshly synthesized inputs are already quantized by contrasts().
            pcm = (np.clip(pcm, -1, 1) * 32767).astype("<i2").astype(np.float32) / 32768
        samples = np.ascontiguousarray(pcm if quiet else aligned(pcm), dtype="<f4")
        check(0 < len(samples) <= limit, "Recording outside model limits")
        result, ms = exchange_audio(child, logs, samples, index, index, 1, True)
        yield kind, reference, result, ms


QUEUE_CASES = ("same", "word", "sample", "longer", "turn", "serial", "loss", "gap", "vocabulary", "cancel")


def queued_readings(child, logs, limit, vocabulary, *, model_id):
    """Send a second request before reading the first reply, as the shim can do."""
    import numpy as np
    from audiolab.files import read_wav

    def take(name, shift=0):
        source = LAB / "takes" / (name + ".wav")
        reference = source.with_suffix(".txt").read_text(encoding="utf-8-sig").strip()
        samples = aligned(np.pad(read_wav(source), (shift, 0)))
        return reference, np.ascontiguousarray(samples, dtype="<f4")

    reference, samples = take("inside-word", 64)
    other, door = take("door-closed")
    check(0 < len(door) <= len(samples) <= limit - 320, "Unexpected recording length")
    word = np.pad(door, (0, len(samples) - len(door)))
    changed = samples.copy()
    changed[-1] = 0 if changed[-1] else 1 / 32768
    variants = {"sample": changed, "word": word, "longer": np.pad(samples, (0, 320))}
    for index, name in enumerate(QUEUE_CASES):
        first_id = 2 * index + 1
        turn = first_id
        serial = 3 if name == "serial" else 2
        first = wire.request_body(first_id, turn, 1, False, samples, lost_samples=int(name == "loss"))
        second = wire.request_body(first_id + 1, turn + int(name == "turn"), serial, True,
                                   variants.get(name, samples), lost_samples=int(name == "gap"))
        between = b""
        if name == "cancel":
            between = wire.frame(wire.CANCEL, struct.pack("<q", first_id))
        elif name == "vocabulary":
            between = vocabulary
        pair = wire.frame(wire.REQUEST, first) + between + wire.frame(wire.REQUEST, second)
        a = wire.parse_reply(wire.exchange(child, wire.REPLY, logs, pair))
        b = wire.parse_reply(wire.exchange(child, wire.REPLY, logs))
        before = read_result(a, first_id)
        after = read_result(b, first_id + 1, serial)
        check(a["latencyMs"] > 0, f"{name}: interim missing inference time")
        # Only Russian Small holds an interim for the next queued final.
        # Turbo must run its own inference even on the identical buffer.
        if name == "same" and model_id == "whisper-ru-small":
            check(b["latencyMs"] == 0 and a["fragments"] == b["fragments"],
                  "Identical queued audio was not reused intact")
        else:
            check(b["latencyMs"] > 0, f"{model_id} {name}: expected an independent final")
        yield "interim", reference, before, a["latencyMs"]
        yield "final", other if name == "word" else reference, after, b["latencyMs"]


def run(worker, child, model_id, hints, *, validation=False, phases=(), queued=False,
        inputs=False, pair_vocabulary=False, quiet=False):
    logs = []
    hello = wire.checked_hello(child, logs, model_id)
    if not pair_vocabulary:
        wire.exchange(child, None, logs, vocabulary_frame(hints))
    totals = defaultdict(Counter)
    limit = hello["maxSamples"]
    clocks = {"whisper-ru-small": "hop", "whisper-ru-turbo": "onset"}
    clock = clocks.get(model_id, "buffer") if hints else "buffer"
    if phases:
        readings = phase_readings(child, logs, limit, phases, clock=clock)
    elif queued:
        readings = queued_readings(child, logs, limit, vocabulary_frame(hints), model_id=model_id)
    elif inputs:
        readings = input_readings(child, logs, limit, clock=clock)
    else:
        readings = corpus_readings(worker, child, logs, limit, validation, pair_vocabulary=pair_vocabulary,
                                   quiet=quiet)
    for index, (kind, reference, result, ms) in enumerate(readings):
        row = totals[kind]
        before = row["negations"] + row["shifted"]
        edits = measure_words(row, reference, result, kind=kind)
        row["latency"] += ms
        if phases or queued:
            marker_changed = row["negations"] + row["shifted"] != before
            if not result or edits > 1 or marker_changed:
                case = (phases or QUEUE_CASES)[index // 2]
                print(f"{kind} {case}: edits={edits}, marker changed={marker_changed}", flush=True)
                row["invalid"] += 1
            if phases and kind == "final" and len(phases) > 32 and row["total"] % 32 == 0:
                print(f"Checked {row['total']}/{len(phases)} paired offsets", flush=True)
    wire.exchange(child, None, logs, wire.frame(wire.BYE))
    check(wire.ended(child, 20) == 0, "Child did not exit cleanly")
    return totals


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--child", type=Path, required=True)
    parser.add_argument("--library", type=Path, required=True)
    parser.add_argument("--weights", type=Path, required=True)
    parser.add_argument("--auto-threads", action="store_true",
                        help="Use the child CPU policy from the player package instead of four fixed threads")
    parser.add_argument("--config", type=Path, default=LAB / "audio.json")
    parser.add_argument("--set", choices=("whisper-ru-small", "whisper-ru-turbo"),
                        help="Model ID for a renamed weights folder (default Small)")
    vocabulary = parser.add_mutually_exclusive_group()
    vocabulary.add_argument("--without-vocabulary", action="store_true")
    vocabulary.add_argument("--pair-vocabulary", action="store_true",
                            help="Measure just the command pairs using both sides as the shared vocabulary")
    vocabulary.add_argument("--probe-order", action="store_true",
                            help="Use the protocol probe's order instead of the sorted demo phrases")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--quiet-recordings", action="store_true",
                       help="Only intact recorded commands with a soft onset, no synthesis")
    group.add_argument("--quiet-validation", action="store_true",
                       help="Select soft onsets from held-out pairs and controls with 320 ms of background")
    group.add_argument("--validation", action="store_true",
                       help="Use only the separate 24 pairs and 12 controls")
    group.add_argument("--capture-inputs", action="store_true",
                       help="Compare the original human recording with each adapter boundary in isolation")
    group.add_argument("--capture-phases", nargs="?", const="sampled", choices=("sampled", "all"),
                       help="Check interim and final reads at 26 offsets or all 320 sample positions")
    group.add_argument("--queued-finals", action="store_true",
                       help="Check paired requests already in the native pipe")
    args = parser.parse_args()
    quiet = args.quiet_recordings or args.quiet_validation
    if args.pair_vocabulary and (args.capture_phases or args.capture_inputs or args.queued_finals or quiet):
        parser.error("--pair-vocabulary requires the main or validation pairs")
    os.environ["HF_HUB_OFFLINE"] = "1"
    offsets = {"sampled": SAMPLED_OFFSETS, "all": range(320)}.get(args.capture_phases, ())
    # Piper is only needed when building the synthetic corpus.
    native_only = offsets or args.queued_finals or args.capture_inputs or args.quiet_recordings
    worker = None if native_only else Voice(args.config.resolve())
    hints = wire.PROBE_VOCABULARY if args.probe_order else DEMO
    if args.without_vocabulary:
        hints = ()
    files = dict(exe=args.child.resolve(strict=True), library=args.library.resolve(strict=True),
                 weights=args.weights.resolve(strict=True))
    model_id = args.set or wire.profile_for(args.weights, default="whisper-ru-small")
    prompt = "none" if not hints else "probe" if args.probe_order else "demo"
    if args.pair_vocabulary:
        prompt = "pair"
    threads = 0 if args.auto_threads else 4
    print(f"{model_id}, vocabulary={prompt}, threads={threads or 'auto'}", flush=True)
    with wire.owned(wire.start_child(files, model_id=model_id, threads=threads)) as child:
        totals = run(worker, child, model_id, hints, validation=args.validation or args.quiet_validation,
                     phases=offsets,
                     queued=args.queued_finals, inputs=args.capture_inputs, pair_vocabulary=args.pair_vocabulary,
                     quiet=quiet)
    check(totals, "No inputs in the selected comparison")
    totals["combined"] = sum(totals.values(), Counter())
    for name, row in totals.items():
        pair = f", {row['opposite']} exact opposite" if name in ("affirmative", "negative") else ""
        if row["wordless"]:
            pair += f", {row['wordless']} without words"
        print(f"{name}: {row['exact']}/{row['total']} exact, {row['finals']} nonempty, "
              f"{row['errors']}/{row['words']} word edits, {row['negations']} marker differences, "
              f"{row['shifted']} with shifted positions, "
              f"{row['lost']} missing and {row['added']} extra markers in nonempty answers, "
              f"mean {row['latency'] / row['total']:.0f} ms{pair}")

    if offsets or args.queued_finals:
        row = totals["combined"]
        expected = 2 * len(offsets or QUEUE_CASES)
        check(row["total"] == row["finals"] == expected and not row["invalid"],
              "Unexpected count, changed negation or too many word edits in a recording")


if __name__ == "__main__":
    main()
