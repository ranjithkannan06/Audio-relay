"""
Control Backend Test Suite for Agent F
Validates:
1. Asynchronous Bluetooth Device Polling:
   - refresh() returns instantly (< 5ms) from cached state
   - Background thread runs and updates devices
2. Instant Socket Handshake:
   - get_cached_loopback_devices() returns instantly (< 1ms) without blocking on CoreAudio
3. Push Events on Device State Change:
   - /api/audio_outputs/configure emits audio_outputs_updated with required schema:
     { id, name, enabled, volume, mute, offset_ms, state, last_error, underruns, verification_status }
4. Hands-Free filtering & Loopback source tagging:
   - Telephony / Hands-free nodes excluded from outputs
   - Windows default loopback source tagged
"""

import time
import json
import unittest
from bluetooth_manager import bluetooth_mgr, is_clean_playback_endpoint
from audio_outputs import engine as output_engine
from server import app, socketio, get_cached_loopback_devices

class TestControlBackend(unittest.TestCase):

    def test_01_bluetooth_refresh_instant(self):
        """Verifies bluetooth_mgr.refresh() executes in < 5ms without blocking."""
        t0 = time.perf_counter()
        state = bluetooth_mgr.refresh()
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        print(f"\n[Test 1] bluetooth_mgr.refresh() execution time: {elapsed_ms:.3f} ms")
        self.assertLess(elapsed_ms, 5.0, f"refresh() took {elapsed_ms}ms, expected < 5ms")
        self.assertIn("paired_devices", state)
        self.assertIn("audio_endpoints", state)

        # Also test refresh(force=True) returns instantly (< 5ms)
        t0 = time.perf_counter()
        forced_state = bluetooth_mgr.refresh(force=True)
        forced_elapsed_ms = (time.perf_counter() - t0) * 1000.0
        print(f"[Test 1] bluetooth_mgr.refresh(force=True) execution time: {forced_elapsed_ms:.3f} ms")
        self.assertLess(forced_elapsed_ms, 5.0, f"refresh(force=True) took {forced_elapsed_ms}ms, expected < 5ms")

    def test_02_loopback_devices_cache_instant(self):
        """Verifies loopback device query returns instantly (< 1ms)."""
        t0 = time.perf_counter()
        devs = get_cached_loopback_devices()
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        print(f"[Test 2] get_cached_loopback_devices() execution time: {elapsed_ms:.3f} ms (devs: {len(devs)})")
        self.assertLess(elapsed_ms, 1.0, f"get_cached_loopback_devices() took {elapsed_ms}ms, expected < 1ms")

    def test_03_handsfree_filtering_and_loopback_tagging(self):
        """Verifies Hands-Free / Headset devices are filtered and loopback source is tagged."""
        self.assertFalse(is_clean_playback_endpoint("Headset (ZEB-DUKE PRO Hands-Free AG Audio)"))
        self.assertFalse(is_clean_playback_endpoint("Headset (JBL Tune 520BT)"))
        self.assertFalse(is_clean_playback_endpoint("Microphone Array (Intel Smart Sound)"))
        self.assertTrue(is_clean_playback_endpoint("Headphones (ZEB-DUKE PRO)"))
        self.assertTrue(is_clean_playback_endpoint("Speaker (2- Realtek(R) Audio)"))

        devices = output_engine.devices()
        print(f"[Test 3] Output endpoints count: {len(devices)}")
        for d in devices:
            name_lower = d["name"].lower()
            self.assertNotIn("hands-free", name_lower)
            self.assertNotIn("handsfree", name_lower)
            self.assertNotIn("headset", name_lower)
            self.assertIn("is_loopback_source", d)
            self.assertIn("is_aux_coupled", d)
            if d.get("is_loopback_source"):
                print(f"  [Loopback Source Tagged] {d['name']}")

    def test_04_configure_emits_audio_outputs_updated(self):
        """Verifies /api/audio_outputs/configure broadcasts audio_outputs_updated with exact schema."""
        test_client = app.test_client()
        socket_client = socketio.test_client(app)

        devices = output_engine.devices()
        target_id = devices[0]["id"] if devices else "test:0:dev"

        # Listen for emitted events
        received_events = []

        response = test_client.post(
            "/api/audio_outputs/configure",
            data=json.dumps({"id": target_id, "offset_ms": 120.0, "volume": 0.75, "muted": False}),
            content_type="application/json"
        )
        self.assertEqual(response.status_code, 200)

        # Inspect socketio events received
        events = socket_client.get_received()
        update_events = [e for e in events if e.get("name") == "audio_outputs_updated"]
        print(f"[Test 4] Received {len(update_events)} 'audio_outputs_updated' event(s)")
        self.assertGreaterEqual(len(update_events), 1, "Must emit 'audio_outputs_updated'")

        event_data = update_events[0]["args"][0]
        self.assertIn("devices", event_data)
        dev_list = event_data["devices"]
        self.assertGreaterEqual(len(dev_list), 1)

        # Verify exact required fields on every device in the snapshot:
        # { id, name, enabled, volume, mute, offset_ms, state, last_error, underruns, verification_status }
        required_fields = [
            "id", "name", "enabled", "volume", "mute",
            "offset_ms", "state", "last_error", "underruns", "verification_status"
        ]
        target_found = False
        for dev in dev_list:
            for field in required_fields:
                self.assertIn(field, dev, f"Device missing required field '{field}': {dev}")
            if dev["id"] == target_id:
                target_found = True
                self.assertEqual(dev["offset_ms"], 120.0)
                self.assertEqual(dev["volume"], 0.75)
                self.assertEqual(dev["mute"], False)
                print(f"  [PASS] Device snapshot matches required schema: {dev}")

        self.assertTrue(target_found, "Configured device not found in emitted device list")
        socket_client.disconnect()

if __name__ == "__main__":
    unittest.main()
