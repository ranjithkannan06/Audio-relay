# SyncSpeaker — Setup and Connection Guide

SyncSpeaker synchronizes audio playback from a host machine (server) to multiple client devices (phones, tablets, laptops) simultaneously over WiFi.

---

## 📋 Prerequisites

Make sure you have Node.js and Python installed. Install the Python dependencies:

```bash
cd web_server/server
pip install -r requirements.txt
```

---

## 🚀 Running the Server

1. Run the main server script:
   ```bash
   python main.py
   ```
2. The server will start a web host on **port 5000** and listen for client connections.

---

## 📱 How to Connect Devices

### Step 1: Find your Host Machine IP Address
Open a terminal/command prompt and run:
* **Windows**: `ipconfig`
* **macOS / Linux**: `ifconfig` or `ip a`

Look for your IPv4 address (e.g., `192.168.1.100`).

### Step 2: Connect Clients (Phones / Tablets / Laptops)
* **Local Web Dashboard**: Open `http://localhost:5000` in the browser on your host machine.
* **Other Devices on the Same Network**:
  1. Open a browser on your phone/tablet/laptop.
  2. Navigate to `http://<your-host-ip>:5000` (e.g., `http://192.168.1.100:5000`).
  3. If using the Vercel deployed URL (e.g., `https://audiorelay.vercel.app`), go to **Settings** in the sidebar.
  4. Under **WebSocket Address**, enter `http://<your-host-ip>:5000` and click **Save Settings**.
  5. The connection status indicator in the top right will change to **Connected** (Green dot), and you'll see your device appear in the **Connected Devices** grid.

---

## 🎵 Broadcasting Audio

1. Ensure all your client devices show **Connected** on the dashboard.
2. In the terminal where the server is running, press **ENTER**.
3. The server will play local audio and immediately broadcast a play command to all connected devices to start playing `audio/sample.wav` synchronously!
