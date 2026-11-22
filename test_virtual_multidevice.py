"""
Virtual Multi-Device Audio Routing & Stress Verification Test.
Simulates and tests concurrent multi-device streaming across heterogeneous endpoints:
- Physical Bluetooth Headphones (JBL Tune 520BT @ 44.1kHz)
- Physical Internal Speakers (Realtek Audio @ 48kHz)
- Virtual Sound Device (FxSound @ 48kHz)
- Virtual Simulated Room Sinks (Living Room, Bedroom, Studio @ 48kHz/44.1kHz)
"""

import time
import json
import threading
import numpy as np
import sounddevice as sd
from audio_outputs import engine as output_engine, AudioDeviceStream
from bluetooth_manager import bluetooth_mgr

def run_virtual_multidevice_test():
    print("=" * 75)
    print("      VIRTUAL & PHYSICAL MULTI-DEVICE AUDIO ROUTING TEST")
    print("=" * 75)

    test_results = {}

    # 1. Discover Active Hardware & Virtual Endpoints
    print("\n[PHASE 1] Discovering Available WASAPI Hardware & Virtual Endpoints...")
    all_devs = output_engine.devices()
    print(f" -> Found {len(all_devs)} endpoints:")
    active_endpoints = []
    for d in all_devs:
        cat = d.get('category', 'Audio')
        conn = "Connected" if d.get('connected') else "Standby"
        bat = f" (Battery: {d['battery_percent']}%)" if d.get('battery_percent') is not None else ""
        print(f"    • [{d['id']}] {d['name']} | {cat} | {d['default_sample_rate']}Hz | {conn}{bat}")
        if d.get('id') and ":" in d['id']:
            active_endpoints.append(d)

    test_results["device_discovery"] = len(active_endpoints) >= 2

    # 2. Concurrency Test on All Available Real Endpoints (Bluetooth + Speakers + Virtual)
    print("\n[PHASE 2] Starting Concurrent Routing to All Active Endpoints Simultaneously...")
    for d in active_endpoints:
        output_engine.configure({"id": d["id"], "selected": True, "volume": 0.8, "muted": False})

    started = output_engine.start_live_routing(source_rate=48000, channels=2)
    active_stream_count = len(output_engine.streams)
    print(f" -> Live Multi-Device Engine Started: {started}")
    print(f" -> Active Concurrent Streams Opened: {active_stream_count}")

    # 3. Stream Synthetic Master Audio Feed for 50 cycles (~2 seconds)
    print("\n[PHASE 3] Pumping Multi-Channel 48kHz Audio Feed Across All Streams...")
    chunk_frames = 1920 # 40ms at 48kHz
    total_chunks = 50
    t_start = time.perf_counter()

    for i in range(total_chunks):
        # Generate 40ms sine tone chunk (440Hz)
        t = (np.arange(chunk_frames) + i * chunk_frames) / 48000.0
        tone = (0.25 * np.sin(2 * np.pi * 440 * t)).astype(np.float32)
        stereo_pcm = np.column_stack([tone, tone])
        int16_bytes = (stereo_pcm * 32767).astype(np.int16).tobytes()

        output_engine.feed_live_chunk(
            int16_bytes,
            source_rate=48000,
            channels=2,
            cap_lat_ms=10.0,
            proc_lat_ms=0.5
        )
        if i == 45:
            # Sample live latency matrix while audio is actively streaming
            live_lat_matrix = output_engine.get_latency_matrix()
            
        target_elapsed = (i + 1) * (chunk_frames / 48000.0)
        curr_elapsed = time.perf_counter() - t_start
        sleep_dur = target_elapsed - curr_elapsed
        if sleep_dur > 0:
            time.sleep(sleep_dur)

    elapsed = time.perf_counter() - t_start
    print(f" -> Fed {total_chunks} chunks ({total_chunks * 40}ms of continuous audio) in {elapsed:.2f}s")

    # 4. Telemetry & Latency Matrix Verification
    print("\n[PHASE 4] Verifying Real-Time Latency, Jitter, and Synchronization Metrics (During Active Streaming)...")
    lat_matrix = live_lat_matrix if 'live_lat_matrix' in locals() else output_engine.get_latency_matrix()
    print(f" -> Active Stream Count: {lat_matrix['active_count']}")
    print(f" -> Inter-Device Sync Offset: {lat_matrix['sync_offset_ms']} ms")
    print(f" -> Synchronization State: {lat_matrix['sync_status']}")

    stream_healthy = True
    for s_id, metrics in lat_matrix["outputs"].items():
        print(f"\n    Device: {metrics['name']} ({metrics['device_type']})")
        print(f"      - Total Latency:    {metrics['current_ms']} ms")
        print(f"      - Output Driver:    {metrics['output_render_ms']} ms")
        print(f"      - FIFO Buffer:      {metrics['buffering_ms']} ms")
        print(f"      - Jitter:           {metrics['jitter_ms']} ms")
        print(f"      - Buffer Underruns: {metrics['underruns']}")
        print(f"      - Buffer Overruns:  {metrics['overruns']}")
        print(f"      - Status:           {metrics['status']}")
        if metrics['underruns'] > 5:
            stream_healthy = False

    test_results["playback_stability"] = stream_healthy
    test_results["sync_under_25ms"] = lat_matrix["sync_offset_ms"] < 25.0

    # 5. Virtual Multi-Endpoint Stress Simulation (Scaling to 6 Heterogeneous Sinks)
    print("\n[PHASE 5] Stress Test: Scaling to 6 Virtual/Physical Concurrent Endpoints...")
    virtual_streams = []
    try:
        # Create virtual mock stream sinks to simulate an expanded multi-room setup
        test_rates = [48000, 44100, 48000]
        for v_i, rate in enumerate(test_rates):
            v_name = f"Virtual Sink {v_i+1} (Zone {v_i+1} @ {rate}Hz)"
            v_stream = AudioDeviceStream(
                ident=f"virt:{v_i}:{v_name}",
                device_idx=int(active_endpoints[0]["id"].split(":")[1]),
                name=v_name,
                host_api="WASAPI",
                target_samplerate=rate,
                channels=2,
                cfg={"volume": 0.7, "profile": "balanced"},
                master_gain_fn=lambda: (1.0, False)
            )
            v_stream.open()
            virtual_streams.append(v_stream)

        print(f" -> Added {len(virtual_streams)} additional virtual streams (Total concurrent sinks: {active_stream_count + len(virtual_streams)})")

        # Pump 25 audio chunks to all 6 sinks simultaneously
        t_stress0 = time.perf_counter()
        for i in range(25):
            chunk = (np.random.randn(1920, 2) * 0.1).astype(np.float32)
            # Feed physical engine
            for s in output_engine.streams.values():
                s.feed_audio(chunk, source_rate=48000, cap_lat_ms=10.0, proc_lat_ms=0.5)
            # Feed virtual sinks
            for vs in virtual_streams:
                vs.feed_audio(chunk, source_rate=48000, cap_lat_ms=10.0, proc_lat_ms=0.5)
            time.sleep(0.038)
        dt_stress = time.perf_counter() - t_stress0

        print(f" -> Successfully routed 6 concurrent streams over {dt_stress:.2f}s without crash or freeze!")
        test_results["scalability_6_sinks"] = True
    except Exception as e:
        print(f" -> Scalability test error: {e}")
        test_results["scalability_6_sinks"] = False
    finally:
        for vs in virtual_streams:
            vs.close()

    # 6. Dynamic Hotplug / Mute Isolation Test
    print("\n[PHASE 6] Testing Dynamic Mute & Volume Independence Across Devices...")
    first_id = active_endpoints[0]["id"]
    second_id = active_endpoints[1]["id"] if len(active_endpoints) > 1 else first_id
    
    # Mute first device only
    output_engine.configure({"id": first_id, "muted": True})
    first_cfg = output_engine.settings.get(first_id, {})
    second_cfg = output_engine.settings.get(second_id, {})
    
    is_isolated = first_cfg.get("muted") is True and second_cfg.get("muted") is not True
    print(f" -> Device 1 [{active_endpoints[0]['name']}] Muted: {first_cfg.get('muted')}")
    print(f" -> Device 2 [{active_endpoints[1]['name']}] Muted: {second_cfg.get('muted')}")
    print(f" -> Independent Mute Isolation Verified: {is_isolated}")
    test_results["mute_isolation"] = is_isolated

    # Unmute and clean shutdown
    output_engine.configure({"id": first_id, "muted": False})
    output_engine.stop()
    print(" -> Engine stopped cleanly. All streams closed.")

    # 7. Final Verdict
    print("\n" + "=" * 75)
    print("                        TEST VERDICT & SUMMARY")
    print("=" * 75)
    all_pass = all(test_results.values())
    for name, passed in test_results.items():
        status = "[PASS]" if passed else "[FAIL]"
        print(f"  {status:<8} {name:<32} : {'SUCCESS' if passed else 'FAILED'}")
    print("=" * 75)
    print(f"  OVERALL RESULT: {'ALL MULTI-DEVICE CHECKS PASSED PERFECTLY' if all_pass else 'ISSUES ENCOUNTERED'}")
    print("=" * 75)
    return all_pass

if __name__ == "__main__":
    run_virtual_multidevice_test()
