# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller specification for Laptop Remote Windows background tray agent.

Build command (when ready for packaging):
    pyinstaller laptop_remote.spec
"""

block_cipher = None

hiddenimports = [
    "pystray._win32",
    "PIL._tkinter_finder",
    "aiortc",
    "aioice",
    "av",
    "websockets",
    "cryptography",
    "pyautogui",
    "qrcode",
    "command_executor",
    "auth_manager",
    "rtc_config",
    "webrtc_agent",
    "agent_controller",
    "instance_lock",
    "tray_ui",
]

a = Analysis(
    ["tray_app.py"],
    pathex=[],
    binaries=[],
    datas=[],
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["Flask", "tests"],
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
)

pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.zipfiles,
    a.datas,
    [],
    name="LaptopRemote",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
