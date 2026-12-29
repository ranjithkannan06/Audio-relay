#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

echo "=== Installing MultiAudio for Linux ==="
if [ ! -f "$SCRIPT_DIR/MultiAudio" ]; then
    echo "Error: MultiAudio binary not found in $SCRIPT_DIR"
    exit 1
fi

# Check runtime libraries cleanly
if command -v ldd >/dev/null 2>&1 && ldd "$SCRIPT_DIR/MultiAudio" | grep -q "not found"; then
    echo "Missing shared libraries detected:"
    ldd "$SCRIPT_DIR/MultiAudio" | grep "not found"
    if command -v apt-get >/dev/null 2>&1; then
        echo "Installing runtime dependencies via apt..."
        sudo apt-get update && sudo apt-get install -y libqt5widgets5 libqt5network5 libpulse0
    else
        echo "Please install Qt5 Widgets and libpulse runtime packages for your distro."
        exit 1
    fi
fi

sudo install -Dm755 "$SCRIPT_DIR/MultiAudio" /usr/local/bin/MultiAudio
sudo install -Dm644 "$SCRIPT_DIR/multiaudio.svg" /usr/share/icons/hicolor/scalable/apps/multiaudio.svg
sudo install -Dm644 "$SCRIPT_DIR/multiaudio.desktop" /usr/share/applications/multiaudio.desktop

if command -v update-desktop-database >/dev/null 2>&1; then
    sudo update-desktop-database /usr/share/applications >/dev/null 2>&1 || true
fi

echo "Installed /usr/local/bin/MultiAudio successfully."
echo "Run 'MultiAudio' from your application menu or terminal."
