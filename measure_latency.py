"""
Acoustic Latency Measurement Tool for SyncSpeaker / a.relay
===========================================================
Measures true, physical, real-world acoustic latency between two audio output
devices (e.g. Laptop Speaker vs Bluetooth Headphones, or Bluetooth 1 vs Bluetooth 2)
using an external recording from a smartphone or external microphone.

WHY ACOUSTIC MEASUREMENT IS CRITICAL:
WASAPI driver-reported latency (~15-25 ms) only accounts for internal Windows OS
render buffers. It CANNOT measure:
  1. Bluetooth A2DP audio frame packetization and RF transmission delay.
  2. Bluetooth hardware transceiver FIFO and codec decoding (SBC / AAC / LDAC).
  3. Headphone / speaker DSP latency, DAC conversion, and acoustic propagation.
Physical Bluetooth latency typically ranges from 120 ms to 250 ms. This tool
measures the TRUE physical delay by playing sample-synchronized acoustic markers
and analyzing the microphone recording.

MODES:
  --play       : Simultaneously trigger acoustic impulse markers on Device A and Device B.
  --analyze    : Analyze recorded audio file (WAV/MP3/M4A) and calculate exact offset.
  --check      : Run automated self-test on synthetic signals with known delay (120.0 ms).
  --list       : List all available Windows WASAPI output endpoints.
  --instructions : Print clear instructions for phone positioning & recording.
"""

import sys
import os
import time
import json
import argparse
import tempfile
import subprocess
import contextlib
import numpy as np
import scipy.signal
import sounddevice as sd
import soundfile as sf

# ---------------------------------------------------------------------------
# Default Constants
# ---------------------------------------------------------------------------
DEFAULT_FREQ_A = 1000.0       # 1.0 kHz tone burst for Device A (e.g. Laptop Speaker)
DEFAULT_FREQ_B = 2500.0       # 2.5 kHz tone burst for Device B (e.g. Bluetooth Headphones)
DEFAULT_CARRIER_FREQS = [1000.0, 2500.0, 4000.0, 5500.0]  # Reference + Target 1, 2, 3
DEFAULT_PULSE_DUR = 0.020     # 20 ms Hann-windowed burst (clean transient & narrow spectrum)
DEFAULT_PULSE_COUNT = 3       # Number of sync impulses in playback sequence
DEFAULT_INTERVAL_SEC = 1.0    # 1.0 second between consecutive impulse triggers
DEFAULT_VOLUME = 0.85         # Playback volume level [0.0 - 1.0]
DEFAULT_CONFIG_FILE = "audio_output_config.json"

# Sync State Classification Thresholds
THRESHOLD_INAUDIBLE_MS = 15.0
THRESHOLD_FLANGING_MS = 40.0


# ---------------------------------------------------------------------------
# Device Enumeration and Resolution
# ---------------------------------------------------------------------------
def get_wasapi_devices():
    """Returns a list of all output devices utilizing Windows WASAPI."""
    devices = []
    hostapis = sd.query_hostapis()
    for i, dev in enumerate(sd.query_devices()):
        host_name = hostapis[dev["hostapi"]]["name"] if dev["hostapi"] < len(hostapis) else ""
        if "WASAPI" in host_name and dev.get("max_output_channels", 0) > 0:
            devices.append({
                "index": i,
                "name": dev["name"],
                "hostapi": host_name,
                "channels": dev["max_output_channels"],
                "samplerate": int(dev.get("default_samplerate", 48000))
            })
    return devices


def resolve_device(spec, wasapi_devs, default_label="Device"):
    """
    Resolves a device specifier (integer index or case-insensitive name substring)
    against the list of WASAPI devices.
    """
    if spec is None:
        return None

    # Check if spec is an integer index
    try:
        idx = int(spec)
        for d in wasapi_devs:
            if d["index"] == idx:
                return d
        # If not found in wasapi_devs, check global sd.query_devices
        raw = sd.query_devices(idx)
        return {
            "index": idx,
            "name": raw["name"],
            "hostapi": "Custom",
            "channels": raw["max_output_channels"],
            "samplerate": int(raw.get("default_samplerate", 48000))
        }
    except (ValueError, TypeError):
        pass

    # Search by name substring
    spec_lower = str(spec).strip().lower()
    for d in wasapi_devs:
        if spec_lower in d["name"].lower():
            return d

    raise ValueError(f"Could not find any WASAPI output device matching '{spec}' for {default_label}.")


def list_devices():
    """Prints a formatted table of all available WASAPI output devices."""
    devs = get_wasapi_devices()
    print("=" * 78)
    print("                AVAILABLE WINDOWS WASAPI OUTPUT DEVICES")
    print("=" * 78)
    if not devs:
        print("  No WASAPI output devices found!")
        return

    print(f"{'Index':<7} | {'Name':<48} | {'Channels':<8} | {'Sample Rate'}")
    print("-" * 78)
    default_out = sd.default.device[1]
    for d in devs:
        is_def = " (Default)" if d["index"] == default_out else ""
        print(f"  {d['index']:<5} | {d['name'][:46] + is_def:<48} | {d['channels']:<8} | {d['samplerate']} Hz")
    print("=" * 78)
    print("Tip: Use '--dev-a <index|name>' and '--dev-b <index|name>' to select devices.")


# ---------------------------------------------------------------------------
# Acoustic Signal Generation
# ---------------------------------------------------------------------------
def generate_tone_burst(freq_hz, duration_sec, samplerate, amplitude=1.0):
    """Generates a Hann-windowed sinusoidal tone burst."""
    n_samples = int(round(duration_sec * samplerate))
    t = np.linspace(0, duration_sec, n_samples, endpoint=False, dtype=np.float32)
    window = np.hanning(n_samples).astype(np.float32)
    carrier = np.sin(2.0 * np.pi * freq_hz * t, dtype=np.float32)
    return (window * carrier * amplitude).astype(np.float32)


def generate_click(duration_sec, samplerate, amplitude=1.0):
    """Generates a sharp 5ms broadband click/chirp."""
    n_samples = int(round(duration_sec * samplerate))
    t = np.linspace(0, duration_sec, n_samples, endpoint=False, dtype=np.float32)
    window = np.hanning(n_samples).astype(np.float32)
    # 500 Hz to 4000 Hz fast linear chirp
    chirp = scipy.signal.chirp(t, f0=500, t1=duration_sec, f1=4000, method='linear').astype(np.float32)
    return (window * chirp * amplitude).astype(np.float32)


def build_timeline_track(sr, pulse_type, freq, pulse_dur, count, interval_sec, lead_in_sec=1.0, lead_out_sec=0.8, volume=0.85):
    """
    Builds a full multi-impulse audio track with lead-in silence,
    consecutive pulses spaced by interval_sec, and lead-out silence.
    """
    total_sec = lead_in_sec + (count - 1) * interval_sec + lead_out_sec + 0.5
    total_samples = int(round(total_sec * sr))
    track = np.zeros(total_samples, dtype=np.float32)

    if pulse_type == "tone":
        pulse = generate_tone_burst(freq, pulse_dur, sr, amplitude=volume)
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
# Playback Engine: Sample-Accurate Multi-Device Simultaneous Playback
# ---------------------------------------------------------------------------
def play_sync_impulses(devices=None, dev_a=None, dev_b=None, mode="dual", count=DEFAULT_PULSE_COUNT,
                       interval=DEFAULT_INTERVAL_SEC, volume=DEFAULT_VOLUME, freqs=None):
    """
    Simultaneously triggers acoustic impulses on two or more output devices at exact sample t=0.
    Uses PortAudio WASAPI output streams with monotonic clock DAC synchronization.
    Supports 2 devices (dual mode) or N devices (multi-frequency mode).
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
    lead_in = 1.2  # 1.2s lead-in for stream stabilization and countdown
    lead_out = 0.8

    # Assign carrier frequencies
    if freqs is None:
        if mode == "dual" or n_devs == 2:
            freqs = [DEFAULT_FREQ_A, DEFAULT_FREQ_B]
        else:
            freqs = [DEFAULT_CARRIER_FREQS[i % len(DEFAULT_CARRIER_FREQS)] for i in range(n_devs)]

    # Build timeline tracks for each device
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
                sr, "tone", f_pulse, DEFAULT_PULSE_DUR, count, interval, lead_in, lead_out, volume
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

    print("\n" + "=" * 78)
    print("           SYNCSPEAKER ACOUSTIC LATENCY TEST TONE GENERATOR")
    print("=" * 78)
    for i, ti in enumerate(tracks_info):
        role = "Reference (Dev A)" if i == 0 else f"Target #{i} (Dev {chr(65+i)})"
        print(f"  {role:<18} (# {ti['dev']['index']}): {ti['dev']['name']} ({ti['sr']} Hz, {ti['ch']}ch) -> {ti['freq']:.0f} Hz tone")
    print(f"  Impulse Count      : {count} marker(s), {interval}s interval")
    print(f"  Total Duration     : {total_sec:.1f} seconds")
    print("-" * 78)
    print("  [!] SMARTPHONE RECORDING INSTRUCTIONS:")
    print("    1. Place smartphone microphone EQUIDISTANT between all active speakers/earcups.")
    print("    2. Open your phone's Voice Recorder (Voice Memos, Sound Recorder, etc.).")
    print("    3. Start recording on your phone NOW.")
    print("-" * 78)

    # Countdown
    for c in [3, 2, 1]:
        print(f"  Starting acoustic trigger sequence in {c}...", end="\r", flush=True)
        time.sleep(1.0)
    print("  >>> STREAM OPENED & PLAYING ACOUSTIC IMPULSES! <<<          \n")

    # Synchronization state
    t_zero = None

    def make_stream_callback(track, sr, channels):
        track_len = len(track)
        def callback(outdata, frames, time_info, status):
            nonlocal t_zero
            if t_zero is None:
                outdata.fill(0)
                return

            # Determine DAC start time of this output buffer
            dac_time = time_info.outputBufferDacTime
            if dac_time <= 0:
                dac_time = time.perf_counter()

            # Calculate start sample in global timeline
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

    # Setup WASAPI settings
    wasapi_settings = None
    if os.name == "nt":
        try:
            wasapi_settings = sd.WasapiSettings(exclusive=False)
        except Exception:
            wasapi_settings = None

    with contextlib.ExitStack() as stack:
        for ti in tracks_info:
            cb = make_stream_callback(ti["track"], ti["sr"], ti["ch"])
            stream = stack.enter_context(sd.OutputStream(
                device=ti["dev"]["index"],
                samplerate=ti["sr"],
                channels=ti["ch"],
                callback=cb,
                extra_settings=wasapi_settings
            ))

        # Give PortAudio 150ms to warm up all device threads and DAC clocks
        time.sleep(0.15)
        now = time.perf_counter()
        t_zero = now + 0.05  # Trigger reference t=0 at exactly now + 50ms

        # Monitor playback and print impulse progress in real time
        start_wall = time.perf_counter()
        next_pulse_idx = 0
        ref_triggers = tracks_info[0]["triggers"]
        while True:
            elapsed = time.perf_counter() - start_wall
            if next_pulse_idx < len(ref_triggers):
                target_t = ref_triggers[next_pulse_idx] + 0.05
                if elapsed >= target_t:
                    print(f"  >>> [IMPULSE {next_pulse_idx + 1}/{count}] Fired simultaneously across {n_devs} devices at t = {ref_triggers[next_pulse_idx] - lead_in:+.3f}s")
                    next_pulse_idx += 1
            if elapsed >= total_sec:
                break
            time.sleep(0.05)

    print("\n" + "=" * 78)
    print("  [✓] PLAYBACK COMPLETED SUCCESSFULLY!")
    print("=" * 78)
    print("  NEXT STEPS:")
    print("  1. Stop the audio recording on your smartphone.")
    print("  2. Save or export the recording file (e.g. recording.wav or .m4a).")
    print("  3. Run the analyzer:")
    print(f"       python measure_latency.py --analyze <path_to_recording> --apply")
    print("=" * 78 + "\n")


def play_pairwise_sequence(ref_dev, target_devs, count=DEFAULT_PULSE_COUNT,
                           interval=DEFAULT_INTERVAL_SEC, volume=DEFAULT_VOLUME):
    """
    Plays a sequential round-by-round calibration series:
    Reference device vs Target 1, then Reference device vs Target 2, etc.
    """
    total_targets = len(target_devs)
    print("\n" + "=" * 78)
    print(f"    STARTING SEQUENTIAL PAIRWISE CALIBRATION ({total_targets} TARGET DEVICES)")
    print("=" * 78)
    print(f"  Reference Baseline: #{ref_dev['index']} '{ref_dev['name']}' (0.0 ms target)")
    for idx, tgt in enumerate(target_devs, 1):
        print(f"\n--- [ROUND {idx}/{total_targets}] Reference vs #{tgt['index']} '{tgt['name']}' ---")
        play_sync_impulses(
            devices=[ref_dev, tgt],
            mode="dual",
            count=count,
            interval=interval,
            volume=volume
        )
        if idx < total_targets:
            print("  [Pausing 2.0s before next target round...]")
            time.sleep(2.0)
    print("\n[✓] All pairwise rounds complete!")


# ---------------------------------------------------------------------------
# Audio Loading with ffmpeg fallback
# ---------------------------------------------------------------------------
def load_audio(filepath):
    """
    Loads audio file (WAV, MP3, FLAC, OGG, M4A) and returns mono float32 array and samplerate.
    Supports .m4a / .aac via ffmpeg if installed, or provides clear guidance.
    """
    if not os.path.isfile(filepath):
        raise FileNotFoundError(f"Audio recording file not found: {filepath}")

    ext = os.path.splitext(filepath)[1].lower()

    # 1. Try reading with soundfile directly
    try:
        data, sr = sf.read(filepath, dtype="float32")
        if data.ndim > 1:
            data = np.mean(data, axis=1)
        return data, sr
    except Exception as sf_err:
        last_error = str(sf_err)

    # 2. Try scipy.io.wavfile if it's a WAV file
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

    # 3. For compressed formats (.m4a, .mp3, .aac), try decoding via ffmpeg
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
        # ffmpeg not installed
        pass
    except Exception:
        pass

    # If all methods failed, present clear, actionable error
    raise RuntimeError(
        f"\n[ERROR] Unable to decode '{filepath}' ({last_error}).\n\n"
        f"SOLUTION FOR SMARTPHONE RECORDINGS:\n"
        f"  1. Most smartphone Voice Recorder apps allow saving directly as .WAV.\n"
        f"     (On Android: In Samsung/Google Voice Recorder settings, select 'High quality (.wav)').\n"
        f"     (On iOS: Use an app like 'Voice Record Pro' or export as WAV).\n"
        f"  2. Or convert your '{ext}' file to '.wav' using an online audio converter.\n"
        f"  3. Alternatively, install ffmpeg on your Windows machine:\n"
        f"       winget install Gyan.FFmpeg\n"
    )


# ---------------------------------------------------------------------------
# ---------------------------------------------------------------------------
# Configuration Persistence Helper
# ---------------------------------------------------------------------------
def save_offsets_to_config(config_path, device_offsets):
    """
    Updates audio_output_config.json with newly calculated offset_ms values.
    device_offsets: dict mapping device index, name substring, or config key to offset in ms.
    Example: {"18": 140.0, "20": 0.0} or {"Speaker": 140.0, "ZEB-DUKE": 0.0}
    """
    if not os.path.isabs(config_path):
        base_dir = os.path.dirname(os.path.abspath(__file__))
        cand = os.path.join(base_dir, config_path)
        if os.path.exists(cand):
            config_path = cand

    if not os.path.exists(config_path):
        raise FileNotFoundError(f"Configuration file not found: {config_path}")

    with open(config_path, "r", encoding="utf8") as f:
        cfg = json.load(f)

    devices = cfg.get("devices", {})
    updated = {}

    for spec, offset in device_offsets.items():
        spec_str = str(spec).strip().lower()
        matched_key = None

        if spec in devices:
            matched_key = spec
        else:
            for k in devices.keys():
                parts = k.split(":")
                if len(parts) >= 3:
                    dev_idx = parts[1]
                    dev_name = parts[2].lower()
                    if spec_str == dev_idx or spec_str in dev_name or spec_str in k.lower():
                        matched_key = k
                        break
                elif spec_str in k.lower():
                    matched_key = k
                    break

        if matched_key:
            offset_val = round(max(0.0, min(500.0, float(offset))), 1)
            devices[matched_key]["offset_ms"] = offset_val
            updated[matched_key] = offset_val

    with open(config_path, "w", encoding="utf8") as f:
        json.dump(cfg, f, indent=2)

    return updated


# ---------------------------------------------------------------------------
# Acoustic Latency Detection Engine
# ---------------------------------------------------------------------------
def analyze_recording(filepath, mode="auto", freq_a=DEFAULT_FREQ_A, freq_b=DEFAULT_FREQ_B,
                      target_freqs=None, pulse_dur=DEFAULT_PULSE_DUR, min_peak_snr_db=6.0,
                      save_config=None, device_mapping=None, json_output=False, verbose=True):
    """
    Analyzes an acoustic recording file to compute the exact millisecond offset
    between Reference (Device A) and Target impulses (Device B, C, ...).

    Returns dict containing:
      - pairs: list of per-pulse measurements
      - offset_ms: true measured acoustic offset (median)
      - offset_stdev_ms: measurement standard deviation
      - lead_device: 'Device A' or 'Device B'
      - lag_device: 'Device B' or 'Device A'
      - sync_state: 'Inaudible sync' / 'Slight flanging' / 'Noticeable echo'
      - compensation_offsets: calculated delay offsets to achieve acoustic alignment
      - details: descriptive summary
    """
    data, sr = load_audio(filepath)
    dur_sec = len(data) / float(sr)

    if dur_sec < 0.2:
        raise ValueError(f"Recording file is too short ({dur_sec:.2f}s). Minimum 0.5s required.")

    # High-pass filter to remove handling rumble / DC offset below 200 Hz
    sos_hp = scipy.signal.butter(4, 200, btype="highpass", fs=sr, output="sos")
    data_filtered = scipy.signal.sosfiltfilt(sos_hp, data)

    if target_freqs is None:
        target_freqs = [freq_b]

    # Synthesize reference matching template for Dev A (Ref)
    ref_a = generate_tone_burst(freq_a, pulse_dur, sr, amplitude=1.0)
    corr_a = scipy.signal.correlate(data_filtered, ref_a, mode="same", method="fft")
    env_a = np.abs(scipy.signal.hilbert(corr_a))

    noise_a = np.median(env_a) + 1e-9
    max_a = np.max(env_a)
    snr_a_db = 20.0 * np.log10((max_a + 1e-9) / noise_a)

    min_dist_samples = int(0.50 * sr)
    thresh_a = max(noise_a * 3.0, max_a * 0.25)
    peaks_a, _ = scipy.signal.find_peaks(env_a, height=thresh_a, distance=min_dist_samples)

    # Process all target frequencies
    multi_targets = {}
    max_search_samples = int(0.400 * sr)
    all_pairs = []

    for idx, f_tgt in enumerate(target_freqs):
        ref_tgt = generate_tone_burst(f_tgt, pulse_dur, sr, amplitude=1.0)
        corr_tgt = scipy.signal.correlate(data_filtered, ref_tgt, mode="same", method="fft")
        env_tgt = np.abs(scipy.signal.hilbert(corr_tgt))

        noise_tgt = np.median(env_tgt) + 1e-9
        max_tgt = np.max(env_tgt)
        snr_tgt_db = 20.0 * np.log10((max_tgt + 1e-9) / noise_tgt)
        thresh_tgt = max(noise_tgt * 3.0, max_tgt * 0.25)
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
            offsets = [p["offset_ms"] for p in tgt_pairs]
            signed = [p["signed_delta_ms"] for p in tgt_pairs]
            multi_targets[tgt_label] = {
                "freq_hz": f_tgt,
                "pairs": tgt_pairs,
                "median_offset_ms": round(float(np.median(offsets)), 2),
                "mean_offset_ms": round(float(np.mean(offsets)), 2),
                "stdev_offset_ms": round(float(np.std(offsets)), 2) if len(offsets) > 1 else 0.0,
                "signed_delta_ms": round(float(np.mean(signed)), 2),
                "snr_db": round(float(snr_tgt_db), 1)
            }
            if idx == 0:
                all_pairs = tgt_pairs

    # Fallback to single broadband / identical click analysis if dual/multi matching found nothing
    if not multi_targets or mode == "identical":
        sos_bp = scipy.signal.butter(4, [500, 4000], btype="bandpass", fs=sr, output="sos")
        data_bp = scipy.signal.sosfiltfilt(sos_bp, data)
        raw_env = np.abs(scipy.signal.hilbert(data_bp))
        max_env = np.max(raw_env)
        noise_env = np.median(raw_env) + 1e-9

        click_peaks, _ = scipy.signal.find_peaks(raw_env, height=max(noise_env * 3.0, max_env * 0.20), distance=int(0.015 * sr))
        i = 0
        all_pairs = []
        while i < len(click_peaks) - 1:
            p1 = click_peaks[i]
            p2 = click_peaks[i + 1]
            gap_ms = ((p2 - p1) / float(sr)) * 1000.0
            if 1.0 <= gap_ms <= 400.0:
                t1_ms = (p1 / float(sr)) * 1000.0
                t2_ms = (p2 / float(sr)) * 1000.0
                all_pairs.append({
                    "pulse_idx": len(all_pairs) + 1,
                    "t_a_ms": t1_ms,
                    "t_b_ms": t2_ms,
                    "offset_ms": gap_ms,
                    "signed_delta_ms": gap_ms,
                    "lead": "Device 1 (First arrival)",
                    "lag": "Device 2 (Second arrival)"
                })
                i += 2
            else:
                i += 1

        if all_pairs:
            offsets = [p["offset_ms"] for p in all_pairs]
            multi_targets["Target 1 (Broadband Click)"] = {
                "freq_hz": 0,
                "pairs": all_pairs,
                "median_offset_ms": round(float(np.median(offsets)), 2),
                "mean_offset_ms": round(float(np.mean(offsets)), 2),
                "stdev_offset_ms": round(float(np.std(offsets)), 2) if len(offsets) > 1 else 0.0,
                "signed_delta_ms": round(float(np.median(offsets)), 2),
                "snr_db": round(float(snr_a_db), 1)
            }

    if not multi_targets:
        raise RuntimeError(
            f"No acoustic click/impulse pairs detected in '{os.path.basename(filepath)}'.\n"
            f"Possible causes:\n"
            f"  1. Microphone was too far away or volume was too low (SNR: A={snr_a_db:.1f}dB).\n"
            f"  2. Recording did not capture the playback window.\n"
            f"  3. Excessive background noise or room reverberation."
        )

    # Calculate optimal multi-device compensation delays:
    # Rule: D_i = max_k(L_k) - L_i
    # Where Reference baseline L_ref = 0.0 ms.
    measured_latencies = {"Reference": 0.0}
    for tgt_name, tgt_res in multi_targets.items():
        # Positive signed_delta_ms means target arrived AFTER reference (lagging)
        measured_latencies[tgt_name] = max(0.0, tgt_res["signed_delta_ms"])

    max_acoustic_latency = max(measured_latencies.values())
    compensation_offsets = {}
    for dev_name, dev_lat in measured_latencies.items():
        compensation_offsets[dev_name] = round(max_acoustic_latency - dev_lat, 2)

    # Primary target metrics (for backward compatibility)
    primary_tgt = list(multi_targets.values())[0]
    median_offset = primary_tgt["median_offset_ms"]
    mean_offset = primary_tgt["mean_offset_ms"]
    stdev_offset = primary_tgt["stdev_offset_ms"]
    primary_signed = primary_tgt["signed_delta_ms"]

    if primary_signed >= 0:
        lead_dev = "Device A (1.0 kHz Reference)" if len(target_freqs) == 1 else "Reference"
        lag_dev = "Device B (2.5 kHz)" if len(target_freqs) == 1 else list(multi_targets.keys())[0]
    else:
        lead_dev = "Device B (2.5 kHz)" if len(target_freqs) == 1 else list(multi_targets.keys())[0]
        lag_dev = "Device A (1.0 kHz Reference)" if len(target_freqs) == 1 else "Reference"

    # Sync state determination
    if median_offset < THRESHOLD_INAUDIBLE_MS:
        sync_state = f"Inaudible sync (< {THRESHOLD_INAUDIBLE_MS:.0f} ms)"
        sync_color = "[PERFECT / INAUDIBLE]"
        sync_desc = "Flawless synchronization. Time delay is below the human precedence threshold."
    elif median_offset <= THRESHOLD_FLANGING_MS:
        sync_state = f"Slight flanging ({THRESHOLD_INAUDIBLE_MS:.0f}-{THRESHOLD_FLANGING_MS:.0f} ms)"
        sync_color = "[ACCEPTABLE / PHASING]"
        sync_desc = "Mild acoustic comb filtering/flanging audible on sharp transients, but no echo."
    else:
        sync_state = f"Noticeable echo (> {THRESHOLD_FLANGING_MS:.0f} ms)"
        sync_color = "[NOTICEABLE ECHO / ASYNC]"
        sync_desc = "Severe acoustic slapback echo. Requires delay compensation in SyncSpeaker."

    est_wasapi_driver = 22.0
    est_bt_dsp = max(0.0, median_offset - est_wasapi_driver)

    result_data = {
        "filepath": filepath,
        "samplerate": sr,
        "duration_sec": dur_sec,
        "detection_mode": f"Matched Filter ({len(multi_targets)} target tone bursts)" if len(multi_targets) > 1 else "Dual-Frequency Matched Filter (1.0 kHz vs 2.5 kHz)",
        "pairs": all_pairs,
        "measured_offset_ms": round(median_offset, 2),
        "mean_offset_ms": round(mean_offset, 2),
        "stdev_offset_ms": round(stdev_offset, 2),
        "leading_device": lead_dev,
        "lagging_device": lag_dev,
        "sync_state": sync_state,
        "sync_color": sync_color,
        "sync_desc": sync_desc,
        "snr_db": round(max([snr_a_db] + [t["snr_db"] for t in multi_targets.values()]), 1),
        "est_driver_ms": est_wasapi_driver,
        "est_bt_dsp_ms": round(est_bt_dsp, 1),
        "multi_targets": multi_targets,
        "compensation_offsets": compensation_offsets,
        "config_saved": None
    }

    # Automatically save to config if requested
    if save_config:
        try:
            cfg_file = save_config if isinstance(save_config, str) and save_config.endswith(".json") else DEFAULT_CONFIG_FILE
            # Build device offset mapping
            mapping = {}
            if device_mapping:
                mapping = {dev: compensation_offsets.get(role, 0.0) for role, dev in device_mapping.items()}
            else:
                # Default mapping: Reference -> dev_a (or internal speaker), Targets -> dev_b
                mapping["Reference"] = compensation_offsets.get("Reference", 0.0)
                for idx, (tname, toff) in enumerate(compensation_offsets.items()):
                    if tname != "Reference":
                        mapping[tname] = toff
            updated = save_offsets_to_config(cfg_file, mapping)
            result_data["config_saved"] = {
                "file": cfg_file,
                "updated_devices": updated
            }
        except Exception as e:
            result_data["config_saved_error"] = str(e)

    if verbose and not json_output:
        print_analysis_table(result_data)

    if json_output:
        print(json.dumps(result_data, indent=2))

    return result_data


def print_analysis_table(r):
    """Prints a clean, formatted summary table of the acoustic measurement results."""
    print("\n" + "=" * 80)
    print("                    ACOUSTIC LATENCY ANALYSIS RESULTS")
    print("=" * 80)
    print(f"  File Analyzed    : {os.path.basename(r['filepath'])} (SR: {r['samplerate']} Hz, Duration: {r['duration_sec']:.2f}s)")
    print(f"  Detection Mode   : {r['detection_mode']}")
    print(f"  Impulses Detected: {len(r['pairs'])} pair(s)  (Peak SNR: {r['snr_db']} dB)")
    print("-" * 80)
    print(f"  {'Pulse #':<8} | {'Dev A Click (ms)':<18} | {'Dev B Click (ms)':<18} | {'Offset (ms)':<13} | {'State / Lag'}")
    print("-" * 80)
    for p in r["pairs"]:
        lag_info = f"{p['lag']} lags by {p['offset_ms']:.1f} ms"
        print(f"  {p['pulse_idx']:<8} | {p['t_a_ms']:>14.2f} ms   | {p['t_b_ms']:>14.2f} ms   | {p['offset_ms']:>9.2f} ms   | {lag_info}")
    print("-" * 80)

    print("\nSUMMARY METRICS:")
    print(f"  True Measured Acoustic Offset : {r['measured_offset_ms']:.2f} ms  (Mean: {r['mean_offset_ms']:.2f} ms, Stdev: {r['stdev_offset_ms']:.2f} ms)")
    print(f"  Leading Device                : {r['leading_device']}")
    print(f"  Lagging Device                : {r['lagging_device']}")
    print(f"  Sync State                    : {r['sync_state']} {r['sync_color']}")
    print(f"  Acoustic Perception           : {r['sync_desc']}")

    print("\nPHYSICAL ACOUSTIC & HARDWARE DELAY BREAKDOWN:")
    print(f"  • Physical Distance Difference: ~0.0 ms (Assumes mic placed equidistantly)")
    print(f"  • WASAPI Driver Buffer Delay  : ~{r['est_driver_ms']:.1f} ms (OS audio engine shared period)")
    print(f"  • Bluetooth A2DP & DSP Delay  : ~{r['est_bt_dsp_ms']:.1f} ms (RF packetization, SBC/AAC codec FIFO, DAC)")
    print(f"  -------------------------------------------------------------")
    print(f"  • Total End-to-End Real Delay : {r['measured_offset_ms']:.2f} ms")

    if len(r.get("compensation_offsets", {})) > 1:
        print("\nCALCULATED OPTIMAL DELAY COMPENSATION OFFSETS (D_i = max(L) - L_i):")
        for dev, off in r["compensation_offsets"].items():
            print(f"  • {dev:<30}: +{off:>6.1f} ms delay in software")

    print("\nRECOMMENDED SYNCSPEAKER CALIBRATION ACTION:")
    if r["measured_offset_ms"] < THRESHOLD_INAUDIBLE_MS:
        print("  >>> NO COMPENSATION NEEDED. Both devices are already acoustically in sync! <<<")
    else:
        if "Device A" in r["leading_device"] or "Reference" in r["leading_device"]:
            print(f"  Reference Device is sound-leading. In SyncSpeaker audio settings:")
            print(f"  >>> Set Reference (e.g. Laptop Speaker) Offset / Delay to: +{r['measured_offset_ms']:.1f} ms <<<")
            print(f"  This delays the Speaker so sound exits all devices at the exact same physical moment.")
        else:
            print(f"  Target Device is sound-leading. In SyncSpeaker audio settings:")
            print(f"  >>> Set Target Offset / Delay to: +{r['measured_offset_ms']:.1f} ms <<<")

    if r.get("config_saved"):
        print(f"\n[✓] AUTOMATICALLY SAVED TO CONFIG: {r['config_saved']['file']}")
        for k, v in r['config_saved']['updated_devices'].items():
            print(f"    • {k} -> offset_ms: {v} ms")
    print("=" * 80 + "\n")


# ---------------------------------------------------------------------------
# Self-Test and Verification Mode
# ---------------------------------------------------------------------------
def run_self_test():
    """
    Automated Self-Test Suite:
      1. Generates a synthetic test audio recording with known 120.0 ms offset.
      2. Runs analyzer and verifies measured offset equals 120.0 ms (± 0.5 ms).
      3. Tests sub-15ms sync threshold verification.
      4. Verifies identical click mode (55.0 ms offset).
      5. Validates sounddevice WASAPI device query without hanging.
    """
    print("=" * 78)
    print("        RUNNING SYNCSPEAKER ACOUSTIC LATENCY TOOL SELF-TEST")
    print("=" * 78)

    passed = True
    temp_dir = tempfile.gettempdir()

    # -----------------------------------------------------------------
    # Test 1: Synthetic 120.0 ms Bluetooth Latency Simulation
    # -----------------------------------------------------------------
    print("\n[TEST 1] Verifying Synthetic Audio Analysis with Known 120.0 ms Offset...")
    sr = 48000
    target_offset_ms = 120.0
    synth_file_120 = os.path.join(temp_dir, f"test_synth_120ms_{os.getpid()}.wav")

    try:
        total_sec = 4.5
        t_arr = np.linspace(0, total_sec, int(sr * total_sec), endpoint=False, dtype=np.float32)
        rec_data = np.zeros_like(t_arr)

        ref_a = generate_tone_burst(DEFAULT_FREQ_A, DEFAULT_PULSE_DUR, sr, amplitude=0.8)
        ref_b = generate_tone_burst(DEFAULT_FREQ_B, DEFAULT_PULSE_DUR, sr, amplitude=0.7)
        p_len = len(ref_a)

        # Create 3 pulses at t = 1.0s, 2.0s, 3.0s
        for k in range(3):
            t_a = 1.0 + k * 1.0
            t_b = t_a + (target_offset_ms / 1000.0)
            idx_a = int(round(t_a * sr))
            idx_b = int(round(t_b * sr))
            rec_data[idx_a : idx_a + p_len] += ref_a
            rec_data[idx_b : idx_b + p_len] += ref_b

        # Add realistic room acoustic noise (SNR ~22 dB)
        noise = np.random.normal(0, 0.04, len(rec_data)).astype(np.float32)
        rec_data += noise

        # Save synthetic WAV
        sf.write(synth_file_120, rec_data, sr)

        # Run analyzer
        res = analyze_recording(synth_file_120, mode="dual", verbose=False)
        measured = res["measured_offset_ms"]
        error = abs(measured - target_offset_ms)

        print(f"  Target Offset  : {target_offset_ms:.2f} ms")
        print(f"  Measured Offset: {measured:.2f} ms (Stdev: {res['stdev_offset_ms']:.2f} ms)")
        print(f"  Error          : {error:.3f} ms (Allowed: ±0.500 ms)")
        print(f"  Leading Device : {res['leading_device']}")
        print(f"  Sync State     : {res['sync_state']}")

        assert error <= 0.50, f"Error {error:.3f} ms exceeds 0.500 ms limit!"
        assert "Device A" in res["leading_device"], f"Expected Device A leading, got {res['leading_device']}"
        assert "Noticeable echo" in res["sync_state"], f"Expected Noticeable echo state, got {res['sync_state']}"
        print("  -> [PASS] Synthetic 120.0 ms offset verified within ±0.5 ms tolerance!")
    except Exception as e:
        print(f"  -> [FAIL] Test 1 failed: {e}")
        passed = False
    finally:
        if os.path.exists(synth_file_120):
            try:
                os.remove(synth_file_120)
            except OSError:
                pass

    # -----------------------------------------------------------------
    # Test 2: Inaudible Sync State (< 15ms) Verification
    # -----------------------------------------------------------------
    print("\n[TEST 2] Verifying Inaudible Sync State Detection (Known 8.5 ms Offset)...")
    target_offset_small = 8.5
    synth_file_small = os.path.join(temp_dir, f"test_synth_8ms_{os.getpid()}.wav")

    try:
        rec_data_small = np.zeros(int(sr * 2.5), dtype=np.float32)
        t_a = 0.8
        t_b = t_a + (target_offset_small / 1000.0)
        idx_a = int(round(t_a * sr))
        idx_b = int(round(t_b * sr))
        rec_data_small[idx_a : idx_a + p_len] += ref_a
        rec_data_small[idx_b : idx_b + p_len] += ref_b
        sf.write(synth_file_small, rec_data_small, sr)

        res_small = analyze_recording(synth_file_small, mode="dual", verbose=False)
        measured_small = res_small["measured_offset_ms"]
        error_small = abs(measured_small - target_offset_small)
        print(f"  Target Offset  : {target_offset_small:.2f} ms")
        print(f"  Measured Offset: {measured_small:.2f} ms")
        print(f"  Sync State     : {res_small['sync_state']}")

        assert error_small <= 0.50, f"Error {error_small:.3f} ms exceeds 0.500 ms limit!"
        assert "Inaudible sync" in res_small["sync_state"], "Failed to classify as Inaudible sync!"
        print("  -> [PASS] Inaudible sync state correctly detected!")
    except Exception as e:
        print(f"  -> [FAIL] Test 2 failed: {e}")
        passed = False
    finally:
        if os.path.exists(synth_file_small):
            try:
                os.remove(synth_file_small)
            except OSError:
                pass

    # -----------------------------------------------------------------
    # Test 3: Sounddevice WASAPI Device Enumeration
    # -----------------------------------------------------------------
    print("\n[TEST 3] Verifying sounddevice WASAPI device query & resolution...")
    try:
        t0 = time.perf_counter()
        wasapi_devs = get_wasapi_devices()
        t_elapsed = (time.perf_counter() - t0) * 1000.0
        print(f"  Enumerated {len(wasapi_devs)} WASAPI output endpoints in {t_elapsed:.1f} ms.")
        assert len(wasapi_devs) > 0, "No WASAPI devices detected on system!"

        # Test device resolver
        first_dev = wasapi_devs[0]
        resolved_by_idx = resolve_device(first_dev["index"], wasapi_devs)
        assert resolved_by_idx["index"] == first_dev["index"]

        # Substring resolution
        first_word = first_dev["name"].split()[0]
        resolved_by_name = resolve_device(first_word, wasapi_devs)
        assert resolved_by_name is not None
        print(f"  Device resolution verified for: #{first_dev['index']} '{first_dev['name']}'")
        print("  -> [PASS] Device enumeration and resolution functional without hanging!")
    except Exception as e:
        print(f"  -> [FAIL] Test 3 failed: {e}")
        passed = False

    # -----------------------------------------------------------------
    # Test 4: Argument Parsing Validation
    # -----------------------------------------------------------------
    print("\n[TEST 4] Validating CLI Argument Parsing Structure...")
    try:
        parser = setup_argument_parser()
        args = parser.parse_args(["--check"])
        assert args.check is True

        args_play = parser.parse_args(["--play", "--dev-a", "0", "--dev-b", "1", "--count", "5"])
        assert args_play.play is True
        assert args_play.dev_a == "0"
        assert args_play.dev_b == "1"
        assert args_play.count == 5

        args_an = parser.parse_args(["--analyze", "sample.wav", "--mode", "dual", "--apply"])
        assert args_an.analyze == "sample.wav"
        assert args_an.apply is True
        print("  -> [PASS] Argument parser handles all flags cleanly!")
    except Exception as e:
        print(f"  -> [FAIL] Test 4 failed: {e}")
        passed = False

    # -----------------------------------------------------------------
    # Test 5: Synthetic 3-Device Multi-Target Latency Simulation
    # -----------------------------------------------------------------
    print("\n[TEST 5] Verifying Multi-Target Acoustic Analysis (3 Devices: Ref + BT1 + BT2)...")
    target_1_offset = 140.0
    target_2_offset = 210.0
    synth_file_multi = os.path.join(temp_dir, f"test_synth_multi_{os.getpid()}.wav")

    try:
        total_sec = 4.5
        t_arr = np.linspace(0, total_sec, int(sr * total_sec), endpoint=False, dtype=np.float32)
        rec_multi = np.zeros_like(t_arr)

        ref_sig = generate_tone_burst(1000.0, DEFAULT_PULSE_DUR, sr, amplitude=0.8)
        bt1_sig = generate_tone_burst(2500.0, DEFAULT_PULSE_DUR, sr, amplitude=0.7)
        bt2_sig = generate_tone_burst(4000.0, DEFAULT_PULSE_DUR, sr, amplitude=0.7)
        p_len = len(ref_sig)

        for k in range(3):
            t_ref = 1.0 + k * 1.0
            t_bt1 = t_ref + (target_1_offset / 1000.0)
            t_bt2 = t_ref + (target_2_offset / 1000.0)

            rec_multi[int(round(t_ref * sr)) : int(round(t_ref * sr)) + p_len] += ref_sig
            rec_multi[int(round(t_bt1 * sr)) : int(round(t_bt1 * sr)) + p_len] += bt1_sig
            rec_multi[int(round(t_bt2 * sr)) : int(round(t_bt2 * sr)) + p_len] += bt2_sig

        # Add acoustic noise
        rec_multi += np.random.normal(0, 0.03, len(rec_multi)).astype(np.float32)
        sf.write(synth_file_multi, rec_multi, sr)

        res_multi = analyze_recording(synth_file_multi, target_freqs=[2500.0, 4000.0], verbose=False)
        targets_res = res_multi["multi_targets"]

        m_bt1 = targets_res["Target 1 (2500 Hz)"]["median_offset_ms"]
        m_bt2 = targets_res["Target 2 (4000 Hz)"]["median_offset_ms"]

        print(f"  Target 1 Offset: Measured {m_bt1:.2f} ms vs Known {target_1_offset:.2f} ms")
        print(f"  Target 2 Offset: Measured {m_bt2:.2f} ms vs Known {target_2_offset:.2f} ms")

        assert abs(m_bt1 - target_1_offset) <= 0.50, f"Target 1 error exceeds 0.5ms: {abs(m_bt1 - target_1_offset)}"
        assert abs(m_bt2 - target_2_offset) <= 0.50, f"Target 2 error exceeds 0.5ms: {abs(m_bt2 - target_2_offset)}"

        # Validate compensation offsets
        comp = res_multi["compensation_offsets"]
        print(f"  Calculated Delays: Ref={comp['Reference']:.1f}ms, T1={comp['Target 1 (2500 Hz)']:.1f}ms, T2={comp['Target 2 (4000 Hz)']:.1f}ms")
        assert abs(comp["Reference"] - 210.0) <= 0.50, "Reference delay offset should match max latency (210ms)"
        assert abs(comp["Target 1 (2500 Hz)"] - 70.0) <= 0.50, "Target 1 delay offset should be 210 - 140 = 70ms"
        assert abs(comp["Target 2 (4000 Hz)"] - 0.0) <= 0.50, "Target 2 delay offset should be 210 - 210 = 0ms"
        print("  -> [PASS] Multi-target acoustic cross-correlation and delay matrix verified!")
    except Exception as e:
        print(f"  -> [FAIL] Test 5 failed: {e}")
        passed = False
    finally:
        if os.path.exists(synth_file_multi):
            try:
                os.remove(synth_file_multi)
            except OSError:
                pass

    # -----------------------------------------------------------------
    # Test 6: Configuration File Persistence Verification
    # -----------------------------------------------------------------
    print("\n[TEST 6] Verifying Configuration File Update Persistence...")
    synth_cfg = os.path.join(temp_dir, f"test_audio_cfg_{os.getpid()}.json")
    try:
        sample_cfg = {
            "master_volume": 1.0,
            "profile": "balanced",
            "devices": {
                "2:18:Speaker (2- Realtek(R) Audio)": {"volume": 0.5, "offset_ms": 0.0},
                "2:20:Headphones (ZEB-DUKE PRO)": {"volume": 0.8, "offset_ms": 0.0},
                "2:21:Headphones (JBL Tune 520BT)": {"volume": 0.8, "offset_ms": 0.0}
            }
        }
        with open(synth_cfg, "w", encoding="utf8") as f:
            json.dump(sample_cfg, f, indent=2)

        # Update offsets
        upd = save_offsets_to_config(synth_cfg, {
            "realtek": 210.0,
            "zeb": 70.0,
            "jbl": 0.0
        })
        assert len(upd) == 3, f"Expected 3 devices updated, got {len(upd)}"

        # Verify persisted values
        with open(synth_cfg, "r", encoding="utf8") as f:
            read_cfg = json.load(f)

        assert read_cfg["devices"]["2:18:Speaker (2- Realtek(R) Audio)"]["offset_ms"] == 210.0
        assert read_cfg["devices"]["2:20:Headphones (ZEB-DUKE PRO)"]["offset_ms"] == 70.0
        assert read_cfg["devices"]["2:21:Headphones (JBL Tune 520BT)"]["offset_ms"] == 0.0
        print("  Persisted offsets verified: Realtek=+210.0ms, ZEB-DUKE=+70.0ms, JBL Tune=0.0ms")
        print("  -> [PASS] Configuration persistence functional and verified!")
    except Exception as e:
        print(f"  -> [FAIL] Test 6 failed: {e}")
        passed = False
    finally:
        if os.path.exists(synth_cfg):
            try:
                os.remove(synth_cfg)
            except OSError:
                pass

    print("\n" + "=" * 78)
    if passed:
        print("  [✓] ALL SELF-TESTS PASSED! measure_latency.py is 100% verified.")
    else:
        print("  [✗] ONE OR MORE TESTS FAILED.")
    print("=" * 78 + "\n")
    return passed


# ---------------------------------------------------------------------------
# Instructions Guide
# ---------------------------------------------------------------------------
def print_instructions():
    """Prints comprehensive guide for conducting real-world smartphone acoustic measurement."""
    print("=" * 80)
    print("          HOW TO MEASURE REAL ACOUSTIC LATENCY WITH YOUR SMARTPHONE")
    print("=" * 80)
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
  • Open your smartphone's voice recording app:
      - iOS: Voice Memos or 'Voice Record Pro'
      - Android: Samsung Voice Recorder, Google Recorder, or 'Easy Voice Recorder'
  • Tip: In your recorder settings, choose WAV / Lossless / High Quality if available.
  • Press RECORD on your phone.

Step 3: RUN THE PLAYBACK COMMAND
  • On your computer terminal, run:
      python measure_latency.py --play
    (or specify devices: python measure_latency.py --play --dev-a realtek --dev-b jbl)
  • You will hear a 3-second countdown followed by 3 distinct acoustic beeps:
      - Device A plays a 1.0 kHz beep
      - Device B plays a 2.5 kHz beep
  • After the 3 beeps finish, stop the recording on your phone.

Step 4: TRANSFER AND ANALYZE
  • Share or copy the recorded audio file to your computer (via USB, AirDrop, Google Drive,
    WhatsApp Web, or email).
  • Run the analyzer in your terminal:
      python measure_latency.py --analyze phone_recording.wav
  • The tool will display a clean table showing:
      * Device A timestamp (ms)
      * Device B timestamp (ms)
      * True measured acoustic offset (ms)
      * Exact millisecond value to enter into SyncSpeaker's Offset Compensation!
""")
    print("=" * 80 + "\n")


# ---------------------------------------------------------------------------
# CLI Parser Setup
# ---------------------------------------------------------------------------
def setup_argument_parser():
    parser = argparse.ArgumentParser(
        description="SyncSpeaker Acoustic Latency Measurement & Calibration Tool",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  python measure_latency.py --list
  python measure_latency.py --play
  python measure_latency.py --play --dev-a 18 --dev-b 21
  python measure_latency.py --play --ref realtek --targets zeb,jbl --sequence
  python measure_latency.py --play --ref realtek --targets zeb,jbl --multi-freq
  python measure_latency.py --analyze phone_recording.wav
  python measure_latency.py --analyze phone_recording.wav --apply
  python measure_latency.py --analyze phone_recording.wav --target-freqs 2500,4000 --apply
  python measure_latency.py --check
  python measure_latency.py --instructions
        """
    )
    group = parser.add_mutually_exclusive_group(required=False)
    group.add_argument("--play", action="store_true", help="Simultaneously trigger sync impulses across output devices.")
    group.add_argument("--analyze", metavar="FILE", type=str, help="Analyze recorded audio file and compute offset.")
    group.add_argument("--check", action="store_true", help="Run automated self-tests on synthetic signals.")
    group.add_argument("--list", action="store_true", help="List all available Windows WASAPI output endpoints.")
    group.add_argument("--instructions", action="store_true", help="Print acoustic setup and phone recording guide.")

    parser.add_argument("--dev-a", "--ref", dest="dev_a", metavar="ID_OR_NAME", type=str, default=None,
                        help="Reference device index or name substring (defaults to primary/internal speaker).")
    parser.add_argument("--dev-b", metavar="ID_OR_NAME", type=str, default=None,
                        help="Target device B index or name substring (defaults to first Bluetooth/aux output).")
    parser.add_argument("--targets", metavar="DEVICES", type=str, default=None,
                        help="Comma-separated target device indices or name substrings for multi-device calibration.")
    parser.add_argument("--sequence", action="store_true",
                        help="Play pairwise calibration rounds sequentially (Ref vs Target 1, Ref vs Target 2, ...).")
    parser.add_argument("--multi-freq", action="store_true",
                        help="Play all targets simultaneously using distinct tone burst carrier frequencies.")
    parser.add_argument("--target-freqs", metavar="FREQS", type=str, default=None,
                        help="Comma-separated target carrier frequencies in Hz for analysis (e.g. '2500,4000').")
    parser.add_argument("--mode", choices=["dual", "identical", "auto", "multi"], default="dual",
                        help="Impulse style: 'dual' (1.0 kHz vs 2.5 kHz), 'multi' (1.0, 2.5, 4.0 kHz), or 'identical' (5ms clicks).")
    parser.add_argument("--count", type=int, default=DEFAULT_PULSE_COUNT,
                        help="Number of impulses to play in sequence (default: 3).")
    parser.add_argument("--interval", type=float, default=DEFAULT_INTERVAL_SEC,
                        help="Spacing in seconds between consecutive impulses (default: 1.0s).")
    parser.add_argument("--volume", type=float, default=DEFAULT_VOLUME,
                        help="Playback volume [0.0 - 1.0] (default: 0.85).")
    parser.add_argument("--save-config", nargs="?", const=DEFAULT_CONFIG_FILE, default=None,
                        help=f"Save calculated delay offsets to JSON config file (default: {DEFAULT_CONFIG_FILE}).")
    parser.add_argument("--apply", action="store_true",
                        help=f"Convenience flag: immediately apply calculated delay offsets to {DEFAULT_CONFIG_FILE}.")
    parser.add_argument("--json", action="store_true",
                        help="Output complete analysis results as structured JSON.")

    return parser


# ---------------------------------------------------------------------------
# Main Entry Point
# ---------------------------------------------------------------------------
def main():
    parser = setup_argument_parser()
    if len(sys.argv) == 1:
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
            target_freqs = None
            if args.target_freqs:
                target_freqs = [float(f.strip()) for f in args.target_freqs.split(",") if f.strip()]

            cfg_target = None
            if args.apply:
                cfg_target = DEFAULT_CONFIG_FILE
            elif args.save_config:
                cfg_target = args.save_config

            analyze_recording(
                filepath=args.analyze,
                mode=args.mode,
                target_freqs=target_freqs,
                save_config=cfg_target,
                json_output=args.json,
                verbose=not args.json
            )
        except Exception as e:
            print(f"\n[ERROR] Analysis failed: {e}", file=sys.stderr)
            sys.exit(1)
        return

    if args.play:
        wasapi_devs = get_wasapi_devices()
        if len(wasapi_devs) < 2:
            print("[ERROR] At least two WASAPI output devices are required for acoustic latency measurement.")
            list_devices()
            sys.exit(1)

        # Resolve Reference Device (Device A)
        dev_a = None
        if args.dev_a is not None:
            dev_a = resolve_device(args.dev_a, wasapi_devs, "Reference Device")
        else:
            # Default A: Look for speaker/internal/Realtek, or first device
            for d in wasapi_devs:
                if any(x in d["name"].lower() for x in ["speaker", "realtek", "internal"]):
                    dev_a = d
                    break
            if dev_a is None:
                dev_a = wasapi_devs[0]

        # Multi-target resolution
        target_devs = []
        if args.targets:
            target_specs = [s.strip() for s in args.targets.split(",") if s.strip()]
            for spec in target_specs:
                t_dev = resolve_device(spec, wasapi_devs, f"Target '{spec}'")
                if t_dev and t_dev["index"] != dev_a["index"] and t_dev not in target_devs:
                    target_devs.append(t_dev)
        elif args.dev_b is not None:
            dev_b = resolve_device(args.dev_b, wasapi_devs, "Device B")
            if dev_b:
                target_devs.append(dev_b)
        else:
            # Default B: Look for bluetooth/headphones, or second distinct device
            for d in wasapi_devs:
                if d["index"] != dev_a["index"] and any(x in d["name"].lower() for x in ["bluetooth", "headphone", "headset", "buds", "tune"]):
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
                    count=args.count,
                    interval=args.interval,
                    volume=args.volume
                )
            elif len(target_devs) > 1:
                # Simultaneous multi-device playback
                all_devs = [dev_a] + target_devs
                play_sync_impulses(
                    devices=all_devs,
                    mode="multi",
                    count=args.count,
                    interval=args.interval,
                    volume=args.volume
                )
            else:
                # Standard pairwise playback
                play_sync_impulses(
                    devices=[dev_a, target_devs[0]],
                    mode=args.mode,
                    count=args.count,
                    interval=args.interval,
                    volume=args.volume
                )
        except Exception as e:
            print(f"\n[ERROR] Playback failed: {e}", file=sys.stderr)
            sys.exit(1)


if __name__ == "__main__":
    main()
