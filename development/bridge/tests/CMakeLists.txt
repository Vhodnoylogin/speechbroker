# The console host for checks: the same core, but without the game.
#
# The target is deliberately NOT linked against CommonLibSSE. That is the guard
# of the rule "the core knows nothing about the game": let an include of
# <SKSE/...> or <RE/...> appear again in src/core or src/bus and the host stops
# building. Breaking the rule silently becomes impossible.
add_executable(speechbroker-host host.cpp)

target_link_libraries(speechbroker-host PRIVATE speechbroker-core)

target_compile_definitions(speechbroker-host PRIVATE
    SPEECHBROKER_TEST_DIR="${CMAKE_CURRENT_SOURCE_DIR}"
)

if(MSVC)
    target_compile_options(speechbroker-host PRIVATE
        /MP /W4 /WX /permissive- /Zc:preprocessor /EHsc /utf-8
        /wd4068 /wd4189 /wd4200 /wd4201 /wd4324
    )
endif()

if(BUILD_TESTING)
    add_executable(speechbroker-vocabulary-negation ../src/test/vocabulary-negation.cpp)
    target_link_libraries(speechbroker-vocabulary-negation PRIVATE speechbroker-core)
    if(MSVC)
        target_compile_options(speechbroker-vocabulary-negation PRIVATE
            /W4 /WX /permissive- /Zc:preprocessor /EHsc /utf-8)
    endif()
    add_test(NAME vocabulary-negation COMMAND speechbroker-vocabulary-negation)

    add_executable(speechbroker-adapter-lifecycle
        ../src/test/adapter-lifecycle.cpp ../src/wire/AdapterHost.cpp)
    target_link_libraries(speechbroker-adapter-lifecycle PRIVATE speechbroker-core)
    if(MSVC)
        target_compile_options(speechbroker-adapter-lifecycle PRIVATE
            /W4 /WX /permissive- /Zc:preprocessor /EHsc /utf-8)
    endif()
    # Config::Load merges new keys back to disk. Keep the input in the build tree.
    file(GENERATE OUTPUT "${CMAKE_CURRENT_BINARY_DIR}/adapter-no-listen.json"
        CONTENT [=[{"adapters":{"listen":false}}]=])
    foreach(case IN ITEMS listen disabled registration speech answers reentrant unregister-waits roundtrip)
        add_test(NAME adapter-${case} COMMAND speechbroker-adapter-lifecycle ${case})
        set_tests_properties(adapter-${case} PROPERTIES TIMEOUT 10)
    endforeach()

    add_executable(speechbroker-market-lifecycle ../src/test/market-lifecycle.cpp)
    target_link_libraries(speechbroker-market-lifecycle PRIVATE speechbroker-core)
    if(MSVC)
        target_compile_options(speechbroker-market-lifecycle PRIVATE
            /W4 /WX /permissive- /Zc:preprocessor /EHsc /utf-8)
    endif()
    foreach(case IN ITEMS registration snapshot unregister-peer replace-peer
            clear self-unregister exception unregister-waits unregister-pending)
        add_test(NAME market-${case} COMMAND speechbroker-market-lifecycle ${case})
        set_tests_properties(market-${case} PROPERTIES TIMEOUT 10)
    endforeach()
endif()
