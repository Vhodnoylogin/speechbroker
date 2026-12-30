"""Offline v1 acceptance using the Autotest client, real models and simulated I/O."""
import argparse
import os
from pathlib import Path
import sys
import tempfile
import time
from unittest.mock import patch

LAB = Path(__file__).resolve().parents[1]
PROMPT = "Сейчас проверю сцену."
RESPONSES = ("Я готов.", "Я не готов.", "Сделай скриншот.", "Не снимай.",
             "Не снимать.", "Снять не надо.", "Как называется это место?")


def check(ok, reason):
    if not ok:
        raise RuntimeError(reason)


def memory_endpoints(worker):
    endpoints = worker.devices()
    src, = endpoints["inputs"]
    dst, = endpoints["outputs"]
    check(src["name"] == dst["name"] == "Speech Broker memory test [Windows WASAPI]",
          "Test endpoint not selected")
    return src["id"], dst["id"]


def mixed_reply(renderer, folder, voice):
    """Simulate a quiet return of the prompt just before the player's objection."""
    import numpy as np
    from audiolab.voice import read_pcm, write_pcm

    output, answer, mixed = (folder / name for name in ("prompt.wav", "objection.wav", "mixed.wav"))
    renderer.render("Снять.", voice=voice, wav=output)
    renderer.render("Снять не надо.", voice=voice, wav=answer)
    write_pcm(mixed, np.concatenate((-.23 * read_pcm(output), read_pcm(answer))))
    return str(mixed)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--autotest", type=Path, required=True, help="Trusted Skyrim Autotest checkout")
    parser.add_argument("--config", type=Path, default=LAB / "audio.json")
    parser.add_argument("--voice", default="ru_RU-irina-medium")
    parser.add_argument("--all", action="store_true", help="Also run complete commands and an open question")
    args = parser.parse_args()
    sys.path[:0] = [str(LAB), str(args.autotest.resolve() / "development/common/src/main")]
    from skyrim_autotest.speech_broker import Broker, VoiceError

    options = dict(python=Path(sys.executable), config=args.config.resolve())
    with tempfile.TemporaryDirectory() as folder, Broker(LAB, **options) as renderer:
        status = renderer.status()
        check(status.get("speakListen") is True and status["asr"] and status["tts"], "Voice setup incomplete")
        lock = Path(folder) / "listen.lock"
        # With no reply fixture the memory driver returns the prompt itself
        # after one second of silence, well after the configured guard.
        with patch.dict(os.environ):
            os.environ.pop("SPEECHBROKER_TEST_REPLY_WAV", None)
            with Broker(LAB / "tests/loopback", **options, lock=lock) as loop:
                src, dst = memory_endpoints(loop)
                echo = loop.speak_listen("Сделай скриншот.", voice=args.voice, input_id=src,
                                         output_id=dst, echo_guard_ms=250, max_ms=6000)
                check(echo["playback"]["played"] and "utterance" not in echo
                      and echo["listenError"]["code"] == "incomplete" and not lock.exists(),
                      "A delayed copy was accepted or the prompt receipt was lost")
                print("PASS delayed digital copy, playback + incomplete, no utterance")
        if args.all:
            mixed = mixed_reply(renderer, Path(folder), args.voice)
            with patch.dict(os.environ, SPEECHBROKER_TEST_REPLY_WAV=mixed), \
                    Broker(LAB / "tests/loopback", **options, lock=lock) as loop:
                src, dst = memory_endpoints(loop)
                echo = loop.speak_listen("Снять.", voice=args.voice, input_id=src, output_id=dst,
                                         echo_guard_ms=250, max_ms=8000)
                check(echo["playback"]["played"] and "utterance" not in echo
                      and echo["listenError"]["code"] == "incomplete" and not lock.exists(),
                      "Mixed prompt and answer were delivered as player speech")
                print("PASS quieter copy before a separate answer, playback + incomplete, no utterance")
        for index, reference in enumerate(RESPONSES if args.all else RESPONSES[1:2]):
            path = Path(folder) / f"answer-{index}.wav"
            renderer.render(reference, voice=args.voice, wav=path)
            # The real provider above only writes a file. All device requests
            # below are addressed to the isolated memory driver.
            with patch.dict(os.environ, SPEECHBROKER_TEST_REPLY_WAV=str(path)), \
                    Broker(LAB / "tests/loopback", **options, lock=lock) as worker:
                src, dst = memory_endpoints(worker)

                def turn(limit=6000):
                    return worker.speak_listen(PROMPT, voice=args.voice, input_id=src,
                                               output_id=dst, echo_guard_ms=250, max_ms=limit)

                lock.write_bytes(b"other")
                try:
                    turn()
                except VoiceError as error:
                    check(error.code == "busy", "Wrong refusal while reserved")
                else:
                    raise RuntimeError("Overlapping audio permitted")
                check(lock.read_bytes() == b"other", "Foreign reservation changed")
                lock.unlink()
                start = time.monotonic()
                result = turn()
                check(time.monotonic() - start >= .25 and not lock.exists(), "Missing guard or lingering lock")
                check(result["playback"]["played"] and "utterance" in result, "Missing prompt or answer")
                heard = result["utterance"]["text"]
                check(heard.casefold().strip(".?! ") == reference.casefold().strip(".?! "),
                      f"Expected {reference!r}, received {heard!r}")
                empty = turn(500)
                check(empty["playback"]["played"] and empty["listenError"]["code"] == "no_speech"
                      and "utterance" not in empty and not lock.exists(), "Echo, replay or missing receipt")
                print(f"PASS {status['model']} busy, playback + {heard!r}, playback + no_speech")


if __name__ == "__main__":
    main()
