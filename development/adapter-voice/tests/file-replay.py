"""Run the native file-only capture check on a test signal or one speech WAV."""
import argparse
import math
from pathlib import Path
import struct
import subprocess
import tempfile
import wave


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("exe", type=Path)
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--wav", type=Path)
    source.add_argument("--silence", action="store_true")
    parser.add_argument("--twice", action="store_true", help="Repeat the command after a pause")
    args = parser.parse_args()
    if args.twice and args.silence:
        parser.error("Use either --twice or --silence")
    if args.wav:
        with wave.open(str(args.wav)) as source:
            if source.getparams()[:3] != (1, 2, 16000) or not 0 < source.getnframes() <= 16000 * 10:
                parser.error("Supply a short PCM16 mono 16 kHz speech WAV")
            audio = source.readframes(source.getnframes())
            if len(audio) != 2 * source.getnframes():
                parser.error("Incomplete speech recording")
    elif args.silence:
        audio = bytes(32000)
    else:
        audio = b"".join(struct.pack("<h", round(12000 * math.sin(i * math.tau * 220 / 16000)))
                         for i in range(9600))

    # Exercise both initial floor measurement and the end-of-turn pause.
    if args.twice:
        audio = audio + bytes(32000 * 6) + audio
    data = bytes(32000 * 2) + audio + bytes(32000 * 2)
    with tempfile.TemporaryDirectory() as folder:
        with wave.open(str(Path(folder) / "input.wav"), "wb") as target:
            target.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
            target.writeframes(data)
        command = [str(args.exe.resolve()), "input.wav", str(len(data) // 2)]
        if args.silence:
            command.append("--silence")
        if args.twice:
            command.append("--twice")
        subprocess.run(command, cwd=folder, check=True, timeout=15)


if __name__ == "__main__":
    main()
