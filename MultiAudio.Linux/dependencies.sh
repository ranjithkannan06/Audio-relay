#!/usr/bin/env bash
# Print a native build plan by default. Only package manager calls need root.
set -euo pipefail

build_ready() {
    local tool
    for tool in cmake ctest make c++ pkg-config python3; do
        command -v "$tool" >/dev/null || return 1
    done
    pkg-config --exists 'Qt5Widgets >= 5.12' 'Qt5Network >= 5.12' libpulse
}

dependencies() {
    local release=$1 mode=${2:---plan}
    local id= version= like= key value family pm= candidate
    local -a managers=() packages=() install=() refresh=() elevate=()
    if [[ $# -gt 2 || ( $mode != --plan && $mode != --install ) ]]; then
        echo 'Usage: bash dependencies.sh [--plan|--install]' >&2
        return 2
    fi
    if [[ -r "$release" ]]; then
        # Only read the fields we use. Never evaluate release metadata as shell code.
        while IFS='=' read -r key value || [[ -n "$key" ]]; do
            value=${value//\"/}
            value=${value//\'/}
            case "$key" in
                ID) id=$value ;;
                VERSION_ID) version=$value ;;
                ID_LIKE) like=$value ;;
            esac
        done < "$release"
    fi
    printf 'Distribution %s, version %s, architecture %s\n' "${id:-unknown}" "${version:-rolling or unknown}" "$(uname -m)"
    local -a families
    read -r -a families <<< "$id $like"
    for family in "${families[@]}"; do
        case "$family" in
            debian|ubuntu|linuxmint|kali|pop) managers=(apt-get) ;;
            fedora|rhel|centos|rocky|almalinux) managers=(dnf yum) ;;
            arch|manjaro) managers=(pacman) ;;
            opensuse*|suse|sles) managers=(zypper) ;;
            *) continue ;;
        esac
        break
    done
    # Unknown releases can still have a compatible native package manager.
    if (( ! ${#managers[@]} )); then
        managers=(apt-get dnf yum pacman zypper)
    fi
    for candidate in "${managers[@]}"; do
        if command -v "$candidate" >/dev/null; then
            pm=$candidate
            break
        fi
    done
    echo "Package manager: ${pm:-unavailable}"
    if build_ready; then
        echo "Build dependencies already present."
        return 0
    fi
    case "$pm" in
        apt-get)
            refresh=(apt-get update)
            install=(apt-get install -y --no-install-recommends)
            packages=(build-essential pkg-config qtbase5-dev libpulse-dev) ;;
        dnf|yum)
            install=("$pm" -y install)
            packages=(gcc-c++ pkgconf-pkg-config qt5-qtbase-devel pulseaudio-libs-devel) ;;
        pacman)
            # Never refresh only the sync database or force a system upgrade.
            install=(pacman -S --needed --noconfirm)
            packages=(gcc pkgconf qt5-base libpulse python) ;;
        zypper)
            install=(zypper --non-interactive install --no-recommends)
            packages=(gcc-c++ pkg-config libqt5-qtbase-devel libpulse-devel) ;;
        *)
            echo 'No compatible manager. Install C++17, CMake 3.16+, make, Python 3, pkg-config, Qt5 Widgets/Network and libpulse development files.' >&2
            return 1 ;;
    esac
    packages+=(make cmake)
    if [[ $pm != pacman ]]; then packages+=(python3); fi
    echo "Required packages: ${packages[*]}"
    if [[ $mode == --plan ]]; then return 0; fi
    if (( EUID != 0 )); then
        if ! command -v sudo >/dev/null; then
            echo 'No sudo available. Ask an administrator to install the packages above.' >&2
            return 1
        fi
        elevate=(sudo)
    fi
    if (( ${#refresh[@]} )); then
        "${elevate[@]}" "${refresh[@]}"
    fi
    "${elevate[@]}" "${install[@]}" "${packages[@]}"
    if ! build_ready; then
        echo 'Dependency verification failed. Check PATH, PKG_CONFIG_PATH and enabled repositories.' >&2
        return 1
    fi
}

if [[ ${BASH_SOURCE[0]} == "$0" ]]; then
    release_file=/etc/os-release
    if [[ ! -r $release_file ]]; then release_file=/usr/lib/os-release; fi
    dependencies "$release_file" "$@"
fi
