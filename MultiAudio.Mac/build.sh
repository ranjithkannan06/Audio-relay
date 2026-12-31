#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
qt="${QT_ROOT_DIR:-$(brew --prefix qtbase)}"
cmake -S MultiAudio.Mac -B MultiAudio.Mac/build -DCMAKE_PREFIX_PATH="$qt" -DCMAKE_BUILD_TYPE=Release "-DCMAKE_OSX_ARCHITECTURES=${CMAKE_OSX_ARCHITECTURES:-$(uname -m)}"
cmake --build MultiAudio.Mac/build --parallel
mkdir -p dist/macos
app=MultiAudio.Mac/build/MultiAudio.app
if [[ -n "${MAC_SIGN_IDENTITY:-}" ]]; then
    macdeployqt "$app" -always-overwrite -sign-for-notarization="$MAC_SIGN_IDENTITY"
else
    macdeployqt "$app" -always-overwrite
    codesign --force --deep --sign - "$app"
fi
codesign --verify --deep --strict "$app"
if [[ "${CMAKE_OSX_ARCHITECTURES:-}" == "arm64;x86_64" ]]; then
    binary="$app/Contents/MacOS/MultiAudio"
    lipo "$binary" -archs
    lipo "$binary" -verify_arch arm64 x86_64
fi
"$app/Contents/MacOS/MultiAudio" --self-test
ditto -c -k --keepParent "$app" dist/macos/MultiAudio.zip

if [[ -n "${NOTARY_PROFILE:-}" ]]; then
    : "${MAC_SIGN_IDENTITY:?A Developer ID identity is required for notarization}"
    xcrun notarytool submit dist/macos/MultiAudio.zip --keychain-profile "$NOTARY_PROFILE" --wait
    xcrun stapler staple "$app"
    xcrun stapler validate "$app"
    ditto -c -k --keepParent "$app" dist/macos/MultiAudio.zip
fi

stage="$(mktemp -d)"
trap 'rm -rf -- "$stage"' EXIT
ditto "$app" "$stage/MultiAudio.app"
ln -s /Applications "$stage/Applications"
hdiutil create -ov -format UDZO -volname MultiAudio -srcfolder "$stage" dist/macos/MultiAudio.dmg
hdiutil verify dist/macos/MultiAudio.dmg
