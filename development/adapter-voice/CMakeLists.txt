cmake_minimum_required(VERSION 3.24)

# The Speech Broker voice adapter talks to the bridge and model plugins
# through interfaces in the game process. It is built apart
# from the bridge and knows nothing about its sources - only the contract is
# taken from the bridge, and it is taken from the installed mod, the SDK folder.
# The path to it is set in config/build.json under the sdk key.
project(SpeechBrokerVoiceAdapter VERSION 0.1.0 LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 23)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)
set(CMAKE_SKIP_INSTALL_RULES ON)

# ---------------------------------------------------------------- the contract
# Where the SDK of the bridge lies is a setting, not a constant: we read it out
# of the same file the lay-out scripts use.
file(READ "${CMAKE_CURRENT_SOURCE_DIR}/config/build.json" SPEECHBROKER_BUILD_JSON)
string(JSON SPEECHBROKER_SDK GET "${SPEECHBROKER_BUILD_JSON}" deploy sdk)
cmake_path(ABSOLUTE_PATH SPEECHBROKER_SDK NORMALIZE)
if(NOT EXISTS "${SPEECHBROKER_SDK}/speechbroker-adapter.h")
    message(FATAL_ERROR
        "The contract of the bridge was not found: ${SPEECHBROKER_SDK}/speechbroker-adapter.h\n"
        "Lay the bridge out first - it publishes the SDK folder inside its own mod.")
endif()
message(STATUS "Speech Broker contract: ${SPEECHBROKER_SDK}")

include("${CMAKE_CURRENT_SOURCE_DIR}/../skse/Dependencies.cmake")

# ---------------------------------------------------------------- our plugin
# The sources are gathered rather than listed, and CONFIGURE_DEPENDS is what makes
# that honest: a new file under src/ - the ears arrived as fourteen of them, in
# src/audio and src/turn - is picked up by the next build without anybody having to
# remember this line. The headers are named for the same reason the sources are:
# they compile nothing, but a header that is in the target shows up in the solution
# and is searched by the IDE, and a header nobody can find is a header nobody reads.
file(GLOB_RECURSE ADAPTER_SOURCES CONFIGURE_DEPENDS "${CMAKE_CURRENT_SOURCE_DIR}/src/*.cpp")
file(GLOB_RECURSE ADAPTER_HEADERS CONFIGURE_DEPENDS "${CMAKE_CURRENT_SOURCE_DIR}/src/*.h")
add_library(SpeechBrokerVoiceAdapter SHARED ${ADAPTER_SOURCES} ${ADAPTER_HEADERS})

# So that the folders of the ears do not arrive in the solution as one flat heap.
source_group(TREE "${CMAKE_CURRENT_SOURCE_DIR}/src" FILES ${ADAPTER_SOURCES} ${ADAPTER_HEADERS})

if(MSVC)
    target_compile_options(SpeechBrokerVoiceAdapter PRIVATE
        /MP /W4 /WX /permissive- /Zc:preprocessor /EHsc /utf-8
        /wd4068 /wd4189 /wd4200 /wd4201 /wd4324
    )
endif()

set_target_properties(SpeechBrokerVoiceAdapter PROPERTIES OUTPUT_NAME "SpeechBrokerVoiceAdapter" SUFFIX ".dll")

target_compile_definitions(SpeechBrokerVoiceAdapter PRIVATE
    PLUGIN_NAME="SpeechBrokerVoiceAdapter"
    PLUGIN_AUTHOR="Vhodnoylogin"
    PLUGIN_VERSION="${PROJECT_VERSION}"
)

target_include_directories(SpeechBrokerVoiceAdapter PRIVATE
    "${CMAKE_CURRENT_SOURCE_DIR}/src"
    "${SPEECHBROKER_SDK}"
    "${RAPIDCSV_INCLUDE_DIRS}"
)

target_link_libraries(SpeechBrokerVoiceAdapter PRIVATE
    CommonLibSSE::CommonLibSSE
    nlohmann_json::nlohmann_json

    # The ears: the microphone belongs to the adapter, so the adapter talks to
    # WASAPI itself.
    #
    # ole32 is already in the default libraries CMake passes to MSVC; it is named
    # here anyway, because from now on this target depends on COM deliberately
    # rather than by inheritance, and a default that changes must not take the
    # capture with it. avrt is the multimedia class scheduler
    # (AvSetMmThreadCharacteristics): the capture pump asks to be scheduled as
    # audio, which is what keeps it from being starved by a game that is using
    # every core it can reach.
    ole32
    avrt
)

include(CTest)
if(BUILD_TESTING)
    add_executable(voice-capture-control tests/capture-control.cpp)
    target_include_directories(voice-capture-control PRIVATE src)
    add_test(NAME voice-capture-control COMMAND voice-capture-control)
    set_tests_properties(voice-capture-control PROPERTIES TIMEOUT 15)

    add_executable(voice-config-source tests/config-source.cpp src/Config.cpp src/Loc.cpp)
    target_include_directories(voice-config-source PRIVATE src "${SPEECHBROKER_SDK}")
    target_link_libraries(voice-config-source PRIVATE spdlog::spdlog nlohmann_json::nlohmann_json)
    if(MSVC)
        target_compile_options(voice-config-source PRIVATE /W4 /WX /permissive- /Zc:preprocessor /EHsc /utf-8 /wd4324)
    endif()
    file(MAKE_DIRECTORY "${CMAKE_CURRENT_BINARY_DIR}/config-test")
    add_test(NAME voice-config-source COMMAND voice-config-source)
    set_tests_properties(voice-config-source PROPERTIES TIMEOUT 10
        WORKING_DIRECTORY "${CMAKE_CURRENT_BINARY_DIR}/config-test")

    # Exercise the same file pump, ring and segmentation used by the DLL.
    file(GLOB VOICE_CAPTURE_SOURCES CONFIGURE_DEPENDS src/audio/*.cpp src/turn/*.cpp)
    file(GLOB VOICE_MODEL_SOURCES CONFIGURE_DEPENDS src/models/*.cpp)
    add_library(voice-test-host STATIC src/Loc.cpp ${VOICE_CAPTURE_SOURCES} ${VOICE_MODEL_SOURCES})
    target_include_directories(voice-test-host PUBLIC src "${SPEECHBROKER_SDK}")
    target_link_libraries(voice-test-host PUBLIC spdlog::spdlog nlohmann_json::nlohmann_json ole32 avrt)
    if(MSVC)
        target_compile_options(voice-test-host PUBLIC /W4 /WX /permissive- /Zc:preprocessor /EHsc /utf-8 /wd4324)
    endif()
    add_executable(voice-host-exit tests/host-exit.cpp)
    target_link_libraries(voice-host-exit PRIVATE voice-test-host)
    add_test(NAME voice-host-exit COMMAND voice-host-exit)
    set_tests_properties(voice-host-exit PROPERTIES TIMEOUT 10)

    add_executable(voice-solo-final tests/solo-final.cpp)
    target_link_libraries(voice-solo-final PRIVATE voice-test-host)
    add_test(NAME voice-solo-final COMMAND voice-solo-final)

    add_executable(voice-arbiter-winner tests/arbiter-winner.cpp)
    target_link_libraries(voice-arbiter-winner PRIVATE voice-test-host)
    add_test(NAME voice-arbiter-winner COMMAND voice-arbiter-winner)
    add_executable(voice-prosody tests/prosody.cpp)
    target_link_libraries(voice-prosody PRIVATE voice-test-host)
    add_test(NAME voice-prosody COMMAND voice-prosody)
    add_executable(voice-answer-validation tests/answer-validation.cpp)
    target_link_libraries(voice-answer-validation PRIVATE voice-test-host)
    add_test(NAME voice-answer-validation COMMAND voice-answer-validation)
    add_executable(voice-probe-ownership tests/probe-ownership.cpp)
    target_link_libraries(voice-probe-ownership PRIVATE voice-test-host)
    add_test(NAME voice-probe-ownership COMMAND voice-probe-ownership)
    set_tests_properties(voice-probe-ownership PROPERTIES TIMEOUT 10)
    add_executable(voice-scheduler tests/scheduler.cpp)
    target_link_libraries(voice-scheduler PRIVATE voice-test-host)
    add_test(NAME voice-scheduler COMMAND voice-scheduler)
    set_tests_properties(voice-scheduler PROPERTIES TIMEOUT 10)

    add_executable(voice-file-check tests/file-replay.cpp)
    target_link_libraries(voice-file-check PRIVATE voice-test-host)

    # Only the explicit integration test links both cores. Neither plugin
    # acquires a source dependency on the other.
    if(EXISTS "${CMAKE_CURRENT_SOURCE_DIR}/../model-whisper-ru/src/core/ModelShim.cpp")
        file(GLOB WHISPER_TEST_SOURCES CONFIGURE_DEPENDS ../model-whisper-ru/src/core/*.cpp)
        add_executable(voice-whisper-replay EXCLUDE_FROM_ALL tests/whisper-replay.cpp ${WHISPER_TEST_SOURCES})
        target_include_directories(voice-whisper-replay PRIVATE contract ../model-whisper-ru/src/core)
        target_link_libraries(voice-whisper-replay PRIVATE voice-test-host bcrypt)
    endif()
    find_package(Python3 COMPONENTS Interpreter QUIET)
    if(Python3_Interpreter_FOUND)
        add_test(NAME voice-pending-answer COMMAND "${Python3_EXECUTABLE}" -IB
            "${CMAKE_CURRENT_SOURCE_DIR}/tests/file-replay.py" "$<TARGET_FILE:voice-probe-ownership>" --silence)
        set_tests_properties(voice-pending-answer PROPERTIES TIMEOUT 20)
        add_test(NAME voice-file-replay COMMAND "${Python3_EXECUTABLE}" -IB
            "${CMAKE_CURRENT_SOURCE_DIR}/tests/file-replay.py" "$<TARGET_FILE:voice-file-check>")
        add_test(NAME voice-file-silence COMMAND "${Python3_EXECUTABLE}" -IB
            "${CMAKE_CURRENT_SOURCE_DIR}/tests/file-replay.py" "$<TARGET_FILE:voice-file-check>" --silence)
        add_test(NAME voice-file-two-turns COMMAND "${Python3_EXECUTABLE}" -IB
            "${CMAKE_CURRENT_SOURCE_DIR}/tests/file-replay.py" "$<TARGET_FILE:voice-file-check>" --twice)
        add_test(NAME voice-file-paced COMMAND "${Python3_EXECUTABLE}" -IB
            "${CMAKE_CURRENT_SOURCE_DIR}/tests/file-replay.py" "$<TARGET_FILE:voice-file-check>" --paced)
        set_tests_properties(voice-file-replay voice-file-silence voice-file-two-turns voice-file-paced
            PROPERTIES TIMEOUT 20)
    endif()
endif()
