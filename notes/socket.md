# Socket.IO Connection & Telemetry Diagnostic Report

**Date:** 2026-11-23  
**Investigator:** Agent A (`socket-debugger`)  
**Scope:** Root cause analysis for browser staying on `"Connecting..."`, header IP showing `"---.---.---.---"`, connected devices count showing `0`, System Telemetry status showing `"Connecting"`, and Latency Monitor showing `"Collecting live audio engine timing telemetry..."` indefinitely.

---

## 1. Executive Summary

The primary blocker causing the browser to stay in `"Connecting..."` and display initial placeholder values indefinitely is **NOT** a network failure, port block, or protocol mismatch. 

**Root Cause #1 (Fatal Blocker):** A JavaScript `SyntaxError` at line 2905 in [web/script.js](file:///D:/Ranjith(backup)/New%20folder/backup/backup/5th%20Sem/proj/a.relay/web/script.js#L2905-L2908) caused by an orphaned, duplicate snippet containing `await` outside of an async function. This prevented `script.js` from parsing at all in the browser engine (`Uncaught SyntaxError: await is only valid in async functions and the top level bodies of modules`). As a result, the global `STATE` object was never initialized, the DOM event listeners were never registered, and `WSManager.connect()` was never executed. The DOM remained frozen on the initial hardcoded HTML values found in [web/index.html](file:///D:/Ranjith(backup)/New%20folder/backup/backup/5th%20Sem/proj/a.relay/web/index.html).

Once this syntax error was isolated and removed in a headless Chromium/Edge CDP reproduction test, the browser immediately established the Socket.IO connection, transitioned from `"Connecting…"` to `"Online (Connected)"`, resolved the IP to `127.0.0.1`, incremented connected devices to `1`, set System Telemetry status to `"Active"`, and rendered live audio latency telemetry graphs and cards.

In addition to this fatal blocker, four secondary architectural vulnerabilities were identified in the Socket.IO transport and handshake lifecycle.

---

## 2. Ranked Root Causes

### [CRITICAL] Root Cause 1: Fatal JavaScript SyntaxError in `web/script.js` (Lines 2905–2908)
- **Location:** [web/script.js#L2893-L2908](file:///D:/Ranjith(backup)/New%20folder/backup/backup/5th%20Sem/proj/a.relay/web/script.js#L2893-L2908)
- **Causation:** In [web/script.js](file:///D:/Ranjith(backup)/New%20folder/backup/backup/5th%20Sem/proj/a.relay/web/script.js#L2893-L2908), an orphan fragment of code was left immediately following the event listener for `deselect-all-outputs`:
  ```javascript
  2893:   document.getElementById('deselect-all-outputs')?.addEventListener('click', async () => {
  2894:     for (const c of document.querySelectorAll('.audio-output-card')) {
  2895:       const chk = c.querySelector('.output-select');
  2896:       if (chk) chk.checked = false;
  2897:       await post({ id: c.dataset.id, selected: false });
  2898:     }
  2899:     if (STATE.lastOutputDevices) {
  2900:       STATE.lastOutputDevices.forEach(d => d.selected = false);
  2901:     }
  2902:     checkFeedbackLoopWarning(STATE.lastOutputDevices);
  2903:     Toast.show('Outputs', 'All outputs disabled.', 'info');
  2904:   });
  2905:       await post({ id: c.dataset.id, selected: false });
  2906:     }
  2907:     Toast.show('Outputs', 'All outputs disabled.', 'info');
  2908:   });
  ```
- **Impact:** Lines 2905–2908 are outside any enclosing function. Line 2905 invokes `await` in the synchronous scope of `initPhysicalOutputControls()`. The browser V8 JavaScript engine rejects the script at compile/parse time:
  `Uncaught SyntaxError: await is only valid in async functions and the top level bodies of modules`
- **Why this explains every observed symptom:**
  1. `conn-label` displays `"Connecting…"`: Set statically in [web/index.html#L106](file:///D:/Ranjith(backup)/New%20folder/backup/backup/5th%20Sem/proj/a.relay/web/index.html#L106).
  2. `current-ip` displays `"---.---.---.---"`: Set statically in [web/index.html#L115](file:///D:/Ranjith(backup)/New%20folder/backup/backup/5th%20Sem/proj/a.relay/web/index.html#L115). It is only ever populated by `_extractServerInfo()` called on socket connect ([web/script.js#L954](file:///D:/Ranjith(backup)/New%20folder/backup/backup/5th%20Sem/proj/a.relay/web/script.js#L954)).
  3. `device-count-display` displays `"0"`: Set statically in [web/index.html#L125](file:///D:/Ranjith(backup)/New%20folder/backup/backup/5th%20Sem/proj/a.relay/web/index.html#L125).
  4. `quick-conn-status` displays `"Connecting"`: Set statically in [web/index.html#L690](file:///D:/Ranjith(backup)/New%20folder/backup/backup/5th%20Sem/proj/a.relay/web/index.html#L690).
  5. `latency-devices-grid` displays `"Collecting live audio engine timing telemetry…"`: Set statically in [web/index.html#L192](file:///D:/Ranjith(backup)/New%20folder/backup/backup/5th%20Sem/proj/a.relay/web/index.html#L192).

---

### [HIGH] Root Cause 2: Reconnection Anti-Pattern & Socket Leaks in `web/script.js`
- **Location:** [web/script.js#L934-L943](file:///D:/Ranjith(backup)/New%20folder/backup/backup/5th%20Sem/proj/a.relay/web/script.js#L934-L943) and [web/script.js#L1156-L1169](file:///D:/Ranjith(backup)/New%20folder/backup/backup/5th%20Sem/proj/a.relay/web/script.js#L1156-L1169)
- **Causation:**
  ```javascript
  934:       STATE.socket = io(serverUrl, {
  935:         reconnection: false,
  936:         timeout: 5000,
  937:         transports: ['websocket', 'polling']
  938:       });
  939:       _registerEvents();
  ```
  `reconnection: false` disables Socket.IO's built-in reconnection management. Instead, on `connect_error` or `disconnect`, custom logic `_scheduleReconnect()` calls `connect()` again after a timer.
- **Impact:**
  1. Each reconnect creates a new `io(...)` manager instance without explicitly closing or destroying `STATE.socket`.
  2. Each reconnect invokes `_registerEvents()` on the new socket object, accumulating duplicate listeners.
  3. If transient network hiccups occur, multiple overlapping connection attempts fight each other.

---

### [MEDIUM] Root Cause 3: Synchronous Audio Hardware Enumeration Delay inside Handshake
- **Location:** [server.py#L515](file:///D:/Ranjith(backup)/New%20folder/backup/backup/5th%20Sem/proj/a.relay/server.py#L515) in `@socketio.on("connect")`
- **Causation:**
  ```python
  464: @socketio.on("connect")
  465: def connected():
  ...
  509:     emit("sync_state", {
  ...
  515:         "audio_devices": get_available_loopback_devices(),
  ...
  520:     })
  ```
  Inside `get_available_loopback_devices()` ([server.py#L61-L85](file:///D:/Ranjith(backup)/New%20folder/backup/backup/5th%20Sem/proj/a.relay/server.py#L61-L85)), `sc.all_microphones(include_loopback=True)` is called synchronously on every client connection.
- **Evidence:** Benchmark test of `get_available_loopback_devices()` took **1.343 seconds** of synchronous blocking time during connection handshake before the server can return the `sync_state` packet to the client. If audio drivers take longer or are busy, this risks hitting the client's 5000ms timeout.

---

### [MEDIUM] Root Cause 4: Polling Transport Incompatibility on Werkzeug 3.1.8
- **Location:** [server.py#L24](file:///D:/Ranjith(backup)/New%20folder/backup/backup/5th%20Sem/proj/a.relay/server.py#L24) and [server.py#L862-L868](file:///D:/Ranjith(backup)/New%20folder/backup/backup/5th%20Sem/proj/a.relay/server.py#L862-L868)
- **Causation:** `server.py` runs `socketio = SocketIO(app, async_mode="threading")` under Werkzeug development server (`allow_unsafe_werkzeug=True`). With `simple-websocket 1.1.0` installed, direct WebSocket connections (`transport=websocket`) are upgraded cleanly. However, when HTTP long-polling (`transport=polling`) requests hit Werkzeug 3.1.8, the WSGI handler triggers:
  `AssertionError: write() before start_response` in `werkzeug/serving.py:262`.
- **Impact:** If WebSocket transport fails on a restrictive Wi-Fi network, the client attempts polling fallback. On Werkzeug 3.1.8, polling POST requests fail with HTTP 500 errors.

---

### [LOW] Root Cause 5: Pre-filled Localhost Settings Form Trap for Mobile Clients
- **Location:** [web/index.html#L716](file:///D:/Ranjith(backup)/New%20folder/backup/backup/5th%20Sem/proj/a.relay/web/index.html#L716) and [web/script.js#L920-L924](file:///D:/Ranjith(backup)/New%20folder/backup/backup/5th%20Sem/proj/a.relay/web/script.js#L920-L924)
- **Causation:**
  [web/index.html#L716](file:///D:/Ranjith(backup)/New%20folder/backup/backup/5th%20Sem/proj/a.relay/web/index.html#L716) contains:
  `<input type="url" id="settings-ws-address" class="settings-input" value="http://localhost:5000" ...>`
  And [web/script.js#L921](file:///D:/Ranjith(backup)/New%20folder/backup/backup/5th%20Sem/proj/a.relay/web/script.js#L921) checks:
  `const saved = Settings.load(); if (saved && saved.wsAddress) return saved.wsAddress;`
- **Impact:** If a user opens the web page on a mobile device and submits the connection settings form, `http://localhost:5000` is saved to `localStorage` under `syncspeaker_settings_v3`. On subsequent reloads, the phone attempts to connect to `127.0.0.1:5000` on the phone itself instead of the host laptop's IP, failing indefinitely.

---

## 3. Package & Version Matrix

| Component | Installed Version | Client Version | Protocol Match? | Status |
| :--- | :--- | :--- | :--- | :--- |
| **Flask-SocketIO** | 5.6.1 | — | N/A | OK |
| **python-socketio** | 5.16.2 | — | Socket.IO v4 (EIO=4) | OK |
| **python-engineio** | 4.13.2 | — | Engine.IO v4 | OK |
| **simple-websocket**| 1.1.0 | — | WebSocket RFC 6455 | OK |
| **Werkzeug** | 3.1.8 | — | WSGI 1.0.1 | Polling WSGI bug |
| **Flask** | 3.1.3 | — | N/A | OK |
| **socket.io.min.js** | — | 4.7.5 (local & CDN) | Engine.IO v4 (`EIO=4`) | Protocol compatible |

### Handshake Protocol Verification
- **EIO=4 (Socket.IO v4 client):**
  Request: `GET /socket.io/?EIO=4&transport=polling&t=...`
  Response: `HTTP 200 OK`
  Payload: `0{"sid":"xDum8S9KjZtJzSCUAAAA","upgrades":["websocket"],"pingTimeout":20000,"pingInterval":25000,"maxPayload":10000000}`
- **EIO=3 (Legacy Socket.IO v2 client):**
  Request: `GET /socket.io/?EIO=3&transport=polling&t=...`
  Response: `HTTP 400 Bad Request`
  Payload: `"The client is using an unsupported version of the Socket.IO or Engine.IO protocols"`

---

## 4. Empirical Test Evidence & Reproductions

### Test 1: Node.js Syntax Verification on `web/script.js`
Command: `node -c "web\script.js"`
Output:
```
D:\Ranjith(backup)\New folder\backup\backup\5th Sem\proj\a.relay\web\script.js:2905
      await post({ id: c.dataset.id, selected: false });
      ^^^^^

SyntaxError: await is only valid in async functions and the top level bodies of modules
    at wrapSafe (node:internal/modules/cjs/loader:1763:18)
    at checkSyntax (node:internal/main/check_syntax:76:3)
```

### Test 2: Headless Edge Browser CDP Test on Unmodified Code
Navigated headless browser to `http://127.0.0.1:5002`.
Observed Console / Runtime Exceptions:
```
[UNCAUGHT EXCEPTION]: Uncaught SyntaxError: await is only valid in async functions and the top level bodies of modules
```
Observed DOM State:
```
conn-label text: Connecting…
current-ip text: ---.---.---.---
device-count-display text: 0
quick-conn-status text: Connecting
latency-devices-grid text: Collecting live audio engine timing telemetry…
typeof io: function
STATE.connState: STATE undefined
STATE.socket connected?: no socket
connected_devices on server: []
```

### Test 3: Headless Edge Browser CDP Test with Clean Script (Lines 2905–2908 removed)
Served clean script with lines 2905–2908 deleted to `http://127.0.0.1:5003`.
Observed Browser Events:
```
[BROWSER CONSOLE log]: [WSManager] Connecting to: http://127.0.0.1:5003
[Device Connected] Windows Web Client (Rwat) [OS: Windows] [IP: 127.0.0.1] [Host: True]
[BROWSER CONSOLE log]: [WSManager] Connected. Socket ID: Rwatp1cEFMCvVnIqAAAB
[BROWSER CONSOLE log]: [AudioEngine] Preloaded sample.wav (5.94s) into RAM.
```
Observed DOM State:
```
conn-label text: Online (Connected)
current-ip text: 127.0.0.1
device-count-display text: 1
quick-conn-status text: Active
latency-devices-grid text:
  WINDOWS WEB AUDIO
  Windows Web Client (Rwat) (Host Laptop)
  Live Web Audio API (NTP RTT + Hardware Context)
  120ms High latency
  MIN 119ms | AVG 120ms | MAX 121ms | JITTER ±0ms
  Audio Capture: 42.7 ms | Audio Processing: 0.8 ms | Network: 1.6 ms | Buffering: 65 ms | Render: 10 ms
typeof io: function
STATE.connState: connected
STATE.socket connected?: True
connected_devices on server: ['Rwatp1cEFMCvVnIqAAAB']
```

---

## 5. Line-by-Line Fix Plan for Agent E in Phase 2

### Change 1: Remove Orphan Syntax Error in `web/script.js`
- **File:** [web/script.js](file:///D:/Ranjith(backup)/New%20folder/backup/backup/5th%20Sem/proj/a.relay/web/script.js)
- **Target:** Delete lines 2905–2908:
  ```javascript
  <<<< DELETE LINES 2905-2908:
        await post({ id: c.dataset.id, selected: false });
      }
      Toast.show('Outputs', 'All outputs disabled.', 'info');
    });
  >>>>
  ```

### Change 2: Robust Socket.IO Connection & Reconnection Management in `web/script.js`
- **File:** [web/script.js#L934-L945](file:///D:/Ranjith(backup)/New%20folder/backup/backup/5th%20Sem/proj/a.relay/web/script.js#L934-L945)
- **Refactor:**
  1. Leverage Socket.IO v4 native auto-reconnection instead of manual instantiation:
     ```javascript
     STATE.socket = io(serverUrl, {
       reconnection: true,
       reconnectionAttempts: Infinity,
       reconnectionDelay: 1000,
       reconnectionDelayMax: 10000,
       timeout: 10000,
       transports: ['websocket', 'polling']
     });
     ```
  2. If reconnecting manually via `reconnect()`, always call `STATE.socket.disconnect()` before re-instantiating, or use `STATE.socket.connect()`.
  3. Guard `_registerEvents()` so event listeners are only attached once and not duplicated.

### Change 3: Cache Loopback Audio Devices in `server.py`
- **File:** [server.py#L61-L85](file:///D:/Ranjith(backup)/New%20folder/backup/backup/5th%20Sem/proj/a.relay/server.py#L61-L85) and [server.py#L515](file:///D:/Ranjith(backup)/New%20folder/backup/backup/5th%20Sem/proj/a.relay/server.py#L515)
- **Refactor:**
  1. Cache the output of `get_available_loopback_devices()` with a TTL (e.g., 10 seconds) or update it via a periodic background thread.
  2. In `@socketio.on("connect")`, return the cached device list to eliminate the 1.34s blocking penalty from the connection handshake.

### Change 4: Neutralize Settings Form Localhost Trap in `web/index.html` & `web/script.js`
- **File:** [web/index.html#L716](file:///D:/Ranjith(backup)/New%20folder/backup/backup/5th%20Sem/proj/a.relay/web/index.html#L716)
- **Refactor:**
  Remove `value="http://localhost:5000"` from the `<input id="settings-ws-address">`.
- **File:** [web/script.js#L920-L924](file:///D:/Ranjith(backup)/New%20folder/backup/backup/5th%20Sem/proj/a.relay/web/script.js#L920-L924)
- **Refactor:**
  Ensure `resolveServerUrl()` defaults to `window.location.origin` if `saved.wsAddress` is empty or matches localhost on non-localhost hosts.
