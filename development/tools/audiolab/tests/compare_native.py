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


def read_result(reply, request_id):
    check(reply["utteranceId"] == request_id and reply["serial"] == 1, "Unexpected reply identity")
    check(reply["status"] == wire.STATUS_OK and not reply["failed"] and not reply["lostSamples"],
          "Native recognition did not complete")
    return " ".join(part["text"].strip() for part in reply["fragments"]).strip()


def run(worker, child, model_id, hints, *, validation=False):
    import numpy as np

    logs = []
    hello = wire.parse_hello(wire.exchange(child, wire.HELLO, logs))
    check(hello["modelId"] == model_id and hello["protocol"] == wire.VERSION, "Unexpected child")
    body = struct.pack("<i", len(hints)) + b"".join(wire.put_string(word) for word in hints)
    wire.exchange(child, None, logs, wire.frame(wire.VOCABULARY, body))
    totals = defaultdict(Counter)
    batch = signals(worker, include_pairs=not validation, validation=validation)
    for index, (kind, pcm, reference) in enumerate(batch, 1):
        if kind in ("cut", "silence"):
            continue  # These are refusal checks on the worker or adapter, not on a decoder.
        if kind == "dialogue":
            # Other freshly synthesized inputs are already quantized by contrasts().
            pcm = (np.clip(pcm, -1, 1) * 32767).astype("<i2").astype(np.float32) / 32768
        samples = np.ascontiguousarray(aligned(pcm), dtype="<f4")
        check(0 < len(samples) <= hello["maxSamples"], "Recording outside model limits")
        request = wire.frame(wire.REQUEST, wire.request_body(index, index, 1, True, samples))
        reply = wire.parse_reply(wire.exchange(child, wire.REPLY, logs, request))
        text = read_result(reply, index)
        measure_words(totals[kind], reference, text)
        totals[kind]["latency"] += reply["latencyMs"]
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
    parser.add_argument("--validation", action="store_true",
                        help="Use only the separate 24 pairs and 12 controls")
    args = parser.parse_args()
    os.environ["HF_HUB_OFFLINE"] = "1"
    worker = Voice(args.config.resolve())  # Piper synthesis only
    files = dict(exe=args.child.resolve(strict=True), library=args.library.resolve(strict=True),
                 weights=args.weights.resolve(strict=True))
    model_id = "whisper-ru-small"
    with wire.owned(wire.start_child(files, model_id=model_id, threads=4)) as child:
        totals = run(worker, child, model_id, () if args.without_vocabulary else DEMO,
                     validation=args.validation)
    totals["combined"] = sum(totals.values(), Counter())
    for name, row in totals.items():
        print(f"{name}: {row['exact']}/{row['total']} exact, {row['finals']} nonempty, "
              f"{row['errors']}/{row['words']} word edits, {row['negations']} marker differences, "
              f"{row['shifted']} with shifted positions, "
              f"{row['lost']} missing and {row['added']} extra markers in nonempty answers, "
              f"mean {row['latency'] / row['total']:.0f} ms")


if __name__ == "__main__":
    main()
