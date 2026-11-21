@echo off
setlocal enabledelayedexpansion

echo ==============================================================
echo   Building SyncSpeaker C++ Ultra-Low Latency Audio Relay
echo ==============================================================

:: Check for g++ (MinGW-w64 / MSYS2 ucrt64)
where g++ >nul 2>nul
if %ERRORLEVEL% NEQ 0 (
    if exist "C:\msys64\ucrt64\bin\g++.exe" (
        set "PATH=C:\msys64\ucrt64\bin;!PATH!"
        echo [Found] Using C:\msys64\ucrt64\bin\g++.exe
    ) else if exist "C:\msys64\mingw64\bin\g++.exe" (
        set "PATH=C:\msys64\mingw64\bin;!PATH!"
        echo [Found] Using C:\msys64\mingw64\bin\g++.exe
    ) else (
        echo [Error] g++ compiler not found. Please install MinGW-w64 or MSYS2.
        pause
        exit /b 1
    )
)

echo.
echo [1/2] Compiling relay_server.exe (Optimized -O3)...
g++ -std=c++20 -O3 -I include ^
    src/AudioCapture.cpp ^
    src/AudioPlayer.cpp ^
    src/UdpRelay.cpp ^
    src/NetworkServer.cpp ^
    src/ConsoleUI.cpp ^
    src/main.cpp ^
    -o relay_server.exe ^
    -static ^
    -lole32 -lavrt -luuid -lws2_32 -lpropsys

if %ERRORLEVEL% NEQ 0 (
    echo [Error] Failed to compile relay_server.exe
    pause
    exit /b 1
)
echo [✓] relay_server.exe built successfully!

echo.
echo [2/2] Compiling relay_receiver.exe (Optimized -O3)...
g++ -std=c++20 -O3 -I include ^
    src/AudioPlayer.cpp ^
    src/UdpRelay.cpp ^
    src/client_main.cpp ^
    -o relay_receiver.exe ^
    -static ^
    -lole32 -lavrt -luuid -lws2_32 -lpropsys

if %ERRORLEVEL% NEQ 0 (
    echo [Error] Failed to compile relay_receiver.exe
    pause
    exit /b 1
)
echo [✓] relay_receiver.exe built successfully!

echo.
echo ==============================================================
echo   Build Complete!
echo   Run Server:   relay_server.exe
echo   Run Receiver: relay_receiver.exe ^<server-ip^>
echo ==============================================================
