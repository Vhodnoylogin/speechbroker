# Speech Broker - the bridge

*In Russian: [README.ru.md](README.ru.md). English is the source language; the other is a translation.*

The heart of Speech Broker: an SKSE plugin that takes recognised speech from the adapters, picks a topic
for it, plays it out between the mods that subscribed and sends an event to the winner. About the
microphone, the models and HTTP it knows nothing - that is the business of the adapter.

What Speech Broker is as a whole and how the parts relate is in the [description of the module](../../README.md).

## What the bridge does

| Duty | Where |
|---|---|
| take an utterance from an adapter and file it under a number | `src/wire/AdapterHost`, `src/bus/UtteranceStore` |
| pick a topic: dialogue, menu, combat, world | `src/bus/TopicRouter` |
| decide whether to hold an unfinished phrase back | `src/bus/Hold` |
| gather the bids and name the winner | `src/bus/Auction` |
| wake the winner with a Papyrus event | `src/game/ModEventBus` |
| keep the register of the state of the world | `src/bus/StateStore` |

**An event is a doorbell.** It wakes a mod up and carries only the number of an utterance;
everything else the mod fetches with the `SpeechBroker.*` functions by that number. There is no answering
from inside an event, and that is deliberate: a payload inside the event would force the bridge to
guess what exactly each subscriber is going to need.

## Releasing the microphone

Choose **SpeechBroker → Recognition → Pause speech recognition**. Wait for the
adapter to close the device before starting a voice conversation in
[Skyrim Autotest](../tools/audiolab/docs/voice-worker.md). Resume when the
other application releases audio. The bridge remembers the selected adapter.
For a profile that always uses an external listener, set `adapters.listen` to
`false` in `speechbroker.json`. The menu respects this setting.

Only the selected `asr` source can submit new utterances. The bridge assigns
speech synthesis independently. Only the original speaker can complete a job.
Outstanding speech jobs end as `failed` if that adapter unregisters.
The default for `log.speechText` is off. Check existing settings on upgrade
and review the [Voice Adapter log](../adapter-voice/README.md) separately.

## Two layers: the core and SKSE

The bridge is split in two, and the split is held by the build rather than by a promise.

**The core** is `src/core` and `src/bus`: the auction, the store of utterances, the choice of
topic, the vocabularies, the settings, the log and the text on screen. About the game it knows
nothing - not one include of `<SKSE/…>` or `<RE/…>`. Everything it needs from the game it asks for
through three seams:

| Seam | The question of the core | The answer in the game | The answer without the game |
|---|---|---|---|
| `core/MainThread` | where to do this work | the task interface of SKSE | a queue of its own, drained by the main thread |
| `core/GameState` | is a menu open, is combat on | `RE::UI`, `RE::PlayerCharacter` | nothing is happening |
| `core/Events` | send this event to the subscribers | a Papyrus broadcast | a line in the log |

With no seams set the core answers itself, and these are not stopgaps for want of anything better:
outside the game the menus really are closed, and work taken from its own queue by the main thread
gives a strictly defined order - a check stops depending on when somebody else thread woke up.

**The SKSE layer** is `src/game` and `src/wire` plus `src/main.cpp`: the Papyrus functions, the
handing out of the interface to adapters, watching for a game load, and `game/SkseHost.cpp`, which
answers those same three questions by the means of Skyrim.

The rule is guarded by the `speechbroker-host` target out of `tests/`: it builds the core **without**
CommonLibSSE. Let an include from the game appear in the core and the host will not build, and the
breach shows at once rather than in six months.

## Text on screen

Every line a player can read is a key, and the lines behind the keys are read out of
`Interface\Translations\Speech Broker*_<language>.txt` - Skyrim's own format. The table is written by hand
as UTF-8 in `localization/` and turned into what the game reads by `tools/build-localization.py`;
the same script writes `src/core/LocStrings.h`, the baseline compiled into the plugin, so a missing
file shows text rather than bare keys.

Every language the module carries goes inside the mod, the source one and the translations alike:
a translation is a part of the module and not a mod to install beside it. Adding a language means
adding a file to `localization/` and laying the mod out again - nothing is registered anywhere, the
engine reads every `Speech Broker*_<language>.txt` it finds.

**The log is translated along with everything else** - not one of its lines is written in the
code. Two things stay as they are. The recognised speech: what a person said is data and not a
message, and translating it would be meaningless. And the five level names in the menu - `trace`,
`debug`, `info`, `warning`, `error` - because they are the values of the `log.level` key, and a
person reading the window has to be able to type what they see into the settings file.

The placeholders in a line are numbered, `{0}` and `{1}` rather than a bare `{}`, because another
language puts the words in another order and a translator has to be able to move them. A wrong
number of them does not silence the line: a broken pattern falls back to printing the bare key,
because a mod that cannot be diagnosed is worse than one whose log reads badly.

A subscriber gets at the same table through `SpeechBroker.Translate`. It is wanted for two things the
engine cannot do by itself: a line glued together out of a translated part and a number, and text
that is never shown at all - the vocabulary a subscriber registers, which has to be in the language
the player actually speaks.

## Running the auction without the game

    build\tests\Release\speechbroker-host.exe
    speechbroker-host.exe --scenario tests\scenarios\default.json --report run.txt
    speechbroker-host.exe --config %TEMP%\priority.json    with a set order of participants

The host takes its settings from `speechbroker-host.json` next to itself, and `--config` replaces the
file. `tests/speechbroker-host.json` is a blank with a non-empty `auction.priority`: on it the **first
step** of the tie-breaking runs, which on the built-in settings says nothing. It has to be run as a
**copy outside the repository**: Config writes the missing keys back into the file, and the blank
would grow into the full set.

The host raises the same core, declares the **test subscribers** out of `tests/subscribers/*.json`
and plays a scenario out of `tests/scenarios/`. All that is wanted from a subscriber is what it
declared - its topics and its vocabulary; what it does with a win does not concern the check. The
question is exactly one: **who the bridge gave the utterance to, and why**.

The host bids on behalf of a subscriber itself, as the product of two quantities: how well the
utterance was heard and how close it is to the declared phrase. A real subscriber works its
confidence out however it likes - here the simplest defensible rule is taken.

**The report of the host is the safety net of the whole rework.** A run is taken before a change
and after it, and the reports have to match word for word; if they diverge silently, then some
behaviour changed that nobody declared.

The spoken phrases in `tests/scenarios/` and `tests/subscribers/` stay in Russian on purpose. They
are speech, not interface: they are what was said into a microphone in the live recordings, and
they are the only cover the Cyrillic case folding in `core/Text` has. One English vocabulary,
`spells-en.json`, stands among them precisely so that it shows the bridge measures both by one
yardstick without asking about the language.

The native market lifecycle checks link this same C++ core. From this directory,
configure an external build folder with `-DBUILD_TESTING=ON`, build the
`speechbroker-market-lifecycle` target, then run:

    ctest --test-dir <build-folder> -C Release --output-on-failure

These checks cover callback removal, replacement, reentry, exception isolation,
concurrent unregistration and the shared packet snapshot. Their maintained source
is `src/test/market-lifecycle.cpp`. They do not launch Skyrim or install files.

To check [paired Russian commands](contract/speechbroker-papyrus.md), build
`speechbroker-host`, then run the following from this directory. Use the
actual path to the host executable for your generator.

    python -IB -X utf8 ../tools/audiolab/tests/check_bridge_pairs.py build/tests/Release/speechbroker-host.exe

The host declares both sides of 56 pairs for one subscriber. It checks
the phrase, bid count and winner for 112 exact utterances. Another 84
inputs join `не` to a neighbouring word. They must retain the input text
and produce no bid. The test removes its temporary scenario and report.
It exercises the bridge with text and does not measure recognition quality.

To check the actual transcription, use the Audiolab Python environment,
the built child, the b5130 DLL and a verified `whisper-ru-small` or
`whisper-ru-turbo` directory. Run once with `--hints demo` and once
with `--hints pair`.

    & $python -IB -X utf8 ../tools/audiolab/tests/check_bridge_recording.py $hostExe --child $child --library $dll --weights $weights --hints demo

The test sends four windows of the same recorded “Дверьми не хлопай”
through Whisper and passes the unedited transcripts to one subscriber.
It also checks the exact affirmative and negative as text controls. The
subscriber declares both forms in either run. Only the decoder hints
change. A bid for “Дверьми хлопай” on any recorded window fails the test
even if nobody wins. This check uses neither Skyrim nor audio devices.

### Paired recording results

On 2026-12-30 UTC, `speechbroker-host` (`0448973cdcc8`) and the
development child (`6d89e1736b65`, b5130 CPU) gave the following results
for `inside-word.wav` (`0829c6ee7002`). Identifiers are SHA-256 prefixes.
These 16 readings vary the boundaries of **one** recording. They measure
the command selected by this subscriber, not the accuracy of each word.

| Model | Hints | Negative awards | No bid | Opposite bids |
|---|---|---:|---:|---:|
| Small | demo | 1 | 3 | 0 |
| Small | pair | 4 | 0 | 0 |
| Turbo | demo | 4 | 0 | 0 |
| Turbo | pair | 4 | 0 | 0 |

The Small demo reading with only the leading padding was “Две ремени
хвапой.” Before checking for a split word this produced a positive
award. The same reading now produces no bid. In the complete adapter
window Small retained “не” but still misheard the verb. The test has no
game deadlines. Both exact controls passed in every run.

### Synthesized command pairs

To check both directions, set `$config` to an Audiolab JSON profile with a
local Piper voice. Keep the native paths above and run both sets for each
weight directory.

    foreach ($set in 'main', 'validation') {
        & $python -IB -X utf8 ../tools/audiolab/tests/check_bridge_recording.py $hostExe --child $child --library $dll --weights $weights --synthesized $set --config $config
        if ($LASTEXITCODE) { throw "Failed $set with $weights" }
    }

One subscriber declares just the current pair. Whisper gets the same two
sorted hints for both readings. The test passes the original transcript
to the bridge, then checks bids against the known spoken reference.
An exact transcript matches every word, ignoring case and punctuation.
The bridge can award the correct command despite a spelling error. For a
missing, extra or displaced “не” or a punctuation-only result, the check
requires zero bids. Even a losing bid for the opposite command fails it.

On 2026-12-30 UTC the development host `b010d6e23788` and child
`a1d5edbafc8f` ran these tests with Piper Irina Medium, b5130 CPU
and automatic thread selection. The same build repeated the four
[recorded checks](#paired-recording-results) with identical decisions.
All identifiers here are SHA-256 prefixes.

| Model | Set | Exact words | Affirmative awards | Negative awards | No bid | Opposite bids |
|---|---|---:|---:|---:|---:|---:|
| Small | main | 58/64 | 32/32 | 30/32 | 2 | 0 |
| Small | validation | 47/48 | 24/24 | 23/24 | 1 | 0 |
| Turbo | main | 62/64 | 32/32 | 31/32 | 1 | 0 |
| Turbo | validation | 48/48 | 24/24 | 24/24 | 0 | 0 |

Each model heard the same 112 synthetic utterances from one voice.
These tests omit game deadlines, microphones and speaker acoustics.

If Whisper turns a negative into its exact affirmative, a text subscriber
cannot tell the two inputs apart. The recording test can detect this
because it knows what was spoken. Ask for confirmation before acting on
a command with serious consequences.

In a separate diagnostic, we reversed the two outputs of
[`contrasts`](../tools/audiolab/tests/compare_decoding.py) within each
of four difficult pairs, keeping the sorted hints unchanged. With the
negative first, all eight affirmatives and four negatives across the two
models won the correct command. These four negative readings drew no bid.

| Spoken negative | Model | Unedited transcript |
|---|---|---|
| Не рискуй. | Small | Мирискуй. |
| Пока не иди за мной. | Small | ПОКО НИДИ ЗА МНОЙ |
| Он мне не доверяет. | Small | `.` |
| Дверьми не хлопай. | Turbo | двери мини хлопай |

The last line used synthetic speech. Turbo kept the marker on the
human recording of that sentence in all eight windows and hint combinations.

## The layout

    contract/       the public contract: the ABI, the in-game API, the space of keys
    config/         the reference settings and config/build.json
    localization/   the string tables, UTF-8, one per language
    src/core/       the core: settings, log, scheduler, text, the seams to the game
    src/bus/        the core: utterances, subscriptions, topics, the auction
    src/game/       the SKSE layer: Papyrus, events, the state of the game
    src/wire/       the SKSE layer: handing the interface out to adapters
    providers/      the state providers
    papyrus/        SpeechBroker.psc - the declarations for listeners, and the script of the carrier quest
    esp/            the carrier quest
    tests/          running the auction without the game
    docs/           descriptions, including a sketch of a universal adapter
    tools/          building, laying out into mods\ and checking the contract

## Building

    cmake --build build --config Release
    tools\build-papyrus.ps1
    tools\deploy.ps1 -Apply
    tools\package.ps1 -Apply

Lay out and pack only with the game closed. The bridge is laid out **first**: until its SDK package
appears in `mods\`, neither the adapter nor the subscriber will build.

## What the bridge publishes for other mods

The `Speech Broker - SDK` package, laid out next to the mod:

| File | For whom |
|---|---|
| `cpp/speechbroker-adapter.h` | authors of adapters: the C ABI, the contract version, the structures of utterances |
| `cpp/speechbroker-market.h` | authors of markets: packet callbacks, registration and handout notices |
| `cpp/speechbroker-abi.h` | authors of state providers |
| `papyrus/SpeechBroker.psc` | authors of subscribers: the Papyrus declarations |
| `docs/speechbroker-papyrus.md` | the same people: every call and every event taken apart |
| `docs/speechbroker-keys.md` | the space of state keys |
| `localization/speechbroker.*.txt` | translators: the source tables of the bridge |
| `tools/build-localization.py` | anybody: turning a table into what the game reads |

The contract version is taken **from the binary** (`SpeechBrokerAPI::kInterfaceVersion`) and not from the
settings: a third number that can be edited in a file has already parted company with the truth
once. The compatibility rule has two sides - an adapter accepts a bridge newer than itself and
refuses to work with one older.

### Market callback ownership

The bridge borrows each market's callback and user data. A round visits the
registrations it started with in sorted ID order; a registration added during a
callback joins the next round. Removing a registration from a callback skips its
pending call in that round. Reusing its ID creates a distinct registration.

`Unregister` may be called from a callback or another thread. In the latter case
it waits for the current offer round to finish, so pending callbacks can still run
in that round. It removes the registration owning the ID when processed; callers
must coordinate ID reuse with outstanding unregister calls. A callback that unregisters itself
still has to return before its user data or plugin code can be destroyed. A
callback must not wait for a worker that calls `Unregister`, because that worker
waits for the callback. The bridge does not hold its registry mutex while calling
a market. The internal test reset `Clear` follows the same retirement rules.

Packet strings remain borrowed for the duration of the callback. The `handedOut`
field remains a round-wide snapshot; `HandOutState` reads the current value.
