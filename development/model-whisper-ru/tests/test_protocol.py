"""Offline checks for the child protocol probe. No weights or audio devices."""
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
import struct
import subprocess
import sys
import unittest
from unittest.mock import patch

spec = spec_from_file_location("protocol_check", Path(__file__).with_name("protocol-check.py"))
wire = module_from_spec(spec)
spec.loader.exec_module(wire)


def peer(prefix=b"", read=True):
    # Keep the other end open without completing the exchange.
    action = "sys.stdin.buffer.read()" if read else "import threading; threading.Event().wait(15)"
    line = ("import sys; sys.stdout.buffer.write(%r); sys.stdout.buffer.flush(); " % prefix) + action
    return wire.owned(subprocess.Popen([sys.executable, "-IB", "-c", line],
                                      stdin=subprocess.PIPE, stdout=subprocess.PIPE))


class ProtocolTests(unittest.TestCase):
    def test_model_id_matches_the_selected_profile(self):
        small, turbo = "whisper-ru-small", "whisper-ru-turbo"
        for selected, folder, expected in (
            (None, None, small),
            (turbo, None, turbo),
            (None, "local/whisper-ru-small/", small),
            (None, "local/whisper-ru-turbo/", turbo),
            (None, "local/custom", "whisper-ru"),
            (small, "local/custom", small),
            (turbo, "local/whisper-ru-small", turbo),
        ):
            args = wire.argparse.Namespace(set=selected, weights=folder, takes=None,
                                           library="whisper.dll", child="child.exe")
            with self.subTest(selected=selected, folder=folder), \
                    patch.object(wire, "settings", return_value={"weightsStore": "store"}), \
                    patch.object(subprocess, "Popen") as launch:
                place = wire.paths(args)
                self.assertEqual(place["model_id"], expected)
                self.assertEqual(Path(place["weights"]), Path(folder or "store/" + expected))
                wire.start_child(place, parent_pid=123)
                line = launch.call_args.args[0]
                self.assertEqual(line[line.index("--model-id") + 1], expected)
                self.assertEqual(line[line.index("--weights") + 1], place["weights"])

    def test_hello_contract_for_the_selected_model(self):
        model = "whisper-ru-small"

        def hello(version, limit, echo):
            return struct.pack("<II", version, limit) + wire.put_string("cpu") + wire.put_string(echo)

        for version, limit, echo, error in (
            (wire.VERSION, 320000, model, None),
            (wire.VERSION, 320000, "whisper-ru", "model id"),
            (wire.VERSION + 1, 320000, model, "protocol"),
            (wire.VERSION, 0, model, "maxSamples"),
        ):
            body = hello(version, limit, echo)
            with self.subTest(error=error), patch.object(wire, "exchange", return_value=body):
                if error:
                    with self.assertRaisesRegex(AssertionError, error):
                        wire.checked_hello(None, [], model)
                else:
                    self.assertEqual(wire.checked_hello(None, [], model)["modelId"], model)

    def test_stalled_header_and_body(self):
        packet = wire.frame(wire.HELLO, b"data")
        for length in (0, 5, len(packet) - 1):
            with self.subTest(length=length), peer(packet[:length]) as child:
                with self.assertRaisesRegex(AssertionError, "timed out"):
                    wire.exchange(child, wire.HELLO, [], seconds=0.35)
                self.assertIsNotNone(child.poll())

    def test_stalled_writer(self):
        with peer(read=False) as child:
            with self.assertRaisesRegex(AssertionError, "timed out"):
                wire.exchange(child, None, [], b"\0" * (2 << 20), seconds=0.35)
            self.assertIsNotNone(child.poll())

    def test_log_before_hello(self):
        log = struct.pack("<i", 1) + wire.put_string("ключ") + struct.pack("<i", 0)
        packet = wire.frame(wire.LOG, log) + wire.frame(wire.HELLO, b"ready")
        with peer(packet) as child:
            logs = []
            self.assertEqual(wire.exchange(child, wire.HELLO, logs, seconds=5), b"ready")
            self.assertEqual(logs, [dict(level=1, key="ключ", args=[])])
            self.assertIsNone(child.poll())
        self.assertIsNotNone(child.poll())
        self.assertTrue(child.stdin.closed and child.stdout.closed)

    def test_incomplete_and_invalid_utf8_strings(self):
        for raw in (struct.pack("<I", 3) + b"a", struct.pack("<I", 4096) + bytes(4096)):
            with self.assertRaisesRegex(AssertionError, "string length"):
                wire.take_string(raw, 0)
        with self.assertRaises(UnicodeDecodeError):
            wire.take_string(struct.pack("<I", 1) + b"\xd0", 0)

    def test_negative_and_oversized_counts(self):
        for count in (-1, 4097):
            with self.assertRaisesRegex(AssertionError, "fragment count"):
                wire.parse_reply(bytes(24) + struct.pack("<i", count) + wire.put_string(""))
            with self.assertRaisesRegex(AssertionError, "argument count"):
                wire.parse_log(bytes(8) + struct.pack("<i", count))


if __name__ == "__main__":
    unittest.main()
