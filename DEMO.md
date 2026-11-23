# SyncSpeaker — 2-Minute Audience Demo Script

> **Objective:** Deliver a punchy, highly engaging, 120-second live demonstration proving multi-device audio streaming, zero-teardown instant gating, and sub-millisecond acoustic delay synchronization.
> **Presenters:** 1 Speaker / Presenter at the laptop dashboard, optional 1 Volunteer in the audience holding a smartphone or wearing headphones.

---

## ⏱️ Timeline & Cue Breakdown

```text
[0:00 - 0:25] 1. Hook & The Acoustic Nightmare
[0:25 - 0:50] 2. Setup Check & Audio Isolation (No Leaks, No Echo)
[0:50 - 1:20] 3. Multi-Output Routing & Zero-Teardown Gating
[1:20 - 1:45] 4. Acoustic Calibration & The "Aha!" Coherence Moment
[1:45 - 2:00] 5. Wrap-Up & Key Technical Achievements
```

---

### [0:00 - 0:25] 1. Hook & The Acoustic Nightmare

* **Action:** Start playing an upbeat track (e.g. pop/funk song or trailer) on Spotify or YouTube.
* **Spoken Script:**
  > *"Have you ever tried playing music across your laptop and two Bluetooth speakers at a party, or watching a movie in a dorm room with friends wearing different headphones? What happens?*
  > *Total chaos! One speaker lags by 200 milliseconds, another sounds muffled, and the whole room turns into a disorienting, hollow echo chamber. Windows won't let you route audio to multiple Bluetooth devices simultaneously, let alone synchronize them.*
  > *This is SyncSpeaker: a real-time, precision audio relay and multi-endpoint synchronization engine."*

---

### [0:25 - 0:50] 2. Setup Check & Audio Isolation

* **Action:** Point screen to the **"Audio Isolation & Setup Check"** card at the top of the dashboard.
* **Spoken Script:**
  > *"Before we touch a single output, look at our Audio Isolation card. Notice our indicators: Default Audio Device is set to VB-Audio CABLE Input, Virtual Cable Mode is Active, and Original Sound Path is Blocked: YES (Safe).*
  > *Why does this matter? By isolating system audio into a virtual loopback bridge, our laptop speakers don't blast the raw sound ahead of time. We eliminate acoustic feedback loops before they can even start, giving us full digital control over every single sample."*

---

### [0:50 - 1:20] 3. Multi-Output Routing & Zero-Teardown Gating

* **Action:** Scroll down to the **Multi-Output Manager**. Turn ON both the internal laptop speaker and the Bluetooth headphones (`ZEB-DUKE PRO` or `JBL Tune 520BT`). Show the live green `Playing` FSM badges and animated horizontal level meters.
* **Spoken Script:**
  > *"Here in our Multi-Output Manager, you can see all our real Windows WASAPI endpoints. Notice the horizontal meter bars animating peak levels in real time.*
  > *Now watch this: when I toggle an output OFF..."*
* **Action:** Click toggle switch on one of the Bluetooth devices.
* **Spoken Script:**
  > *"...it transitions instantly to 'Gated (Muted)' in 2.8 milliseconds! We don't terminate or recreate the PortAudio stream. We apply a smooth 15-millisecond half-cosine fade down to silence while keeping the hardware DAC and Bluetooth radio stream warm.*
  > *When I toggle it back ON, it fades up seamlessly without audio glitches, driver crashes, or spin-up delays."*

---

### [1:20 - 1:45] 4. Acoustic Calibration & The "Aha!" Coherence Moment

* **Action:** Set the Laptop Speaker delay slider to `0 ms` and Bluetooth to `0 ms`. Let the audience hear the audible slapback echo between the fast wired speaker and the delayed Bluetooth radio.
* **Spoken Script:**
  > *"Listen closely right now. Do you hear that slapback echo? That's the physical 210-millisecond Bluetooth buffer delay in action. Human ears can detect an echo as small as 5 milliseconds; 210 milliseconds makes music unlistenable.*
  > *Now, watch what happens when we calibrate."*
* **Action:** Open terminal or click "Run Acoustic Calibration" and execute:
  ```bash
  python measure_latency.py --calibrate --apply
  ```
* **Audio Cue:** The laptop outputs a quick chirp pulse sweep ($250\text{ Hz} \to 7500\text{ Hz}$), recorded by the internal laptop microphone array.
* **Action:** Show the console output table and the live UI **Acoustic Latency & Alignment Matrix** refreshing to show:
  - `JBL Tune 520BT (Bluetooth)`: Measured $228.2\text{ ms} \to \text{Slowest Reference (0 ms)}$
  - `Realtek Laptop Speaker`: Measured $18.2\text{ ms} \to \text{Applied Delay: } +210.0\text{ ms}$
* **Spoken Script:**
  > *"Using Hilbert-transform matched filtering, our chirp detector pinpointed the exact arrival time of each speaker with sub-millisecond precision. It identified the Bluetooth headphones as the slowest endpoint at 228 milliseconds, calculated a +210 millisecond compensation offset for our laptop speaker, and hot-reloaded our ring buffers live without stopping music.*
  > *Listen to the room now..."*
* **Audio Cue:** The echo is 100% gone! Both speakers play in tight, acoustic phase alignment as one unified sound wavefront.

---

### [1:45 - 2:00] 5. Wrap-Up & Key Technical Achievements

* **Action:** Pull out a smartphone connected to `http://<IP>:5000` showing the synchronized Web Audio playback and live VU meter.
* **Spoken Script:**
  > *"Whether it's wired laptop speakers, two simultaneous Bluetooth headphones, or five smartphones in the crowd over Wi-Fi, SyncSpeaker unifies them into a synchronized surround array.*
  > *No proprietary hardware, no expensive transmitters—just pure software engineering: WASAPI shared mode, zero-teardown cosine gating, adaptive micro-resampling drift compensation, and acoustic matched filtering.*
  > *Thank you! We're ready for your questions."*

---

## 💡 Presenter Cheat Sheet & Backup Tips

| Scenario | Presenter Response / Action |
|---|---|
| **Audience can't hear phone** | Ensure phone screen was tapped once to bypass mobile browser autoplay audio policy. |
| **Bluetooth disconnects** | Click the **↺ Reset** button on that device card to quiesce and recover the WASAPI stream. |
| **Microphone is noisy** | `measure_latency.py` includes automatic MAD outlier rejection across iterations; keep quiet during the 1-second chirp sweep. |
| **Wi-Fi isolation on campus** | Connect host laptop and mobile phones to the same mobile hotspot. |
