# Security Policy

## Supported Versions

| Version | Supported          |
| ------- | ------------------ |
| 1.0.x   | :white_check_mark: |

## Security Architecture Summary
Laptop Remote is designed around zero-trust signaling and device-bound credentials:
- **Host Identity**: Each Windows installation generates an Ed25519 keypair locally and derives a self-certifying `room_id`. The signaling server verifies host ownership via single-use, connection-bound challenges.
- **Device Pairing**: Uses ephemeral ECDH (P-256) + HKDF-SHA256 bound to a 6-digit one-time CSPRNG PIN, mutual HMAC key confirmation, and AES-256-GCM token wrapping.
- **Credential Storage**:
  - Android: Encrypted at rest via Android Keystore AES-256-GCM (`SecureCredentialPlugin.java`).
  - Windows: Only SHA-256 token hashes are stored in `paired_devices.json` with restricted file ACLs.
- **Remote Control**: Commands travel over an authenticated WebRTC DataChannel (never through the signaling server) and are strictly allowlisted in `command_executor.py`.

## Reporting a Vulnerability
Please **do not** open a public GitHub issue for security vulnerabilities.

Instead, report vulnerabilities privately to the repository maintainer via GitHub Security Advisories (or private maintainer contact) with:
1. A description of the vulnerability and affected component.
2. Steps to reproduce or a minimal proof of concept.
3. Potential impact.

Please allow reasonable time for investigation and a fix before public disclosure.
