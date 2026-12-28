"""Add the speech fixture to a fresh Autotest connect config. No deployment or launch."""
import argparse
import hashlib
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import check_build
import game_check

PLUGINS = "SKSE/Plugins/"
HOME = PLUGINS + "speechbroker/"
VOICE = HOME + "adapters/voice/"
WHISPER = HOME + "models/whisper-ru/"
WEIGHTS = WHISPER + "weights/whisper-ru-small/"
MAX_STAGED = 256 * 1024 * 1024


def load(path):
    def unique(pairs):
        result = dict(pairs)
        if len(result) != len(pairs):
            raise ValueError("Duplicate JSON key in " + path.name)
        return result

    return json.loads(path.read_text(encoding="utf-8-sig"), object_pairs_hook=unique)


def canonical(document):
    # Ordinary dict equality makes False equal to 0 and True equal to 1.
    return json.dumps(document, sort_keys=True, allow_nan=False)


def check_replay(fixture, edition):
    plan = load(fixture / "scenario.json")
    if plan["cell"] != game_check.scenario(edition, 55)["cell"]:
        raise ValueError("The test scenario and connection must use the same edition")
    wav = fixture / "speech-test.wav"
    final, middle = fixture / "radio-check.wav", fixture / "negative-check.wav"
    radio = game_check.worker_samples(final) if final.exists() else None
    negative = game_check.worker_samples(middle) if middle.exists() else None
    choices = (1, 2) if radio is None else (2,)
    if negative is not None:
        choices = (3, 4)
    phase_file = fixture / "recorded-phase.json"
    phase = None
    if phase_file.exists():
        phase = load(phase_file)
        if type(phase) is not int or negative is None or radio is None:
            raise ValueError("Expected a sample position for a four-turn replay")
        choices = (4,)
    # Infer the lead from the generated clip length. Confirm every byte,
    # including the original take, silence between turns and the WAV header.
    for turns in choices:
        shortest = game_check.recording_bytes(5, turns, radio, negative=negative)
        extra, remainder = divmod(wav.stat().st_size - len(shortest), game_check.BYTES_PER_SECOND)
        lead = 5 + extra
        if remainder or not 5 <= lead <= 120:
            continue
        expected = game_check.recording_bytes(lead, turns, radio, negative=negative, recorded_phase=phase)
        if digest(wav) != hashlib.sha256(expected).hexdigest():
            continue
        if canonical(plan) != canonical(game_check.scenario(edition, lead, turns, radio=radio is not None)):
            raise ValueError("Regenerate the scenario to match the test recording")
        return turns
    raise ValueError("Regenerate the unmodified test recording")


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def make_trial(connect, fixture, binaries, scripts, translations, libraries, weights_mod):
    cfg = load(connect)
    edition = cfg["game_edition"]
    if (type(cfg["schemaVersion"]) is not int or cfg["schemaVersion"] != 1 or edition not in ("se", "vr")
            or cfg.get("vfs_pins") or cfg.get("plugin_order_pins")
            or [s["destination"] for s in cfg["staged_plugins"]] != [PLUGINS + "devbench/config.json"]):
        raise ValueError("Use a fresh Autotest connect configuration")
    mods, overwrite = Path(cfg["mods"]), Path(cfg["overwrite"])
    if (not weights_mod or weights_mod in (".", "..") or any(c in weights_mod for c in "/\\:")
            or weights_mod in cfg["required_mods"]):
        raise ValueError("Specify the name of a separate test mod containing verified weights")
    if len(cfg["required_mods"]) != 1 or not cfg["required_mods"][0].startswith("DevBench "):
        raise ValueError("Use a clean DevBench connection")
    benchmark = cfg["required_mods"][0]
    for name, expected in game_check.cpu_settings().items():
        if canonical(load(fixture / name)) != canonical(expected):
            raise ValueError(f"Regenerate the file-only CPU fixture, unexpected settings in {name}")
    check_replay(fixture, edition)

    src = game_check.DEVELOPMENT
    checksums = src / "model-whisper-ru/weights/whisper-ru-small/SHA256SUMS"
    expected, filename = checksums.read_text(encoding="ascii").split()
    if filename != "ggml-small.bin" or digest(mods / weights_mod / WEIGHTS / filename) != expected:
        raise ValueError("Incorrect test weights")
    cfg["required_mods"].append(weights_mod)
    cfg["vfs_pins"] = []
    cfg["plugin_order_pins"] = {"active": ["SpeechBroker.esp", "SpeechBrokerDemo.esp"]}

    def pin(source, destination, sha):
        cfg["vfs_pins"].append({"path": destination, "real": str(source), "sha256": sha})

    def stage(source, destination, *, visible=True):
        target = overwrite / destination
        if target.exists() or target.is_symlink():
            raise ValueError(f"Existing overwrite file at {destination}")
        if not source.is_file() or not 0 < source.stat().st_size < MAX_STAGED:
            raise ValueError(f"Missing, empty or oversized input for {destination}")
        sha = digest(source)
        cfg["staged_plugins"].append({"source": str(source), "destination": destination, "sha256": sha})
        if visible:
            pin(target, destination, sha)

    devbench = PLUGINS + "devbench.dll"
    installed = mods / benchmark / devbench
    pin(installed, devbench, digest(installed))
    for name in check_build.PLUGINS:
        stage(binaries / f"{name}.dll", PLUGINS + f"{name}.dll")
        log = str(Path(cfg["skse_logs"]) / f"{name}.log")
        cfg["extra_files"].append(log)
        cfg.setdefault("collected_files", []).append(log)
    for component, name in (("bridge", "SpeechBroker"), ("subscribers/demo", "SpeechBrokerDemo")):
        stage(src / component / "esp" / f"{name}.esp", f"{name}.esp")
    for script in game_check.papyrus_sources():
        pex = Path(script).with_suffix(".pex").name
        bytecode = (scripts / pex).read_bytes()
        if not bytecode.startswith(b"\xfa\x57\xc0\xde") or b"messagebox" in bytecode.lower():
            raise ValueError(f"Compile the nonmodal test scripts first, check {pex}")
        stage(scripts / pex, "Scripts/" + pex)
    for language in ("english", "russian"):
        for name in ("SpeechBroker", "SpeechBrokerDemo", "SpeechBrokerVoiceAdapter"):
            filename = f"{name}_{language}.txt"
            stage(translations / filename, "Interface/Translations/" + filename)
        filename = f"speechbrokermodelwhisperru.{language}.txt"
        stage(src / "model-whisper-ru/localization" / filename, WHISPER + "localization/" + filename)
    for filename, prefix in (("speechbroker.json", HOME), ("speechbroker-voice.json", VOICE),
                             ("speech-test.wav", VOICE), ("whisper-ru-small.json", WHISPER),
                             ("whisper-ru.json", WHISPER)):
        stage(fixture / filename, prefix + filename)
    child = "SpeechBrokerWhisperChild.exe"
    stage(binaries / child, WHISPER + "child/" + child)
    backends = sorted(libraries.glob("ggml-cpu*.dll"))
    if not backends:
        raise ValueError("Missing CPU backend in the whisper.cpp runtime")
    for library in [libraries / "whisper.dll", libraries / "ggml-base.dll", libraries / "ggml.dll", *backends]:
        stage(library, WHISPER + "child/" + library.name, visible=False)
    stage(checksums, WEIGHTS + "SHA256SUMS")
    return cfg


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("connect", "fixture", "binaries", "scripts", "translations", "libraries"):
        parser.add_argument("--" + key, required=True, type=lambda value: Path(value).resolve(strict=True))
    parser.add_argument("--weights-mod", required=True)
    args = parser.parse_args()
    plan = make_trial(**vars(args))
    # The connection contains a private token. Never print the full configuration.
    with (args.fixture / "trial.json").open("x", encoding="utf-8") as stream:
        json.dump(plan, stream, ensure_ascii=False, indent=2)
        stream.write("\n")
    print(f"Prepared {plan['game_edition']} with {len(plan['staged_plugins'])} staged files "
          f"and {len(plan['vfs_pins'])} VFS pins")


if __name__ == "__main__":
    main()
