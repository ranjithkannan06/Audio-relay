# MultiAudio on Linux

## Choose an installation

Use a full checkout with both `Dashboard` and `MultiAudio.Linux`. Run commands from its root as a regular user. MultiAudio links to system libraries, so build on the target distribution and CPU.

~~~sh
bash MultiAudio.Linux/setup.sh --plan
bash MultiAudio.Linux/setup.sh --install-deps
"$HOME/.local/bin/MultiAudio" --version
~~~

The plan reads OS release metadata and reports the architecture, package manager and missing prerequisites. The second command can refresh package metadata and install packages without prompting after privilege elevation. Review the plan first. Omit `--install-deps` to leave the package database alone. On managed hosts, an administrator can run `bash MultiAudio.Linux/dependencies.sh --install` separately. Never run the desktop app as root.

| Scope | Install | Remove |
| --- | --- | --- |
| Current account | `bash MultiAudio.Linux/setup.sh` | `bash dist/linux/uninstall.sh` |
| All users | `bash MultiAudio.Linux/setup.sh --system` | `sudo bash dist/linux/uninstall.sh --system` |
| Prebuilt local files | `bash dist/linux/install.sh` | `bash dist/linux/uninstall.sh` |

The user launcher and icon go under `$XDG_DATA_HOME` or `~/.local/share`. The system option uses sudo for installation under `/usr/local`. Use a single scope to avoid duplicate launchers. If you removed the build directory, run the equivalent uninstall script from `MultiAudio.Linux/resources`. Removal preserves settings in `$XDG_CONFIG_HOME/MultiAudio/settings.json` or `~/.config/MultiAudio/settings.json`.

Quit the app before upgrading. Run setup again to rebuild. The installer stages replacements and restores previous files if a copy or executable check fails. If rollback fails, retain the backup path printed by the installer. System package transactions are managed separately by the distribution.

## Compatibility evidence

The [distribution workflow](https://github.com/ranjithkannan06/Audio-relay/actions/runs/53317428823) builds in each image using its repositories and userspace. Docker shares the Ubuntu host kernel. These checks cover compilation, automated runtime tests, offscreen launches, installation, rollback and removal. They cannot establish desktop integration or physical Bluetooth playback.

The separate [Ubuntu package test](https://github.com/ranjithkannan06/Audio-relay/actions/runs/53317428831) installed the .deb and tested virtual outputs on PipeWire 1.0.5 with WirePlumber and PulseAudio 16.1. Both sessions passed creation, selection, detection and restoration of the original default. These audio-server checks run on Ubuntu only.

| Distribution | Architecture | Evidence |
| --- | --- | --- |
| Ubuntu 22.04 | x86-64 | Container passed |
| Ubuntu 24.04 | x86-64 and ARM64 | Both containers passed. Also tested x86-64 on WSL |
| Debian 12 and 13 | x86-64 | Both containers passed |
| Fedora 45 | x86-64 | Container passed |
| Arch Linux and Kali rolling | x86-64 | Both containers passed |
| openSUSE Tumbleweed | x86-64 | Container passed |
| Rocky Linux 9.9 and AlmaLinux 9.9 | x86-64 | Both containers passed with CRB |
| Linux Mint 22.3 XFCE, Pop!_OS 24.04 LTS | x86-64 | Both official live image userspaces passed in chroots |
| Manjaro rolling | x86-64 | Official base container passed |
| Red Hat UBI 9.9 | x86-64 | Passed with supplemental signed Rocky 9 packages |

The [additional distribution tests](https://github.com/ranjithkannan06/Audio-relay/actions/runs/53326506059) verify the ISO hashes and OS identifiers for Mint and Pop!_OS. Each of the four jobs builds the application, runs five CTests, tests user and system installation, checks rollback and exercises 30 offscreen relaunches. The images share the runner kernel. These tests do not boot the live desktops.

Public UBI repositories omit required development packages. Only the disposable UBI test adds Rocky repositories. On subscribed RHEL use approved Red Hat repositories. A full Red Hat-only installation and legacy YUM remain unverified. Rolling tags can change. Check the OS release printed in each run before comparing results. Other versions, architectures, immutable systems and distributions without Qt 5 development packages remain unverified.

## Dependencies and repository differences

Use Bash, GNU core utilities, CMake 3.16 or newer with CTest, make, C++17, pkg-config, Python 3, Qt 5.12 or newer within Qt 5 (Widgets and Network), and libpulse development headers. Python runs the integration checks. The app needs Qt platform plugins and a working user audio session.

| Manager | Compiler, package metadata and development libraries | Preparation |
| --- | --- | --- |
| APT | build-essential, pkg-config, qtbase5-dev, libpulse-dev | Enable the repositories supplying Qt 5. The installer runs apt-get update when needed. |
| DNF or YUM | gcc-c++, pkgconf-pkg-config, qt5-qtbase-devel, pulseaudio-libs-devel | Rocky and Alma 9 CI enables CRB via dnf-plugins-core. On RHEL check subscription and CodeReady Builder access with the administrator. |
| Pacman | gcc, pkgconf, qt5-base, libpulse | Update the whole system through the usual distribution procedure first. Setup avoids partial upgrades. |
| Zypper | gcc-c++, pkg-config, libqt5-qtbase-devel, libpulse-devel | Refresh stale repository metadata before retrying. |

The scripts do not enable third-party repositories, replace audio servers or pair devices. If the manager fails, fix the reported repository, network, lock or privilege issue and rerun. Set `CMAKE_BUILD_PARALLEL_LEVEL=1` for a low-memory VM.

### Optional managed package

On Ubuntu with dpkg-dev installed, use this route instead of the script install. Ubuntu 24.04 x86-64 is the managed package test target. A package built there may require libraries unavailable on older Debian-family systems.

~~~sh
bash MultiAudio.Linux/build_linux.sh
bash MultiAudio.Linux/package_deb.sh
sudo apt install "./dist/multiaudio-$(dpkg --print-architecture).deb"
~~~

To remove the package, run `sudo apt remove multiaudio`. No RPM or native Arch package is produced.

## Audio and troubleshooting

~~~mermaid
flowchart LR
  app(Running applications) -->|desktop audio| sink[MultiCaster]
  sink -->|monitor stream| mixer[MultiAudio]
  mixer -->|enabled outputs| devices(BlueZ speakers)
  classDef source fill:#f8f9fa,stroke:#495057,color:#212529
  classDef service fill:#e7f5ff,stroke:#1971c2,color:#212529
  classDef output fill:#e6fcf5,stroke:#0ca678,color:#212529
  class app source
  class sink,mixer service
  class devices output
~~~

Launch from the menu or use the full binary path if `~/.local/bin` is outside PATH. Pair and connect speakers in the desktop Bluetooth panel. Enable an output before switching the system default. Use the dashboard from the running GUI. Without a tray, minimize the window to keep routing.

* **No devices** — Check `pactl info` and `pactl list short sinks` with the distribution's PulseAudio utilities. A connected BlueZ sink must appear. Check the Bluetooth audio profile, Bluetooth module and session manager. PipeWire requires its PulseAudio compatibility service.
* **No sound** — Run `MultiAudio --list-devices` and `MultiAudio --check-driver`. If the virtual output is selected without an enabled speaker, use `MultiAudio --restore-default` or select the original playback device in system settings.
* **No display** — Use `MultiAudio --headless` only with an active user audio session. This changes the default output, offers no browser controls and requires prior output configuration. Stop with Ctrl+C. Servers, VMs and WSL may lack Bluetooth passthrough or a compatible sound server even when compilation succeeds.
* **Qt platform error** — Check DISPLAY or WAYLAND_DISPLAY, the matching Qt 5 platform plugin and its shared libraries. Offscreen mode is for tests.

## Repeat the tests

~~~sh
python3 MultiAudio.Linux/tests/dependencies.py
bash MultiAudio.Linux/build_linux.sh
bash MultiAudio.Linux/tests/install.sh
python3 MultiAudio.Linux/tests/package_smoke.py --binary dist/linux/MultiAudio
node Dashboard/calibration.test.mjs
bash MultiAudio.Linux/tests/container.sh debian:13
~~~

The first test uses fake managers and release metadata. The build runs CTest. Run installer tests as a regular user. The smoke test starts the GUI with an unavailable audio server and relaunches it 30 times. The Docker test uses committed files from HEAD, installs dependencies inside the selected image and removes the container afterward. Use trusted images only.

For hardware acceptance, connect two physical Bluetooth outputs, verify independent mute, delay and volume, then disconnect and reconnect each output. Check suspend and resume, background routing, long playback and restoration of the original default. Record the distribution, audio server version and hardware with the results.
