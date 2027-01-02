"""Assemble the native preview without deploying to MO2 or reading an installed mod."""
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import struct
import subprocess
import sys
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZIP_STORED, ZipFile, ZipInfo

DEV = Path(__file__).resolve().parents[1]
ROOT = DEV.parent
BRIDGE = DEV / "bridge"
VOICE = DEV / "adapter-voice"
MODEL = DEV / "model-whisper-ru"
BACKEND_SHA = "f9ec6c52a2e949b62ab51fa21d0d497958f9e41c3010c157c4e42932d5316f3c"
DEPENDENCIES = {
    "directxmath": ("Inc", "build"),
    "directxtk": ("Inc", "Src", "build", "Audio"),
    "fmt": ("include", "src", "support/cmake"),
    "nlohmann-json": ("cmake", "include", "single_include", "LICENSES"),
    "rapidcsv": ("src", "cmake"),
    "spdlog": ("include", "src", "cmake"),
}


def digest(path):
    with path.open("rb") as src:
        return hashlib.file_digest(src, "sha256").hexdigest()


def deploy(module):
    return json.loads((module / "config/build.json").read_text(encoding="utf-8-sig"))["deploy"]


def portable_pex(path):
    """Remove compiler user/host metadata. Preserve version, timestamp and all script data."""
    data = path.read_bytes()
    if len(data) < 16 or data[:8] != bytes.fromhex("fa57c0de03020001"):
        raise ValueError(f"Unexpected Skyrim PEX version: {path.name}")
    offset = 16
    for _ in range(3):
        if offset + 2 > len(data):
            raise ValueError("Truncated PEX header")
        size, = struct.unpack_from(">H", data, offset)
        offset += 2 + size
    if offset >= len(data):
        raise ValueError("Truncated PEX header")
    name = path.with_suffix(".psc").name.encode("ascii")
    return data[:16] + struct.pack(">H", len(name)) + name + bytes(4) + data[offset:]


def write_zip(path, files):
    # A fixed directory layout, ordering and timestamp make it possible to
    # reproduce the archive from the same compiled inputs. Stream large GGML files.
    seen = set()
    with ZipFile(path, "x") as output:
        for name, content in sorted(files.items()):
            if (not name or name.startswith("/") or ":" in name or "\\" in name
                    or {"", ".", ".."}.intersection(name.split("/")) or name.casefold() in seen):
                raise ValueError(f"Bad or duplicate archive entry: {name}")
            seen.add(name.casefold())
            info = ZipInfo(name)
            info.create_system = 3
            info.external_attr = 0o100644 << 16
            info.compress_type = ZIP_STORED if name.endswith(".bin") else ZIP_DEFLATED
            if isinstance(content, bytes):
                output.writestr(info, content)
            else:
                info.file_size = content.stat().st_size
                with content.open("rb") as src, output.open(info, "w") as dst:
                    shutil.copyfileobj(src, dst, length=1024 * 1024)
    with ZipFile(path) as result:
        if result.testzip() is not None:
            raise ValueError(f"ZIP integrity check failed: {path.name}")


def translations(module, scratch):
    cfg = deploy(module)["localization"]
    name = cfg["name"]
    header = scratch / (name + ".h")
    subprocess.run([sys.executable, "-IB", str(BRIDGE / "tools/build-localization.py"),
                    "--source", str(module / "localization"), "--out", str(scratch),
                    "--name", name, "--base", cfg["base"], "--header", str(header)], check=True)
    baseline = module / ("src/core" if module == BRIDGE else "src") / "LocStrings.h"
    if baseline.read_text(encoding="utf-8") != header.read_text(encoding="utf-8"):
        raise ValueError(f"Rebuild the string header and DLL for {name}")
    return {"Interface/Translations/" + f.name: f for f in scratch.glob(name + "_*.txt")}


def runtime_files(backend):
    if digest(backend) != BACKEND_SHA:
        raise ValueError("Expected the pinned whisper-bin-x64.zip from whisper.cpp b5130")
    with ZipFile(backend) as package:
        return {Path(name).name: package.read(name) for name in package.namelist()
                if name in ("Release/whisper.dll", "Release/ggml.dll")
                or (name.startswith("Release/ggml-") and name.endswith(".dll"))}


def model_files(args):
    cpu_file = args.turbo_q4_k
    if cpu_file is not None and args.weights is None:
        raise ValueError("The CPU package also needs the original Small weights")
    cfg = deploy(MODEL)
    child = cfg["childRel"]
    files = {f"{child}/{name}": data for name, data in runtime_files(args.backend).items()}
    for language in ("english", "russian"):
        path = MODEL / "localization" / f"speechbrokermodelwhisperru.{language}.txt"
        files["localization/" + path.name] = path
    for model in ("whisper-ru-small.json", "whisper-ru.json"):
        path = MODEL / "models" / model
        settings = json.loads(path.read_text(encoding="utf-8"))
        rel = settings["weights"]
        if rel not in ("weights/whisper-ru-small", "weights/whisper-ru-turbo") or rel + "/SHA256SUMS" in files:
            raise ValueError(f"Unexpected or duplicate model directory: {rel}")
        turbo = rel == "weights/whisper-ru-turbo"
        if cpu_file is not None:
            # The optional CPU package keeps both models, with only one
            # active encoder so two models do not compete for the CPU.
            settings["enabled"] = turbo
            settings["child"]["device"] = "cpu"
            files[path.name] = (json.dumps(settings, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
        else:
            files[path.name] = path
        quantized = cpu_file is not None and turbo
        sums = MODEL / rel / ("SHA256SUMS.q4_k" if quantized else "SHA256SUMS")
        sha, name = sums.read_text(encoding="ascii").split()
        if settings["requireSums"] is not True or Path(name).name != name or not name.endswith(".bin"):
            raise ValueError(f"Invalid weight recipe for {path.name}")
        files[rel + "/SHA256SUMS"] = sums
        if args.weights:
            source = cpu_file if quantized else args.weights / Path(rel).name / name
            if digest(source) != sha:
                raise ValueError(f"Incorrect model file: {name}")
            files[rel + "/" + name] = source
    return {cfg["ownRel"] + "/" + name: source for name, source in files.items()}


def legal(args):
    common = args.commonlib
    files = {"LICENSE": ROOT / "LICENSE", "THIRD-PARTY-NOTICES.md": ROOT / "THIRD-PARTY-NOTICES.md",
             "COPYING.txt": common / "COPYING.txt", "EXCEPTIONS.md": common / "EXCEPTIONS.md",
             "OpenVR.txt": common / "extern/openvr/LICENSE",
             "CommonLib-original.txt": common / "licenses/LICENSE-MIT.txt",
             "SKSEMenuFramework.txt": BRIDGE / "extern/SKSEMenuFramework/LICENSE"}
    for name in DEPENDENCIES:
        licence = "LICENSE.MIT" if name == "nlohmann-json" else "LICENSE"
        files[name + ".txt"] = args.dependencies / name / licence
    return files


def native_sources(args):
    files = {"LICENSE": ROOT / "LICENSE", "THIRD-PARTY-NOTICES.md": ROOT / "THIRD-PARTY-NOTICES.md",
             "BUILD.md": DEV / "docs/preview-build.md"}
    # Do not publish local experiments, generated files or profiles from a developer's working tree.
    tracked = subprocess.check_output(["git", "ls-files", "-z", "--", "development/bridge",
                                       "development/adapter-voice", "development/model-whisper-ru",
                                       "development/skse"], cwd=ROOT).decode("utf-8")
    for name in tracked.split("\0"):
        if not name:
            continue
        path = ROOT / name
        rel = Path(*Path(name).parts[2:])
        if "autotest" in rel.parts or path.name == "build.json":
            continue
        if (path.name in ("CMakeLists.txt", "LICENSE", "build-localization.py", "file-replay.py")
                or path.suffix in (".cmake", ".cpp", ".h", ".in", ".psc")
                or (path.suffix in (".json", ".txt") and rel.parts[0] in ("localization", "config", "models"))
                or path.name in ("speechbroker-voice.json", "SHA256SUMS", "SHA256SUMS.q4_k")
                or (rel.is_relative_to("esp/source") and path.suffix in (".yaml", ".json"))):
            files[name] = path
    for folder, provider in (("adapter-voice", "bridge"), ("model-whisper-ru", "adapter-voice")):
        # Keep source builds independent of the packager's installed mods and private paths.
        files[f"development/{folder}/config/build.json"] = json.dumps(
            {"deploy": {"sdk": f"../{provider}/contract"}}).encode()
    common = args.commonlib
    for path in common.rglob("*"):
        rel = path.relative_to(common)
        if not path.is_file():
            continue
        if (rel.as_posix() in ("CMakeLists.txt", "COPYING.txt", "EXCEPTIONS.md", "vcpkg.json",
                               "CommonLibSSE.natvis", ".clang-format", "README.md",
                               "extern/openvr/LICENSE", "extern/openvr/lib/win64/openvr_api.lib")
                or (rel.parts[0] in ("cmake", "src", "include", "licenses", "res")
                    and path.suffix in (".cmake", ".cpp", ".h", ".hpp", ".in", ".txt", ".md"))
                or (rel.is_relative_to("extern/openvr/headers") and path.suffix == ".h")):
            files["upstream/commonlib/" + rel.as_posix()] = path
    for name, folders in DEPENDENCIES.items():
        base = args.dependencies / name
        for path in base.rglob("*"):
            rel = path.relative_to(base)
            if not path.is_file():
                continue
            if path.name in ("CMakeLists.txt", "LICENSE", "LICENSE.MIT", "README.md", "nlohmann_json.natvis") or (
                    name == "fmt" and path.name == "ChangeLog.md"):
                pass
            elif not any(rel.is_relative_to(folder) for folder in folders):
                continue
            elif path.suffix not in (".h", ".hpp", ".inl", ".cpp", ".cc", ".inc", ".cmake", ".in",
                                     ".fx", ".fxh", ".hlsl", ".hlsli", ".txt", ".natvis", ".rc",
                                     ".cppm") and path.name != "CompileShaders.cmd":
                continue
            files[f"upstream/{name}/{rel.as_posix()}"] = path
    return files


def check_player_files(files):
    for name in files:
        base = Path(name).name.casefold().rstrip(" .")
        if (base.endswith((".exe", ".py", ".pyw", ".pyd", ".pyc", ".pyz", ".whl"))
                or (base.startswith("python") and base.endswith((".dll", ".zip")))):
            raise ValueError(f"Not a native SKSE distribution: {name}")


def assemble(args, directory):
    bridge = deploy(BRIDGE)
    voice = deploy(VOICE)
    version = bridge["version"]
    if version != voice["version"] or version != deploy(MODEL)["version"]:
        raise ValueError("Native versions disagree")
    notices = legal(args)

    def archive(label, files):
        target = directory
        if label == "Native-Source":
            target = directory / "developer"
            target.mkdir()
        else:
            check_player_files(files)
        write_zip(target / f"SpeechBroker-{label}-{version}.zip", files)

    def mod(label, module, dll, files):
        prefix = f"Docs/SpeechBroker/{module.name}/"
        files["SKSE/Plugins/" + dll] = args.native / module.name / dll
        files.update({prefix + k: v for k, v in notices.items()})
        files[prefix + "Setup.md"] = DEV / "docs/player-preview.md"
        archive(label, files)

    with TemporaryDirectory(dir=directory) as temporary:
        scratch = Path(temporary)
        core = {bridge["esp"]: BRIDGE / "esp" / bridge["esp"],
                "SKSE/Plugins/speechbroker/speechbroker.json": BRIDGE / "config/speechbroker.default.json"}
        for script in bridge["scripts"]:
            core[f"Scripts/{script}.pex"] = portable_pex(args.pex / (script + ".pex"))
        core.update(translations(BRIDGE, scratch))
        mod("01-Core", BRIDGE, "SpeechBroker.dll", core)
        adapter = {voice["settingsTargetRel"] + "/speechbroker-voice.json": VOICE / "speechbroker-voice.json"}
        adapter.update(translations(VOICE, scratch))
        mod("02-Voice-Adapter", VOICE, "SpeechBrokerVoiceAdapter.dll", adapter)
    model_label = "03-Whisper-RU-CPU" if args.turbo_q4_k is not None else "03-Whisper-RU"
    mod(model_label, MODEL, "SpeechBrokerModelWhisperRu.dll", model_files(args))
    sdk = {}
    for folder, entries in bridge["sdkLayout"].items():
        for name in entries:
            path = Path(name.replace("{root}", str(BRIDGE)))
            if path.name != "build-localization.py":
                sdk[folder + "/" + path.name] = path
    for table in (BRIDGE / "localization").glob("*.txt"):
        sdk["localization/" + table.name] = table
    archive("SDK", {**notices, **sdk})
    contract = {Path(name).name: Path(name.replace("{root}", str(VOICE))) for name in voice["publish"]}
    contract.update({path.name: path for path in (VOICE / "localization").glob("*.txt")})
    archive("Voice-Adapter-SDK", {**notices, **contract})
    # Keep build scripts with corresponding source, outside the player set.
    archive("Native-Source", native_sources(args))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--native", type=Path, required=True, help="Parent of the three Release Ninja builds")
    parser.add_argument("--pex", type=Path, required=True, help="Compiled SpeechBroker and SpeechBrokerQuest")
    parser.add_argument("--commonlib", type=Path, required=True, help="CommonLibSSE NG 9.1.0 source SDK")
    parser.add_argument("--dependencies", type=Path, required=True, help="Root of the six upstream source projects")
    parser.add_argument("--backend", type=Path, required=True, help="Unmodified b5130 whisper-bin-x64.zip")
    parser.add_argument("--weights", type=Path, help="GGML root for a self-contained Whisper package")
    parser.add_argument("--turbo-q4-k", type=Path, help="Use the pinned b5130 Q4_K Turbo file for the CPU variant")
    parser.add_argument("--output", type=Path, required=True, help="New output directory")
    args = parser.parse_args()
    if args.output.exists():
        parser.error("Choose a new output directory")
    with TemporaryDirectory(dir=args.output.parent) as staging:
        directory = Path(staging) / "archives"
        directory.mkdir()
        assemble(args, directory)
        sums = "".join(f"{digest(f)}  {f.relative_to(directory).as_posix()}\n" for f in sorted(directory.rglob("*.zip")))
        (directory / "SHA256SUMS.txt").write_text(sums, encoding="ascii", newline="\n")
        directory.rename(args.output)
        print(sums)


if __name__ == "__main__":
    main()
