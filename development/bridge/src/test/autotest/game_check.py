"""Prepare a WAV, local CPU settings and a scenario without launching a game."""
import argparse
import io
import json
from pathlib import Path
import re
import wave

DEVELOPMENT = Path(__file__).resolve().parents[4]
TAKE = DEVELOPMENT / "tools" / "audiolab" / "takes" / "door-closed.wav"
TURN_GAP_SECONDS = 6
BYTES_PER_SECOND = 16000 * 2


def papyrus_sources():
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
    return files


def cpu_settings():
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

    small = read("model-whisper-ru/models/whisper-ru-small.json")
    # On CPU the first two passes can overlap in the same child. The original
    # CUDA budget expired before either answer, even with the startup allowance.
    small.update(enabled=True, shimLanguage="russian", budgetMs=8000, requireSums=True)
    small["child"].update(device="cpu", threads=4)
    turbo = read("model-whisper-ru/models/whisper-ru.json")
    turbo.update(enabled=False, shimLanguage="russian")
    return {"speechbroker.json": bridge, "speechbroker-voice.json": voice,
            "whisper-ru-small.json": small, "whisper-ru.json": turbo}


def recording_bytes(lead_seconds, turns=1):
    """Provide time for a fresh world, Papyrus registration and model startup."""
    if turns not in (1, 2) or not 5 <= lead_seconds <= 120:
        raise ValueError("Invalid test recording length")
    with wave.open(str(TAKE), "rb") as clip:
        if (clip.getparams()[:3] != (1, 2, 16000) or not 0 < clip.getnframes() <= 16000 * 10
                or clip.getcomptype() != "NONE"):
            raise ValueError("Expected a materialized mono PCM16/16 kHz door recording")
        samples = clip.readframes(clip.getnframes())
        if len(samples) != 2 * clip.getnframes():
            raise ValueError("Incomplete door recording")
    stream = io.BytesIO()
    with wave.open(stream, "wb") as out:
        out.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
        speech = bytes(BYTES_PER_SECOND * TURN_GAP_SECONDS).join([samples] * turns)
        out.writeframes(bytes(BYTES_PER_SECOND * lead_seconds) + speech + bytes(BYTES_PER_SECOND * 3))
    return stream.getvalue()


def recording(target, lead_seconds, turns=1):
    data = recording_bytes(lead_seconds, turns)
    with target.open("xb") as stream:
        stream.write(data)


def scenario(edition, lead_seconds, turns=1):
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
        {"path": "speech.broker.asrSource", "equals": "voice"}])
    read("Wait for demo subscribers", "subscribers", [
        {"path": "speech.subscribers.namespaces", "contains": name}
        for name in ("DemoGreedy", "DemoShared")], 20)
    read("Check the registered language", "vocabulary", [
        {"path": "speech.vocabulary.comparison", "equals": "закрой дверь"}],
        key="$SPEECHBROKERDEMO_WORD_DOOR")
    steps.append({"name": "Request one delivery check", "tool": "platform",
                  "args": {"operation": "object.perform", "request": {
                      "action": "speech.event_roundtrip.request", "target": "speech-broker", "count": 1}},
                  "assert": [{"path": "speech.events.roundtripRequested", "equals": True}]})
    read("Wait for the matching Papyrus answer", "event_roundtrip",
         [{"path": "speech.events.roundtripCompleted", "equals": True}], 10)
    scope = {"first": 1, "last": 4}
    match = {"idRange": scope, "namespace": "DemoGreedy", "minimumVocabularyScoreExclusive": 0.5}
    read("Recognize each recorded command", "door_recognition",
         [{"path": "speech.recognition.doorTextCount", "equals": turns}],
         lead_seconds + 12 + (turns - 1) * (TURN_GAP_SECONDS + 10), **match)
    read("Require a winning bid from Papyrus", "door_awards",
         [{"path": "speech.auction.doorGreedyAwardCount", "equals": turns}], 10, **match)
    read("Inspect the winning utterances", "utterances",
         [{"path": "speech.utterances.records", "type": "array"}], idRange=scope)
    return plan


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--edition", choices=("se", "vr"), required=True)
    parser.add_argument("--output", type=Path, required=True, help="New test input directory")
    parser.add_argument("--lead-seconds", type=int, default=55)
    parser.add_argument("--turns", type=int, choices=(1, 2), default=1,
                        help="Replay the same command once or twice in separate turns")
    parser.add_argument("--papyrus", action="store_true", help="Also prepare test-only sources in psc/")
    args = parser.parse_args()
    if not 5 <= args.lead_seconds <= 120:
        parser.error("Use a lead of 5 to 120 seconds")
    documents = cpu_settings()
    documents["scenario.json"] = scenario(args.edition, args.lead_seconds, args.turns)
    scripts = papyrus_sources() if args.papyrus else {}
    # Resolve the large-file dependency before creating anything on disk.
    try:
        wav = recording_bytes(args.lead_seconds, args.turns)
    except (FileNotFoundError, EOFError, wave.Error, ValueError):
        parser.error("Expected materialized Git LFS take door-closed.wav in mono PCM16 at 16 kHz")
    args.output.mkdir(parents=True, exist_ok=False)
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
