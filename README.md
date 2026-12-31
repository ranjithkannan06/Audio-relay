# MultiAudio

MultiAudio sends desktop sound to connected Bluetooth speakers and headphones. Pair and connect them in the operating system first. A paired device that is offline is unavailable. The app does not pair devices or carry audio over the network.

| Platform | Audio path | Controls |
| --- | --- | --- |
| Windows x64 | VB-CABLE, WASAPI and NAudio | Master and device volume, mute, enable, delay, diagnostics |
| Linux | PulseAudio or PipeWire-Pulse and BlueZ | Master and device volume, mute, enable, delay, diagnostics |
| macOS, experimental | Core Audio default output or temporary stacked aggregate | Choose outputs, grouped hardware volume and mute where available, per-device delay |

## Using the app

1. Connect your Bluetooth outputs in system settings. Start with the device volume low.
2. Open MultiAudio. On Windows, install VB-CABLE if prompted. On Linux, open the virtual audio setup panel. Set MultiCaster as the default once you have an enabled device. Audio sent to the virtual device will be silent without an active output.
3. Enable the speakers you want. If one plays early, add delay to that device in small increments. Queue control reduces clock drift. To estimate relative delay, open **Speaker alignment** in the local dashboard. Enable one speaker at a time, pause other playback, allow microphone access and measure each speaker from the same position. Apply suggested delays and re-enable the speakers. Two quiet sweeps are compared locally. The estimates include room and microphone effects. Use manual adjustment if readings are inconsistent.
4. Choose **Open local dashboard** to control the mixer in a browser on the same computer. The app starts a server on an ephemeral IPv4 loopback port and supplies a session token in the URL fragment. Keep that link private. Reopen from the app after a restart.
5. Close the window to keep routing in the tray or menu bar. Choose **Exit MultiAudio** or **Quit MultiAudio** to stop. On Linux without a tray, minimize instead. Closing the window there exits the app.

The GUI runs in the logged-in user session. Windows supports starting minimized at login. Linux supports **--minimized** and **--headless**. Headless mode creates the virtual output and has no dashboard.

## Build and install

### Windows

Install the .NET 8 SDK. From PowerShell in the repository root run

~~~powershell
dotnet build MultiAudio/MultiAudio.sln
powershell -NoProfile -ExecutionPolicy Bypass -File .\installer\build_installer.ps1
~~~

Run **dist/windows/MultiAudio-Setup.exe** for a Start Menu entry and uninstaller. **dist/windows/MultiAudio.exe** is portable. See [installer notes](installer/README.md).

### Linux

On Ubuntu or Debian with a running PulseAudio or PipeWire-Pulse session run

~~~sh
sudo apt install build-essential cmake pkg-config qtbase5-dev libpulse-dev
bash MultiAudio.Linux/build_linux.sh
bash dist/linux/install.sh
~~~

For a managed install, use the Debian package instead of install.sh. Install dpkg-dev, run **bash MultiAudio.Linux/package_deb.sh** after the build and install the generated package with **sudo apt install ./dist/multiaudio-amd64.deb** on compatible x86-64 Ubuntu systems.

Launch MultiAudio from the application menu. The binary uses system Qt and PulseAudio libraries. Rebuild on the target distribution when library versions differ.

### macOS preview

On a Mac with Xcode command line tools and Homebrew run

~~~sh
brew install cmake qt
bash MultiAudio.Mac/build.sh
~~~

Unzip **dist/macos/MultiAudio.zip** and drag **MultiAudio.app** into Applications. Select connected devices in the window. Volume and mute change the actual hardware controls where supported. Group volume sets every selected device to the same level. Delay changes recreate the output and can interrupt playback briefly. The build uses ad hoc signing and has not been notarized. A macOS build workflow is provided in **.github/workflows/mac.yml**. Verify on a Mac before distributing.

## Source map

- **MultiAudio/** contains the Windows WPF app, Core audio engine, MSTest suite, Bench diagnostics and Setup installer.
- **MultiAudio.Linux/** contains the Qt 5 UI, native audio engine, CLI, tests and packaging.
- **MultiAudio.Mac/** contains the Objective-C++ and Qt 6 app.
- **Dashboard/** contains the embedded web UI and Qt loopback server. Windows uses Kestrel in **MultiAudio.App/Dashboard.cs**.
- **dist/** contains local build outputs ignored by Git.

See [review and release checks](REVIEW.md) for issues found, remaining risks and validation steps.

## Release verification

Run **dotnet test MultiAudio/MultiAudio.sln** on a Windows audio test system with VB-CABLE installed. Run **node Dashboard/calibration.test.mjs** to test the alignment estimator. On Ubuntu amd64, run **python3 MultiAudio.Linux/tests/package_smoke.py** after creating the Debian package. It extracts the package to a temporary directory with a separate runtime socket and an intentionally unavailable audio server.

### Building signed installers

Use a clean checkout of the same commit on each platform. Ordinary CI builds are for testing. The following release modes stop when signing credentials are missing.

- **Windows** Run `./installer/build_installer.ps1 -StableRelease -SigningThumbprint $thumbprint -TimestampServer $timestampUrl` with a trusted code-signing certificate in the current user's personal store and an HTTPS timestamp service. The script checks the signer and timestamp on both binaries. For unattended testing without downloading VB-CABLE, use `MultiAudio-Setup.exe --silent --skip-driver`.
- **Ubuntu** After the Linux build, run `STABLE_RELEASE=1 LINUX_SIGNING_KEY="$fingerprint" bash MultiAudio.Linux/package_deb.sh`. Distribute the detached signature alongside the package. Verify the public key fingerprint independently before running `gpg --verify dist/multiaudio-amd64.deb.asc dist/multiaudio-amd64.deb`.
- **macOS** On a Mac with universal Qt, export `MAC_SIGN_IDENTITY` for the Developer ID Application certificate and `NOTARY_PROFILE` for a stored notarytool keychain profile. Run `STABLE_RELEASE=1 CMAKE_OSX_ARCHITECTURES='arm64;x86_64' bash MultiAudio.Mac/build.sh`. The script checks Apple's response, staples tickets to the app and disk image, checks Gatekeeper and runs the mounted app's self-test.

Before publishing, test the signed downloads on clean systems with two physical Bluetooth outputs, including reconnection, sleep and wake, and removal. The hosted installer checks do not exercise physical audio or third-party driver installation.
