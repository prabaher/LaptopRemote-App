# Laptop Remote

A lightweight remote-control system for a Windows laptop. It supports a
local-only Flask test server and authenticated cross-network WebRTC DataChannel
control (with WebSocket signaling designed for Render).

## Features

- Media controls: play/pause, previous track, next track, and volume up/down
- Keyboard arrow controls
- Mouse touchpad, directional nudges, left/right/double click, and scrolling
- Minimize all windows, restore windows, and Alt+Tab
- QR code + one-time PIN device pairing
- Authenticated WebRTC DataChannel transport (no screen, video, or audio streaming)
- Device management (list, revoke, remove all) and automatic reconnection

## Requirements

- Windows (for the laptop agent)
- Python 3.9 or newer

## Setup

1. Create and activate a virtual environment:

   ```powershell
   python -m venv .venv
   .\.venv\Scripts\Activate.ps1
   ```

2. Install dependencies:

   ```powershell
   pip install -r requirements.txt
   ```

## Pairing Workflow (QR + PIN)

### Option A: Windows System Tray (Recommended)

Run the Windows background tray application:

```powershell
$env:SIGNALING_URL = "wss://your-signaling-service.onrender.com"
python tray_app.py
```

If `SIGNALING_URL` is not set, the tray app prompts once and saves it in
`%APPDATA%\LaptopRemote\config.json`. A single-instance lock
(`%APPDATA%\LaptopRemote\agent.lock`) prevents duplicate instances.

Tray menu:
- **Start Remote Access** / **Stop Remote Access**
- **Show Status** (connection state, self-certifying `room_id`, device count)
- **Pair New Device** (displays temporary QR code and one-time 6-digit PIN)
- **Manage Paired Devices** (list, revoke, or remove all devices)
- **Exit** (graceful shutdown)

### Option B: CLI Mode

1. Start the signaling server locally (or use your Render WSS URL):

   ```powershell
   python signaling_server.py
   ```

2. Start the Windows agent in pairing mode (no `ROOM_ID` env var needed; the
   agent derives its self-certifying `room_id` from its Ed25519 host key):

   ```powershell
   $env:SIGNALING_URL = "ws://127.0.0.1:8765"
   python webrtc_agent.py --pair
   ```

   The console displays a QR code, the QR JSON payload (for browser testing),
   and a cryptographically random 6-digit one-time PIN (valid for 180 seconds,
   max 5 failed attempts).

3. In the client UI, paste/scan the QR payload and enter the 6-digit PIN, then
   click **Pair Device**.
4. Once paired, future connections use the stored `device_id` and
   `device_token` via **Connect WebRTC** without requiring a new PIN.

## Authentication Architecture

- **Self-Certifying Ed25519 Host Identity**:
  - On first run, each Windows installation generates an **Ed25519** keypair
    and persists the private key in `%APPDATA%\LaptopRemote\paired_devices.json`
    (`0o600` where supported). If missing or corrupted, a new keypair is safely
    generated without discarding paired devices (existing devices would need
    to re-pair to the new `room_id`).
  - The host's `room_id` is deterministically derived as
    `SHA256(host_pubkey_raw).hexdigest()[:32]`.
  - On every signaling connection, `signaling_server.py` issues a fresh
    30-second, single-use, connection-bound `challenge` nonce. The Windows
    agent signs `["laptop-remote-host-auth-v1", challenge, room_id]` with its
    Ed25519 private key. Multiple independent Windows installations operate in
    separate rooms without any shared secret or database.
- **QR + PIN Pairing Protocol**: Out-of-Band Authenticated Ephemeral ECDH
  (`P-256`) + `HKDF-SHA256` + `HMAC-SHA256` key confirmation + `AES-256-GCM`
  token wrapping.
- **Why this design**: Android WebView and browser `WebCrypto` natively provide
  `ECDH (P-256)`, `HKDF`, `HMAC-SHA256`, and `AES-GCM` without bundling
  third-party JS PAKE libraries (such as SPAKE2 or OPAQUE). Because the QR code
  delivers the host's ephemeral public key and `pairing_id` out-of-band, an
  eavesdropper cannot perform offline PIN guessing against captured traffic.
- **Signaling Authorization**: The Windows agent registers SHA-256 hashes of
  authorized tokens with `signaling_server.py`. Unauthenticated clients are
  rejected before SDP/ICE exchange.
- **DataChannel Defense-in-Depth**: `webrtc_agent.py` requires a DataChannel
  `auth` handshake and re-verifies both revocation and expiration before every
  command reaches `command_executor.py`.

## Token Lifecycle & Device Management

- **Storage**: Windows persists only SHA-256 token hashes in
  `%APPDATA%\LaptopRemote\paired_devices.json` (overridable via
  `LAPTOP_REMOTE_STORE_PATH`). Plaintext tokens are never stored on the Windows
  host or signaling server.
- **Expiration**: Tokens expire after 90 days by default.
- **CLI Device Management**:

  ```powershell
  python webrtc_agent.py --list-devices
  python webrtc_agent.py --revoke <DEVICE_ID>
  python webrtc_agent.py --remove-all-devices
  ```

## Security Assumptions & Known Limitations

- **Use WSS in production**: Signaling must run over `wss://` (TLS, provided
  by Render) in production. `WebCrypto` in browsers also requires a secure
  context (`https://` or `localhost`).
- **QR secrecy during pairing**: Anyone who photographs or intercepts the
  temporary QR payload *and* knows the PIN before pairing completes could
  claim the single-use pairing session.
- **Client token storage**: The browser test UI currently uses `localStorage`;
  Phase 5 (Capacitor Android app) will move client credentials to native
  Android Keystore/Preferences storage.
- **Windows session limits**: PyAutoGUI cannot interact with UAC prompts,
  elevated windows, or a locked/sleeping desktop.

## Local Testing & Automated Tests

Run all Phase 1, Phase 2, and Phase 3 tests:

```powershell
python -m unittest discover -s tests -v
```

Start the local-only Flask test server (`127.0.0.1:5000`, `debug=False`):

```powershell
python app.py
```

## Windows Packaging Preparation (PyInstaller)

`laptop_remote.spec` is prepared for future Windows `--noconsole` executable
packaging (`pyinstaller laptop_remote.spec`). Configuration and credentials are
stored under `%APPDATA%\LaptopRemote\` (`config.json`, `paired_devices.json`,
`agent.lock`) so the executable does not write to its installation directory.

## Project Structure

```text
.
├── app.py                        # Local Flask server (127.0.0.1:5000, debug=False)
├── agent_controller.py           # Background thread lifecycle controller
├── auth_manager.py               # Ed25519 host identity, pairing & DeviceStore
├── command_executor.py           # Validated PyAutoGUI command executor
├── instance_lock.py              # Single-instance OS file lock
├── rtc_config.py                 # Env-configurable STUN/TURN ICE settings
├── signaling_server.py           # Render-ready authorized WebSocket signaling
├── tray_app.py                   # Windows pystray background application
├── tray_ui.py                    # Tkinter dialogs (Status, QR+PIN, Devices)
├── webrtc_agent.py               # Windows asyncio WebRTC agent & device CLI
├── laptop_remote.spec            # PyInstaller --noconsole build spec
├── render.yaml                   # Render deployment blueprint (not yet deployed)
├── requirements.txt              # Full Python dependencies
├── requirements-signaling.txt    # Minimal dependencies for Render signaling
├── generate_qr.py                # Terminal QR code generator
├── tests/
│   ├── test_command_executor.py  # Phase 1 unit tests
│   ├── test_phase2_webrtc.py     # Phase 2 unit tests
│   ├── test_phase3_auth.py       # Phase 3 & 3.4 security tests
│   └── test_phase4_tray.py       # Phase 4 tray, lock & lifecycle tests
├── templates/
│   └── remote.html               # Remote-control page
└── static/
    ├── app.js                    # UI logic (WebRTC + local HTTP fallback)
    ├── webrtc_client.js          # WebCrypto pairing & WebRTC DataChannel client
    └── style.css                 # Interface styling
```
