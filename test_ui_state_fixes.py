"""
Verification suite for Agent F (ui-state):
1. Bluetooth ghost connection filtering (is_connected strictly tied to active present Render AudioEndpoint)
2. Server-side COM initialization in configure handler
3. Route POST /api/audio_outputs/reset
4. Non-tainting isolated device errors
"""

import json
import time
import pytest
from bluetooth_manager import bluetooth_mgr
from server import app, enrich_state_with_verification
from audio_outputs import engine as output_engine


def test_bluetooth_ghost_connections_filtered():
    print("\n--- Testing Bluetooth Ghost Connection Filtering ---")
    bluetooth_mgr.wait_initial(10.0)
    state = bluetooth_mgr.get_state()
    paired = state["paired_devices"]
    endpoints = state["audio_endpoints"]
    active_endpoints = [
        (e.get("name") or "").lower()
        for e in endpoints
        if e.get("present") and e.get("status") == "OK"
    ]

    print(f"Discovered {len(paired)} paired devices, {len(endpoints)} audio endpoints.")
    print(f"Active render endpoints: {active_endpoints}")

    assert len(paired) > 0, "Expected paired devices to be discovered."

    for d in paired:
        name = d["name"]
        is_conn = d["is_connected"]
        status_txt = d["status_text"]

        # Check if device physically matches an active render endpoint
        ep_name = (d.get("audio_endpoint_name") or "").lower()
        has_active_ep = False
        if ep_name and any(ep_name in an or an in ep_name for an in active_endpoints):
            has_active_ep = True
        elif any(name.lower() in an for an in active_endpoints):
            has_active_ep = True

        if not has_active_ep:
            assert is_conn is False, f"Ghost connection detected! {name} marked connected without active AudioEndpoint."
            assert status_txt == "Disconnected", f"Expected Disconnected for {name}, got {status_txt}"
            print(f"  [PASS] Ghost device correctly marked Disconnected: {name}")
        else:
            assert is_conn is True, f"Active device {name} should be marked connected."
            assert status_txt == "Connected", f"Expected Connected for {name}, got {status_txt}"
            print(f"  [PASS] Truly connected device marked Connected: {name}")


def test_server_reset_route():
    print("\n--- Testing POST /api/audio_outputs/reset ---")
    client = app.test_client()

    # Get initial outputs
    res = client.get("/api/audio_outputs")
    assert res.status_code == 200
    data = res.get_json()
    devices = data.get("devices", [])
    assert len(devices) > 0, "No audio outputs found."

    test_dev = devices[0]["id"]
    print(f"Testing reset on device: {test_dev}")

    # Call reset
    reset_res = client.post("/api/audio_outputs/reset", json={"id": test_dev})
    assert reset_res.status_code == 200, f"Reset endpoint failed: {reset_res.status_code}"
    reset_data = reset_res.get_json()
    assert "devices" in reset_data, "Reset response missing devices snapshot."
    assert "verification" in reset_data, "Reset response missing verification metadata."
    print("  [PASS] POST /api/audio_outputs/reset successfully returned updated state.")


def test_server_configure_com_and_error_isolation():
    print("\n--- Testing COM & Error Isolation in api_audio_outputs_configure ---")
    client = app.test_client()

    res = client.get("/api/audio_outputs")
    devices = res.get_json().get("devices", [])
    assert len(devices) > 0

    target_id = devices[0]["id"]

    # Toggle configure request (verifying COM initialization doesn't throw)
    cfg_res = client.post("/api/audio_outputs/configure", json={
        "id": target_id,
        "selected": True,
        "volume": 0.85
    })
    assert cfg_res.status_code == 200
    cfg_data = cfg_res.get_json()
    assert "devices" in cfg_data

    # Verify that if an artificial error was present on a playing or unselected device,
    # it does not taint the global state errors
    mock_state = {
        "devices": [
            {"id": "dev1", "name": "Device 1", "state": "playing", "selected": True, "error": "Old transient error"},
            {"id": "dev2", "name": "Device 2", "state": "stopped", "selected": False, "error": "Old stopped error"},
            {"id": "dev3", "name": "Device 3", "state": "stopped", "selected": True, "error": "Active failure"}
        ],
        "errors": {"dev1": "Old transient error", "dev2": "Old stopped error", "dev3": "Active failure"}
    }
    enriched = enrich_state_with_verification(mock_state)

    # dev1 is playing, error must be cleared
    dev1 = next(d for d in enriched["devices"] if d["id"] == "dev1")
    assert dev1["error"] is None, "Playing device should have error cleared."

    # dev2 is not selected, error must be cleared
    dev2 = next(d for d in enriched["devices"] if d["id"] == "dev2")
    assert dev2["error"] is None, "Deselected device should not carry active error."

    # dev3 is selected and stopped with error, so error is active
    dev3 = next(d for d in enriched["devices"] if d["id"] == "dev3")
    assert dev3["error"] == "Active failure", "Failing selected device should report error."

    # global errors dictionary only contains active failing devices
    assert "dev1" not in enriched["errors"], "dev1 must not taint global errors"
    assert "dev2" not in enriched["errors"], "dev2 must not taint global errors"
    assert enriched["errors"].get("dev3") == "Active failure"
    print("  [PASS] Error isolation strictly confirmed. Resolved/inactive errors do not taint global state.")


if __name__ == "__main__":
    test_bluetooth_ghost_connections_filtered()
    test_server_reset_route()
    test_server_configure_com_and_error_isolation()
    print("\nALL BACKEND & UI-STATE TESTS PASSED!")
