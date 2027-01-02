#!/usr/bin/env bash
# Exercise the installed application without contacting the desktop audio session.
set -euo pipefail
export HOME
HOME=$(mktemp -d)
export XDG_RUNTIME_DIR="$HOME/run" XDG_CONFIG_HOME="$HOME/config" XDG_STATE_HOME="$HOME/state"
mkdir -m700 "$XDG_RUNTIME_DIR"
unset PULSE_COOKIE PULSE_SINK PULSE_SOURCE PIPEWIRE_REMOTE PIPEWIRE_RUNTIME_DIR
export PULSE_SERVER="unix:$XDG_RUNTIME_DIR/pulse/native"
pids=()
cleanup() {
    local pid
    for pid in "${pids[@]}"; do kill "$pid" 2>/dev/null || :; done
    wait
    rm -rf -- "$HOME"
}
trap cleanup EXIT
case "${1:-}" in
    pipewire)
        pipewire & pids+=("$!")
        wireplumber & pids+=("$!")
        pipewire-pulse & pids+=("$!") ;;
    pulseaudio)
        pulseaudio --daemonize=no --exit-idle-time=-1 & pids+=("$!") ;;
    *) exit 2 ;;
esac
until_ready() {
    for ((i=0;i<50;i++)); do
        if "$@"; then return 0; fi
        sleep .2
    done
    return 1
}
is_default() { [[ $(pactl get-default-sink) == "$1" ]]; }
until_ready pactl info
pactl load-module module-null-sink sink_name=original
until_ready pactl set-default-sink original
until_ready is_default original
MultiAudio --install-driver
until_ready is_default multiaudio_virtual
MultiAudio --check-driver
MultiAudio --restore-default
until_ready is_default original
