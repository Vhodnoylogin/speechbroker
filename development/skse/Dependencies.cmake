# Common to the three independent SKSE builds. No game SDK in the child.
include(FetchContent)
set(SPEECHBROKER_COMMONLIB_DIR "$ENV{SPEECHBROKER_COMMONLIB_DIR}" CACHE PATH "CommonLibSSE-NG 9.1.0 checkout with OpenVR")
set(SPEECHBROKER_COMMONLIB_LIBRARY "" CACHE FILEPATH "Optional matching Release CommonLibSSE.lib")
set(BUILD_TESTS OFF CACHE BOOL "" FORCE)
# A local SDK may already export the header-only target. An explicit
# FETCHCONTENT_SOURCE_DIR_NLOHMANN_JSON still takes precedence.
FetchContent_Declare(nlohmann_json
    GIT_REPOSITORY https://github.com/nlohmann/json.git
    GIT_TAG v3.11.3
    GIT_SHALLOW TRUE
    FIND_PACKAGE_ARGS 3.11.3 CONFIG)
FetchContent_MakeAvailable(nlohmann_json)
if(NOT TARGET nlohmann_json::nlohmann_json)
    message(FATAL_ERROR "Provide nlohmann_json 3.11.3 or later in CMAKE_PREFIX_PATH or set FETCHCONTENT_SOURCE_DIR_NLOHMANN_JSON")
endif()

if(SPEECHBROKER_COMMONLIB_DIR)
    set(sdk "${SPEECHBROKER_COMMONLIB_DIR}")
    if(NOT EXISTS "${sdk}/extern/openvr/headers/openvr.h" OR
       NOT EXISTS "${sdk}/include/SKSE/Interfaces.h" OR
       NOT EXISTS "${sdk}/CMakeLists.txt")
        message(FATAL_ERROR "A complete CommonLibSSE-NG checkout with OpenVR is required")
    endif()
    find_package(spdlog CONFIG REQUIRED)
    find_package(directxtk CONFIG REQUIRED)
    find_path(RAPIDCSV_INCLUDE_DIRS "rapidcsv.h" REQUIRED)
    if(SPEECHBROKER_COMMONLIB_LIBRARY)
        if(NOT EXISTS "${SPEECHBROKER_COMMONLIB_LIBRARY}")
            message(FATAL_ERROR "Missing prebuilt CommonLibSSE.lib")
        endif()
        add_library(CommonLibSSE::CommonLibSSE STATIC IMPORTED)
        set_target_properties(CommonLibSSE::CommonLibSSE PROPERTIES
            IMPORTED_LOCATION_RELEASE "${SPEECHBROKER_COMMONLIB_LIBRARY}"
            IMPORTED_CONFIGURATIONS Release)
        target_include_directories(CommonLibSSE::CommonLibSSE INTERFACE
            "${sdk}/include" "${sdk}/extern/openvr/headers" "${RAPIDCSV_INCLUDE_DIRS}")
        target_compile_definitions(CommonLibSSE::CommonLibSSE INTERFACE
            ENABLE_SKYRIM_SE=1 ENABLE_SKYRIM_AE=1 ENABLE_SKYRIM_VR=1 HAS_SKYRIM_MULTI_TARGETING=1)
        target_compile_options(CommonLibSSE::CommonLibSSE INTERFACE /Zc:preprocessor)
        target_link_libraries(CommonLibSSE::CommonLibSSE INTERFACE
            spdlog::spdlog Microsoft::DirectXTK advapi32.lib bcrypt.lib D3D11.lib
            d3dcompiler.lib dbghelp.lib DXGI.lib ole32.lib version.lib
            "${sdk}/extern/openvr/lib/win64/openvr_api.lib")
    else()
        set(SKSE_SUPPORT_PATCH_SAFETY OFF CACHE BOOL "" FORCE)
        add_subdirectory("${sdk}" commonlib EXCLUDE_FROM_ALL)
    endif()
    unset(sdk)
else()
    if(SPEECHBROKER_COMMONLIB_LIBRARY)
        message(FATAL_ERROR "Supply SPEECHBROKER_COMMONLIB_DIR for the matching headers")
    endif()
    message(WARNING "Legacy SDK for VR and pre-1.7 Skyrim only. Set SPEECHBROKER_COMMONLIB_DIR for SE 1.7.104.")
    set(FMT_INSTALL OFF CACHE BOOL "" FORCE)
    FetchContent_Declare(
        fmt
        GIT_REPOSITORY https://github.com/fmtlib/fmt.git
        GIT_TAG 11.0.2
        GIT_SHALLOW TRUE
        OVERRIDE_FIND_PACKAGE
    )

    set(SPDLOG_FMT_EXTERNAL ON CACHE BOOL "" FORCE)
    set(SPDLOG_INSTALL OFF CACHE BOOL "" FORCE)
    FetchContent_Declare(
        spdlog
        GIT_REPOSITORY https://github.com/gabime/spdlog.git
        GIT_TAG v1.15.0
        GIT_SHALLOW TRUE
        OVERRIDE_FIND_PACKAGE
    )

    # rapidcsv is wanted by CommonLibSSE-NG itself: it reads the address library out
    # of a CSV, and that is exactly the path by which VR is supported. We take only
    # the header: src/ has no CMakeLists of its own, so the rapidcsv project is not
    # configured.
    FetchContent_Declare(
        rapidcsv
        GIT_REPOSITORY https://github.com/d99kris/rapidcsv.git
        GIT_TAG v8.99
        GIT_SHALLOW TRUE
        SOURCE_SUBDIR src
    )

    FetchContent_MakeAvailable(fmt spdlog rapidcsv)

    set(RAPIDCSV_INCLUDE_DIRS "${rapidcsv_SOURCE_DIR}/src" CACHE PATH "" FORCE)

    FetchContent_Declare(
        CommonLibSSE
        GIT_REPOSITORY https://github.com/CharmedBaryon/CommonLibSSE-NG.git
        GIT_TAG v3.7.0
        GIT_SHALLOW TRUE
    )
    FetchContent_MakeAvailable(CommonLibSSE)
endif()
