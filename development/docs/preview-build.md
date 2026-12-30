# Native preview build

## Optional CPU weights

The ordinary package uses the original GGML binaries. To build the alternative
03 CPU package, use the original Small weights and a fresh Q4_K conversion.
Use `whisper-quantize.exe` and its DLLs from the pinned x64 b5130 archive.
The input and output hashes are in `development/model-whisper-ru/weights/whisper-ru-turbo/`
under `SHA256SUMS` and `SHA256SUMS.q4_k`. Keep the new file outside both
original model directories.

```powershell
$converted = Join-Path $scratch 'ggml-large-v3-turbo-q4_k.bin'
if (Test-Path -LiteralPath $converted) { throw 'Choose a new conversion output' }
& "$backend/whisper-quantize.exe" "$weights/whisper-ru-turbo/ggml-large-v3-turbo.bin" $converted q4_k
if ($LASTEXITCODE) { throw 'Turbo conversion failed' }
```

In the full checkout, add `--weights $weights --turbo-q4-k $converted`
to the preview packager. It rejects an unexpected output hash, places
the selected file and its checksum together, and leaves both source
profiles unchanged. Both models in this variant request the CPU backend,
with only Turbo enabled. This keeps the normal response deadline and beam
size. Each model still needs a single binary in its own directory.

## Native tools

These are the sources for Speech Broker 0.1.0. The build produces three SKSE
plugins and a separate Whisper child. Use an x64 Visual Studio 2026 developer
PowerShell, a current CMake with Ninja and Python 3.12. Work in a short, fresh
path. The source bundle contains the C++ dependencies under `upstream`.

From the root of the extracted source bundle, build the dependency prefix.
Do not point this at an existing installation. The Windows SDK must include
the shader compiler for DirectXTK.

```powershell
$ErrorActionPreference = 'Stop'
chcp.com 65001
$here = $PWD.Path
$out = "$here/build"
$prefix = "$out/prefix"
$flags = @('-G','Ninja','-DCMAKE_BUILD_TYPE=Release','-DCMAKE_TRY_COMPILE_CONFIGURATION=Release',
    '-DCMAKE_POLICY_VERSION_MINIMUM=3.10','-DBUILD_SHARED_LIBS=OFF','-DBUILD_TESTING=OFF',
    "-DCMAKE_INSTALL_PREFIX=$prefix","-DCMAKE_PREFIX_PATH=$prefix")
$projects = [ordered]@{
    directxmath = @('-DBUILD_XDSP=OFF','-DBUILD_SHMATH=OFF')
    directxtk = @('-DBUILD_TOOLS=OFF')
    fmt = @('-DFMT_TEST=OFF','-DFMT_DOC=OFF','-DFMT_INSTALL=ON')
    'nlohmann-json' = @('-DJSON_BuildTests=OFF','-DJSON_Install=ON')
    rapidcsv = @('-DRAPIDCSV_BUILD_TESTS=OFF')
    spdlog = @('-DSPDLOG_FMT_EXTERNAL=ON','-DSPDLOG_BUILD_EXAMPLE=OFF',
        '-DSPDLOG_BUILD_TESTS=OFF','-DSPDLOG_INSTALL=ON','-DSPDLOG_NO_TZ_OFFSET=ON')
}
foreach ($p in $projects.Keys) {
    $opts = $projects[$p]
    cmake -S "upstream/$p" -B "$out/dep-$p" @flags @opts
    if ($LASTEXITCODE) { throw "Cannot configure $p" }
    cmake --build "$out/dep-$p" --target install --parallel 4
    if ($LASTEXITCODE) { throw "Cannot install $p" }
}
```

The three plugin projects use CommonLibSSE NG 9.1.0 with OpenVR and
SE/AE/VR support. The SDK source is based on revision
`a898f469851c464d05137bb74b069dd234897643`. Refer to its `COPYING.txt`
and `EXCEPTIONS.md`. The standalone child uses the vendored whisper.cpp
b5130 headers and loads its CPU backend at runtime. The source distribution
uses relative SDK paths under development. No installed copy of MO2 is needed.

MSVC embeds the source file name in some CommonLib diagnostics. To keep the
local machine's directories out of those messages, the preview was built
with `/d1trimfile:` set to the absolute parent of `commonlib`. The following
example uses the extracted `upstream` directory with MSVC 19.51. Set the
option before compiling the library and plugins in a fresh build directory.
Ninja can reuse objects when only the compiler environment changes.

```powershell
$flags = @('-G','Ninja','-DCMAKE_BUILD_TYPE=Release','-DCMAKE_TRY_COMPILE_CONFIGURATION=Release',
    '-DBUILD_TESTING=ON','-DFETCHCONTENT_FULLY_DISCONNECTED=ON',
    "-DCMAKE_PREFIX_PATH=$prefix","-DSPEECHBROKER_COMMONLIB_DIR=$here/upstream/commonlib",
    '-DCOMMONLIB_ENABLE_IPO=OFF')
$previousCL = $env:_CL_
try {
    $trim = (Resolve-Path -LiteralPath "$here/upstream").Path
    $env:_CL_ = ($previousCL + ' /d1trimfile:"' + $trim + '"').Trim()
    foreach ($part in 'bridge','adapter-voice','model-whisper-ru','model-whisper-ru/child') {
        $dest = Join-Path $out (Split-Path $part -Leaf)
        cmake -S "development/$part" -B $dest @flags
        if ($LASTEXITCODE) { throw "Cannot configure $part" }
        cmake --build $dest --parallel 4
        if ($LASTEXITCODE) { throw "Cannot build $part" }
        ctest --test-dir $dest --output-on-failure
        if ($LASTEXITCODE) { throw "Tests failed in $part" }
        if ($part -eq 'bridge') {
            $flags += "-DSPEECHBROKER_COMMONLIB_LIBRARY=$dest/commonlib/CommonLibSSE.lib"
        }
    }
} finally {
    $env:_CL_ = $previousCL
}
```

The adapter and model read their SDK headers from the source bundle. The
model DLL has no separate CTest suite. Its child runs the protocol and
prompt checks. Review the binaries for local paths before distribution.
Trimming diagnostics alone does not guarantee byte-identical binaries.

Compile both UTF-8 BOM files in `development/bridge/papyrus` with the Creation
Kit Papyrus compiler, `TESV_Papyrus_Flags.flg`, matching game and SKSE script
imports, and the local Papyrus source folder on its import path. The plugin
record source in `development/bridge/esp/source` uses Spriggit.Yaml.Skyrim
0.41.0. For translations use the included `build-localization.py` with
`--source` pointing to the component's localization directory, `--no-header`,
`--out` pointing to Interface/Translations, and `--name SpeechBroker` or
`--name SpeechBrokerVoiceAdapter`. The Whisper module reads its UTF-8 tables
directly. No game executable, Creation Kit, SKSE installation or model data
is included in the native source download.
