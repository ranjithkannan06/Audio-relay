"""
Focused verification test for Agent A (signal-fix):
1. Master Volume Default: defaults to 1.0 on init, 1.0 if missing/0.0 in config (unless master_muted).
2. Device Filtering: filters active loopback source, 'cable', 'vb-audio', and 'fxsound' from devices().
3. OFF Device Silence: _callback() outputs digital silence (fill 0.0) when OFF (selected: False or state == 'gated'),
   and peak/rms levels reflect real acoustic signal.
"""
import os
import sys
import json
import tempfile
import numpy as np
import unittest
from unittest.mock import patch, MagicMock

# Ensure project root is in sys.path
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from audio_outputs import AudioDeviceStream, MultiOutputEngine, is_blacklisted_playback_device


class TestSignalFix(unittest.TestCase):
    def test_01_master_volume_default(self):
        """Verify master volume defaults to 1.0 in code, config loading, and json file."""
        # 1. Config file check
        config_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "audio_output_config.json")
        with open(config_path, "r", encoding="utf8") as f:
            cfg = json.load(f)
        self.assertEqual(cfg.get("master_volume"), 1.0, "audio_output_config.json must have master_volume: 1.0")

        # 2. Engine init default
        engine = MultiOutputEngine()
        self.assertEqual(engine.master_volume, 1.0, "Engine init must set master_volume = 1.0")

        # 3. _load_config with missing master_volume
        with tempfile.NamedTemporaryFile("w+", suffix=".json", delete=False) as tmp:
            json.dump({"devices": {}}, tmp)
            tmp_path = tmp.name
        try:
            engine.config_file = tmp_path
            engine.master_volume = 0.5
            engine._load_config()
            self.assertEqual(engine.master_volume, 1.0, "Missing master_volume must default to 1.0")
        finally:
            os.remove(tmp_path)

        # 4. _load_config with 0.0 and master_muted: False -> must default to 1.0
        with tempfile.NamedTemporaryFile("w+", suffix=".json", delete=False) as tmp:
            json.dump({"master_volume": 0.0, "master_muted": False}, tmp)
            tmp_path = tmp.name
        try:
            engine.config_file = tmp_path
            engine._load_config()
            self.assertEqual(engine.master_volume, 1.0, "master_volume 0.0 without mute must default to 1.0")
        finally:
            os.remove(tmp_path)

        # 5. _load_config with 0.0 and master_muted: True -> preserves 0.0
        with tempfile.NamedTemporaryFile("w+", suffix=".json", delete=False) as tmp:
            json.dump({"master_volume": 0.0, "master_muted": True}, tmp)
            tmp_path = tmp.name
        try:
            engine.config_file = tmp_path
            engine._load_config()
            self.assertEqual(engine.master_volume, 0.0, "master_volume 0.0 with master_muted: True preserved")
        finally:
            os.remove(tmp_path)

    def test_02_device_filtering(self):
        """Verify devices() filters active loopback source, cable, vb-audio, and fxsound."""
        self.assertTrue(is_blacklisted_playback_device("CABLE Input (VB-Audio Point)"), "CABLE must be blacklisted")
        self.assertTrue(is_blacklisted_playback_device("Line In (VB-Audio CABLE)"), "VB-Audio must be blacklisted")
        self.assertTrue(is_blacklisted_playback_device("FxSound Speakers"), "FxSound must be blacklisted")
        self.assertTrue(
            is_blacklisted_playback_device("Realtek Speaker", active_loopback="Realtek Speaker"),
            "Active loopback source must be blacklisted"
        )
        self.assertFalse(
            is_blacklisted_playback_device("Headphones (JBL Tune 520BT)", active_loopback="Realtek Speaker"),
            "Independent headphones must NOT be blacklisted"
        )

        # Test devices() method with mocked sounddevice query
        mock_raw = [
            {"name": "Speaker (2- Realtek(R) Audio)", "max_output_channels": 2, "hostapi": 0, "default_samplerate": 48000},
            {"name": "FxSound Speakers (FxSound Audio Enhancer)", "max_output_channels": 2, "hostapi": 0, "default_samplerate": 48000},
            {"name": "CABLE Input (VB-Audio Virtual Cable)", "max_output_channels": 2, "hostapi": 0, "default_samplerate": 48000},
            {"name": "Headphones (ZEB-DUKE PRO)", "max_output_channels": 2, "hostapi": 0, "default_samplerate": 44100},
            {"name": "Headphones (JBL Tune 520BT)", "max_output_channels": 2, "hostapi": 0, "default_samplerate": 44100},
        ]
        mock_apis = [{"name": "Windows WASAPI"}]

        engine = MultiOutputEngine()
        # Set active loopback capture source to Realtek Speaker
        engine.active_loopback_device = "Speaker (2- Realtek(R) Audio)"

        with patch("sounddevice.query_devices", return_value=mock_raw), \
             patch("sounddevice.query_hostapis", return_value=mock_apis):
            devs = engine.devices()

        dev_names = [d["name"] for d in devs]
        # Active capture source Realtek MUST be filtered out
        self.assertNotIn("Speaker (2- Realtek(R) Audio)", dev_names, "Active loopback capture source must be filtered out")
        # FxSound MUST be filtered out
        self.assertNotIn("FxSound Speakers (FxSound Audio Enhancer)", dev_names, "FxSound must be filtered out")
        # CABLE MUST be filtered out
        self.assertNotIn("CABLE Input (VB-Audio Virtual Cable)", dev_names, "CABLE must be filtered out")
        # Regular bluetooth devices must remain
        self.assertIn("Headphones (ZEB-DUKE PRO)", dev_names)
        self.assertIn("Headphones (JBL Tune 520BT)", dev_names)

    def test_03_off_device_silence_and_metering(self):
        """Verify _callback() outputs digital silence when OFF and audio when ON."""
        # Setup AudioDeviceStream
        stream = AudioDeviceStream(
            ident="0:1:TestDevice",
            device_idx=1,
            name="TestDevice",
            host_api="WASAPI",
            target_samplerate=48000,
            channels=2,
            cfg={"selected": False, "volume": 1.0, "muted": False},
            master_gain_fn=lambda: (1.0, False)
        )
        stream.fsm_state = "playing"

        # Pre-fill buffer with 0.8 amplitude sine test data
        test_audio = np.full((512, 2), 0.8, dtype=np.float32)
        stream.buffer.append(test_audio)
        stream.total_buffered_frames = 512

        outdata = np.full((256, 2), 999.0, dtype=np.float32)

        # 1. Device OFF via selected: False -> MUST output silence
        stream.cfg["selected"] = False
        stream._callback(outdata, 256)
        self.assertTrue(np.all(outdata == 0.0), "outdata must be digital silence when selected: False")
        self.assertEqual(stream.peak_level, 0.0, "peak_level must be 0.0 when selected: False")
        self.assertEqual(stream.rms_level, 0.0, "rms_level must be 0.0 when selected: False")

        # 2. Device OFF via state == 'gated' -> MUST output silence
        stream.cfg["selected"] = True
        stream.state = "gated"
        outdata.fill(999.0)
        stream._callback(outdata, 256)
        self.assertTrue(np.all(outdata == 0.0), "outdata must be digital silence when state == 'gated'")
        self.assertEqual(stream.peak_level, 0.0, "peak_level must be 0.0 when state == 'gated'")
        self.assertEqual(stream.rms_level, 0.0, "rms_level must be 0.0 when state == 'gated'")

        # 3. Device ON (selected: True, state == 'playing') -> outputs audio, meters reflect signal
        stream.cfg["selected"] = True
        stream.state = "playing"
        stream.current_gain = 1.0
        # Add audio frames to buffer
        stream.buffer.append(np.full((256, 2), 0.5, dtype=np.float32))
        stream.total_buffered_frames += 256

        outdata.fill(0.0)
        stream._callback(outdata, 256)
        self.assertTrue(np.any(outdata > 0.0), "outdata must contain audio when ON")
        self.assertAlmostEqual(stream.peak_level, 0.5, places=2, msg="peak_level must reflect actual signal")
        self.assertGreater(stream.rms_level, 0.0, "rms_level must reflect actual signal")


if __name__ == "__main__":
    unittest.main()
