from flask import Flask, send_from_directory, request
from flask_socketio import SocketIO, emit

app = Flask(__name__, static_folder="../web")
socketio = SocketIO(app, cors_allowed_origins="*", async_mode="threading")

# In-memory device registry
connected_devices = {}

@app.route("/")
def home():
    return send_from_directory("../web", "index.html")

@app.route("/<path:path>")
def files(path):
    return send_from_directory("../web", path)

@socketio.on("connect")
def connected():
    sid = request.sid
    user_agent = request.headers.get("User-Agent", "Unknown Device")
    
    # Identify OS
    os_name = "Unknown OS"
    if "Android" in user_agent:
        os_name = "Android"
    elif "iPhone" in user_agent or "iPad" in user_agent:
        os_name = "iOS"
    elif "Windows" in user_agent:
        os_name = "Windows"
    elif "Macintosh" in user_agent:
        os_name = "macOS"
    elif "Linux" in user_agent:
        os_name = "Linux"
        
    device_name = "Web Dashboard" if "Mozilla" in user_agent and not any(x in user_agent for x in ["Android", "iPhone", "iPad"]) else "Mobile Device"
    
    device = {
        "id": sid,
        "name": f"{device_name} ({sid[:4]})",
        "os": os_name,
        "latency": "15 ms",
        "status": "connected"
    }
    connected_devices[sid] = device
    print(f"Device Connected: {device['name']} [OS: {device['os']}]")
    
    # Broadcast connection to all clients
    emit("device_connected", {"device": device}, broadcast=True)
    # Send the active device registry to the new client
    emit("device_list", {"devices": list(connected_devices.values())})

@socketio.on("disconnect")
def disconnected():
    sid = request.sid
    if sid in connected_devices:
        device = connected_devices.pop(sid)
        print(f"Device Disconnected: {device['name']}")
        emit("device_disconnected", {"device_id": sid}, broadcast=True)

@socketio.on("ping_latency")
def handle_ping():
    emit("pong_latency")

def start_server():
    socketio.run(
        app,
        host="0.0.0.0",
        port=5000,
        debug=False,
    )