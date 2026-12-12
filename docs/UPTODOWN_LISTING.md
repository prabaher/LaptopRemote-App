# Uptodown Listing Preparation — Laptop Remote

> **Status**: Draft prepared for manual submission after signed release APK and screenshots are ready. Do not upload without approval.

## App Metadata
- **App Name**: Laptop Remote
- **Package ID**: `com.laptopremote.app`
- **Version Name**: `1.0.0`
- **Version Code**: `1`
- **Minimum Android Version**: Android 6.0 (Marshmallow, API 23)
- **Target Android Version**: Android 14 (API 34)
- **Category**: Tools / Utilities (Remote Control)
- **Privacy Policy URL**: Link to `PRIVACY_POLICY.md` in the public GitHub repository (once published)
- **Launcher Icon**: `android/app/src/main/res/mipmap-xxxhdpi/ic_launcher.png` (NEON TEAL: `#010505`, `#123232`, `#3F9D9D`, `#59DCDC`)

## Short Description
Control your Windows laptop's mouse, media, volume, windows, and power remotely over secure peer-to-peer WebRTC.

## Full Description
Laptop Remote lets you control your Windows laptop from your Android phone — even across different Wi-Fi or mobile networks — without screen mirroring, video streaming, or audio streaming.

**Key Features:**
- **Responsive Touchpad**: Move the cursor, tap to click, two-finger scroll, and use dedicated Left, Right, and Double Click buttons.
- **Media & Volume**: Play/Pause, Next/Previous track, and Volume Up/Down.
- **Window Management**: Minimize all windows, Restore windows, Alt+Tab switching, and arrow-key navigation.
- **Windows Power Controls**: Sleep, Restart, and Shut Down with confirmation dialogs to prevent accidental taps.
- **Built-in Security**:
  - QR code + 6-digit PIN device pairing (ECDH P-256 + HKDF-SHA256 + AES-256-GCM).
  - Ed25519 host identity verification so only your paired laptop can claim your room.
  - Android Keystore AES-256-GCM encryption for stored device credentials.
  - Strict command allowlisting on the Windows agent.

**Requirements:**
- Windows laptop running the free open-source Laptop Remote Windows tray agent.
- Secure `wss://` WebSocket signaling server (e.g., self-hosted on Render's free tier).

## Permissions Explanation
- `INTERNET` & `ACCESS_NETWORK_STATE`: Required to connect to the WebSocket signaling server and establish peer-to-peer WebRTC DataChannel connections.
- `CAMERA`: Used only when you tap **Scan QR** to scan your laptop's pairing QR code.

## Screenshots Required Before Submission
- Home tab (Connected / Disconnected)
- Touchpad tab
- Controls tab (Media, Volume, Window, Power Management)
- Settings tab (QR Pairing & Device Info)
- Splash Screen

## Release Notes (v1.0.0)
Initial public release featuring secure QR+PIN pairing, Ed25519 host verification, Android Keystore storage, touchpad/media/window controls, confirmation-protected Windows power controls, and native Android 12+ splash screen.
