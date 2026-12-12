# Contributing to Laptop Remote

Thank you for your interest in contributing to **Laptop Remote**!

## Development Setup

### Prerequisites
- **Python 3.12+** (for Windows agent, signaling server, and backend tests)
- **Node.js 18+ & npm** (for Capacitor CLI and frontend tests)
- **JDK 21 & Android SDK** (for building the Android APK)

### Setup Commands
```powershell
# 1. Python virtual environment
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt

# 2. Node / Capacitor dependencies
npm install
npm run cap:sync
```

## Running Automated Tests

Always run both the Python and Node.js test suites before opening a pull request:

```powershell
# Python test suite (mocks PyAutoGUI and power APIs)
.\.venv\Scripts\python.exe -m unittest discover -s tests -v

# Node.js / Capacitor / UI tests
node --test tests/test_phase5_1_capacitor.mjs tests/test_phase5_2_native.mjs tests/test_phase7_3_power_ui.mjs tests/test_phase7_4_splash_native.mjs
```

## Code & Security Guidelines
- Keep `command_executor.py` as the single allowlisted command execution layer.
- Never add shell execution (`shell=True`) or accept arbitrary command strings from clients.
- Never commit `.env`, `paired_devices.json`, `config.json`, `*.jks`, `*.keystore`, or `keystore.properties`.
- Preserve the existing vanilla HTML/CSS/JS frontend and Capacitor 6 Android structure.
- Never log PINs, device tokens, private keys, or pairing proofs.
