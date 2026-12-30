"""Verify separate installed CPU packages and prepare an Autotest run without deploying anything."""
import argparse
import hashlib
import json
from pathlib import Path, PureWindowsPath
import sys
from zipfile import ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parent))
from prepare_trial import (HOME, PLUGINS, VOICE, WHISPER, canonical, check_build, check_replay,
                           digest, game_check, load)

SETTINGS = {HOME + "speechbroker.json", VOICE + "speechbroker-voice.json",
            WHISPER + "whisper-ru.json", WHISPER + "whisper-ru-small.json"}
DEMO = {"SpeechBrokerDemo.esp", "Scripts/SpeechBrokerDemoGreedy.pex", "Scripts/SpeechBrokerDemoObserver.pex",
        "Scripts/SpeechBrokerDemoShared.pex", "Interface/Translations/SpeechBrokerDemo_english.txt",
        "Interface/Translations/SpeechBrokerDemo_russian.txt"}


def member(folder, name):
    path = PureWindowsPath(name)
    if (path.drive or path.root or path.as_posix() != name or ".." in path.parts
            or ":" in name or not name or name == "."):
        raise ValueError(f"Expected a relative installation path, got {name}")
    real = folder / name
    if real.resolve(strict=True) != real:
        raise ValueError(f"Redirected installation at {name}")
    return real


def installed_files(directory, archive, settings):
    """Hash the installed payload against the ZIP. Only the requested settings may differ."""
    found = {}
    with ZipFile(archive) as package:
        for info in package.infolist():
            if info.is_dir():
                continue
            name = info.filename
            path = member(directory, name)
            if not path.is_file() or name.casefold() in found:
                raise ValueError(f"Not a unique installed file at {name}")
            sha = digest(path)
            if name in settings:
                if canonical(load(path)) != canonical(settings[name]):
                    raise ValueError(f"Unexpected installed settings in {name}")
            else:
                with package.open(info) as stream:
                    if sha != hashlib.file_digest(stream, "sha256").hexdigest():
                        raise ValueError(f"Installed file differs from archive at {name}")
            found[name.casefold()] = dict(path=name, real=str(path), sha256=sha)
    files = {p.relative_to(directory).as_posix().casefold() for p in directory.rglob("*") if p.is_file()}
    if found.keys() != files - {"meta.ini"}:
        raise ValueError(f"Unexpected installed files in {directory.name}")
    return list(found.values())


def make_plan(connect, fixture, model, packages, dependencies):
    cfg = load(connect)
    edition = cfg["game_edition"]
    if (edition not in ("se", "vr") or canonical(cfg["schemaVersion"]) != "1"
            or cfg.get("plugin_order_pins") or cfg.get("vfs_pins")
            or [s["destination"] for s in cfg["staged_plugins"]] != [PLUGINS + "devbench/config.json"]
            or len(cfg["required_mods"]) != 1 or not cfg["required_mods"][0].startswith("DevBench ")):
        raise ValueError("Use a fresh DevBench-only connection")
    mods = Path(cfg["mods"]).resolve(strict=True)
    overwrite = Path(cfg["overwrite"])
    if model == "paused":
        core = load(game_check.DEVELOPMENT / "bridge/config/speechbroker.default.json")
        core["adapters"]["listen"] = False
        settings = {HOME + "speechbroker.json": core}
        if canonical(load(fixture / "scenario.json")) != canonical(game_check.scenario(edition, 55, paused=True)):
            raise ValueError("Use the paused installation scenario")
    else:
        check_replay(fixture, edition)
        expected = game_check.cpu_settings(model)
        settings = {rel: expected[Path(rel).name] for rel in SETTINGS}
        if any(canonical(load(fixture / Path(rel).name)) != canonical(doc) for rel, doc in settings.items()):
            raise ValueError("Use the generated file-only fixture")

    pins = {}

    def pin(row):
        rel = row["path"]
        target = overwrite / rel
        if rel.casefold() in pins or target.exists() or target.is_symlink():
            raise ValueError(f"Conflicting provider or existing overwrite at {rel}")
        pins[rel.casefold()] = row

    plugins = []
    host = cfg["required_mods"][0]
    for name, rel in [(host, PLUGINS + "devbench.dll"), *dependencies]:
        real = member(member(mods, name), rel)
        pin(dict(path=rel, real=str(real), sha256=digest(real)))
        if name not in cfg["required_mods"]:
            cfg["required_mods"].append(name)
        if real.suffix.lower() == ".esp":
            plugins.append(rel)

    required = [{"SpeechBroker.esp", "Scripts/SpeechBroker.pex", "Scripts/SpeechBrokerQuest.pex",
                 PLUGINS + "SpeechBroker.dll", HOME + "speechbroker.json"},
                {PLUGINS + "SpeechBrokerVoiceAdapter.dll", VOICE + "speechbroker-voice.json"},
                {PLUGINS + "SpeechBrokerModelWhisperRu.dll", WHISPER + "child/SpeechBrokerWhisperChild.exe",
                 WHISPER + "child/whisper.dll", WHISPER + "whisper-ru-small.json", WHISPER + "whisper-ru.json"},
                DEMO]
    for (name, archive), entries in zip(packages, required, strict=True):
        if name in cfg["required_mods"] or PureWindowsPath(name).name != name:
            raise ValueError("Use a separate mod for each package")
        directory = member(mods, name)
        rows = installed_files(directory, archive, settings)
        names = {row["path"] for row in rows}
        if not entries <= names or (entries == DEMO and names != DEMO):
            raise ValueError(f"Unexpected package contents in {name}")
        if WHISPER + "whisper-ru.json" in names:
            for kind in ("small", "turbo"):
                prefix = WHISPER + f"weights/whisper-ru-{kind}/"
                sha, binary = (directory / prefix / "SHA256SUMS").read_text(encoding="ascii").split()
                weights = [r for r in rows if r["path"].startswith(prefix) and r["path"].endswith(".bin")]
                if len(weights) != 1 or (weights[0]["path"], weights[0]["sha256"]) != (prefix + binary, sha):
                    raise ValueError(f"Invalid self-contained weights for {kind}")
        for row in rows:
            if not row["path"].startswith("Docs/"):
                pin(row)
        cfg["required_mods"].append(name)
    if model != "paused":
        source = fixture / "speech-test.wav"
        rel = VOICE + source.name
        sha = digest(source)
        pin(dict(path=rel, real=str(overwrite / rel), sha256=sha))
        cfg["staged_plugins"].append(dict(source=str(source), destination=rel, sha256=sha))
    cfg["vfs_pins"] = list(pins.values())
    cfg["plugin_order_pins"] = {"active": plugins + ["SpeechBroker.esp", "SpeechBrokerDemo.esp"]}
    for name in check_build.PLUGINS:
        log = str(Path(cfg["skse_logs"]) / f"{name}.log")
        cfg["extra_files"].append(log)
        cfg.setdefault("collected_files", []).append(log)
    return cfg


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--connect", type=Path, required=True)
    parser.add_argument("--fixture", type=Path, required=True)
    parser.add_argument("--model", choices=("paused", "small", "turbo"), required=True)
    parser.add_argument("--package", nargs=2, metavar=("MOD", "ZIP"), action="append", required=True,
                        help="In order, core, adapter, model and nonmodal demo")
    parser.add_argument("--dependency", nargs=2, metavar=("MOD", "FILE"), action="append", default=[])
    args = parser.parse_args()
    fixture = args.fixture.resolve()
    if args.model == "paused":
        fixture.mkdir(parents=True, exist_ok=False)
        plan = game_check.scenario(load(args.connect)["game_edition"], 55, paused=True)
        with (fixture / "scenario.json").open("x", encoding="utf-8") as stream:
            json.dump(plan, stream, indent=2)
    cfg = make_plan(args.connect, fixture, args.model, args.package, args.dependency)
    with (fixture / "trial.json").open("x", encoding="utf-8") as stream:
        json.dump(cfg, stream, ensure_ascii=False, indent=2)
    print(f"Prepared installed {cfg['game_edition']} {args.model} with {len(cfg['vfs_pins'])} VFS pins")


if __name__ == "__main__":
    main()
