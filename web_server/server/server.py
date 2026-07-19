from flask import Flask, send_from_directory
from flask_socketio import SocketIO

app = Flask(__name__, static_folder="../web")

socketio = SocketIO(app, cors_allowed_origins="*")


@app.route("/")
def home():
    return send_from_directory("../web", "index.html")


@app.route("/<path:path>")
def files(path):
    return send_from_directory("../web", path)


@socketio.on("connect")
def connected():
    print("Phone Connected")


def start_server():
    socketio.run(
        app,
        host="0.0.0.0",
        port=5000,
        debug=False,
    )