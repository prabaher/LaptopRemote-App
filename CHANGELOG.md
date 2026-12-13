# Changelog

All notable changes to **Laptop Remote** will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [1.0.0] - Unreleased (Release Candidate)

### Added
- **Windows Tray Agent**: Background `pystray` application with Start/Stop, Status, Pair New Device, Manage Paired Devices, Change Signaling URL, Start with Windows (`HKCU` Run) toggle, rotating file logging (`%APPDATA%\LaptopRemote\logs\agent.log`), and single-instance lock.
- **Windows Packaging & Installer**: PyInstaller onedir spec (`laptop_remote.spec`) with multi-resolution `laptop_remote.ico` and Inno Setup 6 script (`installer/LaptopRemote.iss`) for `LaptopRemote-Setup.exe`.
- **Secure Pairing & Authentication**: QR code + 6-digit PIN pairing (ECDH P-256 + HKDF-SHA256 + HMAC + AES-256-GCM), Ed25519 self-certifying host identity and challenge-response signaling authentication, and 90-day revocable device tokens.
- **WebRTC DataChannel Transport**: Cross-network peer-to-peer control using `aiortc` (Windows) and Android WebView WebRTC, with STUN discovery and configurable TURN fallback.
- **Four-Tab Android App (Capacitor 6)**:
  - **Home**: Connection status, paired laptop info, Connect/Disconnect, Quick Controls.
  - **Touchpad**: Relative touch trackpad, 2-finger scroll, directional mouse nudges, Left/Right/Double click.
  - **Controls**: Media, Volume, Navigation Arrows, Window Management, and confirmation-protected Windows Power Management (`Sleep`, `Restart`, `Shut Down`).
  - **Settings**: ZXing QR scanner, PIN pairing, device info, local device revocation, and About section.
- **Android Native Security & UX**: Android Keystore AES-256-GCM credential storage, native ZXing QR scanner, Android 12+ SplashScreen, and NEON TEAL (`#010505`, `#123232`, `#184140`, `#266261`, `#3F9D9D`, `#59DCDC`) glassmorphic branding.
- **Render Signaling Server**: Lightweight WebSocket signaling server (`signaling_server.py`) with `/health` check and `render.yaml`.
