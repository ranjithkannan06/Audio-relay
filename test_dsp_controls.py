"""
Unit Test: DSP Smoothing, Ring Buffer Delay Adjustments, Peak/RMS Telemetry,
and Lowest Safe Latency Blocksize Configuration.
"""

import sys
import numpy as np
from audio_outputs import AudioDeviceStream, MultiOutputEngine

def test_dsp_gain_and_mute():
    print("[TEST] Running DSP Gain & Mute Verification...")
    stream = AudioDeviceStream(
        ident="test:0:Realtek",
        device_idx=0,
        name="Speaker (2- Realtek(R) Audio)",
        host_api="Windows WASAPI",
        target_samplerate=48000,
        channels=2,
        cfg={"volume": 0.5, "muted": False, "offset_ms": 0.0},
        master_gain_fn=lambda: (1.0, False)
    )

    # 1. Gain 0.5 results in half amplitude
    stream.current_gain = 0.5
    known_signal = np.ones((256, 2), dtype=np.float32)
    stream.buffer.append(known_signal.copy())
    stream.total_buffered_frames += 256

    outdata = np.zeros((256, 2), dtype=np.float32)
    stream._callback(outdata, 256, None, None)

    assert np.allclose(outdata, 0.5, atol=1e-4), f"Expected amplitude 0.5, got max {np.max(outdata)}"
    print("  ✓ Gain 0.5 results in exact half amplitude (0.5000)")

    # 2. Smooth gain ramp between current_gain and target_gain
    stream.cfg["volume"] = 0.1  # Target gain drops to 0.1
    stream.buffer.append(known_signal.copy())
    stream.total_buffered_frames += 256
    outdata_ramp = np.zeros((128, 2), dtype=np.float32)
    stream._callback(outdata_ramp, 128, None, None)

    # Output should ramp smoothly and monotonically downward from 0.5 to 0.1
    diffs = np.diff(outdata_ramp[:, 0])
    assert np.all(diffs <= 1e-6), "Ramp should be monotonically decreasing"
    assert outdata_ramp[0, 0] > 0.45, f"Start of ramp should be near 0.5, got {outdata_ramp[0, 0]}"
    assert np.isclose(outdata_ramp[-1, 0], 0.1, atol=1e-3), f"End of 128-sample ramp should reach 0.1, got {outdata_ramp[-1, 0]}"
    assert np.isclose(stream.current_gain, 0.1, atol=1e-4)
    print("  ✓ Smooth gain ramp transitions without zipper noise or clicks")

    # 3. Mute ramps smoothly to 0.0
    stream.cfg["muted"] = True
    stream.buffer.append(known_signal.copy())
    stream.total_buffered_frames += 256
    outdata_mute = np.zeros((128, 2), dtype=np.float32)
    stream._callback(outdata_mute, 128, None, None)

    # Gain should ramp to 0.0
    assert np.isclose(stream.current_gain, 0.0, atol=1e-4)
    assert np.isclose(outdata_mute[-1, 0], 0.0, atol=1e-4)

    # Next callback when fully muted produces pure silence
    stream.buffer.append(known_signal.copy())
    stream.total_buffered_frames += 256
    outdata_silence = np.zeros((256, 2), dtype=np.float32)
    stream._callback(outdata_silence, 256, None, None)
    assert np.allclose(outdata_silence, 0.0, atol=1e-5), "Fully muted output must be pure 0.0"
    print("  ✓ Muting ramps gain smoothly to 0.0 silence")


def test_ring_buffer_delay_offset():
    print("[TEST] Running Ring Buffer Delay Offset Exactness...")
    stream = AudioDeviceStream(
        ident="test:0:Realtek",
        device_idx=0,
        name="Speaker (2- Realtek(R) Audio)",
        host_api="Windows WASAPI",
        target_samplerate=48000,
        channels=2,
        cfg={"volume": 1.0, "muted": False, "offset_ms": 0.0},
        master_gain_fn=lambda: (1.0, False)
    )

    # Live active stream
    stream.is_active = True
    assert stream.applied_offset_frames == 0
    assert stream.delay_frames_remaining == 0

    # Step 1: Set delay 100 ms -> exact 4800 frames
    stream._update_offset(100.0)
    expected_frames_100 = int((100.0 / 1000.0) * 48000)  # 4800
    assert stream.applied_offset_frames == expected_frames_100 == 4800
    assert stream.total_buffered_frames == 4800
    # Verify buffer content is exact silence
    assert np.all(stream.buffer[0] == 0.0)
    print(f"  ✓ Delay 100 ms inserts exact {expected_frames_100} silence frames")

    # Step 2: Set delay to 150 ms (increase by 50 ms / 2400 frames)
    stream._update_offset(150.0)
    expected_frames_150 = int((150.0 / 1000.0) * 48000)  # 7200
    assert stream.applied_offset_frames == expected_frames_150 == 7200
    assert stream.total_buffered_frames == 7200
    print(f"  ✓ Increasing delay to 150 ms dynamically inserts +2400 frames (total {expected_frames_150})")

    # Step 3: Set delay to 50 ms (decrease by 100 ms / 4800 frames)
    stream._update_offset(50.0)
    expected_frames_50 = int((50.0 / 1000.0) * 48000)  # 2400
    assert stream.applied_offset_frames == expected_frames_50 == 2400
    assert stream.total_buffered_frames == 2400
    print(f"  ✓ Decreasing delay to 50 ms dynamically drops exact 4800 frames (remaining {expected_frames_50})")


def test_live_peak_rms_telemetry():
    print("[TEST] Running Peak & RMS Level Telemetry Verification...")
    stream = AudioDeviceStream(
        ident="test:0:Realtek",
        device_idx=0,
        name="Speaker (2- Realtek(R) Audio)",
        host_api="Windows WASAPI",
        target_samplerate=48000,
        channels=2,
        cfg={"volume": 1.0, "muted": False, "offset_ms": 0.0},
        master_gain_fn=lambda: (1.0, False)
    )
    stream.current_gain = 1.0

    # Sine wave with peak amplitude 0.8
    t = np.arange(480, dtype=np.float32) / 48000.0
    sine = 0.8 * np.sin(2.0 * np.pi * 1000.0 * t)
    stereo_sine = np.column_stack([sine, sine]).astype(np.float32)
    stream.buffer.append(stereo_sine)
    stream.total_buffered_frames += 480

    outdata = np.zeros((480, 2), dtype=np.float32)
    stream._callback(outdata, 480, None, None)

    # Mathematical expectations: peak = 0.8, rms = 0.8 / sqrt(2) ≈ 0.5657
    assert 0.78 <= stream.peak_level <= 0.81, f"Peak level {stream.peak_level} out of range [0.78, 0.81]"
    assert 0.54 <= stream.rms_level <= 0.58, f"RMS level {stream.rms_level} out of range [0.54, 0.58]"

    metrics = stream.get_metrics()
    assert "peak_level" in metrics and "rms_level" in metrics
    assert np.isclose(metrics["peak_level"], stream.peak_level, atol=1e-3)
    assert np.isclose(metrics["rms_level"], stream.rms_level, atol=1e-3)
    print(f"  ✓ Peak ({stream.peak_level:.4f}) and RMS ({stream.rms_level:.4f}) match expected values for 0.8 peak sine")

    # Engine exposure in state() and devices()
    engine = MultiOutputEngine()
    engine.streams["test:0:Realtek"] = stream
    state = engine.state()
    assert "peak_level" in state and "rms_level" in state
    assert np.isclose(state["peak_level"], stream.peak_level, atol=1e-3)
    print(f"  ✓ Engine state() exposes peak_level={state['peak_level']} and rms_level={state['rms_level']}")


def test_lowest_safe_latency_blocksize():
    print("[TEST] Running Lowest Safe Latency Blocksize Configuration...")

    # 1. Wired / AUX / Realtek
    s_wired = AudioDeviceStream("w:1", 0, "Speaker (2- Realtek(R) Audio)", "Windows WASAPI", 48000, 2, {}, lambda: (1.0, False))
    bs_w, lat_w = s_wired.get_device_blocksize_and_latency()
    assert bs_w in (128, 256), f"Wired blocksize {bs_w} not in (128, 256)"
    assert lat_w == "low"
    print(f"  ✓ Wired / Realtek: blocksize={bs_w} frames (~{bs_w/48:.1f}ms), latency='{lat_w}'")

    # 2. Virtual (FxSound / CABLE)
    s_virt = AudioDeviceStream("v:1", 1, "FxSound Speakers (FxSound Audio Enhancer)", "Windows WASAPI", 48000, 2, {}, lambda: (1.0, False))
    bs_v, lat_v = s_virt.get_device_blocksize_and_latency()
    assert bs_v == 256, f"Virtual blocksize {bs_v} != 256"
    assert lat_v == "low"
    print(f"  ✓ Virtual (FxSound): blocksize={bs_v} frames (~{bs_v/48:.1f}ms), latency='{lat_v}'")

    # 3. Bluetooth (A2DP)
    s_bt = AudioDeviceStream("b:1", 2, "Headphones (JBL Tune 520BT)", "Windows WASAPI", 44100, 2, {}, lambda: (1.0, False))
    bs_bt, lat_bt = s_bt.get_device_blocksize_and_latency()
    assert bs_bt in (512, 1024), f"Bluetooth blocksize {bs_bt} not in (512, 1024)"
    assert lat_bt == "low"
    print(f"  ✓ Bluetooth (A2DP): blocksize={bs_bt} frames (~{bs_bt/44.1:.1f}ms), latency='{lat_bt}'")


if __name__ == "__main__":
    test_dsp_gain_and_mute()
    test_ring_buffer_delay_offset()
    test_live_peak_rms_telemetry()
    test_lowest_safe_latency_blocksize()
    print("\n[SUCCESS] ALL DSP CONTROLS & LATENCY TESTS PASSED CLEANLY!")
