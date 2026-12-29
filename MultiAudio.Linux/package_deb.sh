#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
arch="$(dpkg --print-architecture)"
root="$(mktemp -d)"
trap 'rm -rf -- "$root"' EXIT
chmod 755 "$root"
install -Dm755 dist/linux/MultiAudio "$root/usr/bin/MultiAudio"
install -Dm644 MultiAudio.Linux/resources/multiaudio.svg "$root/usr/share/icons/hicolor/scalable/apps/multiaudio.svg"
mkdir -p "$root/DEBIAN" "$root/usr/share/applications"
sed 's|/usr/local/bin/MultiAudio|/usr/bin/MultiAudio|' MultiAudio.Linux/resources/multiaudio.desktop > "$root/usr/share/applications/multiaudio.desktop"
mkdir "$root/debian"
printf 'Source: multiaudio\nSection: sound\nPriority: optional\n\nPackage: multiaudio\nArchitecture: any\nDescription: Bluetooth mixer\n' > "$root/debian/control"
deps="$(cd "$root" && dpkg-shlibdeps -O -S. ./usr/bin/MultiAudio | sed 's/^shlibs:Depends=//')"
test -n "$deps"
cat > "$root/DEBIAN/control" <<EOF
Package: multiaudio
Version: 1.0.0-1
Architecture: $arch
Maintainer: MultiAudio contributors
Section: sound
Priority: optional
Depends: $deps
Description: Local Bluetooth mixer for PulseAudio and PipeWire-Pulse
EOF
rm "$root/debian/control"
rmdir "$root/debian"
dpkg-deb --root-owner-group --build "$root" "dist/multiaudio-$arch.deb"
