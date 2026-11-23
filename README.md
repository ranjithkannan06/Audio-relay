# SyncSpeaker — Precision Live Audio Relay & Multi-Device Synchronizer

**SyncSpeaker** turns your laptop, smartphones, tablets, Bluetooth headphones, USB DACs, and external speakers into an ultra-low latency, synchronized multi-endpoint surround sound system over Wi-Fi and local Windows WASAPI drivers.

Whatever is playing on your host laptop (YouTube, Spotify, Netflix, VLC, gaming, or DAW system audio) is captured in real time and simultaneously routed to:
1. **Local Physical Endpoints:** Internal laptop speakers, USB DACs, analog 3.5mm AUX, and multiple Bluetooth A2DP headphones simultaneously via Windows WASAPI shared mode.
2. **Wireless Network Clients:** Web-connected mobile devices (iOS, Android, macOS, Linux, Windows) running synchronized Web Audio API engines with microsecond-level NTP clock alignment.

---

## 🏛️ System Architecture

```text
  ┌─────────────────────────────────────────────────────────────┐
  │         Windows Host Audio Source (Spotify / YouTube / DAW) │
  └──────────────────────────────┬──────────────────────────────┘
                                 │
                                 ▼
       ┌──────────────────────────────────────────────────┐
       │   Isolated Virtual Bridge (VB-Audio CABLE Input) │  (Prevents direct speaker leak & echo)
       └─────────────────────────┬────────────────────────┘
                                 │
                                 ▼
       ┌──────────────────────────────────────────────────┐
       │     WASAPI Loopback Capture Engine (server.py)   │
       └─────────────────────────┬────────────────────────┘
                                 │
            ┌────────────────────┴────────────────────┐
            │ Live Float32 PCM Audio Feeder (48.0 kHz)│
            └───────────────┬─────────────────┬───────┘
                            │                 │
                            ▼                 ▼
 ┌──────────────────────────────────────┐  ┌─────────────────────────────────────────┐
 │     MultiOutputEngine (WASAPI)       │  │        Flask-SocketIO Network Relay     │
 │       (audio_outputs.py)             │  │               (server.py)               │
 ├──────────────────────────────────────┤  ├─────────────────────────────────────────┤
 │ • 6-State FSM (Playing, Gated, etc.) │  │ • Binary WebSockets (48 kHz Float32)   │
 │ • Zero-Teardown Persistent Streams   │  │ • Microsecond NTP Clock Synchronization │
 │ • 15ms Equal-Power Cosine Fade Gating│  │ • Adaptive Jitter Smoothing Buffers     │
 │ • Micro-Resampling Drift (±100 ppm)  │  │ • Real-time Peak Level Telemetry Broadcast
 └──────────────────┬───────────────────┘  └────────────────────┬────────────────────┘
                    │                                           │
  ┌─────────────────┼─────────────────┐                         ▼
  │                 │                 │          ┌───────────────────────────────────┐
  ▼                 ▼                 ▼          │  Client Web Browsers (Smartphones)│
┌───────────────┐ ┌───────────────┐ ┌──────────┐ │  • Web Audio API Decoding / Play  │
│Realtek Speaker│ │ZEB-DUKE PRO   │ │JBL 520BT │ │  • NTP Timestamp-scheduled Start  │
│ (Wired/48kHz) │ │ (BT/44.1kHz)  │ │(BT/44.1k)│ │  • Page Visibility Energy Saving  │
│ Delay: +210ms │ │ Delay: +30ms  │ │Delay: 0ms│ └───────────────────────────────────┘
└───────────────┘ └───────────────┘ └──────────┘
```

---

## 🚀 Quick Start Guide

### 1. Prerequisites & Dependencies
- **OS:** Windows 10 / Windows 11 (64-bit)
- **Python:** Python 3.9+ installed
- Install required Python libraries:
  ```bash
  pip install -r requirements.txt
  ```

### 2. Audio Isolation Setup (VB-CABLE Driver)
To eliminate acoustic echo feedback and prevent system audio from playing directly out of your laptop speakers before being processed and delayed:
1. **Download VB-CABLE Driver:** [https://vb-audio.com/Cable/](https://vb-audio.com/Cable/) (Free driver).
2. Extract the ZIP file and run `VBCABLE_Setup_x64.exe` as **Administrator**.
3. Open Windows Sound Settings (`Win + I` &rarr; *System* &rarr; *Sound*):
   - Set **Default Output Device** to **CABLE Input (VB-Audio Virtual Cable)**.
4. All PC audio (browser, media players, games) now routes silently into the virtual cable.

### 3. Launch SyncSpeaker
```bash
python main.py
```
* The host dashboard will automatically start at `http://localhost:5000`.
* The terminal will output your local network URL and an ASCII QR code for connecting smartphones and mobile devices over Wi-Fi.

### 4. Acoustic Calibration (Voicemeeter-Style Delay Alignment)
To eliminate slapback echo caused by Bluetooth transmission buffers:
```bash
python measure_latency.py --calibrate --apply
```
This plays sub-millisecond logarithmic chirp sweeps through your outputs, measures air-gap transit times via your laptop microphone array, calculates delay offsets, and hot-reloads delays into the active audio engine on-the-fly!

---

## 🎛️ Dashboard & User Interface Features

- **🛡️ Audio Isolation & Setup Check:**
  - Real-time indicator displaying Default Audio Device, Virtual Cable Mode, and Original Sound Path status.
  - Automatically alerts you if direct sound output is active and provides step-by-step guidance.
- **⚡ Real-Time Latency & Sync Monitor:**
  - Rolling 60 FPS latency graph showing capture, buffering, and rendering timings.
  - **Acoustic Latency & Alignment Matrix:** Live table displaying applied software delays against measured physical acoustic air-gap latency from `latency_calibration_results.json`.
- **🎧 Per-Device Controls & Level Meters:**
  - Independent **Volume Slider (0-100%)** with live numeric readout and 50ms debounced network updates.
  - **Mute Toggle** with visual active mute badge styling.
  - **Delay Slider (0-500 ms)** with dual slider + numeric input (`+XX ms`).
  - **Horizontal Level Meter Bar:** Real-time peak level animation (`0-100%`) reflecting audio energy.
  - **6-State FSM Badges:** `Playing` (pulsing green), `Gated (Muted)` (amber), `Resetting` (blue), `Error` (red), `Idle` (gray).
  - **↺ Reset Button:** Recovers stuck hardware streams without restarting the server.
  - **🔊 Test Tone:** Plays an isolated 1-second 440 Hz beep to confirm physical audibility by ear.

---

## ⚖️ Honest Limitations & Engineering Trade-offs

1. **Physical Bluetooth Radio Latency (150 ms – 350 ms):**
   - Bluetooth A2DP audio endpoints incur unavoidable physical transmission delays caused by radio packet scheduling, OS packet packaging, and vendor hardware buffer chips (e.g. 180ms on JBL Tune 520BT, 220ms on boAt/Sony).
   - This delay occurs *inside the Bluetooth headphone hardware and firmware*; software cannot force a Bluetooth receiver to decode sound faster than its hardware allows.
2. **Alignment to the Slowest Device:**
   - To make multiple heterogeneous devices (e.g., wired laptop speaker + Bluetooth headphones) play in acoustic coherence, SyncSpeaker delays the faster endpoints:
     $$D_i = L_{\max} - L_i$$
   - For example, if Bluetooth headphones take 230ms and the laptop speaker takes 20ms, the engine delays the laptop speaker by $+210\text{ ms}$. Sound from all devices exits into the room at the exact same physical instant.
3. **Video Lip-Sync Considerations:**
   - Because system audio is held by $+210\text{ ms}$ to match the slowest Bluetooth device, dialog in videos may lag behind video frames by that amount if played directly.
   - **Remedy:** In media players like VLC or MPC-HC, press `J` or `K` to adjust audio delay by $-200\text{ ms}$, or use a browser extension like *Audio Delay* to align video frames with delayed acoustic playback.

---

## 🧪 Verification & Automated Testing

SyncSpeaker includes comprehensive automated verification suites:
```bash
# Validate UI JavaScript syntax
node -c web/script.js

# Test acoustic calibration & matched filtering
python measure_latency.py --check

# Test backend control endpoints & schema
python test_control_backend.py

# Test live delay offset adjustment under continuous WASAPI playback
python test_delay_offset_live.py
```

---

## 📜 License
Educational and Open-Source under the MIT License. Developed for the 5th Semester Multimedia & Audio Engineering Project.
