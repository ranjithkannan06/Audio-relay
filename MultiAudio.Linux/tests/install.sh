#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/../.."
if ((EUID == 0)); then echo 'Run the installer test as an unprivileged user.' >&2; exit 1; fi
tmp=$(mktemp -d)
trap 'rm -rf -- "$tmp"' EXIT
export HOME="$tmp/home (test) 100%"
export XDG_DATA_HOME="$tmp/desktop files"
src=$tmp/staged
mkdir "$src"
cp dist/linux/{MultiAudio,multiaudio.svg,multiaudio.desktop,install.sh,uninstall.sh} "$src/"
app="$HOME/.local/bin/MultiAudio"
launcher="$XDG_DATA_HOME/applications/multiaudio.desktop"
icon="$XDG_DATA_HOME/icons/hicolor/scalable/apps/multiaudio.svg"

expect_failure() {
    if "$@"; then echo "Unexpected success: $*" >&2; exit 1; fi
}
expect_failure bash "$src/install.sh" --system
expect_failure bash "$src/install.sh" --unknown
XDG_DATA_HOME=relative expect_failure bash "$src/install.sh"
bash "$src/install.sh"
bash "$src/install.sh"
compare() { python3 -c 'import filecmp,sys; sys.exit(not filecmp.cmp(*sys.argv[1:], shallow=False))' "$@"; }
compare "$app" "$src/MultiAudio"
compare "$icon" "$src/multiaudio.svg"
grep -Fx "Exec=\"${app//%/%%}\"" "$launcher"
touch "$HOME/.local/bin/unrelated"
printf '#!/bin/sh\nexit 42\n' > "$src/MultiAudio"
echo changed > "$src/multiaudio.svg"
expect_failure bash "$src/install.sh"
compare "$app" dist/linux/MultiAudio
compare "$icon" dist/linux/multiaudio.svg
rm "$src/multiaudio.desktop"
expect_failure bash "$src/install.sh"
bash "$src/uninstall.sh"
bash "$src/uninstall.sh"
[[ ! -e $app && ! -e $launcher && ! -e $icon && -f $HOME/.local/bin/unrelated ]]
ln -s "$HOME/.local/bin/unrelated" "$app"
expect_failure bash "$src/uninstall.sh"
[[ -L $app ]]
echo 'User installation and rollback passed'
