# MultiAudio

MultiAudio sends desktop sound to connected Bluetooth speakers and headphones. Pair and connect them in the operating system first. A paired device that is offline is unavailable. The app does not pair devices or carry audio over the network.

| Platform | Audio path | Controls |
| --- | --- | --- |
| Windows x64 | VB-CABLE, WASAPI and NAudio | Master and device volume, mute, enable, delay, diagnostics |
| Linux | PulseAudio or PipeWire-Pulse and BlueZ | Master and device volume, mute, enable, delay, diagnostics |
| macOS, experimental | Core Audio default output or temporary stacked aggregate | Choose outputs, stop routing |

## Using the app

1. Connect your Bluetooth outputs in system settings. Start with the device volume low.
2. Open MultiAudio. On Windows, install VB-CABLE if prompted. On Linux, open the virtual audio setup panel. Set MultiCaster as the default once you have an enabled device. Audio sent to the virtual device will be silent without an active output.
3. Enable the speakers you want. If one plays early, add delay to that device in small increments. Queue control reduces clock drift. It cannot measure or remove a speaker's internal latency.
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

Launch MultiAudio from the application menu. The binary uses system Qt and PulseAudio libraries. Rebuild on the target distribution when library versions differ.

### macOS preview

On a Mac with Xcode command line tools and Homebrew run

~~~sh
brew install cmake qt
bash MultiAudio.Mac/build.sh
~~~

Unzip **dist/macos/MultiAudio.zip** and drag **MultiAudio.app** into Applications. Select connected devices in the window. The build uses ad hoc signing and has not been notarized. A macOS build workflow is provided in **.github/workflows/mac.yml**. Verify on a Mac before distributing.

## Source map

- **MultiAudio/** contains the Windows WPF app, Core audio engine, MSTest suite, Bench diagnostics and Setup installer.
- **MultiAudio.Linux/** contains the Qt 5 UI, native audio engine, CLI, tests and packaging.
- **MultiAudio.Mac/** contains the Objective-C++ and Qt 6 app.
- **Dashboard/** contains the embedded web UI and Qt loopback server. Windows uses Kestrel in **MultiAudio.App/Dashboard.cs**.
- **dist/** contains local build outputs ignored by Git.

See [review and release checks](REVIEW.md) for issues found, remaining risks and validation steps.
