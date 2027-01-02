#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
BUILD_DIR="$SCRIPT_DIR/build"
# Qt's generated Makefile leaves parentheses in the autorcc command unquoted.
if [[ "$BUILD_DIR" == *[\(\)]* ]]; then
    BUILD_DIR="$(mktemp -d /tmp/multiaudio-build.XXXXXXXX)"
    trap 'rm -rf -- "$BUILD_DIR"' EXIT
fi
DIST_DIR="$REPO_ROOT/dist/linux"

echo "=== Building MultiAudio for Linux ==="
mkdir -p "$BUILD_DIR" "$DIST_DIR"

cmake -S "$SCRIPT_DIR" -B "$BUILD_DIR" -DCMAKE_BUILD_TYPE=Release
jobs="${CMAKE_BUILD_PARALLEL_LEVEL:-$(nproc)}"
if [[ -z "${CMAKE_BUILD_PARALLEL_LEVEL:-}" ]] && (( jobs > 4 )); then jobs=4; fi
cmake --build "$BUILD_DIR" --parallel "$jobs"

echo ""
echo "=== Running MultiAudio Linux Unit Tests ==="
(cd "$BUILD_DIR" && ctest --output-on-failure)

echo ""
echo "=== Packaging Linux Output ==="
cp "$BUILD_DIR/MultiAudio" "$DIST_DIR/MultiAudio"
cp "$BUILD_DIR/multiaudio_linux_tests" "$DIST_DIR/multiaudio_linux_tests"
cp "$SCRIPT_DIR/resources/multiaudio.svg" "$DIST_DIR/multiaudio.svg"
cp "$SCRIPT_DIR/resources/multiaudio.desktop" "$DIST_DIR/multiaudio.desktop"
cp "$SCRIPT_DIR/resources/install.sh" "$DIST_DIR/install.sh"
cp "$SCRIPT_DIR/resources/uninstall.sh" "$DIST_DIR/uninstall.sh"
chmod +x "$DIST_DIR/uninstall.sh"
chmod +x "$DIST_DIR/MultiAudio" "$DIST_DIR/multiaudio_linux_tests" "$DIST_DIR/install.sh"

echo "Linux build staged at: $DIST_DIR"
ls -lh "$DIST_DIR"
