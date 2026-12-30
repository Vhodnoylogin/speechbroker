"""Explicit endpoint I/O for the half-duplex voice worker only."""
from collections import deque
from contextlib import contextmanager
import hashlib
import json
import os
import time

from .voice import RATE, VoiceError, check_time, require

BLOCK_MS = 20
ONSET_BLOCKS = 3
PRE_ROLL_MS = 800
SILENT_LEAD_MS = 300


@contextmanager
def session_audio():
    """Shared with the native Voice Adapter's AudioLease, independent of lock paths."""
    if os.name != "nt":
        yield
        return
    import ctypes
    from ctypes import wintypes
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    create = kernel.CreateEventW
    create.argtypes = (wintypes.LPVOID, wintypes.BOOL, wintypes.BOOL, wintypes.LPCWSTR)
    create.restype = wintypes.HANDLE
    close = kernel.CloseHandle
    close.argtypes = (wintypes.HANDLE,)
    close.restype = wintypes.BOOL
    handle = create(None, True, False, r"Local\SpeechBroker.Audio.v1")
    if not handle:
        raise VoiceError("unavailable", "Cannot reserve Windows session audio")
    try:
        if ctypes.get_last_error() == 183:  # ERROR_ALREADY_EXISTS
            raise VoiceError("busy", "Speech Broker already owns audio in this session")
        yield
    finally:
        close(handle)


@contextmanager
def exclusive_audio(lock, key):
    with session_audio(), listener_lock(lock, key):
        yield


@contextmanager
def listener_lock(lock, key):
    """Respect Autotest's create-only singleton, including unknown/stale owners."""
    if lock is None:
        raise VoiceError("unavailable", "Shared listener lock required")
    record = json.dumps({"pid": os.getpid(), "protocol": "speech-broker-v1",
                         "at": time.time(), "id": key}).encode()
    try:
        lock.parent.mkdir(parents=True, exist_ok=True)
        flags = os.O_CREAT | os.O_EXCL | os.O_WRONLY
        if os.name == "nt":
            # Delete the original file object on last close, even after a hard timeout.
            flags |= os.O_TEMPORARY | os.O_BINARY
        fd = os.open(lock, flags, 0o600)
    except FileExistsError as exc:
        raise VoiceError("busy", "Speech device is reserved") from exc
    except OSError as exc:
        raise VoiceError("unavailable", "Cannot reserve the speech device") from exc
    try:
        os.write(fd, record)
        yield
    finally:
        os.close(fd)
        if os.name != "nt" and lock.exists() and lock.read_bytes() == record:
            lock.unlink()


def _choices(inputs):
    from . import devices as audio

    found = {}
    for device in audio.inputs() if inputs else audio.outputs():
        # WASAPI enumerates explicit Windows endpoints. MME also advertises a
        # mapper that follows the default device, even when selected by index.
        if device.index is None or (os.name == "nt" and device.api != "Windows WASAPI"):
            continue
        direction = "in" if inputs else "out"
        key = direction + "-" + hashlib.sha256(device.title.encode()).hexdigest()[:24]
        found[key] = None if key in found else device
    return {k: v for k, v in found.items() if v is not None}


def devices():
    try:
        return {name: [{"id": key, "name": device.title} for key, device in _choices(inputs).items()]
                for name, inputs in (("inputs", True), ("outputs", False))}
    except Exception as exc:
        raise VoiceError("device_error", "Cannot enumerate endpoints") from exc


def select(key, inputs):
    require(isinstance(key, str) and 0 < len(key) <= 96)
    try:
        return _choices(inputs)[key]
    except Exception as exc:
        raise VoiceError("device_error", "Requested endpoint unavailable or ambiguous") from exc


@contextmanager
def stream_for(device, inputs):
    import sounddevice as sd

    factory = sd.InputStream if inputs else sd.OutputStream
    channels = 1 if inputs else min(2, device.channels)
    stream = factory(device=device.index, samplerate=device.default_rate,
                     channels=channels, dtype="float32")
    try:
        stream.start()
        yield stream
        stream.stop(ignore_errors=False)  # drain playback before releasing the lock
    finally:
        stream.close(ignore_errors=False)


def play_reserved(output_id, pcm, deadline):
    """Exactly one playback attempt. Never retry an uncertain partial write."""
    try:
        import numpy as np
        from .playback import Player
        target = select(output_id, False)
        data = Player._resample(pcm, target.default_rate)
        if target.channels >= 2:
            data = np.repeat(data[:, None], 2, axis=1)
        check_time(deadline, len(pcm) / RATE)
        with stream_for(target, False) as stream:
            check_time(deadline, len(pcm) / RATE)
            if stream.write(data):
                raise VoiceError("device_error", "Playback underflow")
    except VoiceError:
        raise
    except Exception as exc:
        raise VoiceError("device_error", "Cannot confirm complete playback") from exc


def playback_copy(prompt, recording, deadline, threshold=120):
    """Reject a delayed digital copy of this turn's output, before ASR sees it.

    Compare waveforms, never the words. Look for the onset and the strongest
    400 ms anywhere in the prompt, even after a gain or polarity change.
    This catches loopback routing. It is not acoustic echo cancellation.
    """
    import numpy as np

    block = RATE * BLOCK_MS // 1000
    span = 400 // BLOCK_MS
    width = span * block
    count = min(2000 // BLOCK_MS, len(recording) // block)
    if count < span or len(prompt) < width:
        return False
    frames = recording[:count * block].reshape(count, block)
    energy = frames.var(axis=1, dtype=np.float64)
    peak = int(np.convolve(energy, np.ones(span), mode="valid").argmax())
    # A louder answer can hide an earlier, quieter copy. Also probe the
    # first sustained signal using the capture gate on the resampled audio.
    loud = energy >= (threshold / 32768) ** 2
    runs = np.convolve(loud, np.ones(ONSET_BLOCKS), mode="valid")
    starts = np.flatnonzero(runs == ONSET_BLOCKS)
    first = min(int(starts[0]), count - span) if starts.size else peak
    positions = (peak, first) if first != peak else (peak,)
    for pos in positions:
        # A constant signal, room floor or an isolated click is insufficient.
        if np.count_nonzero(energy[pos:pos + span] > 1e-6) < 4:
            continue
        if _matches_prompt(prompt, frames[pos:pos + span].ravel(), deadline):
            return True
    return False


def _matches_prompt(prompt, samples, deadline):
    import numpy as np

    width = len(samples)
    probe = samples.astype(np.float64)
    probe -= probe.mean()
    probe /= np.linalg.norm(probe)

    # Normalized cross-correlation at every possible sample offset. Only
    # complete windows are valid. Overlap chunks so a boundary cannot hide
    # a copy, and keep scratch space independent of the prompt duration.
    size = 32768
    spectrum = np.fft.rfft(probe, size).conj()
    for start in range(0, len(prompt) - width + 1, size - width + 1):
        check_time(deadline)
        data = prompt[start:start + size].astype(np.float64)
        dots = np.fft.irfft(np.fft.rfft(data, size) * spectrum, size)[:len(data) - width + 1]
        sums = np.cumsum(np.r_[0.0, data * data])
        power = sums[width:] - sums[:-width]
        if np.any(dots * dots >= 0.96 ** 2 * np.maximum(power, width * 1e-6)):
            return True
    return False


def record(stream, rate, max_ms, deadline, threshold, pause_ms):
    """Return one turn with pre-roll and its offset. Never finalize a partial turn."""
    import numpy as np
    from .capture import to_16k

    # Before onset, retain only the pre-roll and the blocks needed to confirm
    # speech. Do not keep a long idle conversation in memory.
    history = deque(maxlen=PRE_ROLL_MS // BLOCK_MS + ONSET_BLOCKS)
    blocks = []
    last = None
    onset = 0
    samples_read = 0
    limit = time.monotonic() + max_ms / 1000
    for n in range(max_ms // BLOCK_MS):
        check_time(deadline)
        if time.monotonic() >= limit:
            break
        # Round the cumulative boundary, never an individual block. For
        # example 11025 Hz alternates 221 and 220 frames per 20 ms.
        boundary = ((n + 1) * rate * BLOCK_MS + 500) // 1000
        frames = boundary - samples_read
        samples_read = boundary
        data, overflow = stream.read(frames)
        if overflow or len(data) != frames or not np.isfinite(data).all():
            raise VoiceError("device_error", "Capture gap or invalid input")
        block = data[:, 0].copy()
        loud = float(np.sqrt(np.mean(block * block))) * 32768 >= threshold
        if last is None:
            history.append(block)
            onset = onset + 1 if loud else 0
            if onset < ONSET_BLOCKS:
                continue
            # A short, soft word can precede the first sustained loud
            # syllable. Keep it even across a hesitation. If the extra
            # history is digital silence, keep the usual shorter lead.
            blocks.extend(history)
            history.clear()
            normal = SILENT_LEAD_MS // BLOCK_MS + ONSET_BLOCKS
            if len(blocks) > normal and not any(np.any(part) for part in blocks[:-normal]):
                del blocks[:-normal]
            begin = n + 1 - len(blocks)
        else:
            blocks.append(block)
        if loud:
            last = n
        elif (n - last) * BLOCK_MS >= pause_ms:
            pcm = to_16k(np.concatenate(blocks), rate)
            # Fractional input boundaries can round the resampled duration
            # up by one sample. Keep audioMs within the original capture.
            count = len(blocks) * BLOCK_MS * RATE // 1000
            return pcm[:count], begin * BLOCK_MS
    if last is None:
        raise VoiceError("no_speech", "No speech before capture limit")
    raise VoiceError("incomplete", "Capture ended before the closing pause")


def listen_reserved(input_id, max_ms, deadline, threshold, pause_ms):
    """Capture one turn under the caller's existing audio reservation."""
    try:
        device = select(input_id, True)
        check_time(deadline)
        with stream_for(device, True) as stream:
            return record(stream, device.default_rate, max_ms, deadline, threshold, pause_ms)
    except VoiceError:
        raise
    except Exception as exc:
        raise VoiceError("device_error", "Could not capture a complete utterance") from exc
