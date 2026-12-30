# Speech Broker voice worker for Skyrim Autotest

Use this developer component for local Russian dialogue. Skyrim Autotest owns the
conversation, the command bus, consent for live I/O and the game session. The
worker loads one recognition model and one voice. It receives no chat credentials
and never interprets speech as an action. Keep it outside the game and MO2.

## Install once on Windows

Use 64-bit Python 3.12. Use the folder containing `voice_worker.py` as the
broker directory. For the standalone ZIP, extract it outside MO2, change to
the extracted `SpeechBroker-Voice` folder and set `$lab = $PWD.Path` instead
of the first line below. From a Speech Broker checkout, use the commands as
written. Reuse an existing compatible
environment if there is one. The client also accepts an explicit `--python` path.

```powershell
$lab = (Resolve-Path .\development\tools\audiolab).Path
$python = Join-Path $lab '.venv\Scripts\python.exe'
if (!(Test-Path -LiteralPath $python)) { python -m venv "$lab\.venv" }
& $python -m pip install -r "$lab\requirements-voice.txt"
& $python -m pip check
```

Obtain the models separately. In the standalone kit, the paths in the middle
column start in `SpeechBroker-Voice/models/`. With sibling checkouts under
`<workspace>/Repositories/`, [audio.json](../audio.json) expects these locations.

| Source | Location under `<workspace>/Tools/Speech Models/` | Files |
|---|---|---|
| [Systran faster-whisper-small](https://huggingface.co/Systran/faster-whisper-small/tree/main) | `ctranslate2/small/` | `model.bin`, `config.json`, `tokenizer.json`, `vocabulary.txt` |
| [Piper Irina v1.0.0](https://huggingface.co/rhasspy/piper-voices/tree/v1.0.0/ru/ru_RU/irina/medium) | `piper/` | `ru_RU-irina-medium.onnx` and `ru_RU-irina-medium.onnx.json` from the same revision |

Use the actual binaries. A Git LFS pointer will fail inference. The checked
[Irina ONNX file](https://huggingface.co/rhasspy/piper-voices/blob/v1.0.0/ru/ru_RU/irina/medium/ru_RU-irina-medium.onnx)
has SHA256 `8ff38212d23da300bbe3705c645e6e5b9475f0bfde01558eb17813e22acaaaaa`.
The tested small `model.bin` has SHA256
`3e305921506d8872816023e4c273e75d2419fb89b24da97b4fe7bce14170d671`.
The in-game Whisper plugin uses a different weight format. The worker has no
installer or model download step at runtime.

For a different layout, place this minimal JSON beside the `piper` and
`ctranslate2` folders and pass its absolute path via Autotest `--audio-config`
or worker `--config`. Paths resolve relative to the JSON. `AUDIOLAB_WEIGHTS`
overrides `weightsRoot`. Protect local configuration and model directories like
other software you execute.

```json
{
  "voice": "piper/ru_RU-irina-medium.onnx",
  "weightsRoot": "ctranslate2",
  "models": {"whisper-small": {"weights": "small", "language": "ru"}},
  "workerModel": "whisper-small",
  "workerDevice": "cpu",
  "workerCpuThreads": 0,
  "workerThreshold": 120,
  "workerPauseMs": 1600
}
```

The default is Small on CPU with int8 weights. A positive `workerCpuThreads`
sets the CTranslate2 thread count for this worker. An explicit zero, as in
the example, uses the library default. This setting affects only CPU
recognition and leaves Piper and other processes unchanged.

For automatic tuning of `whisper-turbo` on CPU, **omit** `workerCpuThreads`.
On hosts with at least 10 logical CPUs the worker uses half of them
(rounded down), up to 12. On smaller hosts, with an existing
`OMP_NUM_THREADS` setting or with other models, the library chooses.
Compare timings on your system with Skyrim running before selecting a
larger fixed value.

For CPU Turbo, select `"workerModel": "whisper-turbo"` and put
`"whisper-turbo": {"weights": "large-v3-turbo", "language": "ru"}` in
`models`. Supply the corresponding CTranslate2 files, including
`preprocessor_config.json` and `vocabulary.json`, in that model's directory.
See the local comparison in the source checkout's `tests/README.md` for accuracy and timing.

To use a compatible NVIDIA system, install
`requirements.txt` in that environment, select `workerDevice` = `cuda` and
optionally set `workerModel` to the configured `whisper-turbo` entry with its
own local weights. The worker uses float16 there. Benchmark settings for the
studio remain independent. No automatic fallback changes the selected device.

## Check without a game, microphone or speaker

With the worker installed, use Skyrim Autotest sources containing
`polygon`. This is the worker directory passed to `--broker`. The first two
commands write no audio. The last uses a fresh file under the workspace's
`Local` directory and deletes it after inspection. Set temporary storage
on the work drive in the test shell. These relative paths assume sibling
checkouts. For a standalone installation, set `$runner` to the path to
Autotest's `run.py` and `$scratch` to your private temporary directory.

```powershell
$runner = (Resolve-Path ..\skyrim-autotest\development\tools\build\run.py).Path
$scratch = (Resolve-Path ..\..\Local).Path
$env:TEMP = $env:TMP = $env:TMPDIR = $scratch
$wav = Join-Path $scratch ("voice-" + [guid]::NewGuid() + ".wav")
python -IB -X utf8 $runner polygon status --broker $lab
python -IB -X utf8 $runner polygon warmup --broker $lab
try {
    python -IB -X utf8 $runner polygon self-test --broker $lab --wav $wav
    if ($LASTEXITCODE) { throw 'Voice self-test failed' }
} finally {
    if (Test-Path -LiteralPath $wav -PathType Leaf) { Remove-Item -LiteralPath $wav }
}
```

`status` checks module and file presence. `warmup` exercises the selected
models in memory and reports each separately. It warms only that process.
`self-test` sends “Проверка связи.” through Piper and Whisper. A mismatch
is a real recognition difference. Do not rewrite the decoded text to force a pass.

### Check a spoken question and a separate reply

The standalone kit includes the following check. Use a trusted Autotest
checkout containing `Broker.speak_listen`. Supply its actual location.

```powershell
& $python -IB -X utf8 "$lab\tests\check_voice_turn.py" --autotest ..\skyrim-autotest
```

The check first returns an exact copy of “Сделай скриншот.” through the
memory driver after a one-second delay. The worker must retain the playback
receipt and refuse that copy as `incomplete`. The check then synthesizes
“Я не готов.” into a temporary WAV. It verifies a busy
reservation, a different spoken prompt followed by that reply, and a new
prompt followed by silence. Add `--all` to test a quiet copy of “Снять.”
before the independent objection “Снять не надо.” This mixed turn must
return a playback receipt and `incomplete`. The objection by itself
must reach the client. The longer check also covers other commands,
negative answers and an open question. No game or system audio device is used.

For a client integration check, start the broker from `$lab/tests/loopback`
with the same explicit Python, configuration and a temporary lock. Set
`SPEECHBROKER_TEST_REPLY_WAV` for that child process to an absolute local
PCM16 mono 16 kHz WAV or the value `silence`. This in-memory test driver
discards playback and consumes the player's recording once per process, on
the first input stream, even when the capture limit cuts it short. Without
the variable it exercises the older playback-to-input loopback test. The
production entry point never consults this test variable. Use only the
simulator for such tests.

### Additional checks in the full Speech Broker checkout

For repeatable development checks, run the following from the same checkout.
The optional integration checks use the local weights and the Audiolab WAVs
materialized by Git LFS. The last one uses a trusted Autotest test fixture,
a disposable SQLite channel and the test fixture's storage backend. It checks
the synthesized question and answer, rejection of clipped or split input, recovery by
text, duplicate delivery and two separate commands from the same recording.
A second session checks a complete phrase followed by an interrupted word
both with and without 400 ms of quiet room tone. Only the full two-phrase
recording should reach the dialogue.
The test checks that the executor received no game commands. It never
attaches to a real session.

```powershell
& $python -IB -X utf8 -m unittest discover -s "$lab\tests"
& $python -IB -X utf8 "$lab\tests\check_voice_offline.py" --takes --loopback
& $python -IB -X utf8 "$lab\tests\check_dialogue.py" --autotest ..\skyrim-autotest
```

Use `--corpus` instead of `--takes` for the full reference set. The test
still requires the labeled complete phrases to produce finals, clipped speech
to return `incomplete` and silence to return `no_speech`. It checks that
the worker rejects the original 22.05 kHz files before using Audiolab's
reader to resample them in a temporary directory. Source WAVs remain unchanged.

Add `--padded` to `check_voice_offline.py` to repeat every labeled take
with 400 and 1600 ms of digital silence, 400 ms of one-step noise and
400 ms from the start of `takes/silence.wav`. The test checks each
decision and the full duration of accepted WAVs through v1. It also
checks the acoustic boundary directly with 1 to 160 trailing samples
at zero, one and two PCM16 steps. These extra examples are excluded
from the word error rate.

The report separates recordings from synthesis. It counts exact matches
with Audiolab's case and punctuation normalization. Word error rate (WER)
is the sum of word edits divided by the sum of reference word counts.
A refused unlabeled phrase counts as missing words. Clipped and silent
cases never contribute to WER. These figures describe this set of takes
and do not measure recognition accuracy on a player's microphone.

Use [compare_decoding.py](../tests/compare_decoding.py) for recognition
quality on recorded speech and 20 synthesized lines of Russian dialogue.
The default measures one configuration. `--compare-beams` adds two
alternative search widths on the same audio. Use `--negation-pairs`
to compare 32 affirmative and negative pairs, or `--validation` for a
separate set. [Test notes](../tests/README.md#decoding-comparison)
explain lost, inserted and displaced markers and direct reversals.

For synthetic readiness and stop replies, run
`tests/check_short_replies.py --config <profile>`. It groups identical
PCM16 inputs before scoring and uses the memory capture backend.
See [short replies](../tests/README.md#short-answers-to-a-spoken-prompt-2026-12-30-utc)
for ambiguous pairs and separate results for “Стоп” and “Топ”.

For the full client path, add `--negation` to the `check_dialogue.py`
command above. It sends a human and a synthesized prohibition, checks
the position of “не” and varies silence around the recording. Use
`--negation all` for all 36 variations. Add `--loopback` to verify a
simulated spoken prohibition and its interrupted version. The test
agent requests clarification and never issues an in-game command.

Use `--long` with `check_dialogue.py` to synthesize the same 20 phrases
as one WAV. The check runs outside the timed dialogue. It verifies the
WAV receipt, a transcript spanning 30 seconds, the first and last
phrases and the order of literal “не” and “нет”. Word edits and the
number of intact phrases in order are reported separately. See the
[continuous speech results](../tests/README.md#continuous-speech).

Add `--measure` to `check_dialogue.py` to time seven recorded phrases
through the warmed Autotest client before opening the test session.
The reported real-time factor divides total transcription time by total
audio length. It includes local client checks and transfer, excludes WAV
copying and warmup, and does not include player pauses or game actions.
Both scripts accept `--config` to check another installed model.

Run the following in a fresh process to measure five simulated Russian
replies directly through `speakListen`.

```powershell
& $python -IB -X utf8 "$lab\tests\measure_turn.py" --config $config
```

The report separates ASR load, warmup after load and median times for
rendering, the echo guard and recognition. `closeToFinalMs` runs from
input close through echo detection and recognition. The input and output
audio durations describe samples transferred in memory. The input
already contains the closing pause. These durations do not measure a
physical device or time inside the game.

For a full client check, add `--loopback` to `check_dialogue.py`. A separate
test process substitutes an in-memory driver before importing the provider.
It exercises the real client, protocol, speech models and disposable
dialogue channel. It refuses a busy input and a capture interrupted at
1800 ms, then accepts a text turn and a new voice turn. The same event
cannot capture a second time after either an interruption or a successful
turn. The simulated playback acknowledges delivery only.

In `check_voice_offline.py`, `--loopback` substitutes an in-memory audio driver.
It sends real Piper output through simulated stereo playback and mono capture at
11.025, 16, 44.1 and 48 kHz, then checks the transcript and timing. Run while the shared
audio reservation is free. Add `--lease-probe <path-to-voice-capture-control.exe>`
to check mutual exclusion in both directions. The native test process
holds its reservation during competing worker requests, then the worker
holds its own during each simulated stream. Both release on close.
Neither side opens an audio endpoint.

## Live audio and coexistence

Only select physical endpoints after the person agrees to use them. List
`polygon devices --broker $lab` with the same runner. Choose an unambiguous
Windows WASAPI input and output ID. A changed or duplicate name requires a
new selection. A failed or timed-out playback can already have made sound.
Never automatically retry. A playback receipt cannot establish that anyone
heard the reply. Always retain a text path to interrupt a session. Short words
such as “Стоп” can be misheard.

* The worker opens at most one chosen endpoint at a time. It closes the
  input before decoding and stores no microphone WAV. A click alone cannot
  start a turn. The default onset needs 60 ms over the RMS threshold in
  PCM16 units. The closing pause is configurable from 400 to 5000 ms.
* Use the same absolute `--listen-lock` for all live clients, including legacy
  listeners. Autotest defaults to `%LOCALAPPDATA%\Skyrim Autotest\voice\listen.lock`.
  Live requests reserve audio before ASR startup or rendering. An existing
  lock means `busy`, even for an old PID. A rejected request cannot later
  start playing as the device becomes free. File transcription and synthesis
  remain available while live audio is reserved. On Windows the worker's
  own file is removed on last close, including forced process exit.
* This version of the game Voice Adapter and the worker also reserve
  `Local\SpeechBroker.Audio.v1` in the Windows session. File input stays
  independent. Older DLLs have no such interlock. Pause in **SpeechBroker →
  Recognition** or set `adapters.listen` to `false` in `speechbroker.json` for
  a game profile using an external operator. Give the outgoing device time
  to close. If a native capture attempt found the device reserved, pause and
  resume after the worker releases it. The worker never takes over a live device.
* Game log controls are independent. New defaults omit the words from the
  bridge and Voice Adapter logs. Existing explicit settings still apply.
  Review `log.speechText` in the bridge and `models.arbiter.logSpeechText` in
  `speechbroker-voice.json` before collecting diagnostics. Clients and other
  plugins have their own storage policies.

## Worker protocol v1

Launch once per conversation. Use `& $python -I -B -X utf8 "$lab\voice_worker.py"`
with optional absolute `--config` and `--listen-lock`. A trusted parent owns
stdin and stdout. UTF-8 JSON lines are sequential, one request and one reply,
at most 65,536 bytes each including LF. EOF exits. Diagnostics go to stderr.
Never put secrets or raw transcripts into diagnostic logs.

```json
{"version":1,"id":"t1","op":"transcribe","timeoutMs":90000,"args":{"wav":"D:/Private/player.wav"}}
```

Use a fresh 1–96 character ID from `[A-Za-z0-9._:-]` per process and an
integer budget of 100–180000 ms. The parent must enforce a hard deadline and
discard a worker after a timeout, broken framing or lost acknowledgement.
Native model calls cannot always be interrupted. A timed-out output file may
exist. Use only acknowledged files. A successful reply carries `version`,
`id`, `ok: true` and `result`. Failure carries `ok: false` and
`error: {code, message}` with no partial transcript. Invalid framing can have
a null ID. Operations accept exactly the fields below.

| Operation | Arguments | Result |
|---|---|---|
| `status` | `{}` | `asr`, `tts`, `audio`, `speakListen`, `languages`, `voices`, `model`, `issues` |
| `warmup` | `{}` | `asr`, `tts`, `device`, `model`, `elapsedMs`, optional `cpuThreads` on successful CPU ASR (0 for the library default) |
| `devices` | `{}` | `inputs` and `outputs`, each a list of `{id,name}` |
| `synthesize` | `text, voice, wav` | `wav, sampleRate, audioMs`, create-only |
| `speak` | `text, voice, outputId` | `outputId, sampleRate, audioMs, played` after drain |
| `transcribe` | `wav` | One final utterance |
| `listen` | `inputId, maxMs` | One final utterance, capture limit 500–120000 ms |
| `speakListen` | `text, voice, outputId, inputId, maxMs, echoGuardMs` | `playback` and exactly one of `utterance` or `listenError` |

### A single half-duplex turn

Check `status.speakListen === true` for protocol support. Separately check
`asr`, `tts`, `audio`, the selected voice and both device IDs. A missing
capability means the client can still use the older individual operations.
All six fields are mandatory. The capture window uses the same limits as
`listen`. The guard is an integer from 0 through 3000 ms. Start with 250 ms.

```json
{"version":1,"id":"q1","op":"speakListen","timeoutMs":90000,"args":{"text":"Сейчас проверю сцену.","voice":"ru_RU-irina-medium","outputId":"out-03b292bd74851a8a910f1c9e","inputId":"in-03b292bd74851a8a910f1c9e","maxMs":6000,"echoGuardMs":250}}
```

The IDs shown are the simulator's. Use `devices` for real selection. Both
locks cover model startup, rendering, one output, drain and close, the guard,
then one input until close. A reply during playback or the guard will be missed.
After capture, `speakListen` checks for a delayed digital copy of its own
prompt before recognition. A close waveform match returns the playback
receipt and `listenError.code = "incomplete"`. The worker checks both the
start of sustained sound and the strongest part of the first two seconds.
If a quiet copy precedes a louder reply, it rejects the mixed turn as a
whole. No transcript is delivered. Ask for a separate answer or use text.
Check recording routing if this persists. Identical words alone never trigger
the check. Short fragments, distortion or room echo can still get through.
Keep the guard and use a headset when possible. A separate `listen` request
has no access to audio from previous operations.
Recognition runs after releasing the devices. The capture clock starts with
the input, and `utteranceId` equals the request ID.

Allow time for the full capture window, the guard, synthesis, playback,
device startup and recognition within a single `timeoutMs`. If the rendered
prompt leaves too little time for the guard and capture window, the worker
declines to start playback. A failure before confirmed output returns the
ordinary `ok:false` error. After a confirmed drain and close, `ok:true`
always carries the `speak` receipt in `result.playback`. Read either the
complete `result.utterance` or `result.listenError` with `code` and `message`.
For example, a silent turn returns `listenError.code = "no_speech"` with no
utterance. Never replay automatically if a deadline expires, an output fails
or a reply is lost. Keep a text alternative available.

In a readiness check prefer “Я готов” or “Я не готов” to a single word.
Synthetic “Готов” and “Не готов” sometimes sounded like “Готовь” and
“Не готовь” to the decoder. The worker passes the actual reading through.
The client decides when to ask again and whether any action is authorized.

### Audio and transcript contract

Use absolute local WAV paths, mono PCM16 at 16 kHz, up to 120 seconds.
The RIFF size must match the file. Use one format chunk and one complete
data chunk. PCM and WAVE_FORMAT_EXTENSIBLE PCM16 with valid framing are
accepted, including padded metadata. Malformed sizes, inconsistent sample
layout or a second data chunk fail before recognition.
Synthesis accepts 1–500 printable characters with a voice from `status`.
The worker disables Piper duration and generator noise for repeatable checks
and leaves 160 ms before speech and 400 ms after it.

Choose a new filename in an existing local directory. The worker closes
and flushes the recording in that directory, checks the deadline and
publishes the complete WAV only if the requested name is still free.
Handled write errors remove the temporary file. A forced process exit
can leave a `.speechbroker-*.tmp` file in the selected directory. Keep
each session's outputs in a disposable directory and discard unacknowledged
files after the worker exits.

An utterance has `utteranceId` equal to the request ID, `language: "ru"`,
`final: true`, `audioMs`, `startMs`, `endMs`, `text` and ordered `segments`.
Each segment carries `text`, `startMs`, `endMs`, `score` and `noSpeechProb`.
Join segment text with one space. Timing refers to the original audio,
including any discarded wait before microphone onset. The capture buffer
keeps up to 800 ms before three consecutive 20 ms blocks confirm speech.
This gives a quiet word such as “не” room before a louder verb. If the
extra lead is entirely digital silence, capture keeps only 300 ms before
the trigger. Reads follow cumulative sample positions to avoid drift.

For short commands Whisper Small keeps up to 800 ms of the input on
either side of detected speech. A long wait outside a quiet opening can
push an otherwise short command past the decoder's two-second threshold.
For a quiet opening the worker excludes exact leading and trailing zeros
from decoding at sample precision. Even a single zero can affect the
reading. With at least 20 ms of padding it can also exclude whole
milliseconds of dither at the new edges. Interior samples stay intact.
The worker restores the leading offset rounded to the nearest millisecond.
The end-of-speech check and reported duration use the full recording.

In `listen` on CPU, when Small excludes at least 20 ms of padding for a
quiet onset, the decoder also receives “Скажи,” as preceding context for this
one request. Rate conversion had sometimes turned a soft three-word
command into a different phrase without “не”. The cue provides a sentence
opening without specifying the next words or their polarity. It never
becomes a prefix added by the worker to the returned text. Other requests,
including WAV transcription, do not receive it.

Turbo and commands longer than two seconds use the decoder's usual
padding. Speech recognition can still miss a quiet word or introduce a
negation. The worker never inserts or removes words to correct a guess.

Segment scores,
`completeness` and nullable `terminalFall` are estimates. A recording can
be syntactically unfinished despite a closing pause. The worker rejects a
missing closing pause at the live limit. For WAV input, an energetic cut
close to a recognized word returns `incomplete`. The decoder can also omit
the beginning of the next word. If its last timestamp lies at least 200 ms
before the end, the worker checks for 40 ms of sustained energy above the
local background at the cut. This heuristic can miss a quiet onset or reject
a new noise burst. Blank trailing fragments do not enter the completeness
estimate. A malformed model segment fails the whole request.

Trailing silence can hide an interrupted word. The cut check also looks
at the last 10 ms before a tail whose samples lie between −2 and +2 in
PCM16 units. This covers digital silence and very low noise such as
dither. The check ignores a constant DC offset in that window. The decoder
receives the original waveform and the client retains its full duration.
Louder noise can still mask a cut. A hard noise gate can make a finished
phrase end abruptly.

Timed words must reproduce the decoder's segment text after normalizing
whitespace. A mismatch such as a missing negation returns `model_error`
without delivering earlier fragments. Without word timings the worker
divides the original segment duration among sentences by text length.
Zero confidence in the last word lowers the completeness estimate. If the
model supplied no confidence, the worker omits that factor.

Handle `no_speech` and `incomplete` as requests for another turn.
Other codes are `invalid_request`, `unavailable`, `busy`, `timeout`,
`device_error`, `model_error` and `internal_error`. Keep transcripts
as user input. They confer no authority to run commands.
