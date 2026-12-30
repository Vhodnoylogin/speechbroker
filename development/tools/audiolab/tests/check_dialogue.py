"""Optional Speech Broker / Skyrim Autotest integration. No live route or audio devices."""
import argparse
from contextlib import contextmanager
import hashlib
from pathlib import Path
import shutil
import statistics
import sys
import tempfile
import time
import wave

LAB = Path(__file__).resolve().parents[1]


def check(condition, message):
    if not condition:
        raise RuntimeError(message)


@contextmanager
def conversation():
    """Autotest provides a disposable 30-second route and simulated process identity."""
    from test_owner_attach import OwnerAttachTests
    from skyrim_autotest.dialogue import Dialogue

    fixture = OwnerAttachTests()
    try:
        fixture.setUp()
        yield Dialogue(fixture.directory, agent=fixture.ingress["binding"])
        check(fixture.bus.next(fixture.executor, fixture.executor_binding)["command"] is None,
              "A transcript reached the game executor")
    finally:
        fixture.doCleanups()


def refuse_cut(session, worker, sample):
    from skyrim_autotest.speech_broker import VoiceError

    try:
        session.submit("wav-" + sample.stem, worker=worker, wav=sample)
    except VoiceError as error:
        check(error.code == "incomplete", "Unexpected error for cut speech")
    else:
        raise RuntimeError(f"Partial speech submitted from {sample.name}")
    check(session.take()["status"] == "waiting", "Spurious message")


def resumed_speech(worker, question):
    """Compare two clipped endings against the complete two-phrase turn."""
    from test_owner_text import Terminal

    def pcm(path):
        with wave.open(str(path), "rb") as source:
            check(source.getparams()[:3] == (1, 2, 16000), "Expected PCM16 at 16 kHz")
            return source.readframes(source.getnframes())

    first = pcm(question)
    second = pcm(LAB / "takes/door-closed.wav")
    cut, quiet, whole = (question.with_name(name + ".wav") for name in ("resumed", "room", "whole"))
    # 720 ms includes the recorded lead and the beginning of “Закрой”.
    onset = 720 * 16 * 2
    check(len(second) > onset, "Expected the complete door recording")
    room = pcm(LAB / "takes/silence.wav")[:400 * 16 * 2]
    check(len(room) == 400 * 16 * 2 and any(room), "Missing room tone")
    for path, suffix in ((cut, second[:onset]), (quiet, second[:onset] + room), (whole, second)):
        with wave.open(str(path), "wb") as out:
            out.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
            out.writeframes(first + suffix)
    with conversation() as session:
        refuse_cut(session, worker, cut)
        refuse_cut(session, worker, quiet)
        ack = session.submit("wav-whole", worker=worker, wav=whole)
        item = session.take()
        words = item["text"].casefold().translate(str.maketrans("", "", ".?!,")).split()
        check(item["kind"] == "asr.final" and item["commandId"] == ack["commandId"]
              and words == "проверка связи закрой дверь".split()
              and item["metadata"]["wavSha256"] == hashlib.sha256(whole.read_bytes()).hexdigest(),
              "Lost part of a complete turn after a cut")
        answered = session.reply(item["commandId"], item["claimId"], "Сообщение принято.", True)
        check(answered["actionId"] is None
              and session.receive(item["commandId"], 0, stream=Terminal())["status"] == "displayed"
              and session.take()["status"] == "waiting",
              "Unexpected action or repeated turn")


def followups(session, worker, folder, terminal):
    """Continue after a cut without issuing a game command or playing audio."""
    text = "Продолжим текстом."
    first = session.submit("text-after-cut", text=text)
    duplicate = session.submit("text-after-cut", text=text)
    check(duplicate["duplicate"] and first["commandId"] == duplicate["commandId"],
          "Retry created a new text turn")
    turn = session.take()
    check(turn["kind"] == "text" and turn["text"] == text and turn["commandId"] == first["commandId"],
          "Text follow-up was not delivered")

    def close(item):
        reply = "Сообщение принято."
        answer = session.reply(item["commandId"], item["claimId"], reply, True)
        check(answer["actionId"] is None, "Dialogue-only response issued a game action")
        output = terminal()
        received = session.receive(item["commandId"], 0, stream=output)
        check(received["status"] == "displayed" and output.getvalue().count(reply) == 1,
              "Follow-up answer was not displayed exactly once")
        check(session.take()["status"] == "waiting", "Duplicate follow-up")

    close(turn)
    # The same imperative recording can represent two different user turns.
    # Neither the waveform nor the recognized text is an execution request.
    take = folder / "повтор.wav"
    shutil.copyfile(LAB / "takes/door-closed.wav", take)
    digest = hashlib.sha256(take.read_bytes()).hexdigest()
    ids = {turn["commandId"]}
    for event in ("door-first", "door-second"):
        ack = session.submit(event, worker=worker, wav=take)
        item = session.take()
        check(not ack["duplicate"] and item["commandId"] == ack["commandId"]
              and item["commandId"] not in ids, "Distinct utterances were merged")
        ids.add(item["commandId"])
        check(item["kind"] == "asr.final" and item["text"].casefold().strip(".!? ") == "закрой дверь"
              and item["metadata"]["wavSha256"] == digest, "Recorded turn lost its text or origin")
        close(item)


def measure_client(worker, welcome, folder):
    """Wall time at the Autotest client, after warmup, without submitting dialogue."""
    elapsed = []
    duration_ms = 0
    for name in ("address", "door-closed", "command-question", "noisy-door",
                 "mentioned", "two-commands", "long-command"):
        # Autotest accepts only external audio. Copy before starting the clock.
        take = folder / (name + ".wav")
        shutil.copyfile(LAB / "takes" / take.name, take)
        start = time.perf_counter()
        result = worker.transcribe(take)
        elapsed.append((time.perf_counter() - start) * 1000)
        take.unlink()
        check(result["final"] and result["audioMs"] > 0, "Missing measured final for " + name)
        duration_ms += result["audioMs"]
    threads = welcome.get("cpuThreads")
    budget = f"cpuThreads {threads}, " if threads is not None else ""
    print(f"{welcome['model']} on {welcome['device']}, {budget}warmup {welcome['elapsedMs']} ms, "
          f"{len(elapsed)} recordings, {duration_ms} ms of audio, "
          f"median {statistics.median(elapsed):.0f} ms, max {max(elapsed):.0f} ms, "
          f"real-time factor {sum(elapsed) / duration_ms:.2f}")


def negation_edits(reference, heard):
    """Check the positions of both Russian markers and separately measure spelling."""
    from audiolab.calibrate import wer, words
    from dialogue_examples import marker_positions

    target, actual = words(reference), words(heard)
    expected = marker_positions(reference)
    check(expected and marker_positions(heard) == expected, "Missing, added or displaced negation")
    edits = round(wer(reference, heard) * len(target))
    check(len(actual) == len(target) and edits <= 1, "Too little context remained around the negation")
    return edits


def ask_again(session, item):
    """A doubtful reading needs exactly one clarification and no game action."""
    from test_owner_text import Terminal

    prompt = "Повторите, пожалуйста."
    answer = session.reply(item["commandId"], item["claimId"], prompt, True)
    terminal = Terminal()
    check(answer["actionId"] is None
          and session.receive(item["commandId"], 0, stream=terminal)["status"] == "displayed"
          and session.receive(item["commandId"], 0, stream=terminal)["status"] == "already-delivered"
          and terminal.getvalue().count(prompt) == 1 and session.take()["status"] == "waiting",
          "Expected one clarification and no game action")


def negated_listen(worker, play, input_id, lock):
    """Send a Russian prohibition through the memory driver and the live capture path."""
    from skyrim_autotest.speech_broker import VoiceError

    command = "Не закрывай дверь."
    check(play(command, 30)["played"] and not lock.exists(), "Could not stage the negative turn")
    with conversation() as session:
        try:
            session.submit("cut-prohibition", worker=worker, input_id=input_id, max_ms=1650)
        except VoiceError as exc:
            check(exc.code == "incomplete", "Unexpected result for an interrupted prohibition")
        else:
            raise RuntimeError("An interrupted prohibition became a final turn")
        check(session.take()["status"] == "waiting" and not lock.exists(),
              "Interrupted prohibition reached the agent or kept the lease")
        check(play(command, 10)["played"] and not lock.exists(), "Could not stage a fresh prohibition")
        ack = session.submit("negated-live", worker=worker, input_id=input_id)
        item = session.take()
        check(item["status"] == "delivered" and item["kind"] == "asr.final"
              and item["commandId"] == ack["commandId"], "Live prohibition failed to arrive")
        meta = item["metadata"]
        check(meta["provider"] == "speech-broker-v1" and meta["utteranceId"] and not lock.exists()
              and 500 < meta["startMs"] < meta["endMs"] <= meta["audioMs"], "Live timing or lease lost")
        edits = negation_edits(command, item["text"])
        ask_again(session, item)
    print(f"Negation preserved via simulated live capture, cut refused, word edits={edits}")


def negated_turns(worker, voice, folder):
    """Submit the original human recording and one synthetic command as separate WAV events."""
    original = LAB / "takes/inside-word.wav"
    reference = original.with_suffix(".txt").read_text(encoding="utf-8-sig").strip()
    recorded = folder / original.name
    shutil.copyfile(original, recorded)
    target = folder / "запрет.wav"
    command = "Не закрывай дверь."
    rendered = worker.render(command, voice=voice, wav=target)
    check(rendered["sha256"] == hashlib.sha256(target.read_bytes()).hexdigest(), "Synthetic WAV changed")
    for label, path, expected in (("recorded", recorded, reference), ("synthetic", target, command)):
        with wave.open(str(path), "rb") as clip:
            rate = clip.getframerate()
            duration = (clip.getnframes() * 1000 + rate - 1) // rate
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        with conversation() as session:
            ack = session.submit("negated-" + label, worker=worker, wav=path)
            item = session.take()
            check(item["status"] == "delivered" and item["kind"] == "asr.final"
                  and item["commandId"] == ack["commandId"], "Negative turn was not delivered")
            meta = item["metadata"]
            check(meta["wavSha256"] == digest and meta["audioMs"] == duration
                  and 0 <= meta["startMs"] < meta["endMs"] <= duration, "WAV identity or timing mismatch")
            edits = negation_edits(expected, item["text"])
            ask_again(session, item)
        print(f"Negation preserved in {label} dialogue, {duration} ms, word edits={edits}")


def negated_edges(worker, folder, *, sweep=False):
    """Move a short recorded command across two seconds with silence alone."""
    source = LAB / "takes/inside-word.wav"
    reference = source.with_suffix(".txt").read_text(encoding="utf-8-sig").strip()
    with wave.open(str(source), "rb") as wav:
        check(wav.getparams()[:3] == (1, 2, 16000), "Expected mono PCM16 at 16 kHz")
        count = wav.getnframes()
        pcm = wav.readframes(count)
        check(0 < count < 32000 and len(pcm) == 2 * count, "Expected a complete short recording")
    additions = [(0, 32000 - count), (0, 32001 - count), (0, 16 * 1600),
                 (16 * 800, 0), (16 * 800, 16 * 1600)]
    if sweep:
        # Move each utterance within one millisecond without changing
        # its length. The last case above already covers the long zero shift.
        additions.extend((i, 16 - i) for i in range(16))
        additions.extend((16 * 800 + i, 16 * 1600 - i) for i in range(1, 16))
    else:
        additions.extend(((1, 15), (13, 3), (16 * 800 + 11, 16 * 1600 - 11)))
    errors = 0
    for index, (lead, tail) in enumerate(additions):
        target = folder / f"edge-{index}.wav"
        with wave.open(str(target), "wb") as wav:
            wav.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
            wav.writeframes(bytes(2 * lead) + pcm + bytes(2 * tail))
        digest = hashlib.sha256(target.read_bytes()).hexdigest()
        answer = worker.transcribe(target)
        duration = (lead + count + tail + 15) // 16
        check(answer["audioMs"] == duration and hashlib.sha256(target.read_bytes()).hexdigest() == digest,
              "Padded recording changed in transit")
        check(0 <= answer["startMs"] < answer["endMs"] <= duration
              and answer["startMs"] < (lead + count + 15) // 16 and answer["endMs"] > lead // 16,
              "Missing offset or invalid timing on a padded recording")
        errors += negation_edits(reference, answer["text"])
        target.unlink()
    print(f"Negation preserved with {len(additions)} silent boundaries, word edits={errors}")


def continuous_speech(worker, voice, target):
    """Send the short test phrases as one WAV across the 30-second ASR window."""
    from audiolab.calibrate import wer, words
    from dialogue_examples import DIALOGUE, negations

    reference = " ".join(DIALOGUE)
    rendered = worker.render(reference, voice=voice, wav=target)
    check(hashlib.sha256(target.read_bytes()).hexdigest() == rendered["sha256"],
          "Continuous speech receipt does not match the WAV")
    # Broker checks the ordered segment times and joined text on the wire.
    result = worker.transcribe(target)
    check(result["audioMs"] == rendered["audioMs"] and result["startMs"] < 30000 < result["endMs"],
          "Continuous speech did not span the decoder window")
    text = result["text"]
    received = words(text)
    head, tail = words(DIALOGUE[0]), words(DIALOGUE[-1])
    check(received[:len(head)] == head and received[-len(tail):] == tail,
          "Continuous speech lost its first or last phrase")
    check(negations(text) == negations(reference), "Continuous speech changed a negation")
    # Report lexical accuracy separately. The decoder may split a sentence
    # at an unexpected point or put several sentences in one segment.
    size = len(words(reference))
    edits = round(wer(reference, text) * size)
    ordered = 0
    rest = " " + " ".join(received) + " "
    for phrase in DIALOGUE:
        _, match, suffix = rest.partition(" " + " ".join(words(phrase)) + " ")
        if match:
            ordered += 1
            rest = " " + suffix
    print(f"PASS continuous WAV {result['audioMs']} ms, {len(result['segments'])} segments, "
          f"{ordered}/{len(DIALOGUE)} exact phrases in order, {edits}/{size} word edits, "
          "first and last phrases and literal negations preserved")


def simulated_turns(args):
    """Use normal subprocess pipes, a disposable bus and an in-memory audio driver."""
    from test_owner_text import Terminal
    from skyrim_autotest.speech_broker import Broker, VoiceError

    wrapper = Path(__file__).resolve().parent / "loopback"
    with tempfile.TemporaryDirectory() as folder:
        lock = Path(folder) / "listen.lock"
        with Broker(wrapper, python=Path(sys.executable), config=args.config.resolve(), lock=lock) as worker:
            endpoints = worker.devices()
            source, = endpoints["inputs"]
            sink, = endpoints["outputs"]
            check(source["name"] == sink["name"] == "Speech Broker memory test [Windows WASAPI]",
                  "Expected only the test driver")
            ready = worker.warmup()
            check(ready["asr"] and ready["tts"], "Missing local voice models")
            question = "Проверка связи."
            reply = "Пожалуйста, повтори вопрос."

            def play(text, seconds):
                return worker.render(text, voice=args.voice, output_id=sink["id"], seconds=seconds)

            # Fill the simulated input once, before starting the short-lived session.
            check(play(question, 60)["played"] and not lock.exists(), "Test recording unavailable")
            with conversation() as session:
                lock.write_bytes(b"other listener")
                try:
                    session.submit("busy", worker=worker, input_id=source["id"])
                except VoiceError as error:
                    check(error.code == "busy", "Busy input was not respected")
                else:
                    raise RuntimeError("Audio captured while busy")
                check(lock.read_bytes() == b"other listener" and session.take()["status"] == "waiting",
                      "Lost another listener's lock or submitted a busy turn")
                lock.unlink()

                # The simulated stream has one second of lead-in. End it
                # during the question, before any closing pause is possible.
                def short_listen():
                    return session.submit("cut-live", worker=worker, input_id=source["id"], max_ms=1800)

                try:
                    short_listen()
                except VoiceError as error:
                    check(error.code == "incomplete", "Wrong result for interrupted capture")
                else:
                    raise RuntimeError("Interrupted capture submitted a partial question")
                check(not lock.exists() and session.take()["status"] == "waiting",
                      "Interrupted capture kept the lock or submitted speech")
                try:
                    short_listen()
                except FileExistsError:
                    pass
                else:
                    raise RuntimeError("An interrupted event was captured again")
                session.submit("fallback", text="Продолжим текстом.")
                typed = session.take()
                check(typed["kind"] == "text", "Text fallback after busy failed")
                session.reply(typed["commandId"], typed["claimId"], "Да.", True)
                check(session.receive(typed["commandId"], 0, stream=Terminal())["status"] == "displayed",
                      "Text fallback was not displayed")

                def listen():
                    return session.submit("memory", worker=worker, input_id=source["id"], speech=True)

                # A fresh event needs fresh speech after the interrupted turn.
                check(play(question, 10)["played"] and not lock.exists(), "Could not replace the cut input")
                ack = listen()
                try:
                    listen()
                except FileExistsError:
                    pass
                else:
                    raise RuntimeError("Capture retried for the same event")
                item = session.take()
                meta = item["metadata"]
                check(item["commandId"] == ack["commandId"] and item["kind"] == "asr.final"
                      and item["text"].casefold().strip(".!? ") == question.casefold().strip(".!? ")
                      and meta["provider"] == "speech-broker-v1" and meta["utteranceId"]
                      and 500 < meta["startMs"] < meta["endMs"] <= meta["audioMs"]
                      and not lock.exists(), "Voice turn or timing lost")
                key = item["commandId"]
                answer = session.reply(key, item["claimId"], reply, True)
                check(answer["actionId"] is None, "Speech triggered a game action")
                receipt = session.receive(key, 0, render=play)
                check(receipt["status"] == "played" and receipt["ownerHeard"] == "unconfirmed",
                      "Playback must not imply that the player heard the reply")
                check(session.receive(key, 0, render=play)["status"] == "already-delivered"
                      and session.take()["status"] == "waiting", "Repeated speech or delivery")
            # An explicit test read, after the simulated dialogue is closed.
            heard = worker.listen(source["id"])
            check(heard["text"].casefold().strip(".!? ") == reply.casefold().strip(".!? ")
                  and not lock.exists(), "Looped response did not match the reply")
            print(f"PASS {ready['model']} simulated endpoints via v1, busy and cut to text to voice, "
                  "one final and one answer, hearing unconfirmed, no game action")
            if args.negation:
                negated_listen(worker, play, source["id"], lock)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--autotest", type=Path, required=True,
                        help="Trusted Skyrim Autotest source checkout with the Polygon dialogue tests")
    parser.add_argument("--config", type=Path, default=LAB / "audio.json")
    parser.add_argument("--voice", default="ru_RU-irina-medium")
    parser.add_argument("--measure", action="store_true", help="Also time seven local WAVs via the warm client")
    parser.add_argument("--loopback", action="store_true", help="Also exercise simulated endpoints over v1")
    parser.add_argument("--long", action="store_true", help="Also check one continuous WAV over 30 seconds")
    parser.add_argument("--negation", nargs="?", const="sampled", choices=("sampled", "all"),
                        help="Check two negative WAV turns and eight or all 36 silence variants")
    args = parser.parse_args()
    common = args.autotest.resolve() / "development/common/src"
    sys.path[:0] = [str(common / "main"), str(common / "test/tests"), str(LAB), str(LAB / "tests")]
    from test_owner_text import Terminal
    from skyrim_autotest.speech_broker import Broker, VoiceError

    with tempfile.TemporaryDirectory() as folder, Broker(
            LAB, python=Path(sys.executable), config=args.config.resolve()) as worker:
        welcome = worker.warmup()
        check(welcome["asr"] and welcome["tts"], "Both local models required")
        if args.measure:
            measure_client(worker, welcome, Path(folder))
        question = Path(folder) / "вопрос.wav"
        answer = Path(folder) / "ответ.wav"
        audio = worker.render("Проверка связи.", voice=args.voice, wav=question)
        with conversation() as session:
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
            cut = Path(folder) / "cut.wav"
            shutil.copyfile(LAB / "takes/door-unfinished.wav", cut)
            refuse_cut(session, worker, cut)
            # A conventional reader can silently use just the first data
            # chunk. The worker must refuse the whole ambiguous recording.
            split = Path(folder) / "split.wav"
            wav = question.read_bytes()
            check(wav[36:40] == b"data", "Unexpected synthesis header")
            payload = wav[8:] + wav[36:]
            split.write_bytes(b"RIFF" + len(payload).to_bytes(4, "little") + payload)
            try:
                session.submit("wav-split", worker=worker, wav=split)
            except VoiceError as error:
                check(error.code == "invalid_request", "Unexpected error for split recording")
            else:
                raise RuntimeError("Partial recording submitted")
            check(session.take()["status"] == "waiting", "Partial message reached the dialogue")
            followups(session, worker, Path(folder), Terminal)
        resumed_speech(worker, question)
        # Auditing the synthesized answer is not part of the conversation.
        # Keep the test fixture's original 30-second session for player turns.
        check(worker.transcribe(answer)["text"].casefold().strip(".!? ") == reply.casefold().strip(".!? "),
              "Spoken response mismatch")
        print(f"PASS {welcome['model']} {welcome['device']} dialogue, three cuts and split refused, "
              "whole turn delivered, text recovery, "
              "two recorded turns, no replay or game command, "
              f"reply WAV SHA256 {hashlib.sha256(answer.read_bytes()).hexdigest()}")
        if args.negation:
            negated_turns(worker, args.voice, Path(folder))
            negated_edges(worker, Path(folder), sweep=args.negation == "all")
        if args.long:
            continuous_speech(worker, args.voice, Path(folder) / "длинная.wav")
    if args.loopback:
        simulated_turns(args)


if __name__ == "__main__":
    main()
