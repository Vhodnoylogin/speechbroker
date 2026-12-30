"""Build the self-contained source distribution for local v1 clients."""
import argparse
from io import BytesIO
import json
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

LAB = Path(__file__).resolve().parent
FILES = (
    "voice_worker.py", "requirements-voice.txt", "requirements.txt",
    "audiolab/__init__.py", "audiolab/voice.py", "audiolab/voice_io.py",
    "audiolab/synth.py", "audiolab/devices.py", "audiolab/capture.py", "audiolab/playback.py",
    "audiolab/engine/__init__.py", "audiolab/engine/arbiter.py", "audiolab/engine/cuda.py",
    "audiolab/engine/engine.py", "audiolab/engine/judge.py", "audiolab/engine/models.py",
    "audiolab/engine/parts.py", "audiolab/engine/prosody.py", "audiolab/engine/reputation.py",
    "audiolab/engine/turn.py", "tests/loopback/voice_worker.py", "tests/check_voice_turn.py",
)


def build():
    # Exclude studio settings, local device preferences, test takes and model
    # binaries, including any future files that happen to be in the checkout.
    profile = {"voice": "models/piper/ru_RU-irina-medium.onnx", "weightsRoot": "models/ctranslate2",
               "workerModel": "whisper-small", "workerDevice": "cpu",
               "models": {"whisper-small": {"weights": "small", "language": "ru"},
                          "whisper-turbo": {"weights": "large-v3-turbo", "language": "ru"}}}
    guide = (LAB / "docs/voice-worker.md").read_text(encoding="utf-8")
    intro, extra = guide.split("### Additional checks in the full Speech Broker checkout")
    live = "## Live audio and coexistence"
    _, protocol = extra.split(live)
    files = {name: (LAB / name).read_text(encoding="utf-8") for name in FILES}
    files["docs/voice-worker.md"] = intro + live + protocol
    files["README.md"] = ("# Speech Broker Voice\n\n"
                          "Extract outside the game and mod manager. Use this directory as the broker.\n"
                          "Start with the [setup and test guide](docs/voice-worker.md).\n"
                          "Install Python dependencies and models separately.\n")
    files["audio.json"] = json.dumps(profile, indent=2) + "\n"
    files["LICENSE"] = (LAB.parents[2] / "LICENSE").read_text(encoding="utf-8")
    output = BytesIO()
    with ZipFile(output, "w") as archive:
        for name, contents in sorted(files.items()):
            info = ZipInfo("SpeechBroker-Voice/" + name)
            info.create_system = 3
            info.external_attr = 0o100644 << 16
            archive.writestr(info, contents.encode("utf-8"), compress_type=ZIP_DEFLATED)
    return output.getvalue()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="New .zip file, outside the game and MO2")
    args = parser.parse_args()
    if args.output.suffix.lower() != ".zip":
        parser.error("Specify a new .zip path")
    payload = build()
    with args.output.open("xb") as out:
        out.write(payload)
    print(args.output.resolve())
