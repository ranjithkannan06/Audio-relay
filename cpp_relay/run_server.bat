@echo off
chcp 65001 >nul
title SyncSpeaker C++ Low-Latency Audio Relay Server
cd /d "%~dp0"

echo ==============================================================
echo    SyncSpeaker C++ Low-Latency Audio Relay Server
echo ==============================================================
echo.

if not exist "relay_server.exe" (
    echo [Info] relay_server.exe not found. Building now...
    call build.bat
    if errorlevel 1 goto error
)

echo Starting relay_server.exe...
echo.
relay_server.exe
goto end

:error
echo [Error] Server execution failed.
pause

:end
