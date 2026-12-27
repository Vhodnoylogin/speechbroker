# Building the three SKSE plugins

The bridge, the voice adapter and the Whisper RU shim are separate x64 C++23
projects. Keep this directory next to all three. It supplies their common SDK
configuration and SKSE version declaration. The Whisper child remains an
independent executable.

## Skyrim SE 1.7.104 and VR 1.4.15

Use CommonLibSSE-NG **9.1.0**, including its OpenVR submodule. The tested SDK
headers correspond to `a898f469851c464d05137bb74b069dd234897643`. Use a
compatible package prefix for spdlog, fmt, DirectXTK, DirectXMath and rapidcsv.
Set `SPEECHBROKER_COMMONLIB_DIR` and `CMAKE_PREFIX_PATH` before the first
configuration of each component. Use fresh build trees when changing SDKs,
compilers or CRTs. Visual Studio 2026 x64 Release was used for the V5 checks.

From the desired module directory, after installing the preceding module's
contract as described in its README, run these commands in PowerShell.
Substitute the actual SDK and dependency directories.

```powershell
$env:SPEECHBROKER_COMMONLIB_DIR = 'D:\SDK\CommonLibSSE-NG'
$env:CMAKE_PREFIX_PATH = 'D:\SDK\prefix'
cmake -S . -B build -A x64 -DCOMMONLIB_ENABLE_IPO=OFF
cmake --build build --config Release
ctest --test-dir build -C Release --output-on-failure
```

The optional CMake argument
`"-DSPEECHBROKER_COMMONLIB_LIBRARY:FILEPATH=$releaseLibrary"` selects a
prebuilt Release `CommonLibSSE.lib` from the **same** checkout. Match the
MSVC toolset, runtime library, dependencies and SE/AE/VR multi-target flags.
Leave it unset to build the SDK from source. For disconnected builds point
`FETCHCONTENT_SOURCE_DIR_NLOHMANN_JSON` at nlohmann/json 3.11.3.

Without the SDK path the legacy configuration still fetches CommonLibSSE-NG
3.7.0 for older installations. **Do not deploy those DLLs to SE 1.7.104.**
They lack Address Library V5 support. Check all three binaries together with
[the offline preflight](../bridge/src/test/autotest/README.md) before a game run.
