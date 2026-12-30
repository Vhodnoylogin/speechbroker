# Local voice checks

See [worker setup and commands](../docs/voice-worker.md). Use the isolated
worker and a disposable directory outside Git. No test here needs a game,
microphone, speakers, a cloud service or a real conversation.

## Turbo CPU turn latency, 2026-12-30 UTC

Run `python -IB tests/measure_turn.py --config <local-cpu-profile.json>`
with the worker interpreter. Use the same Russian voice, model and pause
for both runs. Set `workerCpuThreads` to 0 for the library default, then
omit the key for automatic selection. Unset `OMP_NUM_THREADS` for this
comparison. The probe uses 44.1 kHz memory streams and five distinct
Irina Medium responses, including three negatives. It checks playback,
the final transcript, negation markers and release of the shared lock.
The driver consumes samples immediately. Input and output durations are
audio lengths. Only the guard and processing times use a wall clock.

On a Ryzen 9 7950X (16 cores, 32 logical CPUs), Whisper Turbo int8,
beam 3, the encoder accounted for over 90% of warm inference on five
short recordings. Twelve CPU threads approached the performance of
sixteen with more room for the game. No inference window was shortened.

| Median or one-time cost in ms | Library default | Automatic (12 threads) |
| --- | ---: | ---: |
| ASR load once | 3039 | 3108 |
| Warmup once after ASR load | 10375 | 8172 |
| Render prompt | 43 | 44 |
| Playback close to input start | 250 | 250 |
| Input close to final response | 6258 | 4023 |
| ASR within that interval | 6253 | 4020 |
| Autotest client, seven warm WAV requests | 6459 | 4338 |

All five normalized replies matched in each run. Both client runs used
the same 17.152 seconds of audio and produced the same reply WAV.
The 1600 ms end-of-speech pause precedes input close. Device latency,
room acoustics and concurrent game load remain outside these numbers.

### Autotest integration with Voice v1 preview r4

Skyrim Autotest reported 24/24 checks through its packed MCP client
at `a11871a` and the r4 archive (`ad53f698184f`, SHA-256 prefix).
Each model returned the intended meaning for ten independent replies
and rejected both playback copies as incomplete. Median warm request
times were 1878.5 ms for Small and 4916.5 ms for Turbo. This measurement
includes the spoken prompt and simulated capture. It cannot be compared
directly to the input-close figures above. The test used memory streams.

The client for two-way voice moved to Autotest's `dev/voice-control`.
Use that checkout for these tests. The game test runner is independent
of this client. An installed Autotest 0.7.0 core alone does not provide
the two-way voice session tested here.

The unpacked r4 kit also passed `check_voice_turn.py --all` with the
client at `25147363607c` for both models. The memory driver supplied seven
answers per model, silence, a copy of the question and a quiet inverted
copy before an objection. Neither playback copy produced a final reply.

### Why the worker keeps a full encoder window

An offline experiment with faster-whisper 1.2.1 and CTranslate2 4.8.4
removed only zero padding after the last feature of a short request.
No audio samples were cut. With eight CPU threads, beam 3 and 1200
frames instead of 3000, Turbo returned 112/138 exact transcripts and
43 word edits in 455 words. It missed one “не” and repeated one
prohibition. On the separate set it matched 53/60 with 11 edits in
183 words and repeated another prohibition. Six interrupted requests
and silence were correctly refused.

On a focused follow-up with twelve threads, even 1600 and 2000 frames
added an unspoken sentence to a question. Suppressing timestamp tokens
at 1200 and 1600 frames extended short phrases with unrelated text.
Keep the full 3000 frames. This experiment concerned the external worker.
The native game's independent context check is recorded below.

## Delayed playback in a spoken turn, 2026-12-30 UTC

The memory driver can route playback back to input one second after the
guard. Before the waveform check, the client received “Сделай скриншот”,
“Я готов” and “Сейчас проверю сцену” as player replies to the same prompts.
With the check, all three returned `playback` and `listenError=incomplete`,
without a transcript. The standalone [client test](check_voice_turn.py)
includes the screenshot case and an independent answer.

Run `tests/check_prompt_copies.py` with the Audiolab interpreter to repeat
the waveform comparison. It uses Irina Medium, 12 prompts and 11.025, 16,
22.05, 44.1 and 48 kHz simulated inputs. Each returned signal is delayed,
inverted, scaled to 42 percent and mixed with low-level noise. The worker
detected 60 of 60 copies. It rejected none of the 660 unrelated pairs,
the 560 comparisons between opposite members of 56 command pairs in both
directions, or the 480 pairings with 40 independent recordings including
cuts. This checks copy detection alone. Normal transcription may still
refuse silence or a cut word.

The strongest 400 ms can belong to a louder player reply. Testing just
that window missed a quiet “Снять.” before “Снять не надо.” The worker
also tests 400 ms beginning at the first sustained signal above the
configured capture threshold. Both windows are within the first two
seconds of the input. With the earlier probe the worker detected all 660
mixed turns. Each concatenated a copy at 23 percent amplitude and an
independent reply before the simulated device conversion. A matching
window can occur anywhere in the output prompt.
Absolute normalized correlation must reach 0.96. No word list is involved.
Room acoustics, high noise, clipping, time stretching and partial overlap
are outside the measured result. This does not replace a physical echo
canceller. A second independent rendering with identical samples is also
a copy for this check. Individual `listen` and `transcribe` are unchanged.

### Autotest integration with Voice v1 preview r3

`SpeechBroker-Voice-v1-preview-r3.zip` from `636ad57` has SHA-256
`1cabd7ecf4e270ade0759d58decd5645dfc85e05adf12afc102e46fd0769a8ab`.
The Skyrim Autotest team reported 16/16 simulated turns through MCP
from its 0.7.0 VR archive (`a11871a`). Each model ran the same eight
cases. The worker supplied speech or a listening error. Autotest made
the decisions below.

| Input after playback | Result on both Small and Turbo |
|---|---|
| A returned “Снять” alone or a quiet copy before “Снять не надо” | Playback receipt and `incomplete`, no text or action |
| Independent “Снять не надо” or “Не снимай” | Stop |
| “Я не готова” | Wait |
| “Я готов” | Ready |
| “Сделай скриншот” | Screenshot request |
| Open question | Speech |

Autotest also checked duplicate rejection, silence and a final spoken
notice. The simulator used no microphone, speakers or running game.

Separately, the Speech Broker [dialogue check](check_dialogue.py) with
`--measure --negation all --long --loopback` and four CPU threads kept
“не” in all 36 boundary variations of a single recording with each
model. Small misheard one word each time. Turbo matched every word.
The median warm client time across seven recordings was 1,681 ms with
Small and 5,634 ms with Turbo. These measurements exclude capture and
playback. The [continuous speech](#continuous-speech) results repeated
with both profiles.

## Short answers to a spoken prompt, 2026-12-30 UTC

Run `tests/check_short_replies.py --config <profile>` with the Audiolab
interpreter. The diagnostic uses the configured voice, 16 kHz PCM16, the
44.1 kHz memory input from the client test and the normal live decoder.
It never opens an endpoint. It prints synthetic references and results
only. Use `check_voice_turn.py --all` to verify the full Autotest exchange.

With Piper 1.7.0, Irina Medium and deterministic synthesis, 32 spellings
produced 30 distinct PCM buffers. The pairs “Готов.” / “Готовь.” and
“Не готов.” / “Не готовь.” each had identical samples. Piper produced the
same final consonant in each pair. Specifying a soft consonant in raw
phonemes changed the waveform but did not reliably separate the short
answers. A decoder prompted with candidate commands also changed the
control “Готовь.” to “Готов.”. The worker leaves those words as decoded.

The comparison counts each signal once. It excludes conflicting reference
words from exact matches but still checks any shared “не” or “нет”. A
refusal counts separately. With four CPU threads and the same 30 signals,
Small and Turbo each had 23 of 28 unambiguous word sequences correct,
no refusals and no missing or added negation markers. Word comparisons
ignore case and punctuation, so they cannot establish whether “Снять?”
was a question or an instruction.

| Synthetic reply | Small | Turbo |
|---|---|---|
| Готова. | Готово! | Готово. |
| Не готова. | Не готова. | Не готово. |
| Снять! | Снятие! | Снять |
| Снять? | Чинять! | Снятия. |
| Стоп. | Топ. | Супь. |
| Стоп! | ТОП | ТОП |
| Топ. | Топ. | Топ. |

Both models preserved “Я готов”, “Я готова”, “Я не готов”, “Я не готова”,
“Сделай скриншот”, “Не снимай”, “Снять не надо”, “Отмена” and “Подожди”.
Prefer full replies in examples. Keep “Топ” as ordinary text. These tests
use a single synthetic voice. See the separate recording and native
checks below for failures that are absent from this set.

## CPU comparison, 2026-12-27 UTC

The 45 local [takes](../takes) include 34 recorded speech examples, four
synthetic examples, six clipped phrases and one silence recording. The
speech examples include difficult cases such as whispering, noise, English
and rapid or hesitant speech. The table uses the 111 reference words in
the 34 recordings. It excludes clips, silence and synthesis.

| Model, CPU int8 | OMP_NUM_THREADS | Exact recordings | Word edits / words | Median / max request | Real-time factor | Dialogue in 30 s |
|---|---:|---:|---:|---:|---:|---|
| small | 3 | 21/34 | 26/111 | 1961 / 2218 ms | 0.81 | Passed |
| large-v3-turbo | 3 | 25/34 | 14/111 | 7161 / 7321 ms | 2.93 | Timed out |
| small | 6 | 21/34 | 25/111 | 1313 / 1491 ms | 0.54 | Passed |
| large-v3-turbo | 6 | 25/34 | 14/111 | 5083 / 5427 ms | 2.08 | Passed |

These are individual measurements with default worker thread selection on a
shared 32-logical-CPU host. Model output and wall time can vary. Keep small
as the starting point for CPU dialogue. Check long or ambiguous phrases
with the player. A final transcript is not confirmation of intent.

With the environment left at three threads and `workerCpuThreads` set to
six in the worker configuration, both dialogues passed. The medians were
1383 ms for small and 5069 ms for Turbo. Both models reproduced their
six-thread corpus scores. The worker setting selects the recognizer's
pool without changing the global OpenMP environment.

- `check_voice_offline.py --corpus` checks the full set. Both models rejected
  all six clips and silence at three threads. Small matched two of the four
  synthetic examples exactly and Turbo matched three.
- `check_dialogue.py --measure` timed seven warmed requests totaling
  17,152 ms of recorded audio. The subsequent dialogue uses Autotest
  0.6.0a7's unchanged 30-second test fixture. A late turn fails the test.
  The test never resubmits uncertain speech. Reading the answer WAV back
  and measuring the seven requests happen outside the timed conversation.
- The in-memory endpoint simulation also covered 11.025, 44.1 and 48 kHz.
  The three captures reported 3760 ms each. The native reservation probe
  checked exclusion in both directions without opening a device.
- `check_dialogue.py --loopback` uses [the in-memory process](loopback/voice_worker.py)
  on both sides of a spoken exchange. It requires an isolated interpreter,
  checks the endpoint identity and rejects overlapping streams. The driver
  stores one buffer in memory, consumes it once and never imports PortAudio.
  Both profiles completed the busy, text and voice sequence. No game
  command was sent. The playback receipt leaves hearing unconfirmed.
- Autotest's `polygon self-test` reproduced “Где я сейчас нахожусь?” on
  both CPU profiles. The 2186 ms file matched its receipt each time.
  The client reported `deviceTested=false`.

The corpus Git tree was `295db30f726fbd96203b4a1fee2e121b2a4d4995`.
The test environment used Python 3.12.9, faster-whisper 1.2.1, CTranslate2
4.8.4, Piper 1.7.0 and NumPy 2.5.3.
The small model hash is in the setup guide. The local Turbo `model.bin`
SHA-256 was `e76620f83d5f5b69efd3d87e3dc180c1bd21df9fbebacfd4335e5e1efcc018da`.

## Interrupted second phrase, 2026-12-27 UTC

`check_dialogue.py` combines the synthesized “Проверка связи.” with the
first 720 ms of `door-closed.wav`. This makes a valid PCM16 container
with an audible start of “Закрой” after the first phrase. Both CPU models
omitted the onset from their timestamps. Before the fix, both workers
returned the first phrase as final. The Small integration test confirmed
that the dialogue accepted the partial message.

With six worker threads both models returned `incomplete`, left the
conversation empty, then delivered the complete two-phrase control
exactly once. The original turn, text recovery and repeat checks run in
their own 30-second session. Combining all the checks in the same session
had exceeded that limit on Turbo. The in-memory endpoint checks passed
with both models. No physical devices were used.

A four-thread check varied the exact cut position. Each row uses the
complete first recording and a prefix of the second, with no extra gap.
The radio WAV had SHA-256 prefix `45149040c385`.

| First | Second | Cut while speaking, ms | Controls, ms |
|---|---|---|---|
| Door | Radio | 260, 320, 400, 480, 560, 680, 820, 960, 1150 | Full WAV |
| Radio | Door | 620, 720, 860, 1100, 1400 | 200, 320, 500, 1800, full WAV |

Both models now rejected 14/14 interrupted turns and accepted all six
controls. Eight of the 14 cuts per model had previously produced a
partial final. These positions cover this pair of recordings only. The
first three controls on the second row end during the recorded lead.
The later near-silence check repeats the interruption at 720 ms with
400 ms of room tone. The two interrupted inputs have separate event
IDs. Neither may enter the dialogue before the complete control.

## Concurrent output, 2026-12-27 UTC

Four independent Windows processes wrote different PCM lengths to the
same new output path in each of 40 rounds. One complete file appeared
per round. All 120 losing writes were refused. Each WAV length matched
its successful writer. The temporary directory contained only those 40
files before cleanup. Unit tests also simulate a failed write after 160
frames, a short write, a flush error, a competing writer and expiration
during output. The caller receives no success for any of these cases.

## Word alignment, 2026-12-27 UTC

Across the same 45 inputs Small emitted 46 segments with 143 timed words
and Turbo emitted 46 with 147. In both cases joining the timed words
reproduced each segment's text. Turbo gave two individual words zero
duration within longer phrases. The checks validate the duration of each
delivered phrase and allow those individual word estimates.

The mismatch where the segment includes a negation but its timed words
omit it, zero word probability and missing word timestamps are simulated
decoder cases. Neither model produced these alignment issues on this set.
The model can still omit “не” in both outputs, as in the
[decoding comparison](#decoding-comparison).
In the zero-probability test the completeness estimate for
“Да.” falls from 0.8 to 0.4. With no probability it stays at 0.8.

## Digital silence after a cut

The recordings in `calibration.json` include 16 finished phrases and
six interruptions when combined with the filename labels. Appending 400
or 1600 ms of zero samples to the interrupted recordings used to produce
12 partial finals on Small and 12 on Turbo.

The first version of `check_voice_offline.py --corpus --padded` checked
the signal at every padding length from 1 to 160 samples. It then ran
every labeled recording with both long pauses through the local worker.
Only this second step runs ASR. The test discards the temporary variants.

The direct check matched all 3,520 labels, including 960 interruptions.
At the protocol boundary Small and Turbo each accepted all 32 complete
variants with their full durations and refused all 12 interruptions. A recording
with a noise gate may resemble an abrupt cut. These signal checks
cannot establish the player's intent.

### Near-silent tails, 2026-12-28 UTC

In a separate Small check, adding 400 ms of one-step noise or the first
400 ms of the recorded `silence.wav` to each interruption resulted in
12 partial finals. This room recording peaks at two PCM16 steps in the
selected interval. The worker now measures the end just before such a
quiet tail while keeping all the input samples for the model. Stronger
noise and different microphones need separate checks.

`--padded` now includes the two quiet variants alongside both durations
of digital silence. It also checks the sample boundary at all three peak
levels directly. Zero-padded and near-silent examples share the original
labels. Exact lexical scores still use the unmodified recordings.

On both six-thread CPU profiles the direct check matched all 10,560
boundaries. Each worker accepted all 64 complete variants with the
original duration plus the added tail and refused all 24 interrupted
variants as `incomplete`. The native reservation checks passed in both
directions at all three simulated sample rates. These are file and
in-memory results. No physical endpoint was opened.

The boundary search walks backward one second at a time. A 120 s float32
input with 100 s of padding used about 95 KiB of peak temporary memory in
Python's `tracemalloc`, down from 9,376 KiB for the full-array search.
This measurement excludes the original PCM and the speech models.
All 3,945 comparisons with the last sample above two PCM16 steps agreed.
They included all 45 input recordings, their padded variants, random
edges and one-second boundaries up to 120 seconds. In a separate signal
check, 432 abrupt sine endings were rejected and 432 fades were accepted.
These last two checks exercise signal analysis only.

With the bounded search the full 45-take check saw 21/34 exact recordings
and 25 edits in 111 words for Small, 25/34 and 14 edits for Turbo.
Both accepted all 16 labeled complete takes and rejected all six cuts and
silence. Small also repeated the 88-variant check with identical decisions.

Both profiles passed `check_dialogue.py` with `--long --loopback`,
including the resumed word with a quiet tail. The fixture refused three
interrupted inputs and one split WAV, then delivered the complete
recording once. The answer hash began with `9c8502de2ca8` on both
profiles. The seven warmed Turbo calls in that run had a median of
6,098 ms and a maximum of 7,386 ms.

## Pitch comparison

Build [voice-prosody](../../../adapter-voice/tests/README.md) with the
Voice Adapter tests. From the Speech Broker checkout set `$probe` to
the absolute path of `voice-prosody.exe` and use the Audiolab interpreter.

```powershell
$lab = (Resolve-Path development/tools/audiolab).Path
& "$lab/.venv/Scripts/python.exe" -IB -X utf8 "$lab/tests/check_prosody.py" $probe
```

The check sends the same local float32 samples to each tracker and checks
each pitch, the number of complete 40 ms windows and the estimate of
terminal fall. It holds the speaker range at 100–300 Hz to isolate the
fall calculation. The live range uses a histogram while Audiolab uses
percentiles of the available recording. The test does not compare those
two range estimators.

On 2026-12-28 UTC Audiolab initially omitted the last complete window on
nine of the 45 inputs. The native tracker retained it. After aligning
window boundaries, the PCM16 noise floor and the 100 ms lower limit for
terminal fall, both trackers agreed across 5,019 windows in the 45 WAVs
and 286 windows in 17 synthetic signals. The comparison used relative
tolerance 0.000001 for pitch and absolute tolerance 0.000001 for fall.
The probe also refused five malformed inputs without returning a track.

## Decoding comparison

From the Speech Broker checkout use a local worker configuration with
the model and CPU thread count you want to test. All recordings, model
weights and the Piper voice must already be present. The script works in
memory and prints only counts and timings.

```powershell
$lab = (Resolve-Path development/tools/audiolab).Path
& "$lab/.venv/Scripts/python.exe" -IB -X utf8 "$lab/tests/compare_decoding.py" --config $config --compare-beams
```

Omit `--config $config` to use `audio.json`. Omit `--compare-beams` to
measure only the worker default. A beam is one candidate sequence the
decoder follows. This check compares widths 1 and 5 with the default 3.
All widths use the same model and PCM for each input. The order rotates
between inputs. The worker configuration on disk stays unchanged.

The default corpus contributes 34 recorded phrases and four synthetic
phrases with text references. Six clipped recordings and silence must
be refused. The dialogue set adds 20 Russian sentences generated by
Piper, including requests, corrections and negations. It measures a
synthetic loop and cannot predict microphone accuracy. The median and
90th percentile cover recognition and analysis of the 58 speech inputs
after warmup. They exclude synthesis, file reads and the seven controls.

Each row counts exact phrases and word edits after case and punctuation
normalization. Better and worse count phrases with fewer or more edits
than at width 3. A missing final counts as deleted words. A negation
difference means that the literal sequence of “не” and “нет” changed.
This narrow check does not establish whether the speaker's meaning survived.

Add `--negation-pairs` to include [32 Russian pairs and 16 controls](dialogue_examples.py).
Each pair changes only the presence of a standalone “не”. Half put it at
the beginning and half inside the phrase. Both sides are synthesized
independently and converted in memory through the same PCM16 quantization
as the worker WAV handoff. The controls include “мне”, “небо”, “нет”
and phrases with multiple negations. Some texts also occur in the
dialogue set. Keep the categories separate when interpreting the results.

The missing and extra counts refer to individual “не” and “нет” tokens
in **final answers containing words**. A punctuation-only response
counts as `without words` and incurs all reference deletions. It also
counts as a negation difference if a marker was expected. Replacing “не” with “нет” counts as one
missing and one extra token. A refusal reduces the final count and still
contributes to word edits. Check the number of finals alongside errors
to distinguish a rejected command from an incorrectly accepted one.

For paired inputs, `exact opposite` counts a final that matches the other
reference of the same pair after case and punctuation normalization.
For “Не закрывай дверь” the answer “Закрывай дверь” counts. “Закрывает
дверь” still loses a marker but fails the exact match. An empty result
is never an exact opposite. Both the worker and child comparisons use
the same test. This measures text errors, not game actions.

### CPU baseline before the short input change, 2026-12-28 UTC

All six combinations returned 58 finals and rejected the six interruptions
and silence. The two models used six CPU threads each and int8 weights.
Each row is a single sweep on a shared host. The dialogue column measures
the [20 newly synthesized phrases](dialogue_examples.py) individually.

| Model | Width | Recorded exact | Recorded edits | Dialogue exact | Dialogue edits | Recorded phrases better / worse than width 3 |
|---|---:|---:|---:|---:|---:|---:|
| Small | 3 | 21/34 | 26/111 | 14/20 | 8/72 | — |
| Small | 1 | 22/34 | 24/111 | 15/20 | 7/72 | 2 / 0 |
| Small | 5 | 21/34 | 25/111 | 14/20 | 8/72 | 1 / 0 |
| Turbo | 3 | 25/34 | 14/111 | 20/20 | 0/72 | — |
| Turbo | 1 | 25/34 | 14/111 | 20/20 | 0/72 | 0 / 0 |
| Turbo | 5 | 26/34 | 12/111 | 20/20 | 0/72 | 1 / 0 |

On the four existing synthetic takes Small matched 2/4 at each width.
Turbo matched 4/4 at widths 3 and 5 and 3/4 at width 1. This comparison
uses resampled floats in memory. The v1 corpus check also quantizes
converted WAVs to PCM16. The small differences between widths on these
recordings give little reason to change the worker default.

For example, `inside-word.wav` contains “Дверьми не хлопай”. In the
six-thread CPU check on 2026-12-28 UTC, Small lost “не” at all three
widths, while Turbo retained the whole phrase. At width 1 the incorrect
Small transcript still had a completeness estimate of 0.7834. That
estimate describes the end of the turn. Verify consequential instructions
with the player before acting on a transcript.

In a separate Autotest `polygon self-test` both models received the same
1814 ms synthesized “Не закрывай дверь.” WAV (SHA-256 prefix
`17ed198f3e2d`). Small preserved “не” but returned “не закрывает дверь.”
and the client reported `mismatch`. Turbo matched the full phrase.
Checking negations alone would have missed this change in the verb.

In a separate disposable dialogue with that WAV, the test agent always
requested clarification. It then received “Уточняю текстом. Оставь дверь
открытой.” as a new text event. Submitting the same text event ID twice
created one correction. The earlier speech event carried the original WAV
hash. Both CPU profiles displayed one response per turn. No game action
reached the executor. This was an explicit test reply. The worker does
not detect the verb error automatically.

### Short commands and quiet starts

On the 1,792 ms recording `inside-word.wav`, the detector first marked
speech at 512 ms. With the default 400 ms of padding it dropped the first
112 ms. In the CPU Small test the resulting transcript was “Две ремни
хвапой”. Keeping the original start recovered “Дверьми не хвапай” with
one verb error. Turbo produced “Дверьми не хлопай” with its defaults.
The longer padding applies to at most two seconds of input. Raising
the padding for longer recordings broke a correct repeat request, and
applying it to Turbo introduced a false “не” in a quiet recording.

The capture test uses 360 ms of soft sound, a 400 ms gap and a louder
onset. The old 300 ms history dropped the entire soft part. The new
800 ms history preserves all its samples and the original clock. This
tests the audio path independently of how the decoder interprets it.

Add `--negation` to [check_dialogue.py](check_dialogue.py) to send
the human recording and a fresh “Не закрывай дверь.” WAV through the
Autotest client in isolated conversations. The test checks the WAV
digest, duration, boundaries and exact positions of “не” and “нет”.
It reports up to one other word substitution separately. Each turn
should produce one text request for clarification and no game action.
The test provides this response explicitly.

Combining `--negation` and `--loopback` also routes “Не закрывай дверь.”
through the 44.1 kHz memory driver, the real worker and the Autotest
client. The first capture stops at 1650 ms with a one-second lead. It must
release the audio lock and deliver nothing. A fresh capture of the whole
command must preserve the position of “не”, keep timestamps in the input
time base and accept one clarification. No microphone or output device
is opened.

The worker runs eight WAV variants of `inside-word.wav` through the same
client. Two end at exactly 32,000 and 32,001 samples. Three add 800 ms
of silence before speech, 1,600 ms after speech or both. Three more have
1 and 15, 13 and 3, or 12,811 and 25,589 samples of silence at the left
and right edges. The 800 ms VAD padding alone could not remove Small's
sensitivity to silent edges. Use `--negation all` for all 36 distinct
inputs, including both sets of 16 shifts below. This needs no physical
audio device.

For Small, count exact zeros at each end in samples. Measure any
remaining dither (up to two PCM16 steps) in whole milliseconds. Exclude
that dither only when the combined padding reaches 20 ms. For a
remaining signal of 300–2,000 ms, inspect its first 300 ms. When every
20 ms block in that lead is below 120 RMS on the PCM16 scale, decode
the remaining signal. Strong opening syllables keep their existing
context. Cutting all external quiet time unconditionally increased
errors on other short commands. The endpoint detector, pitch and end
check continue to use the original samples.

A CPU comparison shifted one recording by 0–15 samples, taking the same
number from the trailing silence. With 800 ms before and 1,600 ms after
the original take, whole-millisecond trimming lost “не” on 8/16 WAV
inputs. With only 16 samples of total padding it lost the word on 10/16.
Sample-accurate trimming preserved it at the expected word index on
32/32 inputs. All 32 readings still had one verb error. The live CPU
path kept the marker in 16/16 longer padded inputs before and after the
change. Silence before a command moves the reported segment times with
it, without increasing `audioMs` a second time.

On 2026-12-28 UTC both six-thread CPU profiles passed
`--negation all --long --loopback` through the local Autotest client.
Small preserved the marker on all 36 silence variants with one verb
error each. Turbo matched all 36 in full. Both isolated WAV turns had
one word error with Small and none with Turbo. Both models got the
simulated live prohibition right and refused its interrupted version.
These WAV variants come from a single speaker.

The six-thread worker comparisons at width 3 used CPU int8, the same
Irina voice and the same script on 2026-12-28 UTC. Every speech input
in this table produced a final. Both workers also refused six cuts and
silence. Neither shifted any retained markers to another word position.

| Worker | Set | Exact utterances | Word edits | Missing markers | Extra markers |
|---|---|---:|---:|---:|---:|
| Small | `--negation-pairs` | 99/138 | 63/455 | 2 | 1 |
| Turbo | `--negation-pairs` | 121/138 | 25/455 | 1 | 0 |
| Small | `--validation` | 51/60 | 10/183 | 0 | 0 |
| Turbo | `--validation` | 55/60 | 5/183 | 0 | 0 |

Both workers preserved “не” on the one negative human recording. Among
32 synthesized negatives Small lost two markers (“Не рискуй” and
“Дверьми не хлопай”). One of 16 controls gained an extra “не” in
“Теперь покажи дневник”. Neither worker added a marker in 32 positive
counterparts. The separate 24 pairs and 12 controls did not reproduce
these errors. The first set includes some repeated phrases and the
second uses the same synthetic voice.

A second pass over the 32 negative members reproduced the same marker
errors. Small returned “Мирискуй” and “Двери мини-хлопой”. Turbo returned
“Двери мини-хлопай” for “Дверьми не хлопай”. None was the exact opposite
reference. A separate offline check fed these three strings to the
bridge's `SubscriptionRegistry::Match` with only the two members of
the corresponding pair declared. It selected the positive member at
0.7500, 0.6875 and 0.7500 respectively. Supplying the correct negative
reading as an alternative at 0.2 blocked each match. This last step
injects an alternative for testing. The v1 worker itself supplied one
transcript. It did not place a bid or send speech to the game.

### Simulated capture at different device rates

With `check_voice_offline.py --takes --loopback`, each memory endpoint
returns a synthesized positive check and the original `inside-word.wav`
in separate turns. `--corpus` and `--padded` also enable the recording
when combined with `--loopback`. Use `--lease-probe` to include the native
capture lock. The recording is converted to the selected device rate
with the player's resampler before the worker converts it back to 16 kHz.
The test checks the text and the reported audio duration against the
actual number of samples read.

On 2026-12-28 UTC, the CPU Small worker retained “не” at 11025, 16000,
44100 and 48000 Hz with one word error each. Turbo matched all words at
all four rates without a cue. Increasing Small's CPU precision alone had not fixed this loss. With quiet short capture and digital
padding, “Скажи,” as preceding context helped the decoder continue a
sentence. The worker passes that cue only as decoder context for one
request. The returned words all come from that model response.

An exploratory comparison used four conversions (player, linear at
sample times, SoXR, polyphase) to 11025, 44100 and 48000 Hz with one
second of lead-in. Eight more player runs used 44100 Hz and leading
silence of 321, 560, 721, 812, 844, 955, 1316 and 1873 ms. The marker
was missing in 17 of 20 readings without the cue and one of 20 with it
(SoXR to 11025 Hz). Every reading still had a word error. These are
variations of one recording by one speaker. At 11025 and 44100 Hz using
the player conversion, 18 recordings per rate selected the short window.
Only the target's edit count changed, from three to one. Refusals stayed
at three per rate. This comparison included interrupted takes. At 48000 Hz
the same comparison also saved one edit on another quiet recording.

A separate 44100 Hz check added 320 ms of low-level noise immediately
before each of the 60 held-out synthesized utterances (uniform integer
samples from −17 to 17 on the PCM16 scale, seed 728). Of these, 40
selected the short window. Both readings retained all markers, matched
34 of the 40 exactly and had six word edits. The cue corrected one verb
but changed “моё” to “мое” elsewhere. The strict metric counts that
spelling difference.

## Native Small comparison

Run [compare_native.py](compare_native.py) with the Audiolab interpreter.
Pass the built child executable, the pinned b5130 runtime DLL, the verified
GGML Small model directory and the worker configuration for Piper. This
measurement needs no device, game or running worker process.

```powershell
& $python -IB -X utf8 tests/compare_native.py --child $child --library $dll --weights $ggml --config $config
```

The test uses the child protocol, CPU, four threads, beam width 5 and the
three Russian demo phrases in the bridge's sorted order. The directory
name `whisper-ru-turbo` selects the Turbo model ID. For a renamed
directory, use `--set whisper-ru-turbo` explicitly. The comparison
defaults to Small otherwise. The first line prints the model ID and
vocabulary choice. `--without-vocabulary` provides an independent
control. Each request contains an isolated recording. The approximate
20 ms gate keeps 800 ms including the 120 ms onset and cuts the final
pause. A take too quiet to trigger is still measured as supplied. The
decoder sees no request deadline. This estimates recognition accuracy
only. The paced adapter replay checks actual turn boundaries, timeouts
and lost samples. The worker separately checks cuts and silence.

Both comparison programs accept `--validation` to run only the separate
24 pairs and 12 controls. In every group a shift is counted separately
when the same marker sequence occurs at different word positions. A
marker may shift because another word was inserted or deleted nearby.
Neither test stores the transcripts.

### Russian Small on CPU, 2026-12-28 UTC

| Prompt policy | Exact utterances | Word edits | Missing markers | Extra markers |
|---|---:|---:|---:|---:|
| Original comma list | 88/138 | 79/455 | 2 | 1 |
| No hints | 101/138 | 62/455 | 3 | 0 |
| Separate sentences only | 99/138 | 61/455 | 4 | 0 |
| Separate sentences with a second reading below 2/3 | 100/138 | 59/455 | 2 | 0 |
| Separate sentences with a second reading below 0.70 | 99/138 | 61/455 | 2 | 0 |
| Original list on the separate set | 44/60 | 18/183 | 0 | 1 |
| Either review threshold on the separate set | 47/60 | 14/183 | 0 | 0 |
| Quiet start on first read, child `3721c8046d7f` | 100/138 | 59/455 | 2 | 0 |
| Same child on the separate set | 47/60 | 14/183 | 0 | 0 |

The initial comparison used the 34 human recordings, four synthetic
takes, 20 dialogue lines, 32 pairs and 16 controls. Every utterance in
the table yielded a nonempty result. Replacing the list with sentence
hints alone lost “не” on the recorded “Дверьми не хлопай”. A second
reading with the list preserved it while the verb was still wrong. The
first threshold was chosen on these 138 examples before measuring the
revised policy separately on 60 other synthesized inputs. The 0.70
threshold came later, after varying the start of the recorded command
within a capture block. It recovered “не” at all the measured offsets,
with one fewer exact affirmative command on the original set.

That wider threshold did not help when the first read used half the
deadline. A quiet onset now selects the original list up front, regardless
of how much time is left. Other single fragments still use the two-thirds
threshold. The change applies only to Russian Small with a vocabulary.

Small still missed “не” on the synthesized “Не рискуй” and “Дверьми не
хлопай”. Their scores were 0.801 and 0.825. The first reading can be
confidently wrong. In the last two rows there were no marker position
shifts or exact reversals in either direction. A single human recording
with a negation cannot establish accuracy across Russian speakers or
physical microphones.

### Pairs in the subscription vocabulary

Use `--pair-vocabulary` with [compare_native.py](compare_native.py) to
synthesize both sides of each command pair. Each pair replaces the
entire vocabulary with its two phrases, lowercased, stripped of final
sentence punctuation and sorted. Their order is identical for the two
requests. The test skips unrelated controls. Use `--validation` as well
to select the separate 24 pairs. The table below counts only these
paired commands, excluding all other inputs from the earlier rows.

| Small prompt | Pairs | Affirmative exact | Negative exact | Missing “не” in words | Wordless | Exact reversals |
|---|---:|---:|---:|---:|---:|---:|
| Sorted demo | 32 | 27/32 | 26/32 | 2 | 0 | 0 |
| Current pair | 32 | 29/32 | 29/32 | 2 | 0 | 0 |
| Sorted demo, separate set | 24 | 19/24 | 18/24 | 0 | 0 | 0 |
| Current pair, separate set | 24 | 24/24 | 23/24 | 0 | 1 | 0 |

The more specific vocabulary improved exact wording on both sets.
For “Он мне не доверяет” the child returned just a period. This cost
four word deletions. It produced no normalized command and no match
in the bridge. The sorted demo list had retained all 24 markers.

In a separate offline check on the same Small build, the bridge's
`SubscriptionRegistry::Match` compared the decoder output only against
the two members of that pair. With sorted demo hints for recognition,
30/32 negative recordings matched the intended member. With per-pair
hints, 32/32 affirmative and 30/32 negative recordings matched their
intended member. The two erroneous positive matches changed with the
hints. Both lists produced “Мирискуй” for “Не рискуй” (0.75). The demo
list also produced “Дверь мини-хлопой” for “Дверьми не хлопай” (0.75).
With per-pair hints it was “Пока не иди за мной” that became “ПОКО НИДИ
ЗА МНОЙ” (0.8824). None matched the opposite reference exactly. Injecting
the correct negative alternative at 0.2 suppressed every such match.

With only “Рискуй” declared and a simulated reversible subscriber in
`speechbroker-host`, “Мирискуй” earned a bid and an award. The same
text with the correct negative alternative earned neither. The test
subscriber bids on vocabulary similarity. It performs no game action.
The [subscriber example](../../../bridge/contract/speechbroker-papyrus.md#a-minimal-subscriber)
uses a stricter policy for an irreversible action.

### Raw recording and adapter input

Use `--capture-inputs` to separate the two ends of the window on
`inside-word.wav`. The four requests contain the unmodified 28,672
samples, the same audio with 5,120 leading zeros, the first 26,560
samples without padding, then those same samples with the leading
zeros. Only the fourth request approximates the adapter's buffer. The
end point comes from a 20 ms energy gate. The omitted tail has samples
up to 98 PCM16 units in absolute value. This test does not assume the
tail is digital silence or trim any stored recording.

Repeat with `--probe-order` to swap the last two hints, or with
`--without-vocabulary` to send zero hints. The probe's list ends in
“проверка связи”. The bridge sorts and deduplicates the same vocabulary
before dispatch, so the demo list ends in “что вокруг”. The test reports
word and marker errors for each input and retains no transcripts.

On 2026-12-28 UTC the native child `3721c8046d7f` returned these results
with four CPU threads. “Lost” means the final omitted the standalone
“не”. “Kept” means the word stayed in place but the verb was wrong.
“Exact” matches all three normalized words.

| GGML model | Hints | Raw | Added lead only | Earlier end only | Both |
|---|---|---|---|---|---|
| Small | Sorted demo | Lost | Lost | Lost | Kept |
| Small | Protocol probe | Lost | Lost | Lost | Lost |
| Small | None | Lost | Lost | Lost | Lost |
| Turbo | Sorted demo | Lost | Lost | Lost | Lost |
| Turbo | Protocol probe | Lost | Lost | Lost | Lost |
| Turbo | None | Exact | Lost | Exact | Exact |

The order of otherwise identical hints changed the answer with Small.
Disabling hints helped Turbo in three cases and lost the word with
Small on the prepared input. This single take does not justify a general
change to other languages, models or subscriber vocabularies. These
measurements used the GGML child without a deadline. The Audiolab v1
worker uses a different backend. Only the sorted Small case with both
boundaries corresponds to the demo exercised in SE and VR.

### Sensitivity to the capture boundary

Add `--capture-phases` to the native comparison to check the original
recording “Дверьми не хлопай” in isolation. The program prefixes 0 to
19 ms of silence in 1 ms steps plus six fractional offsets (10, 11,
21, 30, 31 and 286 samples). The 1,984 ms door command followed by a
whole number of seconds puts the next onset four milliseconds into a
20 ms block. This had reproduced a lost “не” in paced playback even
when the isolated command kept it. Use `--capture-phases all` for two
independent reads at every sample position from 0 through 319. The full
sweep runs 640 CPU decodes of the same recorded utterance.

The comparison submits every input twice under separate request IDs
as an interim and a final of one turn. It waits for the first response
before sending the second. The interim advertises a one-millisecond
budget to disable optional review in the child. The final has no such
limit. This checks both readings independent of host speed. A separate
paced replay tests real deadlines. A missing answer, marker loss, addition
or displacement fails the offset check. A wrong verb counts as an edit.
Each recorded reading allows at most one word edit. The test also checks
that raw fragment times remain ordered and land on the decoder's 10 ms
grid after subtracting the expected shift. A separate check with 11
prefixes from 0 to 159 samples confirmed the same relative fragment
times for a fixed waveform, including rounding at 7 and 8 samples.

Use `--queued-finals` instead to send both requests before reading either
answer. Russian Small returns the whole interim answer with zero extra
inference time for an uninterrupted, lossless pair with identical samples.
Turbo decodes the final independently even for that pair. The nine
controls change the word while preserving the buffer length, one sample,
the length, the turn, the serial or the loss count on either request, or
place a vocabulary update or cancellation between the requests. Both
replies still need their own correct IDs and an intact marker sequence.
The independent sweep rejects any reading with zero inference time.
These two checks use existing recordings without synthesis or audio I/O.

On 2026-12-28 UTC, child `4d5a0e43c0ea` retained the marker at the correct
position in all 22 interims and 22 finals. All 44 readings still had one
word edit. The queue check returned 20 replies with matching IDs. Only
the identical pair reused an answer. A different command with the same
sample count was recognized independently and had no added marker.

The original 22 offsets missed losses at 10, 11, 20–27 and 31 samples
in a wider sweep on the same child. Small with the Russian demo vocabulary
now starts a quiet command on a 160-sample mel hop. It skips only the
remainder of an initial run of exact zeros, at most 159 samples. The
original PCM stays intact. Even one unit of PCM16 dither ends this run.
The decoder maps both fragment times back to the original origin, rounded
to the nearest millisecond. As before, the adapter bounds model times
to the submitted audio. No extra decode or inferred word is involved.

The full sweep on child `3721c8046d7f` with sorted demo hints kept “не”
in the right place on 320/320 interim and 320/320 final responses.
All 640 readings still had one word edit. The mean reported latencies
on the shared CPU were 2,847 and 2,848 ms respectively. These are shifts
of one recording, not 640 independent utterances. The queued check on
the same build returned 20 nonempty answers with the right marker
positions. Only the lossless identical pair reused the interim. See
[the SE and VR results](../../../bridge/src/test/autotest/README.md#sub-millisecond-onset-regression-on-2026-12-28-utc)
for two of the previously failing offsets on the actual adapter.

## Native Turbo with quiet onsets

Use the [native comparison](#native-small-comparison) with the
`whisper-ru-turbo` GGML directory. Run each of these options separately.

| Option | What it measures |
|---|---|
| `--capture-inputs` | Original recording, leading zeros, adapter endpoint and both changes |
| `--capture-phases sampled` | Independent interim and final at 26 sample offsets with a timing check |
| `--quiet-recordings` | Intact human recordings selected by the energy gate, without synthesis |
| `--quiet-validation` | The separate command pairs and controls with a reproducible quiet lead |

Repeat the first two with `--probe-order` to change the order of the
same hints. The last option needs the Piper configuration. It prepends
320 ms of uniform background from −17 to 17 PCM16 units (seed 728) before
forming the adapter window. Both corpus options select by signal before
looking at the reference words. They count every nonzero sample against
the two-second limit, including dither.

On 2026-12-30 UTC the preview child `3119be89bea6` lost “не” in all
four inputs with the sorted demo hints. Closing the list alone retained
the marker at 26 sampled offsets in that order but still lost it at five
offsets in probe order. Aligning to a 10 ms hop as in Small also lost
markers. Disabling hints introduced an extra negation on another recording.

With child `957969d235fa`, Turbo closed the list and skipped only the
initial exact zeros for a short quiet onset. Each order returned all
three words of “Дверьми не хлопай” on 4/4 inputs, 26/26 interim and 26/26
final reads. Both timestamp edges used the original clock. These are
placements of one recording. The test used four CPU threads, beam size 5,
runtime DLL `b7bb4ba92bd3` and Turbo weights `1fc70f774d38` (SHA-256
prefixes). It does not exercise adapter deadlines or physical devices.

With the sorted hints the same Turbo child gave these results. All the
recordings were nonempty. The quiet set is a subset of the original
recordings. Only one human reference contained a negation.

| Input | Exact | Word edits | Missing, added or shifted markers |
|---|---:|---:|---:|
| Human, quiet onset | 14/16 | 3/30 | 0 |
| Held-out affirmative, quiet onset | 21/21 | 0/46 | 0 |
| Held-out negative, quiet onset | 18/19 | 1/59 | 0 |
| Held-out controls, quiet onset | 9/9 | 0/29 | 0 |

The same child with Small and the sorted demo still lost the marker on
the first three isolated inputs. On the adapter window, all 52 sampled
reads kept “не” in place but missed the verb. The 20 queued replies
kept their markers and only the identical pair reused an answer.

### CPU Turbo with both command forms, 2026-12-30 UTC

Use the self-contained [CPU preview](../../../docs/preview-build.md)
with the real child and `speechbroker-host`. Run these checks from this
directory with the local voice interpreter. Each test starts its own
child. The host reads the child's transcript without text corrections.

```powershell
$models = Join-Path $data 'SKSE/Plugins/speechbroker/models/whisper-ru'
$common = @($bridgeHost, '--child', "$models/child/SpeechBrokerWhisperChild.exe",
            '--library', "$models/child/whisper.dll", '--weights', "$models/weights/whisper-ru-turbo",
            '--config', $audioConfig)
foreach ($kind in 'pair', 'demo') {
    python -IB check_bridge_recording.py @common --hints $kind
    if ($LASTEXITCODE) { throw "Recording check failed for $kind" }
}
foreach ($set in 'main', 'validation', 'full') {
    python -IB check_bridge_recording.py @common --synthesized $set
    if ($LASTEXITCODE) { throw "Pair check failed for $set" }
}
python -IB check_bridge_recording.py @common --prefix-noise
if ($LASTEXITCODE) { throw 'Noise changed a negation or bid' }
```

The Q4_K child originally inserted “не” into “Пока иди за мной” when
the negative alternative came last. Keeping only 400 ms of the prefix
was sensitive to noise. The CPU prompt now lists the longer alternatives
first, in stable order for equal word counts. It closes each alternative.
The quiet-onset detector can change alignment of exact zero padding.
It cannot switch between two different lists when dither becomes audible.
No decision depends on the decoded words.

The noise test uses Irina Medium and two pairs, “Пока иди за мной” and
“Дверьми хлопай”, each with its corresponding prohibition. It changes only
the digital silence before speech. Ten variants per phrase include silence
and two seeds at the two-unit boundary. These are 40 placements of four
synthetic takes. With an open last alternative and the old quiet prompt,
six prohibitions became “Двери мини хлопай” and received no bid. With the
closed alternatives all 20 affirmative and 20 negative readings matched
the intended command, including the marker position. Only 25/40 were
word-for-word matches after normalization. The noise test fails on a
missing marker even if the bridge safely abstains. It does not cover
noise during speech, a room microphone or arbitrary free dictation.

The same pair check without background noise covered 32 command pairs
and a separate set of 24. The intended side received the bid on 112/112
inputs. Wording after normalization matched on 62/64 and 48/48.
These checks gave the recognizer both alternatives. A free-form response
to an Autotest prompt does not have that advantage.

#### Forty simultaneous hints

`--synthesized full` sends the same 112 takes with 40 active phrases
per group. The first two groups each exercise 20 pairs. The final 16
pairs compete alongside the first four. The native child and the C++
subscriber receive the same sorted spelling and no answer key. The
check rejects a wrong bid even if the auction selected no winner. A
changed marker requires no bid and counts as an abstention.

With pauses after every option, 100/112 readings matched. In five
cases the expected decisions failed, including three bids for a different
phrase. None of those bids won. “Спеши” became repeated “Не спеши”,
which earned no bid. The isolated Q4_K comparison varied the number of
active hints across 2, 3, 4, 6, 8, 12, 20, 32 and 40 for three pairs.
Pauses preserved more words through 12 hints and protected “не” through
four. At 20 the two formats tied on word edits. At 32 and 40 the comma
list with a final period made fewer errors. The new child keeps short
lists unchanged and uses the latter format above 12. Both formats keep
the same hints, order and full inference window.

With this change, 108/112 readings matched word for word. All 56
affirmatives and 55 negatives received the intended award. One negative
had no bid. The synthetic “Дверьми не хлопай” still sounded like
“Двери мини хлопай” in the full list. There were no wrong bids.
The threshold is empirical for this voice, model and set of commands.

For the installed CPU policy use `--auto-threads` on
[compare_native.py](compare_native.py). Without that flag the benchmark
still fixes four threads for comparison with earlier measurements.
Use the preview's own executable, DLL and weights together. For example,
with the same `$models` and `$audioConfig` as above,

```powershell
$native = @('--child', "$models/child/SpeechBrokerWhisperChild.exe",
            '--library', "$models/child/whisper.dll", '--weights', "$models/weights/whisper-ru-turbo",
            '--config', $audioConfig, '--auto-threads')
foreach ($check in '--capture-inputs', '--capture-phases', '--queued-finals',
                   '--quiet-recordings', '--quiet-validation') {
    python -IB compare_native.py @native $check
    if ($LASTEXITCODE) { throw "Native check failed for $check" }
}
```

With packaged child `8405dbff9ba9` and Q4_K Turbo, all four placements
of the human recording matched in full with both demo and probe order.
At 26 sample offsets, 34/52 independent interim and final reads were
exact with the sorted demo vocabulary and 36/52 with `--probe-order`.
All 104 kept “не” in place. These readings use the same source recording.
With sorted demo hints the child matched 13/16 quiet human recordings
(6 word edits in 30 words) and 48/49 quiet validation inputs (1 in 134).
Neither set lost, added or displaced a negation.

The 20 queued readings from this kit kept their marker positions on
both CPU profiles. Turbo decoded every request and matched 20/20.
Small matched 1/20 in full, with a one-word error in each of the other
19 readings. Only Small reused the lossless identical interim. Both
profiles passed the nine changed-request controls. This is a pipe test
under concurrent CPU work. It does not enforce a game deadline.

With the ordinary demo hints instead of individual command pairs, the
packaged Turbo child matched 112/138 utterances (37 edits in 455 words)
and 56/60 in the separate set (4 in 183). In the first set the synthetic
“Дверьми не хлопай” became “Двери мини-хлопай”. There were no other
changes in marker count or position and no exact opposite commands.
Feeding this reading to the host gave no match with both forms declared
in the same subscription. With only “Дверьми хлопай” declared, that
approximate affirmative match won. This is why the
[subscriber contract](../../../bridge/contract/speechbroker-papyrus.md)
advises pairing commands and confirming consequential actions.

### Rejected CPU shortcut

An isolated b5130 Turbo trial shortened `whisper_full_params.audio_ctx`
to 192, 256, 320, 384 or 512. Each setting repeated at least one of
the four test phrases. The 192 and 320 settings also lost “не” on the
human recording. Asking for a single segment at 384 still repeated
the synthesized prohibition and radio check.

With 384, normal segmentation and a terminating period on the sorted
demo list even for clear onsets, the same four inputs matched. The
broader check rejected the change. With automatic CPU threads it
matched just 11/16 quiet recordings and 42/49 quiet validation inputs.
One question became an imperative and one negative phrase was repeated,
including the negation. These were direct child comparisons. No
adapter deadline was applied. Keep the full decoder context.

## Continuous speech

Add `--long` to [check_dialogue.py](check_dialogue.py) to read all 20
phrases as one utterance. The isolated Autotest client checks segment
ordering, the joined transcript and the original WAV duration. This test
also checks the receipt hash, the first and last phrases and the literal
negations. It counts exact normalized phrases in reference order, skipping
unmatched phrases. A segment boundary need not match a sentence boundary.
No transcript is sent to the game.

Both six-thread profiles on 2026-12-28 UTC rendered 474 characters with
the Irina voice to the same 35,646 ms file (SHA-256 prefix `31eca417a49e`).
Small produced 22 segments, 15/20 intact phrases in order and 7 word
edits in 72 words. Turbo produced 20 segments, 19/20 intact phrases and
one word edit. Both crossed 30 seconds with matching first and last
phrases and literal negations. This example tests a continuous recording
outside the 30-second dialogue fixture.

During concurrent CPU checks a separate Turbo dialogue timed out
while submitting a repeated command. The client reported a timeout
without retrying the event. Wall time under load can exceed the test
session even when an isolated recognition request succeeds. A fresh
session with the same deadline passed. Both models also passed the
in-memory `--loopback` sequence. A competing listener blocked capture,
a new 1800 ms request ended mid-question and a repeat of that event was
refused. A text turn and a fresh voice turn each received one answer.
