"""Per-user Windows startup management via HKCU Run registry key."""

from __future__ import annotations

import os
import shlex
import sys
from pathlib import Path
from typing import Any

RUN_KEY_PATH = r"Software\Microsoft\Windows\CurrentVersion\Run"
STARTUP_VALUE_NAME = "LaptopRemote"


def _get_winreg(winreg_module: Any = None) -> Any:
    if winreg_module is not None:
        return winreg_module
    if os.name != "nt":
        raise NotImplementedError("Windows startup registry is only supported on Windows")
    import winreg

    return winreg


def get_startup_command(executable_path: Path | str | None = None) -> str:
    """Build a properly quoted per-user startup command for the current or given executable."""
    if executable_path is not None:
        target = Path(executable_path).resolve()
        return f'"{target}"'

    if getattr(sys, "frozen", False):
        return f'"{Path(sys.executable).resolve()}"'

    py_exe = Path(sys.executable).resolve()
    pythonw = py_exe.with_name("pythonw.exe")
    runner = pythonw if pythonw.exists() else py_exe
    script = (Path(__file__).resolve().parent / "tray_app.py").resolve()
    return f'"{runner}" "{script}"'


def _extract_command_exe(command: str) -> str:
    stripped = command.strip()
    if not stripped:
        return ""
    if stripped.startswith('"'):
        end_quote = stripped.find('"', 1)
        if end_quote > 1:
            return stripped[1:end_quote]
    try:
        parts = shlex.split(stripped, posix=False)
        return parts[0].strip('"') if parts else ""
    except ValueError:
        return stripped.split()[0].strip('"')


def is_startup_enabled(
    *,
    value_name: str = STARTUP_VALUE_NAME,
    reg_path: str = RUN_KEY_PATH,
    expected_executable: Path | str | None = None,
    winreg_module: Any = None,
) -> bool:
    """Return True if the HKCU Run startup entry is present (and optionally matches expected_executable)."""
    if os.name != "nt" and winreg_module is None:
        return False
    reg = _get_winreg(winreg_module)
    try:
        with reg.OpenKey(reg.HKEY_CURRENT_USER, reg_path, 0, reg.KEY_READ) as key:
            value, _reg_type = reg.QueryValueEx(key, value_name)
    except FileNotFoundError:
        return False
    except OSError:
        return False

    if not isinstance(value, str) or not value.strip():
        return False

    if expected_executable is not None:
        actual_exe = _extract_command_exe(value)
        return os.path.normcase(os.path.abspath(actual_exe)) == os.path.normcase(
            os.path.abspath(str(expected_executable))
        )
    return True


def enable_startup(
    *,
    executable_path: Path | str | None = None,
    value_name: str = STARTUP_VALUE_NAME,
    reg_path: str = RUN_KEY_PATH,
    winreg_module: Any = None,
) -> str:
    """Write or update the HKCU Run startup entry with a quoted executable path."""
    reg = _get_winreg(winreg_module)
    cmd = get_startup_command(executable_path)
    with reg.CreateKeyEx(reg.HKEY_CURRENT_USER, reg_path, 0, reg.KEY_SET_VALUE) as key:
        reg.SetValueEx(key, value_name, 0, reg.REG_SZ, cmd)
    return cmd


def disable_startup(
    *,
    value_name: str = STARTUP_VALUE_NAME,
    reg_path: str = RUN_KEY_PATH,
    winreg_module: Any = None,
) -> bool:
    """Remove the HKCU Run startup entry if present. Returns True if removed."""
    reg = _get_winreg(winreg_module)
    try:
        with reg.OpenKey(reg.HKEY_CURRENT_USER, reg_path, 0, reg.KEY_SET_VALUE) as key:
            reg.DeleteValue(key, value_name)
        return True
    except FileNotFoundError:
        return False


def set_startup_enabled(
    enabled: bool,
    *,
    executable_path: Path | str | None = None,
    value_name: str = STARTUP_VALUE_NAME,
    reg_path: str = RUN_KEY_PATH,
    winreg_module: Any = None,
) -> bool:
    """Enable or disable per-user Windows startup and return the resulting state."""
    if enabled:
        enable_startup(
            executable_path=executable_path,
            value_name=value_name,
            reg_path=reg_path,
            winreg_module=winreg_module,
        )
        return True
    disable_startup(
        value_name=value_name,
        reg_path=reg_path,
        winreg_module=winreg_module,
    )
    return False
