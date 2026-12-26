"""Optional Speech Broker / Skyrim Autotest integration. No live route or audio devices."""
import argparse
import hashlib
from pathlib import Path
import shutil
import sys
import tempfile

LAB = Path(__file__).resolve().parents[1]


def check(condition, message):
    if not condition:
        raise RuntimeError(message)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--autotest", type=Path, required=True,
                        help="Trusted Skyrim Autotest source checkout with the Polygon dialogue tests")
    parser.add_argument("--config", type=Path, default=LAB / "audio.json")
    parser.add_argument("--voice", default="ru_RU-irina-medium")
    args = parser.parse_args()
    common = args.autotest.resolve() / "development/common/src"
    sys.path[:0] = [str(common / "main"), str(common / "test/tests")]
    from test_owner_attach import OwnerAttachTests
    from test_owner_text import Terminal
    from skyrim_autotest.dialogue import Dialogue
    from skyrim_autotest.speech_broker import Broker, VoiceError

    with tempfile.TemporaryDirectory() as folder, Broker(
            LAB, python=Path(sys.executable), config=args.config.resolve()) as worker:
        welcome = worker.warmup()
        check(welcome["asr"] and welcome["tts"], "Both local models required")
        question = Path(folder) / "вопрос.wav"
        answer = Path(folder) / "ответ.wav"
        audio = worker.render("Проверка связи.", voice=args.voice, wav=question)
        # The fixture creates a disposable SQLite bus and simulates process
        # identity. It has no connection to any existing game or agent.
        fixture = OwnerAttachTests()
        try:
            fixture.setUp()
            session = Dialogue(fixture.directory, agent=fixture.ingress["binding"])
            ack = session.submit("wav-one", worker=worker, wav=question, speech=True)
            item = session.take()
            check(item["status"] == "delivered" and item["kind"] == "asr.final"
                  and item["commandId"] == ack["commandId"], "Utterance was not delivered")
            check(item["text"].casefold().strip(".!? ") == "проверка связи", "Transcript mismatch")
            check(item["metadata"]["audioMs"] == audio["audioMs"]
                  and item["metadata"]["wavSha256"] == audio["sha256"], "WAV provenance mismatch")
            cmd = item["commandId"]
            reply = "Пожалуйста, повтори вопрос."
            result = session.reply(cmd, item["claimId"], reply, True)
            check(result["actionId"] is None, "Unexpected game action")
            terminal = Terminal()
            for expected in ("displayed", "already-delivered"):
                state = session.receive(cmd, 0, stream=terminal)
                check(state["status"] == expected, f"Text delivery expected {expected}, got {state}")
            check(terminal.getvalue().count(reply) == 1, "Reply text differs")
            rendered = []

            def render(text, seconds):
                rendered.append(text)
                return worker.render(text, voice=args.voice, wav=answer, seconds=seconds)

            spoken = session.receive(cmd, 0, render=render)
            check(spoken["status"] == "synthesized" and spoken["ownerHeard"] == "unconfirmed",
                  "File delivery was not acknowledged correctly")
            check(session.receive(cmd, 0, render=render)["status"] == "already-delivered"
                  and rendered == [reply], "Repeated or altered synthesis")
            check(worker.transcribe(answer)["text"].casefold().strip(".!? ") == reply.casefold().strip(".!? "),
                  "Spoken response mismatch")

            cut = Path(folder) / "cut.wav"
            shutil.copyfile(LAB / "takes/door-unfinished.wav", cut)
            try:
                session.submit("wav-cut", worker=worker, wav=cut)
            except VoiceError as error:
                check(error.code == "incomplete", "Unexpected error for cut speech")
            else:
                raise RuntimeError("Cut speech submitted")
            check(session.take()["status"] == "waiting", "Spurious message")
            check(fixture.bus.next(fixture.executor, fixture.executor_binding)["command"] is None,
                  "A transcript reached the game executor")
            print(f"PASS {welcome['device']} dialogue, no replay or game command, cut rejected, "
                  f"reply WAV SHA256 {hashlib.sha256(answer.read_bytes()).hexdigest()}")
        finally:
            fixture.doCleanups()


if __name__ == "__main__":
    main()
