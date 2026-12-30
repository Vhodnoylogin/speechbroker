# Speech Broker 0.1.0 preview

Speech Broker routes a spoken phrase to compatible Skyrim mods. A subscriber
defines the phrases it understands and the actions it can take. Without one,
you can install the framework but there will be no gameplay commands.

## Choose the files

Use separate entries in your mod manager. The archives start at the Data level.

1. **01 Core** includes SpeechBroker.esp, the quest, two Papyrus scripts and
   SpeechBroker.dll. Enable the plugin.
2. **02 Voice Adapter** adds microphone input. It requires the core.
3. **03 Whisper RU** adds Russian recognition for the voice adapter. It starts
   local helper processes and uses the x64 CPU build of whisper.cpp b5130.
   Install only one version of 03. **03 Whisper RU CPU** includes a smaller
   Q4_K version of Turbo. It starts only Turbo to keep two recognizers
   from competing for CPU time. The standard package starts both models.
4. Install your subscriber according to its own instructions.

Match these dependencies to your executable on 64-bit Windows.

* **SE 1.7.104** — install SKSE64 2.3.1 and Address Library for SKSE
  Plugins (version 13).
* **VR 1.4.15** — install SKSEVR 2.0.12, VR Address Library for SKSEVR
  0.328.0 and [Skyrim VR ESL Support](https://www.nexusmods.com/skyrimspecialedition/mods/106712)
  1.3.2 as separate mods. Give ESL Support priority over SKSEVR for
  `Scripts/Game.pex`. Keep `SpeechBroker.esp` enabled. Even though this
  is a full ESP, it uses a 1.71 header. On the tested VR setup the game
  skipped the ESP without ESL Support while MO2 still showed it as active.

Install the Microsoft Visual C++ x64 runtime if missing. SKSE Menu Framework
is optional for the in-game controls. The menus and logs support English
and Russian. The supplied speech models expect spoken Russian.

The SDKs and native sources are for developers. Leave them outside active
game profiles. The separate Python voice worker is for external clients
such as Skyrim Autotest. The in-game plugins do not require it.

## Check the microphone before launching

When enabled, the adapter can open a microphone automatically. The default
device selection can fall back to the Windows default input. Check
`ears.capture.device` in
`SKSE/Plugins/speechbroker/adapters/voice/speechbroker-voice.json`.
For a profile that should not listen, set `adapters.listen` to `false` in
`SKSE/Plugins/speechbroker/speechbroker.json` before launching through SKSE.

To release the microphone in game, select **SpeechBroker → Recognition →
Pause speech recognition**. Wait for the endpoint to close before another
application uses audio. If the external worker was already using audio,
pause and resume after it finishes. The bridge and adapter omit recognized
text from their logs by default. Subscribers control their own logging.

## Verify Whisper RU

Check the winning files in your mod manager under
`SKSE/Plugins/speechbroker/models/whisper-ru/`. The child directory contains
`SpeechBrokerWhisperChild.exe`, `whisper.dll`, `ggml.dll` and the matching
GGML libraries. Keep them together. A CPU backend runs on the processor
even when the model settings request CUDA.

Each of the following directories needs one GGML binary and the included
`SHA256SUMS`. If both binaries are present you can skip downloading models.
If using the small download without weights, place the following original
files in the indicated folders, preserving their names.

| Folder | File |
| --- | --- |
| `weights/whisper-ru-small/` | [ggml-small.bin](https://huggingface.co/ggerganov/whisper.cpp/blob/main/ggml-small.bin) |
| `weights/whisper-ru-turbo/` | [ggml-large-v3-turbo.bin](https://huggingface.co/ggerganov/whisper.cpp/blob/main/ggml-large-v3-turbo.bin) |

The self-contained CPU variant already has `ggml-large-v3-turbo-q4_k.bin`
and its own checksum in the Turbo directory. Keep the original Small
binary in its own directory even when disabled. Replace the entire 03
package when switching variants so that only one Turbo binary is visible.
To use Small alone, turn off `enabled` in `whisper-ru.json` and turn it on
in `whisper-ru-small.json`. Keep a copy of your settings outside the mod.

In the CPU variant, Turbo with `child.threads` set to 0 uses up to eight
threads on machines with up to 16 logical CPUs. On larger machines it uses
half the logical CPUs up to 16 threads. Set an explicit positive thread
count to limit its use while Skyrim is running. On a slower CPU, a late
result can still miss the recognition deadline.

Keep `requireSums` enabled. If verification fails, compare the file's SHA-256
with the supplied checksum and replace the incorrect download. A CTranslate2
`model.bin` or a Git LFS pointer will not work. Use real folders and files.

## First test

Launch through SKSE. Try a harmless phrase supported by your subscriber.
If nothing responds, check the winning plugins, microphone selection, pause
state and model files. A command can also be withheld when mods disagree or
the recognition is uncertain. Very short replies and quiet negations can
be misheard. Always require separate confirmation for irreversible actions.

This preview has not completed clean installation testing in both editions.
For credits and license texts, see the files beside this guide. Matching
native sources are in the Native Source download on the same mod page.
