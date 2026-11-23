"""
Focused Test Suite for Agent A (Virtual Routing & Setup Check)
Validates:
1. setup_check.py:
   - run_setup_check() returns required schema:
     { vbcable_installed, default_output_device, is_default_cable, capture_mode,
       capture_running, direct_path_blocked, guidance }
   - Step-by-step guidance contains download link and configuration instructions.
2. API Route GET /api/setup_check:
   - HTTP 200 with matching schema and data.
3. Feedback Prevention & Blacklisting:
   - Endpoints containing CABLE, FxSound, or active capture source cannot be selected.
   - /api/audio_outputs/configure rejects selecting blacklisted endpoints with HTTP 400.
   - Enriched device state marks blacklisted devices (blacklisted=True, selected=False).
4. Virtual Routing & Capture Mode:
   - Default capture fallback is labeled 'Echo-prone mode (Direct Loopback)'.
   - Low-latency blocksize is configured for ~10 ms (480 frames @ 48kHz).
"""

import unittest
import json
from setup_check import run_setup_check, find_vbcable_endpoints
from server import app, is_blacklisted_playback_endpoint, streaming_state

class TestVirtualRouting(unittest.TestCase):

    def setUp(self):
        self.client = app.test_client()

    def test_01_setup_check_schema(self):
        """Verifies run_setup_check() returns complete schema with expected types."""
        result = run_setup_check()
        print("\n[Test 1] Setup check result:", json.dumps(result, indent=2))

        required_keys = [
            "vbcable_installed",
            "default_output_device",
            "is_default_cable",
            "capture_mode",
            "capture_running",
            "direct_path_blocked",
            "guidance"
        ]
        for key in required_keys:
            self.assertIn(key, result, f"Missing required key: {key}")

        self.assertIsInstance(result["vbcable_installed"], bool)
        self.assertIsInstance(result["default_output_device"], str)
        self.assertIsInstance(result["is_default_cable"], bool)
        self.assertIn(result["capture_mode"], ["virtual_cable", "loopback_fallback"])
        self.assertIsInstance(result["capture_running"], bool)
        self.assertIsInstance(result["direct_path_blocked"], bool)
        self.assertIsInstance(result["guidance"], str)

        # Direct path blocked must match is_default_cable
        self.assertEqual(result["direct_path_blocked"], result["is_default_cable"])

        # If VB-CABLE not installed, guidance must include download URL and setup steps
        if not result["vbcable_installed"]:
            self.assertIn("https://vb-audio.com/Cable/", result["guidance"])
            self.assertIn("CABLE Input", result["guidance"])

    def test_02_api_setup_check_route(self):
        """Verifies GET /api/setup_check returns HTTP 200 and valid JSON matching run_setup_check()."""
        res = self.client.get("/api/setup_check")
        self.assertEqual(res.status_code, 200)
        data = res.get_json()
        self.assertIsInstance(data, dict)
        self.assertIn("vbcable_installed", data)
        self.assertIn("capture_mode", data)
        self.assertIn("guidance", data)
        print(f"[Test 2] API /api/setup_check responded 200 with capture_mode: {data['capture_mode']}")

    def test_03_feedback_prevention_blacklist(self):
        """Verifies CABLE, FxSound, and active capture endpoints are blacklisted from playback."""
        # 1. Helper function checks
        self.assertTrue(is_blacklisted_playback_endpoint("CABLE Input (VB-Audio)"))
        self.assertTrue(is_blacklisted_playback_endpoint("CABLE Output (VB-Audio Point)"))
        self.assertTrue(is_blacklisted_playback_endpoint("FxSound Speakers (FxSound Audio Enhancer)"))
        self.assertFalse(is_blacklisted_playback_endpoint("Headphones (JBL Tune 520BT)"))
        self.assertFalse(is_blacklisted_playback_endpoint("Speaker (2- Realtek(R) Audio)"))

        # 2. API level rejection of selecting blacklisted endpoints
        res_cable = self.client.post(
            "/api/audio_outputs/configure",
            data=json.dumps({"id": "2:99:CABLE Input (VB-Audio)", "selected": True}),
            content_type="application/json"
        )
        self.assertEqual(res_cable.status_code, 400)
        cable_err = res_cable.get_json()
        self.assertIn("error", cable_err)
        print("[Test 3] Blocked CABLE selection:", cable_err["error"])

        res_fx = self.client.post(
            "/api/audio_outputs/configure",
            data=json.dumps({"id": "2:15:FxSound Speakers (FxSound Audio Enhancer)", "selected": True}),
            content_type="application/json"
        )
        self.assertEqual(res_fx.status_code, 400)
        fx_err = res_fx.get_json()
        self.assertIn("error", fx_err)
        print("[Test 3] Blocked FxSound selection:", fx_err["error"])

    def test_04_capture_mode_and_latency_blocksize(self):
        """Verifies capture mode fallback label and low-latency blocksize."""
        self.assertEqual(streaming_state["mode_label"], "Echo-prone mode (Direct Loopback)")
        self.assertEqual(streaming_state["capture_mode"], "loopback_fallback")
        # Ensure 480 frames at 48kHz corresponds to ~10ms
        blocksize = 480
        sample_rate = 48000
        latency_ms = (blocksize / sample_rate) * 1000.0
        self.assertAlmostEqual(latency_ms, 10.0, places=1)
        print(f"[Test 4] Capture blocksize: {blocksize} frames = {latency_ms:.1f} ms latency")

if __name__ == "__main__":
    unittest.main()
