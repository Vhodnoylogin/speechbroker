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
    parser.add_argument("--wav", type=Path)
    args = parser.parse_args()
    if args.wav:
        with wave.open(str(args.wav)) as source:
            if source.getparams()[:3] != (1, 2, 16000) or not 0 < source.getnframes() <= 16000 * 10:
                parser.error("Supply a short PCM16 mono 16 kHz speech WAV")
            audio = source.readframes(source.getnframes())
    else:
        audio = b"".join(struct.pack("<h", round(12000 * math.sin(i * math.tau * 220 / 16000)))
                         for i in range(9600))

    # Exercise both initial floor measurement and the end-of-turn pause.
    data = bytes(32000 * 2) + audio + bytes(32000 * 2)
    with tempfile.TemporaryDirectory() as folder:
        with wave.open(str(Path(folder) / "input.wav"), "wb") as target:
            target.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
            target.writeframes(data)
        subprocess.run([str(args.exe.resolve()), "input.wav", str(len(data) // 2)],
                       cwd=folder, check=True, timeout=15)


if __name__ == "__main__":
    main()
