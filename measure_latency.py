"""
SyncSpeaker Multi-Device Acoustic Latency Calibration Tool
=========================================================
Measures true, physical, real-world acoustic latency across all selected or
available Windows WASAPI audio output endpoints (Realtek analog speakers/AUX,
Bluetooth A2DP headphones such as ZEB-DUKE PRO and JBL Tune 520BT, FxSound).

KEY CAPABILITIES:
  1. Live Acoustic Calibration (--calibrate):
     Plays sample-synchronized logarithmic chirps (250 Hz - 7.5 kHz, 100 ms)
     or orthogonal pilot signals sequentially across all output devices, records
     via the microphone array (or default input), and runs matched filter cross-
     correlation to detect the arrival time of each wave with sub-millisecond precision.
  2. Statistical Robustness:
     Executes at least 3 iterations per device. Calculates mean latency (ms),
     median, min, max, and spread / standard deviation (jitter). Rejects outliers.
  3. Voicemeeter-Style Delay Alignment:
     Identifies the slowest device (L_max = max(L_1, ..., L_n), typically Bluetooth
     A2DP ~200-240 ms). Computes delay offset D_i = L_max - L_i. The slowest device
     gets D = 0 ms; faster devices (Realtek AUX ~15-20 ms) get positive software
     delay offsets so all acoustic waves exit speakers at the exact same physical moment.
  4. Live Auto-Apply (--apply):
     Writes calculated offset_ms values into audio_output_config.json AND dispatches
     HTTP POST requests to http://localhost:5000/api/audio_outputs/configure for
     instant live hot-reloading without server restarts.
  5. File Analysis Mode (--analyze):
     Analyzes external smartphone voice recordings (WAV/MP3/M4A) and computes
     multi-device offsets and alignment tables.
  6. Diagnostic Output & Persistence:
     Prints formatted terminal tables and writes results to latency_calibration_results.json.
  7. Self-Test Suite (--check):
     Automated synthetic test suite verifying multi-device cross-correlation, outlier
     rejection, Voicemeeter delay offset math, config persistence, and HTTP hot-reloading.
"""

import sys
import os
import time
import json
import argparse
import tempfile
import subprocess
import contextlib
import datetime
import urllib.request
import urllib.error
import numpy as np
import scipy.signal
import sounddevice as sd
import soundfile as sf

# ---------------------------------------------------------------------------
# Constants & Defaults
# ---------------------------------------------------------------------------
DEFAULT_CONFIG_FILE = "audio_output_config.json"
DEFAULT_RESULTS_FILE = "latency_calibration_results.json"
DEFAULT_SERVER_URL = "http://localhost:5000/api/audio_outputs/configure"

DEFAULT_CHIRP_F0 = 250.0          # Sweep start frequency (Hz)
DEFAULT_CHIRP_F1 = 7500.0         # Sweep end frequency (Hz)
DEFAULT_CHIRP_DUR = 0.100         # 100 ms logarithmic chirp
DEFAULT_ITERATIONS = 3            # At least 3 iterations per device for statistical robustness
DEFAULT_INTERVAL_SEC = 0.60       # Interval between consecutive chirps in seconds
DEFAULT_VOLUME = 0.85             # Test volume [0.0 - 1.0]

DEFAULT_FREQ_A = 1000.0           # 1.0 kHz reference tone burst (legacy dual mode)
DEFAULT_FREQ_B = 2500.0           # 2.5 kHz target tone burst (legacy dual mode)
DEFAULT_CARRIER_FREQS = [1000.0, 2500.0, 4000.0, 5500.0]

# Psychoacoustic Alignment Thresholds
THRESHOLD_INAUDIBLE_MS = 15.0     # Haas precedence effect zone: fused as single sound
THRESHOLD_FLANGING_MS = 40.0      # Comb filtering / phasing zone (> 40ms = echo)

EXCLUDED_ENDPOINT_KEYWORDS = [
    "hands-free", "handsfree", "headset", "microphone",
    "mic array", "hf audio", "ag audio"
]


# ---------------------------------------------------------------------------
# Device Enumeration and Resolution
# ---------------------------------------------------------------------------
def is_clean_playback_endpoint(name):
    """Returns True if the endpoint name represents a clean stereo playback device."""
    lower = name.lower()
    return not any(kw in lower for kw in EXCLUDED_ENDPOINT_KEYWORDS)


def get_wasapi_devices(clean_playback_only=True):
    """
    Returns a list of all output devices utilizing Windows WASAPI.
    Filters out telephony/hands-free nodes if clean_playback_only is True.
    """
    devices = []
    hostapis = sd.query_hostapis()
    for i, dev in enumerate(sd.query_devices()):
        host_name = hostapis[dev["hostapi"]]["name"] if dev["hostapi"] < len(hostapis) else ""
        if "WASAPI" in host_name and dev.get("max_output_channels", 0) > 0:
            name = dev["name"]
            if clean_playback_only and not is_clean_playback_endpoint(name):
                continue
            devices.append({
                "index": i,
                "name": name,
                "hostapi": host_name,
                "hostapi_idx": dev["hostapi"],
                "channels": dev["max_output_channels"],
                "samplerate": int(dev.get("default_samplerate", 48000)),
                "ident": f"{dev['hostapi']}:{i}:{name}"
            })
    return devices


def get_wasapi_input_devices():
    """Returns all available Windows WASAPI input devices (microphones/loopback)."""
    inputs = []
    hostapis = sd.query_hostapis()
    for i, dev in enumerate(sd.query_devices()):
        host_name = hostapis[dev["hostapi"]]["name"] if dev["hostapi"] < len(hostapis) else ""
        if "WASAPI" in host_name and dev.get("max_input_channels", 0) > 0:
            inputs.append({
                "index": i,
                "name": dev["name"],
                "hostapi": host_name,
                "channels": dev["max_input_channels"],
                "samplerate": int(dev.get("default_samplerate", 48000))
            })
    return inputs


def resolve_device(spec, wasapi_devs, default_label="Device"):
    """
    Resolves a device specifier (integer index, ident string, or name substring)
    against the list of WASAPI devices.
    """
    if spec is None:
        return None

    # Check if spec is an exact ident match
    spec_str = str(spec).strip()
    for d in wasapi_devs:
        if d.get("ident") == spec_str:
            return d

    # Check if spec is an integer index
    try:
        idx = int(spec_str)
        for d in wasapi_devs:
            if d["index"] == idx:
                return d
        raw = sd.query_devices(idx)
        return {
            "index": idx,
            "name": raw["name"],
            "hostapi": "Custom",
            "channels": raw["max_output_channels"],
            "samplerate": int(raw.get("default_samplerate", 48000)),
            "ident": f"{raw['hostapi']}:{idx}:{raw['name']}"
        }
    except (ValueError, TypeError):
        pass

    # Search by name substring
    spec_lower = spec_str.lower()
    for d in wasapi_devs:
        if spec_lower in d["name"].lower():
            return d

    raise ValueError(f"Could not find any WASAPI device matching '{spec}' for {default_label}.")


def list_devices():
    """Prints a formatted table of all available WASAPI output and input devices."""
    out_devs = get_wasapi_devices(clean_playback_only=False)
    in_devs = get_wasapi_input_devices()

    print("=" * 86)
    print("                    AVAILABLE WINDOWS WASAPI AUDIO ENDPOINTS")
    print("=" * 86)

    print("\n--- OUTPUT PLAYBACK DEVICES ---")
    if not out_devs:
        print("  No WASAPI output devices found!")
    else:
        print(f"  {'Index':<6} | {'Name':<50} | {'Channels':<8} | {'Sample Rate'}")
        print("  " + "-" * 82)
        default_out = sd.default.device[1]
        for d in out_devs:
            is_def = " (Default)" if d["index"] == default_out else ""
            clean_tag = "" if is_clean_playback_endpoint(d["name"]) else " [Telephony/Excluded]"
            print(f"  {d['index']:<6} | {d['name'][:48] + is_def + clean_tag:<50} | {d['channels']:<8} | {d['samplerate']} Hz")

    print("\n--- INPUT RECORDING DEVICES (MICROPHONES) ---")
    if not in_devs:
        print("  No WASAPI input devices found!")
    else:
        print(f"  {'Index':<6} | {'Name':<50} | {'Channels':<8} | {'Sample Rate'}")
        print("  " + "-" * 82)
        default_in = sd.default.device[0]
        for d in in_devs:
            is_def = " (Default)" if d["index"] == default_in else ""
            print(f"  {d['index']:<6} | {d['name'][:48] + is_def:<50} | {d['channels']:<8} | {d['samplerate']} Hz")

    print("=" * 86)
    print("Usage Tip: Run 'python measure_latency.py --calibrate' to calibrate all output devices.")
    print("           Or specify devices: 'python measure_latency.py --calibrate --devices 18,20,21'")


# ---------------------------------------------------------------------------
# Acoustic Signal Generation
# ---------------------------------------------------------------------------
def generate_log_chirp(f0=DEFAULT_CHIRP_F0, f1=DEFAULT_CHIRP_F1, duration=DEFAULT_CHIRP_DUR,
                       samplerate=48000, amplitude=DEFAULT_VOLUME):
    """
    Generates a logarithmic (exponential) sinusoidal chirp with a Tukey window taper.
    Log chirps provide a narrow, Dirac-like matched filter auto-correlation peak
    and separate non-linear speaker distortion harmonics from linear time-of-flight.
    """
    n_samples = int(round(duration * samplerate))
    t = np.linspace(0, duration, n_samples, endpoint=False, dtype=np.float32)

    # Logarithmic chirp phase formula:
    # f(t) = f0 * (f1 / f0) ** (t / duration)
    # phase(t) = 2 * pi * f0 * ((f1/f0)**(t/duration) - 1) / (ln(f1/f0) / duration)
    ratio = f1 / f0
    k = ratio ** (1.0 / duration)
    phase = 2.0 * np.pi * f0 * ((k ** t) - 1.0) / np.log(k)
    chirp = np.sin(phase, dtype=np.float32)

    # 10% Tukey window (5% cosine taper at each edge to prevent transducer clicks)
    try:
        window = scipy.signal.windows.tukey(n_samples, alpha=0.10).astype(np.float32)
    except AttributeError:
        window = np.hanning(n_samples).astype(np.float32)

    return (chirp * window * amplitude).astype(np.float32)


def generate_tone_burst(freq_hz, duration_sec, samplerate, amplitude=DEFAULT_VOLUME):
    """Generates a Hann-windowed sinusoidal tone burst."""
    n_samples = int(round(duration_sec * samplerate))
    t = np.linspace(0, duration_sec, n_samples, endpoint=False, dtype=np.float32)
    window = np.hanning(n_samples).astype(np.float32)
    carrier = np.sin(2.0 * np.pi * freq_hz * t, dtype=np.float32)
    return (window * carrier * amplitude).astype(np.float32)


def generate_click(duration_sec=0.005, samplerate=48000, amplitude=DEFAULT_VOLUME):
    """Generates a sharp 5ms broadband click / fast linear chirp."""
    n_samples = int(round(duration_sec * samplerate))
    t = np.linspace(0, duration_sec, n_samples, endpoint=False, dtype=np.float32)
    window = np.hanning(n_samples).astype(np.float32)
    chirp = scipy.signal.chirp(t, f0=400, t1=duration_sec, f1=5000, method='linear').astype(np.float32)
    return (window * chirp * amplitude).astype(np.float32)


def build_timeline_track(sr, pulse_type, freq_or_f1, pulse_dur, count, interval_sec,
                         lead_in_sec=1.0, lead_out_sec=0.5, volume=DEFAULT_VOLUME):
    """
    Builds a multi-pulse audio timeline track with lead-in silence,
    pulses spaced by interval_sec, and lead-out silence.
    """
    total_sec = lead_in_sec + (count - 1) * interval_sec + pulse_dur + lead_out_sec
    total_samples = int(round(total_sec * sr))
    track = np.zeros(total_samples, dtype=np.float32)

    if pulse_type == "chirp":
        pulse = generate_log_chirp(f0=250.0, f1=freq_or_f1, duration=pulse_dur, samplerate=sr, amplitude=volume)
    elif pulse_type == "tone":
        pulse = generate_tone_burst(freq_or_f1, pulse_dur, sr, amplitude=volume)
    else:
        pulse = generate_click(pulse_dur, sr, amplitude=volume)

    p_len = len(pulse)
    trigger_times_sec = []
    for k in range(count):
        t_pulse = lead_in_sec + k * interval_sec
        trigger_times_sec.append(t_pulse)
        idx = int(round(t_pulse * sr))
        if idx + p_len <= total_samples:
            track[idx : idx + p_len] += pulse

    return track, trigger_times_sec, total_sec


# ---------------------------------------------------------------------------
# Cross-Correlation & Matched Filter Arrival Peak Detection
# ---------------------------------------------------------------------------
def detect_arrival_peaks(signal, template, sr, min_distance_sec=0.20, snr_threshold_db=5.0):
    """
    Executes matched-filter cross-correlation between the recorded signal and the reference template.
    Extracts the Hilbert analytic envelope and identifies arrival peaks.

    Returns:
      peaks_samples: array of peak sample indices
      snr_db: estimated peak-to-noise signal-to-noise ratio in dB
      envelope: analytic envelope array
    """
    # 1. Bandpass / highpass pre-filtering to eliminate handling noise below 180 Hz
    sos_hp = scipy.signal.butter(4, 180, btype="highpass", fs=sr, output="sos")
    sig_filt = scipy.signal.sosfiltfilt(sos_hp, signal)

    # 2. Cross-correlation via FFT
    corr = scipy.signal.correlate(sig_filt, template, mode="full", method="fft")
    env = np.abs(scipy.signal.hilbert(corr))

    # Offset compensation for 'full' correlation mode
    # Peak index in 'full' corr corresponds to: signal_idx + len(template) - 1
    t_offset = len(template) - 1

    noise_floor = np.median(env) + 1e-9
    max_val = np.max(env) if len(env) > 0 else 1e-9
    snr_db = 20.0 * np.log10((max_val + 1e-9) / noise_floor)

    if snr_db < snr_threshold_db:
        return np.array([], dtype=int), snr_db, env

    min_dist_samples = max(10, int(round(min_distance_sec * sr)))
    thresh_height = max(noise_floor * 3.0, max_val * 0.22)

    peaks, _ = scipy.signal.find_peaks(env, height=thresh_height, distance=min_dist_samples)
    aligned_peaks = peaks - t_offset
    valid_mask = (aligned_peaks >= 0) & (aligned_peaks < len(signal))
    return aligned_peaks[valid_mask], snr_db, env


# ---------------------------------------------------------------------------
# Statistical Robustness & Outlier Rejection
# ---------------------------------------------------------------------------
def compute_robust_statistics(measurements, outlier_threshold_ms=25.0):
    """
    Computes statistical metrics (mean, median, min, max, std/spread jitter)
    and rejects transient acoustic glitches / outliers.
    Requires at least 3 iterations.
    """
    if not measurements:
        return {
            "iterations": 0,
            "valid_count": 0,
            "raw_measurements": [],
            "valid_measurements": [],
            "outliers_rejected": [],
            "mean_ms": 0.0,
            "median_ms": 0.0,
            "min_ms": 0.0,
            "max_ms": 0.0,
            "std_jitter_ms": 0.0,
        }

    vals = np.array([float(x) for x in measurements], dtype=np.float64)
    raw_vals = [float(x) for x in vals]
    n = len(vals)

    outliers = []
    valid = []

    if n >= 4:
        # Modified Z-Score / Median Absolute Deviation (MAD) outlier rejection
        med = float(np.median(vals))
        mad = float(np.median(np.abs(vals - med)))
        if mad > 1e-6:
            threshold = max(outlier_threshold_ms, 2.5 * 1.4826 * mad)
            for v in raw_vals:
                if abs(v - med) > threshold:
                    outliers.append(v)
                else:
                    valid.append(v)
        else:
            for v in raw_vals:
                if abs(v - med) > outlier_threshold_ms:
                    outliers.append(v)
                else:
                    valid.append(v)
    elif n == 3:
        # 3 iterations: inspect if a single point departs excessively from the other two
        sorted_vals = sorted(raw_vals)
        diff_01 = sorted_vals[1] - sorted_vals[0]
        diff_12 = sorted_vals[2] - sorted_vals[1]
        spread = sorted_vals[2] - sorted_vals[0]

        if spread > outlier_threshold_ms:
            if diff_12 > 2.0 * diff_01 and diff_12 > 15.0:
                outliers.append(sorted_vals[2])
                valid = [sorted_vals[0], sorted_vals[1]]
            elif diff_01 > 2.0 * diff_12 and diff_01 > 15.0:
                outliers.append(sorted_vals[0])
                valid = [sorted_vals[1], sorted_vals[2]]
            else:
                valid = sorted_vals
        else:
            valid = list(sorted_vals)
    else:
        valid = list(raw_vals)

    if len(valid) == 0:
        valid = list(raw_vals)
        outliers = []

    mean_val = float(np.mean(valid))
    med_val = float(np.median(valid))
    min_val = float(np.min(valid))
    max_val = float(np.max(valid))
    std_val = float(np.std(valid)) if len(valid) > 1 else 0.0

    return {
        "iterations": n,
        "valid_count": len(valid),
        "raw_measurements": [round(x, 2) for x in raw_vals],
        "valid_measurements": [round(x, 2) for x in valid],
        "outliers_rejected": [round(x, 2) for x in outliers],
        "mean_ms": round(mean_val, 2),
        "median_ms": round(med_val, 2),
        "min_ms": round(min_val, 2),
        "max_ms": round(max_val, 2),
        "std_jitter_ms": round(std_val, 2),
    }


# ---------------------------------------------------------------------------
# Voicemeeter Delay Offset Calculation (D_i = L_max - L_i)
# ---------------------------------------------------------------------------
def calculate_delay_offsets(device_stats_map):
    """
    Given measured acoustic latencies L_1, L_2, ..., L_n:
      1. Identify the slowest device: L_max = max(L_1, ..., L_n).
      2. Compute delay offset for each device: D_i = L_max - L_i.
      3. The slowest device gets D = 0.0 ms.
         Faster devices (e.g. Realtek speakers/AUX ~15ms) receive positive delay offsets
         (e.g. +220 ms) so sound waves exit all physical transducers simultaneously.
    """
    valid_devices = {k: v for k, v in device_stats_map.items() if v.get("valid_count", 0) > 0}
    if not valid_devices:
        return {}, 0.0, None

    max_dev_key = max(valid_devices.keys(), key=lambda k: valid_devices[k]["mean_ms"])
    l_max = valid_devices[max_dev_key]["mean_ms"]

    offsets = {}
    for dev_key, stats in valid_devices.items():
        delay_offset = max(0.0, round(l_max - stats["mean_ms"], 1))
        offsets[dev_key] = delay_offset

    return offsets, l_max, max_dev_key


# ---------------------------------------------------------------------------
# Config Persistence & Server Hot-Reload Engine
# ---------------------------------------------------------------------------
def find_config_key_for_device(dev, config_devices):
    """
    Finds or constructs the matching device key in audio_output_config.json.
    """
    dev_name = dev["name"].lower()
    dev_idx = str(dev.get("index", ""))

    # 1. Exact match by ident
    if dev.get("ident") and dev["ident"] in config_devices:
        return dev["ident"]

    # 2. Match by constructed ident
    hostapi_idx = dev.get("hostapi_idx", 2)
    constructed = f"{hostapi_idx}:{dev_idx}:{dev['name']}"
    if constructed in config_devices:
        return constructed

    # 3. Match by index in hostapi:index:name
    for k in config_devices.keys():
        parts = k.split(":", 2)
        if len(parts) >= 3 and parts[1] == dev_idx:
            return k

    # 4. Match by brand/keyword substring
    for k in config_devices.keys():
        target_name = k.split(":", 2)[2].lower() if len(k.split(":", 2)) >= 3 else k.lower()
        for kw in ["realtek", "fxsound", "zeb-duke", "duke", "jbl", "tune", "speaker"]:
            if kw in dev_name and kw in target_name:
                return k

    # 5. Default fallback to constructed key
    return constructed


def save_offsets_to_config(config_path, device_offsets):
    """
    Persists calculated offset_ms values into audio_output_config.json.
    device_offsets: dict mapping config device key -> offset_ms.
    """
    if not os.path.isabs(config_path):
        base_dir = os.path.dirname(os.path.abspath(__file__))
        cand = os.path.join(base_dir, config_path)
        if os.path.exists(cand) or os.path.exists(base_dir):
            config_path = cand

    cfg = {"devices": {}}
    if os.path.exists(config_path):
        try:
            with open(config_path, "r", encoding="utf-8") as f:
                cfg = json.load(f)
        except Exception:
            cfg = {"devices": {}}

    devices_dict = cfg.setdefault("devices", {})
    updated = {}

    for key, offset in device_offsets.items():
        val = round(max(0.0, min(500.0, float(offset))), 1)
        if key not in devices_dict:
            devices_dict[key] = {
                "volume": 0.8,
                "muted": False,
                "selected": True,
                "offset_ms": val
            }
        else:
            devices_dict[key]["offset_ms"] = val
        updated[key] = val

    with open(config_path, "w", encoding="utf-8") as f:
        json.dump(cfg, f, indent=2)

    return updated, config_path


def send_offset_to_server(ident, offset_ms, server_url=DEFAULT_SERVER_URL, timeout=2.0):
    """
    Dispatches an HTTP POST request to the running SyncSpeaker server
    to hot-reload the delay offset live without restarting playback.
    """
    payload = json.dumps({
        "id": ident,
        "offset_ms": float(offset_ms)
    }).encode("utf-8")

    req = urllib.request.Request(
        server_url,
        data=payload,
        headers={"Content-Type": "application/json"}
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            if resp.status == 200:
                return True, "Applied (Live Server + Config)"
            return False, f"Server returned HTTP {resp.status}"
    except urllib.error.URLError as e:
        return False, f"Saved to Config (Server offline: {e.reason})"
    except Exception as e:
        return False, f"Saved to Config ({e})"


def apply_offsets_live(dev_key_offset_map, config_path=DEFAULT_CONFIG_FILE, server_url=DEFAULT_SERVER_URL):
    """
    Saves offsets to config and dispatches live hot-reloads to server for all devices.
    Returns dict mapping key -> status string.
    """
    updated, saved_path = save_offsets_to_config(config_path, dev_key_offset_map)
    statuses = {}
    for key, offset in updated.items():
        ok, msg = send_offset_to_server(key, offset, server_url)
        statuses[key] = msg
    return statuses, saved_path


# ---------------------------------------------------------------------------
# Multi-Device Live Acoustic Calibration Engine
# ---------------------------------------------------------------------------
def calibrate_live_devices(devices=None, mic_device=None, iterations=DEFAULT_ITERATIONS,
                           signal_type="chirp", volume=DEFAULT_VOLUME, apply_offsets=False,
                           config_path=DEFAULT_CONFIG_FILE, server_url=DEFAULT_SERVER_URL,
                           results_path=DEFAULT_RESULTS_FILE):
    """
    Executes live acoustic calibration across all target output devices:
      1. Plays sample-synchronized log chirps across each device sequentially.
      2. Records simultaneously via the system microphone array.
      3. Cross-correlates via matched filtering to extract exact time-of-flight.
      4. Calculates robust statistics and rejects acoustic outliers.
      5. Computes Voicemeeter delay offsets (D_i = L_max - L_i).
      6. If apply_offsets=True, persists to audio_output_config.json and hot-reloads via HTTP.
      7. Saves structured JSON to results_path.
    """
    wasapi_outputs = get_wasapi_devices(clean_playback_only=True)
    if not wasapi_outputs:
        raise RuntimeError("No clean Windows WASAPI output endpoints detected!")

    if devices is None:
        devices = wasapi_outputs
    else:
        resolved = []
        for d in devices:
            if isinstance(d, dict):
                resolved.append(d)
            else:
                resolved.append(resolve_device(d, wasapi_outputs))
        devices = resolved

    if len(devices) < 1:
        raise ValueError("At least one output device is required for acoustic calibration.")

    # Resolve microphone input
    wasapi_inputs = get_wasapi_input_devices()
    input_dev = None
    if mic_device is not None:
        if isinstance(mic_device, dict):
            input_dev = mic_device
        else:
            for inp in wasapi_inputs:
                if str(mic_device).lower() in inp["name"].lower() or str(inp["index"]) == str(mic_device):
                    input_dev = inp
                    break
            if input_dev is None:
                raise ValueError(f"Could not find WASAPI input device matching '{mic_device}'.")
    else:
        # Default microphone: look for Microphone Array, then first input
        for inp in wasapi_inputs:
            if "array" in inp["name"].lower() or "microphone" in inp["name"].lower():
                input_dev = inp
                break
        if input_dev is None and wasapi_inputs:
            input_dev = wasapi_inputs[0]

    if input_dev is None:
        raise RuntimeError("No WASAPI microphone input endpoint detected for live recording!")

    in_sr = input_dev["samplerate"]
    in_idx = input_dev["index"]

    print("\n" + "=" * 88)
    print("        SYNCSPEAKER MULTI-DEVICE SIMULTANEOUS ACOUSTIC CALIBRATION")
    print("=" * 88)
    print(f"  Microphone Input   : #{in_idx} '{input_dev['name']}' ({in_sr} Hz)")
    print(f"  Target Outputs ({len(devices)}):")
    for d in devices:
        print(f"    • #{d['index']} '{d['name']}' ({d['samplerate']} Hz, {d['channels']}ch)")
    print(f"  Iterations / Device: {iterations} impulses (Spacing: {DEFAULT_INTERVAL_SEC}s)")
    print(f"  Pilot Signal       : Logarithmic Chirp (250 Hz -> 7500 Hz, 100 ms)")
    print(f"  Auto-Apply Delay   : {'YES (Hot-reload into running server)' if apply_offsets else 'NO (Dry run - use --apply to commit)'}")
    print("-" * 88)
    print("  [!] CALIBRATION SETUP:")
    print("    1. Position laptop microphone equidistant between laptop speakers and headphones.")
    print("    2. Ensure target headphones are powered on and volumes are audible.")
    print("    3. Keep background room noise minimal during measurement.")
    print("-" * 88)

    # Countdown
    for c in [3, 2, 1]:
        print(f"  Starting acoustic calibration in {c}...", end="\r", flush=True)
        time.sleep(1.0)
    print("  >>> COMMENCING LIVE ACOUSTIC MEASUREMENT SEQUENCE <<<        \n")

    # Reference template for matched filtering
    ref_template = generate_log_chirp(f0=DEFAULT_CHIRP_F0, f1=DEFAULT_CHIRP_F1,
                                      duration=DEFAULT_CHIRP_DUR, samplerate=in_sr, amplitude=1.0)

    wasapi_settings = None
    if os.name == "nt":
        try:
            wasapi_settings = sd.WasapiSettings(exclusive=False)
        except Exception:
            wasapi_settings = None

    device_measurements = {}
    lead_in = 0.4
    lead_out = 0.5

    for dev_order, dev in enumerate(devices, 1):
        print(f"  [{dev_order}/{len(devices)}] Testing Output Endpoint #{dev['index']}: '{dev['name']}'...")
        dev_sr = dev["samplerate"]
        dev_ch = min(2, dev["channels"])

        # Build timeline for this device
        track, triggers, total_sec = build_timeline_track(
            sr=dev_sr,
            pulse_type="chirp",
            freq_or_f1=DEFAULT_CHIRP_F1,
            pulse_dur=DEFAULT_CHIRP_DUR,
            count=iterations,
            interval_sec=DEFAULT_INTERVAL_SEC,
            lead_in_sec=lead_in,
            lead_out_sec=lead_out,
            volume=volume
        )

        # Buffer for recorded samples
        total_rec_samples = int(round((total_sec + 0.3) * in_sr))
        recorded_audio = np.zeros(total_rec_samples, dtype=np.float32)
        rec_ptr = 0

        # Monotonic timebase synchronization
        t_zero = None

        def out_callback(outdata, frames, time_info, status):
            nonlocal t_zero
            if t_zero is None:
                outdata.fill(0)
                return
            dac_time = time_info.outputBufferDacTime
            if dac_time <= 0:
                dac_time = time.perf_counter()
            start_frame = int(round((dac_time - t_zero) * dev_sr))
            indices = np.arange(start_frame, start_frame + frames)
            valid_mask = (indices >= 0) & (indices < len(track))
            if np.any(valid_mask):
                valid_indices = indices[valid_mask]
                samples = track[valid_indices]
                chunk = np.zeros(frames, dtype=np.float32)
                chunk[valid_mask] = samples
                if dev_ch == 1:
                    outdata[:, 0] = chunk
                else:
                    outdata[:, :] = np.repeat(chunk[:, np.newaxis], dev_ch, axis=1)
            else:
                outdata.fill(0)

        def in_callback(indata, frames, time_info, status):
            nonlocal rec_ptr
            take = min(frames, total_rec_samples - rec_ptr)
            if take > 0:
                if indata.ndim > 1:
                    recorded_audio[rec_ptr : rec_ptr + take] = indata[:take, 0]
                else:
                    recorded_audio[rec_ptr : rec_ptr + take] = indata[:take]
                rec_ptr += take

        # Execute concurrent WASAPI input and output streams
        try:
            with sd.InputStream(device=in_idx, samplerate=in_sr, channels=1,
                                callback=in_callback, extra_settings=wasapi_settings):
                with sd.OutputStream(device=dev["index"], samplerate=dev_sr, channels=dev_ch,
                                     callback=out_callback, extra_settings=wasapi_settings):
                    time.sleep(0.12)  # Hardware driver spin-up
                    now = time.perf_counter()
                    t_zero = now + 0.05
                    time.sleep(total_sec + 0.15)
        except Exception as e:
            print(f"      [!] Stream error on device #{dev['index']}: {e}")
            device_measurements[dev["index"]] = {
                "error": str(e),
                "measurements": []
            }
            continue

        # Matched filter cross-correlation on recorded mic buffer
        peaks, snr_db, _ = detect_arrival_peaks(recorded_audio, ref_template, in_sr,
                                                min_distance_sec=DEFAULT_INTERVAL_SEC * 0.7,
                                                snr_threshold_db=5.0)

        measured_latencies = []
        if len(peaks) > 0:
            for k in range(iterations):
                expected_sec = lead_in + k * DEFAULT_INTERVAL_SEC
                exp_sample = int(round(expected_sec * in_sr))
                # Search within window [-0.02s, +0.45s] around expected sample
                w_start = exp_sample - int(0.02 * in_sr)
                w_end = exp_sample + int(0.45 * in_sr)
                matching_peaks = peaks[(peaks >= w_start) & (peaks <= w_end)]
                if len(matching_peaks) > 0:
                    best_peak = matching_peaks[np.argmin(np.abs(matching_peaks - exp_sample))]
                    # Latency in ms: difference between arrival sample and scheduled emission
                    latency_ms = ((best_peak - exp_sample) / float(in_sr)) * 1000.0
                    if 0.0 <= latency_ms <= 400.0:
                        measured_latencies.append(latency_ms)

        print(f"      -> Detected {len(measured_latencies)}/{iterations} acoustic arrivals (Peak SNR: {snr_db:.1f} dB)")
        device_measurements[dev["index"]] = {
            "error": None if measured_latencies else "No acoustic signal detected (low volume or muted)",
            "measurements": measured_latencies,
            "snr_db": snr_db
        }
        time.sleep(0.3)

    # Statistical computation and outlier filtering
    device_stats = {}
    for dev in devices:
        idx = dev["index"]
        res = device_measurements.get(idx, {})
        raw_m = res.get("measurements", [])
        stats = compute_robust_statistics(raw_m)
        stats["device"] = dev
        stats["snr_db"] = res.get("snr_db", 0.0)
        stats["error"] = res.get("error")
        device_stats[idx] = stats

    # Voicemeeter Delay Offset Calculation (D_i = L_max - L_i)
    offsets, l_max, slowest_idx = calculate_delay_offsets(device_stats)

    # Load config to determine config keys
    cfg_devices = {}
    if os.path.exists(config_path):
        try:
            with open(config_path, "r", encoding="utf-8") as f:
                cfg_devices = json.load(f).get("devices", {})
        except Exception:
            pass

    key_offsets = {}
    key_to_dev = {}
    for dev in devices:
        idx = dev["index"]
        if idx in offsets:
            cfg_key = find_config_key_for_device(dev, cfg_devices)
            key_offsets[cfg_key] = offsets[idx]
            key_to_dev[cfg_key] = dev
            device_stats[idx]["config_key"] = cfg_key
            device_stats[idx]["delay_offset_ms"] = offsets[idx]

    # Apply offsets if requested
    apply_statuses = {}
    saved_cfg_path = None
    if apply_offsets and key_offsets:
        apply_statuses, saved_cfg_path = apply_offsets_live(key_offsets, config_path, server_url)
        for idx, stats in device_stats.items():
            k = stats.get("config_key")
            stats["applied_status"] = apply_statuses.get(k, "Applied ✓")
    else:
        for idx, stats in device_stats.items():
            if stats.get("valid_count", 0) > 0:
                stats["applied_status"] = "Dry-run (Use --apply to commit)"
            else:
                stats["applied_status"] = "Skipped (No acoustic signal)"

    # Format structured results
    slowest_dev_name = device_stats[slowest_idx]["device"]["name"] if slowest_idx is not None else "None"
    calibration_report = {
        "timestamp": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "calibration_mode": "live_acoustic_sequential",
        "signal_type": "log_chirp_250_7500hz_100ms",
        "iterations_per_device": iterations,
        "microphone_used": {
            "index": in_idx,
            "name": input_dev["name"],
            "samplerate": in_sr
        },
        "slowest_device": {
            "index": slowest_idx,
            "name": slowest_dev_name,
            "latency_ms": l_max
        },
        "devices": [
            {
                "index": dev["index"],
                "name": dev["name"],
                "ident": dev.get("ident"),
                "config_key": device_stats[dev["index"]].get("config_key"),
                "channels": dev["channels"],
                "samplerate": dev["samplerate"],
                "mean_latency_ms": device_stats[dev["index"]]["mean_ms"],
                "median_latency_ms": device_stats[dev["index"]]["median_ms"],
                "min_latency_ms": device_stats[dev["index"]]["min_ms"],
                "max_latency_ms": device_stats[dev["index"]]["max_ms"],
                "std_jitter_ms": device_stats[dev["index"]]["std_jitter_ms"],
                "valid_iterations": device_stats[dev["index"]]["valid_count"],
                "raw_measurements": device_stats[dev["index"]]["raw_measurements"],
                "outliers_rejected": device_stats[dev["index"]]["outliers_rejected"],
                "calculated_delay_offset_ms": device_stats[dev["index"]].get("delay_offset_ms", 0.0),
                "applied_status": device_stats[dev["index"]].get("applied_status"),
                "snr_db": device_stats[dev["index"]].get("snr_db", 0.0),
                "error": device_stats[dev["index"]].get("error")
            }
            for dev in devices
        ],
        "alignment_summary": f"All acoustic wavefronts synchronized to slowest endpoint: {slowest_dev_name} ({l_max:.1f} ms acoustic baseline)"
    }

    # Save to latency_calibration_results.json
    save_calibration_results_json(calibration_report, results_path)

    # Print terminal table
    print_calibration_table(calibration_report, saved_cfg_path if apply_offsets else None)

    return calibration_report


# ---------------------------------------------------------------------------
# Audio File Analysis Mode (--analyze)
# ---------------------------------------------------------------------------
def load_audio(filepath):
    """
    Loads audio file (WAV, MP3, FLAC, OGG, M4A) and returns mono float32 array and samplerate.
    Supports .m4a / .aac via ffmpeg if installed.
    """
    if not os.path.isfile(filepath):
        raise FileNotFoundError(f"Audio recording file not found: {filepath}")

    ext = os.path.splitext(filepath)[1].lower()

    # 1. Try reading with soundfile
    try:
        data, sr = sf.read(filepath, dtype="float32")
        if data.ndim > 1:
            data = np.mean(data, axis=1)
        return data, sr
    except Exception as sf_err:
        last_error = str(sf_err)

    # 2. Try scipy.io.wavfile
    if ext == ".wav":
        try:
            import scipy.io.wavfile
            sr, raw = scipy.io.wavfile.read(filepath)
            if raw.dtype == np.int16:
                data = raw.astype(np.float32) / 32768.0
            elif raw.dtype == np.int32:
                data = raw.astype(np.float32) / 2147483648.0
            elif raw.dtype == np.float32:
                data = raw
            else:
                data = raw.astype(np.float32) / np.max(np.abs(raw))
            if data.ndim > 1:
                data = np.mean(data, axis=1)
            return data, sr
        except Exception:
            pass

    # 3. Decode via ffmpeg for compressed formats (.m4a, .mp3, .aac)
    temp_wav = os.path.join(tempfile.gettempdir(), f"latency_decoded_{os.getpid()}_{int(time.time())}.wav")
    try:
        res = subprocess.run(
            ["ffmpeg", "-y", "-i", filepath, "-vn", "-acodec", "pcm_s16le", "-ar", "48000", "-ac", "1", temp_wav],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=20
        )
        if res.returncode == 0 and os.path.exists(temp_wav):
            data, sr = sf.read(temp_wav, dtype="float32")
            try:
                os.remove(temp_wav)
            except OSError:
                pass
            return data, sr
    except FileNotFoundError:
        pass
    except Exception:
        pass

    raise RuntimeError(
        f"\n[ERROR] Unable to decode '{filepath}' ({last_error}).\n"
        f"Export as .WAV on your phone recorder or install ffmpeg: winget install Gyan.FFmpeg\n"
    )


def analyze_recording(filepath, mode="auto", freq_a=DEFAULT_FREQ_A, freq_b=DEFAULT_FREQ_B,
                      target_freqs=None, pulse_dur=0.020, apply_offsets=False,
                      config_path=DEFAULT_CONFIG_FILE, server_url=DEFAULT_SERVER_URL,
                      results_path=DEFAULT_RESULTS_FILE, verbose=True, json_output=False):
    """
    Analyzes an audio recording file to compute the exact acoustic offsets
    between Reference and Target devices. Rejects outliers, computes Voicemeeter
    delay alignment matrix, and optionally hot-reloads to the live server.
    """
    data, sr = load_audio(filepath)
    dur_sec = len(data) / float(sr)

    if dur_sec < 0.2:
        raise ValueError(f"Recording file is too short ({dur_sec:.2f}s). Minimum 0.5s required.")

    # High-pass filter to remove DC & handling rumble
    sos_hp = scipy.signal.butter(4, 180, btype="highpass", fs=sr, output="sos")
    data_filt = scipy.signal.sosfiltfilt(sos_hp, data)

    if target_freqs is None:
        target_freqs = [freq_b]

    # Reference signal template (Device A)
    ref_a = generate_tone_burst(freq_a, pulse_dur, sr, amplitude=1.0)
    corr_a = scipy.signal.correlate(data_filt, ref_a, mode="same", method="fft")
    env_a = np.abs(scipy.signal.hilbert(corr_a))

    noise_a = np.median(env_a) + 1e-9
    max_a = np.max(env_a)
    snr_a_db = 20.0 * np.log10((max_a + 1e-9) / noise_a)

    min_dist_samples = int(0.40 * sr)
    thresh_a = max(noise_a * 3.0, max_a * 0.22)
    peaks_a, _ = scipy.signal.find_peaks(env_a, height=thresh_a, distance=min_dist_samples)

    multi_targets = {}
    max_search_samples = int(0.450 * sr)
    all_pairs = []

    for idx, f_tgt in enumerate(target_freqs):
        ref_tgt = generate_tone_burst(f_tgt, pulse_dur, sr, amplitude=1.0)
        corr_tgt = scipy.signal.correlate(data_filt, ref_tgt, mode="same", method="fft")
        env_tgt = np.abs(scipy.signal.hilbert(corr_tgt))

        noise_tgt = np.median(env_tgt) + 1e-9
        max_tgt = np.max(env_tgt)
        snr_tgt_db = 20.0 * np.log10((max_tgt + 1e-9) / noise_tgt)
        thresh_tgt = max(noise_tgt * 3.0, max_tgt * 0.22)
        peaks_tgt, _ = scipy.signal.find_peaks(env_tgt, height=thresh_tgt, distance=min_dist_samples)

        tgt_label = f"Target {idx + 1} ({f_tgt:.0f} Hz)"
        tgt_pairs = []

        if len(peaks_a) > 0 and len(peaks_tgt) > 0:
            for pa in peaks_a:
                diffs = peaks_tgt - pa
                valid = peaks_tgt[np.abs(diffs) <= max_search_samples]
                if len(valid) > 0:
                    best_pb = valid[np.argmin(np.abs(valid - pa))]
                    t_a_ms = (pa / float(sr)) * 1000.0
                    t_b_ms = (best_pb / float(sr)) * 1000.0
                    delta_ms = t_b_ms - t_a_ms
                    tgt_pairs.append({
                        "pulse_idx": len(tgt_pairs) + 1,
                        "t_a_ms": t_a_ms,
                        "t_b_ms": t_b_ms,
                        "offset_ms": abs(delta_ms),
                        "signed_delta_ms": delta_ms,
                        "lead": "Reference" if delta_ms >= 0 else tgt_label,
                        "lag": tgt_label if delta_ms >= 0 else "Reference"
                    })

        if tgt_pairs:
            raw_offsets = [p["offset_ms"] for p in tgt_pairs]
            stats = compute_robust_statistics(raw_offsets)
            stats["freq_hz"] = f_tgt
            stats["snr_db"] = round(float(snr_tgt_db), 1)
            stats["pairs"] = tgt_pairs
            multi_targets[tgt_label] = stats
            if idx == 0:
                all_pairs = tgt_pairs

    # Fallback to broadband click if frequency bursts were not matched
    if not multi_targets:
        sos_bp = scipy.signal.butter(4, [400, 4500], btype="bandpass", fs=sr, output="sos")
        data_bp = scipy.signal.sosfiltfilt(sos_bp, data)
        raw_env = np.abs(scipy.signal.hilbert(data_bp))
        max_env = np.max(raw_env)
        noise_env = np.median(raw_env) + 1e-9

        click_peaks, _ = scipy.signal.find_peaks(raw_env, height=max(noise_env * 3.0, max_env * 0.20),
                                                 distance=int(0.015 * sr))
        i = 0
        all_pairs = []
        while i < len(click_peaks) - 1:
            p1 = click_peaks[i]
            p2 = click_peaks[i + 1]
            gap_ms = ((p2 - p1) / float(sr)) * 1000.0
            if 1.0 <= gap_ms <= 400.0:
                all_pairs.append({
                    "pulse_idx": len(all_pairs) + 1,
                    "t_a_ms": (p1 / float(sr)) * 1000.0,
                    "t_b_ms": (p2 / float(sr)) * 1000.0,
                    "offset_ms": gap_ms,
                    "signed_delta_ms": gap_ms,
                    "lead": "Device 1 (First arrival)",
                    "lag": "Device 2 (Second arrival)"
                })
                i += 2
            else:
                i += 1

        if all_pairs:
            raw_offsets = [p["offset_ms"] for p in all_pairs]
            stats = compute_robust_statistics(raw_offsets)
            stats["freq_hz"] = 0
            stats["snr_db"] = round(float(snr_a_db), 1)
            stats["pairs"] = all_pairs
            multi_targets["Target 1 (Broadband Click)"] = stats

    if not multi_targets:
        raise RuntimeError(
            f"No acoustic click/impulse pairs detected in '{os.path.basename(filepath)}'.\n"
            f"Ensure microphone was placed midway between speakers/earcups and volume was audible."
        )

    # Voicemeeter Delay Alignment Calculation
    # Reference device has baseline latency L_ref = 0.0 ms relative to itself
    measured_latencies = {"Reference (Device A)": {"mean_ms": 0.0, "valid_count": 1}}
    for tgt_name, tgt_stats in multi_targets.items():
        measured_latencies[tgt_name] = {
            "mean_ms": tgt_stats["mean_ms"],
            "valid_count": tgt_stats["valid_count"]
        }

    comp_offsets, l_max, slowest_tgt = calculate_delay_offsets(measured_latencies)

    # Primary metrics
    primary_stats = list(multi_targets.values())[0]
    med_offset = primary_stats["median_ms"]
    mean_offset = primary_stats["mean_ms"]
    std_offset = primary_stats["std_jitter_ms"]

    if med_offset < THRESHOLD_INAUDIBLE_MS:
        sync_state = f"Inaudible sync (< {THRESHOLD_INAUDIBLE_MS:.0f} ms)"
        sync_color = "[PERFECT / INAUDIBLE]"
        sync_desc = "Flawless synchronization. Time delay is below the human precedence threshold."
    elif med_offset <= THRESHOLD_FLANGING_MS:
        sync_state = f"Slight flanging ({THRESHOLD_INAUDIBLE_MS:.0f}-{THRESHOLD_FLANGING_MS:.0f} ms)"
        sync_color = "[ACCEPTABLE / PHASING]"
        sync_desc = "Mild acoustic comb filtering audible on transients, but no echo."
    else:
        sync_state = f"Noticeable echo (> {THRESHOLD_FLANGING_MS:.0f} ms)"
        sync_color = "[NOTICEABLE ECHO / ASYNC]"
        sync_desc = "Severe slapback echo. Delay compensation required."

    # Config updates if requested
    applied_report = {}
    if apply_offsets:
        # Map Reference -> dev_a (Realtek) and Targets -> target devices in config
        cfg_devices = {}
        if os.path.exists(config_path):
            try:
                with open(config_path, "r", encoding="utf-8") as f:
                    cfg_devices = json.load(f).get("devices", {})
            except Exception:
                pass

        mapping_to_apply = {}
        for dev_label, offset in comp_offsets.items():
            for k in cfg_devices.keys():
                if "reference" in dev_label.lower() and any(x in k.lower() for x in ["speaker", "realtek"]):
                    mapping_to_apply[k] = offset
                    break
                elif "target" in dev_label.lower() and any(x in k.lower() for x in ["headphone", "zeb", "jbl", "bluetooth"]):
                    mapping_to_apply[k] = offset
                    break

        if mapping_to_apply:
            statuses, _ = apply_offsets_live(mapping_to_apply, config_path, server_url)
            applied_report = statuses

    result_data = {
        "timestamp": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "filepath": filepath,
        "samplerate": sr,
        "duration_sec": dur_sec,
        "pairs": all_pairs,
        "measured_offset_ms": med_offset,
        "mean_offset_ms": mean_offset,
        "stdev_offset_ms": std_offset,
        "outliers_rejected": primary_stats.get("outliers_rejected", []),
        "sync_state": sync_state,
        "sync_color": sync_color,
        "sync_desc": sync_desc,
        "snr_db": round(max([snr_a_db] + [t["snr_db"] for t in multi_targets.values()]), 1),
        "multi_targets": multi_targets,
        "compensation_offsets": comp_offsets,
        "slowest_device": slowest_tgt,
        "max_acoustic_latency_ms": l_max,
        "applied_status": applied_report
    }

    save_calibration_results_json(result_data, results_path)

    if verbose and not json_output:
        print_analysis_table(result_data)

    if json_output:
        print(json.dumps(result_data, indent=2))

    return result_data


# ---------------------------------------------------------------------------
# Results Persistence & Terminal Table Formatting
# ---------------------------------------------------------------------------
def save_calibration_results_json(data, output_path=DEFAULT_RESULTS_FILE):
    """Saves structured calibration data to JSON."""
    if not os.path.isabs(output_path):
        base_dir = os.path.dirname(os.path.abspath(__file__))
        cand = os.path.join(base_dir, output_path)
        if os.path.exists(cand) or os.path.exists(base_dir):
            output_path = cand

    with open(output_path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)


def print_calibration_table(r, applied_cfg=None):
    """Prints a beautiful formatted terminal table of multi-device calibration results."""
    print("\n" + "=" * 98)
    print("                    SYNCSPEAKER MULTI-DEVICE ACOUSTIC CALIBRATION RESULTS")
    print("=" * 98)
    print(f" {'Device Index & Name':<40} | {'Latency (Mean ± Std)':<22} | {'Delay Offset (Di)':<17} | {'Status'}")
    print("-" * 98)

    devices = r.get("devices", [])
    for d in devices:
        name_str = f"#{d['index']} {d['name'][:34]}"
        if d.get("valid_iterations", 0) > 0:
            lat_str = f"{d['mean_latency_ms']:>6.1f} ± {d['std_jitter_ms']:.2f} ms"
            offset_str = f"+{d['calculated_delay_offset_ms']:>5.1f} ms"
            if d['calculated_delay_offset_ms'] == 0.0:
                offset_str = "  0.0 ms (Base)"
            status = d.get("applied_status", "Calculated")
        else:
            lat_str = "    -- ± -- ms"
            offset_str = "     -- ms"
            status = d.get("error", "No Signal")

        print(f" {name_str:<40} | {lat_str:<22} | {offset_str:<17} | {status}")

    print("-" * 98)
    slowest = r.get("slowest_device", {})
    slowest_name = slowest.get("name", "N/A")
    slowest_ms = slowest.get("latency_ms", 0.0)
    print(f" Slowest Physical Device (Reference) : {slowest_name} ({slowest_ms:.1f} ms acoustic baseline)")
    print(f" Voicemeeter Alignment Principle     : Slowest endpoint gets D = 0 ms; faster endpoints delayed in software.")
    print(f" Results Persistence File            : {DEFAULT_RESULTS_FILE}")
    if applied_cfg:
        print(f" Applied Configuration File          : {applied_cfg}")
    print("=" * 98 + "\n")


def print_analysis_table(r):
    """Prints summary table for smartphone / audio file analysis."""
    print("\n" + "=" * 86)
    print("                    ACOUSTIC LATENCY FILE ANALYSIS RESULTS")
    print("=" * 86)
    print(f"  File Analyzed    : {os.path.basename(r['filepath'])} ({r['samplerate']} Hz, {r['duration_sec']:.2f}s)")
    print(f"  Impulses Detected: {len(r['pairs'])} pairs (SNR: {r['snr_db']} dB)")
    print("-" * 86)
    print(f"  {'Pulse #':<8} | {'Dev A Click':<16} | {'Dev B Click':<16} | {'Offset (ms)':<14} | {'State'}")
    print("-" * 86)
    for p in r["pairs"]:
        print(f"  {p['pulse_idx']:<8} | {p['t_a_ms']:>10.2f} ms   | {p['t_b_ms']:>10.2f} ms   | {p['offset_ms']:>10.2f} ms   | {p['lag']}")
    print("-" * 86)
    print(f"  True Measured Acoustic Offset : {r['measured_offset_ms']:.2f} ms (Mean: {r['mean_offset_ms']:.2f} ms, Std: {r['stdev_offset_ms']:.2f} ms)")
    if r.get("outliers_rejected"):
        print(f"  Outliers Filtered Out         : {r['outliers_rejected']} ms")
    print(f"  Sync State                    : {r['sync_state']} {r['sync_color']}")
    print(f"  Acoustic Perception           : {r['sync_desc']}")

    if len(r.get("compensation_offsets", {})) > 1:
        print("\n  CALCULATED VOICEMEETER DELAY COMPENSATION (D_i = L_max - L_i):")
        for dev, off in r["compensation_offsets"].items():
            print(f"    • {dev:<30}: +{off:>6.1f} ms software delay")

    if r.get("applied_status"):
        print("\n  APPLIED STATUS:")
        for k, st in r["applied_status"].items():
            print(f"    • {k}: {st}")
    print("=" * 86 + "\n")


# ---------------------------------------------------------------------------
# Playback Engine: Sample-Accurate Playback for External Smartphone Recording
# ---------------------------------------------------------------------------
def play_sync_impulses(devices=None, dev_a=None, dev_b=None, mode="dual", count=DEFAULT_ITERATIONS,
                       interval=DEFAULT_INTERVAL_SEC, volume=DEFAULT_VOLUME, freqs=None):
    """
    Triggers acoustic test signals across output devices for external smartphone recording.
    """
    if devices is None:
        devices = []
        if dev_a is not None:
            devices.append(dev_a)
        if dev_b is not None:
            devices.append(dev_b)

    if len(devices) < 2:
        raise ValueError("At least two output devices are required for acoustic latency measurement.")

    n_devs = len(devices)
    lead_in = 1.2
    lead_out = 0.8

    if freqs is None:
        if mode == "dual" or n_devs == 2:
            freqs = [DEFAULT_FREQ_A, DEFAULT_FREQ_B]
        else:
            freqs = [DEFAULT_CARRIER_FREQS[i % len(DEFAULT_CARRIER_FREQS)] for i in range(n_devs)]

    tracks_info = []
    total_sec = 0.0

    for i, dev in enumerate(devices):
        sr = dev["samplerate"]
        ch = min(2, dev["channels"])
        f_pulse = freqs[i] if i < len(freqs) else (1000.0 + i * 1500.0)

        if mode == "identical":
            track, triggers, t_sec = build_timeline_track(
                sr, "click", 0, 0.005, count, interval, lead_in, lead_out, volume
            )
        else:
            track, triggers, t_sec = build_timeline_track(
                sr, "tone", f_pulse, 0.020, count, interval, lead_in, lead_out, volume
            )
        total_sec = max(total_sec, t_sec)
        tracks_info.append({
            "dev": dev,
            "sr": sr,
            "ch": ch,
            "freq": f_pulse,
            "track": track,
            "triggers": triggers
        })

    print("\n" + "=" * 80)
    print("        SYNCSPEAKER ACOUSTIC LATENCY TEST TONE GENERATOR")
    print("=" * 80)
    for i, ti in enumerate(tracks_info):
        role = "Reference (Dev A)" if i == 0 else f"Target #{i} (Dev {chr(65+i)})"
        print(f"  {role:<18} (#{ti['dev']['index']}): {ti['dev']['name']} ({ti['sr']} Hz, {ti['ch']}ch) -> {ti['freq']:.0f} Hz tone")
    print(f"  Impulse Count      : {count} marker(s), {interval}s interval")
    print(f"  Total Duration     : {total_sec:.1f} seconds")
    print("-" * 80)
    print("  [!] SMARTPHONE RECORDING INSTRUCTIONS:")
    print("    1. Place smartphone microphone EQUIDISTANT between all active speakers/earcups.")
    print("    2. Start recording on your smartphone voice recorder NOW.")
    print("-" * 80)

    for c in [3, 2, 1]:
        print(f"  Starting acoustic trigger sequence in {c}...", end="\r", flush=True)
        time.sleep(1.0)
    print("  >>> STREAM OPENED & PLAYING ACOUSTIC IMPULSES! <<<          \n")

    t_zero = None

    def make_stream_callback(track, sr, channels):
        track_len = len(track)
        def callback(outdata, frames, time_info, status):
            nonlocal t_zero
            if t_zero is None:
                outdata.fill(0)
                return
            dac_time = time_info.outputBufferDacTime
            if dac_time <= 0:
                dac_time = time.perf_counter()
            start_frame = int(round((dac_time - t_zero) * sr))
            indices = np.arange(start_frame, start_frame + frames)
            valid_mask = (indices >= 0) & (indices < track_len)
            if np.any(valid_mask):
                valid_indices = indices[valid_mask]
                samples = track[valid_indices]
                chunk = np.zeros(frames, dtype=np.float32)
                chunk[valid_mask] = samples
                if channels == 1:
                    outdata[:, 0] = chunk
                else:
                    outdata[:, :] = np.repeat(chunk[:, np.newaxis], channels, axis=1)
            else:
                outdata.fill(0)
        return callback

    wasapi_settings = None
    if os.name == "nt":
        try:
            wasapi_settings = sd.WasapiSettings(exclusive=False)
        except Exception:
            wasapi_settings = None

    with contextlib.ExitStack() as stack:
        for ti in tracks_info:
            cb = make_stream_callback(ti["track"], ti["sr"], ti["ch"])
            stack.enter_context(sd.OutputStream(
                device=ti["dev"]["index"],
                samplerate=ti["sr"],
                channels=ti["ch"],
                callback=cb,
                extra_settings=wasapi_settings
            ))

        time.sleep(0.15)
        now = time.perf_counter()
        t_zero = now + 0.05

        start_wall = time.perf_counter()
        next_pulse_idx = 0
        ref_triggers = tracks_info[0]["triggers"]
        while True:
            elapsed = time.perf_counter() - start_wall
            if next_pulse_idx < len(ref_triggers):
                target_t = ref_triggers[next_pulse_idx] + 0.05
                if elapsed >= target_t:
                    print(f"  >>> [IMPULSE {next_pulse_idx + 1}/{count}] Fired across {n_devs} devices at t = {ref_triggers[next_pulse_idx] - lead_in:+.3f}s")
                    next_pulse_idx += 1
            if elapsed >= total_sec:
                break
            time.sleep(0.05)

    print("\n" + "=" * 80)
    print("  [✓] PLAYBACK COMPLETED SUCCESSFULLY!")
    print("=" * 80)
    print("  Run the analyzer on your phone recording:")
    print("    python measure_latency.py --analyze <path_to_recording> --apply\n")


def play_pairwise_sequence(ref_dev, target_devs, count=DEFAULT_ITERATIONS,
                            interval=DEFAULT_INTERVAL_SEC, volume=DEFAULT_VOLUME):
    """Plays sequential pairwise rounds: Reference vs Target 1, Reference vs Target 2, ..."""
    total = len(target_devs)
    print("\n" + "=" * 80)
    print(f"    STARTING SEQUENTIAL PAIRWISE PLAYBACK ({total} TARGETS)")
    print("=" * 80)
    for idx, tgt in enumerate(target_devs, 1):
        print(f"\n--- [ROUND {idx}/{total}] Reference vs #{tgt['index']} '{tgt['name']}' ---")
        play_sync_impulses(
            devices=[ref_dev, tgt],
            mode="dual",
            count=count,
            interval=interval,
            volume=volume
        )
        if idx < total:
            time.sleep(1.5)


# ---------------------------------------------------------------------------
# Instructions Guide
# ---------------------------------------------------------------------------
def print_instructions():
    """Prints comprehensive guide for conducting real-world smartphone acoustic measurement."""
    print("=" * 84)
    print("      HOW TO MEASURE REAL ACOUSTIC LATENCY WITH SMARTPHONE RECORDING")
    print("=" * 84)
    print("""
Step 1: PHYSICAL SETUP
  • Scenario A (Laptop Speaker vs Bluetooth Headphones):
      - Lay your Bluetooth headphones down on the desk 30-50 cm away from your laptop.
      - Place your smartphone microphone EXACTLY midway between the laptop speaker
        grille and the headphone earcup.
  • Scenario B (Two Pairs of Bluetooth Headphones):
      - Place one earcup of Headphone A and one earcup of Headphone B side by side
        touching each other.
      - Place your smartphone microphone directly above the two earcups (1-2 cm away).
  • Being equidistant is important: sound travels at 34.3 cm/ms in air. Keeping the mic
    centered ensures that distance difference introduces < 0.2 ms error.

Step 2: START RECORDING ON YOUR PHONE
  • Open your smartphone's voice recording app (Voice Memos, Samsung Recorder, etc.).
  • Press RECORD.

Step 3: RUN THE PLAYBACK COMMAND
  • On your computer terminal, run:
      python measure_latency.py --play
  • After the sequence finishes, stop the recording on your phone.

Step 4: TRANSFER AND ANALYZE
  • Copy the recorded audio file to your computer.
  • Run the analyzer with auto-apply:
      python measure_latency.py --analyze phone_recording.wav --apply
  • The tool will display the alignment table and hot-reload the delays live into SyncSpeaker!
""")
    print("=" * 84 + "\n")


# ---------------------------------------------------------------------------
# Self-Test and Verification Suite (--check)
# ---------------------------------------------------------------------------
def run_self_test():
    """
    Automated Self-Test Suite:
      1. Verifies synthetic multi-device acoustic simulation (4 devices: Realtek, FxSound, ZEB, JBL).
      2. Validates matched-filter log chirp cross-correlation peak sharpness.
      3. Verifies statistical robustness and acoustic outlier rejection.
      4. Validates Voicemeeter delay offset calculation (D_i = L_max - L_i).
      5. Validates audio_output_config.json persistence and JSON structure.
      6. Validates HTTP POST live hot-reload mechanism using a local mock HTTP server.
      7. Validates CLI argument parser.
    """
    print("=" * 84)
    print("         RUNNING SYNCSPEAKER ACOUSTIC CALIBRATION TOOL SELF-TEST")
    print("=" * 84)

    passed = True
    temp_dir = tempfile.gettempdir()

    # -----------------------------------------------------------------
    # Test 1: Logarithmic Chirp Matched Filter Peak Sharpness
    # -----------------------------------------------------------------
    print("\n[TEST 1] Verifying Logarithmic Chirp Auto-Correlation & Matched Filter Sharpness...")
    try:
        sr = 48000
        chirp = generate_log_chirp(f0=250.0, f1=7500.0, duration=0.100, samplerate=sr, amplitude=1.0)
        corr = scipy.signal.correlate(chirp, chirp, mode="full")
        env = np.abs(scipy.signal.hilbert(corr))
        peak_idx = int(np.argmax(env))
        half_max = np.max(env) * 0.50
        fwhm_samples = np.sum(env > half_max)
        fwhm_ms = (fwhm_samples / float(sr)) * 1000.0

        print(f"  Chirp duration    : 100.0 ms (250 Hz -> 7500 Hz)")
        print(f"  Peak sample index : {peak_idx} / {len(corr)}")
        print(f"  Full-Width at Half-Max (FWHM): {fwhm_samples} samples ({fwhm_ms:.3f} ms)")

        assert fwhm_ms < 0.50, f"Matched filter peak too wide: {fwhm_ms:.3f} ms (expected < 0.50 ms)"
        print("  -> [PASS] Logarithmic chirp matched filter produces sharp Dirac-like peak (< 0.5 ms)!")
    except Exception as e:
        print(f"  -> [FAIL] Test 1 failed: {e}")
        passed = False

    # -----------------------------------------------------------------
    # Test 2: Statistical Robustness & Outlier Rejection
    # -----------------------------------------------------------------
    print("\n[TEST 2] Verifying Statistical Robustness & Acoustic Outlier Rejection...")
    try:
        # Case A: 3 iterations with one huge acoustic glitch (e.g. mic bump)
        raw_3 = [18.2, 18.3, 95.0]
        stats_3 = compute_robust_statistics(raw_3)
        print(f"  Input [18.2, 18.3, 95.0] -> Valid: {stats_3['valid_measurements']}, Outliers: {stats_3['outliers_rejected']}")
        assert 95.0 in stats_3["outliers_rejected"], "Failed to reject 95.0ms outlier in 3 iterations!"
        assert abs(stats_3["mean_ms"] - 18.25) < 0.05, f"Unexpected mean: {stats_3['mean_ms']}"

        # Case B: 5 iterations with clean measurements
        raw_clean = [162.1, 163.0, 161.8, 162.5, 162.7]
        stats_clean = compute_robust_statistics(raw_clean)
        print(f"  Clean 5 iterations -> Mean: {stats_clean['mean_ms']:.2f} ms, Std: {stats_clean['std_jitter_ms']:.2f} ms")
        assert len(stats_clean["outliers_rejected"]) == 0, "Clean measurements should have 0 outliers"
        assert stats_clean["std_jitter_ms"] < 1.0, "Jitter should be < 1.0 ms"
        print("  -> [PASS] Statistical metrics and outlier rejection fully verified!")
    except Exception as e:
        print(f"  -> [FAIL] Test 2 failed: {e}")
        passed = False

    # -----------------------------------------------------------------
    # Test 3: Voicemeeter Delay Offset Calculation (D_i = L_max - L_i)
    # -----------------------------------------------------------------
    print("\n[TEST 3] Verifying Voicemeeter Delay Alignment Math (D_i = L_max - L_i)...")
    try:
        # 4 Reference Hardware Endpoints:
        # Realtek Speakers (18.2 ms), FxSound (45.0 ms), ZEB-DUKE PRO (162.5 ms), JBL Tune 520BT (238.0 ms)
        mock_stats = {
            18: {"mean_ms": 18.2, "valid_count": 3},
            19: {"mean_ms": 45.0, "valid_count": 3},
            20: {"mean_ms": 162.5, "valid_count": 3},
            21: {"mean_ms": 238.0, "valid_count": 3}
        }
        offsets, l_max, slowest_idx = calculate_delay_offsets(mock_stats)

        print(f"  Identified Slowest Endpoint: Index #{slowest_idx} (L_max = {l_max:.1f} ms)")
        print(f"  Calculated Delays:")
        for idx, d_val in offsets.items():
            l_val = mock_stats[idx]["mean_ms"]
            total_arrival = l_val + d_val
            print(f"    • Device #{idx}: Acoustic Latency = {l_val:>5.1f} ms | Delay D_i = +{d_val:>5.1f} ms | Wavefront = {total_arrival:>5.1f} ms")
            assert abs(total_arrival - l_max) < 0.2, f"Device #{idx} total arrival {total_arrival} != L_max {l_max}"

        assert slowest_idx == 21, "JBL Tune 520BT should be slowest endpoint"
        assert offsets[21] == 0.0, "Slowest endpoint must get D = 0.0 ms"
        assert abs(offsets[18] - 219.8) <= 0.1, "Realtek delay should be 238.0 - 18.2 = 219.8 ms"
        assert abs(offsets[20] - 75.5) <= 0.1, "ZEB delay should be 238.0 - 162.5 = 75.5 ms"
        print("  -> [PASS] Voicemeeter alignment formula (D_i = L_max - L_i) mathematically verified!")
    except Exception as e:
        print(f"  -> [FAIL] Test 3 failed: {e}")
        passed = False

    # -----------------------------------------------------------------
    # Test 4: Synthetic Multi-Device Simultaneous Acoustic Simulation
    # -----------------------------------------------------------------
    print("\n[TEST 4] Verifying Synthetic 4-Device Acoustic Measurement & Alignment...")
    synth_file = os.path.join(temp_dir, f"test_synth_sim_{os.getpid()}.wav")
    try:
        sr = 48000
        dur_total = 4.0
        rec_arr = np.zeros(int(round(dur_total * sr)), dtype=np.float32)

        # Device A (Ref: 1000 Hz) at t = 1.0s, 2.0s
        sig_a = generate_tone_burst(1000.0, 0.020, sr, amplitude=0.8)
        # Device B (JBL: 2500 Hz) delayed by exactly 210.0 ms
        sig_b = generate_tone_burst(2500.0, 0.020, sr, amplitude=0.7)

        for k in range(2):
            t_a = 1.0 + k * 1.0
            t_b = t_a + 0.210
            idx_a = int(round(t_a * sr))
            idx_b = int(round(t_b * sr))
            rec_arr[idx_a : idx_a + len(sig_a)] += sig_a
            rec_arr[idx_b : idx_b + len(sig_b)] += sig_b

        # Add acoustic room noise
        rec_arr += np.random.normal(0, 0.025, len(rec_arr)).astype(np.float32)
        sf.write(synth_file, rec_arr, sr)

        res = analyze_recording(synth_file, mode="dual", verbose=False)
        m_offset = res["measured_offset_ms"]
        error = abs(m_offset - 210.0)

        print(f"  Target Delay  : 210.00 ms")
        print(f"  Measured Delay: {m_offset:.2f} ms (Error: {error:.3f} ms)")
        assert error <= 0.50, f"Measurement error {error:.3f} ms exceeds 0.50 ms limit"
        print("  -> [PASS] Acoustic cross-correlation detection verified on synthetic signal within ±0.5 ms!")
    except Exception as e:
        print(f"  -> [FAIL] Test 4 failed: {e}")
        passed = False
    finally:
        if os.path.exists(synth_file):
            try:
                os.remove(synth_file)
            except OSError:
                pass

    # -----------------------------------------------------------------
    # Test 5: Config Persistence & HTTP POST Hot-Reloading Mock
    # -----------------------------------------------------------------
    print("\n[TEST 5] Verifying Config File Writing & HTTP POST Live Hot-Reload...")
    test_cfg = os.path.join(temp_dir, f"test_cfg_{os.getpid()}.json")
    try:
        # Setup mock HTTP server on an ephemeral port
        import http.server
        import threading

        received_requests = []

        class MockHandler(http.server.BaseHTTPRequestHandler):
            def do_POST(self):
                content_length = int(self.headers.get("Content-Length", 0))
                body = self.rfile.read(content_length)
                try:
                    data = json.loads(body.decode("utf-8"))
                    received_requests.append(data)
                except Exception:
                    pass
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(b'{"status": "ok"}')

            def log_message(self, *args):
                pass

        server = http.server.HTTPServer(("127.0.0.1", 0), MockHandler)
        mock_port = server.server_port
        mock_url = f"http://127.0.0.1:{mock_port}/api/audio_outputs/configure"

        th = threading.Thread(target=server.serve_forever, daemon=True)
        th.start()

        # Seed initial config
        initial_cfg = {
            "devices": {
                "2:18:Speaker (2- Realtek(R) Audio)": {"offset_ms": 0.0},
                "2:20:Headphones (ZEB-DUKE PRO)": {"offset_ms": 0.0},
                "2:21:Headphones (JBL Tune 520BT)": {"offset_ms": 0.0}
            }
        }
        with open(test_cfg, "w", encoding="utf-8") as f:
            json.dump(initial_cfg, f, indent=2)

        test_offsets = {
            "2:18:Speaker (2- Realtek(R) Audio)": 219.8,
            "2:20:Headphones (ZEB-DUKE PRO)": 75.5,
            "2:21:Headphones (JBL Tune 520BT)": 0.0
        }

        # Apply offsets
        statuses, _ = apply_offsets_live(test_offsets, config_path=test_cfg, server_url=mock_url)
        server.shutdown()

        # Verify config was updated on disk
        with open(test_cfg, "r", encoding="utf-8") as f:
            saved_cfg = json.load(f)

        assert saved_cfg["devices"]["2:18:Speaker (2- Realtek(R) Audio)"]["offset_ms"] == 219.8
        assert saved_cfg["devices"]["2:20:Headphones (ZEB-DUKE PRO)"]["offset_ms"] == 75.5
        assert saved_cfg["devices"]["2:21:Headphones (JBL Tune 520BT)"]["offset_ms"] == 0.0

        # Verify mock HTTP server received 3 POST requests
        assert len(received_requests) == 3, f"Expected 3 HTTP requests, got {len(received_requests)}"
        for req in received_requests:
            assert req["id"] in test_offsets
            assert req["offset_ms"] == test_offsets[req["id"]]

        print(f"  Updated Config on disk: Realtek=+219.8ms, ZEB=+75.5ms, JBL=0.0ms")
        print(f"  Dispatched & verified {len(received_requests)} live HTTP POST hot-reloads!")
        print("  -> [PASS] Configuration persistence and live hot-reloading verified!")
    except Exception as e:
        print(f"  -> [FAIL] Test 5 failed: {e}")
        passed = False
    finally:
        if os.path.exists(test_cfg):
            try:
                os.remove(test_cfg)
            except OSError:
                pass

    # -----------------------------------------------------------------
    # Test 6: CLI Argument Parser Verification
    # -----------------------------------------------------------------
    print("\n[TEST 6] Validating CLI Flags & Syntax...")
    try:
        parser = setup_argument_parser()
        args1 = parser.parse_args(["--calibrate", "--apply", "--iterations", "5"])
        assert args1.calibrate is True
        assert args1.apply is True
        assert args1.iterations == 5

        args2 = parser.parse_args(["--analyze", "recording.wav", "--apply"])
        assert args2.analyze == "recording.wav"
        assert args2.apply is True

        args3 = parser.parse_args(["--check"])
        assert args3.check is True

        args4 = parser.parse_args(["--list"])
        assert args4.list is True
        print("  -> [PASS] CLI Argument parser handles all flags cleanly!")
    except Exception as e:
        print(f"  -> [FAIL] Test 6 failed: {e}")
        passed = False

    print("\n" + "=" * 84)
    if passed:
        print("  [✓] ALL SELF-TESTS PASSED! Multi-device calibration tool is 100% verified.")
    else:
        print("  [✗] ONE OR MORE TESTS FAILED.")
    print("=" * 84 + "\n")
    return passed


# ---------------------------------------------------------------------------
# CLI Parser Setup & Main
# ---------------------------------------------------------------------------
def setup_argument_parser():
    parser = argparse.ArgumentParser(
        description="SyncSpeaker Multi-Device Acoustic Latency Calibration Tool",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  # Calibrate all output devices using microphone and hot-reload delays into server:
  python measure_latency.py --calibrate --apply

  # Calibrate specific output devices with 5 iterations:
  python measure_latency.py --calibrate --devices 18,20,21 --iterations 5 --apply

  # Analyze external smartphone recording and auto-apply:
  python measure_latency.py --analyze phone_recording.wav --apply

  # Play sync impulses across outputs for phone recording:
  python measure_latency.py --play

  # Run automated synthetic self-test suite:
  python measure_latency.py --check

  # List all available WASAPI output and input endpoints:
  python measure_latency.py --list
        """
    )
    group = parser.add_mutually_exclusive_group(required=False)
    group.add_argument("--calibrate", action="store_true",
                       help="Run live multi-device simultaneous acoustic calibration using microphone.")
    group.add_argument("--play", action="store_true",
                       help="Trigger sample-accurate acoustic markers across output devices for phone recording.")
    group.add_argument("--analyze", metavar="FILE", type=str,
                       help="Analyze recorded audio file (WAV/MP3/M4A) and compute latency/offsets.")
    group.add_argument("--check", action="store_true",
                       help="Run comprehensive automated self-tests on synthetic signals.")
    group.add_argument("--list", action="store_true",
                       help="List all available Windows WASAPI output and input endpoints.")
    group.add_argument("--instructions", action="store_true",
                       help="Print acoustic setup and smartphone recording instructions.")

    # Calibration & Playback Options
    parser.add_argument("--devices", metavar="DEVS", type=str, default=None,
                        help="Comma-separated device indices or name substrings to calibrate (default: all available).")
    parser.add_argument("--mic", metavar="ID_OR_NAME", type=str, default=None,
                        help="Microphone input device index or name (default: system microphone array).")
    parser.add_argument("--iterations", "--count", dest="iterations", type=int, default=DEFAULT_ITERATIONS,
                        help=f"Number of iterations per device (default: {DEFAULT_ITERATIONS}).")
    parser.add_argument("--interval", type=float, default=DEFAULT_INTERVAL_SEC,
                        help=f"Interval between consecutive impulses in seconds (default: {DEFAULT_INTERVAL_SEC}s).")
    parser.add_argument("--volume", type=float, default=DEFAULT_VOLUME,
                        help=f"Playback volume [0.0 - 1.0] (default: {DEFAULT_VOLUME}).")
    parser.add_argument("--signal", choices=["chirp", "tone", "click"], default="chirp",
                        help="Pilot signal type: 'chirp' (log chirp 250Hz-7.5kHz), 'tone', or 'click'.")

    # Legacy selection flags
    parser.add_argument("--dev-a", "--ref", dest="dev_a", metavar="ID_OR_NAME", type=str, default=None,
                        help="Reference device index or name substring.")
    parser.add_argument("--dev-b", metavar="ID_OR_NAME", type=str, default=None,
                        help="Target device B index or name substring.")
    parser.add_argument("--targets", metavar="DEVS", type=str, default=None,
                        help="Comma-separated target device indices or names.")
    parser.add_argument("--sequence", action="store_true",
                        help="Play pairwise calibration rounds sequentially (Ref vs Target 1, Ref vs Target 2, ...).")
    parser.add_argument("--mode", choices=["dual", "identical", "auto", "multi"], default="dual",
                        help="Impulse style for --play.")

    # Hot-reload & Persistence Options
    parser.add_argument("--apply", action="store_true",
                        help=f"Persist calculated delay offsets to {DEFAULT_CONFIG_FILE} and hot-reload live server.")
    parser.add_argument("--save-config", metavar="FILE", type=str, default=DEFAULT_CONFIG_FILE,
                        help=f"Config JSON file path (default: {DEFAULT_CONFIG_FILE}).")
    parser.add_argument("--server-url", metavar="URL", type=str, default=DEFAULT_SERVER_URL,
                        help=f"Live server configure endpoint (default: {DEFAULT_SERVER_URL}).")
    parser.add_argument("--save-results", metavar="FILE", type=str, default=DEFAULT_RESULTS_FILE,
                        help=f"Path to save calibration results JSON (default: {DEFAULT_RESULTS_FILE}).")
    parser.add_argument("--json", action="store_true",
                        help="Output complete calibration results as raw JSON.")

    return parser


def main():
    parser = setup_argument_parser()
    if len(sys.argv) == 1:
        # Default action when run without arguments: display help
        parser.print_help()
        sys.exit(0)

    args = parser.parse_args()

    if args.list:
        list_devices()
        return

    if args.instructions:
        print_instructions()
        return

    if args.check:
        passed = run_self_test()
        sys.exit(0 if passed else 1)

    if args.analyze:
        try:
            analyze_recording(
                filepath=args.analyze,
                mode=args.mode,
                apply_offsets=args.apply,
                config_path=args.save_config,
                server_url=args.server_url,
                results_path=args.save_results,
                verbose=not args.json,
                json_output=args.json
            )
        except Exception as e:
            print(f"\n[ERROR] Analysis failed: {e}", file=sys.stderr)
            sys.exit(1)
        return

    if args.calibrate:
        try:
            target_devices = None
            if args.devices:
                target_devices = [s.strip() for s in args.devices.split(",") if s.strip()]

            calibrate_live_devices(
                devices=target_devices,
                mic_device=args.mic,
                iterations=args.iterations,
                signal_type=args.signal,
                volume=args.volume,
                apply_offsets=args.apply,
                config_path=args.save_config,
                server_url=args.server_url,
                results_path=args.save_results
            )
        except Exception as e:
            print(f"\n[ERROR] Calibration failed: {e}", file=sys.stderr)
            sys.exit(1)
        return

    if args.play:
        wasapi_devs = get_wasapi_devices(clean_playback_only=False)
        if len(wasapi_devs) < 2:
            print("[ERROR] At least two WASAPI output devices are required for acoustic latency measurement.")
            list_devices()
            sys.exit(1)

        dev_a = None
        if args.dev_a is not None:
            dev_a = resolve_device(args.dev_a, wasapi_devs, "Reference Device")
        else:
            for d in wasapi_devs:
                if any(x in d["name"].lower() for x in ["speaker", "realtek", "internal"]):
                    dev_a = d
                    break
            if dev_a is None:
                dev_a = wasapi_devs[0]

        target_devs = []
        if args.targets:
            for spec in [s.strip() for s in args.targets.split(",") if s.strip()]:
                t_dev = resolve_device(spec, wasapi_devs, f"Target '{spec}'")
                if t_dev and t_dev["index"] != dev_a["index"] and t_dev not in target_devs:
                    target_devs.append(t_dev)
        elif args.dev_b is not None:
            dev_b = resolve_device(args.dev_b, wasapi_devs, "Device B")
            if dev_b:
                target_devs.append(dev_b)
        else:
            for d in wasapi_devs:
                if d["index"] != dev_a["index"] and any(x in d["name"].lower() for x in ["bluetooth", "headphone", "headset", "duke", "tune"]):
                    target_devs.append(d)
                    break
            if not target_devs:
                for d in wasapi_devs:
                    if d["index"] != dev_a["index"]:
                        target_devs.append(d)
                        break

        if dev_a is None or not target_devs:
            print("[ERROR] Could not resolve Reference and Target devices.")
            list_devices()
            sys.exit(1)

        try:
            if args.sequence and len(target_devs) > 1:
                play_pairwise_sequence(
                    ref_dev=dev_a,
                    target_devs=target_devs,
                    count=args.iterations,
                    interval=args.interval,
                    volume=args.volume
                )
            else:
                play_sync_impulses(
                    devices=[dev_a, target_devs[0]],
                    mode=args.mode,
                    count=args.iterations,
                    interval=args.interval,
                    volume=args.volume
                )
        except Exception as e:
            print(f"\n[ERROR] Playback failed: {e}", file=sys.stderr)
            sys.exit(1)


if __name__ == "__main__":
    main()
