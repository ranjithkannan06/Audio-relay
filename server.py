import os
import time
import socket
import threading
import numpy as np
from flask import Flask, send_from_directory, request, jsonify
from flask_socketio import SocketIO, emit
from player import play_audio, stop_audio
from audio_outputs import engine as output_engine

try:
    import soundcard as sc
    SOUNDCARD_AVAILABLE = True
except ImportError:
    SOUNDCARD_AVAILABLE = False

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
WEB_DIR = os.path.join(BASE_DIR, "web")

app = Flask(__name__, static_folder=WEB_DIR)
# Use threading mode with CORS enabled for cross-device access on local Wi-Fi
socketio = SocketIO(app, cors_allowed_origins="*", async_mode="threading", max_http_buffer_size=10000000)

# In-memory device registry
connected_devices = {}

# Current file playback state
playback_state = {
    "is_playing": False,
    "file": "audio/sample.wav",
    "position": 0.0,
    "started_at": 0.0,
}
playback_lock = threading.Lock()

# Live System Audio Streaming State (whatever is playing on laptop)
selected_device = "auto"

streaming_state = {
    "is_streaming": False,
    "samplerate": 48000,
    "channels": 2,
    "device_name": None,
    "selected_device": "auto",
    "peak_level": 0.0,
    "rms_level": 0.0,
}
streaming_lock = threading.Lock()
stream_thread = None

def _ensure_com_initialized():
    """Ensure Windows COM library is initialized for the calling thread."""
    try:
        import ctypes
        ctypes.windll.ole32.CoInitialize(None)
    except Exception:
        pass

def get_available_loopback_devices():
    """List all loopback audio devices available for capturing host sound."""
    if not SOUNDCARD_AVAILABLE:
        return []
    _ensure_com_initialized()
    devices = []
    default_name = None
    try:
        spk = sc.default_speaker()
        default_name = spk.name
    except Exception:
        pass

    try:
        mics = [m for m in sc.all_microphones(include_loopback=True) if m.isloopback]
        for m in mics:
            devices.append({
                "name": m.name,
                "id": str(m.id),
                "channels": getattr(m, "channels", 2),
                "is_default": (m.name == default_name)
            })
    except Exception as e:
        print(f"[Audio Devices Warning] Error enumerating devices: {e}")
    return devices

def detect_active_loopback_mic():
    """Quickly probe loopback devices to find one with active sound (peak > 0.002)."""
    if not SOUNDCARD_AVAILABLE:
        return None
    _ensure_com_initialized()
    try:
        mics = [m for m in sc.all_microphones(include_loopback=True) if m.isloopback]
        if not mics:
            return None
        # 1. Check each device for active audio signal
        for m in mics:
            for srate in [48000, 44100]:
                try:
                    with m.recorder(samplerate=srate, channels=2) as rec:
                        d = rec.record(numframes=1024)
                        peak = float(np.max(np.abs(d)))
                        if peak > 0.002:
                            return m
                    break
                except Exception:
                    continue

        # 2. If all are silent, prefer FxSound if present (FxSound commonly intercepts Windows sound)
        for m in mics:
            if "FxSound" in m.name:
                return m

        # 3. Otherwise fall back to default speaker loopback
        try:
            spk = sc.default_speaker()
            for m in mics:
                if m.name == spk.name:
                    return m
        except Exception:
            pass
        return mics[0]
    except Exception:
        return None

def get_mic_by_name(name_or_id):
    if not SOUNDCARD_AVAILABLE:
        return None
    _ensure_com_initialized()
    try:
        mics = [m for m in sc.all_microphones(include_loopback=True) if m.isloopback]
        for m in mics:
            if m.name == name_or_id or str(m.id) == name_or_id:
                return m
    except Exception:
        pass
    return None

def set_active_audio_device(device_name_or_id):
    global selected_device
    with streaming_lock:
        selected_device = device_name_or_id
        streaming_state["selected_device"] = device_name_or_id
        is_curr_streaming = streaming_state["is_streaming"]

    if is_curr_streaming:
        stop_live_stream()
        time.sleep(0.1)
        start_live_stream()
    return True

def get_local_ips():
    """Detect and return local IPv4 addresses (Wi-Fi, Ethernet) for display."""
    ips = []
    # 1. Primary outbound interface
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        primary_ip = s.getsockname()[0]
        s.close()
        if primary_ip and not primary_ip.startswith("127.") and not primary_ip.startswith("169.254."):
            ips.append(primary_ip)
    except Exception:
        pass

    # 2. All active interface host addresses
    try:
        hostname = socket.gethostname()
        for ip in socket.gethostbyname_ex(hostname)[2]:
            if not ip.startswith("127.") and not ip.startswith("169.254.") and ip not in ips:
                ips.append(ip)
    except Exception:
        pass

    return ips if ips else ["127.0.0.1"]

@app.route("/")
def home():
    return send_from_directory(WEB_DIR, "index.html")

@app.route("/api/info")
def api_info():
    """Returns server telemetry, connected devices, and streaming status."""
    client_ip = request.remote_addr or ""
    is_host_client = client_ip in ("127.0.0.1", "localhost", "::1")
    return jsonify({
        "status": "running",
        "ips": get_local_ips(),
        "port": 5000,
        "devices_count": len(connected_devices),
        "devices": list(connected_devices.values()),
        "playback_state": playback_state,
        "streaming_state": streaming_state,
        "audio_devices": get_available_loopback_devices(),
        "selected_device": selected_device,
        "server_time": time.time() * 1000,
        "is_host_client": is_host_client,
        "client_ip": client_ip
    })

@app.route("/api/audio_devices")
def api_audio_devices():
    return jsonify({
        "devices": get_available_loopback_devices(),
        "selected_device": selected_device,
        "active_device": streaming_state.get("device_name"),
        "is_streaming": streaming_state.get("is_streaming", False),
        "peak_level": streaming_state.get("peak_level", 0.0)
    })

@app.route("/api/output_devices", methods=["GET", "POST"])
def api_output_devices():
    if request.method == "GET":
        return jsonify(output_engine.state())
    return jsonify(output_engine.configure(request.get_json(silent=True) or {}))

@app.route("/api/output_devices/test", methods=["POST"])
def api_test_output():
    ident = (request.get_json(silent=True) or {}).get("id")
    if not ident: return jsonify({"success": False, "error": "Missing endpoint id"}), 400
    ok = output_engine.test(ident)
    return jsonify({"success": ok, "error": None if ok else output_engine.errors.get(ident, "Endpoint unavailable")})

@app.route("/api/output_groups", methods=["POST"])
def api_output_groups():
    body = request.get_json(silent=True) or {}
    name = str(body.get("name", "")).strip()
    if not name or len(name) > 60: return jsonify({"error": "Enter a group name (up to 60 characters)"}), 400
    return jsonify(output_engine.save_group(name, body.get("ids", [])))

@app.route("/api/output_play", methods=["POST"])
def api_output_play():
    body = request.get_json(silent=True) or {}
    filename = os.path.join(BASE_DIR, playback_state.get("file", "audio/sample.wav"))
    ok = output_engine.play(filename, mode=body.get("mode", "all"), device_id=body.get("device_id"), group=body.get("group"))
    return jsonify({"success": ok, "errors": output_engine.errors}), (200 if ok else 503)

@app.route("/api/bluetooth/pairing", methods=["POST"])
def api_bluetooth_pairing():
    # Windows owns Bluetooth pairing/connection permission and device workflows.
    if os.name != "nt": return jsonify({"success": False, "error": "Windows Bluetooth settings are only available on Windows"}), 400
    try:
        os.startfile("ms-settings:bluetooth")
        return jsonify({"success": True, "message": "Windows Bluetooth settings opened. Pair or connect the device there, then refresh outputs."})
    except Exception as e: return jsonify({"success": False, "error": str(e)}), 500

@app.route("/api/select_device", methods=["GET", "POST"])
def api_select_device():
    dev = request.args.get("device")
    if not dev and request.is_json:
        dev = request.json.get("device")
    if not dev and request.form:
        dev = request.form.get("device")
    if dev:
        set_active_audio_device(dev)
        return jsonify({
            "success": True,
            "selected_device": selected_device,
            "active_device": streaming_state.get("device_name")
        })
    return jsonify({"success": False, "error": "Missing device parameter"}), 400

@app.route("/api/wallpaper_theme")
def api_wallpaper_theme():
    """Extracts dominant and ambient colors from Windows desktop wallpaper."""
    try:
        import ctypes
        buf = ctypes.create_unicode_buffer(512)
        res = ctypes.windll.user32.SystemParametersInfoW(0x0073, 512, buf, 0)
        wallpaper_path = buf.value if res else None

        if not wallpaper_path or not os.path.exists(wallpaper_path):
            appdata = os.environ.get("APPDATA", "")
            alt_path = os.path.join(appdata, "Microsoft", "Windows", "Themes", "TranscodedWallpaper")
            if os.path.exists(alt_path):
                wallpaper_path = alt_path

        if not wallpaper_path or not os.path.exists(wallpaper_path):
            return jsonify({
                "success": False,
                "error": "No wallpaper accessible on host",
                "fallback": {"dominant": "#141414", "accent": "#E50914", "is_dark": True}
            })

        from PIL import Image
        Image.MAX_IMAGE_PIXELS = None
        with Image.open(wallpaper_path) as img:
            rgb_img = img.convert("RGB").resize((64, 64), Image.Resampling.BILINEAR)
            arr = np.array(rgb_img)
            mean_rgb = arr.mean(axis=(0, 1)).astype(int).tolist()
            lum = (0.299 * mean_rgb[0] + 0.587 * mean_rgb[1] + 0.114 * mean_rgb[2]) / 255.0

            quantized = rgb_img.quantize(colors=8).convert("RGB")
            colors = quantized.getcolors()
            colors.sort(key=lambda c: c[0], reverse=True)
            dominant_rgb = list(colors[0][1]) if colors else mean_rgb
            secondary_rgb = list(colors[1][1]) if len(colors) > 1 else mean_rgb

            def to_hex(c):
                return f"#{c[0]:02x}{c[1]:02x}{c[2]:02x}"

            return jsonify({
                "success": True,
                "wallpaper_path": os.path.basename(wallpaper_path),
                "is_dark": bool(lum < 0.5),
                "luminance": round(lum, 3),
                "mean_rgb": mean_rgb,
                "dominant_hex": to_hex(dominant_rgb),
                "secondary_hex": to_hex(secondary_rgb),
                "dominant_rgb": dominant_rgb,
                "secondary_rgb": secondary_rgb
            })
    except Exception as e:
        return jsonify({
            "success": False,
            "error": str(e),
            "fallback": {"dominant": "#141414", "accent": "#E50914", "is_dark": True}
        })

@app.route("/<path:path>")
def files(path):
    return send_from_directory(WEB_DIR, path)

@socketio.on("connect")
def connected():
    sid = request.sid
    user_agent = request.headers.get("User-Agent", "Unknown Device")
    client_ip = request.remote_addr or "Unknown IP"

    # Identify OS
    os_name = "Unknown OS"
    if "Android" in user_agent:
        os_name = "Android"
    elif "iPhone" in user_agent or "iPad" in user_agent:
        os_name = "iOS"
    elif "Windows" in user_agent:
        os_name = "Windows"
    elif "Macintosh" in user_agent:
        os_name = "macOS"
    elif "Linux" in user_agent:
        os_name = "Linux"

    if any(x in user_agent for x in ["Android", "iPhone", "iPad"]):
        device_name = f"{os_name} Device"
    elif "Mozilla" in user_agent:
        device_name = f"{os_name} Web Client"
    else:
        device_name = "Audio Client"

    is_host_client = client_ip in ("127.0.0.1", "localhost", "::1")
    device = {
        "id": sid,
        "name": f"{device_name} ({sid[:4]})",
        "os": os_name,
        "ip": client_ip,
        "is_host": is_host_client,
        "latency": "10 ms",
        "status": "connected"
    }
    connected_devices[sid] = device
    print(f"[Device Connected] {device['name']} [OS: {device['os']}] [IP: {client_ip}] [Host: {is_host_client}]")

    # Broadcast to all clients and deliver active device list
    emit("device_connected", {"device": device}, broadcast=True)
    emit("device_list", {"devices": list(connected_devices.values())})

    # Send current playback state and live streaming state
    emit("sync_state", {
        "is_playing": playback_state["is_playing"],
        "file": playback_state["file"],
        "position": playback_state["position"],
        "is_streaming": streaming_state["is_streaming"],
        "streaming_state": streaming_state,
        "audio_devices": get_available_loopback_devices(),
        "selected_device": selected_device,
        "server_time": time.time() * 1000,
        "is_host_client": is_host_client,
        "client_ip": client_ip
    })

@socketio.on("disconnect")
def disconnected():
    sid = request.sid
    if sid in connected_devices:
        device = connected_devices.pop(sid)
        print(f"[Device Disconnected] {device['name']}")
        emit("device_disconnected", {"device_id": sid}, broadcast=True)

@socketio.on("ping_sync")
def handle_ping_sync(data=None):
    """
    NTP-style clock synchronization:
    Receives client timestamp, immediately responds with server microsecond timestamp.
    """
    data = data or {}
    emit("pong_sync", {
        "client_t0": data.get("client_t0"),
        "client_wall": data.get("client_wall"),
        "server_time": time.time() * 1000
    })

@socketio.on("ping_latency")
def handle_ping_legacy():
    emit("pong_latency")

@socketio.on("get_audio_devices")
def handle_get_audio_devices():
    emit("audio_devices_list", {
        "devices": get_available_loopback_devices(),
        "selected_device": selected_device,
        "active_device": streaming_state.get("device_name")
    })

@socketio.on("select_audio_device")
def handle_select_audio_device(data=None):
    data = data or {}
    dev = data.get("device", "auto")
    set_active_audio_device(dev)
    emit("audio_device_changed", {
        "selected_device": selected_device,
        "active_device": streaming_state.get("device_name")
    }, broadcast=True)

# -------------------------------------------------------------
# LIVE SYSTEM AUDIO STREAMING (AudioRelay / WASAPI Loopback)
# -------------------------------------------------------------
def _loopback_stream_worker():
    """Captures whatever is playing on the laptop speakers in real-time and broadcasts it."""
    global stream_thread
    if not SOUNDCARD_AVAILABLE:
        print("[Live Stream Error] soundcard library not available.")
        return

    import warnings
    warnings.filterwarnings("ignore", category=UserWarning)

    try:
        import ctypes
        ctypes.windll.ole32.CoInitialize(None)
    except Exception:
        pass

    import queue
    audio_queue = queue.Queue(maxsize=32)

    def broadcaster():
        """Dedicated broadcaster thread to deliver audio chunks to clients without blocking recording."""
        while streaming_state["is_streaming"]:
            try:
                chunk_bytes = audio_queue.get(timeout=0.1)
            except queue.Empty:
                continue
            try:
                socketio.emit("audio_chunk", chunk_bytes)
            except Exception:
                pass

    broadcaster_thread = threading.Thread(target=broadcaster, daemon=True)

    try:
        # Determine target loopback device
        if selected_device and selected_device != "auto":
            mic = get_mic_by_name(selected_device)
        else:
            mic = detect_active_loopback_mic()

        if not mic:
            mics = [m for m in sc.all_microphones(include_loopback=True) if m.isloopback]
            mic = mics[0] if mics else None

        if not mic:
            print("[Live Stream Error] No loopback audio device found on system.")
            with streaming_lock:
                streaming_state["is_streaming"] = False
            socketio.emit("stream_error", {"message": "No loopback audio device found."})
            return

        # Prefer 48000 Hz native WASAPI sample rate; fallback to 44100 Hz if unsupported
        target_srate = 48000
        try:
            with mic.recorder(samplerate=48000, channels=2) as test_rec:
                pass
        except Exception:
            target_srate = 44100

        with streaming_lock:
            streaming_state["is_streaming"] = True
            streaming_state["device_name"] = mic.name
            streaming_state["samplerate"] = target_srate
            streaming_state["channels"] = 2
            streaming_state["selected_device"] = selected_device

        print(f"[Live Stream] Started capturing system audio from '{mic.name}' @ {target_srate}Hz...")
        socketio.emit("stream_started", {
            "samplerate": target_srate,
            "channels": 2,
            "device_name": mic.name,
            "selected_device": selected_device
        })

        broadcaster_thread.start()

        # Recording loop with seamless auto-device switching
        while streaming_state["is_streaming"]:
            try:
                with mic.recorder(samplerate=target_srate, channels=2) as rec:
                    silent_count = 0
                    while streaming_state["is_streaming"]:
                        data = rec.record(numframes=2048)
                        peak = float(np.max(np.abs(data)))
                        rms = float(np.sqrt(np.mean(data**2)))
                        streaming_state["peak_level"] = peak
                        streaming_state["rms_level"] = rms

                        # If in auto mode and current source has been silent for ~2.5s (60 chunks),
                        # probe if another loopback device (e.g. FxSound / Realtek) has active sound
                        if selected_device == "auto":
                            if peak < 0.001:
                                silent_count += 1
                                if silent_count >= 60:
                                    silent_count = 0
                                    alt_mic = detect_active_loopback_mic()
                                    if alt_mic and alt_mic.name != mic.name:
                                        print(f"[Live Stream] Auto-switching audio source: '{mic.name}' -> '{alt_mic.name}' (active sound detected)")
                                        mic = alt_mic
                                        streaming_state["device_name"] = mic.name
                                        socketio.emit("stream_started", {
                                            "samplerate": target_srate,
                                            "channels": 2,
                                            "device_name": mic.name,
                                            "selected_device": selected_device
                                        })
                                        break # Reopen recorder with new mic
                            else:
                                silent_count = 0

                        # Convert float32 [-1.0, 1.0] to 16-bit PCM integer bytes (C-contiguous interleaved stereo)
                        int16_data = np.ascontiguousarray((data * 32767).clip(-32768, 32767).astype(np.int16))
                        raw_bytes = int16_data.tobytes()

                        # Enqueue chunk without blocking recording; drop oldest on congestion
                        try:
                            audio_queue.put_nowait(raw_bytes)
                        except queue.Full:
                            try:
                                audio_queue.get_nowait()
                            except queue.Empty:
                                pass
                            audio_queue.put_nowait(raw_bytes)
            except Exception as e:
                if streaming_state["is_streaming"]:
                    print(f"[Live Stream Warning] Recorder cycle glitch: {e}")
                    time.sleep(0.2)
                else:
                    break

    except Exception as e:
        print(f"[Live Stream Error] Streaming exception: {e}")
    finally:
        try:
            import ctypes
            ctypes.windll.ole32.CoUninitialize()
        except Exception:
            pass
        with streaming_lock:
            streaming_state["is_streaming"] = False
            streaming_state["peak_level"] = 0.0
            streaming_state["rms_level"] = 0.0
        socketio.emit("stream_stopped", {})
        print("[Live Stream] System audio streaming stopped.")

def start_live_stream():
    """Start capturing whatever is playing on laptop and broadcasting to all devices."""
    global stream_thread
    with streaming_lock:
        if streaming_state["is_streaming"]:
            return True
        # Stop any active file playback first
        stop_audio()
        playback_state["is_playing"] = False
        streaming_state["is_streaming"] = True

    stream_thread = threading.Thread(target=_loopback_stream_worker, daemon=True)
    stream_thread.start()
    return True

def stop_live_stream():
    """Stop the live audio stream."""
    with streaming_lock:
        streaming_state["is_streaming"] = False
    socketio.emit("stream_stopped", {})

@socketio.on("request_start_stream")
def handle_request_start_stream(data=None):
    """Client requested to start live laptop audio relay."""
    start_live_stream()

@socketio.on("request_stop_stream")
def handle_request_stop_stream(data=None):
    """Client requested to stop live laptop audio relay."""
    stop_live_stream()

# -------------------------------------------------------------
# SYNCHRONIZED FILE PLAYBACK (Precision Scheduled Start)
# -------------------------------------------------------------
def schedule_local_play(filepath, start_time_ms, position=0.0):
    """Wait until the exact scheduled timestamp before starting host machine audio."""
    delay_sec = (start_time_ms / 1000.0) - time.time()
    if delay_sec > 0:
        time.sleep(delay_sec)
    # Physical host endpoints use independent shared-mode output streams.
    output_engine.play(os.path.join(BASE_DIR, filepath), position=position)

def broadcast_play(file="audio/sample.wav", start_delay=0.3, position=0.0):
    """
    Broadcasts synchronized play command scheduled start_delay seconds in the future.
    Both host machine and all connected web clients trigger at the exact same millisecond.
    """
    # Stop live streaming if active
    if streaming_state.get("is_streaming"):
        stop_live_stream()

    with playback_lock:
        now = time.time()
        start_time_ms = (now + max(0.1, start_delay)) * 1000.0
        playback_state["is_playing"] = True
        playback_state["file"] = file
        playback_state["position"] = position
        playback_state["started_at"] = start_time_ms

    print(f"[Sync Play] Broadcasting play '{file}' scheduled at {start_time_ms:.1f}ms (delay: {start_delay*1000:.0f}ms)")
    socketio.emit("play", {
        "file": file,
        "start_time": start_time_ms,
        "position": position
    })

    # Schedule host PC local audio
    threading.Thread(target=schedule_local_play, args=(file, start_time_ms, position), daemon=True).start()

def broadcast_pause():
    """Pause playback across host and all connected devices."""
    with playback_lock:
        playback_state["is_playing"] = False
    stop_audio()
    output_engine.stop()
    socketio.emit("pause", {})
    print("[Sync Pause] Broadcast pause sent to all devices.")

def broadcast_stop():
    """Stop playback and live stream across host and all connected devices."""
    stop_live_stream()
    with playback_lock:
        playback_state["is_playing"] = False
        playback_state["position"] = 0.0
    stop_audio()
    output_engine.stop()
    socketio.emit("stop", {})
    print("[Sync Stop] Broadcast stop sent to all devices.")

@socketio.on("request_play")
def handle_request_play(data=None):
    data = data or {}
    file = data.get("file", playback_state["file"])
    position = float(data.get("position", playback_state.get("position", 0.0)))
    delay = float(data.get("delay", 0.3))
    broadcast_play(file=file, start_delay=delay, position=position)

@socketio.on("request_pause")
def handle_request_pause(data=None):
    broadcast_pause()

@socketio.on("request_stop")
def handle_request_stop(data=None):
    broadcast_stop()

@socketio.on("request_seek")
def handle_request_seek(data=None):
    data = data or {}
    position = float(data.get("position", 0.0))
    file = data.get("file", playback_state["file"])
    with playback_lock:
        playback_state["position"] = position
    socketio.emit("seek", {"position": position, "file": file})
    if playback_state["is_playing"]:
        broadcast_play(file=file, start_delay=0.3, position=position)

def start_server(port=5000):
    """Start the Flask-SocketIO server with Werkzeug allow_unsafe_werkzeug enabled."""
    socketio.run(
        app,
        host="0.0.0.0",
        port=port,
        debug=False,
        allow_unsafe_werkzeug=True
    )
