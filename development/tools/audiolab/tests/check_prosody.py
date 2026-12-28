"""Compare Audiolab to the native Voice Adapter on identical in-memory samples."""
import argparse
from collections import Counter
import math
from pathlib import Path
import struct
import subprocess
import sys

import numpy as np

LAB = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(LAB))
from audiolab.engine.prosody import PitchRange, terminal_fall, track_f0
from audiolab.files import RATE, read_wav


def compare(probe, pcm, stats):
    pcm = np.asarray(pcm, dtype="<f4")
    payload = struct.pack("<I", len(pcm)) + pcm.tobytes()
    reply = subprocess.run([probe, "--track"], input=payload, stdout=subprocess.PIPE,
                           timeout=10, check=True)
    fall, *track = map(float, reply.stdout.split())
    expected = track_f0(pcm, RATE)
    # Fix the same speaker range on both sides to test the fall separately
    # from streaming vs whole-recording percentile estimation.
    estimate = terminal_fall(pcm, RATE, PitchRange(100, 300, 8))
    count = max(0, 1 + (len(pcm) - 640) // 320)
    stats["signals"] += 1
    stats["frames"] += count
    stats["native_count"] += int(len(track) != count)
    stats["python_count"] += int(len(expected) != count)
    stats["pitch"] += int(len(track) == len(expected)
                          and not np.allclose(track, expected, rtol=1e-6, atol=0))
    stats["fall"] += int(not math.isclose(fall, -1 if estimate is None else estimate,
                                          rel_tol=0, abs_tol=1e-6))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("probe", type=Path, help="Built voice-prosody executable")
    probe = parser.parse_args().probe.resolve(strict=True)
    for malformed in (b"", struct.pack("<I", RATE * 121), struct.pack("<If", 2, .125),
                      struct.pack("<If", 1, float("nan")), struct.pack("<Iff", 1, 0., .125)):
        response = subprocess.run([probe, "--track"], input=malformed, stdout=subprocess.PIPE, timeout=10)
        if response.returncode != 2 or response.stdout:
            raise RuntimeError("Native probe accepted malformed input or returned a partial track")
    synthetic = Counter()
    square = np.where(np.arange(2560) % 80 < 40, 1., -1.)
    for n in (1, 639, 640, 641, 959, 960, 1600, 1601, 2560):
        compare(probe, square[:n] / 8, synthetic)
    for scale in (0., 1., 1.1):
        compare(probe, square * (scale / 32768.), synthetic)
    seconds = np.arange(RATE) / RATE
    for start, end in ((75, 75), (100, 250), (250, 100), (340, 340)):
        phase = 2 * np.pi * (start * seconds + (end - start) * seconds ** 2 / 2)
        compare(probe, .02 + .05 * np.sin(phase), synthetic)
    compare(probe, np.random.default_rng(91).normal(0, .01, RATE), synthetic)
    corpus = Counter()
    for path in sorted((LAB / "takes").glob("*.wav")):
        if path.stat().st_size <= 256:
            raise RuntimeError("Materialize Git LFS WAVs before comparison")
        compare(probe, read_wav(path), corpus)
    if not corpus["signals"]:
        raise RuntimeError("No local recordings")
    for name, stats in (("Boundary cases", synthetic), ("Audiolab", corpus)):
        print(f"{name}: {stats['signals']} signals, {stats['frames']} frames, "
              f"wrong counts (native/Python) {stats['native_count']}/{stats['python_count']}, "
              f"pitch mismatches {stats['pitch']}, terminal fall mismatches {stats['fall']}")
    if any(s[key] for s in (synthetic, corpus) for key in ("native_count", "python_count", "pitch", "fall")):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
