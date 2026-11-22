# SyncSpeaker Control API & Output Pipeline Audit

**Author:** Agent C ("control-api-auditor")  
**Target Subsystems:** `audio_outputs.py`, `server.py`, `bluetooth_manager.py`, `web/script.js`, `web/index.html`  
**Host Environment:** Windows 11 Home (x64), HP Victus 15-fa1xxx, Intel SST + Realtek ALC245 + Bluetooth A2DP  
**Date:** November 2026  

---

## 1. Executive Summary & Root Cause Analysis

### The Problem
Audio plays successfully across physical output endpoints (via the loopback feeder and WASAPI OutputStream callbacks), but the **Bluetooth & Multi-Output** tab in the web interface displays no live per-device status or controls. The user sees static placeholder text (`Loading Windows audio endpoints…` and `Loading paired Bluetooth devices…`), and cannot adjust per-device on/off, volume, mute, or delay.

### Primary Root Causes (Why the UI is Broken)

1. **Fatal Parse-Time Syntax Error in `web/script.js` (Line 2905):**
   - **File & Line:** `web/script.js:2904-2908`
   ```javascript
   Toast.show('Outputs', 'All outputs disabled.', 'info');
         await post({ id: c.dataset.id, selected: false });
       }
       Toast.show('Outputs', 'All outputs disabled.', 'info');
     });
   ```
   - **Impact:** An orphaned code fragment containing `await post(...)` sits outside any async function or module top-level scope. When Chrome / Safari / Firefox / Node (`node -c web/script.js`) parses the file, the browser engine throws an uncaught **`SyntaxError: await is only valid in async functions`**.
   - **Consequence:** Because script execution halts at parse time, **zero JavaScript executes**. `init()` is never called, `loadPhysicalOutputs()` never runs, `BluetoothManagerUI.load()` never runs, WebSocket events are never bound, and the UI remains permanently frozen on the initial fallback HTML placeholders.

2. **Fatal Runtime ReferenceError in `BluetoothManagerUI.load()` (`web/script.js:2408`):**
   - **File & Line:** `web/script.js:2408-2410`
   ```javascript
   if (battTag) {
     metaHtml += battTag;
   }
   ```
   - **Impact:** The variable `battTag` was never declared or initialized in `BluetoothManagerUI.load()`.
   - **Consequence:** Even if the syntax error at line 2905 is bypassed, the very first attempt to render paired Bluetooth devices immediately throws `Uncaught ReferenceError: battTag is not defined`, crashing the device rendering loop.

3. **Missing Push Notifications & Asynchronous State Synchronization in `server.py`:**
   - **File & Line:** `server.py:270-290, 330-352, 736-749`
   - **Impact:** When device parameters are modified via `/api/audio_outputs/configure`, when Bluetooth devices connect/disconnect, or when live streaming begins/ends (`start_live_routing()`), `server.py` **never emits any Socket.IO event** (such as `audio_outputs_updated` or `device_state_changed`) to connected clients.
   - **Consequence:** The frontend relies on an 8-second destructive polling timer (`setInterval`, line 2965) that invokes `list.replaceChildren()` (line 2574), destroying and recreating all DOM cards. This causes active slider interactions, focus states, and numeric inputs to be abruptly wiped out.

4. **Flawed Delay Compensation in `AudioDeviceStream._update_offset()` (`audio_outputs.py:63-72`):**
   - **File & Line:** `audio_outputs.py:63-72, 199-207`
   ```python
   def _update_offset(self, offset_ms):
       self.offset_ms = max(0.0, min(500.0, float(offset_ms)))
       self.delay_frames_remaining = int((self.offset_ms / 1000.0) * self.target_samplerate)
   ```
   - **Impact:** When a user modifies delay on an active stream, `_update_offset` assigns `delay_frames_remaining` the *absolute* number of frames for `offset_ms`. In the callback (line 201), the stream outputs silence until `delay_frames_remaining` reaches 0. Meanwhile, input chunks continue accumulating in `self.buffer`.
   - **Consequence:**
     - When *increasing* delay (e.g. 50ms -> 150ms), it adds 150ms of silence rather than the 100ms delta.
     - When *decreasing* delay (e.g. 200ms -> 50ms), it does **not** discard frames; instead, it outputs 50ms *more* silence, perversely **increasing** delay rather than decreasing it.
     - When a stream is stopped and reopened, `open()` does not re-initialize `delay_frames_remaining`, causing configured offsets to be lost on restart.

5. **Uninitialized Bluetooth Manager State Leading to Device Misclassification:**
   - **File & Line:** `bluetooth_manager.py:182`, `audio_outputs.py:492`
   - **Impact:** `BluetoothManager.__init__` leaves `self.paired_devices = []`. `MultiOutputEngine.devices()` calls `bluetooth_mgr.get_state()` instead of `refresh()`.
   - **Consequence:** On cold server start, `paired_devices` is empty. WASAPI Bluetooth headphones without generic "bluetooth" in their name (e.g. `Headphones (ZEB-DUKE PRO)`) fail matching in `devices()` (line 518) and get incorrectly categorized as `"Wired"`, stripping connection status and battery percentages.

6. **Unbounded Volume Slider Dragging Flooding Disk I/O & PortAudio Enumeration:**
   - **File & Line:** `web/script.js:2730-2736`, `audio_outputs.py:563-612`
   - **Impact:** `output-volume` on each device card lacks debouncing and issues `fetch('/api/audio_outputs/configure')` on every mouse drag event. Each configure call synchronously invokes `self._save_config()` (disk write) and `self.state()` -> `self.devices()` -> `sd.query_devices()` (PortAudio enumeration), creating server thread lockups and audio stutter.

---

## 2. End-to-End Control Pipeline Map

```
[Web UI Card in web/index.html]
         │
         ▼
[Frontend Event Handler in web/script.js]
  • Toggle:   selectChk.onchange    (L2719)
  • Volume:   volSlider.oninput     (L2732)  <-- No debounce!
  • Mute:     muteBtn.onclick       (L2740)
  • Delay:    offsetSlider.oninput  (L2767)  <-- 200ms debounce
  • Test:     testBtn.onclick       (L2775)
         │
         ▼  (HTTP POST /api/audio_outputs/configure or /test)
[Flask Router in server.py]
  • /api/audio_outputs/configure    (L282-290)
  • /api/audio_outputs/test         (L291-302)
         │
         ▼
[MultiOutputEngine in audio_outputs.py]
  • configure(body)                 (L563-612)
  • test(ident)                     (L807-869)
  • _open_stream_for_device(ident)  (L614-662)
         │
         ▼
[AudioDeviceStream in audio_outputs.py]
  • _update_offset(offset_ms)       (L63-72)   <-- Flawed silence calculation
  • stream callback                 (L154-255) <-- Reads gain: vol * master_vol
  • in_queue / worker_thread        (L73-132)  <-- Dedicated per-device queue
         │
         ▼
[Windows WASAPI Endpoint via sounddevice.OutputStream]
  • Index 18: Realtek Internal Speakers (48.0 kHz)
  • Index 19: FxSound Audio Enhancer    (48.0 kHz)
  • Index 20: ZEB-DUKE PRO Bluetooth    (44.1 kHz)
  • Index 21: JBL Tune 520BT Bluetooth  (44.1 kHz)
```

---

## 3. Comprehensive Audit Matrix

| UI Control / Action | Frontend Caller (file:line) | Route / Socket Event | Backend Handler (file:line) | Works? (Confirmed / Broken / Missing) | Defect Details |
|---|---|---|---|---|---|
| **Script Initialization & UI Load** | `web/script.js:2995` (`init()`) | `GET /api/audio_outputs`, `GET /api/bluetooth/devices` | `server.py:270`, `server.py:324` | **Broken (Fatal)** | Syntax error at `web/script.js:2905` prevents script parsing; `init()` never runs. HTML stays on static fallback text. |
| **Bluetooth Paired Device Render** | `web/script.js:2382` (`BluetoothManagerUI.load`) | `GET /api/bluetooth/devices` | `server.py:324` (`api_bluetooth_devices`) | **Broken (Fatal)** | Throws `ReferenceError: battTag is not defined` at `web/script.js:2408`. |
| **Device Enable / Disable (Toggle)** | `web/script.js:2719` (`selectChk.onchange`) | `POST /api/audio_outputs/configure` | `server.py:282` -> `audio_outputs.py:563` (`configure`) | **Broken (UI Blocked + Silent)** | Blocked by syntax error. In backend: if routing is live, opening stream happens asynchronously, but no WebSocket event broadcasts the new state to other clients. |
| **Select All Outputs** | `web/script.js:2880` (`#select-all-outputs`) | `POST /api/audio_outputs/configure` | `server.py:282` -> `audio_outputs.py:563` | **Broken** | Blocked by syntax error. Issues serial POST requests per device instead of a single batch call. |
| **Deselect All Outputs** | `web/script.js:2893` (`#deselect-all-outputs`) | `POST /api/audio_outputs/configure` | `server.py:282` -> `audio_outputs.py:563` | **Broken (Syntax Crash)** | Contains duplicate corrupted trailing block at `web/script.js:2905` that breaks JavaScript file compilation. |
| **Per-Device Volume Slider (0-100%)** | `web/script.js:2732` (`volSlider.oninput`) | `POST /api/audio_outputs/configure` | `server.py:282` -> `audio_outputs.py:563` | **Broken** | Blocked by syntax error. In backend: no debouncing; drags flood server with disk writes (`_save_config`) and PortAudio queries (`sd.query_devices`). |
| **Per-Device Mute Toggle** | `web/script.js:2740` (`muteBtn.onclick`) | `POST /api/audio_outputs/configure` | `server.py:282` -> `audio_outputs.py:563` | **Broken** | Blocked by syntax error. Backend modifies `self.cfg["muted"]` directly without holding stream lock (race condition with audio callback thread). |
| **Delay Offset Slider & Numeric Input (0-500 ms)** | `web/script.js:2767` (`offsetSlider.oninput`), `L2768` (`offsetInput.onchange`) | `POST /api/audio_outputs/configure` | `server.py:282` -> `audio_outputs.py:63` (`_update_offset`) | **Broken (Logic Flaw)** | Blocked by syntax error. Backend calculates absolute silence instead of delta; reducing delay adds silence, increasing latency. Configured offset is lost on stream restart. |
| **Test Tone Button (🔊 Test Tone)** | `web/script.js:2775` (`testBtn.onclick`) | `POST /api/audio_outputs/test` | `server.py:291` -> `audio_outputs.py:807` (`test`) | **Broken (UI Blocked)** | Blocked by syntax error. Backend logic `audio_outputs.py:807` works correctly in isolation, but UI button never attaches. |
| **Solo Play Button (Solo Play)** | `web/script.js:2823` (`output-play-one.onclick`) | `POST /api/output_play` | `server.py:317` -> `audio_outputs.py:723` (`play`) | **Broken (UI Blocked)** | Blocked by syntax error. |
| **Master Volume Slider** | `web/script.js:2872` (`#master-volume.oninput`) | `POST /api/audio_outputs/configure` | `server.py:282` -> `audio_outputs.py:570` | **Broken** | Blocked by syntax error. No debounce; floods disk write and device enumeration. |
| **Master Mute Checkbox** | `web/script.js:2877` (`#master-mute.onchange`) | `POST /api/audio_outputs/configure` | `server.py:282` -> `audio_outputs.py:572` | **Broken** | Blocked by syntax error. |
| **Acoustic Feedback Warning Banner** | `web/script.js:2522` (`checkFeedbackLoopWarning`) | Client-side comparison | `bluetooth_manager.py:108` (`get_loopback_source_info`) | **Broken** | Blocked by syntax error. `audio_outputs.py:539` fails to return `is_loopback_source` from backend; frontend relies on crude substring matching. |
| **Live Device Latency & Underruns Reporting** | `web/script.js:2611` | `GET /api/audio_outputs` vs `GET /api/latency` | `audio_outputs.py:893` (`get_latency_matrix`) | **Missing (Tab Disconnect)** | Output device cards only read latency on initial load (`Playback Inactive`) and 8s polling. Never updated via Socket.IO or tied to 1.5s latency monitor updates. |
| **Bluetooth Nearby Scan** | `web/script.js:2496` (`BluetoothManagerUI.scan`) | `POST /api/bluetooth/scan` | `server.py:353` -> `bluetooth_manager.py:402` | **Broken (UI Blocked)** | Blocked by syntax error. Backend PowerShell scanning logic is valid. |
| **Bluetooth Connect Action** | `web/script.js:2427` (`.btn-bt-connect`) | `POST /api/bluetooth/connect` | `server.py:330` -> `bluetooth_manager.py:460` | **Broken (UI Blocked)** | Blocked by syntax error. Backend connects via PnP, but does not emit a Socket.IO push event to update the UI immediately. |
| **Bluetooth Disconnect Action** | `web/script.js:2444` (`.btn-bt-disconnect`) | `POST /api/bluetooth/disconnect` | `server.py:342` -> `bluetooth_manager.py:494` | **Broken (UI Blocked)** | Blocked by syntax error. |
| **Auto-Align Delay Calibration** | `web/script.js:2349` (`autoCalibrate`) | `POST /api/output_devices` | `server.py:270` -> `audio_outputs.py:563` | **Broken** | Blocked by syntax error. Inconsistent route naming (`/api/output_devices` vs `/api/audio_outputs/configure`). |

---

## 4. Deep Inspection of Identified Deficiencies

### A. Device Identifier Inconsistencies & Instability
- **Composite Key Generation:**
  In `audio_outputs.py:506`:
  ```python
  ident = f"{d['hostapi']}:{i}:{name}" # e.g. "2:18:Speaker (2- Realtek(R) Audio)"
  ```
- **The Defect:**
  1. The integer index `i` is the PortAudio device index. On Windows, PortAudio indices are **volatile**: whenever a Bluetooth headset connects or disconnects, or when an AUX jack is plugged in, PortAudio indices shift.
  2. When `/api/audio_outputs/configure` receives `ident`, `_open_stream_for_device` splits on the first two colons (`parts = ident.split(":", 2)`) and uses `idx = int(parts[1])` to open the stream via `sd.OutputStream(device=idx)`.
  3. If device indices shifted, `idx` now points to a completely different device (e.g. internal speaker instead of Bluetooth headphones) or raises `ValueError: device index out of range`.
  4. In `audio_outputs.py:509-512`, fallback lookup uses `k.endswith(f":{name}")`, demonstrating that the engine itself acknowledges that the index component is unreliable.
- **Remediation Required:**
  Devices must be keyed by persistent endpoint GUID / instance ID (or canonical name + host API), with PortAudio index resolved dynamically at the moment of stream initialization.

### B. Mismatched Property Names: `sync_offset_ms` vs `offset_ms`
- In `audio_outputs.py:556` (`devices()`):
  ```python
  "sync_offset_ms": float(cfg.get("offset_ms", 0.0))
  ```
  The endpoint returns `sync_offset_ms`, but **not** `offset_ms`.
- In `audio_outputs.py:581` (`configure()`):
  ```python
  for key in ("selected", "volume", "muted", "offset_ms"):
  ```
  The endpoint expects `offset_ms`.
- In `web/script.js:2640`:
  ```javascript
  const offsetVal = Math.max(0, Math.min(500, Number(d.offset_ms !== undefined ? d.offset_ms : (d.sync_offset_ms || 0))));
  ```
  Frontend has to defensively handle both property names.
- **Remediation Required:** Standardize on `offset_ms` across all payloads and models, providing `sync_offset_ms` only as a backward-compatible alias.

### C. Missing Hardware & Acoustic Metadata in `MultiOutputEngine.devices()`
Agent E enhanced `bluetooth_manager.py` to produce:
1. `is_aux_coupled`: True for Realtek internal speakers / 3.5mm jack.
2. `hardware_note`: Explaining that AUX mechanically cuts off internal speakers.
3. `is_loopback_source`: True if the endpoint matches the current loopback capture device.
However, `audio_outputs.py:539-558` completely omitted these fields from `result.append({...})`. As a result, the UI had to guess loopback status via fragile string operations.

### D. Concurrency & State Invalidation during Polling
1. In `web/script.js:2965`:
   ```javascript
   setInterval(() => {
     loadPhysicalOutputs();
     BluetoothManagerUI.load();
   }, 8000);
   ```
2. When `loadPhysicalOutputs()` runs, line 2574 executes:
   ```javascript
   list.replaceChildren();
   ```
   This wipes out all cards, inputs, and active sliders. If a user is dragging a slider, the DOM element disappears from under their mouse cursor.
3. If an input is changed, the 200ms debounce timer triggers `updateConfig()`, which receives the entire state from the server and does not update other UI components reactively.

---

## 5. Phase 2 Target API Contracts & Data Schemas

For **Agent F (Backend)** and **Agent G (Frontend)** in Phase 2, the following unified contract must be implemented.

### A. REST Endpoints Contract

#### 1. `GET /api/audio_outputs`
Returns the full list of physical Windows playback endpoints with live status, latency metrics, and hardware annotations.

**Response Schema (`200 OK`):**
```json
{
  "success": true,
  "playing": true,
  "is_live_routing": true,
  "is_file_playing": false,
  "master_volume": 1.0,
  "master_muted": false,
  "profile": "balanced",
  "devices": [
    {
      "id": "2:18:Speaker (2- Realtek(R) Audio)",
      "name": "Speaker (2- Realtek(R) Audio)",
      "instance_id": "SWD\\MMDEVAPI\\{0.0.0.00000000}.{06291FF4-1FE9-44E9-97D7-9D5DCF2D23BC}",
      "host_api": "Windows WASAPI",
      "category": "Internal speakers",
      "available": true,
      "connected": true,
      "battery_percent": null,
      "selected": true,
      "volume": 0.8,
      "muted": false,
      "offset_ms": 0.0,
      "sync_offset_ms": 0.0,
      "channels": 2,
      "default_sample_rate": 48000,
      "is_default": false,
      "is_aux_coupled": true,
      "hardware_note": "Hardware limitation: On this laptop, plugging in AUX physically mutes the built-in laptop speakers.",
      "is_loopback_source": false,
      "verified": true,
      "audible": true,
      "verification_status": "verified",
      "playback": "playing",
      "latency": {
        "current_ms": 24.5,
        "min_ms": 21.0,
        "avg_ms": 23.8,
        "max_ms": 27.2,
        "jitter_ms": 0.8,
        "capture_ms": 10.0,
        "processing_ms": 0.5,
        "buffering_ms": 4.0,
        "output_render_ms": 10.0,
        "underruns": 0,
        "overruns": 0,
        "status": "Excellent"
      },
      "error": null
    }
  ],
  "groups": {},
  "errors": {}
}
```

#### 2. `POST /api/audio_outputs/configure`
Configures a single device or global engine master controls. Must accept partial updates without requiring all fields.

**Request Schema:**
```json
{
  "id": "2:18:Speaker (2- Realtek(R) Audio)",
  "selected": true,
  "volume": 0.85,
  "muted": false,
  "offset_ms": 120.0,
  "master_volume": 1.0,
  "master_muted": false,
  "profile": "balanced"
}
```

**Response Schema (`200 OK`):**
Returns the enriched engine state (identical to `GET /api/audio_outputs`).  
**Side Effect:** Immediately broadcasts `audio_outputs_updated` over Socket.IO.

#### 3. `POST /api/audio_outputs/test`
Generates a 1.2-second 440 Hz test tone exclusively on the target endpoint.

**Request Schema:**
```json
{
  "id": "2:20:Headphones (ZEB-DUKE PRO)"
}
```

**Response Schema (`200 OK` or `400/500`):**
```json
{
  "success": true,
  "id": "2:20:Headphones (ZEB-DUKE PRO)",
  "message": "Test tone completed successfully",
  "error": null
}
```

#### 4. `POST /api/bluetooth/connect` & `POST /api/bluetooth/disconnect`
Connects or disconnects a paired Bluetooth device and updates associated audio endpoints.

**Request Schema:**
```json
{
  "device": "ZEB-DUKE PRO"
}
```

**Response Schema (`200 OK`):**
```json
{
  "success": true,
  "message": "'ZEB-DUKE PRO' connected successfully.",
  "device": { ... }
}
```
**Side Effect:** Immediately broadcasts `bluetooth_devices_updated` and `audio_outputs_updated` over Socket.IO.

---

### B. Socket.IO Real-Time Push Events Contract

To eliminate DOM-destroying polling and provide instant UI synchronization across multiple tabs and devices:

| Event Name | Direction | Payload Schema | Trigger Condition |
|---|---|---|---|
| `audio_outputs_updated` | Server -> Client | Full state matching `GET /api/audio_outputs` | Any endpoint configured, live routing started/stopped, or stream opened/closed. |
| `audio_device_state_changed` | Server -> Client | `{"id": string, "playback": "playing" \| "stopped", "latency": object, "error": string \| null}` | Callback underrun, stream startup spin-up complete, or error. |
| `bluetooth_devices_updated` | Server -> Client | Full state matching `GET /api/bluetooth/devices` | Connection state transition, pairing completed, or scan finished. |
| `audio_device_error` | Server -> Client | `{"id": string, "error": string}` | Audio device open failure or callback abort. |

---

## 6. Implementation Checklist for Phase 2

### Agent F (Backend Developer)
1. **Fix Delay Frame Delta Logic in `audio_outputs.py`:**
   - In `AudioDeviceStream._update_offset(offset_ms)`: compute `delta_ms = new_offset - old_offset`.
   - If `delta_ms > 0`: add `int((delta_ms / 1000.0) * target_samplerate)` to `self.delay_frames_remaining`.
   - If `delta_ms < 0`: drop `int((abs(delta_ms) / 1000.0) * target_samplerate)` frames from `self.buffer` while holding `self.lock`.
   - In `AudioDeviceStream.open()`: ensure `self.delay_frames_remaining` is re-initialized to `int((self.offset_ms / 1000.0) * self.target_samplerate)` on every startup.
2. **Eliminate Concurrency Bottleneck in `MultiOutputEngine.configure()`:**
   - Add debounced or asynchronous config persistence (`_save_config`) so rapid slider drags do not stall the audio thread with synchronous disk I/O.
   - Decouple `sd.query_devices()` from `configure()` returns; use cached device list unless endpoint topology changed.
3. **Populate Metadata in `MultiOutputEngine.devices()`:**
   - Inject `is_aux_coupled`, `hardware_note`, and `is_loopback_source` from `bluetooth_manager` into every device dictionary.
   - Return both `offset_ms` and `sync_offset_ms` for compatibility.
4. **Broadcast State Events in `server.py`:**
   - In `api_audio_outputs_configure()`, `start_live_stream()`, `stop_live_stream()`, and Bluetooth connect/disconnect handlers: emit `socketio.emit("audio_outputs_updated", enrich_state_with_verification(output_engine.state()))`.

### Agent G (Frontend Developer)
1. **Fix Syntax Error & ReferenceError in `web/script.js`:**
   - Remove the stray code block at lines 2905-2908 (`await post({ id: c.dataset.id, selected: false }); ...`).
   - Define `battTag` at line 2408 in `BluetoothManagerUI.load()`:
     ```javascript
     const battTag = (d.battery_percent !== null && d.battery_percent !== undefined) ?
       `<span class="bt-battery-pill">🔋 ${d.battery_percent}%</span>` : '';
     ```
2. **Debounce Volume & Master Sliders:**
   - Wrap `output-volume` in a 100ms debounce timer (identical to `offsetSlider`).
   - Wrap `master-volume` in a 100ms debounce timer.
3. **Smart DOM Card Patching (Eliminate `list.replaceChildren()` Jitter):**
   - Update existing `.audio-output-card` elements in place by dataset ID instead of destroying and rebuilding the DOM tree on every poll.
   - Listen to Socket.IO `audio_outputs_updated` to smoothly update volume sliders, mute buttons, and error badges without losing user focus.
4. **Subscribe to Real-Time Latency & State:**
   - Update per-card latency badges (`.status-pill`) whenever `LatencyEngine.update()` receives fresh metrics from `/api/latency`.
