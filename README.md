# SyncSpeaker — Precision Live Audio Relay & Multi-Device Synchronizer

Turn your smartphones, tablets, and computers into a wireless surround sound array over Wi-Fi. Whatever is playing on your host laptop (YouTube, Spotify, Netflix, VLC, gaming, or system audio) is captured in real-time and streamed simultaneously to all connected devices with ultra-low latency.

---

## 🚀 Quick Start

1. **Install dependencies:**
   ```bash
   pip install -r requirements.txt
   ```

2. **Run the server:**
   ```bash
   python main.py
   ```
   *Live system audio streaming starts automatically upon launch! Whatever is playing on your laptop (YouTube, Spotify, etc.) is immediately ready to stream.*

## Windows Audio Devices

Open **Audio Devices** in the dashboard to enumerate actual Windows playback endpoints and route the sample/file player to selected endpoints. Playback uses independent PortAudio output streams (WASAPI shared mode on Windows); Windows/driver format conversion applies per endpoint. Device names and availability come from the host audio driver. Individual endpoint faults are recorded without preventing other streams from starting. Saved output groups are kept in `audio_output_groups.json`.

Bluetooth pairing and connection are controlled by Windows. Use **Bluetooth settings** to pair or connect a device, then refresh the endpoint list. A Bluetooth device appears as an output only after Windows exposes an audio playback endpoint. The app does not claim control over Bluetooth connection state. Endpoint classification is inferred from the driver-provided name and is only a grouping hint.

Independent Bluetooth clocks and codec buffers prevent guaranteed physical synchronization. The displayed latency is unavailable unless the host API supplies a trustworthy measurement. Sync offsets apply software start delay/skip relative to the shared source timeline; they cannot compensate dynamically for unknown Bluetooth transport latency or clock drift. Live loopback relay continues to serve browser clients; the Windows multi-output engine routes file playback on the host.

3. **Connect your phone / client devices:**
   - The terminal prints your machine's Wi-Fi link **AND an ASCII QR Code**:
     ```text
     📱 CONNECT CLIENT DEVICES (Phones / Tablets / Laptops):
          👉  http://192.168.43.100:5000
     ```
   - **Scan the QR Code** with your phone's camera (or open the link in Chrome / Safari).
   - **Crucial on mobile:** Tap **"Tap to Enable"** (or tap anywhere on the screen) to unlock audio output past mobile browser autoplay restrictions.
   - Watch the **Live Host Signal (VU meter)** light up on your phone screen when sound plays on your laptop!

---

## ⚡ Two Operating Modes

### 1. 🔴 Live Laptop Audio Stream (AudioRelay Mode — Default)
- Captures live sound directly from your laptop's audio output (Realtek speakers, FxSound Enhancer, Headphones) using Windows WASAPI Loopback.
- **Smart Auto-Detection:** Automatically detects which device has sound playing (e.g. FxSound vs Realtek speakers).
- **Interactive Device Selector:** Switch host audio source on-the-fly from the terminal (`a`) or directly from the phone web UI dropdown!
- **Dynamic 48kHz / 44.1kHz Engine:** Uses native 48kHz sample rate matching modern Windows soundcards and mobile devices for crisp sound with zero resampling distortion.
- **Live Visual VU Meter:** Real-time signal level indicator on both the host terminal (`d`) and the client web dashboard.
- Smooth jitter cushion (45ms) for imperceptible delay and zero audio drops over Wi-Fi.

### 2. 🎵 Synchronized File Player Mode
- Preloads raw PCM audio in memory on all client devices.
- Uses **NTP-style microsecond clock sync** and schedules playback $300\text{ms}$ in the future (`start_time = now + 300ms`).
- Triggers all device hardware audio clocks at the exact same millisecond with zero lag or echo.

---

## ⌨️ Terminal Commands

While `main.py` is running, type:
- `[ENTER]` or `l` : Toggle **LIVE LAPTOP AUDIO STREAM** (stream YouTube, Spotify, system audio).
- `a` or `device` : **Switch Host Audio Capture Device** (Realtek, FxSound, Headphones, or Auto-Detect).
- `p`             : Play / Pause synchronized sample audio file across all devices.
- `s`             : Stop all playback and streaming across all devices.
- `d` or `status`: List connected devices and show **Live VU Audio Level Meter**.
- `q`             : Cleanly shut down the server.

---

## 🛠️ Troubleshooting Connection & Audio Issues

### Problem 1: "Phone speaker doesn't connect / Site can't be reached"
1. **Campus / College Wi-Fi (AP Isolation):**
   - Universities (e.g. `amritanet.edu`) enable **Client Isolation / AP Isolation** on their Wi-Fi routers. This deliberately blocks phones and laptops from communicating directly.
   - **Fix:** Turn on **Mobile Hotspot** on your phone and connect your laptop to it (or turn on Windows Mobile Hotspot and connect your phone). The hotspot IP will be shown in `main.py` and phones will connect immediately!
2. **Windows Defender Firewall:**
   - If Windows Firewall blocks port 5000, run PowerShell as Administrator and run:
     ```powershell
     New-NetFirewallRule -DisplayName "SyncSpeaker" -Direction Inbound -LocalPort 5000 -Protocol TCP -Action Allow
     ```

### Problem 2: "WAV file plays well, but real-time laptop activity doesn't play"
1. **Audio Enhancer / Device Mismatch (e.g. FxSound):**
   - If you have **FxSound**, Windows routes YouTube/Spotify audio to `FxSound Speakers`, NOT your physical Realtek speakers!
   - In `main.py`, type `a` and select `FxSound Speakers` (or select `⚡ Auto-Detect`).
   - You can also select `FxSound Speakers` from the dropdown on your phone screen!
2. **Headphones / Bluetooth Earbuds:**
   - If you plugged in headphones or Bluetooth earbuds, Windows sends audio to the headphones. Type `a` in `main.py` and select your headphones.
3. **Live Signal Meter:**
   - Look at the **"Host Audio Signal"** meter in your phone browser or type `d` in `main.py`.
   - If it says `Silent (0%)`, Windows is playing sound through a different output device. Switch device using `a` or the dropdown!
   - As soon as the meter shows `Host Audio Active (50-80%)`, sound will immediately stream through your phone speaker!
4. **Mobile Autoplay Unlock:**
   - Mobile browsers (Chrome / Safari) mute Web Audio until the screen is tapped. Tap **"Tap to Enable"** on your phone!

---

## 📁 Project Structure

```text
a.relay/
├── main.py              # Interactive entry point with audio selector, QR code & VU meter
├── server.py            # Flask-SocketIO server with multi-device loopback capture & NTP sync
├── player.py            # Host PC local audio engine using sounddevice
├── test_syncspeaker.py  # Integration test suite (9 test cases)
├── requirements.txt     # Python dependencies (soundcard, flask-socketio, qrcode, etc.)
├── audio/
│   └── sample.wav       # Preloaded test audio file
├── web/                 # Web client dashboard
│   ├── index.html       # UI with Live Stream button, audio source selector & VU meter
│   ├── script.js        # Web Audio API streaming & NTP synchronization engine
│   ├── style.css        # Responsive glassmorphic dark theme
│   ├── socket.io.min.js # Offline-capable Socket.IO client
│   └── audio/
│       └── sample.wav   # Served audio file
└── archive/             # Earlier legacy prototypes
```
