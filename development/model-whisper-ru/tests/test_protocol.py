"""Offline checks for the child protocol probe. No weights or audio devices."""
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
import struct
import subprocess
import sys
import unittest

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
