cmake_minimum_required(VERSION 3.16)
project(MultiAudioLinux VERSION 1.0.0 LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_AUTOMOC ON)
set(CMAKE_AUTORCC ON)

find_package(Qt5 COMPONENTS Widgets Network REQUIRED)
find_package(PkgConfig REQUIRED)
pkg_check_modules(PULSE REQUIRED libpulse)

add_library(multiaudio_linux_core STATIC
    src/core/AudioFiltering.cpp
    src/core/SettingsStorage.cpp
    src/core/PulseAudioEngine.cpp
)

target_include_directories(multiaudio_linux_core PUBLIC
    ${CMAKE_CURRENT_SOURCE_DIR}/include
    ${PULSE_INCLUDE_DIRS}
)

target_link_libraries(multiaudio_linux_core PUBLIC
    ${PULSE_LIBRARIES}
    pthread
)

target_compile_options(multiaudio_linux_core PRIVATE
    -Wall -Wextra -Wpedantic
)

add_executable(MultiAudio
    ../Dashboard/mixer.qrc
    src/main.cpp
    src/ui/MainWindow.cpp
    include/ui/MainWindow.hpp
)

target_link_libraries(MultiAudio PRIVATE
    multiaudio_linux_core
    Qt5::Widgets Qt5::Network
)

target_compile_options(MultiAudio PRIVATE
    -Wall -Wextra -Wpedantic
)

enable_testing()

add_executable(multiaudio_linux_tests
    tests/main_tests.cpp
)

target_link_libraries(multiaudio_linux_tests PRIVATE
    multiaudio_linux_core
)

target_compile_options(multiaudio_linux_tests PRIVATE
    -Wall -Wextra -Wpedantic
)

add_test(NAME MultiAudioLinuxTests COMMAND multiaudio_linux_tests)

add_executable(mixer_server_tests tests/mixer_server_tests.cpp ../Dashboard/mixer.qrc)
target_link_libraries(mixer_server_tests PRIVATE Qt5::Widgets Qt5::Network)
add_test(NAME MixerServerTests COMMAND mixer_server_tests)
set_tests_properties(MixerServerTests PROPERTIES TIMEOUT 10)
