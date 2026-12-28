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
from check_voice_offline import check
from compare_decoding import measure_words, signals

PROBE = LAB.parents[1] / "model-whisper-ru/tests/protocol-check.py"
spec = spec_from_file_location("whisper_probe", PROBE)
wire = module_from_spec(spec)
spec.loader.exec_module(wire)

DEMO = ("закрой дверь", "проверка связи", "что вокруг")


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


def read_result(reply, request_id, serial=1):
    check(reply["utteranceId"] == request_id and reply["serial"] == serial, "Unexpected reply identity")
    check(reply["status"] == wire.STATUS_OK and not reply["failed"] and not reply["lostSamples"],
          "Native recognition did not complete")
    return " ".join(part["text"].strip() for part in reply["fragments"]).strip()


def exchange_audio(child, logs, samples, turn_id, request_id, serial, final):
    # An interim in the offset sweep must preserve the marker on the
    # first read. One millisecond disables optional review in the child.
    # This test has no adapter enforcing a wall-clock deadline.
    body = wire.request_body(request_id, turn_id, serial, final, samples, deadline_ms=0 if final else 1)
    request = wire.frame(wire.REQUEST, body)
    reply = wire.parse_reply(wire.exchange(child, wire.REPLY, logs, request))
    return read_result(reply, request_id, serial), reply["latencyMs"]


def phase_readings(child, logs, limit):
    """Move the same human utterance across one adapter block, then repeat it as a final."""
    import numpy as np
    from audiolab.files import read_wav

    source = LAB / "takes/inside-word.wav"
    reference = source.with_suffix(".txt").read_text(encoding="utf-8-sig").strip()
    pcm = read_wav(source)
    # Millisecond steps and two fractional positions in 16 kHz audio.
    # The 64-sample shift follows the recorded 1,984 ms door command.
    phases = (*range(0, 320, 16), 30, 286)
    for turn_id, shift in enumerate(phases, 1):
        samples = np.ascontiguousarray(aligned(np.pad(pcm, (shift, 0))), dtype="<f4")
        check(0 < len(samples) <= limit, "Recording outside model limits")
        for serial, name in ((1, "interim"), (2, "final")):
            request_id = (turn_id - 1) * 2 + serial
            result, ms = exchange_audio(child, logs, samples, turn_id, request_id, serial, serial == 2)
            yield name, reference, result, ms


def corpus_readings(worker, child, logs, limit, validation):
    import numpy as np

    batch = signals(worker, include_pairs=not validation, validation=validation)
    for index, (kind, pcm, reference) in enumerate(batch, 1):
        if kind in ("cut", "silence"):
            continue  # These are refusal checks on the worker or adapter, not on a decoder.
        if kind == "dialogue":
            # Other freshly synthesized inputs are already quantized by contrasts().
            pcm = (np.clip(pcm, -1, 1) * 32767).astype("<i2").astype(np.float32) / 32768
        samples = np.ascontiguousarray(aligned(pcm), dtype="<f4")
        check(0 < len(samples) <= limit, "Recording outside model limits")
        result, ms = exchange_audio(child, logs, samples, index, index, 1, True)
        yield kind, reference, result, ms


QUEUE_CASES = ("same", "word", "sample", "longer", "turn", "serial", "loss", "gap", "vocabulary", "cancel")


def queued_readings(child, logs, limit, vocabulary):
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
        if name == "same":
            check(b["latencyMs"] == 0 and a["fragments"] == b["fragments"],
                  "Identical queued audio was not reused intact")
        else:
            check(b["latencyMs"] > 0, f"{name}: reused a stale answer")
        yield "interim", reference, before, a["latencyMs"]
        yield "final", other if name == "word" else reference, after, b["latencyMs"]


def run(worker, child, model_id, hints, *, validation=False, phases=False, queued=False):
    logs = []
    hello = wire.parse_hello(wire.exchange(child, wire.HELLO, logs))
    check(hello["modelId"] == model_id and hello["protocol"] == wire.VERSION, "Unexpected child")
    body = struct.pack("<i", len(hints)) + b"".join(wire.put_string(word) for word in hints)
    wire.exchange(child, None, logs, wire.frame(wire.VOCABULARY, body))
    totals = defaultdict(Counter)
    limit = hello["maxSamples"]
    if phases:
        readings = phase_readings(child, logs, limit)
    elif queued:
        readings = queued_readings(child, logs, limit, wire.frame(wire.VOCABULARY, body))
    else:
        readings = corpus_readings(worker, child, logs, limit, validation)
    for kind, reference, result, ms in readings:
        edits = measure_words(totals[kind], reference, result)
        if phases or queued:
            check(edits <= 1, f"{kind}: too much of the recorded command changed")
        totals[kind]["latency"] += ms
    wire.exchange(child, None, logs, wire.frame(wire.BYE))
    check(wire.ended(child, 20) == 0, "Child did not exit cleanly")
    return totals


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--child", type=Path, required=True)
    parser.add_argument("--library", type=Path, required=True)
    parser.add_argument("--weights", type=Path, required=True)
    parser.add_argument("--config", type=Path, default=LAB / "audio.json")
    parser.add_argument("--without-vocabulary", action="store_true")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--validation", action="store_true",
                       help="Use only the separate 24 pairs and 12 controls")
    group.add_argument("--capture-phases", action="store_true",
                       help="Check the same recorded negation at 22 offsets as both interim and final")
    group.add_argument("--queued-finals", action="store_true",
                       help="Check paired requests already in the native pipe")
    args = parser.parse_args()
    os.environ["HF_HUB_OFFLINE"] = "1"
    # Piper is only needed when building the synthetic corpus.
    worker = None if args.capture_phases or args.queued_finals else Voice(args.config.resolve())
    files = dict(exe=args.child.resolve(strict=True), library=args.library.resolve(strict=True),
                 weights=args.weights.resolve(strict=True))
    model_id = "whisper-ru-small"
    with wire.owned(wire.start_child(files, model_id=model_id, threads=4)) as child:
        totals = run(worker, child, model_id, () if args.without_vocabulary else DEMO,
                     validation=args.validation, phases=args.capture_phases, queued=args.queued_finals)
    totals["combined"] = sum(totals.values(), Counter())
    for name, row in totals.items():
        print(f"{name}: {row['exact']}/{row['total']} exact, {row['finals']} nonempty, "
              f"{row['errors']}/{row['words']} word edits, {row['negations']} marker differences, "
              f"{row['shifted']} with shifted positions, "
              f"{row['lost']} missing and {row['added']} extra markers in nonempty answers, "
              f"mean {row['latency'] / row['total']:.0f} ms")

    if args.capture_phases or args.queued_finals:
        row = totals["combined"]
        expected = 44 if args.capture_phases else 2 * len(QUEUE_CASES)
        check(row["total"] == row["finals"] == expected and not (row["negations"] or row["shifted"]),
              "A pass dropped, added or moved the recorded negation")


if __name__ == "__main__":
    main()
