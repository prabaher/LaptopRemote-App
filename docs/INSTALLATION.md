# Installation & Release Signing Guide

## 1. End-User Android Installation (APK)
1. Download `LaptopRemote-v1.0.0-release.apk` (and its `.sha256` checksum) from the GitHub Releases page or Uptodown.
2. Verify the SHA-256 checksum before installing:
   ```powershell
   Get-FileHash LaptopRemote-v1.0.0-release.apk -Algorithm SHA256
   ```
3. On your Android device (Android 6.0 / API 23 or newer), open the APK and allow installation from your browser/file manager if prompted.

---

## 2. Maintainer Release Signing Workflow (Android)

> **Important**: Never commit `.jks`, `.keystore`, `.p12`, or `keystore.properties` files to Git. Losing your release keystore means you will not be able to publish updates for `com.laptopremote.app` to existing users.

### A. Create a Release Keystore (One-Time Setup)
```powershell
keytool -genkeypair -v `
  -keystore laptop-remote-release.jks `
  -alias laptopremote `
  -keyalg RSA -keysize 4096 -validity 10000
```
Back up `laptop-remote-release.jks` and its passwords in an encrypted password manager / offline backup immediately.

### B. Build a Signed Release APK
Set the signing environment variables in your local PowerShell session (never hardcode them in `build.gradle`):
```powershell
$env:LAPTOP_REMOTE_KEYSTORE_PATH = "C:\secure\path\laptop-remote-release.jks"
$env:LAPTOP_REMOTE_KEYSTORE_PASSWORD = "<keystore-password>"
$env:LAPTOP_REMOTE_KEY_ALIAS = "laptopremote"
$env:LAPTOP_REMOTE_KEY_PASSWORD = "<key-password>"

npm run cap:sync
Set-Location android
.\gradlew.bat assembleRelease --no-daemon
```
The signed APK will be output to:
`android\app\build\outputs\apk\release\app-release.apk`

### C. Verify APK Signature & Generate SHA-256 Checksum
```powershell
& "$env:ANDROID_HOME\build-tools\34.0.0\apksigner.bat" verify --verbose android\app\build\outputs\apk\release\app-release.apk
Get-FileHash android\app\build\outputs\apk\release\app-release.apk -Algorithm SHA256
```

---

## 3. Versioning Policy
- Initial public release: `versionCode = 1`, `versionName = "1.0.0"`.
- For every subsequent release, **always increment `versionCode` monotonically** (e.g., `2`, `3`, `4`, ...) in `android/app/build.gradle`. Never reset `versionCode` after publishing.
- Update `versionName` using Semantic Versioning (`MAJOR.MINOR.PATCH`) in `android/app/build.gradle`, `package.json`, `templates/remote.html`, and `CHANGELOG.md`.

---

## 4. Windows Agent Installation & Packaging

### End-User Installation (`LaptopRemote-Setup.exe`)
- **Supported OS**: Windows 10 / Windows 11 (64-bit). No Python installation required.
- **Install Location**: `%LOCALAPPDATA%\Programs\Laptop Remote` (per-user install, no administrator privileges required).
- **First Launch**: Launch **Laptop Remote** from the Start Menu. When prompted, enter your `wss://` signaling URL.
- **Automatic Startup**: Enabled by default via `HKCU\Software\Microsoft\Windows\CurrentVersion\Run` (`LaptopRemote`). You can disable or re-enable it anytime from the system tray menu (**Start with Windows**) or uncheck the task during installation. When disabled, the agent can still be launched manually from the Start Menu.
- **System Tray Controls**:
  - `Start Remote Access` / `Stop Remote Access`
  - `Show Status` (default double-click action)
  - `Change Signaling URL`
  - `Pair New Device`
  - `Manage Paired Devices`
  - `Start with Windows` (checked/unchecked)
  - `Exit`
- **User Data & Logs**:
  - Configuration: `%APPDATA%\LaptopRemote\config.json`
  - Paired devices & Ed25519 host key: `%APPDATA%\LaptopRemote\paired_devices.json`
  - Rotating logs (1 MB max, 3 backups): `%APPDATA%\LaptopRemote\logs\agent.log`
- **Uninstallation**: Use **Apps & Features** or the Start Menu **Uninstall Laptop Remote** shortcut. The uninstaller removes the `HKCU` Run startup entry and program files while preserving `%APPDATA%\LaptopRemote\`.

### Building the Windows Executable & Installer from Source
1. Build the standalone PyInstaller onedir bundle:
   ```powershell
   .\.venv\Scripts\python.exe scripts\generate_windows_icon.py
   .\.venv\Scripts\python.exe -m PyInstaller --noconfirm --clean laptop_remote.spec
   ```
   Output: `dist\LaptopRemote\LaptopRemote.exe`
2. Compile the Inno Setup 6 installer (requires [Inno Setup 6](https://jrsoftware.org/isinfo.php)):
   ```powershell
   & "C:\Program Files (x86)\Inno Setup 6\ISCC.exe" installer\LaptopRemote.iss
   ```
   Output: `dist\installer\LaptopRemote-Setup.exe`
