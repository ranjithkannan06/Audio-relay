# PowerShell build script for SyncSpeaker C++ Low-Latency Audio Relay
$ErrorActionPreference = "Stop"

Write-Host "==============================================================" -ForegroundColor Cyan
Write-Host "  Building SyncSpeaker C++ Ultra-Low Latency Audio Relay" -ForegroundColor Cyan
Write-Host "==============================================================" -ForegroundColor Cyan

# Locate g++ compiler
$gpp = Get-Command g++ -ErrorAction SilentlyContinue
if (-not $gpp) {
    if (Test-Path "C:\msys64\ucrt64\bin\g++.exe") {
        $env:PATH = "C:\msys64\ucrt64\bin;" + $env:PATH
        $gpp = "C:\msys64\ucrt64\bin\g++.exe"
    } elseif (Test-Path "C:\msys64\mingw64\bin\g++.exe") {
        $env:PATH = "C:\msys64\mingw64\bin;" + $env:PATH
        $gpp = "C:\msys64\mingw64\bin\g++.exe"
    } else {
        Write-Error "g++ compiler not found in PATH or standard MSYS2 directories."
    }
} else {
    $gpp = $gpp.Source
}

Write-Host "`nUsing C++ Compiler: $gpp" -ForegroundColor Green

Write-Host "`n[1/2] Compiling relay_server.exe (Optimized -O3)..." -ForegroundColor Yellow
& $gpp -std=c++20 -O3 -I include `
    src/AudioCapture.cpp `
    src/AudioPlayer.cpp `
    src/UdpRelay.cpp `
    src/NetworkServer.cpp `
    src/ConsoleUI.cpp `
    src/main.cpp `
    -o relay_server.exe `
    -static `
    -lole32 -lavrt -luuid -lws2_32 -lpropsys

Write-Host "[✓] relay_server.exe built successfully!" -ForegroundColor Green

Write-Host "`n[2/2] Compiling relay_receiver.exe (Optimized -O3)..." -ForegroundColor Yellow
& $gpp -std=c++20 -O3 -I include `
    src/AudioPlayer.cpp `
    src/UdpRelay.cpp `
    src/client_main.cpp `
    -o relay_receiver.exe `
    -static `
    -lole32 -lavrt -luuid -lws2_32 -lpropsys

Write-Host "[✓] relay_receiver.exe built successfully!" -ForegroundColor Green

Write-Host "`n==============================================================" -ForegroundColor Cyan
Write-Host "  Build Complete!" -ForegroundColor Cyan
Write-Host "  Run Server   : .\relay_server.exe" -ForegroundColor White
Write-Host "  Run Receiver : .\relay_receiver.exe <server-ip>" -ForegroundColor White
Write-Host "==============================================================" -ForegroundColor Cyan
