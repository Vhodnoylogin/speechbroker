# Local voice checks

See [worker setup and commands](../docs/voice-worker.md). Use the isolated
worker and a disposable directory outside Git. No test here needs a game,
microphone, speakers, a cloud service or a real conversation.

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

The missing negation, zero word probability and missing word timestamps
are simulated decoder cases. Neither model produced them on this set.
In the zero-probability test the completeness estimate for
“Да.” falls from 0.8 to 0.4. With no probability it stays at 0.8.

## Digital silence after a cut

The recordings in `calibration.json` include 16 finished phrases and
six interruptions when combined with the filename labels. Appending 400
or 1600 ms of zero samples to the interrupted recordings used to produce
12 partial finals on Small and 12 on Turbo.

Use `check_voice_offline.py --corpus --padded`. The first check probes
the signal at every padding length from 1 to 160 samples. The second
runs every labeled recording with both long pauses through the local
worker. Only this second check runs ASR. These variants are generated
in the test directory and discarded.

The direct check matched all 3,520 labels, including 960 interruptions.
At the protocol boundary Small and Turbo each accepted all 32 complete
variants with their full durations and refused all 12 interruptions. A recording
with a noise gate may resemble an abrupt cut. These signal checks
cannot establish the player's intent.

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
