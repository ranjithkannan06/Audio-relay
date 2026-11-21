cmake_minimum_required(VERSION 3.20)
project(CppAudioRelay CXX)

set(CMAKE_CXX_STANDARD 20)
set(CMAKE_CXX_STANDARD_REQUIRED ON)

if(MSVC)
    add_compile_options(/O2 /W3 /utf-8 /EHsc)
else()
    add_compile_options(-O3 -Wall -Wextra -static-libgcc -static-libstdc++)
endif()

include_directories(include)

# Server executable
add_executable(relay_server
    src/AudioCapture.cpp
    src/AudioPlayer.cpp
    src/UdpRelay.cpp
    src/NetworkServer.cpp
    src/ConsoleUI.cpp
    src/main.cpp
)

target_link_libraries(relay_server PRIVATE
    ole32
    avrt
    uuid
    ws2_32
    propsys
)

# Client / Receiver executable
add_executable(relay_receiver
    src/AudioPlayer.cpp
    src/UdpRelay.cpp
    src/client_main.cpp
)

target_link_libraries(relay_receiver PRIVATE
    ole32
    avrt
    uuid
    ws2_32
    propsys
)
