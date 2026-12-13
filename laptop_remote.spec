# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller specification for Laptop Remote Windows background tray agent (onedir).

Build command:
    .\.venv\Scripts\python.exe -m PyInstaller --noconfirm --clean laptop_remote.spec
"""

from PyInstaller.utils.hooks import collect_all

block_cipher = None

datas = [("laptop_remote.ico", ".")]
binaries = []
hiddenimports = [
    "pystray._win32",
    "PIL._tkinter_finder",
    "aiortc",
    "aioice",
    "av",
    "pyee",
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
    "startup_manager",
    "tray_ui",
]

for pkg in ("av", "aiortc", "aioice"):
    pkg_datas, pkg_bins, pkg_hidden = collect_all(pkg)
    datas += pkg_datas
    binaries += pkg_bins
    hiddenimports += pkg_hidden

a = Analysis(
    ["tray_app.py"],
    pathex=[],
    binaries=binaries,
    datas=datas,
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
    [],
    exclude_binaries=True,
    name="LaptopRemote",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon="laptop_remote.ico",
)

coll = COLLECT(
    exe,
    a.binaries,
    a.zipfiles,
    a.datas,
    strip=False,
    upx=True,
    upx_exclude=[],
    name="LaptopRemote",
)
