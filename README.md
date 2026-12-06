# MultiAudio — Cross-Platform Low-Latency Multi-Device Audio Router

**MultiAudio** captures live system audio through an isolated virtual sink and routes it simultaneously to multiple physical audio outputs (laptop/monitor speakers, 3.5 mm headphones, USB DACs, HDMI audio, and Bluetooth headphones/speakers) with per-device volume, mute, delay alignment, and drift compensation.

---

## Repository Structure

```text
MultiAudio/
├── MultiAudio/                # Windows Desktop App (.NET 8 WPF + Core Audio WASAPI)
│   ├── MultiAudio.Core/       # Real-time lock-free SPSC rings, latency servo, WASAPI engine
│   ├── MultiAudio.App/        # WPF UI, tray service, embedded virtual driver setup
│   ├── MultiAudio.Bench/      # Latency & memory profiling tools
│   └── MultiAudio.Tests/      # Automated MSTest suite
├── MultiAudio.Linux/          # Linux Desktop App (C++17 + Qt5 + PulseAudio / PipeWire)
│   ├── include/ & src/        # Lock-free SPSC rings, servo, PulseAudio/PipeWire engine & Qt UI
│   ├── tests/                 # Native C++ DSP, ring buffer & settings test suite
│   ├── resources/             # Desktop entry, icon & install script
│   └── build_linux.sh         # One-step CMake build + test + package script
├── installer/                 # Windows standalone publish & Inno Setup 6 automation
│   ├── build_installer.ps1
│   ├── MultiAudio.iss
│   └── README.md
└── dist/                      # Compiled standalone executables (gitignored)
    ├── windows/MultiAudio.exe
    └── linux/MultiAudio
```

---

## Windows App (`MultiAudio/`)

### Key Features
- **All-in-One Standalone Binary:** Self-contained single-file `MultiAudio.exe` with the virtual audio driver pack embedded directly inside the executable (no external browser downloads required for setup).
- **PC Manager Window & Tray Behavior:** Appears in taskbar and `Alt+Tab`, drops behind other active applications naturally when clicking away, minimizes to taskbar via `_`, and closes cleanly to the system tray via `X` while keeping background audio routing running.
- **Audio Engine Hygiene:** Lock-free SPSC circular buffers, two-stage latency servo (coarse crossfaded skip + fine ±300 ppm PI resampler), adaptive buffer targets per device type, 400 ms smooth fade-in, `-1 dBFS` soft limiter, safe first-seen volume clamping, and per-device JSON persistence.

### Build & Run on Windows
```powershell
# Run unit tests
dotnet test MultiAudio/MultiAudio.sln

# Build standalone MultiAudio.exe (and MultiAudio-Setup.exe if Inno Setup 6 is installed)
powershell -ExecutionPolicy Bypass -File .\installer\build_installer.ps1
```

---

## Linux App (`MultiAudio.Linux/`)

### Key Features
- **Native PulseAudio & PipeWire-Pulse Virtual Routing:** Automatically creates a virtual sink (`multiaudio_virtual`, labeled **MultiCaster**) via `module-null-sink`—zero third-party kernel drivers required—sets it as default, captures its monitor stream at 48 kHz float32, and fans audio simultaneously to wired, USB, HDMI, and Bluetooth A2DP sinks.
- **Same DSP & UI Controls:** Per-device lock-free SPSC ring buffers, two-stage latency servo, `0–500 ms` delay offset, safe initial volume + effective level readout, 400 ms cosine fade-in, `-1 dBFS` soft limiter, hotplug tracking, system tray minimize-on-close, and `--headless` CLI daemon mode.

### Prerequisites (Ubuntu / Debian)
```bash
sudo apt install build-essential cmake pkg-config qtbase5-dev libpulse-dev
```

### Build & Test on Linux
```bash
./MultiAudio.Linux/build_linux.sh
./dist/linux/MultiAudio --help
```

### System Install (Optional)
```bash
./dist/linux/install.sh
```
