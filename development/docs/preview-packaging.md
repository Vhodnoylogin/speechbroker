# Preparing the native 0.1.0 preview

Run [package_preview.py](../tools/package_preview.py) from a clean Speech Broker Git
checkout with Python 3.12. It builds separate downloads in a new directory.
It reads the component manifests locally and never deploys to a mod manager.
The [player guide](player-preview.md) goes inside the three runtime files.

The separate developer/ directory contains corresponding source and build scripts. Offer the matching source alongside the binaries. Do not install it in MO2.

## Inputs

* Use matching x64 Release builds of the three plugins. The
  expected directories under `$native` are `bridge`, `adapter-voice`,
  and `model-whisper-ru`. Each holds its DLL directly. The old worker ZIP and child executable are development fixtures only.
  See [shared build settings](../skse/README.md) and the
  [native source build](preview-build.md). Use identical SDK headers and
  libraries for the plugins. Keep the CommonLib tree and dependency sources
  used to produce the prefix. The packager includes them for rebuilding.
* Use the two freshly compiled PEX files from the matching bridge checkout.
  The packager keeps script data and timestamps, replaces the source path
  with the script name and removes compiler account and host fields. The
  checked-in ESP and the corresponding Spriggit sources are separate inputs.
* Supply the CommonLibSSE NG 9.1.0 source root and the six dependency
  directories listed in [BUILD.md](preview-build.md). The preview uses
  nlohmann/json 3.12.0. Keep upstream notices and CMake inputs including
  CommonLib's `.clang-format` and fmt's `ChangeLog.md`.
* Supply the untouched CPU `whisper-bin-x64.zip` from
  [whisper.cpp b5130](https://github.com/ggml-org/whisper.cpp/releases/tag/b5130).
  The optional `--weights` root contains `whisper-ru-small` and
  `whisper-ru-turbo`. See the [model table](player-preview.md#verify-whisper-ru).
  Its two files must match the hashes in the repository.
  For the self-contained CPU variant follow the
  [Q4_K conversion instructions](preview-build.md#optional-cpu-weights)
  and supply both `--weights` and `--turbo-q4-k`.

## Assemble

Set the variables below to your source and output locations. Use a temporary
directory on the work volume. The parent of `$out` must already exist.

```powershell
python -IB -X utf8 -W error -m unittest discover -s development/tools/tests
if ($LASTEXITCODE) { throw 'Packaging checks failed' }
python -IB -X utf8 development/tools/package_preview.py --native $native `
    --pex $pex --commonlib $commonlib --dependencies $upstream `
    --backend $backendZip --weights $ggml --output $out
if ($LASTEXITCODE) { throw 'Packaging failed' }
```

Removing `--weights $ggml` builds a smaller 03 package requiring manual
model downloads. Clearly identify the selected variant. Do not install
both. The two SDKs and Native Source belong outside active game profiles.
The external [voice worker](../tools/audiolab/docs/voice-worker.md) is
packaged separately.

The script compares generated localization headers with the source tree,
verifies archive CRCs and writes SHA256SUMS.txt. Review the final contents
for local paths, including file names compiled into binaries. Follow the
[MSVC instructions](preview-build.md) for both CommonLib and the plugins.
A clean extraction of Native Source should build using only its BUILD.md
and the toolchain.
Check the three extracted DLLs with the
[offline preflight](../bridge/src/test/autotest/README.md). Before a release,
install those exact archives and their dependencies from scratch and check
SE and VR separately. A successful source rebuild or WAV run only verifies
the corresponding offline path.

The 2026-12-30 UTC rebuild of the private source preview (SHA-256 prefix
`2944e2896af7`) ran in a separate directory with VS 2026, MSVC 19.51
and the bundled dependency sources. All 35 CTest cases passed.
The three DLLs exported the expected SKSE names and imported the same
DLL names as the archived builds. Without trimming, the three DLLs
contained absolute paths to the build machine's CommonLib sources.
With trimming, the code sections of the adapter, the model plugin and
the child matched their packaged counterparts. In the core DLL, 17
bytes of the code section differed in references to data. This comparison
does not establish whole-file identity or game compatibility.
