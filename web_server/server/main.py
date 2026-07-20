from threading import Thread
from server import start_server, socketio
from player import play_audio

if __name__ == "__main__":
    # Start the web server in a background thread
    Thread(target=start_server, daemon=True).start()

    print("\n" + "="*50)
    print("SyncSpeaker Server Started successfully!")
    print("Web dashboard: http://localhost:5000")
    print("="*50 + "\n")

    try:
        input("Press ENTER to trigger and play audio on all connected devices...\n")
    except (EOFError, KeyboardInterrupt):
        print("Non-interactive mode. Server will remain running. Press Ctrl+C in terminal to stop.")
        # If run non-interactively, wait forever so the server stays active
        import time
        while True:
            time.sleep(1)

    print("Playing local audio...")
    try:
        play_audio("sample1.wav")
    except Exception as e:
        print(f"Could not play local audio (e.g. no audio device or player.py error): {e}")

    print("Broadcasting play command to all connected clients...")
    socketio.emit("play", {
        "file": "audio/sample.wav"
    })
    print("Broadcast play sent successfully!")

    # Keep main thread alive
    while True:
        try:
            import time
            time.sleep(1)
        except KeyboardInterrupt:
            print("\nShutting down SyncSpeaker server...")
            break