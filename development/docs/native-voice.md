# Speech Broker native voice discovery

After SKSE loads the plugins, resolve SpeechBrokerVoiceStatusV1 from the
already loaded SpeechBrokerModelWhisperRu.dll on a background thread.
If absent, continue with text. Do not load a second copy or launch a worker.

```cpp
using Status = std::uint32_t (*)(char* output, std::uint32_t capacity) noexcept;
```

Use a caller-owned 4096-byte buffer. Zero means unavailable. Otherwise the
return value is the UTF-8 byte count excluding the terminating NUL. Parse
only those bytes. This read-only C export returns the status object directly.
A new sessionId invalidates previous turns. Never retry a lost action.

* protocol is 1. operations currently contains only status.
* gameAsr indicates a ready in-game recognizer. model is the first ready ID
  or an empty string. This does not grant access to a microphone.
* asr, tts, audio and speakListen refer to the dialogue interface and are
  currently false. issues includes dialogue_unavailable. Use text.
* languages contains ru. voices is empty.

## Offline integration test

Configure model-whisper-ru with -DSB_TEST_INPROCESS=ON for a development
build. Run whisper-inprocess with the unpacked whisper-ru directory from
03 CPU and a mono 16000 Hz float32 little-endian PCM conversion of
development/tools/audiolab/samples/bench/cmd-cover.wav. The mock adapter
checks in-process registration, a real Turbo decoding and cancellation
of a queued second request. The test program is excluded from distribution.
The developer source archive retains the build and replay scripts.
