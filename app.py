import os
import socket

from flask import Flask, jsonify, render_template, request

from command_executor import execute_command

app = Flask(__name__)


# =========================================================
# HOME / REMOTE UI
# =========================================================

@app.route("/")
def home():
    return render_template("remote.html")


# =========================================================
# CONNECTION STATUS
# =========================================================

@app.route("/status")
def status():
    hostname = socket.gethostname()

    return jsonify({
        "status": "connected",
        "hostname": hostname
    })


# =========================================================
# REMOTE CONTROL
# =========================================================

@app.route("/control", methods=["POST"])
def control():
    data = request.get_json(silent=True)
    if data is None:
        return jsonify({
            "success": False,
            "message": "Invalid JSON payload"
        }), 400

    result, status_code = execute_command(data)
    return jsonify(result), status_code


# =========================================================
# START SERVER
# =========================================================

if __name__ == "__main__":
    host = os.environ.get("LAPTOP_REMOTE_HOST", "127.0.0.1")
    port = 5000

    print("=" * 50)
    print("       LAPTOP REMOTE V2 (LOCAL TEST MODE)")
    print("=" * 50)
    print(f"Listening: http://{host}:{port}")
    print("Debug mode: OFF")
    print("=" * 50)

    app.run(
        host=host,
        port=port,
        debug=False
    )