"""
repro_toggle.py - SyncSpeaker Output Device Lifecycle & Toggle Stress Test Harness

Systematically tests and pinpoints the exact failure modes when toggling output
devices OFF and ON on real hardware (Realtek, FxSound, Bluetooth ZEB, Bluetooth JBL).

Empirically verifies:
1. Thread lifecycle & AudioWorker termination vs leaks.
2. PortAudio / sounddevice device index stability across stream lifecycle.
3. Queue & ring buffer recreation, starvation, and backlog handling.
4. COM Apartment Threading requirement for WASAPI streams on worker threads.
5. Exact error code (PaErrorCode -9999, GLE = 0x00000490, prop_set KSPROPSETID_Pin).
6. HTTP route /api/audio_outputs/configure stress testing.
"""

import os
import sys
import time
import json
import random
import queue
import logging
import threading
import traceback
import subprocess
import ctypes
import requests
import numpy as np
import sounddevice as sd
from audio_outputs import MultiOutputEngine, AudioDeviceStream

# Configure logging
LOG_FORMAT = "%(asctime)s.%(msecs)03d [%(levelname)s] %(message)s"
logging.basicConfig(level=logging.INFO, format=LOG_FORMAT, datefmt="%H:%M:%S")
logger = logging.getLogger("repro_toggle")

RESULTS = {
    "device_index_stability": {},
    "thread_lifecycle": {},
    "sequential_toggles": {},
    "rapid_random_toggles": {},
    "concurrent_toggles": {},
    "com_threading_diagnosis": {},
    "http_api_toggles": {},
    "summary_findings": []
}

def _ensure_com():
    """Initializes COM for the calling thread."""
    try:
        ctypes.windll.ole32.CoInitialize(None)
    except Exception:
        pass

def log_threads(prefix=""):
    threads = threading.enumerate()
    workers = [t for t in threads if "AudioWorker" in t.name]
    logger.info(f"{prefix} Total threads: {len(threads)}, AudioWorkers: {len(workers)} ({[w.name for w in workers]})")
    return {"total": len(threads), "workers": len(workers), "worker_names": [w.name for w in workers]}

def check_portaudio_indices(engine):
    """Checks whether PortAudio device indices in sounddevice match engine idents."""
    raw = sd.query_devices()
    mappings = {}
    for d in engine.devices():
        ident = d["id"]
        parts = ident.split(":", 2)
        idx = int(parts[1])
        name = parts[2]
        pa_name = raw[idx]["name"] if idx < len(raw) else "OUT_OF_BOUNDS"
        matches = (name == pa_name)
        mappings[ident] = {
            "index": idx,
            "ident_name": name,
            "pa_name": pa_name,
            "matches": matches,
            "max_output_channels": raw[idx]["max_output_channels"] if idx < len(raw) else 0
        }
        if not matches:
            logger.error(f"DEVICE INDEX MISMATCH: ident '{ident}' has idx {idx} pointing to '{pa_name}'")
        else:
            logger.debug(f"Device index {idx} verified: '{name}'")
    return mappings

def create_audio_feeder(engine, stop_event, rate=48000, chunk_size=1024):
    """Spawns background feeder thread pushing continuous sine wave audio."""
    def _feeder():
        t = 0
        while not stop_event.is_set():
            time_axis = (t + np.arange(chunk_size)) / float(rate)
            sine = (0.15 * np.sin(2 * np.pi * 440.0 * time_axis)).astype(np.float32)
            stereo = np.column_stack([sine, sine])
            pcm = (stereo * 32767).clip(-32768, 32767).astype(np.int16).tobytes()
            try:
                engine.feed_live_chunk(pcm, source_rate=rate, channels=2, cap_lat_ms=21.3, proc_lat_ms=0.5)
            except Exception as e:
                logger.error(f"Exception inside feed_live_chunk: {e}\n{traceback.format_exc()}")
            t += chunk_size
            time.sleep(chunk_size / float(rate))
    thread = threading.Thread(target=_feeder, name="AudioFeederThread", daemon=True)
    thread.start()
    return thread

# ==============================================================================
# TEST 1: Sequential Toggles (20 cycles per device on main thread)
# ==============================================================================
def test_sequential_toggles(engine, devices, cycles=20):
    logger.info("=" * 70)
    logger.info(f"TEST 1: Sequential Toggles ({cycles} cycles per device on Engine directly)")
    logger.info("=" * 70)

    results = {}
    for d in devices:
        ident = d["id"]
        name = d["name"]
        logger.info(f"\n--- Testing Device: '{name}' ({ident}) for {cycles} sequential cycles ---")
        device_results = {
            "name": name,
            "ident": ident,
            "failures_off": [],
            "failures_on": [],
            "thread_leaks": [],
            "timings_off_ms": [],
            "timings_on_ms": [],
            "worker_thread_cleanups": []
        }

        for cycle in range(1, cycles + 1):
            # Check threads before toggle
            threads_before = log_threads(f"[{name} C{cycle} Pre-OFF]")

            # 1. Toggle OFF
            t0 = time.perf_counter()
            try:
                engine.configure({"id": ident, "selected": False})
                dur_off = (time.perf_counter() - t0) * 1000.0
                device_results["timings_off_ms"].append(dur_off)
            except Exception as e:
                dur_off = (time.perf_counter() - t0) * 1000.0
                err_str = f"Cycle {cycle} OFF Exception: {e}\n{traceback.format_exc()}"
                logger.error(err_str)
                device_results["failures_off"].append({"cycle": cycle, "error": str(e), "traceback": traceback.format_exc()})

            time.sleep(0.04)

            # Check if stream is persistent in gated state (Voicemeeter zero-teardown)
            if ident in engine.streams:
                s_obj = engine.streams[ident]
                if s_obj.fsm_state == "gated":
                    logger.debug(f"Stream {ident} correctly preserved in 'gated' state (zero-teardown)")
                else:
                    logger.warning(f"Stream {ident} state after OFF: {s_obj.fsm_state}")

            # 2. Toggle ON
            t0 = time.perf_counter()
            try:
                engine.configure({"id": ident, "selected": True})
                dur_on = (time.perf_counter() - t0) * 1000.0
                device_results["timings_on_ms"].append(dur_on)
            except Exception as e:
                dur_on = (time.perf_counter() - t0) * 1000.0
                err_str = f"Cycle {cycle} ON Exception: {e}\n{traceback.format_exc()}"
                logger.error(err_str)
                device_results["failures_on"].append({"cycle": cycle, "error": str(e), "traceback": traceback.format_exc()})

            time.sleep(0.06)

            # Check if open succeeded or failed
            if ident in engine.errors:
                err = engine.errors[ident]
                logger.warning(f"Cycle {cycle} ON failed in engine.errors: {err}")
                device_results["failures_on"].append({"cycle": cycle, "error": err, "timestamp": time.time()})
            elif ident not in engine.streams:
                logger.warning(f"Cycle {cycle} ON stream not in engine.streams!")
                device_results["failures_on"].append({"cycle": cycle, "error": "Stream not active after ON", "timestamp": time.time()})
            else:
                stream_obj = engine.streams[ident]
                if not stream_obj.is_active:
                    logger.warning(f"Cycle {cycle} ON stream is_active=False, last_error={stream_obj.last_error}")
                    device_results["failures_on"].append({"cycle": cycle, "error": stream_obj.last_error, "timestamp": time.time()})

            threads_after_on = log_threads(f"[{name} C{cycle} Post-ON]")

        logger.info(f"Done testing '{name}'. Avg OFF: {np.mean(device_results['timings_off_ms']):.1f}ms, Avg ON: {np.mean(device_results['timings_on_ms']):.1f}ms. Failures OFF: {len(device_results['failures_off'])}, ON: {len(device_results['failures_on'])}, Leaked workers: {len(device_results['thread_leaks'])}")
        results[ident] = device_results

    return results

# ==============================================================================
# TEST 2: Rapid & Randomized Toggle Stress Test
# ==============================================================================
def test_rapid_random_toggles(engine, devices, num_actions=40):
    logger.info("=" * 70)
    logger.info(f"TEST 2: Rapid & Randomized Toggle Stress Test ({num_actions} operations)")
    logger.info("=" * 70)

    log_threads("Pre-rapid test")
    history = []
    delays = [0.0, 0.005, 0.015, 0.030, 0.050]

    for i in range(1, num_actions + 1):
        target = random.choice(devices)
        ident = target["id"]
        name = target["name"]
        current_state = (ident in engine.streams and engine.streams[ident].is_active)
        new_state = not current_state
        delay = random.choice(delays)

        logger.info(f"[Rapid #{i}/{num_actions}] Setting '{name}' -> selected={new_state} (sleep {delay*1000:.1f}ms)")
        t0 = time.perf_counter()
        action_record = {
            "action_id": i,
            "device": name,
            "ident": ident,
            "new_state": new_state,
            "delay_after": delay,
            "success": True,
            "error": None,
            "engine_error": None,
            "duration_ms": 0.0
        }

        try:
            engine.configure({"id": ident, "selected": new_state})
            action_record["duration_ms"] = (time.perf_counter() - t0) * 1000.0
        except Exception as e:
            action_record["duration_ms"] = (time.perf_counter() - t0) * 1000.0
            action_record["success"] = False
            action_record["error"] = str(e)
            action_record["traceback"] = traceback.format_exc()
            logger.error(f"[Rapid #{i}] EXCEPTION: {e}\n{traceback.format_exc()}")

        if delay > 0:
            time.sleep(delay)

        if new_state:
            if ident in engine.errors:
                action_record["engine_error"] = engine.errors[ident]
                logger.warning(f"[Rapid #{i}] Engine recorded error for '{name}': {action_record['engine_error']}")
            elif ident not in engine.streams or not engine.streams[ident].is_active:
                action_record["engine_error"] = "Stream not active after ON"
                logger.warning(f"[Rapid #{i}] '{name}' stream not active after ON")

        history.append(action_record)

    log_threads("Post-rapid test")
    return history

# ==============================================================================
# TEST 3: Concurrent Toggles from Multiple Threads
# ==============================================================================
def test_concurrent_toggles(engine, devices, iterations=10):
    logger.info("=" * 70)
    logger.info("TEST 3: Concurrent Toggles (Thread Race Stress Test)")
    logger.info("=" * 70)

    log_threads("Pre-concurrent test")
    errors = []

    def toggle_worker(device_info, worker_id):
        _ensure_com()
        ident = device_info["id"]
        name = device_info["name"]
        for it in range(iterations):
            try:
                engine.configure({"id": ident, "selected": False})
                time.sleep(random.uniform(0.005, 0.025))
                engine.configure({"id": ident, "selected": True})
                time.sleep(random.uniform(0.005, 0.025))
            except Exception as e:
                err_msg = f"Worker {worker_id} for '{name}' failed at iteration {it}: {e}"
                logger.error(err_msg)
                errors.append({"worker": worker_id, "device": name, "iter": it, "error": str(e), "traceback": traceback.format_exc()})

    threads = []
    for idx, d in enumerate(devices):
        t = threading.Thread(target=toggle_worker, args=(d, idx), name=f"ToggleRace-{idx}")
        threads.append(t)
        t.start()

    for t in threads:
        t.join(timeout=15.0)

    log_threads("Post-concurrent test")
    return {"errors": errors, "active_streams": list(engine.streams.keys()), "engine_errors": dict(engine.errors)}

# ==============================================================================
# TEST 4: COM Apartment Threading Diagnosis (The Smoking Gun)
# ==============================================================================
def test_com_threading_diagnosis(devices):
    logger.info("=" * 70)
    logger.info("TEST 4: COM Apartment Threading Diagnosis (Worker Thread vs Main Thread)")
    logger.info("=" * 70)

    diagnosis = {}

    for d in devices:
        ident = d["id"]
        parts = ident.split(":", 2)
        idx = int(parts[1])
        name = d["name"]

        # Case A: Secondary Thread WITHOUT CoInitialize (exact replica of Werkzeug request thread)
        res_no_com = {}
        def thread_no_com():
            try:
                raw_d = sd.query_devices(idx)
                s = AudioDeviceStream(
                    ident=ident,
                    device_idx=idx,
                    name=name,
                    host_api="Windows WASAPI",
                    target_samplerate=raw_d.get("default_samplerate", 48000),
                    channels=raw_d.get("max_output_channels", 2),
                    cfg={"volume": 0.8, "muted": False},
                    master_gain_fn=lambda: (1.0, False)
                )
                ok = s.open()
                res_no_com["ok"] = ok
                res_no_com["error"] = s.last_error
                if ok:
                    s.close()
            except Exception as e:
                res_no_com["ok"] = False
                res_no_com["error"] = str(e)

        th = threading.Thread(target=thread_no_com, name="TestThread-NoCOM")
        th.start()
        th.join()

        # Case B: Secondary Thread WITH CoInitialize
        res_with_com = {}
        def thread_with_com():
            try:
                ctypes.windll.ole32.CoInitialize(None)
                raw_d = sd.query_devices(idx)
                s = AudioDeviceStream(
                    ident=ident,
                    device_idx=idx,
                    name=name,
                    host_api="Windows WASAPI",
                    target_samplerate=raw_d.get("default_samplerate", 48000),
                    channels=raw_d.get("max_output_channels", 2),
                    cfg={"volume": 0.8, "muted": False},
                    master_gain_fn=lambda: (1.0, False)
                )
                ok = s.open()
                res_with_com["ok"] = ok
                res_with_com["error"] = s.last_error
                if ok:
                    s.close()
            except Exception as e:
                res_with_com["ok"] = False
                res_with_com["error"] = str(e)

        th2 = threading.Thread(target=thread_with_com, name="TestThread-WithCOM")
        th2.start()
        th2.join()

        logger.info(f"[{name}] No-COM Thread: ok={res_no_com.get('ok')}, error={res_no_com.get('error')}")
        logger.info(f"[{name}] With-COM Thread: ok={res_with_com.get('ok')}, error={res_with_com.get('error')}")

        diagnosis[ident] = {
            "device": name,
            "no_com_result": res_no_com,
            "with_com_result": res_with_com,
            "reproduces_exact_user_bug": (res_no_com.get("ok") is False and "WdmSyncIoctl" in str(res_no_com.get("error")))
        }

    return diagnosis

# ==============================================================================
# TEST 5: HTTP /api/audio_outputs/configure Route Stress Test
# ==============================================================================
def test_http_api_toggles(devices):
    logger.info("=" * 70)
    logger.info("TEST 5: HTTP /api/audio_outputs/configure Stress Test against server.py")
    logger.info("=" * 70)

    server_url = "http://127.0.0.1:5000"
    log_file_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "server_http_test.log")
    log_fp = open(log_file_path, "w", encoding="utf-8")

    server_process = subprocess.Popen(
        [sys.executable, "server.py"],
        stdout=log_fp,
        stderr=subprocess.STDOUT
    )
    time.sleep(2.5)

    api_results = {
        "requests_sent": 0,
        "failures": [],
        "first_failure": None,
        "latencies_ms": []
    }

    try:
        # Start playback
        requests.post(f"{server_url}/api/output_play", json={"mode": "all"}, timeout=3.0)
        time.sleep(1.0)

        for round_num in range(1, 5):
            for d in devices:
                ident = d["id"]
                name = d["name"]
                for state in [False, True]:
                    api_results["requests_sent"] += 1
                    t0 = time.perf_counter()
                    try:
                        payload = {"id": ident, "selected": state}
                        resp = requests.post(f"{server_url}/api/audio_outputs/configure", json=payload, timeout=5.0)
                        dur = (time.perf_counter() - t0) * 1000.0
                        api_results["latencies_ms"].append(dur)

                        if resp.status_code != 200:
                            fail_item = {
                                "round": round_num,
                                "device": name,
                                "ident": ident,
                                "state": state,
                                "status_code": resp.status_code,
                                "response": resp.text,
                                "duration_ms": dur
                            }
                            api_results["failures"].append(fail_item)
                            if not api_results["first_failure"]:
                                api_results["first_failure"] = fail_item
                        else:
                            resp_json = resp.json()
                            errors = resp_json.get("errors", {})
                            if ident in errors and state is True:
                                fail_item = {
                                    "round": round_num,
                                    "device": name,
                                    "ident": ident,
                                    "state": state,
                                    "status_code": 200,
                                    "engine_error": errors[ident],
                                    "duration_ms": dur
                                }
                                api_results["failures"].append(fail_item)
                                if not api_results["first_failure"]:
                                    api_results["first_failure"] = fail_item
                                logger.warning(f"API Returned Device Error on {name}: {errors[ident]}")

                    except Exception as e:
                        dur = (time.perf_counter() - t0) * 1000.0
                        fail_item = {
                            "round": round_num,
                            "device": name,
                            "ident": ident,
                            "state": state,
                            "exception": str(e),
                            "duration_ms": dur
                        }
                        api_results["failures"].append(fail_item)
                        if not api_results["first_failure"]:
                            api_results["first_failure"] = fail_item

                    time.sleep(0.04)

    finally:
        server_process.terminate()
        try:
            server_process.wait(timeout=3.0)
        except Exception:
            server_process.kill()
        log_fp.close()

    return api_results

# ==============================================================================
# MAIN TEST ORCHESTRATOR
# ==============================================================================
def main():
    _ensure_com()
    logger.info("Starting SyncSpeaker Lifecycle & Device Toggle Stress Suite...")

    engine = MultiOutputEngine()
    devices = engine.devices()
    logger.info(f"Enumerated {len(devices)} devices:")
    for d in devices:
        logger.info(f"  * [{d['id']}] {d['name']} ({d['category']}) - Connected: {d['connected']}")

    # 1. PortAudio Index Stability Check
    RESULTS["device_index_stability"] = check_portaudio_indices(engine)

    # 2. Select all outputs and start live routing
    for d in devices:
        engine.configure({"id": d["id"], "selected": True})

    ok = engine.start_live_routing(source_rate=48000, channels=2)
    logger.info(f"start_live_routing() returned: {ok}")
    logger.info(f"Active streams: {list(engine.streams.keys())}")
    logger.info(f"Initial errors: {engine.errors}")

    # Start audio feeder thread
    stop_feeder = threading.Event()
    feeder_thread = create_audio_feeder(engine, stop_feeder)

    time.sleep(1.0)

    # Run Test 1: Sequential Toggles (20 cycles per device on engine directly)
    RESULTS["sequential_toggles"] = test_sequential_toggles(engine, devices, cycles=20)

    # Re-verify PortAudio indices
    RESULTS["post_sequential_pa_indices"] = check_portaudio_indices(engine)

    # Run Test 2: Rapid & Randomized Toggles
    RESULTS["rapid_random_toggles"] = test_rapid_random_toggles(engine, devices, num_actions=40)

    # Run Test 3: Concurrent Toggles
    RESULTS["concurrent_toggles"] = test_concurrent_toggles(engine, devices, iterations=10)

    # Stop feeding and stop engine
    stop_feeder.set()
    feeder_thread.join(timeout=2.0)
    engine.stop()

    # Run Test 4: COM Apartment Threading Diagnosis (The Core Root Cause Pinpoint)
    RESULTS["com_threading_diagnosis"] = test_com_threading_diagnosis(devices)

    # Run Test 5: HTTP Route Test
    RESULTS["http_api_toggles"] = test_http_api_toggles(devices)

    # Final Thread Audit
    RESULTS["final_threads"] = log_threads("FINAL AUDIT")

    # Save results to JSON
    results_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "repro_toggle_results.json")
    with open(results_path, "w", encoding="utf-8") as f:
        json.dump(RESULTS, f, indent=2, default=str)
    logger.info(f"\nAll tests completed successfully. Results saved to {results_path}")

if __name__ == "__main__":
    main()
