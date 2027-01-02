cmake_minimum_required(VERSION 3.16)
project(MultiAudioLinux VERSION 1.0.0 LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_AUTOMOC ON)
set(CMAKE_AUTORCC ON)

find_package(Qt5 5.12 COMPONENTS Widgets Network REQUIRED)
find_package(Threads REQUIRED)
find_package(PkgConfig REQUIRED)
pkg_check_modules(PULSE REQUIRED IMPORTED_TARGET libpulse)

add_library(multiaudio_linux_core STATIC
    src/core/AudioFiltering.cpp
    src/core/SettingsStorage.cpp
    src/core/PulseAudioEngine.cpp
)

target_include_directories(multiaudio_linux_core PUBLIC
    ${CMAKE_CURRENT_SOURCE_DIR}/include
)

target_link_libraries(multiaudio_linux_core PUBLIC
    PkgConfig::PULSE
    Threads::Threads
    Qt5::Core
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
add_test(NAME LinuxCliVersion COMMAND MultiAudio --version)
set_tests_properties(LinuxCliVersion PROPERTIES PASS_REGULAR_EXPRESSION "MultiAudio Linux 1.0.0")
add_test(NAME LinuxNoAudioServer COMMAND MultiAudio --headless)
add_test(NAME LinuxNoDesktop COMMAND MultiAudio)
set_tests_properties(LinuxNoAudioServer LinuxNoDesktop PROPERTIES WILL_FAIL TRUE)
set_tests_properties(MultiAudioLinuxTests LinuxCliVersion LinuxNoAudioServer LinuxNoDesktop
    PROPERTIES TIMEOUT 20 ENVIRONMENT
    "DISPLAY=;WAYLAND_DISPLAY=;QT_QPA_PLATFORM=;PULSE_SERVER=unix:${CMAKE_CURRENT_BINARY_DIR}/absent.sock")

add_executable(mixer_server_tests tests/mixer_server_tests.cpp ../Dashboard/mixer.qrc)
target_link_libraries(mixer_server_tests PRIVATE Qt5::Widgets Qt5::Network)
add_test(NAME MixerServerTests COMMAND mixer_server_tests)
set_tests_properties(MixerServerTests PROPERTIES TIMEOUT 10)
