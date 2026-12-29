#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
qt="$(brew --prefix qt)"
cmake -S MultiAudio.Mac -B MultiAudio.Mac/build -DCMAKE_PREFIX_PATH="$qt" -DCMAKE_BUILD_TYPE=Release
cmake --build MultiAudio.Mac/build --parallel
mkdir -p dist/macos
app=MultiAudio.Mac/build/MultiAudio.app
if [[ -n "${MAC_SIGN_IDENTITY:-}" ]]; then
    "$qt/bin/macdeployqt" "$app" -always-overwrite -sign-for-notarization="$MAC_SIGN_IDENTITY"
else
    "$qt/bin/macdeployqt" "$app" -always-overwrite
    codesign --force --deep --sign - "$app"
fi
codesign --verify --deep --strict "$app"
"$app/Contents/MacOS/MultiAudio" --self-test
ditto -c -k --keepParent "$app" dist/macos/MultiAudio.zip

if [[ -n "${NOTARY_PROFILE:-}" ]]; then
    : "${MAC_SIGN_IDENTITY:?A Developer ID identity is required for notarization}"
    xcrun notarytool submit dist/macos/MultiAudio.zip --keychain-profile "$NOTARY_PROFILE" --wait
    xcrun stapler staple "$app"
    xcrun stapler validate "$app"
    ditto -c -k --keepParent "$app" dist/macos/MultiAudio.zip
fi
