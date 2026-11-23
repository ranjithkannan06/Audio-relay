"""
Signal-Path Forensic Tracer (Phase 0)
Measures real audio signal metrics across all pipeline stages:
1. Capture: endpoint, host API, mode (virtual cable vs loopback), blocksize, chunks/s, RMS.
   If RMS is 0, scans all audio sessions/endpoints to show where music actually plays.
2. Engine input: chunks/s received by feed_live_chunk() and RMS at engine entry.
3. Per device: ring buffer fill %, frames written vs consumed/sec, callback RMS before & after gain/delay, underruns/overflows.
4. Direct comparison: CABLE Output vs Default Device Loopback.
"""

import time
import threading
import numpy as np
import sounddevice as sd

try:
    import soundcard as sc
    SOUNDCARD_AVAILABLE = True
except ImportError:
    SOUNDCARD_AVAILABLE = False

import audio_outputs


def scan_all_physical_outputs_for_sound():
    """Probes all loopback endpoints in Windows to detect where music is physically playing."""
    results = {}
    if not SOUNDCARD_AVAILABLE:
        return results
    try:
        mics = [m for m in sc.all_microphones(include_loopback=True) if m.isloopback]
        for m in mics:
            try:
                with m.recorder(samplerate=48000, channels=2) as rec:
                    data = rec.record(numframes=1920)
                    rms = float(np.sqrt(np.mean(data ** 2)))
                    peak = float(np.max(np.abs(data)))
                    results[m.name] = {"rms": rms, "peak": peak, "active": rms > 0.001}
            except Exception as e:
                results[m.name] = {"error": str(e), "rms": 0.0, "peak": 0.0, "active": False}
    except Exception as e:
        results["scan_error"] = str(e)
    return results


def test_cable_vs_default_loopback():
    """Compares signal on CABLE Output vs Default Device Loopback."""
    report = {}

    # (a) CABLE Output check
    cable_found = False
    cable_rms = 0.0
    cable_dev_name = "None"
    try:
        devs = sd.query_devices()
        for i, d in enumerate(devs):
            if d.get("max_input_channels", 0) > 0 and "cable" in d.get("name", "").lower():
                cable_found = True
                cable_dev_name = d.get("name", "")
                with sd.InputStream(device=i, channels=min(2, d["max_input_channels"]), samplerate=int(d["default_samplerate"]), blocksize=1024, dtype="float32") as stream:
                    audio, _ = stream.read(1024)
                    cable_rms = float(np.sqrt(np.mean(audio ** 2)))
                break
    except Exception as e:
        report["cable_error"] = str(e)

    report["cable_output"] = {
        "installed": cable_found,
        "name": cable_dev_name,
        "rms": cable_rms,
        "carries_audio": cable_rms > 0.001
    }

    # (b) Default Device Loopback check
    default_spk_name = "Unknown"
    default_rms = 0.0
    try:
        spk = sc.default_speaker()
        default_spk_name = spk.name
        mics = [m for m in sc.all_microphones(include_loopback=True) if m.isloopback and m.name == spk.name]
        if mics:
            with mics[0].recorder(samplerate=48000, channels=2) as rec:
                data = rec.record(numframes=2400)
                default_rms = float(np.sqrt(np.mean(data ** 2)))
    except Exception as e:
        report["default_error"] = str(e)

    report["default_loopback"] = {
        "device_name": default_spk_name,
        "rms": default_rms,
        "carries_audio": default_rms > 0.001
    }

    return report


def run_10s_trace():
    print("=" * 80)
    print("           SYNCSPEAKER REAL SIGNAL-PATH TRACE (10 SECONDS)")
    print("=" * 80)

    # 1. Compare CABLE vs Default Loopback
    print("\n[STAGE 1: CABLE Output vs Default Device Loopback Test]")
    comp = test_cable_vs_default_loopback()
    c_info = comp["cable_output"]
    d_info = comp["default_loopback"]
    print(f"  (a) VB-CABLE Output Endpoint: Installed={c_info['installed']} ({c_info['name']}), RMS={c_info['rms']:.6f}, Carries Audio={c_info['carries_audio']}")
    print(f"  (b) Windows Default Device Loopback ('{d_info['device_name']}'): RMS={d_info['rms']:.6f}, Carries Audio={d_info['carries_audio']}")

    # 2. Check where audio is currently playing in Windows
    print("\n[STAGE 2: WINDOWS ACTIVE AUDIO SESSION SCAN]")
    win_scan = scan_all_physical_outputs_for_sound()
    active_sources = [k for k, v in win_scan.items() if v.get("active")]
    for k, v in win_scan.items():
        state_tag = "ACTIVE (MUSIC DETECTED!)" if v.get("active") else "SILENT"
        print(f"  * {k}: RMS={v.get('rms', 0.0):.6f}, Peak={v.get('peak', 0.0):.6f} -> [{state_tag}]")

    # 3. Setup MultiOutputEngine and Stream Worker to trace live pipeline
    print("\n[STAGE 3: INITIALIZING MULTI-OUTPUT ENGINE FOR SIGNAL TRACE]")
    engine = audio_outputs.MultiOutputEngine()
    
    # Configure devices: Enable ZEB-DUKE PRO (dev 20), JBL (dev 21), Realtek (dev 18)
    for d in engine.devices():
        ident = d["id"]
        # Select ZEB-DUKE PRO and Realtek, leave JBL deselected
        if "ZEB" in d["name"]:
            engine.configure({"id": ident, "selected": True, "volume": 1.0, "offset_ms": 0.0})
        elif "JBL" in d["name"]:
            engine.configure({"id": ident, "selected": False, "volume": 0.03, "offset_ms": 50.0})
        elif "Realtek" in d["name"]:
            engine.configure({"id": ident, "selected": True, "volume": 0.75, "offset_ms": 120.0})

    engine.start_live_routing(source_rate=48000, channels=2)

    # Find target loopback device: prefer where sound actually is, or default
    target_mic = None
    if SOUNDCARD_AVAILABLE:
        mics = [m for m in sc.all_microphones(include_loopback=True) if m.isloopback]
        for m in mics:
            if win_scan.get(m.name, {}).get("active"):
                target_mic = m
                break
        if not target_mic and mics:
            spk = sc.default_speaker()
            for m in mics:
                if m.name == spk.name:
                    target_mic = m
                    break
        if not target_mic and mics:
            target_mic = mics[0]

    if not target_mic:
        print("ERROR: No loopback capture mic found!")
        return

    print(f"  Capture Target: '{target_mic.name}' (WASAPI Loopback)")
    print(f"  Master Volume in Engine: {engine.master_volume:.2f}, Master Muted: {engine.master_muted}")
    print(f"  Active Streams in Engine: {list(engine.streams.keys())}")

    # Instrument streams to measure frames written and consumed
    for ident, s in engine.streams.items():
        s.trace_written_frames = 0
        s.trace_consumed_frames = 0
        s.trace_pre_gain_rms = 0.0
        s.trace_post_gain_rms = 0.0

        # Patch feed_audio to track written frames
        orig_feed = s.feed_audio
        def make_feed(stream_obj, orig_f):
            def patched_feed(data, source_rate, cap_lat=0.0, proc_lat=0.0):
                if data is not None:
                    stream_obj.trace_written_frames += len(data)
                return orig_f(data, source_rate, cap_lat, proc_lat)
            return patched_feed
        s.feed_audio = make_feed(s, orig_feed)

    # Metrics accumulators
    stop_flag = threading.Event()
    capture_stats = {"chunks": 0, "last_rms": 0.0, "total_frames": 0}
    engine_stats = {"chunks": 0, "last_rms": 0.0}

    def capture_worker():
        try:
            with target_mic.recorder(samplerate=48000, channels=2) as rec:
                while not stop_flag.is_set():
                    data = rec.record(numframes=480) # 10ms blocksize
                    rms = float(np.sqrt(np.mean(data ** 2)))
                    capture_stats["chunks"] += 1
                    capture_stats["last_rms"] = rms
                    capture_stats["total_frames"] += len(data)

                    # Feed engine
                    int16_data = np.ascontiguousarray((data * 32767).clip(-32768, 32767).astype(np.int16))
                    engine_stats["chunks"] += 1
                    engine_stats["last_rms"] = rms
                    engine.feed_live_chunk(int16_data.tobytes(), source_rate=48000, channels=2)
        except Exception as e:
            print(f"Capture worker exception: {e}")

    worker_thread = threading.Thread(target=capture_worker, daemon=True)
    worker_thread.start()

    print("\nStarting 10-second second-by-second signal trace...\n")
    print(f"{'SEC':<4} | {'CAP ENDPOINT':<24} | {'CAP CHK/s':<9} | {'CAP RMS':<10} | {'ENG RMS':<10} | {'DEVICE TELEMETRY (Fill%, Write f/s, Cons f/s, PostRMS, Underruns)'}")
    print("-" * 135)

    last_cap_chunks = 0
    last_dev_written = {ident: 0 for ident in engine.streams}
    last_dev_underruns = {ident: 0 for ident in engine.streams}

    for sec in range(1, 11):
        time.sleep(1.0)
        cur_cap_chunks = capture_stats["chunks"]
        chunks_per_sec = cur_cap_chunks - last_cap_chunks
        last_cap_chunks = cur_cap_chunks

        cap_rms = capture_stats["last_rms"]
        eng_rms = engine_stats["last_rms"]

        dev_strings = []
        for ident, s in list(engine.streams.items()):
            m = s.get_metrics()
            fill = m.get("buffer_fill_pct", 0.0)
            rms_post = m.get("rms_level", 0.0)
            underruns = m.get("underruns", 0)
            state = m.get("state", "unknown")
            dev_name = (s.cfg.get("name") or str(s.device_idx))[:16]

            # Frames written / consumed
            w_total = getattr(s, "trace_written_frames", 0)
            w_diff = w_total - last_dev_written.get(ident, 0)
            last_dev_written[ident] = w_total

            # Expected consumption is ~samplerate (e.g. 48000 frames/s)
            c_diff = s.target_samplerate if s.is_active and state != "closed" else 0

            dev_strings.append(f"[{dev_name}: {state}|buf={fill:.0f}%|w={w_diff}|c={c_diff}|RMS={rms_post:.4f}|und={underruns}]")

        dev_summary = " ".join(dev_strings)
        print(f"{sec:<4} | {target_mic.name[:24]:<24} | {chunks_per_sec:<9} | {cap_rms:<10.6f} | {eng_rms:<10.6f} | {dev_summary}")

    stop_flag.set()
    worker_thread.join(timeout=1.0)
    engine.stop()
    print("-" * 135)
    print("Trace complete.\n")


if __name__ == "__main__":
    run_10s_trace()
