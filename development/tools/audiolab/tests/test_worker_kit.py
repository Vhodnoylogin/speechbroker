"""Check the portable voice distribution without opening any physical endpoint."""
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from zipfile import ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import pack_worker


class Distribution(unittest.TestCase):
    def test_extract_and_start_outside_checkout(self):
        payload = pack_worker.build()
        self.assertEqual(payload, pack_worker.build())
        with tempfile.TemporaryDirectory() as directory, ZipFile(io.BytesIO(payload)) as archive:
            self.assertIsNone(archive.testzip())
            for name in archive.namelist():
                self.assertTrue(name.startswith("SpeechBroker-Voice/"))
                self.assertTrue(name.endswith((".py", ".json", ".txt", ".md", "/LICENSE")))
                self.assertNotIn("..", name)
            archive.extractall(directory)
            root = Path(directory) / "SpeechBroker-Voice"
            self.assertNotIn("compare_decoding.py", (root / "docs/voice-worker.md").read_text(encoding="utf-8"))
            profile = json.loads((root / "audio.json").read_text())
            self.assertEqual(profile["workerDevice"], "cpu")
            self.assertTrue(profile["voice"].startswith("models/"))
            self.assertTrue(profile["weightsRoot"].startswith("models/"))
            frame = b'{"version":1,"op":"status","timeoutMs":10000,"args":{},"id":"status"}\n'
            reply = subprocess.run([sys.executable, "-IB", str(root / "voice_worker.py")],
                                   input=frame, check=True, capture_output=True, cwd=directory, timeout=15)
            status = json.loads(reply.stdout)["result"]
            self.assertIs(status["speakListen"], True)
            self.assertFalse(status["tts"])
            self.assertIn("voice", status["issues"])
