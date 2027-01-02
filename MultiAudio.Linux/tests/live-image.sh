#!/usr/bin/env bash
# Only for disposable hosted runners. Use official live userspaces, not Ubuntu aliases.
set -euo pipefail
[[ ${RUNNER_ENVIRONMENT:-} == github-hosted ]] || exit 2
case "$1" in
    linuxmint)
        url=https://mirrors.edge.kernel.org/linuxmint/stable/22.3/linuxmint-22.3-xfce-64bit.iso
        digest=45a835b5dddaf40e84d776549e0b19b3fbd49673b6cc6434ebddbfcd217df776 ;;
    pop)
        url=https://iso.pop-os.org/24.04/amd64/intel/20/pop-os_24.04_amd64_intel_20.iso
        digest=a0ef3842ab710db4f4407cf3499560b59dddbbcd59bee17beab7b0e99dc22b4c ;;
    *) exit 2 ;;
esac
tmp=$(mktemp -d)
mkdir "$tmp"/{iso,lower,root,upper,work}
curl --retry 3 -fLsS "$url" -o "$tmp/live.iso"
echo "$digest  $tmp/live.iso" | sha256sum -c -
git archive HEAD Dashboard MultiAudio.Linux > "$tmp/source.tar"
sudo unshare --mount --propagation private bash -seu -- "$tmp" "$1" <<'ROOT'
cd "$1"
mount -o loop,ro live.iso iso
fs=$(find iso -name filesystem.squashfs -print -quit)
mount -o loop,ro "$fs" lower
mount -t overlay overlay -o lowerdir=lower,upperdir=upper,workdir=work root
mount -t proc proc root/proc
mount --rbind /dev root/dev
mount --rbind /sys root/sys
cp --remove-destination -L /etc/resolv.conf root/etc/resolv.conf
mkdir -p root/work root/tmp/tester
tar -xf source.tar -C root/work
chroot root bash -ec 'cat /etc/os-release; source /etc/os-release; test "$ID" = "$1"' check "$2"
printf '#!/bin/sh\nexit 101\n' > root/usr/sbin/policy-rc.d
chmod +x root/usr/sbin/policy-rc.d
export DEBIAN_FRONTEND=noninteractive
chroot root bash /work/MultiAudio.Linux/dependencies.sh --install
chown -R 1001:1001 root/work root/tmp/tester
HOME=/tmp/tester chroot --userspec=1001:1001 root bash -ec '
    cd /work
    bash MultiAudio.Linux/setup.sh
    bash dist/linux/uninstall.sh
    bash MultiAudio.Linux/tests/install.sh
    python3 MultiAudio.Linux/tests/dependencies.py
    python3 MultiAudio.Linux/tests/package_smoke.py --binary dist/linux/MultiAudio
'
chroot root bash -ec '
    cd /work
    bash dist/linux/install.sh --system
    /usr/local/bin/MultiAudio --version
    bash dist/linux/uninstall.sh --system
    test ! -e /usr/local/bin/MultiAudio
'
ROOT
