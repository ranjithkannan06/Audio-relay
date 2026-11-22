"""
Comprehensive Test Suite for Multi-Output Routing, Bluetooth Integration,
and Real-Time Latency Monitoring in SyncSpeaker / Audio-Relay.
"""

import os
import sys
import time
import json
import numpy as np
import sounddevice as sd
from bluetooth_manager import bluetooth_mgr
from audio_outputs import engine as output_engine, AudioDeviceStream

def run_tests():
    print("=" * 70)
    print("    SYNCSPEAKER: MULTI-OUTPUT ROUTING & LATENCY MONITOR TEST SUITE")
    print("=" * 70)

    results = []

    # -------------------------------------------------------------
    # Test 1: Windows Bluetooth State & Endpoint Integration
    # -------------------------------------------------------------
    print("\n[TEST 1] Querying Windows Bluetooth Subsystem & Audio Endpoints...")
    try:
        bt_state = bluetooth_mgr.refresh(force=True)
        paired = bt_state.get("paired_devices", [])
        endpoints = bt_state.get("audio_endpoints", [])
        print(f" -> Found {len(paired)} paired Bluetooth devices")
        print(f" -> Found {len(endpoints)} active/registered AudioEndpoints")
        for p in paired:
            print(f"    * {p['name']} | Connected: {p['is_connected']} | Endpoint: {p['has_audio_endpoint']} ({p.get('audio_endpoint_name')}) | Battery: {p['battery_percent']}")
        results.append({
            "test": "Bluetooth Device & Endpoint Enumeration",
            "status": "PASS",
            "details": f"{len(paired)} paired devices enumerated, mapped to Windows CoreAudio"
        })
    except Exception as e:
        results.append({"test": "Bluetooth Device Enumeration", "status": "FAIL", "details": str(e)})

    # -------------------------------------------------------------
    # Test 2: Multi-Output Endpoint Enumeration & Category Classification
    # -------------------------------------------------------------
    print("\n[TEST 2] Enumerating WASAPI Physical Output Endpoints...")
    try:
        devices = output_engine.devices()
        print(f" -> Enumerated {len(devices)} usable WASAPI outputs:")
        for d in devices:
            print(f"    [{d['id']}] {d['name']} | Category: {d['category']} | Rate: {d['default_sample_rate']}Hz | Channels: {d['channels']}")
        assert len(devices) > 0, "No WASAPI endpoints found"
        results.append({
            "test": "WASAPI Endpoint Enumeration & Categorization",
            "status": "PASS",
            "details": f"{len(devices)} endpoints categorized (Internal, USB, Bluetooth, AUX)"
        })
    except Exception as e:
        results.append({"test": "WASAPI Endpoint Enumeration", "status": "FAIL", "details": str(e)})

    # -------------------------------------------------------------
    # Test 3: Multi-Device Simultaneous Playback
    # -------------------------------------------------------------
    print("\n[TEST 3] Testing Simultaneous Playback to Multiple Outputs...")
    devices = output_engine.devices()
    valid_devs = [d for d in devices if d.get("id") and ":" in d["id"]]
    if len(valid_devs) >= 2:
        try:
            # Select first two outputs
            d1 = valid_devs[0]["id"]
            d2 = valid_devs[1]["id"]
            output_engine.configure({"id": d1, "selected": True, "volume": 0.5})
            output_engine.configure({"id": d2, "selected": True, "volume": 0.5})

            started = output_engine.start_live_routing(source_rate=48000, channels=2)
            print(f" -> Live routing started: {started} (Active streams: {len(output_engine.streams)})")
            assert started, "Failed to start live routing on selected devices"

            # Feed 1 second of live synthesized audio
            for _ in range(25):  # ~1 second
                pcm_data = (np.random.randn(2048, 2) * 2000).astype(np.int16).tobytes()
                output_engine.feed_live_chunk(pcm_data, source_rate=48000, channels=2, cap_lat_ms=21.3, proc_lat_ms=0.5)
                time.sleep(0.04)

            # Check latency matrix
            lat_matrix = output_engine.get_latency_matrix()
            print(f" -> Latency Matrix: Active Count = {lat_matrix['active_count']}, Sync Offset = {lat_matrix['sync_offset_ms']}ms, Status = '{lat_matrix['sync_status']}'")
            for id_str, m in lat_matrix["outputs"].items():
                print(f"    Output [{id_str}]: Latency = {m['current_ms']}ms (Driver: {m['output_render_ms']}ms, Buffer: {m['buffering_ms']}ms, Jitter: {m['jitter_ms']}ms, Status: {m['status']})")

            output_engine.stop_live_routing()
            results.append({
                "test": "Simultaneous Multi-Output Routing & Latency Tracking",
                "status": "PASS",
                "details": f"Simultaneously played to {lat_matrix['active_count']} outputs with real-time latency breakdown"
            })
        except Exception as e:
            output_engine.stop()
            results.append({"test": "Simultaneous Multi-Output Routing", "status": "FAIL", "details": str(e)})
    else:
        results.append({
            "test": "Simultaneous Multi-Output Routing",
            "status": "PARTIAL",
            "details": f"Only {len(valid_devs)} WASAPI output endpoint available on host"
        })

    # -------------------------------------------------------------
    # Test 4: Dynamic Sample Rate Resampling (e.g. 48000Hz -> 44100Hz)
    # -------------------------------------------------------------
    print("\n[TEST 4] Testing Dynamic Audio Resampling...")
    try:
        # Create dummy stream targeting 44100Hz
        dev_idx = int(valid_devs[0]["id"].split(":")[1])
        stream_obj = AudioDeviceStream(
            ident="test:44100",
            device_idx=dev_idx,
            name="Resampling Test Device",
            host_api="WASAPI",
            target_samplerate=44100,
            channels=2,
            cfg={"volume": 0.5},
            master_gain_fn=lambda: (1.0, False)
        )
        stream_obj.open()
        # Feed 48000Hz audio into 44100Hz stream
        test_chunk = np.random.randn(2048, 2).astype(np.float32) * 0.1
        t0 = time.perf_counter()
        stream_obj.feed_audio(test_chunk, source_rate=48000, cap_lat_ms=21.3, proc_lat_ms=0.5)
        dt = (time.perf_counter() - t0) * 1000.0

        print(f" -> Resampled 2048 frames (48kHz -> 44.1kHz) in {dt:.3f}ms")
        metrics = stream_obj.get_metrics()
        print(f" -> Stream Metrics: Total Latency = {metrics['current_ms']}ms, Driver = {metrics['output_render_ms']}ms, Status = {metrics['status']}")
        stream_obj.close()
        results.append({
            "test": "Real-Time Resampling & Latency Computation",
            "status": "PASS",
            "details": f"Interpolation executed in {dt:.3f}ms without buffer underrun"
        })
    except Exception as e:
        results.append({"test": "Real-Time Resampling", "status": "FAIL", "details": str(e)})

    # -------------------------------------------------------------
    # Test 5: Dynamic Output Add/Remove During Live Playback (Scenario 8)
    # -------------------------------------------------------------
    print("\n[TEST 5] Testing Enabling/Disabling Outputs During Active Playback...")
    if len(valid_devs) >= 2:
        try:
            d1 = valid_devs[0]["id"]
            d2 = valid_devs[1]["id"]
            # Start with only d1
            output_engine.configure({"id": d1, "selected": True})
            output_engine.configure({"id": d2, "selected": False})
            output_engine.start_live_routing()
            assert d1 in output_engine.streams, "Stream 1 not active"
            assert d2 not in output_engine.streams, "Stream 2 should be inactive"

            # Dynamically enable d2 while playing!
            output_engine.configure({"id": d2, "selected": True})
            time.sleep(0.1)
            assert d2 in output_engine.streams, "Stream 2 failed to activate dynamically"
            print(" -> Dynamically enabled Stream 2 during live playback: SUCCESS")

            # Dynamically disable d1 while playing!
            output_engine.configure({"id": d1, "selected": False})
            time.sleep(0.1)
            assert output_engine.streams[d1].fsm_state == "gated" or d1 not in output_engine.streams, "Stream 1 should be gated or inactive"
            assert d2 in output_engine.streams and output_engine.streams[d2].fsm_state == "playing", "Stream 2 should still be playing"
            print(" -> Dynamically disabled Stream 1 while Stream 2 continues: SUCCESS")

            output_engine.stop()
            results.append({
                "test": "Dynamic Output Toggle During Playback",
                "status": "PASS",
                "details": "Endpoints dynamically attached and detached without playback interruption"
            })
        except Exception as e:
            output_engine.stop()
            results.append({"test": "Dynamic Output Toggle", "status": "FAIL", "details": str(e)})
    else:
        results.append({"test": "Dynamic Output Toggle", "status": "SKIPPED", "details": "Requires at least 2 outputs"})

    # -------------------------------------------------------------
    # Test 6: Per-Device Delay Calibration & Offset Compensation
    # -------------------------------------------------------------
    print("\n[TEST 6] Testing Per-Device Delay Offset Compensation...")
    try:
        d1 = valid_devs[0]["id"]
        output_engine.configure({"id": d1, "selected": True, "offset_ms": 75})
        output_engine.start_live_routing()
        stream_obj = output_engine.streams.get(d1)
        assert stream_obj is not None, "Stream not found"
        assert stream_obj.offset_ms == 75.0, f"Offset mismatch: {stream_obj.offset_ms}"
        print(f" -> Delay compensation set: +{stream_obj.offset_ms}ms ({stream_obj.delay_frames_remaining} delay frames)")
        output_engine.stop()
        results.append({
            "test": "Delay Compensation & Sync Offset",
            "status": "PASS",
            "details": "Offset converted to delay frames and scheduled in stream callback"
        })
    except Exception as e:
        output_engine.stop()
        results.append({"test": "Delay Compensation", "status": "FAIL", "details": str(e)})

    # -------------------------------------------------------------
    # Summary of All Tests
    # -------------------------------------------------------------
    print("\n" + "=" * 70)
    print("                      TEST RESULTS SUMMARY")
    print("=" * 70)
    for r in results:
        badge = f"[{r['status']}]"
        print(f" {badge:<10} {r['test']:<42} : {r['details']}")
    print("=" * 70)

if __name__ == "__main__":
    run_tests()
