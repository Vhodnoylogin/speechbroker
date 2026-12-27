"""Check the test DLL exports and Address Library without running plugin code."""
import argparse
from pathlib import Path
import struct

PLUGINS = ("SpeechBroker", "SpeechBrokerVoiceAdapter", "SpeechBrokerModelWhisperRu")
# SKSE PluginVersionData up to and including the first compatible runtime.
VERSION = struct.Struct("<II256s508xIII")
V5 = 1 << 1
POST_629 = 1 << 2
SE_1_7_104 = 0x01070680


def check_version(name, blob):
    schema, version, identity, extended, flags, game = VERSION.unpack(blob)
    if schema != 1 or not version or identity.partition(b"\0")[0] != name.encode("ascii"):
        raise ValueError(f"{name}: unexpected SKSE identity")
    if not (extended & V5 and flags & POST_629 and game == SE_1_7_104):
        raise ValueError(f"{name}: build all three plugins for SE 1.7.104 / Address Library V5")


def check_plugin(path):
    import pefile  # Only needed for inspecting binaries, never in the game or the test runner.

    with pefile.PE(str(path), fast_load=True) as image:
        if image.FILE_HEADER.Machine != 0x8664:
            raise ValueError(f"{path.name}: expected x64")
        image.parse_data_directories(directories=[pefile.DIRECTORY_ENTRY["IMAGE_DIRECTORY_ENTRY_EXPORT"]])
        exports = {symbol.name: symbol.address for symbol in image.DIRECTORY_ENTRY_EXPORT.symbols
                   if symbol.address and not symbol.forwarder}
        for symbol in (b"SKSEPlugin_Load", b"SKSEPlugin_Query", b"SKSEPlugin_Version"):
            if symbol not in exports:
                raise ValueError(f"{path.name}: missing {symbol.decode()}")
        check_version(path.stem, image.get_data(exports[b"SKSEPlugin_Version"], VERSION.size))


def check_library(edition, path):
    with path.open("rb") as stream:
        if edition == "se":
            if (path.name.lower() != "versionlib-1-7-104-0.bin"
                    or stream.read(20) != struct.pack("<5I", 5, 1, 7, 104, 0)):
                raise ValueError("Expected SE 1.7.104.0 Address Library V5")
        elif path.name.lower() != "version-1-4-15-0.csv" or stream.readline(64).strip() != b"id,offset":
            raise ValueError("Expected VR 1.4.15.0 CSV Address Library")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--plugins", type=Path, required=True, help="Directory containing the three test DLLs")
    parser.add_argument("--edition", choices=("se", "vr"), required=True)
    parser.add_argument("--address-library", type=Path, required=True)
    args = parser.parse_args()
    check_library(args.edition, args.address_library)
    for name in PLUGINS:
        check_plugin(args.plugins / (name + ".dll"))
    print(f"Checked three unified x64 SKSE plugin exports and the {args.edition.upper()} library header")


if __name__ == "__main__":
    main()
