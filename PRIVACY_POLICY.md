# Privacy Policy — Laptop Remote

**Effective Date:** Pending Public Release (`v1.0.0`)

Laptop Remote is an open-source remote-control application consisting of an Android app (`com.laptopremote.app`), a Windows desktop agent, and a WebSocket signaling server.

## 1. Data Stored Locally
- **On Android**: Your paired device ID, device name, `room_id`, signaling server URL, and `device_token` are stored locally on your device, encrypted using an Android Keystore AES-256-GCM key.
- **On Windows**: Your laptop's Ed25519 host keypair, paired device metadata (`device_id`, `device_name`, pairing timestamp, expiration timestamp, revocation status, and SHA-256 hash of `device_token`), and your configured signaling URL are stored locally on your Windows machine.
- Neither component sends telemetry, analytics, or advertising identifiers.

## 2. Network Connections & Signaling Metadata
- **Signaling Server (e.g. Render)**: To establish a WebRTC connection between your phone and laptop across different networks, both devices connect via secure WebSocket (`wss://`) to the configured signaling server.
  - The signaling server temporarily processes connection-setup metadata in memory (`room_id`, host Ed25519 public key, challenge signatures, token hashes, SDP offers/answers, and ICE candidates) and pairing handshake envelopes.
  - The signaling server does **not** persist pairing PINs, plaintext device tokens, private keys, or remote-control commands to a database.
  - Standard web-hosting infrastructure logs (such as HTTP/WebSocket connection timestamps or IP addresses at the hosting provider level, e.g. Render) are governed by the hosting provider's policies.
- **WebRTC Peer-to-Peer Control**: Once connected, remote-control commands (mouse movement, clicks, media/volume/window/power actions) are sent directly between your phone and laptop over an encrypted WebRTC DataChannel (`DTLS/SCTP`). If a user-configured TURN server is used as a fallback, encrypted WebRTC packets are relayed through that TURN server.

## 3. Permissions Used (Android)
- `INTERNET` & `ACCESS_NETWORK_STATE`: Required to connect to the signaling server and establish WebRTC peer-to-peer sessions.
- `CAMERA`: Used solely on demand when you tap **Scan QR** to scan the pairing QR code displayed on your laptop. No photos or video are recorded, stored, or transmitted.

## 4. Data Retention & Deletion
- You can delete your stored Android credential at any time via **Settings → Revoke / Forget Local Device** or by uninstalling the app.
- You can revoke individual devices or clear all paired devices at any time from the Windows system tray (**Manage Paired Devices**).

## 5. Third-Party Services
- If you use a Render-hosted signaling server or third-party STUN/TURN servers (e.g. Google STUN), those services process network connection metadata necessary to route signaling or NAT traversal. You may self-host your own signaling and TURN servers.

## 6. Contact
For privacy questions or concerns, please contact the project maintainer via the project's GitHub repository.
