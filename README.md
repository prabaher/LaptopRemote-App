# Laptop Remote

![Laptop Remote Logo](static/logo.png)

A secure, peer-to-peer remote-control system for controlling a Windows laptop from an Android phone over the internet — **without screen mirroring, video streaming, or audio streaming**.

Official Brand Palette (**NEON TEAL**): Black (`#010505`), Deep Teal (`#123232`), Dark Teal (`#184140`), Teal (`#266261`), Medium Teal (`#3F9D9D`), Neon Cyan (`#59DCDC`).

---

## Table of Contents
- [Features](#features)
- [Architecture Overview](#architecture-overview)
- [Technology Stack](#technology-stack)
- [How It Works](#how-it-works)
- [Android Installation](#android-installation)
- [Windows Agent Installation](#windows-agent-installation)
- [Device Pairing](#device-pairing)
- [Render Signaling Server Deployment](#render-signaling-server-deployment)
- [Security Architecture](#security-architecture)
- [Troubleshooting](#troubleshooting)
- [Known Limitations](#known-limitations)
- [Screenshots](#screenshots)
- [Roadmap](#roadmap)
- [Contributing](#contributing)
- [License](#license)

---

## Features
- **Touchpad & Mouse**: 1-finger relative movement, tap-to-click, 2-finger scroll, directional mouse nudges, left/right/double click.
- **Media & Volume**: Play/Pause, Next Track, Previous Track, Volume Up, Volume Down.
- **Window & Navigation**: Arrow keys, Minimize All (`Win+M`), Restore (`Win+Shift+M`), `Alt+Tab`.
- **Windows Power Controls**: Confirmation-protected Sleep, Restart, and Shut Down with duplicate-request and rate-limit protection.
- **Cross-Network Connectivity**: WebRTC DataChannel peer-to-peer communication with STUN discovery and optional TURN fallback.
- **Windows System Tray Agent**: Background runner (`pystray`) with single-instance lock, pairing dialog, device revocation, and signaling URL configuration.
- **Security-First Design**: QR + 6-digit PIN pairing, Ed25519 self-certifying host identity, Android Keystore AES-256-GCM credential encryption, and strict command allowlisting.

---

## Architecture Overview

```text
+-------------------+        WSS Signaling        +-----------------------+
|   Android App     | <-------------------------> |  Signaling Server     |
|  (Capacitor 6)    |   SDP / ICE / Challenge     |  (Render / WebSocket) |
+-------------------+                             +-----------------------+
         ^                                                    ^
         |            WebRTC DataChannel (DTLS/SCTP)          |
         +------------------- Direct P2P ---------------------+
                      (Authenticated Commands)                |
                                                              v
                                                  +-----------------------+
                                                  |  Windows Tray Agent   |
                                                  |  (aiortc + PyAutoGUI) |
                                                  +-----------------------+
```

- **Signaling Server (`signaling_server.py`)**: Forwards connection setup (`join`, `offer`, `answer`, `ice_candidate`, `pair_*`) and enforces host Ed25519 challenge-response + device token hash checks. Never sees remote-control commands or private keys.
- **Windows Agent (`webrtc_agent.py`, `tray_app.py`, `command_executor.py`)**: Runs in the Windows system tray, maintains a persistent Ed25519 host identity (`room_id = SHA256(host_pubkey)[:32]`), authenticates every DataChannel session, and dispatches allowlisted actions via `command_executor.py`.
- **Android Client (`templates/remote.html`, `static/`, `android/`)**: Vanilla HTML/CSS/JS wrapped in Capacitor 6 (`com.laptopremote.app`) with native ZXing QR scanning, Android Keystore AES-256-GCM storage, and native Android 12+ SplashScreen support.

---

## Technology Stack
- **Android**: Capacitor 6, Java (`SecureCredentialPlugin`, `QrScannerPlugin`), ZXing Android Embedded (`4.3.0`), `androidx.core:core-splashscreen`.
- **Frontend**: Vanilla HTML5, CSS3, JavaScript (no framework build step).
- **Windows Agent**: Python 3.12+, `aiortc`, `websockets`, `cryptography`, `PyAutoGUI`, `pystray`, `Pillow`, `qrcode`.
- **Signaling**: Python `websockets` + `cryptography` (deployed on Render).

---

## How It Works
1. **Host Identity**: On first run, the Windows agent generates an Ed25519 keypair and derives its deterministic `room_id`.
2. **Pairing**: Clicking **Pair New Device** in the Windows tray generates a 180-second pairing session (ephemeral ECDH P-256 key + 6-digit random PIN + QR payload).
3. **Key Exchange**: The Android app scans the QR code, derives shared keys using `ECDH + HKDF-SHA256(pairing_id, PIN)`, exchanges key-confirmation HMACs, and receives an AES-256-GCM wrapped `device_token`.
4. **Remote Control**: When connecting, both peers authenticate via the signaling server and open an encrypted WebRTC DataChannel. The phone sends a `{type: "auth", device_id, device_token}` message before any control command is accepted.

---

## Android Installation
See [docs/INSTALLATION.md](docs/INSTALLATION.md) for full APK installation, verification (SHA-256), and local build instructions.

---

## Windows Agent Installation

### Option A — Windows Installer (`LaptopRemote-Setup.exe`, No Python Required)
1. Download and run `LaptopRemote-Setup.exe` (installs per-user to `%LOCALAPPDATA%\Programs\Laptop Remote` without requiring administrator privileges).
2. During setup, **Start Laptop Remote automatically when Windows starts** is enabled by default (`HKCU\Software\Microsoft\Windows\CurrentVersion\Run`) and can be unchecked during installation or toggled later from the tray menu (**Start with Windows**).
3. Launch **Laptop Remote** from the Start Menu. On first launch, enter your `wss://` signaling URL when prompted.
4. Runtime configuration, paired devices, Ed25519 host identity, and rotating logs (`logs\agent.log`) are stored in `%APPDATA%\LaptopRemote\`. Uninstalling removes the application and startup entry while preserving `%APPDATA%\LaptopRemote\` pairing data.

### Option B — Run or Build from Source
1. Install Python 3.12+ on Windows and create a virtual environment:
   ```powershell
   python -m venv .venv
   .\.venv\Scripts\python.exe -m pip install -r requirements.txt
   ```
2. Start the Windows system tray agent:
   ```powershell
   .\.venv\Scripts\pythonw.exe tray_app.py
   ```
   (Or `.\.venv\Scripts\python.exe tray_app.py` to view console logs.)
3. In the tray menu, select **Change Signaling URL** and enter your `wss://` signaling server URL (e.g. `wss://your-app.onrender.com`), then click **Start Remote Access**.

> **Local-only Flask test mode**: `app.py` binds strictly to `127.0.0.1:5000` with `debug=False` for local UI testing only. Never expose `app.py` publicly.

---

## Device Pairing
1. Ensure the Windows agent is running (**Start Remote Access**).
2. In the tray menu, click **Pair New Device** to display the QR code and 6-digit PIN.
3. On Android, open **Settings → Scan QR**, scan the code, enter the 6-digit PIN, and tap **Pair Device**.
4. Return to **Home** and tap **Connect WebRTC**.

---

## Render Signaling Server Deployment
1. Push this repository to GitHub (excluding local secrets/keystores — `.gitignore` is pre-configured).
2. Create a new **Web Service** on Render using [render.yaml](render.yaml):
   - **Build Command**: `pip install -r requirements-signaling.txt`
   - **Start Command**: `python signaling_server.py`
   - **Health Check Path**: `/health`
3. Render automatically terminates TLS and sets `PORT`; `signaling_server.py` binds to `0.0.0.0:$PORT`.
4. Optionally configure `STUN_URLS`, `TURN_URLS`, `TURN_USERNAME`, and `TURN_CREDENTIAL` on Windows if restrictive NATs require a TURN relay.

---

## Security Architecture
- **Host Authentication**: Ed25519 keypair stored locally on Windows; self-certifying `room_id = SHA256(pubkey)[:32]`; single-use, short-lived WebSocket challenges bound to the connection.
- **Device Pairing**: Ephemeral ECDH P-256 + HKDF-SHA256 bound to `pairing_id` and 6-digit CSPRNG PIN, mutual HMAC key confirmation, AES-256-GCM token wrapping, max 5 failed PIN attempts, and connection-flood limits.
- **Credential Storage**: Android encrypts credentials using an Android Keystore AES-256-GCM key (`SecureCredentialPlugin.java`); Windows stores only SHA-256 token hashes in `paired_devices.json` with restrictive ACLs (`icacls`).
- **Command Execution**: `command_executor.py` enforces a strict allowlist, finite bounds checking, PyAutoGUI failsafe, and fixed Win32/OS calls for `SLEEP`, `SHUTDOWN`, and `RESTART` with a 10-second cooldown.
- **Transport**: Android WebView enforces `https://` scheme and blocks cleartext `ws://` signaling URLs.

See [SECURITY.md](SECURITY.md) for vulnerability reporting and security policy details.

---

## Troubleshooting
- **Android says `ws://` is blocked**: Android's HTTPS WebView requires a `wss://` signaling URL (e.g. Render).
- **WebRTC stays in `Connecting`**: Symmetric NAT or strict corporate/mobile firewalls may block direct P2P; configure a TURN server via `TURN_URLS`, `TURN_USERNAME`, and `TURN_CREDENTIAL`.
- **Camera permission denied**: Grant Camera permission in Android App Settings to scan pairing QR codes, or paste the QR payload manually in Settings.

---

## Known Limitations
- **No Wake-on-LAN**: Putting the laptop to Sleep or Shutting Down disconnects the session; the laptop must be woken/powered on manually.
- **Remote Keyboard**: Intentionally omitted in `v1.0.0`.
- **Free-Tier Cold Starts**: Render's free tier may sleep after inactivity, causing the first connection attempt to take a few seconds while the signaling service wakes up.
- **Optional TURN Relay**: Direct P2P works on most networks via STUN, but symmetric NATs require a user-configured TURN server.

---

## Screenshots
> Release screenshots from a physical Android device should be added under `docs/screenshots/` prior to publishing the GitHub Release and Uptodown listing.

---

## Roadmap
- `v1.0.0`: Initial public release (Touchpad, Media, Volume, Window Controls, Power Controls, QR+PIN Pairing, WebRTC DataChannel).
- Future: Remote Keyboard, Windows installer/signed executable packaging, multi-monitor cursor scaling options.

---

## Contributing
See [CONTRIBUTING.md](CONTRIBUTING.md) for development setup, test commands, and pull request guidelines.

---

## License
This project's source code and documentation are licensed under the [MIT License](LICENSE) (`Copyright (c) 2026 PRABAHER J`).

> **Artwork Notice**: Visual branding and image assets (`logo.jpeg`, `s.jpeg`, `brand_logo.png`, `static/logo.png`, `www/logo.png`, and generated Android icon/splash PNGs) are excluded from the MIT License unless their ownership and redistribution permissions are explicitly confirmed. All third-party dependencies remain subject to their respective open-source licenses.
