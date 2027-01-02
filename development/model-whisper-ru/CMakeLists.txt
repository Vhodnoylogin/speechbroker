cmake_minimum_required(VERSION 3.24)

# SKSE hosts recognition on a dedicated thread. The CLI is a development fixture only.
project(SpeechBrokerModelWhisperRu VERSION 0.1.0 LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 23)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)
set(CMAKE_SKIP_INSTALL_RULES ON)

# ---------------------------------------------------------------- the contract
# Where the SDK of the adapter lies is a setting, not a constant: we read it out
# of the same file the lay-out scripts use.
#
# THE INSTALLED SDK IS THE REAL PATH, and a model mod written by somebody else
# has no other. The fallback below is for developing the adapter and this mod in
# one tree at one time, where the laid-out copy is by definition older than the
# header being edited; it says so in the configure output rather than passing
# silently, because a build that quietly used the wrong contract is the defect
# this whole arrangement exists to prevent.
#
# The key is read with ERROR_VARIABLE rather than bare: string(JSON ... GET) on a
# missing member is a hard configure error, and a build.json edited by hand is
# exactly where a missing member comes from. A missing key is the same situation
# as an SDK that has not been laid out, and it deserves the same sentence.
file(READ "${CMAKE_CURRENT_SOURCE_DIR}/config/build.json" WHISPERRU_BUILD_JSON)
string(JSON WHISPERRU_SDK ERROR_VARIABLE WHISPERRU_SDK_ERROR
       GET "${WHISPERRU_BUILD_JSON}" deploy sdk)
if(WHISPERRU_SDK_ERROR)
    set(WHISPERRU_SDK "config/build.json has no deploy.sdk")
else()
    cmake_path(ABSOLUTE_PATH WHISPERRU_SDK NORMALIZE)
endif()
set(WHISPERRU_CONTRACT "${WHISPERRU_SDK}")
if(NOT EXISTS "${WHISPERRU_CONTRACT}/speechbroker-voice-model.h")
    set(WHISPERRU_CONTRACT "${CMAKE_CURRENT_SOURCE_DIR}/../adapter-voice/contract")
    if(EXISTS "${WHISPERRU_CONTRACT}/speechbroker-voice-model.h")
        message(STATUS
            "The installed SDK of the adapter has no speechbroker-voice-model.h (${WHISPERRU_SDK}).\n"
            "   Building against the contract in the repository instead: ${WHISPERRU_CONTRACT}\n"
            "   Lay the adapter out to build the way a third party would.")
    else()
        message(FATAL_ERROR
            "The contract of the adapter was not found: ${WHISPERRU_SDK}/speechbroker-voice-model.h\n"
            "Lay the voice adapter out first - it publishes the contract as its own SDK package.")
    endif()
endif()
message(STATUS "Speech Broker voice-model contract: ${WHISPERRU_CONTRACT}")

include("${CMAKE_CURRENT_SOURCE_DIR}/../skse/Dependencies.cmake")

# ------------------------------------------------------------------ our plugin
# Gathered rather than listed, and CONFIGURE_DEPENDS is what makes that honest: a
# new file under src/ is picked up by the next build without anybody having to
# remember this line. The headers are named for the same reason the sources are:
# they compile nothing, but a header that is in the target shows up in the
# solution and is searched by the IDE, and a header nobody can find is a header
# nobody reads.
file(GLOB_RECURSE SHIM_SOURCES CONFIGURE_DEPENDS "${CMAKE_CURRENT_SOURCE_DIR}/src/*.cpp")
file(GLOB_RECURSE SHIM_HEADERS CONFIGURE_DEPENDS "${CMAKE_CURRENT_SOURCE_DIR}/src/*.h")
list(FILTER SHIM_SOURCES EXCLUDE REGEX "/Wire[.]cpp$")
add_library(SpeechBrokerModelWhisperRu SHARED ${SHIM_SOURCES} ${SHIM_HEADERS})

source_group(TREE "${CMAKE_CURRENT_SOURCE_DIR}/src" FILES ${SHIM_SOURCES} ${SHIM_HEADERS})

if(MSVC)
    target_compile_options(SpeechBrokerModelWhisperRu PRIVATE
        /MP /W4 /WX /permissive- /Zc:preprocessor /EHsc /utf-8
    )
endif()

set_target_properties(SpeechBrokerModelWhisperRu PROPERTIES
    OUTPUT_NAME "SpeechBrokerModelWhisperRu" SUFFIX ".dll")

target_compile_definitions(SpeechBrokerModelWhisperRu PRIVATE
    PLUGIN_NAME="SpeechBrokerModelWhisperRu"
    PLUGIN_AUTHOR="Vhodnoylogin"
    PLUGIN_VERSION="${PROJECT_VERSION}"
)

target_include_directories(SpeechBrokerModelWhisperRu PRIVATE
    "${CMAKE_CURRENT_SOURCE_DIR}/src"
    "${CMAKE_CURRENT_SOURCE_DIR}/src/core"
    "${WHISPERRU_CONTRACT}"
    "${RAPIDCSV_INCLUDE_DIRS}"
)

target_link_libraries(SpeechBrokerModelWhisperRu PRIVATE
    CommonLibSSE::CommonLibSSE
    nlohmann_json::nlohmann_json
)

target_sources(SpeechBrokerModelWhisperRu PRIVATE child/src/WhisperRecogniser.cpp)
target_include_directories(SpeechBrokerModelWhisperRu PRIVATE child/src)
target_include_directories(SpeechBrokerModelWhisperRu SYSTEM PRIVATE child/vendor/whisper.cpp)

option(SB_TEST_INPROCESS "Build offline ASR integration test" OFF)
if(SB_TEST_INPROCESS)
    add_executable(whisper-inprocess tests/inprocess.cpp src/core/ModelShim.cpp
        src/core/Settings.cpp src/core/Sha256.cpp src/core/Log.cpp child/src/WhisperRecogniser.cpp)
    target_include_directories(whisper-inprocess PRIVATE src/core child/src child/vendor/whisper.cpp
        "${WHISPERRU_CONTRACT}")
    target_link_libraries(whisper-inprocess PRIVATE nlohmann_json::nlohmann_json bcrypt)
    target_compile_options(whisper-inprocess PRIVATE /utf-8 /EHsc)
endif()
