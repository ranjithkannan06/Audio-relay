import os
import time
import socket
import json
import threading
import numpy as np
import sounddevice as sd
from flask import Flask, send_from_directory, request, jsonify
from flask_socketio import SocketIO, emit
from player import play_audio, stop_audio
from audio_outputs import engine as output_engine
from bluetooth_manager import bluetooth_mgr
from setup_check import run_setup_check, find_vbcable_endpoints

try:
    import soundcard as sc
    SOUNDCARD_AVAILABLE = True
except ImportError:
    SOUNDCARD_AVAILABLE = False

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
WEB_DIR = os.path.join(BASE_DIR, "web")

app = Flask(__name__, static_folder=WEB_DIR)
# Use threading mode with CORS enabled for cross-device access on local Wi-Fi
socketio = SocketIO(app, cors_allowed_origins="*", async_mode="threading", max_http_buffer_size=10000000, ping_timeout=20, ping_interval=10)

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
    "capture_mode": "loopback_fallback",
    "mode_label": "Echo-prone mode (Direct Loopback)",
    "peak_level": 0.0,
    "rms_level": 0.0,
}
streaming_lock = threading.Lock()
stream_thread = None

def find_vbcable_capture_device():
    """Look for VB-CABLE recording endpoint ('CABLE Output' / 'CABLE-A' / 'VB-Audio')."""
    try:
        raw = sd.query_devices()
        apis = sd.query_hostapis()
        wasapi_candidates = []
        other_candidates = []
        for i, d in enumerate(raw):
            if int(d.get("max_input_channels", 0)) < 1:
                continue
            name = str(d.get("name", ""))
            name_lower = name.lower()
            if any(k in name_lower for k in ["cable output", "cable-a", "vb-audio"]):
                hostapi_idx = d.get("hostapi", 0)
                host_name = apis[hostapi_idx]["name"] if hostapi_idx < len(apis) else ""
                info = {
                    "index": i,
                    "name": name,
                    "hostapi": host_name,
                    "channels": min(2, int(d.get("max_input_channels", 2))),
                    "samplerate": int(d.get("default_samplerate", 48000))
                }
                if "wasapi" in host_name.lower():
                    wasapi_candidates.append(info)
                else:
                    other_candidates.append(info)
        if wasapi_candidates:
            return wasapi_candidates[0]
        if other_candidates:
            return other_candidates[0]
    except Exception as e:
        print(f"[VB-CABLE Scan Warning] {e}")
    return None

def is_blacklisted_playback_endpoint(name, ident=""):
    """
    Prevents feedback loops by blacklisting:
    - VB-CABLE endpoints ("cable", "vb-audio")
    - FxSound endpoints ("fxsound")
    - Active capture source (e.g. streaming_state["device_name"])
    """
    combined = f"{name or ''} {ident or ''}".lower()
    if "cable" in combined or "vb-audio" in combined:
        return True
    if "fxsound" in combined:
        return True
    with streaming_lock:
        active_capture = streaming_state.get("device_name")
    if active_capture:
        ac_low = active_capture.lower()
        if ac_low in combined or (name and name.lower() in ac_low):
            return True
    return False

def _ensure_com_initialized():
    """Ensure Windows COM library is initialized for the calling thread."""
    try:
        import ctypes
        ctypes.windll.ole32.CoInitialize(None)
    except Exception:
        pass

_cached_loopback_devices = []
_loopback_devices_lock = threading.Lock()
_loopback_poll_trigger = threading.Event()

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
        mics = [m for m in sc.all_microphones(include_loopback=True)]
        for m in mics:
            is_cable = any(k in m.name.lower() for k in ["cable output", "cable-a", "vb-audio"])
            if m.isloopback or is_cable:
                devices.append({
                    "name": m.name,
                    "id": str(m.id),
                    "channels": getattr(m, "channels", 2),
                    "is_default": (m.name == default_name),
                    "is_cable": is_cable
                })
    except Exception as e:
        print(f"[Audio Devices Warning] Error enumerating devices: {e}")
    return devices

def update_loopback_devices_cache():
    """Enumerates loopback devices in background and caches results."""
    global _cached_loopback_devices
    devs = get_available_loopback_devices()
    with _loopback_devices_lock:
        _cached_loopback_devices = devs
    return devs

def get_cached_loopback_devices():
    """Returns cached loopback devices instantly (< 1ms) without blocking on CoreAudio."""
    with _loopback_devices_lock:
        if _cached_loopback_devices:
            return list(_cached_loopback_devices)
    return []

def _loopback_devices_poller():
    """Background daemon thread to keep loopback device cache fresh off socket handshake path."""
    _ensure_com_initialized()
    try:
        update_loopback_devices_cache()
    except Exception as e:
        print(f"[Loopback Poller] Initial scan error: {e}")

    while True:
        _loopback_poll_trigger.wait(timeout=20.0)
        _loopback_poll_trigger.clear()
        try:
            update_loopback_devices_cache()
        except Exception:
            pass

threading.Thread(target=_loopback_devices_poller, name="LoopbackPoller", daemon=True).start()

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
        mics = [m for m in sc.all_microphones(include_loopback=True)]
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

@app.route("/favicon.ico")
def favicon():
    return "", 204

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
        "audio_devices": get_cached_loopback_devices(),
        "selected_device": selected_device,
        "server_time": time.time() * 1000,
        "is_host_client": is_host_client,
        "client_ip": client_ip
    })

@app.route("/api/audio_devices")
def api_audio_devices():
    return jsonify({
        "devices": get_cached_loopback_devices(),
        "selected_device": selected_device,
        "active_device": streaming_state.get("device_name"),
        "capture_mode": streaming_state.get("capture_mode", "loopback_fallback"),
        "mode_label": streaming_state.get("mode_label", "Echo-prone mode (Direct Loopback)"),
        "is_streaming": streaming_state.get("is_streaming", False),
        "peak_level": streaming_state.get("peak_level", 0.0)
    })

@app.route("/api/setup_check", methods=["GET"])
def api_setup_check():
    """Returns VB-CABLE installation and routing diagnostics for echo-free streaming."""
    _ensure_com_initialized()
    return jsonify(run_setup_check())

def load_diag_verification():
    """Reads diag_results.json and returns audible verification status per device name."""
    diag_path = os.path.join(BASE_DIR, "diag_results.json")
    verification_map = {}
    if os.path.exists(diag_path):
        try:
            with open(diag_path, "r", encoding="utf-8") as f:
                data = json.load(f)
                results = data.get("results", [])
                for r in results:
                    if r.get("type") == "single":
                        d_name = r.get("device_name", "")
                        user_heard = str(r.get("user_heard", "")).strip().lower() == "yes"
                        opened_ok = bool(r.get("opened_ok", False))
                        err = r.get("error")
                        verification_map[d_name] = {
                            "name": d_name,
                            "audible": user_heard,
                            "verified": user_heard,
                            "opened_ok": opened_ok,
                            "error": err
                        }
        except Exception as e:
            print(f"[Verification Load Error] {e}")
    return verification_map

def load_latency_calibration():
    """Reads latency_calibration_results.json and returns acoustic latency calibration results."""
    calib_path = os.path.join(BASE_DIR, "latency_calibration_results.json")
    if os.path.exists(calib_path):
        try:
            with open(calib_path, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception as e:
            print(f"[Latency Calib Load Error] {e}")
    return None

def enrich_state_with_verification(state_dict):
    """Enriches output engine state with audible verification data from diag_results.json and active errors."""
    if not isinstance(state_dict, dict):
        return state_dict
    v_map = load_diag_verification()
    calib_data = load_latency_calibration()
    calib_devices = calib_data.get("devices", []) if calib_data else []
    devices = state_dict.get("devices", [])
    active_errors = {}

    for d in devices:
        if not isinstance(d, dict):
            continue
        d_name = d.get("name", "")
        d_id = d.get("id", "")
        matched_v = None
        for k, v in v_map.items():
            if k == d_name or k.lower() in d_name.lower() or d_name.lower() in k.lower():
                matched_v = v
                break
        if matched_v:
            d["verified"] = matched_v.get("verified", False)
            d["audible"] = matched_v.get("audible", False)
            d["verification_status"] = "verified" if matched_v.get("verified") else "unverified"
        else:
            d["verified"] = False
            d["audible"] = False
            d["verification_status"] = "unverified"

        # Check acoustic calibration from measure_latency.py
        d["acoustic_calibrated"] = False
        d["acoustic_latency_ms"] = None
        for cd in calib_devices:
            c_name = cd.get("name", "")
            c_idx = str(cd.get("index", ""))
            if (c_name and (c_name.lower() in d_name.lower() or d_name.lower() in c_name.lower())) or (c_idx and c_idx == str(d_id)):
                if not cd.get("error") and (cd.get("mean_latency_ms") or 0) > 0:
                    d["acoustic_calibrated"] = True
                    d["acoustic_latency_ms"] = float(cd.get("mean_latency_ms"))
                    d["calibrated_offset_ms"] = float(cd.get("calculated_delay_offset_ms", 0.0))
                break

        is_playing = bool(d.get("state") == "playing" or d.get("playback") == "playing" or d.get("is_active"))
        is_selected = bool(d.get("selected", d.get("enabled", False)))

        # Feedback prevention: blacklist CABLE, FxSound, and active capture source
        if is_blacklisted_playback_endpoint(d_name, d_id):
            d["blacklisted"] = True
            d["selectable"] = False
            d["selected"] = False
            d["enabled"] = False
            is_selected = False
            if d_id in output_engine.settings and output_engine.settings[d_id].get("selected"):
                output_engine.settings[d_id]["selected"] = False

        # Clean up stale errors in output_engine for devices that are actively playing
        if is_playing and d_id in output_engine.errors:
            output_engine.errors.pop(d_id, None)

        # Only report active errors for currently failing devices (selected and failed to play)
        dev_err = d.get("error") or output_engine.errors.get(d_id)
        if dev_err and not is_playing and is_selected:
            active_errors[d_id] = dev_err
            d["error"] = dev_err
            d["last_error"] = dev_err
        else:
            d["error"] = None
            d["last_error"] = None

        # Guarantee standard push event snapshot fields
        if "enabled" not in d:
            d["enabled"] = is_selected
        if "mute" not in d:
            d["mute"] = bool(d.get("muted", False))
        if "offset_ms" not in d:
            d["offset_ms"] = float(d.get("sync_offset_ms", 0.0))
        if "state" not in d:
            d["state"] = str(d.get("playback", "stopped"))
        if "underruns" not in d:
            d["underruns"] = int(d.get("underruns", 0))

    state_dict["verification"] = v_map
    state_dict["errors"] = active_errors
    return state_dict

@app.route("/api/audio_outputs", methods=["GET", "POST"])
@app.route("/api/output_devices", methods=["GET", "POST"])
def api_output_devices():
    _ensure_com_initialized()
    if request.method == "GET":
        return jsonify(enrich_state_with_verification(output_engine.state()))
    body = request.get_json(silent=True) or {}
    ident = body.get("id") or body.get("name")
    if ident and is_blacklisted_playback_endpoint(body.get("name", ""), ident):
        if body.get("selected") or body.get("enabled"):
            return jsonify({
                "success": False,
                "error": "Feedback prevention: CABLE, FxSound, and active capture source cannot be selected as playback outputs."
            }), 400
        body["selected"] = False
        body["enabled"] = False
    st = output_engine.configure(body)
    enriched = enrich_state_with_verification(st)
    ident = body.get("id")
    active_errs = enriched.get("errors", {})
    if ident:
        if ident in active_errs:
            socketio.emit("audio_device_error", {"id": ident, "error": active_errs[ident]})
        else:
            socketio.emit("audio_device_error", {"id": ident, "error": None})
    socketio.emit("audio_outputs_updated", enriched)
    return jsonify(enriched)

@app.route("/api/audio_outputs/configure", methods=["POST"])
def api_audio_outputs_configure():
    _ensure_com_initialized()
    body = request.get_json(silent=True) or {}
    ident = body.get("id") or body.get("name")
    if ident and is_blacklisted_playback_endpoint(body.get("name", ""), ident):
        if body.get("selected") or body.get("enabled"):
            return jsonify({
                "success": False,
                "error": "Feedback prevention: CABLE, FxSound, and active capture source cannot be selected as playback outputs."
            }), 400
        body["selected"] = False
        body["enabled"] = False
    st = output_engine.configure(body)
    enriched = enrich_state_with_verification(st)
    ident = body.get("id")
    active_errs = enriched.get("errors", {})
    if ident:
        if ident in active_errs:
            socketio.emit("audio_device_error", {"id": ident, "error": active_errs[ident]})
        else:
            socketio.emit("audio_device_error", {"id": ident, "error": None})
    socketio.emit("audio_outputs_updated", enriched)
    return jsonify(enriched)

@app.route("/api/audio_outputs/reset", methods=["POST"])
def api_audio_outputs_reset():
    _ensure_com_initialized()
    body = request.get_json(silent=True) or {}
    device_id = body.get("id") or body.get("device_id")
    if not device_id:
        return jsonify({"success": False, "error": "Missing device id"}), 400

    if hasattr(output_engine, "reset_device"):
        output_engine.reset_device(device_id)
    else:
        # Fallback device reset
        output_engine.errors.pop(device_id, None)
        with output_engine.lock:
            s = output_engine.streams.pop(device_id, None)
        if s:
            try:
                s.close()
            except Exception:
                pass
        if output_engine.is_live_routing or output_engine.is_file_playing:
            output_engine._open_stream_for_device(device_id)

    st = output_engine.state()
    enriched = enrich_state_with_verification(st)
    active_errs = enriched.get("errors", {})
    if device_id in active_errs:
        socketio.emit("audio_device_error", {"id": device_id, "error": active_errs[device_id]})
    else:
        socketio.emit("audio_device_error", {"id": device_id, "error": None})

    socketio.emit("audio_outputs_updated", enriched)
    return jsonify(enriched)

@app.route("/api/audio_outputs/test", methods=["POST"])
@app.route("/api/output_devices/test", methods=["POST"])
def api_test_output():
    ident = (request.get_json(silent=True) or {}).get("id")
    if not ident:
        return jsonify({"success": False, "error": "Missing endpoint id"}), 400
    if is_blacklisted_playback_endpoint(ident):
        return jsonify({"success": False, "error": "Endpoint is blacklisted to prevent feedback loops."}), 400
    ok = output_engine.test(ident)
    err = None if ok else output_engine.errors.get(ident, "Endpoint unavailable or failed to open")
    if not ok:
        socketio.emit("audio_device_error", {"id": ident, "error": err})
    return jsonify({"success": ok, "error": err})

@app.route("/api/audio_outputs/verification", methods=["GET"])
def api_audio_outputs_verification():
    return jsonify({
        "success": True,
        "verification": load_diag_verification()
    })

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

@app.route("/api/bluetooth/devices", methods=["GET"])
def api_bluetooth_devices():
    """Returns paired and discovered Bluetooth audio devices with connection & battery states."""
    force = request.args.get("refresh", "false").lower() == "true"
    return jsonify(bluetooth_mgr.refresh(force=force))

@app.route("/api/bluetooth/connect", methods=["POST"])
def api_bluetooth_connect():
    """Connect a paired Bluetooth audio device."""
    body = request.get_json(silent=True) or {}
    device = body.get("device") or body.get("name") or body.get("instance_id")
    if not device:
        return jsonify({"success": False, "error": "Missing device identifier"}), 400
    res = bluetooth_mgr.connect_device(device)
    # If connection changed endpoint status, refresh output engine state
    output_engine.devices()
    socketio.emit("bluetooth_devices_updated", bluetooth_mgr.get_state())
    socketio.emit("audio_outputs_updated", enrich_state_with_verification(output_engine.state()))
    return jsonify(res)

@app.route("/api/bluetooth/disconnect", methods=["POST"])
def api_bluetooth_disconnect():
    """Disconnect a Bluetooth device."""
    body = request.get_json(silent=True) or {}
    device = body.get("device") or body.get("name") or body.get("instance_id")
    if not device:
        return jsonify({"success": False, "error": "Missing device identifier"}), 400
    res = bluetooth_mgr.disconnect_device(device)
    output_engine.devices()
    socketio.emit("bluetooth_devices_updated", bluetooth_mgr.get_state())
    socketio.emit("audio_outputs_updated", enrich_state_with_verification(output_engine.state()))
    return jsonify(res)

@app.route("/api/bluetooth/scan", methods=["POST"])
def api_bluetooth_scan():
    """Scan for nearby Bluetooth devices."""
    return jsonify(bluetooth_mgr.scan_nearby())

@app.route("/api/bluetooth/pairing", methods=["POST"])
def api_bluetooth_pairing():
    """Open Windows Bluetooth Settings flyout for pairing."""
    return jsonify(bluetooth_mgr.open_pairing_ui())

@app.route("/api/latency", methods=["GET"])
def api_latency():
    """
    Returns real-time latency matrix of all physical Windows audio outputs
    and all connected wireless web clients, including inter-device synchronization offset.
    """
    matrix = output_engine.get_latency_matrix()
    clients_matrix = {}
    for sid, d in connected_devices.items():
        clients_matrix[sid] = {
            "id": sid,
            "name": d.get("name"),
            "os": d.get("os"),
            "is_host": d.get("is_host"),
            "latency_display": d.get("latency", "—"),
            "telemetry": d.get("telemetry")
        }
    return jsonify({
        "success": True,
        "physical_outputs": matrix,
        "client_devices": clients_matrix,
        "server_time": time.time() * 1000
    })

@app.route("/latency_calibration_results.json")
def serve_latency_calibration_results():
    """Serves the acoustic latency calibration results JSON file."""
    return send_from_directory(BASE_DIR, "latency_calibration_results.json")

@app.route("/api/latency/calibrate/play", methods=["POST"])
def api_calibrate_play():
    """Handles acoustic delay calibration test tone emission and retrieves measured offset."""
    _ensure_com_initialized()
    body = request.get_json(silent=True) or {}
    target = body.get("target") or body.get("device_id")
    calib_data = load_latency_calibration()
    offset_ms = 0.0
    lat_ms = 0.0
    if calib_data:
        for cd in calib_data.get("devices", []):
            if str(cd.get("index")) == str(target) or cd.get("name") == str(target) or (target and str(target) in str(cd.get("ident", ""))):
                offset_ms = float(cd.get("calculated_delay_offset_ms", 0.0))
                lat_ms = float(cd.get("mean_latency_ms", 0.0))
                break
    if target:
        try:
            output_engine.test(target)
        except Exception:
            pass
    return jsonify({
        "success": True,
        "offset_ms": offset_ms,
        "measured_offset_ms": offset_ms,
        "latency_ms": lat_ms,
        "target": target
    })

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
        "latency": "Measuring...",
        "telemetry": None,
        "status": "connected"
    }
    connected_devices[sid] = device
    print(f"[Device Connected] {device['name']} [OS: {device['os']}] [IP: {client_ip}] [Host: {is_host_client}]")

    local_ips = get_local_ips()
    primary_ip = local_ips[0] if local_ips else "127.0.0.1"

    # Broadcast to all clients and deliver active device list
    emit("device_connected", {"device": device}, broadcast=True)
    emit("device_list", {"devices": list(connected_devices.values())})
    emit("device_list", {"devices": list(connected_devices.values())}, broadcast=True)

    # Send current playback state and live streaming state
    emit("sync_state", {
        "is_playing": playback_state["is_playing"],
        "file": playback_state["file"],
        "position": playback_state["position"],
        "is_streaming": streaming_state["is_streaming"],
        "streaming_state": streaming_state,
        "audio_devices": get_cached_loopback_devices(),
        "selected_device": selected_device,
        "server_time": time.time() * 1000,
        "is_host_client": is_host_client,
        "client_ip": client_ip,
        "server_ips": local_ips,
        "server_ip": primary_ip,
        "devices_count": len(connected_devices)
    })

@socketio.on("disconnect")
def disconnected():
    sid = request.sid
    if sid in connected_devices:
        device = connected_devices.pop(sid)
        print(f"[Device Disconnected] {device['name']}")
        emit("device_disconnected", {"device_id": sid, "id": sid}, broadcast=True)
        emit("device_list", {"devices": list(connected_devices.values())}, broadcast=True)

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
        "devices": get_cached_loopback_devices(),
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
    """Captures audio in real-time and broadcasts it to WebSocket clients and local output devices."""
    global stream_thread
    _ensure_com_initialized()

    import warnings
    warnings.filterwarnings("ignore", category=UserWarning)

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
        # Determine capture mode and device
        vbcable_dev = None
        use_virtual_cable = False

        if selected_device and selected_device != "auto":
            dev_lower = selected_device.lower()
            if any(k in dev_lower for k in ["cable output", "cable-a", "vb-audio"]):
                vbcable_dev = find_vbcable_capture_device()
                if vbcable_dev:
                    use_virtual_cable = True
        else:
            # Auto mode: prefer VB-CABLE if present
            vbcable_dev = find_vbcable_capture_device()
            if vbcable_dev:
                use_virtual_cable = True

        if use_virtual_cable and vbcable_dev:
            # VIRTUAL CABLE MODE (sounddevice / WASAPI input stream)
            dev_index = vbcable_dev["index"]
            dev_name = vbcable_dev["name"]
            target_srate = vbcable_dev.get("samplerate", 48000)
            if target_srate not in [44100, 48000]:
                target_srate = 48000
            target_srate = int(target_srate)
            blocksize = 480  # ~10ms at 48kHz

            with streaming_lock:
                streaming_state["is_streaming"] = True
                streaming_state["device_name"] = dev_name
                streaming_state["samplerate"] = target_srate
                streaming_state["channels"] = 2
                streaming_state["selected_device"] = selected_device
                streaming_state["capture_mode"] = "virtual_cable"
                streaming_state["mode_label"] = "Virtual Cable Mode"
            output_engine.active_loopback_device = dev_name

            print(f"[Live Stream] Started capturing via Virtual Cable '{dev_name}' @ {target_srate}Hz (blocksize={blocksize})...")
            socketio.emit("stream_started", {
                "samplerate": target_srate,
                "channels": 2,
                "device_name": dev_name,
                "selected_device": selected_device,
                "capture_mode": "virtual_cable",
                "mode_label": "Virtual Cable Mode"
            })

            broadcaster_thread.start()

            try:
                with sd.InputStream(
                    device=dev_index,
                    channels=2,
                    samplerate=target_srate,
                    blocksize=blocksize,
                    dtype="float32"
                ) as stream:
                    while streaming_state["is_streaming"]:
                        data, overflowed = stream.read(blocksize)
                        peak = float(np.max(np.abs(data)))
                        rms = float(np.sqrt(np.mean(data ** 2)))
                        streaming_state["peak_level"] = peak
                        streaming_state["rms_level"] = rms

                        t0_proc = time.perf_counter()
                        int16_data = np.ascontiguousarray((data * 32767).clip(-32768, 32767).astype(np.int16))
                        raw_bytes = int16_data.tobytes()
                        proc_latency_ms = (time.perf_counter() - t0_proc) * 1000.0
                        cap_latency_ms = (len(data) / float(target_srate)) * 1000.0

                        output_engine.feed_live_chunk(
                            raw_bytes,
                            source_rate=target_srate,
                            channels=2,
                            cap_lat_ms=cap_latency_ms,
                            proc_lat_ms=proc_latency_ms
                        )

                        try:
                            audio_queue.put_nowait(raw_bytes)
                        except queue.Full:
                            try:
                                audio_queue.get_nowait()
                            except queue.Empty:
                                pass
                            audio_queue.put_nowait(raw_bytes)
                return
            except Exception as e:
                print(f"[Live Stream Warning] VB-CABLE input stream error: {e}. Falling back to loopback capture...")
                # Fall through to loopback capture

        # FALLBACK: WASAPI Loopback Capture
        if not SOUNDCARD_AVAILABLE:
            print("[Live Stream Error] soundcard library not available for loopback capture.")
            with streaming_lock:
                streaming_state["is_streaming"] = False
            socketio.emit("stream_error", {"message": "Audio capture library not available."})
            return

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

        target_srate = 48000
        try:
            with mic.recorder(samplerate=48000, channels=2) as test_rec:
                pass
        except Exception:
            target_srate = 44100

        blocksize = 480  # ~10ms at 48kHz

        with streaming_lock:
            streaming_state["is_streaming"] = True
            streaming_state["device_name"] = mic.name
            streaming_state["samplerate"] = target_srate
            streaming_state["channels"] = 2
            streaming_state["selected_device"] = selected_device
            streaming_state["capture_mode"] = "loopback_fallback"
            streaming_state["mode_label"] = "Echo-prone mode (Direct Loopback)"
        output_engine.active_loopback_device = mic.name

        print(f"[Live Stream] Started capturing system audio (Direct Loopback) from '{mic.name}' @ {target_srate}Hz (blocksize={blocksize})...")
        socketio.emit("stream_started", {
            "samplerate": target_srate,
            "channels": 2,
            "device_name": mic.name,
            "selected_device": selected_device,
            "capture_mode": "loopback_fallback",
            "mode_label": "Echo-prone mode (Direct Loopback)"
        })

        if not broadcaster_thread.is_alive():
            broadcaster_thread.start()

        # Recording loop with seamless auto-device switching
        while streaming_state["is_streaming"]:
            try:
                with mic.recorder(samplerate=target_srate, channels=2, blocksize=blocksize) as rec:
                    silent_count = 0
                    while streaming_state["is_streaming"]:
                        data = rec.record(numframes=blocksize)
                        peak = float(np.max(np.abs(data)))
                        rms = float(np.sqrt(np.mean(data**2)))
                        streaming_state["peak_level"] = peak
                        streaming_state["rms_level"] = rms

                        if selected_device == "auto":
                            if peak < 0.001:
                                silent_count += 1
                                if silent_count >= 250:  # ~2.5s of silence at 10ms blocks
                                    silent_count = 0
                                    alt_mic = detect_active_loopback_mic()
                                    if alt_mic and alt_mic.name != mic.name:
                                        print(f"[Live Stream] Auto-switching audio source: '{mic.name}' -> '{alt_mic.name}' (active sound detected)")
                                        mic = alt_mic
                                        streaming_state["device_name"] = mic.name
                                        output_engine.active_loopback_device = mic.name
                                        socketio.emit("stream_started", {
                                            "samplerate": target_srate,
                                            "channels": 2,
                                            "device_name": mic.name,
                                            "selected_device": selected_device,
                                            "capture_mode": "loopback_fallback",
                                            "mode_label": "Echo-prone mode (Direct Loopback)"
                                        })
                                        break
                            else:
                                silent_count = 0

                        t0_proc = time.perf_counter()
                        int16_data = np.ascontiguousarray((data * 32767).clip(-32768, 32767).astype(np.int16))
                        raw_bytes = int16_data.tobytes()
                        proc_latency_ms = (time.perf_counter() - t0_proc) * 1000.0
                        cap_latency_ms = (len(data) / float(target_srate)) * 1000.0

                        output_engine.feed_live_chunk(
                            raw_bytes,
                            source_rate=target_srate,
                            channels=2,
                            cap_lat_ms=cap_latency_ms,
                            proc_lat_ms=proc_latency_ms
                        )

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
        output_engine.active_loopback_device = None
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

    # Ensure blacklisted endpoints are never active in output_engine
    with output_engine.lock:
        for s_id, cfg in list(output_engine.settings.items()):
            if is_blacklisted_playback_endpoint(s_id):
                cfg["selected"] = False
                if s_id in output_engine.streams:
                    output_engine.streams[s_id].set_gated(True)

    # Start multi-output routing on selected physical endpoints
    output_engine.start_live_routing(source_rate=48000, channels=2)
    socketio.emit("audio_outputs_updated", enrich_state_with_verification(output_engine.state()))

    stream_thread = threading.Thread(target=_loopback_stream_worker, daemon=True)
    stream_thread.start()
    return True

def stop_live_stream():
    """Stop the live audio stream."""
    with streaming_lock:
        streaming_state["is_streaming"] = False
    output_engine.active_loopback_device = None
    output_engine.stop_live_routing()
    socketio.emit("audio_outputs_updated", enrich_state_with_verification(output_engine.state()))
    socketio.emit("stream_stopped", {})

@socketio.on("client_telemetry")
def handle_client_telemetry(data=None):
    """Stores high-resolution latency telemetry sent by connected web clients."""
    sid = request.sid
    if sid in connected_devices and isinstance(data, dict):
        connected_devices[sid]["telemetry"] = data
        tot_lat = data.get("total_latency_ms") or data.get("current_ms") or 0
        connected_devices[sid]["latency"] = f"{int(round(tot_lat))} ms"
        # Broadcast updated device list with real-time latency
        emit("device_latency_updated", {
            "device_id": sid,
            "latency": connected_devices[sid]["latency"],
            "telemetry": data
        }, broadcast=True)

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

if __name__ == "__main__":
    start_server()
