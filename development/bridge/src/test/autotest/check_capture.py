"""Check the collected native log against the file-only Russian game fixture."""
from pathlib import Path, PureWindowsPath
import re
from string import Formatter
import wave

from game_check import DEVELOPMENT, scenario
from prepare_trial import HOME, PLUGINS, VOICE, canonical, check_replay, digest, load


def labels():
    values = {}
    for source in (DEVELOPMENT / "adapter-voice/localization").glob("*.russian.txt"):
        for line in source.read_text(encoding="utf-8-sig").splitlines():
            key, separator, value = line.partition("\t")
            if separator and key.startswith("$SPEECHBROKERVOICE_"):
                values[key.removeprefix("$SPEECHBROKERVOICE_")] = value
    return values


def messages(log, table, key, *fields):
    # Match full log entries and put localized placeholders back in argument order.
    # Never search player text for a substring that resembles a diagnostic.
    pattern = r"^\[[0-9:. -]+\] \[global log\] \[(?:info|warning)\] "
    for literal, index, _, _ in Formatter().parse(table["LOG_" + key]):
        pattern += re.escape(literal)
        if index is not None:
            pattern += f"(?P<p{index}>{fields[int(index)]})"
    for match in re.finditer(pattern + r"\r?$", log, flags=re.MULTILINE):
        yield match.start(), tuple(match[f"p{i}"] for i in range(len(fields)))


def verify(log, frames, turns, *, model="small", full_vocabulary=False):
    if model not in ("small", "turbo"):
        raise ValueError("Unknown replay model")
    engine = "whisper-ru-" + model
    table = labels()

    def rows(name, *fields):
        return [row for _, row in messages(log, table, name, *fields)]

    num, text = r"[0-9]+", r"[^\r\n]+?"
    sources = rows("EARS_DEVICE", text, num, num, num)
    ends = rows("CAPTURE_FILE_END", text, num)
    if (len(sources) != 1 or sources[0][1:] != ("16000", "1", "16000")
            or Path(sources[0][0].replace("\\", "/")).name != "speech-test.wav"
            or ends != [(sources[0][0], str(frames))]):
        raise ValueError("Expected complete playback of the test WAV")

    sent = rows("PROBE_SENT", text, num, num)
    invented = rows("MODEL_INVENTS", text)
    passed = rows("MODEL_PROBE_PASSED", text)
    if (len(sent) != 1 or sent[0][0] != engine or sent[0][2] != "1000"
            or invented + passed != [(engine,)]):
        raise ValueError("Expected one silence probe and one outcome")

    events = list(messages(log, table, "EARS_PASS", num, num, text, num, num, num))
    passes = [row for _, row in events]
    expected = [(str(n), serial, table["WORD_PASS_" + kind])
                for n in range(1, turns + 1) for serial, kind in (("1", "INTERIM"), ("2", "FINAL"))]
    if ([row[:3] for row in passes] != expected
            or any(int(row[3]) <= 0 or row[5] != "0" for row in passes)):
        raise ValueError("Missing, additional or lossy audio pass")

    if full_vocabulary:
        sizes = list(messages(log, table, "VOCABULARY", num))
        before = [count for pos, (count,) in sizes if pos < events[0][0]]
        if (not before or before[-1] != "40"
                or any(count != "40" for pos, (count,) in sizes if events[0][0] <= pos <= events[-1][0])):
            raise ValueError("Expected 40 active hints before and throughout recognition")

    pieces = rows("PIECE_NUMBERED", num, num, num, num, r"[0-9]+[.,][0-9]+")
    ids = [int(row[1]) for row in pieces]
    if (len(pieces) != turns or len({row[0] for row in pieces}) != turns
            or ids != sorted(set(ids)) or not ids or ids[0] <= 0
            or any(row[2:4] != ("0", "0") for row in pieces)):
        raise ValueError("Expected independent native publications")
    outcome = "text isolated" if invented else "silent"
    extra = ", 40 active hints" if full_vocabulary else ""
    return ids, f"{frames} frames, {len(passes)} lossless passes, startup probe {outcome}{extra}"


def installed_pin(trial, state, name):
    def locations(config):
        return [(Path(row["real"]), row["sha256"])
                for row in config.get("vfs_pins", []) if row["path"] == name and "real" in row]

    installed = locations(trial)
    if len(installed) != 1 or installed != locations(state["configuration"]):
        raise ValueError("Missing installed pin for " + name)
    path, sha = installed[0]
    if digest(path) != sha:
        raise ValueError("Installed file changed since dispatch at " + name)
    return path, sha


def check_inputs(fixture, state, *, paused=False):
    """Tie the checked pins, recorded launch and installed files to the same run."""
    pins = load(fixture / "pins.json")
    inputs = state["dispatchInputs"]
    fields = {"configurationSha256", "scenarioPlanSha256", "scenarioBytesSha256", "executorSourceSha256"}
    if (not fields.issubset(inputs["verifiedFields"]) or any(
            not re.fullmatch("[0-9a-f]{64}", pins[key]) or inputs[key] != pins[key] for key in fields)
            or pins["scenarioBytesSha256"] != digest(fixture / "scenario.json")):
        raise ValueError("Launch does not match checked input pins")

    trial = load(fixture / "trial.json")
    root = PureWindowsPath(trial["overwrite"])
    staged = trial["staged_plugins"]
    actual = state["preparedInputsAtDispatch"]["stagedPlugins"]
    expected = {root / row["destination"]: row["sha256"] for row in staged}
    observed = {PureWindowsPath(row["destination"]): row["sha256"] for row in actual}
    if (trial["game_edition"] != state["gameEdition"] or len(expected) != len(staged)
            or len(observed) != len(actual) or expected != observed):
        raise ValueError("Staged game inputs do not match the trial")
    if paused:
        plan = scenario(state["gameEdition"], 55, paused=True)
        if (canonical(load(fixture / "scenario.json")) != canonical(plan)
                or set(observed) != {root / PLUGINS / "devbench/config.json"}):
            raise ValueError("Expected the paused scenario with only DevBench settings staged")
        core, _ = installed_pin(trial, state, HOME + "speechbroker.json")
        if load(core)["adapters"]["listen"] is not False:
            raise ValueError("Installed listener is not paused")
    elif (root / VOICE / "speech-test.wav" not in expected
          or expected[root / VOICE / "speech-test.wav"] != digest(fixture / "speech-test.wav")):
        raise ValueError("Staged game inputs do not match the trial")
    name = PLUGINS + "SpeechBrokerVoiceAdapter.dll"
    adapter = observed.get(root / name)
    if adapter is None:
        _, adapter = installed_pin(trial, state, name)
    if not re.fullmatch("[0-9a-f]{64}", adapter):
        raise ValueError("Invalid voice adapter hash")
    return f"{len(observed)} pinned inputs, adapter {adapter[:12]}"


def check_run(fixture, state, run, turns, *, model="small", full_vocabulary=False):
    if check_replay(fixture, state["gameEdition"]) != turns:
        raise ValueError("Fixture and observed turn count differ")
    pinned = check_inputs(fixture, state)
    with wave.open(str(fixture / "speech-test.wav"), "rb") as clip:
        frames = clip.getnframes()
    source = run / "evidence/SpeechBrokerVoiceAdapter.log"
    limit = 4 * 1024 * 1024
    with source.open("rb") as stream:
        data = stream.read(limit + 1)
    if len(data) > limit:
        raise ValueError("Oversized replay log")
    ids, audio = verify(data.decode("utf-8-sig"), frames, turns, model=model, full_vocabulary=full_vocabulary)
    return ids, f"{pinned}, {audio}"
