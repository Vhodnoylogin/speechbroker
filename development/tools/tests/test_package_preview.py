"""Preview packaging checks with synthetic compilers, libraries and model data."""
import hashlib
import json
from pathlib import Path
import struct
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from zipfile import ZIP_STORED, ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import package_preview as preview


class PreviewTests(unittest.TestCase):
    def test_player_files_exclude_processes_and_python(self):
        preview.check_player_files(["SKSE/Plugins/Voice.dll", "Scripts/Quest.pex"])
        for name in ["child/worker.EXE", "voice.py", "python312.dll", "lib/audio.pyd",
                     "py/voice.pyc", "tools/voice.pyz", "python312.zip", "x.whl"]:
            with self.subTest(name=name), self.assertRaises(ValueError):
                preview.check_player_files([name])

    def setUp(self):
        scratch = TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)

    def test_pex_keeps_timestamp_and_bytecode_but_omits_personal_fields(self):
        header = bytes.fromhex("fa57c0de03020001") + bytes(range(8))
        metadata = (b"D:/test/source/Quest.psc", b"compiler-account", b"build-host")
        payload = bytes(range(256))
        path = self.root / "Quest.pex"
        path.write_bytes(header + b"".join(struct.pack(">H", len(s)) + s for s in metadata) + payload)
        self.assertEqual(preview.portable_pex(path), header + b"\x00\x09Quest.psc" + bytes(4) + payload)
        self.assertIn(b"compiler-account", path.read_bytes())

    def test_unrecognized_or_truncated_pex_is_rejected(self):
        path = self.root / "Quest.pex"
        for data in (bytes(32), bytes.fromhex("fa57c0de03020001") + bytes(8) + b"\x00\x05xyz",
                     bytes.fromhex("fa57c0de03020001") + bytes(14)):
            path.write_bytes(data)
            with self.subTest(data=data), self.assertRaises(ValueError):
                preview.portable_pex(path)

    def test_streaming_reproducibility_and_exclusive_destination(self):
        source = self.root / "payload.bin"
        source.write_bytes(bytes(range(256)) * 4097)
        files = {"weights/small.bin": source, "Docs/Guide.md": b"readme"}
        first = self.root / "first.zip"
        second = self.root / "second.zip"
        preview.write_zip(first, files)
        preview.write_zip(second, dict(reversed(files.items())))
        with self.assertRaises(FileExistsError):
            preview.write_zip(first, {"wrong": b"other"})
        self.assertEqual(first.read_bytes(), second.read_bytes())
        with ZipFile(first) as z:
            self.assertEqual(z.getinfo("weights/small.bin").compress_type, ZIP_STORED)
            self.assertEqual(z.read("weights/small.bin"), source.read_bytes())

    def test_no_absolute_parent_or_windows_alias_paths(self):
        for i, name in enumerate(("/x", "x//y", "x/./y", "../other", "x:y", "a\\b", "DATA/X")):
            with self.subTest(name=name), self.assertRaises(ValueError):
                preview.write_zip(self.root / f"{i}.zip", {"Data/x": b"", name: b""})

    def test_backend_is_pinned_before_unpacking(self):
        path = self.root / "backend.zip"
        with ZipFile(path, "w") as z:
            for name in ("whisper.dll", "ggml.dll", "ggml-cpu.dll", "tool.exe", "test.dll"):
                z.writestr("Release/" + name, b"example")
        with self.assertRaisesRegex(ValueError, "b5130"):
            preview.runtime_files(path)
        with patch.object(preview, "BACKEND_SHA", preview.digest(path)):
            self.assertEqual(set(preview.runtime_files(path)), {"whisper.dll", "ggml.dll", "ggml-cpu.dll"})

    def test_both_weight_directories_and_checksums_are_required(self):
        model = self.root / "model"
        (model / "models").mkdir(parents=True)
        (model / "models/private.json").write_text("invalid")
        weights = self.root / "weights"
        for recipe, name in (("whisper-ru-small", "whisper-ru-small"), ("whisper-ru", "whisper-ru-turbo")):
            (model / "models" / (recipe + ".json")).write_text(
                '{"weights":"weights/' + name + '","requireSums":true,"enabled":true,"child":{"device":"cuda"}}')
            directory = model / "weights" / name
            directory.mkdir(parents=True)
            (directory / "SHA256SUMS").write_text(hashlib.sha256(b"valid").hexdigest() + "  test.bin")
            (weights / name).mkdir(parents=True)
            binary = weights / name / "test.bin"
            binary.write_bytes(b"valid")
        args = SimpleNamespace(native=self.root, backend=self.root, weights=None, turbo_q4_k=None)
        with patch.object(preview, "MODEL", model), patch.object(preview, "runtime_files", return_value={}), \
                patch.object(preview, "deploy", return_value={"childRel": "child", "ownRel": "mod"}):
            thin = preview.model_files(args)
            preview.check_player_files(thin)
            self.assertEqual(sum(n.endswith("/SHA256SUMS") for n in thin), 2)
            self.assertFalse(any(n.endswith((".bin", "private.json")) for n in thin))
            args.weights = weights
            full = preview.model_files(args)
            self.assertEqual(set(full) - set(thin), {"mod/weights/whisper-ru-small/test.bin",
                                                     "mod/weights/whisper-ru-turbo/test.bin"})
            binary.write_bytes(b"changed")
            with self.assertRaisesRegex(ValueError, "Incorrect model file"):
                preview.model_files(args)
            args.turbo_q4_k = self.root / "converted.bin"
            args.turbo_q4_k.write_bytes(b"quantized")
            sums = model / "weights/whisper-ru-turbo/SHA256SUMS.q4_k"
            sums.write_text(hashlib.sha256(b"quantized").hexdigest() + "  turbo-q4_k.bin")
            cpu = preview.model_files(args)
            turbo = json.loads(cpu["mod/whisper-ru.json"])
            self.assertTrue(turbo["enabled"])
            self.assertEqual(turbo["child"]["device"], "cpu")
            self.assertFalse(json.loads(cpu["mod/whisper-ru-small.json"])["enabled"])
            self.assertEqual(cpu["mod/weights/whisper-ru-turbo/SHA256SUMS"], sums)
            self.assertEqual(cpu["mod/weights/whisper-ru-turbo/turbo-q4_k.bin"], args.turbo_q4_k)
            self.assertNotIn("mod/weights/whisper-ru-turbo/test.bin", cpu)
            self.assertTrue(json.loads(full["mod/whisper-ru-small.json"].read_text())["enabled"])
            args.turbo_q4_k.write_bytes(b"wrong")
            with self.assertRaisesRegex(ValueError, "Incorrect model file"):
                preview.model_files(args)
            args.weights = None
            with self.assertRaisesRegex(ValueError, "Small weights"):
                preview.model_files(args)

    def test_source_inventory_includes_build_inputs_and_portable_sdk_paths(self):
        args = SimpleNamespace(commonlib=self.root / "commonlib", dependencies=self.root / "deps")
        for name in ("commonlib/.clang-format", "deps/fmt/ChangeLog.md", "commonlib/src/profile.log"):
            path = self.root / name
            path.parent.mkdir(exist_ok=True, parents=True)
            path.write_bytes(b"")
        sources = preview.native_sources(args)
        self.assertIn("upstream/commonlib/.clang-format", sources)
        self.assertIn("upstream/fmt/ChangeLog.md", sources)
        self.assertIn("development/bridge/papyrus/SpeechBroker.psc", sources)
        self.assertNotIn("development/bridge/config/build.json", sources)
        self.assertFalse(any(name.endswith(".log") or "/autotest/" in name for name in sources))
        for part, provider in (("adapter-voice", "bridge"), ("model-whisper-ru", "adapter-voice")):
            data = sources[f"development/{part}/config/build.json"]
            self.assertEqual(json.loads(data), {"deploy": {"sdk": f"../{provider}/contract"}})


if __name__ == "__main__":
    unittest.main()
