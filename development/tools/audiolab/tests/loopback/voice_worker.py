"""Test process for the real v1 client. No physical audio backend is imported."""
from importlib.machinery import ModuleSpec
from pathlib import Path
import sys
from types import ModuleType

import numpy as np

LAB = Path(__file__).resolve().parents[2]
RATE = 44100
ENDPOINT = dict(name="Speech Broker memory test", hostapi=0, default_samplerate=RATE,
                max_input_channels=1, max_output_channels=2)


class MemoryAudio(ModuleType):
    """One simulated endpoint. Play one buffer, consume it once as the next input."""

    def __init__(self):
        super().__init__("sounddevice")
        self.__spec__ = ModuleSpec("sounddevice", None)
        self.active = None
        self.recording = None

    def query_devices(self, kind=None):
        return ENDPOINT if kind else [ENDPOINT]

    def query_hostapis(self):
        return [{"name": "Windows WASAPI"}]

    def InputStream(self, **kwargs):
        return Stream(self, True, **kwargs)

    def OutputStream(self, **kwargs):
        return Stream(self, False, **kwargs)


class Stream:
    def __init__(self, driver, capture, *, device, samplerate, channels, dtype):
        if (device, samplerate, channels, dtype) != (0, RATE, 1 if capture else 2, "float32"):
            raise RuntimeError("Unexpected endpoint format")
        self.driver = driver
        self.capture = capture
        self.position = 0
        self.data = None

    def start(self):
        if self.driver.active is not None:
            raise RuntimeError("Unexpected overlapping audio")
        self.driver.active = self
        if self.capture:
            self.data, self.driver.recording = self.driver.recording, None

    def read(self, frames):
        if self.driver.active is not self or not self.capture:
            raise RuntimeError("Unexpected capture")
        if self.data is None:
            return np.zeros((frames, 1), dtype="float32"), False
        self.position += frames
        return self.data[self.position - frames:self.position, None], False

    def write(self, samples):
        if (self.driver.active is not self or self.capture or self.driver.recording is not None
                or not np.array_equal(samples[:, 0], samples[:, 1])):
            raise RuntimeError("Unexpected or repeated playback")
        self.driver.recording = np.pad(samples[:, 0], (RATE, 6 * RATE))
        return False

    def stop(self, *, ignore_errors):
        if ignore_errors or self.driver.active is not self:
            raise RuntimeError("Stream stopped out of order")

    def close(self, *, ignore_errors):
        if ignore_errors or self.driver.active is not self:
            raise RuntimeError("Stream closed out of order")
        self.driver.active = None


if __name__ == "__main__":
    if not sys.flags.isolated or "sounddevice" in sys.modules:
        raise RuntimeError("Start this test with Python -I in a fresh process")
    sys.modules["sounddevice"] = MemoryAudio()
    sys.path.insert(0, str(LAB))
    import voice_worker

    if Path(voice_worker.__file__).resolve() != LAB / "voice_worker.py":
        raise RuntimeError("Expected the local Audiolab provider")
    voice_worker.main()
