#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
mode=user
deps=plan
for arg in "$@"; do
    case "$arg" in
        --install-deps) deps=install ;;
        --system) mode=system ;;
        --plan) mode=plan ;;
        --help) echo "Usage: bash MultiAudio.Linux/setup.sh [--plan] [--install-deps] [--system]"; exit ;;
        *) echo "Unknown option: $arg" >&2; exit 2 ;;
    esac
done
if [[ "$mode" == plan ]]; then exec bash MultiAudio.Linux/dependencies.sh; fi
if (( EUID == 0 )); then
    echo "Run setup as your regular user. Use --system to install with sudo." >&2
    exit 1
fi
if [[ "$mode" == system ]]; then command -v sudo >/dev/null || { echo "System installation requires sudo." >&2; exit 1; }; fi
if [[ "$deps" == install ]]; then
    bash MultiAudio.Linux/dependencies.sh --install
else
    bash MultiAudio.Linux/dependencies.sh
fi
for tool in cmake ctest make c++ pkg-config; do
    command -v "$tool" >/dev/null || { echo "Missing $tool. Retry with --install-deps." >&2; exit 1; }
done
pkg-config --print-errors --exists 'Qt5Widgets >= 5.12' 'Qt5Network >= 5.12' libpulse || {
    echo "Missing development libraries. Retry with --install-deps." >&2
    exit 1
}
bash MultiAudio.Linux/build_linux.sh
if [[ "$mode" == system ]]; then
    sudo bash dist/linux/install.sh --system
else
    bash dist/linux/install.sh
fi
