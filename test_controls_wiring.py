"""Focused validation script for Agent B (controls-wiring)."""
import json
import os
import sys

def test_controls_wiring():
    # 1. Verify JS file syntax and presence of key controls
    with open("web/script.js", "r", encoding="utf-8") as f:
        js = f.read()

    assert "formatDeviceLatencyBadge" in js, "formatDeviceLatencyBadge missing from script.js"
    assert "Acoustic calibrated" in js, "Acoustic calibrated label missing"
    assert "Driver reported" in js, "Driver reported label missing"
    assert "handleSoloToggle" in js, "handleSoloToggle missing from script.js"
    assert "output-volume-input" in js, "output-volume-input missing from script.js"
    assert "Solo (Mutes other outputs)" in js, "Solo tooltip/badge missing"
    assert "output-solo" in js, "output-solo class missing"
    assert "STATE.soloDeviceId" in js, "STATE.soloDeviceId tracking missing"

    # Verify CSS contains required solo and volume styles
    with open("web/style.css", "r", encoding="utf-8") as f:
        css = f.read()
    assert ".output-solo" in css, ".output-solo styling missing from style.css"
    assert ".solo-badge" in css, ".solo-badge styling missing from style.css"
    assert ".output-volume-input" in css, ".output-volume-input styling missing from style.css"

    # 2. Test server.py routes and state enrichment
    from server import app, enrich_state_with_verification, load_latency_calibration

    # Test latency calibration loader
    calib = load_latency_calibration()
    assert calib is not None, "Failed to load latency_calibration_results.json"
    assert "devices" in calib, "Missing devices in calibration data"

    # Test device enrichment with acoustic calibration
    sample_state = {
        "devices": [
            {"id": "14", "name": "Speaker (2- Realtek(R) Audio)", "category": "Internal speakers", "latency": {"current_ms": 331.48, "status": "Good"}},
            {"id": "99", "name": "Uncalibrated Headphones", "category": "Bluetooth", "latency": {"current_ms": 45.0, "status": "Excellent"}}
        ]
    }
    enriched = enrich_state_with_verification(sample_state)
    dev0 = enriched["devices"][0]
    dev1 = enriched["devices"][1]

    assert dev0["acoustic_calibrated"] is True, "Speaker (2- Realtek(R) Audio) should be marked acoustic_calibrated=True"
    assert dev0["acoustic_latency_ms"] == 331.48, f"Expected 331.48 ms, got {dev0.get('acoustic_latency_ms')}"
    assert dev1["acoustic_calibrated"] is False, "Uncalibrated device should have acoustic_calibrated=False"

    # Test Flask test client routes
    with app.test_client() as client:
        # Test calibration JSON route
        res = client.get("/latency_calibration_results.json")
        assert res.status_code == 200, f"/latency_calibration_results.json returned {res.status_code}"
        data = json.loads(res.data)
        assert "devices" in data, "Invalid calibration JSON payload"

        # Test calibrate play endpoint
        res = client.post("/api/latency/calibrate/play", json={"target": 14})
        assert res.status_code == 200, f"/api/latency/calibrate/play returned {res.status_code}"
        res_data = json.loads(res.data)
        assert res_data.get("success") is True, "api_calibrate_play returned success=False"

        # Test audio outputs configure payload
        res = client.post("/api/audio_outputs/configure", json={"id": "14", "volume": 0.85, "offset_ms": 120.0})
        assert res.status_code == 200, f"/api/audio_outputs/configure returned {res.status_code}"

    print("ALL TESTS PASSED SUCCESSFULLY!")

if __name__ == "__main__":
    test_controls_wiring()
