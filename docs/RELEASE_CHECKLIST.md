# GitHub Release Checklist & Notes Template

> **Status**: Ready for maintainer review. Do not publish until keystore signing, license selection, and physical-device screenshots are completed.

## GitHub Repository Settings (Suggested)
- **Repository Name**: `LaptopRemote-App` (existing remote `origin`: `https://github.com/prabaher/LaptopRemote-App.git`)
- **Suggested Description**: `Control your Windows laptop from Android over peer-to-peer WebRTC DataChannels — no screen mirroring, video, or audio streaming. Secured with QR+PIN pairing, Ed25519 host auth, and Android Keystore.`
- **Suggested Topics**: `android`, `capacitor`, `webrtc`, `remote-control`, `windows`, `python`, `pyautogui`, `ed25519`, `open-source`, `p2p`

---

## Pre-Release Checklist
- [ ] Confirm open-source `LICENSE` file and copyright holder details.
- [ ] Generate or load release keystore (`LAPTOP_REMOTE_KEYSTORE_*` env vars) and build `app-release.apk`.
- [ ] Verify APK signature with `apksigner verify`.
- [ ] Build `dist\LaptopRemote\LaptopRemote.exe` via PyInstaller and compile `dist\installer\LaptopRemote-Setup.exe` via Inno Setup 6.
- [ ] Compute SHA-256 checksums of the signed APK and Windows installer.
- [ ] Capture physical-device screenshots of Home, Touchpad, Controls, Settings, and Splash Screen.
- [ ] Verify all automated Python and Node.js tests pass.
- [ ] Tag release as `v1.0.0` (after approval).

---

## Release Metadata
- **Version Tag**: `v1.0.0`
- **Release Title**: `Laptop Remote v1.0.0 — Initial Public Release`
- **APK Artifact**: `LaptopRemote-v1.0.0-release.apk`
- **APK SHA-256 Checksum**: `<compute after signing app-release.apk>`
- **Windows Installer Artifact**: `LaptopRemote-Setup.exe`
- **Windows Installer SHA-256 Checksum**: `<compute after compiling LaptopRemote.iss>`

---

## Release Notes Template

```markdown
## Laptop Remote v1.0.0

Control your Windows laptop from your Android phone over the internet using peer-to-peer WebRTC DataChannels — with no screen mirroring, video streaming, or audio streaming.

### Highlights
- **Touchpad & Mouse**: 1-finger movement, tap-to-click, 2-finger scroll, directional nudges, left/right/double click.
- **Media, Volume & Windows**: Play/Pause, Next/Previous track, Volume Up/Down, Arrow keys, Minimize, Restore, Alt+Tab.
- **Confirmation-Protected Power Controls**: Sleep, Restart, and Shut Down with explicit confirmation dialogs and rate limiting.
- **Security**: QR + 6-digit PIN pairing (ECDH P-256 + HKDF-SHA256 + AES-256-GCM), Ed25519 host identity verification, Android Keystore credential storage, and WSS signaling.

### Installation
1. Download `LaptopRemote-v1.0.0-release.apk` and verify its SHA-256 checksum:
   `SHA256: <paste-checksum-here>`
2. Install the APK on Android 6.0+ (API 23+).
3. Run the Windows tray agent (`tray_app.py`) on your Windows laptop and configure your `wss://` signaling URL.
4. Scan the pairing QR code in **Settings → Scan QR** and enter the 6-digit PIN.

### Known Issues
- Wake-on-LAN is not supported; a sleeping or powered-off laptop must be woken manually.
- Remote Keyboard is not included in v1.0.0.
```
