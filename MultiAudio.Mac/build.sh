#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
if [[ "${STABLE_RELEASE:-0}" == 1 ]]; then
    : "${MAC_SIGN_IDENTITY:?Set the Developer ID Application identity}"
    : "${NOTARY_PROFILE:?Set the Apple notarytool keychain profile}"
fi
notarize() {
    local response
    response="$(xcrun notarytool submit "$1" --keychain-profile "$NOTARY_PROFILE" --wait --output-format json)"
    if [[ "$(plutil -extract status raw -o - - <<< "$response")" != Accepted ]]; then
        echo "$response" >&2
        exit 1
    fi
    xcrun stapler staple "$2"
    xcrun stapler validate "$2"
}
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
    notarize dist/macos/MultiAudio.zip "$app"
    spctl --assess --type execute "$app"
    ditto -c -k --keepParent "$app" dist/macos/MultiAudio.zip
fi

stage="$(mktemp -d)"
trap 'rm -rf -- "$stage"' EXIT
ditto "$app" "$stage/MultiAudio.app"
ln -s /Applications "$stage/Applications"
hdiutil create -ov -format UDZO -volname MultiAudio -srcfolder "$stage" dist/macos/MultiAudio.dmg
dmg=dist/macos/MultiAudio.dmg
if [[ -n "${MAC_SIGN_IDENTITY:-}" ]]; then
    codesign --force --timestamp --sign "$MAC_SIGN_IDENTITY" "$dmg"
    if [[ -n "${NOTARY_PROFILE:-}" ]]; then
        notarize "$dmg" "$dmg"
        spctl --assess --type open --context context:primary-signature "$dmg"
    fi
    codesign --verify --strict "$dmg"
fi
hdiutil verify "$dmg"
mount="$(mktemp -d)"
hdiutil attach -readonly -nobrowse -mountpoint "$mount" "$dmg"
trap 'hdiutil detach "$mount" && rmdir "$mount"; rm -rf -- "$stage"' EXIT
test "$(readlink "$mount/Applications")" = /Applications
codesign --verify --deep --strict "$mount/MultiAudio.app"
"$mount/MultiAudio.app/Contents/MacOS/MultiAudio" --self-test
