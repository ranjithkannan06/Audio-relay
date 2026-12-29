#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
qt="$(brew --prefix qt)"
cmake -S MultiAudio.Mac -B MultiAudio.Mac/build -DCMAKE_PREFIX_PATH="$qt" -DCMAKE_BUILD_TYPE=Release
cmake --build MultiAudio.Mac/build --parallel
mkdir -p dist/macos
app=MultiAudio.Mac/build/MultiAudio.app
"$qt/bin/macdeployqt" "$app" -always-overwrite
codesign --force --deep --sign - "$app"
ditto -c -k --keepParent "$app" dist/macos/MultiAudio.zip
