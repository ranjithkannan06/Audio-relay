import sys
import io
import time
import threading
import requests

# Ensure UTF-8 output on Windows consoles
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8")

from server import (
    start_server,
    start_live_stream,
    stop_live_stream,
    broadcast_play,
    broadcast_pause,
    broadcast_stop,
    get_local_ips,
    get_available_loopback_devices,
    set_active_audio_device,
    connected_devices,
    playback_state,
    streaming_state,
)

SERVER_PORT = 5000

def wait_for_server(port=SERVER_PORT, timeout=5.0):
    """Wait until the server is actively responding on localhost."""
    start = time.time()
    url = f"http://127.0.0.1:{port}/api/info"
    while time.time() - start < timeout:
        try:
            r = requests.get(url, timeout=0.5)
            if r.status_code == 200:
                return True
        except Exception:
            time.sleep(0.1)
    return False

def print_qr_code(url):
    """Print ASCII QR Code for quick mobile scanning."""
    try:
        import qrcode
        qr = qrcode.QRCode(border=1)
        qr.add_data(url)
        f = io.StringIO()
        qr.print_ascii(out=f, invert=True)
        print(f.getvalue())
    except Exception:
        pass

def print_banner(local_ips, port=SERVER_PORT):
    print("\n" + "=" * 68)
    print("         🎵  SyncSpeaker — Live Audio Relay & Synchronizer  🎵")
    print("=" * 68)
    print(" [✓] Server is actively running and ready for connections!\n")

    # Audio source telemetry
    devices = get_available_loopback_devices()
    active_name = streaming_state.get("device_name") or "Auto-Detecting"
    print(" 🔴 LIVE LAPTOP AUDIO STREAM: ACTIVE!")
    print(f"     Active Audio Capture Source: '{active_name}'")
    print("     Whatever plays on your laptop (YouTube, Spotify, etc.)")
    print("     will stream live to all connected devices in real time!\n")

    # Campus Wi-Fi / AP Isolation detection
    has_campus_ip = any(ip.startswith("10.") for ip in local_ips)
    if has_campus_ip:
        print(" ⚠️  CAMPUS / COLLEGE WI-FI DETECTED:")
        print("     College networks often block phones from talking to laptops (AP Isolation).")
        print("     👉 QUICK FIX: Turn on Mobile Hotspot on your phone and connect laptop to it,")
        print("        OR turn on Windows Mobile Hotspot and connect phone to it!\n")

    print(" 📱 CONNECT CLIENT DEVICES (Phones / Tablets / Laptops):")
    print("     Make sure devices are on the SAME network / hotspot,")
    print("     then open ANY of these links in their browser:\n")
    for ip in local_ips:
        link = f"http://{ip}:{port}"
        print(f"     👉  {link}")
    
    primary_link = f"http://{local_ips[0]}:{port}"
    print("\n 📷 SCAN WITH PHONE CAMERA TO OPEN INSTANTLY:")
    print_qr_code(primary_link)

    print(" 💻 ON THIS HOST LAPTOP:")
    print(f"     👉  http://localhost:{port}")
    print("=" * 68)
    print(" 🎛️  AVAILABLE AUDIO SOURCES (Loopback Capture):")
    print(f"     [auto] ⚡ Auto-Detect active sound (Active: '{active_name}')")
    for idx, d in enumerate(devices, 1):
        def_tag = " [Default Speaker]" if d.get("is_default") else ""
        print(f"     [{idx}]    {d['name']}{def_tag}")
    print("=" * 68)
    print(" ⌨️  TERMINAL COMMANDS:")
    print("     [ENTER] or [l]  : Toggle LIVE LAPTOP AUDIO STREAM (on/off)")
    print("     [a] or [device] : Switch Host Audio Capture Device")
    print("     [p]             : Switch to sample audio file broadcast")
    print("     [s]             : Stop all playback and streaming")
    print("     [d]             : List connected devices & live VU signal meter")
    print("     [q]             : Shut down server")
    print("=" * 68 + "\n")

def list_devices():
    """Print connected devices and real-time audio VU meter."""
    print("\n--- Connected Devices ---")
    if not connected_devices:
        print("  No client devices connected yet. Open the URL on a phone to connect.")
    else:
        for idx, (sid, dev) in enumerate(connected_devices.items(), 1):
            print(f"  {idx}. {dev.get('name', 'Device')} | OS: {dev.get('os', 'Unknown')} | IP: {dev.get('ip', 'Unknown')} | Latency: {dev.get('latency', 'N/A')}")
    
    is_streaming = streaming_state.get('is_streaming', False)
    active_dev = streaming_state.get('device_name', 'None')
    peak = streaming_state.get('peak_level', 0.0)
    bars = int(min(1.0, peak * 2.0) * 15)
    vu_bar = "▰" * bars + "▱" * (15 - bars)
    pct = int(min(100, peak * 120))

    print(f"\nLive Stream Status : {'🔴 ACTIVE' if is_streaming else '⚪ Inactive'}")
    print(f"Active Audio Source: '{active_dev}'")
    if is_streaming:
        if peak > 0.005:
            print(f"Live Audio Signal  : [{vu_bar}] {pct}% [SOUND DETECTED 🔊]")
        else:
            print(f"Live Audio Signal  : [{vu_bar}] 0% (Silent — play YouTube/sound on laptop, or press 'a' to switch device)")
    print("-------------------------\n")

def switch_audio_source_interactive():
    """Interactive prompt to select audio source."""
    devices = get_available_loopback_devices()
    print("\nSelect Host Audio Capture Source:")
    print("  [0] auto  : ⚡ Auto-Detect active sound automatically")
    for idx, d in enumerate(devices, 1):
        def_tag = " [Default Speaker]" if d.get("is_default") else ""
        print(f"  [{idx}] {d['name']}{def_tag}")

    try:
        choice = input("\nEnter source number (0 for auto): ").strip()
        if choice in ["0", "auto", "a"]:
            set_active_audio_device("auto")
            print("✓ Set host audio source to: Auto-Detect")
        else:
            try:
                num = int(choice)
                if 1 <= num <= len(devices):
                    target = devices[num - 1]["name"]
                    set_active_audio_device(target)
                    print(f"✓ Switched host audio capture to: '{target}'")
                else:
                    print("Invalid device number.")
            except ValueError:
                print("Invalid input.")
    except Exception as e:
        print(f"Error selecting audio device: {e}")
    print()

def main():
    # 1. Start the server in background daemon thread
    server_thread = threading.Thread(target=lambda: start_server(SERVER_PORT), daemon=True)
    server_thread.start()

    # 2. Verify server started
    if not wait_for_server(SERVER_PORT, timeout=5.0):
        print(f"[Error] SyncSpeaker server failed to start on port {SERVER_PORT}!")
        print("Please verify that port 5000 is not already in use by another application.")
        sys.exit(1)

    # 3. Print connection details
    local_ips = get_local_ips()
    print_banner(local_ips, SERVER_PORT)

    # 4. Automatically start live stream so user gets live laptop sound right away
    start_live_stream()

    # 5. Interactive command loop
    try:
        while True:
            cmd = input("SyncSpeaker> ").strip().lower()

            if cmd in ["", "l", "live", "stream"]:
                if streaming_state.get("is_streaming", False):
                    print("Stopping Live Laptop Audio Stream...")
                    stop_live_stream()
                else:
                    print("🔴 Starting LIVE LAPTOP AUDIO STREAM...")
                    print("Whatever plays on your laptop (YouTube, Spotify, etc.) will stream to all devices!")
                    start_live_stream()

            elif cmd in ["a", "device", "audio", "mic", "source"]:
                switch_audio_source_interactive()

            elif cmd in ["p", "play", "pause"]:
                if playback_state.get("is_playing", False):
                    print("Pausing playback on all connected devices...")
                    broadcast_pause()
                else:
                    print("Broadcasting synchronized play to all connected devices...")
                    broadcast_play("audio/sample.wav", start_delay=0.3)

            elif cmd in ["s", "stop"]:
                print("Stopping all playback and streaming across devices...")
                broadcast_stop()

            elif cmd in ["d", "devices", "status", "level"]:
                list_devices()

            elif cmd in ["q", "quit", "exit"]:
                print("Shutting down SyncSpeaker server...")
                broadcast_stop()
                break

            elif cmd in ["h", "help"]:
                print("Available commands:")
                print("  [ENTER/l] Toggle live laptop audio stream")
                print("  [a]       Select/switch audio capture source (Realtek, FxSound, Auto)")
                print("  [p]       Play / pause synchronized sample audio file")
                print("  [s]       Stop all playback and streaming")
                print("  [d]       List connected devices and live VU audio level")
                print("  [q]       Shut down server cleanly")

            else:
                print(f"Unknown command: '{cmd}'. Press ENTER to toggle live stream, 'a' for audio device, 'd' for status, 'q' to quit.")

    except (EOFError, KeyboardInterrupt):
        print("\nNon-interactive session. Server will remain active. Press Ctrl+C to stop.")
        while True:
            try:
                time.sleep(1)
            except KeyboardInterrupt:
                print("\nShutting down SyncSpeaker server...")
                break

if __name__ == "__main__":
    main()