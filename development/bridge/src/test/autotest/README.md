# Speech Broker tests for Skyrim Autotest

Use this optional test adapter for native speech getters, vocabulary, subscribers
and the explicit Papyrus roundtrip. The [local voice worker](../../../../tools/audiolab/docs/voice-worker.md)
for player dialogue runs independently. Use a matching game installation for live checks.

## Prepare a private runner

Use 64-bit Python 3.12+ on Windows and trusted source checkouts. Set $repos to the folder containing both repositories. Select a new local output outside the game, MO2, mods and profiles. The preparation command copies the executor and the explicitly named Python test adapter, records hashes and runs offline tests. It never launches the game.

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
Only the recorded test phrase supplies speech. No text injection or test
bid is allowed.

Use an isolated test profile with DevBench 1.43.0, the bridge, adapter,
Whisper RU and the demo subscribers. Include both ESP files, compiled
scripts and translations. Pass `--papyrus` to `game_check.py` to create
a separate `psc/` folder for compilation. The copies replace only the
seven modal demo `Debug.MessageBox` calls with `Debug.Trace`. The bridge,
registration and bidding code stay unchanged. Compile those copies with
the Creation Kit and SKSE script sources into a private `Scripts/` folder.
Keep the resulting PEX files out of release packages.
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
passed with the updated sources. Neither newer DLL has a game result.

## Source

Adapted from Skyrim Autotest at `d0bdb4f0210ca54bff7ce8a16d033f6e70bc9fea`.
The transferred sources and tests retain the MIT license, copyright 2026 Vhodnoylogin.
