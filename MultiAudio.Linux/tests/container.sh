#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/../.."
image="${1:?Provide a distribution image}"
id=$(docker run -d --workdir /work "$image" sleep infinity)
trap 'docker rm -f "$id" >/dev/null' EXIT
git archive HEAD Dashboard MultiAudio.Linux | docker cp - "$id:/work"
docker exec "$id" bash -ec 'cat /etc/os-release; uname -m'
case "$image" in
    registry.access.redhat.com/ubi9/ubi:*)
        # UBI omits Qt5 development files. Supplement only this disposable
        # container with signed Enterprise Linux 9 packages.
        docker exec "$id" bash MultiAudio.Linux/dependencies.sh --plan
        docker run --rm rockylinux:9 cat /etc/pki/rpm-gpg/RPM-GPG-KEY-Rocky-9 |
            docker exec -i "$id" bash -ec 'cat >/tmp/rocky.key; rpm --import /tmp/rocky.key'
        docker exec "$id" bash -ec '
            for channel in AppStream BaseOS CRB; do
                printf "[supplement-%s]\nname=Rocky %s\nbaseurl=https://dl.rockylinux.org/pub/rocky/9/%s/x86_64/os/\ngpgcheck=1\npriority=200\n" "$channel" "$channel" "$channel"
            done > /etc/yum.repos.d/supplement.repo' ;;
    archlinux:*|manjarolinux/base:*) docker exec "$id" pacman -Syu --noconfirm ;;
    rockylinux:9|almalinux:9)
        docker exec "$id" dnf -y install dnf-plugins-core
        docker exec "$id" dnf config-manager --set-enabled crb ;;
esac
docker exec "$id" bash MultiAudio.Linux/dependencies.sh --install
docker exec "$id" bash -ec 'mkdir /tmp/tester; chown -R 1001:1001 /work /tmp/tester'
docker exec -u 1001:1001 -e HOME=/tmp/tester "$id" bash -ec '
    bash MultiAudio.Linux/setup.sh
    bash dist/linux/uninstall.sh
    bash MultiAudio.Linux/tests/install.sh
    python3 MultiAudio.Linux/tests/dependencies.py
    python3 MultiAudio.Linux/tests/package_smoke.py --binary dist/linux/MultiAudio
'
docker exec "$id" bash -ec '
    bash dist/linux/install.sh --system
    /usr/local/bin/MultiAudio --version
    bash dist/linux/uninstall.sh --system
    test ! -e /usr/local/bin/MultiAudio
'
