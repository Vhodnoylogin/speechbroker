# Speech Broker tests for Skyrim Autotest

Use this optional test adapter for native speech getters, vocabulary, subscribers
and the explicit Papyrus roundtrip. The [local voice worker](../../../../tools/audiolab/docs/voice-worker.md)
for player dialogue runs independently. Use a matching game installation for live checks.

## Prepare a private runner

Use 64-bit Python 3.12+ on Windows and trusted source checkouts. Set $repos to the folder containing both repositories. Select a new local output outside the game, MO2, mods and profiles. The preparation command copies the executor and the explicitly named Python test adapter, records hashes and runs offline tests. It never launches the game.

Use standalone CPython to launch the Autotest runner. On Windows the
venv redirector can give the guardian's parent a different process ID
from the one reported by the guardian. Autotest 0.7.0 then stops before
setup with `Independent guardian exited before readiness (code 2)`.
Keep the independent guardian enabled. The separate voice worker can
still run in its own virtual environment.

```powershell
$repos = (Resolve-Path ..).Path  # From the Speech Broker checkout
$scratch = Join-Path (Split-Path $repos -Parent) 'Local'
$runner = Join-Path $scratch ("autotest-speech-" + [guid]::NewGuid())
python -I -B "$repos/skyrim-autotest/development/tools/prepare_adapter.py" --speech "$repos/speechbroker/development/bridge/src/test/autotest" --output $runner --check
if ($LASTEXITCODE) { throw 'Check failed' }
python -I -B "$runner/run.py" guide --json
```

Use `$runner` as the package root for source-based tests. Invoke `python -I -B "$runner/run.py" --config <config.json> config-check --scenario <scenario.json>` before a run. This developer-only code is outside the MO2 virtual filesystem. Install any required game-side DLL and manifest as a separate mod. Use a managed Autotest run with the shared Launch Queue for all game and MO2 access. Never request a second ticket for that run.

Autotest 0.5.1 uses `--speech`. With 0.6.0a1, `--plugin` also accepts this
directory via [plugin.py](plugin.py). Keep the runner outside game packages.

An empty ASR source is valid when the user has paused recognition. The
roundtrip checks for one new self-test start and the matching answer in the
same log and game instance. Only the correlated lines are copied into its
evidence. Requests for utterance records can include transcript text, so
keep those results private.

With Autotest 0.6.0a6, keep large GGML weights outside `staged_plugins`.
The configuration check can accept a file larger than 256 MiB, but the
snapshot guard then rejects it during both staging and restoration.
Enable a separate weights mod in the disposable profile and verify the
file against the model's `SHA256SUMS` before starting the run.

For SE 1.7.104.0 check the Address Library format **before launch**.
The original CommonLibSSE-NG 3.7.0 treats minor version 7 as old SE and
looks for `version-1-7-104-0.bin`. The installed library is
`versionlib-1-7-104-0.bin` with format **5**. Renaming it cannot change
the format. An incompatible bridge can stop at SKSE initialization before
DevBench connects or any Speech Broker log opens.

## Installed packages

Use [prepare_installed.py](prepare_installed.py) for a clean installation of
the self-contained CPU preview. Follow the player guide in a new profile.
Install the three ZIPs separately, then the test subscriber. Its archive
contains only the demo ESP, three nonmodal demo scripts and their translations.
Prepare the scripts as described below. Enable both ESPs in that order.
Keep DevBench separate. Start with a fresh private Autotest connection.

For the first check set only `adapters.listen` to `false` in the installed
core as documented in the player guide. Pass `--model paused` and a new
fixture directory. The scenario checks the scene, bridge, registered adapter,
empty ASR source, subscriber registrations and one Papyrus roundtrip.
Before changing settings, check the receipt and the installed pins with
`python -IB verify_game.py <receipt.json> --fixture <inputDir> --model paused`.

For a diagnostic replay, use `game_check.py --model turbo` (or `small`)
with the WAV options below. In the same disposable profile, replace the four
installed settings files with their generated counterparts. Keep each in
its original package. Use the same model and fixture with the preparation
and verification commands. Turbo retains the release deadline. Small uses
the longer diagnostic allowance. Neither replay certifies the default input
device or an unmodified installation.

```powershell
python -IB prepare_installed.py --connect $connection --fixture $inputDir `
    --model $model --package $coreName $coreZip --package $voiceName $voiceZip `
    --package $modelName $modelZip --package $demoName $demoZip `
    --dependency $skseName Scripts/SKSE.pex --dependency $libraryName $addressFile
```

Repeat `--dependency MOD FILE` for any additional input such as the VR
start plugin. With Skyrim VR ESL Support, pin both `SKSE/Plugins/skyrimvresl.dll`
and its winning `Scripts/Game.pex`. The VR verifier requires the actual
runtime list to contain the core ESP before the demo ESP.
Files are relative to Data. The tool compares installed files
with ZIP members, verifies expected settings and both weight checksums,
and pins runtime providers and plugin order. Only the DevBench configuration
and, for a replay, the WAV are staged. Use `config-check`, the shared queue
and the restoration checks below. For a replay pass `--model $model` to
`verify_game.py`. The older `prepare_trial.py` remains a Small-only test
for unpackaged binaries.

## Native WAV check

Run [check_build.py](check_build.py) with Python 3.12 and `pefile`. Supply
`--edition se` or `--edition vr`, `--plugins` pointing to the three unified
test DLLs and `--address-library` pointing to the active BIN or CSV. This
examines the exports and file header without loading a plugin.

Use [game_check.py](game_check.py) with `--edition se` or `--edition vr` and
`--output` pointing to a new disposable directory on the work drive. It
wraps the materialized Audiolab `door-closed.wav` with silence and creates
`speech-test.wav`, `scenario.json` and four disposable settings files
derived from the shipped defaults. The default lead is 55 seconds.
By default only the recorded test phrase supplies speech. Both the default
and mixed recordings exercise the production ASR and bidding paths without
text injection or manual bids.

Use an isolated test profile with DevBench 1.43.0, the bridge, adapter,
Whisper RU and the demo subscribers. Include both ESP files, compiled
scripts and translations. Pass `--papyrus` to `game_check.py` to create
a separate `psc/` folder for compilation. The copies replace only the
seven modal demo `Debug.MessageBox` calls with `Debug.Trace`. The bridge,
registration and bidding code stay unchanged. Compile those copies with
the Creation Kit and SKSE script sources into a private `Scripts/` folder.
Keep the resulting PEX files out of release packages.

For the full vocabulary test, run `game_check.py` with both `--papyrus`
and `--full-vocabulary`. Only the observer test source gains a registration for 37
unrelated phrases, from the first 18 held-out Audiolab pairs and one
control. It never bids. Neither bidding script receives any extra words
or hints about the expected answer. Use the resulting demo archive in
the separate subscriber mod. Pass `--full-vocabulary` to `verify_game.py`
with the replay fixture. It checks the adapter log for 40 hints before
the first audio pass and rejects a change of size during recognition.

On Windows run the compiler in a normal host process. In AppContainer
it failed at startup while the same inputs compiled on the host.

Set Russian translations and disable speech logging. Replay the WAV next
to the adapter settings with `ears.capture.source=file`, `filePaced=true`,
`fileLoop=false`, empty device input and `allowDefault=false`. Allow child
models only. Enable only `whisper-ru-small` with verified weights, CPU,
four threads and a test budget of 8000 ms. The 700 ms GPU preset plus
1000 ms startup allowance was shorter than the observed CPU inference.

For each edition use a fresh `connect` configuration, pin the staged
inputs and inspect the scene, subscription, self-test token and final
record. The test adapter keeps raw Papyrus text and exposes a reversible
Windows-1251 to UTF-8 candidate separately for Russian comparisons.

[prepare_trial.py](prepare_trial.py) builds the private `trial.json` from
a DevBench-only connection and the files above. It does not install files,
launch MO2 or reserve a ticket. Use an isolated work directory outside Git.
Before staging it checks the WAV against the reference take, including
the lead and gap between turns. The regenerated scenario must match the
edition, recording and number of turns. Changes to save custody, extra
actions, duplicate JSON keys and numeric substitutes for booleans fail
this check. Regenerate the inputs together when changing the test.
The trial contains the connection token. Do not publish or archive it.
Pass absolute paths in the following example. The binaries folder holds
all three SKSE DLLs and `SpeechBrokerWhisperChild.exe`. Supply the English
and Russian translation files for the bridge, adapter and demo, the five
test PEX files and the CPU runtime directory for whisper.cpp b5130.

```powershell
python -IB prepare_trial.py --connect $connection --fixture $inputDir `
    --binaries $binaries --scripts $scripts --translations $translations `
    --libraries $whisperRuntime --weights-mod $weightsMod
if ($LASTEXITCODE) { throw 'Speech test inputs rejected' }
$config = Join-Path $inputDir 'trial.json'
$scenario = Join-Path $inputDir 'scenario.json'
$check = python -IB -X utf8 "$runner/run.py" --config $config config-check --scenario $scenario
if ($LASTEXITCODE) { throw 'Autotest preflight failed' }
$checked = $check | ConvertFrom-Json
if (!$checked.configurationValid -or !$checked.scenarioValid) { throw 'Invalid configuration or scenario' }
$checked.runInputPins | ConvertTo-Json -Depth 20 | Set-Content -Encoding utf8NoBOM "$inputDir/pins.json"
```

Use the resulting pins with the managed runner's `--expected-inputs`.
Check the runtime, profile and plugin order before starting a game.
Retain only the checks and conclusions after verifying save custody,
restoration and closure of the launch ticket. Delete disposable inputs,
logs, dumps and run data. Remove the private profile and weights under a
separate reservation.

In 0.6.0a6 a managed run can wait up to 1800 seconds on the board.
If it reports `Dashboard wait expired before launch`, check that the
request disappeared from the board, no run directory was created and
the private profile still matches its baseline. This is a pre-launch
refusal. There is no game exit or restoration result in that case.

For a busy board, a private runner prepared from Skyrim Autotest revision
`845ec7e` supports `run --requester "Speech Broker" --queue-timeout 5400`
along with the existing scenario, profile and pin arguments. Check
`run --help` on the actual runner. The version string alone is insufficient.
This optional limit covers both waiting in the queue and waiting for an
idle host. The default is 1800 seconds.

When exit code 2 reports `queue_wait_expired` and no launch attempts,
`verify_game.py` identifies the phase without printing the private ID.
It accepts withdrawal only when both `queueWait.withdrawn` and
`launchNoticeClosed` are true. Otherwise check the existing
`queueWait.id` on the board before submitting another request.

Run `python -IB -m unittest discover -s .` here for local fixture checks. After a
managed run, pass its JSON receipt to `python -IB verify_game.py <receipt>`
before cleanup. This also checks that the exact command, nonzero model
latency and winning subscriber belong to one final record. It prints a
short summary and writes nothing.

Pass `--turns 2` to both the generator and the verifier to check a repeated
command. The fixture inserts six seconds of silence between identical takes.
This must yield two different monotonically increasing utterance IDs, with
one award per utterance and still only one Papyrus self-test. The verifier
compares the last recognition and award polls with the final Papyrus
records. IDs, raw text and vocabulary scores must agree. It also checks
that any repaired display text can be recovered from the original Papyrus
bytes.

For a managed run with the recorded CPU fixture, use the collected
diagnostics before discarding the private files. The fixture directory
must still contain the WAV, scenario, trial and `pins.json`.

```powershell
python -IB -X utf8 verify_game.py "$inputDir/managed.json" --turns 2 --fixture $inputDir
```

This compares the four verified dispatch pins, the staged filenames and
hashes, and the WAV length with the capture log. It requires one silence
probe, one interim and one final pass per turn without lost samples, and
one independent publication per Papyrus ID. The checker reads the Russian
message templates from the checkout. It prints aggregate facts only.
Omit `--fixture` for older receipts without dispatch pins or collected logs.

### Two competing subscribers

Generate a new local Russian “Проверка связи.” WAV with the
[voice worker](../../../../tools/audiolab/docs/voice-worker.md) and the
Autotest Polygon client. From this folder, choose a new path for
`$radio` and a separate unused `$inputDir` on the work drive.

```powershell
$broker = (Resolve-Path '../../../../tools/audiolab').Path
python -IB -X utf8 "$runner/run.py" polygon self-test --broker $broker --wav $radio
if ($LASTEXITCODE) { throw 'Radio self-test failed' }
python -IB game_check.py --edition se --turns 2 --radio-wav $radio --output $inputDir
if ($LASTEXITCODE) { throw 'Invalid mixed recording' }
```

Use `--edition vr` with another new directory for VR. Prepare the trial
and dispatch pins as above. The generator keeps a PCM16 copy called
`radio-check.wav` in the fixture so the trial can verify the complete
recording before launch. The copy stays outside the game. Supply both
`--turns 2` and `--fixture $inputDir` to `verify_game.py`.

The recorded door command should go to `DemoGreedy`. Both subscribers
then bid on the radio phrase. The read-only `speech.bid_outcomes`
observation queries `IsWinner` for each subscriber. The verifier also
checks each radio bid's score, the localized reason for the shared
award and the reason the exclusive subscriber lost. This distinguishes
a tie won by `DemoShared` from an uncontested award.

### Prohibition between two positive controls

Use a fresh `$negative` WAV and the radio WAV from the previous example.
Use a separate input directory for each edition.

```powershell
python -IB -X utf8 "$runner/run.py" polygon self-test --broker $broker --wav $negative --text "Не закрывай дверь."
if ($LASTEXITCODE) { throw 'Negative command self-test failed' }
python -IB -X utf8 game_check.py --edition se --turns 3 --negative-wav $negative --radio-wav $radio --output $inputDir
if ($LASTEXITCODE) { throw 'Invalid three-turn recording' }
```

Use `--turns 3 --fixture $inputDir` with `verify_game.py`. Require the
recorded door command first, the prohibition second and the radio tie
last. The two awards in the scenario prove only that polling can stop.
The verifier separately requires the entire second phrase including
“не”, zero vocabulary scores, empty denial reasons, no recipient and a
settled outcome reporting **no bids**. An empty list of winners while
the auction is still open is insufficient. No device input is needed.

### Recorded and synthesized prohibitions

For a four-turn check, repeat the preceding commands with `--turns 4`
in both `game_check.py` and `verify_game.py`. Keep the same two
synthesized files. The fixture places the repository's original
`inside-word.wav` after the door command and before the synthesized
prohibition. The final radio check and its tie remain mandatory.

For a capture-boundary regression, add `--recorded-phase 10` or
`--recorded-phase 21` to the four-turn generator. It moves only the
human prohibition within the adjacent pauses. The phase counts 16 kHz
samples from the start of a 320-sample capture block. Keep the generated
`recorded-phase.json` beside the fixture until verification. It is used
to reconstruct the expected WAV exactly and never staged in the game.

The recorded target is “Дверьми не хлопай”. Turbo must match all three
words. For Small the verifier checks the first two words and a distinct
third word. Report the accuracy of Small's last verb separately. A single
balanced pair of quotes around a complete command is ignored only for
word comparison. The following synthesized “Не закрывай дверь.”
must match in full. Both prohibitions must reach separate settled
auctions with zero vocabulary scores and no bids. The native capture
must have eight passes and four unique publications. The test neither
changes the registered vocabulary nor submits any text to the game.

### CPU preview, 2026-12-30 UTC

The following checks use candidate `e1412358cb3335fd93e96b29574282cd803983fe`.
Each edition starts from a fresh local-saves profile. The standard Autotest
profile supplies the INIs. All active managed packages come from separate
archives. There are no FOMOD choices.
For SE install the SKSE Data subtree and compare the two existing root
files with the archive. Use the VR archive's Data alongside Root with
the three loader files and all 14 bindings JSON files. MO2 Root Builder
5.1.1 handles VR deployment in copy mode. Keep Address Library separate.
Give Skyrim VR ESL Support priority over SKSEVR for Scripts/Game.pex.
Enable Realm of Lorkhan before Speech Broker on VR only. Keep DevBench
separate. Install 01, 02, 03 CPU and the demo in that order. Check the
winning paths and plugin order again after launch.

| Input | SHA-256 |
| --- | --- |
| Core 0.1.0 | `800c1b0aefa31113513ee00341c691a71f6af7487ba29789b21403a0cfe91b3d` |
| Voice Adapter 0.1.0 | `6495994bb10f71463a389b00c098c641c3228841ae0a44aef6fff97e6898976a` |
| Whisper RU CPU 0.1.0 | `e834fd209c9cba46478ee9d2f2229293bfa4100695a0328d0f61cc03bace5119` |
| Nonmodal demo subscriber | `c2248f6e2f3c56f6d93d3940091dedaa68d2d811cb6ee02a78cdecd242ebb3d9` |
| SKSE64 2.3.1 for SE 1.7.104 | `7bad616ed360823a027f8828801d91e3a4aa2eacd952023af7f3e31adb2ae250` |
| SKSEVR 2.0.12 for VR 1.4.15 | `f03df5d8663f2c9a781f830fb0809c63a9a0e3b626d6d1a96e38493f81a3c9ad` |
| SE Address Library 13 | `be0c7c07fb63fd1c1403690d4797c7a8fdf8799118acceb605f285d7b0ee055f` |
| VR Address Library 0.328.0 | `d17c093be1c4c053df4b83a5b85d1731705327a1748b4582a7b47a08e1660130` |
| Skyrim VR ESL Support 1.3.2 | `f432da9b073b9edea39b368c9c0028d876208b531eacc1d367d68ff0e1e073f1` |
| Realm of Lorkhan 4.2 | `c20c24e3f3314fa1e96aa212508d4dbeee03a4b4c0ec21bc67cfd15337c9ba77` |
| DevBench 1.44.0 | `b678d84bafbbe13be97ab7c2d490564ca28bbd41237ada6afea8dc7e4ad36b0f` |
| Paced WAV, lead 55 seconds, recorded phase 21 | `1ec88a3c14510f213f942e259e2505afa640747d687689749537366ab4bdc1fc` |

Autotest 0.7.0 (`01ce85f`) with the private Speech Broker adapter used
Launch Queue 0.6.0, `--queue-timeout 5400`, MO2 API Bridge 2.7.0
(`41e202c`) and DevBench 1.44.0. The VR test used the original
`openvr_api.dll` (`d079238dae5a`, SHA-256 prefix) with the virtual driver
from `driver-dedb8ab.zip` (SHA-256
`4a4015b710e0b764f4d61ad642e3e3dbba59e5100749e43e7853e1f4e6fe41bd`).
The Autotest installation owner temporarily cleared OpenComposite and
confirmed the original deployment was restored after the series.

A first VR check of the earlier package at `2ae1db5` loaded only the six
base masters. MO2 reported all three ESPs as active, but DevBench's
runtime list contained none of them. The game entered the Tamriel intro
and missed the required scene. All three ESPs have a 1.71 header. Adding
only the separate ESL Support package above SKSEVR gave all nine runtime
entries, RealmLorkhan (0x0601A5C6) and the matching Papyrus response.
The edition-specific instructions were then updated in all three packages.
The new files were reinstalled. The only changed member of each was
`Setup.md`.

The first check uses the documented player setting `adapters.listen=false`.
The second uses the four file-only settings from `game_check.py` with
the original 2500 ms Turbo budget, beam 5 and automatic CPU threads.
The developer-only demo has no input overrides. No microphones, speakers,
physical headsets, injected transcripts or manual bids were used.
The WAV check is diagnostic. It does not qualify live device input.

| Check | SE 1.7.104, QASmoke | VR 1.4.15, RealmLorkhan |
| --- | --- | --- |
| Paused listener | 42 file providers | 45 providers and two verified absences |
| Turbo from WAV | 43 file providers | 46 providers and two verified absences |
| Core and demo in MO2 | 10, 11 | 7, 8 after Realm at 6 |
| “Закрой дверь” | 1495 ms, DemoGreedy | 1542 ms, DemoGreedy |
| “Дверьми не хлопай” | 1538 ms, no bids | 1563 ms, no bids |
| “Не закрывай дверь” | 1493 ms, no bids | 1591 ms, no bids |
| “Проверка связи” | 1517 ms, DemoShared | 1514 ms, DemoShared |

The two VR paths checked for absence were the OpenComposite input DLL
and the OpenVR root override in the session's virtual filesystem.
All four launches delivered the requested Papyrus event exactly once.
Both recordings completed 1,334,274 frames each, with eight complete
passes, four publications, both prohibitions intact, two zero-score
auctions without bids and a tie on the radio check. The silence probe
returned text in both games. Its output stayed isolated from all four
deliveries. Timings are model latencies for the reported records.

All four final runs exited normally with code 0, `restored=true`,
`restoreErrors=[]`, `originalSaves=unchanged` and
`launchNoticeClosed=true`. Temporary profiles were absent after exit.
The temporary source profiles and separate mods were removed under
maintenance tickets. The three existing SE and nineteen VR profiles
retained the same mod lists, plugin lists, load order and profile settings.

### Local checks on 2026-12-27 (UTC)

Autotest 0.6.0a6, CPU, recorded Russian command “Закрой дверь.”, no devices.

| Game | Scene | Native check | Shutdown and restoration |
|---|---|---|---|
| SE 1.7.104.0 | QASmoke | Papyrus response in 33 ms, two final `world` records, `whisper-ru-small` 2221 and 2232 ms, both won by `DemoGreedy` with vocabulary score 1.0 | Exit 0, restored, no restore errors, ticket closed, original saves unchanged |
| VR 1.4.15.0 | RealmLorkhan | Papyrus response in 30 ms, two final `world` records, `whisper-ru-small` 2257 and 2248 ms, both won by `DemoGreedy` with vocabulary score 1.0 | Exit 0, restored, no restore errors, ticket closed, original saves unchanged |

The Papyrus time measures delivery of the self-test event. The first SE
run passed with one command but exposed zero utterance latency. The runs
in the table used the corrected adapter, which reports the winning model's
submit-to-completion time. Both passes per turn completed without lost samples.
Repeated takes in both editions received IDs 1 and 2, each with a separate
award. The 37 speech inputs matched across editions. The adapter DLL for
these two tests had the SHA-256 prefix `8409a3609ab3`.

An additional VR request for adapter `cbafd002cc99` (earlier deadlines
and malformed answer checks) expired in the queue before launch.
No game session was created for that build. A byte-identical input
(`31d982bd3506`) exposed Windows pacing drift in the standalone check.
After the fix the rebuilt adapter `8c6d0bb6b77e` passed the export and
version checks. The [standalone replay](../../../../adapter-voice/tests/README.md)
passed with the updated sources. Neither of those exact DLLs was launched.

### Rebuilt game checks on 2026-12-27 (UTC)

The managed runner from Skyrim Autotest `845ec7e` (0.6.0a7) used
`--queue-timeout 5400 --launch-attempts 1` and DevBench 1.43.0.
The same 67.968 s recording ran on SE 1.7.104.0 in QASmoke and VR
1.4.15.0 in RealmLorkhan with the virtual file driver.

| Revision | Adapter SHA-256 prefix | Game | Papyrus | Model completion for turns 1 and 2 |
|---|---|---|---:|---:|
| `bd81780` | `3e1d273f6fd2` | SE | 32 ms | 2252 / 2226 ms |
| `bd81780` | `3e1d273f6fd2` | VR | 30 ms | 3326 / 2728 ms |
| `7feb27f` | `f8db089aab66` | SE | 32 ms | 2730 / 3039 ms |
| `7feb27f` | `f8db089aab66` | VR | 29 ms | 3007 / 2809 ms |

Each run used all 1,087,488 samples. Four passes lost no samples.
The probe produced text and no command. Both door commands received
distinct IDs 1 and 2 and went to `DemoGreedy` at vocabulary score 1.0.
All four runs passed with one attempt each, normal exit 0, successful
restoration, no restoration errors, unchanged original saves and closed
tickets. No physical audio endpoint was used.

The second pair included the reply ownership fix `d12b403` and the
offline build with the shared SDK and nlohmann/json 3.12.0. The verifier
matched all 38 staged inputs to each launch. The 37 speech files matched
across editions. The bridge, Whisper shim and child SHA-256 prefixes were
`1224b629d24f`, `807ec0060f8a` and `a7f7308e4b0c`, respectively.

### Two different commands on 2026-12-27 (UTC)

The [competing subscriber check](#two-competing-subscribers) from
`8622f5d` used the same `7feb27f` binaries, including adapter
`f8db089aab66`, and the same managed runner with a 5400 s queue limit.
The mixed WAV had SHA-256 prefix `e675dd792ded`. Each game matched the
38 pinned inputs, consumed all 1,084,580 samples in four passes without
loss and excluded text from the startup silence probe.

| Game and scene | Papyrus | ID 1, door | ID 2, radio |
|---|---:|---:|---:|
| SE 1.7.104.0, QASmoke | 33 ms | 2329 ms | 2203 ms |
| VR 1.4.15.0, RealmLorkhan, virtual driver | 33 ms | 2249 ms | 2262 ms |

In both games `DemoGreedy` won the first command. Both subscribers scored
1.0 for the second. Only `DemoShared` won that tie. The award and denial
messages confirmed that the other subscriber required exclusive use.
Both games exited with code 0 on the first attempt. The runner restored
each profile without errors, confirmed unchanged original saves and closed
each ticket. Audio came from the WAV. No physical device was used.

### Three commands on 2026-12-28 (UTC)

Local build `2a19a1a` used the CPU Small child with the new prompt and
the bridge with the Russian vocabulary check. Autotest 0.6.0a7 and
DevBench 1.43.0 used a 5,400 s queue limit and one launch attempt.
Both games matched 38 pinned files and processed the same 1,209,602
samples in six lossless passes. SHA-256 prefixes were `b21a839fe7ed`
for the WAV, `84f795a7a198` for the bridge, `64567643b501` for the adapter,
`96c2935abfad` for the shim and `444f1bceab29` for the child.

| Game and scene | Papyrus | Door | Prohibition | Radio |
|---|---:|---:|---:|---:|
| SE 1.7.104.0, QASmoke | 92 ms | 2631 ms | 2486 ms | 2538 ms |
| VR 1.4.15.0, RealmLorkhan, virtual driver | 32 ms | 2339 ms | 2429 ms | 2376 ms |

The spoken “Закрой дверь.” went to `DemoGreedy`. The full synthetic
“Не закрывай дверь.” reached a settled auction with no bids and two
zero vocabulary scores. “Проверка связи.” went to `DemoShared` after a
tie at 1.0. No startup probe reached the subscribers. Each game closed
normally with code 0. Both tickets closed with successful restoration,
no restore errors and unchanged original saves. Neither run used a
physical microphone or headset. This check did not include the separate
recording “Дверьми не хлопай”.

### Four commands on 2026-12-28 (UTC)

The first SE check on `04ff2c9` failed. Both prohibitions survived and
the capture completed, but the fourth turn closed without an answer
about 3103 ms after the final pass started. Offline replay independently
reproduced an adaptive timeout. Changing the shape of the vocabulary
prompt alone did not guarantee delivery.

Build `3c44940` added bounded slack for the only model on a final pass
when its measured speed excluded it from interim passes. The fresh runs
used a 5400 s queue limit each, one attempt, 38 pinned files per
edition and the same four-turn WAV. Each processed 1,334,274 samples
in eight passes without loss. SHA-256 prefixes were `79c523e34738` for the
WAV, `510b9a73cd7a` for the adapter and `4d5a0e43c0ea` for the child.
The bridge, shim, Autotest and DevBench versions matched the three-turn
check above.

| Game and scene | Papyrus | Door | Recorded | Synthesized | Radio |
|---|---:|---:|---:|---:|---:|
| SE 1.7.104.0, QASmoke | 93 ms | 2273 ms | 4079 ms | 3749 ms | 3911 ms |
| VR 1.4.15.0, RealmLorkhan | 18 ms | 3292 ms | 2982 ms | 2931 ms | 2539 ms |

Each game delivered four final records. The door went to `DemoGreedy`
and the radio to `DemoShared`. Both prohibitions had zero vocabulary
scores, no bids and no winners. The synthetic “Не закрывай дверь”
matched all words. In the recording “Дверьми не хлопай”, the model retained
“не” but heard the last verb as “хвапать”. Only three of four texts
matched in full. No startup probe became a command. Each game exited
with code 0. Both tickets closed, restoration reported no errors and
the original saves matched. VR used a virtual driver. No physical audio
device was tested.

### Interrupted VR start on 2026-12-28 (UTC)

The first VR attempt for the sample-21 fixture stopped in
`gameplay-new-game-initial-world`, before the scheduled speech. This
run produced no recognition records. Skyrim VR exited with code 1.
DevBench disconnected with Windows error 10054. CrashLogger recorded
an execute access violation about 34 seconds after process start.
The stack scan included `SkyrimVR.exe+11138AD`, `PathingDoor`,
`BSPrecomputedNavmeshInfoSearch` and Realm of Lorkhan navmesh
`06020109`. The scan does not establish a cause. The process identifier
and time of the crash matched the owned game. The runner restored the
installation without errors, confirmed unchanged saves and closed the
ticket. A new ticket used the same scenario, executor and all 38 staged
input hashes.

### Sub-millisecond onset regression on 2026-12-28 (UTC)

Build `f36f6a2` repeated the four-turn check at two sample positions
that lost “не” on the previous child in isolated CPU tests. Only the
position of the human recording changed. Each 16 kHz input still
contained 1,334,274 samples. The three DLLs and child were identical
between games. SHA-256 prefixes were `c057080c6505` (bridge),
`510b9a73cd7a` (voice adapter), `38f7f3f20f64` (model shim) and
`3721c8046d7f` (child). Times below are milliseconds.

| Game and scene | Sample in block | WAV SHA-256 prefix | Papyrus | Door | Recorded | Synthesized | Radio |
|---|---:|---|---:|---:|---:|---:|---:|
| SE 1.7.104.0, QASmoke | 10 | `555f7fecfcaa` | 93 | 2345 | 2570 | 2485 | 2611 |
| VR 1.4.15.0, RealmLorkhan | 21 | `1ec88a3c1451` | 31 | 2571 | 2743 | 2905 | 2846 |

The successful SE run and VR retry used Autotest 0.6.0a7, DevBench
1.43.0 and 38 pinned inputs. Each ticket allowed one attempt and a
5,400 s wait. Each successful run delivered four final records in eight
lossless passes. Both prohibitions retained “не” and
received zero vocabulary scores, no bids and no awards. The recorded
verb was still “хвапать” instead of “хлопай”. The other three texts
matched. The door and radio commands reached `DemoGreedy` and
`DemoShared`, respectively. Both games exited with code 0. The queue
closed both tickets, restoration reported no errors and original saves
were unchanged. VR used a virtual driver. Audio came from WAV files.

## Source

Adapted from Skyrim Autotest at `d0bdb4f0210ca54bff7ce8a16d033f6e70bc9fea`.
The transferred sources and tests retain the MIT license, copyright 2026 Vhodnoylogin.
