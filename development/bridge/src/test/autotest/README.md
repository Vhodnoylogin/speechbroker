# Speech Broker tests for Skyrim Autotest

Use this optional test adapter for native speech getters, vocabulary, subscribers
and the explicit Papyrus roundtrip. The [local voice worker](../../../../tools/audiolab/docs/voice-worker.md)
for player dialogue runs independently. Use a matching game installation for live checks.

## Prepare a private runner

Use 64-bit Python 3.12+ on Windows and trusted source checkouts. Set $repos to the folder containing both repositories. Select a new local output outside the game, MO2, mods and profiles. The preparation command copies the executor and the explicitly named Python test adapter, records hashes and runs offline tests. It never launches the game.

```powershell
$repos = (Resolve-Path ..).Path  # From the Speech Broker checkout
$runner = Join-Path $env:TEMP ("autotest-speech-" + [guid]::NewGuid())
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

## Source

Adapted from Skyrim Autotest at `d0bdb4f0210ca54bff7ce8a16d033f6e70bc9fea`.
The transferred sources and tests retain the MIT license, copyright 2026 Vhodnoylogin.
