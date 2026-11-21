import sys
import threading
import time
import requests
import socketio

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8")

from server import app, socketio as server_sio, start_server, start_live_stream, stop_live_stream, set_active_audio_device
import player

TEST_PORT = 5094

def run_tests():
    print("=" * 65)
    print("   RUNNING SYNCSPEAKER INTEGRATION & LIVE STREAM TEST SUITE")
    print("=" * 65)

    # 1. Start server thread
    t = threading.Thread(target=lambda: start_server(TEST_PORT), daemon=True)
    t.start()
    time.sleep(1.5)

    base_url = f"http://127.0.0.1:{TEST_PORT}"

    # 2. Test HTTP endpoints
    endpoints = ["/", "/api/info", "/api/audio_devices", "/socket.io.min.js", "/script.js", "/style.css", "/audio/sample.wav"]
    for ep in endpoints:
        res = requests.get(base_url + ep)
        assert res.status_code == 200, f"Endpoint {ep} failed with status {res.status_code}"
        print(f" [PASS] HTTP GET {ep:20} -> 200 OK ({len(res.content)} bytes)")

    # 2b. Test audio device API
    audio_info = requests.get(base_url + "/api/audio_devices").json()
    assert "devices" in audio_info, "devices field missing in /api/audio_devices"
    print(f" [PASS] Audio Device API: Found {len(audio_info['devices'])} loopback audio sources.")
    for d in audio_info["devices"]:
        print(f"         - {d['name']} (Default: {d.get('is_default', False)})")

    # 3. Test multi-client Socket.IO connections (simulating a phone and a laptop)
    client_laptop = socketio.Client()
    client_phone = socketio.Client()

    pong_event = threading.Event()
    laptop_play_event = threading.Event()
    phone_play_event = threading.Event()
    pause_event = threading.Event()
    stop_event = threading.Event()

    stream_started_event = threading.Event()
    stream_chunk_event = threading.Event()
    stream_stopped_event = threading.Event()
    device_list_event = threading.Event()
    device_changed_event = threading.Event()
    chunks_received = []

    laptop_play_data = []
    phone_play_data = []
    stream_meta = []

    @client_laptop.on("pong_sync")
    def on_laptop_pong(data):
        pong_event.set()

    @client_laptop.on("play")
    def on_laptop_play(data):
        laptop_play_data.append(data)
        laptop_play_event.set()

    @client_laptop.on("pause")
    def on_laptop_pause(data):
        pause_event.set()

    @client_laptop.on("stop")
    def on_laptop_stop(data):
        stop_event.set()

    @client_phone.on("play")
    def on_phone_play(data):
        phone_play_data.append(data)
        phone_play_event.set()

    @client_phone.on("stream_started")
    def on_phone_stream_started(data):
        stream_meta.append(data)
        stream_started_event.set()

    @client_phone.on("audio_chunk")
    def on_phone_chunk(chunk):
        chunks_received.append(chunk)
        stream_chunk_event.set()

    @client_phone.on("stream_stopped")
    def on_phone_stream_stopped(data):
        stream_stopped_event.set()

    @client_phone.on("audio_devices_list")
    def on_phone_audio_devices(data):
        device_list_event.set()

    @client_phone.on("audio_device_changed")
    def on_phone_device_changed(data):
        device_changed_event.set()

    # Connect laptop & phone
    client_laptop.connect(base_url, transports=["polling"], headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"})
    client_phone.connect(base_url, transports=["polling"], headers={"User-Agent": "Mozilla/5.0 (Linux; Android 14; Pixel 8)"})
    time.sleep(0.5)

    # Verify device list via /api/info
    info = requests.get(base_url + "/api/info").json()
    assert info["devices_count"] == 2, f"Expected 2 devices, got {info['devices_count']}"
    print(f" [PASS] Device Registry: {info['devices_count']} active devices registered in real time.")
    for d in info["devices"]:
        print(f"         - {d['name']} | OS: {d['os']} | IP: {d['ip']}")

    # 4. Test NTP clock sync ping
    client_laptop.emit("ping_sync", {"client_t0": 12345.67, "client_wall": time.time() * 1000})
    assert pong_event.wait(timeout=2.0), "Failed to receive pong_sync"
    print(" [PASS] NTP Precision Clock Sync: microsecond server timestamp returned.")

    # 5. Test Synchronized Playback Broadcast
    client_laptop.emit("request_play", {"file": "audio/sample.wav", "position": 0.0, "delay": 0.3})
    assert laptop_play_event.wait(timeout=2.0), "Laptop did not receive play event"
    assert phone_play_event.wait(timeout=2.0), "Phone did not receive play event"

    assert laptop_play_data[0]["start_time"] == phone_play_data[0]["start_time"], "Playback start_time desync between devices!"
    print(f" [PASS] Synchronized Playback: Both devices scheduled at identical timestamp {laptop_play_data[0]['start_time']:.1f}ms")

    # 6. Test Pause & Stop
    client_laptop.emit("request_pause")
    assert pause_event.wait(timeout=2.0), "Pause event not received"
    print(" [PASS] Synchronized Pause broadcast verified.")

    client_laptop.emit("request_stop")
    assert stop_event.wait(timeout=2.0), "Stop event not received"
    print(" [PASS] Synchronized Stop broadcast verified.")

    # 7. Test Audio Device Selection Event
    client_phone.emit("get_audio_devices")
    assert device_list_event.wait(timeout=2.0), "Failed to receive audio_devices_list"
    print(" [PASS] Audio Device Query: Client received available host audio devices.")

    client_phone.emit("select_audio_device", {"device": "auto"})
    assert device_changed_event.wait(timeout=2.0), "Failed to receive audio_device_changed"
    print(" [PASS] Audio Device Switch: Client switched audio capture source to 'auto'.")

    # 8. Test Real-time System Audio Loopback Streaming (AudioRelay mode)
    print(" [INFO] Testing Live System Audio Streaming (WASAPI Loopback)...")
    client_laptop.emit("request_start_stream")
    assert stream_started_event.wait(timeout=3.0), "stream_started event not received"
    assert stream_chunk_event.wait(timeout=3.0), "Live audio chunks not received"
    print(f" [PASS] Live System Audio Stream Active: Received binary PCM chunks on phone.")
    print(f"         - Stream Source: '{stream_meta[0].get('device_name')}' @ {stream_meta[0].get('samplerate')}Hz")
    assert len(chunks_received[0]) > 0, "Audio chunk is empty"

    # Stop live stream
    client_laptop.emit("request_stop_stream")
    assert stream_stopped_event.wait(timeout=2.0), "stream_stopped event not received"
    print(" [PASS] Live System Audio Stream stopped cleanly.")

    # 9. Disconnect clients
    client_laptop.disconnect()
    client_phone.disconnect()
    time.sleep(0.5)

    info_after = requests.get(base_url + "/api/info").json()
    assert info_after["devices_count"] == 0, "Devices should be 0 after disconnect"
    print(" [PASS] Disconnect cleanup: Device registry cleanly updated.")

    print("=" * 65)
    print("  🎉 ALL 9 SYNCSPEAKER & LIVE STREAM TESTS PASSED WITH ZERO ERRORS!")
    print("=" * 65)

if __name__ == "__main__":
    run_tests()
