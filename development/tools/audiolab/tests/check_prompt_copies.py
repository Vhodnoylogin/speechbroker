"""Exercise the spoken-turn loopback check with real synthesis and no devices."""
import argparse
from pathlib import Path
import sys
import time
from types import SimpleNamespace

import numpy as np

TESTS = Path(__file__).resolve().parent
sys.path[:0] = [str(TESTS.parent), str(TESTS)]
from audiolab.files import read_wav
from audiolab.playback import Player
from audiolab.voice import Voice
from audiolab.voice_io import playback_copy, record
from check_voice_offline import check, references
from dialogue_examples import CHECK_PAIRS, NEGATION_PAIRS

RATES = (11025, 16000, 22050, 44100, 48000)
PHRASES = (
    "Я готов.", "Я не готов.", "Снять.", "Сделай скриншот.", "Не делай скриншот.",
    "Отмена.", "Не снимай.", "Сейчас проверю сцену.", "Снять не надо.",
    "Подожди, я меняю позу.", "Проверка связи.", "Стоп.",
)


def capture(samples, rate, delay):
    signal = Player._resample(samples, rate) * -.42
    audio = np.pad(signal, (round(rate * .44) + delay, rate * 5))
    audio += np.random.default_rng(417).normal(0, .0005, len(audio)).astype("float32")
    pos = 0

    def read(n):
        nonlocal pos
        pos += n
        return audio[pos - n:pos, None], False

    return record(SimpleNamespace(read=read), rate, 9000, time.monotonic() + 30, 120, 1600)[0]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, default=TESTS.parent / "audio.json")
    args = parser.parse_args()
    voice = Voice(args.config.resolve())
    prompts = [voice.render(text, time.monotonic() + 60) for text in PHRASES]
    for rate in RATES:
        for i, output in enumerate(prompts):
            reply = capture(output, rate, i * 3)
            for j, candidate in enumerate(prompts):
                same = playback_copy(candidate, reply, time.monotonic() + 5)
                check(same == (i == j), f"Unexpected result for {rate} Hz, output {j}, input {i}")
                if i != j:
                    mixed = capture(np.concatenate((-.23 * candidate, output)), rate, j * 3)
                    check(playback_copy(candidate, mixed, time.monotonic() + 5),
                          f"Quiet copy hidden by reply at {rate} Hz, output {j}, input {i}")
        n = len(prompts)
        print(f"PASS {rate} Hz, {n} delayed copies, {n * (n - 1)} different replies with and without a copy")
    count = 0
    for j, pair in enumerate(NEGATION_PAIRS + CHECK_PAIRS):
        a, b = (voice.render(text, time.monotonic() + 60) for text in pair)
        for i, (output, answer) in enumerate(((a, b), (b, a))):
            for rate in RATES:
                reply = capture(answer, rate, 3 * i + j)
                check(not playback_copy(output, reply, time.monotonic() + 5),
                      f"Independent opposite rejected for pair {j}, direction {i}, {rate} Hz")
                count += 1
    print(f"PASS {count} independent replies with opposite polarity")
    count = 0
    for path, kind, reference in references(TESTS.parent / "takes"):
        if kind != "recorded" or not reference:
            continue
        reply = read_wav(path)
        for candidate in prompts:
            check(not playback_copy(candidate, reply, time.monotonic() + 5),
                  "An independent recording was classified as prompt audio")
            count += 1
    check(count, "Expected independent recordings")
    print(f"PASS {count} comparisons with recorded speech, including incomplete takes")


if __name__ == "__main__":
    main()
