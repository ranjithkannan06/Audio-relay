#!/usr/bin/env bash
set -euo pipefail
umask 022
src=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
fail() { printf 'MultiAudio: %s\n' "$*" >&2; exit 1; }

remove=0
system=0
for arg in "$@"; do
    case "$arg" in
        --system) system=1 ;;
        --uninstall) remove=1 ;;
        *) fail 'Usage: install.sh [--system] [--uninstall]' ;;
    esac
done

if ((system)); then
    ((EUID == 0)) || fail 'System installation requires root. Omit --system for a user installation.'
    bin=/usr/local/bin
    data=/usr/local/share
else
    ((EUID != 0)) || fail 'Run as your desktop user, or specify --system for all users.'
    [[ ${HOME:-} == /* ]] || fail 'HOME must be an absolute path.'
    bin=$HOME/.local/bin
    data=${XDG_DATA_HOME:-$HOME/.local/share}
    [[ $data == /* ]] || fail 'XDG_DATA_HOME must be an absolute path.'
fi

targets=("$bin/MultiAudio" "$data/icons/hicolor/scalable/apps/multiaudio.svg" "$data/applications/multiaudio.desktop")
for target in "${targets[@]}"; do
    [[ ! -L $target && ( ! -e $target || -f $target ) ]] || fail "Unexpected file type at $target"
done
if ((remove)); then
    rm -f -- "${targets[@]}"
    echo 'MultiAudio removed. User settings were preserved.'
    exit 0
fi

for name in MultiAudio multiaudio.svg multiaudio.desktop; do
    [[ -s $src/$name ]] || fail "Missing $name in $src. Run build_linux.sh first."
done

# Stage and back up each file on its own filesystem. Restore the previous
# installation if a replacement or the installed executable check fails.
stages=()
changed=0
finish() {
    local status=$? i dir
    trap - EXIT HUP INT TERM
    set +e
    for i in "${!stages[@]}"; do
        dir=${stages[i]}
        if ((status && i < changed)); then
            if [[ -f $dir/old ]]; then
                if ! mv -fT -- "$dir/old" "${targets[i]}"; then
                    printf 'Recover the previous file from %s/old\n' "$dir" >&2
                    continue
                fi
            else
                rm -f -- "${targets[i]}"
            fi
        fi
        rm -f -- "$dir/new" "$dir/old"
        rmdir -- "$dir"
    done
    exit "$status"
}
trap finish EXIT
trap 'exit 1' HUP INT TERM
for target in "${targets[@]}"; do
    parent=${target%/*}
    mkdir -p -- "$parent"
    stage=$(mktemp -d "$parent/.multiaudio.XXXXXXXX")
    stages+=("$stage")
    if [[ -f $target ]]; then cp -p -- "$target" "$stage/old"; fi
done
install -m755 "$src/MultiAudio" "${stages[0]}/new"
install -m644 "$src/multiaudio.svg" "${stages[1]}/new"
# Desktop Exec quoting is processed after desktop string escapes.
exe=${targets[0]}
[[ $exe != *[[:cntrl:]]* ]] || fail 'Control characters in the launcher path are unsupported.'
escaped=$(printf '%s' "$exe" | sed 's/[\\"$`]/\\&/g; s/\\/\\\\/g; s/%/%%/g')
while IFS= read -r line || [[ -n $line ]]; do
    if [[ $line == Exec=* ]]; then printf 'Exec="%s"\n' "$escaped"
    else printf '%s\n' "$line"; fi
done < "$src/multiaudio.desktop" > "${stages[2]}/new"
grep -q '^Exec=' "${stages[2]}/new" || fail 'Invalid desktop entry.'

for i in "${!targets[@]}"; do
    changed=$((i+1))
    mv -fT -- "${stages[i]}/new" "${targets[i]}"
done
"$exe" --version || fail 'Cannot run MultiAudio. Check CPU architecture, Qt5, libpulse and execute permissions.'
printf 'Installed %s\n' "$exe"
