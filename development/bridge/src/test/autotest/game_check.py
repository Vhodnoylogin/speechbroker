"""Prepare a WAV, local CPU settings and a scenario without launching a game."""
import argparse
import io
import json
from pathlib import Path
import re
import wave

DEVELOPMENT = Path(__file__).resolve().parents[4]
TAKE = DEVELOPMENT / "tools" / "audiolab" / "takes" / "door-closed.wav"
RECORDED = TAKE.with_name("inside-word.wav")
TURN_GAP_SECONDS = 6
FRAME_SAMPLES = 320  # 20 ms at 16 kHz
BYTES_PER_SECOND = 16000 * 2


def full_observer(source):
    """Supply competing hints through the test observer without entering the auction."""
    from runpy import run_path

    examples = run_path(str(DEVELOPMENT / "tools/audiolab/tests/dialogue_examples.py"))
    phrases = [s for pair in examples["CHECK_PAIRS"][:18] for s in pair]
    phrases.append(examples["CHECK_CONTROLS"][0])
    # The two bidding subscribers already supply three distinct commands.
    hints = [s.lower().rstrip(".!?") for s in phrases]
    if len(set(hints)) != 37 or not all(re.fullmatch(r"[а-яё ]+", s) for s in hints):
        raise ValueError("Check the 37 test hints before compiling")
    marker = b'    SpeechBroker.Declare("DemoObserver", 0, true)'
    if source.count(marker) != 1 or not source.startswith(b"\xef\xbb\xbf"):
        raise ValueError("Expected one UTF-8 demo observer declaration")
    lines = ["    string[] hints = new string[37]"]
    lines.extend(f'    hints[{i}] = "{word}"' for i, word in enumerate(hints))
    lines.append('    SpeechBroker.RegisterVocabulary("DemoObserver", hints)')
    eol = b"\r\n" if b"\r\n" in source else b"\n"
    return source.replace(marker, marker + eol + eol.join(s.encode("utf-8") for s in lines))


def papyrus_sources(*, full_vocabulary=False):
    """Build nonmodal copies. Keep the BOM, line endings and bidding code intact."""
    files = {}
    dialogs = {}
    modal = re.compile(rb"^([ \t]*)Debug\.MessageBox\(", re.MULTILINE | re.IGNORECASE)
    for component in ("bridge", "subscribers/demo"):
        for source in sorted((DEVELOPMENT / component / "papyrus").glob("*.psc")):
            if source.name in files:
                raise ValueError(f"Duplicate Papyrus script {source.name}")
            body = source.read_bytes()
            if component == "subscribers/demo":
                body, count = modal.subn(rb"\1Debug.Trace(", body)
                if count:
                    dialogs[source.stem] = count
            files[source.name] = body
    if not {"SpeechBroker.psc", "SpeechBrokerQuest.psc"} <= files.keys():
        raise ValueError("Missing bridge scripts")
    if dialogs != {"SpeechBrokerDemoGreedy": 2, "SpeechBrokerDemoObserver": 3,
                   "SpeechBrokerDemoShared": 2}:
        raise ValueError("Check demo dialogs before running unattended")
    if full_vocabulary:
        name = "SpeechBrokerDemoObserver.psc"
        files[name] = full_observer(files[name])
    return files


def cpu_settings(model="small"):
    """Derive replay-only inputs from the real defaults, never from a player's files."""
    def read(name):
        return json.loads((DEVELOPMENT / name).read_text(encoding="utf-8-sig"))

    bridge = read("bridge/config/speechbroker.default.json")
    bridge["language"] = "russian"
    bridge["adapters"]["listen"] = True
    bridge["log"].update(level="info", speechText=False)

    voice = read("adapter-voice/speechbroker-voice.json")
    voice["language"] = "russian"
    capture = voice["ears"]["capture"]
    capture.update(source="file", file="speech-test.wav", filePaced=True, fileLoop=False)
    capture["device"].update(allowDefault=False, input=[])
    voice["models"]["arbiter"]["logSpeechText"] = False
    voice["models"]["allow"].update(attached=False, remote=False, inProcess=False, child=True)

    if model not in ("small", "turbo"):
        raise ValueError("Expected small or turbo")
    small = read("model-whisper-ru/models/whisper-ru-small.json")
    turbo = read("model-whisper-ru/models/whisper-ru.json")
    small.update(enabled=model == "small", shimLanguage="russian")
    turbo.update(enabled=model == "turbo", shimLanguage="russian")
    if model == "small":
        # The legacy Small diagnostic allows a queued interim and final.
        small.update(budgetMs=8000, requireSums=True)
        small["child"].update(device="cpu", threads=4)
    else:
        # Preserve Turbo's release deadline and thread selection.
        turbo["child"].update(device="cpu")
        turbo["requireSums"] = True
    return {"speechbroker.json": bridge, "speechbroker-voice.json": voice,
            "whisper-ru-small.json": small, "whisper-ru.json": turbo}


def samples_from(path):
    with wave.open(str(path), "rb") as clip:
        if (clip.getparams()[:3] != (1, 2, 16000) or not 0 < clip.getnframes() <= 16000 * 10
                or clip.getcomptype() != "NONE"):
            raise ValueError("Expected a materialized mono PCM16/16 kHz recording")
        samples = clip.readframes(clip.getnframes())
        if len(samples) != 2 * clip.getnframes():
            raise ValueError("Incomplete recording")
        return samples


def encode_wav(samples):
    stream = io.BytesIO()
    with wave.open(stream, "wb") as out:
        out.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
        out.writeframes(samples)
    return stream.getvalue()


def worker_samples(path):
    """Use one complete WAV produced by the worker, with no trailing chunks."""
    samples = samples_from(path)
    if path.stat().st_size != 44 + len(samples) or path.read_bytes() != encode_wav(samples) or not any(samples):
        raise ValueError("Invalid voice worker WAV")
    return samples


def recording_bytes(lead_seconds, turns=1, radio=None, *, negative=None, recorded_phase=None):
    """Provide time for a fresh world, Papyrus registration and model startup."""
    if (turns not in (1, 2, 3, 4) or not 5 <= lead_seconds <= 120
            or (negative is not None) != (turns >= 3) or (turns >= 3 and radio is None)
            or (turns == 1 and radio is not None)):
        raise ValueError("Invalid test recording length")
    if recorded_phase is not None and (turns != 4 or type(recorded_phase) is not int
                                       or not 0 <= recorded_phase < FRAME_SAMPLES):
        raise ValueError("Expected one sample position within a four-turn replay block")
    door = samples_from(TAKE)
    clips = [door] * turns if radio is None else [door, radio]
    if negative is not None:
        clips.insert(1, negative)
    if turns == 4:
        clips.insert(1, samples_from(RECORDED))
    gap = BYTES_PER_SECOND * TURN_GAP_SECONDS
    if recorded_phase is None:
        speech = bytes(gap).join(clips)
    else:
        # Move only the human recording within its two surrounding pauses.
        # Keep all other onsets and the total number of samples unchanged.
        shift = 2 * (recorded_phase - (len(door) // 2) % FRAME_SAMPLES)
        speech = (door + bytes(gap + shift) + clips[1] + bytes(gap - shift)
                  + negative + bytes(gap) + radio)
    return encode_wav(bytes(BYTES_PER_SECOND * lead_seconds) + speech + bytes(BYTES_PER_SECOND * 3))


def recording(target, lead_seconds, turns=1):
    data = recording_bytes(lead_seconds, turns)
    with target.open("xb") as stream:
        stream.write(data)


def scenario(edition, lead_seconds, turns=1, *, radio=False, paused=False):
    if (radio and turns not in (2, 3, 4)) or (not radio and turns not in (1, 2)):
        raise ValueError("The radio check must close a replay of two to four turns")
    vr = edition == "vr"
    cell = "RealmLorkhan" if vr else "QASmoke"
    plan = {"schemaVersion": 1, "name": "Speech Broker native WAV and Papyrus",
            "cell": cell, "requireSaveCustody": True, "steps": []}
    if vr:
        plan["startMode"] = "new-game"
    steps = plan["steps"]
    steps.append({"name": "Verify the playable world", "tool": "inspect", "args": {"kind": "scene"},
                  "assert": [{"path": "playerLoaded", "equals": True},
                             {"path": "cell.editorId", "equals": cell}]})

    def read(name, selector, rules, timeout=None, **fields):
        step = {"name": name, "tool": "platform", "args": {"operation": "world.read",
                "request": {"observation": f"speech.{selector}", **fields}}, "assert": rules}
        if timeout:
            step.update(poll=True, guardWorld=True, timeout=timeout)
        steps.append(step)

    read("Check bridge and selected ASR", "broker.status", [
        {"path": "speech.broker.available", "equals": True},
        {"path": "speech.broker.interfaceVersion", "equals": 3},
        {"path": "speech.broker.adapters", "contains": "voice"},
        {"path": "speech.broker.asrSource", "equals": "" if paused else "voice"}])
    read("Wait for demo subscribers", "subscribers", [
        {"path": "speech.subscribers.namespaces", "contains": name}
        for name in ("DemoGreedy", "DemoShared")], 20)
    if not paused:
        read("Check the registered language", "vocabulary", [
            {"path": "speech.vocabulary.comparison", "equals": "закрой дверь"}],
            key="$SPEECHBROKERDEMO_WORD_DOOR")
    if radio:
        read("Check the common phrase", "vocabulary", [
            {"path": "speech.vocabulary.comparison", "equals": "проверка связи"}],
            key="$SPEECHBROKERDEMO_WORD_RADIOCHECK")
    steps.append({"name": "Request one delivery check", "tool": "platform",
                  "args": {"operation": "object.perform", "request": {
                      "action": "speech.event_roundtrip.request", "target": "speech-broker", "count": 1}},
                  "assert": [{"path": "speech.events.roundtripRequested", "equals": True}]})
    read("Wait for the matching Papyrus answer", "event_roundtrip",
         [{"path": "speech.events.roundtripCompleted", "equals": True}], 10)
    if paused:
        plan["name"] = "Speech Broker installed with listening paused"
        return plan
    scope = {"first": 1, "last": 4}
    timeout = lead_seconds + 12 + (turns - 1) * (TURN_GAP_SECONDS + 10)
    if radio:
        # Only the two controls earn awards. The verifier independently
        # checks the text and settled no-bid outcome of each prohibition.
        read("Wait for two completed awards", "bid_outcomes",
             [{"path": "speech.auction.awardedCount", "equals": 2}], timeout,
             idRange=scope, subscriberNamespaces=["DemoGreedy", "DemoShared"])
    else:
        match = {"idRange": scope, "namespace": "DemoGreedy", "minimumVocabularyScoreExclusive": 0.5}
        read("Recognize each recorded command", "door_recognition",
             [{"path": "speech.recognition.doorTextCount", "equals": turns}], timeout, **match)
        read("Require a winning bid from Papyrus", "door_awards",
             [{"path": "speech.auction.doorGreedyAwardCount", "equals": turns}], 10, **match)
    title = {3: "Inspect all three utterances", 4: "Inspect all four utterances"}
    read(title.get(turns, "Inspect the winning utterances"), "utterances",
         [{"path": "speech.utterances.records", "type": "array"}], idRange=scope)
    return plan


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--edition", choices=("se", "vr"), required=True)
    parser.add_argument("--output", type=Path, required=True, help="New test input directory")
    parser.add_argument("--model", choices=("small", "turbo"), default="small")
    parser.add_argument("--lead-seconds", type=int, default=55)
    parser.add_argument("--turns", type=int, choices=(1, 2, 3, 4), default=1,
                        help="Four adds the unchanged human recording before the synthesized prohibition")
    parser.add_argument("--radio-wav", type=Path, help="End with Polygon's radio self-test")
    parser.add_argument("--negative-wav", type=Path, help="Insert 'Не закрывай дверь.' before the radio check")
    parser.add_argument("--recorded-phase", type=int,
                        help="Place the human prohibition at sample 0–319 within a 20 ms capture block")
    parser.add_argument("--papyrus", action="store_true", help="Also prepare test-only sources in psc/")
    parser.add_argument("--full-vocabulary", action="store_true",
                        help="Give the non-bidding test observer 37 extra phrases in its source")
    args = parser.parse_args()
    if args.full_vocabulary and not args.papyrus:
        parser.error("--full-vocabulary needs --papyrus to generate the test observer")
    if not 5 <= args.lead_seconds <= 120:
        parser.error("Use a lead of 5 to 120 seconds")
    if args.turns >= 3 and not (args.radio_wav and args.negative_wav):
        parser.error("Three and four turns require --negative-wav and --radio-wav")
    if args.negative_wav and args.turns < 3:
        parser.error("--negative-wav requires --turns 3 or 4")
    if args.radio_wav and args.turns == 1:
        parser.error("--radio-wav requires --turns 2, 3 or 4")
    documents = cpu_settings(args.model)
    if args.recorded_phase is not None:
        if args.turns != 4 or not 0 <= args.recorded_phase < FRAME_SAMPLES:
            parser.error("--recorded-phase requires four turns and a sample position from 0 to 319")
        documents["recorded-phase.json"] = args.recorded_phase
    documents["scenario.json"] = scenario(args.edition, args.lead_seconds, args.turns, radio=bool(args.radio_wav))
    scripts = papyrus_sources(full_vocabulary=args.full_vocabulary) if args.papyrus else {}
    # Resolve the large-file dependency before creating anything on disk.
    try:
        radio = worker_samples(args.radio_wav) if args.radio_wav else None
        negative = worker_samples(args.negative_wav) if args.negative_wav else None
        wav = recording_bytes(args.lead_seconds, args.turns, radio, negative=negative,
                              recorded_phase=args.recorded_phase)
    except (FileNotFoundError, EOFError, wave.Error, ValueError):
        parser.error("Expected a materialized Git LFS door take and worker WAVs in mono PCM16 at 16 kHz")
    args.output.mkdir(parents=True, exist_ok=False)
    for name, samples in (("radio-check.wav", radio), ("negative-check.wav", negative)):
        if samples is not None:
            with (args.output / name).open("xb") as stream:
                stream.write(encode_wav(samples))
    with (args.output / "speech-test.wav").open("xb") as stream:
        stream.write(wav)
    if scripts:
        (args.output / "psc").mkdir()
        for name, body in scripts.items():
            with (args.output / "psc" / name).open("xb") as stream:
                stream.write(body)
    for name, document in documents.items():
        with (args.output / name).open("x", encoding="utf-8") as stream:
            json.dump(document, stream, ensure_ascii=False, indent=2)
            stream.write("\n")


if __name__ == "__main__":
    main()
