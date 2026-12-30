"""Compare synthesized Russian replies, including identical-sounding controls, without devices."""
import argparse
from collections import Counter
from pathlib import Path
import sys
import time

import numpy as np

TESTS = Path(__file__).resolve().parent
sys.path[:0] = [str(TESTS.parent), str(TESTS)]
from audiolab.calibrate import words
from audiolab.playback import Player
from audiolab.voice import Voice, VoiceError
from audiolab.voice_io import record
from dialogue_examples import negations
from loopback.voice_worker import MemoryAudio, RATE


REPLIES = (
    "Готов.", "Готовь.", "Не готов.", "Не готовь.", "Готова.", "Готово.", "Не готова.",
    "Я готов.", "Я готова.", "Я не готов.", "Я не готова.", "Я ещё не готов.",
    "Снять.", "Снять!", "Снять?", "Снятие.", "Снимать.", "Не снимать.", "Не снимай!",
    "Снять не надо.", "Сделай скриншот.", "Не делай скриншот.",
    "Стоп.", "Стоп!", "Топ.", "Отмена.", "Подожди.", "Подожди, я меняю позу.",
    "Да.", "Нет.", "Не сейчас.", "Сейчас не надо.",
)


def capture(samples, voice):
    """Use the same format conversion and endpoint as the packaged v1 reply simulation."""
    audio = MemoryAudio()
    signal = Player._resample(samples.astype("float32") / 32768, RATE)
    audio.recording = np.pad(signal, (RATE // 2, 6 * RATE))
    stream = audio.InputStream(device=0, samplerate=RATE, channels=1, dtype="float32")
    stream.start()
    try:
        return record(stream, RATE, 6000, time.monotonic() + 15, voice.threshold, voice.pause_ms)
    finally:
        stream.stop(ignore_errors=False)
        stream.close(ignore_errors=False)


def group_replies(voice, replies=REPLIES):
    """Exact PCM, not spelling or a fuzzy distance, decides what a decoder can distinguish."""
    groups = {}
    for text in replies:
        samples = voice.render(text, time.monotonic() + 60)
        key = (np.clip(samples, -1, 1) * 32767).astype("<i2").tobytes()
        groups.setdefault(key, []).append(text)
    return groups


def score(totals, labels, heard):
    totals["signals"] += 1
    if not heard:
        totals["refused"] += 1
    if any(words(label) != words(labels[0]) for label in labels[1:]):
        # Even a good transcript cannot disambiguate the references. Still check
        # markers when all the references agree about what was said.
        totals["ambiguous"] += 1
    else:
        totals["distinct"] += 1
        totals["exact"] += int(words(labels[0]) == words(heard))
    markers = [negations(label) for label in labels]
    if heard and all(row == markers[0] for row in markers):
        before, after = Counter(markers[0]), Counter(negations(heard))
        totals["lost"] += (before - after).total()
        totals["added"] += (after - before).total()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, default=TESTS.parent / "audio.json")
    args = parser.parse_args()
    worker = Voice(args.config.resolve())
    if not worker.configured:
        parser.error("Invalid local voice configuration")
    worker.load_asr()
    totals = Counter()
    print(worker.model, worker.device, RATE, "Hz")
    for index, (key, labels) in enumerate(group_replies(worker).items()):
        try:
            pcm, start = capture(np.frombuffer(key, dtype="<i2"), worker)
            result = worker.recognize(str(index), pcm, start, time.monotonic() + 120, live=True)
            heard = display = result["text"]
        except VoiceError as exc:
            if exc.code not in ("incomplete", "no_speech"):
                raise
            heard, display = "", f"[{exc.code}]"
        score(totals, labels, heard)
        print(" = ".join(labels), "->", display)
    print(f"{len(REPLIES)} references, {totals['signals']} signals, {totals['ambiguous']} ambiguous, "
          f"{totals['exact']}/{totals['distinct']} exact on unambiguous signals, "
          f"{totals['refused']} refused, {totals['lost']} markers lost, {totals['added']} added")


if __name__ == "__main__":
    main()
